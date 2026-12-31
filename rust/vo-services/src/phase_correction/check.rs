// This file is part of Valve Oil. It may be distributed under the terms of the GNU GPLv3 license.
//
// Measuring the new, the old and no correction in turns before anything is saved, and keeping the best per harmonic
// and direction, follows OpenCreator's ripple calibration (klippy/extras/mclib_ripple.py in
// https://github.com/FlashForge-C5-Modding-Group/kalico, GNU GPLv3).

//! A calibration's last part: new tables are saved only where they measure better. Each motor with new tables is
//! measured without correction, with its previous tables, and with the new ones, at speeds between the calibrated
//! ones, where the tables interpolate. Every harmonic and direction then gets the one that vibrated least.

use std::collections::BTreeMap;

use serde_json::{json, Map, Value};

use super::calibrate::REFINE_MIN_UM;
use super::metrics::log_avg;
use super::models::Tables;
use super::num::pyround;
use super::plan::{Geometry, CRUISE_S};
use super::profiles;

pub const OFF: &str = "off";
pub const PREVIOUS: &str = "previous";
pub const NEW: &str = "new";
pub const KIND: &str = "compare";
pub const REPEATS: usize = 2;
pub const MAX_SPEEDS: usize = 5;
/// How much less a set has to vibrate to replace another, on average over the repeats: a share of it, and at least
/// what the calibration itself finds worth refining.
pub const MIN_GAIN: f64 = 0.05;
pub const MIN_GAIN_UM: f64 = REFINE_MIN_UM;

/// The speeds a motor is checked at, with their strokes: up to `MAX_SPEEDS` halfway between calibrated ones.
pub fn speeds(m: &Geometry, calibrated: &[(f64, f64)]) -> Vec<(f64, f64)> {
    if calibrated.len() < 2 {
        return calibrated.to_vec();
    }
    let between: Vec<(f64, f64)> = calibrated
        .windows(2)
        .map(|w| pyround((w[0].0 * w[1].0).sqrt(), 1))
        .filter_map(|v| m.plan(v, CRUISE_S).ok().map(|length| (v, length)))
        .collect();
    let n = between.len();
    if n <= MAX_SPEEDS {
        return between;
    }
    (0..MAX_SPEEDS)
        .map(|i| between[(i * (n - 1) + (MAX_SPEEDS - 1) / 2) / (MAX_SPEEDS - 1)])
        .collect()
}

/// What one harmonic and direction gets.
#[derive(Debug, Clone)]
pub struct Pick {
    pub h: u32,
    pub d: u8,
    pub arm: &'static str,
    /// each arm's vibration in µm, averaged over the speeds and repeats
    pub um: BTreeMap<&'static str, f64>,
}

#[derive(Debug, Clone)]
pub struct Decision {
    pub tables: Tables,
    pub picks: Vec<Pick>,
}

/// Per repeat, an arm's vibration at one harmonic and direction, averaged over log speed.
fn levels(rows: &[Value], name: &str, arm: &str, h: u32, d: u8) -> Vec<f64> {
    let dir = if d == 1 { 1 } else { -1 };
    let key = h.to_string();
    (0..REPEATS)
        .filter_map(|rep| {
            let mut points: Vec<(f64, f64)> = rows
                .iter()
                .filter(|r| {
                    r["motor"] == name
                        && r["arm"] == arm
                        && r["dir"].as_i64() == Some(dir)
                        && r["rep"].as_u64() == Some(rep as u64)
                        && !r["out_of_band"]
                            .as_array()
                            .is_some_and(|o| o.iter().any(|x| x.as_u64() == Some(h as u64)))
                })
                .filter_map(|r| Some((r["speed"].as_f64()?, r["disp_h"][&key].as_f64()?)))
                .collect();
            points.sort_by(|a, b| a.0.total_cmp(&b.0));
            let (v, y): (Vec<f64>, Vec<Option<f64>>) = points.into_iter().map(|(v, y)| (v, Some(y))).unzip();
            log_avg(&v, &y)
        })
        .collect()
}

/// Whether `a` vibrates less than `b` in every repeat, and by enough on average.
fn beats(a: &[f64], b: &[f64]) -> bool {
    if a.len() != REPEATS || b.len() != REPEATS || a.iter().chain(b).any(|x| *x <= 0.0) {
        return false;
    }
    let ratio = a.iter().zip(b).map(|(x, y)| (x / y).ln()).sum::<f64>() / REPEATS as f64;
    a.iter().zip(b).all(|(x, y)| x < y) && ratio <= (1.0 - MIN_GAIN).ln() && mean(b) - mean(a) >= MIN_GAIN_UM
}

fn mean(xs: &[f64]) -> f64 {
    xs.iter().sum::<f64>() / xs.len().max(1) as f64
}

/// Chooses per harmonic and direction. The previous tables stay unless the new ones beat them, and no correction is
/// used where it beats the tables chosen.
pub fn decide(rows: &[Value], name: &str, harmonics: &[u32], new: &Tables, previous: Option<&Tables>) -> Decision {
    let mut picks = Vec::new();
    for (d, _) in profiles::DIRS {
        for &h in harmonics {
            let measured: BTreeMap<&'static str, Vec<f64>> = [OFF, PREVIOUS, NEW]
                .into_iter()
                .filter(|arm| *arm != PREVIOUS || previous.is_some())
                .map(|arm| (arm, levels(rows, name, arm, h, d)))
                .collect();
            let table = |arm: &str| match arm {
                NEW => new.get(&(h, d)),
                PREVIOUS => previous.and_then(|t| t.get(&(h, d))),
                _ => None,
            };
            let mut arm = NEW;
            if previous.is_some() && !beats(&measured[NEW], &measured[PREVIOUS]) {
                arm = PREVIOUS;
            }
            if table(arm).is_none_or(Vec::is_empty) || beats(&measured[OFF], &measured[arm]) {
                arm = OFF;
            }
            let um = measured
                .iter()
                .filter(|(_, x)| !x.is_empty())
                .map(|(arm, x)| (*arm, mean(x)))
                .collect();
            picks.push(Pick { h, d, arm, um });
        }
    }
    let mut tables = pick_tables(&picks, new, previous);
    // Harmonics from two calibrations can add up to more than one motor's correction may be. One set is within it.
    if profiles::check_limits(&tables, harmonics, name).is_err() {
        let arm = match previous {
            Some(_) if total(&picks, |_| PREVIOUS) <= total(&picks, |_| NEW) => PREVIOUS,
            _ => NEW,
        };
        for p in &mut picks {
            p.arm = arm;
        }
        tables = pick_tables(&picks, new, previous);
    }
    Decision { tables, picks }
}

fn pick_tables(picks: &[Pick], new: &Tables, previous: Option<&Tables>) -> Tables {
    picks
        .iter()
        .map(|p| {
            let from = match p.arm {
                NEW => new.get(&(p.h, p.d)),
                PREVIOUS => previous.and_then(|t| t.get(&(p.h, p.d))),
                _ => None,
            };
            ((p.h, p.d), from.cloned().unwrap_or_default())
        })
        .collect()
}

/// The vibration of all harmonics together, in µm per direction, with the arm `of` gives each.
fn total(picks: &[Pick], of: impl Fn(&Pick) -> &'static str) -> f64 {
    let sum: f64 = picks.iter().filter_map(|p| p.um.get(of(p))).map(|x| x * x).sum();
    (sum / profiles::DIRS.len() as f64).sqrt()
}

impl Decision {
    /// The console's line about the check.
    pub fn line(&self, name: &str) -> String {
        let mut line = format!(
            "{name}: checked, {:.2} um without correction",
            total(&self.picks, |_| OFF)
        );
        if self.picks.iter().any(|p| p.um.contains_key(PREVIOUS)) {
            line += &format!(", {:.2} um with the previous one", total(&self.picks, |_| PREVIOUS));
        }
        line += &format!(", {:.2} um with the new one", total(&self.picks, |_| NEW));
        if self.picks.iter().any(|p| p.arm != NEW) {
            line += &format!(", {:.2} um with the best of each", total(&self.picks, |p| p.arm));
        }
        for (arm, what) in [(PREVIOUS, "previous correction"), (OFF, "no correction")] {
            let list: Vec<String> = self
                .picks
                .iter()
                .filter(|p| p.arm == arm)
                .map(|p| format!("H{} {}", p.h, if p.d == 1 { "+" } else { "-" }))
                .collect();
            if !list.is_empty() {
                line += &format!(" ({what} for {})", list.join(", "));
            }
        }
        line
    }

    pub fn json(&self, speeds: &[(f64, f64)]) -> Value {
        let picks: Vec<Value> = self
            .picks
            .iter()
            .map(|p| {
                let um: Map<String, Value> = p.um.iter().map(|(arm, x)| ((*arm).into(), json!(x))).collect();
                json!({"h": p.h, "dir": if p.d == 1 { 1 } else { -1 }, "arm": p.arm, "um": um})
            })
            .collect();
        json!({"speeds": speeds.iter().map(|s| s.0).collect::<Vec<_>>(), "repeats": REPEATS, "picks": picks})
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rows(levels: &[(&str, i64, [f64; 2])]) -> Vec<Value> {
        let mut out = Vec::new();
        for (arm, dir, um) in levels {
            for (rep, x) in um.iter().enumerate() {
                for speed in [30.0, 60.0] {
                    out.push(
                        json!({"motor": "stepper_x", "arm": arm, "dir": dir, "rep": rep, "speed": speed,
                        "disp_h": {"1": x}, "out_of_band": []}),
                    );
                }
            }
        }
        out
    }

    fn tables(mag: f64) -> Tables {
        [((1, 1), vec![[30.0, mag, 0.0]]), ((1, 0), vec![[30.0, mag, 0.0]])].into()
    }

    fn arms(d: &Decision) -> Vec<&'static str> {
        d.picks.iter().map(|p| p.arm).collect()
    }

    #[test]
    fn each_direction_gets_what_measured_best() {
        let measured = rows(&[
            ("off", 1, [2.0, 2.0]),
            ("previous", 1, [1.0, 1.0]),
            ("new", 1, [0.5, 0.6]),
            ("off", -1, [2.0, 2.0]),
            ("previous", -1, [0.5, 0.5]),
            ("new", -1, [0.8, 0.9]),
        ]);
        let (new, old) = (tables(0.02), tables(0.01));
        let d = decide(&measured, "stepper_x", &[1], &new, Some(&old));
        assert_eq!(arms(&d), [NEW, PREVIOUS]);
        assert_eq!((&d.tables[&(1, 1)], &d.tables[&(1, 0)]), (&new[&(1, 1)], &old[&(1, 0)]));
    }

    #[test]
    fn a_draw_or_one_good_repeat_keeps_the_previous() {
        for new_um in [[0.98, 0.98], [0.5, 1.1], [1.0, 1.0]] {
            let measured = rows(&[
                ("off", 1, [2.0, 2.0]),
                ("previous", 1, [1.0, 1.0]),
                ("new", 1, new_um),
                ("off", -1, [2.0, 2.0]),
                ("previous", -1, [1.0, 1.0]),
                ("new", -1, new_um),
            ]);
            let old = tables(0.01);
            let d = decide(&measured, "stepper_x", &[1], &tables(0.02), Some(&old));
            assert_eq!(arms(&d), [PREVIOUS, PREVIOUS], "{new_um:?}");
            assert_eq!(d.tables, old);
        }
    }

    #[test]
    fn a_difference_too_small_to_matter_keeps_the_previous() {
        let measured = rows(&[
            ("off", 1, [6.0, 6.0]),
            ("previous", 1, [0.04, 0.05]),
            ("new", 1, [0.01, 0.01]),
            ("off", -1, [6.0, 6.0]),
            ("previous", -1, [0.04, 0.05]),
            ("new", -1, [0.01, 0.01]),
        ]);
        let old = tables(0.01);
        let d = decide(&measured, "stepper_x", &[1], &tables(0.02), Some(&old));
        assert_eq!(d.tables, old);
    }

    #[test]
    fn a_correction_that_adds_vibration_is_left_out() {
        let measured = rows(&[
            ("off", 1, [1.0, 1.0]),
            ("new", 1, [1.5, 1.4]),
            ("off", -1, [1.0, 1.0]),
            ("new", -1, [0.3, 0.3]),
        ]);
        let d = decide(&measured, "stepper_x", &[1], &tables(0.02), None);
        assert_eq!(arms(&d), [OFF, NEW]);
        assert!(d.tables[&(1, 1)].is_empty());
    }

    #[test]
    fn a_harmonic_the_calibration_found_nothing_for_keeps_its_previous_table() {
        let measured = rows(&[
            ("off", 1, [2.0, 2.0]),
            ("previous", 1, [1.0, 1.0]),
            ("new", 1, [2.0, 2.0]),
            ("off", -1, [2.0, 2.0]),
            ("previous", -1, [1.0, 1.0]),
            ("new", -1, [0.5, 0.5]),
        ]);
        let mut new = tables(0.02);
        new.insert((1, 1), Vec::new());
        let old = tables(0.01);
        let d = decide(&measured, "stepper_x", &[1], &new, Some(&old));
        assert_eq!(arms(&d), [PREVIOUS, NEW]);
        assert_eq!(d.tables[&(1, 1)], old[&(1, 1)]);
    }
}
