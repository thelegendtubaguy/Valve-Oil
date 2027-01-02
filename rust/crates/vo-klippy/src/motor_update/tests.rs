use super::*;

const NAME: &[u8] = b"fw.bin";

fn image() -> Vec<u8> {
    (0..IMAGE).map(|at| (at * 7) as u8).collect()
}

/// A loader, and everything that went out, as (when, what).
struct Driver {
    memory: Vec<u64>,
    image: Vec<u8>,
    now: f64,
    went: Vec<(f64, Step)>,
    heard: Vec<u8>,
    written: Vec<u8>,
    packets: Vec<u8>,
}

impl Driver {
    fn new() -> Self {
        let mut driver = Self {
            memory: vec![u64::MAX; vo_mup_bytes().div_ceil(8)],
            image: image(),
            now: 100.0,
            went: vec![],
            heard: vec![],
            written: vec![],
            packets: vec![],
        };
        assert_eq!(driver.init(1, NAME, IMAGE), 0);
        driver
    }

    fn init(&mut self, address: u32, name: &[u8], size: usize) -> i32 {
        let bytes = self.memory.len() * 8;
        // SAFETY: room for an update, and the slice's own length.
        unsafe {
            vo_mup_init(
                self.memory.as_mut_ptr().cast(),
                bytes,
                address,
                name.as_ptr(),
                name.len(),
                size,
            )
        }
    }

    fn next(&mut self) -> Step {
        let mut step = Update::step_for_tests();
        let state = self.memory.as_mut_ptr().cast();
        // SAFETY: set up, and the image's own length.
        assert_eq!(
            unsafe { vo_mup_next(state, self.now, self.image.as_ptr(), IMAGE, &mut step) },
            0
        );
        step
    }

    fn hear(&mut self, byte: u8) {
        let state = self.memory.as_mut_ptr().cast();
        // SAFETY: set up, and the image's own length.
        assert_eq!(
            unsafe { vo_mup_hear(state, self.now, byte.into(), self.image.as_ptr(), IMAGE) },
            0
        );
    }

    fn reply(&mut self, frame: &[u8]) {
        let state = self.memory.as_mut_ptr().cast();
        // SAFETY: set up, and the slice's own length.
        assert_eq!(unsafe { vo_mup_reply(state, self.now, frame.as_ptr(), frame.len()) }, 0);
    }

    /// Runs until it's over. `answer` has each whole packet's number and try, and says what the loader answers.
    fn run(&mut self, asks: bool, mut answer: impl FnMut(usize, usize) -> Option<u8>, back: bool) -> i32 {
        let mut tries = 0;
        loop {
            let step = self.next();
            match step.kind {
                VO_MUP_OVER => return step.status,
                VO_MUP_WAIT => {
                    assert!(step.wait > 0.0);
                    self.now += step.wait;
                    continue;
                }
                VO_MUP_PASS if step.value == 1 && asks => {
                    self.went.push((self.now, step));
                    self.now += 0.5;
                    self.hear(READY);
                    continue;
                }
                _ => self.went.push((self.now, step)),
            }
            if step.kind != VO_MUP_SEND {
                continue;
            }
            let data = &step.data[..step.len as usize];
            if step.status == VO_MUP_STARTING && back && data[..3] == [0xfa, 1, STATUS] {
                self.reply(&[0xfb, 1, STATUS, 1, 0x34]);
            } else if step.status == VO_MUP_SENDING {
                self.heard.extend(data);
                let whole = match self.heard[0] {
                    SHORT => SHORT_BLOCK + 5,
                    LONG => LONGEST,
                    _ => 1,
                };
                if self.heard.len() < whole {
                    continue;
                }
                let packet = std::mem::take(&mut self.heard);
                assert_eq!(packet.len(), whole);
                tries += 1;
                if let Some(reply) = answer(self.packets.len(), tries) {
                    if whole > 1 {
                        assert_eq!(packet[1], !packet[2]);
                        assert_eq!(crc(&packet[3..whole - 2]).to_be_bytes(), packet[whole - 2..]);
                        self.written.extend(&packet[3..whole - 2]);
                    }
                    self.now += 0.003;
                    self.hear(reply);
                    if reply == ACK {
                        self.packets.push(packet[0]);
                        tries = 0;
                    }
                }
            }
        }
    }

    fn frames(&self) -> Vec<(f64, Vec<u8>)> {
        let part = |step: &Step| match step.kind {
            VO_MUP_SEND => step.data[..step.len as usize].to_vec(),
            kind => vec![kind as u8, (step.value != 0) as u8 + (step.value == LOADER_BAUD) as u8],
        };
        self.went
            .iter()
            .filter(|(_, step)| step.status != VO_MUP_SENDING || step.kind != VO_MUP_SEND)
            .map(|(when, step)| (((when - 100.0) * 1e3).round() / 1e3, part(step)))
            .collect()
    }
}

impl Update {
    fn step_for_tests() -> Step {
        Step {
            kind: 9,
            status: 9,
            value: 9,
            len: 9,
            data: [9; PIECE],
            wait: 9.0,
            percent: 9.0,
        }
    }
}

#[test]
fn the_crc_is_ymodems() {
    assert_eq!(crc(b"123456789"), 0x31c3);
}

#[test]
fn a_loader_gets_the_whole_file_as_qidis_module_sends_it() {
    let mut driver = Driver::new();
    assert_eq!(driver.run(true, |_, _| Some(ACK), true), VO_MUP_DONE);
    assert_eq!(&driver.written[..14], b"fw.bin\x00116736\x00");
    assert_eq!(driver.written[SHORT_BLOCK..SHORT_BLOCK + IMAGE], driver.image);
    assert!(driver.written[SHORT_BLOCK + IMAGE..].iter().all(|byte| *byte == 0));
    assert_eq!(driver.packets.len(), 117);
    assert_eq!(
        (
            driver.packets[0],
            driver.packets[1],
            driver.packets[115],
            driver.packets[116]
        ),
        (1, 2, 4, 1)
    );
    let frames = driver.frames();
    assert_eq!(
        frames[..5],
        [
            (0.0, vec![0xfa, 0, 0x50, 2, 0x4c]),
            (0.5, vec![0xfa, 0, 0xa6, 2, 0xa2]),
            (1.0, vec![0xfa, 1, 0x50, 1, 0x4c]),
            (4.0, vec![VO_MUP_BAUD as u8, 2]),
            (4.2, vec![VO_MUP_PASS as u8, 1]),
        ]
    );
    let after: Vec<_> = frames[5..].iter().map(|(_, frame)| frame.clone()).collect();
    assert_eq!(
        after,
        [
            vec![VO_MUP_PASS as u8, 0],
            vec![VO_MUP_BAUD as u8, 1],
            vec![0xfa, 1, 0x37, 0x32],
            vec![VO_MUP_PASS as u8, 0],
            vec![VO_MUP_BAUD as u8, 1],
            vec![0xfa, 0, 0xa6, 3, 0xa3],
            vec![0xfa, 0, 0x50, 3, 0x4d],
        ]
    );
    assert!((frames[7].0 - frames[6].0 - 10.0).abs() < 1e-9);
}

#[test]
fn a_loader_that_does_not_ask_gets_the_first_packet_three_times() {
    let mut driver = Driver::new();
    assert_eq!(driver.run(false, |_, _| None, true), VO_MUP_NO_LOADER);
    assert!((driver.now - 100.0 - 4.2 - 20.0 - 0.55).abs() < 1e-6);
    assert_eq!(
        driver
            .went
            .iter()
            .filter(|(_, step)| step.len > 0 && step.data[..3] == [1, 0, 0xff])
            .count(),
        3
    );
    assert_eq!(driver.frames().last().unwrap().1, [0xfa, 0, 0x50, 3, 0x4d]);
}

#[test]
fn a_packet_that_is_not_answered_is_sent_again() {
    for reply in [None, Some(0x15), Some(0x18), Some(READY)] {
        let mut driver = Driver::new();
        // The answer to one in ten tries gets lost
        let status = driver.run(
            true,
            |packet, tries| {
                if packet % 10 == 3 && tries < 4 {
                    reply
                } else {
                    Some(ACK)
                }
            },
            true,
        );
        assert_eq!(status, VO_MUP_DONE);
        assert_eq!(driver.packets.len(), 117);
    }
}

#[test]
fn a_loader_that_stops_ends_it() {
    let mut driver = Driver::new();
    assert_eq!(
        driver.run(true, |packet, _| (packet < 50).then_some(ACK), true),
        VO_MUP_STOPPED
    );
    assert_eq!(driver.packets.len(), 50);
    assert_eq!(
        driver.frames()[5..]
            .iter()
            .map(|(_, frame)| frame.clone())
            .collect::<Vec<_>>(),
        [
            vec![VO_MUP_PASS as u8, 0],
            vec![VO_MUP_BAUD as u8, 1],
            vec![0xfa, 0, 0xa6, 3, 0xa3],
            vec![0xfa, 0, 0x50, 3, 0x4d],
        ]
    );
}

#[test]
fn a_driver_that_starts_without_the_last_answer_is_back() {
    let mut driver = Driver::new();
    assert_eq!(
        driver.run(true, |packet, _| (packet < 116).then_some(ACK), true),
        VO_MUP_DONE
    );
}

#[test]
fn a_driver_that_does_not_come_back_is_asked_for_a_minute() {
    let mut driver = Driver::new();
    assert_eq!(driver.run(true, |_, _| Some(ACK), false), VO_MUP_NOT_BACK);
    assert_eq!(
        driver
            .frames()
            .iter()
            .filter(|(_, frame)| frame[..] == [0xfa, 1, 0x37, 0x32])
            .count(),
        17
    );
}

#[test]
fn only_this_drivers_status_says_it_is_back() {
    let mut driver = Driver::new();
    let state = driver.memory.as_mut_ptr().cast();
    // SAFETY: set up.
    let update = unsafe { update(state) }.unwrap();
    update.sent_all(0.0);
    update.at = 3;
    for frame in [
        &[0xfb, 3, STATUS, 1, 0x36][..],
        &[0xfb, 1, 0x40, 1, 0x3d],
        &[0xfb, 1, STATUS, 1, 0],
        &[0xfb],
        &[],
    ] {
        update.reply(1.0, frame);
        assert_eq!(update.phase, Phase::Starting);
    }
    update.reply(1.0, &[0xfb, 1, STATUS, 9, 0x3c]);
    assert_eq!((update.phase, update.status), (Phase::After, VO_MUP_DONE));
}

#[test]
fn an_answer_to_an_earlier_try_does_not_cut_a_packet_short() {
    let mut driver = Driver::new();
    let mut steps = 0;
    while driver.next().kind != VO_MUP_SEND || driver.next().status != VO_MUP_SENDING {
        driver.now += 0.01;
        steps += 1;
        assert!(steps < 2000);
    }
    driver.hear(ACK);
    let state = driver.memory.as_mut_ptr().cast();
    // SAFETY: set up.
    assert_eq!(unsafe { update(state) }.unwrap().packet, 0);
}

#[test]
fn a_file_of_another_size_or_a_name_that_does_not_fit_is_refused() {
    let mut driver = Driver::new();
    assert_eq!(driver.init(1, NAME, IMAGE - 1), -1);
    assert_eq!(driver.init(1, NAME, IMAGE + 1024), -1);
    assert_eq!(driver.init(1, b"", IMAGE), -1);
    assert_eq!(driver.init(1, b"a\0b", IMAGE), -1);
    assert_eq!(driver.init(1, &[b'a'; 121], IMAGE), -1);
    assert_eq!(driver.init(1, &[b'a'; 120], IMAGE), 0);
    assert_eq!(driver.init(0, NAME, IMAGE), -1);
    assert_eq!(driver.init(255, NAME, IMAGE), -1);
}
