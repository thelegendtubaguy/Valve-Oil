//! What a QIDI Box slot's two lights show for the slot's saved state, as QIDI's compiled module did
//! (`installer/tests/gcode_flow/test_box_modules.py` compares them). White blinks for an empty slot, is steady for one
//! that is ready, and breathes while the slot's filament moves or feeds the toolhead. Red is steady for a slot that
//! failed, breathes for one that ran out, and blinks for -3, which nothing saves now. Any other state is dark.

use core::slice;

/// A light's brightness, in tenths.
const FULL: u8 = 10;
/// A breath's two halves, each from dark to full, in tenths of a second.
const BREATH: u64 = 20;
/// How long a blink is lit, and how long it takes with the dark after it, in tenths of a second.
const BLINK: (u64, u64) = (5, 20);

/// A slot's white and red light at `tenth`, and how many tenths of a second they stay so, or 0 for as long as the
/// state does.
fn lights(state: i8, tenth: u64) -> ([u8; 2], u64) {
    let breath = {
        let at = tenth % BREATH;
        u8::try_from(at.min(BREATH - at)).unwrap_or(FULL)
    };
    let (blink, blinks) = match tenth % BLINK.1 {
        at if at < BLINK.0 => (FULL, BLINK.0 - at),
        at => (0, BLINK.1 - at),
    };
    match state {
        0 => ([blink, 0], blinks),
        1 => ([FULL, 0], 0),
        2 | 3 => ([breath, 0], 1),
        -1 => ([0, FULL], 0),
        -2 => ([0, breath], 1),
        -3 => ([0, blink], blinks),
        _ => ([0, 0], 0),
    }
}

/// Writes the white and red light of each of `slots` saved states to `levels`, in tenths, at `now` in seconds on
/// Klipper's clock. Returns how many ms until one changes, or `i32::MAX` while none will. Null pointers change nothing.
///
/// # Safety
/// `states` points to `slots` readable values and `levels` to twice as many writable bytes, or they are null.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_box_lights(states: *const i8, slots: u32, now: f64, levels: *mut u8) -> i32 {
    if states.is_null() || levels.is_null() {
        return i32::MAX;
    }
    let count = slots as usize;
    // SAFETY: as the caller says.
    let (states, levels) = unsafe {
        (
            slice::from_raw_parts(states, count),
            slice::from_raw_parts_mut(levels, 2 * count),
        )
    };
    // A float's cast saturates, so a clock that isn't a number is 0.
    let ms = (now.max(0.) * 1000.) as u64;
    let tenth = ms / 100;
    let mut wait = i32::MAX;
    for (&state, level) in states.iter().zip(levels.chunks_exact_mut(2)) {
        let (shown, lasts) = lights(state, tenth);
        level.copy_from_slice(&shown);
        if lasts > 0 {
            wait = wait.min(i32::try_from((tenth + lasts) * 100 - ms).unwrap_or(i32::MAX));
        }
    }
    wait
}

#[cfg(test)]
mod tests {
    use super::*;

    fn shown(states: &[i8], now: f64) -> (Vec<u8>, i32) {
        let mut levels = vec![99; 2 * states.len()];
        // SAFETY: both have the room they're said to have.
        let wait = unsafe { vo_box_lights(states.as_ptr(), states.len() as u32, now, levels.as_mut_ptr()) };
        (levels, wait)
    }

    #[test]
    fn steady_lights_never_change() {
        assert_eq!(shown(&[1, -1], 12.34), (vec![10, 0, 0, 10], i32::MAX));
        assert_eq!(shown(&[4, 16, -4], 12.34), (vec![0; 6], i32::MAX));
    }

    #[test]
    fn an_empty_slot_blinks_white() {
        assert_eq!(shown(&[0], 2.0), (vec![10, 0], 500));
        assert_eq!(shown(&[0], 2.45), (vec![10, 0], 50));
        assert_eq!(shown(&[0], 2.5), (vec![0, 0], 1500));
        assert_eq!(shown(&[0], 3.95), (vec![0, 0], 50));
        assert_eq!(shown(&[-3], 2.45), (vec![0, 10], 50));
    }

    #[test]
    fn a_breath_takes_two_seconds() {
        for (now, level) in [(4.0, 0), (4.3, 3), (5.0, 10), (5.1, 9), (5.9, 1)] {
            assert_eq!(
                shown(&[2, -2, 3], now + 0.001).0,
                [level, 0, 0, level, level, 0],
                "{now}"
            );
        }
        assert_eq!(shown(&[2, 1], 4.0).1, 100);
    }

    #[test]
    fn nothing_to_show() {
        // SAFETY: null pointers are allowed.
        assert_eq!(
            unsafe { vo_box_lights(core::ptr::null(), 4, 0., core::ptr::null_mut()) },
            i32::MAX
        );
        assert_eq!(shown(&[], f64::NAN), (vec![], i32::MAX));
    }
}
