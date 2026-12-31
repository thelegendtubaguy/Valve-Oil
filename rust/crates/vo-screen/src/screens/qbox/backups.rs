//! A slot's backup order stays local until Save.

use super::BoxAction;
use crate::data::box_model::{self as model, BoxModel};
use crate::data::printer::Printer;
use crate::data::qbox::Slot;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::TextStyle;
use crate::screens::frame::{content, RAIL};
use crate::screens::{scroll, Action};
use crate::ui::frame::Ui;
use crate::ui::step::{Ring, Step};
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, REGULAR};

const OBJECT: &str = "vo_box_runout_continue";
const ROW: f32 = 52.0;
const GAP: f32 = 8.0;
fn source_row() -> Rect {
    Rect::new(content().x, content().y, content().w, ROW)
}
fn foot_row() -> Rect {
    Rect::new(content().x, content().y + content().h - ROW, content().w, ROW)
}
fn list_rect() -> Rect {
    Rect::new(content().x, source_row().y + ROW + 12.0, content().w, content().h - 2.0 * (ROW + 12.0))
}

/// The printer-confirmed backup state for one source slot. A candidates key, including an empty list, proves this
/// firmware supports editing that source.
#[derive(Clone, Debug, PartialEq)]
pub struct Source {
    pub order: Vec<usize>,
    pub candidates: Vec<usize>,
}

/// Reads only the documented Klipper contract. Missing support, an unavailable editor, or a missing source key offers
/// no control rather than guessing from the filament list.
pub fn source(p: &Printer, slot: usize) -> Option<Source> {
    let status = p.status.get(OBJECT)?;
    if !status.get("backup_editable")?.as_bool()? {
        return None;
    }
    let key = slot.to_string();
    let numbers = |field: &str| -> Option<Vec<usize>> {
        Some(
            status
                .get(field)?
                .get(&key)?
                .as_array()?
                .iter()
                .filter_map(serde_json::Value::as_u64)
                .map(|n| n as usize)
                .collect(),
        )
    };
    Some(Source { order: numbers("backup_orders").unwrap_or_default(), candidates: numbers("backup_candidates")? })
}

/// The local draft. It never changes the printer until Save.
#[derive(Clone, Debug, PartialEq)]
pub struct Editor {
    pub source: usize,
    pub order: Vec<usize>,
    pub original: Source,
    top: f32,
    drag: Option<Drag>,
}

#[derive(Clone, Copy, Debug, PartialEq)]
enum Drag {
    Order(usize),
    Scroll(f32),
}

impl Editor {
    pub fn open(source: usize, state: Source) -> Editor {
        Editor { source, order: state.order.clone(), original: state, top: 0.0, drag: None }
    }

    pub fn can_save(&self) -> bool {
        self.order != self.original.order && self.order.iter().all(|i| self.original.candidates.contains(i))
    }

    fn content_height(&self) -> f32 {
        let added = self.order.len();
        let candidates = self.original.candidates.iter().filter(|slot| !self.order.contains(slot)).count();
        let candidate_header = if candidates > 0 { ROW + GAP } else { 0.0 };
        added as f32 * (ROW + GAP) + candidate_header + candidates as f32 * (ROW + GAP)
    }

    fn max_top(&self) -> f32 {
        scroll::overflow(self.content_height(), list_rect().h)
    }

    fn row_y(&self, index: usize) -> f32 {
        list_rect().y + index as f32 * (ROW + GAP) - self.top
    }

    pub fn press(&mut self, x: f32, y: f32) {
        if !list_rect().contains(x, y) {
            self.drag = None;
            return;
        }
        let handles = if self.order.len() > 1 { self.order.as_slice() } else { &[] };
        self.drag = handles
            .iter()
            .enumerate()
            .find_map(|(index, slot)| {
                Rect::new(list_rect().x, self.row_y(index), 56.0, ROW).contains(x, y).then_some(Drag::Order(*slot))
            })
            .or(Some(Drag::Scroll(self.top)));
    }

    pub fn drag(&mut self, from: (f32, f32), to: (f32, f32)) -> bool {
        match self.drag {
            Some(Drag::Order(slot)) => {
                let Some(from_index) = self.order.iter().position(|candidate| *candidate == slot) else { return false };
                let at = ((to.1 - list_rect().y + self.top) / (ROW + GAP)).floor().max(0.0) as usize;
                let to_index = at.min(self.order.len().saturating_sub(1));
                if from_index == to_index {
                    return false;
                }
                self.order.remove(from_index);
                self.order.insert(to_index, slot);
                true
            }
            Some(Drag::Scroll(base)) => {
                let max = self.max_top();
                scroll::pixels(&mut self.top, base, from.1, to.1, max)
            }
            None => false,
        }
    }

    pub fn add(&mut self, slot: usize) {
        if self.original.candidates.contains(&slot) && !self.order.contains(&slot) {
            self.order.push(slot);
            self.top = self.top.min(self.max_top());
        }
    }

    pub fn remove(&mut self, slot: usize) {
        self.order.retain(|candidate| *candidate != slot);
        self.top = self.top.min(self.max_top());
    }
}

pub fn draw(ui: &mut Ui<Action>, b: &BoxModel, editor: &Editor, current: bool) {
    let t = ui.theme;
    let hits = ui.hit_count();
    for (index, slot) in editor.order.iter().enumerate() {
        let y = editor.row_y(index);
        if y + ROW > list_rect().y && y < list_rect().bottom() {
            let available = editor.original.candidates.contains(slot);
            let handle = editor.order.len() > 1;
            row(
                ui,
                Rect::new(list_rect().x, y, list_rect().w, ROW),
                index + 1,
                b.slot(*slot).filter(|_| available),
                *slot,
                handle,
            );
        }
    }
    let candidates: Vec<usize> =
        editor.original.candidates.iter().copied().filter(|slot| !editor.order.contains(slot)).collect();
    let mut index = editor.order.len();
    if candidates.is_empty() && index == 0 {
        widgets::section_label(ui, list_rect().x, list_rect().y, ui.tr("No matching spools"));
    }
    if !candidates.is_empty() {
        let y = editor.row_y(index);
        widgets::section_label(ui, list_rect().x, y, ui.tr("Add backup"));
        index += 1;
        for slot in candidates {
            let y = editor.row_y(index);
            if y + ROW > list_rect().y && y < list_rect().bottom() {
                candidate_row(ui, Rect::new(list_rect().x, y, list_rect().w, ROW), b.slot(slot), slot);
            }
            index += 1;
        }
    }
    scroll::clip(ui, list_rect(), hits, RAIL);
    widgets::card(ui, source_row());
    widgets::section_label(ui, source_row().x + 14.0, source_row().center_y() - lh(12.5) / 2.0, ui.tr("Source"));
    if let Some(slot) = b.slot(editor.source) {
        slot_line(ui, slot, source_row().x + 104.0, source_row().y + 8.0, source_row().w - 120.0, false);
    }

    let save = Rect::new(foot_row().right() - 140.0, foot_row().y, 140.0, foot_row().h);
    if !current || editor.order.len() > 1 {
        let hint = ui.tr(if current { "Drag to reorder" } else { "Reopen to refresh" });
        widgets::centered_label(ui, foot_row().inset_xy(save.w, 0.0), &Label::new(hint, 15.0), REGULAR, 0.0, t.ink_2);
    }
    widgets::button(
        ui,
        save,
        ButtonKind::Primary,
        Label::new(ui.tr("Save"), 17.0),
        BoxAction::BackupSave.into(),
        current && editor.can_save(),
    );
}

/// A backup in the order. One backup alone has nothing to reorder, so it has no handle.
fn row(ui: &mut Ui<Action>, r: Rect, number: usize, slot: Option<&Slot>, action_slot: usize, handle: bool) {
    let t = ui.theme;
    widgets::card(ui, r);
    if handle {
        ui.push(Step::Icon { icon: Icon::Move, x: r.x + 18.0, y: r.center_y() - 10.0, size: 20.0, color: t.ink_3 });
    }

    widgets::text(
        ui,
        r.x + 56.0,
        r.center_y() - lh(17.0) / 2.0,
        lh(17.0),
        &number.to_string(),
        TextStyle::new(17.0, BOLD),
        t.accent_ink,
    );
    if let Some(slot) = slot {
        slot_line(ui, slot, r.x + 92.0, r.y + 8.0, r.w - 160.0, true);
    } else {
        let label = format!("{} · {}", crate::data::qbox::slot_label(action_slot), ui.tr("Unavailable"));
        widgets::text(ui, r.x + 92.0, r.y + 16.0, lh(17.0), &label, TextStyle::new(17.0, BOLD), t.warn);
    }
    {
        let remove = Rect::new(r.right() - 52.0, r.y + 4.0, 48.0, 44.0);
        widgets::button(
            ui,
            remove,
            ButtonKind::Plain,
            Label::new("", 16.0).icon(Icon::X, 18.0),
            BoxAction::BackupRemove(action_slot).into(),
            true,
        );
    }
}

fn candidate_row(ui: &mut Ui<Action>, r: Rect, slot: Option<&Slot>, index: usize) {
    widgets::button(ui, r, ButtonKind::Plain, Label::new("", 16.0), BoxAction::BackupAdd(index).into(), true);
    if let Some(slot) = slot {
        let t = ui.theme;
        ui.push(Step::Icon { icon: Icon::Plus, x: r.x + 18.0, y: r.center_y() - 9.0, size: 18.0, color: t.accent_ink });
        slot_line(ui, slot, r.x + 52.0, r.y + 8.0, r.w - 68.0, true);
    }
}

fn slot_line(ui: &mut Ui<Action>, slot: &Slot, x: f32, y: f32, width: f32, dim: bool) {
    let t = ui.theme;
    let color = slot.color.unwrap_or(t.inset);
    ui.push(Step::Box {
        r: Rect::new(x, y + 4.0, 34.0, 34.0),
        radius: 9.0,
        fill: color,
        ring: Some(Ring::inset(t.line, 1.0)),
    });
    let label = &slot.label;
    widgets::text(ui, x + 44.0, y, lh(16.0), label, TextStyle::new(16.0, BOLD), if dim { t.ink } else { t.accent_ink });
    let name = model::filament_name(slot, ui.locale()).unwrap_or_else(|| ui.tr("Unknown filament").into());
    widgets::text_fit(
        ui,
        x + 44.0,
        y + lh(16.0),
        lh(14.0),
        &name,
        TextStyle::new(14.0, REGULAR),
        t.ink_2,
        width - 44.0,
    );
}

/// The editor is shown only from a page that has a live editable contract source, and only when the slot has a
/// saved order or a spool to add.
pub fn open(p: &Printer, slot: usize) -> Option<Editor> {
    source(p, slot)
        .filter(|state| !state.order.is_empty() || !state.candidates.is_empty())
        .map(|state| Editor::open(slot, state))
}
