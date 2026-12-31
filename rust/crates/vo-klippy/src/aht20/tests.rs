//! The replies here are ones QIDI's `aht20_f.so` was given, with what it made of them
//! (`installer/tests/klipper/aht20_f_recording.json`).

use super::*;

use std::sync::atomic::AtomicBool;

/// A reply, the temperature QIDI's module gave the heater for it, and the humidity in its status.
const RECORDED: [([u8; 7], f64, i32); 11] = [
    ([0x18, 0xcc, 0xcc, 0xc3, 0x33, 0x33, 0x81], -10.000038146972656, 79),
    ([0x18, 0xcc, 0xcc, 0xb3, 0x33, 0x34, 0x39], -9.999847412109375, 79),
    ([0x18, 0xbf, 0xff, 0xf4, 0x00, 0x00, 0x63], 0.0, 74),
    ([0x18, 0xa3, 0xd7, 0x05, 0xc2, 0x8f, 0xc9], 21.99993133544922, 63),
    ([0x18, 0x99, 0x99, 0x96, 0x66, 0x66, 0x9f], 29.999923706054688, 59),
    ([0x18, 0x7f, 0xff, 0xf8, 0x00, 0x00, 0x6a], 50.0, 49),
    ([0x18, 0x54, 0x32, 0x1a, 0xbc, 0xde, 0x9c], 84.22203063964844, 32),
    ([0x18, 0x00, 0x00, 0x0f, 0xff, 0xff, 0xa9], 149.99980926513672, 0),
    ([0x18, 0x05, 0x1e, 0xb6, 0x07, 0xa2, 0x49], 25.372695922851562, 1),
    ([0x18, 0x61, 0x47, 0x86, 0x91, 0x06, 0xc2], 32.08122253417969, 37),
    ([0x18, 0x63, 0xd6, 0xe6, 0x94, 0xd7, 0xce], 32.26757049560547, 38),
];
const WARM: [u8; 7] = RECORDED[4].0;
const HOT: [u8; 7] = RECORDED[5].0;
const PREFIX: [u8; 3] = [0x80, 0x71, 7];

/// A sensor in memory as Klippy gives it, with the clock and the commands of its steps.
struct Rig {
    state: Vec<u64>,
    now: f64,
    off: bool,
}

#[derive(Debug, PartialEq)]
enum Sent {
    Write(Vec<u8>),
    Read,
    Nothing,
}

impl Rig {
    fn new() -> Self {
        let mut state = vec![0u64; vo_aht20_bytes().div_ceil(8)];
        let bytes = state.len() * 8;
        // SAFETY: `state` has that many bytes.
        assert_eq!(unsafe { vo_aht20_init(state.as_mut_ptr().cast(), bytes, 3) }, 0);
        Self {
            state,
            now: 0.0,
            off: false,
        }
    }

    fn step(&mut self) -> (Out, Sent) {
        let mut out = Out::new(0.0);
        // SAFETY: a sensor set up above.
        let result = unsafe {
            vo_aht20_step(
                self.state.as_mut_ptr().cast(),
                self.now,
                0.1,
                i32::from(self.off),
                &raw mut out,
            )
        };
        assert_eq!(result, 0);
        self.now += out.wait;
        let sent = match (out.write_len, out.read_len) {
            (0, 0) => Sent::Nothing,
            (0, 7) => Sent::Read,
            (count, 0) => Sent::Write(out.write[..count as usize].to_vec()),
            other => panic!("one step asks for {other:?}"),
        };
        (out, sent)
    }

    fn block(&mut self, block: &[u8]) {
        // SAFETY: a sensor set up above, and a whole slice.
        unsafe { vo_aht20_sink(self.state.as_mut_ptr().cast(), 0.0, block.as_ptr(), block.len() as i32) };
    }

    /// The board's `i2c_read_response`, whole as the serial thread has it.
    fn reply(&mut self, data: &[u8]) {
        let mut block = vec![(data.len() + 9) as u8, 0x10];
        block.extend(PREFIX);
        block.push(data.len() as u8);
        block.extend(data);
        block.extend([0, 0, 0x7e]);
        self.block(&block);
    }

    /// Steps until a read is sent, and the events on the way.
    fn until_read(&mut self) -> Vec<i32> {
        let mut events = Vec::new();
        for _ in 0..4 {
            let (out, sent) = self.step();
            if out.event != VO_AHT20_NONE {
                events.push(out.event);
            }
            if sent == Sent::Read {
                return events;
            }
        }
        panic!("no read in four steps");
    }

    /// The outcome of one measurement whose reads all get `data`.
    fn measure(&mut self, data: &[u8]) -> (Out, Sent) {
        self.until_read();
        self.reply(data);
        self.step()
    }
}

fn why(out: &Out) -> &str {
    assert!(!out.fault.is_null());
    // SAFETY: a fault is a C string of the library's.
    unsafe { CStr::from_ptr(out.fault) }.to_str().unwrap()
}

#[test]
fn reads_what_qidis_module_reads() {
    for (reply, temperature, humidity) in RECORDED {
        let (out, _) = Rig::new().measure(&reply);
        assert_eq!(out.event, VO_AHT20_READING);
        assert_eq!(out.temperature.to_bits(), temperature.to_bits(), "{reply:02x?}");
        assert_eq!(out.humidity, humidity, "{reply:02x?}");
    }
}

#[test]
fn sends_qidis_commands_at_its_pace() {
    let mut rig = Rig::new();
    let mut sent = Vec::new();
    for _ in 0..8 {
        let at = rig.now;
        let (_, command) = rig.step();
        if command == Sent::Read {
            rig.reply(&WARM);
        }
        if command != Sent::Nothing {
            sent.push(((at * 1000.0).round(), command));
        }
    }
    let measure = || Sent::Write(vec![0xac, 0x33, 0x00]);
    let expected = [
        (0.0, Sent::Write(vec![0xba])),
        (100.0, measure()),
        (700.0, Sent::Read),
        (810.0, measure()),
        (1410.0, Sent::Read),
        (1520.0, measure()),
    ];
    assert_eq!(sent, expected);
}

#[test]
fn a_bad_reply_is_a_failure_at_once_and_is_never_a_temperature() {
    let mut busy = WARM;
    busy[0] = 0x98;
    let mut flipped = WARM;
    flipped[4] ^= 0x10;
    let cases: [(&[u8], &str); 7] = [
        (&busy, "it is still measuring"),
        (&[255; 7], "it is still measuring"),
        (&flipped, "its reply is garbled"),
        (&[0; 7], "its reply is garbled"),
        (&WARM[..5], "its reply has the wrong length"),
        (&[], "its reply has the wrong length"),
        (&[WARM.as_slice(), &[0]].concat(), "its reply has the wrong length"),
    ];
    for (reply, reason) in cases {
        let mut rig = Rig::new();
        rig.measure(&HOT);
        let (out, _) = rig.measure(reply);
        assert_eq!((out.event, out.temperature), (VO_AHT20_FAILED, 0.0), "{reply:02x?}");
        assert_eq!(why(&out), reason, "{reply:02x?}");
        assert_eq!(out.wait, 0.0);
        assert_eq!(rig.measure(&WARM).0.event, VO_AHT20_READING);
    }
}

#[test]
fn a_reply_below_what_the_chip_measures_is_a_failure() {
    let reply = |raw: u32| {
        let mut data = [
            0x18,
            0x66,
            0x66,
            0x60 | (raw >> 16) as u8,
            (raw >> 8) as u8,
            raw as u8,
            0,
        ];
        data[6] = crc8(&data[..6]);
        data
    };
    let (out, _) = Rig::new().measure(&reply(52428));
    assert_eq!(
        (out.event, why(&out)),
        (VO_AHT20_FAILED, "it answers with no temperature")
    );
    let (out, _) = Rig::new().measure(&reply(52429));
    assert_eq!(out.event, VO_AHT20_READING);
    assert!(out.temperature >= -40.0);
}

#[test]
fn the_fourth_failure_in_a_row_resets_the_sensor_and_loses_it() {
    let mut rig = Rig::new();
    for failures in [3, 2, 3] {
        for _ in 0..failures {
            assert_eq!(rig.measure(&[0; 7]).0.event, VO_AHT20_FAILED);
        }
        assert_eq!(rig.measure(&WARM).0.event, VO_AHT20_READING);
    }
    for _ in 0..2 {
        for _ in 0..3 {
            assert_eq!(rig.measure(&[0; 7]).0.event, VO_AHT20_FAILED);
        }
        let (out, sent) = rig.measure(&[0; 7]);
        assert_eq!((out.event, sent), (VO_AHT20_LOST, Sent::Write(vec![0xba])));
        assert_eq!((out.wait, out.off), (0.1, 0));
    }
    assert_eq!(rig.measure(&WARM).0.event, VO_AHT20_READING);
}

#[test]
fn asks_again_for_a_dropped_reply_and_gives_up_after_a_third_of_a_second() {
    let mut rig = Rig::new();
    rig.until_read();
    let (out, sent) = rig.step();
    assert_eq!((out.event, sent), (VO_AHT20_NONE, Sent::Read));
    rig.reply(&WARM);
    assert_eq!(rig.step().0.event, VO_AHT20_READING);

    rig.until_read();
    let start = rig.now - 0.01;
    for _ in 0..5 {
        assert_eq!(rig.step().1, Sent::Read);
    }
    let waited = rig.now - start;
    let (out, _) = rig.step();
    assert_eq!((out.event, why(&out)), (VO_AHT20_FAILED, "it doesn't answer"));
    assert!((waited - 0.32).abs() < 1e-9, "{waited}");
}

#[test]
fn a_reply_that_comes_late_is_not_the_next_measurements() {
    // A link that stalls holds the reads of one measurement back until the next one's are sent.
    let mut rig = Rig::new();
    rig.measure(&WARM);
    rig.until_read();
    while rig.step().0.event == VO_AHT20_NONE {}
    assert_eq!(rig.until_read(), []);
    rig.reply(&HOT);
    for _ in 0..5 {
        let (out, sent) = rig.step();
        assert_eq!((out.event, sent), (VO_AHT20_NONE, Sent::Read));
        rig.reply(&WARM);
    }
    let (out, _) = rig.step();
    assert_eq!((out.event, out.temperature), (VO_AHT20_READING, RECORDED[4].1));
    // The replies come promptly again, so the next measurement takes its first.
    assert_eq!(rig.measure(&HOT).0.temperature, 50.0);
}

#[test]
fn a_reply_between_measurements_is_not_the_next_ones() {
    let mut rig = Rig::new();
    rig.measure(&WARM);
    rig.reply(&HOT);
    rig.until_read();
    assert_eq!(rig.step().1, Sent::Read);
    rig.reply(&WARM);
    assert_eq!(rig.step().0.temperature, RECORDED[4].1);
}

#[test]
fn a_reading_taken_seconds_late_is_a_failure() {
    let mut rig = Rig::new();
    rig.until_read();
    rig.reply(&WARM);
    // Klipper's main loop is held, first for as long as a reading may wait and then for longer.
    rig.now += 2.3;
    assert_eq!(rig.step().0.event, VO_AHT20_READING);
    rig.until_read();
    rig.reply(&WARM);
    rig.now += 2.5;
    let (out, _) = rig.step();
    assert_eq!((out.event, why(&out)), (VO_AHT20_FAILED, "its reply was read too late"));
    assert_eq!(rig.measure(&WARM).0.event, VO_AHT20_READING);
}

#[test]
fn an_off_heaters_sensor_is_read_every_ten_seconds() {
    let mut rig = Rig::new();
    rig.off = true;
    let (out, _) = rig.measure(&WARM);
    assert_eq!((out.event, out.wait, out.off), (VO_AHT20_READING, 10.0, 1));
    // A failed one is measured again at once, up to the fourth.
    for _ in 0..3 {
        let (out, _) = rig.measure(&[0; 7]);
        assert_eq!((out.event, out.wait, out.off), (VO_AHT20_FAILED, 0.0, 0));
    }
    let (out, _) = rig.measure(&[0; 7]);
    assert_eq!((out.event, out.wait, out.off), (VO_AHT20_LOST, 10.0, 1));
    rig.off = false;
    assert_eq!(rig.measure(&WARM).0.wait, 0.1);
}

#[test]
fn a_malformed_block_is_no_reply() {
    let mut rig = Rig::new();
    rig.until_read();
    rig.block(&[]);
    rig.block(&[9, 0x10, 0x80, 0x71, 7, 0, 0, 0x7e]);
    // A length that isn't the data's.
    rig.block(&[16, 0x10, 0x80, 0x71, 7, 9, 1, 2, 3, 4, 5, 6, 7, 0, 0, 0x7e]);
    assert_eq!(rig.step().1, Sent::Read);
}

#[test]
fn refuses_memory_that_holds_no_sensor() {
    let mut memory = [0u64; 16];
    let state = memory.as_mut_ptr().cast::<c_void>();
    let mut out = Out::new(0.0);
    // SAFETY: null, or 128 writable bytes.
    unsafe {
        assert_eq!(vo_aht20_init(ptr::null_mut(), 128, 3), -1);
        assert_eq!(vo_aht20_init(state.byte_add(4), 124, 3), -1);
        assert_eq!(vo_aht20_init(state, vo_aht20_bytes() - 1, 3), -1);
        assert_eq!(vo_aht20_init(state, 128, 0), -1);
        assert_eq!(vo_aht20_init(state, 128, 9), -1);
        assert_eq!(vo_aht20_step(state, 0.0, 0.1, 0, &raw mut out), -1);
        vo_aht20_sink(state, 0.0, WARM.as_ptr(), 7);
        vo_aht20_sink(ptr::null_mut(), 0.0, WARM.as_ptr(), 7);
        assert_eq!(vo_aht20_init(state, 128, 3), 0);
        vo_aht20_sink(state, 0.0, ptr::null(), 7);
        vo_aht20_sink(state, 0.0, WARM.as_ptr(), -1);
        assert_eq!(vo_aht20_step(state, 0.0, 0.1, 0, ptr::null_mut()), -1);
        assert_eq!(vo_aht20_step(state, f64::NAN, 0.1, 0, &raw mut out), -1);
        assert_eq!(vo_aht20_step(state, 0.0, f64::NAN, 0, &raw mut out), -1);
        assert_eq!(vo_aht20_step(state, 0.0, -0.1, 0, &raw mut out), -1);
        assert_eq!(vo_aht20_step(state, 0.0, 0.1, 0, &raw mut out), 0);
    }
}

#[test]
fn a_reply_is_never_half_another() {
    let mailbox = Mailbox {
        bytes: AtomicU64::new(0),
        replies: AtomicU32::new(0),
    };
    let done = AtomicBool::new(false);
    std::thread::scope(|scope| {
        scope.spawn(|| {
            for _ in 0..200_000 {
                mailbox.put(&WARM);
                mailbox.put(&HOT);
            }
            done.store(true, Ordering::Release);
        });
        while mailbox.replies() == 0 {}
        while !done.load(Ordering::Acquire) {
            let (temperature, _) = convert(&mailbox.reply()).unwrap();
            assert!(temperature == RECORDED[4].1 || temperature == 50.0);
        }
    });
}
