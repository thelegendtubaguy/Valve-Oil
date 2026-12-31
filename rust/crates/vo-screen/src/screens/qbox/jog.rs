//! Moving a Box slot's filament by hand, as VO UI's Pull back and Feed on the slot's panel do. The slot's row of buttons
//! has no room for both at a size to press again and again, so they have a page of their own here.

use super::parts::slot_spool;
use super::BoxAction;
use crate::data::box_model::{self as model, BoxModel};
use crate::data::qbox::Slot;
use crate::data::state::State;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::TextStyle;
use crate::screens::frame::content;
use crate::screens::Action;
use crate::ui::frame::Ui;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, REGULAR};

/// How far a tap moves the filament, in mm, as in VO UI.
pub const DISTANCE: i32 = 10;
const GAP: f32 = 12.0;
const HEAD_H: f32 = 104.0;
const BUTTON_H: f32 = 132.0;

pub fn draw(ui: &mut Ui<Action>, s: &State, b: &BoxModel, slot: &Slot) {
    let t = ui.theme;
    let (head, rest) = content().split_top(HEAD_H, GAP);
    widgets::card(ui, head);
    let inner = head.inset(16.0);
    let size = inner.h;
    let loaded = b.base.loaded == Some(slot.index);
    let at = (inner.x + size / 2.0, inner.center_y());
    slot_spool(ui, at, size, slot, loaded, true, s.slot_left(slot.index));
    let x = inner.x + size + 16.0;
    let y = inner.center_y() - (lh(20.0) + lh(15.0)) / 2.0;
    let name = if slot.present { model::filament_name(slot, ui.locale()) } else { Some(ui.tr("Empty").into()) };
    let name = name.unwrap_or_else(|| ui.tr("Unknown filament").into());
    widgets::text_fit(ui, x, y, lh(20.0), &name, TextStyle::new(20.0, BOLD), t.ink, inner.right() - x);
    let place = model::overline(b, slot, ui.locale());
    let style = TextStyle::new(15.0, REGULAR);
    widgets::text_fit(ui, x, y + lh(20.0), lh(15.0), &place, style, t.ink_2, inner.right() - x);

    // Left and right as the filament runs in VO UI's path, from the slot to the toolhead.
    let on = model::slot_actions(b, slot).jog;
    let row = rest.split_top(BUTTON_H, 0.0).0;
    let w = (row.w - GAP) / 2.0;
    let ways = [
        ("Pull back {mm} mm", "Toward the spool", Icon::ArrowLeft, -DISTANCE),
        ("Feed {mm} mm", "Toward the toolhead", Icon::ArrowRight, DISTANCE),
    ];
    for (i, (label, toward, icon, distance)) in ways.into_iter().enumerate() {
        let r = Rect::new(row.x + i as f32 * (w + GAP), row.y, w, row.h);
        let label = ui.tr(label).replace("{mm}", &DISTANCE.to_string());
        let label = Label::new(&label, 20.0).icon(icon, 24.0);
        widgets::button(ui, r, ButtonKind::Plain, label, BoxAction::Jog(slot.index, distance).into(), on);
        let line = Rect::new(r.x, r.bottom() + 6.0, r.w, lh(15.0));
        widgets::centered_label(ui, line, &Label::new(ui.tr(toward), 15.0), REGULAR, 0.0, t.ink_2);
    }
}
