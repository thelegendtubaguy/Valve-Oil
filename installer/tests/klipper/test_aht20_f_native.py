"""Valve Oil's sensor for a QIDI Box's heater (klipper/klippy/extras/aht20_f.py), which reads the AHT20 through
vo_klippy.so, against what QIDI's compiled aht20_f.so did on the same simulated Box (box_sensor.py).

The Box heats on this sensor. QIDI's module gave the heater 0 C when it couldn't read it, which heats at full power,
and a reply that never came, or a short one, shut Klipper down and ended the print. aht20_f_recording.json is QIDI's
module, recorded and checked by gcode_flow/test_aht20_f_recording.py. DIFFERENCES has each way Valve Oil's module
differs from it, with why.

The tests with the library need a host build of it (scripts/check_vo_services.py)."""
from __future__ import annotations

import json
import math
import os
import unittest
from pathlib import Path

from installer.tests.klipper import box_sensor
from installer.tests.klipper.box_sensor import FAULTS, HELD, ROOM, SCENARIOS, Box, observe, quiet
from installer.tests.klipper_fakes import load_vo_klippy

RECORDED = json.loads(Path(__file__).with_name("aht20_f_recording.json").read_text(encoding="utf-8"))
# The scenarios with a measurement that fails. A dropped reply is asked for again, so none does.
FAULTY = {name for name in SCENARIOS if name.startswith(tuple(set(FAULTS) - {"dropped reply"}))}
FOR_GOOD = {name for name in FAULTY if name.endswith(" for good")}
# Those with no reply at all, which take longer to notice.
SILENT = {name for name in FAULTY if name.startswith(("no reply", "link gone"))}
COLD = "colder than it measures"
SHUTDOWN = "Klipper shuts down"
LATE = "Klipper held for 4 s"

# What observe() gives that differs from QIDI's module's, the scenarios it differs in, and why.
DIFFERENCES = (
    ("first report after", {"good"}, "QIDI's module holds Klipper's start for the first measurement, which only its log "
                                     "gets. Valve Oil's gives it to the heater."),
    ("seconds between reports", {"good"}, "10 ms go to the reply before it is looked at, and nothing waits for it."),
    ("next good report after", {"good", *FAULTY - FOR_GOOD}, "The same 10 ms. After a lost reply the next measurement "
                                                             "starts at once, without a reset and the sensor's registers."),
    ("commands", {*FOR_GOOD, "no reply once", SHUTDOWN, COLD},
     "The registers QIDI's module reads and writes back after a reset aren't touched. With the bus failing, it wrote "
     "garbage to the sensor's calibration. A missing reply is asked for again without waiting for the board, and nothing "
     "is asked of a Klipper that shut down."),
    ("first reports", {*FAULTY, COLD}, "Each failed measurement is no reading for the heater. QIDI's module kept quiet "
                                       "about up to three, then gave 0 C."),
    ("output off after", {*FAULTY, COLD}, "The heater is off from the first failed measurement until the next good one."),
    ("heat ends after", {*FOR_GOOD, "no reply once", COLD}, "The heat ends at the fourth failed measurement in a row, "
                                                            "whatever is wrong with it. QIDI's module ended it at the "
                                                            "first missing reply, and shut Klipper down at a second."),
    ("console", {*FOR_GOOD, COLD}, "The console says that the heat ended and why."),
    ("shutdown", {"no reply for good", "short for good"}, "A sensor that fails doesn't end a print."),
    ("crashes", {"no reply for good", "short for good", SHUTDOWN}, "Nothing waits for a reply, so none that is missing leaves the timer as an error."),
    ("status", {"no reply for good", "short for good", "link gone for good", COLD}, "A sensor that is gone reads 0."),
    ("status", {"dropped reply once", "dropped reply for good", "no reply once", "busy three times",
                "garbled three times"}, "Heat that paused at another moment, or for longer, leaves the air another 0.01 C "
                                        "to 0.2 C warmer or cooler."),
    *((fact, {LATE}, "A temperature from more than 3 s ago isn't used, and the Box measures again.")
      for fact in ("first reports", "next good report after", "output off after", "status")),
    ("full power", {COLD}, "A temperature the AHT20 can't measure is no reading."),
)


def _host_library():
    # scripts/check_vo_services.py sets VO_KLIPPY_LIB, and a cross-check it asks for can't pass by being skipped
    if not os.environ.get("VO_KLIPPY_LIB"):
        return None
    import cffi  # noqa: F401
    loader = load_vo_klippy("vo_test_box_sensor_vo_klippy")
    assert loader.get_lib() is not None, "VO_KLIPPY_LIB is set, so the library must load"
    return box_sensor.load_extras(loader)


NATIVE = _host_library()


class WithoutTheLibraryTests(unittest.TestCase):
    """A Klipper whose vo_klippy.so is missing or another release's starts as it does for the library's other users.
    The Box just doesn't heat."""

    def test_the_box_never_heats_and_klipper_runs(self):
        extras = box_sensor.load_extras()
        with quiet():
            box = Box(extras, extras.aht20_f).run(5.)
            for _ in range(3):
                box.heater.set_temp(HELD)
                box.run(30.)
        self.assertEqual((box.pin.sent, box.heater.target_temp), ([], 0.))
        self.assertEqual((box.crashes, box.shutdown), ([], None))
        self.assertEqual(box.status(), {"temperature": 0., "humidity": 0.})
        self.assertEqual(len(box.console), 3)
        self.assertIn("vo_klippy.so can't be used", box.console[0])
        warnings = box.objects["vo_box_heater_refresh"].printer_warnings()
        self.assertEqual([warning["id"] for warning in warnings], ["box_sensor_unreadable_box1"])

    def test_a_board_with_newer_klippers_i2c_commands_never_heats_either(self):
        """No Box firmware has them."""
        extras = NATIVE or box_sensor.load_extras()
        with quiet():
            box = Box(extras, extras.aht20_f)
            box.link.parser = box_sensor.parser(box_sensor.NEWER_KLIPPER)
            box.run(5.)
            box.heater.set_temp(HELD)
            box.run(30.)
        self.assertEqual((box.pin.sent, box.heater.target_temp, box.crashes), ([], 0., []))


@unittest.skipIf(NATIVE is None, "needs VO_KLIPPY_LIB naming a host build of vo_klippy and cffi")
class SensorTests(unittest.TestCase):
    maxDiff = None

    def box(self, **options):
        return Box(NATIVE, NATIVE.aht20_f, **options)

    @classmethod
    def setUpClass(cls):
        with quiet():
            cls.seen = {name: observe(Box(NATIVE, NATIVE.aht20_f), name) for name in SCENARIOS}

    def test_every_difference_from_qidis_module_is_listed_with_why(self):
        self.assertEqual(set(self.seen), set(RECORDED["scenarios"]))
        differs = {(fact, name) for name, seen in self.seen.items() for fact in seen
                   if json.loads(json.dumps(seen[fact])) != RECORDED["scenarios"][name][fact]}
        listed = {(fact, name) for fact, names, why in DIFFERENCES for name in names if why}
        self.assertEqual(sorted(differs - listed), [], "differences without a reason")
        self.assertEqual(sorted(listed - differs), [], "reasons without a difference")

    def test_temperature_and_humidity_are_qidis_to_the_last_digit(self):
        with quiet():
            box = self.box().run(2.)
            for temperature_raw, humidity_raw, temperature, status in RECORDED["conversions"]:
                with self.subTest(temperature=temperature):
                    self.assertEqual(box_sensor.convert(box, temperature_raw, humidity_raw), [temperature, status])

    def test_the_heater_goes_off_sooner_than_with_qidis_module(self):
        """Every failure turns the heater's output off, within 0.12 s of the reply that failed or 0.45 s of asking for one
        that never comes, and before QIDI's module turned it off or shut Klipper down."""
        for name in sorted(FAULTY | {COLD}):
            with self.subTest(name):
                seen, recorded = self.seen[name], RECORDED["scenarios"][name]
                self.assertLess(seen["output off after"], 1.05 if name in SILENT else .73)
                self.assertLess(seen["output off after"], recorded["output off after"] or math.inf)
                self.assertFalse(seen["full power"])
                self.assertEqual(seen["crashes"], [])

    def test_a_sensor_that_stays_away_ends_the_heat_and_says_why(self):
        for name in sorted(FOR_GOOD | {COLD}):
            with self.subTest(name):
                seen = self.seen[name]
                self.assertLess(seen["heat ends after"], 3.7)
                self.assertEqual(len(seen["console"]), 1)
                self.assertIn("Code:QDE_005_001; Message:Heater heater_box1 turned off", seen["console"][0])
                self.assertEqual(seen["status"], {"temperature": 0., "humidity": 0.})
                self.assertIsNone(seen["shutdown"])

    def test_one_failed_reading_only_interrupts_the_heat(self):
        for name in sorted(FAULTY - FOR_GOOD | {LATE}):
            with self.subTest(name):
                seen = self.seen[name]
                self.assertIsNone(seen["heat ends after"])
                self.assertAlmostEqual(seen["status"]["temperature"], HELD, delta=1.)
                self.assertEqual(seen["console"], [])

    def test_a_box_at_0_c_still_heats(self):
        """QIDI's module gave 0 C for no reading, and the two are no longer the same."""
        with quiet():
            box = self.box(air=0.)
            box.run(3.)
            box.heater.set_temp(HELD)
            box.run(1.)
        self.assertEqual(box.pin.sent[0][1], 1.)

    def test_a_dropped_reply_is_asked_for_again(self):
        """A board drops a reply when its USB buffer is full, and the heater never notices."""
        self.assertEqual(self.seen["dropped reply once"]["first reports"][0], "49")
        self.assertIsNone(self.seen["dropped reply once"]["output off after"])

    def test_a_failed_measurement_never_repeats_the_last_value(self):
        """The air only gets warmer here, so a temperature that isn't above the one before would be an old one."""
        for fault in FAULTS:
            with self.subTest(fault=fault), quiet():
                box = self.box()

                def warm(step):
                    box.air += step / 2.
                box.reactor.passing = warm
                box.run(3.)
                box.heater.set_temp(60.)
                box.chip.faults.extend(([None] * 3 + [fault]) * 20)
                box.run(60.)
                temperatures = [temp for _, temp in box.good_reports()]
                self.assertGreater(len(temperatures), 40)
                self.assertEqual(temperatures, sorted(set(temperatures)))

    def test_nothing_waits_for_the_board(self):
        """Klipper's main loop starts another greenlet for its timers when one waits."""
        with quiet():
            box = self.box()
            box.run(3.)
            box.heater.set_temp(HELD)
            box.reactor.pause = lambda waketime: self.fail("waited")
            box.run(3.)
            box.link.unplug()
            box.run(20.)
        self.assertEqual(box.crashes, [])

    def test_a_shutdown_while_a_read_is_under_way(self):
        """The boards refuse commands then. QIDI's module went on asking and crashed Klipper, which hid the reason."""
        for pause in (.05, .605):
            with self.subTest(pause=pause), quiet():
                box = self.box()
                box.run(3.)
                box.heater.set_temp(HELD)
                box.run(10.)
                while box.link.sent[-1][1] != b"\xac\x33\x00":
                    box.run(.05)
                box.run(box.link.sent[-1][0] + pause - box.reactor.now)
                box.chip.fault = "no reply"
                box.invoke_shutdown("Test shutdown")
                sent, reports = len(box.link.sent), len(box.reports)
                box.run(30.)
                box.heater.set_temp(HELD)
                box.run(5.)
                self.assertEqual((box.crashes, box.shutdown), ([], "Test shutdown"))
                self.assertEqual((len(box.link.sent), len(box.reports)), (sent, reports))
                self.assertEqual(box.pin.output(), 0.)

    def test_a_restart_after_the_box_is_plugged_in_again(self):
        """Klipper makes everything new on a restart, and the link of before hands over nothing more."""
        with quiet():
            box = self.box()
            box.run(3.)
            box.link.unplug()
            box.run(10.)
            sinks = box.link.sinks
            self.assertEqual(len(sinks), 1)
            box.send_event("klippy:disconnect")
            self.assertEqual(sinks, [])
            again = self.box(air=33.).run(2.)
        self.assertEqual(round(again.status()["temperature"]), 33)
        self.assertEqual(again.crashes, [])

    def test_a_sensor_without_a_heater(self):
        """An operator's [temperature_sensor] can have one. It gets 0 for no reading, since Klipper puts what it gets
        in its status."""
        with quiet():
            box = self.box(heater=False)
            box.run(5.)
            box.chip.faults.extend(["garbled"] * 1000)
            box.run(10.)
        self.assertEqual({temp for _, temp in box.reports[-5:]}, {0.})
        self.assertEqual((box.crashes, box.console), ([], []))


@unittest.skipIf(NATIVE is None, "needs VO_KLIPPY_LIB naming a host build of vo_klippy and cffi")
class OffHeaterTests(unittest.TestCase):
    """vo_box_heater_refresh lets an off Box heater's sensor be read every 10 s. The Box's temperature is only for
    show and for its fans then."""

    def box(self, **options):
        with quiet():
            return Box(NATIVE, NATIVE.aht20_f, **options)

    def gaps(self, box, since=0.):
        reports = [when for when, _ in box.reports if when >= since]
        return {round(later - earlier, 2) for earlier, later in zip(reports, reports[1:])}

    def test_an_off_box_heater_reads_its_sensor_every_ten_seconds(self):
        box = self.box()
        box.run(60.)
        self.assertEqual(self.gaps(box), {10.61})
        self.assertEqual(box.pin.sent, [])

    def test_a_target_reads_the_sensor_at_once_and_then_at_qidis_rate(self):
        """Heating can't wait out a 10 s gap: the heater's control and its checks need QIDI's rate."""
        box = self.box()
        box.run(24.)
        start = box.reactor.now
        box.heater.set_temp(HELD)
        box.run(5.)
        self.assertLess(next(when for when, _ in box.reports if when > start) - start, .62)
        self.assertEqual(self.gaps(box, start), {.71})
        self.assertEqual(box.pin.sent[0][1], 1.)

    def test_the_heater_keeps_qidis_rate_until_its_output_is_off(self):
        """After its target drops to 0, a heater still holds its output until the next reading sends 0, and its MCU
        shuts the Box down if a held output gets no update within its limit."""
        for target, settle in ((50., 60.), (26., 1800.)):
            with self.subTest(target=target):
                # Near 26 C the output is low enough that Klipper holds it rather than send 0 until a resend is due.
                box = self.box()
                box.run(3.)
                box.heater.set_temp(target)
                box.run(settle)
                self.assertGreater(box.heater.last_pwm_value, 0.)
                start = box.reactor.now
                box.heater.set_temp(0.)
                box.run(40.)
                self.assertEqual(box.pin.sent[-1][1], 0.)
                off = box.pin.sent[-1][0]
                self.assertLess(off - start, 2.)
                self.assertEqual(self.gaps(box, off), {10.61})
                for (when, value), (later, _) in zip(box.pin.sent, box.pin.sent[1:]):
                    if value:
                        self.assertLess(later - when, NATIVE.refresh.BOX_HEAT_TIME)

    def test_the_box_temperature_holds_between_reads_while_off(self):
        """Klipper reads a heater as 0 C 7 s after its last reading. QIDI's Box fans and vo_box_circulation read
        it each second to run the fans while the Box air is warm."""
        box = self.box(air=40.)
        box.run(21.)
        self.assertGreater(box.reactor.now - box.reports[-1][0], 9.)
        self.assertAlmostEqual(box.heater.get_temp(box.reactor.now)[0], 40., delta=1.)

    def test_an_off_box_heater_that_stops_reading_reads_0(self):
        box = self.box(air=40.)
        with quiet():
            box.run(1.)
            box.chip.faults.extend(["garbled"] * 1000)
            box.run(20.)
        self.assertEqual(box.heater.get_temp(box.reactor.now)[0], 0.)
        self.assertEqual(box.status()["temperature"], 0.)
        self.assertEqual(box.console, [])

    def test_heating_from_off_starts_as_at_qidis_rate(self):
        """The first reading after a 10 s gap hands the PID a 10 s time step. Its derivative is the slope over the gap,
        and its integral takes 10 s of the new error. With the air a few degrees below the target the output is full
        and Klipper keeps none of that integral. Closer, the integral starts up to 10 s of heating ahead, and the
        Box overshoots at most 0.2 C more than at QIDI's rate."""
        for air, target in ((ROOM, 50.), (48., 50.), (27., 30.), (30., 30.)):
            with self.subTest(target=target, air=air):
                peaks = []
                for slow in (False, True):
                    box = self.box(air=air)
                    box.run(1.)
                    if not slow:
                        box.sensor.off_heater = None
                    box.run(20.)
                    box.air = air
                    box.heater.set_temp(target)
                    peak = 0.
                    for _ in range(1200):
                        box.run(1.)
                        peak = max(peak, box.air)
                    peaks.append(peak)
                self.assertLess(peaks[1] - peaks[0], .2)
                self.assertAlmostEqual(box.air, target, delta=1.)


if __name__ == "__main__":
    unittest.main()
