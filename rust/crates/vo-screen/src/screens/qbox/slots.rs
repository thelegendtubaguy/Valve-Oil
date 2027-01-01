//! The Box page (mockup `box`): the Box tabs with the Box's humidity and temperature and its heater, a tile per slot,
//! and the selected slot's panel with its actions, or the running or failed Box flow. With no Box, the external
//! spool's card on a printer with QIDI's controller. A Box left out of box.cfg because of its firmware gets a tab
//! with a card that says why and what to do (VO UI's `box_left_out_box<N>` warning). A Box in box.cfg left out until it
//! has the Valve Oil Box firmware keeps its slots, marked on its tab and noted in the panel
//! (`box_firmware_not_valve_oil_box<N>`).

use super::parts::{idle_spool, pill, pill_width, slot_spool};
use super::spool::{amounts, grams_ink, spool_icon};
use super::{backups, left_out, selected, unit, BoxAction, BoxView};
use crate::data::box_model::{
    self as model, gnum, heat_left, humidity_level, BoxModel, Humidity, LeftOut, NeedsFirmware, SlotStatus,
};
use crate::data::format;
use crate::data::i18n::Language;
use crate::data::qbox::{Slot, EXTERNAL_SLOT};
use crate::data::spool_library::count;
use crate::data::spoolman::Spool;
use crate::data::state::State;
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::image::{image_id, Image};
use crate::gfx::text::TextStyle;
use crate::screens::frame::content;
use crate::screens::Action;
use crate::ui::frame::Ui;
use crate::ui::segments::{self, Segment};
use crate::ui::step::{Ring, Step};
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, CONTROL, REGULAR, SEMIBOLD};
use std::rc::Rc;

const GAP: f32 = 12.0;
/// The top row: Box tabs 40 tall in the tray's 3 px padding.
const TOP: f32 = 46.0;
/// A slot tile: 10 padding, the 56 spool, 4, the 23.75 type line, 2, the 18.75 brand line, 4, the 28.25 pills, 10.
const TILE: f32 = 158.0;
const SPOOL: f32 = 56.0;
/// A tile's material, brand, and pills.
const KIND: f32 = 19.0;
const BRAND: f32 = 15.0;
const PILL: f32 = 13.5;
/// The slot panel's and external chip's overline, a size up from the section label.
const OVERLINE: TextStyle = TextStyle::new(12.5, BOLD).tracking(0.07);
/// The top row's text, and the slot panel's name, details, notes, and buttons.
const ROW: f32 = 16.0;
const NAME: f32 = 20.0;
const DETAILS: f32 = 15.0;
const NOTE: f32 = 14.0;
const BUTTON: f32 = 17.0;
/// The gold NFC chip in a tile's top-right corner on a slot whose spool was read from a tag, as VO UI's `TagChip`
/// draws it: its plate, the plate's darker edge, and the contact pads' lines.
pub(super) const CHIP: (f32, f32) = (18.0, 14.0);
pub(super) const CHIP_GOLD: Color = Color::hex(0xe6b74a);
const CHIP_EDGE: Color = Color::hex(0x7a5410);
const CHIP_PADS: Color = Color::hex(0x8a6216);

pub fn draw(ui: &mut Ui<Action>, s: &State, b: &BoxModel, v: &BoxView) {
    if b.base.box_count == 0 && b.left_out.is_empty() {
        external_card(ui, s, b);
        return;
    }
    let c = content();
    let unit = unit(b, v);
    let sel = selected(b, v);
    let (top, rest) = c.split_top(TOP, GAP);
    top_row(ui, top, s, b, unit, sel);
    // A Box left out of box.cfg has no slots. Its card shows, or the external spool's panel once that's picked.
    if let Some(l) = left_out(b, unit) {
        match sel.and_then(|i| b.slot(i)) {
            Some(slot) => slot_panel(ui, rest, s, b, slot),
            None => left_out_card(ui, rest, s, l),
        }
        return;
    }
    let (tiles, panel) = rest.split_top(TILE, GAP);
    let w = (tiles.w - 3.0 * GAP) / 4.0;
    for (k, slot) in b.base.slots.iter().filter(|sl| sl.index != EXTERNAL_SLOT && sl.index / 4 + 1 == unit).enumerate()
    {
        let r = Rect::new(tiles.x + k as f32 * (w + GAP), tiles.y, w, tiles.h);
        tile(ui, r, s, b, slot, sel == Some(slot.index));
    }
    if let Some(slot) = sel.and_then(|i| b.slot(i)) {
        slot_panel(ui, panel, s, b, slot);
    }
}

/// Box tabs, the Box's air, the external spool, and the heater button.
fn top_row(ui: &mut Ui<Action>, r: Rect, s: &State, b: &BoxModel, unit: usize, sel: Option<usize>) {
    let t = ui.theme;
    let (ink_2, ink_3) = (t.ink_2, t.ink_3);
    let mid = r.center_y();
    let mut x = r.x;
    // A Box left out of box.cfg gets a tab of its own, marked, which shows its card. While the external spool's panel
    // shows in the card's place, the tab isn't chosen, so a tap goes back to the card.
    let card_shown = left_out(b, unit).is_some() && sel.is_none();
    if b.base.box_count > 1 || !b.left_out.is_empty() {
        let numbers: Vec<usize> = (1..=b.base.box_count).chain(b.left_out.iter().map(|l| l.number)).collect();
        let labels: Vec<String> = numbers.iter().map(|n| format!("Box {n}")).collect();
        let options = labels
            .iter()
            .zip(&numbers)
            .map(|(l, n)| {
                let out = left_out(b, *n).is_some();
                let marked = out || b.needs_firmware.iter().any(|w| w.number == *n);
                let label = Label::new(l.as_str(), ROW);
                Segment {
                    label: if marked { label.icon(Icon::TriangleAlert, 16.0) } else { label },
                    on: *n == unit && (!out || card_shown),
                    action: BoxAction::Unit(*n).into(),
                    enabled: true,
                }
            })
            .collect();
        x += segments::segments(ui, x, r.y, 40.0, 16.0, options) + GAP;
    } else {
        x += widgets::section_label(ui, x, mid - lh(12.5) / 2.0, &format!("Box {unit}")) + GAP;
    }
    let climate = b.climate(unit);
    // The heater button at the right first, so the rest knows where to stop.
    let mut right = r.right();
    if let Some(c) = climate.filter(|c| c.heater.is_some()) {
        let target = c.target.filter(|t| *t > 0.0);
        let text = match (target, heat_left(Some(c), s.now).filter(|l| *l > 0.0)) {
            (Some(t), Some(left)) => match s.language() {
                crate::data::i18n::Language::Hungarian => {
                    format!("Fűtés {} °C · {}", gnum(t), format::duration(left, s.language()))
                }
                crate::data::i18n::Language::English => {
                    format!("Heating {} °C · {}", gnum(t), format::duration(left, s.language()))
                }
                crate::data::i18n::Language::French => {
                    format!("Chauffe {} °C · {}", gnum(t), format::duration(left, s.language()))
                }
                crate::data::i18n::Language::Chinese => {
                    format!("正在加热 {} °C · {}", gnum(t), format::duration(left, s.language()))
                }
                crate::data::i18n::Language::Japanese => {
                    format!("{} °C に加熱中 · {}", gnum(t), format::duration(left, s.language()))
                }
                crate::data::i18n::Language::Russian => {
                    format!("Нагрев до {} °C · {}", gnum(t), format::duration(left, s.language()))
                }
            },
            (Some(t), None) => match s.language() {
                crate::data::i18n::Language::Hungarian => format!("Fűtés {} °C", gnum(t)),
                crate::data::i18n::Language::English => format!("Heating {} °C", gnum(t)),
                crate::data::i18n::Language::French => format!("Chauffe {} °C", gnum(t)),
                crate::data::i18n::Language::Chinese => format!("正在加热 {} °C", gnum(t)),
                crate::data::i18n::Language::Japanese => format!("{} °C に加熱中", gnum(t)),
                crate::data::i18n::Language::Russian => format!("Нагрев до {} °C", gnum(t)),
            },
            (None, _) => ui.tr("Heat").into(),
        };
        let style = TextStyle::new(ROW, CONTROL);
        let w = 16.0 + 18.0 + 7.0 + ui.measure(&text, &style) + 16.0;
        let br = Rect::new(r.right() - w, mid - 22.0, w, 44.0);
        let kind = if target.is_some() { ButtonKind::On } else { ButtonKind::Plain };
        widgets::button(
            ui,
            br,
            kind,
            Label::new(&text, ROW).icon(Icon::Flame, 18.0),
            BoxAction::Heater(unit).into(),
            b.ready,
        );
        right = br.x - GAP;
    }
    if let Some(c) = climate {
        let temp = c.temperature.map(|v| format!("{v:.0} °C"));
        let text = match (c.humidity, &temp) {
            (Some(h), Some(t)) => format!("{h:.0}% · {t}"),
            (Some(h), None) => format!("{h:.0}%"),
            (None, Some(t)) => t.clone(),
            (None, None) => String::new(),
        };
        if !text.is_empty() {
            let (icon, color) = match c.humidity.map(humidity_level) {
                Some(Humidity::Normal) => (Icon::Droplets, t.info),
                Some(Humidity::SlightlyHigh) => (Icon::Droplets, t.warn),
                Some(Humidity::High) => (Icon::Droplets, t.bad),
                None => (Icon::Thermometer, ink_3),
            };
            ui.push(Step::Icon { icon, x, y: mid - 8.5, size: 17.0, color });
            let style = TextStyle::new(ROW, REGULAR);
            x += 17.0 + 6.0 + widgets::text(ui, x + 23.0, mid - lh(ROW) / 2.0, lh(ROW), &text, style, ink_2) + GAP;
        }
    }
    // The external spool, in what's left between.
    if let Some(ext) = b.slot(EXTERNAL_SLOT) {
        let room = right - x;
        if room >= TOP {
            external_chip(ui, Rect::new(x, r.y, room.min(280.0), TOP), s, b, ext, sel == Some(EXTERNAL_SLOT));
        }
    }
}

/// The external spool as a chip beside the Box's air (VO UI's `ExternalRow`).
fn external_chip(ui: &mut Ui<Action>, r: Rect, s: &State, b: &BoxModel, ext: &Slot, on: bool) {
    let t = ui.theme;
    let (fill, ring) =
        if on { (t.accent_tint, Ring::inset(t.accent, 2.0)) } else { (t.inset, Ring::inset(t.line, 1.0)) };
    ui.push(Step::Box { r, radius: 12.0, fill, ring: Some(ring) });
    ui.hit(r, BoxAction::Select(EXTERNAL_SLOT).into());
    let loaded = b.base.loaded == Some(EXTERNAL_SLOT);
    // Not at the toolhead: an empty spool, with the saved filament dimmed, so it doesn't read as a spool on the holder.
    let idle = model::external_idle(b, ext);
    if idle {
        idle_spool(ui, r.x + 8.0 + 15.0, r.center_y(), 34.0, ext);
    } else {
        slot_spool(ui, (r.x + 8.0 + 15.0, r.center_y()), 34.0, ext, loaded && !on, false, s.slot_left(ext.index));
    }
    let tx = r.x + 8.0 + 30.0 + 8.0;
    let tw = r.right() - 8.0 - tx;
    if tw < 24.0 {
        return;
    }
    let (over_h, name_h) = (OVERLINE.size * 1.3, 15.0 * 1.25);
    let top = r.center_y() - (over_h + name_h) / 2.0;
    let label = if loaded {
        ui.tr("External · loaded")
    } else if idle {
        ui.tr("External · not loaded")
    } else {
        ui.tr("External spool")
    };
    let overline = widgets::fitting(ui, &label.to_uppercase(), OVERLINE, tw);
    let fitted = ui.fit(&label.to_uppercase(), &overline, tw);
    widgets::text(ui, tx, top, over_h, &fitted, overline, t.ink_3);
    let (name, color) = match (&ext.name, &ext.kind) {
        (None, None) => (ui.tr("Not set").to_string(), t.ink_3),
        (name, kind) => {
            let n = name.clone().or(kind.clone()).unwrap_or_default();
            let ink = if idle { t.ink_3 } else { t.ink };
            ([ext.vendor.clone(), Some(n)].into_iter().flatten().collect::<Vec<_>>().join(" "), ink)
        }
    };
    widgets::text_fit(ui, tx, top + over_h, name_h, &name, TextStyle::new(15.0, SEMIBOLD), color, tw);
}

/// The NFC chip with its top-left at (x, y): VO UI's `TagChip` plate (13.5 by 10.5 in its 16 viewBox) at 4/3.
fn tag_chip(ui: &mut Ui<Action>, x: f32, y: f32) {
    let (w, h) = CHIP;
    ui.push(Step::Box {
        r: Rect::new(x, y, w, h),
        radius: 3.0,
        fill: CHIP_GOLD,
        ring: Some(Ring::inset(CHIP_EDGE, 1.0)),
    });
    // The middle pad, and three rows to each side of it, as lines from the pad to the plate's edges.
    let pad = Rect::new(x + 6.3, y + 3.7, 5.4, 6.6);
    ui.push(Step::Box { r: pad, radius: 1.2, fill: CHIP_GOLD, ring: Some(Ring::inset(CHIP_PADS, 1.0)) });
    let (top, bottom) = (y + 4.7, y + 9.3);
    let lines = [
        [(x + 1.0, top), (pad.x, top)],
        [(x + 1.0, bottom), (pad.x, bottom)],
        [(pad.right(), top), (x + w - 1.0, top)],
        [(pad.right(), bottom), (x + w - 1.0, bottom)],
        [(x + w / 2.0, y + 1.0), (x + w / 2.0, pad.y)],
        [(x + w / 2.0, pad.bottom()), (x + w / 2.0, y + h - 1.0)],
    ];
    for points in lines {
        ui.push(Step::Polyline { points: Rc::from(points), color: CHIP_PADS, width: 1.0, dash: None });
    }
}

/// A slot tile (mockup `BoxScreen`): the spool with its label, the material and tag mark, the brand, the tool badges,
/// and the slot's state.
fn tile(ui: &mut Ui<Action>, r: Rect, s: &State, b: &BoxModel, slot: &Slot, on: bool) {
    let t = ui.theme;
    let (ink, ink_2, ink_3) = (t.ink, t.ink_2, t.ink_3);
    if on {
        ui.push(Step::Box { r, radius: 14.0, fill: t.surface, ring: Some(Ring::inset(t.accent, 2.0)) });
    } else {
        widgets::card(ui, r);
    }
    ui.hit(r, BoxAction::Select(slot.index).into());
    let inner = r.inset_xy(8.0, 10.0);
    let cx = inner.center_x();
    let loaded = b.base.loaded == Some(slot.index);
    slot_spool(ui, (cx, inner.y + SPOOL / 2.0), SPOOL, slot, loaded, true, s.slot_left(slot.index));
    let mut y = inner.y + SPOOL + 4.0;
    // The material with the tag mark, centred.
    let kind =
        if slot.present { slot.kind.clone().unwrap_or_else(|| ui.tr("Unknown").into()) } else { ui.tr("Empty").into() };
    let style = TextStyle::new(KIND, BOLD);
    let kind_h = KIND * 1.25;
    // A spool read from a tag Valve Oil names gets the gold chip in the corner in place of the tag mark.
    let chip = b.slot_tags.contains_key(&slot.index);
    if chip {
        tag_chip(ui, r.right() - 10.0 - CHIP.0, r.y + 10.0);
    }
    let tag = !chip && b.from_tag.contains_key(&slot.index);
    let mark = if tag { 4.0 + 14.0 } else { 0.0 };
    let fitted = ui.fit(&kind, &style, inner.w - mark);
    let w = ui.measure(&fitted, &style) + mark;
    let x0 = cx - w / 2.0;
    widgets::text(ui, x0, y, kind_h, &fitted, style, ink);
    if tag {
        ui.push(Step::Icon {
            icon: Icon::Nfc,
            x: x0 + w - 14.0,
            y: y + (kind_h - 14.0) / 2.0,
            size: 14.0,
            color: ink_3,
        });
    }
    y += kind_h + 2.0;
    let brand_h = BRAND * 1.25;
    if slot.present {
        // What's left on or used from the slot's spool follows the brand, or that its new tag needs a spool.
        let brand = slot.vendor.clone().unwrap_or_else(|| "—".into());
        let bs = TextStyle::new(BRAND, REGULAR);
        let extra = match spool_of(s, slot) {
            Some(SlotSpool::Spool(sp)) if s.own_spools() => Some((count(sp, s.language()), grams_ink(ui, sp, ink_2))),
            Some(SlotSpool::Uncounted) => Some((count(&Spool::default(), s.language()), ink_2)),
            Some(SlotSpool::Spool(sp)) => {
                let ink = grams_ink(ui, sp, ink_2);
                sp.remaining_weight.map(|w| (format::weight(w.max(0.0), s.language()), ink))
            }
            Some(SlotSpool::NewTag) => Some((ui.tr("New spool").to_string(), t.warn)),
            _ => None,
        };
        let mut runs: Vec<(String, Color)> = vec![(brand, ink_2)];
        if let Some((text, color)) = extra {
            runs[0].0.push_str(" · ");
            runs.push((text, color));
        }
        let widths: Vec<f32> = runs.iter().map(|(t, _)| ui.measure(t, &bs)).collect();
        let total: f32 = widths.iter().sum();
        if total <= inner.w || runs.len() == 1 {
            let fitted = ui.fit(&runs[0].0, &bs, inner.w);
            let mut x = cx - total.min(inner.w) / 2.0;
            if runs.len() == 1 {
                let bw = ui.measure(&fitted, &bs);
                widgets::text(ui, cx - bw / 2.0, y, brand_h, &fitted, bs, ink_2);
            } else {
                for ((text, color), w) in runs.iter().zip(&widths) {
                    widgets::text(ui, x, y, brand_h, text, bs, *color);
                    x += w;
                }
            }
        } else {
            // Too long for both: what's left on the spool wins over the brand.
            let (text, color) = &runs[1];
            let fitted = ui.fit(text, &bs, inner.w);
            let bw = ui.measure(&fitted, &bs);
            widgets::text(ui, cx - bw / 2.0, y, brand_h, &fitted, bs, *color);
        }
    }
    y += brand_h + 4.0;
    // Tool badges and the slot's state, centred on one line.
    let status = match model::slot_status(b, slot) {
        SlotStatus::Tangled => Some((ui.tr("Tangled"), t.warn_tint, t.warn)),
        SlotStatus::Loaded => Some((ui.tr("Loaded"), t.accent_tint, t.accent_ink)),
        SlotStatus::Hub => Some((ui.tr("At hub"), t.warn_tint, t.warn)),
        SlotStatus::Reading => Some((ui.tr("Reading tag"), t.accent_tint, t.accent_ink)),
        _ => None,
    };
    let status_w = status.map_or(0.0, |(s, _, _)| pill_width(ui, s, PILL));
    let tools = b.base.tools.get(&slot.index).cloned().unwrap_or_default();
    let mut shown: Vec<(String, f32)> = Vec::new();
    let mut total = status_w;
    for tool in tools {
        let tw = pill_width(ui, &tool, PILL);
        let add = tw + if total > 0.0 { 4.0 } else { 0.0 };
        if total + add > inner.w {
            break;
        }
        total += add;
        shown.push((tool, tw));
    }
    let mut x = cx - total / 2.0;
    for (tool, tw) in &shown {
        pill(ui, x, y, tool, PILL, Color::TRANSPARENT, ink);
        x += tw + 4.0;
    }
    if let Some((s, fill, color)) = status {
        pill(ui, x, y, s, PILL, fill, color);
    }
}

/// The buttons a slot shows, in VO UI's order, each with whether it's enabled: only those that fit where its
/// filament is ([`model::shown_buttons`]).
fn slot_buttons(s: &State, b: &BoxModel, slot: &Slot) -> Vec<(&'static str, Icon, BoxAction, bool)> {
    let a = model::slot_actions(b, slot);
    let shown = model::shown_buttons(b, slot);
    let is_box = slot.index != EXTERNAL_SLOT;
    let mut out = Vec::new();
    if is_box && b.tangled.contains(&slot.index) {
        out.push(("Clear Tangled", Icon::CircleCheck, BoxAction::ClearTangled(slot.index), a.clear_tangled));
    }
    if b.feed_stopped == Some(slot.index) {
        out.push(("Try again", Icon::RefreshCw, BoxAction::FeedAgain, b.ready));
    }
    if shown.load {
        out.push(("Load", Icon::ArrowDownToLine, BoxAction::Load(slot.index), a.load));
    }
    if shown.unload {
        out.push(("Unload", Icon::ArrowUpFromLine, BoxAction::Unload(slot.index), a.unload));
    }
    if shown.eject {
        out.push(("Eject", Icon::Eject, BoxAction::Eject(slot.index), a.eject));
    }
    if shown.purge {
        out.push(("Purge the rest", Icon::Droplets, BoxAction::PurgeRest(slot.index), a.purge));
    }
    if shown.cut {
        out.push(("Cut", Icon::Scissors, BoxAction::Cut, a.cut));
    }
    if let Some(button) = jog_button(b, slot) {
        out.push(button);
    }
    if is_box && slot.present && !a.left_out && !a.rfid_needs_unload {
        out.push(("Read tag", Icon::Nfc, BoxAction::ReadTag(slot.index), a.rfid));
    }
    if b.can_edit_filament && slot.present {
        out.push(("Filament", Icon::Pencil, BoxAction::Edit(slot.index), a.edit));
    } else if is_box && !slot.present && !a.left_out && b.can_write_tag {
        out.push(("Write tag", Icon::WriteTag, BoxAction::OpenTagWrite(slot.index), a.write_tag));
    }
    if backups::open(&s.printer, slot.index).is_some() {
        out.push(("Backups", Icon::List, BoxAction::Backups(slot.index), true));
    }
    out
}

/// Jog, which opens the slot's page for moving its filament by hand. A printing print owns the slots.
fn jog_button(b: &BoxModel, slot: &Slot) -> Option<(&'static str, Icon, BoxAction, bool)> {
    let shown = b.can_jog && slot.index != EXTERNAL_SLOT && b.print_state != "printing";
    let on = model::slot_actions(b, slot).jog;
    shown.then_some(("Jog", Icon::MoveHorizontal, BoxAction::OpenJog(slot.index), on))
}

/// Notes under a slot's details, most important first: Valve Oil's stranded filament, a Box that waits for the Valve
/// Oil Box firmware, QIDI's Box warnings, and why loading isn't offered. (text, color, whether it's a warning).
fn hints(ui: &Ui<Action>, b: &BoxModel, slot: &Slot) -> Vec<(String, Color)> {
    let t = ui.theme;
    let a = model::slot_actions(b, slot);
    let mut out = Vec::new();
    if b.tangled.contains(&slot.index) && slot.index != EXTERNAL_SLOT {
        out.push((ui.tr("Free its filament, then clear Tangled.").into(), t.warn));
    }
    if let Some(stopped) = b.feed_stopped.filter(|i| *i == slot.index) {
        let fix = "Check that its spool turns freely, then try again.";
        out.push((model::feed_stopped_text(stopped, fix, ui.locale()), t.warn));
    }
    if a.hint.is_some() {
        out.push((model::stranded_hint(b, slot, ui.locale()), t.warn));
    }
    if model::external_at_hub_hint(b, slot) {
        out.push((model::external_at_hub_text(ui.locale()).into(), t.warn));
    }
    if let Some(wait) = b.slot_needs_firmware(slot.index) {
        out.push((needs_firmware_text(ui.locale(), wait), t.warn));
    }
    if !b.flow_paused {
        out.extend(b.warnings.iter().map(|w| (w.clone(), t.warn)));
    }
    if slot.index == EXTERNAL_SLOT && model::external_spool_loads(b) && !b.busy && b.toolhead_filament.is_none() {
        out.push((
            ui.tr("Loading and unloading need the toolhead filament sensor, which Klipper isn’t reporting.").into(),
            t.ink_3,
        ));
    }
    if !b.can_edit_filament && b.filament_database_invalid {
        out.push((ui.tr("The filament library couldn’t be read. Restart the printer, and reinstall Valve Oil if this message stays.").into(), t.bad));
    }
    out
}

/// A panel's buttons in `r`: the one tapped has a spinner until the printer runs its command, as VO UI's `BoxButton`.
fn action_row(ui: &mut Ui<Action>, r: Rect, b: &BoxModel, list: Vec<(&'static str, Icon, BoxAction, bool)>) {
    let actions: Vec<_> = list
        .into_iter()
        .map(|(label, icon, action, on)| {
            let sent = b.sent.as_ref() == Some(&action);
            // Load and Retry are primary while they can run, as VO UI's `btn-primary`.
            let primary = matches!(action, BoxAction::Load(_) if on || sent) || action == BoxAction::Retry;
            let kind = if primary { ButtonKind::Primary } else { ButtonKind::Plain };
            let icon = if sent { Icon::LoaderCircle } else { icon };
            (kind, Label::new(ui.tr(label), BUTTON).icon(icon, 18.0), action.into(), on)
        })
        .collect();
    widgets::button_row(ui, r, 8.0, &actions);
}

/// Retry and Stop for a failed flow. Stop goes even while another command waits.
fn flow_buttons(b: &BoxModel) -> Vec<(&'static str, Icon, BoxAction, bool)> {
    let stop = ("Stop", Icon::Square, BoxAction::StopFlow, b.ready && b.sent != Some(BoxAction::StopFlow));
    if b.waiting_for_filament {
        return vec![stop];
    }
    vec![("Retry", Icon::RefreshCw, BoxAction::Retry, b.ready && b.sent.is_none()), stop]
}

/// The selected slot (mockup panel; VO UI's `SlotPanel` and `Operation`).
fn slot_panel(ui: &mut Ui<Action>, r: Rect, s: &State, b: &BoxModel, slot: &Slot) {
    let t = ui.theme;
    let failed = b.flow_paused && !b.waiting_for_filament;
    match &b.task {
        Some(_) if failed && !b.waiting() => ui.push(Step::Box {
            r,
            radius: 14.0,
            fill: t.bad_tint.over(t.surface),
            ring: Some(Ring::inset(t.crimson, 1.0)),
        }),
        task if task.is_some() || b.waiting() => ui.push(Step::Box {
            r,
            radius: 14.0,
            fill: t.accent_tint.over(t.surface),
            ring: Some(Ring::inset(t.accent.with_alpha(0.5), 1.0)),
        }),
        _ if b.pause_error.is_some() => ui.push(Step::Box {
            r,
            radius: 14.0,
            fill: t.bad_tint.over(t.surface),
            ring: Some(Ring::inset(t.crimson, 1.0)),
        }),
        _ => widgets::card(ui, r),
    }
    let warned = hints(ui, b, slot).first().is_some_and(|(_, color)| *color != ui.theme.ink_3);
    let tag_area = r.inset_xy(GAP, 8.0).split_bottom(52.0, lh(super::parts::HINT) + 8.0);
    let (text_area, buttons) = if model::slot_actions(b, slot).rfid_needs_unload && !(warned && tag_area.0.h < TEXT_H) {
        super::parts::rfid_hint(ui, b, tag_area.1);
        tag_area
    } else {
        let roomy = r.inset(12.0).split_bottom(52.0, 8.0);
        // The Q2's shorter screen gives up some margin, so a note under the name still shows.
        if roomy.0.h < TEXT_H {
            r.inset_xy(GAP, 8.0).split_bottom(52.0, 6.0)
        } else {
            roomy
        }
    };
    if b.task.is_some() || b.waiting() {
        operation(ui, text_area, b, slot);
    } else if let Some(error) = &b.pause_error {
        pause_error(ui, text_area, error);
    } else {
        let text_area = match spool_of(s, slot) {
            Some(which) => {
                let button = Rect::new(text_area.right() - SPOOL_BUTTON_W, text_area.y, SPOOL_BUTTON_W, 56.0);
                spool_button(ui, s, button, slot, &which);
                Rect::new(text_area.x, text_area.y, button.x - GAP - text_area.x, text_area.h)
            }
            None => text_area,
        };
        slot_text(ui, text_area, s, b, slot);
    }
    let list = if b.waiting_for_filament {
        flow_buttons(b)
    } else if failed {
        let mut v = flow_buttons(b);
        // Stranded filament unloads or ejects even while a failed flow waits.
        let fits = model::fitting_actions(b, slot);
        let a = model::slot_actions(b, slot);
        if fits.unload {
            v.push(("Unload", Icon::ArrowUpFromLine, BoxAction::Unload(slot.index), a.unload));
        }
        if fits.eject && slot.index != EXTERNAL_SLOT {
            v.push(("Eject", Icon::Eject, BoxAction::Eject(slot.index), a.eject));
        }
        // Stuck filament can be worked free before Retry.
        v.extend(jog_button(b, slot));
        v
    } else {
        slot_buttons(s, b, slot)
    };
    action_row(ui, buttons, b, list);
}

/// The slot's overline, its name (the edit button when the filament can be set), and its details or a note.
fn slot_text(ui: &mut Ui<Action>, r: Rect, s: &State, b: &BoxModel, slot: &Slot) {
    let t = ui.theme;
    let (ink, ink_2, ink_3) = (t.ink, t.ink_2, t.ink_3);
    let label = model::overline(b, slot, ui.locale()).to_uppercase();
    let reader = if slot.index == EXTERNAL_SLOT { reader_row(ui, s, r, &label) } else { 0.0 };
    let fitted = ui.fit(&label, &OVERLINE, r.w - reader);
    widgets::text(ui, r.x, r.y, lh(OVERLINE.size), &fitted, OVERLINE, ink_3);
    let mut y = r.y + lh(OVERLINE.size);
    let name = if slot.present { model::filament_name(slot, ui.locale()) } else { Some(ui.tr("Empty").into()) };
    let (name, color) = match name {
        Some(n) if slot.present && !model::external_idle(b, slot) => (n, ink),
        Some(n) => (n, ink_3),
        None => (ui.tr("Unknown filament").into(), ink_3),
    };
    let style = TextStyle::new(NAME, BOLD);
    let editable = b.can_edit_filament && slot.present;
    let a = model::slot_actions(b, slot);
    let pencil = if editable && a.edit { 8.0 + 16.0 } else { 0.0 };
    // The gold chip of a spool read from its tag follows the name and its pencil, outside the edit button, as in
    // VO UI's SlotPanel.
    let chip = if b.slot_tags.contains_key(&slot.index) { 8.0 + CHIP.0 } else { 0.0 };
    let name_h = if a.rfid_needs_unload || r.h < TEXT_H { NAME * 1.25 } else { lh(NAME) };
    let w = widgets::text_fit(ui, r.x, y, name_h, &name, style, color, r.w - pencil - chip);
    if pencil > 0.0 {
        ui.push(Step::Icon {
            icon: Icon::Pencil,
            x: r.x + w + 8.0,
            y: y + (name_h - 16.0) / 2.0,
            size: 16.0,
            color: ink_3,
        });
        ui.hit(Rect::new(r.x - 6.0, y, w + pencil + 12.0, lh(NAME)), BoxAction::Edit(slot.index).into());
    }
    if chip > 0.0 {
        tag_chip(ui, r.x + w + pencil + 8.0, y + (name_h - CHIP.1) / 2.0);
    }
    y += name_h;
    let hints = hints(ui, b, slot);
    let details = model::details(b, slot, ui.locale()).join(" · ");
    let room = r.bottom() - y;
    let line14 = lh(DETAILS);
    let mut lines: Vec<(String, TextStyle, Color, f32)> = Vec::new();
    match hints.first() {
        // A warning that needs reading gets both lines, closer together than one alone.
        Some((h, c)) if *c != ink_3 => {
            let st = TextStyle::new(NOTE, REGULAR);
            let wrapped = widgets::wrap(ui, h, &st, r.w, ((room / WARNING_LINE).floor() as usize).max(1));
            let height = if wrapped.len() > 1 { WARNING_LINE } else { lh(NOTE) };
            lines.extend(wrapped.into_iter().map(|l| (l, st, *c, height)));
        }
        other => {
            if !details.is_empty() {
                let style = TextStyle::new(DETAILS, REGULAR);
                let max_lines = if other.is_some() { 1 } else { ((room / line14).floor() as usize).clamp(1, 2) };
                for line in widgets::wrap(ui, &details, &style, r.w, max_lines) {
                    lines.push((line, style, ink_2, line14));
                }
            }
            if let Some((h, c)) = other {
                let st = TextStyle::new(NOTE, REGULAR);
                lines.push((ui.fit(h, &st, r.w), st, *c, lh(NOTE)));
            }
        }
    }
    for (text, st, c, h) in lines {
        if y + h > r.bottom() + 1.0 {
            break;
        }
        widgets::text(ui, r.x, y, h, &text, st, c);
        y += h;
    }
}

static VALVE_TAG_MARK: &str = include_str!("../../../../../../ui/public/valve-tag-mark.svg");
/// The Valve Tag mark's height beside the reader's row.
const MARK_H: f32 = 20.0;

thread_local! {
    /// The Valve Tag mark at [`MARK_H`], made the first time a reader shows.
    static MARK: std::cell::OnceCell<Option<Rc<Image>>> = const { std::cell::OnceCell::new() };
}

fn valve_tag_mark() -> Option<Rc<Image>> {
    MARK.with(|m| {
        m.get_or_init(|| {
            // 470 by 520: as wide as the mark is at this height.
            let size = ((MARK_H * 470.0 / 520.0).round() as u32, MARK_H as u32);
            let pixmap = crate::gfx::svg::render(VALVE_TAG_MARK, size.0, size.1)?;
            Some(Rc::new(Image::from_pixmap(&pixmap, image_id(&(VALVE_TAG_MARK, size)))))
        })
        .clone()
    })
}

/// The external spool's USB tag reader, while one is plugged in: the Valve Tag mark and its last read, at the right of
/// the overline's line in `r`, in the room the overline leaves or half the line. Returns the width it took with the
/// gap before it.
fn reader_row(ui: &mut Ui<Action>, s: &State, r: Rect, overline: &str) -> f32 {
    let Some(reader) = crate::data::usb_tag_reader::read(s) else { return 0.0 };
    let line = reader.line(s.language());
    // Leading-tight, to stay in the overline's line.
    let style = TextStyle::new(14.0, SEMIBOLD);
    let (line_h, text_h) = (lh(12.5), 14.0 * 1.25);
    let mark = valve_tag_mark();
    let mark_w = mark.as_ref().map_or(0.0, |m| m.width as f32 + 6.0);
    let room = (r.w - ui.measure(overline, &widgets::SECTION_LABEL) - GAP).max(r.w / 2.0) - mark_w;
    let fitted = ui.fit(&line, &style, room);
    let w = ui.measure(&fitted, &style);
    let x = r.right() - w;
    widgets::text(ui, x, r.y + (line_h - text_h) / 2.0, text_h, &fitted, style, ui.theme.ink_2);
    if let Some(m) = mark {
        let (mw, mh) = (m.width as f32, m.height as f32);
        let (mx, my) = ((x - mark_w).round(), (r.y + (line_h - mh) / 2.0).round());
        let clip = Rect::new(mx, my, mw, mh);
        ui.push(Step::Image { image: m, x: mx as i32, y: my as i32, clip, radii: [0.0; 4], opacity: 1.0 });
    }
    w + mark_w + GAP
}

/// A running Box flow, a command waiting for the printer, the external spool waiting for filament, or the failed step
/// with its problems.
fn operation(ui: &mut Ui<Action>, r: Rect, b: &BoxModel, slot: &Slot) {
    let t = ui.theme;
    let (ink, ink_2, ink_3) = (t.ink, t.ink_2, t.ink_3);
    let waiting = b.waiting();
    let filament = b.waiting_for_filament && !waiting;
    let failed = b.flow_paused && !b.waiting_for_filament && !waiting;
    let (title, icon, icon_color) = if waiting {
        (ui.tr("Waiting for the printer").to_string(), Icon::LoaderCircle, t.accent_ink)
    } else if filament {
        (ui.tr("Waiting for filament at the toolhead").to_string(), Icon::LoaderCircle, t.accent_ink)
    } else if failed {
        (b.task_text.clone().unwrap_or_default(), Icon::CircleAlert, t.bad)
    } else {
        (b.task_text.clone().unwrap_or_default(), Icon::LoaderCircle, t.accent_ink)
    };
    let mut y = r.y;
    // Only a running flow has the label over it, as in VO UI's Operation.
    if !failed && !filament && !waiting && b.base.box_count > 0 {
        widgets::text(ui, r.x, y, lh(12.5), ui.tr("BOX IS WORKING"), widgets::SECTION_LABEL, ink_3);
        y += lh(12.5);
    }
    ui.push(Step::Icon { icon, x: r.x, y: y + (lh(20.0) - 18.0) / 2.0, size: 18.0, color: icon_color });
    // A heat step's live nozzle temperature at the right, as Control's Extruder shows it.
    let mut title_w = r.w - 26.0;
    if let Some(reading) = b.nozzle_reading.as_deref().filter(|_| !failed && !filament && !waiting) {
        let style = TextStyle::new(19.0, BOLD);
        let left = widgets::text_right(ui, r.right(), y + (lh(20.0) - lh(19.0)) / 2.0, lh(19.0), reading, style, ink);
        let icon_x = left - 4.0 - 16.0;
        ui.push(Step::Icon {
            icon: Icon::Flame,
            x: icon_x,
            y: y + (lh(20.0) - 16.0) / 2.0,
            size: 16.0,
            color: t.accent_ink,
        });
        title_w = icon_x - GAP - (r.x + 26.0);
    }
    widgets::text_fit(ui, r.x + 26.0, y, lh(20.0), &title, TextStyle::new(20.0, BOLD), ink, title_w);
    y += lh(20.0);
    let mut lines: Vec<(String, TextStyle, Color)> = Vec::new();
    if filament {
        let st = TextStyle::new(14.0, REGULAR);
        let hint = ui.tr("Push the external spool's filament into the toolhead until the extruder grips it. Loading carries on by itself once the toolhead sensor detects it.");
        for l in widgets::wrap(ui, hint, &st, r.w, 2) {
            lines.push((l, st, ink_2));
        }
    } else if failed {
        let st = TextStyle::new(15.0, REGULAR);
        for p in &b.problems {
            lines.push((ui.fit(p, &st, r.w), st, ink_2));
        }
        let hint = if b.base.box_count > 0 {
            ui.tr("Retry runs the step again; Stop ends the Box operation.")
        } else {
            ui.tr("Retry runs the step again; Stop ends the operation.")
        };
        let st = TextStyle::new(14.0, REGULAR);
        // The hint after the problems when there's room for it.
        let used: f32 = lines.iter().map(|(_, st, _)| lh(st.size)).sum();
        if y + used + lh(14.0) <= r.bottom() + 1.0 {
            lines.push((ui.fit(hint, &st, r.w), st, ink_3));
        }
    } else {
        // What the panel was showing, or the slot the command waiting is for, so the operator sees which slot.
        let slot = match &b.sent {
            Some(BoxAction::Load(i) | BoxAction::Unload(i) | BoxAction::Eject(i) | BoxAction::PurgeRest(i))
                if waiting =>
            {
                b.slot(*i).unwrap_or(slot)
            }
            _ => slot,
        };
        let st = TextStyle::new(15.0, REGULAR);
        let what = [Some(model::overline(b, slot, ui.locale())), model::filament_name(slot, ui.locale())]
            .into_iter()
            .flatten()
            .collect::<Vec<_>>()
            .join(" · ");
        lines.push((ui.fit(&what, &st, r.w), st, ink_2));
    }
    for (text, st, c) in lines {
        let h = lh(st.size);
        if y + h > r.bottom() + 1.0 {
            break;
        }
        widgets::text(ui, r.x, y, h, &text, st, c);
        y += h;
    }
}

/// Why the Box paused the print with no failed step to retry, as VO UI's `PauseError`. The print's Resume carries on, so
/// the slot keeps its own buttons.
fn pause_error(ui: &mut Ui<Action>, r: Rect, error: &str) {
    let t = ui.theme;
    ui.push(Step::Icon { icon: Icon::CircleAlert, x: r.x, y: r.y + (lh(20.0) - 18.0) / 2.0, size: 18.0, color: t.bad });
    let title = ui.tr("The QIDI Box stopped");
    widgets::text_fit(ui, r.x + 26.0, r.y, lh(20.0), title, TextStyle::new(20.0, BOLD), t.ink, r.w - 26.0);
    let mut y = r.y + lh(20.0);
    let style = TextStyle::new(14.0, REGULAR);
    let lines = ((r.bottom() - y) / WARNING_LINE).floor().max(1.0) as usize;
    for line in widgets::wrap(ui, error, &style, r.w, lines) {
        widgets::text(ui, r.x, y, WARNING_LINE, &line, style, t.ink_2);
        y += WARNING_LINE;
    }
}

/// With no Box: the external spool's card (VO UI's `ExternalSpoolDeck`) on a printer with QIDI's controller.
fn external_card(ui: &mut Ui<Action>, s: &State, b: &BoxModel) {
    let c = content();
    let t = ui.theme;
    widgets::card(ui, c);
    let inner = c.inset(16.0);
    let Some(slot) = b.slot(EXTERNAL_SLOT).filter(|_| b.has_controller) else {
        let style = TextStyle::new(17.0, SEMIBOLD);
        let msg = ui.tr("No QIDI Box is connected.");
        let w = ui.measure(msg, &style);
        widgets::text(ui, c.center_x() - w / 2.0, c.center_y() - lh(17.0) / 2.0, lh(17.0), msg, style, t.ink_3);
        return;
    };
    widgets::section_label(ui, inner.x, inner.y, ui.tr("External spool"));
    let body = Rect::new(inner.x, inner.y + lh(12.5) + 12.0, inner.w, inner.h - lh(12.5) - 12.0);
    let loaded = b.base.loaded == Some(EXTERNAL_SLOT);
    if model::external_idle(b, slot) {
        idle_spool(ui, body.x + 51.0, body.y + 51.0, 96.0, slot);
    } else {
        slot_spool(ui, (body.x + 51.0, body.y + 51.0), 96.0, slot, loaded, false, s.slot_left(slot.index));
    }
    let text = Rect::new(body.x + 102.0 + 16.0, body.y, body.w - 118.0, 68.0 + 21.0 + 19.5 * 2.0);
    let operating = b.task.is_some() || b.waiting();
    if operating {
        // The flow's own tone around its text, as VO UI's Operation sits above the slot.
        let failed = b.flow_paused && !b.waiting_for_filament && !b.waiting();
        let (fill, ring) = if failed {
            (t.bad_tint, Ring::inset(t.crimson, 1.0))
        } else {
            (t.accent_tint, Ring::inset(t.accent.with_alpha(0.5), 1.0))
        };
        let box_r = Rect::new(body.x, text.bottom() + 12.0, body.w, 108.0);
        ui.push(Step::Box { r: box_r, radius: 14.0, fill, ring: Some(ring) });
        operation(ui, box_r.inset_xy(16.0, 12.0), b, slot);
    }
    let text = match spool_of(s, slot).filter(|_| !operating) {
        Some(which) => {
            let button = Rect::new(text.right() - SPOOL_BUTTON_W, body.y, SPOOL_BUTTON_W, 56.0);
            spool_button(ui, s, button, slot, &which);
            Rect::new(text.x, text.y, button.x - GAP - text.x, text.h)
        }
        None => text,
    };
    slot_text(ui, text, s, b, slot);
    let buttons = Rect::new(body.x, body.bottom() - 52.0, body.w, 52.0);
    let list = if b.waiting_for_filament || b.flow_paused { flow_buttons(b) } else { slot_buttons(s, b, slot) };
    action_row(ui, buttons, b, list);
}

/// What the slot's spool button shows.
enum SlotSpool<'a> {
    Spool(&'a Spool),
    /// The slot has a spool that hasn't been read yet.
    Unread(u64),
    NewTag,
    None,
    /// The library has counted nothing for the slot.
    Uncounted,
}

const SPOOL_BUTTON_W: f32 = 208.0;
/// A line of a slot's warning that wraps.
const WARNING_LINE: f32 = 17.5;
/// The height of a slot's overline, name, and a line under them.
const TEXT_H: f32 = lh(OVERLINE.size) + lh(NAME) + lh(NOTE);

/// The slot's spool when spools are kept and Valve Oil's module reports the slots' spools, for a slot with filament or
/// a new tag. A library that doesn't answer shows the slots as with spools off.
fn spool_of<'a>(s: &'a State, slot: &Slot) -> Option<SlotSpool<'a>> {
    let ss = s.slots()?;
    if s.own_spools() {
        let id = ss.spools.get(&slot.index);
        let spool = match id.filter(|id| !s.library.gone.contains(id)) {
            Some(id) => s.slot_spools.get(id).map_or(SlotSpool::Unread(*id), SlotSpool::Spool),
            None => SlotSpool::Uncounted,
        };
        return (s.library.up && s.library.error.is_none() && (slot.present || id.is_some())).then_some(spool);
    }
    if ss.needs_spool.contains(&slot.index) {
        return Some(SlotSpool::NewTag);
    }
    match ss.spools.get(&slot.index) {
        Some(id) => Some(s.slot_spools.get(id).map_or(SlotSpool::Unread(*id), SlotSpool::Spool)),
        None if slot.present => Some(SlotSpool::None),
        None => None,
    }
}

/// The slot's spool and what's left on it, or a new tag's need for one, opening the spool page.
fn spool_button(ui: &mut Ui<Action>, s: &State, r: Rect, slot: &Slot, which: &SlotSpool) {
    let t = ui.theme;
    let new_tag = matches!(which, SlotSpool::NewTag);
    let (fill, ring, ink, ink_2) = if new_tag {
        (t.warn_tint, Ring::inset(t.warn.with_alpha(0.4), 1.0), t.warn, t.warn)
    } else {
        (t.inset, Ring::inset(t.line_strong, 1.0), t.ink, t.ink_2)
    };
    ui.push(Step::Box { r, radius: 12.0, fill, ring: Some(ring) });
    ui.hit(r, BoxAction::OpenSpool(slot.index).into());
    let full = Spool { color: slot.color, ..Spool::default() };
    let spool = match which {
        SlotSpool::Spool(sp) => Some(*sp),
        SlotSpool::Uncounted => Some(&full),
        _ => None,
    };
    spool_icon(ui, r.x + 12.0 + 17.0, r.center_y(), 34.0, spool);
    let language = s.language();
    let mut of = String::new();
    let (top, sub) = match which {
        SlotSpool::Spool(sp) if s.own_spools() => {
            let name = match sp.started_on {
                Some(_) => s.spool_number(sp),
                None => spool_name(language, sp.id),
            };
            (name, count(sp, language))
        }
        SlotSpool::Uncounted => (count(&Spool::default(), language), String::new()),
        SlotSpool::Unread(_) if s.own_spools() => (ui.tr("Spool").to_string(), String::new()),
        SlotSpool::Spool(sp) => {
            let (left, total) = amounts(sp, language);
            of = total.filter(|_| sp.remaining_weight.is_some()).map_or(String::new(), |total| format!(" {total}"));
            (spool_name(language, sp.id), left)
        }
        SlotSpool::Unread(id) => (spool_name(language, *id), "—".into()),
        SlotSpool::NewTag => (ui.tr("New spool").to_string(), ui.tr("Choose its spool").to_string()),
        SlotSpool::None => (ui.tr("No spool").to_string(), ui.tr("Choose spool").to_string()),
    };
    let tx = r.x + 12.0 + 34.0 + 10.0;
    let tw = r.right() - 12.0 - 18.0 - 6.0 - tx;
    let block = 16.0 * 1.25 + if sub.is_empty() { 0.0 } else { 14.0 * 1.25 };
    let y = r.center_y() - block / 2.0;
    widgets::text_fit(ui, tx, y, 16.0 * 1.25, &top, TextStyle::new(16.0, BOLD), ink, tw);
    // The grams left, and what they're of.
    let (style, y) = (TextStyle::new(14.0, REGULAR), y + 16.0 * 1.25);
    let ink = spool.map_or(ink_2, |sp| grams_ink(ui, sp, ink_2));
    let w = widgets::text_fit(ui, tx, y, 14.0 * 1.25, &sub, style, ink, tw);
    widgets::text_fit(ui, tx + w, y, 14.0 * 1.25, &of, style, ink_2, tw - w);
    let chevron = if new_tag { t.warn } else { t.ink_3 };
    ui.push(Step::Icon {
        icon: Icon::ChevronRight,
        x: r.right() - 12.0 - 18.0,
        y: r.center_y() - 9.0,
        size: 18.0,
        color: chevron,
    });
}

/// "Spool #3".
fn spool_name(language: crate::data::i18n::Language, id: u64) -> String {
    match language {
        crate::data::i18n::Language::Hungarian => format!("Tekercs #{id}"),
        crate::data::i18n::Language::English => format!("Spool #{id}"),
        crate::data::i18n::Language::French => format!("Bobine n° {id}"),
        crate::data::i18n::Language::Chinese => format!("料盘 #{id}"),
        crate::data::i18n::Language::Japanese => format!("スプール #{id}"),
        crate::data::i18n::Language::Russian => format!("Катушка #{id}"),
    }
}

/// A Box Valve Oil's Box monitor left out of box.cfg because Klipper can't use its firmware: VO UI's
/// `box_left_out_box<N>` warning, which says why and what to do. VO UI links the support issue from the Box's firmware
/// warning, which the VO screen doesn't show, so here the text says where to find it.
fn left_out_card(ui: &mut Ui<Action>, r: Rect, s: &State, l: &LeftOut) {
    let t = ui.theme;
    let (ink, ink_2, warn) = (t.ink, t.ink_2, t.warn);
    let [title, why, next] = left_out_text(s.language(), l);
    let title_style = TextStyle::new(19.0, BOLD);
    let body = TextStyle::new(16.0, REGULAR);
    let tx = r.x + 20.0 + 20.0 + 10.0;
    let tw = r.right() - 20.0 - tx;
    let title = widgets::wrap(ui, &title, &title_style, tw, 2);
    let why = widgets::wrap(ui, &why, &body, tw, 4);
    let next = widgets::wrap(ui, &next, &body, tw, 5);
    // As tall as its text, as VO UI's warning is.
    let h = 20.0
        + title.len() as f32 * lh(19.0)
        + (10.0 + why.len() as f32 * lh(16.0))
        + 10.0
        + next.len() as f32 * lh(16.0)
        + 20.0;
    widgets::card(ui, Rect::new(r.x, r.y, r.w, h.min(r.h)));
    let mut y = r.y + 20.0;
    let icon_y = y + (lh(19.0) - 20.0) / 2.0;
    ui.push(Step::Icon { icon: Icon::TriangleAlert, x: r.x + 20.0, y: icon_y, size: 20.0, color: warn });
    for line in &title {
        widgets::text(ui, tx, y, lh(19.0), line, title_style, ink);
        y += lh(19.0);
    }
    for (lines, color) in [(why, ink_2), (next, ink)] {
        y += 10.0;
        for line in &lines {
            widgets::text(ui, tx, y, lh(16.0), line, body, color);
            y += lh(16.0);
        }
    }
}

/// VO UI's `box_firmware_not_valve_oil_box<N>` warning in the screen's language, short enough for the slot panel's two
/// lines: a Box that keeps its slots but is left out until it's flashed, and what to do.
fn needs_firmware_text(language: Language, wait: &NeedsFirmware) -> String {
    let n = wait.number;
    let run = format!("./box-firmware.sh install --box {n}");
    match (language, wait.support) {
        (Language::English, false) => {
            format!("Box {n} is left out until it has the Valve Oil Box firmware. Run {run} over SSH.")
        }
        (Language::English, true) => format!(
            "Box {n} is left out. Valve Oil can't update its firmware yet. Valve Oil UI links a support issue to open."
        ),
        (Language::Hungarian, false) => {
            format!("A Box {n} kimarad, amíg nincs rajta a Valve Oil Box-firmware. Futtasd SSH-n: {run}")
        }
        (Language::Hungarian, true) => format!(
            "A Box {n} kimarad. A Valve Oil még nem tudja frissíteni. A Valve Oil UI-ban találsz egy megnyitható \
             hibajegyet."
        ),
        (Language::Russian, false) => {
            format!("Box {n} исключён, пока на нём нет прошивки Box от Valve Oil. Выполните по SSH {run}")
        }
        (Language::Russian, true) => format!(
            "Box {n} исключён. Valve Oil пока не может его обновить. Откройте обращение по ссылке в Valve Oil UI."
        ),
        (Language::Chinese, false) => {
            format!("Box {n} 刷入 Valve Oil 的 Box 固件之前不会被使用。请通过 SSH 运行 {run}。")
        }
        (Language::Chinese, true) => {
            format!("Box {n} 未被使用。Valve Oil 暂时无法更新它。请提交 Valve Oil UI 中链接的支持问题。")
        }
        (Language::Japanese, false) => {
            format!("Box {n} は Valve Oil の Box ファームウェアを書き込むまで使われません。SSH で {run} を実行してください。")
        }
        (Language::Japanese, true) => format!(
            "Box {n} は使われていません。Valve Oil はまだ更新できません。Valve Oil UI のリンクからサポート Issue を\
             作成してください。"
        ),
        (Language::French, false) => {
            format!("La Box {n} est mise de côté sans le firmware Box de Valve Oil. Lancez {run} en SSH.")
        }
        (Language::French, true) => format!(
            "La Box {n} est mise de côté. Valve Oil ne peut pas encore la mettre à jour. Valve Oil UI renvoie vers un \
             ticket à ouvrir."
        ),
    }
}

/// The left-out card's title, why the Box is left out, and what to do: VO UI's warning in the screen's language.
fn left_out_text(language: Language, l: &LeftOut) -> [String; 3] {
    let (n, product) = (l.number, l.product.as_str());
    let title = match language {
        Language::English => format!("Box {n} is left out because of its firmware."),
        Language::Hungarian => format!("A Box {n} a firmware-e miatt kimaradt."),
        Language::Russian => format!("Box {n} исключён из-за его прошивки."),
        Language::Chinese => format!("Box {n} 因固件问题未被使用。"),
        Language::Japanese => format!("Box {n} はファームウェアのため使われていません。"),
        Language::French => format!("La Box {n} est mise de côté à cause de son firmware."),
    };
    let why = match language {
        Language::English => format!("Its firmware, {product}, doesn't work with this printer's Klipper."),
        Language::Hungarian => format!("A firmware-e ({product}) nem működik a nyomtató Klipperével."),
        Language::Russian => format!("Его прошивка ({product}) не работает с Klipper этого принтера."),
        Language::Chinese => format!("它的固件（{product}）无法与这台打印机的 Klipper 配合使用。"),
        Language::Japanese => format!("このファームウェア（{product}）は、このプリンターの Klipper では使えません。"),
        Language::French => format!("Son firmware, {product}, ne fonctionne pas avec le Klipper de cette imprimante."),
    };
    let next = match (language, l.support) {
        (Language::English, false) => format!(
            "Run ./box-firmware.sh install --box {n} over SSH. It updates the Box if Valve Oil supports what it runs, \
             or gives you a prefilled support issue to open."
        ),
        (Language::English, true) => format!(
            "Valve Oil can't update it yet. In Valve Oil UI, Box {n}'s firmware warning links a prefilled support \
             issue to open."
        ),
        (Language::Hungarian, false) => format!(
            "Futtasd SSH-n a ./box-firmware.sh install --box {n} parancsot. Frissíti a Boxot, ha a Valve Oil \
             támogatja a rajta futó firmware-t, különben ad egy előre kitöltött hibajegyet, amelyet megnyithatsz."
        ),
        (Language::Hungarian, true) => format!(
            "A Valve Oil még nem tudja frissíteni. A Valve Oil UI-ban a Box {n} firmware-figyelmeztetése egy előre \
             kitöltött hibajegyre mutat, amelyet megnyithatsz."
        ),
        (Language::Russian, false) => format!(
            "Выполните по SSH ./box-firmware.sh install --box {n}. Команда обновит Box, если Valve Oil поддерживает \
             его прошивку, или даст заполненное обращение в поддержку, которое нужно открыть."
        ),
        (Language::Russian, true) => format!(
            "Valve Oil пока не может его обновить. В Valve Oil UI предупреждение о прошивке Box {n} ведёт на \
             заполненное обращение в поддержку, которое нужно открыть."
        ),
        (Language::Chinese, false) => format!(
            "通过 SSH 运行 ./box-firmware.sh install --box {n}。如果 Valve Oil 支持它的固件，就会更新这个 Box，\
             否则会给你一个预先填好的支持问题，请提交它。"
        ),
        (Language::Chinese, true) => {
            format!("Valve Oil 暂时无法更新它。在 Valve Oil UI 中，Box {n} 的固件警告链接到一个预先填好的支持问题，请提交它。")
        }
        (Language::Japanese, false) => format!(
            "SSH で ./box-firmware.sh install --box {n} を実行してください。Valve Oil がその Box のファームウェアに\
             対応していれば更新し、対応していなければ入力済みのサポート Issue を表示するので、それを作成してください。"
        ),
        (Language::Japanese, true) => format!(
            "Valve Oil はまだ更新できません。Valve Oil UI の Box {n} のファームウェア警告に入力済みのサポート Issue \
             へのリンクがあるので、それを作成してください。"
        ),
        (Language::French, false) => format!(
            "Lancez ./box-firmware.sh install --box {n} en SSH. Il met à jour la Box si Valve Oil prend en charge son \
             firmware, sinon il vous donne un ticket de support prérempli à ouvrir."
        ),
        (Language::French, true) => format!(
            "Valve Oil ne peut pas encore la mettre à jour. Dans Valve Oil UI, l’avertissement firmware de la Box {n} \
             renvoie vers un ticket de support prérempli à ouvrir."
        ),
    };
    [title, why, next]
}
