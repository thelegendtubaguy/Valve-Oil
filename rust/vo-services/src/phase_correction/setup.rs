// This file is part of Valve Oil and a port of parts of klipper-phase-correction
// (https://github.com/tetsu97/klipper-phase-correction, f1fda5617af3b0f7cf6e26de6681c8fa03c2d6b7),
// Copyright (C) tetsu97, which follows parts of Prusa Research's Buddy firmware.
// It may be distributed under the terms of the GNU GPLv3 license.

//! `setup.json`, which Klipper writes into the session folder (fields in `README.md`).

use serde_json::Value;

use super::models::Tables;
use super::plan::{self, Geometry, MAX_SPEEDS};
use super::profiles;
use crate::tuning::{direction, motors, positive, Common};

const FORMAT: &str = "vo-phase-correction-setup";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mode {
    Calibrate,
    Verify,
}

impl Mode {
    pub fn name(self) -> &'static str {
        match self {
            Mode::Calibrate => "calibrate",
            Mode::Verify => "verify",
        }
    }
}

#[derive(Debug, Clone)]
pub struct Motor {
    pub name: String,
    pub period: f64,
    pub u: [f64; 3],
    pub mcu: Option<String>,
    pub fingerprint: Value,
    /// the profile has tables for this motor, measured with the driver setup it has now
    pub previous: bool,
}

#[derive(Debug, Clone)]
pub struct Setup {
    pub common: Common,
    pub mode: Mode,
    pub harmonics: Vec<u32>,
    pub motors: Vec<Motor>,
    pub speeds: Option<Vec<f64>>,
    pub max_speed: f64,
    pub accel: f64,
    pub repeats: usize,
    pub seed: Option<u64>,
    pub profile: Value,
    pub link: Value,
}

impl Setup {
    pub fn parse(v: &Value) -> Result<Setup, String> {
        let common = Common::parse(v, FORMAT, "phase correction")?;
        let mode = match v.get("mode").and_then(Value::as_str) {
            Some("calibrate") => Mode::Calibrate,
            Some("verify") => Mode::Verify,
            _ => return Err("The setup's mode isn't calibrate or verify.".into()),
        };
        let harmonics: Vec<u32> = v
            .get("harmonics")
            .and_then(Value::as_array)
            .map(|a| a.iter().filter_map(Value::as_u64).map(|h| h as u32).collect())
            .unwrap_or_default();
        let count = v.get("harmonics").and_then(Value::as_array).map_or(0, Vec::len);
        if harmonics.is_empty()
            || harmonics.len() != count
            || harmonics.iter().any(|&h| !(1..=8).contains(&h))
            || harmonics.windows(2).any(|w| w[0] >= w[1])
        {
            return Err("The setup's harmonics aren't ascending whole numbers from 1 to 8.".into());
        }
        let motors = motors(v, |name, m| {
            let period = positive(m, "period_mm").map_err(|e| format!("{name}: {e}"))?;
            let u = direction(m).ok_or_else(|| format!("{name}: the setup's u isn't a direction in the XY plane."))?;
            if u[2].abs() > 1e-6 {
                return Err(format!(
                    "{name}: moves Z; only motors moving in the XY plane can be calibrated."
                ));
            }
            Ok(Motor {
                name,
                period,
                u,
                mcu: m.get("mcu").and_then(Value::as_str).map(str::to_string),
                fingerprint: m.get("fingerprint").cloned().unwrap_or(Value::Null),
                previous: m.get("previous").and_then(Value::as_bool) == Some(true),
            })
        })?;
        let speeds = match v.get("speeds") {
            None | Some(Value::Null) => None,
            Some(Value::Array(a)) => {
                let mut s: Vec<f64> = Vec::new();
                for x in a {
                    let x = x.as_f64().filter(|x| x.is_finite() && *x > 0.0);
                    s.push(x.ok_or("The setup's speeds must be positive numbers.")?);
                }
                s.sort_by(f64::total_cmp);
                s.dedup();
                if s.is_empty() {
                    return Err("The setup gives no speeds.".into());
                }
                if s.len() > MAX_SPEEDS {
                    return Err(format!("The setup gives more than {MAX_SPEEDS} speeds."));
                }
                Some(s)
            }
            Some(_) => return Err("The setup's speeds aren't a list.".into()),
        };
        let repeats = match v.get("repeats") {
            None | Some(Value::Null) => 3,
            Some(r) => r
                .as_u64()
                .filter(|r| (2..=10).contains(r))
                .ok_or("The setup's repeats aren't 2 to 10.")? as usize,
        };
        let seed = match v.get("seed") {
            None | Some(Value::Null) => None,
            Some(s) => Some(s.as_u64().ok_or("The setup's seed isn't a whole number.")?),
        };
        let profile = v.get("profile").cloned().unwrap_or(Value::Null);
        if !profile.is_null() && !profile.is_object() {
            return Err("The setup's profile isn't an object.".into());
        }
        Ok(Setup {
            common,
            mode,
            harmonics,
            motors,
            speeds,
            max_speed: positive(v, "max_speed")?,
            accel: positive(v, "accel")?,
            repeats,
            seed,
            profile,
            link: v.get("link").cloned().unwrap_or(Value::Null),
        })
    }

    /// A motor's planning geometry. The stroke acceleration is capped at what the toolhead allows in its direction.
    pub fn geometry(&self, m: &Motor) -> Geometry {
        let un = (m.u[0] * m.u[0] + m.u[1] * m.u[1] + m.u[2] * m.u[2]).sqrt();
        Geometry {
            name: m.name.clone(),
            period: m.period,
            u: m.u,
            un,
            accel: self.accel.min(self.common.max_accel / un),
            vlim: self.common.max_velocity,
            fs: self.common.accel_rate,
            max_speed: self.max_speed,
            max_velocity: self.common.max_velocity,
            center: self.common.center,
            lo: self.common.lo,
            hi: self.common.hi,
        }
    }

    /// The speeds of every motor: usable (speed, stroke length) and skipped (speed, reason).
    #[allow(clippy::type_complexity)]
    pub fn plans(&self) -> Result<Vec<(Vec<(f64, f64)>, Vec<(f64, String)>)>, String> {
        let fe = match self.mode {
            Mode::Calibrate => plan::CAL_FE.to_vec(),
            Mode::Verify => plan::ver_fe(),
        };
        self.motors
            .iter()
            .map(|m| plan::speeds_for(&self.geometry(m), self.speeds.as_deref(), &fe))
            .collect()
    }

    /// A motor's entry in the loaded profile.
    pub fn profile_entry(&self, name: &str) -> Option<&Value> {
        self.profile.get("steppers")?.get(name).filter(|e| e.is_object())
    }

    /// A motor's tables in the loaded profile, validated.
    pub fn profile_tables(&self, name: &str) -> Result<Tables, String> {
        match self.profile_entry(name) {
            None => Ok(Tables::new()),
            Some(entry) => profiles::parse_tables(entry.get("tables").unwrap_or(&Value::Null), &self.harmonics, name),
        }
    }
}
