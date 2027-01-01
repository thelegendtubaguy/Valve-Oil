//! `installer/tests/klipper/test_box_rfid.py` reads and writes a tag of every layout through the whole reader. The tests
//! here are for what it can't reach: the ciphers against their standards, a reader's replies at their worst, and the
//! two threads.

use super::card::{Ack, Tag, AREA, MEMORY};
use super::crypto::{aes128_decrypt, aes128_encrypt, hmac, sha256};
use super::ident::Ident;
use super::layout::{self, Color, Spool};
use super::link::*;
use super::slot::{looks_away, SlotRead, ACCEPTED, LOOKED, NO_TAG};
use crate::tests::Rng;

use core::ffi::c_void;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;

fn hex(text: &str) -> Vec<u8> {
    (0..text.len())
        .step_by(2)
        .map(|at| u8::from_str_radix(&text[at..at + 2], 16).unwrap())
        .collect()
}

fn array<const N: usize>(text: &str) -> [u8; N] {
    hex(text).try_into().unwrap()
}

#[test]
fn ciphers_match_their_standards() {
    // FIPS 197, appendix C.1
    let key = array("000102030405060708090a0b0c0d0e0f");
    let (plain, sealed) = (
        array("00112233445566778899aabbccddeeff"),
        array("69c4e0d86a7b0430d8cdb78070b4c55a"),
    );
    assert_eq!(aes128_encrypt(&key, &plain), sealed);
    assert_eq!(aes128_decrypt(&key, &sealed), plain);
    // FIPS 180-4's examples, of one block and of two, and the lengths around a block's end
    assert_eq!(
        sha256(&[b"a", b"bc"]).to_vec(),
        hex("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
    );
    assert_eq!(
        sha256(&[b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq"]).to_vec(),
        hex("248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1")
    );
    assert_eq!(
        sha256(&[&[b'a'; 64]]).to_vec(),
        hex("ffe054fe7ae0cb6dc65c3af9b61d5209f439851db43d0ba5997337df154668eb")
    );
    // RFC 4231, test case 2
    assert_eq!(
        hmac(b"Jefe", [b"what do ya want ", b"for ", b"nothing?"]).to_vec(),
        hex("5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843")
    );
}

#[test]
fn keys_come_from_the_uid() {
    let uid = [0xc0, 0xff, 0xee, 0x42];
    assert_eq!(layout::creality_key(&uid).to_vec(), hex("019c0258bc0b"));
    for (sector, key) in [(0, "267c6ee8eb5d"), (1, "ef4949fdfa0b"), (15, "f6a8b07e5e33")] {
        assert_eq!(layout::snapmaker_key(uid, sector).to_vec(), hex(key));
    }
    for (sector, key) in [
        (0, "025adb32bb14"),
        (1, "f6102dd00608"),
        (4, "d2bcd5f94e1f"),
        (15, "eefaa65b2137"),
    ] {
        assert_eq!(layout::bambu_key(uid, sector).to_vec(), hex(key));
    }
}

#[test]
fn a_tag_turns_away_within_a_known_number_of_looks() {
    // 100 mm at 60 and at 150 mm/s, from a standstill at 300 mm/s2, and speeds that make no sense
    assert_eq!(looks_away(60.0, 300.0), 6);
    assert_eq!(looks_away(150.0, 300.0), 5);
    assert_eq!(looks_away(10.0, 400.0), 34);
    for (speed, accel) in [(0.0, 300.0), (f64::NAN, 1.0), (-5.0, -1.0), (1e-9, 1e-9)] {
        assert!((5..=128).contains(&looks_away(speed, accel)));
    }
}

#[test]
fn every_filament_reads_back_from_its_block() {
    let colors: [Color; 4] = [[1, 2, 3], [0, 0, 0], [255, 254, 253], [9, 9, 9]];
    for letter in b'A'..=b'Z' {
        for number in [0, 9, 10, 99] {
            let id = [b'Q', b'F', letter, b'0' + number / 10, b'0' + number % 10];
            for count in 1..=4 {
                let block = layout::qidi_block(&id, &colors[..count]).unwrap();
                assert!(layout::is_qidi(&block));
                let (read, held, held_count) = layout::qidi_filament(&block);
                assert_eq!((read, held_count), (id, count));
                assert_eq!(held[..count], colors[..count]);
            }
        }
    }
    for id in [&b"QFA0"[..], b"QFa00", b"QFA0x", b"XXA00", b"QFA000"] {
        assert_eq!(layout::qidi_block(id, &colors), None);
    }
}

/// A tag's sizes and data, as its commands see it.
struct Fake {
    uid: Vec<u8>,
    /// Pages, or a MIFARE Classic's blocks behind the default key.
    memory: Vec<u8>,
    classic: bool,
    opened: bool,
    pending: Option<usize>,
}

impl Fake {
    fn ntag(user: &[u8]) -> Self {
        let mut memory = vec![0; 540];
        memory[..16].copy_from_slice(&hex("04a1b2c3d4e5f60708480000e1103e00"));
        memory[16..16 + user.len()].copy_from_slice(user);
        memory[0x83 * 4..0x84 * 4].copy_from_slice(&[4, 0, 0, 0xff]);
        Self {
            uid: hex("04a1b2c3d4e5f6"),
            memory,
            classic: false,
            opened: false,
            pending: None,
        }
    }

    fn classic(block4: &[u8]) -> Self {
        let mut memory = vec![0; 1024];
        memory[64..64 + block4.len()].copy_from_slice(block4);
        Self {
            uid: hex("c0ffee42"),
            memory,
            classic: true,
            opened: false,
            pending: None,
        }
    }

    /// The reply's message ID, status and data for a command's bytes after the oid.
    fn answer(&mut self, command: u8, data: &[u8]) -> (u8, u8, Vec<u8>) {
        if command == COMMANDS[0] {
            self.opened = false;
            let sak = if self.classic { 8 } else { 0 };
            return (REPLIES[0], 1, Ident::of(&self.uid, sak).unwrap().0.to_vec());
        }
        if command == COMMANDS[2] {
            return (REPLIES[2], 1, self.memory[64..80].to_vec());
        }
        let frame = &data[2..];
        let reply = |ok: bool, opened: bool, bits: usize, bytes: &[u8]| {
            let status2 = if opened { 8 } else { 0 };
            let mut data = vec![if ok { 0 } else { 0x20 }, status2, bits as u8, (bits >> 8) as u8];
            data.extend(bytes);
            (REPLIES[1], u8::from(ok), data)
        };
        let at = usize::from(*frame.get(1).unwrap_or(&0));
        if data[0] == 0x0e {
            self.opened = self.classic && frame[2..8] == [0xff; 6];
            return reply(self.opened, self.opened, 0, &[]);
        }
        if let Some(block) = self.pending.take() {
            self.memory[16 * block..16 * block + 16].copy_from_slice(frame);
            return reply(false, true, 4, &[10]);
        }
        match (frame[0], self.classic) {
            (0x30, true) if self.opened => reply(true, true, 128, &self.memory[16 * at..16 * at + 16]),
            (0xa0, true) if self.opened => {
                self.pending = Some(at);
                reply(false, true, 4, &[10])
            }
            (0x60, false) => reply(true, false, 64, &hex("0053040201001103")),
            (0x30, false) if 4 * at + 16 <= self.memory.len() => {
                reply(true, false, 128, &self.memory[4 * at..4 * at + 16])
            }
            (0xa2, false) if 4 * at + 4 <= self.memory.len() => {
                self.memory[4 * at..4 * at + 4].copy_from_slice(&frame[2..6]);
                reply(false, false, 4, &[10])
            }
            _ => reply(false, false, 0, &[]),
        }
    }
}

const COMMANDS: [u8; 3] = [90, 91, 92];
const REPLIES: [u8; 3] = [100, 101, 102];
const OID: u8 = 5;

/// What chelper's `serialqueue_send` was given.
type Sent = Mutex<Vec<Vec<u8>>>;

unsafe extern "C" fn send(queue: *mut c_void, _: *mut c_void, data: *const u8, len: i32, _: u64, _: u64, _: u64) {
    // SAFETY: the rig's own queue, and a whole message.
    let (queue, message) = unsafe { (&*queue.cast::<Sent>(), core::slice::from_raw_parts(data, len as usize)) };
    queue.lock().unwrap().push(message.to_vec());
    let reader = STOPPED_IN_SEND.replace(core::ptr::null_mut());
    if !reader.is_null() {
        // SAFETY: the test's own reader, which is there until the test ends.
        unsafe { vo_tag_stop(reader) };
    }
}

std::thread_local! {
    /// A reader to stop as it sends, as when the caller stops it while the serial thread is at its walk.
    static STOPPED_IN_SEND: core::cell::Cell<*mut c_void> = const { core::cell::Cell::new(core::ptr::null_mut()) };
}

/// A reader in memory as Klippy gives it, on a link that keeps what is sent.
struct Rig {
    state: Vec<u64>,
    sent: Box<Sent>,
    now: f64,
}

impl Rig {
    fn new(commands: [bool; 3]) -> Self {
        let mut rig = Self {
            state: vec![0; vo_tag_bytes().div_ceil(8)],
            sent: Box::default(),
            now: 10.0,
        };
        let prefix = |has: bool, message: u8| {
            let mut bytes = [0; 8];
            bytes[..2].copy_from_slice(&[message, OID]);
            Prefix {
                len: if has { 2 } else { 0 },
                bytes,
            }
        };
        let link = Link {
            serialqueue: (&raw mut *rig.sent).cast(),
            command_queue: core::ptr::null_mut(),
            send: Some(send),
            commands: core::array::from_fn(|i| prefix(commands[i], COMMANDS[i])),
            replies: core::array::from_fn(|i| prefix(commands[i], REPLIES[i])),
        };
        // SAFETY: `state` has that many bytes and `link` is a whole struct.
        let result = unsafe { vo_tag_init(rig.state(), 8 * rig.state.len(), &raw const link) };
        assert_eq!(result, 0);
        rig
    }

    fn state(&mut self) -> *mut c_void {
        self.state.as_mut_ptr().cast()
    }

    fn start(&mut self, what: i32, ident: Option<Ident>, data: &[u8], openspool: bool) -> i32 {
        let ident = ident.map_or(core::ptr::null(), |ident| Box::leak(Box::new(ident.0)).as_ptr());
        // SAFETY: a reader set up above, 20 bytes or null, and a whole slice.
        unsafe {
            vo_tag_start(
                self.state(),
                what,
                ident,
                i32::from(openspool),
                data.as_ptr(),
                data.len(),
            )
        }
    }

    fn step(&mut self) -> Out {
        let mut out = Out::new(-1, 0.0);
        let now = self.now;
        // SAFETY: a reader set up above.
        assert_eq!(unsafe { vo_tag_step(self.state(), now, &raw mut out) }, 0);
        out
    }

    fn found(&mut self) -> &Found {
        // SAFETY: a reader set up above, and no walk writes to it while the caller looks.
        unsafe { &*vo_tag_found(self.state()) }
    }

    /// The board's reply, whole as the serial thread has it.
    fn reply(&mut self, message: u8, status: u8, data: &[u8]) {
        let mut block = vec![(data.len() + 9) as u8, 0x10, message, OID, status, data.len() as u8];
        block.extend(data);
        block.extend([0, 0, 0x7e]);
        self.block(REPLIES.iter().position(|&reply| reply == message).unwrap(), &block);
    }

    fn block(&mut self, which: usize, block: &[u8]) {
        let now = self.now;
        // SAFETY: a reader set up above, and a whole slice.
        unsafe {
            let sink = vo_tag_sink_of(self.state(), which as i32);
            vo_tag_sink(sink, now, block.as_ptr(), block.len() as i32);
        }
    }

    fn sent(&mut self) -> Option<Vec<u8>> {
        let mut sent = self.sent.lock().unwrap();
        (!sent.is_empty()).then(|| sent.remove(0))
    }

    /// Runs the walk under way against `fake`, answering each look with its own block.
    fn run(&mut self, fake: &mut Fake) {
        for _ in 0..20_000 {
            let out = self.step();
            if out.doing == DONE {
                return;
            }
            if out.doing == QUESTION {
                let tag = self.found().tag;
                let (status, block) = (
                    i32::from(tag.is_tag()),
                    if tag.has_block != 0 { tag.block } else { [0; 16] },
                );
                let now = self.now;
                // SAFETY: a reader set up above, and 16 bytes.
                assert_eq!(
                    unsafe { vo_tag_answer(self.state(), now, status, 0, block.as_ptr(), 16) },
                    0
                );
                continue;
            }
            assert_eq!(out.doing, WAITING);
            let mut answered = false;
            while let Some(message) = self.sent() {
                let data = message.get(3..).unwrap_or(&[]);
                let (reply, status, data) = fake.answer(message[0], data);
                self.reply(reply, status, &data);
                answered = true;
            }
            if !answered {
                self.now += out.wait.max(0.001);
            }
        }
        panic!("the walk never ended");
    }
}

const ALL: [bool; 3] = [true; 3];

#[test]
fn a_slots_read_takes_two_looks_that_agree() {
    let block = layout::qidi_block(b"QFA07", &[[1, 2, 3]]).unwrap();
    for (mut fake, what) in [
        (Fake::classic(&block), SLOT),
        (Fake::ntag(&block), SLOT),
        (Fake::classic(&block), QIDI_SLOT),
    ] {
        let mut rig = Rig::new(ALL);
        assert_eq!(rig.start(what, None, &[], false), 0);
        rig.run(&mut fake);
        let slot = rig.found().slot;
        assert_eq!((slot.end, slot.block, slot.looks), (ACCEPTED, block, 2));
        assert_eq!(slot.confirmed, i32::from(what == SLOT));
    }
}

#[test]
fn a_tag_that_is_written_reads_back() {
    let area: [u8; AREA] = core::array::from_fn(|i| {
        let block = layout::qidi_block(b"QFB12", &[[9, 8, 7]]).unwrap();
        let name = layout::name_field("Shop PLA").unwrap();
        *block.iter().chain(&name).nth(i).unwrap()
    });
    for mut fake in [Fake::classic(&[]), Fake::ntag(&[3, 0, 0xfe, 0])] {
        let mut rig = Rig::new(ALL);
        assert_eq!(rig.start(LOOK, None, &[], false), 0);
        rig.run(&mut fake);
        let ident = rig.found().tag.ident;
        assert_eq!(rig.start(WRITE, Some(Ident(ident)), &area, false), 0);
        rig.run(&mut fake);
        let (written, verified) = (rig.found().check.written, rig.found().check.verified);
        assert_eq!((written, verified), (1, 1));
        let first = if fake.classic { 64 } else { 16 };
        assert_eq!(fake.memory[first..first + AREA], area);
        let acks = rig.found().acks;
        let taken = |ack: &&Ack| ack.bits == 4 && ack.data[0] == 10;
        assert_eq!(
            acks.each[..acks.count as usize].iter().filter(taken).count(),
            if fake.classic { 6 } else { 12 }
        );
    }
}

#[test]
fn an_openspool_record_reads_back() {
    let spool = Spool {
        name: "Bambu PLA \"Silk\" \u{1f9f5}",
        vendor: "Bambu",
        kind: "PLA",
        low: "190",
        high: "240",
    };
    let colors = [[1, 2, 3], [4, 5, 6]];
    let mut message = [0; 888];
    let len = layout::openspool_message(&spool, &colors, &mut message);
    let read = layout::openspool(&message[..len]).unwrap();
    assert_eq!((read.brand.as_str(), read.kind.as_str()), ("Bambu", "PLA"));
    assert_eq!(read.material.as_str(), "PLA \"Silk\" \u{1f9f5}");
    assert_eq!(read.color_count, 2);
    assert_eq!(read.colors[..2], colors);
}

#[test]
fn a_box_that_answers_nothing_is_no_tag() {
    let mut rig = Rig::new(ALL);
    assert_eq!(rig.start(SLOT, None, &[], false), 0);
    assert_eq!(rig.start(LOOK, None, &[], false), -2, "a walk runs");
    let started = rig.now;
    let mut looks = 0;
    loop {
        let out = rig.step();
        match out.doing {
            DONE => break,
            QUESTION => {
                assert_eq!((out.what, rig.found().tag.is_tag()), (LOOKED, false));
                looks += 1;
                let now = rig.now;
                // SAFETY: a reader set up above.
                unsafe { vo_tag_answer(rig.state(), now, 0, 0, core::ptr::null(), 0) };
            }
            _ => rig.now += out.wait.max(0.001),
        }
        assert!(rig.now - started < 31.0);
    }
    assert_eq!(rig.found().slot.end, NO_TAG);
    assert_eq!(
        rig.sent.lock().unwrap().len(),
        looks,
        "one command a look, and none sent again"
    );
}

#[test]
fn replies_that_arent_whole_are_dropped() {
    let block = layout::qidi_block(b"QFA07", &[[1, 2, 3]]).unwrap();
    let mut fake = Fake::classic(&block);
    let mut rig = Rig::new(ALL);
    assert_eq!(rig.start(READ, None, &[], false), 0);
    rig.step();
    let good = [29, 0x10, REPLIES[0], OID, 1, 20, 0, 0, 0, 0, 0, 0, 0, 0];
    for bad in [
        &[][..],
        &[5],
        &good[..6],
        &good,
        &[9, 0x10, REPLIES[0], OID, 1, 0, 0, 0, 0x7e, 1],
    ] {
        rig.block(0, bad);
    }
    // Another command's reply answers nothing, and neither does one no walk waits for.
    rig.reply(REPLIES[1], 1, &[0, 0, 0, 0]);
    assert!(rig.step().doing == WAITING);
    rig.run(&mut fake);
    assert_eq!(rig.found().tag.block, block);
    rig.reply(REPLIES[0], 1, &[0; 20]);
    assert_eq!(rig.step().doing, DONE);
}

/// Whatever a reader and a tag send, a walk ends, in time, and never reads past what it was given.
#[test]
fn any_replies_end_a_walk() {
    let mut rng = Rng(0x0dd);
    let mut below = |n: usize| (rng.next_u64() % n as u64) as usize;
    for round in 0..3_000 {
        let mut rig = Rig::new([ALL, ALL, [false, false, true], [true, false, false]][below(4)]);
        let what = 1 + below(8) as i32;
        let mut data = vec![
            0;
            if what == WRITE && below(2) == 0 {
                4 * (1 + below(222))
            } else {
                AREA
            }
        ];
        data.iter_mut().for_each(|byte| *byte = below(256) as u8);
        let openspool = what == WRITE && data.len() != AREA;
        let ident = Ident::of(
            &hex("04a1b2c3d4e5f6")[..if below(2) == 0 { 7 } else { 4 }],
            [0, 8, 0x20][below(3)],
        );
        assert_eq!(rig.start(what, ident, &data, openspool), 0);
        let held: [u8; AREA] = core::array::from_fn(|_| below(256) as u8);
        let mut fake = if below(2) == 0 {
            Fake::classic(&held[..16])
        } else {
            Fake::ntag(&held)
        };
        let started = rig.now;
        let mut steps = 0;
        loop {
            steps += 1;
            assert!(steps < 200_000 && rig.now - started < 400.0, "round {round}");
            let out = rig.step();
            if out.doing == DONE {
                break;
            }
            if below(3_000) == 0 {
                // SAFETY: a reader set up above.
                unsafe { vo_tag_stop(rig.state()) };
                assert_eq!(rig.step().doing, DONE);
                break;
            }
            if out.doing == QUESTION {
                let (now, len) = (rig.now, below(45));
                // SAFETY: a reader set up above, and as many bytes.
                unsafe { vo_tag_answer(rig.state(), now, below(3) as i32, 0, data.as_ptr(), len) };
                continue;
            }
            rig.now += out.wait.max(0.0001);
            while let Some(message) = rig.sent() {
                let (reply, mut status, mut answer) = fake.answer(message[0], message.get(3..).unwrap_or(&[]));
                match below(6) {
                    0 => answer.iter_mut().for_each(|byte| *byte = below(256) as u8),
                    1 => answer.truncate(below(answer.len() + 1)),
                    2 => status = below(128) as u8,
                    3 => continue,
                    _ => {}
                }
                rig.reply(reply, status, &answer);
            }
        }
    }
}

#[test]
fn the_serial_thread_reads_a_tag_while_the_main_thread_looks_on() {
    let block = layout::qidi_block(b"QFA07", &[[1, 2, 3]]).unwrap();
    struct Shared(*mut c_void);
    // SAFETY: the library's calls take one reader from these two threads.
    unsafe impl Sync for Shared {}
    let mut rig = Rig::new(ALL);
    let state = Shared(rig.state());
    let (sent, over) = (&*rig.sent, AtomicBool::new(false));
    std::thread::scope(|scope| {
        let (state, over) = (&state, &over);
        scope.spawn(move || {
            let mut fake = Fake::ntag(&block);
            while !over.load(Ordering::Acquire) {
                let Some(message) = sent.lock().unwrap().pop() else {
                    std::thread::yield_now();
                    continue;
                };
                let (reply, status, data) = fake.answer(message[0], message.get(3..).unwrap_or(&[]));
                let mut whole = vec![(data.len() + 9) as u8, 0x10, reply, OID, status, data.len() as u8];
                whole.extend(data);
                whole.extend([0, 0, 0x7e]);
                let which = i32::from(reply - REPLIES[0]);
                // SAFETY: a reader set up above, whose sinks only this thread uses.
                unsafe { vo_tag_sink(vo_tag_sink_of(state.0, which), 10.0, whole.as_ptr(), whole.len() as i32) };
            }
        });
        for _ in 0..500 {
            // SAFETY: a reader set up above, which only this thread starts and steps.
            unsafe {
                assert_eq!(
                    vo_tag_start(state.0, READ, core::ptr::null(), 0, core::ptr::null(), 0),
                    0
                );
                let mut out = Out::new(-1, 0.0);
                while out.doing != DONE {
                    assert_eq!(vo_tag_step(state.0, 10.0, &raw mut out), 0);
                }
                let tag: Tag = (*vo_tag_found(state.0)).tag;
                assert_eq!((tag.has_block, tag.block), (1, block));
            }
        }
        over.store(true, Ordering::Release);
    });
}

#[test]
fn a_reader_stopped_while_it_sends_starts_again() {
    let mut rig = Rig::new([true; 3]);
    assert_eq!(rig.start(LOOK, None, &[], false), 0);
    STOPPED_IN_SEND.set(rig.state());
    rig.step();
    assert!(STOPPED_IN_SEND.get().is_null() && rig.sent().is_some());
    assert_eq!(rig.start(LOOK, None, &[], false), 0);
    assert_eq!(rig.start(LOOK, None, &[], false), -2);
}

#[test]
fn calls_with_nothing_to_work_on_are_refused() {
    let null = core::ptr::null_mut();
    let mut out = Out::new(7, 0.0);
    let mut state = vec![0u64; vo_tag_bytes().div_ceil(8)];
    let (bytes, state) = (8 * state.len(), state.as_mut_ptr().cast::<c_void>());
    // SAFETY: each pointer is null or to a whole buffer.
    unsafe {
        assert_eq!(vo_tag_init(null, bytes, core::ptr::null()), -1);
        assert_eq!(vo_tag_init(state, bytes - 8, core::ptr::null()), -1);
        for reader in [null, state] {
            assert_eq!(
                vo_tag_start(reader, LOOK, core::ptr::null(), 0, core::ptr::null(), 0),
                -1
            );
            assert_eq!(vo_tag_step(reader, 0.0, &raw mut out), -1);
            assert_eq!(vo_tag_answer(reader, 0.0, 1, 0, core::ptr::null(), 0), -1);
            assert_eq!(vo_tag_write_next(reader, 1, core::ptr::null()), -1);
            assert!(vo_tag_found(reader).is_null() && vo_tag_sink_of(reader, 0).is_null());
            vo_tag_stop(reader);
            vo_tag_spool_stopped(reader);
            vo_tag_spool_turns(reader, core::ptr::null(), 0);
        }
        vo_tag_sink(null, 0.0, core::ptr::null(), 5);
        assert_eq!(vo_tag_init(state, bytes, core::ptr::null()), 0);
        for what in [0, -1, 9] {
            assert_eq!(
                vo_tag_start(state, what, core::ptr::null(), 0, core::ptr::null(), 0),
                -1
            );
        }
        for what in [INSPECT, WRITE, REPORT] {
            assert_eq!(
                vo_tag_start(state, what, core::ptr::null(), 0, [0; 48].as_ptr(), 48),
                -1
            );
        }
        for (len, openspool) in [(47, 0), (0, 1), (46, 1), (892, 1)] {
            let data = [0; 892];
            assert_eq!(
                vo_tag_start(state, WRITE, [0; 20].as_ptr(), openspool, data.as_ptr(), len),
                -1
            );
        }
        assert_eq!(vo_tag_step(state, f64::NAN, &raw mut out), -1);
        assert_eq!(vo_tag_step(state, 0.0, core::ptr::null_mut()), -1);
        assert_eq!((vo_tag_step(state, 0.0, &raw mut out), out.doing), (0, DONE));
        assert_eq!(vo_tag_answer(state, 0.0, 1, 0, core::ptr::null(), 0), -1);
        assert!(vo_tag_sink_of(state, 3).is_null() && vo_tag_sink_of(state, -1).is_null());
    }
    assert_eq!(MEMORY, 1024);
    assert_eq!(SlotRead::EMPTY.end, 0);
}
