"""SHAPER_CALIBRATE and TEST_RESONANCES on Valve Oil's Klipper (klipper/klippy/extras/resonance_tester.py), which record
through vo_accel_capture and have vo-services work out what stock's shaper_calibrate.py does.

Stock held a test's samples in Klipper, 53 to 105 MB an axis, and forked it to run numpy. These tests check what the
commands say, set, stage, and write, and that a printer whose analysis is missing or fails keeps the shaper it had. The
program's own results are tested in rust/vo-services/src/shaketune/resonances.rs and installer/tests/interface."""
from __future__ import annotations

import json
import re
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

from installer.tests.helpers import temp_path
from installer.tests.klipper.test_shaketune import Chip, CommandError, GCmd, Printer, ResonanceTestExecutor, shaketune

module_globals = ResonanceTestExecutor.__init__.__globals__
ResonanceTester = module_globals["ResonanceTester"]
LINES = ["Fitted shaper 'mzv' frequency = 54.2 Hz (vibrations = 1.2%, smoothing ~= 0.071)",
         "To avoid too much smoothing with 'mzv', suggested max_accel <= 8300 mm/sec^2"]


class Config:
    def __init__(self, printer, **options):
        self.printer = printer
        self.options = dict({"accel_chip": "lis2dw", "accel_per_hz": 150., "max_freq": 20.,
                             "probe_points": [(195., 195., 10.)]}, **options)

    def get_printer(self):
        return self.printer

    def get(self, name, default=None):
        return self.options.get(name, default)

    getfloat = getlists = lambda self, name, default=None, **limits: self.options.get(name, default)


class Program:
    """vo-services shaketune: notes what it was asked, with the recording's records, and answers at its third poll."""

    def __init__(self, tests):
        self.tests, self.calls, self.fails, self.answer = tests, [], None, None

    def __call__(self, argv, stdout, stderr, **options):
        header, *records = self.records(Path(argv[3]).read_bytes())
        self.calls.append((argv[2], header, records, argv[4:]))
        polls, name = iter([None, None]), stdout.name
        process = types.SimpleNamespace(returncode=None)

        def poll():
            if self.fails == "hangs":
                return process.returncode
            if next(polls, 0) is None:
                return None
            process.returncode = 0
            if self.fails and (self.fails == header["tool"] or self.fails in argv[3]):
                process.returncode = 1
                Path(stderr.name).write_text("noise\nA measurement is too short to analyze.\n")
            elif argv[2] == "resonances" and header["tool"] == "shaper_calibrate":
                Path(name).write_text(self.answer or json.dumps({"name": "mzv", "freq": 54.2, "lines": LINES}) + "\n")
            return process.returncode
        process.poll, process.wait = poll, lambda: None
        process.kill = lambda: setattr(process, "returncode", -9)
        return process

    @staticmethod
    def records(data):
        """The capture's JSON records, without the samples after each."""
        found = []
        while data:
            line, _, data = data.partition(b"\n")
            found.append(json.loads(line))
            data = data[32 * found[-1].get("n", 0):]
        return found


class ShaperCalibrateTests(unittest.TestCase):
    def setUp(self):
        self.printer = Printer()
        self.program = Program(self)
        self.folder = temp_path("vo-resonance-test-")
        analyzer = self.folder / "vo-services"
        analyzer.touch(mode=0o755)
        self.analyzer, self.recordings = str(analyzer), self.folder / "cache/resonance-test"
        capture = shaketune.accel_capture
        patches = [mock.patch.dict(module_globals, ANALYZER=self.analyzer, RECORDINGS_FOLDER=str(self.recordings)),
                   mock.patch.dict(sys.modules, {"extras.vo_accel_capture": capture}),
                   mock.patch.object(capture.run_program, "__defaults__", (self.program,))]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.used, self.printer.input_shaper.cmd_SET_INPUT_SHAPER = [], lambda gcmd: self.used.append(gcmd)
        self.printer.lookup_objects = lambda module=None: []
        self.commands = self.printer.commands

    def add_tester(self, **options):
        tester = ResonanceTester(Config(self.printer, **options))
        self.printer.objects["resonance_tester"] = tester
        tester.connect()

    def run_command(self, name, **params):
        gcmd = GCmd(**params)
        self.commands[name](gcmd)
        return gcmd.messages

    def assert_left_as_it_was(self):
        """No shaper used or staged, the recordings gone, and the accelerometer and the limits as before the test."""
        self.assertEqual((self.used, self.printer.configfile.saved), ([], {}))
        self.assertFalse(self.recordings.exists())
        self.assertEqual((self.printer.toolhead.max_velocity, self.printer.toolhead.max_accel), (600., 20000.))
        self.assertTrue(self.printer.input_shaper.enabled)
        self.printer.toolhead.dwell(1.)
        self.printer.toolhead.wait_moves()
        self.printer.toolhead.dwell(1.)
        self.printer.toolhead.wait_moves()
        self.assertFalse(self.printer.chip.running)

    def test_a_calibration_says_uses_and_stages_what_stock_did(self):
        self.add_tester(max_smoothing=.2)
        messages = self.run_command("SHAPER_CALIBRATE", NAME="one")
        said = [m for m in messages if not re.match("Testing frequency|(Dis|Re-en)abled ", m)]
        each = [line for axis in "xy" for line in (
            f"Calculating the best input shaper parameters for {axis} axis", *LINES,
            f"Recommended shaper_type_{axis} = mzv, shaper_freq_{axis} = 54.2 Hz",
            f"Shaper calibration data written to /tmp/calibration_data_{axis}_one.csv file")]
        self.assertEqual(said, ["Testing axis x", "Testing axis y", *each,
                                "The SAVE_CONFIG command will update the printer config file\n"
                                "with these parameters and restart the printer."])
        self.assertEqual(self.used, [{f"SHAPER_TYPE_{axis}": "mzv", f"SHAPER_FREQ_{axis}": 54.2} for axis in "XY"])
        self.assertEqual(self.printer.configfile.saved, {
            ("input_shaper", f"shaper_{what}_{axis}"): value
            for axis in "xy" for what, value in (("type", "mzv"), ("freq", "54.2"))})
        for axis, (command, header, records, rest) in zip("xy", self.program.calls, strict=True):
            self.assertEqual((command, header["tool"], rest),
                             ("resonances", "shaper_calibrate", [f"/tmp/calibration_data_{axis}_one.csv"]))
            self.assertEqual(header["params"], {"max_freq": 30., "max_smoothing": .2, "scv": 8.})
            self.assertEqual({r["m"] for r in records[:-1]}, {f"/tmp/resonances_{axis}_one.csv"})
            self.assertEqual(records[-1], {"end": True})
        self.assertFalse(self.recordings.exists())

    def test_klipper_keeps_no_samples(self):
        self.add_tester()
        self.run_command("SHAPER_CALIBRATE", AXIS="X")
        # Stock's client keeps every batch until the analysis
        self.assertEqual(self.printer.chip.helpers, [])
        self.assertGreater(sum(r.get("n", 0) for r in self.program.calls[0][2]), 4000)

    def test_command_parameters_reach_the_analysis(self):
        self.add_tester()
        self.run_command("SHAPER_CALIBRATE", AXIS="Y", FREQ_START=10, FREQ_END=16, MAX_SMOOTHING=.1)
        ((_, header, _, _),) = self.program.calls
        self.assertEqual(header["params"], {"max_freq": 24., "max_smoothing": .1, "scv": 8.})

    def test_test_resonances_writes_what_output_asks_for(self):
        self.add_tester()
        curve, raw = "/tmp/resonances_x_one.csv", "/tmp/raw_data_x_one.csv"
        wrote = {curve: f"Resonances data written to {curve} file", raw: f"Writing raw accelerometer data to {raw} file"}
        for output, commands in ((None, [("resonances", [curve])]), ("raw_data", [("raw", [curve, raw])]),
                                 ("resonances,raw_data", [("raw", [curve, raw]), ("resonances", [curve])])):
            with self.subTest(output):
                self.program.calls.clear()
                messages = self.run_command("TEST_RESONANCES", AXIS="X", NAME="one", **(
                    {"OUTPUT": output} if output else {}))
                self.assertEqual([(call[0], call[3]) for call in self.program.calls], commands)
                self.assertEqual(self.program.calls[0][1]["tool"], "test_resonances")
                self.assertEqual([m for m in messages if "written" in m or "Writing" in m],
                                 [wrote[rest[-1]] for _, rest in commands])
        self.assertEqual((self.used, self.printer.configfile.saved), ([], {}))

    def test_points_and_accelerometers_are_named_as_stock_named_them(self):
        second = Chip(self.printer)
        second.name = "adxl345 bed"
        self.printer.objects["adxl345 bed"] = second
        both = self.printer.chip

        class Both:
            def deliver(self, until):
                both.deliver(until)
                second.deliver(until)
        self.printer.chip = Both()
        self.add_tester(probe_points=[(100., 100., 10.), (200., 200., 10.)])
        self.run_command("SHAPER_CALIBRATE", AXIS="X", NAME="one", CHIPS="lis2dw,adxl345 bed")
        ((_, _, records, _),) = self.program.calls
        self.assertEqual(list(dict.fromkeys(r["m"] for r in records[:-1])), [
            f"/tmp/resonances_x_{chip}_{at:.3f}_{at:.3f}_10.000_one.csv" for at in (100., 200.)
            for chip in ("lis2dw", "adxl345_bed")])
        self.program.calls.clear()
        self.run_command("TEST_RESONANCES", AXIS="1,1", NAME="one", POINT="50,60,10")
        self.assertEqual(self.program.calls[0][3],
                         ["/tmp/resonances_axis=1.000,1.000,0.000_50.000_60.000_10.000_one.csv"])

    def test_a_missing_program_is_told_before_the_toolhead_moves(self):
        self.add_tester()
        Path(self.analyzer).unlink()
        for command in ("SHAPER_CALIBRATE", "TEST_RESONANCES"):
            with self.subTest(command), self.assertRaisesRegex(CommandError, "isn't there. Install Valve Oil again"):
                self.run_command(command, AXIS="X")
        self.assertEqual(self.printer.toolhead.moves, [])
        self.assert_left_as_it_was()

    def test_a_failed_analysis_keeps_the_shaper_the_printer_had(self):
        for fails, answer, reason in (("shaper_calibrate", None, "failed. A measurement is too short to analyze"),
                                      (None, "\n", "gave no input shaper"), (None, "[]\n", "gave no input shaper"),
                                      ("hangs", None, "didn't finish within 600 s")):
            with self.subTest(fails=fails, answer=answer):
                self.add_tester()
                self.program.fails, self.program.answer = fails, answer
                with self.assertRaisesRegex(CommandError, reason):
                    self.run_command("SHAPER_CALIBRATE")
                self.assert_left_as_it_was()

    def test_an_axis_that_was_worked_out_stays_when_the_next_fails(self):
        self.add_tester()
        self.program.fails = "/y.vost"
        with self.assertRaisesRegex(CommandError, "too short"):
            self.run_command("SHAPER_CALIBRATE")
        self.assertEqual(self.used, [{"SHAPER_TYPE_X": "mzv", "SHAPER_FREQ_X": 54.2}])

    def test_a_test_that_fails_or_a_disk_that_does_leaves_everything_as_it_was(self):
        self.add_tester()
        self.printer.toolhead.fail_after = 40
        with self.assertRaisesRegex(CommandError, "out of range"):
            self.run_command("SHAPER_CALIBRATE")
        # Stock's test leaves its limits set when a move fails, as Klipper's executor does here
        self.printer.toolhead.max_velocity, self.printer.toolhead.max_accel = 600., 20000.
        self.printer.input_shaper.enabled = True
        self.assert_left_as_it_was()
        self.printer.toolhead.fail_after = None
        with mock.patch.object(shaketune.accel_capture.Capture, "finish", side_effect=OSError(28, "No space left")), \
                self.assertRaisesRegex(CommandError, "couldn't use its files.*No space left"):
            self.run_command("SHAPER_CALIBRATE")
        self.printer.toolhead.max_velocity, self.printer.toolhead.max_accel = 600., 20000.
        self.printer.input_shaper.enabled = True
        self.assert_left_as_it_was()

    def test_an_accelerometer_without_readings_gives_no_shaper(self):
        self.add_tester()
        self.printer.chip.deliver = lambda until: None
        with self.assertRaisesRegex(CommandError, "'lis2dw' measured no data"):
            self.run_command("SHAPER_CALIBRATE")
        self.assertEqual((self.used, self.printer.configfile.saved), ([], {}))
        self.assertFalse(self.recordings.exists())


if __name__ == "__main__":
    unittest.main()
