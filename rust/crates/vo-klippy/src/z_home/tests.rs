use super::*;

fn started() -> Check {
    Check {
        action: START,
        zero: 0,
        lifts: 0,
        count: 0,
        failed: 0,
        lift: 0.0,
        heights: [0.0; TOUCHES],
        text: [0; 320],
    }
}

fn text(check: &Check) -> &str {
    core::ffi::CStr::from_bytes_until_nul(&check.text)
        .unwrap()
        .to_str()
        .unwrap()
}

/// A home whose touches end where `touch` says for the height each starts from. What it did, and the height of Z 0.
fn home(mut touch: impl FnMut(f64) -> f64) -> (Vec<String>, Result<f64, String>) {
    let (mut check, mut at, mut contact, mut did) = (started(), 20.0, f64::NAN, Vec::new());
    for _ in 0..100 {
        // SAFETY: the struct is valid.
        assert_eq!(unsafe { vo_zh_next(&mut check, contact) }, 0);
        if check.lifts != 0 {
            assert!(
                check.lift >= contact + LIFT - SPREAD,
                "lifted to {} from {contact}",
                check.lift
            );
            at = check.lift;
        }
        match check.action {
            DONE => return (did, Ok(contact)),
            FAILED => return (did, Err(text(&check).to_owned())),
            action => {
                let zero = if check.zero != 0 { "zero, " } else { "" };
                let name = if action == LAST { "last" } else { "touch" };
                did.push(format!("{zero}{name}"));
            }
        }
        contact = touch(at);
        at = contact;
    }
    panic!("it never ended");
}

fn home_at(heights: &[f64]) -> (Vec<String>, Result<f64, String>) {
    let mut heights = heights.iter().copied();
    home(|_| heights.next().expect("more touches than heights"))
}

const CHECK: [&str; 3] = ["touch", "touch", "last"];
const AGAIN: [&str; 3] = ["zero, touch", "zero, touch", "zero, last"];

#[test]
fn touches_that_agree_set_z() {
    assert_eq!(
        home_at(&[10.1, 10.12, 10.11]),
        (CHECK.map(String::from).to_vec(), Ok(10.11))
    );
}

#[test]
fn a_touch_the_others_contradict_never_sets_z() {
    for (heights, touches) in [
        // The heights a Max 4's home had in the harness with the load cell drifting, and one pressed deeper
        (vec![10.020, 10.023, 10.762], 3),
        (vec![10.020, 10.020, 9.980], 3),
        // Within the limit of one of the others only
        (vec![10.000, 10.020, 10.040], 3),
        // The checking touches, without a last one
        (vec![20.0, 21.5], 2),
        (vec![10.0, 9.96], 2),
    ] {
        let expected: Vec<_> = CHECK[..touches]
            .iter()
            .chain(&AGAIN)
            .map(|&each| each.to_owned())
            .collect();
        let good = [10.01, 10.012, 10.011];
        assert_eq!(
            home_at(&[&heights[..], &good].concat()),
            (expected, Ok(10.011)),
            "{heights:?}"
        );
    }
}

#[test]
fn touches_that_never_agree_end_the_home() {
    let (did, error) = home_at(&[10.0, 10.2].repeat(CHECKS as usize));
    assert!(did.iter().all(|each| !each.contains("last")));
    let error = error.unwrap_err();
    assert!(
        error.contains("disagreed by more than 0.03 mm 10 times in a row, the last by 0.200 mm. Check"),
        "{error}"
    );
    assert!(error.ends_with("then home again."), "{error}");

    let (did, error) = home_at(&[10.0, 10.0, 10.2].repeat(CHECKS as usize));
    assert_eq!(did, [&CHECK[..], &AGAIN.repeat(9)].concat());
    assert!(error.is_err());
}

#[test]
fn touches_that_end_as_far_into_each_move_end_the_home() {
    // A rest that passes the threshold in the time of a move of any length. Before the first new zero a touch ends as
    // it starts.
    for tenths in 0..40 {
        let way = f64::from(tenths) / 10.0;
        let mut touches = 0;
        let (_, error) = home(|start| {
            touches += 1;
            if touches < 3 {
                start
            } else {
                start - way
            }
        });
        assert!(error.is_err(), "a way of {way} mm homed");
    }
}

#[test]
fn each_check_is_logged() {
    let mut check = started();
    let mut said = Vec::new();
    for height in [0.0, 10.02, 10.0227, 10.7498, 10.0, 10.0, 10.0] {
        // SAFETY: the struct is valid.
        assert_eq!(unsafe { vo_zh_next(&mut check, height) }, 0);
        said.push(text(&check).to_owned());
    }
    assert_eq!(
        said[3],
        "Z homing touches at 10.0200, 10.0227, 10.7498 mm, 0.7298 mm apart"
    );
    assert_eq!(
        said[6],
        "Z homing touches at 10.0000, 10.0000, 10.0000 mm, 0.0000 mm apart"
    );
    assert!([0, 1, 2, 4, 5].iter().all(|&place| said[place].is_empty()));
}

#[test]
fn a_bad_call_is_an_error() {
    let mut check = started();
    // SAFETY: null is allowed, and the struct is valid.
    unsafe {
        assert_eq!(vo_zh_next(core::ptr::null_mut(), 0.0), -1);
        assert_eq!(vo_zh_next(&mut check, f64::NAN), 0);
        for height in [f64::NAN, f64::INFINITY] {
            assert_eq!(vo_zh_next(&mut check, height), -1);
        }
        for action in [DONE, FAILED, 9, -1] {
            check.action = action;
            assert_eq!(vo_zh_next(&mut check, 1.0), -1);
        }
        check.action = TOUCH;
        check.count = 7;
        assert_eq!(vo_zh_next(&mut check, 1.0), -1);
    }
}
