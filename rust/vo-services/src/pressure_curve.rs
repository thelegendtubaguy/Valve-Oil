//! `vo-services pressure-curve <recording>`: the maths of a pressure curve calibration, for Valve Oil's Klipper module
//! (`installer/klipper/extras/pressure_curve.py`), which waits for it with the nozzle hot. It prints
//! `{"flow": [...], "extra": [...], ...}`, or `{"error": "..."}` for a measurement that can't be right.
//!
//! In each block of the recording the extruder's speed steps an eighth up and an eighth down around one flow, with
//! pressure advance off, and the nozzle's load cell follows it late. How far the force settles gives the force at that
//! flow. How late it follows gives the filament the hot end stores for each count of force, which is the same at every
//! flow for a filament. The two together are the extra filament to push in at each flow.

use std::f64::consts::PI;
use std::fs::File;
use std::io::{BufRead, BufReader};

use rustfft::num_complex::Complex64;
use rustfft::FftPlanner;
use serde_json::{json, Value};
use vo_common::paths;

use crate::phase_correction::num::{pyround, significant};
use crate::shaketune::dsp::{interp, median};

/// The load cell's readings are this much late (Max 4), in seconds
const SENSOR_DELAY: f64 = 0.00333;
const STEP: f64 = 0.0005;
/// Cycles left out at a block's start, while the force settles
const SETTLE_CYCLES: i64 = 2;
const MIN_CYCLES: i64 = 4;
/// The share of the stored filament that gives the sharpest corners. The rest moves too slowly for a corner. From
/// printed corner patterns in PETG, which had them at 60 to 85 % of a curve that was 0.98 of the one measured here.
const CORNER_SHARE: f64 = 0.78;
/// What the curve is given for, in mm³/s, as far as `MAX_BEYOND` times the highest flow measured
const FLOWS: [f64; 11] = [0.5, 1., 2., 4., 8., 12., 16., 20., 25., 30., 40.];
const MAX_BEYOND: f64 = 2.;
/// A filament's cross-section in mm²
const AREA: f64 = PI * 0.875 * 0.875;
// Limits a good measurement keeps
const FIT_LIMIT: f64 = 0.8;
const POWER_LIMITS: (f64, f64) = (0.25, 1.);
const STORED_LIMITS: (f64, f64) = (4e-7, 5e-6);
const SPREAD_LIMIT: f64 = 0.2;
const FORCE_LIMIT: f64 = 0.15;
/// The force left from the flow before, in counts, which matters at low flows
const FORCE_NOISE: f64 = 20000.;
const MIN_FLOWS: usize = 4;

/// The extruder from `start` on: how long, and its speed and acceleration
struct Move {
    start: f64,
    length: f64,
    speed: f64,
    accel: f64,
}

/// The extruder speed whose blocks begin at a mark, and half a cycle in seconds
struct Steps {
    speed: f64,
    leg: f64,
}

#[derive(Default)]
struct Recording {
    /// When the load cell read `counts`
    times: Vec<f64>,
    counts: Vec<f64>,
    moves: Vec<Move>,
    /// By time. None ends the block before it.
    marks: Vec<(f64, Option<Steps>)>,
}

/// One block, at one flow
struct Block {
    /// The force's mean, in counts
    level: f64,
    /// How late the force follows the extruder, in seconds
    late: f64,
    /// Counts for each mm/s
    gain: f64,
    /// The share of the force's wave this explains
    share: f64,
}

fn unreadable(why: impl std::fmt::Display) -> String {
    format!("the recording can't be read ({why})")
}

fn number(value: &Value, what: &str) -> Result<f64, String> {
    value
        .as_f64()
        .ok_or_else(|| unreadable(format_args!("{what} isn't a number")))
}

fn numbers<'a>(value: &'a Value, what: &'a str) -> Result<impl Iterator<Item = Result<f64, String>> + 'a, String> {
    let values = value
        .as_array()
        .ok_or_else(|| unreadable(format_args!("{what} isn't a list")))?;
    Ok(values.iter().map(move |value| number(value, what)))
}

fn read(lines: impl Iterator<Item = std::io::Result<String>>) -> Result<Recording, String> {
    let mut recording = Recording::default();
    for line in lines {
        let record: Value = serde_json::from_str(&line.map_err(unreadable)?).map_err(unreadable)?;
        if let Some(force) = record.get("force") {
            let (start, rate) = (number(&force[0], "force")?, number(&force[1], "force")?);
            for clock in numbers(&force[2], "force")? {
                recording.times.push(start + clock? * rate - SENSOR_DELAY);
            }
            for count in numbers(&force[3], "force")? {
                recording.counts.push(count?);
            }
            if recording.times.len() != recording.counts.len() {
                return Err(unreadable("a force record's times and counts differ"));
            }
        } else if let Some(mark) = record.get("mark") {
            let steps = if mark["PHASE"] == "steps" {
                Some(Steps {
                    speed: number(&mark["V"], "V")?,
                    leg: number(&mark["LEG"], "LEG")?,
                })
            } else {
                None
            };
            recording.marks.push((number(&record["time"], "time")?, steps));
        }
        for item in record["extruder"]["data"].as_array().into_iter().flatten() {
            recording.moves.push(Move {
                start: number(&item[0], "extruder")?,
                length: number(&item[1], "extruder")?,
                speed: number(&item[2], "extruder")?,
                accel: number(&item[3], "extruder")?,
            });
        }
    }
    if recording.times.is_empty() || recording.moves.is_empty() {
        return Err("nothing was recorded".into());
    }
    recording.marks.sort_by(|a, b| a.0.total_cmp(&b.0));
    // Klipper reports a move again while it runs, and its last report holds
    recording.moves.reverse();
    recording.moves.sort_by(|a, b| a.start.total_cmp(&b.start));
    recording.moves.dedup_by(|later, kept| later.start == kept.start);
    Ok(recording)
}

/// The least squares line through (x, y), each residual times its weight: (slope, value at 0)
fn weighted_line(points: &[(f64, f64, f64)]) -> (f64, f64) {
    let total: f64 = points.iter().map(|(_, _, w)| w * w).sum();
    let mean_x = points.iter().map(|(x, _, w)| w * w * x).sum::<f64>() / total;
    let mean_y = points.iter().map(|(_, y, w)| w * w * y).sum::<f64>() / total;
    let slope = points
        .iter()
        .map(|(x, y, w)| w * w * (x - mean_x) * (y - mean_y))
        .sum::<f64>()
        / points.iter().map(|(x, _, w)| w * w * (x - mean_x).powi(2)).sum::<f64>();
    (slope, mean_y - slope * mean_x)
}

/// Takes the least squares parabola out of evenly spaced values.
fn detrend(values: &mut [f64]) {
    let n = values.len() as f64;
    let middle = (n - 1.) / 2.;
    // Orthogonal on evenly spaced points: 1, x and x² less its mean
    let mean_square = (n * n - 1.) / 12.;
    let basis = |i: usize| {
        let x = i as f64 - middle;
        [1., x, x * x - mean_square]
    };
    let (mut along, mut energy) = ([0.; 3], [0.; 3]);
    for (i, value) in values.iter().enumerate() {
        for (k, b) in basis(i).into_iter().enumerate() {
            along[k] += b * value;
            energy[k] += b * b;
        }
    }
    for (i, value) in values.iter_mut().enumerate() {
        *value -= basis(i)
            .into_iter()
            .enumerate()
            .map(|(k, b)| along[k] / energy[k] * b)
            .sum::<f64>();
    }
}

/// The mean of a wave's cycles, as its spectrum below 60 Hz without the 0 Hz bin. Above is only noise.
fn spectrum(wave: &[f64], period: usize) -> Vec<Complex64> {
    let cycles = (wave.len() / period) as f64;
    let mut mean = vec![Complex64::default(); period];
    for (i, value) in wave.iter().enumerate() {
        mean[i % period].re += value / cycles;
    }
    FftPlanner::new().plan_fft_forward(period).process(&mut mean);
    (1..=period / 2)
        .take_while(|&k| omega(k, period) < 2. * PI * 60.)
        .map(|k| mean[k])
        .collect()
}

fn omega(bin: usize, period: usize) -> f64 {
    2. * PI * bin as f64 / (period as f64 * STEP)
}

/// How a block's force follows the extruder, or None when the block is too short.
fn fit_block(recording: &Recording, start: f64, end: f64, steps: &Steps) -> Result<Option<Block>, String> {
    let count = ((end - start) / STEP).ceil().max(0.) as usize;
    // numpy's arange. The extruder changes speed right at some of these times, so rounding them another way would move
    // the change by a step.
    let step = (start + STEP) - start;
    let at = |i: usize| start + i as f64 * step;
    let mut asked: Vec<f64> = (0..count)
        .map(|i| {
            let t = at(i);
            let after = recording.moves.partition_point(|m| m.start <= t);
            match after.checked_sub(1).map(|index| &recording.moves[index]) {
                Some(m) if t - m.start <= m.length => m.speed + m.accel * (t - m.start),
                _ => 0.,
            }
        })
        .collect();
    let period = (2. * steps.leg / STEP).round_ties_even() as i64;
    // The block's first move runs at the flow itself, and a wipe after it moves the filament much faster
    let mut fast = (0..count as i64).filter(|&i| {
        let speed = asked[i as usize];
        speed > steps.speed * 1.1 && speed < steps.speed * 1.15
    });
    let Some(begins) = fast.next() else { return Ok(None) };
    let mut last = begins;
    for i in fast {
        if i - last > period {
            break;
        }
        last = i;
    }
    let first = begins + SETTLE_CYCLES * period;
    if period < 1 || (last + 1 - first) / period < MIN_CYCLES {
        return Ok(None);
    }
    let (first, period) = (first as usize, period as usize);
    let length = (last as usize + 1 - first) / period * period;
    asked.truncate(first + length);
    asked.drain(..first);
    let t: Vec<f64> = (first..first + length).map(at).collect();
    let times = &recording.times;
    let low = times.partition_point(|&v| v < t[0]);
    let high = times.partition_point(|&v| v < t[length - 1]);
    if ((high - low) as f64) < length as f64 * STEP * 300. || times[low..high].windows(2).any(|w| w[1] - w[0] > 0.05) {
        return Err("the load cell's readings have gaps".into());
    }
    let mut force = interp(&t, times, &recording.counts);
    let level = force.iter().sum::<f64>() / length as f64;
    // The force drifts a little over a block
    detrend(&mut force);
    let (asked, wave) = (spectrum(&asked, period), spectrum(&force, period));
    let total: f64 = wave.iter().map(Complex64::norm_sqr).sum();
    let follow = |late: f64| {
        let shape: Vec<Complex64> = asked
            .iter()
            .enumerate()
            .map(|(i, a)| a / Complex64::new(1., omega(i + 1, period) * late))
            .collect();
        let gain = wave.iter().zip(&shape).map(|(w, s)| (w * s.conj()).re).sum::<f64>()
            / shape.iter().map(Complex64::norm_sqr).sum::<f64>();
        let left: f64 = wave.iter().zip(&shape).map(|(w, s)| (w - s * gain).norm_sqr()).sum();
        (left / total, gain)
    };
    let mut best = (f64::INFINITY, 0., 0.);
    for i in 0..400 {
        // 0.002 to 0.4 s, evenly by ratio
        let late = 0.002 * 200f64.powf(i as f64 / 399.);
        let (left, gain) = follow(late);
        if left < best.0 {
            best = (left, late, gain);
        }
    }
    let (left, late, gain) = best;
    Ok(Some(Block {
        level,
        late,
        gain,
        share: 1. - left,
    }))
}

fn analyze(recording: &Recording) -> Result<Value, String> {
    let resting = recording.times.partition_point(|&t| t < recording.times[0] + 0.4);
    let rest = median(&recording.counts[..resting]);
    // By speed, slowest first
    let mut found: Vec<(f64, Vec<Block>)> = Vec::new();
    for (mark, next) in recording.marks.iter().zip(recording.marks.iter().skip(1)) {
        let (start, Some(steps)) = mark else { continue };
        let Some(block) = fit_block(recording, *start, next.0, steps)? else {
            continue;
        };
        let at = found.partition_point(|(speed, _)| *speed < steps.speed);
        match found.get_mut(at) {
            Some((speed, blocks)) if *speed == steps.speed => blocks.push(block),
            _ => found.insert(at, (steps.speed, vec![block])),
        }
    }
    curve(&found, rest)
}

/// The curve from each extruder speed's blocks, slowest first.
fn curve(found: &[(f64, Vec<Block>)], rest: f64) -> Result<Value, String> {
    if found.len() < MIN_FLOWS {
        return Err(format!("only {} flows were measured", found.len()));
    }
    let levels = |blocks: &[Block]| -> Vec<f64> { blocks.iter().map(|b| b.level - rest).collect() };
    let top = &found[found.len() - 1];
    // Which way the load cell counts
    let way = median(&levels(&top.1));
    let side = if way == 0. { 0. } else { way.signum() };
    let (mut stored, mut points, mut rows) = (Vec::new(), Vec::new(), Vec::new());
    for (speed, blocks) in found {
        let levels: Vec<f64> = levels(blocks).iter().map(|level| side * level).collect();
        let force = median(&levels);
        let apart: Vec<f64> = levels.iter().map(|level| (level - force).abs()).collect();
        if force <= 0. || median(&apart) > FORCE_LIMIT * force + FORCE_NOISE / 2. {
            return Err(format!("the force at {:.1} mm3/s didn't repeat", speed * AREA));
        }
        let good: Vec<f64> = blocks
            .iter()
            .filter(|b| b.share >= FIT_LIMIT && b.gain * side > 0.)
            .map(|b| b.late / b.gain.abs())
            .collect();
        points.push((speed.ln(), force.ln(), force / (force + FORCE_NOISE)));
        rows.push((
            pyround(speed * AREA, 2),
            force.round_ties_even(),
            good.clone(),
            blocks.len(),
        ));
        stored.extend(good);
    }
    if stored.len() < found.len() {
        return Err("the force didn't follow the extruder".into());
    }
    let per_count = median(&stored);
    let apart: Vec<f64> = stored.iter().map(|value| (value / per_count - 1.).abs()).collect();
    let spread = median(&apart);
    if !(per_count > STORED_LIMITS.0 && per_count < STORED_LIMITS.1) || spread > SPREAD_LIMIT {
        return Err("the force didn't follow the extruder evenly".into());
    }
    // Force grows as a power of the flow
    let (power, offset) = weighted_line(&points);
    if power <= POWER_LIMITS.0 {
        return Err(
            "the force didn't rise with the flow. The nozzle may be partly blocked or colder than it reads.".into(),
        );
    }
    if power >= POWER_LIMITS.1 {
        return Err("the force rose too fast with the flow".into());
    }
    let highest = top.0 * AREA;
    let scale = CORNER_SHARE * per_count;
    let flows: Vec<f64> = FLOWS.into_iter().filter(|flow| *flow <= highest * MAX_BEYOND).collect();
    let extra: Vec<f64> = flows
        .iter()
        .map(|flow| pyround(scale * offset.exp() * (flow / AREA).powf(power), 5))
        .collect();
    // What was measured, beside the curve fitted through it
    let points: Vec<Value> = rows
        .iter()
        .map(|(flow, force, ..)| json!([flow, pyround(scale * force, 5)]))
        .collect();
    let measured: Vec<Value> = rows
        .iter()
        .map(|(flow, force, stored, blocks)| {
            let stored: Vec<f64> = stored.iter().map(|value| significant(*value, 3)).collect();
            json!({"flow": flow, "force": *force as i64, "stored": stored, "blocks": blocks})
        })
        .collect();
    Ok(
        json!({"flow": flows, "extra": extra, "points": points, "highest": pyround(highest, 1), "stored": per_count,
        "spread": pyround(spread, 3), "power": pyround(power, 3), "measured": measured}),
    )
}

pub fn main(args: &[String]) -> u8 {
    let [path] = args else {
        eprintln!("usage: vo-services pressure-curve <recording>");
        return 2;
    };
    let result = File::open(paths::host(path))
        .map_err(unreadable)
        .and_then(|file| read(BufReader::new(file).lines()))
        .and_then(|recording| analyze(&recording))
        .unwrap_or_else(|error| json!({ "error": error }));
    println!("{result}");
    0
}

#[cfg(test)]
mod tests {
    use super::*;

    const REST: f64 = -900_000.;

    /// `fit_block`'s answers for a hot end that stores 1.3e-6 mm for each count, and follows `late` times as late.
    fn blocks(power: f64, late: impl Fn(f64) -> f64) -> Vec<(f64, Vec<Block>)> {
        [1., 2., 4., 8., 16.]
            .into_iter()
            .map(|flow| {
                let speed: f64 = flow / 2.4053;
                let gain = 100_000. * power * speed.powf(power - 1.);
                let block = || Block {
                    level: REST - 100_000. * speed.powf(power),
                    late: 1.3e-6 * gain * late(speed),
                    gain: -gain,
                    share: 0.95,
                };
                (speed, vec![block(), block(), block()])
            })
            .collect()
    }

    #[test]
    fn the_curve_follows_the_forces() {
        let result = curve(&blocks(0.6, |_| 1.), REST).unwrap();
        assert_eq!((&result["highest"], &result["power"]), (&json!(16.), &json!(0.6)));
        let flows = result["flow"].as_array().unwrap();
        assert_eq!(flows.last(), Some(&json!(30.)));
        for (flow, extra) in flows.iter().zip(result["extra"].as_array().unwrap()) {
            let expected = 0.78 * 1.3e-6 * 100_000. * (flow.as_f64().unwrap() / 2.4053).powf(0.6);
            assert!((extra.as_f64().unwrap() - expected).abs() < 5e-5, "{flow}: {extra}");
        }
    }

    #[test]
    fn a_measurement_that_cannot_be_right_is_refused() {
        let mut few = blocks(0.6, |_| 1.);
        few.truncate(3);
        let mut jumping = blocks(0.6, |_| 1.);
        let mut unmoved = blocks(0.6, |_| 1.);
        for (_, blocks) in &mut jumping {
            for (block, scale) in blocks.iter_mut().zip([1., 2., 3.]) {
                block.level = REST - 100_000. * scale;
            }
        }
        unmoved
            .iter_mut()
            .flat_map(|(_, blocks)| blocks)
            .for_each(|b| b.share = 0.);
        for (found, problem) in [
            (few, "only 3 flows were measured"),
            (jumping, "the force at 1.0 mm3/s didn't repeat"),
            (unmoved, "the force didn't follow the extruder"),
            (blocks(1.2, |_| 1.), "the force rose too fast with the flow"),
            (
                blocks(0.2, |_| 1.),
                "the force didn't rise with the flow. The nozzle may be partly blocked or colder than it reads.",
            ),
            (
                blocks(0.6, |speed| 1. + speed),
                "the force didn't follow the extruder evenly",
            ),
            (blocks(0.6, |_| 20.), "the force didn't follow the extruder evenly"),
        ] {
            assert_eq!(curve(&found, REST).unwrap_err(), problem);
        }
    }

    fn read_text(text: &str) -> Result<Recording, String> {
        read(text.lines().map(|line| Ok(line.to_string())))
    }

    #[test]
    fn a_cut_off_or_empty_recording_says_so() {
        assert_eq!(read_text("").err().unwrap(), "nothing was recorded");
        for cut in ["{\"force\":[1,", "{\"force\":[1.0,0.1,[0,1],[5]]}"] {
            let error = read_text(cut).err().unwrap();
            assert!(error.starts_with("the recording can't be read ("), "{error}");
        }
    }

    #[test]
    fn a_moves_last_report_holds() {
        let moves = r#"{"extruder":{"data":[[2.0,1.0,3.0,0.0],[1.0,1.0,5.0,0.0]]}}
            {"extruder":{"data":[[2.0,0.5,3.0,0.0]]}}
            {"force":[1.0,0.001,[0,1],[5,6]]}"#;
        let recording = read_text(moves).unwrap();
        let moves: Vec<(f64, f64)> = recording.moves.iter().map(|m| (m.start, m.length)).collect();
        assert_eq!(moves, [(1., 1.), (2., 0.5)]);
    }

    #[test]
    fn a_drift_is_taken_out_and_a_wave_stays() {
        let wave = |i: usize| (i as f64 / 10. * PI).sin();
        let mut values: Vec<f64> = (0..2000)
            .map(|i| 7e5 + 3. * i as f64 - 1e-3 * (i * i) as f64 + wave(i))
            .collect();
        detrend(&mut values);
        assert!(values.iter().enumerate().all(|(i, v)| (v - wave(i)).abs() < 0.02));
    }
}
