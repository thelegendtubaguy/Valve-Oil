use super::*;

const STOCK: Options = Options {
    motor: 1,
    microsteps: 32,
    current: 1.6,
    threshold: 13.0,
    gains: [20.0, 2.0, 0.0, 20.0, 2.0, 0.0],
};
const MHZ: u64 = 1_000_000;

fn touch(reason: i32, began: u64, ended: u64, now: u64) -> Touch {
    Touch {
        reason,
        watching: 0,
        clock: ended as u32,
        began,
        now,
        frequency: 600e6,
    }
}

#[test]
fn stock_numbers_are_what_qidis_module_sends() {
    let stock = numbers(&STOCK).expect("stock");
    assert_eq!((stock.motor, stock.microsteps, stock.current), (1, 32, 160));
    assert_eq!((stock.after_restart, stock.threshold), (1600, 13000));
    assert_eq!(
        numbers(&Options { motor: 2, ..STOCK }).map(|z| (z.current, z.after_restart)),
        Ok((160, 0))
    );
    assert_eq!(stock.gains, [20000, 2000, 0, 20000, 2000, 0]);
}

#[test]
fn no_current_outside_the_range_gets_through() {
    for (amperes, sent) in [
        (0.1, 100),
        (0.45, 450),
        (0.5, 500),
        (1.6, 1600),
        (2.0, 2000),
        (2.0625, 2062),
    ] {
        assert_eq!(milliamperes(amperes), Ok(sent));
        let options = Options {
            current: amperes,
            ..STOCK
        };
        assert_eq!(numbers(&options).map(|numbers| numbers.current), Ok(sent / 10));
    }
    for amperes in [
        0.0,
        -0.0,
        0.05,
        0.0999,
        -1.6,
        2.0626,
        2.1,
        20.0,
        1e300,
        f64::INFINITY,
        f64::NEG_INFINITY,
        f64::NAN,
    ] {
        assert_eq!(milliamperes(amperes), Err(VO_CUC_ERR_CURRENT));
        assert_eq!(
            numbers(&Options {
                current: amperes,
                ..STOCK
            }),
            Err(VO_CUC_ERR_CURRENT)
        );
    }
}

#[test]
fn what_would_shut_the_mainboard_down_is_refused() {
    for motor in [-1, 4, 256, i32::MAX, i32::MIN] {
        assert_eq!(numbers(&Options { motor, ..STOCK }), Err(VO_CUC_ERR_MOTOR));
    }
    for microsteps in [0, 8, 31, 128, 256, 288, -32] {
        assert_eq!(numbers(&Options { microsteps, ..STOCK }), Err(VO_CUC_ERR_MICROSTEPS));
    }
    for volts in [0.0, 0.0009, -13.0, 1000.1, 5e6, f64::NAN, f64::INFINITY] {
        assert_eq!(threshold(volts), Err(VO_CUC_ERR_THRESHOLD));
        assert_eq!(
            numbers(&Options {
                threshold: volts,
                ..STOCK
            }),
            Err(VO_CUC_ERR_THRESHOLD)
        );
    }
    // A threshold that can't tell a stall is brought to one that can, and Klipper starts.
    for (volts, sent) in [
        (0.001, 8000),
        (8.0, 8000),
        (13.0, 13000),
        (25.0, 25000),
        (1000.0, 25000),
    ] {
        assert_eq!(threshold(volts), Ok(sent));
    }
    for gain in [-0.1, 1001.0, f64::NAN] {
        let mut gains = STOCK.gains;
        gains[5] = gain;
        assert_eq!(numbers(&Options { gains, ..STOCK }), Err(VO_CUC_ERR_GAIN));
    }
}

#[test]
fn the_mainboard_never_stops_looking() {
    assert_eq!(vo_cuc_look(600_000_000, 600_073_125), 71125);
    for again in [0, 600_000_000, 600_001_999, 600_002_000] {
        assert_eq!(vo_cuc_look(600_000_000, again), 1);
    }
    assert_eq!(vo_cuc_look(0, u64::MAX), u32::MAX);
}

#[test]
fn a_trigger_counts_only_when_the_mainboards_account_fits() {
    let mut touches = Touches::default();
    let began = 7 * (1 << 32) - 100 * MHZ;
    // Across the 32-bit clock's turn
    for ended_at in [began + 20 * MHZ, 7 * (1 << 32), began + 2000 * MHZ] {
        let found = ended(&mut touches, &touch(1, began, ended_at, ended_at + MHZ));
        assert_eq!(found, Ok(Some(ended_at)));
    }
    let good = touch(1, began, began + 600 * MHZ, began + 601 * MHZ);
    assert_eq!(
        ended(&mut touches, &Touch { watching: 1, ..good }),
        Err(VO_CUC_ERR_WATCHING)
    );
    // Before the touch, in the future, and a clock that was never set
    for clock in [began - 1, began + 608 * MHZ] {
        let clock = clock as u32;
        assert_eq!(ended(&mut touches, &Touch { clock, ..good }), Err(VO_CUC_ERR_CLOCK));
    }
    let early = Touch {
        clock: 0,
        ..touch(1, 10 * MHZ, 20 * MHZ, 30 * MHZ)
    };
    assert_eq!(ended(&mut touches, &early), Err(VO_CUC_ERR_CLOCK));
    for (reason, end) in [
        (2, Ok(None)),
        (3, Ok(None)),
        (4, Err(VO_CUC_ERR_COMMS)),
        (5, Err(VO_CUC_ERR_COMMS)),
    ] {
        assert_eq!(ended(&mut touches, &Touch { reason, ..good }), end);
    }
}

#[test]
fn two_touches_in_a_row_that_end_at_once_fail_the_home() {
    let mut touches = Touches::default();
    let at_once = touch(1, 1000 * MHZ, 1001 * MHZ, 1010 * MHZ);
    let far = touch(1, 1000 * MHZ, 1600 * MHZ, 1610 * MHZ);
    // From the end itself, and then the second touch of each home
    for _ in 0..3 {
        assert!(ended(&mut touches, &at_once).is_ok());
        assert!(ended(&mut touches, &far).is_ok());
    }
    assert!(ended(&mut touches, &at_once).is_ok());
    assert_eq!(ended(&mut touches, &at_once), Err(VO_CUC_ERR_AGAIN));
    // The next home may start at the end again
    assert!(ended(&mut touches, &at_once).is_ok());
    // A touch without a trigger is no touch that ended at once
    assert_eq!(ended(&mut touches, &Touch { reason: 3, ..far }), Ok(None));
    assert!(ended(&mut touches, &at_once).is_ok());
}

#[test]
fn null_pointers_and_texts() {
    let mut number = 0;
    // SAFETY: null or writable, as each function takes them.
    unsafe {
        assert_eq!(vo_cuc_current(1.0, core::ptr::null_mut()), VO_CUC_ERR_CALL);
        assert_eq!(vo_cuc_current(1.0, &mut number), 0);
        assert_eq!(number, 1000);
        assert_eq!(vo_cuc_current(3.0, &mut number), VO_CUC_ERR_CURRENT);
        assert_eq!(number, 1000, "left alone");
        assert_eq!(
            vo_cuc_numbers(core::ptr::null(), core::ptr::null_mut()),
            VO_CUC_ERR_CALL
        );
        let nothing = core::ptr::null_mut();
        assert_eq!(
            vo_cuc_ended(nothing, core::ptr::null(), core::ptr::null_mut()),
            VO_CUC_ERR_CALL
        );
    }
    for code in -11..1 {
        // SAFETY: a C string that is never freed.
        assert!(!unsafe { CStr::from_ptr(vo_cuc_message(code)) }.is_empty());
    }
}
