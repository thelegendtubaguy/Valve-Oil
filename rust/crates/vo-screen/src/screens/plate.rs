//! The question whether the build plate is clear before a queued print, its backup page, and the wait for the last
//! print's timelapse (mockups `queue-plate`, `queue-plate-*`, and `queue-backup`), with Home's next print between
//! prints and while one runs (`queue-home` and `queue-home-printing`). VO UI asks the same
//! (`components/queue/NextPrint.tsx`).
//!
//! The question comes when a print ends with prints queued, and stays until it's answered on either UI, another print
//! starts, or Not now, which keeps it closed here until another print ends. Home's next print then opens it again. An
//! interrupted print that can be resumed and a running dry have Home first.

use super::frame::{content, Bar, RAIL};
use super::home::ScheduleAct;
use super::other_queues::HOME_PICTURE;
use super::print_flow::{self, finished};
use super::printing;
use super::qbox::backup_source;
use super::queue::QueueAct;
use super::{scroll, Action};
use crate::data::format;
use crate::data::i18n::Language;
use crate::data::job::{split_key, Job, JobState};
use crate::data::other_queues;
use crate::data::print_queue::{self, missing_text, queue_needs, short_text, Problem, Queue, Queued, LAST};
use crate::data::printer::Klippy;
use crate::data::qbox::{self, slot_label, BoxState, EXTERNAL_SLOT};
use crate::data::queue_text;
use crate::data::schedule;
use crate::data::spool_library::count;
use crate::data::spool_needs::Needs;
use crate::data::state::State;
use crate::data::{bed_dry, box_model, power_loss};
use crate::gfx::color::Look;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::image::Image;
use crate::gfx::text::{baseline, TextStyle};
use crate::ui::frame::Ui;
use crate::ui::step::Step;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, CONTROL, REGULAR, SEMIBOLD};
use serde_json::Value;
use std::rc::Rc;
use std::time::Instant;

const GAP: f32 = 12.0;
/// The column of the print that ended.
const COLUMN: f32 = 232.0;
/// The next print's picture in the question and on Home, the waiting print's, the strip's under the temperatures, and
/// the last print's when Home doesn't hold it already.
const NEXT_PICTURE: u32 = 108;
const WAITING_PICTURE: u32 = 88;
const STRIP_PICTURE: u32 = 42;
const LAST_PICTURE: u32 = crate::data::thumbs::SIZE as u32;
/// The strip under the temperatures.
pub const STRIP: f32 = 62.0;
/// The backup page's rows.
const BACKUP_ROW: f32 = 72.0;

/// A touch on the question, or on Home's next print, which opens it.
#[derive(Clone, Debug, PartialEq)]
pub enum PlateAct {
    /// Ask again, from Home's next print.
    Ask,
    NotNow,
    /// The plate is clear: start this entry, or [`LAST`] again.
    Start(String),
    /// Choose a backup for this slot.
    Backup(usize),
    /// This slot's backup is the other one.
    UseBackup(usize, usize),
    /// Back to the question from the backup page.
    Back,
    /// Start the waiting print without the video.
    SkipVideo,
    /// Don't start the waiting print.
    StopWaiting,
}

impl From<PlateAct> for Action {
    fn from(a: PlateAct) -> Action {
        Action::Plate(a)
    }
}

/// An answer on its way.
#[derive(Clone, Debug, PartialEq)]
pub enum Sent {
    /// A start, until the printer reports a print or a wait. `answered` is when it said yes.
    Start {
        id: String,
        answered: Option<Instant>,
    },
    /// Start without the video, until the print starts.
    Skip,
    Stop,
}

/// What the operator did with the question here.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct PlateView {
    /// Not now, for the print that ended, by its job's ID in history.
    pub put_off: Option<String>,
    /// Opened from Home's next print.
    pub asked: bool,
    /// The slot whose backup is being chosen.
    pub backup: Option<usize>,
    /// How far the backup page is scrolled, and how far it was when the finger went down.
    pub scroll: f32,
    pub drag_from: f32,
    pub sent: Option<Sent>,
}

impl PlateView {
    /// Whether the question was put off for the print that ended last.
    fn is_put_off(&self, s: &State) -> bool {
        self.put_off.as_ref().is_some_and(|id| s.last_job.as_ref().is_none_or(|job| job.job_id == *id))
    }

    fn starting(&self, id: &str) -> bool {
        matches!(&self.sent, Some(Sent::Start { id: sent, .. }) if sent == id)
    }
}

/// What Home shows of the question.
#[derive(Clone, Debug, PartialEq)]
pub enum Page {
    Ask,
    /// Choosing a slot's backup.
    Backup(usize),
    /// The confirmed print waits for the last one's timelapse.
    Video,
}

/// The queue while it has prints.
pub fn waiting_prints(s: &State) -> Option<Queue> {
    print_queue::queue(&s.printer).filter(|q| !q.entries.is_empty())
}

/// The question's page Home shows now, if any.
pub fn page(s: &State, view: &PlateView, job: &Job) -> Option<Page> {
    let p = &s.printer;
    let busy = job.state.active() || p.text("print_stats", "state") == "extracting";
    if !s.connected || p.klippy != Klippy::Ready || busy {
        return None;
    }
    let queue = print_queue::queue(p)?;
    if queue.waiting.is_some() {
        return Some(Page::Video);
    }
    let ended = print_flow::file_loaded(job) && !view.is_put_off(s);
    let home_first = bed_dry::running(p).is_some() || power_loss::shown(s).is_some();
    if queue.entries.is_empty() || home_first || !(ended || view.asked) {
        return None;
    }
    let backup = view.backup.filter(|slot| backup_source(p, *slot).is_some() && need(s, &queue, *slot).is_some());
    Some(backup.map_or(Page::Ask, Page::Backup))
}

/// Home comes in place of the finished print: prints are queued, or the question about it was closed here.
pub fn closed(s: &State, view: &PlateView) -> bool {
    view.is_put_off(s) || waiting_prints(s).is_some()
}

/// The prints that can be started now, as the question and Home's next print offer them.
pub fn offers(queue: &Queue, id: &str) -> bool {
    if id == LAST {
        return queue.last.as_ref().is_some_and(Queued::can_start);
    }
    queue.entry(id).is_some_and(Queued::can_start)
}

/// The pictures Home needs for the queue now, besides the last print's, which it holds anyway.
pub fn pictures(s: &State) -> Vec<(String, u32)> {
    let Some(queue) = print_queue::queue(&s.printer) else { return Vec::new() };
    let next = queue.entries.first().map(Queued::key);
    if s.printer.job_active() {
        return next.map(|file| (file, STRIP_PICTURE)).into_iter().collect();
    }
    // The last print's, beside what another printer has queued.
    if let Some(job) = s.last_job.as_ref().filter(|_| next.is_none() && !other_queues::offered(s).is_empty()) {
        return vec![(job.filename.clone(), HOME_PICTURE)];
    }
    let held = |file: &str| {
        s.printer.text("print_stats", "filename") == file || s.last_job.as_ref().is_some_and(|job| job.filename == file)
    };
    let last = queue.last.filter(|last| next.is_some() && !held(&last.file)).map(|last| last.key());
    let waiting = queue.waiting.map(|file| (file, WAITING_PICTURE));
    let next = next.map(|file| (file, NEXT_PICTURE));
    waiting.into_iter().chain(next).chain(last.map(|file| (file, LAST_PICTURE))).collect()
}

/// The top bar over the question: how the last print ended, the backup page's title, or the timelapse.
pub fn bar(s: &State, job: &Job, page: &Page) -> Bar {
    let language = s.language();
    match page {
        Page::Ask if print_flow::file_loaded(job) => Bar { status: print_flow::ended_status(s, job), ..Bar::default() },
        Page::Ask => Bar { status: super::status_line(s), ..Bar::default() },
        Page::Backup(slot) => {
            let title = queue_text::text(language, "backup.title", &[("slot", &slot_label(*slot))]);
            Bar { back: Some((title, PlateAct::Back.into())), ..Bar::default() }
        }
        Page::Video => Bar { status: queue_text::text(language, "video.title", &[]), ..Bar::default() },
    }
}

pub fn draw(ui: &mut Ui<Action>, s: &State, view: &PlateView, job: &Job, page: &Page) {
    let Some(queue) = print_queue::queue(&s.printer) else { return };
    match page {
        Page::Ask => ask(ui, s, view, job, &queue),
        Page::Backup(slot) => backups(ui, s, view, &queue, *slot),
        Page::Video => video(ui, s, view, &queue),
    }
}

// ---- parts -------------------------------------------------------------------------------------------------------------

/// A picture in the middle of its inset box, by its print's [`print_key`].
pub(super) fn picture(ui: &mut Ui<Action>, s: &State, r: Rect, key: &str, size: u32) {
    let inset = ui.theme.inset;
    ui.push(Step::Box { r, radius: 12.0, fill: inset, ring: None });
    let own = s.queue_pictures.get(&(key.to_string(), size));
    let image = own.or_else(|| s.thumbs.get(split_key(key).0).filter(|_| size == LAST_PICTURE).map(|t| &t.image));
    image_in(ui, r, image);
}

/// A picture in the middle of `r`, whose box is drawn.
pub(super) fn image_in(ui: &mut Ui<Action>, r: Rect, image: Option<&Rc<Image>>) {
    let Some(image) = image else { return };
    let x = (r.center_x() - image.width as f32 / 2.0).round() as i32;
    let y = (r.center_y() - image.height as f32 / 2.0).round() as i32;
    ui.push(Step::Image { image: image.clone(), x, y, clip: r, radii: [12.0; 4], opacity: 1.0 });
}

/// A print's name with its plate and copies, "headphone_stand Plate 2 ×3".
fn name(ui: &mut Ui<Action>, s: &State, at: (f32, f32), entry: &Queued, size: f32, width: f32) {
    let (ink, ink_3) = (ui.theme.ink, ui.theme.ink_3);
    let style = TextStyle::new(size, BOLD);
    let copies = beside(s, entry.plate, entry.copies);
    let count = TextStyle::new(size - 3.0, BOLD);
    let taken = if copies.is_empty() { 0.0 } else { ui.measure(&copies, &count) + 8.0 };
    let name = ui.fit(&format::display_name(&entry.file), &style, width - taken);
    let base = baseline(at.1, lh(size), size);
    widgets::text_runs(ui, at.0, base, &[(&name, style, ink, 0.0), (&copies, count, ink_3, 8.0)]);
}

/// What stands beside a print's name, where a long name can't push it out: its plate and copies.
pub(super) fn beside(s: &State, plate: Option<u64>, copies: u32) -> String {
    let plate = plate.map(|plate| print_queue::plate_label(&plate.to_string(), s.language()));
    let copies = (copies > 1).then(|| format!("×{copies}"));
    plate.into_iter().chain(copies).collect::<Vec<_>>().join(" ")
}

/// One copy's time and grams, as far as the file says.
fn facts(s: &State, file: &str) -> String {
    let Some(meta) = s.queue_meta(file) else { return String::new() };
    let time = meta.estimated_time.filter(|t| *t > 0.0).map(|t| format::duration(t, s.language()));
    let grams = meta.filament_weight_total.map(|g| format::weight(g, s.language()));
    [time, grams].into_iter().flatten().collect::<Vec<_>>().join(" · ")
}

/// "Done at 19:18", when it starts now.
fn done_at(s: &State, file: &str) -> Option<String> {
    let time = s.queue_meta(file)?.estimated_time.filter(|t| *t > 0.0)?;
    let at = format::clock(s.now + time, s.twelve_hour, s.language());
    let text = queue_text::text(s.language(), "done_at", &[("time", &at)]);
    // It stands alone here, and after a comma or a dot in VO UI.
    let mut chars = text.chars();
    Some(chars.next().map_or(String::new(), |first| first.to_uppercase().chain(chars).collect()))
}

/// "5 in queue", every copy counted.
fn in_queue(queue: &Queue, language: Language) -> String {
    let prints = queue.entries.iter().map(|e| e.copies as u64).sum();
    queue_text::plural(language, "count", prints, &[])
}

/// "Yes, start cable_clip instead", its name cut short where the whole doesn't fit two lines of `width`.
fn start_named(ui: &Ui<Action>, s: &State, print: &Queued, style: &TextStyle, width: f32) -> String {
    let say = |name: &str| queue_text::text(s.language(), "plate.start_named", &[("name", name)]);
    let room = ((2.0 * width - ui.measure(&say(""), style)) * 0.8).min(width);
    say(&ui.fit(&print.name(s.language()), style, room))
}

/// A button in one line, or without that room in two of smaller text, before any of it is cut off. The icon goes first
/// when the words are still too long.
pub(super) fn answer(
    ui: &mut Ui<Action>,
    r: Rect,
    kind: ButtonKind,
    (icon, icon_size): (Icon, f32),
    text: &str,
    size: f32,
    action: Action,
    enabled: bool,
) {
    let label = Label::new(text, size).icon(icon, icon_size);
    if label.width(ui) <= r.w {
        return widgets::button(ui, r, kind, label, action, enabled);
    }
    let small = TextStyle::new((size - 2.0).max(14.0), CONTROL);
    let mut iconed = true;
    let mut lines = widgets::wrap(ui, text, &small, r.w - 24.0 - icon_size - 8.0, 3);
    if lines.len() > 2 {
        iconed = false;
        lines = widgets::wrap(ui, text, &small, r.w - 16.0, 2);
    }
    widgets::button(ui, r, kind, Label::new("", size), action, enabled);
    let ink = match kind {
        ButtonKind::Primary => ui.theme.on_accent,
        _ => ui.theme.ink,
    };
    let ink = if enabled { ink } else { ink.with_alpha(0.45) };
    let line = small.size * 1.25;
    let widths: Vec<f32> = lines.iter().map(|l| ui.measure(l, &small)).collect();
    let widest = widths.iter().copied().fold(0.0, f32::max);
    let lead = if iconed { icon_size + 8.0 } else { 0.0 };
    let x = r.center_x() - (lead + widest) / 2.0;
    if iconed {
        ui.push(Step::Icon { icon, x, y: r.center_y() - icon_size / 2.0, size: icon_size, color: ink });
    }
    let mut y = r.center_y() - lines.len() as f32 * line / 2.0;
    for (text, w) in lines.iter().zip(widths) {
        widgets::text(ui, x + lead + (widest - w) / 2.0, y, line, text, small, ink);
        y += line;
    }
}

/// An answer's icon, or the spinner while it's on its way.
fn sending(view: &PlateView, id: &str, icon: Icon) -> Icon {
    if view.starting(id) {
        Icon::LoaderCircle
    } else {
        icon
    }
}

/// Whether an answer can be given: the printer is there, and none is on its way.
fn free(s: &State, view: &PlateView) -> bool {
    s.connected && s.printer.ready() && view.sent.is_none()
}

/// A slot a print starts from, and its filament.
#[derive(Clone)]
struct Source {
    slot: usize,
    look: Look,
    name: String,
}

impl Source {
    fn label(&self, ui: &Ui<Action>) -> String {
        if self.slot == EXTERNAL_SLOT {
            ui.tr("External").to_string()
        } else {
            slot_label(self.slot)
        }
    }

    fn spool(&self, ui: &mut Ui<Action>, s: &State, at: (f32, f32), size: f32) {
        widgets::spool_left(ui, at, size, self.look, true, false, s.slot_left(self.slot));
    }
}

/// The slots of the filaments that are there, each once.
fn sources(entry: &Queued, held: &BoxState, language: Language) -> Vec<Source> {
    let mut out: Vec<Source> = Vec::new();
    for (tool, slot) in &entry.slots {
        let Some(slot) = slot.filter(|_| !entry.missing.contains(tool)) else { continue };
        if out.iter().any(|source| source.slot == slot) {
            continue;
        }
        let queued = entry.filaments.get(tool);
        let now = held.slot(slot).filter(|h| h.present);
        out.push(Source {
            slot,
            look: now.map(|h| h.look).unwrap_or_default().or(queued.map(|f| f.look).unwrap_or_default()),
            name: now
                .and_then(|h| box_model::filament_name(h, language))
                .or(queued.map(|f| f.label()))
                .unwrap_or_default(),
        });
    }
    out
}

/// Why a print can't start as it is, and whether choosing its slots puts that right. None for one that can.
fn cant_start(s: &State, entry: &Queued) -> Option<(Vec<String>, bool)> {
    let language = s.language();
    if let Some(problem) = entry.problem {
        return Some((vec![problem.text(language)], problem != Problem::FileMissing));
    }
    let mut texts: Vec<String> = Vec::new();
    for tool in &entry.missing {
        let text = missing_text(s, entry, *tool, language);
        if !texts.contains(&text) {
            texts.push(text);
        }
    }
    (!texts.is_empty()).then_some((texts, true))
}

/// "Choose slot", or "Choose slots" where there may be more than one.
fn choose_text(entry: &Queued, language: Language) -> String {
    let one = entry.problem.is_none() && entry.missing.len() == 1;
    queue_text::text(language, if one { "missing.choose_slot" } else { "missing.choose_slots" }, &[])
}

/// What the next print is short of, and which slots take over from its own, once it can start.
fn next_needs(s: &State, queue: &Queue, entry: &Queued) -> Needs {
    if !entry.can_start() {
        return Needs::default();
    }
    let mut needs =
        queue_needs(s, queue, |file| s.queue_meta(file), None).entries.remove(&entry.id).unwrap_or_default();
    // A warning that counts the backup says more than that it takes over.
    let short: Vec<usize> = needs.short.iter().map(|need| need.slot).collect();
    needs.takeovers.retain(|to| !short.contains(&to.slot));
    needs
}

/// The grams the next print needs of a slot that may run out.
fn need(s: &State, queue: &Queue, slot: usize) -> Option<f64> {
    let needs = next_needs(s, queue, queue.entries.first()?);
    let short = needs.short.iter().find(|need| need.slot == slot).map(|need| need.need);
    short.or_else(|| needs.takeovers.iter().find(|to| to.slot == slot).map(|to| to.need))
}

// ---- the question ------------------------------------------------------------------------------------------------------

fn ask(ui: &mut Ui<Action>, s: &State, view: &PlateView, job: &Job, queue: &Queue) {
    let (head, body) = content().split_top(48.0, GAP);
    let ink = ui.theme.ink;
    let text = |key: &str| queue_text::text(s.language(), key, &[]);
    let not_now = text("plate.not_now");
    let label = Label::new(&not_now, 17.0);
    let w = (label.width(ui) + 16.0).max(112.0);
    let button = Rect::new(head.right() - w, head.y, w, head.h);
    widgets::button(ui, button, ButtonKind::Plain, label, PlateAct::NotNow.into(), true);
    let title = text("plate.title");
    let room = button.x - GAP - head.x - 4.0;
    let size = [24.0, 21.0, 18.0].into_iter().find(|size| ui.measure(&title, &TextStyle::new(*size, BOLD)) <= room);
    let size = size.unwrap_or(18.0);
    let top = head.center_y() - lh(size) / 2.0;
    widgets::text_fit(ui, head.x + 4.0, top, lh(size), &title, TextStyle::new(size, BOLD), ink, room);

    let Some(first) = queue.entries.first() else { return };
    match ended_print(s, job, queue) {
        Some(ended) => {
            let (left, right) = body.split_right(COLUMN, GAP);
            next_print(ui, s, view, queue, first, left);
            ended_card(ui, s, view, job, &ended, right);
        }
        None => next_print(ui, s, view, queue, first, body),
    }
}

/// The question's card: the next print, its slots with what's wrong with them, and the answer.
fn next_print(ui: &mut Ui<Action>, s: &State, view: &PlateView, queue: &Queue, first: &Queued, r: Rect) {
    let (ink_2, ink_3) = (ui.theme.ink_2, ui.theme.ink_3);
    let text = |key: &str| queue_text::text(s.language(), key, &[]);
    widgets::card(ui, r);
    let inner = r.inset(16.0);
    let pic = Rect::new(inner.x, inner.y, 112.0, 112.0);
    picture(ui, s, pic, &first.key(), NEXT_PICTURE);
    let x = pic.right() + 16.0;
    let w = inner.right() - x;
    widgets::section_label(ui, x, inner.y, &text("next_print"));
    let mut y = inner.y + lh(12.5) + 4.0;
    name(ui, s, (x, y), first, 21.0, w);
    y += lh(21.0);
    let style = TextStyle::new(16.0, REGULAR);
    let there = first.problem != Some(Problem::FileMissing);
    let done = done_at(s, &first.key()).unwrap_or_default();
    for (line, color) in [(facts(s, &first.key()), ink_2), (done, ink_3)].into_iter().filter(|_| there) {
        if !line.is_empty() {
            widgets::text_fit(ui, x, y, lh(16.0), &line, style, color, w);
            y += lh(16.0);
        }
    }

    let (_, instead) = queue.next_prints();
    let button = Rect::new(inner.x, inner.bottom() - 56.0, inner.w, 56.0);
    let enabled = free(s, view);
    let mut bottom = inner.bottom();
    if first.can_start() {
        let icon = sending(view, &first.id, Icon::Play);
        let start = PlateAct::Start(first.id.clone()).into();
        answer(ui, button, ButtonKind::Primary, (icon, 20.0), &text("plate.start_next"), 17.0, start, enabled);
        bottom = button.y - GAP;
    } else if let Some(other) = instead {
        let icon = sending(view, &other.id, Icon::SkipForward);
        let label = start_named(ui, s, other, &TextStyle::new(17.0, CONTROL), button.w - 52.0);
        let start = PlateAct::Start(other.id.clone()).into();
        answer(ui, button, ButtonKind::Primary, (icon, 19.0), &label, 16.0, start, enabled);
        bottom = button.y - GAP;
    }
    let top = pic.bottom() + GAP;
    slots(ui, s, queue, first, Rect::new(inner.x, top, inner.w, bottom - top));
}

/// A row about a slot, or about what keeps the print from starting.
struct Note {
    source: Option<Source>,
    texts: Vec<String>,
    warn: bool,
    button: Option<(String, Action)>,
}

/// The rows about what's wrong, the most important first.
fn notes(s: &State, queue: &Queue, first: &Queued, sources: &mut Vec<Source>) -> Vec<Note> {
    let language = s.language();
    let mut out = Vec::new();
    if !queue.error.is_empty() {
        out.push(Note { source: None, texts: vec![queue.error.clone()], warn: true, button: None });
    }
    if let Some((texts, fixable)) = cant_start(s, first) {
        let choose = Action::Queue(QueueAct::Choose(first.id.clone()));
        let button = fixable.then(|| (choose_text(first, language), choose));
        out.push(Note { source: None, texts, warn: true, button });
        if first.problem.is_some() {
            sources.clear();
        }
    }
    let needs = next_needs(s, queue, first);
    let mut of = |slot: usize| {
        let at = sources.iter().position(|source| source.slot == slot)?;
        Some(sources.remove(at))
    };
    // Klipper takes a backup between prints, for a loaded Box slot.
    let choose = |slot: usize, change: bool| {
        backup_source(&s.printer, slot)?;
        let key = if change { "backup.change" } else { "backup.choose" };
        Some((queue_text::text(language, key, &[]), PlateAct::Backup(slot).into()))
    };
    for short in &needs.short {
        let texts = vec![short_text(short, first.copies, language)];
        let button = choose(short.slot, short.spools.len() > 1);
        out.push(Note { source: of(short.slot), texts, warn: true, button });
    }
    for to in &needs.takeovers {
        let (label, other) = (slot_label(to.slot), slot_label(to.to));
        let texts = vec![queue_text::text(language, "backup.takes_over", &[("to", &other), ("slot", &label)])];
        out.push(Note { source: of(to.slot), texts, warn: false, button: choose(to.slot, true) });
    }
    out
}

/// A note as it's laid out in the room it has.
struct Laid {
    note: Note,
    lines: Vec<String>,
    size: f32,
    /// The filament's name goes above the text.
    named: bool,
    height: f32,
}

/// A slot's row, and the least it takes where the rows don't fit.
const SPOOL_ROW: f32 = 34.0;
const SPOOL_ROW_LEAST: f32 = 28.0;
const ROW_GAP: f32 = 8.0;
/// The size of a row's button, and its text.
const ROW_BUTTON: f32 = 44.0;

fn row_button_width(ui: &Ui<Action>, note: &Note) -> f32 {
    note.button.as_ref().map_or(0.0, |(text, _)| Label::new(text, 16.0).width(ui) + 2.0)
}

fn lay(ui: &Ui<Action>, note: Note, width: f32) -> Laid {
    let button = row_button_width(ui, &note);
    let lead = if note.source.is_some() { 42.0 } else { 36.0 };
    let room = width - lead - if button > 0.0 { button + 8.0 } else { 0.0 };
    let break_up = |size: f32| -> Vec<String> {
        let style = TextStyle::new(size, SEMIBOLD);
        note.texts.iter().flat_map(|text| widgets::wrap(ui, text, &style, room, 4)).collect()
    };
    let (mut size, mut lines) = (14.0, break_up(14.0));
    if lines.len() > 2 {
        size = 13.0;
        lines = break_up(size);
        lines.truncate(5);
    }
    // A long text names its slot itself.
    let named = note.source.is_some() && lines.len() <= 2;
    let text = (lines.len() + named as usize) as f32 * size * 1.25;
    let height = text.max(if button > 0.0 { ROW_BUTTON } else { SPOOL_ROW_LEAST });
    Laid { note, lines, size, named, height }
}

/// How many lines the slots take as spools with only their labels, 16 px apart in `width`.
fn chip_lines(ui: &Ui<Action>, sources: &[Source], width: f32) -> Vec<Vec<Source>> {
    let mut lines: Vec<Vec<Source>> = Vec::new();
    let mut x = f32::MAX;
    for source in sources {
        let w = chip_width(ui, source);
        if x + w > width {
            lines.push(Vec::new());
            x = 0.0;
        }
        x += w + 16.0;
        if let Some(line) = lines.last_mut() {
            line.push(source.clone());
        }
    }
    lines
}

fn chip_width(ui: &Ui<Action>, source: &Source) -> f32 {
    24.0 + 6.0 + ui.measure(&source.label(ui), &TextStyle::new(15.0, BOLD))
}

/// Spools with their slots' labels from `x`, around `cy`.
fn chips(ui: &mut Ui<Action>, s: &State, sources: &[Source], mut x: f32, cy: f32) {
    let ink = ui.theme.ink;
    for source in sources {
        source.spool(ui, s, (x + 12.0, cy), 22.0);
        let style = TextStyle::new(15.0, BOLD);
        widgets::text(ui, x + 30.0, cy - lh(15.0) / 2.0, lh(15.0), &source.label(ui), style, ink);
        x += chip_width(ui, source) + 16.0;
    }
}

/// The slots box: a row for each slot and one for each thing that's wrong. Slots with nothing to say share a line when
/// the rows don't fit.
fn slots(ui: &mut Ui<Action>, s: &State, queue: &Queue, first: &Queued, r: Rect) {
    let held = qbox::derive(&s.printer);
    let mut sources = sources(first, &held, s.language());
    let notes = notes(s, queue, first, &mut sources);
    if sources.is_empty() && notes.is_empty() {
        return;
    }
    let inner_w = r.w - 24.0;
    let mut laid: Vec<Laid> = notes.into_iter().map(|note| lay(ui, note, inner_w)).collect();
    let mut chip_rows: Vec<Vec<Source>> = Vec::new();
    let height = |laid: &[Laid], plain: usize, row: f32, gap: f32| {
        plain as f32 * (row + gap) + laid.iter().map(|l| l.height + gap).sum::<f32>() - gap
    };
    let (mut row, mut gap) = (SPOOL_ROW, ROW_GAP);
    if height(&laid, sources.len(), row, gap) + 24.0 > r.h {
        row = SPOOL_ROW_LEAST;
    }
    if height(&laid, sources.len(), row, gap) + 24.0 > r.h {
        chip_rows = chip_lines(ui, &sources, inner_w);
        sources.clear();
        gap = 4.0;
    }
    // Slots with nothing wrong go first, and then what matters least, until the rest fits.
    while height(&laid, sources.len() + chip_rows.len(), row, gap) + 16.0 > r.h && chip_rows.len() + laid.len() > 1 {
        if chip_rows.pop().is_none() {
            laid.pop();
        }
    }
    let content = height(&laid, sources.len() + chip_rows.len(), row, gap);
    let h = (content + 24.0).min(r.h);
    let inset = ui.theme.inset;
    ui.push(Step::Box { r: Rect::new(r.x, r.y, r.w, h), radius: 12.0, fill: inset, ring: None });
    let x = r.x + 12.0;
    let mut y = r.y + (h - content) / 2.0;
    let (ink, ink_2) = (ui.theme.ink, ui.theme.ink_2);
    let bold = TextStyle::new(15.0, BOLD);
    let plain = TextStyle::new(15.0, REGULAR);
    for source in &sources {
        let cy = y + row / 2.0;
        source.spool(ui, s, (x + 17.0, cy), 26.0);
        let label = source.label(ui);
        let room = inner_w - 42.0 - ui.measure(&label, &bold) - 6.0;
        let name = ui.fit(&source.name, &plain, room);
        let base = baseline(cy - lh(15.0) / 2.0, lh(15.0), 15.0);
        widgets::text_runs(ui, x + 41.0, base, &[(&label, bold, ink, 0.0), (&name, plain, ink_2, 6.0)]);
        y += row + gap;
    }
    for line in &chip_rows {
        chips(ui, s, line, x + 5.0, y + row / 2.0);
        y += row + gap;
    }
    for l in &laid {
        note_row(ui, s, l, Rect::new(x, y, inner_w, l.height));
        y += l.height + gap;
    }
}

fn note_row(ui: &mut Ui<Action>, s: &State, laid: &Laid, r: Rect) {
    let t = ui.theme;
    let (ink, ink_2, warn) = (t.ink, t.ink_2, t.warn);
    let color = if laid.note.warn { warn } else { ink_2 };
    let cy = r.center_y();
    let mut x = r.x + 36.0;
    match &laid.note.source {
        Some(source) => {
            source.spool(ui, s, (r.x + 17.0, cy), 26.0);
            x = r.x + 42.0;
        }
        None => ui.push(Step::Icon { icon: Icon::TriangleAlert, x: r.x + 4.0, y: cy - 10.0, size: 20.0, color }),
    }
    let button = row_button_width(ui, &laid.note);
    let line = laid.size * 1.25;
    let mut y = cy - (laid.lines.len() + laid.named as usize) as f32 * line / 2.0;
    if let Some(source) = laid.note.source.as_ref().filter(|_| laid.named) {
        let (bold, plain) = (TextStyle::new(laid.size, BOLD), TextStyle::new(laid.size, REGULAR));
        let label = source.label(ui);
        let room = r.right() - button - 8.0 - x - ui.measure(&label, &bold) - 4.0;
        let name = ui.fit(&source.name, &plain, room);
        let base = baseline(y, line, laid.size);
        widgets::text_runs(ui, x, base, &[(&label, bold, ink, 0.0), (&name, plain, ink_2, 4.0)]);
        y += line;
    }
    for text in &laid.lines {
        widgets::text(ui, x, y, line, text, TextStyle::new(laid.size, SEMIBOLD), color);
        y += line;
    }
    if let Some((text, action)) = &laid.note.button {
        let b = Rect::new(r.right() - button, cy - ROW_BUTTON / 2.0, button, ROW_BUTTON);
        widgets::button(ui, b, ButtonKind::Plain, Label::new(text, 16.0), action.clone(), s.printer.ready());
    }
}

// ---- the print that ended ----------------------------------------------------------------------------------------------

/// The print beside the question.
struct Ended {
    file: String,
    /// Klipper's record of it, which says whether it can start again as it did.
    last: Option<Queued>,
    /// It has just ended, and its file is still loaded.
    loaded: bool,
}

fn ended_print(s: &State, job: &Job, queue: &Queue) -> Option<Ended> {
    let loaded = print_flow::file_loaded(job);
    let last = queue.last.clone();
    let file = last.as_ref().map(|e| e.file.clone()).or_else(|| loaded.then(|| job.filename.clone()))?;
    let known = last.is_some() || s.last_job.as_ref().is_some_and(|j| j.filename == file);
    (known || loaded).then_some(Ended { file, last, loaded })
}

/// The print that ended, how long it took and what it used, and Yes, print again. One that failed says why in its
/// picture's place, and one that can't start again as it did says why and offers its print options.
fn ended_card(ui: &mut Ui<Action>, s: &State, view: &PlateView, job: &Job, ended: &Ended, r: Rect) {
    let t = ui.theme;
    let (ink, ink_2, warn) = (t.ink, t.ink_2, t.warn);
    let language = s.language();
    widgets::card(ui, r);
    let inner = r.inset(16.0);
    let label = match job.state {
        _ if !ended.loaded => "Last print",
        JobState::Complete => "Just finished",
        JobState::Cancelled => "Cancelled",
        _ => "Failed",
    };
    widgets::section_label(ui, inner.x, inner.y, ui.tr(label));

    // What starts it again: Klipper with what it started with, or the print options.
    let options = Action::PrintAgain(ended.file.clone());
    let cant = ended.last.as_ref().and_then(|last| cant_start(s, last));
    // (icon, words, action, whether it's an answer, which waits for the one before).
    let button = match (&ended.last, &cant) {
        (Some(_), None) => {
            let icon = sending(view, LAST, Icon::RotateCcw);
            let words = queue_text::text(language, "plate.again_short", &[]);
            Some((icon, words, PlateAct::Start(LAST.into()).into(), true))
        }
        (Some(last), Some((_, true))) => Some((Icon::RotateCcw, choose_text(last, language), options, false)),
        (Some(_), Some((_, false))) => None,
        // Nothing says which slots it used, so its options ask, as Print again did before there was a queue.
        (None, _) => {
            let gone = s.last_job.as_ref().is_some_and(|j| j.filename == ended.file && !j.exists);
            let again = !gone && !ended.file.starts_with('/');
            again.then(|| (Icon::RotateCcw, ui.tr("Print again").to_string(), options, false))
        }
    };
    let mut y = inner.bottom();
    if let Some((icon, words, action, answers)) = button {
        let b = Rect::new(inner.x, y - 56.0, inner.w, 56.0);
        let enabled = if answers { free(s, view) } else { s.printer.ready() };
        answer(ui, b, ButtonKind::Plain, (icon, 18.0), &words, 16.0, action, enabled);
        y = b.y - 8.0;
    }
    let small = TextStyle::new(14.0, REGULAR);
    let (lines, style, color): (Vec<String>, _, _) = match &cant {
        Some((texts, _)) => {
            let style = TextStyle::new(14.0, SEMIBOLD);
            let mut lines: Vec<String> = texts.iter().flat_map(|t| widgets::wrap(ui, t, &style, inner.w, 3)).collect();
            lines.truncate(4);
            (lines, style, warn)
        }
        None => (vec![ended_facts(s, job, ended)], small, ink_2),
    };
    let lines: Vec<String> = lines.into_iter().filter(|line| !line.is_empty()).collect();
    let line = 14.0 * 1.3;
    y -= lines.len() as f32 * line;
    for (i, text) in lines.iter().enumerate() {
        widgets::text_fit(ui, inner.x, y + i as f32 * line, line, text, style, color, inner.w);
    }
    y -= lh(19.0);
    let title = TextStyle::new(19.0, BOLD);
    match &ended.last {
        Some(last) => name(ui, s, (inner.x, y), last, 19.0, inner.w),
        None => {
            widgets::text_fit(ui, inner.x, y, lh(19.0), &format::display_name(&ended.file), title, ink, inner.w);
        }
    }
    let top = inner.y + lh(12.5) + 8.0;
    let pic = Rect::new(inner.x, top, inner.w, y - 6.0 - top);
    let message = s.printer.text("print_stats", "message").trim();
    if ended.loaded && job.state == JobState::Error && !message.is_empty() {
        printing::message_box(ui, pic, message, true);
    } else {
        let key = ended.last.as_ref().map_or_else(|| ended.file.clone(), Queued::key);
        picture(ui, s, pic, &key, LAST_PICTURE);
    }
}

/// "4 h 12 m · 38 g": how long it printed and what it used.
fn ended_facts(s: &State, job: &Job, ended: &Ended) -> String {
    let parts = if ended.loaded {
        let [time, filament] = finished::stats(s, job);
        let used = if filament.2.is_empty() { filament.1 } else { filament.2 };
        [Some(time.1), Some(used).filter(|used| used != "—")]
    } else {
        let past = s.last_job.as_ref().filter(|past| past.filename == ended.file);
        let time = past.map(|past| format::duration(past.print_duration, s.language()));
        let grams = past.and_then(|past| past.meta.filament_weight_total);
        [time, grams.map(|g| format::weight(g, s.language()))]
    };
    parts.into_iter().flatten().collect::<Vec<_>>().join(" · ")
}

// ---- the wait for the timelapse ----------------------------------------------------------------------------------------

fn video(ui: &mut Ui<Action>, s: &State, view: &PlateView, queue: &Queue) {
    let Some(file) = &queue.waiting else { return };
    let (ink, ink_2) = (ui.theme.ink, ui.theme.ink_2);
    let text = |key: &str| queue_text::text(s.language(), key, &[]);
    let card = content().center(520.0, 240.0);
    widgets::card(ui, card);
    let inner = card.inset(20.0);
    let pic = Rect::new(inner.x, inner.y, 88.0, 88.0);
    picture(ui, s, pic, file, WAITING_PICTURE);
    let x = pic.right() + 16.0;
    let w = inner.right() - x;
    let waits = TextStyle::new(16.0, REGULAR);
    let lines = widgets::wrap(ui, &text("video.waits"), &waits, w, 2);
    let line = if lines.len() > 1 { 16.0 * 1.25 } else { lh(16.0) };
    let mut y = pic.center_y() - (lh(12.5) + lh(21.0) + lines.len() as f32 * line) / 2.0;
    widgets::section_label(ui, x, y, &text("next_print"));
    y += lh(12.5);
    widgets::text_fit(
        ui,
        x,
        y,
        lh(21.0),
        &print_queue::print_name(file, s.language()),
        TextStyle::new(21.0, BOLD),
        ink,
        w,
    );
    y += lh(21.0);
    for text in &lines {
        widgets::text(ui, x, y, line, text, waits, ink_2);
        y += line;
    }
    // Between the video and Klipper's start there is nothing left to save.
    let saved = queue.saving.unwrap_or(100).min(100);
    let mid = pic.bottom() + 16.0 + 12.0;
    let style = TextStyle::new(17.0, BOLD);
    let percent = format!("{saved}%");
    let w = ui.measure("100%", &style);
    widgets::text_right(ui, inner.right(), mid - lh(17.0) / 2.0, lh(17.0), &percent, style, ink);
    widgets::bar(ui, Rect::new(inner.x, mid - 5.0, inner.w - w - 12.0, 10.0), saved as f32 / 100.0);

    let row = Rect::new(inner.x, inner.bottom() - 56.0, inner.w, 56.0);
    let ready = s.connected && s.printer.ready();
    let stopping = view.sent == Some(Sent::Stop);
    let cancel = ui.tr("Cancel");
    if view.sent == Some(Sent::Skip) {
        // Klipper starts it within seconds, so there's nothing left to skip.
        return widgets::button(
            ui,
            row,
            ButtonKind::Plain,
            Label::new(cancel, 17.0),
            PlateAct::StopWaiting.into(),
            ready,
        );
    }
    let first = (Label::new(cancel, 17.0).width(ui) + 16.0).max(130.0);
    let (left, right) = row.split_left(first, GAP);
    let stop = PlateAct::StopWaiting.into();
    widgets::button(ui, left, ButtonKind::Plain, Label::new(cancel, 17.0), stop, ready && !stopping);
    let skip = PlateAct::SkipVideo.into();
    answer(ui, right, ButtonKind::Plain, (Icon::Play, 19.0), &text("video.skip"), 16.0, skip, ready && !stopping);
}

// ---- choosing a backup -------------------------------------------------------------------------------------------------

/// Where the backup page scrolls.
fn backups_area() -> Rect {
    content()
}

/// What stands over the backup page's rows.
fn backup_needs(ui: &Ui<Action>, s: &State, queue: &Queue, held: &BoxState, slot: usize) -> Vec<String> {
    let language = s.language();
    let left = print_queue::slot_grams(s).get(&slot).copied();
    let filament = held.slot(slot).and_then(|h| box_model::filament_name(h, language));
    let file = queue.entries.first().map(|e| e.name(language));
    let (Some(left), Some(filament), Some(file), Some(need)) = (left, filament, file, need(s, queue, slot)) else {
        return Vec::new();
    };
    let grams = |g: f64| format!("{}", g.max(0.0).round());
    let vars = [
        ("slot", slot_label(slot)),
        ("left", grams(left)),
        ("filament", filament),
        ("name", file),
        ("need", grams(need)),
    ];
    let vars: Vec<(&str, &str)> = vars.iter().map(|(key, value)| (*key, value.as_str())).collect();
    widgets::wrap(ui, &queue_text::text(language, "backup.needs", &vars), &NEEDS, content().w - 8.0, 3)
}

const NEEDS: TextStyle = TextStyle::new(17.0, REGULAR);

fn put_in(ui: &Ui<Action>, s: &State, held: &BoxState, slot: usize) -> Vec<String> {
    let Some(kind) = held.slot(slot).and_then(|h| h.kind.clone()) else { return Vec::new() };
    let text = queue_text::text(s.language(), "backup.put_in", &[("type", &kind)]);
    widgets::wrap(ui, &text, &TextStyle::new(16.0, REGULAR), content().w - 8.0, 3)
}

/// How far the backup page can scroll.
pub fn backup_overflow(ui: &Ui<Action>, s: &State, slot: usize) -> f32 {
    let Some(queue) = print_queue::queue(&s.printer) else { return 0.0 };
    let held = qbox::derive(&s.printer);
    let rows = backup_source(&s.printer, slot).map_or(0, |source| source.candidates.len());
    let needs = backup_needs(ui, s, &queue, &held, slot).len();
    let last = put_in(ui, s, &held, slot).len();
    let height = block(needs, 17.0) + block(last, 16.0) + rows as f32 * BACKUP_ROW + if rows > 0 { GAP } else { 0.0 };
    scroll::overflow(height, backups_area().h)
}

/// The height of `lines` of text and the gap after them.
fn block(lines: usize, size: f32) -> f32 {
    if lines == 0 {
        0.0
    } else {
        lines as f32 * lh(size) + GAP
    }
}

/// The slots that can take over from `slot`, with what's left on each. The slot that takes over now says so.
fn backups(ui: &mut Ui<Action>, s: &State, view: &PlateView, queue: &Queue, slot: usize) {
    let Some(source) = backup_source(&s.printer, slot) else { return };
    let t = ui.theme;
    let (ink, ink_2, ink_3, line_color) = (t.ink, t.ink_2, t.ink_3, t.line);
    let language = s.language();
    let held = qbox::derive(&s.printer);
    let takes_over = queue.takes_over.get(&slot).and_then(|to| to.first()).copied();
    let most = backup_overflow(ui, s, slot);
    let hits = ui.hit_count();
    let mut y = backups_area().y - view.scroll.clamp(0.0, most);
    let needs = backup_needs(ui, s, queue, &held, slot);
    for (i, line) in needs.iter().enumerate() {
        widgets::text(ui, backups_area().x + 4.0, y + i as f32 * lh(17.0), lh(17.0), line, NEEDS, ink_2);
    }
    y += block(needs.len(), 17.0);

    if !source.candidates.is_empty() {
        let card = Rect::new(backups_area().x, y, backups_area().w, source.candidates.len() as f32 * BACKUP_ROW);
        widgets::card(ui, card);
        let use_it = queue_text::text(language, "backup.use", &[]);
        let button_w = Label::new(&use_it, 17.0).width(ui) + 16.0;
        let first = source.candidates.iter().copied().find(|n| Some(*n) != takes_over);
        for (i, n) in source.candidates.iter().copied().enumerate() {
            let row = Rect::new(card.x, y, card.w, BACKUP_ROW);
            y += BACKUP_ROW;
            if row.bottom() < backups_area().y || row.y > backups_area().bottom() {
                continue;
            }
            if i > 0 {
                let r = Rect::new(row.x, row.y, row.w, 1.0);
                ui.push(Step::Box { r, radius: 0.0, fill: line_color, ring: None });
            }
            let slot_held = held.slot(n);
            let look = slot_held.map(|h| h.look).unwrap_or_default();
            let cy = row.center_y();
            widgets::spool_left(ui, (row.x + 40.0, cy), 36.0, look, true, false, s.slot_left(n));
            let x = row.x + 77.0;
            let mut right = row.right() - 16.0;
            if Some(n) != takes_over {
                let button = Rect::new(right - button_w, cy - 24.0, button_w, 48.0);
                let kind = if Some(n) == first { ButtonKind::Primary } else { ButtonKind::Plain };
                let action = PlateAct::UseBackup(slot, n).into();
                widgets::button(ui, button, kind, Label::new(&use_it, 17.0), action, s.printer.ready());
                right = button.x - GAP;
            }
            let (bold, plain) = (TextStyle::new(19.0, BOLD), TextStyle::new(19.0, 500));
            let label = slot_label(n);
            let filament = slot_held.and_then(|h| box_model::filament_name(h, language)).unwrap_or_default();
            let spool = s.slots().and_then(|slots| slots.spools.get(&n).copied()).and_then(|id| s.slot_spools.get(&id));
            let left = spool.filter(|spool| spool.remaining_weight.is_some()).map(|spool| count(spool, language));
            let now = (Some(n) == takes_over).then(|| {
                let vars = [("to", label.as_str()), ("slot", &slot_label(slot))];
                queue_text::text(language, "backup.takes_over", &vars)
            });
            let under = [left, now].into_iter().flatten().collect::<Vec<_>>().join(" · ");
            let top = cy - if under.is_empty() { lh(19.0) / 2.0 } else { (lh(19.0) + lh(15.0)) / 2.0 };
            let room = right - x;
            let filament = ui.fit(&filament, &plain, room - ui.measure(&label, &bold) - 5.0);
            let base = baseline(top, lh(19.0), 19.0);
            widgets::text_runs(ui, x, base, &[(&label, bold, ink, 0.0), (&filament, plain, ink_2, 5.0)]);
            let style = TextStyle::new(15.0, REGULAR);
            widgets::text_fit(ui, x, top + lh(19.0), lh(15.0), &under, style, ink_3, room);
        }
        y = card.bottom() + GAP;
    }
    for line in put_in(ui, s, &held, slot) {
        widgets::text(ui, backups_area().x + 4.0, y, lh(16.0), &line, TextStyle::new(16.0, REGULAR), ink_3);
        y += lh(16.0);
    }
    if most > 0.0 {
        scroll::clip(ui, backups_area(), hits, RAIL);
    }
}

// ---- Home --------------------------------------------------------------------------------------------------------------

/// Home's next print between prints, in the last print's place: how long it takes, its slots or why it can't start, and
/// the start that says the plate is clear, of the first that can. The card opens the question, which has the rest.
pub fn home_card(ui: &mut Ui<Action>, s: &State, view: &PlateView, queue: &Queue, r: Rect) {
    let Some(first) = queue.entries.first() else { return };
    let t = ui.theme;
    let (ink_2, warn) = (t.ink_2, t.warn);
    let text = |key: &str| queue_text::text(s.language(), key, &[]);
    widgets::card(ui, r);
    ui.hit(r, PlateAct::Ask.into());
    let inner = r.inset(16.0);
    let pic = Rect::new(inner.x, inner.y, 108.0, 108.0);
    picture(ui, s, pic, &first.key(), NEXT_PICTURE);
    let x = pic.right() + 14.0;
    let w = inner.right() - x;
    queue_link(ui, s, queue, Rect::new(x, inner.y, w, lh(12.5)));
    let mut y = inner.y + lh(12.5);
    name(ui, s, (x, y), first, 20.0, w);
    y += lh(21.0);
    let style = TextStyle::new(15.0, SEMIBOLD);
    let cant = cant_start(s, first);
    let wrong: Vec<String> = if queue.error.is_empty() {
        cant.as_ref().map(|(texts, _)| texts.clone()).unwrap_or_default()
    } else {
        vec![queue.error.clone()]
    };
    if wrong.is_empty() {
        let facts = facts(s, &first.key());
        let plain = TextStyle::new(15.0, REGULAR);
        let short = next_needs(s, queue, first).short;
        let short =
            short.first().map(|need| queue_text::text(s.language(), "short.row", &[("slot", &slot_label(need.slot))]));
        let facts_w = widgets::text_fit(ui, x, y, lh(15.0), &facts, plain, ink_2, w);
        if let Some(short) = short {
            let dot = if facts.is_empty() { "" } else { " · " };
            let base = baseline(y, lh(15.0), 15.0);
            let short = ui.fit(&short, &style, w - facts_w - ui.measure(dot, &plain));
            widgets::text_runs(ui, x + facts_w, base, &[(dot, plain, ink_2, 0.0), (&short, style, warn, 0.0)]);
        }
        y += lh(15.0) + 6.0;
        let held = qbox::derive(&s.printer);
        let sources = sources(first, &held, s.language());
        if let Some(line) = chip_lines(ui, &sources, w).first() {
            chips(ui, s, line, x + 3.0, y + 12.0);
        }
    } else {
        let line = 15.0 * 1.25;
        let lines = wrong.iter().flat_map(|text| widgets::wrap(ui, text, &style, w, 3)).take(3).collect::<Vec<_>>();
        y += 4.0;
        for text in &lines {
            widgets::text(ui, x, y, line, text, style, warn);
            y += line;
        }
    }

    let mut row = Rect::new(inner.x, inner.bottom() - 52.0, inner.w, 52.0);
    let (_, instead) = queue.next_prints();
    let start = if cant.is_none() { Some(first) } else { instead };
    match &cant {
        Some((_, true)) => {
            let words = choose_text(first, s.language());
            let label = Label::new(&words, 17.0);
            let w = if start.is_some() { (label.width(ui) + 8.0).min(row.w * 0.45) } else { row.w };
            let (left, right) = row.split_left(w, 8.0);
            let choose = Action::Queue(QueueAct::Choose(first.id.clone()));
            widgets::button(ui, left, ButtonKind::Plain, label, choose, s.printer.ready());
            row = right;
        }
        // Its file is gone, so there's nothing to choose, and the queue is where it's removed.
        Some((_, false)) if start.is_none() => {
            let show = Action::Queue(QueueAct::Show);
            widgets::button(ui, row, ButtonKind::Plain, Label::new(&text("open"), 17.0), show, true);
        }
        _ => {}
    }
    if let Some(start) = start {
        clear_start(ui, s, view, start, start.id != first.id, row);
    }
}

/// "Plate is clear, start print", with the file under it when that isn't the one the card shows.
fn clear_start(ui: &mut Ui<Action>, s: &State, view: &PlateView, entry: &Queued, other: bool, r: Rect) {
    let words = queue_text::text(s.language(), "plate.clear_start", &[]);
    let action: Action = PlateAct::Start(entry.id.clone()).into();
    let enabled = free(s, view);
    if !other {
        let icon = sending(view, &entry.id, Icon::Play);
        return answer(ui, r, ButtonKind::Primary, (icon, 18.0), &words, 16.0, action, enabled);
    }
    widgets::button(ui, r, ButtonKind::Primary, Label::new("", 17.0), action, enabled);
    let ink = ui.theme.on_accent;
    let ink = if enabled { ink } else { ink.with_alpha(0.45) };
    let room = r.w - 24.0;
    let size = [15.0, 14.0, 13.0].into_iter().find(|size| ui.measure(&words, &TextStyle::new(*size, CONTROL)) <= room);
    let rows =
        [(words, TextStyle::new(size.unwrap_or(13.0), CONTROL)), (entry.name(s.language()), TextStyle::new(14.0, 500))];
    let mut y = r.center_y() - rows.iter().map(|(_, style)| style.size * 1.25).sum::<f32>() / 2.0;
    for (text, style) in rows {
        let text = ui.fit(&text, &style, room);
        let w = ui.measure(&text, &style);
        widgets::text(ui, r.center_x() - w / 2.0, y, style.size * 1.25, &text, style, ink);
        y += style.size * 1.25;
    }
}

/// "Next print" and, at the right, "5 in queue", which opens the queue and has the label's place where both don't fit.
fn queue_link(ui: &mut Ui<Action>, s: &State, queue: &Queue, r: Rect) {
    let accent = ui.theme.accent_ink;
    let style = TextStyle::new(15.0, SEMIBOLD);
    let count = in_queue(queue, s.language());
    let w = ui.measure(&count, &style) + 2.0 + 17.0;
    let next = queue_text::text(s.language(), "next_print", &[]);
    // The chevron's own margin reaches past the edge.
    let mut x = r.right() + 4.0 - w;
    if ui.measure(&next.to_uppercase(), &widgets::SECTION_LABEL) + 12.0 + w <= r.w {
        widgets::section_label(ui, r.x, r.y, &next);
    } else {
        x = r.x;
    }
    let mid = r.center_y();
    widgets::text(ui, x, mid - lh(15.0) / 2.0, lh(15.0), &count, style, accent);
    ui.push(Step::Icon { icon: Icon::ChevronRight, x: x + w - 17.0, y: mid - 8.5, size: 17.0, color: accent });
    ui.hit(Rect::new(x - 10.0, mid - 22.0, w + 22.0, 40.0), Action::Queue(QueueAct::Show));
}

/// Home's scheduled print over the next queued one, while there are both.
pub fn scheduled_and_next(
    ui: &mut Ui<Action>,
    s: &State,
    view: &PlateView,
    scheduled: &schedule::Scheduled,
    queue: &Queue,
    r: Rect,
) {
    let Some(first) = queue.entries.first() else { return };
    let t = ui.theme;
    let (ink, ink_2, accent, line, warn) = (t.ink, t.ink_2, t.accent_ink, t.line, t.warn);
    widgets::card(ui, r);
    let half = r.h / 2.0;
    let (top, bottom) = (Rect::new(r.x, r.y, r.w, half), Rect::new(r.x, r.y + half, r.w, half));
    ui.push(Step::Box { r: Rect::new(r.x, bottom.y, r.w, 1.0), radius: 0.0, fill: line, ring: None });
    ui.hit(bottom, PlateAct::Ask.into());
    let button_w = 150.0;
    let small = TextStyle::new(14.0, REGULAR);
    let title = TextStyle::new(19.0, BOLD);
    let tight = 14.0 * 1.25;

    let inner = top.inset_xy(16.0, 6.0);
    let room = inner.w - button_w - GAP;
    let lines = widgets::wrap(ui, &schedule::home_text(scheduled, s.twelve_hour, s.language()), &small, room, 3);
    let mut y = inner.center_y() - (lh(12.5) + 19.0 * 1.3 + lines.len() as f32 * tight) / 2.0;
    let label = ui.fit(&ui.tr("Scheduled print").to_uppercase(), &widgets::SECTION_LABEL, room);
    widgets::text(ui, inner.x, y, lh(12.5), &label, widgets::SECTION_LABEL, accent);
    y += lh(12.5);
    let file = format::display_name(&scheduled.file);
    widgets::text_fit(ui, inner.x, y, 19.0 * 1.3, &file, title, ink, room);
    y += 19.0 * 1.3;
    for text in &lines {
        widgets::text(ui, inner.x, y, tight, text, small, ink_2);
        y += tight;
    }
    let button = Rect::new(inner.right() - button_w, inner.center_y() - 26.0, button_w, 52.0);
    let cancel = Action::Schedule(ScheduleAct::Cancel);
    answer(ui, button, ButtonKind::Plain, (Icon::X, 17.0), ui.tr("Cancel schedule"), 15.0, cancel, s.printer.ready());

    let inner = bottom.inset_xy(16.0, 10.0);
    let wrong = cant_start(s, first).and_then(|(texts, _)| texts.into_iter().next());
    let lines = match &wrong {
        Some(text) => widgets::wrap(ui, text, &small, room, 2),
        None => vec![facts(s, &first.key())],
    };
    let mut y = inner.center_y() - (lh(12.5) + 19.0 * 1.3 + lines.len() as f32 * tight) / 2.0;
    queue_link(ui, s, queue, Rect::new(inner.x, y, room, lh(12.5)));
    y += lh(12.5);
    name(ui, s, (inner.x, y - (lh(19.0) - 19.0 * 1.3) / 2.0), first, 17.0, room);
    y += 19.0 * 1.3;
    for text in &lines {
        widgets::text_fit(ui, inner.x, y, tight, text, small, if wrong.is_some() { warn } else { ink_2 }, room);
        y += tight;
    }
    let button = Rect::new(inner.right() - button_w, inner.center_y() - 28.0, button_w, 56.0);
    match (queue.next_prints(), cant_start(s, first)) {
        ((_, None), Some((_, true))) => {
            let choose = Action::Queue(QueueAct::Choose(first.id.clone()));
            let words = choose_text(first, s.language());
            widgets::button(ui, button, ButtonKind::Plain, Label::new(&words, 16.0), choose, s.printer.ready());
        }
        ((_, Some(other)), Some(_)) => clear_start(ui, s, view, other, true, button),
        (_, None) => clear_start(ui, s, view, first, false, button),
        _ => {}
    }
}

/// The next print under the temperatures while one prints, which opens the queue.
pub fn strip(ui: &mut Ui<Action>, s: &State, queue: &Queue, r: Rect) {
    let Some(first) = queue.entries.first() else { return };
    let t = ui.theme;
    let (ink, ink_3, warn) = (t.ink, t.ink_3, t.warn);
    widgets::card(ui, r);
    let pic = Rect::new(r.x + 10.0, r.center_y() - 21.0, 42.0, 42.0);
    picture(ui, s, pic, &first.key(), STRIP_PICTURE);
    // One whose filament is gone is marked here at once.
    let (icon, color) = if first.can_start() { (Icon::ChevronRight, ink_3) } else { (Icon::TriangleAlert, warn) };
    let end = r.right() - 10.0 - 19.0;
    ui.push(Step::Icon { icon, x: end, y: r.center_y() - 9.5, size: 19.0, color });
    let x = pic.right() + 10.0;
    let w = end - 8.0 - x;
    let next = queue_text::text(s.language(), "next", &[]);
    let count = in_queue(queue, s.language());
    let whole = format!("{next} · {count}");
    let over = if ui.measure(&whole, &TextStyle::new(13.5, REGULAR)) <= w { whole } else { count };
    let (small, title) = (13.5 * 1.25, 16.0 * 1.25);
    let y = r.center_y() - (small + title) / 2.0;
    widgets::text_fit(ui, x, y, small, &over, TextStyle::new(13.5, REGULAR), ink_3, w);
    let file = first.name(s.language());
    widgets::text_fit(ui, x, y + small, title, &file, TextStyle::new(16.0, BOLD), ink, w);
    ui.hit(r, Action::Queue(QueueAct::Show));
}

/// `view.plate` of a fixture: `{"asked": true, "put_off": true, "backup": 2, "scroll": 40, "sent": "last"}`, where `sent`
/// is an entry's ID, `skip`, or `stop`.
pub fn from_fixture(v: &Value, s: &State) -> PlateView {
    let job = s.last_job.as_ref().map(|job| job.job_id.clone()).unwrap_or_default();
    PlateView {
        put_off: (v["put_off"] == true).then_some(job),
        asked: v["asked"] == true,
        backup: v["backup"].as_u64().map(|slot| slot as usize),
        scroll: v["scroll"].as_f64().unwrap_or(0.0) as f32,
        drag_from: 0.0,
        sent: v["sent"].as_str().map(|sent| match sent {
            "skip" => Sent::Skip,
            "stop" => Sent::Stop,
            id => Sent::Start { id: id.to_string(), answered: None },
        }),
    }
}
