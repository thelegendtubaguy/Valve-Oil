"""Valve Oil's closed_loop module for the Max 4's X and Y motor drivers (klipper/klippy/extras/closed_loop.py): how the
drivers are set up as Klipper starts, what the poll asks and publishes, faults, commands and firmware updates. Homes are
in test_closed_loop_homing.py. The drivers are closed_loop_drivers.py's, and closed_loop_frames.json is what QIDI's
module was recorded doing."""
from __future__ import annotations

import ast
import configparser
import hashlib
import json
import logging
import re
import tempfile
import types
import unittest
from pathlib import Path

from installer.runtime import closed_loop_firmware
from installer.tests.helpers import REPO_ROOT, temp_path
from installer.tests.klipper.closed_loop_drivers import (ADDRS, HARDWARE_1_3, VERSION_13, VERSION_15, Driver, Printer,
                                                         driver_module, frame)

FRAMES = json.loads(Path(__file__).with_name("closed_loop_frames.json").read_text(encoding="utf-8"))
STOCK = {"run_current": 1500, "hold_current": 800, "home_current": 700, "microstep": 32, "query_cycle": 10,
         "homing_trigger_sval": 400, "homing_trigger_eval": 4, "trigger_current": 400, "trigger_time": 2,
         "trigger_speed": 50, "debug_mode": False}
SETTERS = {0x51, 0x93, 0x88, 0x83, 0x84}
GONE = {"DEBUG_CL", "ENTER_DEBUG_MODE", "EXIT_DEBUG_MODE", "TEST_READ_DATA", "COMP_CODER", "CLEAR_CODER"}
CL_INTERFACES = {"RESET_MOTOR_POSITION_ERROR", "stepper_param"}


class _Misses(logging.Handler):
    """How many status requests in a row each driver left unanswered, which klippy.log says."""

    def __init__(self):
        super().__init__()
        self.missed = {}

    def emit(self, record):
        said = re.match(r"closed_loop (.): (?:no answer to (\d+)|answers again)", record.getMessage())
        if said:
            self.missed[said[1]] = int(said[2] or 0)


MISSES = _Misses()


def setUpModule():
    driver_module()     # Skips it all without the library
    logging.getLogger().addHandler(MISSES)
    logging.getLogger().setLevel(logging.INFO)


def tearDownModule():
    logging.getLogger().removeHandler(MISSES)
    logging.getLogger().setLevel(logging.WARNING)


def missed(axis="x"):
    return MISSES.missed.get(axis, 0)


def load(printer=None, **options):
    """A printer with both drivers' sections loaded, before Klipper connects."""
    printer = printer or Printer()
    MISSES.missed.clear()
    for axis, addr in ADDRS.items():
        printer.load(driver_module(), "closed_loop " + axis, addr=addr, **{**STOCK, **options})
    return printer


def started(drivers=None, **options):
    return load(Printer(drivers) if drivers else None, **options).start()


def drivers(**changes):
    """Both drivers, with attributes changed on both."""
    pair = {axis: Driver(axis) for axis in ADDRS}
    for driver in pair.values():
        for name, value in changes.items():
            setattr(driver, name, value)
    return pair


def status(printer, axis="x"):
    return printer.objects["closed_loop " + axis].get_status(0.)


def sent(printer, axis="x", since=0.):
    return [data.hex(" ") for when, data in printer.bus.sent if data[1] == ADDRS[axis] and when >= since]


class LoadTest(unittest.TestCase):
    def test_the_stock_sections_of_every_firmware_load_with_no_option_unread(self) -> None:
        configs = sorted((REPO_ROOT / "installer/stock/qidi-max4-defaults/firmwares").glob("*/config/printer.cfg"))
        self.assertGreater(len(configs), 1)
        for path in configs:
            parsed = configparser.RawConfigParser(strict=False, inline_comment_prefixes=(";", "#"))
            text = path.read_text(encoding="utf-8")
            parsed.read_string(text[text.index("[closed_loop x]"):text.index("[stepper_x]")])
            with self.subTest(firmware=path.parts[-3]):
                printer = Printer()
                for axis in ADDRS:
                    section = "closed_loop " + axis
                    printer.load(driver_module(), section, **parsed[section])
                    self.assertEqual({name for name in parsed[section] if (section, name) not in printer.options_read},
                                     set())
                printer.start()
                self.assertEqual(status(printer)["stepper_state"], "idle")

    def test_options_out_of_range_are_refused(self) -> None:
        for name, value in (("run_current", 3001), ("hold_current", 3001), ("home_current", -1), ("microstep", 256),
                            ("homing_trigger_sval", 65536), ("homing_trigger_eval", 256)):
            with self.subTest(option=name), self.assertRaisesRegex(configparser.Error, name):
                load(**{name: value})

    def test_options_at_0(self) -> None:
        stock = [0x51, 0x93, 0x88, 0x83, 0x84]
        for option, left_out in (({"run_current": 0}, 0x83), ({"home_current": 0}, 0x93), ({"microstep": 0}, 0x84),
                                 ({"homing_trigger_sval": 0}, 0x51), ({"homing_trigger_eval": 0}, None)):
            with self.subTest(option=option):
                printer = started(**option)
                self.assertEqual([code for code in printer.bus.functions("x") if code in SETTERS],
                                 [code for code in stock if code != left_out])
                self.assertTrue(printer.objects["closed_loop x"].is_set_up())
        self.assertIn("fa 01 51 01 90 00 dd", sent(printer))

    def test_the_status_is_whole_before_klipper_connects(self) -> None:
        recorded = {**FRAMES["start"]["both_answer"]["status"], "valve_oil_firmware": False}
        self.assertEqual(status(load()), {**recorded, "stepper_state": "not ready", "stepper_version": None,
                                          "stepper_hd_version": None, "version_ok": False, "temperature": None,
                                          "stored_faults": None})

    def test_what_loading_tells_the_bus(self) -> None:
        self.assertEqual(load().bus.name2addr, ADDRS)
        printer = Printer()
        printer.load(driver_module(), "closed_loop x", addr=1, **STOCK)
        with self.assertRaisesRegex(configparser.Error, "addr 1 can't be used: another driver has that address"):
            printer.load(driver_module(), "closed_loop y", addr=1, **STOCK)


class CommandTest(unittest.TestCase):
    """Each command's frames against the recording of QIDI's module."""

    def unpolled(self, *args):
        printer = started(*args)
        for axis in ADDRS:
            printer.objects["closed_loop " + axis].homes = 1
        return printer

    def lines(self, printer, line):
        before, said = len(printer.bus.sent), len(printer.console)
        printer.gcode(line)
        return [data.hex(" ") for _, data in printer.bus.sent[before:]], printer.console[said:]

    def test_frames_on_hardware_9_1(self) -> None:
        printer = self.unpolled()
        # stepper_param is the recording's cases for STEPPER itself.
        self.assertEqual(set(FRAMES["commands"]) - GONE - CL_INTERFACES, {
            command for command in printer.gcode_dispatch.mux_commands if not command.startswith("UPGRADE_MOTOR")})
        checked = refused = 0
        for command, recorded in FRAMES["commands"].items():
            if command in GONE | CL_INTERFACES or command in ("SET_QUERY_CYCLE", "SET_RESET_MOTOR"):
                continue
            for case in recorded["cases"]:
                values = [word.split("=") for word in case["line"].split()[2:]]
                too_high = "CURRENT" in command and "TRIGGER" not in command and any(
                    value.isdigit() and int(value) > 3000 for _, value in values)
                not_a_duty = command == "SET_MINIMUM_PULSE_DUTY" and values and values[0][1] not in "0 4 20 40".split()
                with self.subTest(line=case["line"]):
                    if case.get("error") or too_high or not_a_duty:
                        before = len(printer.bus.sent)
                        with self.assertRaisesRegex(printer.command_error, command):
                            printer.gcode(case["line"])
                        self.assertEqual(len(printer.bus.sent), before)
                        refused += 1
                        continue
                    frames = list(case["frames"])
                    if command == "SET_OPERATING_CURRENT":
                        frames.remove("fa 01 00 83 7e")
                    if command != "SET_HOMING_STATE":
                        # As after a home, which leaves homing state.
                        printer.gcode("SET_HOMING_STATE STEPPER=x VALUE=2").run(1.)
                    self.assertEqual(self.lines(printer, case["line"])[0], frames)
                    printer.run(1.)
                    checked += 1
        self.assertGreater(checked, 100)
        self.assertGreater(refused, 40)
        self.assertEqual(printer.shutdowns, [])

    def test_frames_on_hardware_1_3(self) -> None:
        printer = self.unpolled(drivers(version=HARDWARE_1_3))
        for command, (frames, _, _) in FRAMES["hardware_1_3"]["commands"].items():
            name, _, values = command.partition(" ")
            if name in GONE or name == "SET_RESET_MOTOR":
                continue
            with self.subTest(command=command):
                if name != "SET_HOMING_STATE":
                    printer.gcode("SET_HOMING_STATE STEPPER=x VALUE=2").run(1.)
                frames = [data for data in frames if name != "SET_OPERATING_CURRENT" or data != "fa 01 00 83 7e"]
                self.assertEqual(self.lines(printer, "%s STEPPER=x %s" % (name, values))[0], frames)
                printer.run(1.)

    def test_settings_at_start_on_hardware_1_3(self) -> None:
        for options, frames in FRAMES["hardware_1_3"]["options"].items():
            options = ast.literal_eval(options)
            if options.get("microstep") == 256:
                continue
            with self.subTest(options=options):
                printer = started(drivers(version=HARDWARE_1_3), **options)
                self.assertEqual([data for data in sent(printer) if data[6:8] in ("a0", "a1", "a2", "a3", "a4")],
                                 frames)
                self.assertTrue(printer.objects["closed_loop x"].is_set_up())

    def test_a_setting_isnt_written_while_the_driver_may_be_on_homing_current(self) -> None:
        # A driver stores its live run current with any setting it stores.
        printer = started()
        x = printer.drivers["x"]
        printer.gcode("SET_HOMING_STATE STEPPER=x VALUE=1").run(1.)
        self.assertEqual(x.live["run_current"], 700)
        since = printer.reactor.now
        printer.gcode("SET_STALL_TOLERANCE STEPPER=x VALUE=500").run(1.)
        # Leaving homing state brings back an older run current, so the right one follows.
        self.assertEqual(printer.bus.functions("x", since), [0x55, 0x89, 0x83])
        self.assertEqual((x.saved["run_current"], x.saved["stall"]), (1500, 500))
        # The frame that ends homing state is lost, so nothing says the driver left it.
        printer.gcode("SET_HOMING_STATE STEPPER=x VALUE=1").run(1.)
        x.drop = [0x55]
        printer.gcode("SET_HOMING_STATE STEPPER=x VALUE=2").run(1.)
        printer.gcode("SET_STALL_TOLERANCE STEPPER=x VALUE=600").run(1.)
        self.assertEqual((x.saved["run_current"], x.saved["stall"]), (1500, 600))
        # A driver that never confirms it gets no setting.
        printer.gcode("SET_HOMING_STATE STEPPER=x VALUE=1").run(1.)
        x.drop = [0x55] * 3
        printer.gcode("SET_STALL_TOLERANCE STEPPER=x VALUE=700").run(1.)
        self.assertEqual((x.saved["run_current"], x.saved["stall"]), (1500, 600))
        self.assertIn("SET_STALL_TOLERANCE wasn't sent, since the X motor's driver isn't answering",
                      printer.console[-1])

    def test_an_earlier_frames_acknowledgement_doesnt_let_a_setting_through(self) -> None:
        # The frame that leaves homing state is lost while the one that entered it is still being acknowledged.
        printer = started()
        x = printer.drivers["x"]
        x.delays[0x55] = .1
        receive, lost = x.receive, []

        def lose_the_first(request):
            if request[2:4] == b"\x55\x02" and not lost:
                lost.append(request)
                return None
            return receive(request)
        x.receive = lose_the_first
        printer.gcode("SET_HOMING_STATE STEPPER=x VALUE=1\nSET_STALL_TOLERANCE STEPPER=x VALUE=500").run(3.)
        self.assertEqual(len(lost), 1)
        self.assertEqual((x.saved["run_current"], x.saved["stall"]), (1500, 500))

    def test_a_console_run_current_survives_a_setting_sent_after_a_silence(self) -> None:
        printer = started()
        x = printer.drivers["x"]
        printer.gcode("SET_HOMING_STATE STEPPER=x VALUE=1\nG4 P100\nSET_HOMING_STATE STEPPER=x VALUE=2\nG4 P100\n"
                      "SET_OPERATING_CURRENT STEPPER=x VALUE=1200").run(1.)
        x.silent = True
        printer.run(45.)
        x.silent = False
        printer.run(11.)
        # It may have rebooted into anything, so it's told to leave homing state first.
        since = printer.reactor.now
        printer.gcode("EXIT_ENFORCE_MODE STEPPER=x").run(1.)
        self.assertEqual(printer.bus.functions("x", since), [0x55, 0x82, 0x83])
        self.assertEqual((x.live["run_current"], x.saved["run_current"]), (1200, 1500))

    def test_a_lost_reboot_is_sent_again(self) -> None:
        for lost, boots, sent_times in (("request", 1, 2), ("acknowledgement", 1, 1), ("nothing", 1, 1)):
            with self.subTest(lost=lost):
                printer = started()
                x = printer.drivers["x"]
                if lost == "request":
                    x.drop = [0x41]
                elif lost == "acknowledgement":
                    x.unanswered = {0x41}
                since = printer.reactor.now
                printer.gcode("SET_RESET_MOTOR STEPPER=x").run(8.)
                self.assertEqual((x.update().boots, printer.bus.functions("x", since).count(0x41)), (boots, sent_times))

    def test_a_driver_with_a_fault_at_start_that_misses_its_reboot(self) -> None:
        pair = drivers()
        pair["y"].fault, pair["y"].held, pair["y"].drop = 9, True, [0x41]
        printer = started(pair)
        self.assertEqual((pair["y"].update().boots, printer.bus.functions("y").count(0x41)), (0, 2))
        printer.run(60.)
        self.assertEqual((pair["y"].update().boots, printer.shutdowns), (1, []))

    def test_query_cycle(self) -> None:
        printer = started(query_cycle=1)
        for value, asked in ((None, 15), (1.5, 15), (3, 10)):
            if value is not None:
                printer.gcode("SET_QUERY_CYCLE STEPPER=x VALUE=%s" % value)
            if value == 1.5:
                self.assertIn("2.0", printer.console[-1])
            printer.run(6.)
            since = printer.reactor.now
            printer.run(30.)
            self.assertAlmostEqual(printer.bus.functions("x", since).count(0x37), asked, delta=1)

    def test_reset_motor_reboots_and_the_next_command_waits(self) -> None:
        printer = started()
        since = printer.reactor.now
        printer.gcode("SET_RESET_MOTOR STEPPER=x\nSET_STALL_TOLERANCE STEPPER=x VALUE=500").run(1.)
        self.assertEqual(sent(printer, since=since)[0], "fa 01 41 3c")
        after = [when for when, data in printer.bus.sent if when > since and data[1] == 1]
        self.assertGreaterEqual(min(after) - since, 5.)
        self.assertEqual(printer.drivers["x"].live["stall"], 500)
        self.assertFalse(printer.objects["closed_loop x"].is_set_up())

    def test_firmware_of_hardware_1_3_isnt_written(self) -> None:
        printer = started()
        since = printer.reactor.now
        printer.gcode("UPGRADE_MOTOR_V13 STEPPER=x FILE=/home/qidi/update/fw.bin")
        self.assertIn("doesn't write this driver's firmware", printer.console[-1])
        self.assertEqual(printer.bus.functions(since=since), [])


class Api:
    """closed_loop_firmware's KlipperAPI on the simulated printer."""

    def __init__(self, printer):
        self.printer, self.output, self.restarts = printer, printer.console, 0

    def state(self):
        return self.printer.state

    def firmware_restart(self, **_):
        self.restarts += 1
        return True

    def call(self, method, params=None, **_):
        return {"status": {"configfile": {"settings": {"closed_loop x": {"query_cycle": 10}}}}}

    def gcode(self, script, **_):
        self.printer.gcode(script)

    def query(self, *names):
        return json.loads(json.dumps({name: self.printer.objects[name].get_status(0.) for name in names}))


class UpdateTest(unittest.TestCase):
    """UPGRADE_MOTOR. The motor tests (installer/tests/motors) hold what it sends against QIDI's module."""

    SIZE = 116736

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.image = self.folder / "driver.bin"
        self.image.write_bytes(bytes(at * 7 & 255 for at in range(self.SIZE)))

    def printer(self, *args):
        printer = started(*args)
        self.cleared, self.stopped = [], []
        printer.objects["toolhead"] = types.SimpleNamespace(
            wait_moves=lambda: None,
            get_kinematics=lambda: types.SimpleNamespace(clear_homing_state=self.cleared.append))
        enable = printer.objects["stepper_enable"]
        enable.set_motors_enable = lambda names, on: (self.stopped.extend(names), [
            enable.lines[name].set(on) for name in names])
        received, packets = bytearray(), []

        def loader(data):
            received.extend(data)
            size = {1: 133, 2: 1029}.get(received[0], 1)
            if len(received) < size:
                return b""
            packets.append(bytes(received[:size]))
            del received[:size]
            if len(packets) % 117 == 0:
                driver = next(each for each in printer.drivers.values() if each.in_loader)
                printer.bus._at(.01, lambda: driver.boot(after=3.))
            return b"\x06"
        printer.bus.loader, self.packets = loader, packets
        return printer

    def line(self, path=None, axis="x"):
        return "UPGRADE_MOTOR STEPPER=%s FILE=%s" % (axis, path or self.image)

    def status(self, printer, axis="x"):
        return printer.objects["closed_loop " + axis].get_status(printer.reactor.monotonic())

    def test_the_installer_updates_both_drivers(self) -> None:
        printer = self.printer(drivers(version=VERSION_13)).run(20.)
        for driver in printer.drivers.values():
            boot = driver.boot
            driver.boot = lambda after=0., driver=driver, boot=boot: (setattr(driver, "version", VERSION_15), boot(after))
        api, said = Api(printer), []
        result = closed_loop_firmware.update_drivers(
            api=api, image=self.image, size=self.SIZE, sha256=hashlib.sha256(self.image.read_bytes()).hexdigest(),
            target="03.01.10.15", previous=("03.01.10.13",), state={}, attempt="1", save=lambda: None,
            reporter=types.SimpleNamespace(line=said.append), sleep=printer.run, clock=printer.reactor.monotonic)
        self.assertEqual((result.outcome, result.flashed, api.restarts), ("flashed", ["x", "y"], 0), said)
        self.assertEqual({status(printer, axis)["stepper_version"] for axis in ADDRS}, {"03.01.10.15"})
        self.assertEqual((len(self.packets), [line for line in said if "didn't finish" in line]), (2 * 117, []))

    def test_valve_oils_firmware_is_told_from_qidis_of_the_same_version(self) -> None:
        printer = self.printer()
        x = printer.drivers["x"]
        boot = x.boot
        x.boot = lambda after=0.: (setattr(x, "version", bytes((0x91, 0x0a, 0x01, 0x0f))), boot(after))
        self.assertIs(self.status(printer)["valve_oil_firmware"], False)
        printer.gcode(self.line()).run(70.)
        said = self.status(printer)
        self.assertEqual((said["stepper_version"], said["valve_oil_firmware"]), ("03.01.10.15", True))
        self.assertIs(self.status(printer, "y")["valve_oil_firmware"], False)

    def test_a_driver_is_written_and_set_up_again(self) -> None:
        printer = self.printer()
        printer.drivers["x"].saved["run_current"] = 700
        driver, restarted = printer.drivers["x"], []
        printer.register_event_handler("closed_loop:driver_restart", restarted.append)
        printer.gcode(self.line())
        self.assertEqual((self.stopped, self.cleared, restarted), (["stepper_x", "stepper_y"], ["xy"], ["x"]))
        said = self.status(printer)
        self.assertEqual((said["stepper_state"], said["upgrade_status"]["is_upgrading"],
                          said["upgrade_status"]["status"]), ("upgrading", True, "in_progress"))
        self.assertEqual(printer.bus.module.get_status(0), {"upgrading_addrs": [1]})
        self.assertFalse(self.status(printer, "y")["upgrade_status"]["is_upgrading"])
        seen = []
        while self.status(printer)["upgrade_status"]["is_upgrading"]:
            seen.append(self.status(printer)["upgrade_status"]["percentage"])
            printer.run(.5)
            self.assertLess(len(seen), 200)
        # The version it had before doesn't stand for the one it has now
        said = self.status(printer)
        self.assertEqual(said["upgrade_status"], {"is_upgrading": False, "percentage": 100., "status": "success"})
        self.assertEqual(seen, sorted(seen))
        self.assertGreater(len(set(seen)), 20)
        printer.run(20.)
        said = self.status(printer)
        self.assertEqual((said["stepper_state"], said["stepper_version"], said["version_ok"]),
                         ("idle", "03.01.10.15", True))
        self.assertEqual(driver.live["run_current"], 1500)
        self.assertEqual(b"".join(packet[3:-2] for packet in self.packets if len(packet) == 1029),
                         self.image.read_bytes())
        self.assertEqual((printer.bus.passing, printer.bus.baud), (0, 38400))
        self.assertFalse(any(each.silenced for each in printer.drivers.values()))
        self.assertEqual(printer.bus.module.get_status(0), {"upgrading_addrs": []})
        self.assertIn("firmware was written", "\n".join(printer.console))
        printer.call(printer.objects["closed_loop x"].check_before_home)

    def test_the_version_is_gone_as_soon_as_it_is_over(self) -> None:
        printer = self.printer()
        seen = []
        closed_loop = printer.objects["closed_loop x"]
        tell = closed_loop._tell
        closed_loop._tell = lambda *args: (tell(*args), seen.append(dict(closed_loop.get_status())))
        printer.gcode(self.line()).run(60.)
        over = next(each for each in seen if each["upgrade_status"]["status"] == "success")
        self.assertEqual((over["stepper_version"], over["version_ok"]), (None, False))

    def test_nobody_else_gets_on_the_bus_meanwhile(self) -> None:
        printer = self.printer()
        printer.gcode(self.line()).run(2.)
        self.assertTrue(printer.bus.passing)
        for axis in ADDRS:
            with self.assertRaisesRegex(printer.command_error, "being written"):
                printer.call(printer.objects["closed_loop " + axis].check_before_home)
        with self.assertRaisesRegex(printer.command_error, "being written"):
            printer.gcode("SET_HOMING_STATE STEPPER=y VALUE=1")
        printer.gcode(self.line(axis="y"))
        self.assertIn("already", printer.console[-1])
        module = printer.bus.module
        self.assertIsNone(printer.call(lambda: module.request(module.frame(3, 0x37)).wait()))
        printer.run(60.)
        self.assertEqual(self.status(printer)["upgrade_status"]["status"], "success")
        self.assertNotIn(b"\xfa\x03", bytes(printer.bus.passed[:200]))

    def test_a_restart_waits_until_it_is_over(self) -> None:
        printer = self.printer()
        printer.gcode(self.line()).run(2.)
        printer.call(printer.send_event, "gcode:request_restart", 0.)
        self.assertEqual((printer.bus.passing, self.status(printer)["upgrade_status"]["status"]), (0, "success"))

    def test_a_loader_that_says_nothing_ends_it_and_it_can_run_again(self) -> None:
        printer = self.printer()
        answers, printer.bus.loader = printer.bus.loader, lambda data: b""
        printer.gcode(self.line()).run(40.)
        self.assertEqual(self.status(printer)["upgrade_status"]["status"], "timeout")
        self.assertEqual((printer.bus.passing, printer.bus.baud, self.status(printer)["stepper_version"]),
                         (0, 38400, None))
        self.assertIn("nothing was written", "\n".join(printer.console))
        self.assertEqual((self.status(printer, "y")["stepper_state"], printer.state), ("idle", "ready"))
        printer.bus.loader = answers
        printer.gcode(self.line()).run(60.)
        self.assertEqual(self.status(printer)["upgrade_status"]["status"], "success")
        self.assertEqual(self.status(printer)["stepper_version"], "03.01.10.15")

    def test_a_shutdown_ends_it(self) -> None:
        printer = self.printer()
        printer.gcode(self.line()).run(2.)
        printer.call(printer.invoke_shutdown, "M112")
        printer.run(5.)
        self.assertEqual(self.status(printer)["upgrade_status"]["status"], "timeout")
        self.assertEqual(printer.shutdowns, ["M112"])

    def test_what_cant_be_used_is_refused_and_nothing_sent(self) -> None:
        small = self.folder / "small.bin"
        small.write_bytes(bytes(self.SIZE - 1))
        printer = self.printer()
        since = printer.reactor.now
        for path, why in ((self.folder, "can't be read"), (self.folder / "none.bin", "can't be read"),
                          (small, "isn't a motor driver's firmware")):
            with self.subTest(path=path.name):
                printer.gcode(self.line(path))
                self.assertIn(why, printer.console[-1])
        for state in ("printing", "paused"):
            printer.objects["print_stats"] = types.SimpleNamespace(get_status=lambda eventtime: {"state": state})
            printer.gcode(self.line())
            self.assertIn("A print is running", printer.console[-1])
        self.assertEqual((printer.bus.functions(since=since), self.stopped), ([], []))

    def test_a_mainboard_that_cant_pass_it_on_stops_no_start(self) -> None:
        printer = self.printer()
        module = printer.bus.module
        printer.bus.messages.discard("clu c=%u")
        module.update.set_pass = None
        module.update.build_config(printer.bus)
        printer.gcode(self.line())
        self.assertIn("mainboard's firmware can't", printer.console[-1])

    def test_hardware_1_3_is_refused(self) -> None:
        printer = self.printer({axis: Driver(axis, HARDWARE_1_3) for axis in ADDRS})
        since = printer.reactor.now
        printer.gcode(self.line())
        self.assertIn("other firmware", printer.console[-1])
        self.assertNotIn(0x50, printer.bus.functions(since=since))


class StartTest(unittest.TestCase):
    def assert_ready(self, printer):
        self.assertIsNone(printer.connect_error)
        self.assertEqual(printer.state, "ready")

    def test_drivers_have_their_settings_when_klipper_is_ready(self) -> None:
        for qidi_mainboard, longest in ((False, .8), (True, 1.5)):
            with self.subTest(qidi_mainboard=qidi_mainboard):
                printer = Printer({axis: Driver(axis, run_current=700, home_current=900, microsteps=16,
                                                trigger=(100, 1), tlr_error=1) for axis in ADDRS})
                printer.bus.qidi_mainboard = qidi_mainboard
                seen = []
                load(printer)
                printer.register_event_handler("klippy:ready", lambda: seen.extend(
                    dict(driver.live) for driver in printer.drivers.values()))
                printer.start()
                self.assert_ready(printer)
                self.assertLess(printer.ready_after, longest)
                for live in seen:
                    self.assertEqual({name: live[name] for name in
                                      ("run_current", "home_current", "microsteps", "trigger", "tlr_error")},
                                     {"run_current": 1500, "home_current": 700, "microsteps": 32, "trigger": (400, 4),
                                      "tlr_error": 0})
                self.assertEqual(len(seen), 2)
                for axis in ADDRS:
                    self.assertTrue(printer.objects["closed_loop " + axis].is_set_up())
                    self.assertEqual(status(printer, axis)["stepper_state"], "idle")
                    self.assertEqual(status(printer, axis)["stepper_version"], "03.01.10.15")
                self.assertNotIn(0x41, printer.bus.functions())
                # QIDI asks for the version before the status and doesn't leave homing state or read anything back.
                recorded = [data for _, data in FRAMES["start"]["both_answer"]["frames"] if data[6:8] in
                            ("51", "93", "88", "83", "84")]
                for axis, addr in ADDRS.items():
                    qidis = [data for data in recorded if data[3:5] == "%02x" % addr]
                    qidis[3] = frame(addr, 0x83, 5, 0xdc).hex(" ")    # the one that stores
                    self.assertEqual([data for data in sent(printer, axis) if int(data[6:8], 16) in SETTERS], qidis)

    def test_nothing_is_written_until_the_driver_has_left_homing_state(self) -> None:
        for stays_silent in (False, True):
            with self.subTest(stays_silent=stays_silent):
                pair = drivers()
                x = pair["x"]
                x._homing_state(1)
                x._arm(1)
                x.live["trigger"] = (1, 1)
                x.drop = [0x55] * (9 if stays_silent else 2)
                printer = started(pair)
                self.assert_ready(printer)
                self.assertEqual(x.saved["run_current"], 1500)
                functions = printer.bus.functions("x")
                if stays_silent:
                    self.assertEqual(SETTERS & set(functions), set())
                    self.assertFalse(printer.objects["closed_loop x"].is_set_up())
                    self.assertEqual(x.stores, 0)
                else:
                    self.assertEqual(functions[:5], [0x37, 0x40, 0x55, 0x55, 0x55])
                    self.assertEqual((x.live["run_current"], x.armed), (1500, 0))
                    self.assertEqual(x.saved["trigger"], (400, 4))

    def test_a_silenced_driver_is_recovered(self) -> None:
        printer = started(drivers(silenced=True))
        self.assertEqual(printer.bus.functions("x")[:3], [0x37, 0x50, 0x37])
        self.assertIn("fa 01 50 03 4e", sent(printer))
        self.assertTrue(printer.objects["closed_loop x"].is_set_up())
        self.assertTrue(printer.objects["closed_loop y"].is_set_up())

    def test_a_setting_a_driver_wont_take_is_tried_three_times_and_said_once_klipper_is_ready(self) -> None:
        cases = (("refuses", {0x51}, 0x51, "sent homing thresholds 400 and 4 and refused"),
                 ("ignores", {0x93}, 0x93, "sent homing current 700 mA and holds 900 mA"),
                 ("ignores", {0x84}, 0x84, "sent microsteps 32 and holds 16"),
                 ("ignores", {0x83}, 0x83, "sent run current 1500 mA and holds 1200 mA"))
        for how, codes, code, text in cases:
            with self.subTest(how=how, code=code):
                pair = {"x": Driver("x", home_current=900, microsteps=16, run_current=1200), "y": Driver("y")}
                setattr(pair["x"], how, codes)
                printer = load(Printer(pair))
                early = []
                printer.register_event_handler("klippy:connect", lambda: early.extend(printer.console))
                printer.start()
                self.assertEqual(early, [])
                self.assertEqual(printer.bus.functions("x").count(code), 3)
                [line] = [line for line in printer.console if line.startswith("!!")]
                self.assertIn("The X motor's driver didn't take all its settings", line)
                self.assertIn(text, line)
                self.assertTrue(printer.objects["closed_loop x"].is_set_up())

    def test_a_driver_without_the_long_settings_reply_counts_as_set_up(self) -> None:
        for change in ({"long_dump": False}, {"unanswered": {0x47}}):
            for qidi_mainboard in (False, True):
                with self.subTest(change=change, qidi_mainboard=qidi_mainboard):
                    printer = load(Printer(drivers(**change)))
                    printer.bus.qidi_mainboard = qidi_mainboard
                    printer.start()
                    for axis in ADDRS:
                        self.assertTrue(printer.objects["closed_loop " + axis].is_set_up())
                    self.assertEqual([line for line in printer.console if "!!" in line], [])

    def test_a_driver_whose_long_settings_reply_was_lost_still_has_it(self) -> None:
        # A home asks for it again. test_closed_loop_homing.py has what a home does with it.
        pair = drivers()
        pair["x"].drop = [0x47, 0x47]
        printer = started(pair)
        module = printer.objects["closed_loop x"]
        self.assertTrue(module.is_set_up())
        printer.objects["toolhead"] = types.SimpleNamespace(wait_moves=lambda: None)
        since = printer.reactor.now
        printer.call(module.check_before_home)
        self.assertEqual(printer.bus.functions("x", since).count(0x47), 1)

    def test_a_refusal_to_leave_homing_state_or_mode_ends_setup(self) -> None:
        for code in (0x55, 0x56):
            with self.subTest(code=code):
                pair = drivers()
                pair["x"].alter = lambda request, reply, code=code: (
                    frame(1, code, 0, start=0xfb) if request[2] == code else reply)
                printer = started(pair)
                self.assertEqual(SETTERS & set(printer.bus.functions("x")), set())
                self.assertFalse(printer.objects["closed_loop x"].is_set_up())

    def test_batch_mode_sends_nothing(self) -> None:
        printer = load(Printer(start_args={"debugoutput": "out", "debuginput": "in"})).start().run(60.)
        self.assert_ready(printer)
        self.assertEqual((printer.bus.sent, printer.ready_after), ([], 0.))

    def test_drivers_that_dont_answer_hold_ready_up_for_2_s_each_at_most(self) -> None:
        cases = {"silent": {"silent": True}, "every third": {"answers_every": 3}, "every other": {"answers_every": 2},
                 "slow": {"delays": dict.fromkeys(range(256), .45)}, "too late": {"delays": {0x37: .7, 0x40: .7}},
                 "never the same": {"ignores": {0x83, 0x93}, "delays": dict.fromkeys(range(256), .2)}}
        for name, change in cases.items():
            for qidi_mainboard in (False, True):
                with self.subTest(case=name, qidi_mainboard=qidi_mainboard):
                    printer = Printer(drivers(**change))
                    printer.bus.qidi_mainboard = qidi_mainboard
                    load(printer).start()
                    self.assert_ready(printer)
                    self.assertLessEqual(printer.ready_after, 4.01)
                    self.assertGreater(printer.ready_after, 1.)

    def test_three_unanswered_requests_end_it(self) -> None:
        printer = started(drivers(silent=True))
        self.assertEqual(printer.bus.functions("x"), [0x37, 0x50, 0x37])
        self.assertLess(printer.ready_after, 3.7)
        self.assertEqual(status(printer)["stepper_state"], "not ready")

    def test_no_error_stops_klipper_starting(self) -> None:
        printer = load()
        printer.bus.request = lambda *args, **kwargs: 1 / 0
        with self.assertLogs(level="ERROR"):
            printer.start()
        self.assert_ready(printer)
        printer = load()
        printer.objects["closed_loop x"]._run = lambda *args, **kwargs: 1 / 0
        with self.assertLogs(level="ERROR"):
            printer.start()
        self.assert_ready(printer)
        self.assertTrue(printer.objects["closed_loop y"].is_set_up())

    def test_a_restart_during_the_wait_starts_the_next_session(self) -> None:
        printer = load(Printer(drivers(silent=True)))
        printer.reactor.register_callback(lambda eventtime: printer.reactor.end(), printer.reactor.now + .3)
        ended = []
        connect = printer.objects["closed_loop x"]._connect

        def note_how_it_ends():
            try:
                connect()
                ended.append("returned")
            except BaseException as error:
                ended.append(type(error).__name__)
                raise
        printer.handlers["klippy:connect"][0] = note_how_it_ends
        with self.assertRaisesRegex(AssertionError, "still waiting"):
            printer.start()
        frames = len(printer.bus.sent)
        printer.finalize()
        self.assertEqual(ended, ["GreenletExit"])
        self.assertEqual(len(printer.bus.sent), frames)
        for driver in printer.drivers.values():
            driver.silent = False
        printer = load(Printer(after=printer)).start()
        self.assert_ready(printer)
        self.assertTrue(printer.objects["closed_loop x"].is_set_up())

    def test_a_shutdown_during_the_wait_ends_it(self) -> None:
        printer = load(Printer(drivers(silent=True)))
        printer.reactor.register_callback(lambda eventtime: printer.invoke_shutdown("stop"), printer.reactor.now + .3)
        began = printer.reactor.now
        printer.start()
        self.assertEqual(len(printer.bus.sent), 1)
        self.assertLess(printer.reactor.now - began, .31)


class StoredRunCurrentTest(unittest.TestCase):
    """Setup's first try sends the 6-byte 0x83, which the driver stores."""

    STORES, QIDIS = "fa 01 83 05 dc 5f", "fa 01 83 05 dc 00 5f"

    def currents(self, printer):
        return [data for data in sent(printer) if data[6:8] == "83"]

    def test_a_driver_boots_on_it_after_one_setup(self) -> None:
        for version in (VERSION_13, VERSION_15):
            for current in (700, 1200):
                with self.subTest(version=version, current=current):
                    x = Driver("x", version, run_current=current)
                    printer = started({"x": x, "y": Driver("y")})
                    self.assertEqual(self.currents(printer), [self.STORES])
                    self.assertEqual(x.stores, 1)
                    x.boot()
                    self.assertEqual(x.live["run_current"], 1500)

    def test_a_driver_that_has_it_writes_nothing(self) -> None:
        printer = started()
        self.assertEqual([driver.stores for driver in printer.drivers.values()], [0, 0])

    def test_nothing_is_stored_while_homing_state_may_be_on(self) -> None:
        pair = drivers()
        pair["x"]._homing_state(1)
        pair["x"].unanswered = {0x55}
        printer = started(pair)
        self.assertEqual((self.currents(printer), pair["x"].stores), ([], 0))

    def test_a_driver_that_wont_take_it_gets_qidis_frame(self) -> None:
        def refuse(request, reply):
            return frame(1, 0x83, 0, start=0xfb) if len(request) == 6 and request[2] == 0x83 else reply

        def lose(request, reply):
            return None if len(request) == 6 and request[2] == 0x83 else reply

        for name, alter in (("refused", refuse), ("unanswered", lose)):
            for qidi_mainboard in (False, True):
                with self.subTest(case=name, qidi_mainboard=qidi_mainboard):
                    x = Driver("x", run_current=1200)
                    x.alter = alter
                    # The driver doesn't act on the 6-byte frame either.
                    setter = x._setter
                    x._setter = lambda func, data, setter=setter: (
                        [0] if func == 0x83 and len(data) == 2 else setter(func, data))
                    printer = Printer({"x": x, "y": Driver("y")})
                    printer.bus.qidi_mainboard = qidi_mainboard
                    load(printer).start()
                    self.assertEqual(self.currents(printer), [self.STORES, self.QIDIS])
                    self.assertEqual(printer.bus.functions("x").count(0x93), 1)    # in the same try
                    self.assertEqual(x.live["run_current"], 1500)
                    self.assertTrue(printer.objects["closed_loop x"].is_set_up())
                    self.assertLess(printer.ready_after, 3.3)
                    self.assertEqual([line for line in printer.console if "!!" in line], [])

    def test_a_driver_that_acknowledges_it_and_ignores_it_gets_qidis_at_the_second_try(self) -> None:
        x = Driver("x", run_current=1200)
        setter = x._setter
        x._setter = lambda func, data: [1] if func == 0x83 and len(data) == 2 else setter(func, data)
        printer = started({"x": x, "y": Driver("y")})
        self.assertEqual(self.currents(printer), [self.STORES, self.QIDIS])
        self.assertEqual(x.live["run_current"], 1500)

    def test_other_drivers_get_qidis_frame(self) -> None:
        for version, qidis in ((bytes((0x91, 0x0a, 0, 0x10)), self.QIDIS), (HARDWARE_1_3, "fa 01 a4 05 dc 00 80"),
                               (bytes((0x13, 0x0a, 0, 0x0f)), "fa 01 a4 05 dc 00 80")):
            with self.subTest(version=version):
                x = Driver("x", version, run_current=1200)
                printer = started({"x": x, "y": Driver("y")})
                self.assertEqual([data for data in sent(printer) if data[6:8] in ("83", "a4")], [qidis])
                self.assertEqual(x.live["run_current"], 1500)


class PollTest(unittest.TestCase):
    def test_one_status_and_one_temperature_a_cycle(self) -> None:
        printer = started()
        self.assertNotIn(0x4a, printer.bus.functions())
        since = printer.reactor.now
        printer.run(4.9)
        self.assertEqual(printer.bus.functions(since=since), [])
        printer.run(100.)
        for axis in ADDRS:
            functions = printer.bus.functions(axis, since)
            self.assertEqual(functions[:3], [0x37, 0x3b, 0x4a])
            self.assertEqual((functions.count(0x37), functions.count(0x3b), len(functions)), (10, 10, 21))

    def test_a_driver_silent_for_an_hour_is_found_again(self) -> None:
        for at_start in (True, False):
            with self.subTest(at_start=at_start):
                printer = started(drivers(silent=at_start))
                x = printer.drivers["x"]
                x.silent = True
                printer.run(3600.)
                self.assertEqual(status(printer)["stepper_state"], "not connect")
                x.silent = False
                since = printer.reactor.now
                printer.run(10.1)
                self.assertEqual(status(printer)["stepper_state"], "idle")
                self.assertTrue(status(printer)["version_ok"])
                self.assertEqual(printer.bus.functions("x", since), [0x37, 0x40, 0x3b, 0x4a])
                self.assertFalse(printer.objects["closed_loop x"].is_set_up())
                self.assertEqual(printer.shutdowns, [])

    def test_not_connect_at_the_fourth_miss(self) -> None:
        printer = started().run(6.)
        module = printer.objects["closed_loop x"]
        self.assertEqual(status(printer)["stored_faults"], [])
        printer.drivers["x"].silent = True
        for count in (1, 2, 3):
            printer.run(10.)
            self.assertEqual((status(printer)["stepper_state"], status(printer)["temperature"], missed()),
                             ("idle", None, count))
            self.assertTrue(module.is_set_up())
        printer.run(10.)
        self.assertEqual({name: status(printer)[name] for name in
                          ("stepper_state", "stepper_version", "version_ok", "stored_faults", "temperature")},
                         {"stepper_state": "not connect", "stepper_version": "03.01.10.15", "version_ok": False,
                          "stored_faults": None, "temperature": None})
        self.assertFalse(module.is_set_up())

    def test_three_misses_and_an_answer_change_nothing(self) -> None:
        printer = started().run(5.1)
        printer.drivers["x"].drop = [0x37] * 3
        since = printer.reactor.now
        printer.run(41.)
        printer.drivers["x"].drop = [0x37] * 3
        printer.run(41.)
        self.assertEqual(status(printer)["stepper_state"], "idle")
        self.assertNotIn(0x40, printer.bus.functions("x", since))

    def test_a_driver_that_answers_no_version_is_asked_again(self) -> None:
        printer = started(drivers(unanswered={0x40})).run(30.)
        self.assertEqual((status(printer)["stepper_state"], status(printer)["stepper_version"]), ("not ready", None))
        printer.drivers["x"].unanswered = set()
        printer.run(10.)
        self.assertEqual(status(printer)["stepper_state"], "idle")

    def test_nothing_is_sent_after_a_shutdown(self) -> None:
        printer = started().run(8.)
        printer.call(printer.invoke_shutdown, "stop")
        since = printer.reactor.now
        printer.run(600.)
        self.assertEqual(printer.bus.functions(since=since), [])
        self.assertEqual(status(printer)["stepper_state"], "idle")

    def test_nothing_is_sent_while_a_driver_reboots(self) -> None:
        printer = started(query_cycle=2).run(6.)
        printer.gcode("SET_RESET_MOTOR STEPPER=x")
        since = printer.reactor.now
        printer.run(4.9)
        self.assertEqual(printer.bus.functions("x", since), [])
        self.assertIn(0x37, printer.bus.functions("y", since))
        printer.run(3.)
        self.assertEqual((missed(), status(printer)["stepper_state"]), (0, "idle"))

    def test_nothing_is_sent_while_a_home_is_counted(self) -> None:
        printer = started()
        modules = [printer.objects["closed_loop " + axis] for axis in ADDRS]
        for module in modules:
            module.homes = 2    # a Y home that homes X
        since = printer.reactor.now
        printer.run(35.)
        for module in modules:
            module.homes = 1
        printer.run(35.)
        self.assertEqual(printer.bus.functions(since=since), [])
        self.assertEqual([missed(axis) for axis in ADDRS], [0, 0])
        for module in modules:
            module.homes = 0
        printer.run(10.)
        self.assertIn(0x37, printer.bus.functions(since=since))

    def test_a_poll_a_home_starts_in_sends_nothing_more(self) -> None:
        printer = started()
        module = printer.objects["closed_loop x"]
        printer.drivers["x"].delays[0x37] = .2
        printer.run(5.1)
        module.homes = 1
        since = printer.reactor.now
        printer.run(5.)
        self.assertEqual(printer.bus.functions("x", since), [])

    def test_requests_queued_ahead_dont_count_as_a_miss(self) -> None:
        printer = started().run(4.8)
        printer.drivers["x"].silent = True
        printer.gcode("READ_MOTOR_STATUS STEPPER=x\nREAD_MOTOR_STATUS STEPPER=x\nREAD_MOTOR_STATUS STEPPER=x")
        printer.run(4.)
        self.assertEqual([missed(axis) for axis in ADDRS], [1, 0])
        self.assertEqual(status(printer, "y")["temperature"], 49)

    def test_a_command_waits_for_the_polls_request(self) -> None:
        printer = started()
        x, module = printer.drivers["x"], printer.objects["closed_loop x"]
        printer.gcode("SET_HOMING_STATE STEPPER=x VALUE=1")
        x.delays[0x37] = .3
        printer.run(5.1)
        self.assertEqual(printer.bus.functions("x")[-1], 0x37)
        printer.gcode("SET_STALL_TOLERANCE STEPPER=x VALUE=500").run(2.)
        self.assertEqual((missed(), x.live["stall"]), (0, 500))
        self.assertEqual(status(printer)["temperature"], 49)

    def test_garbled_short_and_foreign_replies_are_ignored(self) -> None:
        good = frame(1, 0x37, 2, start=0xfb)
        bad = {"checksum": good[:-1] + bytes((good[-1] ^ 1,)), "no checksum": good[:-1], "two bytes": good[:2],
               "start byte": frame(1, 0x37, 2), "another driver": frame(3, 0x37, 2, start=0xfb),
               "an extra byte": frame(1, 0x37, 2, 0, start=0xfb), "no status": frame(1, 0x37, start=0xfb)}
        for name, data in bad.items():
            with self.subTest(name):
                printer = started()
                before = status(printer)
                printer.call(printer.send_event, "cl:x", data)
                self.assertEqual(printer.shutdowns, [])
                self.assertIs(status(printer), before)
                # As an answer to the poll it counts as none.
                if len(data) > 2 and name != "another driver":
                    printer.drivers["x"].alter = lambda request, reply: data if request[2] == 0x37 else reply
                    printer.run(5.7)
                    self.assertEqual(missed(), 1)
        printer = started()
        for data in (b"", b"\xfb", good):
            printer.call(printer.send_event, "cl:x", data)
        self.assertEqual(len(printer.shutdowns), 1)

    def test_a_reply_handler_that_fails_doesnt_stop_klipper(self) -> None:
        printer = started()
        printer.objects["closed_loop x"]._reply = lambda data: 1 / 0
        with self.assertLogs(level="ERROR"):
            printer.run(30.)
        self.assertEqual(printer.state, "ready")
        self.assertIn(0x37, printer.bus.functions("x", printer.reactor.now - 10.))

    def test_the_status_is_a_new_dict_when_a_value_changes_and_the_same_when_none_does(self) -> None:
        printer = started().run(5.5)
        first, copy = status(printer), dict(status(printer))
        printer.run(60.)
        self.assertIs(status(printer), first)
        printer.drivers["x"].temperature = 3104
        printer.run(10.)
        self.assertIsNot(status(printer), first)
        self.assertEqual(first, copy)
        self.assertEqual(status(printer)["temperature"], 60)
        json.dumps(status(printer))

    def test_log_lines(self) -> None:
        printer = started()
        with self.assertLogs(level="INFO") as logs:
            printer.run(25.)
            printer.call(printer.send_event, "cl:x", frame(1, 0x39, 0, 0, 0, 5, start=0xfb))
            printer.call(printer.send_event, "cl:x", frame(1, 0xf2, *[0] * 8, start=0xfb))
        self.assertEqual([record.getMessage() for record in logs.records if "stored faults" not in record.getMessage()],
                         ["$0x37", "$0x37", "$0x4a", "$0x4a", "$0x37", "$0x37", "$0xf2"])


class FaultTest(unittest.TestCase):
    NAMES = {2: "overcurrent", 3: "phase loss", 4: "overvoltage", 5: "undervoltage", 6: "position error",
             7: "encoder fault", 8: "overheating", 9: "overcurrent"}

    def test_every_status(self) -> None:
        for code in range(14):
            with self.subTest(status=code):
                printer = started()
                printer.call(printer.send_event, "cl:y", frame(3, 0x37, code, start=0xfb))
                state = status(printer, "y")["stepper_state"]
                if code not in self.NAMES:
                    self.assertEqual(printer.shutdowns, [])
                    self.assertEqual(state, {0: "running", 1: "idle"}.get(code, "not ready"))
                    continue
                recorded = FRAMES["statuses"][str(2 if code == 9 else code)]["stepper_state"]
                self.assertEqual(state, recorded)
                [message] = printer.shutdowns
                first, second = message.split("\n")
                self.assertIn("The Y motor's driver", first)
                self.assertIn(self.NAMES[code], first)
                self.assertTrue(second.startswith("Turn the printer off"))
                self.assertEqual([line for line in printer.console if line.startswith("!!")],
                                 ["!! %s %s" % (first, second)])

    def test_the_poll_finds_a_fault(self) -> None:
        for code in (2, 9):
            printer = started().run(20.)
            printer.drivers["x"].enable(True)
            printer.drivers["x"].trip(code)
            printer.run(10.)
            self.assertEqual(len(printer.shutdowns), 1)
            self.assertIn("X motor's driver reported an overcurrent", printer.shutdowns[0])

    def test_a_fault_at_start_that_clears(self) -> None:
        pair = drivers()
        pair["y"].fault = 9
        pair["y"].held = True
        printer = started(pair)
        self.assertEqual((printer.state, printer.shutdowns), ("ready", []))
        self.assertEqual(printer.bus.functions("y").count(0x41), 1)
        self.assertNotIn(0x41, printer.bus.functions("x"))
        self.assertEqual(SETTERS & set(printer.bus.functions("y")), set())
        [line] = [line for line in printer.console if line.startswith("!!")]
        self.assertIn("The Y motor's driver reported a fault (overcurrent) as Klipper started, so it was restarted",
                      line)
        reboot = next(when for when, data in printer.bus.sent if data[2] == 0x41)
        printer.run(60.)
        after = [when for when, data in printer.bus.sent if data[1] == 3 and when > reboot]
        self.assertGreaterEqual(min(after) - reboot, 5.)
        self.assertEqual((printer.shutdowns, status(printer, "y")["stepper_state"]), ([], "idle"))

    def test_a_fault_at_start_that_stays(self) -> None:
        pair = drivers()
        pair["y"].cause = pair["y"].fault = 4
        printer = started(pair)
        self.assertEqual(printer.state, "ready")
        printer.run(60.)
        self.assertEqual(printer.bus.functions("y").count(0x41), 1)
        self.assertEqual(len(printer.shutdowns), 1)
        self.assertIn("overvoltage", printer.shutdowns[0])


class TemperatureTest(unittest.TestCase):
    def test_it_is_registered_and_read_with_the_motor_off(self) -> None:
        printer = started()
        self.assertEqual(printer.monitors, ["closed_loop x", "closed_loop y"])
        self.assertIsNone(status(printer)["temperature"])
        self.assertFalse(printer.drivers["x"].enabled)
        printer.run(5.5)
        self.assertEqual(status(printer)["temperature"], 49)
        printer.drivers["x"].temperature = 0
        printer.run(10.)
        self.assertIsNone(status(printer)["temperature"])


class StoredFaultsTest(unittest.TestCase):
    def test_names(self) -> None:
        none = 0xff
        for stored, names in (([none] * 5, []), ([5, none, none, none, none], ["undervoltage"]),
                              ([4, 4, 4, 4, 4], ["overvoltage"]), ([9, 5, 2, 8, 7],
                              ["overcurrent", "undervoltage", "high_temp_alarm", "encoder_alarm"]),
                              ([3, 6, 12, none, none], ["phase_loss", "out_of_tolerance", "unknown_12"])):
            with self.subTest(stored=stored):
                printer = started(drivers(stored=list(stored)))
                self.assertIsNone(status(printer)["stored_faults"])
                with self.assertLogs(level="INFO") as logs:
                    printer.run(60.)
                self.assertEqual(status(printer)["stored_faults"], names)
                lines = [record.getMessage() for record in logs.records if "stored faults" in record.getMessage()]
                self.assertEqual(lines, ["closed_loop %s: stored faults: %s" % (axis, ", ".join(names) or "none")
                                         for axis in ADDRS])
                self.assertEqual(printer.state, "ready")

    def test_a_lost_reply_is_asked_for_again(self) -> None:
        for lost in (1, 2):
            printer = started(drivers(stored=[5, 0xff, 0xff, 0xff, 0xff]))
            printer.drivers["x"].drop = [0x4a] * lost
            printer.run(60.)
            self.assertEqual(status(printer)["stored_faults"], ["undervoltage"])
            self.assertEqual(printer.bus.functions("x").count(0x4a), lost + 1)

    def test_a_driver_that_doesnt_answer_it(self) -> None:
        printer = started(drivers(unanswered={0x4a})).run(60.)
        self.assertIsNone(status(printer)["stored_faults"])
        self.assertEqual(printer.bus.functions("x").count(0x4a), 3)
        self.assertEqual((status(printer)["stepper_state"], status(printer)["temperature"]), ("idle", 49))
        self.assertTrue(printer.objects["closed_loop x"].is_set_up())


if __name__ == "__main__":
    unittest.main()
