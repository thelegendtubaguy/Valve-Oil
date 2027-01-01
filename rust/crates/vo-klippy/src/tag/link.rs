//! Runs a walk (`card.rs`, `slot.rs`) for Klippy, and the C interface it has for that.
//!
//! For a Box's reader, the serial thread takes the walk from one exchange to the next. It hands each reply to
//! `vo_tag_sink`, which goes on with the walk and sends the next command itself, so a tag is read as fast as the Box
//! answers and Klippy's main thread has no part in it. The main thread starts a walk, ends its waits, answers what only
//! Klippy knows, and gives up on a reply that never comes, all in `vo_tag_step`. A walk for another reader, such as a
//! USB one, gives its exchanges to the caller instead.
//!
//! Whichever thread runs the walk holds `lock`. Neither ever waits for it, since the two may share a core. A reply that
//! arrives while the main thread has the lock stays in the mailbox, and whoever lets go of the lock looks there again.

use core::cell::{Cell, UnsafeCell};
use core::ffi::{c_char, c_void, CStr};
use core::future::Future;
use core::mem::MaybeUninit;
use core::pin::Pin;
use core::ptr;
use core::sync::atomic::{AtomicU32, Ordering};
use core::task::{Context, Waker};

use super::card::{Acks, Answer, Card, Check, Memory, Op, Port, Report, Tag, AREA, MEMORY, NO_ANSWER};
use super::ident::Ident;
use super::layout::{self, Color, Decoded, Spool, MAX_BLOCK_COLORS};
use super::slot::{looks_away, Publish, Slot, SlotRead, Turn, Waiting};
use crate::{block_body, parse_vlq, MAX_PREFIX};

/// "VTAG", which `vo_tag_init` writes and every other call checks.
const MAGIC: u32 = 0x5654_4147;

/// The FM17550's commands, as `fm17550_transceive` takes them, each with its timeout in the reader's units. A tag takes
/// up to 10 ms to write a page.
const TRANSCEIVE: u8 = 0x0c;
const LOGIN: u8 = 0x0e;
const LOGIN_TIMEOUT: u8 = 2;
const READ_TIMEOUT: u8 = 3;
const WRITE_TIMEOUT: u8 = 10;

/// How long a reply may take before the exchange counts as unanswered. A Box whose reader fell silent answers after
/// about 0.2 s.
const REPLY_TIME: f64 = 0.4;
/// How often the main thread looks at a walk the serial thread runs.
const LOOK_IN: f64 = 0.01;

/// The replies a Box sends, and the sinks for them.
const REPLIES: usize = 3;
const SELECT_REPLY: u8 = 0;
const TRANSCEIVE_REPLY: u8 = 1;
const QIDI_REPLY: u8 = 2;

/// chelper's `serialqueue_send`.
type Send = unsafe extern "C" fn(*mut c_void, *mut c_void, *const u8, i32, u64, u64, u64);

/// A message up to its arguments after the oid.
#[repr(C)]
#[derive(Clone, Copy)]
pub struct Prefix {
    pub len: u32,
    pub bytes: [u8; MAX_PREFIX as usize],
}

impl Prefix {
    fn bytes(&self) -> Option<&[u8]> {
        self.bytes.get(..self.len as usize)
    }
}

/// A Box's reader on its serial link, `struct vo_tag_link`. A command or reply the Box doesn't have has a length of 0.
#[repr(C)]
#[derive(Clone, Copy)]
pub struct Link {
    pub serialqueue: *mut c_void,
    pub command_queue: *mut c_void,
    pub send: Option<Send>,
    /// `fm17550_select`, `fm17550_transceive`, and QIDI's `fm17550_read_card_cb`.
    pub commands: [Prefix; REPLIES],
    pub replies: [Prefix; REPLIES],
}

impl Link {
    /// Sends the command for `op`. False when it isn't an exchange or the Box has no such command.
    ///
    /// # Safety
    /// The link's serialqueue is alive.
    unsafe fn send(&self, op: &Op) -> bool {
        let mut data = [0; 20];
        let mut len = 0;
        let mut put = |bytes: &[u8]| {
            for (into, &byte) in data.iter_mut().skip(len).zip(bytes) {
                *into = byte;
            }
            len += bytes.len();
        };
        let which = match op {
            Op::Select => SELECT_REPLY,
            Op::QidiRead => QIDI_REPLY,
            Op::Login {
                block,
                key,
                second,
                uid,
            } => {
                put(&[LOGIN, LOGIN_TIMEOUT, 0x60 | u8::from(*second), *block]);
                put(key);
                put(uid);
                TRANSCEIVE_REPLY
            }
            Op::Read { block } => {
                put(&[TRANSCEIVE, READ_TIMEOUT, 0x30, *block]);
                TRANSCEIVE_REPLY
            }
            Op::Version => {
                put(&[TRANSCEIVE, READ_TIMEOUT, 0x60]);
                TRANSCEIVE_REPLY
            }
            Op::Write { len, frame } => {
                put(&[TRANSCEIVE, WRITE_TIMEOUT]);
                put(frame.get(..usize::from(*len)).unwrap_or(frame));
                TRANSCEIVE_REPLY
            }
            Op::Wait(_) | Op::Tell(_) => return false,
        };
        let (Some(send), Some(prefix)) = (self.send, self.commands[usize::from(which)].bytes()) else {
            return false;
        };
        if prefix.is_empty() {
            return false;
        }
        let mut message = [0; 32];
        let count = [len as u8];
        let sized = if which == TRANSCEIVE_REPLY { &count[..] } else { &[] };
        let mut size = 0;
        for (into, &byte) in message
            .iter_mut()
            .zip([prefix, sized, &data[..len]].into_iter().flatten())
        {
            *into = byte;
            size += 1;
        }
        // SAFETY: the caller keeps the serialqueue, which copies the message, and any thread may send.
        unsafe { send(self.serialqueue, self.command_queue, message.as_ptr(), size, 0, 0, 0) };
        true
    }

    /// Which reply an exchange gets.
    fn reply(op: &Op) -> Option<u8> {
        match op {
            Op::Select => Some(SELECT_REPLY),
            Op::QidiRead => Some(QIDI_REPLY),
            Op::Login { .. } | Op::Read { .. } | Op::Version | Op::Write { .. } => Some(TRANSCEIVE_REPLY),
            Op::Wait(_) | Op::Tell(_) => None,
        }
    }
}

/// A reply's status and data.
#[derive(Clone, Copy)]
struct Reply {
    which: u8,
    status: u8,
    len: u8,
    data: [u8; 48],
    at: f64,
}

impl Reply {
    /// The reply in a block, or None when it is malformed.
    fn parse(which: u8, at: f64, block: &[u8], prefix_len: usize) -> Option<Self> {
        let (status, rest) = parse_vlq(block_body(block, prefix_len)?)?;
        let (&len, bytes) = rest.split_first()?;
        let mut data = [0; 48];
        if bytes.len() != usize::from(len) {
            return None;
        }
        data.get_mut(..bytes.len())?.copy_from_slice(bytes);
        Some(Self {
            which,
            status: u8::try_from(status).ok()?,
            len,
            data,
            at,
        })
    }

    fn answer(&self) -> Answer {
        if self.which != TRANSCEIVE_REPLY {
            let mut data = [0; 44];
            for (into, &byte) in data.iter_mut().zip(&self.data) {
                *into = byte;
            }
            return Answer {
                status: self.status.min(NO_ANSWER - 1),
                len: self.len.min(44),
                data,
                ..Answer::NONE
            };
        }
        // The reader's error flags, its Status2 register, whose bit 3 is on once logged in, and the bits received.
        let Some((&[error, status2, low, high], rest)) = self.data.split_first_chunk() else {
            return Answer::NONE;
        };
        let bits = u16::from_le_bytes([low, high]);
        let mut data = [0; 44];
        for (into, &byte) in data.iter_mut().zip(rest) {
            *into = byte;
        }
        Answer {
            status: u8::from(self.status == 1 && self.len >= 4),
            error,
            logged_in: status2 & 0x08 != 0,
            bits,
            len: bits.div_ceil(8).min(u16::from(self.len.saturating_sub(4)).min(44)) as u8,
            data,
        }
    }
}

const EMPTY: u32 = 0;
const FULL: u32 = 1;

/// The reply the walk waits for. The serial thread fills it while it is empty, and whoever holds the lock empties it. A
/// reply that comes while it is full answers nothing that was asked, and is dropped.
struct Mailbox {
    state: AtomicU32,
    reply: UnsafeCell<MaybeUninit<Reply>>,
}

impl Mailbox {
    /// # Safety
    /// Only the serial thread calls this.
    unsafe fn put(&self, reply: Reply) {
        if self.state.load(Ordering::Acquire) == EMPTY {
            // SAFETY: while it is empty only this thread uses it.
            unsafe { (*self.reply.get()).write(reply) };
            self.state.store(FULL, Ordering::SeqCst);
        }
    }

    /// # Safety
    /// The caller holds the lock.
    unsafe fn take(&self) -> Option<Reply> {
        if self.state.load(Ordering::Acquire) == EMPTY {
            return None;
        }
        // SAFETY: while it is full only the lock's holder uses it, and `put` wrote it.
        let reply = unsafe { (*self.reply.get()).assume_init() };
        self.state.store(EMPTY, Ordering::Release);
        Some(reply)
    }

    fn is_full(&self) -> bool {
        self.state.load(Ordering::SeqCst) == FULL
    }
}

/// One reply's way into a reader, which is what the serial thread is given for it.
#[repr(C)]
struct Sink {
    reader: *const Reader,
    prefix_len: u32,
    which: u8,
}

/// What a walk found, `struct vo_tag_found`. The main thread reads it while no walk runs, or one waits for its answer.
#[repr(C)]
pub struct Found {
    pub tag: Tag,
    pub check: Check,
    /// What an OpenSpool record just written reads as.
    pub now: Decoded,
    pub report: Report,
    pub slot: SlotRead,
    pub memory: Memory,
    pub acks: Acks,
}

struct Publisher(*mut Found);

impl Publish for Publisher {
    fn tag(&self, tag: &Tag, memory: &Memory) {
        // SAFETY: the walk's thread holds the lock, and the main thread doesn't read these then.
        unsafe {
            (&raw mut (*self.0).tag).write(*tag);
            (&raw mut (*self.0).memory).write(*memory);
        }
    }

    fn check(&self, check: &Check, acks: &Acks) {
        // SAFETY: as in `tag`.
        unsafe {
            (&raw mut (*self.0).check).write(*check);
            (&raw mut (*self.0).acks).write(*acks);
        }
    }
}

/// What a walk does, `vo_tag_start`'s `what`.
pub(super) const LOOK: i32 = 1;
pub(super) const LOOK_TWICE: i32 = 2;
pub(super) const READ: i32 = 3;
pub(super) const INSPECT: i32 = 4;
pub(super) const WRITE: i32 = 5;
pub(super) const REPORT: i32 = 6;
pub(super) const SLOT: i32 = 7;
/// A slot's read with QIDI's own command, for a Box whose firmware has no other.
pub(super) const QIDI_SLOT: i32 = 8;

/// The most a write takes, an NTAG216's user memory.
const MAX_WRITE: usize = 888;

#[derive(Clone, Copy)]
struct Walk {
    what: i32,
    ident: Ident,
    openspool: bool,
    len: usize,
    port: &'static Port,
    data: &'static UnsafeCell<[u8; MAX_WRITE]>,
    slot: Slot<'static>,
    found: *mut Found,
}

async fn walk(walk: Walk) {
    let card = Card(walk.port);
    let publish = Publisher(walk.found);
    let mut memory = [0; MEMORY];
    walk.port.gone.set(false);
    match walk.what {
        LOOK | LOOK_TWICE => {
            let tag = card.look(walk.what == LOOK_TWICE).await;
            publish.tag(&tag, &memory);
        }
        READ => {
            let tag = card.read_tag(&mut memory).await;
            publish.tag(&tag, &memory);
        }
        INSPECT | WRITE => {
            // SAFETY: `start` fills it before the walk, and nothing else touches it while one runs.
            let data = unsafe { &*walk.data.get() };
            let data = data.get(..walk.len).unwrap_or(data);
            let mut acks = Acks::NONE;
            let (tag, check, now) = if walk.what == INSPECT {
                let (tag, check) = card.inspect(walk.ident, AREA, false, &mut memory).await;
                (tag, check, Decoded::EMPTY)
            } else {
                card.write(walk.ident, data, walk.openspool, &mut memory, &mut acks)
                    .await
            };
            publish.tag(&tag, &memory);
            publish.check(&check, &acks);
            // SAFETY: as in `Publisher`.
            unsafe { (&raw mut (*walk.found).now).write(now) };
        }
        REPORT => {
            let (tag, report) = card.read_all(walk.ident, &mut memory).await;
            publish.tag(&tag, &memory);
            // SAFETY: as in `Publisher`.
            unsafe { (&raw mut (*walk.found).report).write(report) };
        }
        SLOT | QIDI_SLOT => {
            let slot = card
                .read_slot(walk.slot, walk.what == QIDI_SLOT, &publish, &mut memory)
                .await;
            // SAFETY: as in `Publisher`.
            unsafe { (&raw mut (*walk.found).slot).write(slot) };
        }
        _ => {}
    }
}

/// The size and alignment of a function's future, whose type has no name.
const fn future_of<A, F: Future>(_: fn(A) -> F) -> (usize, usize) {
    (size_of::<F>(), align_of::<F>())
}

const FUTURE: (usize, usize) = future_of(walk);
const _: () = assert!(FUTURE.1 <= 8);
type FutureSpace = MaybeUninit<[u64; FUTURE.0.div_ceil(8)]>;

/// Starts `function`'s future in `space`.
///
/// # Safety
/// `space` has the room and alignment `future_of` gives.
unsafe fn begin<A, F: Future>(space: *mut c_void, function: fn(A) -> F, argument: A) {
    // SAFETY: as the caller says.
    unsafe { space.cast::<F>().write(function(argument)) };
}

/// Runs the future of `_function` in `space` as far as it goes.
///
/// # Safety
/// `begin` put one there, which hasn't ended or been dropped, and it hasn't moved since.
unsafe fn resume<A, F: Future>(space: *mut c_void, _function: fn(A) -> F) -> bool {
    // SAFETY: as the caller says.
    let future = unsafe { Pin::new_unchecked(&mut *space.cast::<F>()) };
    future.poll(&mut Context::from_waker(Waker::noop())).is_ready()
}

/// # Safety
/// As for `resume`.
unsafe fn end<A, F: Future>(space: *mut c_void, _function: fn(A) -> F) {
    // SAFETY: as the caller says.
    unsafe { ptr::drop_in_place(space.cast::<F>()) };
}

/// What the lock's holder has. The walk refers to parts of it, so all of it is used through shared references.
struct Inner {
    port: Port,
    future: UnsafeCell<FutureSpace>,
    running: Cell<bool>,
    /// The exchange a reply is due for, and since when.
    sent: Cell<Option<(u8, f64)>>,
    /// When a `Wait` is over.
    until: Cell<f64>,
    waiting: Cell<Option<Waiting>>,
    data: UnsafeCell<[u8; MAX_WRITE]>,
}

/// One reader in Klippy's memory.
#[repr(C)]
struct Reader {
    magic: u32,
    lock: AtomicU32,
    /// Set to end the walk, by the main thread.
    stop: AtomicU32,
    turn: Turn,
    link: Option<Link>,
    sinks: [Sink; REPLIES],
    mailbox: Mailbox,
    inner: Inner,
    found: UnsafeCell<Found>,
}

/// What the main thread does next, `struct vo_tag_out`.
#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Out {
    pub doing: i32,
    /// Seconds until the next `vo_tag_step`.
    pub wait: f64,
    /// Which of `slot`'s questions it is, or the exchange for the caller: 1 a select, 2 a login, 3 a read.
    pub what: i32,
    pub block: i32,
    pub second: i32,
    pub key: [u8; 6],
}

pub(super) const DONE: i32 = 0;
pub(super) const WAITING: i32 = 1;
pub(super) const EXCHANGE: i32 = 2;
pub(super) const QUESTION: i32 = 3;

impl Out {
    pub(super) const fn new(doing: i32, wait: f64) -> Self {
        Self {
            doing,
            wait,
            what: 0,
            block: 0,
            second: 0,
            key: [0; 6],
        }
    }
}

impl Reader {
    /// Runs `with` on what the lock guards, or gives None while the other thread has it. A reply that came meanwhile is
    /// taken before this returns.
    fn locked<T>(&self, with: impl FnOnce(&Inner) -> T) -> Option<T> {
        if self.lock.swap(1, Ordering::SeqCst) != 0 {
            return None;
        }
        let value = with(&self.inner);
        self.lock.store(0, Ordering::SeqCst);
        while self.mailbox.is_full() && self.lock.swap(1, Ordering::SeqCst) == 0 {
            self.receive(&self.inner);
            self.lock.store(0, Ordering::SeqCst);
        }
        Some(value)
    }

    /// Takes the reply in the mailbox, if any. One nothing waits for is dropped.
    fn receive(&self, inner: &Inner) {
        // SAFETY: the caller holds the lock.
        let Some(reply) = (unsafe { self.mailbox.take() }) else {
            return;
        };
        if inner.running.get() && inner.sent.get().is_some_and(|(which, _)| which == reply.which) {
            self.go_on(inner, reply.at, Some(reply.answer()));
        }
    }

    /// Runs the walk until it needs something that isn't there.
    fn go_on(&self, inner: &Inner, now: f64, answer: Option<Answer>) {
        inner.sent.set(None);
        inner.port.now.set(now);
        inner.port.answer.set(answer);
        while inner.running.get() {
            if self.stop.load(Ordering::Relaxed) != 0 {
                return Self::drop_walk(inner);
            }
            // SAFETY: `vo_tag_start` began it, it is running, and the reader doesn't move.
            if unsafe { resume(inner.future.get().cast(), walk) } {
                return Self::drop_walk(inner);
            }
            let Some(op) = inner.port.op.get() else {
                return;
            };
            if let Op::Wait(seconds) = op {
                return inner.until.set(now + seconds.max(0.0));
            }
            let (Some(link), Some(which)) = (&self.link, Link::reply(&op)) else {
                return;
            };
            inner.sent.set(Some((which, now)));
            // SAFETY: the serialqueue is there for as long as a walk runs, as the caller of `vo_tag_init` says.
            if unsafe { link.send(&op) } {
                return;
            }
            // A Box without the command answers nothing.
            inner.sent.set(None);
            inner.port.answer.set(Some(Answer::NONE));
        }
    }

    fn drop_walk(inner: &Inner) {
        if inner.running.replace(false) {
            // SAFETY: it was running, or has just ended, which leaves a future that can still be dropped.
            unsafe { end(inner.future.get().cast(), walk) };
        }
        inner.sent.set(None);
    }

    fn step(&self, inner: &Inner, now: f64) -> Out {
        self.receive(inner);
        if self.stop.swap(0, Ordering::Relaxed) != 0 {
            Self::drop_walk(inner);
        }
        if inner.running.get() && inner.port.op.get().is_none() {
            self.go_on(inner, now, None);
        }
        if inner.sent.get().is_some_and(|(_, since)| now - since > REPLY_TIME) {
            self.go_on(inner, now, Some(Answer::NONE));
        }
        let waits = matches!(inner.port.op.get(), Some(Op::Wait(_)));
        if waits && inner.running.get() && now >= inner.until.get() {
            let over = Answer {
                status: 1,
                ..Answer::NONE
            };
            self.go_on(inner, now, Some(over));
        }
        if !inner.running.get() {
            return Out::new(DONE, 0.0);
        }
        match inner.port.op.get() {
            Some(Op::Wait(_)) => Out::new(WAITING, (inner.until.get() - now).max(0.0)),
            Some(Op::Tell(what)) => Out {
                what,
                ..Out::new(QUESTION, 0.0)
            },
            Some(op) if self.link.is_none() => {
                let out = Out::new(EXCHANGE, 0.0);
                match op {
                    Op::Select => Out { what: 1, ..out },
                    Op::Login { block, key, second, .. } => Out {
                        what: 2,
                        block: i32::from(block),
                        second: i32::from(second),
                        key,
                        ..out
                    },
                    Op::Read { block } => Out {
                        what: 3,
                        block: i32::from(block),
                        ..out
                    },
                    _ => out,
                }
            }
            _ => Out::new(WAITING, LOOK_IN),
        }
    }
}

/// The reader at `state`, or None when it is null, misaligned, or holds none.
///
/// # Safety
/// `state` is null or points to at least `vo_tag_bytes()` readable bytes, and a reader in them stays while the result, or
/// a walk started from it, is used.
unsafe fn reader(state: *const c_void) -> Option<&'static Reader> {
    let reader = state.cast::<Reader>();
    if reader.is_null() || !reader.is_aligned() {
        return None;
    }
    // SAFETY: readable as the caller says, and only `vo_tag_init` writes the field.
    if unsafe { (&raw const (*reader).magic).read() } != MAGIC {
        return None;
    }
    // SAFETY: `vo_tag_init` set the whole reader up. What changes later is atomic or in an `UnsafeCell`.
    Some(unsafe { &*reader })
}

/// Bytes of caller memory, aligned to 8, one reader needs.
#[unsafe(no_mangle)]
pub extern "C" fn vo_tag_bytes() -> usize {
    size_of::<Reader>()
}

/// Bytes of `struct vo_tag_found`, for the caller to compare its declaration with.
#[unsafe(no_mangle)]
pub extern "C" fn vo_tag_found_bytes() -> usize {
    size_of::<Found>()
}

/// Sets up a reader in caller memory: a Box's on `link`, or with a null `link` one whose exchanges the caller makes.
/// Returns 0, or -1 for a null or misaligned `state`, `bytes` below `vo_tag_bytes()`, or a link with no
/// `serialqueue_send` or a prefix above 8 bytes.
///
/// # Safety
/// `state` is null or points to `bytes` writable bytes, which no other call uses while this one runs, and which don't
/// move while a walk runs or a sink of the reader's is registered. `link` is null or valid, and its serialqueue is there
/// for as long as a walk runs.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_tag_init(state: *mut c_void, bytes: usize, link: *const Link) -> i32 {
    let reader = state.cast::<Reader>();
    if reader.is_null() || !reader.is_aligned() || bytes < vo_tag_bytes() {
        return -1;
    }
    let link = if link.is_null() {
        None
    } else if link.is_aligned() {
        // SAFETY: the caller gives a valid struct.
        Some(unsafe { link.read() })
    } else {
        return -1;
    };
    let long = |prefix: &Prefix| prefix.len > MAX_PREFIX;
    if link.is_some_and(|link| link.send.is_none() || link.commands.iter().chain(&link.replies).any(long)) {
        return -1;
    }
    // SAFETY: the caller gives at least a reader's bytes, aligned as checked. Each field is written in place, since a
    // reader is larger than a stack should hold.
    unsafe {
        ptr::write_bytes(state.cast::<u8>(), 0, vo_tag_bytes());
        (&raw mut (*reader).link).write(link);
        for which in [SELECT_REPLY, TRANSCEIVE_REPLY, QIDI_REPLY] {
            (&raw mut (*reader).sinks[usize::from(which)]).write(Sink {
                reader,
                prefix_len: link.map_or(0, |link| link.replies[usize::from(which)].len),
                which,
            });
        }
        let inner = &raw mut (*reader).inner;
        (&raw mut (*inner).port).write(Port::new());
        (&raw mut (*inner).running).write(Cell::new(false));
        (&raw mut (*inner).sent).write(Cell::new(None));
        (&raw mut (*inner).until).write(Cell::new(0.0));
        (&raw mut (*inner).waiting).write(Cell::new(None));
        let found = (*reader).found.get();
        (&raw mut (*found).tag).write(Tag::NONE);
        (&raw mut (*found).check).write(Check::ALLOWED);
        (&raw mut (*found).now).write(Decoded::EMPTY);
        (&raw mut (*found).report).write(Report::EMPTY);
        (&raw mut (*found).slot).write(SlotRead::EMPTY);
        (&raw mut (*reader).magic).write(MAGIC);
    }
    0
}

/// What `vo_tag_sink` takes for one of the reader's replies: 0 for `fm17550_select`'s, 1 for `fm17550_transceive`'s, 2
/// for QIDI's read's. Null for any other, or a reader that isn't set up.
///
/// # Safety
/// `state` is a reader `vo_tag_init` set up, or null.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_tag_sink_of(state: *mut c_void, which: i32) -> *mut c_void {
    // SAFETY: the caller gives a reader or null.
    let reader = unsafe { reader(state) };
    let sink = usize::try_from(which)
        .ok()
        .and_then(|which| reader?.sinks.get(which))
        .map_or(ptr::null(), ptr::from_ref);
    sink.cast_mut().cast()
}

/// Klipper's serial-thread callback (`fastsink_cb`) for a reader's replies. It goes on with the walk that waits for the
/// reply, and sends its next command. A malformed block is no reply.
///
/// # Safety
/// `sink` is `vo_tag_sink_of`'s for a reader that is still there, or null, and only one thread calls this for it.
/// `data` is null or points to `len` readable bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_tag_sink(sink: *mut c_void, eventtime: f64, data: *const u8, len: i32) {
    let sink = sink.cast::<Sink>();
    let Ok(len) = usize::try_from(len) else {
        return;
    };
    if sink.is_null() || !sink.is_aligned() || data.is_null() {
        return;
    }
    // SAFETY: the caller gives a sink in a reader that is set up, which never changes, and `len` bytes at `data`.
    let (sink, block) = unsafe { (&*sink, core::slice::from_raw_parts(data, len)) };
    // SAFETY: a sink's reader is the one it is in.
    let Some(reader) = (unsafe { reader(sink.reader.cast()) }) else {
        return;
    };
    let Some(reply) = Reply::parse(sink.which, eventtime, block, sink.prefix_len as usize) else {
        return;
    };
    // SAFETY: only the serial thread calls this.
    unsafe { reader.mailbox.put(reply) };
    reader.locked(|inner| reader.receive(inner));
}

/// Starts a walk, which the next `vo_tag_step` begins. `what` is 1 to look for a tag, 2 to look twice, as after an
/// exchange with one, 3 to read the tag at the reader, 4 to see what the selected tag holds and whether it may be
/// written, 5 to write `data` to it from MIFARE block 4 or page 4 on, 6 to read all of it for a report, 7 to read a
/// slot's tag, and 8 to read it with QIDI's command. `ident` is the selected tag's, for 4 to 6. Returns 0, -1 for an
/// argument that isn't valid, or -2 while a walk runs.
///
/// # Safety
/// `state` is a reader `vo_tag_init` set up, or null. `ident` is null or points to 20 bytes, and `data` is null or
/// points to `len` bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_tag_start(
    state: *mut c_void,
    what: i32,
    ident: *const u8,
    openspool: i32,
    data: *const u8,
    len: usize,
) -> i32 {
    // SAFETY: the caller gives a reader or null.
    let Some(reader) = (unsafe { reader(state) }) else {
        return -1;
    };
    let mut selected = Ident([0; 20]);
    if (INSPECT..=REPORT).contains(&what) {
        if ident.is_null() {
            return -1;
        }
        // SAFETY: the caller gives 20 bytes.
        selected = Ident(unsafe { ident.cast::<[u8; 20]>().read_unaligned() });
    }
    let whole = if openspool == 0 {
        len == AREA
    } else {
        len.is_multiple_of(4) && len > 0
    };
    if !(LOOK..=QIDI_SLOT).contains(&what) || what == WRITE && (data.is_null() || !whole || len > MAX_WRITE) {
        return -1;
    }
    let started = reader.locked(|inner| {
        // A stop that came while the serial thread was at the walk.
        if reader.stop.swap(0, Ordering::Relaxed) != 0 {
            Reader::drop_walk(inner);
        }
        if inner.running.get() {
            return false;
        }
        if what == WRITE {
            // SAFETY: no walk runs that reads it, and the caller gives `len` bytes.
            unsafe { ptr::copy_nonoverlapping(data, inner.data.get().cast::<u8>(), len) };
        }
        inner.port.op.set(None);
        let argument = Walk {
            what,
            ident: selected,
            openspool: openspool != 0,
            len,
            port: &reader.inner.port,
            data: &reader.inner.data,
            slot: Slot {
                turn: &reader.turn,
                waiting: &reader.inner.waiting,
            },
            found: reader.found.get(),
        };
        // SAFETY: `FutureSpace` is as `future_of(walk)` says.
        unsafe { begin(inner.future.get().cast(), walk, argument) };
        inner.running.set(true);
        true
    });
    if started == Some(true) {
        0
    } else {
        -2
    }
}

/// Goes on with the walk as far as it can and writes to `out` what the caller does next. `now` is the reactor's time.
/// 0 in `doing` is nothing, since no walk runs or it has just ended, 1 is to call again after `wait` seconds, 2 to make
/// an exchange, and 3 to look at `vo_tag_found`, both then answered with `vo_tag_answer`. Returns 0, or -1 with `out`
/// unwritten for a reader that isn't set up, a null or misaligned `out`, or a `now` that isn't finite.
///
/// # Safety
/// `state` is a reader `vo_tag_init` set up, or null, and only one thread calls this and `vo_tag_answer` for it. `out`
/// is null or valid.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_tag_step(state: *mut c_void, now: f64, out: *mut Out) -> i32 {
    // SAFETY: the caller gives a reader or null.
    let Some(reader) = (unsafe { reader(state) }) else {
        return -1;
    };
    if out.is_null() || !out.is_aligned() || !now.is_finite() {
        return -1;
    }
    let next = reader
        .locked(|inner| reader.step(inner, now))
        // The serial thread is at it.
        .unwrap_or(Out::new(WAITING, LOOK_IN));
    // SAFETY: checked non-null and aligned, and the caller gives a valid struct.
    unsafe { out.write(next) };
    0
}

/// Answers what `vo_tag_step` asked. `status` is 1 for an exchange that worked or a usable block, `data` its bytes, at
/// most 44, and `logged_in` nonzero when a login worked. Returns 0, or -1 when nothing was asked.
///
/// # Safety
/// As for `vo_tag_step`, and `data` is null or points to `len` bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_tag_answer(
    state: *mut c_void,
    now: f64,
    status: i32,
    logged_in: i32,
    data: *const u8,
    len: usize,
) -> i32 {
    // SAFETY: the caller gives a reader or null.
    let Some(reader) = (unsafe { reader(state) }) else {
        return -1;
    };
    let mut answer = Answer {
        status: u8::try_from(status).unwrap_or(0).min(NO_ANSWER),
        logged_in: logged_in != 0,
        ..Answer::NONE
    };
    if !data.is_null() {
        let len = len.min(answer.data.len());
        // SAFETY: the caller gives `len` bytes.
        unsafe { ptr::copy_nonoverlapping(data, answer.data.as_mut_ptr(), len) };
        answer.len = len as u8;
        answer.bits = 8 * len as u16;
    }
    let answered = reader.locked(|inner| {
        let asked = match inner.port.op.get() {
            Some(Op::Wait(_)) | None => false,
            Some(Op::Tell(_)) => true,
            Some(_) => reader.link.is_none(),
        };
        if inner.running.get() && asked && now.is_finite() {
            reader.go_on(inner, now, Some(answer));
            return true;
        }
        false
    });
    if answered == Some(true) {
        0
    } else {
        -1
    }
}

/// Ends the walk, if one runs. The next `vo_tag_step` says it is done.
///
/// # Safety
/// As for `vo_tag_step`.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_tag_stop(state: *mut c_void) {
    // SAFETY: the caller gives a reader or null.
    if let Some(reader) = unsafe { reader(state) } {
        reader.stop.store(1, Ordering::Relaxed);
        reader.locked(Reader::drop_walk);
    }
}

/// Says that the spool of the slot whose read is about to run, or runs, turns in the moves of `legs`, `count` pairs of a
/// speed in mm/s and an acceleration, so that the read takes only a tag that turns with it. With no legs any tag does,
/// as when the spool stands still. `vo_tag_spool_stopped` says when the moves are over.
///
/// # Safety
/// As for `vo_tag_step`, and `legs` is null or points to `2 * count` doubles.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_tag_spool_turns(state: *mut c_void, legs: *const f64, count: usize) {
    // SAFETY: the caller gives a reader or null.
    let Some(reader) = (unsafe { reader(state) }) else {
        return;
    };
    let mut away = 0;
    if !legs.is_null() && legs.is_aligned() {
        for leg in 0..count {
            // SAFETY: the caller gives two doubles for each leg.
            let (speed, accel) = unsafe { (legs.add(2 * leg).read(), legs.add(2 * leg + 1).read()) };
            away = away.max(looks_away(speed, accel));
        }
    }
    reader.turn.away.store(away, Ordering::Relaxed);
    reader.turn.turning.store(u32::from(away > 0), Ordering::Relaxed);
}

/// Says that the slot's spool has stopped turning. Its read goes on, and a tag that turned with it still counts.
///
/// # Safety
/// As for `vo_tag_step`.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_tag_spool_stopped(state: *mut c_void) {
    // SAFETY: the caller gives a reader or null.
    if let Some(reader) = unsafe { reader(state) } {
        reader.turn.turning.store(0, Ordering::Relaxed);
    }
}

/// What a slot's read writes to the blank tag `id` when it comes past: 48 bytes at `area`, or nothing with a null one.
/// Returns 0, -1 for a reader that isn't set up, or -2 when the serial thread is at it, for the caller to try again.
///
/// # Safety
/// As for `vo_tag_step`, and `area` is null or points to 48 bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_tag_write_next(state: *mut c_void, id: u32, area: *const u8) -> i32 {
    // SAFETY: the caller gives a reader or null.
    let Some(reader) = (unsafe { reader(state) }) else {
        return -1;
    };
    let waiting = (!area.is_null()).then(|| Waiting {
        id,
        // SAFETY: the caller gives 48 bytes.
        area: unsafe { area.cast::<[u8; AREA]>().read_unaligned() },
    });
    match reader.locked(|inner| inner.waiting.set(waiting)) {
        Some(()) => 0,
        None => -2,
    }
}

/// What the last walk, or the one asking, found, or null for a reader that isn't set up. It stays readable until the
/// next `vo_tag_start` or `vo_tag_answer`.
///
/// # Safety
/// `state` is a reader `vo_tag_init` set up, or null.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_tag_found(state: *const c_void) -> *const Found {
    // SAFETY: the caller gives a reader or null.
    unsafe { reader(state) }.map_or(ptr::null(), |reader| reader.found.get())
}

/// A C string's text, or None for a null one or one that isn't UTF-8.
///
/// # Safety
/// `text` is null or a C string that stays while the result is used.
unsafe fn text<'a>(text: *const c_char) -> Option<&'a str> {
    if text.is_null() {
        return None;
    }
    // SAFETY: as the caller says.
    unsafe { CStr::from_ptr(text) }.to_str().ok()
}

/// # Safety
/// `colors` is null or points to `count` colors of three bytes that stay while the result is used.
unsafe fn colors<'a>(colors: *const u8, count: u32) -> &'a [Color] {
    if colors.is_null() || count > 16 {
        return &[];
    }
    // SAFETY: as the caller says, and bytes need no alignment.
    unsafe { core::slice::from_raw_parts(colors.cast(), count as usize) }
}

/// Writes to `out` the 48 bytes a tag holds for a filament: its QIDI block for `id` and `colors`, and its `name`, or
/// zeros for a null one. Returns 0, -1 for an ID that isn't shaped like QFA00 or a null `out`, or -2 for a name that is
/// empty or longer than the tag's 28 bytes.
///
/// # Safety
/// `id` and `name` are null or C strings, `rgb` is null or points to `count` colors of three bytes, and `out` is null or
/// points to 48 writable bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_tag_area(
    id: *const c_char,
    name: *const c_char,
    rgb: *const u8,
    count: u32,
    out: *mut u8,
) -> i32 {
    // SAFETY: as the caller says.
    let (id, colors) = unsafe { (text(id).unwrap_or(""), colors(rgb, count)) };
    let Some(block) = layout::qidi_block(id.as_bytes(), colors) else {
        return -1;
    };
    let field = if name.is_null() {
        Some([0; 32])
    } else {
        // SAFETY: as the caller says.
        unsafe { text(name) }.and_then(layout::name_field)
    };
    let Some(field) = field else {
        return -2;
    };
    if out.is_null() {
        return -1;
    }
    let mut area = [0; AREA];
    area[..16].copy_from_slice(&block);
    area[16..].copy_from_slice(&field);
    // SAFETY: the caller gives 48 bytes.
    unsafe { ptr::copy_nonoverlapping(area.as_ptr(), out, AREA) };
    0
}

/// Writes to `out` the pages from page 4 on that hold an OpenSpool record of the library's filament `name`, of `vendor`
/// and type `kind`, with its colors and, unless `low` is null, its nozzle's range. Returns the bytes it has, which are
/// all written only when `capacity` is at least that, or -1 for a null name or type.
///
/// # Safety
/// The texts are null or C strings, `rgb` is null or points to `count` colors of three bytes, and `out` is null or
/// points to `capacity` writable bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_tag_openspool(
    name: *const c_char,
    vendor: *const c_char,
    kind: *const c_char,
    low: *const c_char,
    high: *const c_char,
    rgb: *const u8,
    count: u32,
    out: *mut u8,
    capacity: usize,
) -> i32 {
    // SAFETY: as the caller says.
    let texts = unsafe { (text(name), text(vendor), text(kind), text(low), text(high)) };
    let (Some(name), vendor, Some(kind), low, high) = texts else {
        return -1;
    };
    let range = low.zip(high).unwrap_or(("", ""));
    let spool = Spool {
        name,
        vendor: vendor.unwrap_or(""),
        kind,
        low: range.0,
        high: range.1,
    };
    // SAFETY: as the caller says.
    let colors = unsafe { colors(rgb, count) };
    let out = if out.is_null() {
        &mut []
    } else {
        // SAFETY: as the caller says.
        unsafe { core::slice::from_raw_parts_mut(out, capacity) }
    };
    i32::try_from(layout::openspool_message(&spool, colors, out)).unwrap_or(-1)
}

/// The filament a QIDI block names, `struct vo_tag_filament`.
#[repr(C)]
pub struct Filament {
    /// Its ID, a C string.
    pub id: [u8; 6],
    pub color_count: u16,
    pub colors: [Color; MAX_BLOCK_COLORS],
}

/// Writes to `out` the filament a QIDI block names, in either of QIDI's layouts. Returns 0, or -1 when QIDI's module
/// doesn't know the block, which leaves `out` as it was.
///
/// # Safety
/// `block` is null or points to 16 bytes, and `out` is null or valid.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_tag_filament(block: *const u8, out: *mut Filament) -> i32 {
    if block.is_null() || out.is_null() || !out.is_aligned() {
        return -1;
    }
    // SAFETY: the caller gives 16 bytes.
    let block = unsafe { block.cast::<[u8; 16]>().read_unaligned() };
    if !layout::is_qidi(&block) {
        return -1;
    }
    let (name, colors, count) = layout::qidi_filament(&block);
    let mut id = [0; 6];
    id[..5].copy_from_slice(&name);
    // SAFETY: checked non-null and aligned, and the caller gives a valid struct.
    unsafe {
        out.write(Filament {
            id,
            color_count: count as u16,
            colors,
        });
    }
    0
}

/// Writes to `out` the select answer a Box's reader gives for a tag with this UID and SAK, for another reader's walk to
/// know it by. Returns 0, or -1 for a UID that isn't 4, 7, or 10 bytes.
///
/// # Safety
/// `uid` is null or points to `len` bytes, and `out` is null or points to 20 writable bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_tag_ident(uid: *const u8, len: usize, sak: u8, out: *mut u8) -> i32 {
    if uid.is_null() || out.is_null() || len > 10 {
        return -1;
    }
    // SAFETY: the caller gives `len` bytes.
    let uid = unsafe { core::slice::from_raw_parts(uid, len) };
    let Some(ident) = Ident::of(uid, sak) else {
        return -1;
    };
    // SAFETY: the caller gives 20 bytes.
    unsafe { ptr::copy_nonoverlapping(ident.0.as_ptr(), out, ident.0.len()) };
    0
}
