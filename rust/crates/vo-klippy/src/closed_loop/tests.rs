use super::*;

const CONFIG: Config = Config {
    address: 1,
    run_current: 1500,
    home_current: 700,
    microstep: 32,
    homing_trigger_sval: 400,
    homing_trigger_eval: 4,
    trigger_current: 400,
    trigger_time: 2,
    trigger_speed: 50,
    batch: 0,
    query_cycle: 10.0,
    axis: b'x',
};

struct Memory {
    driver: Vec<u64>,
    job: Vec<u64>,
    action: Box<Action>,
}

fn text(action: &Action) -> String {
    let end = action.text.iter().position(|byte| *byte == 0).expect("an end");
    String::from_utf8(action.text[..end].to_vec()).expect("text")
}

fn reply(function: u8, data: &[u8]) -> Vec<u8> {
    let mut frame = vec![0xfb, 1, function];
    frame.extend(data);
    frame.push(frame.iter().fold(0, |sum: u8, byte| sum.wrapping_add(*byte)));
    frame
}

impl Memory {
    fn new() -> Self {
        let mut memory = Self {
            driver: vec![u64::MAX; vo_cld_bytes().div_ceil(8)],
            job: vec![u64::MAX; vo_cld_job_bytes().div_ceil(8)],
            action: Box::new(Action {
                kind: 99,
                len: 0,
                until: 0.0,
                data: [0; MAX_FRAME],
                text: [0; TEXT],
            }),
        };
        // SAFETY: room for a driver.
        let code = unsafe { vo_cld_init(memory.driver.as_mut_ptr().cast(), memory.driver.len() * 8, &CONFIG) };
        assert_eq!(code, 0);
        memory
    }

    fn begin(&mut self, kind: i32, command: u32, first: f64, second: f64) -> i32 {
        let bytes = self.job.len() * 8;
        // SAFETY: both are set up or big enough, and stay where they are.
        unsafe {
            vo_cld_begin(
                self.driver.as_mut_ptr().cast(),
                self.job.as_mut_ptr().cast(),
                bytes,
                kind,
                command,
                first,
                second,
            )
        }
    }

    fn step(&mut self, now: f64, reply: &[u8]) -> i32 {
        let data = if reply.is_empty() { ptr::null() } else { reply.as_ptr() };
        // SAFETY: begun, or written over with a value that isn't a job.
        let code = unsafe {
            vo_cld_step(
                self.job.as_mut_ptr().cast(),
                now,
                0,
                data,
                reply.len(),
                &mut *self.action,
            )
        };
        if code == 0 {
            self.action.kind
        } else {
            code
        }
    }

    fn hear(&mut self, data: &[u8]) -> i32 {
        // SAFETY: set up.
        unsafe {
            vo_cld_hear(
                self.driver.as_mut_ptr().cast(),
                0,
                data.as_ptr(),
                data.len(),
                &mut *self.action,
            )
        };
        self.action.kind
    }
}

#[test]
fn temperatures_are_the_formulas_and_near_qidis() {
    for (reading, degrees) in [
        (3104, 60),
        (3360, 70),
        (3552, 80),
        (3696, 90),
        (3776, 100),
        (3872, 110),
        (3936, 120),
    ] {
        assert!((celsius(reading).expect("one") - degrees).abs() <= 3, "{reading}");
    }
    assert_eq!(celsius(2703), Some(49));
    assert_eq!([0, 4096, 65535].map(celsius), [None; 3]);
    for reading in 1..4096 {
        let ratio = (4096.0 / f64::from(reading) - 1.0) / 1.52;
        assert!((logarithm(ratio) - ratio.ln()).abs() < 1e-13, "{reading}");
        let exact = (1.0 / (1.0 / 298.15 + ratio.ln() / 4400.0) - 273.15).round_ties_even();
        assert_eq!(celsius(reading), Some(exact as i32), "{reading}");
    }
}

#[test]
fn wrong_calls_do_nothing() {
    let mut memory = Memory::new();
    assert_eq!(memory.step(0.0, &[]), -1);
    assert_eq!(memory.begin(9, 0, 0.0, 0.0), -1);
    assert_eq!(memory.begin(-1, 0, 0.0, 0.0), -1);
    assert_eq!(memory.begin(VO_CLD_COMMAND, 999, 0.0, 0.0), 0);
    assert_eq!(memory.step(0.0, &[]), VO_CLD_DONE);
    assert_eq!(memory.step(0.0, &[]), -1, "over");
    let mut nothing = [0u64; 400];
    // SAFETY: not a driver, which the magic says.
    unsafe {
        let at: *mut c_void = nothing.as_mut_ptr().cast();
        assert_eq!(vo_cld_begin(at, at, 3200, 0, 0, 0.0, 0.0), -1);
        assert_eq!(vo_cld_begin(ptr::null_mut(), at, 3200, 0, 0, 0.0, 0.0), -1);
        assert_eq!(vo_cld_init(at, 8, &CONFIG), -1);
        assert_eq!(vo_cld_init(ptr::null_mut(), 3200, &CONFIG), -1);
        assert_eq!(vo_cld_init(at, 3200, ptr::null()), -1);
        assert_eq!(vo_cld_is_set_up(at), 0);
        assert_eq!(vo_cld_hear(at, 0, ptr::null(), 0, ptr::null_mut()), 0);
    }
}

#[test]
fn a_job_given_up_halfway_leaves_room_for_the_next() {
    let mut memory = Memory::new();
    memory.begin(VO_CLD_SET_UP, 0, 0.0, 0.0);
    assert_eq!(memory.step(1.0, &[]), VO_CLD_ASK);
    assert_eq!(memory.action.data[..4], [0xfa, 1, 0x37, 0x32]);
    memory.begin(VO_CLD_FAULTS, 0, 0.0, 0.0);
    assert_eq!(memory.step(1.1, &[]), VO_CLD_ASK);
    assert_eq!(memory.step(1.2, &reply(0x37, &[1])), VO_CLD_DONE);
}

#[test]
fn a_fault_stops_klipper_once_setup_is_over() {
    let mut memory = Memory::new();
    assert_eq!(memory.hear(&reply(0x37, &[2])), VO_CLD_DONE);
    // SAFETY: set up.
    unsafe { vo_cld_ready(memory.driver.as_mut_ptr().cast(), 1.0) };
    for code in 2..=9 {
        assert_eq!(memory.hear(&reply(0x37, &[code])), VO_CLD_FAULT);
        let said = text(&memory.action);
        assert!(said.starts_with("The X motor's driver reported "), "{said}");
        assert_eq!(said.lines().count(), 2);
    }
    for harmless in [0, 1, 10, 255] {
        assert_eq!(memory.hear(&reply(0x37, &[harmless])), VO_CLD_DONE);
    }
    // Damaged, short, long, or another driver's
    let good = reply(0x37, &[2]);
    for bad in [
        &good[..4],
        &good[..1],
        &[],
        &[0xfb, 1, 0x37, 2, 0],
        &[0xfa, 1, 0x37, 2, 0x34],
        &[0xfb, 3, 0x37, 2, 0x37],
    ] {
        assert_eq!(memory.hear(bad), VO_CLD_DONE, "{bad:?}");
    }
    assert_eq!(memory.hear(&reply(0x37, &[2, 0])), VO_CLD_DONE);
}

#[test]
fn no_answer_makes_a_job_send_a_current_nobody_set() {
    let mut random = 0x9e37_79b9_7f4a_7c15u64;
    let mut next = move |below: u64| {
        random ^= random << 13;
        random ^= random >> 7;
        random ^= random << 17;
        (random >> 11) % below
    };
    let mut asked = 0;
    for _ in 0..400 {
        let mut memory = Memory::new();
        let mut now = 1000.0;
        for job in 0..12 {
            let kind = if job == 0 { VO_CLD_SET_UP } else { next(5) as i32 };
            // Any command that doesn't set a current
            let command = [0, 1, 4, 5, 6, 7, 8, 10, 13, 18][next(10) as usize];
            memory.begin(kind, command, next(256) as f64, next(256) as f64);
            let mut answer = Vec::new();
            for turn in 0.. {
                assert!(turn < 3000, "job {kind} never ends");
                let kind = memory.step(now, &answer);
                answer.clear();
                now += 0.01 + next(40) as f64 / 100.0;
                let sent = memory.action.data[..memory.action.len as usize].to_vec();
                match kind {
                    VO_CLD_DONE => break,
                    VO_CLD_ASK | VO_CLD_SEND => {
                        asked += 1;
                        let (_, [function, data @ .., _]) = (sent[1], &sent[2..]) else {
                            panic!("{sent:?}")
                        };
                        match function {
                            0x83 | 0xa4 => assert_eq!(data[..2], [0x05, 0xdc]),
                            0x93 => assert_eq!(data, [0x02, 0xbc]),
                            0x50 => assert_eq!(data, [3]),
                            0x41 | 0xa6 => assert_eq!(data, [0u8; 0]),
                            _ => {}
                        }
                        // Mostly the kind of answer it waits for, with anything in it
                        let long = match (*function, next(8)) {
                            (_, 0) => next(44) as usize,
                            (0x37 | 0x50 | 0x55 | 0x56, _) => 1,
                            (0x40, _) => 4,
                            (0x3b, _) => 2,
                            (0x47, _) => 34,
                            (0x4a, _) => 5,
                            (0xf2, _) => 8,
                            _ => 1,
                        };
                        if next(6) != 0 {
                            let data: Vec<u8> = (0..long).map(|_| next(256) as u8).collect();
                            answer = reply(*function, &data);
                            memory.hear(&answer);
                        }
                    }
                    VO_CLD_PAUSE => now = memory.action.until,
                    _ => assert!(!text(&memory.action).is_empty()),
                }
            }
        }
    }
    assert!(asked > 10_000, "{asked}");
}

#[test]
fn every_command_has_its_texts_and_ends_at_the_last() {
    let mut count = 0;
    while !vo_cld_command_name(count).is_null() {
        // SAFETY: C strings that are never freed.
        assert!(!unsafe { core::ffi::CStr::from_ptr(vo_cld_command_help(count)) }.is_empty());
        count += 1;
    }
    assert_eq!(count as usize, COMMANDS.len());
    assert!(vo_cld_command_name(count).is_null());
    let mut highest = 0;
    // SAFETY: writable.
    unsafe {
        assert!(!vo_cld_command_value(2, 0, &mut highest).is_null());
        assert_eq!(highest, 3000);
        assert!(vo_cld_command_value(2, 1, &mut highest).is_null());
        assert!(vo_cld_command_value(count, 0, ptr::null_mut()).is_null());
    }
}

#[test]
fn only_valve_oils_firmware_gets_the_homing_end_limit() {
    for (revision, limits) in [(0, 0), (1, 1)] {
        let mut memory = Memory::new();
        assert_eq!(memory.begin(VO_CLD_SET_UP, 0, 0.0, 0.0), 0);
        // As the driver comes, with another limit
        let mut held = [0u8; 34];
        for (at, value) in [(2, 5), (3, 0xdc), (4, 32), (30, 2), (31, 0xbc), (32, 1), (33, 0x90)] {
            held[at] = value;
        }
        let (mut sent, mut answer, mut now) = (Vec::new(), Vec::new(), 0.0);
        loop {
            let kind = memory.step(now, &answer);
            answer.clear();
            now += 0.02;
            match kind {
                VO_CLD_DONE => break,
                VO_CLD_ASK | VO_CLD_SEND => {
                    let frame = memory.action.data[..memory.action.len as usize].to_vec();
                    let (function, data) = (frame[2], &frame[3..frame.len() - 1]);
                    let said = match function {
                        0x37 => vec![1],
                        0x40 => vec![0x91, 10, revision, 15],
                        0x47 => held.to_vec(),
                        _ => vec![1],
                    };
                    if function == 0x89 {
                        held[32..].copy_from_slice(data);
                        sent.push(data.to_vec());
                    }
                    answer = reply(function, &said);
                    memory.hear(&answer);
                }
                VO_CLD_PAUSE => now = memory.action.until,
                _ => assert!(
                    !text(&memory.action).contains("didn't take"),
                    "{}",
                    text(&memory.action)
                ),
            }
        }
        assert_eq!(sent, vec![vec![0, 180]; limits], "revision {revision}");
        // SAFETY: set up.
        let driver = unsafe { driver(memory.driver.as_mut_ptr().cast()) }.expect("a driver");
        assert_eq!(driver.status().ours, i32::from(revision), "revision {revision}");
    }
}
