"""vo_phase_correction (installer/klipper/extras/phase_correction.py), X/Y step timing correction on Valve Oil's
Klipper.

The correction shifts every step of a motor by an amount that depends on the motor's electrical angle. A wrong angle
shifts steps the wrong way, a shifted homing or probing move homes to the wrong place, and a measurement that leaves
the printer's calibration area can hit the Plus 5's rear frame behind Y320. Upstream's plugin also refused the Plus 5's
X motor, whose driver rests half a microstep off the grid, and kept every sample in Klipper's process. These tests run
the module on a fake CoreXY printer with Trinamic drivers whose microstep counters follow the steps, a fake step filter
with the C helper's calls, and a scripted vo-services phase-correction, and check what moves, what the step filters
carry, what each capture holds, and what the printer is left with."""
from __future__ import annotations

import contextlib
import json
import math
import os
import struct
import types
import unittest
from pathlib import Path
from unittest import mock

from installer.tests.helpers import REPO_ROOT, temp_path
from installer.tests.klipper import closed_loop_drivers
from installer.tests.klipper.closed_loop_drivers import Bus, Driver as ClDriver, frame as cl_frame
from installer.tests.klipper_fakes import CommandError, Reactor, load_extra
from installer.tests.printer_geometry import REAR_LIMITS

phase_correction = load_extra("phase_correction")

SAMPLE_RATE = 400.
STEP_DIST = 39. / 200. / 32.  # the Plus 5's X/Y: 0.00609375 mm, 128 phases, 0.78 mm electrical period
PERIOD = 128 * STEP_DIST
Q = 1024 / 128  # counter counts per microstep
AXIS_MIN, AXIS_MAX = (-7., -5., 0.), (326., 340., 300.)
AREA = (10., 10., 316., 310.)


class GCmd:
    error = CommandError

    def __init__(self, **params):
        self.params = {k: str(v) for k, v in params.items()}
        self.messages = []

    def get(self, name, default=None):
        return self.params.get(name, default)

    def _number(self, kind, name, default, minval=None, maxval=None, above=None):
        value = kind(self.params[name]) if name in self.params else default
        if value is not None and (minval is not None and value < minval or above is not None and value <= above
                                  or maxval is not None and value > maxval):
            raise CommandError("Error on '%s': out of range" % name)
        return value

    def get_float(self, name, default=None, **kw):
        return self._number(float, name, default, **kw)

    def get_int(self, name, default=None, **kw):
        return self._number(int, name, default, **kw)

    def respond_info(self, msg):
        self.messages.append(msg)


# --------------------------------------------------------------------------------------------- the step filter
class PhaseShift:
    """chelper's struct phase_shift: what was pushed to it."""

    def __init__(self):
        self.harmonics, self.tables, self.params, self.mute = [], {}, None, 0


class Lib:
    """chelper's phase_shift_* calls, logged on the printer's event list."""

    def __init__(self, printer):
        self.printer = printer

    def phase_shift_alloc(self):
        return PhaseShift()

    def phase_shift_free(self, ps):
        pass

    def phase_shift_set_mute(self, ps, mute):
        ps.mute = mute
        self.printer.events.append(("mute", mute))

    def phase_shift_set_params(self, ps, *params):
        ps.params = params
        self.printer.events.append(("params",))

    def phase_shift_set_harmonics(self, ps, nh, h):
        ps.harmonics = list(h[:nh])
        ps.tables = {}
        return 0

    def phase_shift_set_table(self, ps, d, slot, n, v, mag, pha):
        ps.tables[(d, ps.harmonics[slot])] = list(zip(v[:n], mag[:n], pha[:n]))
        return 0


class FFI:
    NULL = None

    def new(self, ctype, init=None):
        return [0] if init is None else list(init)

    def gc(self, ptr, free):
        return ptr


# ------------------------------------------------------------------------------------------- motors and drivers
class Mcu:
    def __init__(self):
        self.bytes_write = 1000

    def get_name(self):
        return "mcu"

    def get_status(self, eventtime=None):
        return {"mcu_version": "02.01.01.110"}

    def stats(self, eventtime):
        return False, "mcu: mcu_awake=0.001 bytes_write=%d bytes_read=10" % self.bytes_write


class Stepper:
    """Valve Oil's MCU_stepper: the CoreXY motor position from the toolhead's, an MCU position offset, and the step
    filter calls."""

    def __init__(self, printer, name, coord, inverted=False, offset=1.2345):
        self.printer, self.name, self.coord, self.inverted, self.offset = printer, name, coord, inverted, offset
        self.filter, self.max_error = None, None
        self.mcu = printer.mcu

    def get_name(self):
        return self.name

    def get_mcu(self):
        return self.mcu

    def get_step_dist(self):
        return STEP_DIST

    def get_dir_inverted(self):
        return self.inverted, self.inverted

    def calc_position_from_coord(self, coord):
        return self.coord(coord)

    def get_commanded_position(self):
        return self.coord(self.printer.toolhead.position)

    def mcu_to_commanded_position(self, mcu_pos):
        return mcu_pos * STEP_DIST - self.offset

    def get_mcu_position(self):
        return int(round((self.get_commanded_position() + self.offset) / STEP_DIST))

    def set_position_filter(self, ps):
        self.printer.toolhead.flush_step_generation()
        self.filter = ps
        self.printer.events.append(("filter", self.name, ps is not None))

    def set_max_error(self, seconds=None):
        self.max_error = seconds


FIELD_REGISTERS = {"mscnt": "MSCNT", "mres": "CHOPCONF", "toff": "CHOPCONF", "tbl": "CHOPCONF", "intpol": "CHOPCONF",
                   "en_pwm_mode": "GCONF", "irun": "IHOLD_IRUN", "globalscaler": "GLOBALSCALER"}


class Fields:
    def __init__(self):
        self.values = {"mres": 3, "toff": 3, "tbl": 2, "intpol": 1, "en_pwm_mode": 0, "irun": 31,
                       "globalscaler": 0}

    def lookup_register(self, name, default=None):
        return FIELD_REGISTERS.get(name, default)

    def get_field(self, name, reg_value=None, reg_name=None):
        if name == "mscnt":
            return reg_value
        return self.values[name]


class Driver:
    """A TMC2240 whose microstep counter follows its steps from where it rests: half a microstep off the grid, as
    the Plus 5's do (MSCNT 4 mod 8). slip moves it against the steps, as a driver that missed steps would be."""

    def __init__(self, printer, stepper):
        self.printer, self.stepper = printer, stepper
        self.fields = Fields()
        self.rest, self.slip = 4, 0
        self.unreadable = False
        # As the Plus 5's at times are where an endstop stopped the motor: a microstep off at this MCU position until it moves.
        self.off_at = None
        self.run_current = 1.07
        self.mcu_tmc = types.SimpleNamespace(get_register=self._register)

    def counter(self, mcu_pos):
        sign = 1 if self.stepper.inverted else -1
        return (self.rest + self.slip + sign * Q * mcu_pos) % 1024

    def _register(self, name):
        assert name == "MSCNT"
        if self.unreadable:
            raise CommandError("Unable to read tmc uart 'stepper_x' register MSCNT")
        self.printer.events.append(("read", self.stepper.name))
        mcu_pos = self.stepper.get_mcu_position()
        off = Q if mcu_pos == self.off_at else 0
        return int((self.counter(mcu_pos) + off) % 1024)

    def get_status(self, eventtime=None):
        return {"run_current": self.run_current}

    def get_phase_offset(self):
        return None, 128


class ClosedLoop:
    """Valve Oil's closed_loop x|y, as far as phase correction asks it."""

    def __init__(self, bus, driver):
        self.bus, self.driver, self.set_up = bus, driver, True

    def is_set_up(self):
        return self.set_up

    def write_current(self, current, stored=False):
        """The run current's frame, for SET_OPERATING_CURRENT or, stored, as setup's first try sends it."""
        self.bus.send_command(self.driver.addr, cl_frame(self.driver.addr, 0x83, *divmod(current, 256),
                                                         *(() if stored else (0,))))

    def finish_setup(self, stored=True):
        self.write_current(1500, stored)
        self.set_up = True


# --------------------------------------------------------------------------------------------- the toolhead
class ToolHead:
    """Print time advances with each move and dwell. Records each move with the acceleration it ran at and the
    step filters on while it ran."""

    def __init__(self, printer):
        self.printer = printer
        self.print_time = 10.
        self.position = [162., 162., 10., 0.]
        self.moves = []
        self.max_velocity, self.max_accel = 600., 20000.
        self.minimum_cruise_ratio, self.square_corner_velocity = .5, 8.
        self.homed_axes = "xyz"
        self.fail_after = None
        self.busy = False
        self.kin = types.SimpleNamespace(get_steppers=lambda: printer.steppers)

    def get_kinematics(self):
        return self.kin

    def get_status(self, eventtime):
        return {"max_velocity": self.max_velocity, "max_accel": self.max_accel,
                "minimum_cruise_ratio": self.minimum_cruise_ratio,
                "square_corner_velocity": self.square_corner_velocity, "homed_axes": self.homed_axes,
                "axis_minimum": AXIS_MIN + (0.,), "axis_maximum": AXIS_MAX + (0.,)}

    def check_busy(self, eventtime):
        return self.print_time, self.print_time + (-1. if self.busy else 1.), True

    def get_position(self):
        return list(self.position)

    def get_last_move_time(self):
        return self.print_time

    def move(self, newpos, speed):
        if self.fail_after is not None and len(self.moves) >= self.fail_after:
            raise CommandError("Move out of range")
        self.printer.chip.deliver(self.print_time)
        distance = math.dist(newpos[:3], self.position[:3])
        start = self.print_time
        self.print_time += max(distance / max(speed, 1.), .001)
        self.position = list(newpos)
        filters = {s.name: types.SimpleNamespace(harmonics=list(s.filter.harmonics), tables=dict(s.filter.tables),
                                                 params=s.filter.params, mute=s.filter.mute)
                   for s in self.printer.steppers if getattr(s, "filter", None) is not None}
        self.moves.append(types.SimpleNamespace(end=tuple(newpos), speed=speed, accel=self.max_accel, start=start,
                                                filters=filters))
        self.printer.events.append(("move",))
        if self.printer.on_move is not None:
            self.printer.on_move(self.moves[-1])

    def manual_move(self, coord, speed):
        self.move([c if c is not None else p for c, p in zip(coord, self.position)] + self.position[len(coord):],
                  speed)

    def dwell(self, delay):
        self.print_time += delay

    def wait_moves(self):
        self.printer.chip.deliver(self.print_time)

    def flush_step_generation(self):
        self.printer.events.append(("flush",))


class Chip:
    """An accelerometer streaming SAMPLE_RATE samples a second of print time, in batches."""

    def __init__(self, printer):
        self.printer = printer
        self.clients = []
        self.next_time = None
        self.batch_bulk = types.SimpleNamespace(add_client=self._add_client)

    def _add_client(self, callback):
        self.clients.append(callback)
        if self.next_time is None:
            self.next_time = self.printer.toolhead.print_time

    def start_internal_client(self):
        raise AssertionError("the bulk helper is used")

    @property
    def running(self):
        return bool(self.clients)

    def deliver(self, until):
        if not self.running or self.next_time is None:
            return
        data = []
        while self.next_time <= until:
            t = self.next_time
            data.append((t, 1000. * math.sin(t * 2 * math.pi * 40.), 0., 9800.))
            self.next_time += 1. / SAMPLE_RATE
        if data:
            for callback in list(self.clients):
                if not callback({"data": data}):
                    self.clients.remove(callback)
        if not self.running:
            self.next_time = None


class TestReactor(Reactor):
    mutex = staticmethod(contextlib.nullcontext)

    def __init__(self, printer):
        super().__init__()
        self.printer = printer
        self.on_pause = self._advance

    def unregister_timer(self, timer):
        self.timers.remove(timer)

    def _advance(self, waketime):
        self.now = max(self.now, waketime)
        self.printer.chip.deliver(self.printer.toolhead.print_time + .5)
        if self.printer.cl is not None:
            self.printer.cl.run_due()


# ---------------------------------------------------------------------------------- vo-services phase-correction
def parse_capture(path):
    raw = Path(path).read_bytes()
    offset, header, samples, ended = 0, None, [], False
    while offset < len(raw):
        end = raw.index(b"\n", offset)
        record = json.loads(raw[offset:end])
        offset = end + 1
        if header is None:
            header = record
        elif record.get("end"):
            ended = True
            header["params"] = record.get("params", header["params"])
        else:
            size = record["n"] * 32
            values = struct.unpack("<%dd" % (record["n"] * 4), raw[offset:offset + size])
            offset += size
            samples.extend(values[i:i + 4] for i in range(0, len(values), 4))
    return header, samples, ended


def stroke(setup, run, motor="stepper_x", speed=39., direction=1, tables=None, accel=2000., length=30.):
    """A run action as the analysis writes it: a stroke of the motor through the centre."""
    u = next(m for m in setup["motors"] if m["name"] == motor)["u"]
    norm = math.hypot(u[0], u[1])
    cx, cy = setup["center"]
    half = direction * length / 2.
    ramp = speed / accel
    return {"action": "run", "run": run, "motor": motor, "speed": speed, "dir": direction, "kind": "probe",
            "arm": None, "start": [cx - u[0] * half, cy - u[1] * half], "end": [cx + u[0] * half, cy + u[1] * half],
            "toolhead_speed": speed * norm, "accel": accel * norm, "cruise": [ramp, ramp + length / speed - ramp],
            "settle": [.1, .1, .05], "tables": tables, "progress": {"done": run - 1, "total": 4},
            "messages": ["run %d" % run]}


def profile_options(printer_id):
    """The [vo_phase_correction] options in a printer's printer_profile.cfg."""
    options, section = {}, None
    for line in (REPO_ROOT / "installer/klipper/printers" / printer_id / "printer_profile.cfg").read_text(
            encoding="utf-8").splitlines():
        if line.startswith("["):
            section = line.strip()
        elif section == "[vo_phase_correction]" and ":" in line and not line.startswith("#"):
            name, value = line.split(":", 1)
            options[name.strip()] = value.strip()
    return options


def script(*steps):
    """A plan answering with each step's action in turn; a step is a function of the setup."""
    def plan(setup):
        for step in steps:
            yield step(setup)
    return plan


def table(mag=.01, pha=.5):
    return {"pos": {"1": [[0., mag, pha]], "2": [], "4": []}, "neg": {"1": [[0., mag, pha]], "2": [], "4": []}}


def profile(fingerprints, steppers=("stepper_x", "stepper_y")):
    return {"version": 2, "plugin": "phase_correction", "saved": "2026-12-08 01:24:11", "harmonics": [1, 2, 4],
            "steppers": {name: {"fingerprint": fingerprints[name], "model": "table",
                                "tables": {"pos": {"1": [[20., .004, -2.4], [60., .006, -2.2]], "4": [[20., .002, 1.]]},
                                           "neg": {"1": [[20., .003, -2.5]]}}}
                         for name in steppers}}


def done(setup, write_profile=True):
    results = Path(setup["results_dir"])
    report = results / ("calibration-%s.json" % setup["session"])
    report.write_text("{}", encoding="utf-8")
    path = None
    if write_profile:
        path = results / "profile.json"
        path.write_text(json.dumps(profile({m["name"]: m["fingerprint"] for m in setup["motors"]})),
                        encoding="utf-8")
    return {"action": "done", "profile": str(path) if path else None, "report": str(report),
            "accepted": [m["name"] for m in setup["motors"]], "kept": [], "summary": ["stepper_x: -89 %"],
            "messages": [], "progress": {"done": 4, "total": 4}}


class Process:
    """vo-services phase-correction start|next: the printer's plan answers, one action a call."""

    def __init__(self, printer, argv, stdout, stderr, **kw):
        assert argv[:2] == ["/fake/vo-services", "phase-correction"]
        self.returncode = None
        self.polls = 0
        printer.analyses.append(argv[2:])
        if argv[2] == "start":
            printer.setup = json.loads((Path(argv[3]) / "setup.json").read_text(encoding="utf-8"))
            printer.session_dirs.append(argv[3])
            printer.plan_steps = printer.plan(printer.setup)
            action = next(printer.plan_steps)
        else:
            capture = parse_capture(argv[4])
            printer.captures.append(capture)
            os.remove(argv[4])
            action = printer.plan_steps.send(capture)
        if action == "crash":
            stderr.write(b"progress\nstate.json is unreadable\n")
            self.code = 1
        else:
            stdout.write(json.dumps(action).encode() + b"\n")
            self.code = 0

    def poll(self):
        self.polls += 1
        if self.polls < 3:
            return None
        self.returncode = self.code
        return self.returncode

    def kill(self):
        self.returncode = -9

    def wait(self):
        return self.returncode


class CucBoard:
    """The Smart 5 mainboard's memory of its X and Y motors, as debug_read answers it. Each motor's count follows its
    steps, negated on an inverted dir pin."""
    bases = {"stepper_x": 0x200021dc, "stepper_y": 0x200020a8}

    def __init__(self, printer):
        self.printer = printer
        self.current = {"stepper_x": 1.6, "stepper_y": 1.6}
        self.scale = 8
        self.slip = 0
        self.lookup = 0x2e51

    def send(self, args):
        order, addr = args
        assert order == 2
        for stepper in (self.printer.x, self.printer.y):
            offset = addr - self.bases[stepper.name]
            if 0 <= offset < 0x134:
                count = stepper.get_mcu_position() * (-1 if stepper.inverted else 1) + self.slip
                words = {0x28: count & 0xffffffff, 0x2c: self.scale, 0x30: 0x20000044, 0x34: 0x20001044,
                         0x3c: int.from_bytes(struct.pack("<f", self.current[stepper.name]), "little"),
                         0x11c: self.lookup}
                return {"val": words[offset]}
        raise AssertionError(hex(addr))


# ------------------------------------------------------------------------------------------------ the printer
class Config:
    error = CommandError

    def __init__(self, printer, options):
        self.printer, self.options = printer, options

    def get_printer(self):
        return self.printer

    def get_name(self):
        return "vo_phase_correction"

    def get(self, name, default=None):
        return self.options.get(name, default)

    def getfloat(self, name, default=None, **kw):
        return float(self.options[name]) if name in self.options else default


class EnableLine:
    def __init__(self):
        self.callbacks = []
        self.on = True
        self.driver = None    # a closed-loop driver

    def register_state_callback(self, callback):
        self.callbacks.append(callback)

    def is_motor_enabled(self):
        return self.on

    def set(self, on, print_time=0.):
        if on == self.on:
            return
        self.on = on
        if self.driver is not None:
            self.driver.enable(on)
        for callback in self.callbacks:
            callback(print_time, on)


class Printer:
    def __init__(self, *, drivers=True, saved=None, options=None, profile_for=None,
                 closed_loop=False, cuc=False, prepare=None):
        self.config_dir = temp_path("vo-phase-correction-")
        self.events = []
        self.cl = None
        self.on_move = None
        self.mcu = Mcu()
        self.reactor = TestReactor(self)
        self.toolhead = ToolHead(self)
        self.chip = Chip(self)
        self.steppers = [Stepper(self, "stepper_x", lambda c: c[0] + c[1]),
                         Stepper(self, "stepper_y", lambda c: c[0] - c[1], inverted=True, offset=-.5),
                         Stepper(self, "stepper_z", lambda c: c[2])]
        self.x, self.y = self.steppers[0], self.steppers[1]
        self.drivers = {s.name: Driver(self, s) for s in self.steppers[:2]}
        self.input_shaper = types.SimpleNamespace(enabled=True)
        self.input_shaper.disable_shaping = lambda: setattr(self.input_shaper, "enabled", False)
        self.input_shaper.enable_shaping = lambda: setattr(self.input_shaper, "enabled", True)
        self.print_state = "standby"
        self.variables = dict(saved or {})
        self.scripts, self.console, self.commands, self.handlers, self.endpoints = [], [], {}, {}, {}
        self.enable_lines = {name: EnableLine() for name in ("stepper_x", "stepper_y")}
        self.analyses, self.captures, self.session_dirs = [], [], []
        self.setup = None
        self.plan = script(lambda setup: {"action": "fail", "message": "no plan"})
        self.gcode = types.SimpleNamespace(
            register_command=self._register, run_script_from_command=self._script,
            respond_info=self.console.append, get_mutex=contextlib.nullcontext)
        self.objects = {
            "toolhead": self.toolhead, "gcode": self.gcode, "input_shaper": self.input_shaper,
            "lis2dw": self.chip,
            "configfile": types.SimpleNamespace(status_raw_config={"printer": {"kinematics": "corexy"}}),
            "webhooks": types.SimpleNamespace(register_endpoint=self.endpoints.__setitem__),
            "save_variables": types.SimpleNamespace(allVariables=self.variables),
            "print_stats": type("PrintStats", (), {"state": property(lambda stats: self.print_state)})(),
            "idle_timeout": types.SimpleNamespace(get_status=lambda e: {"state": "Idle"}),
            "stepper_enable": types.SimpleNamespace(lookup_enable=self.enable_lines.__getitem__),
            "resonance_tester": types.SimpleNamespace(accel_chip_names=[("xy", "lis2dw")],
                                                      probe_points=[(162., 162., 10.)]),
        }
        if drivers and not closed_loop and not cuc:
            for name, driver in self.drivers.items():
                self.objects["tmc2240 " + name] = driver
        self.cl_drivers = {}
        if closed_loop:
            # The Max 4, with QIDI closed-loop X/Y drivers.
            drivers = {axis: ClDriver(axis) for axis in "xy"}
            self.cl = self.objects["cl_interface"] = Bus(self, self.reactor, drivers)
            for stepper in (self.x, self.y):
                axis = stepper.name[-1]
                driver = self.cl_drivers[stepper.name] = drivers[axis]
                self.cl.register_driver(self.bus_config, driver.addr, axis)
                driver.steps = stepper.get_mcu_position
                self.objects["closed_loop " + axis] = ClosedLoop(self.cl, driver)
                self.enable_lines[stepper.name].driver = driver
                driver.enable(True)
        if cuc:
            # The Smart 5, whose mainboard drives the coils itself.
            self.cuc = CucBoard(self)
            self.mcu.lookup_query_command = lambda msg, response: self.cuc
            self.x._step_pin, self.y._step_pin = "GPIO2.23", "GPIO4.25"
            self.objects["cuc x"] = self.objects["cuc y"] = object()
        if prepare is not None:
            prepare(self)
        if profile_for is not None:
            results = self.config_dir / "vo_phase_correction"
            results.mkdir()
            (results / "profile.json").write_text(json.dumps(profile(profile_for(self))), encoding="utf-8")
        self.command_error = CommandError
        self.module = phase_correction.PhaseCorrection(Config(self, dict({
            "analyzer": "/fake/vo-services", "session_folder": str(self.config_dir / "sessions"),
            "calibration_center": "162, 162", "calibration_area": "10, 10, 316, 310"}, **(options or {}))))
        self.module.popen = lambda argv, **kw: Process(self, argv, **kw)
        self.module._get_ffi = lambda: (FFI(), Lib(self))
        self.handlers["klippy:connect"]()
        self.handlers["klippy:ready"]()
        self.settle()

    def settle(self):
        """Run the reactor's due timers and its callbacks, such as the reads queued until the G-code running now
        ends."""
        for _ in range(100):
            due = [t for t in self.reactor.timers if t.waketime <= self.reactor.now]
            if not due and not self.reactor.callbacks:
                return
            for timer in due:
                timer.waketime = timer.callback(self.reactor.now)
            while self.reactor.callbacks:
                self.reactor.callbacks.pop(0)(self.reactor.now)
        raise AssertionError("the reactor never settled")

    def fingerprints(self):
        return {s.name: phase_correction.TmcAngle(s, self.drivers[s.name], "tmc2240").fingerprint()
                for s in (self.x, self.y)}

    def _register(self, name, handler, desc=None):
        self.commands[name] = handler

    def _script(self, script):
        self.scripts.append(script)
        words = script.split()
        if words[0] == "SET_VELOCITY_LIMIT":
            for word in words[1:]:
                key, value = word.split("=")
                attr = {"VELOCITY": "max_velocity", "ACCEL": "max_accel", "MINIMUM_CRUISE_RATIO":
                        "minimum_cruise_ratio", "SQUARE_CORNER_VELOCITY": "square_corner_velocity"}[key]
                setattr(self.toolhead, attr, float(value))
        elif words[0] == "SAVE_VARIABLE":
            params = dict(word.split("=") for word in words[1:])
            self.variables[params["VARIABLE"]] = int(params["VALUE"])

    def add_object(self, name, obj):
        assert name not in self.objects
        self.objects[name] = obj

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def lookup_objects(self, module=None):
        return [(name, obj) for name, obj in self.objects.items()
                if module is None or name == module or name.startswith(module + " ")]

    def get_reactor(self):
        return self.reactor

    def get_start_args(self):
        return {"config_file": str(self.config_dir / "printer.cfg"), "software_version": "v0.14.0-valve-oil"}

    def register_event_handler(self, event, callback):
        assert event not in self.handlers, event
        self.handlers[event] = callback

    def send_event(self, event, *args):
        self.handlers[event](*args)

    def is_shutdown(self):
        return False

    def cl_frames(self, since=0):
        """The frames sent to the closed-loop drivers, from the since-th on."""
        return [data for _, data in self.cl.sent[since:]]

    def run(self, command, **params):
        gcmd = GCmd(**params)
        self.commands[command if command.startswith("VO_") else "VO_PHASE_CORRECTION_%s" % command](gcmd)
        return gcmd

    def home(self):
        """A home of X and Y: Klipper's homing events around each motor's position sync."""
        self.handlers["homing:homing_move_begin"](None)
        for stepper in (self.x, self.y):
            self.handlers["stepper:sync_mcu_position"](stepper)
        self.handlers["homing:homing_move_end"](None)

    def tick(self):
        """The 5 s idle timer."""
        self.reactor.now += 5.
        if self.cl is not None:
            self.cl.run_due()
        for timer in list(self.reactor.timers):
            if timer.waketime <= self.reactor.now:
                timer.waketime = timer.callback(self.reactor.now)

    def status(self):
        return self.module.get_status(self.reactor.now)

    def why(self):
        return {name: motor["why"] for name, motor in self.status()["motors"].items()}


def homing_move(*steppers):
    """Klipper's HomingMove on one endstop that stops STEPPERS, as the homing events see it."""
    endstop = types.SimpleNamespace(get_steppers=lambda: list(steppers))
    return types.SimpleNamespace(get_mcu_endstops=lambda: [endstop])


def calibrated(printer):
    """A profile calibrated with the printer's driver setup as it is."""
    return printer.fingerprints()


def cuc_calibrated(printer, current=1.6):
    return {s.name: {"step_dist": round(STEP_DIST, 9), "dir_inverted": s.inverted, "phases": 128,
                     "driver": "qidi-cuc", "firmware": "02.01.01.110", "run_current": current, "microsteps": 32}
            for s in (printer.x, printer.y)}


def filter_angle(ps, pos):
    """The electrical angle the step filter uses at filter position pos."""
    origin, angle0, k = ps.params[:3]
    return angle0 + k * (pos - origin)


def same_angle(a, b):
    return abs((a - b + math.pi) % (2 * math.pi) - math.pi) < 1e-9


class PhaseCorrectionTest(unittest.TestCase):
    def assert_restored(self, printer):
        head = printer.toolhead
        self.assertEqual((head.max_velocity, head.max_accel, head.minimum_cruise_ratio, head.square_corner_velocity),
                         (600., 20000., .5, 8.))
        self.assertTrue(printer.input_shaper.enabled)
        self.assertFalse(printer.chip.running)
        self.assertIsNone(printer.status()["phase"])
        for folder in printer.session_dirs:
            self.assertFalse(os.path.exists(folder))

    def assert_inside_area(self, printer):
        for move in printer.toolhead.moves:
            x, y = move.end[:2]
            self.assertTrue(AREA[0] <= x <= AREA[2] and AREA[1] <= y <= AREA[3], move.end)

    def test_calibration_measures_saves_and_switches_on(self) -> None:
        printer = Printer()
        self.assertEqual(printer.why(), {"stepper_x": "not calibrated", "stepper_y": "not calibrated"})

        def plan(setup):
            capture = yield stroke(setup, 1, tables=None)
            capture = yield stroke(setup, 2, motor="stepper_x", direction=-1, tables={"stepper_x": table()})
            capture = yield stroke(setup, 3, motor="stepper_y", speed=19.5, tables={"stepper_y": table(.02, -1.)})
            yield done(setup)
        printer.plan = plan
        gcmd = printer.run("CALIBRATE")

        setup = printer.setup
        self.assertEqual((setup["format"], setup["version"], setup["mode"]), ("vo-phase-correction-setup", 1,
                                                                              "calibrate"))
        self.assertEqual(setup["results_dir"], str(printer.config_dir / "vo_phase_correction"))
        self.assertEqual([m["name"] for m in setup["motors"]], ["stepper_x", "stepper_y"])
        self.assertAlmostEqual(setup["motors"][0]["period_mm"], .78)
        for motor, u in zip(setup["motors"], ([.5, .5, 0.], [.5, -.5, 0.])):
            for got, want in zip(motor["u"], u):
                self.assertAlmostEqual(got, want)
        self.assertEqual(setup["motors"][0]["fingerprint"]["driver"], "tmc2240")
        self.assertEqual(setup["motors"][0]["fingerprint"]["run_current"], 1.07)
        self.assertEqual([m["previous"] for m in setup["motors"]], [False, False])
        self.assertEqual(setup["area"], {"min": [10., 10.], "max": [316., 310.]})
        self.assertEqual((setup["center"], setup["margin"], setup["max_speed"], setup["accel"]),
                         ([162., 162.], 10., 250., 4000.))
        self.assertAlmostEqual(setup["accel_rate"], SAMPLE_RATE, places=6)
        self.assertEqual(setup["harmonics"], [1, 2, 4])

        self.assertEqual([a[0] for a in printer.analyses], ["start", "next", "next", "next"])
        motors = {"stepper_x": printer.x, "stepper_y": printer.y}
        for run, (header, samples, ended) in enumerate(printer.captures, 1):
            params = header["params"]
            self.assertEqual((header["format"], header["version"], params["run"]),
                             ("vo-phase-correction-capture", 1, run))
            self.assertTrue(ended)
            # Samples from the settle before the stroke to the settle after it, none kept in Klipper.
            self.assertTrue(samples)
            moves = printer.toolhead.moves
            stroke_move = [m for m in moves if m.speed not in (150., 10.)][run - 1]
            self.assertAlmostEqual(samples[0][0], stroke_move.start - .1, delta=1. / SAMPLE_RATE)
            ramp = params["speed"] / 2000.
            cruise = (stroke_move.start + ramp, stroke_move.start + 30. / params["speed"])
            for got, want in zip(params["cruise"], cruise):
                self.assertAlmostEqual(got, want)
            # The angle is the driver's own counter, half a microstep off the grid included, carried along the
            # commanded trajectory to the cruise's start.
            stepper = motors[params["motor"]]
            driver = printer.drivers[params["motor"]]
            start_xy = moves[moves.index(stroke_move) - 1].end[:2]
            at_cruise = stepper.coord(list(start_xy) + [10.]) + stepper.offset \
                + params["dir"] * params["speed"] * ramp / 2.
            sign = 1 if stepper.inverted else -1
            expected = 2 * math.pi * (driver.rest + sign * Q * at_cruise / STEP_DIST) / 1024.
            self.assertTrue(same_angle(params["angle0"], expected), (params["angle0"], expected))
            self.assertAlmostEqual(params["angle_rate"], sign * params["dir"] * 2 * math.pi * params["speed"] / .78)
            self.assertEqual(params["tx_bytes"], 0)
        # Each run's tables on its motor's filter while it ran, and no filter on the others.
        strokes = [m for m in printer.toolhead.moves if m.speed not in (150., 10.)]
        self.assertEqual([sorted(m.filters) for m in strokes], [[], ["stepper_x"], ["stepper_y"]])
        ps = strokes[1].filters["stepper_x"]
        self.assertEqual(ps.harmonics, [1, 2, 4])
        self.assertEqual(ps.tables[(1, 1)], [(0., .01 / (2 * math.pi / PERIOD), .5)])
        self.assertEqual(ps.tables[(0, 2)], [])
        # Strokes at the stroke's own acceleration, with input shaping off; every move inside the area.
        self.assertAlmostEqual(strokes[0].accel, 2000. * math.sqrt(.5), places=2)
        self.assert_inside_area(printer)

        # The new profile is in use, switched on and saved as on.
        self.assertEqual(printer.variables["vo_phase_correction"], 1)
        self.assertTrue(printer.status()["enabled"])
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})
        self.assertIsNotNone(printer.x.filter)
        self.assertEqual(printer.x.max_error, .000002)
        self.assertIn(("filter", "stepper_x", True), printer.events)
        self.assertEqual(printer.status()["last_report"],
                         "vo_phase_correction/calibration-%s.json" % setup["session"])
        self.assertIn("stepper_x: -89 %", gcmd.messages)
        self.assert_restored(printer)

    def test_refused_before_any_motion(self) -> None:
        def homed_xy(printer):
            printer.toolhead.homed_axes = "xy"

        def stopped_home(printer):
            # The Q2 sets made-up X, Y and Z positions before it homes, and Klipper counts them as homed.
            printer.objects["gcode_macro _vo_printer"] = types.SimpleNamespace(
                variables={"homing_positions_unknown": "yz"})

        def printing(printer):
            printer.print_state = "printing"

        def unreadable(printer):
            printer.drivers["stepper_y"].unreadable = True
        cases = [
            ("no driver it can use", {"drivers": False}, None, "no microstep counter"),
            ("print running", {}, printing, "while a print is running"),
            ("not homed", {}, homed_xy, "Home X, Y and Z"),
            ("home stopped partway", {}, stopped_home, "Home X, Y and Z"),
            ("unreadable counter", {}, unreadable, "stepper_y's microstep counter can't be read"),
        ]
        for label, kwargs, prepare, message in cases:
            with self.subTest(label):
                printer = Printer(**kwargs)
                printer.plan = script(stroke)
                if prepare is not None:
                    prepare(printer)
                # A verification of a motor that isn't calibrated is refused before its counter is read.
                for command in ("CALIBRATE",) if label.startswith("unreadable") else ("CALIBRATE", "VERIFY"):
                    with self.assertRaisesRegex(CommandError, message):
                        printer.run(command)
                self.assertEqual(printer.toolhead.moves, [])
                self.assertEqual(printer.scripts, [])
                self.assertEqual(printer.analyses, [])
                self.assertTrue(printer.input_shaper.enabled)
                if "drivers" in kwargs:
                    status = printer.status()
                    self.assertFalse(status["available"])
                    self.assertFalse(status["supported"])
                    self.assertIn(message, status["reason"])
                    for command in ("VERIFY", "ENABLE", "DISABLE", "RESTORE", "STATUS"):
                        with self.assertRaisesRegex(CommandError, message):
                            printer.run(command)

    def test_smart5_angle_is_the_mainboards_step_count(self) -> None:
        printer = Printer(cuc=True, profile_for=cuc_calibrated, saved={"vo_phase_correction": 1})
        self.assertEqual(printer.why(), {"stepper_x": "no angle", "stepper_y": "no angle"})
        printer.home()
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})
        printer.toolhead.position = [31., 47., 5., 0.]
        for stepper in (printer.x, printer.y):
            pos = stepper.get_commanded_position() + stepper.offset
            count = pos / STEP_DIST * (-1 if stepper.inverted else 1)
            self.assertTrue(same_angle(filter_angle(stepper.filter, pos), 2 * math.pi * count / 128))

    def test_smart5_homing_current_keeps_the_correction_and_another_run_current_ends_it(self) -> None:
        printer = Printer(cuc=True, profile_for=cuc_calibrated, saved={"vo_phase_correction": 1})
        printer.cuc.current = {"stepper_x": .5, "stepper_y": .5}
        printer.home()
        printer.cuc.current = {"stepper_x": 1.6, "stepper_y": 1.6}
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})
        printer.tick()
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})
        printer.cuc.current["stepper_y"] = 1.2
        printer.tick()
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": "setup changed"})

    def test_smart5_keeps_its_calibration_on_valve_oils_mainboard_firmware(self) -> None:
        def firmware(printer):
            printer.mcu.get_status = lambda eventtime=None: {"mcu_version": "02.01.01.110-valve-oil.2"}
        printer = Printer(cuc=True, profile_for=cuc_calibrated, saved={"vo_phase_correction": 1}, prepare=firmware)
        printer.home()
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})

    def test_smart5_refuses_a_mainboard_it_does_not_know(self) -> None:
        def firmware(printer):
            printer.mcu.get_status = lambda eventtime=None: {"mcu_version": "02.01.01.111"}

        def layout(printer):
            printer.cuc.lookup = 0x2e55

        def microsteps(printer):
            printer.cuc.scale = 16

        def pin(printer):
            printer.x._step_pin = "GPIO4.3"
        for prepare, message in ((firmware, "runs firmware 02.01.01.111"), (layout, "isn't where"),
                                 (microsteps, "32 microsteps"), (pin, "step pin")):
            with self.subTest(prepare.__name__):
                printer = Printer(cuc=True, prepare=prepare)
                self.assertFalse(printer.status()["available"])
                with self.assertRaisesRegex(CommandError, message):
                    printer.run("CALIBRATE")
                self.assertEqual(printer.toolhead.moves, [])

    def test_move_outside_the_area_fails_the_session_before_it_is_queued(self) -> None:
        printer = Printer()

        def plan(setup):
            yield stroke(setup, 1)
            bad = stroke(setup, 2, motor="stepper_y")
            bad["end"] = [200., 330.]  # behind the Plus 5's Y320 rear window
            yield bad
        printer.plan = plan
        with self.assertRaisesRegex(CommandError, "X200.00 Y330.00, outside the calibration area"):
            printer.run("CALIBRATE")
        self.assertEqual([a[0] for a in printer.analyses], ["start", "next"])
        self.assert_inside_area(printer)
        self.assert_restored(printer)
        self.assertFalse((printer.config_dir / "vo_phase_correction/profile.json").exists())
        self.assertIn("outside the calibration area", printer.status()["last_error"])

    def test_failures_mid_session_restore_the_printer(self) -> None:
        cases = [
            ("a move fails", 4, script(lambda s: stroke(s, 1), lambda s: stroke(s, 2)), "Move out of range"),
            ("the analysis fails", None,
             script(lambda s: stroke(s, 1), lambda s: {"action": "fail", "message": "no speed fits"}), "no speed fits"),
            ("the analysis crashes", None, script(lambda s: stroke(s, 1), lambda s: "crash"),
             "state.json is unreadable"),
        ]
        for label, fail_after, plan, message in cases:
            with self.subTest(label):
                printer = Printer(profile_for=calibrated, saved={"vo_phase_correction": 1})
                printer.home()
                before = printer.x.filter
                self.assertIsNotNone(before)
                printer.plan = plan
                printer.toolhead.fail_after = fail_after
                with self.assertRaisesRegex(CommandError, message):
                    printer.run("CALIBRATE")
                printer.chip.deliver(printer.toolhead.print_time + 1.)
                self.assert_restored(printer)
                # The previous profile stays in use, with the same tables.
                self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})
                self.assertIs(printer.x.filter, before)
                self.assertEqual(printer.x.filter.tables[(1, 1)][0][0], 20.)
                self.assertIn(message, printer.status()["last_error"])

    def test_a_klipper_shutdown_mid_session_ends_it(self) -> None:
        printer = Printer(profile_for=calibrated, saved={"vo_phase_correction": 1})
        printer.home()
        printer.plan = script(lambda s: stroke(s, 1), lambda s: stroke(s, 2))
        message = "Lost communication with MCU 'mcu'"

        def shut_down(move):
            if move.speed not in (150., 10.):
                printer.toolhead.wait_moves = printer.gcode.run_script_from_command = mock.Mock(
                    side_effect=CommandError(message))
        printer.on_move = shut_down
        with self.assertLogs(level="ERROR"), self.assertRaisesRegex(CommandError, message):
            printer.run("CALIBRATE")
        printer.chip.deliver(printer.toolhead.print_time + 1.)
        self.assertFalse(printer.chip.running)
        self.assertTrue(printer.input_shaper.enabled)
        self.assertIn("SET_VELOCITY_LIMIT VELOCITY=600.000", str(printer.gcode.run_script_from_command.mock_calls))
        self.assertEqual((printer.status()["phase"], printer.status()["last_error"]), (None, message))
        self.assertEqual([os.path.exists(folder) for folder in printer.session_dirs], [False])
        self.assertEqual(printer.run("STOP").messages, ["No phase correction measurement is running."])

    def test_stop_ends_the_session_after_the_current_run(self) -> None:
        printer = Printer()
        printer.plan = script(lambda s: stroke(s, 1), lambda s: stroke(s, 2), done)

        def stop_on_first_stroke(move):
            if move.speed not in (150., 10.):
                request = types.SimpleNamespace(send=lambda answer: printer.events.append(("answer", answer)))
                printer.endpoints["vo_phase_correction/stop"](request)
                printer.on_move = None
        printer.on_move = stop_on_first_stroke
        gcmd = printer.run("CALIBRATE")
        self.assertIn(("answer", {"stopping": True}), printer.events)
        self.assertEqual([a[0] for a in printer.analyses], ["start"])
        self.assertEqual(len([m for m in printer.toolhead.moves if m.speed not in (150., 10.)]), 1)
        self.assertIn("Phase correction stopped. The profile is unchanged.", gcmd.messages)
        self.assertFalse((printer.config_dir / "vo_phase_correction/profile.json").exists())
        self.assert_restored(printer)
        stop = printer.run("STOP")
        self.assertEqual(stop.messages, ["No phase correction measurement is running."])

    def test_half_microstep_counter_is_corrected_at_its_own_angle(self) -> None:
        printer = Printer(profile_for=calibrated, saved={"vo_phase_correction": 1})
        self.assertEqual(printer.why(), {"stepper_x": "no angle", "stepper_y": "no angle"})
        printer.home()
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})
        for stepper in (printer.x, printer.y):
            driver = printer.drivers[stepper.name]
            ps = stepper.filter
            mcu_pos = stepper.get_mcu_position()
            counter = driver.counter(mcu_pos)
            self.assertEqual(counter % Q, 4)
            origin, angle0, k = ps.params[:3]
            # Not rounded to a microstep, as Klipper's phase offset is.
            self.assertEqual((origin, angle0), (mcu_pos * STEP_DIST, 2 * math.pi * counter / 1024.))
            self.assertEqual(k, (1 if stepper.inverted else -1) * 2 * math.pi / PERIOD)
            vmin, vfull, fade0, fade1, band = ps.params[3:]
            self.assertAlmostEqual(vmin, .625 * PERIOD)
            self.assertAlmostEqual((fade0, fade1), (1.05 * 60., 1.25 * 60.))
        # After a home elsewhere the angle at any position is the same, whatever Klipper's rounding does.
        x_before = printer.x.filter
        pos = 123.456
        angle = filter_angle(x_before, pos)
        printer.toolhead.position = [100.03, 150.01, 10., 0.]
        printer.home()
        self.assertTrue(same_angle(filter_angle(printer.x.filter, pos), angle))
        self.assertEqual(printer.why()["stepper_x"], None)

    def test_setup_change_turns_a_motor_off_and_back_on(self) -> None:
        printer = Printer(profile_for=calibrated, saved={"vo_phase_correction": 1})
        printer.home()
        printer.drivers["stepper_x"].run_current = .8
        printer.tick()
        self.assertEqual(printer.why(), {"stepper_x": "setup changed", "stepper_y": None})
        self.assertIsNone(printer.x.filter)
        self.assertIsNone(printer.x.max_error)
        self.assertIsNotNone(printer.y.filter)
        changed = "stepper_x because its driver setup changed since calibration (run_current 1.07->0.8)"
        self.assertTrue(any(changed in line
                            and "Recalibrate" in line for line in printer.console))
        with self.assertRaisesRegex(CommandError, "setup changed since calibration"):
            printer.run("VERIFY")
        # Within the profile's 2 % the current counts as unchanged.
        printer.drivers["stepper_x"].run_current = 1.08
        printer.tick()
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})
        self.assertIsNotNone(printer.x.filter)
        self.assertEqual(printer.x.max_error, .000002)

    def test_a_sensorless_home_lowering_the_current_keeps_the_correction(self) -> None:
        # QIDI's sensorless homing lowers the X/Y current while it homes and puts it back after.
        printer = Printer(profile_for=calibrated, saved={"vo_phase_correction": 1})
        printer.home()
        printer.tick()

        def home_at(current):
            for driver in printer.drivers.values():
                driver.run_current = current
            printer.handlers["homing:homing_move_begin"](None)
            for stepper in (printer.x, printer.y):
                printer.handlers["stepper:sync_mcu_position"](stepper)
            printer.handlers["homing:homing_move_end"](None)
            self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})
            self.assertIsNotNone(printer.x.filter)
        home_at(.9)
        home_at(.9)
        for driver in printer.drivers.values():
            driver.run_current = 1.07
        printer.toolhead.position = [150., 140., 10., 0.]
        printer.tick()
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})
        self.assertFalse(any("setup changed" in line for line in printer.console))
        # A current still changed once the printer is idle is a setup change.
        printer.drivers["stepper_x"].run_current = .9
        printer.tick()
        self.assertEqual(printer.why()["stepper_x"], "setup changed")

    def test_step_loss_turns_a_motor_off_until_the_next_home(self) -> None:
        printer = Printer(profile_for=calibrated, saved={"vo_phase_correction": 1})
        printer.home()
        printer.toolhead.position = [150., 140., 10., 0.]
        printer.tick()
        self.assertEqual(printer.why()["stepper_x"], None)
        # Within half a microstep the counter still follows the steps.
        printer.drivers["stepper_x"].slip = 4
        printer.tick()
        self.assertEqual(printer.why()["stepper_x"], None)
        printer.drivers["stepper_x"].slip = 5
        printer.tick()
        self.assertEqual(printer.why(), {"stepper_x": "steps lost", "stepper_y": None})
        self.assertIsNone(printer.x.filter)
        self.assertTrue(any("stepper_x until the next home" in line for line in printer.console))
        printer.drivers["stepper_x"].slip = 0
        printer.tick()
        self.assertEqual(printer.why()["stepper_x"], "steps lost")
        printer.home()
        self.assertEqual(printer.why()["stepper_x"], None)
        self.assertIsNotNone(printer.x.filter)

    def test_a_home_read_a_microstep_off_settles_after_a_move(self) -> None:
        # On the Plus 5 a read where the endstop stopped the motor is at times a microstep off the steps sent, until
        # the motor moves. That isn't lost steps, and the angle is taken from the first read after a move.
        printer = Printer(profile_for=calibrated, saved={"vo_phase_correction": 1})
        for driver in printer.drivers.values():
            driver.off_at = driver.stepper.get_mcu_position()
        printer.home()
        printer.tick()
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})
        printer.toolhead.position = [150., 140., 10., 0.]
        printer.tick()
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})
        clean = Printer(profile_for=calibrated, saved={"vo_phase_correction": 1})
        clean.home()
        clean.toolhead.position = [150., 140., 10., 0.]
        clean.tick()
        for name in ("x", "y"):
            pos = 123.456
            self.assertTrue(same_angle(filter_angle(getattr(printer, name).filter, pos),
                                       filter_angle(getattr(clean, name).filter, pos)))
        # Settled, a microstep is lost steps again.
        printer.drivers["stepper_x"].slip = Q
        printer.toolhead.position = [160., 140., 10., 0.]
        printer.tick()
        self.assertEqual(printer.why()["stepper_x"], "steps lost")

    def test_a_probe_after_a_home_settles_its_read(self) -> None:
        # A print homes, then probes, with no idle read between: the probe's start settles the home's read.
        printer = Printer(profile_for=calibrated, saved={"vo_phase_correction": 1})
        for driver in printer.drivers.values():
            driver.off_at = driver.stepper.get_mcu_position()
        printer.home()
        printer.toolhead.position = [150., 140., 10., 0.]
        printer.handlers["homing:homing_move_begin"](None)
        printer.handlers["homing:homing_move_end"](None)
        motor = next(m for m in printer.module.motors if m.name == "stepper_x")
        self.assertFalse(motor.unconfirmed)
        clean = Printer(profile_for=calibrated, saved={"vo_phase_correction": 1})
        clean.home()
        self.assertTrue(same_angle(filter_angle(printer.x.filter, 123.456), filter_angle(clean.x.filter, 123.456)))

    def test_no_read_while_printing(self) -> None:
        printer = Printer(profile_for=calibrated, saved={"vo_phase_correction": 1})
        printer.home()
        printer.print_state = "printing"
        printer.drivers["stepper_x"].slip = 40
        reads = len([e for e in printer.events if e[0] == "read"])
        printer.tick()
        self.assertEqual(len([e for e in printer.events if e[0] == "read"]), reads)
        self.assertEqual(printer.why()["stepper_x"], None)
        for command in ("RESTORE", "VERIFY", "CALIBRATE"):
            with self.assertRaisesRegex(CommandError, "while a print is running"):
                printer.run(command)
        self.assertEqual(printer.variables["vo_phase_correction"], 1)

    def test_switching_from_a_print(self) -> None:
        # A test print switches the correction between bands from its G-code.
        printer = Printer(profile_for=calibrated, saved={"vo_phase_correction": 1})
        printer.home()
        printer.print_state = "printing"
        printer.run("DISABLE")
        self.assertEqual(printer.variables["vo_phase_correction"], 0)
        self.assertIsNone(printer.x.filter)
        self.assertEqual(printer.why()["stepper_x"], "off")
        reads = len([e for e in printer.events if e[0] == "read"])
        printer.run("ENABLE")
        self.assertEqual(printer.variables["vo_phase_correction"], 1)
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})
        self.assertIsNotNone(printer.x.filter)
        self.assertGreater(len([e for e in printer.events if e[0] == "read"]), reads)
        # The switch's read still catches lost steps.
        printer.run("DISABLE")
        printer.drivers["stepper_x"].slip = 40
        printer.run("ENABLE")
        self.assertIsNone(printer.x.filter)
        self.assertEqual(printer.why()["stepper_y"], None)

    def test_homing_and_probing_moves_are_muted(self) -> None:
        printer = Printer(profile_for=calibrated, saved={"vo_phase_correction": 1})
        # The home that gives the motors their angles installs no filter inside the homing move, where the sync comes
        # before homing.py's flush, but at the move's end, after it.
        printer.handlers["homing:homing_move_begin"](None)
        for stepper in (printer.x, printer.y):
            printer.handlers["stepper:sync_mcu_position"](stepper)
        self.assertEqual((printer.x.filter, printer.y.filter), (None, None))
        self.assertNotIn(("flush",), printer.events)
        printer.handlers["homing:homing_move_end"](None)
        self.assertEqual((printer.x.filter.mute, printer.y.filter.mute), (0, 0))
        del printer.events[:]
        printer.handlers["homing:homing_move_begin"](None)
        self.assertEqual(printer.events[:3], [("flush",), ("mute", 1), ("mute", 1)])
        self.assertEqual((printer.x.filter.mute, printer.y.filter.mute), (1, 1))
        # Klipper's own step compression while muted, so the homing steps are those without phase correction.
        self.assertEqual((printer.x.max_error, printer.y.max_error), (None, None))
        printer.handlers["homing:homing_move_end"](None)
        self.assertEqual(printer.events[3:], [("flush",), ("mute", 0), ("mute", 0)])
        self.assertEqual((printer.x.max_error, printer.y.max_error), (.000002, .000002))
        # The command error of a homing move that fails lifts the mute.
        printer.handlers["homing:homing_move_begin"](None)
        printer.handlers["gcode:command_error"]()
        self.assertEqual((printer.x.filter.mute, printer.y.filter.mute), (0, 0))
        # With nothing corrected homing adds no flush, so step output is as without phase correction.
        plain = Printer()
        del plain.events[:]
        plain.home()
        self.assertNotIn(("flush",), plain.events)

    def test_box_slot_homes_leave_the_x_y_motors_alone(self) -> None:
        # QIDI Box slots home on Klipper's homing events, during prints too. Such a home neither flushes nor mutes the
        # X/Y motors, nor ends an X/Y home's mute.
        printer = Printer(profile_for=calibrated, saved={"vo_phase_correction": 1})
        printer.home()
        printer.print_state = "printing"
        slots = [types.SimpleNamespace(name="slot%d" % n) for n in (1, 2)]
        for n, slot in enumerate(slots, 1):
            printer.objects["box_stepper slot%d" % n] = types.SimpleNamespace(stepper=slot)
        box = homing_move(slots[0])
        held = printer.module.setup_held
        del printer.events[:]
        printer.handlers["homing:homing_move_begin"](box)
        self.assertEqual(printer.module.homing_moves, 0)
        printer.handlers["homing:homing_move_end"](box)
        self.assertEqual(printer.events, [])
        self.assertEqual((printer.x.filter.mute, printer.y.filter.mute), (0, 0))
        self.assertEqual(printer.module.setup_held, held)
        # An X/Y home still mutes, and a Box home inside it leaves the mute on.
        xy = homing_move(printer.x, printer.y)
        printer.handlers["homing:homing_move_begin"](xy)
        self.assertEqual(printer.events[:3], [("flush",), ("mute", 1), ("mute", 1)])
        printer.handlers["homing:homing_move_begin"](homing_move(slots[1]))
        printer.handlers["homing:homing_move_end"](homing_move(slots[1]))
        self.assertEqual((printer.x.filter.mute, printer.y.filter.mute), (1, 1))
        self.assertEqual(printer.module.homing_moves, 1)
        printer.handlers["homing:homing_move_end"](xy)
        self.assertEqual((printer.x.filter.mute, printer.y.filter.mute), (0, 0))
        self.assertEqual(printer.module.homing_moves, 0)
        # A move on a Box slot and the X motor is no Box home.
        mixed = homing_move(slots[0], printer.x)
        printer.handlers["homing:homing_move_begin"](mixed)
        self.assertEqual((printer.x.filter.mute, printer.y.filter.mute), (1, 1))
        printer.handlers["homing:homing_move_end"](mixed)
        self.assertEqual((printer.x.filter.mute, printer.y.filter.mute), (0, 0))

    def test_another_tools_hold_mutes_the_filters_and_keeps_the_setup_check(self) -> None:
        # Chopper tuning writes candidate chopper registers, which are in the fingerprint, while it measures. Phase
        # correction mustn't correct on them or report the motors' setup changed until the tool ends.
        printer = Printer(profile_for=calibrated, saved={"vo_phase_correction": 1})
        printer.home()
        filters = (printer.x.filter, printer.y.filter)
        printer.module.suspend("vo_chopper_tuning")
        self.assertEqual((printer.x.filter.mute, printer.y.filter.mute), (1, 1))
        self.assertEqual((printer.x.max_error, printer.y.max_error), (None, None))
        for toff in (5, 3, 4):
            printer.drivers["stepper_x"].fields.values["toff"] = toff
            printer.tick()
            printer.home()
            self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})
            self.assertEqual((printer.x.filter.mute, printer.y.filter.mute), (1, 1))
        self.assertFalse(any("setup changed" in line for line in printer.console))
        # The tool ends with stepper_x's registers changed, as after a save: the check runs at once.
        printer.module.resume("vo_chopper_tuning")
        self.assertEqual(printer.why(), {"stepper_x": "setup changed", "stepper_y": None})
        self.assertIsNone(printer.x.filter)
        self.assertIs(printer.y.filter, filters[1])
        self.assertEqual((printer.y.filter.mute, printer.y.max_error), (0, .000002))
        self.assertTrue(any("stepper_x because its driver setup changed since calibration (toff 3->4)" in line
                            for line in printer.console))
        # A tool that put the registers back leaves the correction as it was.
        printer.drivers["stepper_x"].fields.values["toff"] = 3
        printer.tick()
        printer.module.suspend("vo_chopper_tuning")
        printer.drivers["stepper_x"].fields.values["toff"] = 6
        printer.tick()
        printer.drivers["stepper_x"].fields.values["toff"] = 3
        printer.module.resume("vo_chopper_tuning")
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})
        self.assertEqual((printer.x.filter.mute, printer.x.max_error), (0, .000002))

    def test_on_off_persists_and_restore_swaps_profiles(self) -> None:
        printer = Printer(profile_for=calibrated, saved={"vo_phase_correction": 0})
        printer.home()
        self.assertEqual(printer.why(), {"stepper_x": "off", "stepper_y": "off"})
        self.assertIsNone(printer.x.filter)
        gcmd = printer.run("ENABLE")
        self.assertEqual(printer.variables["vo_phase_correction"], 1)
        self.assertIn("stepper_x: corrected", gcmd.messages[0])
        self.assertIsNotNone(printer.x.filter)
        printer.run("DISABLE")
        self.assertEqual(printer.variables["vo_phase_correction"], 0)
        self.assertIsNone(printer.x.filter)
        with self.assertRaisesRegex(CommandError, "no previous profile"):
            printer.run("RESTORE")
        results = printer.config_dir / "vo_phase_correction"
        previous = profile(printer.fingerprints(), steppers=("stepper_y",))
        (results / "profile.prev.json").write_text(json.dumps(previous), encoding="utf-8")
        current = (results / "profile.json").read_text(encoding="utf-8")
        printer.run("RESTORE")
        self.assertEqual(json.loads((results / "profile.json").read_text(encoding="utf-8")), previous)
        self.assertEqual((results / "profile.prev.json").read_text(encoding="utf-8"), current)
        self.assertEqual(printer.why()["stepper_x"], "not calibrated")

    def test_a_calibration_compares_only_with_tables_from_the_setup_there_is_now(self) -> None:
        """Tables measured with another run current would lose to the new ones, or win, for the wrong reason."""
        def saved(printer):
            fingerprints = printer.fingerprints()
            fingerprints["stepper_y"]["run_current"] = .6
            return fingerprints

        def plan(setup):
            yield done(setup, write_profile=False)

        printer = Printer(profile_for=saved)
        printer.plan = plan
        printer.run("CALIBRATE")
        self.assertEqual([m["previous"] for m in printer.setup["motors"]], [True, False])


# ------------------------------------------------------------------------- the Max 4's closed-loop drivers
def cl_calibrated(printer, current=1500):
    """A profile calibrated on the Max 4's closed-loop drivers as they are, but for its run current's reply data."""
    return {s.name: {"step_dist": round(STEP_DIST, 9), "dir_inverted": s.inverted, "phases": 128,
                     "driver": "qidi-closed-loop", "firmware": "91 0a 00 0f", "work_mode": 1, "step_filter": 0,
                     "run_current": current, "microsteps": 32}
            for s in (printer.x, printer.y)}


def source(printer, name="stepper_x"):
    return next(m for m in printer.module.motors if m.name == name).source


class ClosedLoopTest(unittest.TestCase):
    """The Max 4's QIDI closed-loop X/Y drivers. Their angle comes from the raw encoder and the position error at
    standstill, and only where the driver re-seeds it. A wrong angle shifts steps the wrong way."""

    def assert_angle(self, printer, stepper):
        """The stepper's filter at the angle its driver drives its coils at, rising with the steps."""
        driver = printer.cl_drivers[stepper.name]
        ps = stepper.filter
        self.assertIsNotNone(ps)
        mcu_pos = stepper.get_mcu_position()
        self.assertTrue(same_angle(filter_angle(ps, mcu_pos * STEP_DIST), 2 * math.pi * driver.angle(mcu_pos) / 1024.))
        self.assertAlmostEqual(ps.params[2], 2 * math.pi / PERIOD)

    def test_angle_reads(self) -> None:
        printer = Printer(closed_loop=True)
        driver = printer.cl_drivers["stepper_x"]
        src = source(printer)
        mcu_pos = printer.x.get_mcu_position()
        # Two pairs of encoder and position-error reads that agree.
        sent = len(printer.cl.sent)
        self.assertEqual(src.read(), (mcu_pos, driver.angle()))
        self.assertEqual(printer.cl_frames(sent), [cl_frame(1, 0x31, 0), cl_frame(1, 0x39)] * 4)
        # An encoder read that flickers costs its pair.
        driver.flicker = 2
        sent = len(printer.cl.sent)
        self.assertEqual(src.read(), (mcu_pos, driver.angle()))
        self.assertEqual(len(printer.cl_frames(sent)), 12)
        # As one did in every pair of five.
        driver.flicker = 20
        self.assertEqual(src.read(), (mcu_pos, driver.angle()))
        # An angle between the steps the driver can take is never taken.
        driver.off_grid = 4
        sent = len(printer.cl.sent)
        with self.assertRaisesRegex(phase_correction.DriverError, "fell between steps"):
            src.read()
        self.assertEqual(len(printer.cl_frames(sent)), 80)
        driver.off_grid = 0
        # No reply fails the read rather than guessing.
        driver.unanswered = {0x39}
        with self.assertRaisesRegex(phase_correction.DriverError,
                                    "stepper_x's closed-loop driver didn't answer FA 01 39"):
            src.read()

    def test_the_encoder_has_where_a_motor_that_slipped_stands(self) -> None:
        """The position error grows by 1024 for each cycle a motor loses to the frame as it homes."""
        printer = Printer(closed_loop=True)
        driver, src = printer.cl_drivers["stepper_x"], source(printer)
        before = src.read_place()
        self.assertEqual(before[1] % 1024, driver.angle())
        for driver.lost in (1, 3, -2):
            self.assertEqual(src.read_place(), before)
        driver.encoder += 7 * 16384
        self.assertEqual(src.read_place(), before)
        # A cycle further on is another place, and the same angle
        driver.encoder -= 1024 * 16 // 50
        self.assertNotEqual(src.read_place()[1] // 1024, before[1] // 1024)

    def test_max4_drivers_are_checked(self) -> None:
        printer = Printer(closed_loop=True)
        status = printer.status()
        self.assertTrue(status["available"])
        self.assertTrue(status["supported"])
        self.assertIsNone(status["reason"])
        self.assertEqual(printer.why(), {"stepper_x": "not calibrated", "stepper_y": "not calibrated"})
        # Only the checks' reads, no encoder read.
        self.assertEqual({f[2] if f[2] else f[3] for f in printer.cl_frames()}, {0x40, 0x82, 0x87})
        # Calibrated motors' settings are read too.
        printer = Printer(closed_loop=True, profile_for=cl_calibrated)
        for name in ("stepper_x", "stepper_y"):
            self.assertEqual(source(printer, name).fingerprint(), cl_calibrated(printer)[name])
        self.assertEqual({f[2] if f[2] else f[3] for f in printer.cl_frames()}, {0x40, 0x82, 0x87, 0x47})
        # Valve Oil's own firmware for them turns the motor the same way.
        printer = Printer(closed_loop=True, prepare=lambda p: setattr(
            p.cl_drivers["stepper_y"], "version", bytes((0x91, 0x0a, 0x01, 0x0f))))
        self.assertTrue(printer.status()["available"])
        cases = [
            ("other firmware", "version", bytes((0x91, 0x0a, 0x00, 0x19)),
             "stepper_y's closed-loop driver reports version 91 0a 00 19. Phase correction knows only hardware 9.1"
             " with firmware 03.01.10.15"),
            ("other encoder direction", "version", bytes((0x81, 0x0a, 0x00, 0x0f)), "reports version 81 0a 00 0f"),
            ("work mode", "mode", 2, "stepper_y's closed-loop driver is in work mode 2. Phase correction needs"
             " work mode 1."),
            ("step filter", "filter", 1, "stepper_y's closed-loop driver's step filter is index 1 (250 Hz). Phase"
             " correction needs index 0 (1500 Hz)."),
        ]
        def change(driver, attr, value):
            if attr == "version":
                driver.version = value
            else:
                driver.live[attr] = value
        for label, attr, value, message in cases:
            with self.subTest(label):
                printer = Printer(closed_loop=True, profile_for=cl_calibrated, saved={"vo_phase_correction": 1},
                                  prepare=lambda p: change(p.cl_drivers["stepper_y"], attr, value))
                status = printer.status()
                self.assertFalse(status["available"])
                self.assertTrue(status["supported"])
                self.assertIn(message, status["reason"])
                for command in ("CALIBRATE", "VERIFY", "ENABLE", "STATUS"):
                    with self.assertRaises(CommandError) as raised:
                        printer.run(command)
                    self.assertIn(message, str(raised.exception))
                self.assertFalse([f for f in printer.cl_frames() if f[2] == 0x31])
                self.assertEqual(printer.toolhead.moves, [])
        # cl_interface without closed_loop for an axis is no closed-loop driver phase correction knows.
        printer = Printer(closed_loop=True, prepare=lambda p: p.objects.pop("closed_loop y"))
        self.assertIn("stepper_y's driver has no microstep counter", printer.status()["reason"])
        self.assertFalse(printer.status()["supported"])

    def test_drivers_that_dont_answer_at_start_are_asked_again(self) -> None:
        printer = Printer(closed_loop=True, prepare=lambda p: p.cl_drivers["stepper_x"].unanswered.add(0x40))
        status = printer.status()
        self.assertFalse(status["available"])
        self.assertIn("stepper_x's closed-loop driver didn't answer FA 01 40", status["reason"])
        printer.cl_drivers["stepper_x"].unanswered.clear()
        printer.reactor.now += 6.
        printer.settle()
        self.assertTrue(printer.status()["available"])
        # A driver silent for every try is asked again by the next command.
        printer = Printer(closed_loop=True, prepare=lambda p: p.cl_drivers["stepper_y"].unanswered.add(0x82))
        for _ in range(phase_correction.DRIVER_CHECKS):
            printer.reactor.now += 6.
            printer.settle()
        self.assertIn("checked again at the next phase correction command", printer.status()["reason"])
        self.assertEqual(printer.reactor.timers[0].waketime, printer.reactor.NEVER)
        with self.assertRaisesRegex(CommandError, "didn't answer FA 03 00 82"):
            printer.run("STATUS")
        printer.cl_drivers["stepper_y"].unanswered.clear()
        printer.run("STATUS")
        self.assertTrue(printer.status()["available"])

    def test_changed_run_current_is_a_setup_change(self) -> None:
        printer = Printer(closed_loop=True, profile_for=lambda p: cl_calibrated(p, current=1200),
                          saved={"vo_phase_correction": 1})
        self.assertEqual(printer.why(), {"stepper_x": "setup changed", "stepper_y": "setup changed"})
        self.assertIsNone(printer.x.filter)
        self.assertTrue(any("run_current 1200->1500" in line and "Recalibrate" in line for line in printer.console))
        with self.assertRaisesRegex(CommandError, "setup changed since calibration"):
            printer.run("VERIFY")

    def settings_reads(self, printer, since=0):
        return [f[1] for f in printer.cl_frames(since) if f[2] == 0x47]

    def not_set_up(self, printer):
        """Issue #921: Y's driver boots on a stored 700 mA, and closed_loop hasn't set either driver up."""
        printer.cl_drivers["stepper_y"].live["run_current"] = 700
        for axis in "xy":
            printer.objects["closed_loop " + axis].set_up = False

    def test_settings_are_read_once_a_driver_is_set_up(self) -> None:
        for stored in (True, False):
            with self.subTest(stored=stored):
                printer = Printer(closed_loop=True, profile_for=cl_calibrated, saved={"vo_phase_correction": 1},
                                  prepare=self.not_set_up)
                for _ in range(3):
                    printer.tick()
                self.assertTrue(printer.status()["available"])
                self.assertEqual(printer.why(), {"stepper_x": "no angle", "stepper_y": "no angle"})
                self.assertEqual(self.settings_reads(printer), [])
                # A home sets them up before it moves.
                for axis in "xy":
                    printer.objects["closed_loop " + axis].finish_setup(stored)
                printer.reactor.pause(printer.reactor.now + .1)
                printer.home()
                printer.settle()
                self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})
                for stepper in (printer.x, printer.y):
                    self.assert_angle(printer, stepper)
                self.assertFalse([line for line in printer.console if "Phase correction is off" in line])
                self.assertEqual(self.settings_reads(printer), [1, 3])
                # Read once, not at every idle check.
                printer.tick()
                self.assertEqual(self.settings_reads(printer), [1, 3])
                printer.plan = script(lambda s: stroke(s, 1), done)
                printer.run("CALIBRATE")
                self.assertEqual([m["fingerprint"]["run_current"] for m in printer.setup["motors"]], [1500, 1500])

    def test_settings_come_from_a_driver_closed_loop_set_up(self) -> None:
        """With Valve Oil's own closed_loop, on a driver that has 700 mA stored."""
        printer = closed_loop_drivers.Printer({"x": ClDriver("x"), "y": ClDriver("y", run_current=700)})
        stepper = types.SimpleNamespace(get_name=lambda: "stepper_y", get_mcu_position=lambda: 0)
        printer.load_drivers()
        src = phase_correction.ClosedLoopAngle(printer, stepper, "y", printer.bus, printer.objects["closed_loop y"])
        src.addr = 3
        with self.assertRaisesRegex(phase_correction.DriverSilent, "Home X and Y first"):
            printer.call(src.read_settings)
        printer.start()
        self.assertTrue(src.is_set_up())
        printer.call(src.read_settings)
        self.assertEqual((src.settings["run_current"], src.settings["microsteps"], src.stale), (1500, 32, False))
        printer.gcode("SET_OPERATING_CURRENT STEPPER=y VALUE=1200").run(1.)
        self.assertTrue(src.stale)
        printer.call(src.read_settings)
        self.assertEqual(src.settings["run_current"], 1200)
        printer.gcode("SET_RESET_MOTOR STEPPER=y")
        self.assertFalse(src.is_set_up())

    def test_a_command_for_a_driver_that_isnt_set_up_doesnt_wait(self) -> None:
        printer = Printer(closed_loop=True, profile_for=cl_calibrated, saved={"vo_phase_correction": 1},
                          prepare=self.not_set_up)
        started, sent = printer.reactor.now, len(printer.cl.sent)
        for command in ("CALIBRATE", "VERIFY"):
            with self.assertRaisesRegex(CommandError, "stepper_x's closed-loop driver isn't set up yet. Home X and Y"
                                                      " first"):
                printer.run(command)
        self.assertIn("isn't set up yet. Home X and Y first", printer.run("ENABLE").messages[0])
        self.assertEqual((printer.reactor.now, printer.cl_frames(sent)), (started, []))
        self.assertEqual(printer.toolhead.moves, [])
        # Nor with settings read before, as after the driver rebooted.
        printer = Printer(closed_loop=True, profile_for=cl_calibrated, saved={"vo_phase_correction": 1})
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})
        printer.objects["closed_loop y"].set_up = False
        with self.assertRaisesRegex(CommandError, "stepper_y's closed-loop driver isn't set up yet"):
            printer.run("VERIFY")
        printer.tick()
        self.assertIsNone(printer.y.filter)
        printer.objects["closed_loop y"].finish_setup()
        printer.reactor.pause(printer.reactor.now + .1)
        printer.home()
        printer.settle()
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})

    def test_run_current_written_later_is_read_again(self) -> None:
        # SET_OPERATING_CURRENT writes it too.
        printer = Printer(closed_loop=True, profile_for=cl_calibrated, saved={"vo_phase_correction": 1})
        printer.print_state = "printing"
        printer.objects["closed_loop y"].write_current(1200)
        sent = len(printer.cl.sent)
        # Nothing goes to the drivers from the reply's event, or while a print runs.
        for _ in range(3):
            printer.tick()
            printer.settle()
        self.assertEqual(printer.cl_frames(sent), [])
        self.assertIsNotNone(printer.y.filter)
        printer.print_state = "standby"
        printer.tick()
        self.assertEqual(self.settings_reads(printer, sent), [3])
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": "setup changed"})
        self.assertIsNone(printer.y.filter)
        self.assertEqual(len([line for line in printer.console if "stepper_y because its driver setup changed since"
                              " calibration (run_current 1500->1200)" in line]), 1)
        with self.assertRaisesRegex(CommandError, "setup changed since calibration"):
            printer.run("VERIFY")
        printer.objects["closed_loop y"].write_current(1500)
        printer.tick()
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})
        # One written while the settings are read is read after it.
        driver = printer.cl_drivers["stepper_y"]

        def written_meanwhile(request, reply):
            if request[2] == 0x47:
                driver.alter, driver.live["run_current"] = None, 1500
                printer.cl.arrive(cl_frame(3, 0x83, 2, start=0xfb))
            return reply
        driver.alter = written_meanwhile
        printer.objects["closed_loop y"].write_current(1200)
        printer.tick()
        printer.tick()
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})
        self.assertIsNone(driver.alter)
        # In a print, a home reads a changed one with the angle, at its standstill, though the check is held.
        printer.print_state = "printing"
        printer.objects["closed_loop x"].write_current(1200)
        printer.reactor.pause(printer.reactor.now + .1)
        printer.home()
        printer.settle()
        self.assertEqual(printer.why(), {"stepper_x": "setup changed", "stepper_y": None})
        # A setup that differed is read again at the next home.
        printer.cl_drivers["stepper_x"].live["run_current"] = 1500
        printer.home()
        printer.settle()
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})
        self.assert_angle(printer, printer.x)

    def test_a_driver_that_doesnt_answer_with_its_settings(self) -> None:
        printer = Printer(closed_loop=True, profile_for=cl_calibrated, saved={"vo_phase_correction": 1})
        driver = printer.cl_drivers["stepper_y"]
        printer.objects["closed_loop y"].write_current(1500)
        driver.unanswered = {0x47}
        printer.tick()
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": "no angle"})
        self.assertIn("didn't answer FA 03 47", printer.status()["motors"]["stepper_y"]["angle_error"])
        self.assertIsNone(printer.y.filter)
        # Not asked again until the next home, motor enable or command.
        sent = len(printer.cl.sent)
        for _ in range(5):
            printer.tick()
        self.assertEqual(printer.cl_frames(sent), [])
        for command in ("CALIBRATE", "VERIFY"):
            with self.assertRaisesRegex(CommandError, "check stepper_y's driver setup because .* didn't answer"):
                printer.run(command)
        self.assertEqual(printer.toolhead.moves, [])
        # ENABLE in a print's G-code doesn't fail the print.
        printer.print_state = "printing"
        self.assertIn("stepper_y: not corrected", printer.run("ENABLE").messages[0])
        printer.home()
        printer.settle()
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": "no angle"})
        driver.unanswered = set()
        printer.home()
        printer.settle()
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})
        self.assert_angle(printer, printer.y)

    def test_reads_where_the_driver_reseeds_and_never_at_idle(self) -> None:
        printer = Printer(closed_loop=True, profile_for=cl_calibrated, saved={"vo_phase_correction": 1})
        # At Klipper's start the motors already on are read once the drivers pass their check.
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})
        for stepper in (printer.x, printer.y):
            self.assert_angle(printer, stepper)
        # No reads at idle, moved or not; the angle follows the steps.
        sent = len(printer.cl.sent)
        for position in ([150., 140., 10., 0.], [171.3, 120.7, 10., 0.]):
            printer.toolhead.position = position
            for _ in range(5):
                printer.tick()
            for stepper in (printer.x, printer.y):
                self.assert_angle(printer, stepper)
        self.assertEqual(printer.cl_frames(sent), [])
        # Off, a driver re-seeds, so the filter comes off at once and nothing is read while the motor is off.
        printer.enable_lines["stepper_x"].set(False)
        printer.settle()
        self.assertEqual(printer.why(), {"stepper_x": "no angle", "stepper_y": None})
        self.assertIsNone(printer.x.filter)
        self.assertEqual(printer.cl_frames(sent), [])
        # On again, at a new angle, it is read once the G-code running now ends.
        printer.enable_lines["stepper_x"].set(True)
        self.assertIsNone(printer.x.filter)
        printer.settle()
        self.assertEqual({f[1] for f in printer.cl_frames(sent)}, {1})
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})
        self.assert_angle(printer, printer.x)
        # A home re-seeds both; the filters come off at its end and the angles are read after it.
        for driver in printer.cl_drivers.values():
            driver.reseed()
        printer.home()
        self.assertEqual((printer.x.filter, printer.y.filter), (None, None))
        printer.settle()
        for stepper in (printer.x, printer.y):
            self.assert_angle(printer, stepper)
        # So does RESET_MOTOR_POSITION_ERROR, which step_loss_monitor wraps.
        for driver in printer.cl_drivers.values():
            driver.reseed()
        printer.handlers["vo_step_loss_monitor:position_error_reset"]()
        printer.settle()
        for stepper in (printer.x, printer.y):
            self.assert_angle(printer, stepper)
        # ENABLE reads afresh.
        printer.cl_drivers["stepper_y"].reseed()
        printer.run("ENABLE")
        self.assert_angle(printer, printer.y)

    def test_an_angle_that_cant_be_read_says_so(self) -> None:
        printer = Printer(closed_loop=True, profile_for=cl_calibrated, saved={"vo_phase_correction": 1})
        driver = printer.cl_drivers["stepper_y"]
        driver.off_grid = 4
        driver.reseed()
        printer.home()
        printer.settle()
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": "no angle"})
        self.assertIn("fell between steps", printer.status()["motors"]["stepper_y"]["angle_error"])
        self.assertIsNone(printer.y.filter)
        self.assertTrue(any("stepper_y because its angle couldn't be read from its closed-loop driver" in line
                            for line in printer.console))
        with self.assertRaisesRegex(CommandError, "stepper_y's angle can't be read from its closed-loop driver"):
            printer.run("CALIBRATE")
        self.assertEqual(printer.toolhead.moves, [])
        driver.off_grid = 0
        printer.home()
        printer.settle()
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})
        self.assertIsNone(printer.status()["motors"]["stepper_y"]["angle_error"])

    def test_max4_calibrates_only_the_second_and_fourth_harmonics(self) -> None:
        # The closed-loop drivers' first harmonic changes with each driver boot and drifts as the printer warms, so the
        # Max 4's printer_profile.cfg leaves it out. Its calibration then runs once, as a Trinamic printer's does, and
        # its setup.json has the same keys.
        options = profile_options("max4")
        self.assertEqual(options["harmonics"], "2, 4")
        printer = Printer(closed_loop=True, options={"harmonics": options["harmonics"]})
        printer.plan = script(lambda s: stroke(s, 1), done)
        printer.run("CALIBRATE")
        setup = printer.setup
        self.assertEqual(setup["harmonics"], [2, 4])
        self.assertEqual([m["fingerprint"] for m in setup["motors"]],
                         [cl_calibrated(printer)[name] for name in ("stepper_x", "stepper_y")])
        self.assertEqual([a[0] for a in printer.analyses], ["start", "next"])
        self.assertEqual(len(printer.session_dirs), 1)
        # Only the drivers' checks and angle reads went to them.
        self.assertEqual({f[2] if f[2] else f[3] for f in printer.cl_frames()}, {0x40, 0x82, 0x87, 0x47, 0x31, 0x39})
        self.assertEqual(printer.why(), {"stepper_x": None, "stepper_y": None})
        trinamic = Printer()
        trinamic.plan = script(lambda s: stroke(s, 1), done)
        trinamic.run("CALIBRATE")
        self.assertEqual(sorted(setup), sorted(trinamic.setup))
        self.assertEqual(sorted(printer.status()), sorted(trinamic.status()))

    def test_a_calibration_from_behind_the_area_moves_forward_first(self) -> None:
        # The Max 4's rear windows narrow X behind Y384 and Y399, so the first travel from behind the area goes
        # straight forward, keeping X, then to the centre.
        printer = Printer()
        printer.toolhead.position = [100., 330., 10., 0.]
        printer.plan = script(lambda s: stroke(s, 1), done)
        printer.run("CALIBRATE")
        self.assertEqual([m.end[:2] for m in printer.toolhead.moves[:3]],
                         [(100., 330.), (100., 310.), (162., 162.)])

    def test_q2_calibration_from_the_chute_comes_straight_forward(self) -> None:
        # Behind Y270 the Q2's toolhead fits only in line with its chute, wiper, and rear scrape, so a calibration
        # started at the chute leaves it straight forward, keeping X, before it moves to the centre, and nothing moves
        # along X back there.
        options = profile_options("q2")
        x0, y0, x1, y1 = map(float, options["calibration_area"].split(","))
        printer = Printer(options={k: options[k] for k in ("calibration_center", "calibration_area")})
        printer.toolhead.position = [85., 287.5, 10., 0.]
        printer.plan = script(lambda s: stroke(s, 1), lambda s: stroke(s, 2, motor="stepper_y"), done)
        printer.run("CALIBRATE")
        self.assertEqual(printer.setup["center"], [135., 135.])
        self.assertEqual([m.end[:2] for m in printer.toolhead.moves[:3]],
                         [(85., 287.5), (85., 260.), (135., 135.)])
        before = (85., 287.5)
        for move in printer.toolhead.moves:
            for rear_y, x_low, x_high in REAR_LIMITS["q2"]:
                if max(before[1], move.end[1]) > rear_y:
                    self.assertEqual(before[0], move.end[0], move)
                    self.assertTrue(x_low <= move.end[0] <= x_high, move)
            before = move.end[:2]
        for move in printer.toolhead.moves[2:]:
            x, y = move.end[:2]
            self.assertTrue(x0 <= x <= x1 and y0 <= y <= y1, move.end)


if __name__ == "__main__":
    unittest.main()
