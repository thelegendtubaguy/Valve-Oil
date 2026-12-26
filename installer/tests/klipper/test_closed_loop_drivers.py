"""The closed-loop driver stand-in (closed_loop_drivers.py) does what the drivers and QIDI's bus module do, and every
frame in the recording of QIDI's module (closed_loop_frames.json) is whole."""
from __future__ import annotations

import json
import re
import types
import unittest
from pathlib import Path

from installer.tests.klipper import closed_loop_drivers as stand_in
from installer.tests.klipper.closed_loop_drivers import Bus, Driver, Printer, frame
from installer.tests.klipper_fakes import Reactor, load_extra

FRAMES = json.loads(Path(__file__).with_name("closed_loop_frames.json").read_text(encoding="utf-8"))


class DriverTest(unittest.TestCase):
    def setUp(self):
        self.now = 1000.

    def driver(self, **settings):
        driver = Driver("x", **settings)
        driver.clock = lambda: self.now
        return driver

    def ask(self, driver, *body):
        """The reply's data, None without a reply."""
        reply = driver.receive(frame(driver.addr, *body))
        if reply is None:
            return None
        self.assertEqual(reply[:3], bytes((0xfb, driver.addr, body[0] or body[1])))
        self.assertEqual(reply[-1], sum(reply[:-1]) & 0xff)
        return list(reply[3:-1])

    def test_qidis_run_current_isnt_stored(self) -> None:
        driver = self.driver(run_current=1200)
        self.assertEqual(self.ask(driver, 0x83, 5, 0xdc, 0), [2])
        self.assertEqual((driver.live["run_current"], driver.stores), (1500, 0))
        driver.boot()
        self.assertEqual(driver.live["run_current"], 1200)
        self.assertEqual(self.ask(driver, 0x83, 5, 0xdc), [1])
        driver.boot()
        self.assertEqual((driver.live["run_current"], driver.stores), (1500, 1))
        self.assertEqual(self.ask(driver, 0x83, 5, 0xdc), [1])
        self.assertEqual(driver.stores, 1)

    def test_storing_leaves_the_outputs_on(self) -> None:
        driver = self.driver(run_current=1200)
        self.ask(driver, 0x83, 5, 0xdc, 0)
        self.assertFalse(driver.outputs)
        # Already live, so the 6-byte frame has nothing to do, and 1200 stays stored.
        self.ask(driver, 0x83, 5, 0xdc)
        self.assertEqual((driver.stores, driver.saved["run_current"]), (0, 1200))
        self.ask(driver, 0x83, 5, 0x78)
        self.assertEqual((driver.outputs, driver.drives_motor, driver.enabled), (True, True, False))
        driver.enable(False)
        self.assertFalse(driver.outputs)

    def test_the_frame_that_stores_the_current_on_its_own(self) -> None:
        for attribute, answer in (("refuses", [0]), ("ignores", [1]), ("unanswered", None), ("drop", None)):
            with self.subTest(attribute):
                driver = self.driver(run_current=1200)
                setattr(driver, attribute, type(getattr(driver, attribute))([stand_in.STORE_CURRENT]))
                self.assertEqual(self.ask(driver, 0x83, 5, 0x78), answer)
                self.assertEqual(self.ask(driver, 0x83, 5, 0xdc, 0), [2])
                self.assertEqual(driver.live["run_current"], 1500)
                self.assertEqual(driver.saved["run_current"], 1400 if attribute == "unanswered" else 1200)

    def test_a_changed_setting_stores_the_live_run_current(self) -> None:
        driver = self.driver()
        # Unchanged ones store nothing.
        for body in ((0x51, 1, 0x90, 4), (0x93, 2, 0xbc), (0x88, 0), (0x84, 32)):
            self.assertEqual(self.ask(driver, *body), [1])
        self.assertEqual(driver.stores, 0)
        self.ask(driver, 0x55, 1)
        self.assertEqual(driver.live["run_current"], 700)
        self.ask(driver, 0x51, 1, 0x91, 4)
        self.ask(driver, 0x55, 2)
        self.assertEqual((driver.live["run_current"], driver.saved["run_current"]), (1500, 700))
        driver.boot()
        self.assertEqual((driver.live["run_current"], driver.live["trigger"]), (700, (401, 4)))
        self.ask(driver, 0x55, 2)
        self.assertEqual(driver.live["run_current"], 700)

    def test_leaving_homing_brings_the_older_current_back(self) -> None:
        driver = self.driver()
        self.ask(driver, 0x55, 1)
        self.ask(driver, 0x55, 2)
        self.ask(driver, 0x83, 4, 0xb0, 0)
        self.ask(driver, 0x55, 2)
        self.assertEqual(driver.live["run_current"], 1500)

    def test_settings_dump(self) -> None:
        driver = self.driver(run_current=1200, home_current=650, microsteps=16)
        dump = driver.receive(frame(1, 0x47))
        self.assertEqual(len(dump), 38)
        self.assertEqual((dump[5:7], dump[7], dump[11], dump[13], dump[33:35]),
                         ((1200).to_bytes(2, "big"), 16, 0, 1, (650).to_bytes(2, "big")))
        driver.long_dump = False
        self.assertEqual(self.ask(driver, 0x47), [0xff])

    def test_a_reboot(self) -> None:
        driver = self.driver()
        self.ask(driver, 0x55, 1)
        self.ask(driver, 0x56, 1)
        self.assertEqual(self.ask(driver, 0x41), [1])
        self.now += .05
        self.assertEqual(self.ask(driver, 0xf2)[0], 1)
        self.now += .1
        self.assertIsNone(self.ask(driver, 0x37))
        self.now += 2.8
        self.assertIsNone(self.ask(driver, 0x37))
        self.now += .1
        self.assertEqual(self.ask(driver, 0x37), [1])
        self.assertEqual((self.ask(driver, 0xf2)[:2], driver.live["run_current"], driver.boots), ([0, 1], 1500, 1))
        self.assertEqual(self.ask(driver, 0x3b), [0, 0])
        self.now += 10.
        self.assertEqual(self.ask(driver, 0x3b), [0x0a, 0x8f])

    def test_refusals_and_silences(self) -> None:
        driver = self.driver()
        driver.refuses = {0x93}
        self.assertEqual(self.ask(driver, 0x93, 3, 0), [0])
        driver.ignores = {0x84}
        self.assertEqual(self.ask(driver, 0x84, 16), [1])
        self.assertEqual((driver.live["home_current"], driver.live["microsteps"]), (700, 32))
        driver.busy = True
        self.assertEqual([self.ask(driver, *body) for body in ((0x83, 4, 0xb0, 0), (0x55, 1), (0x56, 2), (0x50, 3))],
                         [[0], [1], [1], [0]])
        driver.busy = False
        # Silence ends with 0x50 03 alone.
        self.ask(driver, 0x50, 2)
        self.assertEqual([self.ask(driver, *body) for body in ((0x37,), (0x50, 3), (0x37,))], [None, [1], [1]])
        driver.drop = [0x55]
        self.assertIsNone(self.ask(driver, 0x55, 2))
        driver.unanswered = {0x55}
        self.assertIsNone(self.ask(driver, 0x55, 1))
        self.assertEqual(driver.live["run_current"], 700)
        driver.unanswered = set()
        driver.answers_every, driver._requests = 3, 0
        self.assertEqual([self.ask(driver, 0x37) for _ in range(6)], [None, None, [1]] * 2)
        driver.answers_every, driver.silent = 1, True
        self.assertIsNone(self.ask(driver, 0x37))

    def test_the_detector_starts_after_arming(self) -> None:
        driver = self.driver()
        self.assertEqual(self.ask(driver, 0xf2), [0, 1, 0, 0, 0, 0, 0, 0])
        self.ask(driver, 0x56, 1)
        self.assertEqual(self.ask(driver, 0xf2)[:3], [1, 1, 0])
        self.now += .15
        self.assertEqual(self.ask(driver, 0xf2)[:3], [1, 2, 0])
        # Armed again it starts nothing new, and disarmed before it started it never does.
        self.ask(driver, 0x56, 1)
        self.now += .15
        self.ask(driver, 0x56, 2)
        self.ask(driver, 0x56, 1)
        self.ask(driver, 0x56, 2)
        self.now += .15
        self.assertEqual(self.ask(driver, 0xf2)[:3], [0, 2, 0])
        self.ask(driver, 0x56, 1)
        driver.fire()
        self.assertEqual(self.ask(driver, 0xf2)[::2][:2], [0, 1])

    def test_an_overcurrent_holds_the_motor_off_until_a_reboot(self) -> None:
        driver = self.driver()
        driver.enable(True)
        self.assertTrue(driver.drives_motor)
        driver.trip(9)
        self.assertEqual(self.ask(driver, 0x37), [9])
        self.now += .2
        self.assertEqual(self.ask(driver, 0x4a), [9, 255, 255, 255, 255])
        driver.enable(False)
        driver.enable(True)
        # It reads healthy, but its detector doesn't start.
        self.assertEqual(self.ask(driver, 0x37), [1])
        self.ask(driver, 0x56, 1)
        self.now += 1.
        self.assertEqual(self.ask(driver, 0xf2)[:2], [1, 1])
        self.assertFalse(driver.drives_motor)
        driver.boot()
        self.assertTrue(driver.drives_motor)
        # With an overcurrent stored first, the next isn't stored and holds nothing, but reads 9 until a reboot.
        self.now += 30.
        driver.trip(9)
        self.now += 1.
        driver.enable(False)
        self.assertEqual((self.ask(driver, 0x37), driver.held), ([9], False))
        # Standing still it turns into 2.
        driver.boot()
        self.now += 30.
        driver.trip(9, standstill=True)
        self.now += .2
        self.assertEqual(self.ask(driver, 0x37), [2])

    def test_faults_are_hidden_after_a_boot_and_come_back_with_their_cause(self) -> None:
        driver = self.driver()
        driver.enable(True)
        driver.cause = 6
        driver.trip(6)
        self.assertEqual(self.ask(driver, 0x37), [6])
        driver.enable(False)
        self.assertEqual(self.ask(driver, 0x37), [1])
        driver.enable(True)
        self.assertEqual(self.ask(driver, 0x37), [6])
        driver.boot()
        self.assertEqual(self.ask(driver, 0x37), [1])
        self.now += 10.1
        self.assertEqual(self.ask(driver, 0x37), [6])
        driver.cause = 3
        driver.boot()
        self.assertEqual(self.ask(driver, 0x37), [3])
        # Only a reboot clears overheating.
        driver.cause = None
        driver.boot()
        self.now += 30.
        driver.trip(8)
        driver.enable(False)
        self.assertEqual(self.ask(driver, 0x37), [8])
        driver.boot()
        self.now += 30.
        self.assertEqual(self.ask(driver, 0x37), [1])

    def test_a_lasting_fault_fills_the_places(self) -> None:
        driver = self.driver()
        driver.stored = [5, 255, 255, 255, 255]
        driver.trip(4)
        self.now += .2
        self.assertEqual(driver.update().stored, [5, 4, 4, 255, 255])
        self.now += 1.
        self.assertEqual(self.ask(driver, 0x4a), [4] * 5)
        # Storing it stored the live run current too.
        self.assertGreater(driver.stores, 0)

    def test_hardware_1_3(self) -> None:
        driver = self.driver(version=stand_in.HARDWARE_1_3)
        self.assertEqual(self.ask(driver, 0xa4, 4, 0xb0, 0), [1])
        self.assertEqual(self.ask(driver, 0xa0, 16), [1])
        self.assertEqual((driver.live["run_current"], driver.live["microsteps"]), (1200, 16))


class BusTest(unittest.TestCase):
    """The bus in Klipper's own reactor."""

    def printer(self):
        printer = Printer()
        self.events = []
        for axis in "xy":
            printer.register_event_handler("cl:" + axis, lambda data, axis=axis: self.events.append(
                (round(printer.reactor.now - 1000., 2), axis, data.hex(" "))))
        return printer

    def send(self, printer, *bodies, addr=1):
        for body in bodies:
            printer.bus.send_command(addr, frame(addr, *body))

    def test_one_request_at_a_time(self) -> None:
        printer = self.printer()
        printer.drivers["x"].drop = [0x40]
        # Whatever the timeout given, one without an answer holds the next for half a second.
        printer.bus.send_command(1, frame(1, 0x40), timeout=5.)
        self.send(printer, (0x37,))
        self.assertEqual((len(printer.bus.send_queue), printer.bus.awaiting_response), (1, True))
        printer.run(1.)
        self.assertEqual([round(when - 1000., 1) for when, _ in printer.bus.sent], [0., .5])
        self.assertEqual([event[1:] for event in self.events], [("x", "fb 01 37 01 34")])
        self.assertFalse(printer.bus.awaiting_response)
        # One that expects no response doesn't hold it.
        printer.bus.send_command(1, frame(1, 0x41), expects_response=False)
        self.send(printer, (0x37,), addr=3)
        self.assertEqual(printer.bus.functions(), [0x40, 0x37, 0x41, 0x37])

    def test_any_frame_from_the_driver_asked_frees_the_bus(self) -> None:
        printer = self.printer()
        printer.drivers["x"].silent = True
        self.send(printer, (0x37,), (0x40,))
        printer.call(printer.bus.arrive, frame(3, 0x37, 1, start=0xfb))
        self.assertEqual(len(printer.bus.send_queue), 1)
        printer.call(printer.bus.arrive, bytes((0xfb, 1, 0x35)))
        self.assertEqual(len(printer.bus.send_queue), 0)
        self.assertEqual([event[1] for event in self.events], ["y", "x"])
        with self.assertRaises(IndexError):
            printer.call(printer.bus.arrive, b"\xfb")

    def test_late_and_altered_replies(self) -> None:
        printer = self.printer()
        driver = printer.drivers["x"]
        driver.delays = {0x37: 1.2}
        driver.alter = lambda request, reply: reply[:-1] + bytes((reply[-1] ^ 1,))
        self.send(printer, (0x37,))
        printer.run(2.)
        self.assertEqual(self.events, [(1.2, "x", "fb 01 37 01 35")])

    def test_reply_times_follow_the_mainboard(self) -> None:
        for qidi, setting in ((False, .01), (True, .06)):
            printer = self.printer()
            printer.bus.qidi_mainboard = qidi
            self.send(printer, (0x37,))
            printer.run(1.)
            self.send(printer, (0x88, 0))
            printer.run(1.)
            self.assertEqual([event[0] for event in self.events], [.01, 1. + setting])

    def test_requests_nobody_is_known_to_answer_are_kept(self) -> None:
        printer = self.printer()
        self.send(printer, (0x60,))
        printer.bus.send_command(1, b"\xfa\x01\x37\x00")
        printer.run(1.)
        self.assertEqual(printer.bus.unknown, [frame(1, 0x60), b"\xfa\x01\x37\x00"])
        self.assertEqual(self.events, [])

    def test_nothing_passes_after_a_shutdown(self) -> None:
        printer = self.printer().start()
        printer.drivers["y"].enable(True)
        printer.call(printer.invoke_shutdown, "stop")
        self.send(printer, (0x37,))
        printer.run(1.)
        self.assertEqual((self.events, printer.shutdowns), ([], ["stop"]))
        self.assertFalse(printer.drivers["y"].enabled)

    def test_waits_in_a_connect_handler_and_ends_them_at_a_restart(self) -> None:
        printer = self.printer()
        reactor = printer.reactor
        answers, ended = [], []

        def wait(wanted):
            completion = reactor.completion()
            printer.register_event_handler("cl:x", lambda data: completion.complete(data[2]))
            self.send(printer, (wanted,))
            answers.append(completion.wait(reactor.monotonic() + 5.))
        printer.register_event_handler("klippy:connect", lambda: wait(0x47))
        printer.start()
        self.assertEqual((answers, printer.state), ([0x47], "ready"))
        self.assertAlmostEqual(printer.ready_after, .06, places=2)
        printer.drivers["x"].silent = True

        def forever():
            try:
                wait(0x37)
            except BaseException as error:
                ended.append(type(error).__name__)
                raise
        reactor.register_callback(lambda eventtime: forever())
        printer.run(1.)
        printer.finalize()
        self.assertEqual(ended, ["GreenletExit"])
        again = Printer(after=printer)
        self.assertIs(again.drivers["x"], printer.drivers["x"])
        self.assertGreater(again.reactor.now, reactor.now)

    def test_a_connect_handler_that_fails(self) -> None:
        printer = Printer()

        def fail():
            raise printer.command_error("no")
        printer.register_event_handler("klippy:connect", fail)
        printer.start()
        self.assertEqual((printer.state, str(printer.connect_error)), ("error", "no"))


class UpgradeTest(unittest.TestCase):
    """The updater's calls, in the order and at the times the recording has them."""

    def printer(self, *outcomes, complete=True):
        printer = Printer()
        bus, helper = printer.bus, printer.bus.upgrade_helper
        helper.outcomes = list(outcomes)
        for axis, driver in printer.drivers.items():
            bus.register_closedloop_addr(driver.addr, axis)
            bus.register_closedloop_name(driver.addr, axis)
            helper.register_gcode(printer.gcode_dispatch, axis)

        def received(data):
            if data[2] == 0x37 and helper.get_upgrade_status(1)["status"] == "await_motor_status" and complete:
                helper.complete_upgrade(1)
        printer.register_event_handler("cl:x", received)
        return printer.start()

    def test_a_transfer(self) -> None:
        printer = self.printer()
        bus, helper = printer.bus, printer.bus.upgrade_helper
        printer.drivers["x"].version = stand_in.VERSION_13
        started = printer.reactor.now
        printer.gcode("UPGRADE_MOTOR STEPPER=x FILE=/tmp/fw.bin")
        self.assertAlmostEqual(printer.reactor.now - started, 4.2, places=1)
        self.assertEqual((bus.get_status(), bus.is_upgrading(1), bus.is_upgrading(3)),
                         ({"upgrading_addrs": [1]}, True, False))
        # Neither driver gets anything meanwhile, and the bus keeps what was sent into it.
        self.assertTrue(printer.drivers["y"].silenced)
        bus.send_command(3, frame(3, 0x37))
        self.assertEqual(bus.sent_into_upgrade, [frame(3, 0x37)])
        printer.run(10.)
        status = helper.get_upgrade_status(1)
        self.assertEqual((status["is_upgrading"], status["status"]), (True, "in_progress"))
        self.assertTrue(0 < status["percentage"] < 98)
        printer.run(12.)
        self.assertEqual(helper.get_upgrade_status(1),
                         {"is_upgrading": True, "percentage": 99., "status": "await_motor_status"})
        printer.run(12.)
        self.assertEqual(helper.get_upgrade_status(1), {"is_upgrading": False, "percentage": 100., "status": "success"})
        self.assertFalse(bus.is_any_upgrading())
        self.assertFalse(printer.drivers["y"].silenced)
        self.assertEqual(printer.drivers["x"].version, stand_in.VERSION_15)
        recorded = [entry[1] for entry in FRAMES["upgrade"]["success"]["frames"]
                    if isinstance(entry, list) and entry[1].startswith("fa")]
        sent = [data.hex(" ") for _, data in bus.sent if data != frame(3, 0x37)]
        self.assertEqual(sent, recorded[:len(sent)])
        self.assertEqual(len(sent), 6)

    def test_transfers_that_fail(self) -> None:
        for outcome, seconds, percentage in (("loader silent", 21., 0.), ("never returns", 82., 99.)):
            with self.subTest(outcome):
                printer = self.printer(outcome)
                printer.gcode("UPGRADE_MOTOR STEPPER=x FILE=/tmp/fw.bin")
                printer.run(seconds)
                self.assertEqual(printer.bus.upgrade_helper.get_upgrade_status(1),
                                 {"is_upgrading": False, "percentage": percentage, "status": "timeout"})
                self.assertFalse(printer.bus.is_any_upgrading())
                self.assertIsNone(printer.drivers["x"].receive(frame(1, 0x37)))

    def test_an_update_nobody_completes_times_out(self) -> None:
        printer = self.printer(complete=False)
        printer.gcode("UPGRADE_MOTOR STEPPER=x FILE=/tmp/fw.bin")
        printer.run(82.)
        self.assertEqual(printer.bus.upgrade_helper.get_upgrade_status(1)["status"], "timeout")
        with self.assertRaises(KeyError):
            printer.bus.upgrade_helper.complete_upgrade(1)

    def test_which_command_a_driver_takes(self) -> None:
        for hardware, command, taken in ((None, "UPGRADE_MOTOR", True), (None, "UPGRADE_MOTOR_V13", False),
                                         (0x91, "UPGRADE_MOTOR", True), (0x13, "UPGRADE_MOTOR", False)):
            with self.subTest(hardware=hardware, command=command):
                printer = self.printer()
                if hardware is not None:
                    printer.bus.register_device_property(1, "hd_version", hardware)
                    printer.bus.register_device_property(1, "version_ok", True)
                printer.gcode(command + " STEPPER=x FILE=/tmp/fw.bin")
                self.assertEqual(printer.bus.is_upgrading(1), taken)

    def test_version_gate(self) -> None:
        bus = Printer().bus
        for hardware, commands in FRAMES["version_gate"].items():
            if hardware != "None":
                bus.register_device_property(1, "hd_version", int(hardware, 16))
                bus.register_device_property(1, "version_ok", True)
            else:
                bus.device_properties.clear()
            for command, prefix in (("UPGRADE_MOTOR", 16), ("UPGRADE_MOTOR_V13", 19)):
                with self.subTest(hardware=hardware, command=command):
                    self.assertEqual(bus.check_version_match(1, prefix), commands[command])


class GuardTest(unittest.TestCase):
    """The real homing guard arms the stand-in's drivers, on either reactor."""

    ARM = "SET_HOMING_STATE STEPPER=x VALUE=1\nSET_HOMING_STATE STEPPER=y VALUE=1\nSET_HOMING_MODE STEPPER=x VALUE=1"

    def printer(self):
        printer = Printer()
        for axis, driver in printer.drivers.items():
            for command, func in (("SET_HOMING_STATE", 0x55), ("SET_HOMING_MODE", 0x56)):
                printer.gcode_dispatch.register_mux_command(
                    command, "STEPPER", axis, lambda gcmd, addr=driver.addr, func=func: printer.bus.send_command(
                        addr, frame(addr, func, gcmd.get_int("VALUE"))))
            printer.bus.register_device_property(driver.addr, "version", "03.01.10.15")
        printer.objects["toolhead"] = types.SimpleNamespace(
            get_kinematics=lambda: types.SimpleNamespace(get_steppers=lambda: []))
        printer.guard = printer.load(load_extra("homing_guard", "vo_homing_guard"), "vo_homing_guard")
        return printer.start()

    def test_arming(self) -> None:
        printer = self.printer()
        printer.call(printer.guard.arm, "x", lambda: printer.gcode_dispatch.run_script_from_command(self.ARM))
        self.assertEqual([printer.drivers[a].live["run_current"] for a in "xy"], [700, 700])
        self.assertEqual((printer.drivers["x"].armed, printer.drivers["x"].starts), (1, 2))

    def test_a_driver_that_holds_its_motor_off(self) -> None:
        printer = self.printer()
        printer.drivers["x"].held = True
        with self.assertRaisesRegex(printer.command_error, "detector didn't start"):
            printer.call(printer.guard.arm, "x", lambda: printer.gcode_dispatch.run_script_from_command(self.ARM))

    def test_the_bus_on_the_shared_reactor_stand_in(self) -> None:
        reactor, events = Reactor(), []
        printer = types.SimpleNamespace(send_event=lambda name, data: events.append((name, data)),
                                        is_shutdown=lambda: False)
        bus = Bus(printer, reactor, {"x": Driver("x")})
        bus.send_command(1, frame(1, 0x47))
        reactor.completion().wait(reactor.now + .05)
        self.assertEqual(events, [])
        reactor.completion().wait(reactor.now + .05)
        self.assertEqual([(name, len(data)) for name, data in events], [("cl:x", 38)])


class RecordingTest(unittest.TestCase):
    def test_every_recorded_frame_is_whole(self) -> None:
        found = []

        def walk(value):
            if isinstance(value, str):
                found.extend(match for match in re.findall(r"\bf[ab](?: [0-9a-f]{2}){2,}\b", value))
            elif isinstance(value, (list, dict)):
                for item in ([*value, *value.values()] if isinstance(value, dict) else value):
                    walk(item)
        about = FRAMES["about"]
        walk({name: value for name, value in FRAMES.items() if name != "about"})
        frames = set(found)
        self.assertGreater(len(frames), 150)
        for text in frames - set(about["frames_malformed_on_purpose"]):
            data = bytes.fromhex(text)
            self.assertEqual(sum(data[:-1]) & 0xff, data[-1], text)


if __name__ == "__main__":
    unittest.main()
