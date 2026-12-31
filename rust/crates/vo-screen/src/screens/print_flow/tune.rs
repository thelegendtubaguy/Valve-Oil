//! Tune (mockup `tune`, approved 2026-12-06, without the heaters and with pressure advance from issue 767): VO UI's
//! Tune panel as − value + rows. Speed, flow, pressure advance where Klipper reports it, and Z offset on the left with
//! the Z offset steps under them; the fans the printer has and the polar cooler's switch where it is offered, then
//! Objects and Pause at layer when the print offers them, and the filament's max flow with the way past it, on the right. Heater targets are on the heaters' chart.
//! While quiet hours slow the print, a notice across the top says so. Quiet hours scale the moves themselves and leave
//! `M220` alone, so Speed still shows and sends the operator's own factor.

use super::super::frame::content;
use super::super::measure_charts;
use super::Z_STEPS;
use super::{next, objects, pause_layer, shown, value_text, Knob, PrintAction, PrintView};
use crate::data::commands::print::tune_fans;
use crate::data::control::polar_cooler;
use crate::data::i18n::Language;
use crate::data::measured::{self, Curve, Hold};
use crate::data::state::State;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::{baseline, TextStyle};
use crate::ui::frame::Ui;
use crate::ui::step::{Ring, Step};
use crate::ui::toggle;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, CONTROL, SEMIBOLD};

use super::super::Action;

const GAP: f32 = 12.0;
const ROW: f32 = 64.0;
/// What the drawn curve adds under the pressure curve's row, and the row of Z steps under the card.
const CURVE: f32 = 50.0;
const STEPS: f32 = 48.0;
/// Objects and Pause at layer.
const BUTTONS: f32 = 56.0;

/// Valve Oil's quiet hours module.
pub const QUIET_HOURS: &str = "vo_quiet_hours";

/// The speed quiet hours slow the print to in %, while they slow it.
pub fn quiet_speed(s: &State) -> Option<f64> {
    let p = &s.printer;
    let slowing = p.get(QUIET_HOURS, "slowing").as_bool() == Some(true);
    p.num(QUIET_HOURS, "speed").filter(|v| slowing && v.is_finite())
}

/// VO UI's `home.tune.quiet_hours`.
fn quiet_text(language: Language, speed: f64) -> String {
    let speed = crate::data::gcode::number(speed);
    match language {
        Language::English => format!("Quiet hours slow this print to {speed}%."),
        Language::French => format!("Les heures calmes ralentissent cette impression à {speed} %."),
        Language::Hungarian => format!("A csendes órák {speed}%-ra lassítják ezt a nyomtatást."),
        Language::Russian => format!("Тихие часы замедляют эту печать до {speed}%."),
        Language::Chinese => format!("静音时段会将本次打印速度降至 {speed}%。"),
        Language::Japanese => format!("静音時間帯のため、この印刷は {speed}% に減速されます。"),
    }
}

const QUIET_STYLE: TextStyle = TextStyle::new(16.0, 400);

/// How tall `quiet_notice` is this wide.
fn quiet_height(ui: &Ui<Action>, width: f32, text: &str) -> f32 {
    widgets::wrap(ui, text, &QUIET_STYLE, width - 24.0 - 16.0 - 10.0, 2).len() as f32 * lh(16.0) + 20.0
}

/// VO UI's `Notice` in its info tone across the top of `area`, with the moon. Returns its height.
fn quiet_notice(ui: &mut Ui<Action>, area: Rect, text: &str) -> f32 {
    let t = ui.theme;
    let (tint, accent_ink, ink) = (t.accent_tint, t.accent_ink, t.ink);
    let style = QUIET_STYLE;
    let lines = widgets::wrap(ui, text, &style, area.w - 24.0 - 16.0 - 10.0, 2);
    let h = quiet_height(ui, area.w, text);
    ui.push(Step::Box { r: Rect::new(area.x, area.y, area.w, h), radius: 8.0, fill: tint, ring: None });
    let x = area.x + 12.0;
    ui.push(Step::Icon {
        icon: Icon::Moon,
        x,
        y: area.y + 10.0 + (lh(16.0) - 16.0) / 2.0,
        size: 16.0,
        color: accent_ink,
    });
    for (i, l) in lines.iter().enumerate() {
        widgets::text(ui, x + 16.0 + 10.0, area.y + 10.0 + i as f32 * lh(16.0), lh(16.0), l, style, ink);
    }
    h
}

pub fn draw(ui: &mut Ui<Action>, s: &State, view: &PrintView) {
    let p = &s.printer;
    let fans = tune_fans(p);
    let polar = polar_cooler(p);
    let right_rows = fans.len() + polar.is_some() as usize;
    let buttons = layer_and_objects(s);
    let limit = measured::limit(p);
    let mut area = content();
    let col = (area.w - GAP) / 2.0;
    let mut notice = 0.0;
    let mut across = true;
    if let Some(speed) = quiet_speed(s) {
        let text = quiet_text(s.language(), speed);
        // Over the left column alone where the right one has no room for it.
        let needed = ROW * right_rows as f32
            + if buttons.is_empty() { 0.0 } else { BUTTONS + GAP }
            + if limit.is_some() { ROW + GAP } else { 0.0 };
        across = needed + quiet_height(ui, area.w, &text) + GAP <= area.h;
        let over = if across { area } else { Rect::new(area.x, area.y, col, area.h) };
        notice = quiet_notice(ui, over, &text) + GAP;
    }
    if across {
        area = Rect::new(area.x, area.y + notice, area.w, area.h - notice);
    }
    let (mut left, right) = area.split_left(col, GAP);
    if !across {
        left = Rect::new(left.x, left.y + notice, left.w, left.h - notice);
    }

    // Speed, flow, pressure advance, and Z offset, with the Z steps under them.
    let z_step = Z_STEPS[view.z_step.min(Z_STEPS.len() - 1)];
    let step = match s.language() {
        crate::data::i18n::Language::Hungarian => format!("lépés {z_step}"),
        crate::data::i18n::Language::English => format!("step {z_step}"),
        crate::data::i18n::Language::French => format!("pas {z_step}"),
        crate::data::i18n::Language::Russian => format!("шаг {z_step}"),
        crate::data::i18n::Language::Chinese => format!("步长 {z_step}"),
        crate::data::i18n::Language::Japanese => format!("ステップ {z_step}"),
    };
    let mut rows: Vec<(Knob, &str, Option<String>)> = vec![(Knob::Speed, "Speed", None), (Knob::Flow, "Flow", None)];
    if p.num("extruder", "pressure_advance").is_some() {
        rows.push((Knob::PressureAdvance, "Pressure advance", None));
    }
    rows.push((Knob::ZOffset, "Z offset", Some(step)));
    // The rows share the column's height down to 58 where 64 each don't fit. The curve is drawn where it fits, which
    // it doesn't under quiet hours' notice.
    let curve = measured::curve_in_use(p).filter(|_| ROW * rows.len() as f32 + CURVE + GAP + STEPS <= left.h);
    let row_h = ((left.h - GAP - STEPS - if curve.is_some() { CURVE } else { 0.0 }) / rows.len() as f32)
        .floor()
        .clamp(58.0, ROW);
    let height = row_h * rows.len() as f32;
    let card = Rect::new(left.x, left.y, left.w, height + if curve.is_some() { CURVE } else { 0.0 });
    widgets::card(ui, card);
    let mut top = card.y;
    for (i, (knob, name, sub)) in rows.iter().enumerate() {
        let mut r = Rect::new(card.x, top, card.w, row_h);
        let filament = measured::in_use(p).filter(|_| *knob == Knob::PressureAdvance);
        if let Some(filament) = filament {
            r.h = card.h - height + row_h;
            curve_row(ui, r, filament, curve.as_ref(), measured::flow_now(s), p.ready());
        } else {
            step_row(ui, r, s, view, knob, name, sub.as_deref(), i > 0);
        }
        top = r.bottom();
    }
    let row = Rect::new(left.x, card.bottom() + GAP, left.w, STEPS);
    let label = ui.tr("Z step");
    let x0 = row.x + ui.measure(&label.to_uppercase(), &widgets::SECTION_LABEL) + 8.0;
    widgets::section_label(ui, row.x, row.center_y() - lh(12.5) / 2.0, label);
    let w = (row.right() - x0 - 8.0 * (Z_STEPS.len() as f32 - 1.0)) / Z_STEPS.len() as f32;
    for (i, step) in Z_STEPS.iter().enumerate() {
        let kind = if i == view.z_step { ButtonKind::On } else { ButtonKind::Plain };
        let r = Rect::new(x0 + i as f32 * (w + 8.0), row.y, w, row.h);
        widgets::button(ui, r, kind, Label::new(&format!("{step}"), 16.0), Action::Print(PrintAction::ZStep(i)), true);
    }

    // Fans and the polar cooler, then Objects and Pause at layer, and the max flow, their rows sharing the column's
    // height down to 58 where 64 each don't fit.
    let some_buttons = !buttons.is_empty();
    let fixed = if right_rows > 0 { GAP } else { 0.0 }
        + if some_buttons { BUTTONS } else { 0.0 }
        + if some_buttons && limit.is_some() { GAP } else { 0.0 };
    let count = right_rows + limit.is_some() as usize;
    let row = if count == 0 { ROW } else { ((right.h - fixed) / count as f32).floor().clamp(58.0, ROW) };
    let mut y = right.y;
    if right_rows > 0 {
        let card = Rect::new(right.x, y, right.w, row * right_rows as f32);
        widgets::card(ui, card);
        for (i, fan) in fans.iter().enumerate() {
            let r = Rect::new(card.x, card.y + i as f32 * row, card.w, row);
            step_row(ui, r, s, view, &Knob::Fan(fan.object.clone()), fan.label, None, i > 0);
        }
        if let Some(on) = polar {
            let r = Rect::new(card.x, card.y + fans.len() as f32 * row, card.w, row);
            let action = Action::Print(PrintAction::PolarCooler);
            switch_row(ui, r, "Polar cooler", on, action, !fans.is_empty(), p.ready());
        }
        y = card.bottom() + GAP;
    }
    let half = (right.w - GAP) / 2.0;
    for (i, (title, sub, action)) in buttons.into_iter().enumerate() {
        let r = Rect::new(right.x + i as f32 * (half + GAP), y, half, BUTTONS);
        two_line_button(ui, r, title, &sub, Action::Print(action));
    }
    if let Some((flow, hold)) = limit {
        let y = if some_buttons { y + BUTTONS + GAP } else { y };
        limit_card(ui, Rect::new(right.x, y, right.w, row), flow, hold, p.ready() && p.job_active());
    }
}

/// Objects and Pause at layer, each with its line, where the print offers them.
fn layer_and_objects(s: &State) -> Vec<(&'static str, String, PrintAction)> {
    let p = &s.printer;
    let (count, left_out) = objects::count(p);
    let mut buttons: Vec<(&'static str, String, PrintAction)> = Vec::new();
    if count > 0 {
        let sub = match (s.language(), left_out) {
            (crate::data::i18n::Language::Hungarian, n) if n > 0 => format!("Még {} / {count}", count - left_out),
            (crate::data::i18n::Language::English, n) if n > 0 => format!("{} of {count} left", count - left_out),
            (crate::data::i18n::Language::French, n) if n > 0 => format!("{} sur {count} restants", count - left_out),
            (crate::data::i18n::Language::Hungarian, _) => format!("{count} a lapon"),
            (crate::data::i18n::Language::English, _) => format!("{count} on the plate"),
            (crate::data::i18n::Language::French, _) => format!("{count} sur le plateau"),
            (crate::data::i18n::Language::Russian, n) if n > 0 => format!("Осталось {} из {count}", count - left_out),
            (crate::data::i18n::Language::Russian, _) => format!("На столе: {count}"),
            (crate::data::i18n::Language::Chinese, n) if n > 0 => format!("剩余 {} / {count}", count - left_out),
            (crate::data::i18n::Language::Japanese, n) if n > 0 => format!("残り {} / {count}", count - left_out),
            (crate::data::i18n::Language::Chinese, _) => format!("热床上 {count} 个"),
            (crate::data::i18n::Language::Japanese, _) => format!("ベッド上に {count} 個"),
        };
        buttons.push(("Objects", sub, PrintAction::Objects));
    }
    if let Some(armed) = pause_layer::armed(p, s.language()) {
        buttons.push(("Pause at layer", armed, PrintAction::PauseAtLayer));
    }
    buttons
}

/// The loaded filament's max flow, what it does to this print, and the way past it or back. The button takes the room
/// of its longer name, so nothing moves as it changes.
fn limit_card(ui: &mut Ui<Action>, r: Rect, flow: f64, hold: Hold, ready: bool) {
    let t = ui.theme;
    let (ink, ink_2, accent_ink) = (t.ink, t.ink_2, t.accent_ink);
    widgets::card(ui, r);
    let number = crate::data::gcode::number(flow);
    let (off, limit) = (ui.tr("Don't limit"), ui.tr("Limit to {flow} mm³/s").replace("{flow}", &number));
    let style = TextStyle::new(16.0, CONTROL);
    let w = ui.measure(off, &style).max(ui.measure(&limit, &style)) + 24.0;
    let inner = r.inset_xy(12.0, 0.0);
    let w = w.min(inner.w * 0.56);
    let button = Rect::new(r.right() - 6.0 - w, r.center_y() - 26.0, w, 52.0);
    let label = if hold == Hold::Off { &limit } else { off };
    let action = Action::Print(PrintAction::HoldToFlow(hold == Hold::Off));
    widgets::button(ui, button, ButtonKind::Plain, Label::new(label, 16.0), action, ready);

    let width = button.x - 8.0 - inner.x;
    let (text, weight, color) = match hold {
        Hold::Held => (format!("{number} {}", ui.tr("mm³/s")), 400, ink_2),
        Hold::Slowing => (ui.tr("Slowed to {flow} mm³/s").replace("{flow}", &number), SEMIBOLD, accent_ink),
        Hold::Off => (ui.tr("No limit until this print ends").to_string(), SEMIBOLD, ink),
    };
    let sub = widgets::one_line(ui, &text, TextStyle::new(14.0, weight), width);
    let lines = widgets::wrap(ui, &text, &sub, width, 2);
    // Closer with a line under the name that takes two.
    let leading = if lines.len() > 1 { 1.15 } else { 1.25 };
    let (name_h, sub_h) = (16.0 * leading, sub.size * leading);
    let top = r.center_y() - (name_h + sub_h * lines.len() as f32) / 2.0;
    widgets::text_fit(ui, inner.x, top, name_h, ui.tr("Max flow"), TextStyle::new(16.0, SEMIBOLD), ink, width);
    for (i, line) in lines.iter().enumerate() {
        widgets::text_fit(ui, inner.x, top + name_h + i as f32 * sub_h, sub_h, line, sub, color, width);
    }
}

/// A row with its name and a switch at the right, the whole row its touch target. A row after the first has a line
/// along its top.
fn switch_row(ui: &mut Ui<Action>, r: Rect, name: &'static str, on: bool, action: Action, line: bool, ready: bool) {
    let t = ui.theme;
    let (ink, line_color) = (t.ink, t.line);
    if line {
        ui.push(Step::Box { r: Rect::new(r.x, r.y, r.w, 1.0), radius: 0.0, fill: line_color, ring: None });
    }
    let name_h = 16.0 * 1.25;
    let name = ui.tr(name);
    widgets::text(ui, r.x + 12.0, r.center_y() - name_h / 2.0, name_h, name, TextStyle::new(16.0, SEMIBOLD), ink);
    let x = r.right() - 12.0 - toggle::WIDTH;
    toggle::toggle(ui, x, r.center_y() - toggle::HEIGHT / 2.0, on, r, action, ready);
}

/// The mockup's `StepRow`: the name over a line, and − value +. A row after the first has a line
/// along its top.
fn step_row(
    ui: &mut Ui<Action>,
    r: Rect,
    s: &State,
    view: &PrintView,
    knob: &Knob,
    name: &str,
    sub: Option<&str>,
    line: bool,
) {
    let t = ui.theme;
    let (ink, ink_3, inset, accent) = (t.ink, t.ink_3, t.inset, t.accent);
    let line_color = t.line;
    if line {
        ui.push(Step::Box { r: Rect::new(r.x, r.y, r.w, 1.0), radius: 0.0, fill: line_color, ring: None });
    }
    let inner = r.inset_xy(12.0, 0.0);
    let mid = r.center_y();
    let plus = Rect::new(inner.right() - 52.0, mid - 26.0, 52.0, 52.0);
    let value = Rect::new(plus.x - 8.0 - 86.0, plus.y, 86.0, 52.0);
    let minus = Rect::new(value.x - 8.0 - 52.0, plus.y, 52.0, 52.0);

    let x = inner.x;
    let name_style = TextStyle::new(16.0, SEMIBOLD);
    let width = minus.x - 8.0 - x;
    let (name_h, sub_h) = (16.0 * 1.25, 14.0 * 1.25);
    let translated = crate::data::i18n::text(s.language(), name);
    let name_lines =
        if sub.is_none() { widgets::wrap(ui, translated, &name_style, width, 2) } else { vec![translated.into()] };
    let names_h = name_h * name_lines.len() as f32;
    let sub_style = TextStyle::new(14.0, 400);
    let sub_lines = sub
        .map_or(Vec::new(), |sub| widgets::wrap(ui, crate::data::i18n::text(s.language(), sub), &sub_style, width, 2));
    let top = mid - (names_h + sub_h * sub_lines.len() as f32) / 2.0;
    for (line, text) in name_lines.iter().enumerate() {
        widgets::text(ui, x, top + line as f32 * name_h, name_h, text, name_style, ink);
    }
    for (line, text) in sub_lines.iter().enumerate() {
        widgets::text_fit(ui, x, top + names_h + line as f32 * sub_h, sub_h, text, sub_style, ink_3, width);
    }

    let down = next(s, view, knob, false);
    let up = next(s, view, knob, true);
    let step = |up: bool| Action::Print(PrintAction::Step(knob.clone(), up));
    widgets::button(ui, minus, ButtonKind::Plain, Label::new(ui.tr("−"), 22.0), step(false), down.is_some());
    widgets::button(ui, plus, ButtonKind::Plain, Label::new(ui.tr("+"), 22.0), step(true), up.is_some());

    let pending = view.pending.iter().any(|p| p.knob == *knob);
    let ring = pending.then(|| Ring::inset(accent, 1.5));
    ui.push(Step::Box { r: value, radius: 12.0, fill: inset, ring });
    let text = value_text(knob, shown(s, view, knob));
    let text = crate::data::i18n::text(s.language(), &text).to_string();
    let style = TextStyle::new(21.0, BOLD);
    let w = ui.measure(&text, &style);
    ui.push(Step::Text {
        x: value.center_x() - w / 2.0,
        baseline: baseline(value.center_y() - lh(21.0) / 2.0, lh(21.0), 21.0),
        text,
        style,
        color: ink,
    });
}

/// Pressure advance while a curve is in use, in the accent's tint: whose it is, that the print file's values are ignored,
/// the way back to them, and under those the curve with the flow being printed on it.
fn curve_row(ui: &mut Ui<Action>, r: Rect, filament: &str, curve: Option<&Curve>, now: Option<f64>, ready: bool) {
    let t = ui.theme;
    let (ink, ink_2, accent_ink, line_color, tint) = (t.ink, t.ink_2, t.accent_ink, t.line, t.accent_tint);
    widgets::rounded(ui, r, 0.0, tint);
    widgets::rounded(ui, Rect::new(r.x, r.y, r.w, 1.0), 0.0, line_color);
    let (row, below) = r.split_top(if curve.is_some() { r.h - CURVE } else { r.h }, 0.0);
    let inner = row.inset_xy(12.0, 0.0);
    let mid = row.center_y();
    let button = Rect::new(inner.right() - 118.0, mid - 26.0, 118.0, 52.0);
    let width = button.x - 8.0 - inner.x;
    let title = ui.tr("Pressure curve");
    let (name_h, sub_h) = (16.0 * 1.25, 14.0 * 1.25);
    let height = name_h + sub_h * if filament.is_empty() { 1.0 } else { 2.0 };
    let mut y = mid - height / 2.0;
    widgets::text_fit(ui, inner.x, y, name_h, title, TextStyle::new(16.0, SEMIBOLD), ink, width);
    y += name_h;
    if !filament.is_empty() {
        widgets::text_fit(ui, inner.x, y, sub_h, filament, TextStyle::new(14.0, 400), ink_2, width);
        y += sub_h;
    }
    let ignored = TextStyle::new(14.0, SEMIBOLD);
    widgets::text_fit(ui, inner.x, y, sub_h, ui.tr("File's PA ignored"), ignored, accent_ink, width);
    let label = Label::new(ui.tr("Use file's"), 16.0);
    widgets::button(ui, button, ButtonKind::Plain, label, Action::Print(PrintAction::CurveOff), ready);
    let Some(curve) = curve else { return };
    measure_charts::spark(ui, Rect::new(inner.x, below.y - 6.0, inner.w, below.h + 6.0), curve, now);
    if let Some(now) = now {
        // The pressure advance in use right now, in the corner the curve leaves empty.
        let (value, flow) = (format!("{:.3}", curve.advance(now)), format!("{now:.1} {}", ui.tr("mm³/s")));
        let small = TextStyle::new(13.5, SEMIBOLD);
        let runs =
            [(&*flow, small, ink_2, 0.0), ("PA", small, ink, 12.0), (&*value, TextStyle::new(21.0, BOLD), ink, 5.0)];
        let x = inner.right() - widgets::runs_width(ui, &runs);
        widgets::text_runs(ui, x, below.bottom() - 7.0, &runs);
    }
}

/// A 56 tall button with its name in 15 px over a 12 px line in the third ink.
fn two_line_button(ui: &mut Ui<Action>, r: Rect, title: &str, sub: &str, action: Action) {
    widgets::button(ui, r, ButtonKind::Plain, Label::new(ui.tr(""), 16.0), action, true);
    let t = ui.theme;
    let (ink, ink_3) = (t.ink, t.ink_3);
    let (title_style, sub_style) = (TextStyle::new(16.0, CONTROL), TextStyle::new(13.5, CONTROL));
    let top = r.center_y() - (lh(16.0) + lh(13.5)) / 2.0;
    let title = crate::data::i18n::text(ui.locale(), title);
    let fitted = ui.fit(title, &title_style, r.w - 16.0);
    let w = ui.measure(&fitted, &title_style);
    widgets::text(ui, r.center_x() - w / 2.0, top, lh(16.0), &fitted, title_style, ink);
    let fitted = ui.fit(sub, &sub_style, r.w - 16.0);
    let w = ui.measure(&fitted, &sub_style);
    widgets::text(ui, r.center_x() - w / 2.0, top + lh(16.0), lh(13.5), &fitted, sub_style, ink_3);
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::gfx::color::Theme;
    use crate::gfx::text::Fonts;
    use crate::screens::{build, Look};
    use serde_json::json;
    use std::path::Path;

    fn offered(name: &str) -> Vec<Action> {
        let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures").join(name);
        let (s, v) = crate::fixture::load(&path).unwrap();
        let look = Look { theme: Theme::dark(None), logo: None, mark: None, big_mark: None };
        build(&s, &look, &v, &Fonts::new(), None).hits.into_iter().map(|(_, a)| a).collect()
    }

    #[test]
    fn quiet_hours_notice_only_while_they_slow_the_print() {
        let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/tune-quiet-hours.json");
        let (mut s, _) = crate::fixture::load(&path).unwrap();
        assert_eq!(quiet_speed(&s), Some(75.0));
        assert_eq!(quiet_text(Language::English, 75.0), "Quiet hours slow this print to 75%.");
        s.printer.merge(&json!({QUIET_HOURS: {"slowing": false}}));
        assert_eq!(quiet_speed(&s), None, "active between prints, or not slowing");
        let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/tune.json");
        let (s, _) = crate::fixture::load(&path).unwrap();
        assert_eq!(quiet_speed(&s), None, "no module");
        let mut p = crate::data::printer::Printer::default();
        p.set_objects(&json!({"objects": [QUIET_HOURS]}));
        assert_eq!(p.subscription()["objects"][QUIET_HOURS], json!(["slowing", "speed"]));
    }

    #[test]
    fn polar_cooler_switch_only_where_offered() {
        let polar = Action::Print(PrintAction::PolarCooler);
        assert!(offered("tune-polar-cooler.json").contains(&polar));
        assert!(!offered("tune.json").contains(&polar), "no polar cooler on this printer");
    }

    #[test]
    fn pressure_advance_where_klipper_reports_it_and_no_heaters() {
        let step = |knob: Knob| Action::Print(PrintAction::Step(knob, true));
        let hits = offered("tune.json");
        assert!(hits.contains(&step(Knob::PressureAdvance)));
        assert!(!hits
            .iter()
            .any(|a| matches!(a, Action::Print(PrintAction::Step(Knob::Heater(_), _) | PrintAction::Keypad(_)))));

        let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/tune.json");
        let (mut s, v) = crate::fixture::load(&path).unwrap();
        s.printer.merge(&json!({"extruder": {"pressure_advance": null}}));
        let look = Look { theme: Theme::dark(None), logo: None, mark: None, big_mark: None };
        let hits: Vec<Action> = build(&s, &look, &v, &Fonts::new(), None).hits.into_iter().map(|(_, a)| a).collect();
        assert!(!hits.contains(&step(Knob::PressureAdvance)), "no pressure advance from Klipper");
        assert!(hits.contains(&step(Knob::ZOffset)));
    }

    #[test]
    fn a_pressure_curve_replaces_the_value_and_offers_the_files() {
        let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/tune.json");
        let (mut s, v) = crate::fixture::load(&path).unwrap();
        let look = Look { theme: Theme::dark(None), logo: None, mark: None, big_mark: None };
        let mut shown = |extruder: serde_json::Value| {
            s.printer.merge(&json!({ "extruder": extruder }));
            let ui = build(&s, &look, &v, &Fonts::new(), None);
            let hits: Vec<Action> = ui.hits.iter().map(|(_, a)| a.clone()).collect();
            (
                hits.contains(&Action::Print(PrintAction::CurveOff)),
                hits.contains(&Action::Print(PrintAction::Step(Knob::PressureAdvance, true))),
                format!("{:?}", ui.items),
            )
        };
        let (off, step, steps) = shown(json!({"pressure_curve": true, "pressure_curve_name": "Polymaker PLA"}));
        assert!(off && !step, "the ignored value can't be stepped");
        assert!(steps.contains("Polymaker PLA") && steps.contains("File's PA ignored"));
        let (off, step, steps) = shown(json!({"pressure_curve": false, "pressure_curve_name": ""}));
        assert!(!off && step);
        assert!(!steps.contains("File's PA ignored"));
    }

    #[test]
    fn a_max_flow_offers_the_way_past_it_and_back() {
        let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/tune-max-flow.json");
        let (mut s, v) = crate::fixture::load(&path).unwrap();
        let look = Look { theme: Theme::dark(None), logo: None, mark: None, big_mark: None };
        let mut shown = |status: serde_json::Value| {
            s.printer.merge(&json!({ measured::OBJECT: status }));
            let ui = build(&s, &look, &v, &Fonts::new(), None);
            let offers = |on| ui.hits.iter().any(|(_, a)| *a == Action::Print(PrintAction::HoldToFlow(on)));
            (offers(false), offers(true))
        };
        assert_eq!(shown(json!({"limit": 22, "unlimited": false})), (true, false));
        assert_eq!(shown(json!({"limit": 22, "unlimited": true})), (false, true));
        assert_eq!(shown(json!({"limit": null, "unlimited": true})), (false, false), "nothing to hold the print to");
    }
}
