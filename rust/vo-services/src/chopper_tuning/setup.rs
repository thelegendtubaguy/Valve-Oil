//! `setup.json`, which Klipper writes into the session folder (fields in `README.md`).

use serde_json::Value;

use super::plan::Geometry;
use super::tmc::{self, baseline_chopper, Chopper, Driver};
use crate::tuning::{direction, motors, Common};

const FORMAT: &str = "vo-chopper-tuning-setup";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mode {
    Tune,
    Verify,
}

impl Mode {
    pub fn name(self) -> &'static str {
        match self {
            Mode::Tune => "tune",
            Mode::Verify => "verify",
        }
    }
}

#[derive(Debug, Clone)]
pub struct Motor {
    pub name: String,
    pub u: [f64; 3],
    pub driver: Driver,
    /// Klipper's name of the driver, `tmc2240`
    pub driver_name: String,
    /// the live registers, in the run's spelling (no tpfd on a driver without it)
    pub registers: Chopper,
    pub stock: Chopper,
    pub previous: Option<Chopper>,
    pub speeds: Option<Vec<i64>>,
    pub fingerprint: Value,
}

#[derive(Debug, Clone)]
pub struct Setup {
    pub common: Common,
    pub mode: Mode,
    pub motors: Vec<Motor>,
}

/// A motor's registers from the setup, checked against the driver, in the run's spelling.
fn registers(m: &Value, key: &str, name: &str, driver: &Driver, default: Chopper) -> Result<Chopper, String> {
    let value = m.get(key).filter(|v| v.is_object());
    let value = value.ok_or_else(|| format!("The setup's {key} of {name} aren't registers."))?;
    for field in tmc::FIELDS {
        if let Some(v) = value.get(field) {
            if !v.is_null() && v.as_i64().is_none() {
                return Err(format!("The setup's {key} {field} of {name} isn't a whole number."));
            }
        }
    }
    let mut c = baseline_chopper(value, default);
    if !driver.has_tpfd {
        c = c.with_tpfd(None);
    }
    if let Some(why) = tmc::validate(&c, Some(driver)) {
        return Err(format!("The setup's {key} of {name} aren't valid ({why})."));
    }
    Ok(c)
}

impl Setup {
    pub fn parse(v: &Value) -> Result<Setup, String> {
        let common = Common::parse(v, FORMAT, "chopper tuning")?;
        let mode = match v.get("mode").and_then(Value::as_str) {
            Some("tune") => Mode::Tune,
            Some("verify") => Mode::Verify,
            _ => return Err("The setup's mode isn't tune or verify.".into()),
        };
        let motors = motors(v, |name, m| {
            let u =
                direction(m).ok_or_else(|| format!("The setup's u of {name} isn't a direction in the XY plane."))?;
            if u[2].abs() > 1e-6 {
                return Err(format!("{name} moves Z, and only X and Y motors can be tuned."));
            }
            let driver_name = m.get("driver").and_then(Value::as_str).unwrap_or("").to_string();
            let driver = tmc::driver(&driver_name).ok_or_else(|| {
                format!("The setup's driver {driver_name:?} of {name} isn't a TMC driver with chopper registers.")
            })?;
            let stock = registers(m, "stock", &name, &driver, driver.default)?;
            let current = registers(m, "registers", &name, &driver, stock)?;
            let (previous, speeds) = match mode {
                Mode::Tune => (None, None),
                Mode::Verify => {
                    let previous = registers(m, "previous", &name, &driver, stock)?;
                    if previous == current {
                        return Err(format!("The registers of {name} to verify are the previous ones."));
                    }
                    let list = m.get("speeds").and_then(Value::as_array);
                    let list = list.ok_or_else(|| format!("The setup's speeds of {name} aren't a list."))?;
                    let mut speeds = Vec::new();
                    for s in list {
                        match s.as_f64() {
                            Some(x) if (1.0..=9999.0).contains(&x) && x.fract() == 0.0 => speeds.push(x as i64),
                            _ => {
                                return Err(format!(
                                    "The setup's speeds of {name} must be whole mm/s from 1 to 9999."
                                ))
                            }
                        }
                    }
                    speeds.sort();
                    speeds.dedup();
                    if speeds.is_empty() {
                        return Err(format!("The setup gives no speeds to verify {name} at."));
                    }
                    (Some(previous), Some(speeds))
                }
            };
            Ok(Motor {
                name,
                u,
                driver,
                driver_name,
                registers: current,
                stock,
                previous,
                speeds,
                fingerprint: m.get("fingerprint").cloned().unwrap_or(Value::Null),
            })
        })?;
        Ok(Setup { common, mode, motors })
    }

    pub fn geometry(&self, m: &Motor) -> Geometry {
        Geometry::new(
            m.u,
            self.common.center,
            self.common.lo,
            self.common.hi,
            self.common.max_velocity,
            self.common.max_accel,
        )
    }
}
