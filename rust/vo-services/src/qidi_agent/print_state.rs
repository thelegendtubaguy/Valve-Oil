//! Writes print_state.* to QIDI's config table while a print runs, as QIDI's app does. QIDI's power-loss resume reads
//! it.
//!
//! The app keeps the record it last wrote and the current one. Where the print is comes from Klipper's
//! `vo_print_place` ([`PLACE`]): the file position, the G-code state, and the G-code position at the last extrusion the
//! nozzle has made. Klipper reads and plans a print seconds ahead of the nozzle, so the app's own sources,
//! virtual_sdcard and gcode_move, would have a resume leave those seconds out. The other fields fill the current record
//! only while the print is printing, except the bed target, which fills in any state. A record is written once the place
//! has moved on by more than 1024 bytes of the file or for [`RECORD_SECONDS`], and at once where a pause stopped. It
//! has every field that differs from the record last written, in [`FIELDS`] order. The app sent one config update each;
//! they go in one call here, so Moonraker's database saves the record whole or not at all. Moonraker sends only the
//! fields that changed, so when the print starts printing, or prints again after a pause, the current record is filled
//! from all of Klipper's status, which carries the fields a print may never change, such as the plate. Both records go
//! back to the defaults when the print ends, is cancelled, fails, or goes to standby, so a field equal to its default is
//! never written.
//!
//! QIDI's Moonraker clears the rows itself when a job completes, is cancelled, or goes to standby. It keeps those of a
//! job that failed or that the power cut off, also once another print starts, and the resume would print that one's file
//! from them. Klipper deletes them as it starts a print (installer/klipper/extras/print_guard.py), and they are deleted
//! here again before the new print's first record, so no record holds rows of two prints.
//!
//! A print resumed after a power cut goes on with its record. The status it starts with is the printer's from before the
//! restore, at Z 0 with the heaters cold. So the record stays until the nozzle prints again, which is when Klipper has a
//! place to report, and then every field is written. Klipper gives a resumed print no layer, so the recorded one stays.
//! Until then only the toolhead's height is written, once Klipper knows it, since the restore lifts the nozzle and a
//! second power cut would leave it up there.
//!
//! [`LINE_LEFT_KEY`] is what was left of the file's line before the recorded position, for a power cut inside a long
//! line. Valve Oil's resume goes on from exactly there when the record has it, and as QIDI's does, 4 KiB earlier, when
//! it doesn't.
//!
//! [`TOOLHEAD_KEY`] is where the toolhead is, which QIDI's app doesn't write either. QIDI's Moonraker sends every key of
//! the section to Klipper's resume, whose script otherwise takes the toolhead to be at the recorded G-code position.
//! That is wrong after a pause or during a filament change, which raise Z and move the head away while the place stays,
//! so the position is written with each record, at once when the height changes by [`RAISED`] while printing, and at once
//! each time it changes while a print is paused.
//!
//! [`SKEW_KEY`] is the skew correction the print runs with, so a resume goes on with it whatever is chosen by then.

use std::sync::Arc;
use std::time::{Duration, Instant};

use serde_json::{Map, Value};
use vo_common::pyjson;

use super::{log, Agent, Inner};

pub const OBJECTS: &[(&str, &[&str])] = &[
    ("print_stats", &["state", "info"]),
    ("virtual_sdcard", &["plate_index"]),
    (
        PLACE,
        &[
            "file_position",
            "line_left",
            "gcode_position",
            "base_position",
            "homing_position",
            "speed",
            "speed_factor",
            "extrude_factor",
            "absolute_coordinates",
            "absolute_extrude",
            "toolhead_position",
        ],
    ),
    ("extruder", &["target"]),
    ("heater_bed", &["target"]),
    ("heater_generic chamber", &["target"]),
    ("fan_generic cooling_fan", &["speed"]),
    ("fan_generic chamber_circulation_fan", &["speed"]),
    ("fan_generic auxiliary_cooling_fan", &["speed"]),
    ("exclude_object", &["excluded_objects", "objects"]),
    ("toolhead", &["homed_axes"]),
    ("vo_skew", &["print_factors"]),
];

/// Where in the print file the nozzle is (toolhead.py's PrintFilePlace). Its file position is 0 until the print's first
/// extrusion.
const PLACE: &str = "vo_print_place";

/// What was left of the line before the file position, as compact JSON: points as G-code's X, Y and Z and the filament
/// on the way there.
const LINE_LEFT_KEY: &str = "vo_line_left";
/// Where the toolhead is, as compact JSON, in the print_state section; Valve Oil's power-loss resume reads it.
const TOOLHEAD_KEY: &str = "vo_toolhead_position";
/// The print's XY, XZ and YZ skew factors as compact JSON, written from the first correction on; `[]` once it has none.
const SKEW_KEY: &str = "vo_skew_factors";

const NO_SKEW: &str = "[]";
const NOTHING_LEFT: &str = "[]";

const RESET_STATES: [&str; 4] = ["standby", "complete", "error", "cancelled"];
const ALL_OBJECTS_LIMIT: usize = 64;
const FILE_POSITION_STEP: i64 = 1024;
/// How long a record may stand while the nozzle prints on. A resume prints that much a second time.
const RECORD_SECONDS: Duration = Duration::from_millis(500);
/// How many mm the toolhead's height changes by before it is written without a record.
const RAISED: f64 = 1.0;

#[derive(Clone, Debug, PartialEq)]
enum Field {
    /// Written as "%f".
    Float(f64),
    Int(i64),
    /// Written as "1" or "0".
    Flag(bool),
    Text(String),
}

/// The app's record, in the order it writes changed fields, with the value each takes when a print ends.
const FIELDS: [&str; 19] = [
    "extrude_factor",
    "speed",
    "speed_factor",
    "current_layer",
    "absolute_coord",
    "absolute_extrude",
    "base_position",
    "gcode_position",
    "homing_position",
    "extruder_target",
    "heater_bed_target",
    "chamber_target",
    "cooling_fan_speed",
    "chamber_circulation_fan_speed",
    "auxiliary_cooling_fan_speed",
    "file_position",
    "plate_index",
    "exclude_objects",
    "all_objects",
];

fn defaults() -> Vec<Field> {
    use Field::*;
    vec![
        Float(0.0),
        Float(50.0),
        Float(0.0),
        Int(0),
        Flag(true),
        Flag(true),
        Text(String::new()),
        Text(String::new()),
        Text(String::new()),
        Int(0),
        Int(0),
        Int(0),
        Float(0.0),
        Float(0.0),
        Float(0.0),
        Int(0),
        Text(String::new()),
        Text(String::new()),
        Text(String::new()),
    ]
}

fn index(key: &str) -> usize {
    FIELDS
        .iter()
        .position(|field| *field == key)
        .expect("a print_state field")
}

/// A print-state field as the app writes it to QIDI's config table.
fn written_form(field: &Field) -> String {
    match field {
        Field::Float(value) => pyjson::percent_f(*value),
        Field::Int(value) => value.to_string(),
        Field::Flag(value) => if *value { "1" } else { "0" }.to_string(),
        Field::Text(value) => value.clone(),
    }
}

/// A value through a 32-bit float and back, as the app keeps it.
fn f32_of(value: f64) -> f64 {
    value as f32 as f64
}

fn round_half_away(value: f64) -> i64 {
    let value = f32_of(value);
    if value >= 0.0 {
        (value + 0.5) as i64
    } else {
        -((-value + 0.5) as i64)
    }
}

fn number(value: &Value) -> Option<f64> {
    match value {
        Value::Number(number) => number.as_f64(),
        Value::Bool(flag) => Some(f64::from(u8::from(*flag))),
        Value::String(text) => text.trim().parse().ok(),
        _ => None,
    }
}

/// Python's int() of a JSON value.
pub fn integer(value: &Value) -> Option<i64> {
    match value {
        Value::Number(number) => number.as_i64().or_else(|| number.as_f64().map(|value| value as i64)),
        Value::Bool(flag) => Some(i64::from(*flag)),
        Value::String(text) => text.trim().parse().ok(),
        _ => None,
    }
}

fn object<'a>(changes: &'a Map<String, Value>, name: &str) -> Option<&'a Map<String, Value>> {
    changes.get(name).and_then(Value::as_object)
}

fn at<'a>(status: &'a Map<String, Value>, name: &str, field: &str) -> Option<&'a Value> {
    object(status, name)?.get(field)
}

/// The height in a toolhead position's compact JSON.
fn height(position: &str) -> Option<f64> {
    position.trim_end_matches(']').split(',').nth(2)?.parse().ok()
}

/// Whether a print in this state has started and not ended.
fn in_progress(state: &Value) -> bool {
    matches!(state.as_str(), Some("printing" | "paused"))
}

pub struct Recorder {
    current: Vec<Field>,
    written: Vec<Field>,
    state: Option<Value>,
    file: String,
    toolhead: Option<String>,
    toolhead_written: Option<String>,
    skew: String,
    skew_written: String,
    line_left: String,
    line_left_written: Option<String>,
    /// When a record was last written.
    recorded: Option<Instant>,
    /// The last update ended a print or started another, so rows still waiting to be written are of no use to it. A
    /// print that failed keeps them, as it can be resumed.
    over: bool,
    /// The last update started a print that isn't resumed, so the record saved is another print's.
    replaces: bool,
    /// The print was resumed after a power cut and hasn't printed yet.
    resumed: bool,
}

impl Recorder {
    pub fn new() -> Recorder {
        Recorder {
            current: defaults(),
            written: defaults(),
            state: None,
            file: String::new(),
            toolhead: None,
            toolhead_written: None,
            skew: NO_SKEW.into(),
            skew_written: NO_SKEW.into(),
            line_left: NOTHING_LEFT.into(),
            line_left_written: None,
            recorded: None,
            over: false,
            replaces: false,
            resumed: false,
        }
    }

    fn set(&mut self, key: &str, value: Field) {
        self.current[index(key)] = value;
    }

    fn reset(&mut self) {
        self.current = defaults();
        self.written = defaults();
        self.toolhead = None;
        self.toolhead_written = None;
        self.skew = NO_SKEW.into();
        self.skew_written = NO_SKEW.into();
        self.line_left = NOTHING_LEFT.into();
        self.line_left_written = None;
        self.recorded = None;
        self.resumed = false;
    }

    /// The toolhead row, when its position changed since it was last written.
    fn toolhead_row(&mut self) -> Option<(&'static str, String)> {
        let position = self.toolhead.clone()?;
        if self.toolhead_written.as_ref() == Some(&position) {
            return None;
        }
        self.toolhead_written = Some(position.clone());
        Some((TOOLHEAD_KEY, position))
    }

    /// The toolhead row, when its height is off from the one written and Klipper knows it. A resumed print's until it
    /// prints again is off by any change, and one that prints by [`RAISED`].
    fn height_row(&mut self, status: &Map<String, Value>) -> Option<(&'static str, String)> {
        let known = at(status, "toolhead", "homed_axes")
            .and_then(Value::as_str)
            .is_some_and(|axes| axes.contains('z'));
        let now = height(self.toolhead.as_deref()?)?;
        let changed = match self.toolhead_written.as_deref().and_then(height) {
            Some(written) if self.resumed => now != written,
            Some(written) => (now - written).abs() >= RAISED,
            None => self.resumed,
        };
        if known && changed {
            self.toolhead_row()
        } else {
            None
        }
    }

    /// The rest of the line, when it changed since it was last written.
    fn line_left_row(&mut self) -> Option<(&'static str, String)> {
        if self.line_left_written.as_ref() == Some(&self.line_left) {
            return None;
        }
        self.line_left_written = Some(self.line_left.clone());
        Some((LINE_LEFT_KEY, self.line_left.clone()))
    }

    /// The skew row, when the correction changed since it was last written.
    fn skew_row(&mut self) -> Option<(&'static str, String)> {
        if self.skew_written == self.skew {
            return None;
        }
        self.skew_written = self.skew.clone();
        Some((SKEW_KEY, self.skew.clone()))
    }

    /// Take where the nozzle is, which `source` has once the print's first extrusion is made.
    fn fill_place(&mut self, source: &Map<String, Value>) {
        let Some(place) = object(source, PLACE) else {
            return;
        };
        if let Some(position) = place.get("file_position").and_then(integer) {
            self.set("file_position", Field::Int(position));
        }
        if let Some(value) = place.get("extrude_factor").and_then(number) {
            self.set("extrude_factor", Field::Float(value));
        }
        if let Some(value) = place.get("speed").and_then(integer) {
            self.set("speed", Field::Float(value as f64));
        }
        if let Some(value) = place.get("speed_factor").and_then(number) {
            self.set("speed_factor", Field::Float(value));
        }
        for (name, key) in [
            ("absolute_coordinates", "absolute_coord"),
            ("absolute_extrude", "absolute_extrude"),
        ] {
            if let Some(value) = place.get(name) {
                self.set(key, Field::Flag(pyjson::truthy(value)));
            }
        }
        for field in ["base_position", "gcode_position", "homing_position"] {
            if let Some(value) = place.get(field) {
                self.set(field, Field::Text(pyjson::dumps_compact_sorted_unicode(value)));
            }
        }
        if let Some(left) = place.get("line_left") {
            self.line_left = pyjson::dumps_compact_sorted_unicode(left);
        }
    }

    /// Fill the current record from `source`: the status update, or all of Klipper's status as a print starts.
    fn fill(&mut self, source: &Map<String, Value>, update: &Map<String, Value>) {
        let empty = Map::new();
        let layer = object(source, "print_stats")
            .and_then(|stats| stats.get("info"))
            .and_then(Value::as_object)
            .and_then(|info| info.get("current_layer"))
            .filter(|layer| !layer.is_null());
        if let Some(layer) = layer.and_then(integer) {
            self.set("current_layer", Field::Int(layer));
        }
        for (name, key) in [
            ("extruder", "extruder_target"),
            ("heater_generic chamber", "chamber_target"),
        ] {
            if let Some(target) = object(source, name)
                .and_then(|object| object.get("target"))
                .and_then(number)
            {
                self.set(key, Field::Int(round_half_away(target)));
            }
        }
        for (name, key) in [
            ("fan_generic cooling_fan", "cooling_fan_speed"),
            ("fan_generic chamber_circulation_fan", "chamber_circulation_fan_speed"),
            ("fan_generic auxiliary_cooling_fan", "auxiliary_cooling_fan_speed"),
        ] {
            if let Some(speed) = object(source, name)
                .and_then(|object| object.get("speed"))
                .and_then(number)
            {
                self.set(key, Field::Float(f32_of(speed)));
            }
        }
        if let Some(plate) = object(source, "virtual_sdcard")
            .and_then(|sdcard| sdcard.get("plate_index"))
            .filter(|plate| !plate.is_null())
        {
            self.set("plate_index", Field::Text(pyjson::text(plate)));
        }
        let objects = object(source, "exclude_object").unwrap_or(&empty);
        if let Some(excluded) = objects.get("excluded_objects") {
            self.set(
                "exclude_objects",
                Field::Text(pyjson::dumps_compact_sorted_unicode(excluded)),
            );
        }
        if let Some(all) = objects.get("objects") {
            let count = match all {
                Value::Array(items) => items.len(),
                Value::Object(items) => items.len(),
                Value::String(text) => text.chars().count(),
                _ => 0,
            };
            if count <= ALL_OBJECTS_LIMIT {
                self.set("all_objects", Field::Text(pyjson::dumps_compact_sorted_unicode(all)));
            } else if object(update, "exclude_object").is_some_and(|objects| objects.contains_key("objects")) {
                log(&format!("Too many objects ({count}), skipping all_objects"));
            }
        }
    }

    /// Take a status update; returns the rows to write, in order.
    fn update(
        &mut self,
        changes: &Map<String, Value>,
        status: &Map<String, Value>,
        now: Instant,
    ) -> Vec<(&'static str, String)> {
        let mut started = false;
        self.over = false;
        self.replaces = false;
        let before = self.state.clone();
        if let Some(state) = at(changes, "print_stats", "state").filter(|state| before.as_ref() != Some(*state)) {
            self.state = Some(state.clone());
            self.over = matches!(state.as_str(), Some("standby" | "complete" | "cancelled"));
            if state.as_str().is_some_and(|state| RESET_STATES.contains(&state)) {
                self.reset();
            }
            started = state.as_str() == Some("printing");
        }
        let printing = self.state.as_ref().and_then(Value::as_str) == Some("printing");
        let held = self.state.as_ref().and_then(Value::as_str) == Some("paused");
        // Another print started between two updates, or while Moonraker wasn't connected.
        let mut unseen = false;
        if printing || held {
            let file = at(status, "print_stats", "filename")
                .and_then(Value::as_str)
                .unwrap_or("");
            let position = at(changes, PLACE, "file_position").and_then(integer);
            let went_back = matches!(
                (position, &self.current[index("file_position")]),
                (Some(now), Field::Int(before)) if now < *before
            );
            let went_on = before.as_ref().is_some_and(in_progress);
            unseen = went_on && (file != self.file || went_back);
            if unseen {
                self.reset();
            }
            if unseen || !went_on {
                self.over = true;
                started = printing;
                // QIDI's resume names its file by its whole path, and a print's own name never starts with a /.
                self.resumed = file.starts_with('/');
                if !self.resumed {
                    // Without the state before, the agent started during the print, whose record this is.
                    self.replaces = before.is_some() && !file.is_empty();
                }
            }
            self.file = file.to_string();
        }
        let source = if started { status } else { changes };
        if printing || held {
            self.fill_place(source);
            if let Some(position) = object(source, PLACE)
                .and_then(|place| place.get("toolhead_position"))
                .filter(|position| position.is_array())
            {
                self.toolhead = Some(pyjson::dumps_compact_sorted_unicode(position));
            }
            if let Some(factors) = object(source, "vo_skew")
                .and_then(|skew| skew.get("print_factors"))
                .filter(|factors| factors.is_array())
            {
                self.skew = pyjson::dumps_compact_sorted_unicode(factors);
            }
        }
        let any_state = if unseen { status } else { changes };
        if let Some(target) = object(any_state, "heater_bed")
            .and_then(|bed| bed.get("target"))
            .and_then(number)
        {
            self.set("heater_bed_target", Field::Int(round_half_away(target)));
        }
        if printing {
            self.fill(source, changes);
        }
        let at = index("file_position");
        let (Field::Int(current), Field::Int(written)) = (&self.current[at], &self.written[at]) else {
            return Vec::new();
        };
        let moved = self.current[at] != self.written[at]
            || self.current[index("gcode_position")] != self.written[index("gcode_position")];
        let due = held
            || current - written > FILE_POSITION_STEP
            || self
                .recorded
                .is_none_or(|last| now.duration_since(last) >= RECORD_SECONDS);
        if !(printing || held) || *current == 0 || !moved || !due {
            let row = if held { self.toolhead_row() } else { None };
            return row
                .or_else(|| if printing { self.height_row(status) } else { None })
                .into_iter()
                .collect();
        }
        self.recorded = Some(now);
        // A resumed print's first record leaves nothing of the one it goes on with but the layer.
        let whole = std::mem::take(&mut self.resumed);
        let mut rows = Vec::new();
        for (index, key) in FIELDS.iter().enumerate() {
            let kept = *key == "current_layer" || self.current[index] == Field::Text(String::new());
            if self.current[index] != self.written[index] || (whole && !kept) {
                self.written[index] = self.current[index].clone();
                rows.push((*key, written_form(&self.current[index])));
            }
        }
        rows.extend(self.line_left_row());
        rows.extend(self.toolhead_row());
        if whole {
            self.skew_written.clear();
        }
        rows.extend(self.skew_row());
        rows
    }
}

pub fn update(agent: &Arc<Agent>, inner: &mut Inner, changes: &Map<String, Value>) {
    let rows = inner.print_state.update(changes, &inner.status, Instant::now());
    if inner.print_state.over {
        agent.writes.forget(inner.print_state.replaces);
    }
    agent.write_print_state(rows);
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn map(value: Value) -> Map<String, Value> {
        value.as_object().unwrap().clone()
    }

    #[test]
    fn values_are_written_in_the_apps_forms() {
        assert_eq!(pyjson::percent_f(1.0 / 60.0), "0.016667");
        assert_eq!(pyjson::percent_f(f32_of(0.6)), "0.600000");
        assert_eq!(round_half_away(219.6), 220);
        assert_eq!(round_half_away(-0.5), -1);
        assert_eq!(round_half_away(59.5), 60);
        assert_eq!(pyjson::text(&json!(2)), "2");
        assert_eq!(pyjson::text(&json!(2.0)), "2.0");
    }

    /// A recorder with a clock that the test moves, in milliseconds since it started.
    struct Bench {
        recorder: Recorder,
        status: Map<String, Value>,
        started: Instant,
    }

    impl Bench {
        fn new(start: Value) -> Bench {
            Bench {
                recorder: Recorder::new(),
                status: map(start),
                started: Instant::now(),
            }
        }

        fn start(&mut self) -> Vec<(&'static str, String)> {
            let start = self.status.clone();
            self.recorder.update(&start, &start, self.started)
        }

        fn update(&mut self, at: u64, changes: Value) -> Vec<(&'static str, String)> {
            let now = self.started + Duration::from_millis(at);
            self.recorder.update(&map(changes), &self.status, now)
        }
    }

    fn row(key: &'static str, value: &str) -> (&'static str, String) {
        (key, value.to_string())
    }

    #[test]
    fn a_print_writes_what_changed_every_1024_bytes_or_half_second() {
        let mut bench = Bench::new(
            json!({"print_stats": {"state": "printing", "info": {"current_layer": 3}}, PLACE: {"file_position": 0}}),
        );
        // Nothing before the first extrusion.
        assert_eq!(bench.start(), vec![]);
        let place = |position: i64| json!({PLACE: {"file_position": position}});
        assert_eq!(
            bench.update(
                0,
                json!({PLACE: {"file_position": 900, "extrude_factor": 1.0, "speed": 250.7, "line_left": [[1.0, 2.0, 0.2, 0.5]]}})
            ),
            vec![
                row("extrude_factor", "1.000000"),
                row("speed", "250.000000"),
                row("current_layer", "3"),
                row("file_position", "900"),
                row(LINE_LEFT_KEY, "[[1.0,2.0,0.2,0.5]]"),
            ]
        );
        assert_eq!(bench.update(100, place(1900)), vec![]);
        assert_eq!(bench.update(200, place(1925)), vec![row("file_position", "1925")]);
        assert_eq!(bench.update(600, place(1950)), vec![]);
        assert_eq!(bench.update(700, place(1960)), vec![row("file_position", "1960")]);
        // A long line, which the nozzle moves along.
        assert_eq!(
            bench.update(
                1200,
                json!({PLACE: {"gcode_position": [5.0, 2.0, 0.2, 9.0], "line_left": [[9.0, 2.0, 0.2, 0.3]]}})
            ),
            vec![
                row("gcode_position", "[5.0,2.0,0.2,9.0]"),
                row(LINE_LEFT_KEY, "[[9.0,2.0,0.2,0.3]]"),
            ]
        );
        // Standing still writes nothing.
        assert_eq!(bench.update(5000, json!({"extruder": {"target": 215.0}})), vec![]);
        // The end of the print forgets both records.
        bench.update(6000, json!({"print_stats": {"state": "complete"}}));
        assert_eq!(bench.recorder.current, defaults());
    }

    #[test]
    fn the_toolhead_is_recorded_with_the_record_and_at_once_while_paused_or_raised() {
        let mut bench = Bench::new(
            json!({"print_stats": {"state": "printing", "info": {"current_layer": 3}}, "toolhead": {"homed_axes": "xyz"},
                   PLACE: {"file_position": 900, "toolhead_position": [10.0, 20.0, 5.12]}}),
        );
        let toolhead = |position: [f64; 3]| json!({PLACE: {"toolhead_position": position}});
        assert_eq!(bench.start().last(), Some(&row(TOOLHEAD_KEY, "[10.0,20.0,5.12]")));
        // Printing: only with the record, after its other rows, unless it was raised, as for a filament change.
        assert_eq!(bench.update(1000, toolhead([11.0, 20.0, 5.12])), vec![]);
        assert_eq!(
            bench.update(1100, json!({PLACE: {"file_position": 2000}})).last(),
            Some(&row(TOOLHEAD_KEY, "[11.0,20.0,5.12]"))
        );
        assert_eq!(
            bench.update(1150, toolhead([11.0, 20.0, 8.12])),
            vec![row(TOOLHEAD_KEY, "[11.0,20.0,8.12]")]
        );
        assert_eq!(bench.update(1200, toolhead([200.0, 20.0, 8.12])), vec![]);
        // Paused: the place it stopped at, and the pause's raise and park, are written at once, and only when the head
        // moved.
        assert_eq!(
            bench.update(1300, json!({"print_stats": {"state": "paused"}})),
            vec![row(TOOLHEAD_KEY, "[200.0,20.0,8.12]")]
        );
        assert_eq!(
            bench.update(1310, json!({PLACE: {"file_position": 2010}})),
            vec![row("file_position", "2010")]
        );
        assert_eq!(
            bench.update(1320, toolhead([135.0, 403.0, 10.12])),
            vec![row(TOOLHEAD_KEY, "[135.0,403.0,10.12]")]
        );
        assert_eq!(bench.update(1400, json!({"heater_bed": {"target": 0.0}})), vec![]);
        // The end of the print forgets it.
        bench.update(1500, json!({"print_stats": {"state": "complete"}}));
        assert_eq!(bench.recorder.current, defaults());
    }

    #[test]
    fn the_prints_skew_correction_is_recorded_from_the_end_of_its_prime_line() {
        let mut bench = Bench::new(
            json!({"print_stats": {"state": "printing"}, "vo_skew": {"print_factors": []}, PLACE: {"file_position": 0}}),
        );
        let position = |at: i64| json!({PLACE: {"file_position": at}});
        bench.start();
        // The start G-code, and a print without correction, write nothing of it.
        assert_eq!(
            bench.update(0, position(2000)),
            vec![row("file_position", "2000"), row(LINE_LEFT_KEY, "[]")]
        );
        bench.update(0, json!({"vo_skew": {"print_factors": [-0.0012, 0.0003, 0.0]}}));
        assert_eq!(
            bench.update(0, position(4000)).last(),
            Some(&row(SKEW_KEY, "[-0.0012,0.0003,0.0]"))
        );
        assert_eq!(bench.update(0, position(6000)), vec![row("file_position", "6000")]);
        // The operator's own SET_SKEW CLEAR=1.
        bench.update(0, json!({"vo_skew": {"print_factors": []}}));
        assert_eq!(bench.update(0, position(8000)).last(), Some(&row(SKEW_KEY, "[]")));
        // A print after this one starts without it.
        bench.update(0, json!({"vo_skew": {"print_factors": [0.001, 0.0, 0.0]}}));
        bench.update(0, json!({"print_stats": {"state": "cancelled"}}));
        assert_eq!(bench.recorder.skew, NO_SKEW);
    }
}
