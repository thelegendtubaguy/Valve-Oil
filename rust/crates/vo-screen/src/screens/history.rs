//! Prints' History tab: past prints, newest first, with their picture, when they started, how long they printed, the
//! filament they used, and how they ended, and a past print's page with what VO UI's dialog shows of it, Print again,
//! and Delete. VO UI's History page (`components/history/JobsCard.tsx`, `JobDialog.tsx`) does the same. Its search,
//! columns, statistics, and Remove all stay there.
//!
//! The list is read a page at a time as it scrolls, and only the rows on the screen have their pictures decoded.

use super::files::{self, corner_cut, queue_offered, LIST_THUMB};
use super::frame::{content, RAIL};
use super::print_setup;
use super::{scroll, Action, Tab, View};
use crate::data::bed_dry;
use crate::data::format;
use crate::data::history::{detail_text, Detail, Details, Fault, Past, DETAILS};
use crate::data::history_text;
use crate::data::printer::Klippy;
use crate::data::queue_text;
use crate::data::schedule;
use crate::data::state::State;
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::TextStyle;
use crate::ui::frame::Ui;
use crate::ui::step::{Ring, Step};
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, REGULAR, SEMIBOLD};
use std::cell::Cell;

const GAP: f32 = 12.0;
pub const ROW_H: f32 = 66.0;
const PAD: f32 = 14.0;
/// A fact's label over its value.
const FACT_H: f32 = 18.75 + 25.5;
/// A line of the file's slicer data.
const LINE_H: f32 = 36.0;
const BUTTON_H: f32 = 52.0;

#[derive(Clone, Debug, PartialEq)]
pub enum HistoryAct {
    /// A row's page, by its job ID.
    Open(String),
    /// The page's back arrow.
    Back,
    /// The print options for the page's file.
    Print(String),
    /// Ask whether to delete the page's print from the history.
    Delete,
    /// Delete's answer.
    DeleteAnswer(bool),
    /// Read the list again after it couldn't be.
    Again,
}

fn act(a: HistoryAct) -> Action {
    Action::History(a)
}

/// A past print's page.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Item {
    pub job: Past,
    /// The file's slicer data, once read.
    pub details: Option<Details>,
    /// It was asked for.
    pub asked: bool,
    /// Delete's question is open.
    pub asking: bool,
    /// Delete was sent.
    pub deleting: bool,
    /// How far the right column is scrolled, and how far it could when last drawn.
    pub scroll: f32,
    pub most: Cell<f32>,
}

impl Item {
    pub fn new(job: Past) -> Item {
        Item { job, ..Item::default() }
    }
}

/// What the operator is looking at of the history.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct HistoryView {
    pub item: Option<Item>,
    /// How far the list is scrolled, in pixels.
    pub scroll: f32,
}

/// The past print whose page is open.
pub fn shown(view: &View) -> Option<&Item> {
    let here = view.tab == Tab::Files && view.files.tab == files::FilesTab::History;
    view.history.item.as_ref().filter(|_| here)
}

// ---- the list ----------------------------------------------------------------------------------------------------------

/// The rows, with one that says older prints are being read.
fn rows(s: &State) -> usize {
    s.history.jobs.len() + (!s.history.end && !s.history.jobs.is_empty()) as usize
}

/// How far the list can scroll.
pub fn max_scroll(s: &State) -> f32 {
    scroll::overflow(rows(s) as f32 * ROW_H, content().h)
}

/// Whether the end of what was read is less than a screen away, so the next jobs are read before they're needed.
pub fn near_end(s: &State, view: &HistoryView) -> bool {
    view.scroll + 2.0 * content().h >= s.history.jobs.len() as f32 * ROW_H
}

fn visible(s: &State, view: &HistoryView) -> std::ops::Range<usize> {
    let (n, scroll) = (s.history.jobs.len(), view.scroll.clamp(0.0, max_scroll(s)));
    let first = (scroll / ROW_H).floor().max(0.0) as usize;
    let last = ((scroll + content().h) / ROW_H).ceil().max(0.0) as usize;
    first.min(n)..last.min(n)
}

/// The prints whose rows are on the screen, for their pictures.
pub fn visible_jobs<'a>(s: &'a State, view: &HistoryView) -> &'a [Past] {
    &s.history.jobs[visible(s, view)]
}

pub fn draw(ui: &mut Ui<Action>, s: &State, view: &HistoryView) {
    if s.history.jobs.is_empty() {
        return nothing(ui, s);
    }
    let v = content();
    let scroll = view.scroll.clamp(0.0, max_scroll(s));
    let hits = ui.hit_count();
    // The card ends under its last row when the rows don't fill the screen.
    let card = Rect::new(v.x, v.y, v.w, (rows(s) as f32 * ROW_H).min(v.h));
    let (surface, line, ink_3) = (ui.theme.surface, ui.theme.line, ui.theme.ink_3);
    ui.push(Step::Box { r: card, radius: 14.0, fill: surface, ring: None });
    let row = |i: usize| Rect::new(v.x, v.y + i as f32 * ROW_H - scroll, v.w, ROW_H);
    for i in visible(s, view) {
        past_row(ui, s, &s.history.jobs[i], row(i), i > 0, card);
    }
    let last = row(s.history.jobs.len());
    if !s.history.end && last.y < v.bottom() {
        let text = ui.tr("Loading…");
        widgets::centered_label(ui, last, &Label::new(text, 15.0), SEMIBOLD, 0.0, ink_3);
    }
    scroll::clip(ui, card, hits, RAIL);
    ui.push(Step::Box { r: card, radius: 14.0, fill: Color::TRANSPARENT, ring: Some(Ring::outset(line, 1.0)) });
}

/// In the list's place: none yet, still being read, Moonraker away, or why it can't be read.
fn nothing(ui: &mut Ui<Action>, s: &State) {
    let h = &s.history;
    let text = match &h.fault {
        _ if !s.connected => ui.tr("Offline").to_string(),
        Some(Fault::NoComponent) => history_text::text(s.language(), "history.no_component", &[]),
        Some(Fault::Message(message)) => message.clone(),
        None if h.read => history_text::text(s.language(), "history.jobs.empty", &[]),
        None => ui.tr("Loading…").to_string(),
    };
    let (v, style, ink_3) = (content(), TextStyle::new(17.0, SEMIBOLD), ui.theme.ink_3);
    let mut y = v.y + 48.0;
    for line in widgets::wrap(ui, &text, &style, v.w - 48.0, 3) {
        let w = ui.measure(&line, &style);
        widgets::text(ui, v.center_x() - w / 2.0, y, lh(17.0), &line, style, ink_3);
        y += lh(17.0);
    }
    if s.connected && matches!(h.fault, Some(Fault::Message(_))) {
        let label = Label::new(ui.tr("Try again"), 17.0);
        let w = label.width(ui) + 36.0;
        let again = Rect::new(v.center_x() - w / 2.0, y + 16.0, w, 48.0);
        widgets::button(ui, again, ButtonKind::Plain, label, act(HistoryAct::Again), true);
    }
}

/// When it started, how long it printed, and the filament it used. A running print's aren't counted yet.
fn facts(s: &State, job: &Past) -> String {
    let language = s.language();
    let mut parts = vec![schedule::past_text(job.start_time, s.now, s.twelve_hour, language)];
    if !job.running() {
        parts.push(format::duration(job.print_duration, language));
        if job.filament_used > 0.0 {
            parts.push(format::length(job.filament_used, language));
        }
    }
    parts.join(" · ")
}

fn past_row(ui: &mut Ui<Action>, s: &State, job: &Past, r: Rect, border: bool, card: Rect) {
    let t = ui.theme;
    let (line, inset, ink, ink_2, ink_3, hover) = (t.line, t.inset, t.ink, t.ink_2, t.ink_3, t.hover_2);
    let action = act(HistoryAct::Open(job.job_id.clone()));
    if ui.is_pressed(&action) {
        ui.push(Step::Box { r: r.inset_xy(3.0, 3.0), radius: 10.0, fill: hover, ring: None });
    }
    if border {
        let cut = corner_cut(card, r.y);
        ui.push(Step::Box { r: Rect::new(r.x + cut, r.y, r.w - 2.0 * cut, 1.0), radius: 0.0, fill: line, ring: None });
    }
    let cy = r.center_y();
    let pic = Rect::new(r.x + 12.0, cy - 26.0, 52.0, 52.0);
    ui.push(Step::Box { r: pic, radius: 8.0, fill: inset, ring: None });
    let file = job.exists.then_some(job.filename.as_str());
    files::picture(ui, s, pic, file, LIST_THUMB, Icon::Layers, 18.0, ink_3);
    let chevron = r.right() - 12.0 - 20.0;
    ui.push(Step::Icon { icon: Icon::ChevronRight, x: chevron, y: cy - 10.0, size: 20.0, color: ink_3 });
    let status = job.status_text(s.language());
    let (w, h) = widgets::pill_size(ui, &status);
    let px = chevron - 12.0 - w;
    widgets::pill(ui, px, cy - h / 2.0, &status, job.tone());
    let tx = pic.right() + 12.0;
    let room = px - 12.0 - tx;
    let top = cy - (lh(17.0) + lh(14.0)) / 2.0;
    // A file that's gone is dimmed, as in VO UI.
    let ink = if job.exists { ink } else { ink_2 };
    let name = format::display_name(&job.filename);
    widgets::text_fit(ui, tx, top, lh(17.0), &name, TextStyle::new(17.0, BOLD), ink, room);
    widgets::text_fit(ui, tx, top + lh(17.0), lh(14.0), &facts(s, job), TextStyle::new(14.0, REGULAR), ink_2, room);
    ui.hit(r, action);
}

// ---- a past print's page -------------------------------------------------------------------------------------------------

/// What the page offers to do with the file: its print options, where Start print is, or Add to queue while the printer
/// can only queue it. None while the file is gone, or nothing can start and there's no queue.
fn again(s: &State, job: &Past) -> Option<bool> {
    let ready = job.printable() && s.printer.klippy == Klippy::Ready;
    let busy = s.printer.job_active() || bed_dry::drying(&s.printer);
    (ready && (!busy || queue_offered(s))).then_some(busy)
}

pub fn draw_item(ui: &mut Ui<Action>, s: &State, item: &Item) {
    let (left, right) = content().split_left(220.0, GAP);
    let mark = ui.mark();
    let scroll = item.scroll.max(0.0);
    let height = column(ui, s, item, right, scroll);
    let most = scroll::overflow(height, right.h);
    item.most.set(most);
    if scroll > most {
        ui.rewind(mark);
        column(ui, s, item, right, most);
    }
    scroll::clip(ui, right, mark.1, right.x - GAP / 2.0);
    side(ui, s, item, left);
}

/// The picture, how the print ended, Print again, and Delete.
fn side(ui: &mut Ui<Action>, s: &State, item: &Item, r: Rect) {
    let job = &item.job;
    widgets::card(ui, r);
    let inner = r.inset(12.0);
    let pic = Rect::new(inner.x, inner.y, inner.w, 150.0);
    print_setup::picture(ui, s, if job.exists { &job.filename } else { "" }, pic);
    widgets::pill(ui, inner.x, pic.bottom() + 12.0, &job.status_text(s.language()), job.tone());
    let delete = Rect::new(inner.x, inner.bottom() - BUTTON_H, inner.w, BUTTON_H);
    let label = Label::new(ui.tr("Delete"), 17.0).icon(Icon::Trash, 18.0);
    widgets::button(ui, delete, ButtonKind::Danger, label, act(HistoryAct::Delete), s.connected && !item.deleting);
    if let Some(queues) = again(s, job) {
        let print = Rect::new(delete.x, delete.y - 10.0 - BUTTON_H, delete.w, BUTTON_H);
        let add = queue_text::text(s.language(), "add", &[]);
        let (text, icon) =
            if queues { (add.as_str(), Icon::ListPlus) } else { (ui.tr("Print again"), Icon::RotateCcw) };
        // The icon goes, and then the text gets smaller, when the label wouldn't keep its padding, as in Russian.
        let labels = [Label::new(text, 17.0).icon(icon, 18.0), Label::new(text, 17.0), Label::new(text, 16.0)];
        let label = labels.into_iter().find(|l| l.width(ui) <= print.w).unwrap_or(Label::new(text, 15.0));
        let action = act(HistoryAct::Print(job.filename.clone()));
        widgets::button(ui, print, ButtonKind::Primary, label, action, s.printer.ready() && !item.deleting);
    }
}

/// The right column, scrolled by `scroll`. Returns its height.
fn column(ui: &mut Ui<Action>, s: &State, item: &Item, r: Rect, scroll: f32) -> f32 {
    let top = r.y - scroll;
    let mut y = top + facts_card(ui, s, &item.job, Rect::new(r.x, top, r.w, 0.0));
    if let Some(details) = item.details.as_ref().filter(|d| !d.lines.is_empty()) {
        y += GAP;
        y += file_card(ui, s, details, Rect::new(r.x, y, r.w, 0.0));
    }
    y - top
}

/// The file, whether it's gone, and VO UI's summary. Returns the card's height.
fn facts_card(ui: &mut Ui<Action>, s: &State, job: &Past, r: Rect) -> f32 {
    let language = s.language();
    let dash = || "—".to_string();
    let time = |at: f64| schedule::past_text(at, s.now, s.twelve_hour, language);
    // A running print's numbers come when it ends.
    let ended = !job.running();
    let span = |seconds: f64| if ended { format::duration(seconds, language) } else { dash() };
    let used = if job.filament_used > 0.0 { format::length(job.filament_used, language) } else { dash() };
    let facts = [
        ("start_time", time(job.start_time)),
        ("end_time", job.end_time.map_or_else(dash, time)),
        ("print_duration", span(job.print_duration)),
        ("total_duration", span(job.total_duration)),
        ("filament_used", used),
    ];
    let rows = facts.len().div_ceil(2) as f32;
    let h = PAD + lh(14.0) + 10.0 + rows * FACT_H + (rows - 1.0) * 10.0 + PAD;
    widgets::card(ui, Rect::new(r.x, r.y, r.w, h));
    let (ink, ink_3) = (ui.theme.ink, ui.theme.ink_3);
    let inner = Rect::new(r.x + PAD, r.y + PAD, r.w - 2.0 * PAD, h - 2.0 * PAD);
    let mut room = inner.w;
    if !job.exists {
        let gone = history_text::text(language, "history.job.file_deleted", &[]);
        let w = widgets::chip_width(ui, &gone);
        widgets::chip(ui, inner.right() - w, inner.y + lh(14.0) / 2.0, &gone);
        room -= w + 10.0;
    }
    widgets::text_fit(ui, inner.x, inner.y, lh(14.0), &job.filename, TextStyle::new(14.0, REGULAR), ink_3, room);
    let w = (inner.w - GAP) / 2.0;
    for (i, (key, value)) in facts.iter().enumerate() {
        let x = inner.x + (i % 2) as f32 * (w + GAP);
        let y = inner.y + lh(14.0) + 10.0 + (i / 2) as f32 * (FACT_H + 10.0);
        let label = history_text::text(language, &format!("history.columns.{key}"), &[]).to_uppercase();
        // The last has the whole row, for its label in Russian.
        let w = if i + 1 == facts.len() { inner.right() - x } else { w };
        widgets::text_fit(ui, x, y, lh(12.5), &label, widgets::SECTION_LABEL, ink_3, w);
        widgets::text_fit(ui, x, y + lh(12.5), lh(17.0), value, TextStyle::new(17.0, BOLD), ink, w);
    }
    h
}

/// The file's slicer data. Returns the card's height.
fn file_card(ui: &mut Ui<Action>, s: &State, details: &Details, r: Rect) -> f32 {
    let language = s.language();
    let head = PAD + lh(12.5) + 4.0;
    let h = head + details.lines.len() as f32 * LINE_H + 6.0;
    widgets::card(ui, Rect::new(r.x, r.y, r.w, h));
    let (ink, ink_2, line) = (ui.theme.ink, ui.theme.ink_2, ui.theme.line);
    let (x, right) = (r.x + PAD, r.right() - PAD);
    widgets::section_label(ui, x, r.y + PAD, &history_text::text(language, "history.job.file", &[]));
    for (row, (i, value)) in details.lines.iter().enumerate() {
        let y = r.y + head + row as f32 * LINE_H;
        // Off the screen, as most lines of a long list are.
        if y > content().bottom() || y + LINE_H < content().y {
            continue;
        }
        if row > 0 {
            ui.push(Step::Box { r: Rect::new(x, y, right - x, 1.0), radius: 0.0, fill: line, ring: None });
        }
        let (_, label, kind) = DETAILS[*i];
        let label = history_text::text(language, label, &[]);
        let ty = y + (LINE_H - lh(15.0)) / 2.0;
        let w = widgets::text_fit(ui, x, ty, lh(15.0), &label, TextStyle::new(15.0, REGULAR), ink_2, 270.0);
        match value {
            Detail::Colors(colors) => {
                for (n, color) in colors.iter().take(12).rev().enumerate() {
                    let dot = Rect::new(right - 16.0 - n as f32 * 20.0, y + (LINE_H - 16.0) / 2.0, 16.0, 16.0);
                    ui.push(Step::Box { r: dot, radius: 8.0, fill: *color, ring: Some(Ring::inset(line, 1.0)) });
                }
            }
            value => {
                let style = TextStyle::new(15.0, SEMIBOLD);
                let text = detail_text(kind, value, s.now, s.twelve_hour, language);
                let text = ui.fit(&text, &style, right - x - w - 16.0);
                widgets::text_right(ui, right, ty, lh(15.0), &text, style, ink);
            }
        }
    }
    h
}

/// Over the page: Delete's question, in VO UI's words.
pub fn over(ui: &mut Ui<Action>, s: &State, item: &Item) {
    if !item.asking {
        return;
    }
    let (language, job) = (s.language(), &item.job);
    let time = schedule::past_text(job.start_time, s.now, s.twelve_hour, language);
    let name = format::display_name(&job.filename);
    let question = history_text::text(language, "history.job.delete_title", &[]);
    let body = history_text::text(language, "history.job.delete_body", &[("name", &name), ("time", &time)]);
    let (keep, delete) = (Label::new(ui.tr("Cancel"), 17.0), Label::new(ui.tr("Delete"), 17.0));
    widgets::confirm_body(
        ui,
        crate::screens::frame::screen(),
        &question,
        &body,
        keep,
        (delete, ButtonKind::Danger),
        act(HistoryAct::DeleteAnswer(false)),
        act(HistoryAct::DeleteAnswer(true)),
    );
}

/// The tab of a fixture. The list is `history`, as `server.history.list` answers, with `more` true for older prints
/// still to be read, or `history_fault`, Moonraker's words or true without its history component.
/// `view.history` is `{"item": "<job id>", "asking": true, "scroll": 40}`, or with only `scroll` the list's.
pub fn from_fixture(s: &mut State, v: &serde_json::Value) -> HistoryView {
    let (list, view) = (&v["history"], &v["view"]["history"]);
    if v["view"]["files"]["tab"] == "history" && list.is_object() {
        s.history.begin(list, usize::MAX);
        s.history.end = list["more"] != true;
    }
    s.history.fault = match &v["history_fault"] {
        serde_json::Value::String(message) => Some(Fault::Message(message.clone())),
        serde_json::Value::Bool(true) => Some(Fault::NoComponent),
        _ => None,
    };
    let scroll = view["scroll"].as_f64().unwrap_or(0.0) as f32;
    let jobs = list["jobs"].as_array().into_iter().flatten();
    let Some(job) = view["item"].as_str().and_then(|id| jobs.into_iter().find(|job| job["job_id"] == id)) else {
        return HistoryView { item: None, scroll };
    };
    let item = Past::parse(job).map(|past| Item {
        details: Some(Details::parse(job)),
        asked: true,
        asking: view["asking"] == true,
        scroll,
        ..Item::new(past)
    });
    HistoryView { item, scroll: 0.0 }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::gfx::color::Theme;
    use crate::gfx::text::Fonts;
    use serde_json::json;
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

    fn page(s: &State, v: &View) -> (String, Vec<Action>) {
        drawn(s, |ui| draw_item(ui, s, shown(v).unwrap()))
    }

    #[test]
    fn a_row_opens_its_print_and_says_how_it_went() {
        let (s, v) = load("history.json");
        let (text, hits) = drawn(&s, |ui| draw(ui, &s, &v.history));
        let open = |job: &Past| act(HistoryAct::Open(job.job_id.clone()));
        let want: Vec<Action> = visible_jobs(&s, &v.history).iter().map(open).collect();
        assert_eq!(hits, want);
        for want in ["planter_ribbed", "Completed", "Cancelled", "Klippy shutdown", " · 4 h 12 m · 12.81 m"] {
            assert!(text.contains(want), "{want:?} in {text}");
        }
        let running = s.history.jobs.iter().find(|j| j.running()).unwrap();
        assert!(!facts(&s, running).contains('·'), "nothing is counted for a running print");
    }

    #[test]
    fn older_prints_are_read_before_the_list_ends() {
        let (mut s, _) = load("history.json");
        s.history.jobs = (0..3).flat_map(|_| s.history.jobs.clone()).collect();
        let at = |scroll| near_end(&s, &HistoryView { item: None, scroll });
        assert!(!s.history.end && !at(0.0) && at(max_scroll(&s)));
        assert_eq!(
            max_scroll(&s),
            (s.history.jobs.len() + 1) as f32 * ROW_H - content().h,
            "with the row that says so"
        );
    }

    #[test]
    fn an_empty_list_says_why() {
        let mut s = State { connected: true, ..State::default() };
        let mut text = |change: &dyn Fn(&mut State)| {
            change(&mut s);
            drawn(&s, |ui| draw(ui, &s, &HistoryView::default()))
        };
        assert_eq!(text(&|_| {}).0, "Loading…");
        assert_eq!(text(&|s| s.history.read = true).0, "No print history yet.");
        let (words, hits) = text(&|s| s.history.fault = Some(Fault::Message("Database busy".into())));
        assert_eq!((words.as_str(), hits), ("Database busy|Try again", vec![act(HistoryAct::Again)]));
        let (words, hits) = text(&|s| s.history.fault = Some(Fault::NoComponent));
        assert!(words.starts_with("Moonraker’s history component") && hits.is_empty(), "{words}");
        assert_eq!(text(&|s| s.connected = false).0, "Offline");
    }

    #[test]
    fn the_page_has_the_prints_numbers_and_its_files() {
        let (s, v) = load("history-item.json");
        let (text, hits) = page(&s, &v);
        for want in ["STARTED|", "TOTAL DURATION|", "USED FILAMENT|12.81 m", "FILE|", "Layer height|0.2 mm"] {
            assert!(text.contains(want), "{want:?} in {text}");
        }
        assert!(hits.contains(&act(HistoryAct::Print("planter_ribbed.gcode".into()))));
        assert!(hits.contains(&act(HistoryAct::Delete)));
    }

    #[test]
    fn print_again_shows_only_when_its_file_can_be_printed_or_queued() {
        let (mut s, mut v) = load("history-item.json");
        let print = |s: &State, v: &View| {
            let (text, hits) = page(s, v);
            let offered = hits.iter().any(|a| matches!(a, Action::History(HistoryAct::Print(_))));
            (offered, text.contains("Print again"), text.contains("Add to queue"))
        };
        assert_eq!(print(&s, &v), (true, true, false));
        s.printer.merge(&json!({"print_stats": {"state": "printing"}}));
        assert_eq!(print(&s, &v), (true, false, true), "a running print leaves only the queue");
        let queue = s.printer.status.remove("vo_print_queue");
        assert_eq!(print(&s, &v), (false, false, false), "and nothing on a printer without one");
        s.printer.merge(&json!({"print_stats": {"state": "standby"}, "vo_print_queue": queue}));
        s.printer.klippy = Klippy::Shutdown;
        assert!(!print(&s, &v).0);
        s.printer.klippy = Klippy::Ready;
        v.history.item.as_mut().unwrap().job.exists = false;
        let (text, _) = page(&s, &v);
        assert!(!print(&s, &v).1 && text.contains("File deleted"), "{text}");
    }

    #[test]
    fn delete_asks_in_vo_uis_words() {
        let (s, v) = load("history-delete.json");
        let (text, hits) = drawn(&s, |ui| over(ui, &s, shown(&v).unwrap()));
        assert!(text.contains("Delete this job?") && text.contains("The file stays."), "{text}");
        assert!(hits.contains(&act(HistoryAct::DeleteAnswer(false))));
        assert_eq!(hits.last(), Some(&act(HistoryAct::DeleteAnswer(true))));
    }
}
