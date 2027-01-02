//! Which touches of a Z home set Z 0.
//!
//! After its first touch, QIDI's `homing.py` touches the bed twice, compares the two, and makes a last touch that is
//! Z 0. Nothing compared that one. The load cell was zeroed before the first touch, and once its rest had drifted past
//! the threshold, the last touch ended in the air and Z 0 was there. Here all three have to agree. When they don't,
//! they are made again, each from a zero of its own, and a home whose touches never agree fails.
//!
//! `klippy/vo_z_home.py` moves, zeroes, and touches as `vo_zh_next` says.

use crate::text::Text;

/// How far apart the three may be, mm. It's QIDI's limit for the first two. Touches of one spot on real printers are
/// within 0.0075 mm, and touches that ended in the air were 0.4 mm and more from the others.
const SPREAD: f64 = 0.03;
/// Checks in a row that may fail.
const CHECKS: u32 = 10;
/// How far the nozzle goes up between touches, mm.
const LIFT: f64 = 1.5;
/// The lift before the last touch once a check has failed. A rest that drifts fast ends each touch as far into its
/// move, which would look like one height from lifts that are all the same.
const ANOTHER_LIFT: f64 = 2.5;
const TOUCHES: usize = 3;

/// `vo_zh_check.action`.
const START: i32 = 0;
/// A checking touch, which leaves Klipper's Z as it is.
const TOUCH: i32 = 1;
/// The touch that sets Z 0.
const LAST: i32 = 2;
const DONE: i32 = 3;
const FAILED: i32 = 4;

/// `struct vo_zh_check`. Klippy zeroes it for each home and only reads it.
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct Check {
    /// What to do next.
    pub action: i32,
    /// Whether to zero the load cell before the touch, once the nozzle is up.
    pub zero: u32,
    /// Where to lift the nozzle to first, in the frame of the heights given, when `lifts` isn't 0.
    pub lifts: u32,
    /// How many touches of this check are in `heights`, and how many checks in a row failed.
    pub count: u32,
    pub failed: u32,
    pub lift: f64,
    pub heights: [f64; TOUCHES],
    /// For the log, or the error for `FAILED`. Empty when there is nothing to say.
    pub text: [u8; 320],
}

impl Check {
    fn next(&mut self, height: f64) -> Option<()> {
        self.text = [0; 320];
        self.lifts = 0;
        match self.action {
            START => self.action = TOUCH,
            TOUCH | LAST if height.is_finite() => {
                *self.heights.get_mut(self.count as usize)? = height;
                self.count += 1;
                self.touched();
            }
            _ => return None,
        }
        self.zero = u32::from(self.failed > 0);
        Some(())
    }

    fn touched(&mut self) {
        let [first, ..] = self.heights;
        if self.count == 1 {
            self.lift_to(first + LIFT);
            return;
        }
        let mut heights = self.heights.iter().take(self.count as usize).copied();
        let start = heights.next().unwrap_or(first);
        let (low, high) = heights.fold((start, start), |(low, high), height| {
            (low.min(height), high.max(height))
        });
        let apart = high - low;
        let agree = apart < SPREAD;
        if self.count == 2 && agree {
            self.lift_to(first + if self.failed > 0 { ANOTHER_LIFT } else { LIFT });
            self.action = LAST;
            return;
        }
        self.say(apart);
        if agree {
            self.action = DONE;
            return;
        }
        self.failed += 1;
        self.count = 0;
        self.action = TOUCH;
        // From the highest, so the nozzle is off the bed for the zero
        self.lift_to(high + LIFT);
        if self.failed >= CHECKS {
            self.action = FAILED;
            self.fail(apart);
        }
    }

    fn lift_to(&mut self, height: f64) {
        self.lift = height;
        self.lifts = 1;
    }

    fn say(&mut self, apart: f64) {
        let mut text = Text::new(&mut self.text).str("Z homing touches at ");
        for (place, height) in self.heights.iter().take(self.count as usize).enumerate() {
            text = text.str(if place > 0 { ", " } else { "" }).fixed(*height, 4);
        }
        text.str(" mm, ").fixed(apart, 4).str(" mm apart");
    }

    fn fail(&mut self, apart: f64) {
        Text::new(&mut self.text)
            .str("Z homing stopped because the nozzle's touches on the bed disagreed by more than 0.03 mm ")
            .int(self.failed as i32)
            .str(" times in a row, the last by ")
            .fixed(apart, 3)
            .str(" mm. Check that the nozzle and the bed are clean, that nothing is on the bed, and that the nozzle's")
            .str(" temperature has settled, then home again.");
    }
}

/// What a Z home does next, in `check`. `height` is where the touch it asked for last made contact, and is ignored the
/// first time. Returns 0, or -1 for a null or misaligned pointer, a height that isn't a number, or a home that is over.
///
/// # Safety
/// `check` is null or valid, and nothing else uses it during the call.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_zh_next(check: *mut Check, height: f64) -> i32 {
    if check.is_null() || !check.is_aligned() {
        return -1;
    }
    // SAFETY: checked non-null and aligned, and the caller gives a valid struct of its own.
    match unsafe { &mut *check }.next(height) {
        Some(()) => 0,
        None => -1,
    }
}

#[cfg(test)]
mod tests;
