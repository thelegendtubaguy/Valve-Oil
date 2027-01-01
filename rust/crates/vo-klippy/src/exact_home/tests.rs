use super::*;
use crate::tests::Rng;

const CYCLE: f64 = 0.78;

fn new() -> ExactHome {
    ExactHome {
        cycle: [CYCLE; 2],
        at: [0.0; 2],
        learned: [0.0; 2],
        seen: [[0.0; 2]; KEPT],
        known: 0,
        count: 0,
        action: -1,
        off: [0.0; 2],
    }
}

/// A home `off` by this much on each motor, with the motors standing at `place` after a right one.
fn home(state: &mut ExactHome, place: [f64; 2], off: [f64; 2], turns: f64) -> i32 {
    state.at = [place[0] + off[0] + turns * CYCLE, place[1] + off[1] - turns * CYCLE];
    // SAFETY: the struct is valid.
    assert_eq!(unsafe { vo_exact_home(state) }, 0);
    state.action
}

#[test]
fn homes_land_on_one_spot_once_it_is_learned() {
    let mut rng = Rng(7);
    for _ in 0..200 {
        let place = [3.0 * rng.within(1.0), 3.0 * rng.within(1.0)];
        let mut state = new();
        let mut spots: Vec<[f64; 2]> = Vec::new();
        for n in 0..60 {
            // A Plus 5's motors were off by 0.08 mm as a rule, and by 0.17 at most, in 22 homes
            let mut off = || 0.17 * (rng.within(1.0) + rng.within(1.0) + rng.within(1.0)) / 3.0;
            let off = [off(), off()];
            let action = home(&mut state, place, off, f64::from(n % 7 - 3));
            if n < 4 {
                assert_eq!((action, state.off), (LEARNING, [0.0; 2]));
                continue;
            }
            assert_eq!(action, RIGHT);
            spots.push([off[0] - state.off[0], off[1] - state.off[1]]);
        }
        for spot in &spots {
            for motor in 0..2 {
                assert!(size(spot[motor] - spots[0][motor]) < 1e-9, "{spots:?}");
                assert!(size(spot[motor]) < 0.17);
            }
        }
    }
}

#[test]
fn a_home_that_could_be_off_either_way_is_left_as_it_is() {
    let mut state = new();
    for _ in 0..5 {
        home(&mut state, [0.1, -0.2], [0.0; 2], 0.0);
    }
    assert_eq!(home(&mut state, [0.1, -0.2], [0.23, 0.0], 1.0), RIGHT);
    assert!(size(state.off[0] - 0.23) < 1e-9 && size(state.off[1]) < 1e-9);
    for off in [[0.25, 0.0], [0.0, -0.3], [0.38, 0.38]] {
        assert_eq!(home(&mut state, [0.1, -0.2], off, 0.0), UNCLEAR);
    }
}

#[test]
fn homes_that_differ_teach_nothing_until_most_agree() {
    let mut state = new();
    for off in [0.0, 0.39, 0.1, -0.25, 0.3] {
        assert_eq!(home(&mut state, [0.0; 2], [off, 0.0], 0.0), LEARNING);
    }
    let first = (0..40).position(|_| home(&mut state, [0.0; 2], [0.0; 2], 0.0) == RIGHT);
    assert!(first.is_some_and(|homes| homes > 10), "{first:?}");
    assert!(size(state.learned[0]) < 0.05);
}

#[test]
fn an_encoder_puts_homes_a_cycle_apart_on_one_spot() {
    let mut rng = Rng(11);
    for _ in 0..200 {
        let place = [19.0 * rng.within(1.0), 19.0 * rng.within(1.0)];
        let mut state = new();
        state.cycle = [39.0; 2];
        let mut spots: Vec<[f64; 2]> = Vec::new();
        for n in 0..60 {
            // A Max 4's homes were up to 0.45 mm apart on each motor, in 6 homes
            let off = [0.4 * rng.within(1.0), 0.4 * rng.within(1.0)];
            let action = home(&mut state, place, off, 0.0);
            assert_eq!(action, if n < 4 { LEARNING } else { RIGHT });
            if n >= 4 {
                spots.push([off[0] - state.off[0], off[1] - state.off[1]]);
            }
        }
        for spot in &spots {
            for motor in 0..2 {
                assert!(size(spot[motor] - spots[0][motor]) < 1e-9, "{spots:?}");
            }
        }
        // Against something on the way
        assert_eq!(home(&mut state, place, [1.9, 0.0], 0.0), UNCLEAR);
    }
}

#[test]
fn one_odd_home_moves_nothing_and_new_belts_do() {
    let mut state = new();
    for _ in 0..30 {
        home(&mut state, [0.2, 0.2], [0.0; 2], 0.0);
    }
    let learned = state.learned;
    home(&mut state, [0.2, 0.2], [0.35, 0.35], 0.0);
    for _ in 0..30 {
        assert_eq!(home(&mut state, [0.2, 0.2], [0.01, -0.01], 0.0), RIGHT);
    }
    assert_eq!(state.learned, learned);
    // Tightened by a third of a cycle
    let homes = (0..40)
        .take_while(|_| home(&mut state, [0.46, 0.46], [0.0; 2], 0.0) == UNCLEAR)
        .count();
    assert!((15..=20).contains(&homes), "{homes}");
    assert!(size(within(state.learned[0] - 0.46, CYCLE)) < 0.03);
}

#[test]
fn what_cannot_be_is_refused() {
    // SAFETY: null, or a valid struct.
    unsafe {
        assert_eq!(vo_exact_home(core::ptr::null_mut()), -1);
        for change in [
            (|state: &mut ExactHome| state.cycle[1] = 0.0) as fn(&mut ExactHome),
            |state| state.cycle[0] = f64::NAN,
            |state| state.at[0] = f64::INFINITY,
            |state| state.learned[1] = f64::NAN,
            |state| state.count = KEPT as u32 + 1,
            |state| {
                state.count = 1;
                state.seen[0][0] = 1e9;
            },
        ] {
            let mut state = new();
            change(&mut state);
            assert_eq!(vo_exact_home(&mut state), -1);
        }
    }
}
