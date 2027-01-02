//! The Box's own feed of the slot that is loaded to the toolhead: when it is armed and stopped, with which push, and
//! what a Box that can't feed comes to.
//!
//! The caller says what happened and how the printer stands, and carries out the steps it gets back in their order. It
//! sends the commands, waits, and pauses a print. `box_motion_feed.py` says how the feed works.

use core::ffi::c_void;

use crate::box_command::decimal;
use crate::box_status::json::{Json, Out};
use crate::box_status::{slice, slice_mut};

/// "VBFD", which `vo_box_feed_init` writes and `vo_box_feed` checks.
const MAGIC: u32 = 0x5642_4644;
/// More Boxes than a printer can have, and the slots of one.
const BOXES: usize = 8;
const SLOTS: usize = 4;
/// The first revision of the Valve Oil Box firmware with the fixes the feed relies on (`firmware/BOX_FIRMWARE.md`). A
/// feed starts only once the slot motor has no steps left, and arming or binding again stops a running feed and puts
/// its slot's step clock back first.
const VALVE_OIL: &[u8] = b"-valve-oil.";
const MIN_REVISION: u32 = 3;
/// How a feed is armed, as QIDI's Box code does it. It pushes forward, the Box looks every so many clock ticks, and
/// each slot's enable pin has the number the Box gives it (PC15, PC0, PD2 and PC10), all inverted.
const FORWARD: i64 = 1;
const QUERY_TICKS: i64 = 8400;
const ENABLE_PINS: [i64; SLOTS] = [47, 32, 50, 42];
/// The Box puts a stopped feed's saved step clock back 10 ms after an abort.
const SETTLE: &[u8] = b"0.1";
/// Klipper's own switching of a motor runs this long after it's sent, before the Box hears of the slot.
const SWITCHED: &[u8] = b"0.2";
/// How many times a push the Box rejects is sent again, each 1 mm/s² faster.
const RETRIES: u32 = 10;
/// Pushes in a row that end with the buffer still asking before a Box can't feed.
const PUSHES: u32 = 8;
/// How far the extruder pulls without the buffer asking before its switch counts as stuck on full, mm, with the default
/// push of `SILENT_PUSH` mm.
const SILENT_LENGTH: f64 = 50.;
const SILENT_PUSH: i64 = 18;
const TANGLED: &[u8] = b"Code:QDE_004_013; Message:Detected wrapping filament,please check the filament.";

/// Why a Box isn't fed or loaded.
#[repr(u8)]
#[derive(Clone, Copy, PartialEq, Eq)]
enum Left {
    /// It's fed.
    Out = 0,
    /// Its firmware isn't the Valve Oil Box firmware.
    Firmware = 1,
    /// box.cfg sets up no feed for it.
    Config = 2,
}

/// One Box's feed.
#[repr(C)]
#[derive(Clone, Copy)]
struct Feed {
    /// Its number on the screen, or 0 for one that isn't a USB Box.
    number: u8,
    left: u8,
    /// Nonzero once it has the commands that stop a feed.
    can_stop: u8,
    /// The slot it was last bound to, which the Box keeps, or -1.
    bound: i8,
}

const NO_FEED: Feed = Feed {
    number: 0,
    left: Left::Config as u8,
    can_stop: 0,
    bound: -1,
};

#[repr(C)]
#[derive(Clone, Copy, Default, PartialEq)]
struct Push {
    speed: i64,
    accel: i64,
    length: i64,
    /// mm a step of the slot's motor.
    step: f64,
}

#[repr(C)]
struct State {
    magic: u32,
    /// How many arms in a row the Box has rejected, and how many pushes left the buffer asking.
    rejected: u32,
    pushes: u32,
    /// The slot that is fed, the one whose Box can't feed it, and that one while the operator has to be told, or -1.
    armed: i32,
    gave_up: i32,
    stuck: i32,
    /// Whether the buffer asks for filament, as last read, and what it reads then.
    wants: u8,
    polarity: u8,
    /// Nonzero once a pause, a print's end, or a cancel has started.
    stopping: u8,
    /// How many Boxes there are.
    boxes: u8,
    /// The slot a print is pausing or paused for because the buffer never asked, or -1.
    silent: i32,
    /// Where the extruder was when the buffer last asked or filled, or when the feed or a flow last changed, or None to
    /// measure from the next check.
    pulled_from: Option<f64>,
    /// How far jogs have pushed the loaded slot since the buffer last asked, mm.
    jogged: f64,
    push: Push,
    feeds: [Feed; BOXES],
}

fn number(value: Json) -> i32 {
    value.int().and_then(|value| i32::try_from(value).ok()).unwrap_or(-1)
}

fn is_true(value: Json) -> bool {
    value.text() == b"true"
}

/// Python's `round()` of a number that isn't negative, to even on a tie.
fn rounded(value: f64) -> i64 {
    let whole = value as i64;
    let rest = value - whole as f64;
    whole + i64::from(rest > 0.5 || rest == 0.5 && whole % 2 == 1)
}

/// The revision of the Valve Oil Box firmware a version names.
fn revision(version: &[u8]) -> Option<u32> {
    let at = version.windows(VALVE_OIL.len()).position(|part| part == VALVE_OIL)?;
    let rest = version.get(at + VALVE_OIL.len()..)?;
    let digits = rest.iter().take_while(|byte| byte.is_ascii_digit()).count();
    if rest
        .get(digits)
        .is_some_and(|&byte| byte == b'_' || byte.is_ascii_alphanumeric())
    {
        return None;
    }
    core::str::from_utf8(rest.get(..digits)?).ok()?.parse().ok()
}

/// What the printer is doing, as the caller says it.
#[derive(Clone, Copy)]
struct Facts<'a>(Json<'a>);

impl<'a> Facts<'a> {
    fn has(self, list: &[u8], slot: i32) -> bool {
        self.0.get(list).items().any(|item| number(item) == slot)
    }

    fn is(self, name: &[u8]) -> bool {
        is_true(self.0.get(name))
    }

    fn slot(self, name: &[u8]) -> i32 {
        number(self.0.get(name))
    }

    fn mm(self, name: &[u8]) -> Option<f64> {
        decimal(self.0.get(name).text())
    }

    fn text(self, name: &[u8]) -> &'a [u8] {
        self.0.get(name).string().unwrap_or(&[])
    }

    /// Whether the print file is running.
    fn prints(self) -> bool {
        self.text(b"state") == b"printing"
    }

    /// Whether no flow or Box move runs and the slot doesn't follow the extruder.
    fn is_free(self, slot: i32) -> bool {
        !self.is(b"busy") && !self.has(b"geared", slot)
    }
}

/// The steps the caller carries out, `["name", ...]` each.
struct Steps<'a, 'b> {
    out: &'a mut Out<'b>,
}

impl Steps<'_, '_> {
    fn text(&mut self, name: &[u8], parts: &[&[u8]]) {
        self.out.put(b"[\"");
        self.out.put(name);
        self.out.put(b"\",\"");
        for part in parts {
            self.out.put(part);
        }
        self.out.put(b"\"],");
    }

    fn slot(&mut self, name: &[u8], slot: i32) {
        self.out.put(b"[\"");
        self.out.put(name);
        self.out.put(b"\",");
        self.out.int(slot.into());
        self.out.put(b"],");
    }

    fn wait(&mut self, seconds: &[u8]) {
        self.out.put(b"[\"wait\",");
        self.out.put(seconds);
        self.out.put(b"],");
    }

    fn send(&mut self, at: usize, command: &[u8], values: &[i64]) {
        self.out.put(b"[\"send\",");
        self.out.int(at as i64);
        self.out.put(b",\"");
        self.out.put(command);
        self.out.put(b"\",[");
        for &value in values {
            self.out.int(value);
            self.out.put(b",");
        }
        self.out.close(b"]],");
    }
}

/// A slot's name on the Box, such as 1A.
fn label(slot: i32) -> [u8; 2] {
    let slot = slot.clamp(0, (BOXES * SLOTS) as i32 - 1) as u8;
    [b'1' + slot / SLOTS as u8, b'A' + slot % SLOTS as u8]
}

/// A number as text.
struct Text([u8; 24], usize);

impl Text {
    fn of(value: i64) -> Self {
        let mut buffer = [0; 24];
        let mut out = Out::new(&mut buffer);
        out.int(value);
        let len = out.len().unwrap_or(0);
        Self(buffer, len)
    }

    fn get(&self) -> &[u8] {
        self.0.get(..self.1).unwrap_or(&[])
    }
}

/// A number with 5 or 3 decimals, as G-code has it.
fn put_fixed(out: &mut Out, value: f64, decimals: u32) {
    let scale = 10i64.pow(decimals);
    let all = rounded(value * scale as f64);
    out.int(all / scale);
    out.put(b".");
    let mut unit = scale / 10;
    while unit > 0 {
        out.int(all / unit % 10);
        unit /= 10;
    }
}

impl State {
    fn at(slot: i32) -> Option<usize> {
        usize::try_from(slot).ok().map(|slot| slot / SLOTS)
    }

    fn feed(&self, slot: i32) -> Option<&Feed> {
        self.feeds.get(..self.boxes.into())?.get(Self::at(slot)?)
    }

    fn is_fed_box(&self, slot: i32) -> bool {
        self.feed(slot).is_some_and(|feed| feed.left == Left::Out as u8)
    }

    /// Reads the Boxes, as Klipper starts, and stops whatever feed was armed before, also on a Box left out.
    fn start(&mut self, facts: Facts, to: &mut Steps) {
        let (wants, polarity) = (self.wants, facts.slot(b"polarity").max(0) as u8);
        *self = Self {
            polarity,
            wants,
            ..Self::new()
        };
        for (feed, found) in self.feeds.iter_mut().zip(facts.0.get(b"boxes").items()) {
            self.boxes += 1;
            let version = found.get(b"version").string().unwrap_or(&[]);
            let fits = revision(version).is_some_and(|revision| revision >= MIN_REVISION);
            *feed = Feed {
                number: number(found.get(b"number")).clamp(0, 99) as u8,
                can_stop: is_true(found.get(b"can_stop")).into(),
                bound: -1,
                left: if !is_true(found.get(b"has_feed")) {
                    Left::Config
                } else if fits && is_true(found.get(b"can_feed")) {
                    Left::Out
                } else {
                    Left::Firmware
                } as u8,
            };
            if feed.left == Left::Firmware as u8 {
                to.text(
                    b"warning",
                    &[
                        b"Box ",
                        Text::of(feed.number.into()).get(),
                        b" reports firmware ",
                        if version.is_empty() {
                            b"without a version"
                        } else {
                            version
                        },
                        b", which has no Valve Oil Box feed; it isn't fed or loaded",
                    ],
                );
            }
        }
        self.stop(None, facts, to);
    }

    const fn new() -> Self {
        Self {
            magic: MAGIC,
            rejected: 0,
            pushes: 0,
            armed: -1,
            gave_up: -1,
            stuck: -1,
            wants: 0,
            polarity: 0,
            stopping: 0,
            boxes: 0,
            silent: -1,
            pulled_from: None,
            jogged: 0.,
            push: Push {
                speed: 0,
                accel: 0,
                length: 0,
                step: 1.,
            },
            feeds: [NO_FEED; BOXES],
        }
    }

    /// The slot loaded to the toolhead, or -1.
    fn loaded(&self, facts: Facts) -> i32 {
        let slot = facts
            .text(b"last")
            .strip_prefix(b"slot")
            .filter(|digits| !digits.is_empty() && digits.iter().all(u8::is_ascii_digit))
            .and_then(|digits| core::str::from_utf8(digits).ok()?.parse().ok())
            .unwrap_or(-1);
        // With the hub clear, the filament at the toolhead may be the external spool's. A print from the Box keeps
        // feeding with a hub sensor that sees nothing.
        let seen = facts.is(b"hub") || facts.prints() && facts.is(b"uses_box");
        if facts.is(b"toolhead") && seen && self.feed(slot).is_some() {
            slot
        } else {
            -1
        }
    }

    /// The buffer's switch changed.
    fn buffer(&mut self, facts: Facts, to: &mut Steps) {
        self.wants = (facts.slot(b"reading") == self.polarity.into()).into();
        self.pulled_from = None;
        if self.wants == 0 {
            (self.gave_up, self.stuck) = (-1, -1);
        } else {
            self.jogged = 0.;
        }
        if let Some(at) = Self::at(self.armed) {
            to.send(at, b"set_limit", &[self.wants.into()]);
        }
    }

    /// A push ended, with the buffer's signal at its end.
    fn pushed(&mut self, facts: Facts, to: &mut Steps) {
        if self.armed < 0 || Self::at(self.armed) != usize::try_from(facts.slot(b"box")).ok() {
            return;
        }
        if !facts.is(b"asks") {
            self.pushes = 0;
            return;
        }
        self.pushes += 1;
        if self.pushes >= PUSHES {
            self.cant_feed(facts, to);
        }
    }

    /// A Box that can't keep the buffer full. In a print, with filament at the slot's inlet, the spool is tangled.
    /// With the inlet clear, the tail has left the slot's drive, and the toolhead sensor takes the runout.
    fn cant_feed(&mut self, facts: Facts, to: &mut Steps) {
        let slot = self.armed;
        let name = label(slot);
        self.stop(Some(slot), facts, to);
        self.gave_up = slot;
        let inlet = facts.0.get(b"inlet").text();
        if !self.may_pause(facts) {
            to.text(
                b"info",
                &[
                    b"8 pushes left the buffer asking for ",
                    &name,
                    b" with no print running; its feed stopped",
                ],
            );
            // With the inlet clear, the extruder has only the tail to pull.
            if inlet != b"false" {
                self.stuck = slot;
                to.text(
                    b"say",
                    &[
                        b"The Box stopped feeding ",
                        &name,
                        b", because its buffer stayed empty after 8 pushes. Check that its spool turns freely, then run \
                          VO_BOX_FEED_RETRY.",
                    ],
                );
            }
        } else if inlet == b"false" {
            to.text(
                b"info",
                &[
                    b"8 pushes left the buffer asking with ",
                    &name,
                    b"'s inlet clear; its feed stopped and the toolhead sensor takes the runout",
                ],
            );
        } else {
            to.text(
                b"info",
                &[
                    b"8 pushes left the buffer asking with filament at ",
                    &name,
                    b"'s inlet; pausing as a tangled spool",
                ],
            );
            to.text(b"info", &[TANGLED]);
            to.text(b"raw", &[b"!! ", TANGLED]);
            to.slot(b"tangled", slot);
            to.slot(b"pause", slot);
        }
    }

    /// Whether a print runs that nothing has begun to pause or end.
    fn may_pause(&self, facts: Facts) -> bool {
        facts.prints() && self.stopping == 0
    }

    /// The Box couldn't plan the push it was armed with, and feeds nothing until it has one it can.
    fn rejected(&mut self, facts: Facts, to: &mut Steps) {
        let at = usize::try_from(facts.slot(b"box")).ok();
        let Some(feed) = at.and_then(|at| self.feeds.get(at)) else {
            return;
        };
        let shown = Text::of(feed.number.into());
        if Self::at(self.armed) != at {
            to.text(
                b"warning",
                &[
                    b"Box ",
                    shown.get(),
                    b" rejected a feed that isn't armed any more (MCB_ERR)",
                ],
            );
            return;
        }
        let slot = self.armed;
        let name = label(slot);
        let accel = self.push.accel + i64::from(self.rejected);
        let (length, speed) = (Text::of(self.push.length), Text::of(self.push.speed));
        let (now, next) = (Text::of(accel), Text::of(accel + 1));
        let push = [
            length.get(),
            b" mm a push at ",
            speed.get(),
            b" mm/s and ",
            now.get(),
            " mm/s²".as_bytes(),
        ];
        let [a, b, c, d, e, f] = push;
        self.rejected += 1;
        if self.rejected <= RETRIES {
            to.text(
                b"warning",
                &[
                    b"Box ",
                    shown.get(),
                    b" rejected ",
                    &name,
                    b"'s feed, ",
                    a,
                    b,
                    c,
                    d,
                    e,
                    f,
                    b" (MCB_ERR); arming it at ",
                    next.get(),
                    " mm/s²".as_bytes(),
                ],
            );
            self.start_pushes(to);
            return;
        }
        // No push near the one set works.
        let may_pause = self.may_pause(facts);
        let line = [
            b"Box ",
            shown.get(),
            b" can't feed ",
            &name,
            b" with its feed settings, ",
            a,
            b,
            c,
            d,
            e,
            f,
            b". Put its feed speed, accel, and length back to their defaults in the Box settings.",
        ];
        to.text(b"error", &line);
        let mut raw: [&[u8]; 13] = [b"!! "; 13];
        raw[1..].copy_from_slice(&line);
        to.text(b"raw", &raw);
        self.stop(Some(slot), facts, to);
        self.gave_up = slot;
        if may_pause {
            to.slot(b"pause", slot);
        }
    }

    fn start_pushes(&self, to: &mut Steps) {
        let (slot, push) = (self.armed, self.push);
        let Some(at) = Self::at(slot) else {
            return;
        };
        let steps = |value: i64| value as f64 / push.step;
        to.send(
            at,
            b"start",
            &[
                rounded(steps(push.speed)),
                steps(push.accel + i64::from(self.rejected)) as i64,
                rounded(steps(push.length)),
                FORWARD,
                ENABLE_PINS[slot as usize % SLOTS],
                1,
            ],
        );
    }

    /// The look at the loaded slot once a second. Whenever a slot's filament is at the toolhead it is fed, printing,
    /// paused, or between prints, since any extrusion draws from the buffer.
    fn check(&mut self, facts: Facts, to: &mut Steps) {
        let slot = self.loaded(facts);
        self.check_silent(slot, facts, to);
        if slot != self.stuck {
            self.stuck = -1;
        }
        if slot >= 0 {
            if slot != self.gave_up && self.is_fed_box(slot) && facts.is_free(slot) {
                to.slot(b"arm", slot);
            }
        } else if self.armed >= 0 && !facts.prints() && facts.is_free(self.armed) {
            to.text(
                b"info",
                &[&label(self.armed), b" has left the toolhead; stopping its feed"],
            );
            self.stop(Some(self.armed), facts, to);
        }
    }

    /// Pauses a print whose extruder has pulled more than the buffer and the tube hold while the buffer never asked.
    /// `slot` is the one loaded.
    fn check_silent(&mut self, slot: i32, facts: Facts, to: &mut Steps) {
        if self.silent >= 0 {
            return;
        }
        if facts.is(b"flow") {
            self.jogged = 0.;
        }
        let is_measured =
            slot >= 0 && self.armed == slot && self.wants == 0 && self.may_pause(facts) && facts.is_free(slot);
        let Some(now) = facts.mm(b"extruder").filter(|_| is_measured) else {
            self.pulled_from = None;
            return;
        };
        let pulled = now - *self.pulled_from.get_or_insert(now);
        let overfilled = (self.push.length - SILENT_PUSH).max(0) as f64;
        if pulled <= SILENT_LENGTH + self.jogged + overfilled {
            return;
        }
        if facts.0.get(b"inlet").text() == b"false" {
            self.pulled_from = None;
            return;
        }
        self.silent = slot;
        to.out.put(b"[\"pause_silent\",");
        to.out.int(slot.into());
        for part in [
            b",\"The Box isn't feeding ".as_slice(),
            &label(slot),
            b". Its buffer hasn't asked for filament while the extruder pulled ",
            Text::of(pulled as i64).get(),
            b" mm, so the nozzle has likely run dry. The buffer is the spring-loaded part after the Box's hub, where the \
              slots' tubes join. Tight filament pulls it to the end of its travel, and the Box should push more there. \
              If it's at that end now, its switch or wiring has failed, so cancel and print from the external spool \
              until it's fixed. If it's stuck anywhere else, free it, check that the tubes are pushed all the way in, \
              and resume.\"],",
        ] {
            to.out.put(part);
        }
    }

    /// The pause for a buffer that never asked has run. A print that ended first, or a pause that failed, leaves it
    /// printing or over, and a timelapse's pause may have cleared the slot meanwhile.
    fn silent_paused(&mut self, facts: Facts) {
        self.pulled_from = None;
        self.silent = if facts.text(b"state") == b"paused" {
            facts.slot(b"slot")
        } else {
            -1
        };
    }

    /// A slot was moved by hand, back toward the spool when it's negative.
    fn jog(&mut self, facts: Facts) {
        let slot = facts.slot(b"slot");
        if slot >= 0 && slot == self.loaded(facts) {
            self.jogged = (self.jogged + facts.mm(b"moved").unwrap_or(0.)).max(0.);
        }
    }

    /// Feeds a slot with its settings, and says whether it is fed. None while there is something to do and wait for
    /// first, after which the caller asks again. A feed on another Box stops first, and the Valve Oil Box firmware stops
    /// one on this Box itself.
    fn arm(&mut self, facts: Facts, step: f64, to: &mut Steps) -> Option<bool> {
        let slot = facts.slot(b"slot");
        let name = label(slot);
        if !self.is_fed_box(slot) {
            to.text(b"info", &[&name, b" not fed: ", self.refusal(slot).unwrap_or(b"")]);
            return Some(false);
        }
        if facts.has(b"geared", slot) {
            to.text(b"info", &[&name, b" not fed: it is geared to the extruder"]);
            return Some(false);
        }
        let value = |name: &[u8]| facts.0.get(name).int().unwrap_or(0);
        let push = Push {
            speed: value(b"speed"),
            accel: value(b"accel"),
            length: value(b"length"),
            step,
        };
        if self.armed == slot && self.push == push {
            return Some(true);
        }
        let other = self.armed >= 0 && Self::at(self.armed) != Self::at(slot);
        if facts.has(b"on", slot) {
            to.out.put(b"[\"off\",[");
            to.out.int(slot.into());
            to.out.put(b"]],");
            to.wait(SWITCHED);
        } else if !other {
            return Some(self.armed_now(slot, push, to));
        }
        if other {
            self.stop(Some(self.armed), facts, to);
        }
        None
    }

    fn armed_now(&mut self, slot: i32, push: Push, to: &mut Steps) -> bool {
        let Some(at) = Self::at(slot) else {
            return false;
        };
        self.out_of_trouble(slot, push);
        if let Some(feed) = self.feeds.get_mut(at) {
            feed.bound = slot as i8;
        }
        to.slot(b"bind", slot);
        to.send(at, b"query", &[0, QUERY_TICKS, 0, 0]);
        to.send(at, b"set_limit", &[self.wants.into()]);
        self.start_pushes(to);
        to.text(
            b"info",
            &[
                b"feeding ",
                &label(slot),
                b", ",
                Text::of(push.length).get(),
                b" mm a push at ",
                Text::of(push.speed).get(),
                b" mm/s and ",
                Text::of(push.accel).get(),
                " mm/s²".as_bytes(),
            ],
        );
        true
    }

    fn out_of_trouble(&mut self, slot: i32, push: Push) {
        (self.armed, self.push) = (slot, push);
        (self.pushes, self.rejected) = (0, 0);
        (self.gave_up, self.stuck) = (-1, -1);
        self.pulled_from = None;
    }

    /// Stops the feed on a slot's Box, or on every Box, and waits until a stopped feed has put its slot's step clock
    /// back. The Box is told that the buffer wants nothing, then aborted twice, since QIDI's firmware only switched the
    /// motor off for an abort in the 10 ms after a feed's last step. The aborts switch off the slot each Box was last
    /// armed on, which may be from before Klipper started, so Klipper is told of that one and of `slot`.
    fn stop(&mut self, slot: Option<i32>, facts: Facts, to: &mut Steps) {
        let count = usize::from(self.boxes);
        let only = match slot.map(Self::at) {
            Some(None) => return,
            Some(Some(at)) => at..count.min(at.saturating_add(1)),
            None => 0..count,
        };
        if Self::at(self.armed).is_some_and(|at| only.contains(&at)) {
            (self.armed, self.pushes) = (-1, 0);
        }
        let feeds = self.feeds;
        let stopped = || {
            only.clone()
                .filter_map(|at| Some((at, feeds.get(at)?)))
                .filter(|(_, feed)| feed.can_stop != 0)
        };
        if stopped().next().is_none() {
            return;
        }
        for (at, _) in stopped() {
            to.send(at, b"set_limit", &[0]);
        }
        let mut is_on = false;
        let bound = |slot: i32| stopped().any(|(_, feed)| i32::from(feed.bound) == slot);
        let start = to.out.mark();
        to.out.put(b"[\"off\",[");
        for on in facts.0.get(b"on").items().map(number) {
            if slot == Some(on) || bound(on) {
                is_on = true;
                to.out.int(on.into());
                to.out.put(b",");
            }
        }
        to.out.close(b"]],");
        if !is_on {
            to.out.back_to(start);
        }
        for _ in 0..2 {
            for (at, _) in stopped() {
                to.send(at, b"abort", &[]);
            }
            to.wait(SETTLE);
        }
    }

    /// Why a slot can't be fed or loaded, or None.
    fn refusal(&self, slot: i32) -> Option<&'static [u8]> {
        match self.feed(slot) {
            Some(feed) if feed.left == Left::Out as u8 => None,
            Some(feed) if feed.left == Left::Firmware as u8 => Some(b"its Box isn't on the Valve Oil Box firmware"),
            _ => Some(b"box.cfg has no working [box_autofeed] for its Box"),
        }
    }

    /// A retract by hand, `LENGTH` mm at `SPEED` mm/s. The Box only pushes, so the loaded slot's motor and the
    /// extruder's turn together, as in an unload, and the buffer keeps what it held. With no slot loaded, or while a
    /// print prints, the extruder retracts alone.
    fn retract(&self, facts: Facts, out: &mut Out) {
        let line = facts.text(b"line");
        let most = facts.text(b"longest");
        let mut numbers = [(0., b"".as_slice()); 2];
        let named: [&[u8]; 2] = [b"LENGTH", b"SPEED"];
        for (into, name) in numbers.iter_mut().zip(named) {
            let found = facts.0.get(b"params").get(name).string();
            let Some(text) = found else {
                failure(out, &[b"Error on '", line, b"': missing ", name]);
                return;
            };
            let text = text.trim_ascii();
            let Some(value) = decimal(text) else {
                failure(out, &[b"Error on '", line, b"': unable to parse ", text]);
                return;
            };
            if value <= 0. {
                failure(out, &[b"Error on '", line, b"': ", name, b" must be above 0.0"]);
                return;
            }
            *into = (value, text);
        }
        let [(length, length_text), (speed, speed_text)] = numbers;
        if length > decimal(most).unwrap_or(f64::MAX) {
            let text = [b"Error on '", line, b"': LENGTH must have maximum of ", most];
            failure(out, &text);
            return;
        }
        let slot = self.loaded(facts);
        // One a failed load left tied to the extruder follows it already, and Klipper refuses the move with a cold
        // nozzle.
        let together = slot >= 0
            && !facts.prints()
            && !facts.is(b"runs_flow")
            && !facts.has(b"geared", slot)
            && facts.is(b"is_hot");
        if together {
            out.put(b"\"pull\":{\"slot\":");
            out.int(slot.into());
            out.put(b",\"length\":\"");
            out.put(length_text);
            out.put(b"\",\"speed\":\"");
            out.put(speed_text);
            out.put(b"\"},");
            return;
        }
        out.put(b"\"run\":\"SAVE_GCODE_STATE NAME=_vo_retract\\nM83\\nG1 E-");
        put_fixed(out, length, 5);
        out.put(b" F");
        put_fixed(out, speed * 60., 3);
        out.put(b"\\nRESTORE_GCODE_STATE NAME=_vo_retract\",");
    }

    fn warnings(&self, facts: Facts, out: &mut Out) {
        const REMEDY: &[u8] = b"If you edited box.cfg, delete everything in it and restart the printer, and Valve Oil \
                                writes it again.";
        let feeds = self.feeds.get(..self.boxes.into()).unwrap_or(&[]);
        out.put(b"\"warnings\":[");
        if feeds
            .iter()
            .any(|feed| feed.left == Left::Config as u8 && feed.number > 0)
        {
            out.put(
                b"{\"id\":\"box_feed_missing\",\"level\":\"warning\",\"title\":\"box.cfg is missing what the QIDI Box \
                  needs to load.\",\"message\":\"It has no working [box_autofeed] section, so Valve Oil doesn't load \
                  the Box's slots or feed them during a print. ",
            );
            out.put(REMEDY);
            out.put(b"\"},");
        }
        for (feed, version) in feeds.iter().zip(facts.0.get(b"versions").items()) {
            if feed.left != Left::Firmware as u8 {
                continue;
            }
            let shown = Text::of(feed.number.into());
            let put = |out: &mut Out, parts: &[&[u8]]| parts.iter().for_each(|part| out.put(part));
            put(
                out,
                &[
                    b"{\"id\":\"box_firmware_not_valve_oil_box",
                    shown.get(),
                    b"\",\"level\":\"warning\",\"title\":\"Box ",
                    shown.get(),
                    b" is left out until it has the Valve Oil Box firmware.\",\"message\":\"It runs ",
                    version
                        .string()
                        .filter(|version| !version.is_empty())
                        .unwrap_or(b"firmware without a version"),
                    b", so Valve Oil doesn't load its slots or feed them during a print. ",
                ],
            );
            if facts.has(b"unsupported", feed.number.into()) {
                put(
                    out,
                    &[
                        b"Valve Oil can't update it yet. Open the support issue that Box ",
                        shown.get(),
                        b"'s firmware warning links.\"},",
                    ],
                );
            } else {
                put(
                    out,
                    &[
                        b"Run ./box-firmware.sh install --box ",
                        shown.get(),
                        b" over SSH to update it.\"},",
                    ],
                );
            }
        }
        out.close(b"],");
    }

    /// What the caller keeps: the slot that is fed, the one that is stuck, the one whose buffer never asked, each Box's bound slot, and why each Box isn't
    /// fed or loaded with what helps.
    fn view(&self, out: &mut Out) {
        out.put(b"\"view\":{");
        for (name, slot) in [
            (b"armed".as_slice(), self.armed),
            (b"stuck", self.stuck),
            (b"silent", self.silent),
        ] {
            out.put(b"\"");
            out.put(name);
            out.put(b"\":");
            if slot < 0 {
                out.put(b"null,");
            } else {
                out.int(slot.into());
                out.put(b",");
            }
        }
        out.put(b"\"wants\":");
        out.int(self.wants.into());
        out.put(b",\"bound\":[");
        let feeds = self.feeds.get(..self.boxes.into()).unwrap_or(&[]);
        for feed in feeds {
            out.int(feed.bound.into());
            out.put(b",");
        }
        out.close(b"],\"fed\":[");
        for feed in feeds {
            out.put(if feed.left == Left::Out as u8 {
                b"true,"
            } else {
                b"false,"
            });
        }
        out.close(b"]}");
    }

    /// Writes `{"do": [step, ...], ..., "view": {...}}`, or returns None for what it doesn't know.
    fn happened(&mut self, what: &[u8], facts: Facts, step: f64, out: &mut Out) -> Option<()> {
        out.put(b"{\"do\":[");
        let mut to = Steps { out };
        let mut is_armed = None;
        match what {
            b"start" => self.start(facts, &mut to),
            b"buffer" => self.buffer(facts, &mut to),
            b"pushed" => self.pushed(facts, &mut to),
            b"rejected" => self.rejected(facts, &mut to),
            b"check" => self.check(facts, &mut to),
            b"arm" => is_armed = self.arm(facts, step, &mut to),
            b"stop" => {
                let slot = facts.slot(b"slot");
                self.stop((slot >= 0).then_some(slot), facts, &mut to);
            }
            b"print_state" => {
                self.stopping = 0;
                if facts.text(b"state") != b"paused" {
                    (self.silent, self.pulled_from) = (-1, None);
                }
                if facts.prints() {
                    (self.gave_up, self.stuck) = (-1, -1);
                }
            }
            b"print_status" => {
                self.stopping =
                    matches!(facts.text(b"status"), b"pausing" | b"print_completing" | b"cancelling").into();
            }
            b"retry" => {
                if self.stuck < 0 {
                    to.text(b"say", &[b"The Box's feed isn't stopped."]);
                }
                // The next check arms it, once no Box move runs.
                (self.gave_up, self.stuck) = (-1, -1);
            }
            b"silent_paused" => self.silent_paused(facts),
            b"jog" => self.jog(facts),
            b"retract" | b"warnings" | b"refusal" => {}
            _ => return None,
        }
        out.close(b"],");
        match what {
            b"retract" => self.retract(facts, out),
            b"warnings" => self.warnings(facts, out),
            b"refusal" => {
                if let Some(why) = self.refusal(facts.slot(b"slot")) {
                    out.put(b"\"why\":\"");
                    out.put(why);
                    out.put(b"\",\"remedy\":\"");
                    out.put(if why.starts_with(b"its") {
                        b"Update the Box firmware to use it."
                    } else {
                        b"If you edited box.cfg, delete everything in it and restart the printer, and Valve Oil writes it \
                          again."
                    });
                    out.put(b"\",");
                }
            }
            _ => {}
        }
        if let Some(is_armed) = is_armed {
            out.put(if is_armed {
                b"\"armed\":true,"
            } else {
                b"\"armed\":false,"
            });
        }
        self.view(out);
        out.put(b"}");
        Some(())
    }
}

fn failure(out: &mut Out, parts: &[&[u8]]) {
    out.put(b"\"fail\":\"");
    for part in parts {
        out.put(part);
    }
    out.put(b"\",");
}

/// The bytes a feed takes, aligned to 8.
#[unsafe(no_mangle)]
pub extern "C" fn vo_box_feed_bytes() -> usize {
    size_of::<State>()
}

/// Sets up a feed with no Box. Returns 0, or -1 for a null or misaligned pointer or fewer `bytes` than it takes.
///
/// # Safety
/// `state` is null or points to `bytes` writable bytes that nothing else uses during the call.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_box_feed_init(state: *mut c_void, bytes: usize) -> i32 {
    let state = state.cast::<State>();
    if state.is_null() || !state.is_aligned() || bytes < size_of::<State>() {
        return -1;
    }
    // SAFETY: checked non-null, aligned and large enough, and the caller gives the memory.
    unsafe { state.write(State::new()) };
    0
}

/// Says what happened in `call`, a JSON object of its name as `do` and the facts it needs, with `step` the mm a step of
/// the slot's motor moves for an `arm`. Writes what follows to `out`, as `State::happened` has it, and returns its length.
/// Returns -1 for what it doesn't know or a null pointer, or -2 when `room` is too small.
///
/// # Safety
/// `state` is null or was set up by `vo_box_feed_init`, and nothing else uses it during the call. `call` points to `len`
/// readable bytes and `out` to `room` writable ones, or they are null.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_box_feed(
    state: *mut c_void,
    call: *const u8,
    len: u32,
    step: f64,
    out: *mut u8,
    room: u32,
) -> i32 {
    // SAFETY: as the caller says.
    let (state, call, out) = unsafe {
        (
            slice_mut(state.cast::<State>(), 1),
            slice(call, len as usize),
            slice_mut(out, room as usize),
        )
    };
    let (Some([state]), Some(call), Some(out)) = (state, call.and_then(Json::new), out) else {
        return -1;
    };
    if state.magic != MAGIC || step.is_nan() || step <= 0. {
        return -1;
    }
    let mut out = Out::new(out);
    match state.happened(call.get(b"do").string().unwrap_or(&[]), Facts(call), step, &mut out) {
        Some(()) => out.len().and_then(|len| i32::try_from(len).ok()).unwrap_or(-2),
        None => -1,
    }
}

#[cfg(test)]
mod tests;
