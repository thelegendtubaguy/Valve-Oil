//! Tune (mockup `tune`, approved 2026-12-06): VO UI's Tune panel as − value + rows. The heater targets the printer
//! has, speed, flow, and Z offset on the left; the fans it has and the polar cooler's switch where it is offered,
//! Objects and Pause at layer when the print offers them, and the Z offset steps on the right. Heater targets step by
//! 5°, and touching one opens the keypad for any other.

use super::super::frame::CONTENT;
use super::Z_STEPS;
use super::{heater_range, next, objects, pause_layer, shown, value_text, Knob, PrintAction, PrintView};
use crate::data::commands::print::tune_fans;
use crate::data::control::polar_cooler;
use crate::data::heaters;
use crate::data::printer::heater_label;
use crate::data::state::State;
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::gfx::text::{baseline, TextStyle};
use crate::ui::frame::Ui;
use crate::ui::keypad::{self, Key};
use crate::ui::step::{Ring, Step};
use crate::ui::toggle;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, CONTROL, SEMIBOLD};

use super::super::Action;

const GAP: f32 = 12.0;
const ROW: f32 = 64.0;
/// The heaters Tune sets, in its order, when Klipper has them.
const HEATERS: [&str; 3] = ["extruder", "heater_bed", "heater_generic chamber"];

pub fn draw(ui: &mut Ui<Action>, s: &State, view: &PrintView) {
    let p = &s.printer;
    let col = (CONTENT.w - GAP) / 2.0;
    let (left, right) = CONTENT.split_left(col, GAP);

    // Heaters, speed, flow, Z offset.
    widgets::card(ui, left);
    let series = p.heaters(false);
    let mut rows: Vec<(Knob, String, Option<String>, Option<Color>)> = Vec::new();
    for o in HEATERS.iter().filter(|o| p.has(o)) {
        let now = p.num(o, "temperature").map(|t| match s.language() {
            crate::data::i18n::Language::English => format!("now {t:.0}°"),
            crate::data::i18n::Language::Russian => format!("сейчас {t:.0}°"),
        });
        let color = series.iter().find(|h| h.object == *o).map(|h| ui.theme.series(h.series));
        rows.push((Knob::Heater(o.to_string()), heater_label(o, s.language()), now, color));
    }
    rows.push((Knob::Speed, ui.tr("Speed").into(), None, None));
    rows.push((Knob::Flow, ui.tr("Flow").into(), None, None));
    let z_step = Z_STEPS[view.z_step.min(Z_STEPS.len() - 1)];
    let step = match s.language() {
        crate::data::i18n::Language::English => format!("step {z_step}"),
        crate::data::i18n::Language::Russian => format!("шаг {z_step}"),
    };
    rows.push((Knob::ZOffset, ui.tr("Z offset").into(), Some(step), None));
    for (i, (knob, name, sub, color)) in rows.iter().enumerate() {
        let r = Rect::new(left.x, left.y + i as f32 * ROW, left.w, ROW);
        step_row(ui, r, s, view, knob, name, sub.as_deref(), *color, i > 0);
    }

    // Fans and the polar cooler, Objects and Pause at layer, and the Z steps.
    let mut y = right.y;
    let fans = tune_fans(p);
    let polar = polar_cooler(p);
    let rows = fans.len() + polar.is_some() as usize;
    if rows > 0 {
        let card = Rect::new(right.x, y, right.w, ROW * rows as f32);
        widgets::card(ui, card);
        for (i, fan) in fans.iter().enumerate() {
            let r = Rect::new(card.x, card.y + i as f32 * ROW, card.w, ROW);
            step_row(ui, r, s, view, &Knob::Fan(fan.object.clone()), fan.label, None, None, i > 0);
        }
        if let Some(on) = polar {
            let r = Rect::new(card.x, card.y + fans.len() as f32 * ROW, card.w, ROW);
            switch_row(ui, r, "Polar cooler", on, Action::Print(PrintAction::PolarCooler), !fans.is_empty());
        }
        y = card.bottom() + GAP;
    }
    let (count, left_out) = objects::count(p);
    let mut buttons: Vec<(&str, String, PrintAction)> = Vec::new();
    if count > 0 {
        let sub = match (s.language(), left_out) {
            (crate::data::i18n::Language::English, n) if n > 0 => format!("{} of {count} left", count - left_out),
            (crate::data::i18n::Language::English, _) => format!("{count} on the plate"),
            (crate::data::i18n::Language::Russian, n) if n > 0 => format!("Осталось {} из {count}", count - left_out),
            (crate::data::i18n::Language::Russian, _) => format!("На столе: {count}"),
        };
        buttons.push(("Objects", sub, PrintAction::Objects));
    }
    if let Some(armed) = pause_layer::armed(p, s.language()) {
        buttons.push(("Pause at layer", armed, PrintAction::PauseAtLayer));
    }
    let half = (right.w - GAP) / 2.0;
    for (i, (title, sub, action)) in buttons.into_iter().enumerate() {
        let r = Rect::new(right.x + i as f32 * (half + GAP), y, half, 56.0);
        two_line_button(ui, r, title, &sub, Action::Print(action));
    }

    // The Z steps along the bottom, 48 tall, their chips after the label.
    let row = Rect::new(right.x, right.bottom() - 48.0, right.w, 48.0);
    let label = ui.tr("Z step");
    let x0 = right.x + ui.measure(&label.to_uppercase(), &widgets::SECTION_LABEL) + 8.0;
    widgets::section_label(ui, row.x, row.center_y() - lh(11.0) / 2.0, label);
    let w = (row.right() - x0 - 8.0 * (Z_STEPS.len() as f32 - 1.0)) / Z_STEPS.len() as f32;
    for (i, step) in Z_STEPS.iter().enumerate() {
        let kind = if i == view.z_step { ButtonKind::On } else { ButtonKind::Plain };
        let r = Rect::new(x0 + i as f32 * (w + 8.0), row.y, w, row.h);
        widgets::button(ui, r, kind, Label::new(&format!("{step}"), 15.0), Action::Print(PrintAction::ZStep(i)), true);
    }
}

/// A row with its name and a switch at the right, the whole row its touch target. A row after the first has a line
/// along its top.
fn switch_row(ui: &mut Ui<Action>, r: Rect, name: &'static str, on: bool, action: Action, line: bool) {
    let t = ui.theme;
    let (ink, line_color) = (t.ink, t.line);
    if line {
        ui.push(Step::Box { r: Rect::new(r.x, r.y, r.w, 1.0), radius: 0.0, fill: line_color, ring: None });
    }
    let name_h = 15.0 * 1.25;
    let name = ui.tr(name);
    widgets::text(ui, r.x + 12.0, r.center_y() - name_h / 2.0, name_h, name, TextStyle::new(15.0, SEMIBOLD), ink);
    let x = r.right() - 12.0 - toggle::WIDTH;
    toggle::toggle(ui, x, r.center_y() - toggle::HEIGHT / 2.0, on, r, action, true);
}

/// The mockup's `StepRow`: an optional swatch, the name over a line, and − value +. A row after the first has a line
/// along its top.
fn step_row(
    ui: &mut Ui<Action>,
    r: Rect,
    s: &State,
    view: &PrintView,
    knob: &Knob,
    name: &str,
    sub: Option<&str>,
    swatch: Option<Color>,
    line: bool,
) {
    let t = ui.theme;
    let (ink, ink_3, inset, accent, line_color) = (t.ink, t.ink_3, t.inset, t.accent, t.line);
    if line {
        ui.push(Step::Box { r: Rect::new(r.x, r.y, r.w, 1.0), radius: 0.0, fill: line_color, ring: None });
    }
    let inner = r.inset_xy(12.0, 0.0);
    let mid = r.center_y();
    let plus = Rect::new(inner.right() - 52.0, mid - 26.0, 52.0, 52.0);
    let value = Rect::new(plus.x - 8.0 - 86.0, plus.y, 86.0, 52.0);
    let minus = Rect::new(value.x - 8.0 - 52.0, plus.y, 52.0, 52.0);

    let mut x = inner.x;
    if let Some(color) = swatch {
        widgets::swatch(ui, x, mid - 9.0, color);
        x += 4.0 + 8.0;
    }
    let name_style = TextStyle::new(15.0, SEMIBOLD);
    let width = minus.x - 8.0 - x;
    let (name_h, sub_h) = (15.0 * 1.25, 13.0 * 1.25);
    let translated = crate::data::i18n::text(s.language(), name);
    let name_lines =
        if sub.is_none() { widgets::wrap(ui, translated, &name_style, width, 2) } else { vec![translated.into()] };
    let names_h = name_h * name_lines.len() as f32;
    let top = mid - (names_h + if sub.is_some() { sub_h } else { 0.0 }) / 2.0;
    for (line, text) in name_lines.iter().enumerate() {
        widgets::text(ui, x, top + line as f32 * name_h, name_h, text, name_style, ink);
    }
    if let Some(sub) = sub {
        widgets::text_fit(
            ui,
            x,
            top + names_h,
            sub_h,
            crate::data::i18n::text(s.language(), sub),
            TextStyle::new(13.0, 400),
            ink_3,
            width,
        );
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
    let style = TextStyle::new(20.0, BOLD);
    let w = ui.measure(&text, &style);
    ui.push(Step::Text {
        x: value.center_x() - w / 2.0,
        baseline: baseline(value.center_y() - lh(20.0) / 2.0, lh(20.0), 20.0),
        text,
        style,
        color: ink,
    });
    if let Knob::Heater(o) = knob {
        ui.hit(value, Action::Print(PrintAction::Keypad(o.clone())));
    }
}

/// A 56 tall button with its name in 15 px over a 12 px line in the third ink.
fn two_line_button(ui: &mut Ui<Action>, r: Rect, title: &str, sub: &str, action: Action) {
    widgets::button(ui, r, ButtonKind::Plain, Label::new(ui.tr(""), 15.0), action, true);
    let t = ui.theme;
    let (ink, ink_3) = (t.ink, t.ink_3);
    let (title_style, sub_style) = (TextStyle::new(15.0, CONTROL), TextStyle::new(12.0, CONTROL));
    let top = r.center_y() - (lh(15.0) + lh(12.0)) / 2.0;
    let title = crate::data::i18n::text(ui.locale(), title);
    let fitted = ui.fit(title, &title_style, r.w - 16.0);
    let w = ui.measure(&fitted, &title_style);
    widgets::text(ui, r.center_x() - w / 2.0, top, lh(15.0), &fitted, title_style, ink);
    let fitted = ui.fit(sub, &sub_style, r.w - 16.0);
    let w = ui.measure(&fitted, &sub_style);
    widgets::text(ui, r.center_x() - w / 2.0, top + lh(15.0), lh(12.0), &fitted, sub_style, ink_3);
}

/// What the keypad shows for a heater, and whether Set can take the entry: (title, range, entry's error, can set).
pub fn keypad_state(s: &State, heater: &str, entry: &str) -> (String, String, bool, bool) {
    let p = &s.printer;
    let target = p.num(heater, "target").unwrap_or(0.0);
    let range = heater_range(p, heater, target);
    let name = heater_label(heater, s.language());
    let title = match s.language() {
        crate::data::i18n::Language::English => format!("{name} target"),
        crate::data::i18n::Language::Russian => format!("Цель: {name}"),
    };
    let span = if range.locked || range.max <= 0.0 {
        crate::data::i18n::text(s.language(), "Off only").to_string()
    } else {
        match s.language() {
            crate::data::i18n::Language::English => {
                format!("{:.0} to {:.0} °C", range.min.max(0.0).ceil(), range.max.floor())
            }
            crate::data::i18n::Language::Russian => {
                format!("{:.0}–{:.0} °C", range.min.max(0.0).ceil(), range.max.floor())
            }
        }
    };
    let value = entry.parse::<f64>().ok();
    let error = value.is_some_and(|v| heaters::target_error(v, range, s.language()).is_some());
    (title, span, error, value.is_some() && !error)
}

/// The keypad over the screen for a heater's target. Set takes any entry; one out of range is refused with the range
/// in red, as VO UI refuses it with the range in a message.
pub fn keypad(ui: &mut Ui<Action>, s: &State, screen: Rect, heater: &str, entry: &str, refused: bool) {
    let (title, span, _, _) = keypad_state(s, heater, entry);
    let on = |k: Key| Action::Print(PrintAction::Key(k));
    let look = keypad::KeypadLook {
        title: &title,
        range: &span,
        entry,
        selected: false,
        error: refused,
        can_set: !entry.is_empty(),
        off: true,
    };
    keypad::keypad(ui, screen, &look, on);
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
    fn polar_cooler_switch_only_where_offered() {
        let polar = Action::Print(PrintAction::PolarCooler);
        assert!(offered("tune-polar-cooler.json").contains(&polar));
        assert!(!offered("tune.json").contains(&polar), "no polar cooler on this printer");
    }

    #[test]
    fn keypad_takes_targets_in_range() {
        let mut s = State::default();
        s.printer.set_objects(&json!({"objects": ["heater_generic chamber"]}));
        s.printer.set_settings(&json!({"heater_generic chamber": {"min_temp": 0, "max_temp": 70, "target_min_temp": 30, "target_max_temp": 68}}));
        let (title, span, error, can_set) = keypad_state(&s, "heater_generic chamber", "6");
        assert_eq!((title.as_str(), span.as_str()), ("Chamber target", "30 to 68 °C"));
        assert!(error && !can_set, "6 is below the lowest target");
        assert!(keypad_state(&s, "heater_generic chamber", "60").3);
        assert!(keypad_state(&s, "heater_generic chamber", "0").3, "0 turns it off");
        assert!(!keypad_state(&s, "heater_generic chamber", "").3);
    }
}
