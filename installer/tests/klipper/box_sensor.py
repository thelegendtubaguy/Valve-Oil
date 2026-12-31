"""A QIDI Box's temperature sensor, its heater, and the USB link to its board, for QIDI's aht20_f.so and Valve Oil's
aht20_f.py alike.

Klipper's own code runs: its reactor on a fake clock, the I2C and query commands (bus.py, mcu.py, serialhdl.py), the
message encoding, the heater with its PID, and the heater check. Only hardware is simulated: the AHT20-F, the Box's
board and link, and the air the heater warms.

The board acts as QIDI's Box firmware does (openspec/observations/qidi-box/mcu-firmware.md). A failed I2C transfer isn't
reported, so a sensor that isn't there gives a reply of whatever bytes were in memory. FAULTS lists what can go wrong
with a reply."""
from __future__ import annotations

import contextlib
import importlib.machinery
import importlib.util
import itertools
import json
import logging
import random
import sys
import types
from collections import deque
from pathlib import Path

from installer.tests.helpers import REPO_ROOT, load_source

KLIPPY = REPO_ROOT / "klipper/klippy"
PACKAGE = "vo_test_box_sensor_extras"
WRITE, READ = "i2c_write oid=%c data=%*s", "i2c_read oid=%c reg=%*s read_len=%u"
RESPONSE = "i2c_read_response oid=%c response=%*s"
DICTIONARY = {"commands": {WRITE: 40, READ: 41}, "responses": {RESPONSE: 113}, "config": {}, "version": "test"}
NEWER_KLIPPER = {**DICTIONARY, "commands": {"i2c_transfer oid=%c write=%*s read_len=%u": 40},
                 "responses": {"i2c_response oid=%c i2c_bus_status=%c response=%*s": 113}}
# What config/box.cfg's box_config gives a Box heater and its check.
OPTIONS = {"sensor_type": "AHT20_F", "i2c_mcu": "mcu_box1", "i2c_bus": "i2c3", "i2c_address": "56",
           "heater_pin": "mcu_box1:PA3", "control": "pid", "pid_Kp": "63.418", "pid_Ki": "1.342", "pid_Kd": "749.125",
           "min_temp": "-100", "max_temp": "100", "target_max_temp": "65"}
CHECK_OPTIONS = {"max_error": "400", "check_gain_time": "600", "is_box_heater": "True"}
ROOM = 25.
# How far the Box's print time is behind the host's clock.
PRINT_OFFSET = 900.
# A command's or a reply's time on USB, with the I2C transfer it stands for.
LINK_TIME = .001
# The measurement a real AHT20 takes 80 ms for.
MEASURE_TIME = .08

FAULTS = {
    "dropped reply": "the board drops one reply, as with a full USB buffer, and answers when asked again",
    "no reply": "the board doesn't answer, as one that is shut down",
    "short": "the reply has two bytes too few",
    "busy": "the sensor is still measuring",
    "garbled": "the reply's bytes don't match its CRC, as from a bus that failed",
    "zeros": "every byte is 0, as from a bus held low",
    "ones": "every byte is 255, as with no sensor on the bus",
    "link gone": "the Box's USB is unplugged, so the board acknowledges nothing",
}


class CommandError(Exception):
    pass


def crc8(data):
    """The AHT20's checksum, as its datasheet gives it."""
    crc = 0xff
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc << 1) ^ 0x31 if crc & 0x80 else crc << 1
        crc &= 0xff
    return crc


def reply_bytes(temperature_raw, humidity_raw, status=0x18):
    """A whole reply for two 20-bit readings."""
    packed = (humidity_raw << 20 | temperature_raw).to_bytes(5, "big")
    data = bytes([status]) + packed
    return data + bytes([crc8(data)])


def _load():
    util = types.ModuleType("util")
    util.set_nonblock = lambda fd: None
    chelper = types.ModuleType("chelper")
    chelper.get_ffi = lambda: (None, types.SimpleNamespace(get_monotonic=lambda: 0.))
    names = {"util": util, "chelper": chelper, "serial": types.ModuleType("serial"),
             "pins": types.ModuleType("pins"), "clocksync": types.ModuleType("clocksync")}
    reactor = load_source("vo_test_box_sensor_reactor", KLIPPY / "reactor.py", stand_ins=names)
    names["msgproto"] = load_source("vo_test_box_sensor_msgproto", KLIPPY / "msgproto.py")
    names["serialhdl"] = load_source("vo_test_box_sensor_serialhdl", KLIPPY / "serialhdl.py", stand_ins=names)
    names["mcu"] = load_source("vo_test_box_sensor_mcu", KLIPPY / "mcu.py", stand_ins=names)
    return reactor, names


reactor, _names = _load()
msgproto, serialhdl, mcu = _names["msgproto"], _names["serialhdl"], _names["mcu"]


class Address:
    """An address as chelper's FFI holds it."""

    def __init__(self, ctype, address):
        self.ctype, self.address = ctype, int(address)


class Chelper:
    """chelper's fastsink functions, as bulk_sensor.py calls them. `ffi` is the library's, whose function the link
    calls at its address, as serialqueue's thread does."""

    NULL = None

    def __init__(self, ffi):
        self.ffi = ffi

    def get_ffi(self):
        return self, self

    cast = staticmethod(Address)

    @staticmethod
    def new(ctype, init):
        return bytes(init)

    def serialqueue_add_fastsink(self, link, prefix, prefix_len, sink, memory):
        function = self.ffi.cast("void (*)(void *, double, uint8_t *, int32_t)", sink.address)
        memory = self.ffi.cast("void *", memory.address)

        def call(now, block):
            function(memory, now, self.ffi.new("uint8_t[]", block), len(block))
        entry = types.SimpleNamespace(prefix=prefix[:prefix_len], call=call)
        link.sinks.append(entry)
        return entry

    def serialqueue_free_fastsink(self, link, entry):
        link.sinks.remove(entry)


def load_extras(vo_klippy=None):
    """Klipper's extras a Box heater uses, as one package, with VO_KLIPPY for klippy/vo_klippy.py."""
    package = types.ModuleType(PACKAGE)
    package.__path__ = []
    vo_klippy = vo_klippy or types.SimpleNamespace(get_lib=lambda: None)
    loaded = vo_klippy.get_lib()
    names = {**_names, PACKAGE: package, "vo_klippy": vo_klippy}
    if loaded is not None:
        names["chelper"] = Chelper(loaded[0])
    for name in ("control_mpc", "bus", "bulk_sensor", "heaters", "verify_heater", "aht20_f"):
        module = load_source(f"{PACKAGE}.{name}", KLIPPY / f"extras/{name}.py", stand_ins=names)
        setattr(package, name, module)
        names[f"{PACKAGE}.{name}"] = module
    package.refresh = load_source("extras.vo_box_heater_refresh",
                                  REPO_ROOT / "installer/klipper/extras/box_heater_refresh.py", stand_ins={
                                      "extras": types.ModuleType("extras"),
                                      "extras.vo_printer_state": types.SimpleNamespace(
                                          saved_variables=lambda printer: {})})
    # A compiled module imports what it uses as it loads, and stays loaded.
    sys.modules.update({name: names[name] for name in (PACKAGE, f"{PACKAGE}.bus")})
    return package


def load_compiled(path: Path):
    """QIDI's aht20_f.so in the package load_extras made, which has Klipper's bus."""
    name = f"{PACKAGE}.{path.parent.parent.name.replace('.', '_').replace('-', '_')}.aht20_f"
    loader = importlib.machinery.ExtensionFileLoader(name, str(path))
    spec = importlib.util.spec_from_file_location(name, path, loader=loader)
    module = importlib.util.module_from_spec(spec)
    module.__package__ = PACKAGE
    loader.exec_module(module)
    return module


class Reactor(reactor.PollReactor):
    """Klipper's reactor on a clock that moves only while nothing is due."""

    def __init__(self, passing):
        super().__init__()
        self.now = 1000.
        self.monotonic = lambda: self.now
        self.passing = passing

    def _check_fd_activity(self, timeout):
        # 1 us for a pass, so one that never waits still ends.
        step = max(min(timeout, .05), 1e-6)
        self.now += step
        self.passing(step)
        return []


class Config:
    """One section, read as Klipper's config is. `read` has the options asked for."""

    error = CommandError
    _required = object()

    def __init__(self, printer, name, options):
        self.printer, self.name, self.options = printer, name, options
        self.read = {}

    def get_printer(self):
        return self.printer

    def get_name(self):
        return self.name

    def get(self, option, default=_required, convert=str, **limits):
        self.read[option] = "required" if default is self._required else default
        if option in self.options:
            return convert(self.options[option])
        if default is self._required:
            raise CommandError(f"Option '{option}' in section '{self.name}' must be specified")
        return default

    def getfloat(self, option, default=_required, **limits):
        return self.get(option, default, float)

    def getint(self, option, default=_required, **limits):
        return self.get(option, default, int)

    def getboolean(self, option, default=_required, **limits):
        return self.get(option, default, lambda value: value == "True")

    def getchoice(self, option, choices, default=_required):
        return choices[self.get(option, default)]


class Chip:
    """An AHT20-F: a reset, a measurement, and its reply. `faults` has what goes wrong with the next measurements'
    replies, one of FAULTS each, or None for a good one. A register's reply goes wrong with the next measurement's."""

    def __init__(self, box):
        self.box = box
        self.faults: deque = deque()
        self.fault = None
        self.measured = 0.
        self.latched = (0, 0)
        self.readings = 0
        self.random = random.Random(7)

    def write(self, data):
        if data == b"\xba":
            self.fault = self.faults[0] if self.faults else None
        elif data[:1] == b"\xac":
            self.fault = self.faults.popleft() if self.faults else None
            self.measured = self.box.reactor.now + MEASURE_TIME
            self.latched = (min(max(round((self.box.air + 50.) / 200. * (1 << 20)), 0), (1 << 20) - 1),
                            round(self.box.humidity / 100. * (1 << 20)))
            self.readings += 1

    def read(self, count):
        """The reply's bytes, or None for none."""
        busy = self.box.reactor.now < self.measured or self.fault == "busy"
        reply = reply_bytes(*self.latched, status=0x98 if busy else 0x18)
        if self.fault == "no reply":
            return None
        if self.fault == "dropped reply":
            self.fault = None
            return None
        if self.fault == "short":
            return reply[:count - 2]
        if self.fault == "garbled":
            reply = bytes(self.random.randrange(128) for _ in range(6))
            return (reply + bytes([crc8(reply) ^ 1]))[:count]
        if self.fault in ("zeros", "ones"):
            return bytes([0 if self.fault == "zeros" else 255] * count)
        return reply[:count]


def parser(dictionary):
    """Klipper's message parser for a board with these commands."""
    messages = msgproto.MessageParser()
    messages.process_identify(json.dumps(dictionary).encode(), decompress=False)
    return messages


class Link:
    """The Box's board on its USB link, in place of serialhdl's SerialReader. `sent` has each command as (time, bytes
    written) or (time, bytes to read). `sinks` are the functions the serial thread calls with a whole message."""

    def __init__(self, box):
        self.box, self.reactor = box, box.reactor
        self.parser = parser(DICTIONARY)
        self.sent = []
        self.handlers = {}
        self.sinks = []
        self.sequence = itertools.count()
        self.gone = False

    def get_reactor(self):
        return self.reactor

    def get_msgparser(self):
        return self.parser

    def get_serialqueue(self):
        return self

    def get_default_command_queue(self):
        return None

    def register_response(self, callback, name, oid=None):
        if callback is None:
            self.handlers.pop((name, oid), None)
        else:
            self.handlers[name, oid] = callback

    def raw_send(self, cmd, minclock, reqclock, cmd_queue):
        self._send(cmd, None)

    def raw_send_wait_ack(self, cmd, minclock, reqclock, cmd_queue):
        acknowledged = self.reactor.completion()
        self._send(cmd, acknowledged)
        if acknowledged.wait() is None:
            raise serialhdl.error("No communication with MCU")

    def _send(self, cmd, acknowledged):
        block = [msgproto.MESSAGE_MIN + len(cmd), msgproto.MESSAGE_DEST, *cmd, 0, 0, msgproto.MESSAGE_SYNC]
        params = self.parser.parse(bytes(block))
        data = params.get("data")
        self.sent.append((self.reactor.now, params["read_len"] if data is None else bytes(data)))
        if not self.gone:
            self.reactor.register_callback(lambda now: self._run(params, acknowledged), self.reactor.now + LINK_TIME)

    def _run(self, params, acknowledged):
        """The board runs a command and sends its reply, then its acknowledgement, in one USB packet."""
        response = None
        if params["#name"] == "i2c_write":
            self.box.chip.write(bytes(params["data"]))
        else:
            response = self.box.chip.read(params["read_len"])

        def arrive(now):
            if self.gone:
                return
            if response is not None:
                self._receive(self.parser.lookup_command(RESPONSE).encode([params["oid"], response]))
            if acknowledged is not None:
                acknowledged.complete({})
        self.reactor.register_callback(arrive, self.reactor.now + LINK_TIME)

    def _receive(self, message):
        block = [msgproto.MESSAGE_MIN + len(message), msgproto.MESSAGE_DEST | next(self.sequence) % 16, *message]
        block += [*msgproto.crc16_ccitt(block), msgproto.MESSAGE_SYNC]
        block = bytes(block)
        for sink in self.sinks:
            if block[2:2 + len(sink.prefix)] == sink.prefix:
                return sink.call(self.reactor.now, block)
        params = self.parser.parse(block)
        handler = self.handlers.get((params["#name"], params["oid"]))
        if handler is not None:
            handler(params)

    def unplug(self):
        """The link goes, and nothing sent from now on is acknowledged."""
        self.gone = True


class Board:
    """The Box's board as Klipper's MCU, with Klipper's own command wrappers on the link."""

    def __init__(self, box):
        self.printer, self._serial = box, box.link
        self.configured = []
        self.oids = itertools.count()

    def get_printer(self):
        return self.printer

    def get_name(self):
        return "mcu_box1"

    def get_mcu(self):
        return self

    def get_serial(self):
        return self._serial

    def is_fileoutput(self):
        return False

    def create_oid(self):
        return next(self.oids)

    def alloc_command_queue(self):
        return object()

    def add_config_cmd(self, cmd, is_init=False, on_restart=False):
        self.configured.append(cmd)

    def register_config_callback(self, callback):
        self.printer.register_event_handler("test:configure", callback)

    def get_enumerations(self):
        return {"i2c_bus": {"i2c3": 0}}

    def get_constants(self):
        return {}

    def estimated_print_time(self, eventtime):
        return eventtime - PRINT_OFFSET

    def lookup_command(self, msgformat, cq=None):
        return mcu.CommandWrapper(self, msgformat, cq)

    def try_lookup_command(self, msgformat):
        with contextlib.suppress(self._serial.parser.error):
            return self.lookup_command(msgformat)
        return None

    def lookup_query_command(self, msgformat, respformat, oid=None, cq=None, is_async=False):
        return mcu.CommandQueryWrapper(self, msgformat, respformat, oid, cq, is_async)


class HeaterPin:
    """The heater's MCU pin. The board turns it off once it has had no new output for the heater's limit, and when
    Klipper shuts down, which tells every board it still reaches."""

    def __init__(self, box):
        self.box = box
        self.sent = []
        self.limit = 0.

    def get_mcu(self):
        return self.box.board

    def setup_cycle_time(self, cycle_time, hardware_pwm=False):
        pass

    def setup_max_duration(self, limit):
        self.limit = limit

    def set_pwm(self, print_time, value):
        self.sent.append((print_time + PRINT_OFFSET, value))

    def output(self):
        now = self.box.reactor.now
        if self.box.shutdown is not None and not self.box.link.gone:
            return 0.
        when, value = next(((when, value) for when, value in reversed(self.sent) if when <= now), (0., 0.))
        return value if now < when + self.limit else 0.


class Box:
    """Klipper with one Box: its board, sensor, and heater, and air that full power holds 60 C above the room.

    `sensor` is the module with the sensor, QIDI's or Valve Oil's. The heater has vo_box_heater_refresh, which gives
    it the 5 s limit a Box heater has on a printer. With `heater` off, the sensor is a [temperature_sensor]'s."""

    command_error = config_error = CommandError

    def __init__(self, extras, sensor, *, heater=True, air=ROOM, humidity=40.5):
        self.extras = extras
        self.air, self.humidity = air, humidity
        self.reactor = Reactor(self._pass_time)
        self.handlers, self.objects = {}, {"gcode": self, "pins": self, "toolhead": self}
        self.console, self.crashes, self.shutdown = [], [], None
        # Each value the sensor gives, as (time, temperature).
        self.reports = []
        self.pin = None
        self.objects["configfile"] = types.SimpleNamespace(deprecate_mcu_code=lambda *args: None)
        self.objects["heater_bed"] = types.SimpleNamespace(heater_bed_state=0)
        self.chip, self.link = Chip(self), None
        self.link = Link(self)
        self.board = Board(self)
        mcu.get_printer_mcu = lambda printer, name: printer.board
        name = "heater_generic heater_box1" if heater else "temperature_sensor air"
        self.heaters = types.SimpleNamespace(heaters={}, factories={}, lookup_heater=self._lookup_heater)
        self.heaters.add_sensor_factory = self.heaters.factories.__setitem__
        self.objects["heaters"] = self.heaters
        sensor.load_config(Config(self, "aht20_f", {}))
        self.config = Config(self, name, OPTIONS)
        self.sensor = self.heaters.factories["AHT20_F"](self.config)
        self.heater = None
        if heater:
            self.pin = HeaterPin(self)
            self.heater = self.heaters.heaters["heater_box1"] = extras.heaters.Heater(self.config, self.sensor)
            self.objects["vo_box_heater_refresh"] = extras.refresh.load_config(Config(self, "", {}))
        else:
            self.sensor.setup_minmax(-100., 100.)
        report = self.heater.temperature_callback if heater else lambda read_time, temp: None

        def reported(read_time, temp):
            self.reports.append((self.reactor.now, temp))
            report(read_time, temp)
        self.sensor.setup_callback(reported)
        self.started = self.reactor.now
        self.reactor.register_timer(self._start, self.reactor.NOW)

    def _start(self, eventtime):
        # Klipper's MCU sets up its commands in its own klippy:connect, before anyone else's.
        for event in ("klippy:mcu_identify", "test:configure", "klippy:connect", "klippy:ready"):
            self.send_event(event)
        if self.heater is not None:
            self.reactor.register_timer(self._stats, self.reactor.NOW)
        return self.reactor.NEVER

    def _stats(self, eventtime):
        self.heater.stats(eventtime)
        return eventtime + 1.

    def _lookup_heater(self, name):
        if name not in self.heaters.heaters:
            raise CommandError(f"Unknown heater '{name}'")
        return self.heaters.heaters[name]

    def _pass_time(self, step):
        power = self.pin.output() if self.pin is not None else 0.
        self.air += (60. * power - (self.air - ROOM)) / 600. * step

    # Klipper's printer, pins, G-code and toolhead, as far as these use them.
    def get_reactor(self):
        return self.reactor

    def get_start_args(self):
        return {}

    def register_event_handler(self, event, callback):
        self.handlers.setdefault(event, []).append(callback)

    def send_event(self, event):
        for callback in self.handlers.get(event, []):
            callback()

    def add_object(self, name, value):
        self.objects[name] = value

    def lookup_object(self, name, default=Config._required):
        if name in self.objects or default is not Config._required:
            return self.objects.get(name, default)
        raise CommandError(f"Unknown config object '{name}'")

    def load_object(self, config, name):
        if name.startswith("verify_heater "):
            self.objects[name] = self.extras.verify_heater.load_config_prefix(Config(self, name, CHECK_OPTIONS))
        return self.objects.get(name)

    def is_shutdown(self):
        return self.shutdown is not None

    def invoke_shutdown(self, message):
        if self.shutdown is None:
            self.shutdown = message
            self.send_event("klippy:shutdown")

    def setup_pin(self, kind, pin):
        return self.pin

    def get_pin_resolver(self, chip):
        return types.SimpleNamespace(reserve_pin=lambda pin, reserved_by: None)

    def register_mux_command(self, *args, **kwargs):
        pass

    def respond_info(self, message, log=True):
        self.console.append(message)

    respond_raw = respond_info

    def get_position(self):
        return [0., 0., 0., 0.]

    # The test
    def run(self, seconds):
        """Run Klipper for SECONDS. An exception out of its main loop shuts it down, as Printer.run does."""
        end = self.reactor.now + seconds
        timer = self.reactor.register_timer(lambda eventtime: self.reactor.end() or self.reactor.NEVER, end)
        while self.reactor.now < end:
            try:
                self.reactor.run()
            except Exception as error:
                self.crashes.append(error)
                self.reactor.register_callback(
                    lambda eventtime: self.invoke_shutdown("Unhandled exception during run"))
        self.reactor.unregister_timer(timer)
        return self

    def status(self):
        name = "aht20_f " + ("heater_box1" if self.heater is not None else "air")
        return self.objects[name].get_status(self.reactor.now)

    def good_reports(self):
        return [(when, temp) for when, temp in self.reports if temp and temp == temp]


@contextlib.contextmanager
def quiet():
    """Klipper's log lines aren't what these tests look at."""
    logging.disable(logging.CRITICAL)
    try:
        yield
    finally:
        logging.disable(logging.NOTSET)


# What a comparison runs, with the replies that go wrong once the Box holds its heat. "for good" ones never stop.
SCENARIOS = {"good": [], **{f"{fault} once": [fault] for fault in FAULTS if fault != "link gone"},
             **{f"{fault} three times": [fault] * 3 for fault in ("busy", "garbled")},
             **{f"{fault} for good": [fault] * 1000 for fault in FAULTS}, "Klipper shuts down": ["no reply"] * 1000,
             "Klipper held for 4 s": [], "colder than it measures": []}
HELD = 50.
# Each reply's two 20-bit readings, temperature first: the ends, the values around a whole percent, and others.
READINGS = [(raw, raw ^ 0xfffff) for raw in (0x33333, 0x33334, 0x40000, 0x5c28f, 0x66666, 0x7ffff, 0x80000, 0x80001,
                                             0xabcde, 0xcafe5, 0xfffff)]
READINGS += [(0x60000 + 977 * step, 104857 * step // 10 % (1 << 20)) for step in range(40)]


def convert(box, temperature_raw, humidity_raw):
    """What a sensor makes of a reply with these readings: the temperature it gives the heater, and its status."""
    box.chip.read = lambda count: reply_bytes(temperature_raw, humidity_raw)
    before = len(box.reports)
    while len(box.reports) == before:
        box.run(.1)
    return [repr(box.reports[-1][1]), box.status()]


def observe(box, name):
    """Run SCENARIOS[name] on a Box and give what it did, times in seconds from the measurement that went wrong."""
    box.air = HELD - 1.
    box.run(2.)
    box.heater.set_temp(HELD)
    box.run(60.)
    before, sent = len(box.reports), len(box.link.sent)
    start = [seen if isinstance(seen, int) else seen.hex(" ") for when, seen in box.link.sent[:5]]
    if name == "colder than it measures":
        box.air = -45.
    box.chip.faults.extend(SCENARIOS[name])
    if name in ("link gone for good", "Klipper shuts down", "Klipper held for 4 s"):
        # In the wait before the read, so with a measurement under way.
        while box.link.sent[-1][1] != b"\xac\x33\x00" or len(box.link.sent) == sent:
            box.run(.05)
        if name == "Klipper held for 4 s":
            box.reactor.now += 4.
            box._pass_time(4.)
        elif name == "Klipper shuts down":
            box.chip.fault = "no reply"
            box.invoke_shutdown("Test shutdown")
        else:
            box.link.unplug()
    wrong = next((when for when, seen in box.link.sent[sent:] if seen == b"\xac\x33\x00"), None)
    if wrong is None:
        box.run(.8)
        wrong = next(when for when, seen in box.link.sent[sent:] if seen == b"\xac\x33\x00")
    first = {}
    highest = 0.
    while box.reactor.now < wrong + 30.:
        box.run(.01)
        since = round(box.reactor.now - wrong, 2)
        if since < .59:
            continue
        output = box.pin.output()
        if "output off after" not in first and not output:
            first["output off after"] = since
        if "heat ends after" not in first and not box.heater.target_temp:
            first["heat ends after"] = since
        if len(box.reports) > before:
            highest = max(highest, output)
    reports = [(when, temp) for when, temp in box.reports[before:] if when > wrong]
    good = [when for when, temp in reports if temp == temp and temp and abs(temp - HELD) < 5.]
    commands = [seen if isinstance(seen, int) else seen.hex(" ") for when, seen in box.link.sent[sent:]
                if when >= wrong][:16]
    result = {
        "commands at start": start, "commands": commands,
        "first reports": [repr(round(temp)) if temp == temp else "none" for when, temp in reports[:4]],
        "next good report after": round(good[0] - wrong, 2) if good else None,
        "output off after": first.get("output off after"), "heat ends after": first.get("heat ends after"),
        "full power": highest == 1., "console": box.console, "shutdown": box.shutdown,
        "crashes": [repr(error) for error in box.crashes], "status": box.status(),
    }
    if name == "good":
        result["seconds between reports"] = round((reports[20][0] - reports[0][0]) / 20, 2)
        result["options"] = {name: value for name, value in box.config.read.items() if name.startswith(("i2c", "aht"))}
        result["configured"] = box.board.configured
        result["report time"] = box.sensor.get_report_time_delta()
        result["pwm delay"] = box.heater.pwm_delay
        result["first report after"] = round(box.reports[0][0] - box.started, 2)
        del result["status"]
    return result
