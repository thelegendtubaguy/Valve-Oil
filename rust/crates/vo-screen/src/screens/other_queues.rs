//! What is queued on paired printers of this model, for this one to print while it's free. Home has the first such print
//! under the last print while its own queue is empty (mockup `queue-home-paired`), Prints' Queue tab has all of them
//! (`screens::queue`), and Print here opens the print options (`screens::print_setup`). A print being taken covers Home
//! and Prints with how far it is, or why it failed (mockup `queue-here-copying`). It shows whichever UI it was started
//! from, leaves the rail in reach, and never wakes the screen.

use super::files::FilesTab;
use super::peers::Act as PeersAct;
use super::queue::{self, QueueAct};
use super::{blank_tag, klipper, plate, print_flow, print_setup, Action, Tab, View};
use crate::data::files::filament_summary;
use crate::data::format;
use crate::data::i18n::Language;
use crate::data::job::Job;
use crate::data::other_queues::{free, offered, OtherPrint, Picture};
use crate::data::peers::{Paired, Stage, Take};
use crate::data::state::State;
use crate::data::{bed_dry, power_loss, print_queue, queue_text, schedule};
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::{baseline, TextStyle};
use crate::ui::frame::Ui;
use crate::ui::step::Step;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, SEMIBOLD};

/// The size of Home's two pictures.
pub const HOME_PICTURE: u32 = 58;
const HOME_BOX: f32 = 64.0;

/// Whether the page on the screen has the other printers' prints.
pub fn shows(s: &State, view: &View) -> bool {
    if view.standby || klipper::shown(s) || !free(s) {
        return false;
    }
    match view.tab {
        Tab::Home => {
            let home = view.preheat.is_none() && view.dry.is_none();
            home && print_flow::screen(s, &view.print, &Job::read(&s.printer)).is_none() && home_has_room(s)
        }
        Tab::Files => view.setup.is_none() && view.queue.item.is_none() && view.files.tab == FilesTab::Queue,
        _ => false,
    }
}

/// Nothing of this printer's own has the last print's place.
fn home_has_room(s: &State) -> bool {
    let p = &s.printer;
    bed_dry::running(p).is_none()
        && power_loss::shown(s).is_none()
        && schedule::notice(p).is_none()
        && schedule::scheduled(p).is_none()
        && plate::waiting_prints(s).is_none()
}

/// The pictures on the screen: Home's print, the rows of the Queue tab, or the print options'.
pub fn pictures(s: &State, view: &View) -> Vec<Picture> {
    let key = |printer: &str, print: &OtherPrint, size| (printer.to_string(), print.id.clone(), size);
    if view.standby {
        return Vec::new();
    }
    if let Some(from) = view.setup.as_ref().and_then(|setup| setup.other.as_ref()) {
        return from.print.picture.then(|| key(&from.printer, &from.print, print_setup::THUMB)).into_iter().collect();
    }
    if !shows(s, view) {
        return Vec::new();
    }
    if view.tab == Tab::Files {
        return queue::visible_others(s, &view.queue);
    }
    let shown = first(s).map(|(p, prints)| (p, &prints[0])).filter(|(_, print)| print.picture);
    shown.map(|(p, print)| key(&p.printer.id, print, HOME_PICTURE)).into_iter().collect()
}

/// The first printer with prints to take.
fn first(s: &State) -> Option<(&Paired, &[OtherPrint])> {
    offered(s).into_iter().next()
}

/// "4 h 12 m · PLA".
fn facts(print: &OtherPrint, language: Language) -> String {
    let time = print.meta.estimated_time.filter(|t| *t > 0.0).map(|t| format::duration(t, language));
    [time, filament_summary(&print.meta)].into_iter().flatten().collect::<Vec<_>>().join(" · ")
}

/// Home's card with the last print over another printer's first one, in `r`. False when there's none to show.
pub fn home_card(ui: &mut Ui<Action>, s: &State, r: Rect) -> bool {
    let Some((printer, prints)) = first(s) else { return false };
    let print = &prints[0];
    let language = s.language();
    let t = ui.theme;
    let (ink, ink_2, ink_3, inset, line) = (t.ink, t.ink_2, t.ink_3, t.inset, t.line);
    widgets::card(ui, r);
    let inner = r.inset_xy(16.0, 12.0);
    let half = (inner.h - 17.0) / 2.0;
    let top = Rect::new(inner.x, inner.y, inner.w, half);
    let bottom = Rect::new(inner.x, inner.bottom() - half, inner.w, half);
    ui.push(Step::Box { r: Rect::new(inner.x, r.center_y(), inner.w, 1.0), radius: 0.0, fill: line, ring: None });

    let button_w = 140.0;
    let small = TextStyle::new(14.0, 400);
    let title = TextStyle::new(19.0, BOLD);
    let x = inner.x + HOME_BOX + 12.0;
    let room = inner.right() - button_w - 12.0 - x;
    let button = |row: Rect| Rect::new(row.right() - button_w, row.center_y() - 24.0, button_w, 48.0);
    let well = |row: Rect| Rect::new(row.x, row.center_y() - HOME_BOX / 2.0, HOME_BOX, HOME_BOX);
    // Three lines around the row's middle: a label, the name, and what's known of it.
    let lines = |row: Rect| row.center_y() - (lh(14.0) + lh(19.0) + lh(14.0)) / 2.0;

    let y = lines(top);
    let label = lh(14.0);
    widgets::section_label(ui, x, y + (label - lh(12.5)) / 2.0, ui.tr("Last print"));
    match &s.last_job {
        Some(job) => {
            plate::picture(ui, s, well(top), &job.filename, HOME_PICTURE);
            let again = super::home::can_repeat(s, job);
            let room = if again { room } else { inner.right() - x };
            widgets::text_fit(ui, x, y + label, lh(19.0), &format::display_name(&job.filename), title, ink, room);
            if let Some(end) = job.end_time {
                let ago = format::ago(end, s.now, language);
                widgets::text_fit(ui, x, y + label + lh(19.0), lh(14.0), &ago, small, ink_3, room);
            }
            if again {
                let action = Action::PrintAgain(job.filename.clone());
                let text = ui.tr("Print again");
                let icon = (Icon::RotateCcw, 17.0);
                plate::answer(ui, button(top), ButtonKind::Plain, icon, text, 15.0, action, s.printer.ready());
            }
        }
        None => {
            ui.push(Step::Box { r: well(top), radius: 12.0, fill: inset, ring: None });
            let none = ui.tr("No prints yet");
            widgets::text_fit(ui, x, y + label, lh(19.0), none, TextStyle::new(17.0, SEMIBOLD), ink_2, room);
        }
    }

    let y = lines(bottom);
    ui.push(Step::Box { r: well(bottom), radius: 12.0, fill: inset, ring: None });
    let key = (printer.printer.id.clone(), print.id.clone(), HOME_PICTURE);
    plate::image_in(ui, well(bottom), s.others.pictures.get(&key));
    let waiting = queue_text::text(language, "other.waiting", &[("name", &printer.printer.name)]);
    let style = TextStyle::new(14.0, SEMIBOLD);
    // The card has one print, and the queue has them all.
    let more = prints.len() > 1 || offered(s).len() > 1;
    if more {
        let w = widgets::text_fit(ui, x, y, label, &waiting, style, t.accent_ink, room - 17.0);
        let chevron = Step::Icon {
            icon: Icon::ChevronRight,
            x: x + w + 1.0,
            y: y + (label - 16.0) / 2.0,
            size: 16.0,
            color: t.accent_ink,
        };
        ui.push(chevron);
        let left = Rect::new(r.x, r.center_y(), x + room - r.x, r.bottom() - r.center_y());
        ui.hit(left, Action::Queue(QueueAct::Show));
    } else {
        widgets::text_fit(ui, x, y, label, &waiting, style, ink_2, room);
    }
    let copies = plate::beside(s, print.plate, print.copies);
    let count = TextStyle::new(15.0, BOLD);
    let taken = if copies.is_empty() { 0.0 } else { ui.measure(&copies, &count) + 8.0 };
    let name = ui.fit(&format::display_name(&print.file), &title, room - taken);
    let runs = [(name.as_str(), title, ink, 0.0), (copies.as_str(), count, ink_3, 8.0)];
    widgets::text_runs(ui, x, baseline(y + label, lh(19.0), 19.0), &runs);
    widgets::text_fit(ui, x, y + label + lh(19.0), lh(14.0), &facts(print, language), small, ink_2, room);
    let here = queue_text::text(language, "other.print_here", &[]);
    let action = Action::Queue(QueueAct::PrintHere(printer.printer.id.clone(), print.id.clone()));
    plate::answer(ui, button(bottom), ButtonKind::Primary, (Icon::Play, 17.0), &here, 15.0, action, true);
    true
}

/// The print being taken, where it covers the page: Home and Prints, until it prints or waits for the last one's
/// timelapse, which Home shows itself.
pub fn take_shown<'a>(s: &'a State, view: &View) -> Option<&'a Take> {
    let p = &s.printer;
    let page = matches!(view.tab, Tab::Home | Tab::Files) && !klipper::shown(s);
    if view.standby || view.dialog.is_some() || !page || p.job_active() {
        return None;
    }
    let take = s.peers.as_ref()?.take.as_ref()?;
    print_queue::queue(p).is_none_or(|q| q.waiting.is_none()).then_some(take)
}

/// How far the print is with Cancel, or why it failed with Close. `sending` is while either is on its way.
pub fn draw_take(ui: &mut Ui<Action>, take: &Take, sending: bool) {
    let t = ui.theme;
    let language = ui.locale();
    widgets::dim(ui, blank_tag::area());
    ui.hit(blank_tag::area(), PeersAct::Covered.into());
    let failed = take.stage == Stage::Failed;
    let (w, pad, button_h) = (460.0, 20.0, 54.0);
    let title_style = TextStyle::new(21.0, BOLD);
    let (icon, color) = if failed { (Icon::CircleAlert, t.bad) } else { (Icon::LoaderCircle, t.accent_ink) };
    let title = widgets::wrap(ui, &take.title(language), &title_style, w - 2.0 * pad - 36.0, 2);
    let body = TextStyle::new(17.0, 400);
    let why = if failed { widgets::wrap(ui, &take.why(language), &body, w - 2.0 * pad, 5) } else { Vec::new() };
    // The bar's row, or the reason. The start itself takes a moment and can't be stopped.
    let copies = matches!(take.stage, Stage::Asking | Stage::Copying);
    let middle = if copies { lh(17.0) + 16.0 } else { why.len() as f32 * lh(17.0) + if failed { 16.0 } else { 0.0 } };
    let button = take.stage != Stage::Starting;
    let line = 21.0 * 1.3;
    let title_h = title.len() as f32 * line;
    let h = 2.0 * pad + title_h + middle + if button { 16.0 + button_h } else { 0.0 };
    let r = blank_tag::area().center(w, h);
    widgets::card(ui, r);
    let inner = r.inset(pad);
    ui.push(Step::Icon { icon, x: inner.x, y: inner.y + (line - 24.0) / 2.0, size: 24.0, color });
    for (i, text) in title.iter().enumerate() {
        widgets::text(ui, inner.x + 36.0, inner.y + i as f32 * line, line, text, title_style, t.ink);
    }
    let mut y = inner.y + title_h + 16.0;
    if copies {
        let style = TextStyle::new(17.0, BOLD);
        let percent = format!("{}%", take.percent);
        let percent_w = ui.measure("100%", &style);
        widgets::text_right(ui, inner.right(), y, lh(17.0), &percent, style, t.ink);
        let bar = Rect::new(inner.x, y + lh(17.0) / 2.0 - 5.0, inner.w - percent_w - 12.0, 10.0);
        widgets::bar(ui, bar, take.percent as f32 / 100.0);
    }
    for text in &why {
        widgets::text(ui, inner.x, y, lh(17.0), text, body, t.ink_2);
        y += lh(17.0);
    }
    if button {
        let at = Rect::new(inner.x, inner.bottom() - button_h, inner.w, button_h);
        let (text, act) = if failed { ("Close", QueueAct::CloseTake) } else { ("Cancel", QueueAct::StopTake) };
        let label = Label::new(ui.tr(text), 17.0);
        let label = if failed { label } else { label.icon(Icon::X, 19.0) };
        widgets::button(ui, at, ButtonKind::Plain, label, Action::Queue(act), !sending);
    }
}
