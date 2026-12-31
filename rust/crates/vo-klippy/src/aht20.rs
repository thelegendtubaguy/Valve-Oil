//! The AHT20-F temperature and humidity sensor in each QIDI Box, from its bus commands to a checked reading.
//!
//! Klippy's timer calls `vo_aht20_step`, sends the command it asks for without waiting, and calls again after the wait
//! it names. The Box's reply goes from the serial thread to `vo_aht20_sink`, so no Python runs for it.
//!
//! The commands, their timing, and the conversion are QIDI's `aht20_f.so`'s, as it was seen running
//! (`installer/tests/klipper/aht20_f_recording.json`). What differs is what happens to a reading that fails, since the
//! Box heater runs on this sensor. Each one is reported at once, a reply that never comes is one, and no reading is
//! ever repeated.

use core::ffi::{c_char, c_void, CStr};
use core::ptr;
use core::sync::atomic::{AtomicU32, AtomicU64, Ordering};

use crate::{block_body, MAX_PREFIX};

/// "VAHT", which `vo_aht20_init` writes and every other call checks.
const MAGIC: u32 = 0x5641_4854;

const RESET: &[u8] = &[0xba];
const MEASURE: &[u8] = &[0xac, 0x33, 0x00];
/// The status byte, 20 bits each of humidity and temperature, and their CRC.
const REPLY_BYTES: usize = 7;
const STATUS_BUSY: u8 = 0x80;

/// How long a reset takes, and a measurement before it is read.
const RESET_WAIT: f64 = 0.1;
const MEASURE_WAIT: f64 = 0.6;
/// The wait for a read's reply before the read is sent again, doubled each time after the second. A reply takes about
/// 2 ms, and the board drops one when its USB buffer is full.
const REPLY_WAIT: f64 = 0.01;
const MAX_READS: u32 = 6;
/// Measurements that fail in a row before the sensor is reset and its heat ends.
const MAX_FAILURES: u32 = 4;
/// The oldest a measurement may be when it is read. Only a main loop that was held for seconds takes this long.
const OLDEST: f64 = 3.0;
/// Between readings while the heater is off.
const OFF_WAIT: f64 = 10.0;
/// The coldest an AHT20 measures. Below it the chip answered, but not with a temperature.
const COLDEST: f64 = -40.0;

/// Nothing to report.
pub const VO_AHT20_NONE: i32 = 0;
/// `temperature` and `humidity` are a new reading.
pub const VO_AHT20_READING: i32 = 1;
/// A measurement failed, for the reason in `fault`, and the sensor has no temperature until the next reading.
pub const VO_AHT20_FAILED: i32 = 2;
/// As `VO_AHT20_FAILED`, for the fourth time in a row. The sensor is being reset, and its heater's target has to end.
pub const VO_AHT20_LOST: i32 = 3;

/// What `vo_aht20_step` asks Klippy to do, `struct vo_aht20_out`. First report `event`, then send `write` or a read,
/// then call again `wait` seconds later.
#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Out {
    pub event: i32,
    pub humidity: i32,
    pub temperature: f64,
    /// Why a measurement failed, a C string that is never freed, or null.
    pub fault: *const c_char,
    pub wait: f64,
    /// Nonzero while `wait` is an off heater's. A target set meanwhile has to end the wait.
    pub off: i32,
    pub write_len: i32,
    pub write: [u8; 4],
    pub read_len: i32,
}

impl Out {
    fn new(wait: f64) -> Self {
        Self {
            event: VO_AHT20_NONE,
            humidity: 0,
            temperature: 0.0,
            fault: ptr::null(),
            wait,
            off: 0,
            write_len: 0,
            write: [0; 4],
            read_len: 0,
        }
    }

    fn write(mut self, command: &[u8]) -> Self {
        for (into, &byte) in self.write.iter_mut().zip(command) {
            *into = byte;
            self.write_len += 1;
        }
        self
    }

    fn read(mut self) -> Self {
        self.read_len = REPLY_BYTES as i32;
        self
    }
}

/// The last reply, as the serial thread leaves it for Klippy's thread. `bytes` holds a reply's bytes from the lowest
/// up and its length in the top byte, so one load takes a whole reply. The serial thread stores it and then adds to
/// `replies` with release, and Klippy's thread loads `replies` with acquire first, so it never sees a count without
/// the reply it counts.
#[repr(C)]
struct Mailbox {
    bytes: AtomicU64,
    replies: AtomicU32,
}

impl Mailbox {
    fn put(&self, data: &[u8]) {
        let mut word = [0; 8];
        for (into, &byte) in word.iter_mut().zip(data) {
            *into = byte;
        }
        word[REPLY_BYTES] = u8::try_from(data.len()).unwrap_or(u8::MAX);
        self.bytes.store(u64::from_le_bytes(word), Ordering::Relaxed);
        // Only the serial thread adds, so a load and a store do.
        let replies = self.replies.load(Ordering::Relaxed);
        self.replies.store(replies.wrapping_add(1), Ordering::Release);
    }

    fn replies(&self) -> u32 {
        self.replies.load(Ordering::Acquire)
    }

    fn reply(&self) -> [u8; 8] {
        self.bytes.load(Ordering::Relaxed).to_le_bytes()
    }
}

/// What the next `vo_aht20_step` does.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[repr(C)]
enum Step {
    Reset,
    Measure,
    Read,
    Collect,
}

#[repr(C)]
struct Machine {
    step: Step,
    /// When this measurement was started.
    started: f64,
    /// Reads sent for this measurement, and the replies there were before the first.
    reads: u32,
    replies: u32,
    /// The measurement before got no reply, so one that comes now may be its own.
    owed: bool,
    failures: u32,
}

impl Machine {
    const fn new() -> Self {
        Self {
            step: Step::Reset,
            started: 0.0,
            reads: 0,
            replies: 0,
            owed: false,
            failures: 0,
        }
    }

    fn step(&mut self, mailbox: &Mailbox, now: f64, report_wait: f64, off: bool) -> Out {
        match self.step {
            Step::Reset => self.then(Step::Measure, RESET_WAIT).write(RESET),
            Step::Measure => {
                self.started = now;
                self.then(Step::Read, MEASURE_WAIT).write(MEASURE)
            }
            Step::Read => {
                self.reads = 0;
                self.replies = mailbox.replies();
                self.read()
            }
            Step::Collect => {
                let answered = mailbox.replies() != self.replies;
                // With a reply owed, only the last one after every read has had its time is this measurement's.
                if (!answered || self.owed) && self.reads < MAX_READS {
                    return self.read();
                }
                self.owed = !answered;
                let result = if !answered {
                    Err(c"it doesn't answer")
                } else if now - self.started > OLDEST {
                    Err(c"its reply was read too late")
                } else {
                    convert(&mailbox.reply())
                };
                self.finish(result, report_wait, off)
            }
        }
    }

    fn then(&mut self, step: Step, wait: f64) -> Out {
        self.step = step;
        Out::new(wait)
    }

    fn read(&mut self) -> Out {
        // 10, 10, 20, 40, 80, and 160 ms, as Klipper waits between the tries of a query.
        let doubled = 1u32 << self.reads.saturating_sub(1);
        self.reads += 1;
        self.then(Step::Collect, REPLY_WAIT * f64::from(doubled)).read()
    }

    fn finish(&mut self, result: Result<(f64, i32), &'static CStr>, report_wait: f64, off: bool) -> Out {
        let wait = if off { OFF_WAIT } else { report_wait };
        match result {
            Ok((temperature, humidity)) => {
                self.failures = 0;
                Out {
                    event: VO_AHT20_READING,
                    temperature,
                    humidity,
                    off: i32::from(off),
                    ..self.then(Step::Measure, wait)
                }
            }
            Err(fault) => {
                self.failures += 1;
                let failed = Out {
                    event: VO_AHT20_FAILED,
                    fault: fault.as_ptr(),
                    ..self.then(Step::Measure, 0.0)
                };
                if self.failures < MAX_FAILURES {
                    return failed;
                }
                self.failures = 0;
                Out {
                    event: VO_AHT20_LOST,
                    off: i32::from(off),
                    wait: wait.max(RESET_WAIT),
                    ..failed
                }
                .write(RESET)
            }
        }
    }
}

/// A reply's temperature and humidity, or why it has none. `reply` is as `Mailbox` keeps it, its length last.
fn convert(reply: &[u8; 8]) -> Result<(f64, i32), &'static CStr> {
    let &[status, h1, h2, both, t1, t2, crc, len] = reply;
    if usize::from(len) != REPLY_BYTES {
        return Err(c"its reply has the wrong length");
    }
    if status & STATUS_BUSY != 0 {
        return Err(c"it is still measuring");
    }
    if crc8(&[status, h1, h2, both, t1, t2]) != crc {
        return Err(c"its reply is garbled");
    }
    let humidity = i32::from_be_bytes([0, h1, h2, both]) >> 4;
    let temperature = i32::from_be_bytes([0, both & 0x0f, t1, t2]);
    let temperature = f64::from(temperature) * 200.0 / 1_048_576.0 - 50.0;
    if temperature < COLDEST {
        return Err(c"it answers with no temperature");
    }
    Ok((temperature, (humidity * 100) >> 20))
}

/// The AHT20's CRC, polynomial 0x31 from 0xff.
fn crc8(bytes: &[u8]) -> u8 {
    bytes.iter().fold(0xff, |crc, &byte| {
        (0..8).fold(
            crc ^ byte,
            |crc: u8, _| {
                if crc & 0x80 == 0 {
                    crc << 1
                } else {
                    crc << 1 ^ 0x31
                }
            },
        )
    })
}

/// One sensor in Klippy's memory. The serial thread uses `mailbox` alone, and `machine` is Klippy's thread's.
#[repr(C)]
struct Sensor {
    magic: u32,
    prefix_len: u32,
    mailbox: Mailbox,
    machine: Machine,
}

/// The sensor at `state`, or None when it is null, misaligned, or holds none.
///
/// # Safety
/// `state` is null or points to at least `vo_aht20_bytes()` readable bytes.
unsafe fn sensor(state: *mut c_void) -> Option<*mut Sensor> {
    let sensor = state.cast::<Sensor>();
    if sensor.is_null() || !sensor.is_aligned() {
        return None;
    }
    // SAFETY: readable as the caller says, and only `vo_aht20_init` writes the field.
    (unsafe { (&raw const (*sensor).magic).read() } == MAGIC).then_some(sensor)
}

/// Bytes of caller memory, aligned to 8, one sensor needs.
#[unsafe(no_mangle)]
pub extern "C" fn vo_aht20_bytes() -> usize {
    size_of::<Sensor>()
}

/// Sets up a sensor in caller memory. `prefix_len` is the bytes of the reply's msgid and oid after the block's 2-byte
/// header. Returns 0, or -1 for a null or misaligned `state`, `bytes` below `vo_aht20_bytes()`, or a `prefix_len` of 0
/// or above 8.
///
/// # Safety
/// `state` is null or points to `bytes` writable bytes, which no other call uses while this one runs.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_aht20_init(state: *mut c_void, bytes: usize, prefix_len: u32) -> i32 {
    let sensor = state.cast::<Sensor>();
    if sensor.is_null() || !sensor.is_aligned() || bytes < vo_aht20_bytes() {
        return -1;
    }
    if !(1..=MAX_PREFIX).contains(&prefix_len) {
        return -1;
    }
    let value = Sensor {
        magic: MAGIC,
        prefix_len,
        mailbox: Mailbox {
            bytes: AtomicU64::new(0),
            replies: AtomicU32::new(0),
        },
        machine: Machine::new(),
    };
    // SAFETY: the caller gives `bytes` bytes, at least a sensor's, aligned as checked.
    unsafe { sensor.write(value) };
    0
}

/// Klipper's serial-thread callback (`fastsink_cb`) for the sensor's `i2c_read_response`. A malformed block is no
/// reply.
///
/// # Safety
/// `state` is a sensor `vo_aht20_init` set up, or null, and only one thread calls this for it. `data` is null or
/// points to `len` readable bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_aht20_sink(state: *mut c_void, _eventtime: f64, data: *const u8, len: i32) {
    // SAFETY: the caller gives a sensor or null.
    let Some(sensor) = (unsafe { sensor(state) }) else {
        return;
    };
    let Ok(len) = usize::try_from(len) else {
        return;
    };
    if data.is_null() {
        return;
    }
    // SAFETY: the caller gives `len` bytes at `data`, and `prefix_len` and `mailbox` are the only fields used here,
    // which `vo_aht20_step` never borrows mutably.
    let (block, prefix_len, mailbox) = unsafe {
        (
            core::slice::from_raw_parts(data, len),
            (&raw const (*sensor).prefix_len).read(),
            &(*sensor).mailbox,
        )
    };
    let Some((&count, reply)) = block_body(block, prefix_len as usize).and_then(<[u8]>::split_first) else {
        return;
    };
    if reply.len() == usize::from(count) {
        mailbox.put(reply);
    }
}

/// Takes the sensor's next step and writes to `out` what Klippy does for it. `now` is the reactor's time in seconds,
/// so a reading that is too old by the time it is taken counts as failed. `report_wait` is the seconds between a
/// reading and the next measurement, and `off` nonzero while the sensor's heater has no target and no output, which
/// makes them 10. Returns 0, or -1 with `out` unwritten for a sensor that isn't set up, a null or misaligned `out`, a
/// `now` that isn't finite, or a `report_wait` that isn't finite and at least 0.
///
/// # Safety
/// `state` is a sensor `vo_aht20_init` set up, or null, and only one thread calls this for it. `out` is null or valid.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_aht20_step(state: *mut c_void, now: f64, report_wait: f64, off: i32, out: *mut Out) -> i32 {
    // SAFETY: the caller gives a sensor or null.
    let Some(sensor) = (unsafe { sensor(state) }) else {
        return -1;
    };
    if out.is_null() || !out.is_aligned() || !now.is_finite() || !report_wait.is_finite() || report_wait < 0.0 {
        return -1;
    }
    // SAFETY: only this thread uses `machine`, and the serial thread only the mailbox's atomics.
    let (machine, mailbox) = unsafe { (&mut (*sensor).machine, &(*sensor).mailbox) };
    let step = machine.step(mailbox, now, report_wait, off != 0);
    // SAFETY: checked non-null and aligned, and the caller gives a valid struct.
    unsafe { out.write(step) };
    0
}

#[cfg(test)]
mod tests;
