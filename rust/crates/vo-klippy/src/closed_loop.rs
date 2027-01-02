//! What the Max 4's X and Y motor drivers are told, and what their answers mean.
//!
//! A driver can boot on settings other than printer.cfg's, so each is set up and read back before Klipper is ready, and
//! checked again at the start of every X and Y home. The poll only asks. A driver writes some changed settings with its
//! motor off for a moment, and one written while the driver is on homing current saves that as its run current.
//!
//! Each thing Klippy does with a driver is a job (`VO_CLD_SET_UP` and the rest), written as a straight `async` function
//! below. Klippy calls `vo_cld_step`, does the action it names, and calls again with the reply, until the job is done. A
//! job lives in memory Klippy owns, as the driver does. Two can run at once, the poll's and a command's, and the bus
//! (`motor_bus.rs`) puts their requests in order.

use core::cell::Cell;
use core::ffi::{c_char, c_void};
use core::fmt::{self, Write};
use core::future::Future;
use core::pin::Pin;
use core::ptr;
use core::slice;
use core::task::{Context, Poll, Waker};

use crate::motor_bus::{write_frame, MAX_FRAME};

const READ_STATUS: u8 = 0x37;
const POSITION_ERROR: u8 = 0x39;
const READ_TEMPERATURE: u8 = 0x3b;
const READ_VERSION: u8 = 0x40;
const REBOOT: u8 = 0x41;
const READ_SETTINGS: u8 = 0x47;
const READ_STORED_FAULTS: u8 = 0x4a;
const SILENCE: u8 = 0x50;
const HOMING_TRIGGER: u8 = 0x51;
const HOMING_STATE: u8 = 0x55;
const HOMING_MODE: u8 = 0x56;
const HOMING_MODE_1_3: u8 = 0xa5;
const READ_DETECTOR: u8 = 0xf2;
/// Leaves homing state and homing mode.
const WORKING: &[u8] = &[2];
const HARDWARE_1_3: u8 = 0x13;

/// Requests in a row that end an attempt.
const MAX_UNANSWERED: u32 = 3;
/// For one driver, so that ready isn't held up for long, seconds.
const ATTEMPT_TIME: f64 = 2.0;
const SETTING_TRIES: u32 = 3;
const REBOOT_TRIES: u32 = 3;
const REBOOT_TIME: f64 = 5.0;
/// After ready.
const FIRST_POLL: f64 = 5.0;
const MIN_QUERY_CYCLE: f64 = 2.0;
/// Status requests in a row until "not connect".
const MISSED_LIMIT: u32 = 4;
/// One a poll, for a driver that may not have them.
const FAULT_READS: u32 = 3;

/// On this firmware a driver keeps its motor off after an overcurrent until it reboots, though it reads idle once the
/// motor is disabled. Its main loop has stopped, so it's told apart by a detector that never starts.
const HOLDS_OFF_FIRMWARE: Version = Version(10, 15);
/// The version Valve Oil's own firmware gives, as it is QIDI's with changes.
const OUR_FIRMWARE: Version = Version(10, 15);
/// On these a run current sent without QIDI's zero after it is stored.
const STORING_FIRMWARE: [Version; 2] = [Version(10, 13), Version(10, 15)];
const DETECTOR_TIME: f64 = 0.6;
const DETECTOR_PAUSE: f64 = 0.05;

/// 03.01.`0`.`1`, which is all a driver says of its version.
#[derive(Clone, Copy, PartialEq, Eq)]
struct Version(u8, u8);

impl fmt::Display for Version {
    fn fmt(&self, out: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(out, "03.01.{:02}.{:02}", self.0, self.1)
    }
}

/// A fault's name in `stepper_state`, what Klipper says of it after the motor's name, and what to do.
struct Fault {
    name: &'static str,
    what: &'static str,
    action: &'static str,
}

const CHECK_MOTOR: &str =
    "Turn the printer off, check that motor's cable and that the toolhead moves freely, then turn \
                           the printer on again.";
const CHECK_POWER: &str =
    "Turn the printer off and on again. If it comes back, have the printer's power supply checked.";
const OVERCURRENT: Fault = Fault {
    name: "overcurrent",
    what: "reported an overcurrent and turned the motor off.",
    action: CHECK_MOTOR,
};

/// What a driver's status code means when it's a fault.
fn fault(code: u8) -> Option<Fault> {
    let (name, what, action) = match code {
        // 9 is 03.01.10.15's code for it
        2 | 9 => return Some(OVERCURRENT),
        3 => (
            "phase_loss",
            "reported a phase loss, so a wire to the motor isn't connected, and turned the motor off.",
            "Turn the printer off, check that motor's cable, then turn the printer on again.",
        ),
        4 => (
            "overvoltage",
            "reported an overvoltage. Its supply voltage is too high.",
            CHECK_POWER,
        ),
        5 => (
            "undervoltage",
            "reported an undervoltage. Its supply voltage is too low.",
            CHECK_POWER,
        ),
        6 => (
            "out_of_tolerance",
            "reported a position error out of tolerance and turned the motor off.",
            CHECK_MOTOR,
        ),
        7 => (
            "encoder_alarm",
            "reported an encoder fault and turned the motor off.",
            CHECK_MOTOR,
        ),
        8 => (
            "high_temp_alarm",
            "reported overheating and turned the motor off.",
            "Turn the printer off, let that motor cool down, and check that the toolhead moves freely before you turn \
             the printer on again.",
        ),
        _ => return None,
    };
    Some(Fault { name, what, action })
}

// Settings

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Setting {
    Trigger,
    HomeCurrent,
    TlrError,
    RunCurrent,
    Microstep,
    TriggerCurrent,
    TriggerTime,
    TriggerSpeed,
    LagLimit,
}
use Setting::*;

const SETTING_COUNT: usize = 9;
/// The settings in the order QIDI's module sends them, and each one's function.
const SETTINGS: [(Setting, u8); 5] = [
    (Trigger, HOMING_TRIGGER),
    (HomeCurrent, 0x93),
    (TlrError, 0x88),
    (RunCurrent, 0x83),
    (Microstep, 0x84),
];
const SETTINGS_1_3: [(Setting, u8); 5] = [
    (TriggerCurrent, 0xa1),
    (TriggerTime, 0xa2),
    (TriggerSpeed, 0xa3),
    (RunCurrent, 0xa4),
    (Microstep, 0xa0),
];
const SETTINGS_REPLY: usize = 38;
/// Only Valve Oil's firmware for these drivers takes it (firmware/max4-driver): how far behind its steps, in 1024ths of a
/// step cycle, the homing motor ends a touch. In free travel it gets to 143 at 100 mm/s, and a motor slips from 256 on.
const LAG_LIMIT: (Setting, u8) = (LagLimit, 0x89);
const LAG_LIMIT_COUNTS: u32 = 180;

impl Setting {
    /// Where the reply to READ_SETTINGS has it: its first byte, and how many.
    fn held_at(self) -> Option<(usize, usize)> {
        match self {
            RunCurrent => Some((5, 2)),
            Microstep => Some((7, 1)),
            TlrError => Some((11, 1)),
            HomeCurrent => Some((33, 2)),
            LagLimit => Some((35, 2)),
            _ => None,
        }
    }

    fn label(self) -> &'static str {
        match self {
            Trigger => "homing thresholds",
            HomeCurrent => "homing current",
            TlrError => "position error check",
            RunCurrent => "run current",
            Microstep => "microsteps",
            TriggerCurrent => "homing current limit",
            TriggerTime => "homing time",
            TriggerSpeed => "homing speed",
            LagLimit => "homing end limit",
        }
    }
}

/// A setting's bytes, as the frame that sets it has them.
#[derive(Clone, Copy, PartialEq, Eq, Default)]
struct Data {
    len: u8,
    bytes: [u8; 4],
}

impl Data {
    fn of(parts: &[u8]) -> Self {
        let mut data = Data::default();
        for (into, from) in data.bytes.iter_mut().zip(parts) {
            *into = *from;
            data.len += 1;
        }
        data
    }

    fn bytes(&self) -> &[u8] {
        self.bytes.get(..self.len as usize).unwrap_or(&[])
    }

    /// The first two as a number, or the one there is.
    fn number(&self) -> u32 {
        match *self.bytes() {
            [high, low, ..] => u32::from(high) << 8 | u32::from(low),
            [only] => u32::from(only),
            [] => 0,
        }
    }
}

/// A setting the driver didn't take: what it was sent, and what it holds instead when it says.
#[derive(Clone, Copy, PartialEq, Eq)]
struct Wrong {
    sent: Data,
    held: Option<Data>,
}

/// What setup left the driver with. `Unconfirmed` is one that answers, but too few requests to set it up.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Outcome {
    Settings([Option<Wrong>; SETTING_COUNT]),
    Unconfirmed,
}
const ALL_TAKEN: [Option<Wrong>; SETTING_COUNT] = [None; SETTING_COUNT];

// Commands

/// A read of the setting after it.
const READ: u8 = 0x00;
const MAX_CURRENT: u32 = 3000;

#[derive(Clone, Copy)]
enum Does {
    /// Sends one frame: its function, hardware 1.3's when it takes another, what follows the values, and the setting it
    /// changes.
    Frame(u8, Option<u8>, &'static [u8], Option<Setting>),
    PulseDuty,
    Reboot,
    QueryCycle,
    Refuse,
}

struct Value {
    name: &'static core::ffi::CStr,
    bytes: u8,
    highest: u32,
}

struct Command {
    name: &'static core::ffi::CStr,
    help: &'static core::ffi::CStr,
    does: Does,
    values: &'static [Value],
}

const BYTE: &[Value] = &[Value {
    name: c"VALUE",
    bytes: 1,
    highest: 0xff,
}];
const WORD: &[Value] = &[Value {
    name: c"VALUE",
    bytes: 2,
    highest: 0xffff,
}];
const CURRENT: &[Value] = &[Value {
    name: c"VALUE",
    bytes: 2,
    highest: MAX_CURRENT,
}];
const THRESHOLDS: &[Value] = &[
    Value {
        name: c"SV",
        bytes: 2,
        highest: 0xffff,
    },
    Value {
        name: c"EV",
        bytes: 1,
        highest: 0xff,
    },
];
/// A value these commands check themselves.
const FREE: &[Value] = &[Value {
    name: c"VALUE",
    bytes: 0,
    highest: 0,
}];
const UPDATES: &core::ffi::CStr = c"Not in Valve Oil's Klipper";

const fn command(
    name: &'static core::ffi::CStr,
    help: &'static core::ffi::CStr,
    does: Does,
    values: &'static [Value],
) -> Command {
    Command {
        name,
        help,
        does,
        values,
    }
}

static COMMANDS: [Command; 21] = [
    command(
        c"SET_HOMING_STATE",
        c"Homing state, 1 to enter and 2 to leave",
        Does::Frame(HOMING_STATE, None, &[], None),
        BYTE,
    ),
    command(
        c"SET_HOMING_MODE",
        c"End-of-axis detector, 1 to arm and 2 to disarm",
        Does::Frame(HOMING_MODE, Some(HOMING_MODE_1_3), &[], None),
        BYTE,
    ),
    // With this zero after it, the driver keeps a run current until it reboots
    command(
        c"SET_OPERATING_CURRENT",
        c"Run current in mA",
        Does::Frame(0x83, Some(0xa4), &[0], Some(RunCurrent)),
        CURRENT,
    ),
    command(
        c"SET_HOMING_CURRENT",
        c"Homing current in mA",
        Does::Frame(0x93, None, &[], Some(HomeCurrent)),
        CURRENT,
    ),
    command(
        c"SET_HOMING_TRIGGER_CURRENT",
        c"Homing thresholds",
        Does::Frame(HOMING_TRIGGER, None, &[], Some(Trigger)),
        THRESHOLDS,
    ),
    command(
        c"SET_MICROSTEPPING",
        c"Microsteps",
        Does::Frame(0x84, Some(0xa0), &[], Some(Microstep)),
        BYTE,
    ),
    command(
        c"SET_MOTOR_TEMP_PROTECT",
        c"Overheating limit in tens of degrees",
        Does::Frame(0x4b, None, &[], None),
        BYTE,
    ),
    command(
        c"SET_STALL_TOLERANCE",
        c"Position error limit",
        Does::Frame(0x89, None, &[], None),
        WORD,
    ),
    command(
        c"ENTER_ENFORCE_MODE",
        c"Enter enforce mode",
        Does::Frame(0x82, None, &[3], None),
        &[],
    ),
    command(
        c"EXIT_ENFORCE_MODE",
        c"Leave enforce mode",
        Does::Frame(0x82, None, &[1], None),
        &[],
    ),
    command(
        c"CLOSE_TLR_ERROR",
        c"Turn the position error check off",
        Does::Frame(0x88, None, &[0], Some(TlrError)),
        &[],
    ),
    command(
        c"OPEN_TLR_ERROR",
        c"Turn the position error check on",
        Does::Frame(0x88, None, &[1], Some(TlrError)),
        &[],
    ),
    command(
        c"READ_MOTOR_STATUS",
        c"Ask for the status",
        Does::Frame(READ_STATUS, None, &[], None),
        &[],
    ),
    command(
        c"READ_MOTOR_VERSION",
        c"Ask for the firmware version",
        Does::Frame(READ_VERSION, None, &[], None),
        &[],
    ),
    command(
        c"READ_MOTOR_TEMP",
        c"Ask for the temperature",
        Does::Frame(READ_TEMPERATURE, None, &[], None),
        &[],
    ),
    command(
        c"READ_MOTOR_CURRENT",
        c"Ask for the run current",
        Does::Frame(READ, None, &[0x83], None),
        &[],
    ),
    command(
        c"READ_CODER_ERROR",
        c"Ask for the position error",
        Does::Frame(POSITION_ERROR, None, &[], None),
        &[],
    ),
    command(
        c"SET_MINIMUM_PULSE_DUTY",
        c"Step pulse filter, 0, 4, 20 or 40",
        Does::PulseDuty,
        FREE,
    ),
    command(c"SET_RESET_MOTOR", c"Reboot the driver", Does::Reboot, &[]),
    command(
        c"SET_QUERY_CYCLE",
        c"Seconds between status requests",
        Does::QueryCycle,
        FREE,
    ),
    // QIDI's for hardware 1.3, which its packages have no image for any more
    command(c"UPGRADE_MOTOR_V13", UPDATES, Does::Refuse, &[]),
];

const PULSE_DUTY: u8 = 0x87;

/// What a driver stores in its flash, its live run current along with it.
fn is_stored(function: u8) -> bool {
    matches!(
        function,
        0x4b | HOMING_TRIGGER | 0x82 | 0x83 | 0x84 | PULSE_DUTY | 0x88 | 0x89 | 0x93 | 0xa0 | 0xa4
    )
}

// What Klippy passes and gets

/// The driver left too many requests of an attempt unanswered.
struct Unfinished;
type Attempt<T> = Result<T, Unfinished>;

/// Jobs, `vo_cld_begin`'s `job`.
pub const VO_CLD_SET_UP: i32 = 0;
pub const VO_CLD_CHECK: i32 = 1;
pub const VO_CLD_FAULTS: i32 = 2;
pub const VO_CLD_POLL: i32 = 3;
pub const VO_CLD_COMMAND: i32 = 4;

/// What Klippy does next, `vo_cld_action.kind`. The job is over, and `text` is the error it ended with, if it has one.
/// `until` is when the next poll is due, or negative for never.
pub const VO_CLD_DONE: i32 = 0;
/// Send `data` and wait for its reply, no longer than `until` unless that's negative.
pub const VO_CLD_ASK: i32 = 1;
/// Send `data`, and don't wait.
pub const VO_CLD_SEND: i32 = 2;
/// Wait until `until`.
pub const VO_CLD_PAUSE: i32 = 3;
/// Log `text` and show it in the console, which waits until somebody listens.
pub const VO_CLD_SAY: i32 = 4;
/// Answer the command with `text`.
pub const VO_CLD_TELL: i32 = 5;
pub const VO_CLD_LOG: i32 = 6;
pub const VO_CLD_WARN: i32 = 7;
/// `vo_cld_hear` only: stop Klipper, with `text` as the reason.
pub const VO_CLD_FAULT: i32 = 8;

const TEXT: usize = 640;

/// `struct vo_cld_action`.
#[repr(C)]
pub struct Action {
    pub kind: i32,
    pub len: u32,
    pub until: f64,
    pub data: [u8; MAX_FRAME],
    /// Ends with a zero byte.
    pub text: [u8; TEXT],
}

/// `struct vo_cld_config`: printer.cfg's options, which Klippy has checked against their ranges.
#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct Config {
    pub address: u32,
    pub run_current: u32,
    pub home_current: u32,
    pub microstep: u32,
    pub homing_trigger_sval: u32,
    pub homing_trigger_eval: u32,
    pub trigger_current: u32,
    pub trigger_time: u32,
    pub trigger_speed: u32,
    /// Klipper's batch mode, where nothing answers.
    pub batch: u32,
    pub query_cycle: f64,
    /// The axis, a lower-case letter.
    pub axis: u8,
}

/// `struct vo_cld_status`, what `get_status` is made from. Empty text stands for None.
#[repr(C)]
#[derive(Clone, Copy, PartialEq)]
pub struct Status {
    pub state: *const c_char,
    pub version: [u8; 16],
    pub hardware: [u8; 8],
    pub answers: i32,
    pub has_temperature: i32,
    pub temperature: i32,
    /// Whether the driver has said which faults it stored, whose names `faults` has between commas.
    pub has_faults: i32,
    /// Whether the firmware is Valve Oil's.
    pub ours: i32,
    pub faults: [u8; 96],
}

struct Text<'a> {
    into: &'a mut [u8],
    len: usize,
}

impl Text<'_> {
    /// Writes as much as fits before a zero byte.
    fn put(into: &mut [u8], what: fmt::Arguments<'_>) {
        let mut text = Text { into, len: 0 };
        let _ = text.write_fmt(what);
        let end = text.len;
        if let Some(byte) = text.into.get_mut(end) {
            *byte = 0;
        }
    }
}

impl Write for Text<'_> {
    fn write_str(&mut self, more: &str) -> fmt::Result {
        for byte in more.bytes() {
            if self.len + 1 >= self.into.len() {
                break;
            }
            if let Some(place) = self.into.get_mut(self.len) {
                *place = byte;
                self.len += 1;
            }
        }
        Ok(())
    }
}

/// A reply, whole and from this driver. Every read past its end is 0, which no check takes for a yes.
#[derive(Clone, Copy)]
struct Reply {
    len: u8,
    data: [u8; MAX_FRAME],
}

impl Reply {
    fn at(&self, place: usize) -> u8 {
        self.data
            .get(place)
            .copied()
            .filter(|_| place < self.len as usize)
            .unwrap_or(0)
    }

    fn part(&self, from: usize, count: usize) -> Data {
        Data::of(self.data.get(from..from + count).unwrap_or(&[]))
    }

    /// An acknowledgement's yes.
    fn taken(&self) -> bool {
        self.at(3) != 0
    }
}

// The driver

/// "VOCL", which `vo_cld_init` writes and every other call checks.
const MAGIC: u32 = 0x564f_434c;

/// One driver, in caller memory. Its jobs share it, so it's all cells. Only Klippy's main thread calls.
#[repr(C)]
struct Driver {
    magic: u32,
    address: u8,
    /// The axis in capitals.
    motor: char,
    batch: bool,
    configured_run_current: Option<Data>,
    /// What the driver should hold, as the data of the frame that sets it.
    wanted: [Cell<Option<Data>>; SETTING_COUNT],
    query_cycle: Cell<f64>,

    // This call's
    now: Cell<f64>,
    stopped: Cell<bool>,
    reply: Cell<Option<Reply>>,
    action: Cell<*mut Action>,

    // What the driver last said
    code: Cell<Option<u8>>,
    version: Cell<Option<Version>>,
    hardware: Cell<Option<u8>>,
    /// Whether the firmware is Valve Oil's.
    ours: Cell<bool>,
    temperature: Cell<Option<i32>>,
    stored_faults: Cell<Option<[u8; 5]>>,
    missed: Cell<u32>,
    ask_version: Cell<bool>,
    fault_reads: Cell<u32>,

    // Setup
    set_up: Cell<bool>,
    /// None until the driver has answered READ_SETTINGS once.
    has_settings_reply: Cell<Option<bool>>,
    /// The settings the driver didn't take at the last setup.
    wrong: Cell<Outcome>,
    quiet_until: Cell<f64>,
    motor_tested: Cell<bool>,
    /// Whether the driver has left homing state for certain, and what that hangs on when a command sends 0x55 and
    /// doesn't wait.
    working: Cell<bool>,
    leaving: Cell<bool>,
    state_unanswered: Cell<bool>,
    /// X and Y homes running. A reply from the homing driver can end its touch early, so the poll waits.
    homes: Cell<i32>,
    starting: Cell<bool>,
    unanswered: Cell<u32>,
    deadline: Cell<f64>,
    published: Cell<Option<Status>>,
}

/// Gives Klippy the action once, and the job goes on when Klippy is back.
struct Act {
    given: bool,
}

impl Future for Act {
    type Output = ();
    fn poll(mut self: Pin<&mut Self>, _: &mut Context<'_>) -> Poll<()> {
        if self.given {
            return Poll::Ready(());
        }
        self.given = true;
        Poll::Pending
    }
}

/// What a job ended with: nothing, or an error in the action's text.
type Ended = Result<(), ()>;

impl Driver {
    fn new(config: &Config) -> Self {
        let two = |value: u32| [(value >> 8) as u8, value as u8];
        let sent = |value: u32, data: Data| (value != 0).then_some(data);
        let [start_high, start_low] = two(config.homing_trigger_sval);
        let [run_high, run_low] = two(config.run_current);
        let run_current = sent(config.run_current, Data::of(&[run_high, run_low, 0]));
        // As in QIDI's module, most aren't sent at 0. This is Setting's order.
        let wanted = [
            sent(
                config.homing_trigger_sval,
                Data::of(&[start_high, start_low, config.homing_trigger_eval as u8]),
            ),
            sent(config.home_current, Data::of(&two(config.home_current))),
            Some(Data::of(&[0])),
            run_current,
            sent(config.microstep, Data::of(&[config.microstep as u8])),
            Some(Data::of(&two(config.trigger_current))),
            sent(config.trigger_time, Data::of(&two(config.trigger_time))),
            Some(Data::of(&two(config.trigger_speed))),
            Some(Data::of(&two(LAG_LIMIT_COUNTS))),
        ];
        Driver {
            magic: MAGIC,
            address: config.address as u8,
            motor: config.axis.to_ascii_uppercase() as char,
            batch: config.batch != 0,
            configured_run_current: run_current,
            wanted: wanted.map(Cell::new),
            query_cycle: Cell::new(at_least(config.query_cycle, MIN_QUERY_CYCLE)),
            now: Cell::new(0.0),
            stopped: Cell::new(false),
            reply: Cell::new(None),
            action: Cell::new(ptr::null_mut()),
            code: Cell::new(None),
            version: Cell::new(None),
            hardware: Cell::new(None),
            ours: Cell::new(false),
            temperature: Cell::new(None),
            stored_faults: Cell::new(None),
            missed: Cell::new(0),
            ask_version: Cell::new(true),
            fault_reads: Cell::new(FAULT_READS),
            set_up: Cell::new(false),
            has_settings_reply: Cell::new(None),
            wrong: Cell::new(Outcome::Settings(ALL_TAKEN)),
            quiet_until: Cell::new(0.0),
            motor_tested: Cell::new(false),
            working: Cell::new(false),
            leaving: Cell::new(false),
            state_unanswered: Cell::new(false),
            homes: Cell::new(0),
            starting: Cell::new(true),
            unanswered: Cell::new(0),
            deadline: Cell::new(0.0),
            published: Cell::new(None),
        }
    }

    fn wanted(&self, setting: Setting) -> Option<Data> {
        self.wanted.get(setting as usize).and_then(Cell::get)
    }

    fn is_1_3(&self) -> bool {
        self.hardware.get() == Some(HARDWARE_1_3)
    }

    fn fault(&self) -> Option<Fault> {
        self.code.get().and_then(fault)
    }

    // Actions

    fn write(&self, kind: i32, until: f64, data: &[u8], text: fmt::Arguments<'_>) {
        // SAFETY: vo_cld_step and vo_cld_hear set it to the caller's action for as long as they run, and nothing holds
        // another reference to that.
        let Some(action) = (unsafe { self.action.get().as_mut() }) else {
            return;
        };
        action.kind = kind;
        action.until = until;
        action.len = 0;
        for (into, from) in action.data.iter_mut().zip(data) {
            *into = *from;
            action.len += 1;
        }
        Text::put(&mut action.text, text);
    }

    async fn act(&self, kind: i32, until: f64, data: &[u8]) {
        self.write(kind, until, data, format_args!(""));
        Act { given: false }.await;
    }

    async fn say(&self, kind: i32, text: fmt::Arguments<'_>) {
        self.write(kind, 0.0, &[], text);
        Act { given: false }.await;
    }

    async fn pause(&self, until: f64) {
        self.act(VO_CLD_PAUSE, until, &[]).await;
    }

    fn fail(&self, text: fmt::Arguments<'_>) -> Ended {
        self.write(VO_CLD_DONE, -1.0, &[], text);
        Err(())
    }

    /// The error of a home that can't start. When Klipper has stopped, that's why.
    fn home_error(&self, text: fmt::Arguments<'_>) -> Ended {
        if self.stopped.get() {
            let motor = self.motor;
            return self.fail(format_args!(
                "The {motor} motor can't home because Klipper has stopped."
            ));
        }
        self.fail(text)
    }

    // Requests

    fn frame(&self, function: u8, data: &[u8]) -> ([u8; MAX_FRAME], usize) {
        if function == HOMING_STATE {
            // An acknowledgement doesn't say what it's for, so one that's still out counts only if it's for leaving as
            // well
            self.leaving
                .set(data == WORKING && (self.leaving.get() || !self.state_unanswered.get()));
            self.state_unanswered.set(true);
            self.working.set(false);
        }
        let mut frame = [0; MAX_FRAME];
        let len = write_frame(self.address, function, data, &mut frame).unwrap_or(0);
        (frame, len)
    }

    async fn send(&self, function: u8, data: &[u8]) {
        let (frame, len) = self.frame(function, data);
        self.act(VO_CLD_SEND, 0.0, frame.get(..len).unwrap_or(&[])).await;
    }

    /// Whether nothing may be sent.
    fn blocked(&self) -> bool {
        self.batch || self.stopped.get() || self.now.get() < self.quiet_until.get()
    }

    /// Sends a request and waits for its reply, until `deadline` unless that's negative. None without one, or when
    /// nothing may be sent. A length of 0 takes a reply of any.
    async fn ask(&self, function: u8, data: &[u8], length: usize, deadline: f64) -> Option<Reply> {
        if self.blocked() || (deadline >= 0.0 && self.now.get() >= deadline) {
            return None;
        }
        let (frame, len) = self.frame(function, data);
        self.act(VO_CLD_ASK, deadline, frame.get(..len).unwrap_or(&[])).await;
        self.reply
            .take()
            .filter(|reply| length == 0 || reply.len as usize == length)
    }

    fn begin(&self) {
        self.unanswered.set(0);
        self.deadline.set(self.now.get() + ATTEMPT_TIME);
    }

    /// One request of the attempt `begin` started.
    async fn attempt(&self, function: u8, data: &[u8], length: usize) -> Option<Reply> {
        let reply = self.ask(function, data, length, self.deadline.get()).await;
        self.unanswered
            .set(if reply.is_some() { 0 } else { self.unanswered.get() + 1 });
        reply
    }

    /// The reply to a request, which is sent again while the attempt lasts.
    async fn get(&self, function: u8, data: &[u8], length: usize) -> Attempt<Reply> {
        while self.unanswered.get() < MAX_UNANSWERED && self.now.get() < self.deadline.get() && !self.stopped.get() {
            if let Some(reply) = self.attempt(function, data, length).await {
                return Ok(reply);
            }
        }
        Err(Unfinished)
    }

    async fn must(&self, function: u8, data: &[u8]) -> Attempt<()> {
        if self.get(function, data, 5).await?.taken() {
            Ok(())
        } else {
            Err(Unfinished)
        }
    }

    // Setup. Klipper's start, homes and commands never overlap

    async fn open(&self) -> Attempt<()> {
        if self.attempt(READ_STATUS, &[], 5).await.is_none() {
            // Ends the silence that an update cut short can leave it in
            self.attempt(SILENCE, &[3], 5).await;
            self.get(READ_STATUS, &[], 5).await?;
        }
        Ok(())
    }

    /// It also brings back the run current from before the last home.
    async fn leave_homing(&self) -> Attempt<()> {
        self.working.set(false);
        while !self.working.get() {
            self.must(HOMING_STATE, WORKING).await?;
        }
        Ok(())
    }

    async fn homing_mode(&self, data: &[u8]) -> Attempt<()> {
        let function = if self.is_1_3() { HOMING_MODE_1_3 } else { HOMING_MODE };
        self.must(function, data).await
    }

    /// Each setting the driver takes, its function, and its data.
    fn settings(&self) -> impl Iterator<Item = (Setting, u8, Data)> + '_ {
        let table = if self.is_1_3() { SETTINGS_1_3 } else { SETTINGS };
        table
            .into_iter()
            .chain(self.ours.get().then_some(LAG_LIMIT))
            .filter_map(|(setting, function)| Some((setting, function, self.wanted(setting)?)))
    }

    /// QIDI's frame for the run current the driver should be on.
    fn run_current(&self) -> Option<(u8, Data)> {
        self.settings()
            .find(|(setting, _, _)| *setting == RunCurrent)
            .map(|(_, function, data)| (function, data))
    }

    /// The driver's 38-byte settings reply. None if it doesn't have it, or has never given it and leaves the request
    /// unanswered.
    async fn read_settings(&self) -> Attempt<Option<Reply>> {
        match self.has_settings_reply.get() {
            Some(false) => return Ok(None),
            Some(true) => return self.get(READ_SETTINGS, &[], SETTINGS_REPLY).await.map(Some),
            None => {}
        }
        let mut reply = self.attempt(READ_SETTINGS, &[], 0).await;
        if reply.is_none() {
            reply = self.attempt(READ_SETTINGS, &[], 0).await;
        }
        let Some(reply) = reply else {
            // Ends the attempt here if the driver has gone
            self.get(READ_STATUS, &[], 5).await?;
            return Ok(None);
        };
        let whole = reply.len as usize == SETTINGS_REPLY;
        self.has_settings_reply.set(Some(whole));
        Ok(whole.then_some(reply))
    }

    fn differences(&self, held: Option<Reply>, refused: [bool; SETTING_COUNT]) -> [Option<Wrong>; SETTING_COUNT] {
        let mut wrong = ALL_TAKEN;
        for (setting, _, sent) in self.settings() {
            let found = match (held, setting.held_at()) {
                (Some(held), Some((from, count))) => {
                    let value = held.part(from, count);
                    (Some(value.bytes()) != sent.bytes().get(..count)).then_some(Wrong {
                        sent,
                        held: Some(value),
                    })
                }
                _ => refused
                    .get(setting as usize)
                    .is_some_and(|refused| *refused)
                    .then_some(Wrong { sent, held: None }),
            };
            if let Some(place) = wrong.get_mut(setting as usize) {
                *place = found;
            }
        }
        wrong
    }

    /// Whether setup's first try may store the run current. One from SET_OPERATING_CURRENT lasts only until Klipper
    /// restarts.
    fn stores_run_current(&self) -> bool {
        self.version
            .get()
            .is_some_and(|version| STORING_FIRMWARE.contains(&version))
            && !self.is_1_3()
            && self.wanted(RunCurrent) == self.configured_run_current
    }

    /// Whether the driver took a setting. Homing state was left first.
    async fn write_setting(&self, setting: Setting, function: u8, data: Data, store: bool) -> Attempt<bool> {
        if store && setting == RunCurrent {
            // A driver that doesn't take it this way gets QIDI's frame
            let stored = data.bytes().split_last().map_or(&[][..], |(_, stored)| stored);
            if self
                .attempt(function, stored, 5)
                .await
                .is_some_and(|reply| reply.taken())
            {
                return Ok(true);
            }
        }
        Ok(self.get(function, data.bytes(), 5).await?.taken())
    }

    async fn set_up(&self) -> Attempt<()> {
        self.set_up.set(false);
        self.begin();
        self.open().await?;
        if self.fault().is_some() {
            return Ok(());
        }
        self.get(READ_VERSION, &[], 8).await?;
        self.leave_homing().await?;
        self.homing_mode(WORKING).await?;
        let mut store = self.stores_run_current();
        let mut wrong = ALL_TAKEN;
        for _ in 0..SETTING_TRIES {
            let mut refused = [false; SETTING_COUNT];
            for (setting, function, data) in self.settings() {
                let taken = self.write_setting(setting, function, data, store).await?;
                if let Some(place) = refused.get_mut(setting as usize) {
                    *place = !taken;
                }
            }
            store = false;
            let held = self.read_settings().await?;
            wrong = self.differences(held, refused);
            if wrong == ALL_TAKEN {
                break;
            }
        }
        self.set_up.set(true);
        let axis = self.motor.to_ascii_lowercase();
        self.say(VO_CLD_LOG, format_args!("closed_loop {axis}: set up")).await;
        self.report(Outcome::Settings(wrong)).await;
        Ok(())
    }

    /// Once for each difference, or every home would repeat it.
    async fn report(&self, wrong: Outcome) {
        let before = self.wrong.replace(wrong);
        if wrong == Outcome::Settings(ALL_TAKEN) || wrong == before {
            return;
        }
        let motor = self.motor;
        self.say(
            VO_CLD_SAY,
            format_args!(
                "!! The {motor} motor's driver didn't take all its settings. {wrong} The printer can still home."
            ),
        )
        .await;
    }

    /// Within an attempt. A driver can miss the request, and one whose acknowledgement was lost is gone when it's asked.
    async fn reboot(&self) {
        for _ in 0..REBOOT_TRIES {
            match self.attempt(REBOOT, &[], 5).await {
                Some(reply) if reply.taken() => break,
                Some(_) => {}
                None => {
                    if self.attempt(READ_STATUS, &[], 5).await.is_none() {
                        break;
                    }
                }
            }
        }
        self.set_up.set(false);
        self.working.set(false);
        // It answers with its old state for up to 100 ms and is then gone for up to about 3 s
        self.quiet_until.set(self.now.get() + REBOOT_TIME);
    }

    async fn wait_reboot(&self) {
        if self.now.get() < self.quiet_until.get() && !self.stopped.get() {
            self.pause(self.quiet_until.get()).await;
        }
    }

    /// Klipper's start. An overcurrent shows until the motor is turned off, so a driver with a fault is rebooted here.
    async fn start(&self) {
        if self.batch {
            self.starting.set(false);
            return;
        }
        let axis = self.motor.to_ascii_lowercase();
        if self.set_up().await.is_err() {
            self.say(
                VO_CLD_WARN,
                format_args!("closed_loop {axis}: not set up, it left requests unanswered"),
            )
            .await;
        } else if self.fault().is_some() {
            let motor = self.motor;
            self.say(
                VO_CLD_SAY,
                format_args!(
                    "!! The {motor} motor's driver reported a fault ({}) as Klipper started, so it was restarted.",
                    Spaced(self.state_text())
                ),
            )
            .await;
            self.reboot().await;
        }
        self.starting.set(false);
    }

    // The poll

    fn skips_poll(&self) -> bool {
        self.homes.get() != 0 || self.blocked()
    }

    async fn poll_ask(&self, function: u8, length: usize) -> Option<Reply> {
        if self.skips_poll() {
            return None;
        }
        self.ask(function, &[], length, -1.0).await
    }

    async fn poll(&self) {
        if self.skips_poll() {
            return;
        }
        if self.poll_ask(READ_STATUS, 5).await.is_none() {
            if !self.skips_poll() {
                self.note_missed().await;
            }
            return;
        }
        let missed = self.missed.replace(0);
        if missed != 0 {
            let axis = self.motor.to_ascii_lowercase();
            self.say(
                VO_CLD_LOG,
                format_args!("closed_loop {axis}: answers again after {missed} unanswered status requests"),
            )
            .await;
        }
        if self.ask_version.get() {
            self.poll_ask(READ_VERSION, 8).await;
        }
        if self.poll_ask(READ_TEMPERATURE, 6).await.is_none() && !self.skips_poll() {
            self.temperature.set(None);
        }
        if self.fault_reads.get() != 0 && !self.skips_poll() {
            self.fault_reads.set(self.fault_reads.get() - 1);
            self.poll_ask(READ_STORED_FAULTS, 9).await;
        }
    }

    async fn note_missed(&self) {
        let missed = self.missed.get().saturating_add(1);
        self.missed.set(missed);
        self.temperature.set(None);
        if missed == MISSED_LIMIT {
            // The driver may come back with anything, apart from its version, which stays shown until it's asked again
            self.set_up.set(false);
            self.working.set(false);
            self.code.set(None);
            self.stored_faults.set(None);
            self.ask_version.set(true);
            self.fault_reads.set(FAULT_READS);
        }
        if missed <= MISSED_LIMIT {
            let axis = self.motor.to_ascii_lowercase();
            self.say(
                VO_CLD_LOG,
                format_args!("closed_loop {axis}: no answer to {missed} status requests in a row"),
            )
            .await;
        }
    }

    // X and Y homes

    /// Gives the driver what it should hold if it holds anything else. Ends with an error, before X or Y moves, when it
    /// can't home.
    async fn check_before_home(&self) -> Ended {
        if self.batch {
            return Ok(());
        }
        self.wait_reboot().await;
        self.check_settings().await?;
        if !self.motor_tested.get() && self.version.get() == Some(HOLDS_OFF_FIRMWARE) {
            self.test_motor().await?;
        }
        Ok(())
    }

    /// After a touch that failed, before the motors move on or are turned off, which clears most faults. A fault stops
    /// Klipper as its reply comes.
    async fn read_faults(&self) {
        self.begin();
        let _ = self.get(READ_STATUS, &[], 5).await;
    }

    fn silent(&self) -> Ended {
        let motor = self.motor;
        self.home_error(format_args!(
            "The {motor} motor's driver isn't answering, so homing stopped before moving. Check that motor's cable, \
             then home again."
        ))
    }

    async fn require_answer(&self) -> Ended {
        self.begin();
        match self.open().await {
            Ok(()) => Ok(()),
            Err(Unfinished) => self.silent(),
        }
    }

    async fn check_settings(&self) -> Ended {
        self.require_answer().await?;
        if self.set_up.get() && matches!(self.holds_settings().await, Ok(true)) {
            return Ok(());
        }
        if self.set_up().await.is_err() {
            self.require_answer().await?;
            self.report(Outcome::Unconfirmed).await;
        }
        Ok(())
    }

    /// Whether the driver is as setup left it. Its settings reply doesn't have the homing thresholds, so those are sent
    /// again.
    async fn holds_settings(&self) -> Attempt<bool> {
        let before = match self.wrong.get() {
            Outcome::Settings(wrong) => wrong,
            Outcome::Unconfirmed => ALL_TAKEN,
        };
        let mut on_run_current = false;
        if let Some(held) = self.read_settings().await? {
            let wrong = self.differences(Some(held), [false; SETTING_COUNT]);
            if wrong != before.map(|each| each.filter(|wrong| wrong.held.is_some())) {
                return Ok(false);
            }
            let run_current_held = wrong.get(RunCurrent as usize).is_some_and(Option::is_none);
            on_run_current = self.wanted(RunCurrent).is_some() && run_current_held;
        }
        let Some((_, function, data)) = self.settings().find(|(_, function, _)| *function == HOMING_TRIGGER) else {
            return Ok(true);
        };
        if !on_run_current {
            // A changed one would save the homing current
            self.leave_homing().await?;
        }
        let taken = self.get(function, data.bytes(), 5).await?.taken();
        if !on_run_current {
            if let Some((function, data)) = self.run_current() {
                self.get(function, data.bytes(), 5).await?;
            }
        }
        let refused_before = before.get(Trigger as usize).copied().flatten() == Some(Wrong { sent: data, held: None });
        Ok(taken || refused_before)
    }

    async fn test_motor(&self) -> Ended {
        let mut started = self.starts_detector().await?;
        if started == Some(false) {
            let axis = self.motor.to_ascii_lowercase();
            self.say(
                VO_CLD_WARN,
                format_args!("closed_loop {axis}: keeps its motor off, rebooting it"),
            )
            .await;
            self.begin();
            self.reboot().await;
            self.wait_reboot().await;
            self.check_settings().await?;
            started = self.starts_detector().await?;
            if started == Some(false) {
                let motor = self.motor;
                return self.home_error(format_args!(
                    "The {motor} motor's driver keeps its motor off, as it does after an overcurrent, so homing stopped \
                     before moving. Turn the printer off, check that motor's cable, then turn the printer on again."
                ));
            }
        }
        self.motor_tested.set(started == Some(true));
        Ok(())
    }

    async fn watch_detector(&self) -> Attempt<bool> {
        self.homing_mode(WORKING).await?;
        let starts = self.get(READ_DETECTOR, &[], 12).await?.at(4);
        self.homing_mode(&[1]).await?;
        let until = self.now.get() + DETECTOR_TIME;
        while self.now.get() < until {
            self.pause(self.now.get() + DETECTOR_PAUSE).await;
            if self.get(READ_DETECTOR, &[], 12).await?.at(4) == starts.wrapping_add(1) {
                return Ok(true);
            }
        }
        Ok(false)
    }

    /// Whether the driver starts its end-of-axis detector, None if it didn't say.
    async fn starts_detector(&self) -> Result<Option<bool>, ()> {
        self.begin();
        let started = self.watch_detector().await.ok();
        if started.is_none() {
            let axis = self.motor.to_ascii_lowercase();
            self.say(
                VO_CLD_WARN,
                format_args!("closed_loop {axis}: detector not tested, it left requests unanswered"),
            )
            .await;
        }
        self.begin();
        if self.homing_mode(WORKING).await.is_err() {
            self.silent()?;
        }
        Ok(started)
    }

    // Commands

    /// Whether it was sent.
    async fn command_frame(&self, name: &str, function: u8, data: Data, setting: Option<Setting>) -> bool {
        self.wait_reboot().await;
        let mut restore = false;
        if is_stored(function) && !self.working.get() && !self.batch {
            restore = setting != Some(RunCurrent);
            self.begin();
            if self.leave_homing().await.is_err() {
                let motor = self.motor;
                self.say(
                    VO_CLD_TELL,
                    format_args!("{name} wasn't sent, since the {motor} motor's driver isn't answering."),
                )
                .await;
                return false;
            }
        }
        if let Some(setting) = setting {
            if let Some(place) = self.wanted.get(setting as usize) {
                place.set(Some(data));
            }
        } else if function == HOMING_STATE && data.bytes() == WORKING {
            // A driver already on its homing current remembers no other as it enters homing state, and goes back to an
            // older one
            let home = self.wanted(HomeCurrent);
            restore =
                home.is_some() && home.map(|data| data.number()) == self.wanted(RunCurrent).map(|data| data.number());
        }
        self.send(function, data.bytes()).await;
        if restore {
            if let Some((function, data)) = self.run_current() {
                self.send(function, data.bytes()).await;
            }
        }
        true
    }

    async fn run_command(&self, index: usize, values: [f64; 2]) -> Ended {
        let Some(command) = COMMANDS.get(index) else {
            return Ok(());
        };
        let name = command.name.to_str().unwrap_or("");
        let motor = self.motor;
        let axis = motor.to_ascii_lowercase();
        let [value, _] = values;
        match command.does {
            Does::Frame(function, on_1_3, tail, setting) => {
                let mut data = Data::default();
                let mut put = |byte: u8| {
                    if let Some(place) = data.bytes.get_mut(data.len as usize) {
                        *place = byte;
                        data.len += 1;
                    }
                };
                for (spec, value) in command.values.iter().zip(values) {
                    if !(0.0..=f64::from(spec.highest)).contains(&value) {
                        return self.fail(format_args!("{name} takes values from 0 to {}", spec.highest));
                    }
                    let value = value as u32;
                    if spec.bytes == 2 {
                        put((value >> 8) as u8);
                    }
                    put(value as u8);
                }
                tail.iter().for_each(|byte| put(*byte));
                let function = on_1_3.filter(|_| self.is_1_3()).unwrap_or(function);
                self.command_frame(name, function, data, setting).await;
            }
            Does::PulseDuty => {
                let duty = match value {
                    0.0 => 0,
                    4.0 => 1,
                    20.0 => 2,
                    40.0 => 3,
                    _ => {
                        return self.fail(format_args!("SET_MINIMUM_PULSE_DUTY takes a VALUE of 0, 4, 20 or 40"));
                    }
                };
                if self.command_frame(name, PULSE_DUTY, Data::of(&[duty]), None).await {
                    self.say(
                        VO_CLD_TELL,
                        format_args!("SET_MINIMUM_PULSE_DUTY {axis} to {}", value as u32),
                    )
                    .await;
                }
            }
            Does::Reboot => {
                self.wait_reboot().await;
                self.begin();
                self.reboot().await;
            }
            Does::QueryCycle => {
                let cycle = at_least(value, MIN_QUERY_CYCLE);
                if value < MIN_QUERY_CYCLE {
                    self.say(
                        VO_CLD_TELL,
                        format_args!("Query cycle min value is {MIN_QUERY_CYCLE:.1} seconds"),
                    )
                    .await;
                }
                self.query_cycle.set(cycle);
                self.say(VO_CLD_LOG, format_args!("SET_QUERY_CYCLE {axis} to {cycle:.1} seconds"))
                    .await;
            }
            Does::Refuse => {
                // Not an error, so that an installer that sends it sees it refused and not a transfer that failed
                self.say(
                    VO_CLD_TELL,
                    format_args!(
                        "The {motor} motor's driver was sent nothing. Valve Oil's Klipper doesn't write this driver's \
                         firmware."
                    ),
                )
                .await;
            }
        }
        Ok(())
    }

    // Replies

    /// What the driver said, asked or not. `into` is what to do about it.
    fn hear(&self, data: &[u8]) {
        let Some((address, [function, content @ ..])) = crate::motor_bus::whole_reply(data) else {
            return;
        };
        if address != self.address {
            return;
        }
        let motor = self.motor;
        let axis = motor.to_ascii_lowercase();
        match (*function, content) {
            (READ_STATUS, [code, _]) => {
                self.code.set(Some(*code));
                let Some(Fault { what, action, .. }) = fault(*code) else {
                    return;
                };
                if !self.starting.get() && !self.stopped.get() {
                    self.write(
                        VO_CLD_FAULT,
                        0.0,
                        &[],
                        format_args!("The {motor} motor's driver {what}\n{action}"),
                    );
                }
            }
            // As QIDI's module reads it. The third byte isn't part of the version, and Valve Oil's firmware has it at 1
            (READ_VERSION, [hardware, first, ours, second, _]) => {
                let version = Version(*first, *second);
                let hardware = if *hardware == 0 { 0x10 } else { *hardware };
                if (self.version.get(), self.hardware.get()) != (Some(version), Some(hardware)) {
                    self.write(
                        VO_CLD_SAY,
                        0.0,
                        &[],
                        format_args!(
                            "Stepper {axis} software version: {version}, hardware version: {}.{}",
                            hardware >> 4,
                            hardware & 15
                        ),
                    );
                }
                self.version.set(Some(version));
                self.hardware.set(Some(hardware));
                self.ours.set(version == OUR_FIRMWARE && *ours != 0);
                self.ask_version.set(false);
            }
            (READ_TEMPERATURE, [high, low, _]) => {
                self.temperature.set(celsius(u32::from(*high) << 8 | u32::from(*low)));
            }
            (READ_STORED_FAULTS, [first, second, third, fourth, fifth, _]) => {
                let codes = [*first, *second, *third, *fourth, *fifth];
                self.stored_faults.set(Some(codes));
                self.fault_reads.set(0);
                self.write(
                    VO_CLD_LOG,
                    0.0,
                    &[],
                    format_args!("closed_loop {axis}: stored faults: {}", Stored(codes, ", ", "none")),
                );
            }
            (HOMING_STATE, [taken, _]) => {
                self.state_unanswered.set(false);
                self.working.set(self.leaving.get() && *taken != 0);
            }
            _ => {}
        }
    }

    // Status

    fn state_text(&self) -> &'static core::ffi::CStr {
        if self.missed.get() >= MISSED_LIMIT {
            return c"not connect";
        }
        match self.code.get() {
            Some(2 | 9) => c"overcurrent",
            Some(3) => c"phase_loss",
            Some(4) => c"overvoltage",
            Some(5) => c"undervoltage",
            Some(6) => c"out_of_tolerance",
            Some(7) => c"encoder_alarm",
            Some(8) => c"high_temp_alarm",
            _ if self.version.get().is_none() => c"not ready",
            Some(0) => c"running",
            Some(1) => c"idle",
            _ => c"not ready",
        }
    }

    fn status(&self) -> Status {
        let mut status = Status {
            state: self.state_text().as_ptr(),
            version: [0; 16],
            hardware: [0; 8],
            answers: i32::from(self.version.get().is_some() && self.missed.get() < MISSED_LIMIT),
            has_temperature: i32::from(self.temperature.get().is_some()),
            temperature: self.temperature.get().unwrap_or(0),
            has_faults: i32::from(self.stored_faults.get().is_some()),
            ours: i32::from(self.ours.get()),
            faults: [0; 96],
        };
        if let Some(version) = self.version.get() {
            Text::put(&mut status.version, format_args!("{version}"));
        }
        if let Some(hardware) = self.hardware.get() {
            Text::put(
                &mut status.hardware,
                format_args!("{}.{}", hardware >> 4, hardware & 15),
            );
        }
        if let Some(codes) = self.stored_faults.get() {
            Text::put(&mut status.faults, format_args!("{}", Stored(codes, ",", "")));
        }
        status
    }
}

impl fmt::Display for Outcome {
    fn fmt(&self, out: &mut fmt::Formatter<'_>) -> fmt::Result {
        let Outcome::Settings(wrong) = self else {
            return out.write_str("It answered too few requests to tell.");
        };
        // In the order the settings go out, whichever hardware it is
        let all = [
            Trigger,
            TriggerCurrent,
            TriggerTime,
            TriggerSpeed,
            HomeCurrent,
            TlrError,
            RunCurrent,
            Microstep,
            LagLimit,
        ];
        let mut space = "";
        for setting in all {
            let Some(Wrong { sent, held }) = wrong.get(setting as usize).copied().flatten() else {
                continue;
            };
            write!(
                out,
                "{space}It was sent {} {} and ",
                setting.label(),
                Shown(setting, sent)
            )?;
            match held {
                Some(held) => write!(out, "holds {}.", Shown(setting, held))?,
                None => out.write_str("refused.")?,
            }
            space = " ";
        }
        Ok(())
    }
}

/// A setting's value as an operator reads it.
struct Shown(Setting, Data);

impl fmt::Display for Shown {
    fn fmt(&self, out: &mut fmt::Formatter<'_>) -> fmt::Result {
        let Shown(setting, data) = self;
        match (setting, data.bytes()) {
            (Trigger, [_, _, end, ..]) => write!(out, "{} and {end}", data.number()),
            (HomeCurrent | RunCurrent, _) => write!(out, "{} mA", data.number()),
            _ => write!(out, "{}", data.number()),
        }
    }
}

/// A state's name with spaces for its underscores.
struct Spaced(&'static core::ffi::CStr);

impl fmt::Display for Spaced {
    fn fmt(&self, out: &mut fmt::Formatter<'_>) -> fmt::Result {
        for (index, word) in self.0.to_str().unwrap_or("").split('_').enumerate() {
            out.write_str(if index == 0 { "" } else { " " })?;
            out.write_str(word)?;
        }
        Ok(())
    }
}

/// The names of the faults a driver stored, each once, with what goes between them and what stands for none.
struct Stored([u8; 5], &'static str, &'static str);

impl fmt::Display for Stored {
    fn fmt(&self, out: &mut fmt::Formatter<'_>) -> fmt::Result {
        let Stored(codes, between, none) = self;
        // 2 and 9 are the same fault
        let same = |code: u8| if code == 9 { 2 } else { code };
        let mut first = true;
        for (index, code) in codes.iter().enumerate() {
            let seen = codes.iter().take(index).any(|before| same(*before) == same(*code));
            if *code == 0xff || seen {
                continue;
            }
            if !first {
                out.write_str(between)?;
            }
            first = false;
            match fault(*code) {
                Some(fault) => out.write_str(fault.name)?,
                None => write!(out, "unknown_{code}")?,
            }
        }
        if first {
            out.write_str(none)?;
        }
        Ok(())
    }
}

fn at_least(value: f64, least: f64) -> f64 {
    // Not a number too
    if value > least {
        value
    } else {
        least
    }
}

/// The temperature for a reading of the driver's 12-bit ADC, None without one. A driver reads 0 for its first 10 s or so.
fn celsius(reading: u32) -> Option<i32> {
    if !(1..4096).contains(&reading) {
        return None;
    }
    // A thermistor above a fixed resistor, fitted to the readings QIDI's module and the driver have for 60 to 120 degrees
    let ratio = (4096.0 / f64::from(reading) - 1.0) / 1.52;
    let degrees = 1.0 / (1.0 / 298.15 + logarithm(ratio) / 4400.0) - 273.15;
    let rounded = if degrees < 0.0 { degrees - 0.5 } else { degrees + 0.5 };
    Some(rounded as i32)
}

/// The natural logarithm of a positive number, as `core` has none.
fn logarithm(value: f64) -> f64 {
    let bits = value.to_bits();
    let mut exponent = ((bits >> 52) & 0x7ff) as i32 - 1023;
    let mut part = f64::from_bits((bits & ((1 << 52) - 1)) | (1023 << 52));
    if part > core::f64::consts::SQRT_2 {
        part /= 2.0;
        exponent += 1;
    }
    // ln(part) is twice the sum of odd powers of this, which is at most 0.172
    let base = (part - 1.0) / (part + 1.0);
    let square = base * base;
    let mut sum = 0.0;
    for odd in (1..=21).rev().step_by(2) {
        sum = sum * square + 1.0 / f64::from(odd);
    }
    f64::from(exponent) * core::f64::consts::LN_2 + 2.0 * base * sum
}

// Jobs in caller memory

#[derive(Clone, Copy)]
struct Order {
    job: i32,
    command: usize,
    values: [f64; 2],
}

async fn run(driver: &'static Driver, order: Order) {
    let began = driver.now.get();
    let ended = match order.job {
        VO_CLD_SET_UP => {
            driver.start().await;
            Ok(())
        }
        VO_CLD_CHECK => driver.check_before_home().await,
        VO_CLD_FAULTS => {
            driver.read_faults().await;
            Ok(())
        }
        VO_CLD_POLL => {
            driver.poll().await;
            Ok(())
        }
        _ => driver.run_command(order.command, order.values).await,
    };
    if ended.is_ok() {
        let next = if driver.stopped.get() {
            -1.0
        } else {
            began + driver.query_cycle.get()
        };
        driver.write(VO_CLD_DONE, next, &[], format_args!(""));
    }
}

/// "VOJB", a job that runs, in front of its future.
const JOB: u32 = 0x564f_4a42;

#[repr(C)]
struct Job<F> {
    magic: u32,
    driver: *const Driver,
    future: F,
}

// A future has no name to write, so these take the function that makes it.
type Made<F> = fn(&'static Driver, Order) -> F;

fn job_bytes<F>(_: Made<F>) -> usize {
    size_of::<Job<F>>()
}

/// # Safety
/// `into` has `job_bytes()` writable bytes aligned to 8, which nothing else uses.
unsafe fn begin_job<F: Future<Output = ()>>(make: Made<F>, into: *mut c_void, driver: &'static Driver, order: Order) {
    const { assert!(align_of::<Job<F>>() <= 8) };
    let job = Job {
        magic: JOB,
        driver,
        future: make(driver, order),
    };
    // SAFETY: as the caller says. A job before it is forgotten, which is fine, since it owns nothing outside itself.
    unsafe { into.cast::<Job<F>>().write(job) };
}

/// Whether the job goes on.
///
/// # Safety
/// `job` is as `begin_job` left it and hasn't moved, and nothing else uses it.
unsafe fn step_job<F: Future<Output = ()>>(_: Made<F>, job: *mut c_void) -> bool {
    let job = job.cast::<Job<F>>();
    // SAFETY: as the caller says, and it stays where it is until it's over or forgotten.
    let future = unsafe { Pin::new_unchecked(&mut (*job).future) };
    match future.poll(&mut Context::from_waker(Waker::noop())) {
        Poll::Pending => true,
        Poll::Ready(()) => {
            // SAFETY: as above. A future that's over can't be polled again.
            unsafe { (&raw mut (*job).magic).write(0) };
            false
        }
    }
}

/// The driver at `state`, or None when it is null, misaligned, or not set up.
///
/// # Safety
/// `state` is null or points to `vo_cld_bytes()` initialized bytes that live as long as the result is used, and that
/// only these functions change, on one thread.
unsafe fn driver(state: *const c_void) -> Option<&'static Driver> {
    let state = state.cast::<Driver>();
    if state.is_null() || !state.is_aligned() {
        return None;
    }
    // SAFETY: readable as the caller says, and read before a reference makes claims about the other fields.
    if unsafe { (&raw const (*state).magic).read() } != MAGIC {
        return None;
    }
    // SAFETY: vo_cld_init wrote a whole Driver. What changes in it is in cells.
    Some(unsafe { &*state })
}

/// Bytes of caller memory, aligned to 8, one driver needs.
#[unsafe(no_mangle)]
pub extern "C" fn vo_cld_bytes() -> usize {
    size_of::<Driver>()
}

/// Bytes of caller memory, aligned to 8, one job needs.
#[unsafe(no_mangle)]
pub extern "C" fn vo_cld_job_bytes() -> usize {
    job_bytes(run)
}

/// Sets up a driver that has said nothing yet. 0, or -1 for a wrong call.
///
/// # Safety
/// `state` is null or points to `bytes` writable bytes that nothing else uses, and `config` is null or readable.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_cld_init(state: *mut c_void, bytes: usize, config: *const Config) -> i32 {
    let into = state.cast::<Driver>();
    // SAFETY: as the caller says.
    let Some(config) = (unsafe { config.as_ref() }) else {
        return -1;
    };
    if into.is_null() || !into.is_aligned() || bytes < vo_cld_bytes() {
        return -1;
    }
    // SAFETY: big enough and aligned.
    unsafe { into.write(Driver::new(config)) };
    0
}

/// Begins a job in `job`. `command` and its one or two `values` are for `VO_CLD_COMMAND`. 0, or -1 for a wrong call.
///
/// # Safety
/// `state` is as `vo_cld_init` left it and outlives the job. `job` is null or points to `bytes` writable bytes that
/// stay where they are, which nothing else uses until the job is over or given up.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_cld_begin(
    state: *mut c_void,
    job: *mut c_void,
    bytes: usize,
    kind: i32,
    command: u32,
    first: f64,
    second: f64,
) -> i32 {
    // SAFETY: as the caller says.
    let Some(driver) = (unsafe { driver(state) }) else {
        return -1;
    };
    if job.is_null()
        || !job.addr().is_multiple_of(8)
        || bytes < vo_cld_job_bytes()
        || !(0..=VO_CLD_COMMAND).contains(&kind)
    {
        return -1;
    }
    let order = Order {
        job: kind,
        command: command as usize,
        values: [first, second],
    };
    // SAFETY: big enough and aligned, and the caller's alone.
    unsafe { begin_job(run, job, driver, order) };
    0
}

/// Goes on with a job at `now`. `stopped` says whether Klipper has shut down, and `reply` has the answer to the request
/// of the last `VO_CLD_ASK`, or is null without one. 0, or -1 for a wrong call or a job that is over.
///
/// # Safety
/// `job` is as `vo_cld_begin` left it, `reply` has `len` bytes, and `action` is writable.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_cld_step(
    job: *mut c_void,
    now: f64,
    stopped: i32,
    reply: *const u8,
    len: usize,
    action: *mut Action,
) -> i32 {
    let head = job.cast::<Job<()>>();
    if head.is_null() || !head.is_aligned() || action.is_null() {
        return -1;
    }
    // SAFETY: a job's first fields don't depend on its future, since it's repr(C).
    let (magic, state) = unsafe { ((&raw const (*head).magic).read(), (&raw const (*head).driver).read()) };
    if magic != JOB {
        return -1;
    }
    // SAFETY: vo_cld_begin took it from a driver, which outlives the job.
    let Some(driver) = (unsafe { driver(state.cast()) }) else {
        return -1;
    };
    // SAFETY: as the caller says.
    let data = unsafe { bytes(reply, len) };
    driver.reply.set((!data.is_empty()).then(|| {
        let mut reply = Reply {
            len: data.len().min(MAX_FRAME) as u8,
            data: [0; MAX_FRAME],
        };
        reply.data.iter_mut().zip(data).for_each(|(into, from)| *into = *from);
        reply
    }));
    driver.now.set(now);
    driver.stopped.set(stopped != 0);
    driver.action.set(action);
    // SAFETY: vo_cld_begin made it, and the caller gives it to this call alone.
    unsafe { step_job(run, job) };
    driver.action.set(ptr::null_mut());
    0
}

/// What the driver said, asked or not. `action` is what to do about it, or `VO_CLD_DONE` for nothing. Returns the
/// function to log, 0 for none.
///
/// # Safety
/// `state` is as `vo_cld_init` left it, `data` has `len` bytes, and `action` is writable.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_cld_hear(
    state: *mut c_void,
    stopped: i32,
    data: *const u8,
    len: usize,
    action: *mut Action,
) -> i32 {
    // SAFETY: as the caller says.
    let Some(driver) = (unsafe { driver(state) }) else {
        return 0;
    };
    // SAFETY: as the caller says.
    let data = unsafe { bytes(data, len) };
    driver.stopped.set(stopped != 0);
    driver.action.set(action);
    driver.write(VO_CLD_DONE, 0.0, &[], format_args!(""));
    driver.hear(data);
    driver.action.set(ptr::null_mut());
    match crate::motor_bus::whole_reply(data) {
        // These two come often. The homing guard and step-loss monitor ask for the first
        Some((address, [function, ..]))
            if address == driver.address && !matches!(*function, POSITION_ERROR | READ_TEMPERATURE) =>
        {
            i32::from(*function)
        }
        _ => 0,
    }
}

/// What `get_status` says, when it has changed since the last call. Whether it has.
///
/// # Safety
/// As `vo_cld_hear`, and `status` is writable.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_cld_status(state: *mut c_void, status: *mut Status) -> i32 {
    // SAFETY: as the caller says.
    let Some(driver) = (unsafe { driver(state) }) else {
        return 0;
    };
    let current = driver.status();
    if status.is_null() || driver.published.replace(Some(current)) == Some(current) {
        return 0;
    }
    // SAFETY: as the caller says.
    unsafe { status.write(current) };
    1
}

/// How many X and Y homes run.
///
/// # Safety
/// As `vo_cld_hear`.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_cld_homes(state: *mut c_void) -> i32 {
    // SAFETY: as the caller says.
    unsafe { driver(state) }.map_or(0, |driver| driver.homes.get())
}

/// # Safety
/// As `vo_cld_hear`.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_cld_set_homes(state: *mut c_void, homes: i32) {
    // SAFETY: as the caller says.
    if let Some(driver) = unsafe { driver(state) } {
        driver.homes.set(homes);
    }
}

/// The motor was turned off, which can hide an overcurrent, so the next home tests it.
///
/// # Safety
/// As `vo_cld_hear`.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_cld_motor_off(state: *mut c_void) {
    // SAFETY: as the caller says.
    if let Some(driver) = unsafe { driver(state) } {
        driver.motor_tested.set(false);
    }
}

/// Whether the driver has its settings, or said it won't take them.
///
/// # Safety
/// As `vo_cld_hear`.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_cld_is_set_up(state: *mut c_void) -> i32 {
    // SAFETY: as the caller says.
    unsafe { driver(state) }.map_or(0, |driver| i32::from(driver.set_up.get()))
}

/// When the first poll is due, for a Klipper that got ready at `now`. Setup is over by then, whatever became of it.
///
/// # Safety
/// As `vo_cld_hear`.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_cld_ready(state: *mut c_void, now: f64) -> f64 {
    // SAFETY: as the caller says.
    if let Some(driver) = unsafe { driver(state) } {
        driver.starting.set(false);
    }
    now + FIRST_POLL
}

/// A command's name, or null past the last.
#[unsafe(no_mangle)]
pub extern "C" fn vo_cld_command_name(command: u32) -> *const c_char {
    COMMANDS
        .get(command as usize)
        .map_or(ptr::null(), |command| command.name.as_ptr())
}

/// A command's help, or null past the last.
#[unsafe(no_mangle)]
pub extern "C" fn vo_cld_command_help(command: u32) -> *const c_char {
    COMMANDS
        .get(command as usize)
        .map_or(ptr::null(), |command| command.help.as_ptr())
}

/// The name of a command's value, or null past its last. `highest` is the most it takes, or 0 for one the job checks.
///
/// # Safety
/// `highest` is null or writable.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_cld_command_value(command: u32, value: u32, highest: *mut u32) -> *const c_char {
    let Some(value) = COMMANDS
        .get(command as usize)
        .and_then(|command| command.values.get(value as usize))
    else {
        return ptr::null();
    };
    if !highest.is_null() {
        // SAFETY: as the caller says.
        unsafe { highest.write(value.highest) };
    }
    value.name.as_ptr()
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

#[cfg(test)]
mod tests;
