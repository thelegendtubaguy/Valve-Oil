from __future__ import annotations

import logging
import os
import shutil
import tempfile
import time
import types
import unittest
from pathlib import Path

from installer.tests.klipper_fakes import PrintStats, Reactor, load_extra


# ------------------------------------------------------------- shared fakes
class SaveVariables:
    """Klipper's save_variables: the saved variables in allVariables, which its status reports as "variables"."""

    def __init__(self, variables):
        self.allVariables = variables
        self.status_reads = 0

    def get_status(self, eventtime=None):
        self.status_reads += 1
        return {"variables": self.allVariables}


class Gcode:
    """Klipper's gcode object, and the G-code command a handler is given: the console is one list."""

    def __init__(self):
        self.commands = {}
        self.console = []

    def register_command(self, name, callback, desc=None):
        self.commands[name] = callback

    def respond_info(self, message, log=True):
        self.console.append(message)

    def respond_raw(self, message):
        self.console.append(message)


class Printer:
    _RAISE = object()

    def __init__(self, log_file=None, objects=None):
        self.reactor = Reactor()
        self.gcode = Gcode()
        self.objects = {"gcode": self.gcode, **(objects or {})}
        self.event_handlers = {}
        self.start_args = {"log_file": str(log_file)} if log_file else {}
        self.state = "startup"

    def get_reactor(self):
        return self.reactor

    def get_start_args(self):
        return self.start_args

    def get_state_message(self):
        return "Printer is %s" % self.state, self.state

    def lookup_object(self, name, default=_RAISE):
        if name in self.objects:
            return self.objects[name]
        if default is self._RAISE:
            raise KeyError(name)
        return default

    def lookup_objects(self, module=None):
        return [(name, obj) for name, obj in self.objects.items()
                if module is None or name == module or name.startswith(module + " ")]

    def load_object(self, config, name, default=None):
        return self.objects.setdefault(name, object())

    def add_object(self, name, obj):
        self.objects[name] = obj

    def register_event_handler(self, event, callback):
        self.event_handlers.setdefault(event, []).append(callback)

    def send_event(self, event):
        # Klipper is in its new state by the time the handlers run.
        self.state = {"klippy:ready": "ready", "klippy:shutdown": "shutdown"}.get(event, self.state)
        for callback in list(self.event_handlers.get(event, [])):
            callback()

    def advance(self, seconds=0.):
        """Move the reactor clock, running each timer when it comes due."""
        reactor = self.reactor
        end = reactor.now + seconds
        while True:
            due = [timer for timer in reactor.timers if timer.waketime <= end]
            if not due:
                break
            timer = min(due, key=lambda timer: timer.waketime)
            reactor.now = max(reactor.now, timer.waketime)
            timer.waketime = timer.callback(reactor.now)
        reactor.now = end


class Config:
    """One section of printer.cfg, with sight of the others."""

    def __init__(self, printer, sections, name):
        self.printer, self.sections, self.name = printer, sections, name

    def get_printer(self):
        return self.printer

    def get_name(self):
        return self.name

    def get(self, option, default=None):
        return self.sections[self.name].get(option, default)

    def getint(self, option, default=None, minval=None):
        return int(self.get(option, default))

    def getfloat(self, option, default=None, minval=None):
        return float(self.get(option, default))

    def getboolean(self, option, default=None):
        return bool(self.get(option, default))


class KlippyLog(logging.Handler):
    """What reaches klippy.log."""

    def __init__(self):
        super().__init__()
        self.lines = []
        self.warnings = []
        self.failures = []

    def emit(self, record):
        line = record.getMessage()
        self.lines.append(line)
        if record.levelno >= logging.ERROR:
            self.failures.append(line)
        elif record.levelno >= logging.WARNING:
            self.warnings.append(line)


def klippy_log(test):
    """Gives a test the root logger, which Klipper, QIDI's code, and these modules all log through. A module that
    logs a failure of its own fails the test."""
    root = logging.getLogger()
    saved = root.level, root.handlers[:], root.filters[:]

    def restore():
        root.setLevel(saved[0])
        root.handlers[:], root.filters[:] = saved[1], saved[2]

    test.addCleanup(restore)
    log = KlippyLog()
    root.handlers[:], root.filters[:] = [log], []
    root.setLevel(logging.INFO)
    test.addCleanup(lambda: test.assertEqual(log.failures, []))
    return log


class Dmesg:
    """The module's `subprocess` on a printer whose kernel log holds these lines."""

    PIPE = DEVNULL = None

    def __init__(self, lines=()):
        self.lines = list(lines)
        self.runs = 0

    def run(self, command, **kwargs):
        self.runs += 1
        return types.SimpleNamespace(stdout="\n".join(self.lines).encode())


def new_home(test, prefix):
    home = Path(tempfile.mkdtemp(prefix=prefix))
    test.addCleanup(shutil.rmtree, home, ignore_errors=True)
    return home


# --------------------------------------------------------- box_link_monitor
ENABLE = "vo_box_link_monitor"
HEALTHY_LINK = {
    "bytes_retransmit": 9, "bytes_invalid": 0, "send_seq": 500, "receive_seq": 500, "retransmit_seq": 2,
    "ready_bytes": 0, "upcoming_bytes": 0, "rto": .025, "srtt": .001, "rttvar": 0., "mcu_awake": .002,
    "freq": 84000000, "adj": 84000010,
}
USB_DISCONNECT = "usb 1-1.2: USB disconnect, device number 5"


class Mcu:
    """Klipper's MCU as the link monitor uses it. Each MCU numbers its object ids from 0."""

    def __init__(self, name, has_reset_reason=True):
        self.stats = dict(HEALTHY_LINK)
        self.has_reset_reason = has_reset_reason
        self.oids = []
        self.queries = []
        self.responses = {}
        self.history = "%s: seq: 1f, get_clock" % name
        self._serial = types.SimpleNamespace(dump_debug=self.dump_debug)

    def create_oid(self):
        self.oids.append(len(self.oids))
        return self.oids[-1]

    def get_status(self, eventtime=None):
        return {"last_stats": dict(self.stats)}

    def try_lookup_command(self, msgformat):
        if not self.has_reset_reason:
            return None
        return types.SimpleNamespace(send=lambda data=(), **kwargs: self.queries.append(list(data)))

    def register_response(self, callback, name, oid=None):
        self.responses[name, oid] = callback

    def answer(self, reason):
        self.responses["reset_reason_return", self.oids[0]]({"oid": self.oids[0], "reason": reason.encode()})

    def dump_debug(self):
        if self.history is None:
            raise OSError("serial port closed")
        return self.history


class LinkPrinter:
    """A printer with two USB Boxes and the link monitor loaded, mid-print."""

    def __init__(self, test, variables, options=None):
        self.home = new_home(test, "vo-box-link-")
        self.logs = self.home / "printer_data" / "logs"
        self.logs.mkdir(parents=True)
        self.klippy_log = self.logs / "klippy.log"
        self.klippy_log.write_text("Stats 100.0: gcodein=0 mcu: mcu_awake=0.002\n", encoding="utf-8")
        klippy_log(test)
        self.mainboard, self.thr = Mcu("mcu"), Mcu("THR", has_reset_reason=False)
        self.box1, self.box2 = Mcu("mcu_box1"), Mcu("mcu_box2")
        self.mcus = [self.mainboard, self.thr, self.box1, self.box2]
        objects = {"mcu": self.mainboard, "mcu THR": self.thr, "mcu mcu_box1": self.box1, "mcu mcu_box2": self.box2,
                   "print_stats": PrintStats("printing")}
        self.variables = variables
        if variables is not None:
            objects["save_variables"] = self.save_variables = SaveVariables(variables)
        self.printer = Printer(self.klippy_log, objects)
        self.advance, self.send_event = self.printer.advance, self.printer.send_event
        self.module = load_extra("box_link_monitor")
        self.module.subprocess = self.dmesg = Dmesg(["eth0: Link is Up - 100Mbps", USB_DISCONNECT])
        section = "vo_box_link_monitor"
        self.monitor = self.module.load_config(Config(self.printer, {section: dict(options or {})}, section))
        test.addCleanup(lambda: self.send_event("klippy:disconnect"))

    def klippy_writes(self, *lines):
        with open(self.klippy_log, "a", encoding="utf-8") as handle:
            handle.write("".join(line + "\n" for line in lines))

    def log(self):
        path = self.logs / "vo_box_link.log"
        return path.read_text(encoding="utf-8") if path.exists() else ""


class BoxLinkMonitorTest(unittest.TestCase):
    def test_nothing_is_written_and_no_mcu_is_asked_anything_until_the_saved_variable_is_on(self) -> None:
        for variables in (None, {}, {ENABLE: 0}, {ENABLE: "0"}, {ENABLE: False}, {ENABLE: "off"}):
            with self.subTest(variables=variables):
                printer = LinkPrinter(self, variables)

                printer.send_event("klippy:connect")
                printer.advance(600.)
                printer.box1.stats["bytes_retransmit"] = 4242
                printer.klippy_writes("Lost communication with MCU 'mcu_box1'")
                printer.advance(5.)
                printer.send_event("klippy:shutdown")
                printer.send_event("klippy:disconnect")

                self.assertEqual(os.listdir(printer.logs), ["klippy.log"])
                self.assertEqual([mcu.queries for mcu in printer.mcus], [[], [], [], []])
                self.assertEqual(printer.dmesg.runs, 0)

    def test_the_sample_each_second_reads_the_saved_variables_without_asking_save_variables_for_its_status(self) -> None:
        # QIDI's save_variables copies about 100 defaults into its status on every call.
        printer = LinkPrinter(self, {ENABLE: 1})
        printer.send_event("klippy:connect")
        printer.advance(60.)

        self.assertIn("enabled via saved variable", printer.log())
        self.assertEqual(printer.save_variables.status_reads, 0)

    def test_saved_variable_turns_recording_on_and_off_without_a_restart(self) -> None:
        for value in (1, "1", True, "true"):
            with self.subTest(value=value):
                printer = LinkPrinter(self, {ENABLE: 0})
                printer.send_event("klippy:connect")
                printer.advance(5.)

                printer.variables[ENABLE] = value
                printer.advance(2.)
                self.assertTrue(printer.log())

                printer.variables[ENABLE] = 0
                printer.advance(2.)
                stopped = printer.log()
                printer.box1.stats["bytes_retransmit"] = 4242
                printer.klippy_writes("Lost communication with MCU 'mcu_box1'")
                printer.advance(600.)
                printer.send_event("klippy:shutdown")
                self.assertEqual(printer.log(), stopped)

    def test_link_counter_changes_are_recorded_for_the_mcu_they_happen_on(self) -> None:
        printer = LinkPrinter(self, {ENABLE: 1})
        printer.advance(3.)
        steady = printer.log()
        printer.advance(5.)
        self.assertEqual(printer.log(), steady)

        printer.box2.stats["bytes_retransmit"] = 4242
        printer.advance(1.)

        added = printer.log()[len(steady):]
        self.assertIn("4242", added)
        self.assertIn("mcu_box2", added)
        self.assertNotIn("mcu_box1", added)

    def test_first_link_failure_of_a_connection_saves_each_boxes_message_history_and_the_usb_kernel_lines(self) -> None:
        # Klipper writes an MCU's message history to klippy.log only when that MCU reports a shutdown, which a Box
        # that dropped off USB never does.
        failures = (
            "Got EOF when reading from device",
            "Timeout with MCU 'mcu_box1' (eventtime=1234.5)",
            "Lost communication with MCU 'mcu_box1'",
            "MCU 'mcu_box1' shutdown: Timer too close",
        )
        for failure in failures:
            with self.subTest(failure=failure):
                printer = LinkPrinter(self, {ENABLE: 1})
                histories = (printer.box1.history, printer.box2.history)
                printer.send_event("klippy:connect")
                printer.advance(3.)
                self.assertNotIn(printer.box1.history, printer.log())

                printer.klippy_writes("Stats 104.0: gcodein=0 mcu_box1: bytes_retransmit=9", failure)
                printer.advance(1.)
                log = printer.log()
                self.assertIn(failure, log)
                self.assertEqual([log.count(history) for history in histories], [1, 1])
                self.assertIn(USB_DISCONNECT, log)
                self.assertNotIn("gcodein", log)
                self.assertNotIn("eth0", log)

                # What the Boxes exchange after the first failure is not what led to it.
                printer.klippy_writes("Lost communication with MCU 'mcu_box2'")
                printer.advance(1.)
                log = printer.log()
                self.assertIn("'mcu_box2'", log)
                self.assertEqual([log.count(history) for history in histories], [1, 1])

                printer.send_event("klippy:connect")
                printer.klippy_writes(failure)
                printer.advance(1.)
                self.assertEqual([printer.log().count(history) for history in histories], [2, 2])

    def test_each_mcu_is_asked_its_reset_reason_once_after_connecting_and_answers_under_its_own_name(self) -> None:
        printer = LinkPrinter(self, {ENABLE: 1})
        asked = (printer.mainboard, printer.box1, printer.box2)
        # An MCU allocates only the object ids made while printer.cfg loads.
        self.assertEqual([mcu.oids for mcu in printer.mcus], [[0], [0], [0], [0]])
        # MCU command dictionaries are loaded only once Klipper has identified the MCUs.
        printer.advance(3.)
        self.assertEqual([mcu.queries for mcu in printer.mcus], [[], [], [], []])

        printer.send_event("klippy:connect")
        printer.advance(60.)
        self.assertEqual([mcu.oids for mcu in printer.mcus], [[0], [0], [0], [0]])
        self.assertEqual([mcu.queries for mcu in asked], [[[0]], [[0]], [[0]]])
        # THR's firmware has no such command.
        self.assertEqual(printer.thr.queries, [])

        # Both Boxes hold the same object id.
        printer.box2.answer("IndependentWatchdog")
        printer.box1.answer("PowerOn")
        lines = printer.log().splitlines()
        watchdog = [line for line in lines if "IndependentWatchdog" in line]
        power_on = [line for line in lines if "PowerOn" in line]
        self.assertEqual(len(watchdog), 1)
        self.assertIn("mcu_box2", watchdog[0])
        self.assertEqual(len(power_on), 1)
        self.assertIn("mcu_box1", power_on[0])

    def test_full_log_moves_to_a_single_backup_while_klipper_runs(self) -> None:
        # Klipper can run for weeks between restarts, and every MCU's message counters move each second.
        cap = 64 * 1024  # the smallest the option takes
        printer = LinkPrinter(self, {ENABLE: 1}, options={"max_log_bytes": cap})
        printer.send_event("klippy:connect")
        for _ in range(600):
            for mcu in printer.mcus:
                mcu.stats["send_seq"] += 1
                mcu.stats["receive_seq"] += 1
            printer.advance(1.)

        self.assertEqual(sorted(os.listdir(printer.logs)), ["klippy.log", "vo_box_link.log", "vo_box_link.log.1"])
        for name in ("vo_box_link.log", "vo_box_link.log.1"):
            self.assertLess((printer.logs / name).stat().st_size, cap + 1024)
        self.assertIn("send_seq", printer.log())

    def test_shutdown_records_the_final_link_counters_and_failure_even_if_the_lost_box_cannot_be_read(self) -> None:
        printer = LinkPrinter(self, {ENABLE: 1})
        printer.send_event("klippy:connect")
        printer.advance(3.)
        before = printer.log()

        # Klipper shuts down the moment it loses the Box, before the monitor samples again.
        printer.box1.stats["bytes_retransmit"] = 4242
        printer.box1.history = None
        printer.klippy_writes("Lost communication with MCU 'mcu_box1'")
        printer.send_event("klippy:shutdown")
        printer.send_event("klippy:disconnect")

        added = printer.log()[len(before):]
        self.assertIn("4242", added)
        self.assertIn("Lost communication with MCU 'mcu_box1'", added)
        self.assertIn(printer.box2.history, added)
        self.assertIn(USB_DISCONNECT, added)


# ------------------------------------------------------ box_mcu_temperature
class SensorConfig:
    """Klipper's configfile.ConfigWrapper over a section a module wrote itself."""

    def __init__(self, printer, fileconfig, access_tracking, section):
        self.section = section
        self.options = dict(fileconfig.items(section))

    def get_name(self):
        return self.section


def box_chip_sensors(*mcus):
    """The temperature sensors the module adds to a printer configured with these MCUs, by name."""
    extras = types.ModuleType("extras")
    extras.__path__ = []
    # Klipper's temperature_sensor builds the sensor from its config section; the section stands in for it here.
    extras.temperature_sensor = types.SimpleNamespace(load_config_prefix=lambda config: config)
    configfile = types.SimpleNamespace(ConfigWrapper=SensorConfig)
    module = load_extra("box_mcu_temperature", "extras.vo_box_mcu_temperature",
                        stand_ins={"extras": extras, "configfile": configfile})
    printer = Printer(objects={name: object() for name in mcus})
    section = "vo_box_mcu_temperature"
    module.load_config(Config(printer, {section: {}}, section))
    return {name: sensor.options for name, sensor in printer.lookup_objects("temperature_sensor")}


class BoxMcuTemperatureTest(unittest.TestCase):
    def test_each_configured_box_mcu_gets_a_chip_temperature_sensor(self) -> None:
        # QIDI rewrites box.cfg for however many Boxes it finds, so the Box MCUs differ from printer to printer.
        printers = (
            (("mcu", "mcu THR"), {}),
            (("mcu", "mcu THR", "mcu mcu_box1"), {"temperature_sensor Box1_MCU": "mcu_box1"}),
            (("mcu", "mcu mcu_box2", "mcu mcu_box1", "mcu THR", "mcu mcu_box4"),
             {"temperature_sensor Box1_MCU": "mcu_box1", "temperature_sensor Box2_MCU": "mcu_box2",
              "temperature_sensor Box4_MCU": "mcu_box4"}),
        )
        for mcus, expected in printers:
            with self.subTest(mcus=mcus):
                sensors = box_chip_sensors(*mcus)

                self.assertEqual({name: options["sensor_mcu"] for name, options in sensors.items()}, expected)
                self.assertEqual({options["sensor_type"] for options in sensors.values()},
                                 {"temperature_mcu"} if expected else set())

    def test_box_chip_sensors_have_no_temperature_limits(self) -> None:
        # Klipper shuts down when a sensor reads outside its min_temp and max_temp.
        for options in box_chip_sensors("mcu", "mcu mcu_box1", "mcu mcu_box2").values():
            self.assertNotIn("min_temp", options)
            self.assertNotIn("max_temp", options)


if __name__ == "__main__":
    unittest.main()
