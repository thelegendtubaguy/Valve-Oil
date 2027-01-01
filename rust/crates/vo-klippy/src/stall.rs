//! The Smart 5's X, Y and Z motors, whose coils its mainboard drives itself, and homing by their stall.
//!
//! The mainboard has no highest current and shuts itself down over numbers it can't use, so everything it is told is
//! checked here first. While an axis homes, it watches for the motor to stall and stops it. What it then says about the
//! touch is checked here as well, so a trigger that can't be true fails the home instead of placing the toolhead.

use core::ffi::{c_char, CStr};

/// The currents a motor takes, A. The least is the mainboard's, and the most is what QIDI's Klipper allows.
const LEAST_CURRENT: f64 = 0.1;
const MOST_CURRENT: f64 = 2.0625;
/// What QIDI's stall detector takes for a stall is a motor voltage, squared, over this, V². Stock is 13. printer.cfg may
/// have from the least to the most.
const LEAST_THRESHOLD: f64 = 0.001;
const MOST_THRESHOLD: f64 = 1000.0;
/// What the mainboard gets is within these. A motor at rest has up to 2.5 on a home's current, and would stall before it
/// turns. From about 20 on, a motor can slip more than once before it reaches it, and over 898 it can't.
const LEAST_SAFE_THRESHOLD: f64 = 8.0;
const MOST_SAFE_THRESHOLD: f64 = 25.0;
/// The mainboard drives four motors. The last one is spare.
const MOTORS: i32 = 4;
/// From this one on, Z's first, the mainboard starts a motor on 0.9 A whatever `config_cuc` says.
const OWN_CURRENT: i32 = 2;
const MICROSTEPS: [i32; 3] = [16, 32, 64];
/// A touch this short ends before the motor can have got anywhere, seconds. That's right once, when the toolhead stands
/// at the end already. The one after it starts from further off.
const SHORT: f64 = 0.02;
/// How far Klipper's idea of the mainboard's clock may be behind it, seconds.
const AHEAD: f64 = 0.01;

/// What QIDI's module takes off the time between two looks at the motor, in the mainboard's clock. The mainboard looks
/// every 2 ms whatever it's told, or 0.1 ms with Valve Oil's firmware, unless that is 0.
const LOOK_SOONER: u64 = 2000;

/// Klipper's reasons for the end of a move that waits for a trigger (mcu.py).
const REASON_HIT: i32 = 1;
const REASON_COMMS: i32 = 4;

pub const VO_CUC_ERR_CALL: i32 = -1;
pub const VO_CUC_ERR_MOTOR: i32 = -2;
pub const VO_CUC_ERR_CURRENT: i32 = -3;
pub const VO_CUC_ERR_THRESHOLD: i32 = -4;
pub const VO_CUC_ERR_MICROSTEPS: i32 = -5;
pub const VO_CUC_ERR_GAIN: i32 = -6;
pub const VO_CUC_ERR_COMMS: i32 = -7;
pub const VO_CUC_ERR_WATCHING: i32 = -8;
pub const VO_CUC_ERR_CLOCK: i32 = -9;
pub const VO_CUC_ERR_AGAIN: i32 = -10;

/// printer.cfg's options for a motor, `struct vo_cuc_options`.
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct Options {
    pub motor: i32,
    pub microsteps: i32,
    pub current: f64,
    pub threshold: f64,
    /// The mainboard firmware doesn't use them.
    pub gains: [f64; 6],
}

/// The same as the mainboard takes it, `struct vo_cuc_numbers`.
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Numbers {
    pub motor: u32,
    pub microsteps: u32,
    /// Hundredths of an ampere, as `config_cuc` takes it.
    pub current: u32,
    /// Milliamperes to set again when Klipper restarts and the mainboard doesn't, which a home cut short left on the
    /// home's current. 0 for a motor whose current the mainboard picks itself.
    pub after_restart: u32,
    pub threshold: u32,
    pub gains: [u32; 6],
}

/// A motor's touches so far, `struct vo_cuc_touches`. Zeros to begin with.
#[repr(C)]
#[derive(Clone, Copy, Debug, Default)]
pub struct Touches {
    /// The last one ended at once.
    pub short: u32,
}

/// How a touch ended, `struct vo_cuc_touch`, in the mainboard's clock.
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct Touch {
    /// Klipper's reason for the end of the move.
    pub reason: i32,
    /// What the mainboard says: whether it still watches, and when the motor stalled.
    pub watching: i32,
    pub clock: u32,
    /// When the touch began, and now.
    pub began: u64,
    pub now: u64,
    pub frequency: f64,
}

/// A value in thousandths, as the mainboard takes most of them. Never for one that isn't a number.
fn thousandths(value: f64) -> u32 {
    (value * 1000.0 + 0.5) as u32
}

fn milliamperes(amperes: f64) -> Result<u32, i32> {
    if !(LEAST_CURRENT..=MOST_CURRENT).contains(&amperes) {
        return Err(VO_CUC_ERR_CURRENT);
    }
    Ok(thousandths(amperes).min((MOST_CURRENT * 1000.0) as u32))
}

fn threshold(volts_squared: f64) -> Result<u32, i32> {
    if !(LEAST_THRESHOLD..=MOST_THRESHOLD).contains(&volts_squared) {
        return Err(VO_CUC_ERR_THRESHOLD);
    }
    Ok(thousandths(
        volts_squared.clamp(LEAST_SAFE_THRESHOLD, MOST_SAFE_THRESHOLD),
    ))
}

fn numbers(options: &Options) -> Result<Numbers, i32> {
    if !(0..MOTORS).contains(&options.motor) {
        return Err(VO_CUC_ERR_MOTOR);
    }
    if !MICROSTEPS.contains(&options.microsteps) {
        return Err(VO_CUC_ERR_MICROSTEPS);
    }
    if options.gains.iter().any(|gain| !(0.0..=1000.0).contains(gain)) {
        return Err(VO_CUC_ERR_GAIN);
    }
    let milliamperes = milliamperes(options.current)?;
    Ok(Numbers {
        motor: options.motor as u32,
        microsteps: options.microsteps as u32,
        current: milliamperes / 10,
        after_restart: if options.motor < OWN_CURRENT { milliamperes } else { 0 },
        threshold: threshold(options.threshold)?,
        gains: options.gains.map(thousandths),
    })
}

/// The clock a touch ended at, None without a trigger.
fn ended(touches: &mut Touches, touch: &Touch) -> Result<Option<u64>, i32> {
    if touch.reason >= REASON_COMMS {
        return Err(VO_CUC_ERR_COMMS);
    }
    if touch.reason != REASON_HIT {
        touches.short = 0;
        return Ok(None);
    }
    if touch.watching != 0 {
        return Err(VO_CUC_ERR_WATCHING);
    }
    // The last time the mainboard's clock had these 32 bits
    let latest = touch.now.saturating_add((AHEAD * touch.frequency) as u64);
    let back = (latest as u32).wrapping_sub(touch.clock);
    let Some(clock) = latest
        .checked_sub(u64::from(back))
        .filter(|clock| *clock >= touch.began)
    else {
        return Err(VO_CUC_ERR_CLOCK);
    };
    let short = (clock - touch.began) as f64 <= SHORT * touch.frequency;
    if short && touches.short != 0 {
        touches.short = 0;
        return Err(VO_CUC_ERR_AGAIN);
    }
    touches.short = u32::from(short);
    Ok(Some(clock))
}

/// # Safety
/// `into` is null or writable.
unsafe fn give<T>(result: Result<T, i32>, into: *mut T) -> i32 {
    match result {
        Err(code) => code,
        Ok(_) if into.is_null() => VO_CUC_ERR_CALL,
        Ok(value) => {
            // SAFETY: as the caller says.
            unsafe { into.write(value) };
            0
        }
    }
}

/// What the mainboard is told of a motor as Klipper starts. 0 or an error.
///
/// # Safety
/// `options` is null or readable, and `into` null or writable.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_cuc_numbers(options: *const Options, into: *mut Numbers) -> i32 {
    // SAFETY: as the caller says.
    unsafe { options.as_ref() }.map_or(VO_CUC_ERR_CALL, |options| {
        // SAFETY: as the caller says.
        unsafe { give(numbers(options), into) }
    })
}

/// A current in A as milliamperes. 0 or an error.
///
/// # Safety
/// `into` is null or writable.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_cuc_current(amperes: f64, into: *mut u32) -> i32 {
    // SAFETY: as the caller says.
    unsafe { give(milliamperes(amperes), into) }
}

/// How long the mainboard is told to wait between two looks at the motor of a touch that begins at clock `began`, when
/// Klipper would look again at `again`. Never 0, which ends the looking.
#[unsafe(no_mangle)]
pub extern "C" fn vo_cuc_look(began: u64, again: u64) -> u32 {
    let ticks = again.saturating_sub(began).saturating_sub(LOOK_SOONER);
    u32::try_from(ticks.max(1)).unwrap_or(u32::MAX)
}

/// What a touch's end means. 1 with the clock of the trigger, 0 without one, or an error that fails the home.
///
/// # Safety
/// `touches` is null or from the last call for this motor, zeros for the first. `touch` is null or readable, and `clock`
/// null or writable.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_cuc_ended(touches: *mut Touches, touch: *const Touch, clock: *mut u64) -> i32 {
    // SAFETY: as the caller says.
    let (Some(touches), Some(touch), Some(into)) = (unsafe { (touches.as_mut(), touch.as_ref(), clock.as_mut()) })
    else {
        return VO_CUC_ERR_CALL;
    };
    match ended(touches, touch) {
        Ok(Some(clock)) => {
            *into = clock;
            1
        }
        Ok(None) => 0,
        Err(code) => code,
    }
}

/// What an error of these functions means, a C string that is never freed.
#[unsafe(no_mangle)]
pub extern "C" fn vo_cuc_message(code: i32) -> *const c_char {
    let text: &CStr = match code {
        VO_CUC_ERR_MOTOR => c"mt is the mainboard's number for the motor, 0 to 3",
        VO_CUC_ERR_CURRENT => c"a motor's current is from 0.1 to 2.0625 A",
        VO_CUC_ERR_THRESHOLD => c"the stall threshold is from 0.001 to 1000",
        VO_CUC_ERR_MICROSTEPS => c"microestep is 16, 32 or 64",
        VO_CUC_ERR_GAIN => c"a gain is from 0 to 1000",
        VO_CUC_ERR_COMMS => c"Communication timeout during homing",
        VO_CUC_ERR_WATCHING => c"the mainboard stopped the motor without having seen it stall",
        VO_CUC_ERR_CLOCK => c"the mainboard says the motor stalled at a time outside of this touch",
        VO_CUC_ERR_AGAIN => {
            c"the motor looked stalled twice in a row as soon as it began to move, so homing stopped. Check that the \
              toolhead moves freely and that the motor's cable is in, then home again"
        }
        _ => c"vo_klippy.so was called wrongly",
    };
    text.as_ptr()
}

#[cfg(test)]
mod tests;
