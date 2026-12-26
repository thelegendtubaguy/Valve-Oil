"""QIDI's own Box load recovery, replayed on each printer through its stand-in (BoxStepper.extruder_load_single_func
in gcode_flow/qidi.py), which holds the evidence. Valve Oil's load runs the same recovery on every printer from the
positions in each printer profile, so these tests pin what QIDI's builds do and that the profiles keep QIDI's
positions and strokes (the Q2's second retry position is Valve Oil's own)."""
import re

from installer.tests.gcode_flow import checks
from installer.tests.gcode_flow.printer import FlowPrinter
from installer.tests.gcode_flow.qidi import EMPTY_SLOT, BoxSetup
from installer.tests.helpers import REPO_ROOT

PRINTERS = ("max4", "plus5", "smart5", "q2")
# Where each build's recovery pushes the slot again: each retry position, then where its shake ends.
PUSHES = {"max4": [(30, 30), (390, 30), (30, 190)], "plus5": [(30, 30), (315, 30), (30, 160)],
          "smart5": [(3, 3), (150, 3), (3, 90)], "q2": [(0, 17), (0, 135)]}
RETRY_STEPS = ("first_retry", "second_retry")


def profile(printer_id) -> dict:
    text = (REPO_ROOT / "installer/klipper/printers" / printer_id / "printer_profile.cfg").read_text(encoding="utf-8")
    return {name: float(value) for name, value in re.findall(r"^variable_(box_(?:retry|shake)_\w+): *(\S+)", text,
                                                             re.M)}


class QidiLoadRecoveryTests(checks.FlowTestCase):
    def load(self, printer_id, failure, recovers_at=None, variables=None):
        """QIDI's load of slot 1 into an empty toolhead, from the chute with the nozzle hot."""
        box = BoxSetup(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot=EMPTY_SLOT, hub=None,
                       load_failure=failure, load_recovers_at=recovers_at)
        printer = FlowPrinter(printer_id, box=box, variables=variables)
        printer.idle(at=(*checks.chute(printer), 20.))
        printer.set_filament_detected(False)
        printer.command("M109 S220")
        printer.toolhead.moves.clear()
        stepper = printer.vendor.stepper("slot1")
        geared = []
        sync = stepper.extruder_stepper.sync_to_extruder

        def sync_to_extruder(name):
            geared.append((len(printer.toolhead.moves), bool(name)))
            sync(name)
        stepper.extruder_stepper.sync_to_extruder = sync_to_extruder
        result = []
        printer.gcode.register_command("TEST_QIDI_LOAD",
                                       lambda gcmd: result.append(stepper.extruder_load_single_func()))
        printer.command("TEST_QIDI_LOAD")
        return printer, result[0], geared

    @staticmethod
    def extruded(printer, start=0, end=None):
        return [move for move in printer.toolhead.moves[start:end] if move.end[3] - move.start[3] > 0]

    def assert_strokes(self, printer_id, moves):
        """The shake's extruding strokes run along Y at the profile's box_shake_x and along X at its box_shake_y,
        between its limits."""
        p = profile(printer_id)
        along_y = [move for move in moves if move.start[1] != move.end[1]]
        along_x = [move for move in moves if move.start[0] != move.end[0]]
        self.assertEqual({move.end[0] for move in along_y}, {p["box_shake_x"]})
        self.assertEqual({move.end[1] for move in along_y}, {p["box_shake_front_y"], p["box_shake_back_y"]})
        self.assertEqual({move.end[1] for move in along_x}, {p["box_shake_y"]})
        self.assertEqual({move.end[0] for move in along_x}, {p["box_shake_left_x"], p["box_shake_right_x"]})

    def test_a_stall_nothing_clears_pushes_at_each_retry_shakes_and_fails_at_the_chute(self):
        """QIDI's recovery is the one Valve Oil's load copies (design D5), so each build's positions, its shake, and
        where it fails are what the profiles and Valve Oil's recovery are held to."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer, loaded, geared = self.load(printer_id, "QDE_004_006")
                self.assertFalse(loaded)
                self.assertEqual(printer.vendor.codes, ["QDE_004_006"])
                self.assertEqual([xy for _, xy, _ in printer.vendor.load_pushes], PUSHES[printer_id])
                p = profile(printer_id)
                self.assertEqual(PUSHES[printer_id][0], (p["box_retry_first_x"], p["box_retry_first_y"]))
                if printer_id != "q2":
                    self.assertEqual(PUSHES[printer_id][1], (p["box_retry_second_x"], p["box_retry_second_y"]))
                # 6.5 mm on each fast stroke and 1 mm slowly after it, with the slot geared to the extruder.
                (on, _), (off, _) = geared
                shake = self.extruded(printer, on, off)
                self.assertEqual(round(sum(move.end[3] - move.start[3] for move in shake), 3), 30.)
                self.assertEqual(self.extruded(printer), shake)
                self.assert_strokes(printer_id, [move for move in shake if move.end[3] - move.start[3] == 6.5])
                self.assertTrue(checks.at_chute(printer, printer.toolhead.moves[-1].end[:2]))
                variables = printer.variables()
                self.assertEqual((variables["slot1"], variables["load_retry_num"]), (-2, 1))
                self.assertNotIn("diff_mv", variables)
                checks.assert_rear_moves_around_the_chute(self, printer)

    def test_a_stall_cleared_at_a_step_skips_the_rest_and_checks_the_load_cell(self):
        """A recovery that carried on past the push that cleared the stall would shake filament already at the
        toolhead over the bed."""
        for printer_id in PRINTERS:
            steps = (*RETRY_STEPS[:len(PUSHES[printer_id]) - 1], "last_push")
            for index, step in enumerate(steps):
                with self.subTest(printer=printer_id, step=step):
                    printer, loaded, _ = self.load(printer_id, "QDE_004_006", step)
                    self.assertTrue(loaded)
                    self.assertEqual(printer.vendor.codes, [])
                    pushes = printer.vendor.load_pushes
                    self.assertEqual([xy for _, xy, _ in pushes], PUSHES[printer_id][:index + 1])
                    self.assertEqual([trips for _, _, trips in pushes], [False] * index + [True])
                    shaken = sum(move.end[3] - move.start[3] for move in self.extruded(printer)
                                 if move.start[:2] != move.end[:2])
                    self.assertEqual(shaken, 26. if step == "last_push" else 0.)
                    variables = printer.variables()
                    self.assertEqual((variables["slot1"], variables["last_load_slot"], variables["load_retry_num"]),
                                     (2, "slot1", 1))

    def test_a_load_cell_that_never_responds_lowers_the_threshold_shakes_and_fails_at_the_chute(self):
        """The check passes on a smaller force once diff_mv is lower, and QIDI lowers it on every failed load down
        to 0.07 (design D5's load-cell threshold). The Q2's build has no check and takes the load as it is."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer, loaded, geared = self.load(printer_id, "QDE_004_024")
                variables = printer.variables()
                if printer_id == "q2":
                    self.assertTrue(loaded)
                    self.assertEqual(printer.vendor.codes, [])
                    self.assertNotIn("diff_mv", variables)
                    continue
                self.assertFalse(loaded)
                self.assertEqual(printer.vendor.codes, ["QDE_004_024"])
                self.assertAlmostEqual(variables["diff_mv"], .09)
                self.assertEqual((variables["slot1"], variables["load_retry_num"]), (-2, 10000))
                # 140 mm, the 12 mm shake, and 140 mm geared; then 30 mm and 50 mm at the chute ungeared.
                (on, _), (off, _) = geared
                amounts = [move.end[3] - move.start[3] for move in self.extruded(printer, on, off)]
                self.assertEqual(sum(amounts), 292.)
                shake = [move for move in self.extruded(printer, on, off) if move.start[:2] != move.end[:2]]
                self.assertEqual(sum(move.end[3] - move.start[3] for move in shake), 12.)
                self.assert_strokes(printer_id, shake)
                after = self.extruded(printer, off)
                self.assertEqual([move.end[3] - move.start[3] for move in after], [30., 50.])
                self.assertTrue(all(checks.at_chute(printer, move.end[:2]) for move in after))
                self.assertEqual(printer.vendor.load_pushes, [])
                checks.assert_rear_moves_around_the_chute(self, printer)

    def test_a_load_cell_that_responds_after_the_shake_loads_with_the_threshold_lowered(self):
        """The lowered threshold stays saved after the load passes, so the next load's check is easier to pass."""
        for printer_id in ("max4", "plus5", "smart5"):
            with self.subTest(printer=printer_id):
                printer, loaded, _ = self.load(printer_id, "QDE_004_024", "second_check")
                self.assertTrue(loaded)
                self.assertEqual(printer.vendor.codes, [])
                variables = printer.variables()
                self.assertAlmostEqual(variables["diff_mv"], .09)
                self.assertEqual((variables["slot1"], variables["slot_sync"]), (2, "slot1"))

    def test_the_threshold_stops_at_0_07(self):
        """A threshold that kept falling would let the check pass with nothing gripped. QIDI's stops at 0.07, and
        raises a value saved below it."""
        for printer_id in ("max4", "plus5", "smart5"):
            for saved, lowered in ((.2, .19), (.08, .07), (.075, .07), (.07, .07), (.05, .07)):
                with self.subTest(printer=printer_id, saved=saved):
                    printer, _, _ = self.load(printer_id, "QDE_004_024", variables={"diff_mv": saved})
                    self.assertAlmostEqual(printer.variables()["diff_mv"], lowered)
