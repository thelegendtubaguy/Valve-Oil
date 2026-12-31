//! What phase correction and chopper tuning share: their two commands, the session folder's files, the reports, and the
//! part of `setup.json` that is the same in both.

use std::fs;
use std::path::Path;

use serde_json::{json, Value};
use vo_common::{files, paths};

use crate::phase_correction::num::significant;

const MAX_SETUP: u64 = 4 << 20;
const MAX_STATE: u64 = 64 << 20;
/// Reports of each kind kept in the results folder.
const KEEP_REPORTS: usize = 10;
const SIGNIFICANT: usize = 7;

pub enum Outcome {
    Action(Value),
    /// something went wrong outside the measurement (exit 1)
    Fatal(String),
}

/// `start <session-dir>` and `next <session-dir> <capture>`, which print the action Klipper takes next.
pub fn main(
    args: &[String],
    program: &str,
    start: impl Fn(&Path) -> Outcome,
    next: impl Fn(&Path, &Path) -> Outcome,
) -> u8 {
    let (dir, capture) = match args {
        [command, dir] if command == "start" => (dir, None),
        [command, dir, capture] if command == "next" => (dir, Some(capture)),
        _ => {
            eprintln!("usage: vo-services {program} start <session-dir> | next <session-dir> <capture>");
            return 2;
        }
    };
    crate::shaketune::lower_priority();
    let dir = paths::host(dir);
    if !dir.is_dir() {
        eprintln!("The session folder {} doesn't exist.", dir.display());
        return 1;
    }
    let outcome = match capture {
        None => start(&dir),
        Some(capture) => next(&dir, &paths::host(capture)),
    };
    match outcome {
        Outcome::Action(action) => {
            println!("{}", serde_json::to_string(&action).unwrap_or_default());
            0
        }
        Outcome::Fatal(message) => {
            eprintln!("{}", message.replace('\n', " "));
            1
        }
    }
}

/// Replace `path` with `value` as JSON.
pub fn write(path: &Path, value: &Value) -> Result<(), String> {
    write_text(path, serde_json::to_string(value).map_err(|e| e.to_string())?)
}

/// Replace `path` with `text` and a newline.
pub fn write_text(path: &Path, mut text: String) -> Result<(), String> {
    text.push('\n');
    files::swap(path, text.as_bytes(), 0o644).map_err(|e| format!("Can't write {}: {e}", path.display()))
}

fn read(path: &Path, limit: u64, what: &str) -> Result<Value, String> {
    let meta = fs::metadata(path).map_err(|e| format!("Can't read {what} {}: {e}", path.display()))?;
    if meta.len() > limit {
        return Err(format!("{what} {} is too large.", path.display()));
    }
    let bytes = fs::read(path).map_err(|e| format!("Can't read {what} {}: {e}", path.display()))?;
    serde_json::from_slice(&bytes).map_err(|_| format!("{what} {} isn't JSON.", path.display()))
}

pub fn read_setup(dir: &Path) -> Result<Value, String> {
    read(&dir.join("setup.json"), MAX_SETUP, "The setup")
}

/// The state of a session that hasn't ended, as `parse` reads it.
pub fn read_state<T>(dir: &Path, parse: impl Fn(Value) -> Option<T>) -> Result<T, Outcome> {
    let state = read(&dir.join("state.json"), MAX_STATE, "The session's state").map_err(Outcome::Fatal)?;
    let ended = state.get("ended").is_some_and(Value::is_string);
    match parse(state) {
        None => Err(Outcome::Fatal("The session's state isn't readable.".into())),
        Some(_) if ended => Err(failed("The session has ended.", &[])),
        Some(state) => Ok(state),
    }
}

/// The action that ends the session with a failure.
pub fn failed(message: &str, messages: &[String]) -> Outcome {
    Outcome::Action(json!({"action": "fail", "message": message, "messages": messages}))
}

/// A failure before the session's state exists. `ended` is an ended state, so `next` refuses too.
pub fn fail_without_session(dir: &Path, ended: &Value, message: &str) -> Outcome {
    match write(&dir.join("state.json"), ended) {
        Ok(()) => failed(message, &[]),
        Err(e) => Outcome::Fatal(e),
    }
}

/// A float in `state.json`, which keeps every bit.
pub fn bits(x: f64) -> Value {
    json!(x.to_bits())
}

pub fn from_bits(v: &Value) -> Option<f64> {
    v.as_u64().map(f64::from_bits)
}

/// Rounds floats to 7 significant digits.
pub fn round(value: &mut Value) {
    match value {
        Value::Number(n) if n.is_f64() => *value = json!(significant(n.as_f64().unwrap_or(f64::NAN), SIGNIFICANT)),
        Value::Array(a) => a.iter_mut().for_each(round),
        Value::Object(o) => o.values_mut().for_each(round),
        _ => {}
    }
}

/// What both setups hold.
#[derive(Debug, Clone)]
pub struct Common {
    pub session: String,
    pub results_dir: String,
    pub max_velocity: f64,
    pub max_accel: f64,
    pub accel_chip: String,
    pub accel_rate: f64,
    pub center: [f64; 2],
    pub lo: [f64; 2],
    pub hi: [f64; 2],
    pub meta: Value,
}

impl Common {
    /// Reads version 1 of the setup `format`, which `what` names.
    pub fn parse(v: &Value, format: &str, what: &str) -> Result<Common, String> {
        if v.get("format").and_then(Value::as_str) != Some(format) {
            return Err(format!("The file isn't a {what} setup."));
        }
        if v.get("version").and_then(Value::as_u64) != Some(1) {
            return Err("The setup's version isn't one this program reads.".into());
        }
        let text = |key: &str| -> Result<String, String> {
            v.get(key)
                .and_then(Value::as_str)
                .filter(|s| !s.is_empty())
                .map(str::to_string)
                .ok_or_else(|| format!("The setup has no {key}."))
        };
        let session = text("session")?;
        if !session
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_')
        {
            return Err("The setup's session isn't a plain stamp.".into());
        }
        let results_dir = text("results_dir")?;
        if !results_dir.starts_with('/') {
            return Err("The setup's results_dir isn't an absolute path.".into());
        }
        let axis_min = pair(v, "axis_minimum")?;
        let axis_max = pair(v, "axis_maximum")?;
        let margin = number(v, "margin")?.max(0.0);
        let mut lo = [axis_min[0] + margin, axis_min[1] + margin];
        let mut hi = [axis_max[0] - margin, axis_max[1] - margin];
        if let Some(area) = v.get("area").filter(|area| !area.is_null()) {
            let (amin, amax) = (pair(area, "min")?, pair(area, "max")?);
            for i in 0..2 {
                lo[i] = lo[i].max(amin[i]);
                hi[i] = hi[i].min(amax[i]);
            }
        }
        let center = pair(v, "center")?;
        for (i, axis) in ["X", "Y"].iter().enumerate() {
            if !(lo[i] <= center[i] && center[i] <= hi[i]) {
                return Err(format!(
                    "The calibration centre {axis}={:.1} is outside {:.1}..{:.1} (the calibration area).",
                    center[i], lo[i], hi[i]
                ));
            }
        }
        Ok(Common {
            session,
            results_dir,
            max_velocity: positive(v, "max_velocity")?,
            max_accel: positive(v, "max_accel")?,
            accel_chip: v
                .get("accel_chip")
                .and_then(Value::as_str)
                .unwrap_or("accelerometer")
                .to_string(),
            accel_rate: positive(v, "accel_rate")?,
            center,
            lo,
            hi,
            meta: v.get("meta").cloned().unwrap_or(Value::Null),
        })
    }

    pub fn create_results(&self) -> Result<(), String> {
        fs::create_dir_all(paths::host(&self.results_dir))
            .map_err(|e| format!("Can't create {}: {e}", self.results_dir))
    }

    /// A file of the results folder, as a printer path.
    pub fn result(&self, name: &str) -> String {
        format!("{}/{name}", self.results_dir.trim_end_matches('/'))
    }

    pub fn write_progress(&self, progress: &Value) -> Result<(), String> {
        write(&paths::host(&self.result("progress.json")), progress)
    }

    /// Writes the session's report of this kind, and removes all but the newest `KEEP_REPORTS` of it. Returns its path.
    pub fn write_report(&self, kind: &str, mut report: Value) -> Result<String, String> {
        let path = self.result(&format!("{kind}-{}.json", self.session));
        round(&mut report);
        write(&paths::host(&path), &report).map_err(|e| format!("Can't write the report: {e}"))?;
        let dir = paths::host(&self.results_dir);
        let mut names: Vec<String> = fs::read_dir(&dir)
            .into_iter()
            .flatten()
            .filter_map(|e| e.ok()?.file_name().into_string().ok())
            .filter(|n| n.starts_with(&format!("{kind}-")) && n.ends_with(".json"))
            .collect();
        names.sort();
        let extra = names.len().saturating_sub(KEEP_REPORTS);
        for name in &names[..extra] {
            let _ = fs::remove_file(dir.join(name));
        }
        Ok(path)
    }
}

/// The motors of a setup, as `parse` reads each from its name and its entry.
pub fn motors<T>(v: &Value, parse: impl Fn(String, &Value) -> Result<T, String>) -> Result<Vec<T>, String> {
    let mut names = Vec::new();
    let mut motors = Vec::new();
    for m in v.get("motors").and_then(Value::as_array).into_iter().flatten() {
        let name = m
            .get("name")
            .and_then(Value::as_str)
            .filter(|s| !s.is_empty())
            .ok_or("A motor of the setup has no name.")?;
        if names.contains(&name) {
            return Err(format!("{name} is in the setup twice."));
        }
        names.push(name);
        motors.push(parse(name.to_string(), m)?);
    }
    if motors.is_empty() {
        return Err("The setup names no motor.".into());
    }
    Ok(motors)
}

/// The way a motor moves the toolhead, None when it isn't three numbers with one in the XY plane.
pub fn direction(motor: &Value) -> Option<[f64; 3]> {
    let u = motor.get("u")?.as_array().filter(|u| u.len() == 3)?;
    let u: Vec<f64> = u.iter().filter_map(Value::as_f64).filter(|x| x.is_finite()).collect();
    <[f64; 3]>::try_from(u).ok().filter(|u| u[0] != 0.0 || u[1] != 0.0)
}

fn number(v: &Value, key: &str) -> Result<f64, String> {
    v.get(key)
        .and_then(Value::as_f64)
        .filter(|x| x.is_finite())
        .ok_or_else(|| format!("The setup's {key} isn't a number."))
}

pub fn positive(v: &Value, key: &str) -> Result<f64, String> {
    let x = number(v, key)?;
    if x > 0.0 {
        Ok(x)
    } else {
        Err(format!("The setup's {key} isn't above 0."))
    }
}

fn pair(v: &Value, key: &str) -> Result<[f64; 2], String> {
    let value = |i: usize| v.get(key)?.get(i)?.as_f64().filter(|x| x.is_finite());
    match (value(0), value(1)) {
        (Some(x), Some(y)) => Ok([x, y]),
        _ => Err(format!("The setup's {key} isn't an [x, y] pair.")),
    }
}
