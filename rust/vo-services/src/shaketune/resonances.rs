//! Klipper's own `SHAPER_CALIBRATE` and `TEST_RESONANCES`, for its `resonance_tester.py`: the input shapers and the CSV
//! files its `shaper_calibrate.py` makes, from a capture that holds each recording of one axis.
//!
//! Unlike Shake&Tune's calibration (`input_shaper.rs`), this recommends what Klipper's Python does. It fits every shaper
//! at Klipper's damping ratio of 0.1, below 150 Hz, and takes a recording as it is. `resonances.json` in `testdata/`
//! holds what Klipper's Python makes of synthetic recordings (`scripts/shaper_calibrate_reference.py`).
//!
//! The capture's tool is `shaper_calibrate` or `test_resonances`, its measurements are named as Klipper names their
//! data, and its params hold `max_freq`, and for `shaper_calibrate` also `max_smoothing` and `scv`.

use std::fmt::Write as _;
use std::io::Write as _;
use std::path::Path;

use serde_json::json;

use super::dsp::{arange, calc_freq_response, interp, CalibrationData};
use super::shaper::{find_best_shaper, Fitted, Spectrum, AUTOTUNE_SHAPERS, MAX_SHAPER_FREQ};
use super::{open, param_f64, param_opt_f64, Capture};

/// The shaper Klipper recommends, and what it says about each type's best fit.
struct Recommended {
    name: &'static str,
    freq: f64,
    lines: Vec<String>,
}

/// Python's `"%.3e" % v`
fn exponent(v: f64) -> String {
    let text = format!("{v:.3e}");
    match text.split_once('e') {
        Some((digits, power)) => {
            let (sign, power) = power.strip_prefix('-').map_or(('+', power), |p| ('-', p));
            format!("{digits}e{sign}{power:0>2}")
        }
        None => text,
    }
}

/// `_escape_for_csv`
fn escaped(name: &str) -> String {
    let name = name.replace('"', "\"\"");
    if name.contains(',') {
        format!("\"{name}\"")
    } else {
        name
    }
}

/// `save_calibration_data`. Klipper v0.14 writes a shaper's response in the wrong rows for a single recording, the one at
/// 0.2 Hz times the row's number. Here each is the one at the row's frequency, as for several recordings.
fn table(
    names: &[String],
    data: &[CalibrationData],
    spectra: &[Spectrum],
    shapers: &[Fitted],
    max_freq: f64,
) -> String {
    let (freqs, columns, heads): (Vec<f64>, Vec<Vec<f64>>, String) = match data {
        [one] => (
            one.freq_bins.clone(),
            vec![
                one.psd_x.clone(),
                one.psd_y.clone(),
                one.psd_z.clone(),
                one.psd_sum.clone(),
            ],
            "psd_x,psd_y,psd_z,psd_xyz".into(),
        ),
        _ => {
            let lowest = spectra.iter().flat_map(|s| s.0).copied().fold(max_freq, f64::min);
            let freqs = shapers
                .first()
                .map_or_else(|| arange(lowest, max_freq, 0.2), Fitted::grid);
            let columns = spectra.iter().map(|(bins, psd)| interp(&freqs, bins, psd)).collect();
            let heads: Vec<String> = names.iter().map(|name| escaped(name)).collect();
            (freqs, columns, heads.join(","))
        }
    };
    let responses: Vec<Vec<f64>> = shapers.iter().map(|s| s.vals_on(spectra, &freqs)).collect();
    let mut out = format!("freq,{heads}");
    if !shapers.is_empty() {
        out.push_str(",shapers:");
        for shaper in shapers {
            let _ = write!(out, ",{}({:.1})", shaper.name, shaper.freq);
        }
    }
    out.push('\n');
    for (i, freq) in freqs.iter().enumerate().take_while(|(_, f)| **f < max_freq) {
        let _ = write!(out, "{freq:.1}");
        for column in &columns {
            out.push(',');
            out.push_str(&exponent(column[i]));
        }
        if !shapers.is_empty() {
            out.push(',');
            for response in &responses {
                let _ = write!(out, ",{:.3}", response[i]);
            }
        }
        out.push('\n');
    }
    out
}

/// The CSV file's text, and for `shaper_calibrate` the shaper.
fn work_out(capture: &mut Capture) -> Result<(String, Option<Recommended>), String> {
    let calibrates = match capture.tool.as_str() {
        "shaper_calibrate" => true,
        "test_resonances" => false,
        other => {
            return Err(format!(
                "The capture's tool {other} isn't one of Klipper's resonance tests."
            ))
        }
    };
    let params = capture.params.clone();
    let max_freq = param_opt_f64(&params, "max_freq").ok_or("The capture gives no highest frequency.")?;
    let names = capture.names();
    if names.is_empty() {
        return Err("The capture holds no recording.".into());
    }
    let mut welch = None;
    let mut data = Vec::new();
    for name in &names {
        let mut response = calc_freq_response(&mut welch, &capture.load(name)?)?;
        if calibrates {
            response.normalize_to_frequencies();
        }
        data.push(response);
    }
    let spectra: Vec<Spectrum> = data
        .iter()
        .map(|d| (d.freq_bins.as_slice(), d.psd_sum.as_slice()))
        .collect();
    if !calibrates {
        return Ok((table(&names, &data, &spectra, &[], max_freq), None));
    }
    let scv = param_f64(&params, "scv", 5.);
    let (best, shapers) = find_best_shaper(
        &AUTOTUNE_SHAPERS,
        &spectra,
        0.,
        scv,
        param_opt_f64(&params, "max_smoothing"),
        Some(max_freq),
        MAX_SHAPER_FREQ,
    )
    .ok_or("No input shaper could be fitted to this measurement.")?;
    let mut lines = Vec::new();
    for shaper in &shapers {
        lines.push(format!(
            "Fitted shaper '{}' frequency = {:.1} Hz (vibrations = {:.1}%, smoothing ~= {:.3})",
            shaper.name,
            shaper.freq,
            shaper.vibrs * 100.,
            shaper.smoothing
        ));
        lines.push(format!(
            "To avoid too much smoothing with '{}', suggested max_accel <= {:.0} mm/sec^2",
            shaper.name,
            (shaper.max_accel(scv) / 100.).round_ties_even() * 100.
        ));
    }
    let recommended = Recommended {
        name: best.name,
        freq: best.freq,
        lines,
    };
    Ok((table(&names, &data, &spectra, &shapers, max_freq), Some(recommended)))
}

fn write(output: &Path, text: &str) -> Result<(), String> {
    std::fs::write(output, text).map_err(|e| format!("Can't write {}: {e}", output.display()))
}

/// Writes the CSV file, and prints the shaper as one JSON line for Klipper: `{"name", "freq", "lines"}`.
pub fn csv(input: &Path, output: &Path) -> Result<(), String> {
    let (text, recommended) = work_out(&mut open(input)?)?;
    write(output, &text)?;
    if let Some(shaper) = recommended {
        let head = json!({"name": shaper.name, "freq": shaper.freq, "lines": shaper.lines});
        writeln!(std::io::stdout().lock(), "{head}").map_err(|e| e.to_string())?;
    }
    Ok(())
}

/// One recording's samples as `AccelQueryHelper.write_to_file` writes them.
pub fn raw(input: &Path, recording: &str, output: &Path) -> Result<(), String> {
    let samples = open(input)?.load(recording)?;
    let mut text = String::from("#time,accel_x,accel_y,accel_z\n");
    for i in 0..samples.len() {
        let (t, x, y, z) = (samples.t[i], samples.x[i], samples.y[i], samples.z[i]);
        let _ = writeln!(text, "{t:.6},{x:.6},{y:.6},{z:.6}");
    }
    write(output, &text)
}

#[cfg(test)]
mod tests {
    use serde_json::Value;

    use super::super::reference::{measurement, synthetic};
    use super::*;

    fn cases() -> Value {
        serde_json::from_str(include_str!("testdata/resonances.json")).unwrap()
    }

    fn capture(case: &Value) -> Capture {
        let tool = case["tool"].as_str().unwrap();
        synthetic(
            tool,
            case["params"].clone(),
            case["measurements"].as_array().unwrap(),
            &[],
        )
    }

    #[test]
    fn every_case_is_what_klippers_python_makes_of_it() {
        for (name, case) in cases().as_object().unwrap() {
            let klipper = &case["klipper"];
            let (text, recommended) = work_out(&mut capture(case)).unwrap();
            let lines: Vec<&str> = text.lines().collect();
            assert_eq!(json!(lines), klipper["csv"], "{name}");
            let Some(shaper) = recommended else {
                assert!(klipper["name"].is_null(), "{name}");
                continue;
            };
            assert_eq!(json!(shaper.lines), klipper["lines"], "{name}");
            assert_eq!(json!(shaper.name), klipper["name"], "{name}");
            let freq = klipper["freq"].as_f64().unwrap();
            assert!((shaper.freq - freq).abs() < 1e-9, "{name}: {} {freq}", shaper.freq);
        }
    }

    #[test]
    fn a_recording_too_short_to_analyze_gives_no_shaper() {
        let params = json!({"max_freq": 200.0, "max_smoothing": null, "scv": 5.0});
        let short = measurement("x", 1600., 0.4, 3, json!({}));
        let error = work_out(&mut synthetic("shaper_calibrate", params, &[short], &[]));
        assert!(error.is_err_and(|e| e.contains("too short")));
    }

    #[test]
    fn numbers_are_written_as_python_writes_them() {
        let written = [1234.5, 0., 0.00012344, 1e-12, 1e100].map(exponent);
        assert_eq!(
            written,
            ["1.234e+03", "0.000e+00", "1.234e-04", "1.000e-12", "1.000e+100"]
        );
        assert_eq!(escaped("/tmp/a,\"b\".csv"), "\"/tmp/a,\"\"b\"\".csv\"");
    }
}
