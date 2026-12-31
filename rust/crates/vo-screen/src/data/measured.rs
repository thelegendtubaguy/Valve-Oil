//! What this printer measured of each filament with the nozzle's load cell (Valve Oil's Klipper module
//! `vo_pressure_curve`): the pressure curve that prints use in place of one pressure advance value, and the max flow.
//! VO UI's `components/tune/` `filament-measure.ts` and `curve-math.ts` read and work out the same.

use super::printer::Printer;
use super::state::State;
use serde_json::Value;

pub const OBJECT: &str = "vo_pressure_curve";

/// 1.75 mm filament's cross-section in mm², which turns a flow in mm³/s into filament in mm/s.
const FILAMENT_AREA: f64 = std::f64::consts::PI * 0.875 * 0.875;

/// How far Klipper pushes the filament ahead at each flow. It's a power of the flow, so between two of its points it's
/// a straight line on two log scales.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Curve {
    /// Flow in mm³/s and filament pushed ahead in mm.
    pub line: Vec<(f64, f64)>,
    /// What was measured, in the same units. Empty in a result saved without it.
    pub points: Vec<(f64, f64)>,
    /// The highest flow measured. The curve carries on past it.
    pub highest: f64,
}

impl Curve {
    fn read(v: &Value) -> Option<Curve> {
        let list =
            |key: &str| -> Vec<f64> { v[key].as_array().into_iter().flatten().filter_map(Value::as_f64).collect() };
        let (flow, extra) = (list("flow"), list("extra"));
        if flow.len() < 2 || flow.len() != extra.len() || flow.iter().chain(&extra).any(|n| *n <= 0.0) {
            return None;
        }
        let points = v["points"].as_array().into_iter().flatten();
        let points = points.filter_map(|p| Some((p[0].as_f64()?, p[1].as_f64()?))).collect();
        let last = flow[flow.len() - 1];
        let highest = v["highest"].as_f64().unwrap_or(last).min(last);
        Some(Curve { line: flow.into_iter().zip(extra).collect(), points, highest })
    }

    /// The filament pushed ahead at a flow, in mm.
    pub fn extra(&self, flow: f64) -> f64 {
        if flow <= 0.0 || self.line.len() < 2 {
            return 0.0;
        }
        let i = self.line.iter().position(|(f, _)| *f >= flow).unwrap_or(self.line.len() - 1).max(1);
        let ((f0, e0), (f1, e1)) = (self.line[i - 1], self.line[i]);
        e0 * (flow / f0).powf((e1 / e0).ln() / (f1 / f0).ln())
    }

    /// The one pressure advance value that pushes as far ahead at this flow.
    pub fn advance(&self, flow: f64) -> f64 {
        if flow > 0.0 {
            self.extra(flow) / (flow / FILAMENT_AREA)
        } else {
            0.0
        }
    }

    /// Where a chart's flow axis ends: a little past the highest flow measured, and never past the curve.
    pub fn top(&self) -> f64 {
        self.line.last().map_or(1.0, |(last, _)| last.min((self.highest * 1.25).ceil()))
    }
}

/// How far one pressure advance value pushes ahead at a flow, in mm.
pub fn single(advance: f64, flow: f64) -> f64 {
    advance * flow / FILAMENT_AREA
}

/// The force on the nozzle at one flow, as a share of the force the printer stops at.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Force {
    pub flow: f64,
    pub force: f64,
}

pub fn forces(v: &Value) -> Vec<Force> {
    let steps = v.as_array().into_iter().flatten();
    steps.filter_map(|s| Some(Force { flow: s[0].as_f64()?, force: s[2].as_f64()? })).collect()
}

#[derive(Clone, Debug, PartialEq)]
pub struct Advance {
    pub temp: Option<i64>,
    pub curve: Curve,
}

/// The max flow in mm³/s, or with `least`, the most the printer tried.
#[derive(Clone, Debug, PartialEq)]
pub struct MaxFlow {
    pub temp: Option<i64>,
    pub flow: f64,
    pub least: bool,
    /// The flow the measurement itself found, where the operator edited `flow` in VO UI since.
    pub held: f64,
    /// The force at each flow it tried. Empty in a result saved without them.
    pub forces: Vec<Force>,
}

impl MaxFlow {
    /// "22", or "≥ 18" when the printer didn't get to its limit.
    pub fn number(&self) -> String {
        format!("{}{}", if self.least { "≥ " } else { "" }, super::gcode::number(self.flow))
    }
}

/// The saved result in `list` (`curves` or `flows`) of the filament with this ID in the library, with the fitted hotend.
fn saved<'a>(p: &'a Printer, list: &str, id: &str) -> Option<&'a Value> {
    let fitted = p.get(OBJECT, "hotend").as_str();
    let found = |one: &&Value| one["id"].as_str() == Some(id) && one["hotend"].as_str() == fitted;
    p.get(OBJECT, list).as_array()?.iter().find(found)
}

pub fn advance(p: &Printer, id: &str) -> Option<Advance> {
    let v = saved(p, "curves", id)?;
    Some(Advance { temp: v["temp"].as_i64(), curve: Curve::read(v)? })
}

pub fn max_flow(p: &Printer, id: &str) -> Option<MaxFlow> {
    let v = saved(p, "flows", id)?;
    let flow = v["flow"].as_f64()?;
    let held = v["measured"]["flow"].as_f64().unwrap_or(flow);
    Some(MaxFlow { temp: v["temp"].as_i64(), flow, least: v["least"] == true, held, forces: forces(&v["steps"]) })
}

/// What names a filament's results to the module, once it has any.
pub fn key(p: &Printer, id: &str) -> Option<String> {
    Some(saved(p, "curves", id).or_else(|| saved(p, "flows", id))?["key"].as_str()?.to_string())
}

/// Whether the printer can measure, or has measured a filament, so that one without a curve is worth naming.
pub fn known(p: &Printer) -> bool {
    let any = |list: &str| p.get(OBJECT, list).as_array().is_some_and(|l| !l.is_empty());
    p.get(OBJECT, "supported").as_bool() == Some(true) || any("curves") || any("flows")
}

/// What the loaded filament's max flow does to the print.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Hold {
    Held,
    Slowing,
    /// Off until this print ends.
    Off,
}

/// The loaded filament's max flow in mm³/s where prints are held to it, and what it does to this one.
pub fn limit(p: &Printer) -> Option<(f64, Hold)> {
    let limit = p.num(OBJECT, "limit").filter(|limit| *limit > 0.0)?;
    let on = |field: &str| p.get(OBJECT, field).as_bool() == Some(true);
    Some((
        limit,
        if on("unlimited") {
            Hold::Off
        } else if on("slowing") {
            Hold::Slowing
        } else {
            Hold::Held
        },
    ))
}

/// Whose pressure curve Klipper uses, "" for an unnamed one, or None while it uses the print file's pressure advance.
pub fn in_use(p: &Printer) -> Option<&str> {
    let on = p.get("extruder", "pressure_curve").as_bool() == Some(true);
    on.then(|| p.text("extruder", "pressure_curve_name"))
}

/// The curve in use, when this printer measured it with the fitted hotend.
pub fn curve_in_use(p: &Printer) -> Option<Curve> {
    let name = in_use(p).filter(|name| !name.is_empty())?;
    let curves = p.get(OBJECT, "curves").as_array()?;
    let hotend = p.get(OBJECT, "hotend").as_str();
    Curve::read(curves.iter().find(|one| one["name"].as_str() == Some(name) && one["hotend"].as_str() == hotend)?)
}

/// The flow being printed in mm³/s, to a tenth, or None while nothing prints. A travel move or retraction keeps the flow
/// before it.
pub fn flow_now(s: &State) -> Option<f64> {
    let flow = (s.printer.extruding * FILAMENT_AREA * 10.0).round() / 10.0;
    Some(flow).filter(|flow| *flow > 0.0 && s.printer.printing())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn printer(status: Value) -> Printer {
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": ["webhooks", "extruder", OBJECT]}));
        p.merge(&status);
        p
    }

    #[test]
    fn a_curve_is_a_power_of_the_flow_between_its_points() {
        let v = json!({"flow": [1.0, 4.0, 16.0, 40.0], "extra": [0.1, 0.2, 0.4, 0.6], "highest": 16.0, "points": [[1.0, 0.11], [null, 2]]});
        let curve = Curve::read(&v).unwrap();
        assert!((curve.extra(2.0) - 0.1 * 2f64.sqrt()).abs() < 1e-9);
        assert_eq!(curve.extra(0.0), 0.0);
        assert!((single(curve.advance(8.0), 8.0) - curve.extra(8.0)).abs() < 1e-9);
        assert_eq!(curve.top(), 20.0);
        assert_eq!(curve.points, [(1.0, 0.11)]);
        for bad in
            [json!({}), json!({"flow": [1.0, 2.0], "extra": [0.1]}), json!({"flow": [0, 2.0], "extra": [0.1, 0.2]})]
        {
            assert_eq!(Curve::read(&bad), None, "{bad}");
        }
    }

    #[test]
    fn a_filaments_results_are_found_by_its_id() {
        let p = printer(json!({OBJECT: {"supported": true,
            "curves": [{"id": "QFA00", "key": "QFX02", "name": "PLA", "temp": 220, "flow": [1.0, 2.0], "extra": [0.1, 0.2]}],
            "flows": [{"id": "QFB01", "key": "QFB01", "name": "PETG", "temp": 245, "flow": 18, "least": true, "steps": [[4, 0.2, 0.25]]}]}}));
        assert!(advance(&p, "QFA00").is_some() && max_flow(&p, "QFA00").is_none());
        assert_eq!(key(&p, "QFA00").as_deref(), Some("QFX02"));
        let flow = max_flow(&p, "QFB01").unwrap();
        assert_eq!((flow.number().as_str(), flow.forces.len()), ("≥ 18", 1));
        assert_eq!(flow.held, 18.0);
        assert_eq!((advance(&p, "QFB01"), key(&p, "QFZ99")), (None, None));
        let edited = json!({"id": "QFB01", "flow": 15, "least": false, "measured": {"flow": 18, "least": true}});
        let flow = max_flow(&printer(json!({OBJECT: {"flows": [edited]}})), "QFB01").unwrap();
        assert_eq!((flow.number().as_str(), flow.held), ("15", 18.0));
    }

    #[test]
    fn prints_are_held_to_a_max_flow_only_where_the_printer_says_so() {
        let read = |status: Value| limit(&printer(json!({OBJECT: status})));
        assert_eq!(read(json!({"limit": 22.0, "slowing": true})), Some((22.0, Hold::Slowing)));
        assert_eq!(read(json!({"limit": 22.0, "slowing": false})), Some((22.0, Hold::Held)));
        assert_eq!(read(json!({"limit": 22.0, "slowing": false, "unlimited": true})), Some((22.0, Hold::Off)));
        assert_eq!((read(json!({"limit": null, "slowing": false})), read(json!({}))), (None, None));
    }

    #[test]
    fn a_travel_move_keeps_the_flow_being_printed() {
        let mut s = State { printer: printer(json!({"print_stats": {"state": "printing"}})), ..State::default() };
        assert_eq!(flow_now(&s), None, "nothing extruded yet");
        for speed in [5.0, 0.0, -30.0] {
            s.printer.merge(&json!({"motion_report": {"live_extruder_velocity": speed}}));
            assert_eq!(flow_now(&s), Some(12.0), "{speed}");
        }
        s.printer.merge(&json!({"print_stats": {"state": "paused"}}));
        assert_eq!(flow_now(&s), None);
    }

    #[test]
    fn a_curve_in_use_is_drawn_only_when_this_printer_measured_it() {
        let on = |name: &str| {
            printer(json!({"extruder": {"pressure_curve": true, "pressure_curve_name": name},
                OBJECT: {"curves": [{"name": "PLA", "flow": [1.0, 2.0], "extra": [0.1, 0.2]}]}}))
        };
        assert!(curve_in_use(&on("PLA")).is_some());
        let mut two = on("PLA");
        two.merge(&json!({OBJECT: {"hotend": "own1", "curves": [
            {"name": "PLA", "hotend": "bimetal-0.4", "flow": [1.0, 2.0], "extra": [0.1, 0.2]},
            {"name": "PLA", "hotend": "own1", "flow": [1.0, 2.0], "extra": [0.3, 0.4]}]}}));
        assert_eq!(curve_in_use(&two).map(|curve| curve.extra(1.0)), Some(0.3), "the fitted hotend's");
        two.merge(&json!({OBJECT: {"hotend": "bimetal-0.6"}}));
        assert_eq!(curve_in_use(&two), None);
        assert_eq!((in_use(&on("")), curve_in_use(&on(""))), (Some(""), None));
        assert_eq!(in_use(&printer(json!({"extruder": {"pressure_curve": false}}))), None);
        assert!(!known(&printer(json!({OBJECT: {"supported": false, "curves": [], "flows": []}}))));
    }
}
