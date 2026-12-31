//! Resuming a print a power cut or a Klipper stop interrupted, as VO UI offers it (`ui/src/state/power-loss.ts`) and
//! QIDI's touchscreen does with "Power loss detected. Resume printing?".
//!
//! Moonraker marks a job `interrupted` when it starts and finds one still in progress, and Valve Oil's stand-in for
//! QIDI's app marks a print's job so after some Klipper stops. The resume is offered when the newest job in history
//! is interrupted, the layer QIDI's Moonraker recorded for it (`print_state.current_layer` in its settings table) is
//! above 1, and Klipper could take the resume now. Resuming is `printer.print.power_off_print`; discarding marks the
//! job cancelled, so neither screen offers it again. Upstream Moonraker has neither, so a printer without them is
//! never offered a resume.

use super::job::PastJob;
use super::printer::Klippy;
use super::state::State;
use serde_json::Value;

pub const RECORDED_LAYER_SECTION: &str = "print_state";
pub const RECORDED_LAYER_KEY: &str = "current_layer";

/// The resume on offer.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Offer {
    pub job_id: String,
    pub filename: String,
    pub layer: i64,
}

/// What the offer is read from besides history and Klipper's status.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct PowerLoss {
    /// The recorded layer and the job it was read for; `None` inside when there is none (upstream Moonraker, a missing
    /// key, or a value that isn't a layer).
    pub layer: Option<(String, Option<i64>)>,
    /// Jobs resumed or discarded from this screen, hidden at once rather than when history is next read.
    pub handled: Vec<String>,
    /// A Resume or Discard on its way, until Moonraker answers: its buttons are off meanwhile.
    pub sending: bool,
}

/// The layer QIDI's Moonraker recorded for the print, from its settings table's answer, or None without one. QIDI's
/// Moonraker answers with a status, not an RPC error, and the value as a string.
pub fn recorded_layer(response: &Value) -> Option<i64> {
    if response.get("status").and_then(Value::as_str) != Some("success") || !response["result"].is_object() {
        return None;
    }
    let layer = match &response["result"][format!("{RECORDED_LAYER_SECTION}.{RECORDED_LAYER_KEY}")] {
        Value::String(s) if !s.trim().is_empty() => s.trim().parse::<f64>().ok()?,
        Value::Number(n) => n.as_f64()?,
        _ => return None,
    };
    (layer.is_finite() && layer.fract() == 0.0).then_some(layer as i64)
}

/// Whether the resume may be sent: Klipper is ready and no print is running or paused. Klipper refuses it with "SD
/// busy" while printing but not while paused, so a paused print has to be ruled out here.
pub fn can_resume(print_state: &str, klippy: Klippy) -> bool {
    klippy == Klippy::Ready && matches!(print_state, "standby" | "complete" | "cancelled" | "error")
}

/// The resume to offer, as QIDI's touchscreen decides it: the newest job was interrupted, the recorded layer is above
/// 1, and Klipper could take the resume now.
pub fn offer(newest: Option<&PastJob>, layer: Option<i64>, print_state: &str, klippy: Klippy) -> Option<Offer> {
    let job = newest.filter(|j| j.status == "interrupted")?;
    if !can_resume(print_state, klippy) {
        return None;
    }
    let layer = layer.filter(|l| *l > 1)?;
    Some(Offer { job_id: job.job_id.clone(), filename: job.filename.clone(), layer })
}

/// Whether Klipper would take the resume right now, checked again just before it's sent.
pub fn allowed_now(s: &State) -> bool {
    can_resume(s.printer.text("print_stats", "state"), s.printer.klippy)
}

/// The toolhead's filament switch, which Klipper reads before QIDI's resume.
pub const FILAMENT_SENSOR: &str = "filament_switch_sensor filament_switch_sensor";

/// The toolhead's filament switch sees no filament, so Klipper would refuse the resume ("Load filament before resuming
/// the print."). A printer without the switch resumes as before.
pub fn filament_missing(s: &State) -> bool {
    s.printer.get(FILAMENT_SENSOR, "filament_detected").as_bool() == Some(false)
}

/// The resume Home offers now: the newest job's, once its recorded layer was read, unless it was handled here.
pub fn shown(s: &State) -> Option<Offer> {
    let job = s.last_job.as_ref()?;
    let (read_for, layer) = s.power_loss.layer.as_ref()?;
    if *read_for != job.job_id || s.power_loss.handled.contains(&job.job_id) {
        return None;
    }
    offer(Some(job), *layer, s.printer.text("print_stats", "state"), s.printer.klippy)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::data::job::FileMeta;
    use serde_json::json;

    fn job(status: &str) -> PastJob {
        PastJob {
            job_id: "0000A3".into(),
            filename: "parts/bracket.gcode".into(),
            status: status.into(),
            end_time: None,
            print_duration: 600.0,
            meta: FileMeta::default(),
            exists: true,
        }
    }

    // QIDI's Moonraker answers its settings table with a status, not an RPC error, and the value as a string.
    fn layer(value: Value) -> Option<i64> {
        recorded_layer(&json!({"status": "success", "result": {"print_state.current_layer": value}}))
    }

    #[test]
    fn offers_the_resume_for_an_interrupted_newest_job_with_a_recorded_layer_above_1_between_prints() {
        for state in ["standby", "complete", "cancelled", "error"] {
            assert_eq!(
                offer(Some(&job("interrupted")), layer(json!("32")), state, Klippy::Ready),
                Some(Offer { job_id: "0000A3".into(), filename: "parts/bracket.gcode".into(), layer: 32 })
            );
        }
    }

    #[test]
    fn offers_nothing_while_a_print_runs_or_is_paused_or_while_klipper_is_not_ready() {
        let j = job("interrupted");
        assert_eq!(offer(Some(&j), layer(json!("32")), "printing", Klippy::Ready), None);
        assert_eq!(offer(Some(&j), layer(json!("32")), "paused", Klippy::Ready), None);
        assert_eq!(offer(Some(&j), layer(json!("32")), "standby", Klippy::Startup), None);
        assert_eq!(offer(Some(&j), layer(json!("32")), "", Klippy::Unknown), None);
    }

    #[test]
    fn offers_nothing_unless_the_touchscreen_would() {
        for status in ["completed", "cancelled", "error", "klippy_shutdown", "in_progress"] {
            assert_eq!(offer(Some(&job(status)), layer(json!("32")), "standby", Klippy::Ready), None);
        }
        assert_eq!(offer(None, layer(json!("32")), "standby", Klippy::Ready), None);
        assert_eq!(offer(Some(&job("interrupted")), layer(json!("1")), "standby", Klippy::Ready), None);
        assert_eq!(offer(Some(&job("interrupted")), layer(json!("0")), "standby", Klippy::Ready), None);
    }

    #[test]
    fn offers_nothing_without_a_recorded_layer() {
        let j = job("interrupted");
        // Upstream Moonraker has no settings table, so the read fails and there is no layer.
        assert_eq!(offer(Some(&j), None, "standby", Klippy::Ready), None);
        let missing = json!({"status": "error", "message": "Config item 'print_state.current_layer' not found"});
        assert_eq!(offer(Some(&j), recorded_layer(&missing), "standby", Klippy::Ready), None);
        let empty = json!({"status": "success", "result": {}});
        assert_eq!(offer(Some(&j), recorded_layer(&empty), "standby", Klippy::Ready), None);
        assert_eq!(offer(Some(&j), layer(json!("")), "standby", Klippy::Ready), None);
        assert_eq!(offer(Some(&j), layer(json!("abc")), "standby", Klippy::Ready), None);
    }

    #[test]
    fn reads_qidis_recorded_layer_as_a_string_or_a_number() {
        assert_eq!(layer(json!("32")), Some(32));
        assert_eq!(layer(json!(7)), Some(7));
        assert_eq!(layer(json!("2.5")), None);
        assert_eq!(recorded_layer(&Value::Null), None);
    }

    #[test]
    fn home_shows_the_newest_jobs_offer_until_it_is_handled() {
        let mut s = State::default();
        s.printer.klippy = Klippy::Ready;
        s.printer.merge(&json!({"print_stats": {"state": "standby"}}));
        s.last_job = Some(job("interrupted"));
        assert_eq!(shown(&s), None, "not before the layer is read");
        s.power_loss.layer = Some(("0000A2".into(), Some(32)));
        assert_eq!(shown(&s), None, "a layer read for another job");
        s.power_loss.layer = Some(("0000A3".into(), Some(32)));
        assert_eq!(shown(&s).map(|o| o.layer), Some(32));
        s.power_loss.handled.push("0000A3".into());
        assert_eq!(shown(&s), None);
    }

    #[test]
    fn filament_is_missing_only_when_the_toolhead_switch_says_so() {
        let mut s = State::default();
        assert!(!filament_missing(&s), "no switch: resume as before");
        s.printer.merge(&json!({FILAMENT_SENSOR: {"filament_detected": true}}));
        assert!(!filament_missing(&s));
        s.printer.merge(&json!({FILAMENT_SENSOR: {"filament_detected": false}}));
        assert!(filament_missing(&s));
    }
}
