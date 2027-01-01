//! Drying filament on the bed (`openspec/changes/add-bed-filament-drying`): Valve Oil's Klipper module `vo_bed_dry`,
//! whose `VO_BED_DRY` homes, lowers the bed, parks the toolhead, and heats, and whose status says what a running dry
//! holds and when it ends. Home offers Dry between prints, and while a dry runs shows its time left and Stop in place
//! of Dry, Preheat, Move, and print starts, whichever client started it.

use super::filaments::Filament;
use super::printer::{Klippy, Printer};
use super::state::State;

/// The Klipper object.
pub const OBJECT: &str = "vo_bed_dry";
/// The temperatures and hours `VO_BED_DRY` takes.
pub const TEMPS: (f64, f64) = (40.0, 100.0);
pub const HOURS: (f64, f64) = (1.0, 24.0);
/// The default pick where the filament at the toolhead isn't known: QIDI PLA Basic.
pub const DEFAULT_FILAMENT: &str = "QFA00";
/// The values Dry starts from until a filament with drying values is picked, QIDI PLA Basic's.
pub const DEFAULT_TEMP: f64 = 50.0;
pub const DEFAULT_HOURS: f64 = 12.0;

/// A dry running: its temperature, when Klipper says it, and when it ends, in epoch seconds.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Running {
    pub temperature: Option<f64>,
    pub end_time: f64,
}

/// The dry running, if one is: `vo_bed_dry` reports an end time.
pub fn running(p: &Printer) -> Option<Running> {
    let end_time = p.get(OBJECT, "end_time").as_f64()?;
    let temperature = p.get(OBJECT, "temperature").as_f64().or_else(|| p.num("heater_bed", "target"));
    Some(Running { temperature, end_time })
}

/// Whether a dry runs.
pub fn drying(p: &Printer) -> bool {
    running(p).is_some()
}

/// The time left in seconds, rounded up to the minute, as the Box's timed heat shows it
/// ([`super::box_model::heat_left`]).
pub fn left(r: &Running, now: f64) -> f64 {
    (((r.end_time - now) / 60.0).ceil() * 60.0).max(0.0)
}

/// Whether Home offers Dry: the printer has `vo_bed_dry`, Klipper is ready, no print is printing or paused, and no dry
/// runs.
pub fn offered(p: &Printer) -> bool {
    p.has(OBJECT) && p.klippy == Klippy::Ready && !p.job_active() && !drying(p)
}

/// The filament Dry picks first, from those the picker offers: the filament at the toolhead where it's known (the
/// loaded Box slot's or the external spool's saved filament), else QIDI PLA Basic, else the library's first.
pub fn default_pick(s: &State) -> Option<&Filament> {
    let db = s.filament_db.as_deref()?;
    let offer = &db[..s.filament_offered.min(db.len())];
    let b = super::qbox::derive(&s.printer);
    let loaded = b.loaded.and_then(|i| b.slot(i)).and_then(|sl| sl.filament_id.as_deref());
    loaded
        .and_then(|id| offer.iter().find(|f| f.id == id))
        .or_else(|| offer.iter().find(|f| f.id == DEFAULT_FILAMENT))
        .or_else(|| offer.first())
}

/// A filament's drying values, each kept in range, or None for one it doesn't have.
pub fn values(f: &Filament) -> (Option<f64>, Option<f64>) {
    (f.bed_dry.map(|t| t.clamp(TEMPS.0, TEMPS.1)), f.bed_dry_hours.map(|h| h.clamp(HOURS.0, HOURS.1)))
}

/// Hours as text, without a fraction when whole: 12, 8.5.
pub fn hours_text(h: f64) -> String {
    super::format::trim(h, 2)
}

/// What − and + set a value to: the step below or above, on the step's multiples, within `range`.
pub fn steps(v: f64, step: f64, range: (f64, f64)) -> (Option<f64>, Option<f64>) {
    let down = ((v - step) / step).ceil() * step;
    let up = ((v + step) / step).floor() * step;
    let down = (v > range.0).then(|| down.max(range.0));
    let up = (v < range.1).then(|| up.min(range.1));
    (down, up)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::{json, Value};

    fn printer(status: Value) -> Printer {
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": ["webhooks", "print_stats", "heater_bed", OBJECT]}));
        p.merge(&json!({"webhooks": {"state": "ready"}, "print_stats": {"state": "standby"}}));
        p.merge(&status);
        p
    }

    #[test]
    fn dry_is_offered_between_prints_only() {
        let idle = printer(json!({OBJECT: {"temperature": null, "end_time": null}}));
        assert!(offered(&idle));
        for state in ["printing", "paused"] {
            let busy = printer(json!({"print_stats": {"state": state}}));
            assert!(!offered(&busy), "{state}");
        }
        let running = printer(json!({OBJECT: {"temperature": 70.0, "end_time": 1800000000.0}}));
        assert!(!offered(&running) && drying(&running));
        let mut without = Printer::default();
        without.set_objects(&json!({"objects": ["webhooks", "print_stats", "heater_bed"]}));
        without.merge(&json!({"webhooks": {"state": "ready"}, "print_stats": {"state": "standby"}}));
        assert!(!offered(&without), "a printer without vo_bed_dry");
        let mut shutdown = printer(json!({}));
        shutdown.klippy = Klippy::Shutdown;
        assert!(!offered(&shutdown));
    }

    #[test]
    fn time_left_rounds_up_to_the_minute() {
        let p = printer(json!({OBJECT: {"temperature": 80.0, "end_time": 1800003600.0}}));
        let r = running(&p).unwrap();
        assert_eq!(r.temperature, Some(80.0));
        assert_eq!(left(&r, 1800000000.0), 3600.0);
        assert_eq!(left(&r, 1800000001.0), 3600.0);
        assert_eq!(left(&r, 1800000060.0), 3540.0);
        assert_eq!(left(&r, 1800009999.0), 0.0, "past its end");
        // Without a temperature in the status, the bed's target.
        let p = printer(json!({OBJECT: {"end_time": 1800003600.0}, "heater_bed": {"target": 75.0}}));
        assert_eq!(running(&p).unwrap().temperature, Some(75.0));
    }

    #[test]
    fn steps_snap_to_the_step_and_stay_in_range() {
        assert_eq!(steps(70.0, 5.0, TEMPS), (Some(65.0), Some(75.0)));
        assert_eq!(steps(72.0, 5.0, TEMPS), (Some(70.0), Some(75.0)));
        assert_eq!(steps(40.0, 5.0, TEMPS), (None, Some(45.0)));
        assert_eq!(steps(100.0, 5.0, TEMPS), (Some(95.0), None));
        assert_eq!(steps(8.5, 1.0, HOURS), (Some(8.0), Some(9.0)));
        assert_eq!(steps(1.5, 1.0, HOURS), (Some(1.0), Some(2.0)));
        assert_eq!(steps(24.0, 1.0, HOURS), (Some(23.0), None));
        assert_eq!(hours_text(12.0), "12");
        assert_eq!(hours_text(8.5), "8.5");
        assert_eq!(hours_text(8.25), "8.25");
    }
}
