"""Box loads, unloads, and ejects through vo_box_motion's load part (box_motion_load.py) on the Box hardware stand-ins,
on every printer: the load to the hub, the toolhead sensor, and the load cell, with QIDI's recovery at each step
(design D5); the unload with its pulls, hub clear, and park; caught and stranded filament; and the eject. The Q2C runs
the Q2's profile."""
from __future__ import annotations

import logging
import math

from installer.tests.gcode_flow import checks
from installer.tests.gcode_flow.box_hardware import Path
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup

PRINTERS = (*FIRMWARE, "q2")
# The tip's start at an inlet: past the inlet sensor, short of the hub.
AT_INLET = 20.
# A snag just short of the toolhead sensor.
SNAG = Path().toolhead - 10.
# What QIDI's shakes extrude (design D5): after a stall 6.5 mm on each fast stroke and 1 mm slowly after it, four
# strokes on each of two axes; when the load cell doesn't respond 3 mm on each of the same strokes.
STALL_SHAKE = 4 * (6.5 + 1.)
CELL_SHAKE = 4 * 3.
# The load-cell threshold's default, the step a failed load lowers it by, and its floor (design D5).
DIFF_MV, DIFF_MV_FLOOR = .1, .07
EXTERNAL = "slot16"


def build(printer_id, variables=None, filament=(), **overrides):
    """A printer between prints with one Box and nothing loaded, the hub and toolhead clear, and FILAMENT's
    (slot, tip) pairs placed."""
    setup = dict(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot=EXTERNAL, current_tool=-1,
                 hub=None, inlets=frozenset())
    setup.update(overrides)
    printer = FlowPrinter(printer_id, box=BoxSetup(**setup), variables=variables, filament_detected=False)
    printer.idle()
    for slot, tip in filament:
        printer.vendor.hardware.place(slot, tip)
    return printer


def loaded(printer_id, slot="slot0", tip="nozzle", **place):
    """A printer between prints with SLOT loaded, its tip at TIP."""
    printer = build(printer_id)
    printer.vendor.hardware.place(slot, tip, **place)
    printer.command("SAVE_VARIABLE VARIABLE=last_load_slot VALUE='\"%s\"'\nSAVE_VARIABLE VARIABLE=%s VALUE=2"
                    % (slot, slot))
    return printer


def flow(printer, script):
    """Run SCRIPT, returning the error it raised or reported, or None."""
    reported = len(printer.responses.errors)
    try:
        printer.command(script)
    except printer.command_error as e:
        return str(e)
    return "\n".join(printer.responses.errors[reported:]) or None


def box(printer):
    return printer.lookup_object("vo_box_motion")


def values(printer, slot):
    return box(printer).values(int(slot[4:]))


def tip(printer, slot):
    return printer.vendor.hardware.filaments[slot].tip


def task(printer):
    return printer.status("vo_box_motion")["task"]


def shaken(printer):
    """Filament out of the nozzle in load recovery shakes, mm."""
    return sum(out for move, out in checks.pushed_out(printer.toolhead.moves)
               if out > 0 and checks.load_recovery_shake(printer, move))


def track_pushes(printer, clear_on=None):
    """Record the toolhead's X and Y at each load-recovery push; the push numbered CLEAR_ON (from 1) frees the snag
    first, as the toolhead's move to that position would."""
    loads = box(printer).loads
    original = loads._push
    pushes = []

    def push(slot, name):
        pushes.append(tuple(round(value, 1) for value in printer.toolhead.get_position()[:2]))
        if len(pushes) == clear_on:
            printer.vendor.hardware.filaments[loads._name(slot)].jam = None
        return original(slot, name)
    loads._push = push
    return pushes


def profile(printer, *names):
    variables = printer.lookup_object("gcode_macro _vo_printer").variables
    return tuple(float(variables["box_" + name]) for name in names)


class LoadTests(checks.FlowTestCase):
    def assert_loaded(self, printer, slot):
        variables = printer.variables()
        self.assertEqual((variables[slot], variables["last_load_slot"], variables["slot_sync"]), (2, slot, slot))
        self.assertGreaterEqual(tip(printer, slot), Path().toolhead)
        self.assertFalse(box(printer).motion.geared(int(slot[4:])))
        self.assertIn("// Flow completed successfully.", printer.responses.lines)

    def test_a_load_runs_to_the_hub_and_the_toolhead_and_the_load_cell_feels_it(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, filament=[("slot0", AT_INLET)])
                pushes = track_pushes(printer)
                self.assertIsNone(flow(printer, "LOAD_FILAMENT_CONTROL SLOT=0"))
                self.assert_loaded(printer, "slot0")
                self.assertEqual(pushes, [])
                self.assertEqual(shaken(printer), 0.)
                self.assertGreater(printer.vendor.hardware.load_cell.queries, 0)
                self.assertNotIn("diff_mv", printer.variables())
                checks.assert_purges_only_at_the_chute(self, printer, 0, len(printer.toolhead.moves))
                checks.assert_no_errors(self, printer)

    def test_a_stalled_load_is_cleared_by_qidis_recovery_at_each_step(self):
        for printer_id in PRINTERS:
            for clear_on, where in ((1, "first retry position"), (2, "second retry position"),
                                    (3, "push after the shake")):
                with self.subTest(printer=printer_id, where=where):
                    printer = build(printer_id)
                    printer.vendor.hardware.place("slot1", AT_INLET, jam=SNAG)
                    pushes = track_pushes(printer, clear_on)
                    self.assertIsNone(flow(printer, "LOAD_FILAMENT_CONTROL SLOT=1"))
                    self.assert_loaded(printer, "slot1")
                    self.assertIn("// Box load of 1B recovered at the %s." % (where,), printer.responses.lines)
                    first, second = profile(printer, "retry_first_x", "retry_first_y"), \
                        profile(printer, "retry_second_x", "retry_second_y")
                    self.assertEqual(pushes[:2], [first, second][:clear_on])
                    self.assertEqual(len(pushes), clear_on)
                    self.assertAlmostEqual(shaken(printer), STALL_SHAKE if clear_on == 3 else 0., places=3)
                    checks.assert_purges_only_at_the_chute(self, printer, 0, len(printer.toolhead.moves))
                    checks.assert_no_errors(self, printer)

    def test_a_stall_nothing_clears_stops_the_load_at_the_chute(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id)
                printer.vendor.hardware.place("slot1", AT_INLET, jam=SNAG)
                pushes = track_pushes(printer)
                self.assertIsNotNone(flow(printer, "LOAD_FILAMENT_CONTROL SLOT=1"))
                self.assertEqual(len(pushes), 3)
                self.assertAlmostEqual(shaken(printer), STALL_SHAKE, places=3)
                self.assertTrue(checks.at_chute(printer, printer.toolhead.get_position()[:2]))
                self.assertEqual(printer.variables()["slot1"], -2)
                self.assertEqual((task(printer)["current_step"], task(printer)["is_paused"]), ("BOX_LOAD", True))
                self.assertFalse(box(printer).motion.geared(1))
                checks.assert_purges_only_at_the_chute(self, printer, 0, len(printer.toolhead.moves))
                checks.assert_no_errors(self, printer, codes=("QDE_004_006",))

    def test_a_load_the_load_cell_feels_late_is_recovered_and_lowers_the_threshold_once(self):
        # The first check extrudes 140 mm, the shake 12, the second check 140, and the chute 30 and then 50.
        for printer_id in PRINTERS:
            for respond_after, shake in ((200., CELL_SHAKE), (305., CELL_SHAKE)):
                with self.subTest(printer=printer_id, respond_after=respond_after):
                    printer = build(printer_id, filament=[("slot0", AT_INLET)])
                    printer.vendor.hardware.load_cell.respond_after = respond_after
                    self.assertIsNone(flow(printer, "LOAD_FILAMENT_CONTROL SLOT=0"))
                    self.assert_loaded(printer, "slot0")
                    self.assertAlmostEqual(shaken(printer), shake, places=3)
                    self.assertAlmostEqual(printer.variables()["diff_mv"], DIFF_MV - .01)
                    checks.assert_purges_only_at_the_chute(self, printer, 0, len(printer.toolhead.moves))
                    checks.assert_no_errors(self, printer)

    def test_a_load_the_load_cell_never_feels_stops_with_the_threshold_lowered_to_its_floor(self):
        for printer_id in PRINTERS:
            for saved, lowered in ((None, DIFF_MV - .01), (.075, DIFF_MV_FLOOR), (.05, DIFF_MV_FLOOR)):
                with self.subTest(printer=printer_id, saved=saved):
                    printer = build(printer_id, None if saved is None else {"diff_mv": saved},
                                    filament=[("slot0", AT_INLET)])
                    printer.vendor.hardware.load_cell.respond_after = None
                    self.assertIsNotNone(flow(printer, "LOAD_FILAMENT_CONTROL SLOT=0"))
                    variables = printer.variables()
                    self.assertAlmostEqual(variables["diff_mv"], lowered)
                    self.assertEqual((variables["slot0"], variables["slot_sync"]), (-2, "slot-1"))
                    self.assertAlmostEqual(shaken(printer), CELL_SHAKE, places=3)
                    self.assertFalse(box(printer).motion.geared(0))
                    self.assertEqual(task(printer)["current_step"], "BOX_LOAD")
                    checks.assert_purges_only_at_the_chute(self, printer, 0, len(printer.toolhead.moves))
                    checks.assert_no_errors(self, printer, codes=("QDE_004_024",))

    def test_a_load_from_an_empty_inlet_moves_nothing(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id)
                self.assertIsNotNone(flow(printer, "LOAD_FILAMENT_CONTROL SLOT=0"))
                self.assertEqual(printer.vendor.hardware.steppers["slot0"].moves, [])
                self.assertEqual(task(printer)["current_step"], "BOX_LOAD")
                checks.assert_no_errors(self, printer, codes=("QDE_004_005",))

    def test_a_load_with_another_slots_filament_at_the_hub_moves_nothing(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, filament=[("slot0", AT_INLET), ("slot1", Path().hub + 50.)])
                box(printer).engine.run(1, 0, unloading_slot=None)
                self.assertEqual(task(printer)["current_step"], "BOX_LOAD")
                self.assertEqual(printer.vendor.hardware.steppers["slot0"].moves, [])
                self.assertEqual(printer.variables()["slot0"], -2)
                checks.assert_no_errors(self, printer, codes=("QDE_004_006",))


class UnloadTests(checks.FlowTestCase):
    def test_an_unload_pulls_back_clears_the_hub_parks_and_logs_it(self):
        for printer_id in PRINTERS:
            for park in (None, 280.):
                with self.subTest(printer=printer_id, park=park):
                    printer = loaded(printer_id)
                    if park is not None:
                        printer.command("VO_BOX_MOTION PARK_LENGTH=%g" % (park,))
                    logging.disable(logging.NOTSET)
                    with self.assertLogs(level="INFO") as logs:
                        self.assertIsNone(flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0"))
                    logging.disable(logging.WARNING)
                    park = values(printer, "slot0")["park_length"] if park is None else park
                    self.assertAlmostEqual(tip(printer, "slot0"), Path().hub - park, places=1)
                    variables = printer.variables()
                    self.assertEqual((variables["slot0"], variables["last_load_slot"]), (1, EXTERNAL))
                    hardware = printer.vendor.hardware
                    self.assertFalse(hardware.detects("hub") or hardware.detects("toolhead"))
                    self.assertFalse(box(printer).motion.geared(0))
                    unloads = [line for line in logs.output if "1A unload from the toolhead" in line]
                    self.assertEqual(len(unloads), 1, logs.output)
                    self.assertIn("toolhead sensor filament -> clear", unloads[0])
                    self.assertIn("finished", unloads[0])
                    checks.assert_no_errors(self, printer)

    def test_filament_caught_at_the_toolhead_stops_the_unload_and_frees_the_slot_motor(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = loaded(printer_id, held=Path().toolhead + 20.)
                error = flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0")
                self.assertIn("Something is holding the filament", error)
                self.assertEqual((task(printer)["current_step"], task(printer)["is_paused"]), ("BOX_UNLOAD", True))
                self.assertFalse(box(printer).motion.geared(0))
                self.assertEqual(printer.variables()["last_load_slot"], "slot0")
                self.expect_errors("Something is holding the filament", "the unload stops on caught filament")
                self.assertEqual(printer.responses.errors, ["!! " + error])
                self.assertFalse(printer.is_shutdown())

    def test_an_unload_whose_hub_never_clears_stops(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = loaded(printer_id, held=Path().hub + 10.)
                self.assertIsNotNone(flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0"))
                self.assertTrue(printer.vendor.hardware.detects("hub"))
                self.assertFalse(printer.vendor.hardware.detects("toolhead"))
                self.assertEqual(task(printer)["current_step"], "BOX_UNLOAD")
                self.assertNotEqual(printer.variables()["last_load_slot"], EXTERNAL)
                checks.assert_no_errors(self, printer, codes=("QDE_004_009",))

    def test_stranded_filament_is_pulled_back_and_parked_and_another_slots_unload_is_refused(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = loaded(printer_id, tip=Path().hub + 200.)
                self.assertIsNone(flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=1"))
                self.assertIn("// Box unload of 1B not run: the filament stopped between the Box hub and the toolhead "
                              "is 1A's (the slot QIDI last loaded). Unload 1A first.", printer.responses.lines)
                self.assertAlmostEqual(tip(printer, "slot0"), Path().hub + 200.)
                self.assertIsNone(flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0"))
                self.assertIn("// Box: unloaded 1A. Its filament is parked in the Box.", printer.responses.lines)
                park = values(printer, "slot0")["park_length"]
                self.assertLess(tip(printer, "slot0"), Path().hub)
                self.assertGreater(tip(printer, "slot0"), Path().hub - park - 40.)
                variables = printer.variables()
                self.assertEqual((variables["slot0"], variables["last_load_slot"]), (1, EXTERNAL))
                self.assertEqual(printer.toolhead.moves, [])
                checks.assert_no_errors(self, printer)

    def test_stranded_filament_is_pulled_back_clear_of_the_hub_and_ejected(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = loaded(printer_id, tip=Path().hub + 200.)
                self.assertIsNone(flow(printer, "EJECT_FILAMENT_CONTROL SLOT=0"))
                self.assertIn("// Box: 1A's filament is clear of the hub. Ejecting it.", printer.responses.lines)
                self.assertNotIn("slot0", printer.vendor.inlets)
                variables = printer.variables()
                self.assertEqual((variables["slot0"], variables["last_load_slot"]), (0, EXTERNAL))
                self.assertEqual(printer.toolhead.moves, [])
                checks.assert_no_errors(self, printer)


class EjectTests(checks.FlowTestCase):
    def test_an_eject_pulls_the_filament_out_of_the_inlet_without_moving_the_toolhead(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, filament=[("slot0", Path().hub - 40.)])
                printer.command("SAVE_VARIABLE VARIABLE=slot0 VALUE=1")
                self.assertIsNone(flow(printer, "EJECT_FILAMENT_CONTROL SLOT=0"))
                self.assertLessEqual(tip(printer, "slot0"), 0.)
                self.assertNotIn("slot0", printer.vendor.inlets)
                self.assertEqual(printer.variables()["slot0"], 0)
                self.assertEqual(printer.toolhead.moves, [])
                self.assertEqual(printer.lookup_object("heaters").lookup_heater("extruder").target_temp, 0.)
                checks.assert_no_errors(self, printer)

    def test_an_eject_whose_inlet_never_clears_stops(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id)
                printer.vendor.hardware.place("slot0", Path().hub - 40., held=10.)
                self.assertIsNotNone(flow(printer, "EJECT_FILAMENT_CONTROL SLOT=0"))
                self.assertTrue(math.isclose(tip(printer, "slot0"), 10., abs_tol=.5))
                self.assertEqual(printer.variables()["slot0"], -1)
                checks.assert_no_errors(self, printer, codes=("QDE_004_003",))

    def test_an_eject_during_a_print_is_refused(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, filament=[("slot0", Path().hub - 40.)])
                printer.start_print("EJECT_FILAMENT_CONTROL SLOT=0\nG1 X160 F3000\n")
                self.assertAlmostEqual(tip(printer, "slot0"), Path().hub - 40.)
                self.assertTrue(any(line.startswith("!! Code:QDE_004_004") for line in printer.responses.errors))
