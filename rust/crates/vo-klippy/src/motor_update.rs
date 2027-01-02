//! Writes a Max 4 X or Y motor driver's firmware.
//!
//! The driver's loader, which an update never writes, takes the image over the bus as YMODEM. The mainboard only passes
//! the bytes on meanwhile. What goes out, and when, is what QIDI's upgrade_motor.so sends (the motor tests run both on
//! the same simulated driver), and what the loader takes:
//!
//! - Both drivers are told to be quiet, in the two forms their firmwares know, and this one to start its loader.
//! - Three seconds later the mainboard goes to 115200 baud and passes bytes on.
//! - The loader asks with a `C`. The first packet has the file's name and size, 114 have the image, then come an
//!   end-of-file byte and an empty packet. Each goes out in pieces of 56 bytes, 10 ms apart, and is answered with an
//!   ACK. One that isn't is sent again after 5 s, three times.
//! - Ten seconds after the last one the driver is asked for its status every 3 s, for up to a minute. Any answer means
//!   its firmware runs. Which one is for Klippy to read.
//!
//! A driver whose power is cut before the last packet starts its loader again and waits for a whole file, so a transfer
//! can always be run again (openspec/observations/qidi-platform.md). The loader refuses a packet it has already, so one
//! whose ACK got lost ends the transfer, and the next one works.
//!
//! Klippy does what `vo_mup_next` says, hands over what the mainboard heard, and keeps everyone else off the bus until
//! it is over. Whatever happens, the mainboard is then back to normal and the drivers may speak again.

use core::ffi::{c_char, c_void, CStr};
use core::slice;

use crate::motor_bus::{whole_reply, write_frame, MAX_FRAME};

/// "VOMU", which `vo_mup_init` writes and every other call checks.
const MAGIC: u32 = 0x564f_4d55;
/// The driver's flash from the end of its loader to its settings. Every image fills it.
pub const IMAGE: usize = 116_736;
/// The most `cl_send` takes with one command.
const PIECE: usize = 56;
const BLOCK: usize = 1024;
const SHORT_BLOCK: usize = 128;
/// A packet's start, number, and number inverted before its data, and a CRC after it.
const LONGEST: usize = BLOCK + 5;
const SHORT: u8 = 0x01;
const LONG: u8 = 0x02;
const END_OF_FILE: u8 = 0x04;
const ACK: u8 = 0x06;
const READY: u8 = b'C';
/// The packets: the file's name and size, the image, the end of the file, and the empty one.
const END: u32 = (IMAGE / BLOCK) as u32 + 1;
const LAST: u32 = END + 1;

const NORMAL_BAUD: u32 = 38_400;
const LOADER_BAUD: u32 = 115_200;
const ALL: u8 = 0;
const STATUS: u8 = 0x37;
/// Starts the loader, silences the drivers, or lets them speak again, by the byte after it.
const MODE: u8 = 0x50;
/// The same for hardware 1.3.
const MODE_13: u8 = 0xa6;
const LOADER: u8 = 1;
const QUIET: u8 = 2;
const SPEAK: u8 = 3;

const BETWEEN_PIECES: f64 = 0.010;
const BEFORE_PACKET: f64 = 0.001;
const ACK_TIME: f64 = 5.0;
const TRIES: u32 = 4;
const STARTS_IN: f64 = 10.0;
const ASK_AGAIN: f64 = 3.0;
const STARTS_BY: f64 = 60.0;

/// What Klippy does next, `vo_mup_step.kind`.
pub const VO_MUP_WAIT: i32 = 0;
pub const VO_MUP_SEND: i32 = 1;
pub const VO_MUP_BAUD: i32 = 2;
pub const VO_MUP_PASS: i32 = 3;
pub const VO_MUP_OVER: i32 = 4;

/// How it stands, `vo_mup_step.status`.
pub const VO_MUP_PREPARING: i32 = 0;
pub const VO_MUP_SENDING: i32 = 1;
pub const VO_MUP_STARTING: i32 = 2;
pub const VO_MUP_DONE: i32 = 3;
pub const VO_MUP_NO_LOADER: i32 = 4;
pub const VO_MUP_STOPPED: i32 = 5;
pub const VO_MUP_NOT_BACK: i32 = 6;

/// What Klippy does next, `struct vo_mup_step`.
#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Step {
    pub kind: i32,
    pub status: i32,
    /// The baud rate, or whether the mainboard passes bytes on.
    pub value: u32,
    pub len: u32,
    pub data: [u8; PIECE],
    /// Seconds until Klippy asks again, for a wait.
    pub wait: f64,
    pub percent: f64,
}

#[derive(Clone, Copy, PartialEq, Debug)]
#[repr(u32)]
enum Phase {
    /// What goes out before the transfer and after it, one after the other.
    Before,
    /// The loader hasn't asked yet.
    Asked,
    Sending,
    Waiting,
    Starting,
    After,
    Over,
}

#[repr(C)]
struct Update {
    magic: u32,
    address: u8,
    phase: Phase,
    status: i32,
    /// When the next thing is due.
    due: f64,
    /// Which step of Before or After.
    at: u32,
    packet: u32,
    sent: u32,
    len: u32,
    tries: u32,
    until: f64,
    header: [u8; SHORT_BLOCK],
    buffer: [u8; LONGEST],
}

/// CRC-16/XMODEM.
fn crc(data: &[u8]) -> u16 {
    data.iter().fold(0, |crc, byte| {
        (0..8).fold(crc ^ u16::from(*byte) << 8, |crc, _| {
            if crc & 0x8000 == 0 {
                crc << 1
            } else {
                crc << 1 ^ 0x1021
            }
        })
    })
}

/// The first packet's data: the file's name, a zero, and its size. None for a name that is empty, too long, or has a
/// zero.
fn header(name: &[u8]) -> Option<[u8; SHORT_BLOCK]> {
    const SIZE: &[u8] = b"116736";
    if name.is_empty() || name.contains(&0) {
        return None;
    }
    let mut data = [0; SHORT_BLOCK];
    data.get_mut(..name.len())?.copy_from_slice(name);
    let from = name.len() + 1;
    data.get_mut(from..from + SIZE.len())?.copy_from_slice(SIZE);
    // A zero ends the size
    (from + SIZE.len() < SHORT_BLOCK).then_some(data)
}

impl Update {
    /// Puts the packet in `buffer`.
    fn load(&mut self, image: &[u8; IMAGE]) {
        let empty = [0; SHORT_BLOCK];
        let (start, number, data): (u8, u32, &[u8]) = match self.packet {
            0 => (SHORT, 0, &self.header),
            END => {
                if let Some(first) = self.buffer.first_mut() {
                    *first = END_OF_FILE;
                }
                self.len = 1;
                return;
            }
            LAST => (SHORT, 0, &empty),
            number => {
                let from = (number as usize - 1) * BLOCK;
                (LONG, number, image.get(from..from + BLOCK).unwrap_or(&[]))
            }
        };
        let number = number as u8;
        let whole = [start, number, !number]
            .into_iter()
            .chain(data.iter().copied())
            .chain(crc(data).to_be_bytes());
        for (into, byte) in self.buffer.iter_mut().zip(whole) {
            *into = byte;
        }
        self.len = data.len() as u32 + 5;
    }

    fn begin_packet(&mut self, now: f64, image: &[u8; IMAGE]) {
        self.load(image);
        self.phase = Phase::Sending;
        self.sent = 0;
        self.due = now;
        self.until = now + ACK_TIME;
    }

    fn end(&mut self, now: f64, status: i32) {
        self.status = status;
        self.phase = Phase::After;
        self.at = 0;
        self.due = now;
    }

    fn percent(&self) -> f64 {
        match self.status {
            VO_MUP_DONE => 100.0,
            VO_MUP_STARTING | VO_MUP_NOT_BACK => 99.0,
            _ => f64::from(self.packet.saturating_sub(1)) * 99.0 / f64::from(LAST),
        }
    }

    fn step(&self, kind: i32, value: u32) -> Step {
        Step {
            kind,
            status: self.status,
            value,
            len: 0,
            data: [0; PIECE],
            wait: 0.0,
            percent: self.percent(),
        }
    }

    fn send(&self, data: &[u8]) -> Step {
        let mut step = self.step(VO_MUP_SEND, 0);
        for (into, byte) in step.data.iter_mut().zip(data) {
            *into = *byte;
        }
        step.len = data.len() as u32;
        step
    }

    fn request(&self, address: u8, function: u8, data: &[u8]) -> Step {
        let mut frame = [0; MAX_FRAME];
        let len = write_frame(address, function, data, &mut frame).unwrap_or(0);
        self.send(frame.get(..len).unwrap_or(&[]))
    }

    fn next(&mut self, now: f64, image: &[u8; IMAGE]) -> Step {
        loop {
            if now < self.due {
                let mut step = self.step(VO_MUP_WAIT, 0);
                step.wait = self.due - now;
                return step;
            }
            match self.phase {
                Phase::Before => {
                    self.at += 1;
                    let (step, pause) = match self.at {
                        1 => (self.request(ALL, MODE, &[QUIET]), 0.5),
                        2 => (self.request(ALL, MODE_13, &[QUIET]), 0.5),
                        3 => (self.request(self.address, MODE, &[LOADER]), 3.0),
                        4 => (self.step(VO_MUP_BAUD, LOADER_BAUD), 0.2),
                        _ => {
                            self.status = VO_MUP_SENDING;
                            self.phase = Phase::Asked;
                            // One that doesn't ask has had its first try
                            self.tries = 1;
                            (self.step(VO_MUP_PASS, 1), ACK_TIME)
                        }
                    };
                    self.due = now + pause;
                    return step;
                }
                // A loader that took its last byte before the mainboard listened has asked already
                Phase::Asked => {
                    self.tries += 1;
                    self.begin_packet(now, image);
                }
                Phase::Sending => {
                    let from = self.sent as usize;
                    let to = (self.len as usize).min(from + PIECE);
                    let step = self.send(self.buffer.get(from..to).unwrap_or(&[]));
                    self.sent = to as u32;
                    self.due = now + BETWEEN_PIECES;
                    if self.sent >= self.len {
                        self.phase = Phase::Waiting;
                        self.due = self.until;
                    }
                    return step;
                }
                Phase::Waiting if self.tries < TRIES => {
                    self.tries += 1;
                    self.begin_packet(now, image);
                }
                Phase::Waiting => match self.packet {
                    0 => self.end(now, VO_MUP_NO_LOADER),
                    // It has the whole image, and may have started it instead of answering
                    LAST => self.sent_all(now),
                    _ => self.end(now, VO_MUP_STOPPED),
                },
                Phase::Starting => {
                    self.at += 1;
                    let step = match self.at {
                        1 => self.step(VO_MUP_PASS, 0),
                        2 => {
                            self.due = now + STARTS_IN;
                            self.step(VO_MUP_BAUD, NORMAL_BAUD)
                        }
                        _ if now >= self.until => {
                            self.end(now, VO_MUP_NOT_BACK);
                            continue;
                        }
                        _ => {
                            self.due = (now + ASK_AGAIN).min(self.until);
                            self.request(self.address, STATUS, &[])
                        }
                    };
                    return step;
                }
                Phase::After => {
                    self.at += 1;
                    return match self.at {
                        1 => self.step(VO_MUP_PASS, 0),
                        2 => self.step(VO_MUP_BAUD, NORMAL_BAUD),
                        3 => {
                            self.due = now + 0.5;
                            self.request(ALL, MODE_13, &[SPEAK])
                        }
                        _ => {
                            self.phase = Phase::Over;
                            self.due = now + 0.05;
                            self.request(ALL, MODE, &[SPEAK])
                        }
                    };
                }
                Phase::Over => return self.step(VO_MUP_OVER, 0),
            }
        }
    }

    fn sent_all(&mut self, now: f64) {
        self.status = VO_MUP_STARTING;
        self.phase = Phase::Starting;
        self.at = 0;
        self.due = now;
        self.until = now + STARTS_BY;
    }

    /// A byte the mainboard passed on. One that comes while a packet still goes out answers an earlier try of it, and the
    /// loader answers this one too.
    fn hear(&mut self, now: f64, byte: u8, image: &[u8; IMAGE]) {
        match (self.phase, byte) {
            (Phase::Asked, READY) => {
                self.tries = 0;
                self.due = now + BEFORE_PACKET;
            }
            (Phase::Waiting, ACK) if self.packet == LAST => self.sent_all(now),
            (Phase::Waiting, ACK) => {
                self.packet += 1;
                self.tries = 1;
                self.begin_packet(now + BEFORE_PACKET, image);
            }
            _ => {}
        }
    }

    /// A frame from the bus.
    fn reply(&mut self, now: f64, frame: &[u8]) {
        let status = whole_reply(frame)
            .is_some_and(|(address, content)| address == self.address && content.first() == Some(&STATUS));
        if status && self.phase == Phase::Starting && self.at > 2 {
            self.end(now, VO_MUP_DONE);
        }
    }
}

/// # Safety
/// `state` is null or points to `vo_mup_bytes()` bytes nothing else uses while the result lives.
unsafe fn update<'a>(state: *mut c_void) -> Option<&'a mut Update> {
    let state = state.cast::<Update>();
    if state.is_null() || !state.is_aligned() {
        return None;
    }
    // SAFETY: readable as the caller says, and read before a reference makes claims about the other fields.
    if unsafe { (&raw const (*state).magic).read() } != MAGIC {
        return None;
    }
    // SAFETY: vo_mup_init wrote a whole Update, and the caller gives it to this call alone.
    Some(unsafe { &mut *state })
}

/// # Safety
/// `image` is null or points to `len` readable bytes that stay as they are while the result lives.
unsafe fn whole_image<'a>(image: *const u8, len: usize) -> Option<&'a [u8; IMAGE]> {
    if image.is_null() || len != IMAGE {
        return None;
    }
    // SAFETY: as the caller says.
    unsafe { slice::from_raw_parts(image, len) }.try_into().ok()
}

/// Bytes of caller memory, aligned to 8, an update needs.
#[unsafe(no_mangle)]
pub extern "C" fn vo_mup_bytes() -> usize {
    size_of::<Update>()
}

/// Sets up an update of the driver at `address` with a file of `size` bytes called `name`. Nothing goes out before
/// `vo_mup_next`. 0, or -1 for a file that isn't a driver's image by its size or whose name doesn't fit, or a wrong call.
///
/// # Safety
/// `state` is null or points to `bytes` writable bytes that nothing else uses, and `name` has `len` bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_mup_init(
    state: *mut c_void,
    bytes: usize,
    address: u32,
    name: *const u8,
    len: usize,
    size: usize,
) -> i32 {
    let state = state.cast::<Update>();
    if state.is_null() || !state.is_aligned() || bytes < vo_mup_bytes() || name.is_null() || size != IMAGE {
        return -1;
    }
    let Some(address) = u8::try_from(address).ok().filter(|each| (1..=254).contains(each)) else {
        return -1;
    };
    // SAFETY: as the caller says.
    let Some(header) = header(unsafe { slice::from_raw_parts(name, len) }) else {
        return -1;
    };
    // SAFETY: big enough and aligned, and nothing else uses it.
    unsafe {
        state.write(Update {
            magic: MAGIC,
            address,
            phase: Phase::Before,
            status: VO_MUP_PREPARING,
            due: 0.0,
            at: 0,
            packet: 0,
            sent: 0,
            len: 0,
            tries: 0,
            until: 0.0,
            header,
            buffer: [0; LONGEST],
        });
    }
    0
}

/// What to do at `now`. Klippy does what `step` says and asks again until it says to wait or that it's over. 0 or -1.
///
/// # Safety
/// `state` is as `vo_mup_init` left it, no other call uses it, `image` has `len` bytes, and `step` is writable.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_mup_next(
    state: *mut c_void,
    now: f64,
    image: *const u8,
    len: usize,
    step: *mut Step,
) -> i32 {
    // SAFETY: as the caller says.
    let (Some(update), Some(image)) = (unsafe { update(state) }, unsafe { whole_image(image, len) }) else {
        return -1;
    };
    if step.is_null() {
        return -1;
    }
    // SAFETY: as the caller says.
    unsafe { step.write(update.next(now, image)) };
    0
}

/// A byte the mainboard passed on. Klippy then asks what to do. 0 or -1.
///
/// # Safety
/// As `vo_mup_next`.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_mup_hear(state: *mut c_void, now: f64, byte: u32, image: *const u8, len: usize) -> i32 {
    // SAFETY: as the caller says.
    let (Some(update), Some(image)) = (unsafe { update(state) }, unsafe { whole_image(image, len) }) else {
        return -1;
    };
    update.hear(now, byte as u8, image);
    0
}

/// A frame the mainboard heard on the bus. Klippy then asks what to do. 0 or -1.
///
/// # Safety
/// As `vo_mup_next`, and `data` has `len` bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_mup_reply(state: *mut c_void, now: f64, data: *const u8, len: usize) -> i32 {
    // SAFETY: as the caller says.
    let Some(update) = (unsafe { update(state) }) else {
        return -1;
    };
    if data.is_null() {
        return -1;
    }
    // SAFETY: as the caller says.
    update.reply(now, unsafe { slice::from_raw_parts(data, len) });
    0
}

/// What the operator reads once it's over, after the motor's name, a C string that is never freed.
#[unsafe(no_mangle)]
pub extern "C" fn vo_mup_message(status: i32) -> *const c_char {
    let text: &CStr = match status {
        VO_MUP_DONE => {
            c"motor driver's firmware was written, and the driver is back. Home the printer before you move it"
        }
        VO_MUP_NO_LOADER => c"motor driver didn't take its firmware. It never answered, and nothing was written",
        VO_MUP_STOPPED => {
            c"motor driver stopped answering while its firmware was written. Don't turn the printer off. Write it again"
        }
        VO_MUP_NOT_BACK => {
            c"motor driver has all of its firmware and doesn't answer. Turn the printer off for 10 seconds, then on"
        }
        _ => c"motor driver's firmware is being written",
    };
    text.as_ptr()
}

#[cfg(test)]
mod tests;
