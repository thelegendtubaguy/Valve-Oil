//! The Max 4's bus to its X and Y motor drivers.
//!
//! Both drivers share one pair of wires behind the mainboard, so a request goes out only once the one before it was
//! answered or has had its time. A request is `FA address function data sum` and a reply `FB address function data sum`,
//! where the sum is of every byte before it. Klippy hands over each request and everything the mainboard heard, and
//! sends, waits and tells others what these functions say.
//!
//! A damaged reply never gets to anyone. It leaves its request a moment longer, since it may have been noise before the
//! real one. Nothing here ends Klippy, whatever arrives.
//!
//! No request that starts a driver's loader, erases its settings or starts its factory test is taken, whoever asks. Only
//! `motor_update.rs` starts a loader, and it has the bus to itself then.

use core::ffi::{c_char, c_void, CStr};
use core::slice;

/// "VOMB", which `vo_mbus_init` writes and every other call checks.
const MAGIC: u32 = 0x564f_4d42;
const REQUEST: u8 = 0xfa;
const REPLY: u8 = 0xfb;
/// The start, the address, the function, and the sum.
const SHORTEST: usize = 4;
/// The longest the mainboard takes with one command. The longest reply any driver gives is 38 bytes.
pub const MAX_FRAME: usize = 48;
/// Requests that can wait. Each of Klippy's readers has one out at a time, so only a long macro on a silent bus gets
/// near this, and the last ones would then go out a minute late.
const QUEUE: usize = 128;
const MAX_DRIVERS: usize = 4;
/// How long a driver has to answer, seconds. Replies take 7 to 70 ms.
const REPLY_TIME: f64 = 0.5;
/// How much of that is left once something damaged came.
const DAMAGED_TIME: f64 = 0.1;
/// Whether a request could leave a driver unable to run its motor. No module here sends one.
fn harms(content: &[u8]) -> bool {
    match *content {
        // Each starts the driver's loader when its data is 1. The last is hardware 1.3's
        [0x50 | 0x61 | 0xa6, 1, ..] => true,
        // Erases its settings, moves it to another baud rate, or starts its factory test
        [0x3f | 0x8a | 0xe1, ..] => true,
        _ => false,
    }
}

pub const VO_MBUS_ERR_CALL: i32 = -1;
pub const VO_MBUS_ERR_FRAME: i32 = -2;
pub const VO_MBUS_ERR_HARM: i32 = -3;
pub const VO_MBUS_ERR_FULL: i32 = -4;
pub const VO_MBUS_ERR_ADDRESS: i32 = -5;
pub const VO_MBUS_ERR_TAKEN: i32 = -6;

/// What a frame from the mainboard is, `vo_mbus_heard.kind`.
pub const VO_MBUS_REPLY: i32 = 1;
pub const VO_MBUS_STRANGER: i32 = 2;
pub const VO_MBUS_DAMAGED: i32 = 3;

fn sum(bytes: &[u8]) -> u8 {
    bytes.iter().fold(0, |sum, byte| sum.wrapping_add(*byte))
}

/// A frame whose start, length and sum are right, as its address and what follows that.
fn whole(frame: &[u8], start: u8) -> Option<(u8, &[u8])> {
    let (&last, body) = frame.split_last()?;
    let &[first, address, ref content @ ..] = body else {
        return None;
    };
    (frame.len() >= SHORTEST && first == start && sum(body) == last).then_some((address, content))
}

/// A whole reply, as the driver's address and what follows it: the function, its data, and the sum.
pub(crate) fn whole_reply(frame: &[u8]) -> Option<(u8, &[u8])> {
    let (address, _) = whole(frame, REPLY)?;
    Some((address, frame.get(2..)?))
}

/// Writes a request: the function, its data, and the sum. Its length, or None for one that is too long.
pub(crate) fn write_frame(address: u8, function: u8, data: &[u8], into: &mut [u8; MAX_FRAME]) -> Option<usize> {
    let len = data.len() + SHORTEST;
    let (last, body) = into.get_mut(..len)?.split_last_mut()?;
    let [start, to, code, rest @ ..] = body else {
        return None;
    };
    (*start, *to, *code) = (REQUEST, address, function);
    rest.copy_from_slice(data);
    *last = sum(body);
    Some(len)
}

/// The function a request's reply names. A read of a setting is function 0 with the setting's after it.
fn answers_as(content: &[u8]) -> u8 {
    match *content {
        [0, setting, ..] => setting,
        [function, ..] => function,
        [] => 0,
    }
}

#[repr(C)]
#[derive(Clone, Copy)]
struct Request {
    id: u32,
    len: u8,
    expects_reply: bool,
    data: [u8; MAX_FRAME],
}

/// The request whose reply the bus is waiting for.
#[repr(C)]
#[derive(Clone, Copy, PartialEq, Debug)]
struct Asked {
    id: u32,
    address: u8,
    function: u8,
    until: f64,
}

/// What Klippy does next, `struct vo_mbus_step`.
#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Step {
    /// A request nothing answered, or 0.
    pub unanswered: u32,
    /// A frame to send, when `len` isn't 0. Klippy then asks again at once.
    pub len: u32,
    pub data: [u8; MAX_FRAME],
    /// Seconds until Klippy asks again, or negative to wait for a reply or a request.
    pub wait: f64,
}

/// What came, `struct vo_mbus_heard`.
#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Heard {
    pub kind: i32,
    /// Who it is from, for a reply.
    pub address: u32,
    /// The request it answers, or 0.
    pub ends: u32,
}

#[repr(C)]
struct Bus {
    magic: u32,
    stopped: bool,
    drivers: [u8; MAX_DRIVERS],
    driver_count: u32,
    last_id: u32,
    waiting: bool,
    asked: Asked,
    first: u32,
    count: u32,
    queue: [Request; QUEUE],
}

impl Bus {
    fn drivers(&self) -> &[u8] {
        self.drivers.get(..self.driver_count as usize).unwrap_or(&[])
    }

    fn register(&mut self, address: u32) -> i32 {
        let Some(address) = u8::try_from(address).ok().filter(|each| (1..=254).contains(each)) else {
            return VO_MBUS_ERR_ADDRESS;
        };
        if self.drivers().contains(&address) {
            return VO_MBUS_ERR_TAKEN;
        }
        match self.drivers.get_mut(self.driver_count as usize) {
            Some(place) => *place = address,
            None => return VO_MBUS_ERR_ADDRESS,
        }
        self.driver_count += 1;
        0
    }

    /// Takes a request, and returns its id, or 0 once the bus is stopped.
    fn add(&mut self, frame: &[u8], expects_reply: bool) -> i32 {
        if self.stopped {
            return 0;
        }
        let Some((_, content)) = whole(frame, REQUEST) else {
            return VO_MBUS_ERR_FRAME;
        };
        if harms(content) {
            return VO_MBUS_ERR_HARM;
        }
        if self.count as usize >= QUEUE {
            return VO_MBUS_ERR_FULL;
        }
        let place = (self.first as usize + self.count as usize) % QUEUE;
        let Some(into) = self.queue.get_mut(place) else {
            return VO_MBUS_ERR_FULL;
        };
        let Some(data) = into.data.get_mut(..frame.len()) else {
            return VO_MBUS_ERR_FRAME;
        };
        data.copy_from_slice(frame);
        into.len = frame.len() as u8;
        into.expects_reply = expects_reply;
        // Ids stay positive for the return value, and never 0
        self.last_id = self.last_id % i32::MAX as u32 + 1;
        into.id = self.last_id;
        self.count += 1;
        self.last_id as i32
    }

    fn next(&mut self, now: f64) -> Step {
        let mut step = Step {
            unanswered: 0,
            len: 0,
            data: [0; MAX_FRAME],
            wait: -1.0,
        };
        if self.waiting {
            if now < self.asked.until {
                step.wait = self.asked.until - now;
                return step;
            }
            self.waiting = false;
            step.unanswered = self.asked.id;
        }
        if self.count == 0 {
            return step;
        }
        let Some(request) = self.queue.get(self.first as usize % QUEUE).copied() else {
            return step;
        };
        self.first = (self.first + 1) % QUEUE as u32;
        self.count -= 1;
        step.len = u32::from(request.len);
        step.data = request.data;
        step.wait = 0.0;
        if request.expects_reply {
            let [_, address, content @ ..] = &request.data;
            self.waiting = true;
            self.asked = Asked {
                id: request.id,
                address: *address,
                function: answers_as(content),
                until: now + REPLY_TIME,
            };
        }
        step
    }

    fn hear(&mut self, frame: &[u8], now: f64) -> Heard {
        let asked = self.waiting.then_some(self.asked);
        let Some((address, content)) = whole(frame, REPLY) else {
            if now + DAMAGED_TIME < self.asked.until {
                self.asked.until = now + DAMAGED_TIME;
            }
            return Heard {
                kind: VO_MBUS_DAMAGED,
                address: 0,
                ends: 0,
            };
        };
        if !self.drivers().contains(&address) {
            return Heard {
                kind: VO_MBUS_STRANGER,
                address: u32::from(address),
                ends: 0,
            };
        }
        // Another function's is a late one, or what a driver says unasked when it trips
        let ended = asked.filter(|asked| asked.address == address && content.first() == Some(&asked.function));
        if ended.is_some() {
            self.waiting = false;
        }
        Heard {
            kind: VO_MBUS_REPLY,
            address: u32::from(address),
            ends: ended.map_or(0, |asked| asked.id),
        }
    }

    fn stop(&mut self) {
        self.stopped = true;
        self.waiting = false;
        self.count = 0;
    }
}

/// The bus at `state`, or None when it is null, misaligned, or not set up.
///
/// # Safety
/// `state` is null or points to `vo_mbus_bytes()` initialized bytes nothing else uses while the result lives.
unsafe fn bus<'a>(state: *mut c_void) -> Option<&'a mut Bus> {
    let state = state.cast::<Bus>();
    if state.is_null() || !state.is_aligned() {
        return None;
    }
    // SAFETY: readable as the caller says, and read before a reference makes claims about the other fields.
    if unsafe { (&raw const (*state).magic).read() } != MAGIC {
        return None;
    }
    // SAFETY: vo_mbus_init wrote a whole Bus, and the caller gives it to this call alone.
    Some(unsafe { &mut *state })
}

/// # Safety
/// `data` is null or points to `len` readable bytes that stay as they are while the result lives.
unsafe fn bytes<'a>(data: *const u8, len: usize) -> &'a [u8] {
    if data.is_null() {
        return &[];
    }
    // SAFETY: as the caller says.
    unsafe { slice::from_raw_parts(data, len) }
}

/// Bytes of caller memory, aligned to 8, one bus needs.
#[unsafe(no_mangle)]
pub extern "C" fn vo_mbus_bytes() -> usize {
    size_of::<Bus>()
}

/// Sets up an idle bus with no drivers. 0, or `VO_MBUS_ERR_CALL` for a null or misaligned `state` or too few `bytes`.
///
/// # Safety
/// `state` is null or points to `bytes` writable bytes that nothing else uses.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_mbus_init(state: *mut c_void, bytes: usize) -> i32 {
    let bus = state.cast::<Bus>();
    if bus.is_null() || !bus.is_aligned() || bytes < vo_mbus_bytes() {
        return VO_MBUS_ERR_CALL;
    }
    // SAFETY: big enough and aligned. Every field is valid as zeros.
    unsafe {
        state.cast::<u8>().write_bytes(0, vo_mbus_bytes());
        (&raw mut (*bus).magic).write(MAGIC);
    }
    0
}

/// Adds a driver's address, 1 to 254 and each once. 0 or an error.
///
/// # Safety
/// `state` is as `vo_mbus_init` left it, and no other call uses it.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_mbus_register(state: *mut c_void, address: u32) -> i32 {
    // SAFETY: as the caller says.
    unsafe { bus(state) }.map_or(VO_MBUS_ERR_CALL, |bus| bus.register(address))
}

/// Takes a whole request to send in its turn. Its id, above 0, or 0 after `vo_mbus_stop`, or an error. Without `expects_reply` the next one goes
/// right after it.
///
/// # Safety
/// As `vo_mbus_register`, and `data` has `len` bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_mbus_add(state: *mut c_void, data: *const u8, len: usize, expects_reply: i32) -> i32 {
    // SAFETY: as the caller says.
    unsafe { bus(state) }.map_or(VO_MBUS_ERR_CALL, |bus| {
        // SAFETY: as the caller says.
        bus.add(unsafe { bytes(data, len) }, expects_reply != 0)
    })
}

/// Writes a request to `into`, which has room for `MAX_FRAME` bytes: the function, its data, and the sum. Its length, or
/// `VO_MBUS_ERR_FRAME` for one that is too long or a number that isn't a byte.
///
/// # Safety
/// `data` has `len` bytes and `into` has `MAX_FRAME`.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_mbus_frame(address: u32, function: u32, data: *const u8, len: usize, into: *mut u8) -> i32 {
    // SAFETY: as the caller says.
    let data = unsafe { bytes(data, len) };
    let (Ok(address), Ok(function)) = (u8::try_from(address), u8::try_from(function)) else {
        return VO_MBUS_ERR_FRAME;
    };
    let mut frame = [0; MAX_FRAME];
    let Some(len) = write_frame(address, function, data, &mut frame) else {
        return VO_MBUS_ERR_FRAME;
    };
    if into.is_null() {
        return VO_MBUS_ERR_CALL;
    }
    // SAFETY: room for MAX_FRAME bytes, as the caller says.
    unsafe { into.copy_from_nonoverlapping(frame.as_ptr(), MAX_FRAME) };
    len as i32
}

/// What to do at `now`. Klippy does what `step` says and asks again while it says to send. 0 or `VO_MBUS_ERR_CALL`.
///
/// # Safety
/// As `vo_mbus_register`, and `step` is writable.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_mbus_next(state: *mut c_void, now: f64, step: *mut Step) -> i32 {
    // SAFETY: as the caller says.
    let Some(bus) = (unsafe { bus(state) }) else {
        return VO_MBUS_ERR_CALL;
    };
    if step.is_null() {
        return VO_MBUS_ERR_CALL;
    }
    // SAFETY: as the caller says.
    unsafe { step.write(bus.next(now)) };
    0
}

/// What the mainboard heard on the bus by `now`. 0 or `VO_MBUS_ERR_CALL`.
///
/// # Safety
/// As `vo_mbus_add`, and `heard` is writable.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_mbus_hear(
    state: *mut c_void,
    now: f64,
    data: *const u8,
    len: usize,
    heard: *mut Heard,
) -> i32 {
    // SAFETY: as the caller says.
    let Some(bus) = (unsafe { bus(state) }) else {
        return VO_MBUS_ERR_CALL;
    };
    if heard.is_null() {
        return VO_MBUS_ERR_CALL;
    }
    // SAFETY: as the caller says.
    unsafe { heard.write(bus.hear(bytes(data, len), now)) };
    0
}

/// Klipper has shut down, and the mainboard passes nothing on. Drops what waits and takes nothing more.
///
/// # Safety
/// As `vo_mbus_register`.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_mbus_stop(state: *mut c_void) {
    // SAFETY: as the caller says.
    if let Some(bus) = unsafe { bus(state) } {
        bus.stop();
    }
}

/// What an error of these functions means, a C string that is never freed.
#[unsafe(no_mangle)]
pub extern "C" fn vo_mbus_message(code: i32) -> *const c_char {
    let text: &CStr = match code {
        VO_MBUS_ERR_FRAME => c"it isn't a whole request",
        VO_MBUS_ERR_HARM => c"it would start the driver's loader, erase its settings, or start its factory test",
        VO_MBUS_ERR_FULL => c"too many requests are waiting, as when no driver answers",
        VO_MBUS_ERR_ADDRESS => c"a driver's address is from 1 to 254, and the bus takes four",
        VO_MBUS_ERR_TAKEN => c"another driver has that address",
        _ => c"vo_klippy.so was called wrongly",
    };
    text.as_ptr()
}

#[cfg(test)]
mod tests;
