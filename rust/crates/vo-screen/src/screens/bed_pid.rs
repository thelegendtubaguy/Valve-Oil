//! Settings → Calibration → Bed PID: measures how the bed heats and cools with Klipper's `PID_CALIBRATE`, which then
//! holds its temperature with the result. The bed has no model predictive control, which the nozzle gets in Full
//! calibration. Valve Oil UI has it in the bed's menu under Control → Temperatures.

use super::frame::content;
use super::settings::Act as SettingsAct;
use super::Action;
use crate::data::commands::Call;
use crate::data::heaters;
use crate::data::state::State;
use crate::gfx::geom::Rect;
use crate::gfx::text::TextStyle;
use crate::ui::frame::Ui;
use crate::ui::widgets::{self, lh, ButtonKind, Label, StepperLook, BOLD};
use serde_json::{json, Value};

/// Klipper's calibration: the heater it measures, or null, and how far it is.
pub const OBJECT: &str = "pid_calibrate";
const COMMAND: &str = "PID_CALIBRATE";
const BED: &str = "heater_bed";
/// The temperatures offered, and − and +'s step. The measurement overshoots, so it stays clear of the bed's maximum,
/// where Klipper shuts the printer down.
const LOWEST: i64 = 40;
const HIGHEST: i64 = 110;
const MARGIN: f64 = 10.0;
const STEP: i64 = 5;
const USUAL: i64 = 60;

/// The page and what the operator chose on it. Klipper keeps the measurement.
#[derive(Clone, Debug, PartialEq, Eq, Default)]
pub struct PidView {
    pub open: bool,
    pub temp: Option<i64>,
    /// Stop was touched, until the next calibration.
    pub stopping: bool,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Act {
    /// Open the page from Calibration.
    Open,
    /// − (false) or + (true) on the temperature.
    Step(bool),
    Start,
    Stop,
}

pub fn available(s: &State) -> bool {
    s.printer.has(OBJECT) && s.printer.has(BED) && s.commands.iter().any(|c| c == COMMAND)
}

/// The bed is being calibrated, from here or anywhere else.
pub fn running(s: &State) -> bool {
    s.connected && s.printer.ready() && s.printer.text(OBJECT, "heater") == BED
}

fn highest(s: &State) -> i64 {
    let max = s.printer.settings.get(BED).and_then(|c| c["max_temp"].as_f64()).map_or(f64::MAX, |max| max - MARGIN);
    (heaters::range(&s.printer, BED).max.min(max) as i64 / STEP * STEP).clamp(LOWEST, HIGHEST)
}

pub fn temp(s: &State, view: &PidView) -> i64 {
    view.temp.unwrap_or(USUAL).clamp(LOWEST, highest(s))
}

pub fn step(s: &State, view: &mut PidView, up: bool) {
    let next = temp(s, view) + if up { STEP } else { -STEP };
    view.temp = Some(next.clamp(LOWEST, highest(s)));
}

/// Why it can't start now. The app checks again before it sends anything.
pub fn blocked(s: &State) -> Option<&'static str> {
    super::filament_measure::blocked(s).or_else(|| {
        // The save writes every pending value, so one from elsewhere is the operator's to keep or discard first.
        (s.printer.get("configfile", "save_config_pending").as_bool() == Some(true))
            .then_some("Save or discard pending configuration changes first.")
    })
}

pub fn start(s: &State, view: &PidView) -> Option<Call> {
    if !available(s) || running(s) || blocked(s).is_some() {
        return None;
    }
    Some(Call::gcode(format!("{COMMAND} HEATER={BED} TARGET={}\nSAVE_CONFIG RESTART=0", temp(s, view))))
}

/// A command would wait for the calibration to end, since it holds Klipper's G-code queue.
pub fn stop() -> Call {
    Call { method: "printer.pid_calibrate.stop", params: json!({}) }
}

fn action(a: Act) -> Action {
    Action::BedPid(a)
}

// ---- drawing ---------------------------------------------------------------------------------------------------------

const PAD: f32 = 20.0;
const BUTTON_H: f32 = 52.0;

pub fn title(ui: &mut Ui<Action>, r: Rect) {
    widgets::back_title(ui, r, ui.tr("Bed PID"), "", Action::Settings(SettingsAct::Back));
}

pub fn draw(ui: &mut Ui<Action>, s: &State, view: &PidView) {
    let (ink, ink_2, accent_ink, warn) = (ui.theme.ink, ui.theme.ink_2, ui.theme.accent_ink, ui.theme.warn);
    let card = content();
    widgets::card(ui, card);
    let inner = card.inset(PAD);
    let y = widgets::para(
        ui,
        (inner.x, inner.y, inner.w),
        ui.tr("Heats the bed to the temperature below, measures how it heats and cools, and holds its temperature with the result. Takes a few minutes. Choose the temperature you print at most."),
        TextStyle::new(16.0, 400),
        ink_2,
        4,
    );
    let (body, foot) = Rect::new(inner.x, y, inner.w, inner.bottom() - y).split_bottom(BUTTON_H, 12.0);
    let running = running(s);

    // The bed's temperature now, and what it's heated to.
    let style = TextStyle::new(40.0, BOLD);
    let now = s.printer.num(BED, "temperature").map_or("—".to_string(), |t| format!("{t:.0}°"));
    let mid = body.center_y();
    widgets::text(ui, body.x, mid - lh(40.0) / 2.0, lh(40.0), &now, style, ink);
    let target = temp(s, view);
    if running {
        let x = body.x + 130.0;
        let w = body.right() - x;
        widgets::text_fit(
            ui,
            x,
            mid - lh(19.0) - 4.0,
            lh(19.0),
            ui.tr("Measuring the bed…"),
            TextStyle::new(19.0, BOLD),
            accent_ink,
            w,
        );
        let done = s.printer.num(OBJECT, "progress").unwrap_or(0.0).clamp(0.0, 1.0) as f32;
        widgets::bar(ui, Rect::new(x, mid + 8.0, w, 10.0), done);
        let label = Label::new(ui.tr(if view.stopping { "Stopping…" } else { "Stop" }), 17.0);
        let button = foot.split_right((label.width(ui) + 40.0).max(160.0), 0.0).1;
        widgets::button(ui, button, ButtonKind::Danger, label, action(Act::Stop), !view.stopping);
        return;
    }
    let look = StepperLook { button: 56.0, gap: 8.0, radius: 12.0, size: 26.0 };
    let r = Rect::new(body.right() - 260.0, mid - 28.0, 260.0, 56.0);
    let side = |sign, up, can| (Label::new(sign, 24.0), action(Act::Step(up)), can);
    let (down, up) = (side("−", false, target > LOWEST), side("+", true, target < highest(s)));
    widgets::stepper(ui, r, look, (&format!("{target}°"), ink), down, up);
    let label = Label::new(say!(ui.locale(), "control.temps.calibrate"), 17.0);
    let button = foot.split_right((label.width(ui) + 40.0).max(160.0), 0.0).1;
    if let Some(reason) = blocked(s) {
        let style = TextStyle::new(14.0, 400);
        widgets::para(ui, (foot.x, foot.y + 4.0, foot.w), ui.tr(reason), style, warn, 2);
    } else {
        widgets::button(ui, button, ButtonKind::Primary, label, action(Act::Start), true);
    }
}

/// From a state file's `view.bed_pid`: `{"open": true, "temp": 80, "stopping": false}`.
pub fn from_fixture(v: &Value) -> PidView {
    PidView {
        open: v["open"].as_bool().unwrap_or(false),
        temp: v["temp"].as_i64(),
        stopping: v["stopping"].as_bool().unwrap_or(false),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn state(extra: Value, max_temp: f64) -> State {
        let mut s = State { connected: true, commands: vec![COMMAND.into()], ..State::default() };
        s.printer
            .set_objects(&json!({"objects": ["webhooks", "print_stats", "idle_timeout", "configfile", BED, OBJECT]}));
        s.printer.merge(&json!({"webhooks": {"state": "ready"}, "print_stats": {"state": "standby"}, "idle_timeout": {"state": "Ready"}, "configfile": {"save_config_pending": false}, BED: {"temperature": 24.0, "target": 0.0}, OBJECT: {"heater": null, "progress": 0.0}}));
        s.printer.set_settings(&json!({BED: {"min_temp": -100, "max_temp": max_temp}}));
        s.printer.merge(&extra);
        s
    }

    #[test]
    fn it_calibrates_at_the_chosen_temperature_and_saves() {
        let s = state(json!({}), 125.0);
        let mut view = PidView::default();
        let script = |v: &PidView| start(&s, v).unwrap().params["script"].as_str().unwrap().to_string();
        assert_eq!(script(&view), "PID_CALIBRATE HEATER=heater_bed TARGET=60\nSAVE_CONFIG RESTART=0");
        step(&s, &mut view, true);
        assert_eq!(script(&view), "PID_CALIBRATE HEATER=heater_bed TARGET=65\nSAVE_CONFIG RESTART=0");
        for _ in 0..40 {
            step(&s, &mut view, true);
        }
        assert_eq!(temp(&s, &view), 110);
        for _ in 0..40 {
            step(&s, &mut view, false);
        }
        assert_eq!(temp(&s, &view), 40);
    }

    #[test]
    fn it_stays_clear_of_the_smart_5_beds_maximum() {
        let s = state(json!({}), 85.0);
        assert_eq!(temp(&s, &PidView { temp: Some(110), ..PidView::default() }), 75);
    }

    #[test]
    fn nothing_starts_while_the_printer_is_busy_or_a_save_waits() {
        for extra in [
            json!({"print_stats": {"state": "printing"}}),
            json!({"print_stats": {"state": "paused"}}),
            json!({"idle_timeout": {"state": "Printing"}}),
            json!({"configfile": {"save_config_pending": true}}),
            json!({OBJECT: {"heater": BED}}),
        ] {
            assert_eq!(start(&state(extra.clone(), 125.0), &PidView::default()), None, "{extra}");
        }
        assert!(running(&state(json!({OBJECT: {"heater": BED, "progress": 0.5}}), 125.0)));
        assert!(!running(&state(json!({OBJECT: {"heater": "extruder"}}), 125.0)));
    }
}
