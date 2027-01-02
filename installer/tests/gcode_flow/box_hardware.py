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
  (box_extras.so) and r_endstop (box_stepper.so) are from the modules' decoded string tables.
- The Box MCU's auto-feed commands and their parameters are in hardware-and-protocols.md ("MCU command formats").
  On the Valve Oil Box firmware, mcb_config_stepper and mcb_auto_start stop a running feed first and put the slot's
  step clock back (firmware/box-rfid/rearm.c), and mcb_auto_abort also stops a feed in its last 10 ms
  (firmware/box-rfid/feed.c). The feed itself is installer/tests/klipper_fakes.py's model of the Box's auto-feed.
- Each Box MCU reports its firmware version in Klipper's mcu status (mcu_version), the Valve Oil Box firmware's
  unless BoxSetup.box_firmware names another (firmware/BOX_FIRMWARE.md).
- The buffer switch reads 0 while the buffer asks for filament, and QIDI's limit_a_event relays a reading equal to
  box_autofeed's limit_polarity, 0 on every printer, as asking (harness, 2026-12-21).
- The path from a slot to the nozzle: the slot's drive gear, its inlet sensor, the hub sensor, the tube to the
  toolhead sensor, the extruder's gears, the cutter, and the nozzle (hardware-and-protocols.md, "Live feed path").
  The hub is 845 mm from the toolhead sensor, as measured on a Plus 5 (runtime, 2026-11-11), which QIDI's load
  reaches on every printer. Nothing else is measured. Field logs put the inlet sensor 0.85 to 1.2 m from the hub, and
  it's 1000 mm here. The drive gear is 30 mm before the inlet sensor, and the gears, cutter, and nozzle 5, 40, and
  100 mm past the toolhead sensor, as a harness off this repository modelled them. A test sets its own path where a
  length matters.

How filament moves:
- A slot's filament is one tip position along its path (Filament.tip), in mm from the inlet sensor toward the
  toolhead. Each sensor sees filament once the tip reaches it.
- The slot's motor moves the tip while the tip is past the drive gear, and only while its enable pin is on and the
  motor isn't stopped by an endstop trigger. Klipper switches the pin, and so does the Box's auto-feed without telling
  Klipper (BoxMcu.pins, hardware-and-protocols.md "Slot motor enable pins"); the last change wins. Pulled back past
  the drive gear, the filament drops out of it.
- The motor can't push the tip into the extruder's gears. Once the tip is in the gears, or while the slot is geared
  to the extruder (box_stepper's extruder_stepper synced to it), the extruder moves the tip and the motor's own moves
  only take up slack. Out of the extruder's gears, a geared slot's filament moves only while its motor is on.
- The extruder moves filament with the toolhead's moves, and with its motor's own on a motion queue a Valve Oil module
  hands it (ExtruderMotor), as an unload's pull does.
- A slot's tip stops 5 mm short of the hub while another slot's filament is at the hub.
- A test can make the tip stop going forward at Filament.jam (a snag) or back at Filament.held (caught filament).
  BoxSetup.caught holds whatever filament is past the toolhead sensor there until the test clears vendor.caught.
- A spool that runs out leaves its tail behind the tip. Filament.gone names the sensors the tail has passed, which
  no longer see that filament though its tip is past them.

The model is the only record of where filament is. BoxSetup places it as each slot's motor is configured. A slot
with filament at its inlet gets its tip 20 mm past the inlet sensor, or BoxSetup.inlet_ends' length past it, or
there for good with None. A slot saved 1 (parked) sits the park length behind the hub, and the
slot at the hub sits at the hub until the toolhead sensor is set to detect filament, which takes it on to the nozzle.
After that the motors and the extruder move it, for QIDI's code as for Valve Oil's. A test puts it somewhere else with
vendor.inlets, vendor.hub_slot, and the toolhead sensor (printer.set_filament_detected), and each moves the filament to
match (want_inlet, want_hub, want_toolhead). The sensors' callbacks follow the model's crossings.
"""
from __future__ import annotations

import math
from collections.abc import MutableSet
from dataclasses import dataclass, field
from types import SimpleNamespace

from installer.tests.gcode_flow import hardware
from installer.tests.gcode_flow.hardware import NEVER, HarnessGap
from installer.tests.klipper import box_reader
from installer.tests.klipper_fakes import FEED_RESTORE, _FeedDevice

# Every slot motor (config/box.cfg [box_config]): rotation_distance 13.6, 16 microsteps, 200 full steps a turn.
STEP_DIST = 13.6 / (200 * 16)
# The Box MCU's clock, Hz (hardware-and-protocols.md, the Box's 84 MHz).
BOX_CLOCK = 84e6
# The points along a path whose crossing changes what the hardware does: the three sensors, and the extruder's gears.
POINTS = ("inlet", "hub", "toolhead", "gears")
SENSORS = ("inlet", "hub", "toolhead")
# How far short of the hub a slot's tip stops while another slot's filament is at the hub, mm.
MERGE_GAP = 5.
# How far behind a sensor a tip that has to clear it is put, mm.
CLEAR = 1.
# How far behind the hub an unload parks a slot's tip: QIDI's extruder_unload_length_2 and slot_load_length_3, and
# Valve Oil's park_length (vo_box_park_length), mm.
PARK_LENGTH = 260.
# Where an inserted tip ends up, mm past the inlet sensor.
INSERT_TIP = 20.
# How far a slot's filament goes on after the hub sensor changes, at most, mm. QIDI's box_extras looks at the sensor
# every 10 ms and has the endstop read the change 10 ms later.
HOME_OVERSHOOT = 3.
# The longest a homing move waits between looks at the filament, in seconds of the clock.
HOMING_LOOKAHEAD = 1.
# The version the Valve Oil Box firmware reports (firmware/BOX_FIRMWARE.md), and QIDI's own Box firmware's.
VALVE_OIL_FIRMWARE = "02.03.01.21-valve-oil.5"
QIDI_FIRMWARE = "02.03.01.21"
FILAMENT_SENSOR = "filament_switch_sensor filament_switch_sensor"
# The macro every cut on every printer runs to press the cutter (installer/klipper/macros/cold_cut.cfg).
CUTTER_STRIKE = "_VO_CUTTER_STRIKE_MOTION"


@dataclass(frozen=True)
class Path:
    """Where things are along one slot's path, in mm from its inlet sensor toward the toolhead."""

    hub: float = 1000.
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
    gone: set = field(default_factory=set)

    def sees(self, point):
        """Whether the sensor at POINT sees this filament: the tip has reached it and the tail hasn't passed it."""
        return self.sensed[point] and point not in self.gone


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
    may hand it another, and every queue it was on is kept in trapqs. It moves only on the queue it's on, while its
    enable pin is on, and not from an endstop trigger until Klipper's note_homing_end, which also resets its step clock
    on its Box."""

    def __init__(self, box, slot, mcu):
        self.box, self.printer = box, box.printer
        self.name, self.mcu = slot, mcu
        self.oid = mcu.create_oid()
        self.step_dist = STEP_DIST
        self.sk = None
        self._start_on(None)

    def _start_on(self, trapq):
        # mm of filament a step moves, whatever Klipper's rotation distance says.
        self.gearing = self.step_dist
        # [from, step distance] for each time it changed.
        self._step_dists = [[-NEVER, self.step_dist]]
        self.trapq = trapq
        self.trapqs = [trapq] if trapq is not None else []
        # [queue, from, until] for each queue it was on.
        self._queues = [[trapq, -NEVER, NEVER]] if trapq is not None else []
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
        return self.step_dist

    def get_rotation_distance(self):
        return self.step_dist * 200 * 16, 200 * 16

    def set_rotation_distance(self, rotation_dist):
        """Klipper's: steps from here on are for ROTATION_DIST a turn, with the motor's position in mm kept. The gear
        is as it was, so the filament moves by the steps, 13.6 mm a turn."""
        mcu_pos = self.get_mcu_position()
        position = self.get_commanded_position()
        self.step_dist = rotation_dist / (200 * 16)
        self._step_dists.append([self._sent(), self.step_dist])
        self._cmd_offset = position - mcu_pos * self.step_dist

    def units_in_radians(self):
        return False

    def get_trapq(self):
        return self.trapq

    def _sent(self):
        """The time the steps already sent run until."""
        return self.printer.step_generation.calc_step_gen_restart(self.box.reactor.monotonic())

    def set_trapq(self, trapq):
        now = self._sent()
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
        self._cmd_offset = coord[0] - self.travel(self._sent()) / self.gearing * self.step_dist

    def get_commanded_position(self):
        return self.travel(self._sent()) / self.gearing * self.step_dist + self._cmd_offset

    def calc_position_from_coord(self, coord):
        return coord[0]

    def get_mcu_position(self, cmd_pos=None):
        if cmd_pos is None:
            return _round(self.travel(self._sent()) / self.gearing)
        return _round((cmd_pos - self._cmd_offset) / self.step_dist)

    def mcu_to_commanded_position(self, mcu_pos):
        return mcu_pos * self.step_dist + self._cmd_offset

    def get_past_mcu_position(self, print_time):
        return _round(self.travel(print_time) / self.gearing)

    def note_homing_end(self):
        now = self.box.reactor.monotonic()
        if self._halts and self._halts[-1][1] >= NEVER:
            self._halts[-1][1] = now
            # The steps the trigger stopped never run.
            for move in self.trapq.moves if self.trapq is not None else ():
                move.cut_at = min(move.cut_at, max(now, move.start))
        self.resets.append(now)
        self.box.feeds.reset(self.name)

    # What Klipper's v0.14 leaves for callers from before it, as QIDI's box_stepper is
    def generate_steps(self, flush_time):
        pass

    def setup_itersolve(self, alloc_func, *params):
        pass

    def get_dir_inverted(self):
        return False, False

    # The hardware
    def halt(self, when):
        """An endstop trigger stops the motor at WHEN until note_homing_end."""
        if not (self._halts and self._halts[-1][1] >= NEVER):
            self._halts.append([when, NEVER])

    def _enabled(self):
        """[from, until] for each time the motor's enable pin was on, the last of Klipper's and the Box's changes to it
        winning."""
        line = self.printer.lookup_object("stepper_enable").slot_lines.get(self.name)
        changes = (line.events if line is not None else []) + self.mcu.pins.get(self.name, [])
        windows, since = [], None
        for state, when in sorted(changes, key=lambda change: change.order):
            if state == "on" and since is None:
                since = when
            elif state == "off" and since is not None:
                windows.append([since, when])
                since = None
        if since is not None:
            windows.append([since, NEVER])
        return windows

    def travel_between(self, start, end, only=None):
        """mm the motor moved from START to END, positive toward the toolhead; with ONLY, on that move alone."""
        total = 0.
        enabled = self._enabled()
        for trapq, since, until in self._queues:
            lo_q, hi_q = max(start, since), min(end, until)
            if hi_q <= lo_q:
                continue
            for move in trapq.moves if only is None else [m for m in trapq.moves if m is only]:
                lo, hi = max(lo_q, move.start), min(hi_q, move.end, move.cut_at)
                if hi <= lo:
                    continue
                for a, b in _windows(lo, hi, enabled, self._halts):
                    for (since_dist, dist), (until_dist, _) in zip(self._step_dists, self._step_dists[1:] + [[NEVER, 0]]):
                        c, d = max(a, since_dist), min(b, until_dist)
                        if d > c:
                            total += (move.travel(d) - move.travel(c)) * self.gearing / dist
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
                    moved = self.travel_between(move.start, min(move.end, until), move) \
                        if move.end > move.start else 0.
                    found.append(SlotMove(trapq, move.start, move.end, move.distance, move.peak, move.accel,
                                          moved))
        return found


class CurveStepper:
    """The extruder's motor with Valve Oil's SET_PRESSURE_CURVE (klipper/klippy/kinematics/extruder.py): each curve it
    is given is a new object, and `curves` holds the (flows, extras, name) of each, None as one is turned off."""

    def __init__(self, printer, stepper):
        self.stepper, self.curve, self.curves = stepper, None, []
        printer.lookup_object("gcode").register_command("SET_PRESSURE_CURVE", self.cmd_SET_PRESSURE_CURVE)

    def cmd_SET_PRESSURE_CURVE(self, gcmd):
        if not gcmd.get_int("ENABLE", 1):
            self.curve = None
        else:
            flows, extras = ([float(value) for value in gcmd.get(name).split(",")] for name in ("FLOW", "EXTRA"))
            self.curve = (flows, extras, gcmd.get("NAME", ""))
        self.curves.append(self.curve)


class ExtruderMotor(SlotStepper):
    """Klipper's MCU_stepper of the extruder, on the extruder's motion queue, whose moves are the toolhead's
    (BoxHardware._extruded), until a Valve Oil module hands it another. It counts as on throughout."""

    def __init__(self, box, extruder):
        self.box, self.printer = box, box.printer
        self.name, self.mcu = extruder.get_name(), box.mcus[-1]
        self.step_dist, self.sk = .0025, "extruder-sk"
        self._start_on(extruder.get_trapq())

    def _enabled(self):
        return [[-NEVER, NEVER]]


class Endstop:
    """Klipper's MCU_endstop for a Box sensor: `sensor` is inlet, hub, or toolhead, and for an inlet `slot` its slot.
    It reads 0 with filament at the sensor, as every Box sensor does: QIDI's own homes toward filament wait for
    Klipper's untriggered state (harness, 2026-12-21, box_stepper.so's do_home on all four builds). A homing move ends
    when it reads `triggered`, stopping every motor added to it at that moment; home_wait resets each motor's step
    clock. homes records each home as (start, triggered, trigger time or None). It is also QIDI's BoxEndstop, whose
    get_endstops() gives Klipper's (MCU_endstop, name) pairs.

    The hub's and the toolhead's aren't wired to their sensors. They read a pin the host drives, 0 from Klipper's start,
    and box_extras' b_endstop_timer and e_endstop_timer copy the sensor to it while they run, which QIDI's flows start
    before a home and stop after it."""

    def __init__(self, box, mcu, name, sensor, slot=None):
        self.box, self.mcu, self.name, self.sensor, self.slot = box, mcu, name, sensor, slot
        self.pin = 0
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

    def get_endstops(self):
        return [(self, self.name)]

    def endstop_sync_reset(self):
        # Klipper sends it only to the main MCU's endstops.
        pass

    def home_start(self, print_time, sample_time, sample_count, rest_time, triggered=True):
        reactor = self.box.reactor
        completion = reactor.completion()
        self._homing = {"triggered": bool(triggered), "completion": completion, "start": print_time,
                        "trigger_time": None}
        if self.box.homing_fault(self) is not None:
            # A fault: the Box MCU stops answering, and Klipper ends the home with its motors stopped.
            self._trigger(max(print_time, reactor.monotonic()))
        elif print_time > reactor.monotonic():
            # The MCU first reads the pin at PRINT_TIME.
            homing = self._homing
            reactor.register_callback(lambda eventtime: self._first_read(homing, eventtime), print_time)
        else:
            self._first_read(self._homing, reactor.monotonic())
        reactor.update_timer(self.box.ticker, reactor.NOW)
        return completion

    def _first_read(self, homing, when):
        if homing is self._homing and self.homing and self.query_endstop(when) == int(homing["triggered"]):
            self._trigger(when)

    def home_wait(self, home_end_time):
        homing, reactor = self._homing, self.box.reactor
        if homing is None:
            raise HarnessGap("home_wait() on %s without home_start()" % (self.name,))
        fault = self.box.homing_fault(self)
        if fault is not None:
            homing["trigger_time"] = None
        elif homing["trigger_time"] is None and reactor.monotonic() < home_end_time:
            homing["completion"].wait(home_end_time)
        if homing["trigger_time"] is None:
            homing["completion"].complete(False)
        self._homing = None
        self.homes.append((homing["start"], homing["triggered"], homing["trigger_time"]))
        for stepper in self.steppers:
            stepper.note_homing_end()
        if fault is not None:
            raise self.box.printer.command_error(fault)
        return homing["trigger_time"] or 0.

    def query_endstop(self, print_time):
        return int(not self.box.detects(self.sensor, self.slot)) if self.sensor == "inlet" else self.pin

    def drive(self, value, when):
        """The pin of the hub's or the toolhead's endstop changes at WHEN."""
        self.pin = value
        if self.homing and when >= self._homing["start"] and value == int(self._homing["triggered"]):
            self._trigger(when)

    # The hardware
    @property
    def homing(self):
        return self._homing is not None and self._homing["trigger_time"] is None

    def note(self, state, when):
        """The sensor changes to detecting filament (STATE true) or not at WHEN."""
        if self.sensor == "inlet":
            self.drive(int(not state), when)

    def _trigger(self, when):
        self._homing["trigger_time"] = when
        for stepper in self.steppers:
            stepper.halt(when)
        self._homing["completion"].complete(False)


class _Command:
    """A command looked up on an MCU: send() hands it to the board, and a query's send() returns its answer."""

    def __init__(self, mcu, msgformat):
        self.mcu = mcu
        self.name, *fields = msgformat.split()
        self.fields = [item.split("=")[0] for item in fields]

    def send(self, data=(), minclock=0, reqclock=0):
        return self.mcu.receive(self.name, dict(zip(self.fields, data)))

    send_wait_ack = send


# Box firmware 02.03.01.21's auto-feed commands, from its data dictionary.
# How far the extruder pulls a slot's filament before the buffer asks, mm: the Max 4's and Plus 5's asked about every
# 20 mm (flow records, 2026-12-31).
BUFFER_HOLDS = 20.
FEED_COMMANDS = ("mcb_config", "mcb_config_stepper", "mcb_query", "mcb_auto_start", "mcb_auto_abort", "set_limit_a")


class Pin:
    """An output, PWM, or ADC pin Klipper set up on a board, which keeps what it was last set to."""

    def __init__(self, mcu, params, on_change=None):
        self.mcu, self.invert, self.on_change = mcu, params["invert"], on_change
        self.value = 0.

    def get_mcu(self):
        return self.mcu

    def setup_max_duration(self, max_duration):
        pass

    def setup_cycle_time(self, cycle_time, hardware_pwm=False):
        pass

    def setup_start_value(self, start_value, shutdown_value):
        self.value = start_value

    def set_digital(self, print_time, value):
        self.value = value
        if self.on_change is not None:
            self.on_change(int(bool(value) != bool(self.invert)), print_time)

    def set_pwm(self, print_time, value, cycle_time=None):
        self.value = value


class Board:
    """A board as Klipper's MCU: its name, firmware version, oids, clock, pins, memory, and the commands sent to it.
    memory holds the words debug_read reads, by address."""

    def __init__(self, printer, name, version=None):
        self.printer, self.name, self.version = printer, name, version
        self.memory: dict[int, int] = {}
        self.reactor = printer.get_reactor()
        self.sent: list[McuCommand] = []
        self.config_cmds: list[str] = []
        self._next_oid = 0
        self._config_callbacks: list = []
        self._responses: dict = {}

    def get_name(self):
        return self.name

    def get_printer(self):
        return self.printer

    def get_status(self, eventtime=None):
        return {} if self.version is None else {"mcu_version": self.version}

    def create_oid(self):
        self._next_oid += 1
        return self._next_oid - 1

    def alloc_command_queue(self):
        return 1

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

    def get_query_slot(self, oid):
        return 0

    def min_schedule_time(self):
        return .1

    def max_nominal_duration(self):
        return 3.

    def get_enumerations(self):
        return {"spi_bus": {"spi1": 0}, "i2c_bus": {"i2c3": 0}}

    def get_constants(self):
        return {}

    def is_fileoutput(self):
        return False

    def lookup_command(self, msgformat, cq=None):
        return _Command(self, msgformat)

    try_lookup_command = lookup_command

    def lookup_query_command(self, msgformat, respformat, oid=None, cq=None, is_async=False):
        return _Command(self, msgformat)

    def register_response(self, callback, name, oid=None):
        self._responses[(name, oid)] = callback

    def setup_pin(self, pin_type, pin_params):
        return Pin(self, pin_params)

    # The board
    def connect(self):
        for callback in self._config_callbacks:
            callback()

    def receive(self, name, params):
        if name == "debug_read":
            return {"val": self.memory.get(params["addr"], 0)}
        self.sent.append(McuCommand(self.name, name, dict(params), self.reactor.monotonic(),
                                    tuple(getattr(self.printer, "stack", ()))))


class BoxMcu(Board):
    """One USB Box's MCU: its sensors' endstops, its tag readers on its serial link, and its auto-feed, which runs
    QIDI's and Valve Oil's commands as on the Valve Oil Box firmware (klipper_fakes' model of the Box's feed device). The
    Box answers with MCB_STATE when a feed starts, MCB_DONE (with limit_state, the buffer signal it ended on) when one ends, and
    MCB_ABORT when an aborted one has stopped, to whatever register_response registered for them.

    pins has the changes auto-feed itself makes to each slot's enable pin, as _EnableLine.events: on when a feed starts,
    and off when auto-feed is armed, when a feed ends or an aborted one has stopped, and on every abort. It switches the
    slot it was last armed on, and doesn't tell Klipper."""

    def __init__(self, box, name, version=VALVE_OIL_FIRMWARE):
        super().__init__(box.printer, name, version)
        self.box = box
        # The link carries only the readers' messages.
        self._serial = box_reader.Link(self.reactor, "valve-oil" in version)
        self._serial.readers = SimpleNamespace(get=lambda oid: box.card_reader)
        self.printer.step_generation.serial.attach(self._serial)
        self.feed = None
        self.pins: dict[str, list] = {}
        self._armed_slot = None
        self._timer = None

    def add_config_cmd(self, cmd, is_init=False, on_restart=False):
        super().add_config_cmd(cmd, is_init, on_restart)
        if cmd.startswith("mcb_config "):
            self._attach_feed(_FeedDevice(self.box.feeds, int(cmd.split("oid=")[1].split()[0])))

    def setup_pin(self, pin_type, pin_params):
        pin = "%s:%s" % (self.name, pin_params["pin"])
        if pin_type == "endstop":
            return self.box.endstop(self, pin)
        driven = self.box.shared_endstop(pin)
        return Pin(self, pin_params, None if driven is None else lambda value, when: self.box.reactor.register_callback(
            lambda eventtime: driven.drive(value, eventtime), when))

    # Klipper's own query commands, which QIDI's tag reader reads with, on the readers' link
    def get_mcu(self):
        return self

    def get_serial(self):
        return self._serial

    def lookup_query_command(self, msgformat, respformat, oid=None, cq=None, is_async=False):
        if msgformat.startswith("fm17550"):
            return box_reader.box_sensor.mcu.CommandQueryWrapper(self, msgformat, respformat, oid, cq, is_async)
        return super().lookup_query_command(msgformat, respformat, oid, cq, is_async)

    # The Box
    def receive(self, name, params):
        super().receive(name, params)
        if name not in FEED_COMMANDS:
            raise HarnessGap("the Box MCU's %s isn't modelled" % (name,))
        if name in ("mcb_config", "mcb_query"):
            return None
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
        return None

    def _stop_feed(self):
        """The Valve Oil Box firmware's mcb_stop_feed (rearm.c): a feed stepping, in its last 10 ms, or aborting stops,
        its slot's step clock goes back, and auto-feed is idle."""
        feed = self.feed
        feed.advance()
        if feed.state in (2, 3, 5):
            feed.autofeed.offsets[feed.slot] = feed.saved
            feed.state, feed.due = 0, None
            self._switch("off")

    def _switch(self, state, when=None):
        """Auto-feed switches the enable pin of the slot it was last armed on."""
        if self._armed_slot is not None:
            self.pins.setdefault(self._armed_slot, []).append(
                hardware.PinChange(state, self.box.reactor.monotonic() if when is None else when))

    def _attach_feed(self, feed):
        """Run FEED, klipper_fakes' feed device, on its own time, and answer as it changes."""
        self.feed = feed
        reactor = self.box.reactor
        self._timer = reactor.register_timer(self._firmware)
        start_feed, arm, abort, configure = feed._feed, feed.arm, feed.abort, feed.configure

        def run_feed(when):
            before = feed.state
            start_feed(when)
            if feed.state == 2 and before != 2:
                self._switch("on", when)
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
                    self._switch("off", when)
                    if feed.state == 3:
                        feed.state = 1
                        self._respond("MCB_DONE", {"oid": feed.oid, "limit_state": feed.limit}, when)
                    else:
                        feed.state = 0
                        self._respond("MCB_ABORT", {"oid": feed.oid}, when)
                    feed._feed(when)
            self._schedule()

        def run_arm():
            advance()
            self._armed_slot = feed.slot
            self._switch("off")
            arm()
            self._schedule()

        def run_abort():
            abort()
            self._switch("off")
            self._schedule()

        def run_configure(slot):
            configure(slot)
            self._schedule()
        feed._feed, feed.advance = run_feed, advance
        feed.arm, feed.abort, feed.configure = run_arm, run_abort, run_configure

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


class Feeds:
    """What every Box's auto-feed has done: how many feeds began, and how far each slot's step clock on its Box is
    ahead of Klipper's, in seconds."""

    def __init__(self, reactor):
        self.reactor, self.offsets, self.feeds = reactor, {}, 0

    def reset(self, slot):
        """Klipper's note_homing_end for a slot's stepper."""
        self.offsets[slot] = 0.


class LoadCell(hardware.LoadCellEndstop):
    """[probe_air]'s load cell. It responds while the extruder pushes filament whose tip is respond_after mm or more past
    the toolhead sensor, by default at the nozzle, or never with respond_after None. A response adds response_mv
    to the unloaded reading. The size or sign of a real response isn't recorded.

    On an uninstalled printer QIDI's own Box modules read it. Their get_probe_mv sends query_cs1237_end_cmd [oid, 0, 0]
    and reads {"data": ...}, the reading's signed 24-bit count, little-endian, in the first three of four bytes, at
    2.5 / 128 / (2^23 - 1) V a count (harness, 2026-12-22, box_extras.so on the Max 4 build). queries counts the
    reads."""

    def __init__(self, box):
        self.box = box
        self.respond_after = Path().nozzle - Path().toolhead
        # QIDI's check drops a reading 1 mV or more off its baseline.
        self.response_mv = .5
        self._sensor_helper = self.query_cs1237_end_cmd = self
        self.queries = 0

    def send(self, data=(), minclock=0, reqclock=0):
        # Klipper raises IndexError for a command with a parameter missing (msgproto.py MessageFormat.encode).
        if list(data) != [self.oid, 0, 0]:
            raise HarnessGap("query_cs1237_end_cmd sent %r, not [oid, reg 0, read_len 0]" % (data,))
        return {"oid": self.oid, "data": (self.read_counts() % (1 << 24)).to_bytes(4, "little")}

    @property
    def baseline_mv(self):
        return self.UNLOADED_COUNTS * self.MV_PER_COUNT

    def responding(self, eventtime=None):
        box = self.box
        eventtime = box.reactor.monotonic() if eventtime is None else eventtime
        if self.respond_after is None or not box.extruding(eventtime):
            return False
        return any(f.tip >= box.path(slot).toolhead + self.respond_after for slot, f in box.filaments.items()) \
            or box.external is not None and box.external >= self.respond_after

    def reading(self, eventtime=None):
        """What it reads, mV."""
        return self.baseline_mv + (self.response_mv if self.responding(eventtime) else 0.)

    def read_counts(self):
        self.queries += 1
        return int(round(self.reading() / self.MV_PER_COUNT))


class Inlets(MutableSet):
    """vendor.inlets, the slots whose inlet sensor sees filament, read from the model. add and discard put filament
    into an inlet or take it out (BoxHardware.want_inlet). A slot no configured Box has is kept here instead."""

    def __init__(self, box, slots=()):
        self.box = box
        self.unplaced = set(slots)

    def __contains__(self, slot):
        if slot in self.box.steppers:
            return self.box.detects("inlet", slot)
        return slot in self.unplaced

    def __iter__(self):
        return iter(sorted({slot for slot in self.box.steppers if self.box.detects("inlet", slot)} | self.unplaced))

    def __len__(self):
        return sum(1 for _ in self)

    def add(self, slot):
        if slot in self.box.steppers:
            self.box.want_inlet(slot, True)
            self.box.settle()
        else:
            self.unplaced.add(slot)

    def discard(self, slot):
        if slot in self.box.steppers:
            self.box.want_inlet(slot, False)
            self.box.settle()
        else:
            self.unplaced.discard(slot)

    def __repr__(self):
        return "Inlets(%r)" % (set(self),)


class BoxHardware:
    """The Box hardware of one printer, which QIDI's modules drive (qidi.Vendor.hardware).

    For a test:
    - place(slot, tip, jam=, held=) puts a slot's filament tip at a point along its path (a Path attribute name, such
      as "hub", or mm from the inlet sensor) without any sensor callback running; insert(slot) pushes filament into
      the inlet as an operator does and remove(slot) pulls it out, each pressing the inlet sensor's button.
    - paths[slot] = Path(...) sets one slot's path, and default_path every other slot's.
    - The buffer switch asks for filament each BUFFER_HOLDS mm the extruder pulls of a slot's filament, until the Box
      has pushed, as a working one does. set_buffer(asking=True) has it ask, and set_buffer(asking=False) stop
      asking, and it then only does as told, as it does once buffer_by_hand is set.
    - card_reader = Reader(...) (installer/tests/klipper/box_reader.py) is every reader. The one here at first has no tag.
    - load_cell.respond_after sets how far past the toolhead sensor the load cell responds, or None for never.
    - place_external(tip) puts the external spool's filament tip TIP mm past the toolhead sensor, or takes it away with
      None. The extruder moves it while the toolhead sensor sees it, from 0 mm on. Slots'
      filament and the external spool's share the toolhead sensor.
    - external_through_hub(present) has the external spool's filament pushed into the Box hub, or pulled out of it.
    - steppers[slot].moves, sent through commands(name), and each Endstop's homes read back what was done.
    """

    def __init__(self, printer, vendor, config):
        self.printer, self.vendor = printer, vendor
        self.reactor = printer.get_reactor()
        self.feeds = Feeds(self.reactor)
        self.mcus: list[BoxMcu] = []
        self.steppers: dict[str, SlotStepper] = {}
        self.inlets: dict[str, Endstop] = {}
        self.hub = self.toolhead = None
        self.default_path = Path()
        self.paths: dict[str, Path] = {}
        self.filaments: dict[str, Filament] = {}
        self.external = None
        self.external_in_hub = False
        self.card_reader = box_reader.Reader()
        # Whether a spool that ran out left its tail in the toolhead, past the sensor.
        self.tail = False
        self.extruder = None
        self.load_cell = LoadCell(self)
        self.buffer_asks = self.buffer_by_hand = False
        # mm the extruder has pulled out of the buffer since it was full, and how many pushes there had been when it
        # asked.
        self._drawn, self._asked_at = 0., 0
        self._read_pins(config)
        printer.step_generation.on_move = self._moving
        # Keeps the clock from passing a homing move's trigger while something waits for the move to end.
        self.ticker = self.reactor.register_timer(self._tick)
        self.reactor.listeners.append(self._clock_moved)
        printer.register_event_handler("klippy:connect", self._connect)

    # The boards, which QIDI's modules set up
    def _read_pins(self, config):
        """Which of the Box boards' pins is which sensor, from box.cfg."""
        def pin(section, option):
            value = config.getsection(section).get(option, None, note_valid=False) if config.has_section(section) else None
            return value.strip().lstrip("^~!").strip() if value else None
        self.inlet_pins = {}
        for section in config.get_prefix_sections("box_config "):
            index = int(section.get_name().split()[-1][3:])
            for number in range(4):
                self.inlet_pins["slot%d" % (index * 4 + number,)] = pin(section.get_name(), "runout_pin_%d" % (number,))
        self.hub_button = pin("box_extras", "b_button_pin")
        self.buffer_pin = pin("box_autofeed", "limit_pin") or pin("box_extras", "buffer_pin")
        self._shared = {pin("box_extras", "b_endstop_pin"): "hub", pin("box_extras", "e_endstop_pin"): "toolhead"}

    def _moving(self, trapq, start):
        """Klipper switches on each motor on TRAPQ for the first step of a move, unless it has it on already."""
        lines = self.printer.lookup_object("stepper_enable").slot_lines
        for slot, stepper in self.steppers.items():
            if stepper.trapq is trapq:
                lines[slot].motor_enable(start)

    def add_box(self, name, version=VALVE_OIL_FIRMWARE):
        mcu = BoxMcu(self, name, version)
        self.mcus.append(mcu)
        return mcu

    def add_slot(self, slot, mcu):
        stepper = self.steppers[slot] = SlotStepper(self, slot, mcu)
        self.vendor.inlets.unplaced.discard(slot)
        self.place_setup(slot)
        return stepper

    def shared_endstop(self, pin):
        """The hub's or the toolhead's endstop, by its pin, which every slot's motor stops on; None for another pin."""
        sensor = self._shared.get(pin)
        return getattr(self, sensor) if sensor is not None else None

    def endstop(self, mcu, pin):
        """The endstop QIDI's modules set up on a Box pin."""
        sensor = self._shared.get(pin)
        if sensor is not None:
            if getattr(self, sensor) is None:
                setattr(self, sensor, Endstop(self, mcu, "b_endstop" if sensor == "hub" else "e_endstop", sensor))
            return getattr(self, sensor)
        slot = next((slot for slot, inlet in self.inlet_pins.items() if inlet == pin), None)
        if slot is None:
            raise HarnessGap("an endstop on %s, which box.cfg gives no Box sensor" % (pin,))
        self.inlets[slot] = Endstop(self, mcu, "r_endstop", "inlet", slot)
        return self.inlets[slot]

    def _connect(self):
        probe = self.printer.lookup_object("probe_air", None)
        if probe is not None:
            probe.mcu_probe = self.load_cell
        if self.mcus:
            extruder = self.printer.lookup_object("extruder")
            self.extruder = ExtruderMotor(self, extruder)
            extruder.extruder_stepper = CurveStepper(self.printer, self.extruder)
        self.place_parked()
        handlers = self.printer.lookup_object("gcode").ready_gcode_handlers
        strike = handlers.get(CUTTER_STRIKE)
        if strike is not None:
            def cutting(params):
                toolhead = self.printer.lookup_object("toolhead")
                queued = len(toolhead.moves)
                strike(params)
                self._schedule_cut(toolhead.moves[queued:])
            dict.__setitem__(handlers, CUTTER_STRIKE, cutting)

    def _schedule_cut(self, moves):
        """The cutter cuts at the end of the strike's press, before its pull back: the first retraction it queued."""
        if not moves:
            return
        when = next((move.print_time - move.duration for move in moves if move.extrude < 0), moves[-1].print_time)
        self.reactor.register_callback(lambda eventtime: self.cut(), when)

    def cut(self):
        """The cutter cuts the filament through the toolhead: each tip past the cutter ends at it, the rest dropped."""
        for slot, filament in self.filaments.items():
            cutter = self.path(slot).cutter
            if filament.tip > cutter:
                self._set_tip(slot, cutter)
        cutter = self.default_path.cutter - self.default_path.toolhead
        if self.external is not None and self.external > cutter:
            self.external = cutter

    # For a test
    def path(self, slot):
        return self.paths.get(slot, self.default_path)

    def place(self, slot, tip, jam=None, held=None, found=True):
        """Put SLOT's filament tip at TIP (a Path point's name or mm from the inlet sensor), or take it away with None.
        With FOUND the printer was found so, and QIDI's modules have what its sensors read, with no callback run now.
        Without, each sensor's button sees it change."""
        if slot not in self.steppers:
            raise HarnessGap("no Box slot %s" % (slot,))
        before = self._snapshot()
        if tip is None:
            self.filaments.pop(slot, None)
        else:
            self.filaments[slot] = Filament(slot, 0., jam, held)
            self._set_tip(slot, tip)
        self._noted(before, found)
        if found:
            self.vendor.found(slot)
        sensor = self.printer.lookup_object(FILAMENT_SENSOR, None)
        if sensor is not None:
            sensor.runout_helper.filament_present = self.detects("toolhead")
        return self.filaments.get(slot)

    def external_through_hub(self, present):
        """The external spool's filament is in the Box hub, where an operator pushed it, or is pulled out of it."""
        self.external_in_hub = present
        self.vendor.press_hub()

    def place_external(self, tip):
        """Put the external spool's filament tip TIP mm past the toolhead sensor, or take it away with None; no sensor
        callback runs."""
        self.external = None if tip is None else float(tip)
        sensor = self.printer.lookup_object(FILAMENT_SENSOR, None)
        if sensor is not None:
            sensor.runout_helper.filament_present = self.detects("toolhead")

    # Where the tests' own state changes put the filament
    def place_setup(self, slot):
        """Place SLOT's filament as BoxSetup has the printer found, when its motor is configured."""
        setup = self.vendor.setup
        at_inlet, at_hub = slot in setup.inlet_slots(), setup.hub_slot() == slot
        if at_hub:
            filament = self.place(slot, "hub")
            if not at_inlet:
                filament.gone.add("inlet")
        elif at_inlet:
            length = setup.inlet_ends.get(slot, INSERT_TIP)
            if length is None:
                self.place(slot, INSERT_TIP, held=0.)
            else:
                if length >= self.default_path.hub - MERGE_GAP:
                    base = self.default_path
                    self.paths[slot] = Path(hub=length + base.hub, hub_to_toolhead=base.hub_to_toolhead,
                                            drive=base.drive)
                self.place(slot, float(length))

    def place_parked(self):
        """Slots saved 1 sit parked the park length behind the hub (klippy:connect, once saved variables are read)."""
        variables = self.vendor.variables()
        for slot, filament in list(self.filaments.items()):
            if variables.get(slot) == 1 and not filament.sensed["hub"] and slot not in self.vendor.setup.inlet_ends:
                self.park(slot)

    def park(self, slot):
        """SLOT's filament run to the hub and parked the park length behind it, as QIDI's slot_load leaves it."""
        if slot in self.filaments:
            before = self._snapshot()
            self._set_tip(slot, self.path(slot).hub - self.park_length())
            self._noted(before)

    def homing_fault(self, endstop):
        """BoxSetup.unload_error, Klipper's "Error during homing <endstop>: <error>", fails a home on that endstop
        with the error until the test clears vendor.unload_error."""
        error = self.vendor.unload_error
        prefix = "Error during homing %s: " % (endstop.name,)
        if error and error.startswith(prefix):
            return error[len(prefix):]
        return None

    def park_length(self):
        return float(self.vendor.variables().get("vo_box_park_length", PARK_LENGTH))

    def occupant(self, point):
        """The slot whose filament the sensor at POINT (hub or toolhead) sees, or None."""
        return next((slot for slot, filament in self.filaments.items() if filament.sees(point)), None)

    def want_inlet(self, slot, present):
        """Filament is put into SLOT's inlet (at INSERT_TIP), or taken out. A spool that runs out with its filament
        past the hub leaves its tail behind instead."""
        filament = self.filaments.get(slot)
        if present and filament is not None and filament.sees("inlet") \
                or not present and (filament is None or not filament.sees("inlet")):
            return
        before = self._snapshot()
        if present:
            if filament is not None and "inlet" in filament.gone:
                # A new spool behind filament that ran out: what is left of the old one stays in the toolhead.
                if filament.sees("toolhead") and self.external is None:
                    self.external = filament.tip - self.path(slot).toolhead
                filament = None
            if filament is None:
                self.filaments[slot] = Filament(slot, 0.)
                self._set_tip(slot, INSERT_TIP)
            else:
                self._set_tip(slot, max(filament.tip, INSERT_TIP))
        elif filament.tip >= self.path(slot).hub:
            filament.gone.add("inlet")
        else:
            self.filaments.pop(slot)
        self._noted(before)

    def want_hub(self, slot):
        """SLOT's filament is at the hub, or with None no filament is. Filament leaving it is parked behind it, as an
        unload leaves it, or its tail passes it if its spool ran out. The toolhead sensor keeps seeing what it saw."""
        current = self.occupant("hub")
        if slot == current:
            return
        before = self._snapshot()
        if current is not None:
            filament = self.filaments[current]
            if "inlet" in filament.gone:
                filament.gone.add("hub")
            else:
                self._set_tip(current, self.path(current).hub - self.park_length())
        if slot is not None:
            filament = self.filaments.get(slot)
            if filament is None:
                filament = self.filaments[slot] = Filament(slot, 0.)
                filament.gone.add("inlet")
            filament.gone.discard("hub")
            self._set_tip(slot, max(filament.tip, self.path(slot).hub))
        if before[("toolhead", None)] and not self.detects("toolhead"):
            # The piece the toolhead sensor still sees, as QIDI's cut leaves it.
            self.external = 0.
        self._noted(before)

    def want_toolhead(self, present):
        """Filament is at the toolhead sensor, the hub's taken on to the nozzle (or a piece from no slot), or none is:
        filament there is pulled back just behind it, or its tail passes it if its spool ran out."""
        if not self.steppers or present == self.detects("toolhead"):
            return
        before = self._snapshot()
        if present:
            slot = self.occupant("hub")
            if slot is None:
                self.external = self.default_path.nozzle - self.default_path.toolhead
            else:
                filament = self.filaments[slot]
                filament.gone.discard("toolhead")
                self._set_tip(slot, max(filament.tip, self.path(slot).nozzle))
        else:
            self.tail = self.tail or self.external is not None
            self.external = None
            ran_out = []
            for slot, filament in self.filaments.items():
                if filament.sees("toolhead"):
                    if "inlet" in filament.gone:
                        # Its tail passes the toolhead sensor: the piece left is purged out of the nozzle.
                        ran_out.append(slot)
                    else:
                        self._set_tip(slot, self.path(slot).toolhead - CLEAR)
            for slot in ran_out:
                self.filaments.pop(slot)
                self.tail = True
        self._noted(before)

    def _set_tip(self, slot, tip):
        filament, path = self.filaments[slot], self.path(slot)
        filament.tip = path.at(tip) if isinstance(tip, str) else float(tip)
        filament.sensed = {point: filament.tip >= path.at(point) for point in POINTS}
        filament.gone = {point for point in filament.gone if filament.sensed[point]}
        self._pushed_through(slot)

    def _pushed_through(self, slot):
        """Filament that reaches the nozzle has pushed out the tail an earlier spool left."""
        if self.tail and self.filaments[slot].tip >= self.path(slot).nozzle:
            self.tail = False

    def _snapshot(self):
        states = {(sensor, None): self.detects(sensor) for sensor in ("hub", "toolhead")}
        states.update({("inlet", slot): self.detects("inlet", slot) for slot in self.inlets})
        return states

    def _noted(self, before, found=False):
        """Endstops see what a placement changed, and unless the printer was FOUND so, the inlets' buttons do."""
        now = self.reactor.monotonic()
        for (sensor, slot), state in before.items():
            after = self.detects(sensor, slot)
            if after != state:
                endstop = self.inlets.get(slot) if sensor == "inlet" else getattr(self, sensor)
                if endstop is not None:
                    endstop.note(after, now)
                if sensor == "inlet" and not found:
                    self.reactor.register_callback(
                        lambda eventtime, slot=slot, after=after: self.vendor.press_inlet(slot, after), now)

    # For a test
    def insert(self, slot, tip=INSERT_TIP, jam=None):
        """An operator pushes filament into SLOT's inlet, its tip TIP mm past the inlet sensor, to snag at JAM."""
        self.place(slot, tip, jam, found=False)
        self.settle()

    def remove(self, slot):
        """An operator pulls SLOT's filament out of its inlet."""
        self.vendor.pull(slot)
        self.filaments.pop(slot, None)
        self.settle()

    def set_buffer(self, *, asking):
        """The buffer switch asks for filament, or stops asking."""
        if self.buffer_pin is None:
            raise HarnessGap("box.cfg lists no [box_autofeed], whose limit_pin is the buffer switch")
        self.buffer_by_hand = True
        self._press_buffer(asking)
        self.settle()

    def _press_buffer(self, asking):
        self.buffer_asks = asking
        hardware.press_button(self.printer, self.buffer_pin, self.level(self.buffer_pin), self.reactor.monotonic())

    def _draw_buffer(self, now, step_to):
        """The extruder pulls a slot's filament out of the buffer, which asks until the Box has pushed. Filament it
        doesn't grip, which the load cell never responds to, stays where it is."""
        if self.buffer_by_hand or self.buffer_pin is None or self.load_cell.respond_after is None:
            return
        slot = next((slot for slot, filament in self.filaments.items() if filament.sensed["gears"]), None)
        if slot is None or self.geared(slot):
            self._drawn = 0.
        else:
            self._drawn = max(0., self._drawn + self._extruded(now, step_to))
        asks = self._drawn >= BUFFER_HOLDS
        if asks and self.buffer_asks and self.feeds.feeds > self._asked_at:
            asks, self._drawn = False, 0.
        if asks != self.buffer_asks:
            self.buffer_asks, self._asked_at = asks, self.feeds.feeds
            self.reactor.register_callback(
                lambda eventtime: None if self.buffer_by_hand else self._press_buffer(asks), step_to)

    def level(self, pin):
        """What a Box sensor's button pin reads: high with no filament at the inlet or the hub, and high while the buffer
        asks for filament, which QIDI's box_autofeed reads inverted."""
        if pin == self.buffer_pin:
            return int(self.buffer_asks)
        if pin == self.hub_button:
            return int(not self.detects("hub"))
        return int(not self.detects("inlet", next(slot for slot, inlet in self.inlet_pins.items() if inlet == pin)))

    def report_buttons(self):
        """Each Box MCU reports its buttons as soon as it's configured. Klipper takes each as 0 until then, so only
        those that read 1 run their callbacks."""
        now = self.reactor.monotonic()
        buttons = self.printer.lookup_object("buttons")
        for pin in [self.hub_button, *self.inlet_pins.values(), self.buffer_pin]:
            for mcu in buttons.mcu_buttons.values():
                if pin in mcu.pins and self.level(pin) ^ (pin in buttons.inverted):
                    buttons.press(pin, self.level(pin), now)
        self.vendor._hub_pressed = self.detects("hub")

    def commands(self, name=None):
        """Every command sent to a Box MCU, in order, or those named NAME."""
        sent = sorted((command for mcu in self.mcus for command in mcu.sent), key=lambda command: command.time)
        return [command for command in sent if name is None or command.name == name]

    def detects(self, sensor, slot=None):
        """Whether the sensor sees filament: inlet (of SLOT), hub, or toolhead."""
        if sensor == "inlet":
            if slot in self.steppers:
                return slot in self.filaments and self.filaments[slot].sees("inlet")
            return slot in self.vendor.inlets
        if self.steppers or self.external is not None:
            return any(f.sees(sensor) for f in self.filaments.values()) \
                or sensor == "toolhead" and self.external is not None and self.external >= 0. \
                or sensor == "hub" and self.external_in_hub
        if sensor == "hub":
            return self.vendor.hub_slot is not None
        return self.vendor.toolhead_detects()

    def toolhead_empty(self, until):
        """Whether the toolhead has no filament and none is on its way to reach it by UNTIL, so the extruder turns
        on nothing. A tail a spool left past the sensor is filament. Without a Box the model can't tell."""
        if not self.steppers or self.tail or self.external is not None and self.external >= 0.:
            return False
        now = self.reactor.monotonic()
        for slot, filament in self.filaments.items():
            if filament.sensed["toolhead"]:
                return False
            coming = max(0., self.steppers[slot].travel_between(now, until))
            if self.geared(slot):
                coming += max(0., self._extruded(now, until))
            if filament.tip + coming >= self.path(slot).toolhead:
                return False
        return True

    def unpowered(self):
        """The slots Klipper has switched on whose motor the Box has switched off, which Klipper wouldn't switch on for
        their next move."""
        now = self.reactor.monotonic()
        lines = self.printer.lookup_object("stepper_enable").slot_lines
        return [slot for slot, stepper in self.steppers.items() if lines[slot].enabled
                and not any(start <= now + lines[slot].DELAY and now < end for start, end in stepper._enabled())]

    def extruding(self, eventtime):
        """Whether the extruder is pushing filament forward at EVENTTIME."""
        for move in reversed(self.printer.lookup_object("toolhead").moves):
            if move.print_time <= eventtime:
                return False
            if move.extrude > 0 and move.print_time - move.duration <= eventtime:
                return True
        return False

    def settle(self):
        if self.reactor.at_top_level():
            self.reactor.advance(self.reactor.monotonic())

    # How the filament moves
    def _clock_moved(self, now, step_to):
        if self.filaments:
            self._run(now, step_to, commit=True)
            self._draw_buffer(now, step_to)
        if self.external is not None:
            self._move_external(now, step_to)

    def _move_external(self, now, step_to):
        """The extruder moves the external spool's filament while the toolhead sensor sees it, a pull taking it out
        past the sensor; the sensor sees it leave or come back as a slot's."""
        if self.external < 0.:
            return
        before = self.detects("toolhead")
        self.external += self._extruded(now, step_to)
        after = self.detects("toolhead")
        if after != before:
            if self.toolhead is not None:
                self.toolhead.note(after, step_to)
            self.reactor.register_callback(lambda eventtime: self.printer.report_filament_detected(after), step_to)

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
        if self.extruder is not None:
            total += self.extruder.travel_between(start, end)
        return total

    def geared(self, slot):
        """Whether the extruder drives SLOT's motor, which is on its motion queue."""
        extruder = self.printer.lookup_object("extruder")
        return self.steppers[slot].trapq is extruder.get_trapq()

    def _driver(self, slot, tip, sensed):
        """What moves SLOT's tip now: a function of (start, end) giving mm, or None."""
        if sensed["gears"]:
            return self._extruded
        if self.geared(slot):
            enabled = self.steppers[slot]._enabled()
            return lambda start, end: sum(self._extruded(a, b) for a, b in _windows(start, end, enabled, ()))
        # Filament whose spool ran out has its tail past the inlet, out of the slot motor's drive gear.
        if tip > self.path(slot).drive and "inlet" not in self.filaments[slot].gone:
            return self.steppers[slot].travel_between
        return None

    def _bounds(self, slot, tip, sensed):
        path, filament = self.path(slot), self.filaments[slot]
        lo = -math.inf if sensed[slot]["gears"] else path.drive
        hi = math.inf if self.geared(slot) or sensed[slot]["gears"] else path.gears
        if filament.held is not None:
            lo = max(lo, filament.held)
        if self.vendor.caught and sensed[slot]["toolhead"] and "toolhead" not in filament.gone:
            lo = max(lo, path.toolhead + CLEAR)
        if filament.jam is not None:
            hi = min(hi, filament.jam)
        if not sensed[slot]["hub"] and any(s["hub"] and "hub" not in self.filaments[other].gone
                                           for other, s in sensed.items() if other != slot):
            hi = min(hi, path.hub - MERGE_GAP)
        return min(lo, tip), max(hi, tip)

    def _boundaries(self, start, end):
        times = [end]
        for slot in self.filaments:
            times.extend(self.steppers[slot].boundaries(start, end))
        if self.extruder is not None:
            times.extend(self.extruder.boundaries(start, end))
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
                    # Against what the point last saw rather than where the tip was: a tip another slot's crossing
                    # stopped a hair past a point still crosses it.
                    if moved > 0 and not sensed[slot][point] and x <= reach \
                            or moved < 0 and sensed[slot][point] and reach < x:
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
            before = self.detects(point) if point in ("hub", "toolhead") else None
            silent = point in self.filaments[slot].gone
            tips[slot] = x
            sensed[slot][point] = not sensed[slot][point]
            self._keep(tips, sensed)
            if not silent:
                self._crossed(slot, point, before, when)
        if commit:
            self._keep(tips, sensed)
        return None

    def _keep(self, tips, sensed):
        for slot, filament in self.filaments.items():
            if slot in tips:
                filament.tip, filament.sensed = tips[slot], sensed[slot]
                # Pulled back behind a sensor its tail had passed, the filament is behind it whole.
                filament.gone = {point for point in filament.gone if filament.sensed[point]}
                self._pushed_through(slot)

    def _crossed(self, slot, point, before, when):
        """SLOT's tip reached or left POINT at WHEN: endstops see it at once, and the sensors' callbacks run from the
        reactor, as Klipper runs button callbacks."""
        vendor, reactor = self.vendor, self.reactor
        if point == "inlet":
            state = self.filaments[slot].sensed["inlet"]
            self.inlets[slot].note(state, when)
            reactor.register_callback(lambda eventtime: vendor.press_inlet(slot, state), when)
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
            reactor.register_callback(lambda eventtime: vendor.press_hub(), when)
        else:
            reactor.register_callback(lambda eventtime: self.printer.report_filament_detected(state), when)


class Rs485Box:
    """QIDI's RS-485 Box on its USB adapter, as pyserial's Serial opens it for Klipper. No such Box has been seen
    on a printer. The frames, command numbers, and answers are what box485_multicolor.so sends and accepts (harness,
    2026-12-31; openspec/observations/qidi-box/rs485-stack.md): a Box answers discovery with its chip ID and the address
    it is given, and acknowledges the rest. Its status and temperatures aren't simulated, so QIDI's software takes
    it for offline now and then. With answers=False the adapter is some other device's, which stays silent. KIND is what
    the device says it is, a buffer or a rack rather than a Box."""

    PORT = "/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0"
    CHIP_ID = bytes(range(0xB0, 0xBC))
    GET_UUID, UUID_ACK, SET_ADDRESS, ADDRESS_ACK, ACK = 1, 2, 3, 4, 16
    MULTICOLOR, BUFFER, RACK = 1, 2, 3

    def __init__(self, *, answers=True, kind=MULTICOLOR):
        self.answers = answers
        self.kind = kind
        self.plugged = True
        # Each port the software tried to open, and the frames it sent.
        self.opened: list[str] = []
        self.sent: list[bytes] = []
        self.incoming = bytearray()

    def open(self, port=None, *args, **kwargs):
        """pyserial's Serial(port, baud, ...)."""
        import serial

        self.opened.append(port)
        if port != self.PORT or not self.plugged:
            raise serial.SerialException("could not open port %s" % (port,))
        return self

    @staticmethod
    def frame(address, command, payload=b""):
        """AA 55, address, command, payload length, payload, and a CRC-16/ARC of it all, big-endian."""
        body = b"\xaa\x55" + bytes([address, command, len(payload)]) + payload
        crc = 0
        for byte in body:
            crc ^= byte
            for _ in range(8):
                crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
        return body + crc.to_bytes(2, "big")

    def _connected(self):
        import serial

        if not self.plugged:
            raise serial.SerialException("device disconnected")

    @property
    def in_waiting(self):
        self._connected()
        return len(self.incoming)

    def read(self, size=1):
        self._connected()
        data = bytes(self.incoming[:size])
        del self.incoming[:size]
        return data

    def write(self, data):
        self._connected()
        address, command, payload = data[2], data[3], bytes(data[5:-2])
        self.sent.append(bytes(data))
        if self.answers and command == self.GET_UUID:
            self.incoming += self.frame(0, self.UUID_ACK, self.CHIP_ID + bytes([self.kind]))
        elif self.answers and command == self.SET_ADDRESS:
            self.incoming += self.frame(payload[-1], self.ADDRESS_ACK, payload)
        elif self.answers and address:
            self.incoming += self.frame(address, self.ACK, bytes([command, 0]))
        return len(data)

    def reset_input_buffer(self):
        self.incoming.clear()

    def reset_output_buffer(self):
        pass

    def flush(self):
        pass

    def close(self):
        pass
