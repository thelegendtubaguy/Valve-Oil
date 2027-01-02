"""The Max 4's X and Y closed-loop drivers and the mainboard between them and Klipper, from what their firmware was seen
to do (openspec/observations/qidi-platform.md). The bus module in between is Valve Oil's own, cl_interface.py, with a
build of vo_klippy.so that VO_KLIPPY_LIB names. A test that needs it is skipped without one, and
scripts/check_vo_services.py runs them all.

A test that runs a Klipper module with these:

    printer = Printer()                      # Klipper's own reactor on a clock the test moves, and its own G-code
    printer.drivers["y"].silent = True       # change a driver before or while Klipper runs
    printer.load_drivers()                   # closed_loop.py's sections with stock's options, or those given
    printer.load(module, "vo_homing_guard")  # any other module
    printer.start()                          # klippy:connect, then klippy:ready, waits in a handler included
    printer.run(60.)                         # move the clock on
    printer.gcode("SET_HOMING_STATE STEPPER=x VALUE=1")   # raises what the command raises
    printer.call(function, *args)            # run anything that may wait, and get what it returns
    printer.finalize()                       # end the session as RESTART does. Printer(after=printer) is the next one

What it says is in printer.console, printer.shutdowns, printer.connect_error and printer.ready_after (seconds that
klippy:connect took). Code that waits must run in one of these calls, since the clock stands still outside them.

Each Driver answers from what it holds. `live` is what it runs on, `saved` what it loads when it boots, so a driver that
boots on 700 mA is Driver(run_current=700), and it does so again at every boot until 700 is replaced in `saved`. QIDI's
7-byte 0x83 doesn't do that. It changes the live run current alone and is acknowledged with 02. The 6-byte one stores it
and is acknowledged with 01, and like every setter that stores, it does nothing when the value is already live, or else
stores everything live. `stores` counts the flash writes. Bus.sent lists the frames sent as (time, bytes), and
bus.functions("x") only their function codes.

Where a Driver takes function codes, such as `refuses`, a (function code, frame length) pair names one form of a
request, so STORE_CURRENT is the 6-byte 0x83 alone.

With klipper_fakes.Reactor, make Bus(printer, reactor, drivers) alone. printer then needs send_event(),
register_event_handler(), get_reactor() and is_shutdown(). A pause on that reactor delivers the replies due by then, and so does Bus.run_due()."""
from __future__ import annotations

import configparser
import heapq
import itertools
import os
import sys
import types
import unittest

from installer.tests.helpers import load_source
from installer.tests.klipper_fakes import KLIPPY, load_vo_klippy

ADDRS = {"x": 1, "y": 3}
VERSION_15, VERSION_13 = bytes((0x91, 0x0a, 0x00, 0x0f)), bytes((0x91, 0x0a, 0x00, 0x0d))
STORE_CURRENT = (0x83, 6)
HARDWARE_1_3 = bytes((0x13, 0x0a, 0x00, 0x19))


def frame(addr, *body, start=0xfa):
    """A request with its checksum, or a reply with start=0xfb."""
    data = [start, addr] + list(body)
    return bytes(data + [sum(data) & 0xff])


class Timeline:
    """What is due when, in order. run() makes the time of each what it was due at."""

    def __init__(self):
        self.now, self.due, self.count = 0., [], itertools.count()

    def at(self, when, action):
        heapq.heappush(self.due, (when, next(self.count), action))

    def run(self, now):
        while self.due and self.due[0][0] <= now:
            when, _, action = heapq.heappop(self.due)
            self.now = max(self.now, when)
            action()
        self.now = max(self.now, now)


class Driver:
    """One driver, hardware 9.1 on 03.01.10.15 unless given another version."""

    RESET_DELAY = .1   # after 0x41 the driver goes on answering with its old state for up to this long
    BOOT_TIME = 2.9    # and then is gone for this long
    READY_AFTER = 10.  # until this long after a boot it hides most faults and has no temperature
    STORES_AFTER = 20.
    DETECTOR_START = .1

    def __init__(self, axis, version=VERSION_15, **settings):
        self.axis, self.addr, self.version = axis, ADDRS[axis], version
        # What the Max 4's stock printer.cfg gives a driver.
        self.saved = {"run_current": 1500, "home_current": 700, "microsteps": 32, "trigger": (400, 4), "tlr_error": 0,
                      "temp_protect": 12, "stall": 400, "filter": 0, "mode": 1}
        assert set(settings) <= set(self.saved), settings
        self.saved.update(settings)
        self.live = dict(self.saved)
        self.clock = lambda: 0.
        self._time = Timeline()
        self.booted = float("-inf")
        self.boots = self.stores = 0
        # Whether its outputs are on. Storing a setting turns them off and on again, also with the motor disabled, and
        # they then stay on until the next disable.
        self.outputs = False
        # How it answers.
        self.silent = False           # it gets nothing and says nothing
        self.drop = []                # function codes of requests that get lost on the way, each entry once
        self.unanswered = set()       # function codes it acts on without a reply
        self.answers_every = 1        # it gets only every Nth request
        self.refuses = set()          # setters it answers with 00
        self.ignores = set()          # setters it acknowledges without changing anything
        self.busy = False             # doing its own work, when it refuses every setter
        self.long_dump = True         # False answers 0x47 in 5 bytes
        self.alter = None             # alter(request, reply) returns the bytes that arrive, or None
        self.delays = {}              # function code: seconds until its reply arrives
        self._requests = 0
        # Homing.
        self.remembered = None
        self.armed, self.starts, self.fires = 0, 1, 0
        self._arming = 0
        # Faults. A `cause` is there again after every boot and enable. A `stuck` driver stays held off after a boot.
        self.enabled = self.moving = False
        self.fault = self.cause = None
        self.held = self.stuck = False
        self.stored = [0xff] * 5
        self.temperature = 2703       # 0x3B's reading, about 49 degrees
        # 0x50's, which QIDI's updater sends. One in its loader answers nothing.
        self.silenced = self.in_loader = False
        # The coil angle, (position error - 3.125 * raw encoder) mod 1024, is 8 counts a step from where the driver last
        # took it from its encoder.
        self.steps = lambda: 0
        self.seed, self.encoder = (37, 51234) if axis == "x" else (90, -8607)
        self.flicker = 0              # encoder reads that come back a count off
        self.lost = 0                 # cycles the motor slipped, which the position error keeps
        self.off_grid = 0             # counts added to the position error, which put the angle between steps
        self.error = None             # a position error to give instead

    # ------------------------------------------------------------------ for the test
    def update(self):
        """Bring the driver up to the test's clock."""
        self._time.run(self.clock())
        return self

    @property
    def answering(self):
        """Whether it's booted and running its application."""
        self.update()
        return not self.in_loader and self._time.now >= self.booted

    @property
    def drives_motor(self):
        self.update()
        return self.answering and self.outputs and not self.held and self.fault in (None, 4, 5)

    def reboot(self):
        """What 0x41 does. The driver goes on for RESET_DELAY and is then gone for BOOT_TIME."""
        self.update()
        self._time.at(self._time.now + self.RESET_DELAY, lambda: self._boot(self.BOOT_TIME))

    def boot(self, after=0.):
        """A boot that ends `after` seconds from now, as after the power was off."""
        self.update()
        self._boot(after)

    def _boot(self, after):
        self._time.due.clear()
        self.booted, self.boots = self._time.now + after, self.boots + 1
        self.live, self.remembered = dict(self.saved), None
        self.outputs = self.enabled
        self.armed, self.starts, self.fires = 0, 1, 0
        self.fault, self.held = None, self.stuck
        self.silenced = self.in_loader = False
        self.reseed()
        if self.cause is not None:
            hidden = self.cause not in (3, 9)
            self._time.at(self.booted + (self.READY_AFTER if hidden else 0.), lambda: self._trip(self.cause))

    def trip(self, fault, standstill=False):
        """A fault with 0x37's status code `fault`. 9 is an overcurrent on 03.01.10.15, which turns into 2 if the motor
        stood still."""
        self.update()
        self._trip(fault, standstill)

    def _trip(self, fault, standstill=False):
        self.fault = fault
        if fault == 9 and standstill:
            self._time.at(self._time.now + .1, lambda: setattr(self, "fault", 2 if self.fault == 9 else self.fault))
        self._time.at(max(self._time.now + .05, self.booted + self.STORES_AFTER), lambda: self._store(fault))

    def _store(self, fault):
        # Each pass of the driver's main loop stores a fault that's still there, until the first place holds it.
        if self.fault is None or self.stored[0] == fault:
            return
        self.stored[self.stored.index(0xff) if 0xff in self.stored else 0] = fault
        self._save()
        if fault == 8 or fault == 9:
            self.held = True
        else:
            self._time.at(self._time.now + .1, lambda: self._store(fault))

    def enable(self, on):
        """The motor's enable pin. Off clears most faults, but not what holds the motor off after an overcurrent."""
        self.update()
        if not on:
            self.outputs = False
        if on == self.enabled:
            return
        self.enabled = self.outputs = on
        if on:
            self.reseed()
            if self.cause is not None and self.fault is None:
                self.trip(self.cause)
        else:
            self.moving = False
            if self.fault != 8 and self.cause not in (4, 5) and not (self.fault == 9 and not self.held):
                self.fault = None

    def fire(self):
        """The detector sees the end of the axis."""
        self.update()
        self.armed, self.fires = 0, (self.fires + 1) & 0xff

    def reseed(self):
        self.seed = (self.seed + 29) % 128

    def angle(self, steps=None):
        return 8 * ((self.steps() if steps is None else steps) + self.seed) % 1024

    @property
    def status(self):
        """What 0x37 says."""
        self.update()
        if self.fault is not None and (self._time.now >= self.booted + self.READY_AFTER or self.fault in (3, 9)):
            return self.fault
        return 0 if self.enabled and self.moving else 1

    # ------------------------------------------------------------------ its firmware
    def _save(self):
        # Everything live goes along, a homing current in the place of the run current included.
        self.saved = dict(self.live)
        self.stores += 1
        self.outputs = True

    def _set(self, name, value):
        if self.live[name] != value:
            self.live[name] = value
            self._save()
            self.reseed()

    def receive(self, request):
        """The reply to a request, or None."""
        self.update()
        self._requests += 1
        func = request[2] or request[3]
        if self.silent or not self.answering or self._requests % self.answers_every:
            return None
        forms = (func, (func, len(request)))
        for form in forms:
            if form in self.drop:
                self.drop.remove(form)
                return None
        if self.silenced and func != 0x50:
            return None
        data = self._act(request[2], request[3:-1])
        if data is None or request[1] == 0 or self.unanswered.intersection(forms):
            return None
        reply = frame(self.addr, func, *data, start=0xfb)
        return reply if self.alter is None else self.alter(request, reply)

    def _act(self, func, data):
        """Do what a request says and return its reply's data, None for no reply. A LookupError is a request the
        driver isn't known to answer."""
        if func == 0x37:
            return [self.status]
        if func == 0x40:
            return self.version
        if func == 0x47:
            return self._dump() if self.long_dump and self.version[0] != 0x13 else [0xff]
        if func == 0x4a:
            return self.stored
        if func == 0x3b:
            measuring = self._time.now >= self.booted + self.READY_AFTER
            return divmod(self.temperature if measuring else 0, 256)
        if func == 0xf2:
            return [self.armed, self.starts, self.fires, 0, 0, 0, 0, 0]
        if func == 0x31:
            encoder = self.encoder - 2 * self.steps()
            if self.flicker:
                self.flicker -= 1
                encoder += self.flicker % 2
            return encoder.to_bytes(6, "big", signed=True)
        if func == 0x39:
            error = self.error
            if error is None:
                error = int(round(self.angle() + 3.125 * (self.encoder - 2 * self.steps()))) + self.off_grid
                error += 1024 * self.lost
            return error.to_bytes(4, "big", signed=True)
        if func == 0:
            # Reads of a setting. No reply to 83 and 84 gets to Klipper.
            return {0x82: [self.live["mode"]], 0x87: [self.live["filter"]], 0x83: None, 0x84: None}[data[0]]
        if func == 0x41:
            self.reboot()
            return [1]
        if func == 0x50:
            if self.busy:
                return [0]
            self.silenced, self.in_loader = data[0] == 2, data[0] == 1
            return None if self.in_loader else [1]
        if func == 0xa6:
            # The same for hardware 1.3, which 9.1 doesn't know.
            return None
        if func == 0x55:
            self._homing_state(data[0])
            return [1]
        if func in (0x56, 0xa5):
            self._arm(data[0])
            return [1]
        if func in (0x57, 0x92):
            self.reseed()
            return [1]
        return self._setter(func, data)

    def _homing_state(self, value):
        if value == 1 and self.live["run_current"] != self.live["home_current"]:
            self.remembered, self.live["run_current"] = self.live["run_current"], self.live["home_current"]
        elif value == 2 and self.remembered is not None:
            # Kept, so a run current set since the last home goes back to the older one here.
            self.live["run_current"] = self.remembered

    def _arm(self, value):
        # The main loop starts the detector, and a driver that holds its motor off has stopped that loop.
        if value == 1 and not self.armed:
            self.armed = 1
            self._arming += 1
            arming = self._arming

            def start():
                if self.armed and self._arming == arming and not self.held:
                    self.starts = (self.starts + 1) & 0xff
            self._time.at(self._time.now + self.DETECTOR_START, start)
        elif value == 2:
            self.armed = 0

    def _setter(self, func, data):
        value = int.from_bytes(data[:2], "big")
        name, value = {
            0x51: ("trigger", (value, data[-1])), 0x93: ("home_current", value), 0x88: ("tlr_error", data[0]),
            0x83: ("run_current", value), 0x84: ("microsteps", data[0]), 0x4b: ("temp_protect", data[0]),
            0x87: ("filter", data[0]), 0x89: ("stall", value), 0x82: ("mode", data[0]),
            # Hardware 1.3's own.
            0xa0: ("microsteps", data[0]), 0xa4: ("run_current", value), 0xa1: (None, 0), 0xa2: (None, 0),
            0xa3: (None, 0)}[func]
        forms = (func, (func, len(data) + 4))
        if self.busy or self.refuses.intersection(forms):
            return [0]
        in_ram_only = func == 0x83 and len(data) == 3
        if name is not None and not self.ignores.intersection(forms):
            if in_ram_only:
                self.live[name] = value
            else:
                self._set(name, value)
        return [2 if in_ram_only else 1]

    def _dump(self):
        live, (current, home, stall) = self.live, (self.live[k].to_bytes(2, "big")
                                                   for k in ("run_current", "home_current", "stall"))
        return (bytes((live["mode"], 0xff)) + current + bytes((live["microsteps"], 0, 0, live["filter"],
                                                               live["tlr_error"], 4, self.addr, 0))
                + bytes.fromhex("01 01 00 00 01 ff 00 00 00 3c 00 ff 00 00 20 00 01 02") + home + stall)


def _module(name):
    """An extra with the library, or a skipped test without one."""
    if not os.environ.get("VO_KLIPPY_LIB"):
        raise unittest.SkipTest("needs VO_KLIPPY_LIB")
    key = "vo_test_cl_" + name
    if key not in sys.modules:
        mcu = types.ModuleType("mcu")
        mcu.get_printer_mcu = lambda printer, name: printer.bus_mcu
        sys.modules[key] = load_source(key, KLIPPY / ("extras/%s.py" % name),
                                       stand_ins={"mcu": mcu, "vo_klippy": load_vo_klippy("vo_test_cl_vo_klippy"),
                                                  "motor_update": load_source("vo_test_cl_motor_update",
                                                                              KLIPPY / "motor_update.py")})
    return sys.modules[key]


def bus_module():
    return _module("cl_interface")


def driver_module():
    return _module("closed_loop")


class _BusConfig:
    """The stock [cl_interface] section."""

    error = configparser.Error

    def __init__(self, printer):
        self.printer = printer

    def get_printer(self):
        return self.printer

    def get_name(self):
        return "cl_interface"

    def get(self, option, default=None):
        return default

    getint = get


class Bus:
    """The bus module on a mainboard with the drivers behind it. What it isn't told of, it passes on to the module."""

    def __init__(self, printer, reactor, drivers):
        self.printer, self.reactor, self.drivers = printer, reactor, dict(drivers)
        self.by_addr = {driver.addr: driver for driver in self.drivers.values()}
        self.qidi_mainboard = False   # QIDI's mainboard firmware holds most replies back 50 ms
        self.lost = False             # the mainboard passes nothing on, as in Klipper's batch mode
        self.sent = []
        self.unknown = []             # requests no driver is known to answer, or with a wrong checksum
        self._time = Timeline()
        # klipper_fakes.Reactor leaves timers to the test, so there a pause runs what's due.
        self._own_reactor = hasattr(reactor, "on_pause")
        if self._own_reactor and reactor.on_pause is None:
            reactor.on_pause = self._pause
        for driver in self.drivers.values():
            driver.clock = reactor.monotonic
        printer.bus_mcu = self
        printer.bus_config = _BusConfig(printer)
        self._handlers, self._responses = [], {}
        self.messages = {"cl_idx_rx rx_data=%*s", "clu c=%u"}   # what the mainboard's firmware can say
        self.passing, self.baud = 0, 38400      # whether the mainboard passes bytes on, and the bus's speed
        self.passed = bytearray()               # what it passed on
        self.loader = lambda data: b""          # what a driver's loader answers to some of it
        self.module = bus_module().ClosedLoopInterface(printer.bus_config)
        for configure in self._handlers:
            configure()

    def __getattr__(self, name):
        if name == "module":
            raise AttributeError(name)
        return getattr(self.module, name)

    # ------------------------------------------------------------------ the mainboard, as Klipper's MCU object
    def create_oid(self):
        return 0

    def register_config_callback(self, callback):
        self._handlers.append(callback)

    def add_config_cmd(self, command):
        pass

    def lookup_command(self, command, cq=None):
        return types.SimpleNamespace(send={
            "cl_send": lambda data: self._transmit(bytes(data[1])), "cl_set_upgrade": self._pass_on,
            "cl_set_baudrate": lambda data: setattr(self, "baud", data[1])}[command.split()[0]])

    try_lookup_command = lookup_command

    def check_valid_response(self, message):
        return message in self.messages

    def register_serial_response(self, callback, message, oid=None):
        self._responses[message.split()[0]] = callback

    def _pass_on(self, data):
        self.passing = data[1]
        if self.passing:
            self._at(.01, lambda: self._hear_bytes(b"C"))

    def _hear_bytes(self, data):
        for byte in data if any(driver.in_loader for driver in self.drivers.values()) else ():
            self._responses["clu"]({"c": byte})

    # ------------------------------------------------------------------ for the test
    def now(self):
        return self.reactor.monotonic()

    def functions(self, axis=None, since=0.):
        """The function codes sent, 0x00's reads by the setting read."""
        addr = None if axis is None else ADDRS[axis]
        return [data[2] or data[3] for when, data in self.sent if when >= since and addr in (None, data[1])]

    def _at(self, delay, action):
        if self._own_reactor:
            self._time.at(self.now() + delay, action)
        else:
            self.reactor.register_callback(lambda eventtime: action(), self.now() + delay)

    def run_due(self):
        self._time.run(self.now())
        timer = self.module.timer
        if self._own_reactor and timer.waketime <= self.now():
            timer.waketime = timer.callback(self.now())

    def _pause(self, waketime):
        self.reactor.now = max(self.reactor.now, waketime)
        self.run_due()
        while self.reactor.callbacks:
            self.reactor.callbacks.pop(0)(self.reactor.now)

    def _transmit(self, msg):
        if self.passing:
            self.passed += msg
            answer = self.loader(msg)
            self._at(.003, lambda: self._hear_bytes(answer))
            return
        self.sent.append((self.now(), msg))
        if self.lost or self.printer.is_shutdown():
            return
        if len(msg) < 4 or msg[0] != 0xfa or msg[-1] != sum(msg[:-1]) & 0xff:
            self.unknown.append(msg)
            return
        for driver in self.drivers.values():
            if msg[1] not in (0, driver.addr):
                continue
            try:
                reply = driver.receive(msg)
            except LookupError:
                self.unknown.append(msg)
                continue
            if reply is not None:
                func = msg[2] or msg[3]
                self._at(driver.delays.get(func, self.reply_time(func)), lambda reply=reply: self.arrive(reply))

    def reply_time(self, func):
        # Mainboard firmware passes a reply whose length it knows on at once, and any other after 50 ms of quiet.
        # QIDI's knows two of them.
        known = func in (0x37, 0x40) if self.qidi_mainboard else func not in (0x47, 0x4a)
        return .007 if known else .06

    def arrive(self, data):
        """A frame from the bus, a driver's reply or whatever a test puts there."""
        if self.lost or self.printer.is_shutdown():
            return
        waiting = len(self.reactor.callbacks) if self._own_reactor else 0
        self._responses["cl_idx_rx"]({"rx_data": bytes(data)})
        if self._own_reactor:
            # That reactor's tests pause in a callback, where its callbacks don't run
            for callback in self.reactor.callbacks[waiting:]:
                self.reactor.callbacks.remove(callback)
                callback(self.now())


# --------------------------------------------------------------------------- a Klipper to run modules in
def _reactor_module():
    module = sys.modules.get("vo_test_closed_loop_reactor")
    if module is None:
        chelper = types.ModuleType("chelper")
        chelper.get_ffi = lambda: (None, types.SimpleNamespace(get_monotonic=lambda: 0.))
        # klippy's util.py changes multiprocessing's start method when it's imported.
        util = types.ModuleType("util")
        util.set_nonblock = lambda fd: os.set_blocking(fd, False)
        module = sys.modules["vo_test_closed_loop_reactor"] = load_source(
            "vo_test_closed_loop_reactor", KLIPPY / "reactor.py", stand_ins={"chelper": chelper, "util": util})
    return module


def _klippy_module(name):
    key = "vo_test_closed_loop_" + name
    if key not in sys.modules:
        sys.modules[key] = load_source(key, KLIPPY / (name + ".py"))
    return sys.modules[key]


def simulated_reactor(now=1000.):
    """Klipper's reactor on a clock that jumps to the next timer whenever nothing is left to run."""
    reactor = _reactor_module().PollReactor()
    reactor.now = now
    reactor.monotonic = lambda: reactor.now

    def poll(timeout):
        reactor.now += timeout
        return reactor._poll.poll(0)

    def stopped_pause(waketime):
        raise AssertionError("a wait outside Printer.start(), run(), gcode() and call(), where the clock stands still")
    reactor._check_fd_activity = poll
    reactor._sys_pause = stopped_pause
    return reactor


STOCK_OPTIONS = {"run_current": 1500, "hold_current": 800, "home_current": 700, "microstep": 32, "query_cycle": 10,
                 "homing_trigger_sval": 400, "homing_trigger_eval": 4, "debug_mode": False, "trigger_current": 400,
                 "trigger_time": 2, "trigger_speed": 50}


class EnableLine:
    """Klipper's EnableTracking for one driver's motor."""

    def __init__(self, printer, axis):
        self.printer, self.axis, self.callbacks = printer, axis, []

    def register_state_callback(self, callback):
        self.callbacks.append(callback)

    def is_motor_enabled(self):
        return self.printer.drivers[self.axis].enabled

    def set(self, on):
        if self.is_motor_enabled() != on:
            for callback in self.callbacks:
                callback(self.printer.reactor.monotonic(), on)
        self.printer.drivers[self.axis].enable(on)


class StepperEnable:
    """What turns the motors on and off, and tells Klipper so. SET_STEPPER_ENABLE sends no event, as in Klipper."""

    def __init__(self, printer):
        self.printer = printer
        self.lines = {"stepper_" + axis: EnableLine(printer, axis) for axis in printer.drivers}

    def lookup_enable(self, name):
        return self.lines[name]

    def set_stepper_enable(self, gcmd):
        self.lines[gcmd.get("STEPPER")].set(bool(gcmd.get_int("ENABLE", 1)))

    def motor_off(self):
        for line in self.lines.values():
            line.set(False)
        self.printer.send_event("stepper_enable:motor_off", self.printer.reactor.monotonic())


class Printer:
    """As much of Klipper's Printer as its modules use, with Klipper's reactor, G-code and config parsing."""

    config_error = configparser.Error

    def __init__(self, drivers=None, after=None, start_args=None):
        self.reactor = simulated_reactor(1000. if after is None else after.reactor.now + 1.5)
        self.start_args = dict(start_args or {})
        self.drivers = dict(drivers or (after.drivers if after is not None else {a: Driver(a) for a in ADDRS}))
        self.state, self.shutdowns, self.connect_error, self.ready_after = "startup", [], None, None
        self.handlers, self.console, self.options_read, self.monitors = {}, [], {}, []
        self.command_error = _klippy_module("gcode").CommandError
        self.objects = {"stepper_enable": StepperEnable(self),
                        "heaters": types.SimpleNamespace(register_monitor=lambda config: self.monitors.append(
                            config.get_name())),
                        "configfile": types.SimpleNamespace(warnings=[])}
        self.gcode_dispatch = self.objects["gcode"] = _klippy_module("gcode").GCodeDispatch(self)
        self.bus = self.objects["cl_interface"] = Bus(self, self.reactor, self.drivers)
        self.bus.lost = "debugoutput" in self.start_args
        self.gcode_dispatch.register_output_handler(self.console.append)
        self.gcode_dispatch.register_command("M400", lambda gcmd: None)
        self.gcode_dispatch.register_command(
            "G4", lambda gcmd: self.reactor.pause(self.reactor.monotonic() + gcmd.get_float("P", 0.) / 1000.))
        self.gcode_dispatch.register_command("M84", lambda gcmd: self.objects["stepper_enable"].motor_off())
        self.gcode_dispatch.register_command("SET_STEPPER_ENABLE", self.objects["stepper_enable"].set_stepper_enable)

    # ------------------------------------------------------------------ for the test
    def load(self, module, section, **options):
        """Load a module's config section as Klipper does."""
        parsed = configparser.RawConfigParser()
        parsed.read_dict({section: {name: str(value) for name, value in options.items()}})
        config = _klippy_module("configfile").ConfigWrapper(self, parsed, self.options_read, section)
        name = "load_config_prefix" if " " in section else "load_config"
        self.objects[section] = getattr(module, name)(config)
        return self.objects[section]

    def load_drivers(self, **options):
        module = driver_module()
        for axis in self.drivers:
            self.load(module, "closed_loop " + axis, **{"addr": ADDRS[axis], **STOCK_OPTIONS, **options})
        return module

    def start(self):
        """klippy:connect, and klippy:ready unless a handler failed or shut Klipper down."""
        def start():
            began = self.reactor.monotonic()
            try:
                for handler in self.handlers.get("klippy:connect", []):
                    if self.state != "startup":
                        return
                    handler()
            except Exception as error:
                self.state, self.connect_error = "error", error
                return
            if self.state == "startup":
                self.state, self.ready_after = "ready", self.reactor.monotonic() - began
                for handler in self.handlers.get("klippy:ready", []):
                    if self.state != "ready":
                        return
                    handler()
        self.call(start)
        return self

    def run(self, seconds):
        timer = self.reactor.register_timer(lambda eventtime: self.reactor.end() or self.reactor.NEVER,
                                            self.reactor.monotonic() + seconds)
        try:
            self.reactor.run()
        finally:
            self.reactor.unregister_timer(timer)
        return self

    def call(self, function, *args, limit=600.):
        """function(*args) inside the reactor, until it returns or raises, or `limit` seconds pass."""
        done = []

        def callback(eventtime):
            try:
                done.append((function(*args), None))
            except Exception as error:
                done.append((None, error))
            self.reactor.end()
        self.reactor.register_callback(callback)
        self.run(limit)
        if not done:
            raise AssertionError("still waiting after %.0f s" % limit)
        result, error = done[0]
        if error is not None:
            raise error
        return result

    def gcode(self, script):
        self.call(self.gcode_dispatch.run_script, script)
        return self

    def finalize(self):
        """What RESTART does to code that waits. A session after this one is Printer(after=self)."""
        self.reactor.finalize()

    # ------------------------------------------------------------------ Klipper's calls
    def get_printer(self):
        return self

    def get_reactor(self):
        return self.reactor

    def get_start_args(self):
        return self.start_args

    def lookup_object(self, name, *default):
        if name in self.objects or default:
            return self.objects.get(name, *default)
        raise self.config_error("Unknown config object '%s'" % name)

    def load_object(self, config, name, *default):
        return self.lookup_object(name, *default)

    def add_object(self, name, value):
        self.objects[name] = value

    def lookup_objects(self, module=None):
        return [(name, value) for name, value in self.objects.items()
                if module is None or name == module or name.startswith(module + " ")]

    def register_event_handler(self, event, handler):
        self.handlers.setdefault(event, []).append(handler)

    def send_event(self, event, *args):
        return [handler(*args) for handler in self.handlers.get(event, [])]

    def is_shutdown(self):
        return self.state == "shutdown"

    def get_state_message(self):
        return ("", self.state)

    def invoke_shutdown(self, message, details={}):
        if self.state == "shutdown":
            return
        self.state = "shutdown"
        self.shutdowns.append(message)
        for driver in self.drivers.values():
            driver.enable(False)    # the mainboard lets go of its pins
        self.send_event("klippy:shutdown")

    def invoke_async_shutdown(self, message, details={}):
        self.reactor.register_async_callback(lambda eventtime: self.invoke_shutdown(message))
