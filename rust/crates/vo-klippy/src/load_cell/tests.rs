//! The load cell's operations against a board's replies, encoded as Klipper encodes them.

use super::*;
use crate::tests::{encode_int, frame_block};
use core::ptr::null_mut;

const FREQUENCY: f64 = 72e6;
/// The ids Valve Oil's toolhead image has given these, some of them negative as Klipper allows.
const SETUP: Setup = Setup {
    frequency: FREQUENCY,
    oid: 0,
    trsync_oid: 1,
    threshold: 80,
    commands: [40, 41, 42, 43, 44, 45, 46, 100],
    prefix_lens: [2, 2, 2, 2, 2, 3],
};

struct Cell {
    state: Vec<u64>,
}

impl Cell {
    fn new() -> Self {
        let mut state = vec![0; vo_lc_bytes().div_ceil(8)];
        // SAFETY: the vector has that many bytes, aligned to 8, and the setup is valid.
        assert_eq!(
            unsafe { vo_lc_init(state.as_mut_ptr().cast(), state.len() * 8, &SETUP) },
            0
        );
        Self { state }
    }

    fn pointer(&mut self) -> *mut c_void {
        self.state.as_mut_ptr().cast()
    }

    /// A whole message block on the serial thread, for the reply it is for.
    fn hear(&mut self, reply: Reply, message: &[u8]) {
        // SAFETY: the state is set up.
        let mailbox = unsafe { vo_lc_mailbox(self.pointer(), reply as u32) };
        let start = [50; 3];
        let block = frame_block(&[&start[..SETUP.prefix_lens[reply as usize] as usize], message].concat());
        // SAFETY: the mailbox and block are valid.
        unsafe { vo_lc_sink(mailbox, 0.0, block.as_ptr(), block.len() as i32) };
    }

    fn next(&mut self, run: &mut Run) -> i32 {
        // SAFETY: the state is set up, and the run is valid.
        unsafe { vo_lc_next(self.pointer(), run) }
    }

    /// What a touch from `start` that ended with `run` and `reason` came to.
    fn touch(&mut self, run: &Run, reason: u32, start: u64, now: u64) -> (i32, u64) {
        assert_eq!(self.run(Op::Arm, start, |_| None).code, 0);
        let mut trigger = 0;
        // SAFETY: the state is set up, and the pointers are valid.
        let result = unsafe { vo_lc_touch(self.pointer(), run, reason, now, &mut trigger) };
        (result, trigger)
    }

    /// Runs an operation, giving each query the reply `answer` has for that try of it. What it sent and waited, its
    /// code, and the run.
    fn run(&mut self, op: Op, clock: u64, mut answer: impl FnMut(u32) -> Option<(Reply, Vec<u8>)>) -> Outcome {
        let mut run = started(op, clock);
        let (mut sent, mut pauses, mut tries) = (Vec::new(), Vec::new(), 0);
        for _ in 0..40 {
            let code = self.next(&mut run);
            if code != 0 || run.action == DONE {
                return Outcome {
                    code,
                    run,
                    sent,
                    pauses,
                };
            }
            match run.action {
                PAUSE => pauses.push(run.pause),
                action => {
                    sent.push(run.data[..run.len as usize].to_vec());
                    if action == SEND_AND_WAIT {
                        tries += 1;
                        if let Some((reply, message)) = answer(tries) {
                            self.hear(reply, &message);
                        }
                    }
                }
            }
        }
        panic!("{op:?} never ended");
    }
}

struct Outcome {
    code: i32,
    run: Run,
    sent: Vec<Vec<u8>>,
    pauses: Vec<f64>,
}

fn started(op: Op, clock: u64) -> Run {
    Run {
        op: op as i32,
        clock,
        action: 0,
        len: 0,
        data: [0; 64],
        pause: 0.0,
        value: 0,
        homing: 0,
        trigger_clock: 0,
        text: [0; 80],
        place: 0,
        asked: 0,
    }
}

fn ints(values: &[u32]) -> Vec<u8> {
    let mut out = Vec::new();
    for &value in values {
        encode_int(&mut out, value);
    }
    out
}

fn reading(counts: i32) -> Vec<u8> {
    let [low, middle, high, _] = counts.to_le_bytes();
    vec![4, low, middle, high, 0]
}

fn message(code: i32) -> &'static str {
    // SAFETY: the library's messages are static and end in a zero.
    unsafe { CStr::from_ptr(vo_lc_message(code)) }.to_str().unwrap()
}

fn text(run: &Run) -> &str {
    CStr::from_bytes_until_nul(&run.text).unwrap().to_str().unwrap()
}

fn configured(_: u32) -> Option<(Reply, Vec<u8>)> {
    Some((Reply::Configured, ints(&[0x3c])))
}

/// A cell whose chip has taken its configuration.
fn ready() -> Cell {
    let mut cell = Cell::new();
    assert_eq!(cell.run(Op::Begin, 0, configured).code, 0);
    cell
}

#[test]
fn a_touch_sends_what_the_board_expects() {
    let mut cell = Cell::new();
    for clock in [
        0,
        1,
        95,
        96,
        0x3000,
        0x1f_ffff,
        0x8000_0000,
        0xfc00_0000,
        0xffff_ffdf,
        u32::MAX,
    ] {
        // The board takes the lowest 32 bits of its clock
        let armed = cell.run(Op::Arm, 7 << 32 | u64::from(clock), |_| None);
        assert_eq!(armed.code, 0);
        assert_eq!(
            armed.sent,
            [ints(&[45, 0, 3600]), ints(&[46, 0, clock, 80, 1, 1, 5, 90])]
        );
    }
    let disarmed = cell.run(Op::Disarm, 0, |_| Some((Reply::HomeState, ints(&[0, 0xf000_1234]))));
    assert_eq!(disarmed.sent, [ints(&[46, 0, 0, 0, 0, 0, 0, 0]), ints(&[100, 0])]);
    assert_eq!(
        (disarmed.code, disarmed.run.homing, disarmed.run.trigger_clock),
        (0, 0, 0xf000_1234)
    );
    assert_eq!(cell.run(Op::Rest, 0, |_| None).sent, [ints(&[45, 0, 0])]);
}

#[test]
fn each_query_returns_its_reply_and_says_it() {
    let mut cell = ready();
    for (counts, millivolts) in [
        (0, "0.000000"),
        (1, "0.000002"),
        (-939_030, "-2.186350"),
        (0x7f_fffe, "19.531248"),
    ] {
        let read = cell.run(Op::Read, 0, |_| Some((Reply::Reading, reading(counts))));
        assert_eq!((read.code, read.run.value), (0, counts));
        assert_eq!(text(&read.run), format!("Load cell: {counts} counts, {millivolts} mV"));
        assert_eq!(read.sent, [ints(&[44, 0, 0, 0])]);
        assert!(read.pauses.is_empty());
    }
    let zero = cell.run(Op::HomeZero, 0, |_| Some((Reply::Zero, reading(-939_030))));
    assert_eq!(
        (zero.code, zero.run.value, text(&zero.run)),
        (0, -939_030, "WEIGHT:CS1237 ZERO:-2.186")
    );
    assert_eq!(zero.sent, [ints(&[42, 0])]);
    // The second query asks for the zero the board kept
    let shown = cell.run(Op::ShowZero, 0, |tries| {
        Some(match tries {
            1 => (Reply::Zero, reading(5)),
            _ => (Reply::KeptZero, reading(-939_030)),
        })
    });
    assert_eq!(text(&shown.run), "Load cell zero: -939030 counts, -2.186350 mV");
    assert_eq!(shown.sent, [ints(&[42, 0]), ints(&[43, 0])]);
    let begun = cell.run(Op::Begin, 0, configured);
    assert_eq!((begun.code, text(&begun.run)), (0, "Load cell configured: 0x3c"));
    assert_eq!(begun.sent, [ints(&[40, 0, 0x3c])]);
    let config = cell.run(Op::ReadConfig, 0, |_| Some((Reply::Config, ints(&[0x0c]))));
    assert_eq!(
        text(&config.run),
        "Load cell configuration: 0x0c, and it should be 0x3c"
    );
    assert_eq!((config.code, config.sent), (0, vec![ints(&[41, 0])]));
}

#[test]
fn a_zero_configures_the_chip_first_until_it_has_taken_it() {
    let mut cell = Cell::new();
    let both = |tries| {
        Some(match tries {
            1 => (Reply::Configured, ints(&[0x3c])),
            _ => (Reply::Zero, reading(3)),
        })
    };
    let refused = cell.run(Op::HomeZero, 0, |_| Some((Reply::Configured, ints(&[0x0c]))));
    assert_eq!((refused.code, refused.sent.len()), (VO_LC_ERR_CONFIG, 1));
    let zero = cell.run(Op::HomeZero, 0, both);
    assert_eq!((zero.code, zero.run.value), (0, 3));
    assert_eq!(zero.sent, [ints(&[40, 0, 0x3c]), ints(&[42, 0])]);
    assert_eq!(
        cell.run(Op::HomeZero, 0, |_| Some((Reply::Zero, reading(3))))
            .sent
            .len(),
        1
    );
    // One that failed since has to be made up for
    assert_eq!(cell.run(Op::Begin, 0, |_| None).code, Reply::Configured.lost());
    assert_eq!(cell.run(Op::HomeZero, 0, both).sent.len(), 2);
}

#[test]
fn a_query_is_asked_again_and_then_given_up() {
    let mut cell = ready();
    let second = cell.run(Op::HomeZero, 0, |tries| (tries == 2).then(|| (Reply::Zero, reading(7))));
    assert_eq!((second.code, second.run.value, second.sent.len()), (0, 7, 2));
    assert_eq!(second.pauses, [0.010]);

    for (op, name) in [
        (Op::HomeZero, "query_cs1237_zero_read"),
        (Op::ShowZero, "query_cs1237_zero_read"),
        (Op::ReadConfig, "query_cs1237_zero_config_read"),
        (Op::Read, "query_cs1237_data"),
        (Op::Disarm, "cs1237_home_state"),
        (Op::Begin, "query_cs1237_begin_read"),
    ] {
        let lost = cell.run(op, 0, |_| None);
        assert_eq!(message(lost.code), format!("Unable to obtain '{name}' response"));
        assert_eq!(lost.pauses, [0.010, 0.020, 0.040, 0.080, 0.160]);
        assert_eq!(lost.sent.len(), 6 + usize::from(op == Op::Disarm));
    }
    let kept = cell.run(Op::ShowZero, 0, |tries| (tries == 1).then(|| (Reply::Zero, reading(7))));
    assert_eq!(
        message(kept.code),
        "Unable to obtain 'query_cs1237_zero_read_o' response"
    );
}

#[test]
fn the_dictionary_and_console_have_an_end() {
    let list = |at: extern "C" fn(u32) -> *const c_char| {
        (0..20u32)
            .map(|place| at(place))
            .take_while(|format| !format.is_null())
            .count()
    };
    assert_eq!(
        (list(vo_lc_command), list(vo_lc_reply)),
        (SETUP.commands.len(), REPLIES)
    );
    let mut command = Console {
        name: core::ptr::null(),
        help: core::ptr::null(),
        op: 0,
    };
    let mut names = Vec::new();
    // SAFETY: the struct is valid, and the library's texts are static and end in a zero.
    unsafe {
        while vo_lc_console(names.len() as u32, &mut command) != 0 {
            assert!(Op::from_code(command.op).is_some() && !CStr::from_ptr(command.help).is_empty());
            names.push(CStr::from_ptr(command.name).to_str().unwrap());
        }
        assert_eq!(vo_lc_console(0, null_mut()), 0);
    }
    assert_eq!(names.len(), 5);
    assert!(names.contains(&"WEIGHTING_DEBUG_QUERY"));
}

#[test]
fn a_reply_that_comes_late_is_taken_at_the_next_try() {
    let mut cell = Cell::new();
    let mut run = started(Op::Read, 0);
    assert_eq!((cell.next(&mut run), run.action), (0, SEND_AND_WAIT));
    assert_eq!((cell.next(&mut run), run.action), (0, PAUSE));
    cell.hear(Reply::Reading, &reading(-5));
    assert_eq!((cell.next(&mut run), run.action), (0, SEND_AND_WAIT));
    assert_eq!((cell.next(&mut run), run.action, run.value), (0, DONE, -5));
}

#[test]
fn an_earlier_reply_is_not_this_query_s() {
    let mut cell = ready();
    cell.hear(Reply::Zero, &reading(1234));
    let lost = cell.run(Op::HomeZero, 0, |_| None);
    assert_eq!(lost.code, Reply::Zero.lost());
    // One query's reply doesn't answer another
    let other = cell.run(Op::HomeZero, 0, |_| Some((Reply::Reading, reading(1))));
    assert_eq!(other.code, Reply::Zero.lost());
}

#[test]
fn a_broken_reply_counts_as_lost() {
    let mut cell = ready();
    for broken in [
        vec![],
        vec![0],
        vec![3, 1, 2, 3],
        vec![4, 1, 2, 3],
        vec![4, 1, 2, 3, 0, 0],
        vec![5, 1, 2, 3, 0, 0],
    ] {
        let lost = cell.run(Op::HomeZero, 0, |_| Some((Reply::Zero, broken.clone())));
        assert_eq!(lost.code, Reply::Zero.lost(), "{broken:?}");
    }
    for broken in [vec![], vec![0], vec![0, 0x80], vec![0, 1, 2]] {
        let lost = cell.run(Op::Disarm, 0, |_| Some((Reply::HomeState, broken.clone())));
        assert_eq!(lost.code, Reply::HomeState.lost(), "{broken:?}");
    }
}

#[test]
fn a_configuration_or_zero_that_measures_nothing_is_refused() {
    let mut cell = Cell::new();
    let wrong = cell.run(Op::Begin, 0, |_| Some((Reply::Configured, ints(&[0x0c]))));
    assert_eq!(wrong.code, VO_LC_ERR_CONFIG);
    assert_eq!(cell.run(Op::Begin, 0, configured).code, 0);
    for limit in [0x7f_ffff, -0x80_0000] {
        let refused = cell.run(Op::HomeZero, 0, |_| Some((Reply::Zero, reading(limit))));
        assert_eq!(refused.code, VO_LC_ERR_LIMIT);
        // A reading there is still a reading
        let read = cell.run(Op::Read, 0, |_| Some((Reply::Reading, reading(limit))));
        assert_eq!((read.code, read.run.value), (0, limit));
    }
}

fn disarmed(homing: u32, clock: u32) -> Run {
    Cell::new()
        .run(Op::Disarm, 0, |_| Some((Reply::HomeState, ints(&[homing, clock]))))
        .run
}

#[test]
fn a_contact_needs_the_board_to_bear_it_out() {
    let mut cell = Cell::new();
    let (start, now) = (3 << 32 | 0xffff_0000, 4 << 32 | 0x0100_0000);
    let contact = |clock: u64| disarmed(0, clock as u32);
    for clock in [start, start + 1, 4 << 32, now - 1, now] {
        assert_eq!(cell.touch(&contact(clock), 1, start, now), (1, clock));
    }
    // The estimate of the board's clock can be behind it a little
    let ahead = now + 700_000;
    assert_eq!(cell.touch(&contact(ahead), 1, start, now), (1, ahead));
    for clock in [start - 1, start - 72_000_000, now + 800_000, now + 72_000_000] {
        assert_eq!(
            cell.touch(&contact(clock), 1, start, now),
            (VO_LC_ERR_TRIGGER, 0),
            "{clock}"
        );
    }
    assert_eq!(
        cell.touch(&disarmed(1, now as u32), 1, start, now),
        (VO_LC_ERR_TRIGGER, 0)
    );
    // A board that has just started, with no earlier clock to take it for
    assert_eq!(cell.touch(&contact(5_000_000), 1, 0, 1_000_000), (VO_LC_ERR_TRIGGER, 0));
    // A disarm that never finished says nothing
    assert_eq!(cell.touch(&started(Op::Disarm, 0), 1, start, now).0, VO_LC_ERR_TRIGGER);
}

#[test]
fn a_long_touch_keeps_its_trigger_time() {
    // 120 s down, twice as long as the board's clock takes to come around
    let mut cell = Cell::new();
    let (start, now) = (1_000_000_000, 1_000_000_000 + 120 * 72_000_000);
    let clock = now - 60_000;
    assert_eq!(cell.touch(&disarmed(0, clock as u32), 1, start, now), (1, clock));
}

#[test]
fn a_touch_that_ends_any_other_way_is_no_contact() {
    let mut cell = Cell::new();
    let run = disarmed(0, 500);
    for reason in [2, 3] {
        assert_eq!(cell.touch(&run, reason, 0, 1000), (0, 0));
    }
    for reason in [0, 4, 5, 6, 255] {
        assert_eq!(cell.touch(&run, reason, 0, 1000), (VO_LC_ERR_SENSOR, 0));
    }
    assert_eq!(message(VO_LC_ERR_SENSOR), "WEIGHT sensor error");
}

#[test]
fn a_threshold_is_whole_microvolts_the_board_can_use() {
    for (delta_v, microvolts) in [
        (0.1, 100),
        (0.08, 80),
        (0.04, 40),
        (0.0799, 79),
        (0.0115, 11),
        (0.001, 1),
        (20.0, 20_000),
    ] {
        assert_eq!(vo_lc_config(delta_v, 1), microvolts);
    }
    for delta_v in [0.0, -0.1, 0.0004, 0.000999, 20.1, 25.0, f64::NAN, f64::INFINITY] {
        assert_eq!(vo_lc_config(delta_v, 1), VO_LC_ERR_THRESHOLD);
    }
    assert_eq!(vo_lc_config(0.08, 0), VO_LC_ERR_PINS);
}

#[test]
fn millivolts_are_qidi_s() {
    assert_eq!(vo_lc_millivolts(0), 0.0);
    for (counts, millivolts) in [(-939_030, -2.186350), (-938_992, -2.186261), (0x7f_ffff, 19.531250)] {
        assert!((vo_lc_millivolts(counts) - millivolts).abs() < 5e-7);
    }
}

#[test]
fn a_bad_call_is_an_error() {
    let mut cell = Cell::new();
    let mut run = started(Op::Read, 0);
    let state = cell.pointer();
    let mut trigger = 0;
    let block = [0; 64];
    // SAFETY: every pointer is null, valid, or misaligned, which these check for.
    unsafe {
        assert_eq!(vo_lc_next(null_mut(), &mut run), VO_LC_ERR_CALL);
        assert_eq!(vo_lc_next(state, null_mut()), VO_LC_ERR_CALL);
        assert_eq!(vo_lc_next(state.wrapping_byte_add(4), &mut run), VO_LC_ERR_CALL);
        assert_eq!(vo_lc_touch(null_mut(), &run, 1, 0, &mut trigger), VO_LC_ERR_CALL);
        assert_eq!(vo_lc_touch(state, &run, 1, 0, null_mut()), VO_LC_ERR_CALL);
        assert!(vo_lc_mailbox(state, REPLIES as u32).is_null());
        assert!(vo_lc_mailbox(null_mut(), 0).is_null());
        vo_lc_sink(null_mut(), 0.0, block.as_ptr(), 5);
        let mailbox = vo_lc_mailbox(state, 0);
        vo_lc_sink(mailbox, 0.0, null_mut(), 5);
        for len in [-1, 0, 1, 4, 5, 6] {
            vo_lc_sink(mailbox, 0.0, block.as_ptr(), len);
        }
    }
    for op in [0, 9, -1] {
        run.op = op;
        assert_eq!(cell.next(&mut run), VO_LC_ERR_CALL);
    }
    let mut blank = vec![0u64; vo_lc_bytes().div_ceil(8)];
    let bytes = blank.len() * 8;
    run.op = Op::Read as i32;
    // SAFETY: as above.
    unsafe {
        assert_eq!(vo_lc_next(blank.as_mut_ptr().cast(), &mut run), VO_LC_ERR_CALL);
        assert_eq!(
            vo_lc_init(blank.as_mut_ptr().cast(), vo_lc_bytes() - 1, &SETUP),
            VO_LC_ERR_CALL
        );
        for (setup, code) in [
            (Setup { oid: 256, ..SETUP }, VO_LC_ERR_CALL),
            (
                Setup {
                    trsync_oid: 256,
                    ..SETUP
                },
                VO_LC_ERR_CALL,
            ),
            (
                Setup {
                    frequency: f64::NAN,
                    ..SETUP
                },
                VO_LC_ERR_CALL,
            ),
            (Setup { threshold: 0, ..SETUP }, VO_LC_ERR_THRESHOLD),
            (
                Setup {
                    prefix_lens: [2, 2, 2, 0, 2, 3],
                    ..SETUP
                },
                VO_LC_ERR_SINKS,
            ),
            (
                Setup {
                    threshold: 20_001,
                    ..SETUP
                },
                VO_LC_ERR_THRESHOLD,
            ),
        ] {
            assert_eq!(vo_lc_init(blank.as_mut_ptr().cast(), bytes, &setup), code);
        }
    }
    for code in [0, -10, -99, -106, i32::MIN, i32::MAX] {
        assert_eq!(message(code), "Internal error in the load cell's library");
    }
}
