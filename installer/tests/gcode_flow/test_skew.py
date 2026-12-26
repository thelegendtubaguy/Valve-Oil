"""Skew profiles (vo_skew, from skew.py, over Klipper's skew_correction) through whole prints on every printer (issue
#936): a print is corrected from the end of its prime line to its end, the cutter, chute, and park are where they are
without correction, and a print a power loss stopped goes on as it was."""
from __future__ import annotations

import itertools
import json
import math
import random
import unittest

from installer.tests.gcode_flow import checks, slicer
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup
from installer.tests.gcode_flow.test_box_flows import LOADED
from installer.tests.gcode_flow.test_power_loss_resume import saved_state, two_parts
from installer.tests.gcode_flow.test_timelapse_pause import FRAME_TAKEN, PARK

PRINTERS = (*FIRMWARE, "q2")
BOX = dict(LOADED, tools={0: "slot0", 1: "slot1"})
FILAMENTS = [slicer.Filament(temperature=220), slicer.Filament(temperature=230, range_high=250)]
# The most a profile may hold, in the directions that move a part farthest.
MOST = [math.radians(1.), -math.radians(1.), math.radians(1.)]
# Issue #936's calculator line.
REPORTED = "XY=141.3363,141.5064,99.8692 XZ=141.4426,141.4001,99.8692 YZ=141.4166,141.4261,99.8417"
CHOSEN = {"vo_skew_profiles": {"most": MOST}, "vo_skew_profile": "most"}
ROWS = [f"G1 X{150 + i} Y170 E0.1 F3000" for i in range(12)]


def corrected(position, factors=MOST):
    """Where Klipper's skew_correction puts a position."""
    (x, y, z), (xy, xz, yz) = position[:3], factors
    return x - y * xy - z * (xz - xy * yz), y - z * yz


def near_the_part(xy):
    """Where the prints here put their part, corrected or not."""
    return 125. < xy[0] < 175. and 135. < xy[1] < 185.


def end_gcode(printer_id):
    return slicer.expand(slicer.pack_file("qidistudio", printer_id, "end.gcode"),
                         {"max_layer_z": 2., "max_print_height": 200., "current_extruder": 0})


class SkewTests(checks.FlowTestCase):
    def printer(self, printer_id, variables=None, box=BOX):
        # The print start scrapes and probes at places it picks at random.
        random.seed(1)
        printer = FlowPrinter(printer_id, box=BoxSetup(**box), variables=variables)
        printer.idle()
        return printer

    def start(self, printer, job):
        random.seed(1)
        printer.start_print(job)

    def factors(self, printer):
        skew = printer.lookup_object("skew_correction")
        return [skew.xy_factor, skew.xz_factor, skew.yz_factor]

    def finish(self, printer, state="complete"):
        """RESUME through each of the print's pauses, to its end."""
        for _ in range(3):
            if printer.status("print_stats")["state"] != "paused":
                break
            printer.command("RESUME")
            printer.reactor.advance(printer.reactor.monotonic() + 60.)
        self.assertEqual(printer.status("print_stats")["state"], state)
        # QIDI's Box module has no UNLOAD_T0 on the fake printer.
        printer.unknown_commands = [line for line in printer.unknown_commands if not line.startswith("UNLOAD_T")]
        checks.assert_no_errors(self, printer)

    def printed(self, printer):
        """The lines printed on the part, as (start, end)."""
        return [(move.start, move.end) for move in printer.toolhead.moves
                if move.xy_moved and move.extrude > 0 and near_the_part(move.end)]

    def elsewhere(self, printer):
        """Where the toolhead went away from the part. The lift off the prime line leans a hundredth of a millimetre
        with the correction."""
        return [tuple(round(value, 3) for value in move.end[:2]) for move in printer.toolhead.moves
                if math.dist(move.start[:2], move.end[:2]) > .1 and not near_the_part(move.end)]

    def assert_corrected(self, plain, skewed, factors=MOST):
        """The same print without and with correction: each line of the part is in its corrected place from its start
        to its end, and every place away from the part is the same."""
        lines = self.printed(plain)
        self.assertGreater(len(lines), 0)
        self.assertEqual(len(lines), len(self.printed(skewed)))
        for line, moved in zip(lines, self.printed(skewed)):
            for position, place in zip(line, moved):
                for expected, value in zip(corrected(position, factors), place):
                    self.assertAlmostEqual(expected, value, places=3)
        self.assertEqual(self.elsewhere(plain), self.elsewhere(skewed))

    def whole_print(self, slicer_name, printer_id):
        """Start G-code, a filament change, a pause, a timelapse picture with Park Head on, and end G-code."""
        start = slicer.print_from_start(slicer_name, printer_id, filaments=FILAMENTS, tool=0, toolchanges=1).text
        change = slicer.print_with_change(slicer_name, printer_id, filaments=FILAMENTS, current=0, following=1).text
        return "\n".join([start, change, *ROWS, "PAUSE", *ROWS, "G1 Z30 F600", *ROWS, end_gcode(printer_id)])

    def test_a_print_is_corrected_from_its_prime_line_to_its_end_and_nothing_else_moves(self):
        """The cutter, the chute, and the park are fixed in the printer's frame, and at 1° a corrected move there is
        up to 7 mm off, on the wrong side of the chute's walls. Homing, the bed mesh, and the prime line before, and
        the park after, are the same too."""
        for printer_id, slicer_name in itertools.product(PRINTERS, slicer.PACKS):
            with self.subTest(printer=printer_id, slicer=slicer_name):
                job = self.whole_print(slicer_name, printer_id)
                plain, skewed = self.printer(printer_id), self.printer(printer_id, CHOSEN)
                for printer in (plain, skewed):
                    self.start(printer, job)
                    self.assertEqual(printer.status("print_stats")["state"], "paused")
                self.assertEqual(skewed.status("vo_skew")["print_profile"], "most")
                self.assertEqual(skewed.status("vo_skew")["print_factors"], MOST)
                for printer in (plain, skewed):
                    self.finish(printer)
                self.assert_corrected(plain, skewed)
                self.assertEqual(self.factors(skewed), [0., 0., 0.])
                self.assertIsNone(skewed.status("vo_skew")["print_profile"])
                self.assertEqual(skewed.status("vo_skew")["print_factors"], [])
                self.assertIsNone(skewed.lookup_object("skew_correction").next_transform)

    def test_a_tool_change_outside_the_slicers_change_and_a_parked_picture_use_the_printers_positions(self):
        """A bare T1 in the print file cuts and purges without TOOL_CHANGE_START, and a timelapse's parked picture
        pauses with Klipper's own PAUSE."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                start = slicer.print_from_start("orca", printer_id, filaments=FILAMENTS, tool=0).text
                job = "\n".join([start, *ROWS, "T1", "G1 X150 Y170 F12000", *ROWS, "TIMELAPSE_TAKE_FRAME", *ROWS])
                plain, skewed = self.printer(printer_id), self.printer(printer_id, CHOSEN)
                for printer in (plain, skewed):
                    printer.command(PARK)
                    self.start(printer, job)
                    printer.reactor.advance(printer.reactor.monotonic() + 2.)
                    printer.command(FRAME_TAKEN)
                    printer.reactor.advance(printer.reactor.monotonic() + 60.)
                    self.finish(printer)
                self.assert_corrected(plain, skewed)

    def test_a_change_between_two_tools_on_one_slot_leaves_the_chute_straight(self):
        """The change's moves are dropped, so the toolhead leaves the chute after TOOL_CHANGE_END. On the Q2 the change
        G-code itself comes straight out of the chute's pocket, which a corrected move would slant by nearly 5 mm."""
        box = dict(LOADED, tools={0: "slot0", 1: "slot0"})
        for printer_id, slicer_name in itertools.product(PRINTERS, slicer.PACKS):
            with self.subTest(printer=printer_id, slicer=slicer_name):
                start = slicer.print_from_start(slicer_name, printer_id, filaments=FILAMENTS, tool=0).text
                change = slicer.print_with_change(slicer_name, printer_id, filaments=FILAMENTS, current=0,
                                                  following=1).text
                plain, skewed = self.printer(printer_id, box=box), self.printer(printer_id, CHOSEN, box)
                for printer in (plain, skewed):
                    self.start(printer, "\n".join([start, change, *ROWS]))
                    self.finish(printer)
                self.assert_corrected(plain, skewed)

    def test_a_cancelled_or_failed_print_parks_as_usual_and_leaves_no_correction(self):
        """A cancelled print never runs the end G-code. Klipper's own correction stayed on, and the next print homed
        and drew its prime line with it (issue #936)."""
        for printer_id, how in itertools.product(PRINTERS, ("cancel", "cancel while paused", "error")):
            with self.subTest(printer=printer_id, how=how):
                start = slicer.print_from_start("orca", printer_id, filaments=FILAMENTS, tool=0).text
                stop = {"cancel": "CANCEL_PRINT", "cancel while paused": "PAUSE", "error": "G1 X9999 F6000"}[how]
                plain, skewed = self.printer(printer_id), self.printer(printer_id, CHOSEN)
                if how == "error":
                    self.expect_errors("Move out of range", "the print's last line fails")
                for printer in (plain, skewed):
                    self.start(printer, "\n".join([start, *ROWS, stop, *ROWS]))
                    if how == "cancel while paused":
                        self.assertEqual(printer.status("print_stats")["state"], "paused")
                        printer.command("CANCEL_PRINT")
                    self.assertIn(printer.status("print_stats")["state"], ("cancelled", "error"))
                self.assert_corrected(plain, skewed)
                if how != "error":
                    # An error stops the toolhead over the part.
                    self.assertEqual(skewed.toolhead.commanded_pos[:2], plain.toolhead.commanded_pos[:2])
                self.assertEqual(self.factors(skewed), [0., 0., 0.])

    def test_a_print_keeps_the_profile_it_started_with(self):
        """Choosing or removing a profile takes effect with the next print, and so does Off."""
        for change in ("VO_SKEW_PROFILE OFF=1", "VO_SKEW_PROFILE REMOVE=most",
                       f'VO_SKEW_PROFILE SAVE="Calilantern PLA" {REPORTED}'):
            with self.subTest(change=change):
                start = slicer.print_from_start("orca", "max4", filaments=FILAMENTS, tool=0).text
                printer = self.printer("max4", CHOSEN)
                self.start(printer, "\n".join([start, *ROWS, "PAUSE", *ROWS]))
                printer.command(change)
                status = printer.status("vo_skew")
                self.assertEqual(status["print_profile"], "most")
                self.assertNotEqual(status["profile"], "most")
                self.assertEqual(status["print_factors"], MOST)
                chosen = status["profile"]
                self.finish(printer)
                printer.toolhead.moves.clear()
                self.start(printer, "\n".join([start, *ROWS, "PAUSE", *ROWS]))
                self.assertEqual(printer.status("vo_skew")["print_profile"], chosen)
                self.assertEqual(printer.status("vo_skew")["print_factors"] != [], chosen != "")

    def test_off_leaves_an_operators_own_correction_alone(self):
        """Issue #936's reporter loads the correction in the slicer's start G-code. Off doesn't touch it, and with a
        profile chosen as well the print is corrected once, by whichever was loaded last."""
        start = slicer.print_from_start("orca", "max4", filaments=FILAMENTS, tool=0).text
        prime_end = next(line for line in start.splitlines() if line.startswith("_VO_PRIME_RETRACT"))
        own = start.replace(prime_end, prime_end + f"\nSET_SKEW {REPORTED}")
        plain = self.printer("max4")
        self.start(plain, "\n".join([start, *ROWS]))
        for variables, after in (({}, False), (CHOSEN, True)):
            with self.subTest(chosen=bool(variables)):
                printer = self.printer("max4", variables)
                self.start(printer, "\n".join([own, *ROWS]))
                self.finish(printer)
                reported = [-0.0012027932, 0.0003005214, -0.0000671755]
                self.assert_corrected(plain, printer, reported)
                self.assertEqual(self.factors(printer) == [0., 0., 0.], after)

    def test_a_correction_past_the_travels_end_stops_there(self):
        """The Max 4 has 2 mm of X travel past its bed and a 1° correction moves the far corner 7 mm. Klipper refused
        the move, which failed the print. A move outside the travel without correction still fails."""
        for printer_id, sign in itertools.product(PRINTERS, (1., -1.)):
            with self.subTest(printer=printer_id, sign=sign):
                factors = [sign * value for value in (MOST[0], MOST[1], MOST[2])]
                printer = self.printer(printer_id, {"vo_skew_profiles": {"edge": factors}, "vo_skew_profile": "edge"})
                status = printer.status("toolhead")
                (low_x, low_y), (high_x, high_y) = status["axis_minimum"][:2], status["axis_maximum"][:2]
                corners = [f"G1 X{x} Y{y} F6000" for x in (low_x, high_x) for y in (low_y, high_y)]
                start = slicer.print_from_start("orca", printer_id, filaments=FILAMENTS, tool=0).text
                self.start(printer, "\n".join([start, "G1 Z100 F600", *corners, *ROWS]))
                self.finish(printer)
                for move in printer.toolhead.moves:
                    self.assertTrue(low_x <= move.end[0] <= high_x and low_y <= move.end[1] <= high_y, move.end)

    def test_a_power_loss_resume_goes_on_with_the_prints_correction(self):
        """The record holds the factors, so removing or changing the profile in between doesn't shift the rest of the
        part, and a print that wasn't corrected isn't afterwards."""
        lines = [line.replace("X4", "X14").replace("X12", "X15") for line in two_parts()]
        lost_at = sum(len(line) + 1 for line in lines[:200])
        cases = (({}, json.dumps(MOST), MOST), (CHOSEN, json.dumps(MOST), MOST), (CHOSEN, "[]", None),
                 (CHOSEN, None, None))
        for printer_id, (variables, record, factors) in itertools.product(PRINTERS, cases):
            with self.subTest(printer=printer_id, chosen=bool(variables), record=record):
                printers = []
                for state in (None, record):
                    printer = FlowPrinter(printer_id, box=BoxSetup(), variables=variables)
                    (printer.root / ".cache/job.gcode").write_text("\n".join(lines), encoding="utf-8")
                    printer.job_lines = lines
                    printer.toolhead.moves.clear()
                    extra = {} if state is None else {"vo_skew_factors": state}
                    printer.command("SDCARD_POWER_OFF_CONTINUES_PINT_FILE STATE=%s" % (
                        saved_state(lost_at, [], gcode_position=[145, 80, 2.0, 0], **extra),))
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    printers.append(printer)
                plain, resumed = printers
                parts = [[(m.start, m.end) for m in printer.toolhead.moves if m.xy_moved and m.extrude > 0]
                         for printer in printers]
                self.assertGreater(len(parts[0]), 200)
                self.assertEqual(len(parts[0]), len(parts[1]))
                for line, moved in zip(*parts):
                    for position, place in zip(line, moved):
                        expected = corrected(position, factors) if factors else position[:2]
                        self.assertAlmostEqual(expected[0], place[0], places=3)
                        self.assertAlmostEqual(expected[1], place[1], places=3)
                self.assertEqual(self.factors(resumed), [0., 0., 0.])

    def test_a_power_loss_resume_that_reruns_the_prime_line_isnt_corrected_before_its_end(self):
        """A record from the start G-code restarts 4 KiB back, before the prime line's end, whatever it holds."""
        start = slicer.print_from_start("orca", "max4", filaments=FILAMENTS, tool=0).text.splitlines()
        prime_end = next(i for i, line in enumerate(start) if line.startswith("_VO_PRIME_RETRACT"))
        text = "\n".join(start)
        lost_at = sum(len(line) + 1 for line in start[:prime_end + 1]) + 1
        printer = FlowPrinter("max4", box=BoxSetup())
        recovery = printer.lookup_object("vo_box_flow_recovery")
        handle = (printer.root / ".cache/job.gcode")
        handle.write_text(text, encoding="utf-8")
        with handle.open("rb") as file:
            sdcard = type("SdCard", (), {"current_file": file, "file_position": max(0, lost_at - 4096)})()
            recovery._restore_skew(sdcard, lost_at, {"vo_skew_factors": json.dumps(MOST)})
            self.assertEqual(self.factors(printer), [0., 0., 0.])
            sdcard.file_position = lost_at - 1
            recovery._restore_skew(sdcard, lost_at, {"vo_skew_factors": json.dumps(MOST)})
            self.assertEqual(self.factors(printer), MOST)


if __name__ == "__main__":
    unittest.main()
