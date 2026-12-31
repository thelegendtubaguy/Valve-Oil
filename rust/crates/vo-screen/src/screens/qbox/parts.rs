//! Pieces the Box pages share: VO UI's spool with the slot on its hub, small pills, and grids of choices that show
//! every option, as VO UI's `PillRow`.

use crate::data::box_model::{self as model, BoxModel};
use crate::data::qbox::Slot;
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::gfx::text::TextStyle;
use crate::screens::Action;
use crate::ui::frame::Ui;
use crate::ui::step::Step;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, CONTROL};

/// Keep the entire row available for the slot controls.
/// The tag hint's size over a slot panel's buttons.
pub const HINT: f32 = 14.0;

pub fn rfid_hint(ui: &mut Ui<Action>, b: &BoxModel, row: Rect) {
    let h = lh(HINT);
    let hint = model::rfid_hint(b, ui.locale());
    widgets::text(ui, row.x, row.y - 8.0 - h, h, &hint, TextStyle::new(HINT, CONTROL), ui.theme.ink_2);
}

/// VO UI's `Spool` for a slot, `size` across and centred at (cx, cy): the filament's colors and windings, the loaded
/// ring, the slot's label on the hub when `label`, what's `left` on it, and the dashed orange ring while its tag is read.
pub fn slot_spool(
    ui: &mut Ui<Action>,
    (cx, cy): (f32, f32),
    size: f32,
    slot: &Slot,
    loaded: bool,
    label: bool,
    left: Option<f32>,
) {
    let loaded = loaded && slot.present && !slot.look.is_empty();
    widgets::spool_left(ui, (cx, cy), size, slot.look, slot.present, loaded, left);
    spool_label(ui, cx, cy, size, slot, label);
}

/// The external spool while its filament isn't at the toolhead (`box_model::external_idle`): an empty spool.
pub fn idle_spool(ui: &mut Ui<Action>, cx: f32, cy: f32, size: f32, slot: &Slot) {
    widgets::spool(ui, cx, cy, size, slot.look, false, false);
    spool_label(ui, cx, cy, size, slot, false);
}

fn spool_label(ui: &mut Ui<Action>, cx: f32, cy: f32, size: f32, slot: &Slot, label: bool) {
    let r = size / 2.0;
    if label {
        let colored = slot.present && !slot.look.is_empty();
        let fs = (r * 0.42).round().max(8.0);
        let (weight, color) = if colored { (BOLD, ui.theme.ink) } else { (650, ui.theme.ink_3) };
        let style = TextStyle::new(fs, weight);
        let w = ui.measure(&slot.label, &style);
        ui.push(Step::Text { x: cx - w / 2.0, baseline: cy + fs * 0.36, text: slot.label.clone(), style, color });
    }
    if slot.reading {
        let orange = ui.theme.warn;
        ui.push(Step::Circle { cx, cy, r: r + 1.0, fill: None, stroke: Some((orange, 2.0, Some((9.0, 6.0)))) });
    }
}

/// A `.pill` at `size` px with its top-left at (x, y), in `fill` (none when transparent) and `ink`. Returns its width.
pub fn pill(ui: &mut Ui<Action>, x: f32, y: f32, s: &str, size: f32, fill: Color, ink: Color) -> f32 {
    let w = pill_width(ui, s, size);
    let h = lh(size) + 8.0;
    if fill.a > 0 {
        ui.push(Step::Box { r: Rect::new(x, y, w, h), radius: h / 2.0, fill, ring: None });
    }
    widgets::text(ui, x + 9.0, y + 4.0, lh(size), s, TextStyle::new(size, CONTROL), ink);
    w
}

pub fn pill_width(ui: &Ui<Action>, s: &str, size: f32) -> f32 {
    9.0 + ui.measure(s, &TextStyle::new(size, CONTROL)) + 11.0
}

/// How tall a grid of `n` chips `h` tall is, `cols` across with 8 px between them.
pub fn grid_height(n: usize, cols: usize, h: f32) -> f32 {
    let rows = n.div_ceil(cols.max(1));
    if rows == 0 {
        0.0
    } else {
        rows as f32 * (h + GAP) - GAP
    }
}

const GAP: f32 = 8.0;

/// Every option as equal chips `h` tall, `cols` across `r`'s width from its top, with the picked one chosen. Nothing
/// is held back behind More: a grid taller than its page scrolls (`r.y` is the top as scrolled) in `shown`, and only
/// the rows that reach into it are recorded.
pub fn chip_grid(
    ui: &mut Ui<Action>,
    r: Rect,
    shown: Option<Rect>,
    cols: usize,
    h: f32,
    size: f32,
    options: &[(String, String)],
    value: Option<&str>,
    make: impl Fn(String) -> Action,
    enabled: bool,
) {
    let style = TextStyle::new(size, CONTROL);
    let w = (r.w - GAP * (cols as f32 - 1.0)) / cols as f32;
    for (i, (v, text)) in options.iter().enumerate() {
        let cell = Rect::new(r.x + (i % cols) as f32 * (w + GAP), r.y + (i / cols) as f32 * (h + GAP), w, h);
        // A chip's ring and edge reach a pixel or two past it.
        if shown.is_some_and(|v| cell.bottom() + GAP < v.y || cell.y - GAP > v.bottom()) {
            continue;
        }
        let kind = if value == Some(v.as_str()) { ButtonKind::On } else { ButtonKind::Plain };
        let fitted = ui.fit(text, &style, w - 12.0);
        widgets::button(ui, cell, kind, Label::new(&fitted, size), make(v.clone()), enabled);
    }
}
