//! The fitted hotend, over the screen it's opened from (Filament, Settings → Printer, or the print options): one tap for
//! a type and a nozzle size, and a page with the keyboard to add one that isn't listed. VO UI's
//! `components/tune/HotendChoice.tsx` does the same.

use super::frame::{content, screen, BAR, RAIL};
use super::scroll::Rows;
use super::{klipper, Action, Tab};
use crate::data::hotends::{self, Hotend, NAME_LENGTH, SIZES};
use crate::data::state::State;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::TextStyle;
use crate::ui::frame::Ui;
use crate::ui::keyboard::{self, Key, Keys};
use crate::ui::step::{Ring, Step};
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, SEMIBOLD};
use serde_json::Value;

/// What − and + change the nozzle size by, in hundredths of a mm.
const SIZE_STEP: u32 = 5;

/// The choice, while it's open. Klipper keeps the hotends and which one is fitted.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct HotendView {
    pub open: bool,
    /// The tab it was opened on.
    pub tab: Tab,
    /// The first line shown, and where a drag of the lines began.
    pub top: usize,
    pub drag_from: Option<usize>,
    /// The nozzle size to offer for one that's added, in hundredths of a mm.
    pub offered: u32,
    pub adding: Option<Adding>,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Adding {
    pub keys: Keys,
    pub size: u32,
}

#[derive(Clone, Debug, PartialEq)]
pub enum Act {
    /// Open the list, with the nozzle size in mm to offer for one that's added.
    Open(f64),
    Close,
    Choose(String),
    /// Open the page that adds one, or go back to the list.
    Add(bool),
    Key(Key),
    /// − (false) or + (true) on the size.
    Step(bool),
    Done,
    /// Ask before removing the operator's hotends of a type.
    AskRemove(String),
    Remove(String),
    /// A touch beside the buttons.
    Nothing,
}

fn act(a: Act) -> Action {
    Action::Hotend(a)
}

/// Whether the choice shows. Klipper's own page covers everything while it's stopped.
pub fn shown(s: &State, view: &HotendView) -> bool {
    view.open && !klipper::shown(s)
}

/// The button that opens the choice, with the fitted hotend on it, its right edge at `right`.
pub fn entry(ui: &mut Ui<Action>, s: &State, right: f32, cy: f32) {
    if let Some(fitted) = hotends::fitted(&s.printer, s.language()) {
        // The size stays after a name that's too long.
        let style = TextStyle::new(17.0, widgets::CONTROL);
        let size = fitted.label(s.language())[fitted.name.len()..].to_string();
        let most = 320.0;
        let label = ui.fit(&fitted.name, &style, most - ui.measure(&size, &style)).to_string() + &size;
        super::settings::open_button_within(ui, (right, cy), &label, most, act(Act::Open(0.4)), hotends::free(s));
    }
}

const ROW: f32 = 60.0;
const PAD: f32 = 20.0;
const FOOT: f32 = 52.0;
const COLS: usize = 4;
const CELL: Rect = Rect { x: 0.0, y: 6.0, w: 84.0, h: 48.0 };
const CELL_GAP: f32 = 8.0;
/// QIDI's sizes line up under each other. A type with any other size, or one twice, shows its own in order.
const COLUMNS: [f64; COLS] = [0.2, 0.4, 0.6, 0.8];

/// A line of the list: up to four sizes, with the type's name on its first.
struct Line {
    name: Option<(String, bool)>,
    cells: Vec<(usize, Hotend)>,
}

fn lines(s: &State) -> Vec<Line> {
    let mut out = Vec::new();
    for t in hotends::types(&s.printer, s.language()) {
        let column = |h: &Hotend| COLUMNS.iter().position(|size| (size - h.size).abs() < 0.001);
        let mut name = Some((t.name.clone(), hotends::removable(s, &t).is_some()));
        let twice = t.hotends.windows(2).any(|pair| column(&pair[0]) == column(&pair[1]));
        let lined = !twice && t.hotends.iter().all(|h| column(h).is_some());
        for chunk in t.hotends.chunks(COLS) {
            let cells = chunk.iter().enumerate();
            let cells = cells.map(|(i, h)| (if lined { column(h).unwrap_or(i) } else { i }, h.clone())).collect();
            out.push(Line { name: name.take(), cells });
        }
    }
    out
}

/// The list's card, and its lines' room in it.
fn list(count: usize) -> (Rect, Rows) {
    let area = screen();
    let head = PAD + lh(21.0) + 8.0;
    let most = ((area.h - 24.0 - head - 12.0 - FOOT - PAD) / ROW).floor();
    let h = (count as f32).min(most) * ROW;
    let card = area.center(680.0, head + h + 12.0 + FOOT + PAD);
    (card, Rows { area: Rect::new(card.x + PAD, card.y + head, card.w - 2.0 * PAD, h), height: ROW })
}

/// Dragging the list scrolls it a line at a time. Returns whether it moved.
pub fn drag(s: &State, view: &mut HotendView, from: (f32, f32), to: (f32, f32)) -> bool {
    let Some(base) = view.drag_from.filter(|_| view.adding.is_none()) else { return false };
    let count = lines(s).len();
    list(count).1.drag(&mut view.top, base, from, to, count)
}

pub fn draw(ui: &mut Ui<Action>, s: &State, view: &HotendView) {
    if !shown(s, view) {
        return;
    }
    match &view.adding {
        Some(adding) => draw_add(ui, s, adding),
        None => draw_list(ui, s, view),
    }
}

fn draw_list(ui: &mut Ui<Action>, s: &State, view: &HotendView) {
    let area = screen();
    let (ink, line) = (ui.theme.ink, ui.theme.line);
    widgets::dim(ui, area);
    ui.hit(area, act(Act::Close));
    let lines = lines(s);
    let (card, rows) = list(lines.len());
    widgets::card(ui, card);
    ui.hit(card, act(Act::Nothing));
    let inner = card.inset(PAD);
    let title = ui.tr("Hotend");
    widgets::text(ui, inner.x, inner.y, lh(21.0), title, TextStyle::new(21.0, BOLD), ink);
    let free = hotends::free(s);
    let fitted = hotends::fitted(&s.printer, s.language()).map(|h| h.id);
    let top = view.top.min(rows.last_top(lines.len()));
    let shown = rows.shown();
    let left = rows.area.right() - COLS as f32 * (CELL.w + CELL_GAP) + CELL_GAP;
    for (i, each) in lines.iter().skip(top).take(shown).enumerate() {
        let y = rows.area.y + i as f32 * ROW;
        if let Some((name, removable)) = &each.name {
            if i > 0 {
                let r = Rect::new(inner.x, y, inner.w, 1.0);
                ui.push(Step::Box { r, radius: 0.0, fill: line, ring: None });
            }
            // The name has the room up to its first size, less Remove's.
            let first = each.cells.iter().map(|(col, _)| *col).min().unwrap_or(0) as f32;
            let end = left + first * (CELL.w + CELL_GAP) - 12.0;
            let room = end - inner.x - if *removable { 56.0 } else { 0.0 };
            let style = TextStyle::new(17.0, SEMIBOLD);
            let w = widgets::text_fit(ui, inner.x, y + (ROW - lh(17.0)) / 2.0, lh(17.0), name, style, ink, room);
            if *removable {
                let r = Rect::new(inner.x + w + 12.0, y + (ROW - 44.0) / 2.0, 44.0, 44.0);
                let label = Label::new("", 16.0).icon(Icon::Trash, 18.0);
                widgets::button(ui, r, ButtonKind::Plain, label, act(Act::AskRemove(name.clone())), true);
            }
        }
        for (col, h) in &each.cells {
            let r = Rect::new(left + *col as f32 * (CELL.w + CELL_GAP), y + CELL.y, CELL.w, CELL.h);
            let kind = if fitted.as_deref() == Some(&h.id) { ButtonKind::On } else { ButtonKind::Plain };
            let size = crate::data::gcode::number(h.size);
            widgets::button(ui, r, kind, Label::new(&size, 18.0), act(Act::Choose(h.id.clone())), free);
        }
    }
    if top + shown < lines.len() {
        widgets::fade_bottom(ui, card, rows.area.bottom());
    }
    let foot = Rect::new(inner.x, inner.bottom() - FOOT, inner.w, FOOT);
    let label = Label::new(ui.tr("Add hotend"), 17.0).icon(Icon::Plus, 20.0);
    let add = foot.split_left(label.width(ui) + 32.0, 0.0).0;
    widgets::button(ui, add, ButtonKind::Plain, label, act(Act::Add(true)), free);
    let label = Label::new(ui.tr("Close"), 17.0);
    let close = foot.split_right((label.width(ui) + 32.0).max(120.0), 0.0).1;
    widgets::button(ui, close, ButtonKind::Plain, label, act(Act::Close), true);
}

/// The page that adds one, in place of everything beside the rail: its name, its nozzle size, and the keyboard.
fn draw_add(ui: &mut Ui<Action>, s: &State, adding: &Adding) {
    let t = ui.theme;
    let (page, line, ink, inset, accent, accent_ink) = (t.page, t.line, t.ink, t.inset, t.accent, t.accent_ink);
    let area = screen();
    let page_area = Rect::new(RAIL, 0.0, area.w - RAIL, area.h);
    ui.push(Step::Box { r: page_area, radius: 0.0, fill: page, ring: None });
    ui.push(Step::Box { r: Rect::new(RAIL, BAR - 1.0, page_area.w, 1.0), radius: 0.0, fill: line, ring: None });
    ui.hit(page_area, act(Act::Nothing));
    let mid = (BAR - 1.0) / 2.0;
    let back = Rect::new(RAIL + 16.0, mid - 19.0, 44.0, 38.0);
    let label = Label::new("", 16.0).icon(Icon::ArrowLeft, 20.0);
    widgets::button(ui, back, ButtonKind::Plain, label, act(Act::Add(false)), true);
    let title = ui.tr("Add hotend");
    let style = TextStyle::new(19.0, BOLD);
    widgets::text(ui, back.right() + 8.0, mid - lh(19.0) / 2.0, lh(19.0), title, style, ink);

    let c = content();
    let row = Rect::new(c.x, c.y, c.w, 52.0);
    let label = Label::new(ui.tr("Add"), 17.0);
    let done = row.split_right((label.width(ui) + 32.0).max(100.0), 0.0).1;
    let ready = hotends::free(s) && !adding.keys.text.trim().is_empty();
    widgets::button(ui, done, ButtonKind::Primary, label, act(Act::Done), ready);
    let more = Rect::new(done.x - 60.0, row.y, 52.0, row.h);
    let less = Rect::new(more.x - 152.0, row.y, 52.0, row.h);
    widgets::button(ui, less, ButtonKind::Plain, Label::new("−", 24.0), act(Act::Step(false)), adding.size > SIZES.0);
    widgets::button(ui, more, ButtonKind::Plain, Label::new("+", 24.0), act(Act::Step(true)), adding.size < SIZES.1);
    let value = format!("{} {}", crate::data::gcode::number(f64::from(adding.size) / 100.0), ui.tr("mm"));
    let style = TextStyle::new(19.0, BOLD);
    let x = (less.right() + more.x) / 2.0 - ui.measure(&value, &style) / 2.0;
    widgets::text(ui, x, row.center_y() - lh(19.0) / 2.0, lh(19.0), &value, style, ink);

    let field = Rect::new(row.x, row.y, less.x - 10.0 - row.x, row.h);
    ui.push(Step::Box { r: field, radius: 12.0, fill: inset, ring: Some(Ring::inset(accent, 1.5)) });
    let style = TextStyle::new(21.0, SEMIBOLD);
    // The end of a long name, where the cursor is.
    let mut text = adding.keys.text.clone();
    while !text.is_empty() && ui.measure(&text, &style) > field.w - 38.0 {
        text.remove(0);
    }
    let w = widgets::text(ui, field.x + 16.0, field.center_y() - lh(21.0) / 2.0, lh(21.0), &text, style, ink);
    let cursor = Rect::new(field.x + 17.0 + w, field.center_y() - 12.0, 2.0, 24.0);
    ui.push(Step::Box { r: cursor, radius: 1.0, fill: accent_ink, ring: None });
    let keys = Rect::new(c.x, row.bottom() + 10.0, c.w, c.bottom() - row.bottom() - 10.0);
    keyboard::keyboard(ui, keys, &adding.keys, |k| act(Act::Key(k)));
}

impl Adding {
    pub fn new(name: &str, size: u32) -> Adding {
        Adding { keys: Keys::new(name, NAME_LENGTH), size: size.clamp(SIZES.0, SIZES.1) }
    }

    pub fn step(&mut self, up: bool) {
        let next = if up { self.size + SIZE_STEP } else { self.size.saturating_sub(SIZE_STEP) };
        self.size = next.clamp(SIZES.0, SIZES.1);
    }
}

/// From a state file's `view.hotend`: `{"open": true, "top": 0, "adding": "Maker HF"}`.
pub fn from_fixture(v: &Value, tab: Tab) -> HotendView {
    HotendView {
        tab,
        open: v["open"].as_bool().unwrap_or(false),
        top: v["top"].as_u64().unwrap_or(0) as usize,
        offered: 40,
        adding: v["adding"].as_str().map(|name| Adding::new(name, 40)),
        drag_from: None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::data::measured::OBJECT;
    use serde_json::json;

    #[test]
    fn a_size_listed_twice_gets_its_own_place() {
        let mut s = State::default();
        s.printer.set_objects(&json!({"objects": [OBJECT]}));
        let own = |id: &str, size: f64| json!({"id": id, "type": "own", "name": "Maker HF", "size": size, "own": true});
        let places = |s: &State| lines(s)[0].cells.iter().map(|(col, _)| *col).collect::<Vec<_>>();
        s.printer.merge(&json!({OBJECT: {"hotends": [own("own1", 0.4), own("own2", 0.8)]}}));
        assert_eq!(places(&s), [1, 3]);
        s.printer.merge(&json!({OBJECT: {"hotends": [own("own1", 0.4), own("own2", 0.8), own("own3", 0.4)]}}));
        assert_eq!(places(&s), [0, 1, 2]);
    }
}
