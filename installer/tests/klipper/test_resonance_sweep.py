"""vo_resonance_sweep: the sweeping test's switch and acceleration limits on Klipper's own resonance test, and where it
was in the test when a motor slipped."""
from __future__ import annotations

import types
import unittest

from installer.tests.helpers import REPO_ROOT, load_source
from installer.tests.klipper_fakes import CommandError, load_extra, vo_klippy_without_library


def _load_tester():
    """Klipper's resonance_tester, without its Rust library."""
    package = types.ModuleType("extras")
    package.__path__ = []
    return load_source("extras.resonance_tester", REPO_ROOT / "klipper/klippy/extras/resonance_tester.py", stand_ins={
        "extras": package, "extras.shaper_calibrate": types.ModuleType("shaper_calibrate"),
        "chelper": types.ModuleType("chelper"), "toolhead": types.ModuleType("toolhead"),
        "vo_klippy": vo_klippy_without_library()})


def _load():
    package = types.ModuleType("extras")
    package.__path__ = []
    package.vo_accel_capture = load_extra("accel_capture")
    return load_extra("resonance_sweep", "extras.vo_resonance_sweep", stand_ins={"extras": package})


resonance_tester = _load_tester()
resonance_sweep = _load()


class GCmd:
    error = CommandError

    def __init__(self, **params):
        self.params = params
        self.messages = []

    def get(self, name, default=None):
        return self.params.get(name, default)

    def get_float(self, name, default, **kwargs):
        return float(self.params.get(name, default))

    def get_int(self, name, default, **kwargs):
        return int(self.params.get(name, default))

    def respond_info(self, msg):
        self.messages.append(msg)


class Config:
    """[resonance_tester] as QIDI's printer.cfg has it."""

    def __init__(self, printer):
        self.printer = printer

    def get_printer(self):
        return self.printer

    def getfloat(self, name, default=None, **kwargs):
        return {"accel_per_hz": 150., "max_freq": 133.33}.get(name, default)


class ToolHead:
    """Records where the test sends the toolhead, and calls lookahead callbacks with a print time 0.01 s per queued
    move, as the moves are planned."""

    def __init__(self, fail_after=None, max_accel_cap=30000.):
        self.max_accel_cap = max_accel_cap
        self.positions = []
        self.fail_after = fail_after

    def get_position(self):
        return [195., 195., 10., 0.]

    def get_status(self, eventtime):
        return {"max_velocity": 600., "max_accel": 20000., "minimum_cruise_ratio": .5, "homed_axes": "xyz"}

    def set_max_velocities(self, *limits):
        pass

    limit_next_junction_speed = dwell = set_max_velocities

    def move(self, newpos, speed):
        if self.fail_after is not None and len(self.positions) >= self.fail_after:
            raise CommandError("Move out of range")
        self.positions.append(tuple(newpos))

    def register_lookahead_callback(self, callback):
        callback(100. + 0.01 * len(self.positions))


class Printer:
    def __init__(self, variables=None, toolhead=None, profile=None):
        self.toolhead = toolhead or ToolHead()
        self.objects = {
            "toolhead": self.toolhead, "configfile": None,
            "gcode": types.SimpleNamespace(run_script_from_command=lambda script: None),
            "save_variables": types.SimpleNamespace(allVariables=variables or {}),
            "gcode_macro _vo_printer": types.SimpleNamespace(variables=profile or {})}
        self.handlers = {}
        config = Config(self)
        self.generator = resonance_tester.SweepingVibrationsTestGenerator(config)
        self.executor = resonance_tester.ResonanceTestExecutor(config)
        self.objects["resonance_tester"] = types.SimpleNamespace(generator=self.generator, executor=self.executor)
        self.progress = resonance_sweep.load_config(config).progress
        self.handlers["klippy:connect"]()

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def get_reactor(self):
        return types.SimpleNamespace(monotonic=lambda: 0., pause=lambda waketime: None)

    def register_event_handler(self, event, callback):
        self.handlers[event] = callback

    def prepare(self, is_z=False, **params):
        gcmd = GCmd(**params)
        self.generator.prepare_test(gcmd, is_z)
        return gcmd

    def run_test(self, **params):
        gcmd = self.prepare(**params)
        self.executor.run_test(self.generator.gen_test(), resonance_tester.TestAxis("x"), gcmd)


class PrepareTest(unittest.TestCase):
    def test_switch_and_limits(self) -> None:
        cases = [
            # (variables, max_accel, profile limit, is_z, params, accel_per_hz, period)
            ({}, 30000., None, False, {}, 150., 1.2),
            ({"vo_resonance_sweep": 1}, 30000., None, False, {}, 150., 1.2),
            ({"vo_resonance_sweep": 0}, 30000., None, False, {}, 150., 0.),
            ({"vo_resonance_sweep": "off"}, 30000., None, False, {}, 150., 0.),
            ({"vo_resonance_sweep": 0}, 30000., None, False, {"SWEEPING_PERIOD": 1.2}, 150., 1.2),
            ({}, 20000., None, False, {}, 147., 1.2),       # Plus 5: 150 to 133.33 Hz plus the sweep needs 20400
            ({}, 20000., 13000., False, {}, 94., 1.2),      # Smart 5, which skipped steps sweeping at 20000
            ({}, 20000., 13000., True, {}, 15., 1.2),       # Z is left alone
        ]
        for variables, cap, limit, is_z, params, accel_per_hz, period in cases:
            with self.subTest(variables=variables, cap=cap, limit=limit, is_z=is_z, params=params):
                printer = Printer(variables, ToolHead(max_accel_cap=cap),
                                  {"resonance_sweep_max_accel": limit} if limit else None)
                gcmd = printer.prepare(is_z, **params)
                self.assertEqual(printer.generator.vibration_generator.test_accel_per_hz, accel_per_hz)
                self.assertEqual(printer.generator.test_sweeping_period, period)
                self.assertEqual(any("ACCEL_PER_HZ lowered from 150 to %g" % accel_per_hz in message
                                     for message in gcmd.messages), accel_per_hz in (147., 94.))
                self.assertIn("Resonance test %s sweeping: ACCEL_PER_HZ=%g" % (
                    "with" if period else "without", accel_per_hz), gcmd.messages[-1])

    def test_a_command_that_sets_its_acceleration_is_refused_not_lowered(self) -> None:
        cases = [
            (30000., {}, {"ACCEL_PER_HZ": 300}, "above max_accel 30000"),
            (20000., {}, {"ACCEL_PER_HZ": 150}, "above max_accel 20000"),
            (20000., {}, {"SWEEPING_ACCEL": 800}, "above max_accel 20000"),
            (20000., {}, {"FREQ_END": 133.33}, "above max_accel 20000"),
            (20000., {"resonance_sweep_max_accel": 13000}, {"ACCEL_PER_HZ": 150},
             "above this printer's sweeping limit 13000"),
        ]
        for cap, profile, params, message in cases:
            with self.subTest(cap=cap, params=params):
                printer = Printer(toolhead=ToolHead(max_accel_cap=cap), profile=profile)
                with self.assertRaisesRegex(CommandError, message):
                    printer.prepare(**params)

    def test_made_up_positions_are_refused_before_preparing(self) -> None:
        # Klipper moves to the test point only after preparing the test.
        with self.assertRaisesRegex(CommandError, "Home X, Y and Z first"):
            Printer(profile={"homing_positions_unknown": "z"}).prepare()
        Printer(profile={"homing_positions_unknown": ""}).prepare()


class TestProgressTest(unittest.TestCase):
    """A slip during a resonance test is placed at the test frequencies it happened between, so the step-loss monitor
    can say which results to distrust."""

    def test_the_sweep_records_when_each_whole_hertz_starts(self) -> None:
        printer = Printer()
        printer.run_test(FREQ_END=20)
        progress, test = printer.progress, printer.progress.test
        self.assertEqual(test["axis"], "x")
        self.assertEqual(test["start"], 100.)
        self.assertAlmostEqual(test["end"], 100. + 0.01 * len(printer.toolhead.positions))
        self.assertEqual([int(freq) for _, freq in test["marks"]], list(range(5, 20)))
        times = [time for time, _ in test["marks"]]
        self.assertEqual(times, sorted(times))
        # A slip read between two marks is placed between their frequencies.
        marks = {int(freq): time for time, freq in test["marks"]}
        axis, low, high = progress.during(marks[10] - 0.005, marks[12] - 0.005)
        self.assertEqual((axis, int(low), int(high)), ("x", 10, 12))
        self.assertIsNone(progress.during(test["end"] + 1., test["end"] + 2.))
        self.assertIsNone(progress.during(90., 99.))

    def test_a_test_along_a_direction_is_named_by_its_axis(self) -> None:
        # Shake&Tune passes directions, which Klipper names axis=x,y,z.
        name = resonance_sweep.TestProgress._axis_name
        for direction, expected in (((1., 0., 0.), "x"), ((0., -1., 0.), "y"), ((1., 1., 0.), None)):
            self.assertEqual(name(resonance_tester.TestAxis(vib_dir=direction)), expected)
        self.assertEqual(name(resonance_tester.TestAxis("y")), "y")

    def test_a_failed_run_still_ends_the_record(self) -> None:
        printer = Printer(toolhead=ToolHead(fail_after=10))
        with self.assertRaises(CommandError):
            printer.run_test(FREQ_END=20)
        self.assertIsNotNone(printer.progress.test["end"])


if __name__ == "__main__":
    unittest.main()
