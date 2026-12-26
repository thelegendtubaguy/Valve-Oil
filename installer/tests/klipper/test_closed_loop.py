"""Valve Oil's closed_loop module for the Max 4's X and Y motor drivers (klipper/klippy/extras/closed_loop.py): how the
drivers are set up as Klipper starts, what the poll asks and publishes, faults, commands and firmware updates. Homes are
in test_closed_loop_homing.py. The drivers are closed_loop_drivers.py's, and closed_loop_frames.json is what QIDI's
module was recorded doing."""
from __future__ import annotations

import ast
import configparser
import hashlib
import json
import types
import unittest
from pathlib import Path

from installer.runtime import closed_loop_firmware
from installer.tests.helpers import REPO_ROOT, load_source, temp_path
from installer.tests.klipper.closed_loop_drivers import (ADDRS, HARDWARE_1_3, VERSION_13, VERSION_15, Driver, Printer,
                                                         frame)
from installer.tests.klipper_fakes import KLIPPY

closed_loop = load_source("vo_test_closed_loop", KLIPPY / "extras/closed_loop.py")
FRAMES = json.loads(Path(__file__).with_name("closed_loop_frames.json").read_text(encoding="utf-8"))
STOCK = {"run_current": 1500, "hold_current": 800, "home_current": 700, "microstep": 32, "query_cycle": 10,
         "homing_trigger_sval": 400, "homing_trigger_eval": 4, "trigger_current": 400, "trigger_time": 2,
         "trigger_speed": 50, "debug_mode": False}
SETTERS = {0x51, 0x93, 0x88, 0x83, 0x84}
GONE = {"DEBUG_CL", "ENTER_DEBUG_MODE", "EXIT_DEBUG_MODE", "TEST_READ_DATA", "COMP_CODER", "CLEAR_CODER"}
CL_INTERFACES = {"RESET_MOTOR_POSITION_ERROR", "stepper_param"}


def load(printer=None, **options):
    """A printer with both drivers' sections loaded, before Klipper connects."""
    printer = printer or Printer()
    for axis, addr in ADDRS.items():
        printer.load(closed_loop, "closed_loop " + axis, addr=addr, **{**STOCK, **options})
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
                    printer.load(closed_loop, section, **parsed[section])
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
        recorded = FRAMES["start"]["both_answer"]["status"]
        self.assertEqual(status(load()), {**recorded, "stepper_state": "not ready", "stepper_version": None,
                                          "stepper_hd_version": None, "version_ok": False, "temperature": None,
                                          "stored_faults": None})

    def test_what_loading_tells_qidis_modules(self) -> None:
        printer = load()
        self.assertEqual([call for call in printer.bus.upgrade_helper.calls if call[0] == "register_gcode"],
                         [("register_gcode", "x"), ("register_gcode", "y")])
        self.assertEqual(printer.bus.name2addr, ADDRS)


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

    def test_an_acknowledgement_that_may_be_an_earlier_frames_doesnt_count(self) -> None:
        printer = started()
        x, module = printer.drivers["x"], printer.objects["closed_loop x"]
        x.delays[0x55] = .3
        printer.gcode("SET_HOMING_STATE STEPPER=x VALUE=1\nSET_HOMING_STATE STEPPER=x VALUE=2")
        x.drop = [0x55]
        printer.run(.35)
        self.assertFalse(module.working)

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
        self.assertEqual(printer.objects["closed_loop x"].query_cycle, 2.)
        printer.gcode("SET_QUERY_CYCLE STEPPER=x VALUE=1.5")
        self.assertEqual(printer.objects["closed_loop x"].query_cycle, 2.)
        self.assertIn("2.0", printer.console[-1])
        printer.gcode("SET_QUERY_CYCLE STEPPER=x VALUE=3")
        printer.run(6.)
        since = printer.reactor.now
        printer.run(30.)
        self.assertEqual(printer.bus.functions("x", since).count(0x37), 10)

    def test_reset_motor_reboots_and_the_next_command_waits(self) -> None:
        printer = started()
        since = printer.reactor.now
        printer.gcode("SET_RESET_MOTOR STEPPER=x\nSET_STALL_TOLERANCE STEPPER=x VALUE=500").run(1.)
        self.assertEqual(sent(printer, since=since)[0], "fa 01 41 3c")
        after = [when for when, data in printer.bus.sent if when > since and data[1] == 1]
        self.assertGreaterEqual(min(after) - since, 5.)
        self.assertEqual(printer.drivers["x"].live["stall"], 500)
        self.assertFalse(printer.objects["closed_loop x"].is_set_up())

    def test_nothing_is_sent_during_an_update(self) -> None:
        printer = started()
        printer.bus.mark_upgrading(3)
        since = printer.reactor.now
        for command in ("READ_MOTOR_STATUS", "SET_HOMING_STATE VALUE=1", "SET_OPERATING_CURRENT VALUE=1200",
                        "SET_RESET_MOTOR", "SET_MINIMUM_PULSE_DUTY VALUE=4"):
            printer.gcode(command + " STEPPER=x")
            self.assertIn("%s wasn't sent" % command.split()[0], printer.console[-1])
        printer.run(60.)
        self.assertEqual(printer.bus.functions(since=since), [])
        self.assertEqual(printer.objects["closed_loop x"].wanted["run_current"], b"\x05\xdc\x00")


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
        printer = started({"x": Driver("x"), "y": Driver("y")})
        module = printer.objects["closed_loop x"]
        self.assertTrue(module.has_settings_reply)
        pair = drivers()
        pair["x"].drop = [0x47, 0x47]
        module = started(pair).objects["closed_loop x"]
        self.assertEqual((module.is_set_up(), module.has_settings_reply), (True, None))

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
        printer.bus.send_command = lambda *args, **kwargs: 1 / 0
        with self.assertLogs(level="ERROR"):
            printer.start()
        self.assert_ready(printer)
        printer = load()
        printer.objects["closed_loop x"]._get = lambda *args, **kwargs: 1 / 0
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
        for missed in (1, 2, 3):
            printer.run(10.)
            self.assertEqual((status(printer)["stepper_state"], status(printer)["temperature"], module.missed),
                             ("idle", None, missed))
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

    def test_nothing_is_sent_during_an_update_or_after_a_shutdown(self) -> None:
        printer = started().run(8.)
        printer.bus.mark_upgrading(1)
        since = printer.reactor.now
        printer.run(60.)
        self.assertEqual(printer.bus.functions(since=since), [])
        self.assertEqual(printer.objects["closed_loop y"].missed, 0)
        printer.bus.upgrading_addrs.clear()
        printer.run(12.)
        self.assertEqual(status(printer)["stepper_state"], "idle")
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
        self.assertEqual((printer.objects["closed_loop x"].missed, status(printer)["stepper_state"]), (0, "idle"))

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
        self.assertEqual([module.missed for module in modules], [0, 0])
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
        self.assertEqual([printer.objects["closed_loop " + axis].missed for axis in ADDRS], [1, 0])
        self.assertEqual(status(printer, "y")["temperature"], 49)

    def test_a_command_waits_for_the_polls_request(self) -> None:
        printer = started()
        x, module = printer.drivers["x"], printer.objects["closed_loop x"]
        printer.gcode("SET_HOMING_STATE STEPPER=x VALUE=1")
        x.delays[0x37] = .3
        printer.run(5.1)
        self.assertEqual(printer.bus.functions("x")[-1], 0x37)
        printer.gcode("SET_STALL_TOLERANCE STEPPER=x VALUE=500").run(2.)
        self.assertEqual((module.missed, x.live["stall"]), (0, 500))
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
                    self.assertEqual(printer.objects["closed_loop x"].missed, 1)
        printer = started()
        for data in (b"", b"\xfb", good):
            printer.call(printer.send_event, "cl:x", data)
        self.assertEqual(len(printer.shutdowns), 1)

    def test_a_reply_handler_that_fails_doesnt_stop_klipper(self) -> None:
        printer = started()
        printer.objects["closed_loop x"]._publish = lambda: 1 / 0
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
    def test_qidis_table(self) -> None:
        table = {3104: 60, 3360: 70, 3552: 80, 3696: 90, 3776: 100, 3872: 110, 3936: 120}
        for reading, degrees in table.items():
            with self.subTest(degrees=degrees):
                self.assertLessEqual(abs(closed_loop.celsius(reading) - degrees), 3)
        self.assertEqual(closed_loop.celsius(2703), 49)
        self.assertEqual([closed_loop.celsius(reading) for reading in (0, 4096, 65535)], [None] * 3)
        for reading in range(1, 4096):
            self.assertIsInstance(closed_loop.celsius(reading), int)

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


class Api:
    """closed_loop_firmware's KlipperAPI on the stand-in."""

    def __init__(self, test, printer):
        self.test, self.printer, self.output, self.restarts = test, printer, printer.console, 0
        self.states = []

    def state(self):
        return self.printer.state

    def wait_ready(self, **_):
        return self.printer.state == "ready"

    def firmware_restart(self, **_):
        self.restarts += 1
        return True

    def call(self, method, params=None, **_):
        return {"status": {"configfile": {"settings": {"closed_loop x": {"query_cycle": 10}}}}}

    def gcode(self, script, **_):
        self.printer.gcode(script)

    def query(self, *names):
        result = {name: self.printer.objects[name].get_status(0.) for name in names}
        for axis in ADDRS:
            shown = result.get("closed_loop " + axis)
            if shown is not None and shown["upgrade_status"]["is_upgrading"]:
                self.states.append((axis, shown["stepper_state"], shown["upgrade_status"]["status"],
                                    shown["upgrade_status"]["percentage"]))
        return json.loads(json.dumps(result))


class UpdateTest(unittest.TestCase):
    TARGET, PREVIOUS = "03.01.10.15", "03.01.10.13"

    def update(self, outcomes):
        printer = started(drivers(version=VERSION_13)).run(20.)
        printer.bus.upgrade_helper.outcomes = list(outcomes)
        image = temp_path("vo-closed-loop-") / "fw.bin"
        image.write_bytes(b"firmware")
        api, lines = Api(self, printer), []
        result = error = None
        try:
            result = closed_loop_firmware.update_drivers(
                api=api, image=image, size=8, sha256=hashlib.sha256(b"firmware").hexdigest(), target=self.TARGET,
                previous=(self.PREVIOUS,), state={}, attempt="1", save=lambda: None,
                reporter=types.SimpleNamespace(line=lines.append), sleep=printer.run,
                clock=printer.reactor.monotonic)
        except closed_loop_firmware.DriverUpdateFailed as failed:
            error = failed
        self.assertEqual(printer.bus.sent_into_upgrade, [])
        return printer, api, result, error

    def test_both_drivers_updated(self) -> None:
        printer, api, result, error = self.update([])
        self.assertIsNone(error)
        self.assertEqual((result.outcome, result.flashed), ("flashed", ["x", "y"]))
        self.assertEqual([call for call in printer.bus.upgrade_helper.calls if call[0] == "complete_upgrade"],
                         [("complete_upgrade", 1), ("complete_upgrade", 3)])
        for axis in ADDRS:
            seen = [state for state in api.states if state[0] == axis]
            self.assertEqual({state[1] for state in seen}, {"upgrading"})
            percentages = [state[3] for state in seen]
            self.assertEqual(percentages, sorted(percentages))
            self.assertGreater(len(set(percentages)), 15)
            self.assertIn("await_motor_status", {state[2] for state in seen})
            # Settings wait for the next home.
            self.assertFalse(printer.objects["closed_loop " + axis].is_set_up())
        recorded = FRAMES["upgrade"]["success"]
        printer.run(20.)
        self.assertEqual({name: status(printer)[name] for name in recorded["status_dict_last"]},
                         recorded["status_dict_last"])
        self.assertEqual(printer.bus.device_properties[1], recorded["properties_after"]["1"])
        self.assertIn("Stepper x software version: 03.01.10.15, hardware version: 9.1", printer.console)

    def test_what_the_status_says_when_the_driver_is_back(self) -> None:
        printer = started().run(20.)
        seen = []
        complete = printer.bus.upgrade_helper.complete_upgrade

        def watched(addr):
            complete(addr)
            printer.reactor.register_callback(lambda eventtime: seen.append((printer.reactor.now, status(printer))))
        printer.bus.upgrade_helper.complete_upgrade = watched
        printer.gcode("UPGRADE_MOTOR STEPPER=x FILE=fw.bin")
        self.assertEqual(status(printer)["stepper_state"], "upgrading")
        printer.run(60.)
        [(when, back)] = seen
        recorded = dict(FRAMES["upgrade"]["success"]["status"][3][1], upgrade=None)
        self.assertEqual({name: back[name] for name in recorded if name != "upgrade"},
                         {name: value for name, value in recorded.items() if name != "upgrade"})
        self.assertEqual(back["upgrade_status"], {"is_upgrading": False, "percentage": 100., "status": "success"})
        # Asked again after 3 s, and once a second until the version is known.
        asked = [at for at, data in printer.bus.sent if data[1:3] == bytes((1, 0x40)) and at > when]
        self.assertAlmostEqual(asked[0] - when, 3., delta=.1)
        self.assertEqual(len(asked), 1)

    def test_the_version_is_asked_each_second_until_its_known(self) -> None:
        printer = started().run(20.)
        printer.gcode("UPGRADE_MOTOR STEPPER=x FILE=fw.bin")
        while status(printer)["stepper_version"]:
            printer.run(1.)
        printer.drivers["x"].drop = [0x40] * 3
        since = printer.reactor.now
        while not status(printer)["stepper_version"]:
            printer.run(.5)
        self.assertLess(printer.reactor.now - since, 10.)
        self.assertEqual(printer.bus.functions("x", since).count(0x40), 4)

    def test_a_timeout_with_a_retry(self) -> None:
        printer, _, result, error = self.update(["loader silent", "success", "success"])
        self.assertIsNone(error)
        self.assertEqual(result.flashed, ["x", "y"])
        self.assertEqual([call[0] for call in printer.bus.upgrade_helper.calls].count("start_upgrade"), 3)

    def test_a_driver_that_never_returns(self) -> None:
        printer, api, _, error = self.update(["never returns"] * 3)
        self.assertEqual((error.axis, api.restarts), ("x", 1))
        shown = status(printer)
        self.assertEqual((shown["stepper_state"], shown["upgrade_status"]["status"]), ("not ready", "timeout"))
        self.assertFalse(printer.objects["closed_loop x"].is_set_up())
        printer.run(60.)
        self.assertEqual(status(printer)["stepper_state"], "not connect")
        self.assertEqual(status(printer, "y")["stepper_state"], "idle")

    def test_a_fault_while_the_update_waits_ends_it_and_stops_klipper_after(self) -> None:
        printer = started().run(20.)
        printer.drivers["x"].cause = 3
        printer.gcode("UPGRADE_MOTOR STEPPER=x FILE=fw.bin").run(60.)
        self.assertIn(("complete_upgrade", 1), printer.bus.upgrade_helper.calls)
        self.assertEqual(len(printer.shutdowns), 1)
        self.assertIn("phase loss", printer.shutdowns[0])


if __name__ == "__main__":
    unittest.main()
