"""The QIDI Box's hardware for the flow tests, the same on every printer: each slot's motor as Klipper's MCU_stepper,
the Box's sensors as Klipper's MCU_endstop, each Box MCU's command queue and auto-feed, the buffer switch, and the
toolhead's load cell, with each slot's filament moving along its path as the motors and the extruder move it.

What it stands for, and the evidence:
- Every USB Box has the same board, pins, and motors (config/box.cfg, installer/tests/fixtures/qidi_box/q2-box.cfg):
  each slot's motor and inlet sensor on its own Box, 13.6 mm a turn at 16 microsteps, and the hub sensor
  (`b_endstop`, PA9), the toolhead feed sensor (`e_endstop`, PA10), and the buffer switch (`limit_pin`, PB0) on the
  last Box.
- QIDI's box_stepper adds each slot's motor to its inlet endstop and to the shared hub and toolhead endstops, so a
  Box home stops every slot when it triggers and resets every slot's step clock when it ends (harness-recovered,
  openspec/observations/qidi-box/hardware-and-protocols.md, "Who steps a slot"). The names b_endstop and e_endstop
  (box_extras.so) and r_endstop (box_stepper.so) are from the modules' decoded string tables. How QIDI's objects
  hold them isn't recorded, and here each is the MCU_endstop itself.
- The Box MCU's auto-feed commands and their parameters are in hardware-and-protocols.md ("MCU command formats").
  On the Valve Oil Box firmware, mcb_config_stepper and mcb_auto_start stop a running feed first and put the slot's
  step clock back (firmware/box-rfid/rearm.c), and mcb_auto_abort also stops a feed in its last 10 ms
  (firmware/box-rfid/feed.c). The feed itself is installer/tests/klipper_fakes.py's model of the Box's auto-feed.
  QIDI's box_autofeed stand-in still drives that model directly, as it always has, without going through the
  command queue.
- The path from a slot to the nozzle: the slot's drive gear, its inlet sensor, the hub sensor, the tube to the
  toolhead sensor, the extruder's gears, the cutter, and the nozzle (hardware-and-protocols.md, "Live feed path").
  The hub is 845 mm from the toolhead sensor, as measured on a Plus 5 (runtime, 2026-11-11), which QIDI's load
  reaches on every printer. Nothing else is measured. The inlet sensor is 300 mm from the hub, the drive gear 30 mm
  before the inlet sensor, and the gears, cutter, and nozzle 5, 40, and 100 mm past the toolhead sensor, as the
  harness that ran QIDI's real Box modules modelled them. A test sets its own path where a length matters.

How filament moves:
- A slot's filament is one tip position along its path (Filament.tip), in mm from the inlet sensor toward the
  toolhead. Each sensor sees filament once the tip reaches it.
- The slot's motor moves the tip while the tip is past the drive gear, and only while Klipper has the motor switched
  on and the motor isn't stopped by an endstop trigger. Pulled back past the drive gear, the filament drops out of it.
- The motor can't push the tip into the extruder's gears. Once the tip is in the gears, or while the slot is geared
  to the extruder (box_stepper's extruder_stepper synced to it), the extruder moves the tip and the motor's own moves
  only take up slack.
- A slot's tip stops 5 mm short of the hub while another slot's filament is at the hub.
- A test can make the tip stop going forward at Filament.jam (a snag) or back at Filament.held (caught filament).

Only filament a test placed with BoxHardware.place or insert is moved. Once a test places filament, the hub and
toolhead sensors see only placed filament, and QIDI's stand-ins' own changes to the hub record or the toolhead sensor
aren't followed. Slots not placed keep QIDI's stand-in inlet state, and moving their motors moves nothing.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from installer.tests.gcode_flow import hardware
from installer.tests.gcode_flow.hardware import NEVER, HarnessGap
from installer.tests.klipper_fakes import FEED_RESTORE

# Every slot motor (config/box.cfg [box_config]): rotation_distance 13.6, 16 microsteps, 200 full steps a turn.
STEP_DIST = 13.6 / (200 * 16)
# The Box MCU's clock, Hz (hardware-and-protocols.md, the Box's 84 MHz).
BOX_CLOCK = 84e6
# The points along a path whose crossing changes what the hardware does: the three sensors, and the extruder's gears.
POINTS = ("inlet", "hub", "toolhead", "gears")
SENSORS = ("inlet", "hub", "toolhead")
# How far short of the hub a slot's tip stops while another slot's filament is at the hub, mm.
MERGE_GAP = 5.
# Where an inserted tip ends up, mm past the inlet sensor.
INSERT_TIP = 20.
# The longest a homing move waits between looks at the filament, in seconds of the clock.
HOMING_LOOKAHEAD = 1.
FILAMENT_SENSOR = "filament_switch_sensor filament_switch_sensor"


@dataclass(frozen=True)
class Path:
    """Where things are along one slot's path, in mm from its inlet sensor toward the toolhead."""

    hub: float = 300.
    hub_to_toolhead: float = 845.
    drive: float = -30.

    @property
    def inlet(self):
        return 0.

    @property
    def toolhead(self):
        return self.hub + self.hub_to_toolhead

    @property
    def gears(self):
        return self.toolhead + 5.

    @property
    def cutter(self):
        return self.toolhead + 40.

    @property
    def nozzle(self):
        return self.toolhead + 100.

    def at(self, point):
        return getattr(self, point)


@dataclass
class Filament:
    """One slot's filament: where its tip is, what each point along the path sees, and where it sticks."""

    slot: str
    tip: float
    jam: float | None = None
    held: float | None = None
    sensed: dict = field(default_factory=dict)


@dataclass
class SlotMove:
    """A move queued on a slot motor: on which queue, when, how far as queued, at what speed and acceleration, and how
    far the motor went."""

    trapq: object
    start: float
    end: float
    distance: float
    speed: float
    accel: float
    moved: float


@dataclass
class McuCommand:
    """A command sent to a Box MCU, with the G-code commands running when it was sent."""

    mcu: str
    name: str
    params: dict
    time: float
    stack: tuple


def _round(value):
    # Klipper's MCU_stepper.get_mcu_position rounding.
    return int(value + .5) if value >= 0. else int(value - .5)


def _windows(lo, hi, on, off):
    """The parts of [lo, hi] inside one of ON and outside every one of OFF, each a list of [start, end]."""
    parts = []
    for start, end in on:
        a, b = max(lo, start), min(hi, end)
        if b > a:
            parts.append([a, b])
    for start, end in off:
        kept = []
        for a, b in parts:
            if end <= a or start >= b:
                kept.append([a, b])
                continue
            if start > a:
                kept.append([a, start])
            if end < b:
                kept.append([end, b])
        parts = kept
    return parts


class SlotStepper:
    """Klipper's MCU_stepper of a slot motor. QIDI's box_stepper gives it a motion queue of its own; a Valve Oil module
    may hand it another, and every queue it was on is kept in trapqs. It moves only on the queue it's on, while
    Klipper has its enable line on (stepper_enable's slot line), and not from an endstop trigger until Klipper's
    note_homing_end, which also resets its step clock on its Box (QIDI's box_autofeed stand-in)."""

    def __init__(self, box, slot, mcu):
        self.box, self.printer = box, box.printer
        self.name, self.mcu = slot, mcu
        self.oid = mcu.create_oid()
        self.trapq = hardware.Trapq("qidi-" + slot)
        self.sk = "qidi-sk"
        self.trapqs = [self.trapq]
        # [queue, from, until] for each queue it was on.
        self._queues = [[self.trapq, -NEVER, NEVER]]
        # [from, until] for each stop by an endstop trigger.
        self._halts: list = []
        self._cmd_offset = 0.
        # When each note_homing_end ran.
        self.resets: list[float] = []

    # Klipper's MCU_stepper
    def get_name(self, short=False):
        return self.name

    def get_oid(self):
        return self.oid

    def get_mcu(self):
        return self.mcu

    def get_step_dist(self):
        return STEP_DIST

    def get_rotation_distance(self):
        return 13.6, 200 * 16

    def units_in_radians(self):
        return False

    def get_trapq(self):
        return self.trapq

    def set_trapq(self, trapq):
        now = self.box.reactor.monotonic()
        old = self.trapq
        if self._queues and self._queues[-1][2] >= NEVER:
            self._queues[-1][2] = now
        self.trapq = trapq
        if trapq is not None:
            self._queues.append([trapq, now, NEVER])
            if trapq not in self.trapqs:
                self.trapqs.append(trapq)
        return old

    def get_stepper_kinematics(self):
        return self.sk

    def set_stepper_kinematics(self, sk):
        old, self.sk = self.sk, sk
        return old

    def set_position(self, coord):
        self._cmd_offset = coord[0] - self.travel(self.box.reactor.monotonic())

    def get_commanded_position(self):
        return self.travel(self.box.reactor.monotonic()) + self._cmd_offset

    def calc_position_from_coord(self, coord):
        return coord[0]

    def get_mcu_position(self, cmd_pos=None):
        moved = self.travel(self.box.reactor.monotonic()) if cmd_pos is None else cmd_pos - self._cmd_offset
        return _round(moved / STEP_DIST)

    def mcu_to_commanded_position(self, mcu_pos):
        return mcu_pos * STEP_DIST + self._cmd_offset

    def get_past_mcu_position(self, print_time):
        return _round(self.travel(print_time) / STEP_DIST)

    def note_homing_end(self):
        now = self.box.reactor.monotonic()
        if self._halts and self._halts[-1][1] >= NEVER:
            self._halts[-1][1] = now
        self.resets.append(now)
        autofeed = self.printer.lookup_object("box_autofeed", None)
        if autofeed is not None:
            autofeed.reset_step_clock(self.name)

    # The hardware
    def halt(self, when):
        """An endstop trigger stops the motor at WHEN until note_homing_end."""
        if not (self._halts and self._halts[-1][1] >= NEVER):
            self._halts.append([when, NEVER])

    def _enabled(self):
        """[from, until] for each time Klipper had the motor switched on."""
        lines = self.printer.lookup_object("stepper_enable").slot_lines
        line = lines.get(self.name)
        windows, since = [], None
        for state, when in (line.events if line is not None else ()):
            if state == "on" and since is None:
                since = when
            elif state == "off" and since is not None:
                windows.append([since, when])
                since = None
        if since is not None:
            windows.append([since, NEVER])
        return windows

    def travel_between(self, start, end):
        """mm the motor moved from START to END, positive toward the toolhead."""
        total = 0.
        enabled = self._enabled()
        for trapq, since, until in self._queues:
            lo_q, hi_q = max(start, since), min(end, until)
            if hi_q <= lo_q:
                continue
            for move in trapq.moves:
                lo, hi = max(lo_q, move.start), min(hi_q, move.end, move.cut_at)
                if hi <= lo:
                    continue
                for a, b in _windows(lo, hi, enabled, self._halts):
                    total += move.travel(b) - move.travel(a)
        return total

    def travel(self, until):
        """mm the motor moved by UNTIL, positive toward the toolhead."""
        return self.travel_between(-NEVER, until)

    def boundaries(self, start, end):
        """Times in (START, END) where the motor may start, stop, or turn."""
        times = set()
        for trapq, since, until in self._queues:
            if until <= start or since >= end:
                continue
            for move in trapq.moves:
                times.update((move.start, move.end, move.cut_at))
        for window in self._enabled() + self._halts:
            times.update(window)
        return [t for t in times if start < t < end]

    @property
    def moves(self):
        """Every move queued on the motor's queues while it was on them, as SlotMove."""
        found = []
        for trapq, since, until in self._queues:
            for move in trapq.moves:
                if since <= move.start < until:
                    moved = self.travel_between(move.start, min(move.end, until)) if move.end > move.start else 0.
                    found.append(SlotMove(trapq, move.start, move.end, move.distance, move.peak, move.accel,
                                          moved))
        return found


class Endstop:
    """Klipper's MCU_endstop for a Box sensor: `sensor` is inlet, hub, or toolhead, and for an inlet `slot` its slot.
    It reads 1 with filament at the sensor. A homing move ends when it reads `triggered`, stopping every motor added
    to it at that moment; home_wait resets each motor's step clock. homes records each home as
    (start, triggered, trigger time or None)."""

    def __init__(self, box, mcu, name, sensor, slot=None):
        self.box, self.mcu, self.name, self.sensor, self.slot = box, mcu, name, sensor, slot
        self.steppers: list = []
        self.homes: list[tuple] = []
        self._homing = None

    def get_mcu(self):
        # The hub and toolhead sensors are on the last Box, whichever order the config loads its sections in.
        if self.mcu is None and self.box.mcus:
            return self.box.mcus[-1]
        return self.mcu

    def add_stepper(self, stepper):
        if stepper not in self.steppers:
            self.steppers.append(stepper)

    def get_steppers(self):
        return list(self.steppers)

    def endstop_sync_reset(self):
        # Klipper sends it only to the main MCU's endstops.
        pass

    def home_start(self, print_time, sample_time, sample_count, rest_time, triggered=True):
        reactor = self.box.reactor
        completion = reactor.completion()
        self._homing = {"triggered": bool(triggered), "completion": completion, "start": print_time,
                        "trigger_time": None}
        if self.box.detects(self.sensor, self.slot) == bool(triggered):
            self._trigger(max(print_time, reactor.monotonic()))
        reactor.update_timer(self.box.ticker, reactor.NOW)
        return completion

    def home_wait(self, home_end_time):
        homing, reactor = self._homing, self.box.reactor
        if homing is None:
            raise HarnessGap("home_wait() on %s without home_start()" % (self.name,))
        if homing["trigger_time"] is None and reactor.monotonic() < home_end_time:
            homing["completion"].wait(home_end_time)
        if homing["trigger_time"] is None:
            homing["completion"].complete(False)
        self._homing = None
        self.homes.append((homing["start"], homing["triggered"], homing["trigger_time"]))
        for stepper in self.steppers:
            stepper.note_homing_end()
        return homing["trigger_time"] or 0.

    def query_endstop(self, print_time):
        return int(self.box.detects(self.sensor, self.slot))

    # The hardware
    @property
    def homing(self):
        return self._homing is not None and self._homing["trigger_time"] is None

    def note(self, state, when):
        """The sensor changes to STATE at WHEN."""
        if self.homing and state == self._homing["triggered"]:
            self._trigger(when)

    def _trigger(self, when):
        self._homing["trigger_time"] = when
        for stepper in self.steppers:
            stepper.halt(when)
        self._homing["completion"].complete(False)


class _Command:
    """A command looked up on a Box MCU: send() hands it to the Box."""

    def __init__(self, mcu, name, fields):
        self.mcu, self.name, self.fields = mcu, name, fields

    def send(self, data=(), minclock=0, reqclock=0):
        self.mcu.receive(self.name, dict(zip(self.fields, data)))


# The Box commands the stand-in runs, by name, from QIDI's 02.03.01.21 data dictionary.
FEED_COMMANDS = ("mcb_config", "mcb_config_stepper", "mcb_query", "mcb_auto_start", "mcb_auto_abort", "set_limit_a")


class BoxMcu:
    """One USB Box's MCU: its name, oids, clock, the commands sent to it (sent, as McuCommand), and its auto-feed,
    klipper_fakes' model of the Box's feed device, which QIDI's box_autofeed stand-in holds for it. The commands in
    FEED_COMMANDS run as on the Valve Oil Box firmware; any other raises a HarnessGap. The Box answers with MCB_STATE
    when a feed starts, MCB_DONE (with limit_state, the buffer signal it ended on) when one ends, and MCB_ABORT when an
    aborted one has stopped, to whatever register_response registered for them."""

    def __init__(self, box, name):
        self.box, self.name = box, name
        self.sent: list[McuCommand] = []
        self.config_cmds: list[str] = []
        self.feed = None
        self._next_oid = 0
        self._config_callbacks: list = []
        self._responses: dict = {}
        self._timer = None

    # Klipper's MCU
    def get_name(self):
        return self.name

    def get_printer(self):
        return self.box.printer

    def create_oid(self):
        self._next_oid += 1
        return self._next_oid - 1

    def alloc_command_queue(self):
        return object()

    def register_config_callback(self, callback):
        self._config_callbacks.append(callback)

    def add_config_cmd(self, cmd, is_init=False, on_restart=False):
        self.config_cmds.append(cmd)

    def estimated_print_time(self, eventtime):
        # The harness's print time is its clock.
        return eventtime

    def print_time_to_clock(self, print_time):
        return int(print_time * BOX_CLOCK)

    def clock_to_print_time(self, clock):
        return clock / BOX_CLOCK

    def seconds_to_clock(self, seconds):
        return int(seconds * BOX_CLOCK)

    def is_fileoutput(self):
        return False

    def lookup_command(self, msgformat, cq=None):
        name, *fields = msgformat.split()
        if name not in FEED_COMMANDS:
            raise HarnessGap("the Box MCU command %s has no stand-in" % (name,))
        return _Command(self, name, [item.split("=")[0] for item in fields])

    try_lookup_command = lookup_command

    def lookup_query_command(self, msgformat, respformat, oid=None, cq=None, is_async=False):
        raise HarnessGap("the Box MCU query %s has no stand-in" % (msgformat.split()[0],))

    def register_response(self, callback, name, oid=None):
        self._responses[(name, oid)] = callback

    # The Box
    def connect(self):
        for callback in self._config_callbacks:
            callback()

    def receive(self, name, params):
        reactor = self.box.reactor
        self.sent.append(McuCommand(self.name, name, dict(params), reactor.monotonic(),
                                    tuple(getattr(self.box.printer, "stack", ()))))
        if name in ("mcb_config", "mcb_query"):
            return
        feed = self.feed
        if feed is None:
            raise HarnessGap("%s has no auto-feed; box.cfg lists no [box_autofeed]" % (self.name,))
        if name == "mcb_config_stepper":
            self._stop_feed()
            slot = next((s.name for s in self.box.steppers.values()
                         if s.mcu is self and s.oid == params.get("stepper_oid")), None)
            if slot is None:
                raise HarnessGap("mcb_config_stepper names no slot motor on %s" % (self.name,))
            feed.configure(slot)
        elif name == "mcb_auto_start":
            self._stop_feed()
            feed.arm()
        elif name == "mcb_auto_abort":
            feed.advance()
            if feed.state == 3:
                # The Valve Oil Box firmware aborts a feed in its last 10 ms as one still stepping (feed.c).
                feed.state = 2
            feed.abort()
        elif name == "set_limit_a":
            feed.set_limit(params["state"])
        self._schedule()

    def _stop_feed(self):
        """The Valve Oil Box firmware's mcb_stop_feed (rearm.c): a feed stepping, in its last 10 ms, or aborting stops,
        its slot's step clock goes back, and auto-feed is idle."""
        feed = self.feed
        feed.advance()
        if feed.state in (2, 3, 5):
            feed.autofeed.offsets[feed.slot] = feed.saved
            feed.state, feed.due = 0, None

    def attach_feed(self, feed):
        """Run FEED, klipper_fakes' feed device, on its own time, and answer as it changes."""
        self.feed = feed
        reactor = self.box.reactor
        self._timer = reactor.register_timer(self._firmware)
        start_feed, abort, configure = feed._feed, feed.abort, feed.configure

        def run_feed(when):
            before = feed.state
            start_feed(when)
            if feed.state == 2 and before != 2:
                self._respond("MCB_STATE", {"oid": feed.oid, "state": 2}, when)
            self._schedule()

        def advance():
            # klipper_fakes' _FeedDevice.advance, answering as the Box does.
            now = reactor.monotonic()
            while feed.due is not None and feed.due <= now:
                when, feed.due = feed.due, None
                if feed.state == 2:
                    feed.state, feed.due = 3, when + FEED_RESTORE
                elif feed.state in (3, 5):
                    feed.autofeed.offsets[feed.slot] = feed.saved
                    if feed.state == 3:
                        feed.state = 1
                        self._respond("MCB_DONE", {"oid": feed.oid, "limit_state": feed.limit}, when)
                    else:
                        feed.state = 0
                        self._respond("MCB_ABORT", {"oid": feed.oid}, when)
                    feed._feed(when)
            self._schedule()

        def wrap(method):
            def run(*args):
                result = method(*args)
                self._schedule()
                return result
            return run
        feed._feed, feed.advance = run_feed, advance
        feed.abort, feed.configure = wrap(abort), wrap(configure)

    def _firmware(self, eventtime):
        self.feed.advance()
        return self.feed.due if self.feed.due is not None else NEVER

    def _schedule(self):
        if self._timer is not None:
            self.box.reactor.update_timer(self._timer, self.feed.due if self.feed.due is not None else NEVER)

    def _respond(self, name, params, when):
        callback = self._responses.get((name, params.get("oid")), self._responses.get((name, None)))
        if callback is None:
            return
        params = dict(params, **{"#name": name, "#receive_time": when})
        self.box.reactor.register_callback(lambda eventtime: callback(params), when)


class LoadCell:
    """[probe_air]'s load cell. It responds while the extruder pushes filament whose tip is respond_after mm or more past
    the toolhead sensor, by default at the nozzle, or never with respond_after None. read_mv() is its reading:
    the unloaded reading of hardware.Probe's WEIGHTING_DEBUG_QUERY, plus response_mv while it responds. How QIDI's
    load check reads it and compares the readings (get_probe_mv, diff_mv) isn't recorded yet, so neither is the size
    or sign of a real response."""

    def __init__(self, box):
        self.box = box
        self.respond_after = Path().nozzle - Path().toolhead
        self.response_mv = 1.

    @property
    def baseline_mv(self):
        return hardware.Probe.UNLOADED_COUNTS * 2.5 / 128 / ((1 << 23) - 1) * 1000

    def responding(self, eventtime=None):
        box = self.box
        eventtime = box.reactor.monotonic() if eventtime is None else eventtime
        if self.respond_after is None or not box.extruding(eventtime):
            return False
        return any(f.tip >= box.path(slot).toolhead + self.respond_after for slot, f in box.filaments.items())

    def read_mv(self, eventtime=None):
        return self.baseline_mv + (self.response_mv if self.responding(eventtime) else 0.)


class BoxHardware:
    """The Box hardware of one printer, built with QIDI's Box stand-ins (qidi.Vendor.hardware).

    For a test:
    - place(slot, tip, jam=, held=) puts a slot's filament tip at a point along its path (a Path attribute name, such
      as "hub", or mm from the inlet sensor) without any sensor callback running; insert(slot) pushes filament into
      the inlet as an operator does and remove(slot) pulls it out, each pressing the inlet sensor's button.
    - paths[slot] = Path(...) sets one slot's path, and default_path every other slot's.
    - set_buffer(True) has the buffer switch ask for filament, and set_buffer(False) stop asking.
    - load_cell.respond_after sets how far past the toolhead sensor the load cell responds, or None for never.
    - steppers[slot].moves, sent through commands(name), and each Endstop's homes read back what was done.
    """

    def __init__(self, printer, vendor):
        self.printer, self.vendor = printer, vendor
        self.reactor = printer.get_reactor()
        self.mcus: list[BoxMcu] = []
        self.steppers: dict[str, SlotStepper] = {}
        self.inlets: dict[str, Endstop] = {}
        self.hub = self.toolhead = None
        self.default_path = Path()
        self.paths: dict[str, Path] = {}
        self.filaments: dict[str, Filament] = {}
        self.load_cell = LoadCell(self)
        self.buffer = False
        self.buffer_pin = None
        # Keeps the clock from passing a homing move's trigger while something waits for the move to end.
        self.ticker = self.reactor.register_timer(self._tick)
        self.reactor.listeners.append(self._clock_moved)
        printer.register_event_handler("klippy:connect", self._connect)

    # Built with QIDI's stand-ins
    def add_box(self, index):
        mcu = BoxMcu(self, "mcu_box%d" % (index + 1,))
        self.mcus.append(mcu)
        return mcu

    def add_slot(self, slot, mcu):
        stepper = self.steppers[slot] = SlotStepper(self, slot, mcu)
        self.inlets[slot] = Endstop(self, mcu, "r_endstop", "inlet", slot)
        self.inlets[slot].add_stepper(stepper)
        for endstop in (self.hub, self.toolhead):
            if endstop is not None:
                endstop.add_stepper(stepper)
        return stepper

    def add_shared_endstops(self):
        """The hub and toolhead endstops on the last Box, with every slot's motor added to both."""
        self.hub = Endstop(self, None, "b_endstop", "hub")
        self.toolhead = Endstop(self, None, "e_endstop", "toolhead")
        for stepper in self.steppers.values():
            self.hub.add_stepper(stepper)
            self.toolhead.add_stepper(stepper)
        return self.hub, self.toolhead

    def attach_autofeed(self, autofeed, buttons):
        """QIDI's box_autofeed stand-in: the buffer switch is a button on the last Box whose callback, QIDI's
        limit_a_event, relays it to the Box; and each Box's feed runs on its MCU."""
        self.buffer_pin = "%s:PB0" % (self.mcus[-1].get_name(),)
        autofeed.limit_a_event = lambda eventtime, state: autofeed.buffer(state)
        buttons.register_buttons([self.buffer_pin], autofeed.limit_a_event)
        for mcu, feed in autofeed._devices.items():
            mcu.attach_feed(feed)

    def _connect(self):
        probe = self.printer.lookup_object("probe_air", None)
        if probe is not None:
            probe.load_cell = self.load_cell
        for mcu in self.mcus:
            mcu.connect()

    # For a test
    def path(self, slot):
        return self.paths.get(slot, self.default_path)

    def place(self, slot, tip, jam=None, held=None):
        """Put SLOT's filament tip at TIP (a Path point's name or mm from the inlet sensor), or take it away with None,
        as the printer is found; no sensor callback runs."""
        if slot not in self.steppers:
            raise HarnessGap("no Box slot %s" % (slot,))
        if tip is None:
            self.filaments.pop(slot, None)
        else:
            path = self.path(slot)
            tip = path.at(tip) if isinstance(tip, str) else float(tip)
            self.filaments[slot] = Filament(slot, tip, jam, held, {point: tip >= path.at(point) for point in POINTS})
        filament = self.filaments.get(slot)
        if filament is not None and filament.sensed["inlet"]:
            self.vendor.inlets.add(slot)
        else:
            self.vendor.inlets.discard(slot)
        self.vendor._hub_slot = next((s for s, f in self.filaments.items() if f.sensed["hub"]), None)
        sensor = self.printer.lookup_object(FILAMENT_SENSOR, None)
        if sensor is not None:
            sensor.runout_helper.filament_present = self.detects("toolhead")
        return filament

    def insert(self, slot, tip=INSERT_TIP):
        """An operator pushes filament into SLOT's inlet, its tip TIP mm past the inlet sensor."""
        self.place(slot, tip)
        self.vendor.insert(slot)
        self._settle()

    def remove(self, slot):
        """An operator pulls SLOT's filament out of its inlet."""
        self.vendor.pull(slot)
        self.filaments.pop(slot, None)
        self._settle()

    def set_buffer(self, wants_feed):
        """The buffer switch asks for filament, or stops asking."""
        self.buffer = bool(wants_feed)
        if self.buffer_pin is None:
            raise HarnessGap("box.cfg lists no [box_autofeed], whose limit_pin is the buffer switch")
        self.printer.lookup_object("buttons").press(self.buffer_pin, int(self.buffer), self.reactor.monotonic())
        self._settle()

    def commands(self, name=None):
        """Every command sent to a Box MCU, in order, or those named NAME."""
        sent = sorted((command for mcu in self.mcus for command in mcu.sent), key=lambda command: command.time)
        return [command for command in sent if name is None or command.name == name]

    def detects(self, sensor, slot=None):
        """Whether the sensor sees filament: inlet (of SLOT), hub, or toolhead."""
        if sensor == "inlet":
            if slot in self.filaments:
                return self.filaments[slot].sensed["inlet"]
            return slot in self.vendor.inlets
        if self.filaments:
            return any(f.sensed[sensor] for f in self.filaments.values())
        if sensor == "hub":
            return self.vendor.hub_slot is not None
        return self.vendor.toolhead_detects()

    def extruding(self, eventtime):
        """Whether the extruder is pushing filament forward at EVENTTIME."""
        for move in reversed(self.printer.lookup_object("toolhead").moves):
            if move.print_time <= eventtime:
                return False
            if move.extrude > 0 and move.print_time - move.duration <= eventtime:
                return True
        return False

    def _settle(self):
        if self.reactor.at_top_level():
            self.reactor.advance(self.reactor.monotonic())

    # How the filament moves
    def _clock_moved(self, now, step_to):
        if self.filaments:
            self._run(now, step_to, commit=True)

    def _tick(self, eventtime):
        """While an endstop homes, wake when the filament next reaches a point, so the clock stops there."""
        if not any(e is not None and e.homing for e in [self.hub, self.toolhead, *self.inlets.values()]):
            return NEVER
        horizon = eventtime + HOMING_LOOKAHEAD
        found = self._run(eventtime, horizon, commit=False) if self.filaments else None
        return max(found, eventtime + 1e-6) if found is not None else horizon

    def _extruded(self, start, end):
        """mm the extruder moved filament from START to END."""
        total = 0.
        for move in reversed(self.printer.lookup_object("toolhead").moves):
            if move.print_time <= start:
                break
            if not move.extrude or not move.duration:
                continue
            lo, hi = max(start, move.print_time - move.duration), min(end, move.print_time)
            if hi > lo:
                total += move.extrude * (hi - lo) / move.duration
        return total

    def _geared(self, slot):
        extruder_stepper = getattr(self.vendor.steppers.get(slot), "extruder_stepper", None)
        return getattr(extruder_stepper, "synced", None) == "extruder"

    def _driver(self, slot, tip, sensed):
        """What moves SLOT's tip now: a function of (start, end) giving mm, or None."""
        if self._geared(slot) or sensed["gears"]:
            return self._extruded
        if tip > self.path(slot).drive:
            return self.steppers[slot].travel_between
        return None

    def _bounds(self, slot, tip, sensed):
        path, filament = self.path(slot), self.filaments[slot]
        lo = -math.inf if sensed[slot]["gears"] else path.drive
        hi = math.inf if self._geared(slot) or sensed[slot]["gears"] else path.gears
        if filament.held is not None:
            lo = max(lo, filament.held)
        if filament.jam is not None:
            hi = min(hi, filament.jam)
        if not sensed[slot]["hub"] and any(s["hub"] for other, s in sensed.items() if other != slot):
            hi = min(hi, path.hub - MERGE_GAP)
        return min(lo, tip), max(hi, tip)

    def _boundaries(self, start, end):
        times = [end]
        for slot in self.filaments:
            times.extend(self.steppers[slot].boundaries(start, end))
        for move in reversed(self.printer.lookup_object("toolhead").moves):
            if move.print_time <= start:
                break
            times.extend(t for t in (move.print_time - move.duration, move.print_time) if start < t < end)
        return min(times)

    @staticmethod
    def _solve(driver, start, end, need):
        """The first time from START the driver has moved NEED mm, its motion being one way up to END."""
        if not need:
            return start
        lo, hi = start, end
        for _ in range(80):
            if hi - lo <= 1e-9:
                break
            mid = .5 * (lo + hi)
            if abs(driver(start, mid)) >= abs(need):
                hi = mid
            else:
                lo = mid
        return hi

    def _run(self, start, end, commit):
        """Move the filament from START to END. With COMMIT, keep it and run what each point's crossing does;
        without, return when the first crossing would be, or None."""
        tips = {slot: f.tip for slot, f in self.filaments.items()}
        sensed = {slot: dict(f.sensed) for slot, f in self.filaments.items()}
        now = start
        while now < end:
            stop = self._boundaries(now, end)
            moving, first = {}, None
            for slot, tip in tips.items():
                driver = self._driver(slot, tip, sensed[slot])
                if driver is None:
                    continue
                moved = driver(now, stop)
                if not moved:
                    continue
                lo, hi = self._bounds(slot, tip, sensed)
                reach = min(max(tip + moved, lo), hi)
                moving[slot] = (driver, lo, hi)
                for point in POINTS:
                    x = self.path(slot).at(point)
                    if moved > 0 and not sensed[slot][point] and tip <= x <= reach \
                            or moved < 0 and sensed[slot][point] and reach < x <= tip:
                        when = self._solve(driver, now, stop, x - tip)
                        if first is None or when < first[0]:
                            first = (when, slot, point, x)
            until = first[0] if first is not None else stop
            for slot, (driver, lo, hi) in moving.items():
                tips[slot] = min(max(tips[slot] + driver(now, until), lo), hi)
            now = until
            if first is None:
                continue
            when, slot, point, x = first
            if not commit:
                return when
            before = any(s[point] for s in sensed.values()) if point in ("hub", "toolhead") else None
            tips[slot] = x
            sensed[slot][point] = not sensed[slot][point]
            self._keep(tips, sensed)
            self._crossed(slot, point, before, when)
        if commit:
            self._keep(tips, sensed)
        return None

    def _keep(self, tips, sensed):
        for slot, filament in self.filaments.items():
            if slot in tips:
                filament.tip, filament.sensed = tips[slot], sensed[slot]

    def _crossed(self, slot, point, before, when):
        """SLOT's tip reached or left POINT at WHEN: endstops see it at once, and the sensors' callbacks run from the
        reactor, as Klipper runs button callbacks."""
        vendor, reactor = self.vendor, self.reactor
        if point == "inlet":
            state = self.filaments[slot].sensed["inlet"]
            self.inlets[slot].note(state, when)

            def inlet(eventtime):
                if state and slot not in vendor.inlets:
                    vendor.insert(slot)
                elif not state:
                    vendor.pull(slot)
            reactor.register_callback(inlet, when)
            return
        if point not in ("hub", "toolhead"):
            return
        state = self.detects(point)
        if state == before:
            return
        endstop = self.hub if point == "hub" else self.toolhead
        if endstop is not None:
            endstop.note(state, when)
        if point == "hub":
            at_hub = next((s for s, f in self.filaments.items() if f.sensed["hub"]), None)
            reactor.register_callback(lambda eventtime: setattr(vendor, "hub_slot", at_hub), when)
        else:
            reactor.register_callback(lambda eventtime: self.printer.set_filament_detected(state), when)
