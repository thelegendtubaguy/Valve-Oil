//! How far off an X/Y home was, from where the motors stand.
//!
//! A home ends where the mainboard or the driver notices the stall, which is up to 0.1 mm early or late. The rotor
//! can't stand just anywhere, though. It follows the coils, whose angle repeats every electrical cycle, 0.78 mm of
//! belt. So Klipper's position for a motor less the motor's place in its cycle comes out the same after every home that
//! was right, and differs by what another was off.
//!
//! The Max 4's drivers let a motor slip against the frame, and its homes differ by half a cycle and more. Its encoders
//! know a motor's place in the whole turn, 39 mm of belt, which Klippy gives as the cycle there. Nothing that far off is
//! a home, so what counts as near is never more than the `_MOST` of each limit.
//!
//! What it comes out as is a printer's own. The first homes teach it, as the middle of theirs. A home further off than
//! `CLEAR` of a cycle could be off the other way round, so it's left as it is. When the homes of weeks have moved away
//! from what was learned, as after the belts were tightened, it's learned again from them.

/// X's and Y's motors.
const MOTORS: usize = 2;
/// The homes it's learned from, and the last homes kept to see that it still holds.
const LEARN: usize = 5;
pub const KEPT: usize = 20;
/// In cycles. A home may be this far off to be put right.
const CLEAR: f64 = 0.3;
/// In mm of belt, as the other `_MOST`.
const CLEAR_MOST: f64 = 1.5;
/// How far from their middle the homes it's learned from may be.
const ALIKE: f64 = 0.25;
const ALIKE_MOST: f64 = 0.8;
/// How far the middle of the kept homes may move from what was learned. Learning again moves where X and Y are 0, so the
/// first homes having been a little to one side isn't a reason to.
const MOVED: f64 = 0.2;
const MOVED_MOST: f64 = 0.4;

/// `vo_exact_home.action`. Learning still, and the home is left as it is.
const LEARNING: i32 = 0;
/// `off` is how far the home was off.
const RIGHT: i32 = 1;
/// Too far off to tell which way, and the home is left as it is.
const UNCLEAR: i32 = 2;

/// `struct vo_exact_home`. Klippy keeps `known`, `learned`, `count` and `seen` from one home to the next.
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct ExactHome {
    /// What each motor's place is known over, in mm of its belt. Its electrical cycle, or its turn with an encoder.
    pub cycle: [f64; MOTORS],
    /// After this home, Klipper's position for each motor less the motor's place in its cycle, mm.
    pub at: [f64; MOTORS],
    /// What `at` should be, once `known` isn't 0.
    pub learned: [f64; MOTORS],
    /// The last homes' `at`, the oldest first.
    pub seen: [[f64; MOTORS]; KEPT],
    pub known: u32,
    pub count: u32,
    pub action: i32,
    /// How far Klipper's position for each motor is from where it is, mm. Of use for `RIGHT` alone.
    pub off: [f64; MOTORS],
}

/// `value` less whole cycles, within half a cycle of 0.
fn within(value: f64, cycle: f64) -> f64 {
    let turns = value / cycle;
    value - (turns + if turns < 0.0 { -0.5 } else { 0.5 }) as i64 as f64 * cycle
}

fn limit(part: f64, cycle: f64, most: f64) -> f64 {
    (part * cycle).min(most)
}

fn size(value: f64) -> f64 {
    if value < 0.0 {
        -value
    } else {
        value
    }
}

impl ExactHome {
    fn valid(&self) -> bool {
        let numbers = |values: &[f64]| values.iter().all(|value| size(*value) < 1e5);
        self.cycle.iter().all(|cycle| *cycle > 0.01 && *cycle < 100.0)
            && numbers(&self.at)
            && numbers(&self.learned)
            && self.count as usize <= KEPT
            && self.seen.iter().take(self.count as usize).all(|home| numbers(home))
    }

    /// The middle of the kept homes for each motor, and whether all but `odd` of them are alike.
    fn middle(&self, odd: usize) -> Option<[f64; MOTORS]> {
        let homes = || self.seen.iter().take(self.count as usize);
        let mut middle = *homes().next()?;
        for (motor, (middle, cycle)) in middle.iter_mut().zip(self.cycle).enumerate() {
            let values = || homes().filter_map(|home| home.get(motor).copied());
            let away = |from: f64| values().map(move |value| within(value - from, cycle));
            // From the home most others are near to, since one far away would be counted from the wrong side
            let near = |from: f64| away(from).filter(|away| size(*away) <= limit(ALIKE, cycle, ALIKE_MOST));
            let mut best = (0, *middle);
            for value in values() {
                let count = near(value).count();
                if count > best.0 {
                    best = (count, value);
                }
            }
            let from = best.1 + near(best.1).sum::<f64>() / best.0 as f64;
            if near(from).count() + odd < self.count as usize {
                return None;
            }
            *middle = within(from, cycle);
        }
        Some(middle)
    }

    fn keep(&mut self) {
        if self.count as usize == KEPT {
            self.seen.copy_within(1.., 0);
            self.count -= 1;
        }
        if let Some(place) = self.seen.get_mut(self.count as usize) {
            *place = self.at;
            self.count += 1;
        }
    }

    fn home(&mut self) {
        self.off = [0.0; MOTORS];
        self.keep();
        if self.known == 0 {
            let learned = (self.count as usize >= LEARN)
                .then(|| self.middle(self.count as usize / 10))
                .flatten();
            let Some(learned) = learned else {
                self.action = LEARNING;
                return;
            };
            self.learned = learned;
            self.known = 1;
        }
        let mut clear = true;
        for (((off, at), learned), cycle) in self.off.iter_mut().zip(self.at).zip(self.learned).zip(self.cycle) {
            *off = within(at - learned, cycle);
            clear &= size(*off) <= limit(CLEAR, cycle, CLEAR_MOST);
        }
        self.action = if clear { RIGHT } else { UNCLEAR };
        self.look_again();
    }

    /// For the homes after this one.
    fn look_again(&mut self) {
        if (self.count as usize) < KEPT {
            return;
        }
        if let Some(middle) = self.middle(KEPT / 10) {
            let moved = middle
                .iter()
                .zip(self.learned)
                .zip(self.cycle)
                .any(|((middle, learned), cycle)| {
                    size(within(middle - learned, cycle)) > limit(MOVED, cycle, MOVED_MOST)
                });
            if moved {
                self.learned = middle;
            }
        }
    }
}

/// Takes the home whose `at` is in `home`, and sets `action` and `off`. Returns 0, or -1 for a null or
/// misaligned pointer, or a number that can't be.
///
/// # Safety
/// `home` is null or valid, and nothing else uses it during the call.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_exact_home(home: *mut ExactHome) -> i32 {
    if home.is_null() || !home.is_aligned() {
        return -1;
    }
    // SAFETY: checked non-null and aligned, and the caller gives a valid struct of its own.
    let home = unsafe { &mut *home };
    if !home.valid() {
        return -1;
    }
    home.home();
    0
}

#[cfg(test)]
mod tests;
