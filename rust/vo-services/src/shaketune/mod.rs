//! `vo-services shaketune analyze <capture.vost> <result.json>`: Shake&Tune's analysis for Valve Oil's Klipper
//! module (`installer/klipper/extras/shaketune.py`), which records a tool's measurements to a capture file and runs
//! this as a separate low-priority process.
//!
//! `vo-services shaketune resonances <capture.vost> <output.csv>` and `raw <capture.vost> <recording> <output.csv>` do the
//! same for Klipper's own `SHAPER_CALIBRATE` and `TEST_RESONANCES` (`resonances.rs`).
//!
//! A port of Shake&Tune (Frix-x/klippain-shaketune, GPL-3.0, Copyright (C) 2024 Félix Boisselier) and of Klipper's
//! `shaper_calibrate.py` and `shaper_defs.py` (GPL-3.0, Copyright (C) 2020-2024 Dmitry Butyugin), with the fixes
//! listed in `README.md`, many of them ported from WobbleScope (mjonuschat/wobblescope, GPL-3.0-or-later, by Morton
//! Jonuschat). The result file's fields are listed there too.

mod axes_map;
mod belts;
pub(crate) mod capture;
mod common;
pub(crate) mod dsp;
mod input_shaper;
mod recording;
mod resonances;
mod result;
mod shaper;
mod static_freq;
mod vibrations;

#[cfg(test)]
mod reference;

use std::fs::File;
use std::io::Write;
use std::path::Path;

use serde_json::Value;
use vo_common::paths;

use capture::{Capture, Samples};
use recording::Faults;

const USAGE: &str = "usage: vo-services shaketune <analyze <capture.vost> <result.json> | resonances <capture.vost> \
                     <output.csv> | raw <capture.vost> <recording> <output.csv>>";

/// What an analysis found: console lines, the warnings among them, and the result's `data` at full precision.
#[derive(Debug, Default)]
pub struct Output {
    pub summary: Vec<String>,
    pub warnings: Vec<String>,
    pub data: Value,
    /// Those of the recordings the result comes from
    faults: Vec<Faults>,
}

impl Output {
    fn say(&mut self, line: &str) {
        self.summary.push(line.to_string());
    }

    fn warn(&mut self, line: &str) {
        self.summary.push(line.to_string());
        self.warnings.push(line.to_string());
    }

    /// Whether a recording the result comes from froze or lost too many readings.
    fn unreliable(&self) -> bool {
        self.faults.iter().any(Faults::unreliable)
    }

    fn warn_of_faults(&mut self) {
        // A flat recording has its own warning
        if self.data["flat"] != Value::Bool(true) && self.faults.iter().any(|f| f.stuck) {
            self.warn(
                "The accelerometer stopped measuring during the test, so this result isn't reliable. Run the test \
                 again, and check the toolhead's cable if it happens again.",
            );
        }
        let lost: f64 = self.faults.iter().map(|f| f.lost).sum();
        if lost == 0. {
            return;
        }
        let percent = 100. * lost / self.faults.iter().map(|f| f.total).sum::<f64>();
        let share = if percent < 0.1 {
            "under 0.1%".to_string()
        } else {
            format!("{percent:.1}%")
        };
        if self.faults.iter().any(Faults::too_many_lost) {
            self.warn(&format!(
                "Too many of the accelerometer's readings were lost ({share}), so this result isn't reliable. Run the \
                 test again, and check the toolhead's cable if it happens again."
            ));
        } else {
            self.warn(&format!(
                "Some of the accelerometer's readings were lost ({share}) and filled in."
            ));
        }
    }
}

/// A measurement's samples with lost readings filled in. Its faults go to `out`.
fn load(capture: &mut Capture, name: &str, out: &mut Output) -> Result<Samples, String> {
    let (samples, faults) = recording::repair(capture.load(name)?);
    out.faults.push(faults);
    Ok(samples)
}

fn param_f64(params: &Value, name: &str, default: f64) -> f64 {
    params.get(name).and_then(Value::as_f64).unwrap_or(default)
}

fn param_opt_f64(params: &Value, name: &str) -> Option<f64> {
    params.get(name).and_then(Value::as_f64)
}

/// Runs the capture's tool.
fn run(capture: &mut Capture) -> Result<Output, String> {
    let mut out = match capture.tool.as_str() {
        "input_shaper" => input_shaper::analyze(capture),
        "belts" => belts::analyze(capture),
        "static_freq" => static_freq::analyze(capture),
        "vibrations" => vibrations::analyze(capture),
        "axes_map" => axes_map::analyze(capture),
        other => Err(format!("The capture's tool {other} isn't one Shake&Tune has.")),
    }?;
    out.warn_of_faults();
    Ok(out)
}

/// Lowers this process's CPU and I/O priority, so Klipper's host isn't kept waiting.
pub(crate) fn lower_priority() {
    // SAFETY: plain system calls on this process, whose failure leaves the priority as it was.
    unsafe {
        libc::setpriority(libc::PRIO_PROCESS, 0, 19);
        #[cfg(target_os = "linux")]
        {
            const IOPRIO_WHO_PROCESS: libc::c_long = 1;
            const IOPRIO_CLASS_IDLE: libc::c_long = 3;
            libc::syscall(
                libc::SYS_ioprio_set,
                IOPRIO_WHO_PROCESS,
                0 as libc::c_long,
                IOPRIO_CLASS_IDLE << 13,
            );
        }
    }
}

fn open(input: &Path) -> Result<Capture, String> {
    let file = File::open(input).map_err(|e| format!("Can't read the capture {}: {e}", input.display()))?;
    Capture::open(Box::new(file))
}

fn analyze(input: &Path, output: &Path) -> Result<(), String> {
    let mut capture = open(input)?;
    let found = run(&mut capture)?;
    let name = output.file_stem().and_then(|s| s.to_str()).unwrap_or("").to_string();
    let result = result::document(&capture, &name, found);
    result::write(output, &result)?;
    // Klipper's module reads this line instead of parsing the whole result. The result is written either way.
    let _ = writeln!(std::io::stdout().lock(), "{}", result::head(&result));
    Ok(())
}

pub fn main(args: &[String]) -> u8 {
    let args: Vec<&str> = args.iter().map(String::as_str).collect();
    lower_priority();
    let done = match args[..] {
        ["analyze", input, output] => analyze(&paths::host(input), &paths::host(output)),
        ["resonances", input, output] => resonances::csv(&paths::host(input), &paths::host(output)),
        ["raw", input, recording, output] => resonances::raw(&paths::host(input), recording, &paths::host(output)),
        _ => {
            eprintln!("{USAGE}");
            return 2;
        }
    };
    match done {
        Ok(()) => 0,
        Err(message) => {
            eprintln!("{}", message.replace('\n', " "));
            1
        }
    }
}
