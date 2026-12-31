//! What a recording lacks. The analysis takes a constant sample rate, so readings lost between the accelerometer and
//! Klipper shift every frequency and raise the whole spectrum. Each lost block leaves a hole in the times, as Klipper
//! numbers the blocks. Holes are filled in a straight line (Shake&Tune v7.1's `lost_samples.py`, GPL-3.0, Copyright (C)
//! 2024 Félix Boisselier).

use super::capture::Samples;

/// The largest share of lost readings, and the longest hole, a filled recording is still trusted with. In synthetic
/// sweeps at 1 Hz/s the shaper and the damping ratio stay close to the whole recording's up to these. A hole of 0.4 s
/// at the resonance halves the damping ratio.
const MAX_LOST_SHARE: f64 = 0.05;
const MAX_HOLE_SECONDS: f64 = 0.2;
/// A working accelerometer always has some noise, so its three values never stay the same this long.
const STUCK_SECONDS: f64 = 1.;

/// One measurement's faults.
#[derive(Debug, Clone, Copy, Default, PartialEq)]
pub struct Faults {
    /// Lost readings
    pub lost: f64,
    /// The readings the recording should hold
    pub total: f64,
    /// The longest hole in seconds
    pub hole: f64,
    /// The same three values for over a second
    pub stuck: bool,
}

impl Faults {
    pub fn too_many_lost(&self) -> bool {
        self.lost > MAX_LOST_SHARE * self.total || self.hole > MAX_HOLE_SECONDS
    }

    pub fn unreliable(&self) -> bool {
        self.stuck || self.too_many_lost()
    }
}

/// The recording with its holes filled, and its faults. One that lost more than half its readings stays as it is, so a
/// wrong time can't ask for endless memory.
pub fn repair(samples: Samples) -> (Samples, Faults) {
    let n = samples.len();
    if n < 3 {
        return (samples, Faults::default());
    }
    let mut intervals: Vec<f64> = samples.t.windows(2).map(|w| w[1] - w[0]).collect();
    let middle = intervals.len() / 2;
    let interval = *intervals.select_nth_unstable_by(middle, f64::total_cmp).1;
    drop(intervals);
    if interval <= 0. {
        return (samples, Faults::default());
    }
    let missing = |i: usize| ((samples.t[i + 1] - samples.t[i]) / interval).round().max(1.) - 1.;
    let (mut lost, mut longest) = (0f64, 0f64);
    for i in 0..n - 1 {
        lost += missing(i);
        longest = longest.max(missing(i));
    }
    let faults = Faults {
        lost,
        total: n as f64 + lost,
        hole: longest * interval,
        stuck: stuck(&samples, interval),
    };
    if lost == 0. || lost > n as f64 {
        return (samples, faults);
    }
    let fill = |column: &[f64]| -> Vec<f64> {
        let mut out = Vec::with_capacity(n + lost as usize);
        for i in 0..n {
            out.push(column[i]);
            if i + 1 < n {
                let holes = missing(i) as usize;
                let step = (column[i + 1] - column[i]) / (holes + 1) as f64;
                out.extend((1..=holes).map(|k| column[i] + step * k as f64));
            }
        }
        out
    };
    let filled = Samples {
        t: fill(&samples.t),
        x: fill(&samples.x),
        y: fill(&samples.y),
        z: fill(&samples.z),
    };
    (filled, faults)
}

/// Whether the three values stay the same for over a second, or for the whole recording.
fn stuck(s: &Samples, interval: f64) -> bool {
    let (mut run, mut longest) = (1usize, 1usize);
    for i in 1..s.len() {
        let same = s.x[i] == s.x[i - 1] && s.y[i] == s.y[i - 1] && s.z[i] == s.z[i - 1];
        run = if same { run + 1 } else { 1 };
        longest = longest.max(run);
    }
    longest == s.len() || longest as f64 * interval > STUCK_SECONDS
}

#[cfg(test)]
pub mod tests {
    use super::super::reference::{measurement, synth};
    use super::*;
    use serde_json::json;

    fn recording() -> Samples {
        synth(&measurement("X", 1600., 10., 5, json!({"tones": [[50.0, 5000.0]]})))
    }

    /// The recording without the 8-reading blocks `lost` names.
    pub fn without(s: &Samples, lost: impl Fn(usize) -> bool) -> Samples {
        let keep = |column: &[f64]| -> Vec<f64> {
            let kept = column.iter().enumerate().filter(|(i, _)| !lost(i / 8));
            kept.map(|(_, v)| *v).collect()
        };
        Samples {
            t: keep(&s.t),
            x: keep(&s.x),
            y: keep(&s.y),
            z: keep(&s.z),
        }
    }

    #[test]
    fn a_whole_recording_is_left_alone() {
        let whole = recording();
        let (same, faults) = repair(whole.clone());
        assert_eq!((same.t, same.x), (whole.t, whole.x));
        assert_eq!((faults.lost, faults.hole, faults.stuck), (0., 0., false));
        assert!(!faults.unreliable());
    }

    #[test]
    fn lost_blocks_are_filled_at_their_times() {
        let whole = recording();
        let (filled, faults) = repair(without(&whole, |block| block % 50 == 20));
        assert_eq!(filled.len(), whole.len());
        assert_eq!((faults.lost, faults.total), (320., 16000.));
        assert!((faults.hole - 0.005).abs() < 1e-6);
        assert!(!faults.unreliable());
        for (a, b) in filled.t.iter().zip(&whole.t) {
            assert!((a - b).abs() < 1e-6);
        }
    }

    #[test]
    fn many_lost_blocks_or_a_long_hole_are_too_many() {
        let whole = recording();
        assert!(repair(without(&whole, |block| block % 10 == 5)).1.too_many_lost());
        // 0.25 s in one place is 2.5% of the recording
        let (_, faults) = repair(without(&whole, |block| (800..850).contains(&block)));
        assert!(faults.lost < 0.05 * faults.total && faults.too_many_lost());
    }

    #[test]
    fn a_jump_in_the_times_is_not_filled() {
        let mut jumped = recording();
        for t in &mut jumped.t[8000..] {
            *t += 1e9;
        }
        let (same, faults) = repair(jumped);
        assert_eq!(same.len(), 16000);
        assert!(faults.unreliable());
    }

    #[test]
    fn a_sensor_that_froze_is_stuck() {
        let mut frozen = recording();
        for column in [&mut frozen.x, &mut frozen.y, &mut frozen.z] {
            let last = column[12000];
            column[12000..].fill(last);
        }
        assert!(repair(frozen.clone()).1.stuck);
        // Under a second of the same values isn't
        let short = Samples {
            t: frozen.t[..13500].to_vec(),
            x: frozen.x[..13500].to_vec(),
            y: frozen.y[..13500].to_vec(),
            z: frozen.z[..13500].to_vec(),
        };
        assert!(!repair(short).1.stuck);
    }
}
