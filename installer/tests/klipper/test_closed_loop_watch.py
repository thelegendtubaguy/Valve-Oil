"""vo_closed_loop_watch: a Max 4 closed-loop driver that doesn't report its firmware version for 30 s gets one line in
klippy.log and the console and a printer warning until it answers, and so does one that stops answering."""
from __future__ import annotations

import unittest

from installer.tests.klipper import closed_loop_drivers
from installer.tests.klipper_fakes import Reactor, load_extra

watch_module = load_extra("closed_loop_watch")
printer_warnings = load_extra("printer_warnings")


class _Driver:
    def __init__(self):
        self.status = {"stepper_version": None, "stepper_state": "not ready",
                       "upgrade_status": {"is_upgrading": False, "percentage": 0.0, "status": "idle"}}

    def answer(self, version="03.01.10.15"):
        self.status.update(stepper_version=version, stepper_state="idle")

    def get_status(self, eventtime):
        return dict(self.status)


class _Gcode:
    def __init__(self):
        self.lines = []

    def respond_info(self, text):
        self.lines.append(text)

    def respond_raw(self, text):
        self.lines.append(text)


class ClosedLoopWatchTest(unittest.TestCase):
    def setUp(self) -> None:
        self.reactor = Reactor()
        self.gcode = _Gcode()
        self.objects = {"gcode": self.gcode, "closed_loop x": _Driver(), "closed_loop y": _Driver()}
        handlers = {}
        test = self

        class Printer:
            def get_printer(self):
                return self

            def get_reactor(self):
                return test.reactor

            def get_start_args(self):
                return {}

            def register_event_handler(self, event, handler):
                handlers[event] = handler

            def lookup_object(self, name, default=None):
                return test.objects.get(name, default)

        self.printer = Printer()
        self.watch = watch_module.ClosedLoopWatch(self.printer)
        self.objects["vo_closed_loop_watch"] = self.watch
        self.ready = handlers["klippy:ready"]

    def run_for(self, seconds: float) -> None:
        end = self.reactor.now + seconds
        while True:
            timer = min(self.reactor.timers, key=lambda t: t.waketime)
            if timer.waketime > end:
                break
            self.reactor.now = timer.waketime
            timer.waketime = timer.callback(self.reactor.now)
        self.reactor.now = end

    def warnings(self):
        warnings = printer_warnings.PrinterWarnings(self.printer)
        return [w for w in warnings.get_status(self.reactor.now)["warnings"] if w["id"] == "closed_loop_driver"]

    def test_drivers_answering_after_a_few_seconds_say_nothing(self) -> None:
        self.ready()
        self.run_for(6)
        self.objects["closed_loop x"].answer()
        self.objects["closed_loop y"].answer()
        with self.assertNoLogs(level="WARNING"):
            self.run_for(120)
        self.assertEqual(self.gcode.lines, [])
        self.assertEqual(self.warnings(), [])

    def test_a_driver_that_never_answers_is_said_once_and_warned_until_it_answers(self) -> None:
        self.ready()
        self.objects["closed_loop x"].answer()
        with self.assertLogs(level="WARNING") as logs:
            self.run_for(60)
        self.assertEqual(len(logs.records), 1)
        self.assertRegex(logs.output[0], r"vo_closed_loop_watch: Y closed-loop driver not answering for 30 s: "
                                         r"version None, state not ready")
        self.assertEqual(len(self.gcode.lines), 1)
        self.assertTrue(self.gcode.lines[0].startswith("!! The Y closed-loop motor driver has been silent or not ready"))
        [warning] = self.warnings()
        self.assertEqual(warning["level"], "error")
        self.assertIn("Check the Y motor's cable", warning["message"])

        self.objects["closed_loop y"].answer()
        with self.assertLogs(level="INFO") as logs:
            self.run_for(10)
        self.assertRegex(logs.output[-1], r"Y closed-loop driver answered after \d+ s: version 03.01.10.15")
        self.assertEqual(self.gcode.lines[-1], "The Y closed-loop motor driver is answering again.")
        self.assertEqual(self.warnings(), [])

    def test_a_driver_that_stops_answering_later_counts_from_then(self) -> None:
        self.ready()
        for driver in ("closed_loop x", "closed_loop y"):
            self.objects[driver].answer()
        self.run_for(300)
        # A driver that misses its status requests keeps its version.
        self.objects["closed_loop x"].status["stepper_state"] = "not connect"
        self.run_for(25)
        self.assertEqual(self.warnings(), [])
        self.run_for(10)
        [warning] = self.warnings()
        self.assertTrue(warning["message"].startswith("The X closed-loop motor driver has been silent"))
        # It answers, with a status nobody knows.
        self.objects["closed_loop x"].status["stepper_state"] = "not ready"
        self.run_for(10)
        self.assertEqual(self.warnings(), [warning])

    def test_both_drivers_silent_share_one_warning(self) -> None:
        self.ready()
        self.run_for(40)
        [warning] = self.warnings()
        self.assertTrue(warning["message"].startswith("The X and Y closed-loop motor drivers have been silent or not ready"))
        self.assertIn("Check the X and Y motors' cables", warning["message"])

    def test_a_driver_being_updated_is_left_alone(self) -> None:
        self.ready()
        self.objects["closed_loop x"].answer()
        self.objects["closed_loop y"].status["upgrade_status"]["is_upgrading"] = True
        self.run_for(120)
        self.assertEqual(self.warnings(), [])

    def test_printers_without_closed_loop_drivers_do_nothing(self) -> None:
        del self.objects["closed_loop x"], self.objects["closed_loop y"]
        self.ready()
        self.assertEqual(self.reactor.timers, [])
        self.assertEqual(self.warnings(), [])


class RealModuleTest(unittest.TestCase):
    """The watch on Valve Oil's closed_loop module, with stand-in drivers."""

    def test_a_driver_silent_during_a_session_is_warned_about_until_it_answers(self) -> None:
        printer = closed_loop_drivers.Printer()
        printer.load_drivers()
        printer.objects["vo_closed_loop_watch"] = printer.load(watch_module, "vo_closed_loop_watch")
        warnings = printer_warnings.PrinterWarnings(printer)

        def warned():
            return [w["message"] for w in warnings.get_status(printer.reactor.now)["warnings"]
                    if w["id"] == "closed_loop_driver"]
        printer.start().run(300.)
        self.assertEqual(warned(), [])
        printer.drivers["y"].silent = True
        with self.assertLogs(level="WARNING") as logs:
            printer.run(120.)
        self.assertEqual(printer.objects["closed_loop y"].get_status(printer.reactor.now)["stepper_state"],
                         "not connect")
        self.assertRegex("\n".join(logs.output), "Y closed-loop driver not answering for 30 s: version 03.01.10.15,"
                                                 " state not connect")
        [message] = warned()
        self.assertTrue(message.startswith("The Y closed-loop motor driver has been silent"), message)
        self.assertEqual(printer.shutdowns, [])
        printer.drivers["y"].silent = False
        printer.run(20.)
        self.assertEqual(warned(), [])
        self.assertIn("// The Y closed-loop motor driver is answering again.", printer.console)


if __name__ == "__main__":
    unittest.main()
