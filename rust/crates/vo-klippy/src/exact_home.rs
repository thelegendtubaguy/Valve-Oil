//! How far off an X/Y home was, from where the motors stand.
//!
//! A home ends where the mainboard or the driver notices the stall, which is up to 0.1 mm early or late. The rotor
//! can't stand just anywhere, though. It follows the coils, whose angle repeats every electrical cycle, 0.78 mm of
//! belt. So Klipper's position for a motor less the motor's place in its cycle comes out the same after every home that
//! was right, and differs by what another was off.
//!
//! The Max 4's drivers let a motor slip against the frame, and its homes differ by a cycle and more. Its encoders
//! know a motor's place in the whole turn, 39 mm of belt. Nothing that far off is a home, so what counts as near there is
//! never more than the `_MOST` of each limit.
//!
//! A driver counts its encoder from where it was switched on, less the coils' angle, so a power cut moves every place by
//! some whole cycles, which `whole` has. The first home after one takes the nearest, and in 98 homes of a Max 4 that was
//! right in 83 %, and the first five together in 97 %. Otherwise Y is a cycle off. The homes of a print agree all the
//! same, since `whole` changes only while none runs.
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
const MOVED_MOST: f64 = 0.6;
/// The homes since a power cut it takes to say that `whole` is another, and to leave it at that.
const SAY: usize = 3;
const SETTLE: usize = 5;
/// `since` once `whole` is settled. A few odd homes in a row say nothing any more.
pub const SETTLED: u32 = 1000;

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
    /// Each motor's electrical cycle, in mm of its belt.
    pub cycle: [f64; MOTORS],
    /// What its place is known over. The same, or its turn with an encoder.
    pub turn: [f64; MOTORS],
    /// After this home, Klipper's position for each motor less the motor's place in its turn, mm.
    pub at: [f64; MOTORS],
    /// What `at` should be, once `known` isn't 0.
    pub learned: [f64; MOTORS],
    /// The last homes' `at` less `whole`, the oldest first.
    pub seen: [[f64; MOTORS]; KEPT],
    /// The cycles the last power cut moved each place by.
    pub whole: [i32; MOTORS],
    /// The homes since then, or `SETTLED`. 0 makes this home find `whole`.
    pub since: u32,
    /// Not 0 while a print runs, which `whole` mustn't change in.
    pub held: u32,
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
            && self
                .turn
                .iter()
                .zip(self.cycle)
                .all(|(turn, cycle)| *turn >= cycle && *turn < 1000.0)
            && self.whole.iter().all(|whole| (-1000..=1000).contains(whole))
            && numbers(&self.at)
            && numbers(&self.learned)
            && self.count as usize <= KEPT
            && self.seen.iter().take(self.count as usize).all(|home| numbers(home))
    }

    /// The middle of the kept homes for each motor, and whether all but `odd` of them are alike.
    fn middle(&self, odd: usize) -> Option<[f64; MOTORS]> {
        let homes = || self.seen.iter().take(self.count as usize);
        let mut middle = *homes().next()?;
        for (motor, (middle, turn)) in middle.iter_mut().zip(self.turn).enumerate() {
            let values = || homes().filter_map(|home| home.get(motor).copied());
            let away = |from: f64| values().map(move |value| within(value - from, turn));
            // From the home most others are near to, since one far away would be counted from the wrong side
            let near = |from: f64| away(from).filter(|away| size(*away) <= limit(ALIKE, turn, ALIKE_MOST));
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
            *middle = within(from, turn);
        }
        Some(middle)
    }

    /// This home's `at` without the cycles of the last power cut.
    fn here(&self) -> [f64; MOTORS] {
        let mut here = self.at;
        for ((here, whole), cycle) in here.iter_mut().zip(self.whole).zip(self.cycle) {
            *here -= f64::from(whole) * cycle;
        }
        here
    }

    fn off_by(&self, at: &[f64; MOTORS]) -> [f64; MOTORS] {
        let mut off = [0.0; MOTORS];
        for (((off, at), learned), turn) in off.iter_mut().zip(at).zip(self.learned).zip(self.turn) {
            *off = within(at - learned, turn);
        }
        off
    }

    /// The whole cycles homes off by `sums` and `differences` of the two motors are off. X is half the sum, and comes out
    /// within 0.2 mm. So the sum says how many cycles the two are off together, and the rest is Y's.
    fn cycles(&self, sum: f64, difference: f64) -> [i32; MOTORS] {
        let round = |value: f64| (value + if value < 0.0 { -0.5 } else { 0.5 }) as i32;
        let cycle = self.cycle[0];
        let together = round(sum / cycle);
        let apart = 2 * round((difference / cycle - f64::from(together)) / 2.0) + together;
        [(together + apart) / 2, (together - apart) / 2]
    }

    fn turned(&mut self, by: [i32; MOTORS], homes: usize) {
        let count = self.count as usize;
        for (((motor, whole), by), cycle) in self.whole.iter_mut().enumerate().zip(by).zip(self.cycle) {
            *whole += by;
            for home in self.seen.iter_mut().take(count).skip(count.saturating_sub(homes)) {
                if let Some(at) = home.get_mut(motor) {
                    *at -= f64::from(by) * cycle;
                }
            }
        }
    }

    /// Lets the homes since the power cut say whether `whole` is another.
    fn say(&mut self) {
        let homes = self.since.min(self.count) as usize;
        if self.since >= SETTLED || homes < SAY || self.held != 0 {
            return;
        }
        let mut offs = [[0.0; KEPT]; MOTORS];
        for (n, home) in self.seen.iter().take(self.count as usize).rev().take(homes).enumerate() {
            let [a, b] = self.off_by(home);
            for (offs, off) in offs.iter_mut().zip([a + b, a - b]) {
                if let Some(place) = offs.get_mut(n) {
                    *place = off;
                }
            }
        }
        let [sum, difference] = offs.map(|mut offs| {
            let offs = offs.get_mut(..homes).unwrap_or_default();
            offs.sort_unstable_by(f64::total_cmp);
            offs.get(homes / 2).copied().unwrap_or(0.0)
        });
        self.turned(self.cycles(sum, difference), homes);
        if homes >= SETTLE {
            self.since = SETTLED;
        }
    }

    fn encoders(&self) -> bool {
        self.turn
            .iter()
            .zip(self.cycle)
            .all(|(turn, cycle)| *turn > 1.5 * cycle)
    }

    fn keep(&mut self, at: [f64; MOTORS]) {
        if self.count as usize == KEPT {
            self.seen.copy_within(1.., 0);
            self.count -= 1;
        }
        if let Some(place) = self.seen.get_mut(self.count as usize) {
            *place = at;
            self.count += 1;
        }
    }

    fn home(&mut self) {
        self.off = [0.0; MOTORS];
        let encoders = self.encoders();
        if encoders && self.since == 0 {
            if self.known == 0 {
                // From before the power cut, and nothing to tell by how much it moved them
                self.count = 0;
                self.whole = [0; MOTORS];
            } else {
                let [a, b] = self.off_by(&self.here());
                self.turned(self.cycles(a + b, a - b), 0);
            }
        }
        if encoders && self.known != 0 && !self.is_clear() {
            // Something on the way, or a driver that restarted without a power cut. The next home says.
            self.action = UNCLEAR;
            self.since = 0;
            return;
        }
        self.keep(self.here());
        if self.since < SETTLED {
            self.since += 1;
        }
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
            self.since = SETTLED;
        } else if encoders {
            self.say();
        }
        self.action = if self.is_clear() { RIGHT } else { UNCLEAR };
        self.look_again();
    }

    /// Sets `off`. Whether it's little enough to tell which way.
    fn is_clear(&mut self) -> bool {
        self.off = self.off_by(&self.here());
        let near = |(off, turn): (&f64, f64)| size(*off) <= limit(CLEAR, turn, CLEAR_MOST);
        self.off.iter().zip(self.turn).all(near)
    }

    /// For the homes after this one.
    fn look_again(&mut self) {
        if (self.count as usize) < KEPT {
            return;
        }
        if let Some(middle) = self.middle(KEPT / 10) {
            if self.encoders() {
                // The homes that settled `whole` were odd, or a driver restarted without a power cut
                let [a, b] = self.off_by(&middle);
                let by = self.cycles(a + b, a - b);
                if by != [0; MOTORS] {
                    if self.held == 0 {
                        self.turned(by, KEPT);
                    }
                    return;
                }
            }
            let moved = middle
                .iter()
                .zip(self.learned)
                .zip(self.turn)
                .any(|((middle, learned), turn)| size(within(middle - learned, turn)) > limit(MOVED, turn, MOVED_MOST));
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
