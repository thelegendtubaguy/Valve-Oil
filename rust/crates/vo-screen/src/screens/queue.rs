//! The queue: Prints' Queue tab (mockup `queue`), the prints waiting for the build plate in their order with the slots
//! they would start from and what one is missing or short of, and a queued print's page (mockup `queue-item`), with its
//! place, copies, slots, and Remove. A print scheduled for a set time comes last, with whether it starts then or joins the
//! queue. The bed mesh and the polar cooler stay as the print was queued. A copy that a paired printer is taking stands at
//! its place with Take back (mockup `queue-taken`), and while this printer is free, what's queued on each paired printer
//! of its model follows under that printer's name, to print here.
//!
//! The page sends each change on its own. Runs of taps wait for the last one, and what was tapped shows until Klipper
//! reports it.

use super::files::{corner_cut, LIST_THUMB};
use super::frame::{content, RAIL};
use super::home::ScheduleAct;
use super::plate;
use super::print_flow::SHOW_SENT;
use super::print_setup::{self, SourceCard, Tone};
use super::{scroll, Action, Tab, View};
use crate::data::files::file_tools;
use crate::data::format;
use crate::data::i18n::{self, Language};
use crate::data::job::FileMeta;
use crate::data::other_queues::{offered, OtherPrint, Picture};
use crate::data::peers::Paired;
use crate::data::print_queue::{self, Away, Draft, Place, Problem, Queue, QueueNeeds, Queued, MAX_COPIES};
use crate::data::qbox::{self, BoxState, EXTERNAL_SLOT};
use crate::data::queue_text;
use crate::data::schedule;
use crate::data::state::State;
use crate::gfx::color::{Color, Look};
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::image::Image;
use crate::gfx::text::{baseline, TextStyle};
use crate::ui::frame::Ui;
use crate::ui::step::{Ring, Step};
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD};
use std::cell::Cell;
use std::collections::BTreeMap;
use std::rc::Rc;
use std::time::Instant;

const GAP: f32 = 12.0;
const ROW_H: f32 = 64.0;
/// A section's line, with the totals, and the gap under it.
const HEAD: f32 = 21.0 + 10.0;
const SECTION_GAP: f32 = 10.0;
/// The most slots a row shows. With more, the rest are counted.
const ROW_SLOTS: usize = 4;
/// Place in queue's and Copies' rows, their buttons, and the field between them.
const STEP_ROW: f32 = 68.0;
const STEP_BUTTON: (f32, f32) = (52.0, 48.0);
const STEP_FIELD: f32 = 84.0;

/// A touch on the queue, or one elsewhere that opens it.
#[derive(Clone, Debug, PartialEq)]
pub enum QueueAct {
    /// Prints on its Queue tab, from Home.
    Show,
    /// Choose the slots of this entry again, on its page, coming back to where it was asked. The last print isn't in the
    /// queue, so [`print_queue::LAST`] opens the print options for its file.
    Choose(String),
    /// A row's page.
    Open(String),
    /// The page's back arrow.
    Back,
    /// The page's place, a place earlier (true) or later.
    Place(bool),
    /// The page's copies, one more (true) or fewer.
    Copies(bool),
    /// A tool's Box slot.
    Slot(u32, usize),
    /// Every tool on the external spool.
    External,
    Remove,
    /// The print options for another printer's print, by the printer's ID and its own.
    PrintHere(String, String),
    /// Put a copy that a paired printer is taking back in its place.
    TakeBack(String),
    /// Stop taking a print, or close why it failed.
    StopTake,
    CloseTake,
}

fn act(a: QueueAct) -> Action {
    Action::Queue(a)
}

/// A value tapped on the page: sent once the taps stop, and shown until Klipper reports it.
#[derive(Clone, Debug, PartialEq)]
pub struct Tapped<T> {
    pub value: T,
    /// When it's sent, unless another tap comes.
    pub due: Option<Instant>,
    pub sent: Option<Instant>,
}

impl<T: Clone> Tapped<T> {
    /// A tap at `now` on top of `before`.
    pub fn again(before: Option<Tapped<T>>, value: T, now: Instant) -> Option<Tapped<T>> {
        let due = Some(now + super::print_flow::SETTLE_TAPS);
        Some(Tapped { value, due, sent: before.and_then(|b| b.sent) })
    }

    /// The value to send, once its taps have stopped.
    pub fn take_due(&mut self, now: Instant) -> Option<T> {
        self.due.filter(|due| *due <= now)?;
        self.due = None;
        self.sent = Some(now);
        Some(self.value.clone())
    }

    /// Whether it's done with: sent, and either `reported` by Klipper or not within [`SHOW_SENT`].
    pub fn over(&self, reported: bool, now: Instant) -> bool {
        self.due.is_none() && (reported || self.sent.is_none_or(|at| now.duration_since(at) > SHOW_SENT))
    }
}

/// A queued print's page.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Item {
    pub id: String,
    /// Where Back goes: the Queue tab, or Home from the build plate question.
    pub from: Tab,
    pub copies: Option<Tapped<u32>>,
    /// Its place, 0 first.
    pub place: Option<Tapped<usize>>,
    pub slots: Option<Tapped<BTreeMap<u32, Option<usize>>>>,
    /// Remove was sent, and the page closes once Klipper has taken the print out.
    pub removing: bool,
    /// How far the right column is scrolled, and how far it could when last drawn.
    pub scroll: f32,
    pub most: Cell<f32>,
}

impl Item {
    pub fn new(id: &str, from: Tab) -> Item {
        Item { id: id.to_string(), from, ..Item::default() }
    }

    /// Lets go of what was tapped, after Klipper refused a change or the connection went.
    pub fn forget(&mut self) {
        self.copies = None;
        self.place = None;
        self.slots = None;
        self.removing = false;
    }

    /// Has the changes waiting for their taps to stop sent at `now`.
    pub fn send_now(&mut self, now: Instant) {
        let due = |due: &mut Option<Instant>| *due = due.map(|_| now);
        self.copies.iter_mut().for_each(|t| due(&mut t.due));
        self.place.iter_mut().for_each(|t| due(&mut t.due));
        self.slots.iter_mut().for_each(|t| due(&mut t.due));
    }

    /// When the next change is sent.
    pub fn due(&self) -> Option<Instant> {
        let due = |due: Option<Option<Instant>>| due.flatten();
        [
            due(self.copies.as_ref().map(|t| t.due)),
            due(self.place.as_ref().map(|t| t.due)),
            due(self.slots.as_ref().map(|t| t.due)),
        ]
        .into_iter()
        .flatten()
        .min()
    }
}

/// What the operator is looking at of the queue.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct QueueView {
    pub item: Option<Item>,
    /// How far the list is scrolled, in pixels.
    pub scroll: f32,
    /// The copy whose Take back is on its way, by its take.
    pub returning: Option<String>,
    /// Stopping a take, or closing why it failed, is on its way.
    pub take_sent: bool,
}

/// A queued print as its page shows it, with what was tapped in place of what Klipper reports.
pub struct Shown {
    pub entry: Queued,
    /// 0 first.
    pub place: usize,
    /// Prints in the queue.
    pub count: usize,
}

/// The print the page is for, or None when it isn't open or its print has left the queue.
pub fn shown(s: &State, view: &View) -> Option<Shown> {
    let item = view.queue.item.as_ref().filter(|_| view.tab == Tab::Files)?;
    let queue = print_queue::queue(&s.printer)?;
    let count = queue.entries.len();
    let at = queue.entries.iter().position(|e| e.id == item.id)?;
    let mut entry = queue.entries.into_iter().nth(at)?;
    if let Some(copies) = &item.copies {
        entry.copies = copies.value;
    }
    if let Some(slots) = &item.slots {
        entry.slots = slots.value.clone();
        entry.missing = entry.slots.iter().filter(|(_, slot)| slot.is_none()).map(|(tool, _)| *tool).collect();
        entry.problem = None;
    }
    let place = item.place.as_ref().map_or(at, |p| p.value.min(count - 1));
    Some(Shown { entry, place, count })
}

/// The slots chosen for a queued print. One that doesn't hold its filament any more, and any of a file uploaded again,
/// has to be chosen again.
pub fn chosen(entry: &Queued) -> BTreeMap<u32, usize> {
    if entry.problem == Some(Problem::FileChanged) {
        return BTreeMap::new();
    }
    let has = |(tool, slot): (&u32, &Option<usize>)| Some((*tool, (*slot).filter(|_| !entry.missing.contains(tool))?));
    entry.slots.iter().filter_map(has).collect()
}

// ---- the list ----------------------------------------------------------------------------------------------------------

/// Where the list scrolls.
fn view_area() -> Rect {
    content()
}

/// What the list has.
enum Entry<'a> {
    /// A queued print, and its number.
    Print(&'a Queued, usize),
    /// A copy that a paired printer is taking.
    Away(&'a Away),
    Scheduled(&'a schedule::Scheduled),
    /// Another printer's print.
    Other(&'a Paired, &'a OtherPrint),
}

/// This printer's prints, or another's, under its name when there's more than this printer's.
struct Section<'a> {
    title: Option<&'a str>,
    /// At the right: the totals, or what the other printer is doing.
    aside: String,
    rows: Vec<Entry<'a>>,
}

impl Section<'_> {
    fn head(&self) -> f32 {
        if self.title.is_some() || !self.aside.is_empty() {
            HEAD
        } else {
            0.0
        }
    }

    fn height(&self) -> f32 {
        self.head() + self.rows.len() as f32 * ROW_H
    }
}

/// This printer's own prints, with the scheduled one last, then each other printer's. A copy that is being taken stands
/// at its place among them, and isn't counted.
fn sections<'a>(s: &'a State, queue: &'a Queue, scheduled: Option<&'a schedule::Scheduled>) -> Vec<Section<'a>> {
    let language = s.language();
    let mut rows = Vec::new();
    let count = queue.entries.len();
    for at in 0..=count {
        rows.extend(queue.away.iter().filter(|away| away.place.min(count) == at).map(Entry::Away));
        rows.extend(queue.entries.get(at).map(|e| Entry::Print(e, at + 1)));
    }
    rows.extend(scheduled.map(Entry::Scheduled));
    let others = offered(s);
    let mut out = Vec::new();
    if !rows.is_empty() {
        let totals = || print_queue::totals_text(queue, |file| s.queue_meta(file), language);
        let title = (!others.is_empty()).then(|| i18n::text(language, "This printer"));
        out.push(Section { title, aside: if count > 0 { totals() } else { String::new() }, rows });
    }
    out.extend(others.into_iter().map(|(printer, prints)| Section {
        title: Some(printer.printer.name.as_str()),
        aside: printer.status(language),
        rows: prints.iter().map(|print| Entry::Other(printer, print)).collect(),
    }));
    out
}

fn overflow(sections: &[Section]) -> f32 {
    let height: f32 = sections.iter().map(|section| section.height() + SECTION_GAP).sum();
    scroll::overflow(height - SECTION_GAP, view_area().h)
}

/// How far the list can scroll.
pub fn max_scroll(s: &State) -> f32 {
    let queue = print_queue::queue(&s.printer).unwrap_or_default();
    overflow(&sections(s, &queue, schedule::scheduled(&s.printer).as_ref()))
}

/// Each row on the screen, with where it is.
fn visible<'a, 'b>(sections: &'b [Section<'a>], scroll: f32) -> Vec<(Rect, &'b Entry<'a>)> {
    let mut y = view_area().y - scroll;
    let mut out = Vec::new();
    for section in sections {
        y += section.head();
        for row in &section.rows {
            if y + ROW_H > view_area().y && y < view_area().bottom() {
                out.push((Rect::new(view_area().x, y, view_area().w, ROW_H), row));
            }
            y += ROW_H;
        }
        y += SECTION_GAP;
    }
    out
}

/// The prints here whose rows are on the screen, each by its `print_key`, for their pictures.
pub fn visible_files(s: &State, view: &QueueView) -> Vec<String> {
    let queue = print_queue::queue(&s.printer).unwrap_or_default();
    let scheduled = schedule::scheduled(&s.printer);
    let sections = sections(s, &queue, scheduled.as_ref());
    let file = |row: &Entry| match row {
        Entry::Print(e, _) => Some(e.key()),
        Entry::Away(away) => Some(away.print.clone()),
        Entry::Scheduled(scheduled) => Some(scheduled.file.clone()),
        Entry::Other(..) => None,
    };
    let scroll = view.scroll.clamp(0.0, overflow(&sections));
    visible(&sections, scroll).into_iter().filter_map(|(_, row)| file(row)).collect()
}

/// The other printers' pictures on the screen.
pub fn visible_others(s: &State, view: &QueueView) -> Vec<Picture> {
    let queue = print_queue::queue(&s.printer).unwrap_or_default();
    let scheduled = schedule::scheduled(&s.printer);
    let sections = sections(s, &queue, scheduled.as_ref());
    let picture = |row: &Entry| match row {
        Entry::Other(printer, print) if print.picture => Some(picture_key(printer, print)),
        _ => None,
    };
    let scroll = view.scroll.clamp(0.0, overflow(&sections));
    visible(&sections, scroll).into_iter().filter_map(|(_, row)| picture(row)).collect()
}

fn picture_key(printer: &Paired, print: &OtherPrint) -> Picture {
    (printer.printer.id.clone(), print.id.clone(), LIST_THUMB)
}

pub fn draw(ui: &mut Ui<Action>, s: &State, view: &QueueView) {
    let queue = print_queue::queue(&s.printer).unwrap_or_default();
    let scheduled = schedule::scheduled(&s.printer);
    let sections = sections(s, &queue, scheduled.as_ref());
    if sections.is_empty() {
        let style = TextStyle::new(17.0, widgets::SEMIBOLD);
        let ink_3 = ui.theme.ink_3;
        let empty = queue_text::text(s.language(), "empty", &[]);
        let mut y = view_area().y + 48.0;
        for line in widgets::wrap(ui, &empty, &style, view_area().w - 48.0, 3) {
            let w = ui.measure(&line, &style);
            widgets::text(ui, view_area().center_x() - w / 2.0, y, lh(17.0), &line, style, ink_3);
            y += lh(17.0);
        }
        return;
    }
    let scroll = view.scroll.clamp(0.0, overflow(&sections));
    let hits = ui.hit_count();
    let (surface, line, ink_2) = (ui.theme.surface, ui.theme.line, ui.theme.ink_2);
    let needs = print_queue::queue_needs(s, &queue, |file| s.queue_meta(file), None);
    let held = qbox::derive(&s.printer);
    // Two digits need more room, and every row's picture stays in line.
    let number_w = if queue.entries.len() > 9 { 22.0 } else { 14.0 };
    let mut top = view_area().y - scroll;
    for section in &sections {
        if section.head() > 0.0 && top + HEAD > view_area().y && top < view_area().bottom() {
            let style = TextStyle::new(15.0, 400);
            let right = view_area().right() - 4.0;
            let x = widgets::text_right(ui, right, top, lh(15.0), &section.aside, style, ink_2);
            if let Some(title) = section.title {
                let y = top + (lh(15.0) - lh(12.5)) / 2.0;
                let title = ui.fit(&title.to_uppercase(), &widgets::SECTION_LABEL, x - 16.0 - view_area().x);
                widgets::text(ui, view_area().x + 4.0, y, lh(12.5), &title, widgets::SECTION_LABEL, ink_2);
            }
        }
        let card = Rect::new(view_area().x, top + section.head(), view_area().w, section.height() - section.head());
        top = card.bottom() + SECTION_GAP;
        // Only as much of it as shows, its corners past the edges.
        let (from, to) = (card.y.max(view_area().y - 20.0), card.bottom().min(view_area().bottom() + 20.0));
        if from >= to {
            continue;
        }
        let part = Rect::new(card.x, from, card.w, to - from);
        ui.push(Step::Box { r: part, radius: 14.0, fill: surface, ring: None });
        for (i, entry) in section.rows.iter().enumerate() {
            let r = Rect::new(view_area().x, card.y + i as f32 * ROW_H, view_area().w, ROW_H);
            if r.bottom() <= view_area().y || r.y >= view_area().bottom() {
                continue;
            }
            let row = Row { r, card, number_w, border: i > 0 };
            match entry {
                Entry::Print(entry, n) => print_row(ui, s, entry, *n, &needs, &held, &row),
                Entry::Away(away) => away_row(ui, s, view, away, &row),
                Entry::Scheduled(scheduled) => scheduled_row(ui, s, scheduled, &row),
                Entry::Other(printer, print) => other_row(ui, s, printer, print, &Row { number_w: -12.0, ..row }),
            }
        }
        ui.push(Step::Box { r: part, radius: 14.0, fill: Color::TRANSPARENT, ring: Some(Ring::outset(line, 1.0)) });
    }
    scroll::clip(ui, view_area(), hits, RAIL);
}

/// Where a row goes.
struct Row {
    r: Rect,
    card: Rect,
    /// The numbers' width. A row without that column takes its gap back.
    number_w: f32,
    border: bool,
}

impl Row {
    /// Its line, and its picture, or an icon without one. Returns the row's middle and where its text starts.
    fn start(&self, ui: &mut Ui<Action>, picture: Option<&Rc<Image>>) -> (f32, f32) {
        let r = self.r;
        let (line, inset, ink_3) = (ui.theme.line, ui.theme.inset, ui.theme.ink_3);
        if self.border {
            let cut = corner_cut(self.card, r.y);
            let line_r = Rect::new(r.x + cut, r.y, r.w - 2.0 * cut, 1.0);
            ui.push(Step::Box { r: line_r, radius: 0.0, fill: line, ring: None });
        }
        let cy = r.center_y();
        let pic = Rect::new(r.x + 12.0 + self.number_w + 12.0, cy - 25.0, 50.0, 50.0);
        ui.push(Step::Box { r: pic, radius: 8.0, fill: inset, ring: None });
        match picture {
            Some(img) => {
                let x = (pic.center_x() - img.width as f32 / 2.0).round() as i32;
                let y = (pic.center_y() - img.height as f32 / 2.0).round() as i32;
                ui.push(Step::Image { image: img.clone(), x, y, clip: pic, radii: [0.0; 4], opacity: 1.0 });
            }
            None => {
                let (x, y) = (pic.center_x() - 9.0, cy - 9.0);
                ui.push(Step::Icon { icon: Icon::Layers, x, y, size: 18.0, color: ink_3 });
            }
        }
        (cy, pic.right() + 12.0)
    }

    fn number_x(&self) -> f32 {
        self.r.x + 12.0 + self.number_w / 2.0
    }
}

/// A row's button at its right edge. Returns where it starts.
fn row_button(ui: &mut Ui<Action>, row: &Row, icon: Icon, text: &str, action: Action, enabled: bool) -> f32 {
    let label = Label::new(text, 16.0).icon(icon, 17.0);
    let w = label.width(ui) + 8.0;
    let at = Rect::new(row.r.right() - 12.0 - w, row.r.center_y() - 23.0, w, 46.0);
    widgets::button(ui, at, ButtonKind::Plain, label, action, enabled);
    at.x
}

/// A copy on its way to a paired printer, and Take back.
fn away_row(ui: &mut Ui<Action>, s: &State, view: &QueueView, away: &Away, row: &Row) {
    let (ink, accent) = (ui.theme.ink, ui.theme.accent_ink);
    let (cy, tx) = row.start(ui, s.files.thumb(&away.print, LIST_THUMB));
    let back = queue_text::text(s.language(), "other.take_back", &[]);
    let enabled = s.printer.ready() && view.returning.as_ref() != Some(&away.take);
    let right = row_button(ui, row, Icon::Undo2, &back, act(QueueAct::TakeBack(away.take.clone())), enabled);
    let (top, room) = (text_top(cy), right - 12.0 - tx);
    let name = print_queue::print_name(&away.print, s.language());
    widgets::text_fit(ui, tx, top, lh(17.0), &name, TextStyle::new(17.0, BOLD), ink, room);
    let going = queue_text::text(s.language(), "other.going", &[("name", &away.name)]);
    widgets::text_fit(ui, tx, top + lh(17.0), lh(14.0), &going, TextStyle::new(14.0, 400), accent, room);
}

/// Another printer's print, with its filaments and Print here.
fn other_row(ui: &mut Ui<Action>, s: &State, printer: &Paired, print: &OtherPrint, row: &Row) {
    let ink_2 = ui.theme.ink_2;
    let (cy, tx) = row.start(ui, s.others.pictures.get(&picture_key(printer, print)));
    let here = queue_text::text(s.language(), "other.print_here", &[]);
    let action = act(QueueAct::PrintHere(printer.printer.id.clone(), print.id.clone()));
    let button = row_button(ui, row, Icon::Play, &here, action, true);
    let mut filaments: Vec<(String, Look)> = Vec::new();
    for tool in print.tools() {
        let held = print.filaments.get(&tool.tool).map(|f| f.look).unwrap_or_default();
        let filament = (tool.kind, held.or(tool.color.into()));
        if !filaments.contains(&filament) {
            filaments.push(filament);
        }
    }
    // With more than two only their colors have room.
    let named = filaments.len() <= 2;
    let more = filaments.len().saturating_sub(ROW_SLOTS);
    filaments.truncate(ROW_SLOTS);
    let mut x = button - 14.0;
    if more > 0 {
        let style = TextStyle::new(15.0, BOLD);
        x = widgets::text_right(ui, x, cy - lh(15.0) / 2.0, lh(15.0), &format!("+{more}"), style, ink_2) - 10.0;
    }
    for (kind, look) in filaments.into_iter().rev() {
        if named && !kind.is_empty() {
            let style = TextStyle::new(15.0, 500);
            x = widgets::text_right(ui, x, cy - lh(15.0) / 2.0, lh(15.0), &kind, style, ink_2) - 4.0;
        }
        widgets::spool_left(ui, (x - 13.0, cy), 24.0, look, true, false, None);
        x -= 26.0 + 10.0;
    }
    let right = x - 2.0;
    let top = text_top(cy);
    copies_name(ui, (tx, top), &print.file, &plate::beside(s, print.plate, print.copies), right - tx);
    let facts = facts(Some(&print.meta), s.language());
    widgets::text_fit(ui, tx, top + lh(17.0), lh(14.0), &facts, TextStyle::new(14.0, 400), ink_2, right - tx);
}

/// A print's name with its plate and copies, "cable_clip Plate 2 ×3".
fn copies_name(ui: &mut Ui<Action>, at: (f32, f32), file: &str, copies: &str, room: f32) {
    let (ink, ink_3) = (ui.theme.ink, ui.theme.ink_3);
    let style = TextStyle::new(17.0, BOLD);
    let copies_style = TextStyle::new(16.0, BOLD);
    let copies_w = if copies.is_empty() { 0.0 } else { 8.0 + ui.measure(copies, &copies_style) };
    let name = ui.fit(&format::display_name(file), &style, (room - copies_w).max(0.0));
    let runs = [(name.as_str(), style, ink, 0.0), (copies, copies_style, ink_3, 8.0)];
    widgets::text_runs(ui, at.0, baseline(at.1, lh(17.0), 17.0), &runs);
}

/// The name's line and the line under it start here, around the row's middle.
fn text_top(cy: f32) -> f32 {
    cy - (lh(17.0) + lh(14.0)) / 2.0
}

fn print_row(ui: &mut Ui<Action>, s: &State, e: &Queued, n: usize, needs: &QueueNeeds, held: &BoxState, row: &Row) {
    let t = ui.theme;
    let (ink_2, ink_3, warn, hover) = (t.ink_2, t.ink_3, t.warn, t.hover_2);
    let action = act(QueueAct::Open(e.id.clone()));
    if ui.is_pressed(&action) {
        ui.push(Step::Box { r: row.r.inset_xy(3.0, 3.0), radius: 10.0, fill: hover, ring: None });
    }
    let (cy, tx) = row.start(ui, s.files.thumb(&e.key(), LIST_THUMB));
    let style = TextStyle::new(17.0, BOLD);
    let number = n.to_string();
    let w = ui.measure(&number, &style);
    widgets::text(ui, row.number_x() - w / 2.0, cy - lh(17.0) / 2.0, lh(17.0), &number, style, ink_3);
    let chevron = row.r.right() - 12.0 - 20.0;
    ui.push(Step::Icon { icon: Icon::ChevronRight, x: chevron, y: cy - 10.0, size: 20.0, color: ink_3 });
    let right = slots(ui, s, e, held, chevron - 12.0, cy) - 12.0;

    let top = text_top(cy);
    copies_name(ui, (tx, top), &e.file, &plate::beside(s, e.plate, e.copies), right - tx);

    let facts = facts(s.queue_meta(&e.key()), s.language());
    let warning = warning(s, e, needs);
    let small = TextStyle::new(14.0, 400);
    let room = (right - tx).max(0.0);
    let top = top + lh(17.0);
    let lead = if facts.is_empty() || warning.is_empty() { "" } else { " · " };
    let whole = ui.measure(&facts, &small) + ui.measure(lead, &small) + ui.measure(&warning, &small);
    if warning.is_empty() || whole <= room {
        let facts = ui.fit(&facts, &small, room);
        let runs = [(facts.as_str(), small, ink_2, 0.0), (lead, small, ink_2, 0.0), (&warning, small, warn, 0.0)];
        widgets::text_runs(ui, tx, baseline(top, lh(14.0), 14.0), &runs);
    } else {
        // The warning matters more than the numbers, which the print's page has.
        widgets::text_fit(ui, tx, top, lh(14.0), &warning, small, warn, room);
    }
    ui.hit(row.r, action);
}

/// The print that starts, or joins the queue, at its time, with a cross that cancels its schedule, as VO UI's queue has.
fn scheduled_row(ui: &mut Ui<Action>, s: &State, scheduled: &schedule::Scheduled, row: &Row) {
    let t = ui.theme;
    let (ink, ink_2, ink_3) = (t.ink, t.ink_2, t.ink_3);
    let (cy, tx) = row.start(ui, s.files.thumb(&scheduled.file, LIST_THUMB));
    ui.push(Step::Icon { icon: Icon::Clock, x: row.number_x() - 8.0, y: cy - 8.0, size: 16.0, color: ink_3 });
    let cancel = Rect::new(row.r.right() - 12.0 - 48.0, cy - 23.0, 48.0, 46.0);
    let label = Label::new("", 17.0).icon(Icon::X, 19.0);
    widgets::button(ui, cancel, ButtonKind::Plain, label, Action::Schedule(ScheduleAct::Cancel), s.printer.ready());
    let (top, room) = (text_top(cy), cancel.x - 12.0 - tx);
    let name = format::display_name(&scheduled.file);
    widgets::text_fit(ui, tx, top, lh(17.0), &name, TextStyle::new(17.0, BOLD), ink, room);
    let time = schedule::when_text(scheduled.at, s.twelve_hour, s.language());
    let line = if scheduled.joins_queue {
        queue_text::text(s.language(), "scheduled", &[("time", &time)])
    } else {
        schedule::starts_text(scheduled.at, s.twelve_hour, s.language())
    };
    widgets::text_fit(ui, tx, top + lh(17.0), lh(14.0), &line, TextStyle::new(14.0, 400), ink_2, room);
}

/// One copy's time and grams, "38 min · 14 g".
fn facts(meta: Option<&FileMeta>, language: Language) -> String {
    let Some(meta) = meta else { return String::new() };
    let time = meta.estimated_time.map(|t| format::duration(t, language));
    let grams = meta.filament_weight_total.map(|g| format::weight(g, language));
    [time, grams].into_iter().flatten().collect::<Vec<_>>().join(" · ")
}

/// What a row says is wrong: the file or Use QIDI Box, a filament that isn't loaded, or a spool that may be too short.
fn warning(s: &State, e: &Queued, needs: &QueueNeeds) -> String {
    let language = s.language();
    if let Some(problem) = e.problem {
        return problem.text(language);
    }
    if let Some(tool) = e.missing.first() {
        return print_queue::missing_text(s, e, *tool, language);
    }
    let short = needs.entries.get(&e.id).and_then(|n| n.short.first());
    short.map_or(String::new(), |short| {
        queue_text::text(language, "short.row", &[("slot", &qbox::slot_label(short.slot))])
    })
}

/// The slots the print would start from, each once, or the filament that isn't loaded, ending at `right`. Returns where
/// they start.
fn slots(ui: &mut Ui<Action>, s: &State, e: &Queued, held: &BoxState, right: f32, cy: f32) -> f32 {
    let (ink, ink_2, warn) = (ui.theme.ink, ui.theme.ink_2, ui.theme.warn);
    // (its slot, or None for a missing filament, and its look).
    let mut cells: Vec<(Option<usize>, Look)> = Vec::new();
    for (tool, slot) in &e.slots {
        let queued = e.filaments.get(tool).map(|f| f.look).unwrap_or_default();
        let slot = slot.filter(|_| !e.missing.contains(tool));
        let look = slot.and_then(|slot| held.slot(slot)).map(|h| h.look).unwrap_or_default().or(queued);
        if slot.is_none() || !cells.iter().any(|(other, _)| *other == slot) {
            cells.push((slot, look));
        }
    }
    let style = TextStyle::new(15.0, BOLD);
    let more = cells.len().saturating_sub(ROW_SLOTS);
    let mut x = right;
    if more > 0 {
        cells.truncate(ROW_SLOTS);
        x = widgets::text_right(ui, x, cy - lh(15.0) / 2.0, lh(15.0), &format!("+{more}"), style, ink_2) - 10.0;
    }
    for (slot, look) in cells.into_iter().rev() {
        match slot {
            Some(slot) => {
                let label = if slot == EXTERNAL_SLOT { ui.tr("External").to_string() } else { qbox::slot_label(slot) };
                x = widgets::text_right(ui, x, cy - lh(15.0) / 2.0, lh(15.0), &label, style, ink) - 4.0;
            }
            None => {
                x -= 16.0;
                ui.push(Step::Icon { icon: Icon::TriangleAlert, x, y: cy - 8.0, size: 16.0, color: warn });
                x -= 5.0;
            }
        }
        let left = slot.and_then(|slot| s.slot_left(slot));
        widgets::spool_left(ui, (x - 13.0, cy), 24.0, look, true, false, left);
        x -= 26.0 + 10.0;
    }
    x + 10.0
}

// ---- a queued print's page -----------------------------------------------------------------------------------------------

pub fn draw_item(ui: &mut Ui<Action>, s: &State, item: &Item, shown: &Shown) {
    let (left, right) = content().split_left(220.0, GAP);
    let enabled = s.connected && s.printer.ready() && !item.removing;
    item_card(ui, s, &shown.entry, enabled, left);
    let mark = ui.mark();
    let scroll = item.scroll.max(0.0);
    let height = item_column(ui, s, shown, enabled, right, scroll);
    let most = scroll::overflow(height, right.h);
    item.most.set(most);
    if scroll > most {
        ui.rewind(mark);
        item_column(ui, s, shown, enabled, right, most);
    }
    scroll::clip(ui, right, mark.1, right.x - GAP / 2.0);
}

/// The picture, one copy's time and grams, and Remove.
fn item_card(ui: &mut Ui<Action>, s: &State, e: &Queued, enabled: bool, r: Rect) {
    widgets::card(ui, r);
    let inner = r.inset(12.0);
    let pic = Rect::new(inner.x, inner.y, inner.w, 150.0);
    print_setup::picture(ui, s, &e.key(), pic);
    let meta = s.queue_meta(&e.key());
    let dash = || "—".to_string();
    let time = meta.and_then(|m| m.estimated_time).map(|t| format::duration(t, s.language())).unwrap_or_else(dash);
    let grams =
        meta.and_then(|m| m.filament_weight_total).map(|g| format::weight(g, s.language())).unwrap_or_else(dash);
    let stats = [(ui.tr("Time"), time), (ui.tr("Filament"), grams)];
    print_setup::file_stats(ui, inner.x, pic.bottom() + 12.0, inner.w, &stats);
    let remove = Rect::new(inner.x, inner.bottom() - 52.0, inner.w, 52.0);
    let label = Label::new(ui.tr("Remove"), 17.0).icon(Icon::Trash, 18.0);
    widgets::button(ui, remove, ButtonKind::Danger, label, act(QueueAct::Remove), enabled);
}

/// The right column, scrolled by `scroll`. Returns its height.
fn item_column(ui: &mut Ui<Action>, s: &State, shown: &Shown, enabled: bool, r: Rect, scroll: f32) -> f32 {
    let e = &shown.entry;
    let language = s.language();
    let mut y = r.y - scroll;
    y += steps_card(ui, s, shown, enabled, Rect::new(r.x, y, r.w, 0.0)) + GAP;
    // What keeps it from starting stands over the slots that put it right.
    let mut stops: Vec<String> = e.problem.map(|p| p.text(language)).into_iter().collect();
    if e.problem.is_none() {
        stops.extend(e.missing.iter().map(|tool| print_queue::missing_text(s, e, *tool, language)));
    }
    for text in stops {
        y += print_setup::note(ui, r.x, y, r.w, &text, Tone::Warn, true) + GAP;
    }
    let held = qbox::derive(&s.printer);
    let meta = s.queue_meta(&e.key()).filter(|_| e.problem != Some(Problem::FileMissing));
    if let Some(meta) = meta {
        y += print_setup::nozzle_note(ui, s, meta, Rect::new(r.x, y, r.w, 0.0));
    }
    if let Some(meta) = meta.filter(|_| held.box_count > 0) {
        let (tools, _) = file_tools(meta);
        let card = SourceCard {
            tools: &tools,
            mapping: &chosen(e),
            qbox: &held,
            use_box: qbox::box_enabled(&s.printer),
            offers_external: !e.slots.is_empty(),
            other: None,
            enabled,
            title: None,
            notes: Vec::new(),
            slot: |tool, slot| act(QueueAct::Slot(tool, slot)),
            external: act(QueueAct::External),
        };
        y += print_setup::box_card(ui, s, &card, Rect::new(r.x, y, r.w, 0.0)) + GAP;
    }
    for text in short_texts(s, e) {
        y += print_setup::note(ui, r.x, y, r.w, &text, Tone::Warn, true) + GAP;
    }
    y - GAP - (r.y - scroll)
}

/// The warnings for its short spools, for the copies and slots the page shows.
fn short_texts(s: &State, e: &Queued) -> Vec<String> {
    let queue: Queue = print_queue::queue(&s.printer).unwrap_or_default();
    let at = Place::Of(e.id.clone());
    let draft = Draft { meta: s.queue_meta(&e.key()), slots: e.slots.clone(), copies: e.copies, at };
    let needs = print_queue::queue_needs(s, &queue, |file| s.queue_meta(file), Some(&draft)).draft.unwrap_or_default();
    needs.short.iter().map(|short| print_queue::short_text(short, e.copies, s.language())).collect()
}

/// "2 of 3".
fn place_text(place: usize, count: usize, language: Language) -> String {
    let text = i18n::text(language, "{place} of {count}");
    text.replace("{place}", &(place + 1).to_string()).replace("{count}", &count.to_string())
}

/// Place in queue, while there is another place, and Copies. Returns the card's height.
fn steps_card(ui: &mut Ui<Action>, s: &State, shown: &Shown, enabled: bool, r: Rect) -> f32 {
    let line = ui.theme.line;
    let language = s.language();
    let places = shown.count > 1;
    let h = STEP_ROW * if places { 2.0 } else { 1.0 };
    widgets::card(ui, Rect::new(r.x, r.y, r.w, h));
    let mut row = Rect::new(r.x, r.y, r.w, STEP_ROW);
    if places {
        let label = ui.tr("Place in queue");
        let value = place_text(shown.place, shown.count, language);
        let earlier = (Icon::ArrowUp, act(QueueAct::Place(true)), enabled && shown.place > 0);
        let later = (Icon::ArrowDown, act(QueueAct::Place(false)), enabled && shown.place + 1 < shown.count);
        step_row(ui, row, label, &value, earlier, later);
        row.y += STEP_ROW;
        ui.push(Step::Box { r: Rect::new(r.x, row.y, r.w, 1.0), radius: 0.0, fill: line, ring: None });
    }
    let copies = shown.entry.copies;
    let fewer = (Icon::Minus, act(QueueAct::Copies(false)), enabled && copies > 1);
    let more = (Icon::Plus, act(QueueAct::Copies(true)), enabled && copies < MAX_COPIES);
    step_row(ui, row, &queue_text::text(language, "copies", &[]), &copies.to_string(), fewer, more);
    h
}

/// A label, and at the right a value between two buttons that change it.
fn step_row(
    ui: &mut Ui<Action>,
    r: Rect,
    label: &str,
    value: &str,
    before: (Icon, Action, bool),
    after: (Icon, Action, bool),
) {
    let (ink, inset) = (ui.theme.ink, ui.theme.inset);
    let cy = r.center_y();
    let (w, h) = STEP_BUTTON;
    let after_r = Rect::new(r.right() - 12.0 - w, cy - h / 2.0, w, h);
    let field = Rect::new(after_r.x - 8.0 - STEP_FIELD, after_r.y, STEP_FIELD, h);
    let before_r = Rect::new(field.x - 8.0 - w, after_r.y, w, h);
    for (b, (icon, action, can)) in [(before_r, before), (after_r, after)] {
        widgets::button(ui, b, ButtonKind::Plain, Label::new("", 21.0).icon(icon, 20.0), action, can);
    }
    ui.push(Step::Box { r: field, radius: 12.0, fill: inset, ring: None });
    let style = TextStyle::new(19.0, BOLD);
    let value = ui.fit(value, &style, field.w - 8.0);
    let vw = ui.measure(&value, &style);
    widgets::text(ui, field.center_x() - vw / 2.0, cy - lh(19.0) / 2.0, lh(19.0), &value, style, ink);
    let x = r.x + 12.0;
    let label_style = TextStyle::new(17.0, BOLD);
    widgets::text_fit(ui, x, cy - lh(17.0) / 2.0, lh(17.0), label, label_style, ink, before_r.x - 12.0 - x);
}

/// `view.queue` of a fixture: `{"item": "<id>", "from": "home", "copies": 4, "removing": true, "scroll": 40}`, or with
/// only `scroll` the list's. `copies` is a number tapped and not reported yet. `take_sent` is while a take is being
/// stopped or closed.
pub fn from_fixture(v: &serde_json::Value) -> QueueView {
    let scroll = v["scroll"].as_f64().unwrap_or(0.0) as f32;
    let take_sent = v["take_sent"] == true;
    let Some(id) = v["item"].as_str() else { return QueueView { scroll, take_sent, ..QueueView::default() } };
    let from = if v["from"] == "home" { Tab::Home } else { Tab::Files };
    let copies = v["copies"].as_u64().map(|n| Tapped { value: n as u32, due: None, sent: Some(Instant::now()) });
    let item = Item { copies, removing: v["removing"] == true, scroll, ..Item::new(id, from) };
    QueueView { item: Some(item), ..QueueView::default() }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::gfx::color::Theme;
    use crate::gfx::text::Fonts;
    use std::path::Path;

    fn load(name: &str) -> (State, View) {
        crate::fixture::load(&Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures").join(name)).unwrap()
    }

    /// The texts drawn, joined, and what can be touched.
    fn drawn(s: &State, draw: impl FnOnce(&mut Ui<Action>)) -> (String, Vec<Action>) {
        let (fonts, theme) = (Fonts::new(), Theme::dark(None));
        let mut ui: Ui<Action> = Ui::new(&fonts, &theme, None).language(s.language());
        draw(&mut ui);
        let frame = ui.finish();
        let texts: Vec<String> = frame
            .items
            .into_iter()
            .filter_map(|item| match item.step {
                Step::Text { text, .. } => Some(text),
                _ => None,
            })
            .collect();
        (texts.join("|"), frame.hits.into_iter().map(|(_, a)| a).collect())
    }

    fn page(name: &str) -> (String, Vec<Action>) {
        let (s, v) = load(name);
        let shown = shown(&s, &v).unwrap();
        drawn(&s, |ui| draw_item(ui, &s, v.queue.item.as_ref().unwrap(), &shown))
    }

    #[test]
    fn a_row_opens_its_print_and_says_what_is_short() {
        let (s, v) = load("queue.json");
        let (text, hits) = drawn(&s, |ui| draw(ui, &s, &v.queue));
        assert_eq!(hits, ["a1", "b2", "c3"].map(|id| act(QueueAct::Open(id.into()))));
        for want in ["5 prints · 7 h 52 m", "cable_clip|×3", "38 min · 14 g", "41 g| · |1C may run out"] {
            assert!(text.contains(want), "{want:?} in {text}");
        }
        let (s, v) = load("queue-empty.json");
        let (text, hits) = drawn(&s, |ui| draw(ui, &s, &v.queue));
        assert_eq!((text.as_str(), hits.len()), ("No prints in the queue.", 0));
    }

    #[test]
    fn a_copy_being_taken_keeps_its_place_and_can_only_be_taken_back() {
        let (mut s, mut v) = load("queue-away.json");
        let back = act(QueueAct::TakeBack("7d1e".into()));
        let (text, hits) = drawn(&s, |ui| draw(ui, &s, &v.queue));
        assert_eq!(hits, [back.clone(), act(QueueAct::Open("b2".into())), act(QueueAct::Open("c3".into()))]);
        assert!(text.contains("Going to Garage Max 4") && text.contains("4 prints"), "it isn't counted: {text}");
        v.queue.returning = Some("7d1e".into());
        assert!(!drawn(&s, |ui| draw(ui, &s, &v.queue)).1.contains(&back), "on its way");
        // The last place, and a queue that has got shorter since.
        s.printer.merge(&serde_json::json!({"vo_print_queue": {"away": [
            {"take": "t", "file": "a.gcode", "name": "Garage", "place": 9}
        ]}}));
        let (_, hits) = drawn(&s, |ui| draw(ui, &s, &v.queue));
        assert_eq!(hits.last(), Some(&act(QueueAct::TakeBack("t".into()))));
    }

    #[test]
    fn each_other_printer_has_a_section_while_this_one_is_free() {
        let here =
            |hits: &[Action]| hits.iter().filter(|a| matches!(a, Action::Queue(QueueAct::PrintHere(..)))).count();
        let (mut s, v) = load("queue-others-only.json");
        let (text, hits) = drawn(&s, |ui| draw(ui, &s, &v.queue));
        assert_eq!(here(&hits), 3);
        for want in ["GARAGE MAX 4", "Printing 42%", "WORKSHOP", "Paused 80%", "cable_clip|×2", "4 h 12 m · 38 g"] {
            assert!(text.contains(want), "{want:?} in {text}");
        }
        assert!(!text.contains("THIS PRINTER"), "it has none of its own");
        // One goes off.
        s.peers.as_mut().unwrap().printers[1].online = false;
        assert_eq!(here(&drawn(&s, |ui| draw(ui, &s, &v.queue)).1), 2);
        s.printer.merge(&serde_json::json!({"print_stats": {"state": "printing"}}));
        let (text, hits) = drawn(&s, |ui| draw(ui, &s, &v.queue));
        assert_eq!((text.as_str(), hits.len()), ("No prints in the queue.", 0));

        let (s, v) = load("queue-others.json");
        let (text, _) = drawn(&s, |ui| draw(ui, &s, &v.queue));
        assert!(text.contains("THIS PRINTER") && text.find("headphone_stand") < text.find("GARAGE"), "{text}");
        assert!(max_scroll(&s) > 0.0);
        let end = QueueView { scroll: max_scroll(&s), ..QueueView::default() };
        assert_eq!(visible_others(&s, &end).len(), 3);
    }

    #[test]
    fn a_scheduled_print_is_last_and_can_be_cancelled() {
        let (mut s, _) = load("queue-warnings.json");
        let view = QueueView { scroll: max_scroll(&s), ..QueueView::default() };
        let (text, hits) = drawn(&s, |ui| draw(ui, &s, &view));
        assert!(text.contains(", then first in the queue"), "{text}");
        assert_eq!(hits.last(), Some(&Action::Schedule(ScheduleAct::Cancel)));
        assert!(visible_files(&s, &view).contains(&"cable_clip_x8.gcode".to_string()));
        // Nothing has printed since it was scheduled, so it still starts by itself.
        s.printer.merge(&serde_json::json!({"vo_print_schedule": {"joins_queue": false}}));
        let (text, _) = drawn(&s, |ui| draw(ui, &s, &view));
        assert!(text.contains("|Starts ") && !text.contains("first in the queue"), "{text}");
    }

    #[test]
    fn a_slot_without_its_filament_isnt_chosen() {
        let (s, v) = load("queue-item-missing.json");
        assert_eq!(chosen(&shown(&s, &v).unwrap().entry), BTreeMap::from([(0, 1)]));
        let (s, v) = load("queue-item-changed.json");
        assert!(chosen(&shown(&s, &v).unwrap().entry).is_empty(), "a file uploaded again may need others");
    }

    #[test]
    fn the_page_warns_for_the_copies_it_shows() {
        let (mut s, mut v) = load("queue-item.json");
        let texts = |s: &State, v: &View| short_texts(s, &shown(s, v).unwrap().entry);
        assert_eq!(texts(&s, &v), ["3 copies need 42 g. 1A has 31 g left, enough for 2."]);
        let copies = Tapped { value: 2, due: Some(Instant::now()), sent: None };
        v.queue.item.as_mut().unwrap().copies = Some(copies);
        assert!(texts(&s, &v).is_empty(), "as the number changes");
        s.printer.merge(&serde_json::json!({"vo_print_queue": {"entries": []}}));
        assert!(shown(&s, &v).is_none());
    }

    #[test]
    fn a_print_for_another_nozzle_size_says_so() {
        let (text, hits) = page("queue-item-nozzle.json");
        assert!(text.contains("This file is for a 0.6 mm nozzle"), "{text}");
        assert!(hits.contains(&Action::Hotend(crate::screens::hotend::Act::Open(0.6))));
        assert!(!page("queue-item.json").0.contains("mm nozzle"));
    }

    #[test]
    fn only_what_applies_can_be_touched() {
        let place = |hits: &[Action], earlier| hits.contains(&act(QueueAct::Place(earlier)));
        let (text, hits) = page("queue-item.json");
        assert!(text.contains("2 of 3") && place(&hits, true) && place(&hits, false));
        let (text, hits) = page("queue-item-missing.json");
        assert!(text.contains("1D is empty. Needs Polymaker PETG."), "{text}");
        assert!(!place(&hits, true) && place(&hits, false), "first already");
        assert!(!hits.contains(&act(QueueAct::Copies(false))) && hits.contains(&act(QueueAct::Copies(true))));
        let (text, hits) = page("queue-item-changed.json");
        assert!(!text.contains("Place in queue") && !place(&hits, false), "the only print");
        let (_, hits) = page("queue-item-box-off.json");
        assert!(hits.contains(&act(QueueAct::External)));
        assert!(!hits.iter().any(|a| matches!(a, Action::Queue(QueueAct::Slot(..)))));
        let (text, hits) = page("queue-item-gone.json");
        assert!(text.contains("The file was deleted.") && hits.is_empty(), "Remove was sent: {hits:?}");
    }
}
