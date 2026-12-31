//! The toolhead load cell, which is the probe and Z's endstop.
//!
//! The board takes the readings, holds the zero, and stops Z itself (`firmware/thr-open/qidi_thr.c`). These functions
//! are Klippy's side of it: the commands' bytes and the replies' checks, how often a query is asked again, and what a
//! touch that ended came to. `extras/probe_air.py` sends what they say, waits where they say, and raises what they
//! refuse.
//!
//! Replies are read on Klipper's serial thread, by `vo_lc_sink`, into one mailbox each. A reply that isn't exactly
//! what the board's dictionary says it is never reaches its mailbox, so it counts as lost, and the query is asked
//! again.
//!
//! Every answer here is a value or an error. None of them guesses.

use core::ffi::{c_char, c_void, CStr};
use core::sync::atomic::{AtomicU64, Ordering};

use crate::{block_body, parse_vlq};

/// "VOLC", which `vo_lc_init` writes and every other call checks.
const MAGIC: u32 = 0x564f_4c43;
/// The CS1237's configuration as the board writes it: 1280 readings a second at a gain of 128, on the first channel.
const CONFIG: u32 = 0x3c;
/// A block of at most 64 bytes less its header and trailer.
const MAX_COMMAND: usize = 59;
/// How often a query is asked again, and how long after the first time. Klipper's `SerialRetryCommand` does the same.
/// The wait doubles each time.
const RETRIES: u32 = 5;
const RETRY_DELAY: f64 = 0.010;
/// How often the board looks for a reading while it homes, seconds.
const REST_TIME: f64 = 0.000050;
/// `fil` in the board's command, which Valve Oil's board firmware takes and doesn't use.
const FILTER: u32 = 90;
/// What the board gives the trigger synchronisation when the load cell triggers, and when it stops giving readings.
const REASON_HIT: u32 = 1;
const REASON_HOST: u32 = 2;
const REASON_PAST_END: u32 = 3;
const REASON_SENSOR: u32 = 5;
/// How far ahead of Klippy's estimate of it a board's clock may be, seconds.
const CLOCK_SLACK: f64 = 0.010;
/// The smallest and largest threshold, in microvolts. A threshold of 0 turns the board's trigger off, and no reading
/// is further from another than the chip's whole range, 39.06 mV. The board takes at most 20 mV.
const THRESHOLD_RANGE: core::ops::RangeInclusive<f64> = 1.0..=20_000.0;
const FULL_SCALE: i32 = 0x7f_ffff;
/// Millivolts for each count: half of the 5 V reference at a gain of 128.
const MILLIVOLTS: f64 = 2.5 / 128.0 / FULL_SCALE as f64 * 1000.0;
const VALID: u64 = 1 << 63;

/// A null or misaligned pointer, too few bytes, a state not set up, or an operation there isn't.
pub const VO_LC_ERR_CALL: i32 = -1;
/// A threshold the board can't use.
pub const VO_LC_ERR_THRESHOLD: i32 = -2;
/// The load cell stopped giving readings, or a board stopped answering, during the touch.
pub const VO_LC_ERR_SENSOR: i32 = -3;
/// The touch ended with a trigger the board's own account of it doesn't bear out.
pub const VO_LC_ERR_TRIGGER: i32 = -4;
/// The load cell didn't take its configuration.
pub const VO_LC_ERR_CONFIG: i32 = -5;
/// The load cell reads the end of its range, so it can't be zeroed.
pub const VO_LC_ERR_LIMIT: i32 = -6;
/// No reply to a query. The code less this is the reply's place in `Reply`.
pub const VO_LC_ERR_REPLY: i32 = -100;

/// The board's replies, in the order of `Setup::prefix_lens`.
#[repr(u32)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Reply {
    Configured,
    Config,
    Zero,
    KeptZero,
    Reading,
    HomeState,
}

const REPLIES: usize = 6;

impl Reply {
    const ALL: [Self; REPLIES] = [
        Self::Configured,
        Self::Config,
        Self::Zero,
        Self::KeptZero,
        Self::Reading,
        Self::HomeState,
    ];

    fn at(index: u32) -> Option<Self> {
        Self::ALL.get(usize::try_from(index).ok()?).copied()
    }

    const fn lost(self) -> i32 {
        VO_LC_ERR_REPLY - self as i32
    }

    /// The parameters after the reply's oid, or None unless they are exactly the ones this reply has.
    fn parse(self, message: &[u8]) -> Option<u64> {
        let (value, rest) = match self {
            Self::Configured | Self::Config => {
                let (config, rest) = parse_vlq(message)?;
                (u64::from(config), rest)
            }
            Self::Zero | Self::KeptZero | Self::Reading => {
                // 24 bits, the lowest byte first, and a byte the board leaves empty
                let (&[4, low, middle, high, _], rest) = message.split_first_chunk::<5>()? else {
                    return None;
                };
                let counts = i32::from_le_bytes([0, low, middle, high]) >> 8;
                (u64::from(counts as u32), rest)
            }
            Self::HomeState => {
                let (homing, rest) = parse_vlq(message)?;
                let (clock, rest) = parse_vlq(rest)?;
                (u64::from(homing != 0) << 32 | u64::from(clock), rest)
            }
        };
        rest.is_empty().then_some(value)
    }
}

/// Where the serial thread leaves a reply for Klippy's thread. One word carries it whole, `VALID` and the value.
#[repr(C)]
struct Mailbox {
    value: AtomicU64,
    reply: u32,
    prefix_len: u32,
}

/// `struct vo_lc_setup`.
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct Setup {
    /// The board's clock rate, Hz.
    pub frequency: f64,
    pub oid: u32,
    pub trsync_oid: u32,
    /// Microvolts from the zero that count as contact, from `vo_lc_threshold`.
    pub threshold: u32,
    /// The commands' ids in the board's dictionary, in the order of `struct vo_lc_setup`.
    pub begin: i32,
    pub read_config: i32,
    pub zero: i32,
    pub kept_zero: i32,
    pub read: i32,
    pub rest: i32,
    pub arm: i32,
    pub home_state: i32,
    /// How many bytes of a block's message are the reply's id and oid, in the order of `Reply`.
    pub prefix_lens: [u32; REPLIES],
}

/// What `vo_lc_init` sets up in Klippy's memory. The mailboxes are the only part that changes.
#[repr(C)]
struct State {
    magic: u32,
    setup: Setup,
    boxes: [Mailbox; REPLIES],
}

/// What `vo_lc_next` can be asked for, `vo_lc_run.op`.
#[repr(i32)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Op {
    /// Configure the chip and check that it took it.
    Begin = 1,
    ReadConfig,
    /// Take a new zero, which touches measure from. An error when the chip reads the end of its range.
    Zero,
    /// The zero the board holds.
    KeptZero,
    Read,
    /// Have the board watch for contact from `clock` on.
    Arm,
    /// Stop watching, and have the board say how it went.
    Disarm,
    /// Stop the readings a touch needed.
    Rest,
}

impl Op {
    fn from_code(code: i32) -> Option<Self> {
        [
            Self::Begin,
            Self::ReadConfig,
            Self::Zero,
            Self::KeptZero,
            Self::Read,
            Self::Arm,
            Self::Disarm,
            Self::Rest,
        ]
        .into_iter()
        .find(|&op| op as i32 == code)
    }

    /// The commands it sends, each with the reply it waits for.
    fn commands(self) -> &'static [(Command, Option<Reply>)] {
        match self {
            Self::Begin => &[(Command::Begin, Some(Reply::Configured))],
            Self::ReadConfig => &[(Command::ReadConfig, Some(Reply::Config))],
            Self::Zero => &[(Command::Zero, Some(Reply::Zero))],
            Self::KeptZero => &[(Command::KeptZero, Some(Reply::KeptZero))],
            Self::Read => &[(Command::Read, Some(Reply::Reading))],
            Self::Arm => &[(Command::Poll, None), (Command::Arm, None)],
            Self::Disarm => &[(Command::Disarm, None), (Command::HomeState, Some(Reply::HomeState))],
            Self::Rest => &[(Command::Rest, None)],
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Command {
    Begin,
    ReadConfig,
    Zero,
    KeptZero,
    Read,
    Poll,
    Rest,
    Arm,
    Disarm,
    HomeState,
}

/// What Klippy does next, `vo_lc_run.action`.
const DONE: i32 = 0;
const SEND: i32 = 1;
const SEND_AND_WAIT: i32 = 2;
const PAUSE: i32 = 3;

/// `struct vo_lc_run`, an operation in progress. Klippy fills `op` and `clock`, zeroes the rest, and calls
/// `vo_lc_next` until `action` is `DONE`.
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct Run {
    pub op: i32,
    /// For `Op::Arm`, the board's clock the touch starts at.
    pub clock: u32,
    pub action: i32,
    /// The command to send, for `SEND` and `SEND_AND_WAIT`.
    pub len: u32,
    pub data: [u8; 64],
    /// How long to wait, for `PAUSE`, seconds.
    pub pause: f64,
    /// Counts or a configuration, for `DONE`.
    pub value: i32,
    /// The board's account of a touch, for `vo_lc_touch`.
    pub homing: u32,
    pub trigger_clock: u32,
    /// This library's own.
    pub place: u32,
    pub asked: u32,
}

/// A command's bytes as Klipper's boards take them.
struct Encoder<'a> {
    data: &'a mut [u8; 64],
    len: usize,
}

impl Encoder<'_> {
    fn byte(&mut self, byte: u8) {
        if let Some(place) = self.data.get_mut(self.len) {
            *place = byte;
        }
        self.len += 1;
    }

    /// Klipper's `encode_int` (msgblock.c).
    fn int(&mut self, value: u32) {
        let signed = value as i32;
        for (shift, low, high) in [
            (28, -(1 << 26), 3 << 26),
            (21, -(1 << 19), 3 << 19),
            (14, -(1 << 12), 3 << 12),
            (7, -(1 << 5), 3 << 5),
        ] {
            if !(low..high).contains(&signed) {
                self.byte((value >> shift) as u8 & 0x7f | 0x80);
            }
        }
        self.byte(value as u8 & 0x7f);
    }

    fn ints(&mut self, values: &[u32]) {
        for &value in values {
            self.int(value);
        }
    }
}

impl State {
    /// The state at `state`, or None when it is null, misaligned, or not set up.
    ///
    /// # Safety
    /// `state` is null or points to `vo_lc_bytes()` bytes that are initialized and stay valid as long as the result.
    unsafe fn from_ptr<'a>(state: *const c_void) -> Option<&'a Self> {
        let state = state.cast::<Self>();
        if state.is_null() || !state.is_aligned() {
            return None;
        }
        // SAFETY: the caller gives the bytes, and every field is valid for any bits.
        let state = unsafe { &*state };
        (state.magic == MAGIC).then_some(state)
    }

    fn mailbox(&self, reply: Reply) -> &AtomicU64 {
        let [configured, config, zero, kept, reading, home] = &self.boxes;
        let mailbox = match reply {
            Reply::Configured => configured,
            Reply::Config => config,
            Reply::Zero => zero,
            Reply::KeptZero => kept,
            Reply::Reading => reading,
            Reply::HomeState => home,
        };
        &mailbox.value
    }

    fn take(&self, reply: Reply) -> Option<u64> {
        let value = self.mailbox(reply).load(Ordering::Acquire);
        (value & VALID != 0).then_some(value & !VALID)
    }

    /// Puts a command into `run`. Its parameters follow the command's place in the board's dictionary.
    fn encode(&self, command: Command, run: &mut Run) {
        let setup = &self.setup;
        let oid = setup.oid;
        let start = run.clock;
        let mut out = Encoder {
            data: &mut run.data,
            len: 0,
        };
        let id = |id: i32| id as u32;
        match command {
            Command::Begin => out.ints(&[id(setup.begin), oid, CONFIG]),
            Command::ReadConfig => out.ints(&[id(setup.read_config), oid]),
            Command::Zero => out.ints(&[id(setup.zero), oid]),
            Command::KeptZero => out.ints(&[id(setup.kept_zero), oid]),
            Command::Read => out.ints(&[id(setup.read), oid, 0, 0]),
            Command::Poll => out.ints(&[id(setup.rest), oid, (setup.frequency * REST_TIME) as u32]),
            Command::Rest => out.ints(&[id(setup.rest), oid, 0]),
            Command::Arm => out.ints(&[
                id(setup.arm),
                oid,
                start,
                setup.threshold,
                setup.trsync_oid,
                REASON_HIT,
                REASON_SENSOR,
                FILTER,
            ]),
            Command::Disarm => out.ints(&[id(setup.arm), oid, 0, 0, 0, 0, 0, 0]),
            Command::HomeState => out.ints(&[id(setup.home_state), oid]),
        }
        run.len = out.len.min(MAX_COMMAND) as u32;
    }

    /// The next thing to do. `asked` counts how often the query at `place` was sent, and `action` still holds what was
    /// done last.
    fn next(&self, op: Op, run: &mut Run) -> Result<(), i32> {
        while let Some(&(command, reply)) = op.commands().get(run.place as usize) {
            let Some(reply) = reply else {
                self.encode(command, run);
                run.action = SEND;
                run.place += 1;
                return Ok(());
            };
            if run.asked == 0 {
                // A reply to an earlier query isn't this one's
                self.mailbox(reply).store(0, Ordering::Release);
            } else if run.action != PAUSE {
                if let Some(value) = self.take(reply) {
                    Self::answered(op, reply, value, run)?;
                    run.place += 1;
                    run.asked = 0;
                    continue;
                }
                if run.asked > RETRIES {
                    return Err(reply.lost());
                }
                // The board answers before it acknowledges, so this query or its answer was lost
                run.action = PAUSE;
                run.pause = RETRY_DELAY * f64::from(1u32 << (run.asked - 1));
                return Ok(());
            }
            self.encode(command, run);
            run.action = SEND_AND_WAIT;
            run.asked += 1;
            return Ok(());
        }
        run.action = DONE;
        Ok(())
    }

    fn answered(op: Op, reply: Reply, value: u64, run: &mut Run) -> Result<(), i32> {
        run.value = value as u32 as i32;
        match (op, reply) {
            (Op::Begin, _) if value != u64::from(CONFIG) => return Err(VO_LC_ERR_CONFIG),
            (Op::Zero, _) if run.value >= FULL_SCALE || run.value < -FULL_SCALE => return Err(VO_LC_ERR_LIMIT),
            (_, Reply::HomeState) => {
                run.homing = (value >> 32) as u32;
                run.trigger_clock = value as u32;
            }
            _ => {}
        }
        Ok(())
    }

    /// The board's 64-bit clock at the trigger of a touch that ended with `reason`, or None when it ended without one.
    fn touch(&self, run: &Run, reason: u32, start: u64, now: u64) -> Result<Option<u64>, i32> {
        match reason {
            REASON_HIT => {}
            REASON_HOST | REASON_PAST_END => return Ok(None),
            _ => return Err(VO_LC_ERR_SENSOR),
        }
        // Only a disarm that got to its end has the board's account
        let finished = run.op == Op::Disarm as i32 && run.place as usize == Op::Disarm.commands().len();
        if !finished || run.homing != 0 {
            return Err(VO_LC_ERR_TRIGGER);
        }
        // The trigger is the last time before now that the board's clock had these 32 bits
        let latest = now.saturating_add((self.setup.frequency * CLOCK_SLACK) as u64);
        let ago = (latest as u32).wrapping_sub(run.trigger_clock);
        latest
            .checked_sub(u64::from(ago))
            .filter(|&clock| clock >= start)
            .map(Some)
            .ok_or(VO_LC_ERR_TRIGGER)
    }
}

/// Microvolts for the board from `delta_v` in millivolts, `[probe_air]`'s setting, or `VO_LC_ERR_THRESHOLD` for one
/// the board can't tell contact with. QIDI's module drops the fraction, so 0.0799 is 79 microvolts.
#[unsafe(no_mangle)]
pub extern "C" fn vo_lc_threshold(delta_v: f64) -> i32 {
    let microvolts = delta_v * 1000.0;
    if THRESHOLD_RANGE.contains(&microvolts) {
        microvolts as i32
    } else {
        VO_LC_ERR_THRESHOLD
    }
}

/// Millivolts at the load cell for a reading.
#[unsafe(no_mangle)]
pub extern "C" fn vo_lc_millivolts(counts: i32) -> f64 {
    f64::from(counts) * MILLIVOLTS
}

/// Bytes of caller memory, aligned to 8, the state needs.
#[unsafe(no_mangle)]
pub extern "C" fn vo_lc_bytes() -> usize {
    size_of::<State>()
}

/// Sets up `state` with empty mailboxes. Returns 0, or `VO_LC_ERR_CALL` or `VO_LC_ERR_THRESHOLD`.
///
/// # Safety
/// `state` is null or points to `bytes` writable bytes nothing else uses during the call. `setup` is null or valid.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_lc_init(state: *mut c_void, bytes: usize, setup: *const Setup) -> i32 {
    let state = state.cast::<State>();
    if state.is_null() || !state.is_aligned() || bytes < vo_lc_bytes() || setup.is_null() || !setup.is_aligned() {
        return VO_LC_ERR_CALL;
    }
    // SAFETY: checked non-null and aligned, and the caller gives a valid struct.
    let setup = unsafe { setup.read() };
    // An oid is one byte in every command, and a clock rate has to say how long a wait is
    if setup.oid > 0xff || setup.trsync_oid > 0xff || !(setup.frequency >= 1e6 && setup.frequency <= 1e9) {
        return VO_LC_ERR_CALL;
    }
    if !THRESHOLD_RANGE.contains(&f64::from(setup.threshold)) {
        return VO_LC_ERR_THRESHOLD;
    }
    let mut reply = 0;
    let boxes = setup.prefix_lens.map(|prefix_len| {
        reply += 1;
        Mailbox {
            value: AtomicU64::new(0),
            reply: reply - 1,
            prefix_len,
        }
    });
    let value = State {
        magic: MAGIC,
        setup,
        boxes,
    };
    // SAFETY: the caller gives `bytes` bytes, enough and aligned as checked.
    unsafe { state.write(value) };
    0
}

/// The mailbox `vo_lc_sink` puts the reply of this place in, or null for a place past the last or a state not set up.
///
/// # Safety
/// `state` is null or set up by `vo_lc_init`.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_lc_mailbox(state: *mut c_void, place: u32) -> *mut c_void {
    // SAFETY: the caller gives a state or null.
    if unsafe { State::from_ptr(state) }.is_none() || Reply::at(place).is_none() {
        return core::ptr::null_mut();
    }
    state.wrapping_byte_add(core::mem::offset_of!(State, boxes) + size_of::<Mailbox>() * place as usize)
}

/// Klipper's serial-thread callback (`fastsink_cb`). Keeps a whole reply, and drops any other.
///
/// # Safety
/// `mailbox` is null or from `vo_lc_mailbox`, whose state is still valid. `data` is null or points to `len` readable
/// bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_lc_sink(mailbox: *mut c_void, _eventtime: f64, data: *const u8, len: i32) {
    let mailbox = mailbox.cast::<Mailbox>();
    if mailbox.is_null() || !mailbox.is_aligned() || data.is_null() {
        return;
    }
    let Ok(len) = usize::try_from(len) else {
        return;
    };
    // SAFETY: the caller gives a mailbox, whose value is atomic and whose other fields never change.
    let mailbox = unsafe { &*mailbox };
    // SAFETY: the caller gives `len` bytes at `data`.
    let block = unsafe { core::slice::from_raw_parts(data, len) };
    let message = block_body(block, mailbox.prefix_len as usize);
    if let Some(value) = message.and_then(|message| Reply::at(mailbox.reply)?.parse(message)) {
        mailbox.value.store(value | VALID, Ordering::Release);
    }
}

/// Moves an operation on, and leaves in `run` what Klippy does next: send `data` and go on (1), send it and wait until
/// the board has acknowledged it (2), wait `pause` seconds (3), or nothing, since it is done (0). Returns 0, or the
/// negative code of what went wrong, which ends the operation.
///
/// # Safety
/// `state` is null or set up by `vo_lc_init`. `run` is null or valid, and nothing else uses it during the call.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_lc_next(state: *mut c_void, run: *mut Run) -> i32 {
    // SAFETY: the caller gives a state or null.
    let Some(state) = (unsafe { State::from_ptr(state) }) else {
        return VO_LC_ERR_CALL;
    };
    if run.is_null() || !run.is_aligned() {
        return VO_LC_ERR_CALL;
    }
    // SAFETY: checked non-null and aligned, and the caller gives a valid struct of its own.
    let run = unsafe { &mut *run };
    let Some(op) = Op::from_code(run.op) else {
        return VO_LC_ERR_CALL;
    };
    match state.next(op, run) {
        Ok(()) => 0,
        Err(code) => code,
    }
}

/// What a touch came to. `run` is its finished disarm, `reason` what Klipper's trigger synchronisation ended with,
/// `start` the board's clock the touch started at, and `now` Klippy's estimate of it. Returns 1 with the clock of the
/// contact in `trigger`, 0 for a touch that ended without contact, or a negative code. A contact counts only when the
/// board also says it stopped watching, at a clock between `start` and now.
///
/// # Safety
/// `state` is null or set up by `vo_lc_init`. `run` and `trigger` are null or valid.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_lc_touch(
    state: *mut c_void,
    run: *const Run,
    reason: u32,
    start: u64,
    now: u64,
    trigger: *mut u64,
) -> i32 {
    // SAFETY: the caller gives a state or null.
    let Some(state) = (unsafe { State::from_ptr(state) }) else {
        return VO_LC_ERR_CALL;
    };
    if run.is_null() || !run.is_aligned() || trigger.is_null() || !trigger.is_aligned() {
        return VO_LC_ERR_CALL;
    }
    // SAFETY: checked non-null and aligned, and the caller gives a valid struct.
    match state.touch(unsafe { &*run }, reason, start, now) {
        Ok(Some(clock)) => {
            // SAFETY: as above.
            unsafe { trigger.write(clock) };
            1
        }
        Ok(None) => 0,
        Err(code) => code,
    }
}

/// What a code says to the operator. A reply that never came is named as Klipper names it.
#[unsafe(no_mangle)]
pub extern "C" fn vo_lc_message(code: i32) -> *const c_char {
    let message: &'static CStr = match code {
        VO_LC_ERR_THRESHOLD => c"must be from 0.001 to 20 mV",
        VO_LC_ERR_SENSOR => c"WEIGHT sensor error",
        VO_LC_ERR_TRIGGER => c"The toolhead board's trigger time doesn't fit the move",
        VO_LC_ERR_CONFIG => c"The load cell didn't take its settings",
        VO_LC_ERR_LIMIT => c"The load cell reads the end of its range",
        _ => match u32::try_from(VO_LC_ERR_REPLY.wrapping_sub(code))
            .ok()
            .and_then(Reply::at)
        {
            Some(Reply::Configured) => c"Unable to obtain 'query_cs1237_begin_read' response",
            Some(Reply::Config) => c"Unable to obtain 'query_cs1237_zero_config_read' response",
            Some(Reply::Zero) => c"Unable to obtain 'query_cs1237_zero_read' response",
            Some(Reply::KeptZero) => c"Unable to obtain 'query_cs1237_zero_read_o' response",
            Some(Reply::Reading) => c"Unable to obtain 'query_cs1237_data' response",
            Some(Reply::HomeState) => c"Unable to obtain 'cs1237_home_state' response",
            None => c"Internal error in the load cell's library",
        },
    };
    message.as_ptr()
}

#[cfg(test)]
mod tests;
