"""Box loads, unloads, and ejects through vo_box_motion's load part (box_motion_load.py) on the simulated Box hardware,
on every printer: the load to the hub, the toolhead sensor, and the load cell, with QIDI's recovery at each step
(design D5); the unload with its pulls, hub clear, and park; caught and stranded filament; and the eject. The Q2C runs
the Q2's profile."""
from __future__ import annotations

import json
import logging
import math
import sys
from unittest import mock

from installer.runtime import box_config
from installer.tests.gcode_flow import checks
from installer.tests.gcode_flow.box_hardware import HOME_OVERSHOOT, QIDI_FIRMWARE, Path
from installer.tests.gcode_flow.hardware import NEVER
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


def build(printer_id, variables=None, filament=(), box_cfg=None, **overrides):
    """A printer between prints with one Box and nothing loaded, the hub and toolhead clear, and FILAMENT's
    (slot, tip) pairs placed; BOX_CFG gives its box.cfg from the one QIDI's Q2 app writes."""
    setup = dict(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot=EXTERNAL, current_tool=-1,
                 hub=None, inlets=frozenset())
    setup.update(overrides)
    box_setup = BoxSetup(**setup)
    if box_cfg is not None:
        def write_config(config_root):
            BoxSetup.write_config(box_setup, config_root, qidi_q2=True)
            path = config_root / "box.cfg"
            path.write_text(box_cfg(path.read_text(encoding="utf-8")), encoding="utf-8")
        box_setup.write_config = write_config
    printer = FlowPrinter(printer_id, box=box_setup, variables=variables, filament_detected=False)
    printer.idle()
    for slot, tip in filament:
        printer.vendor.hardware.place(slot, tip)
    return printer


def loaded(printer_id, slot="slot0", tip="nozzle", setup=None, **place):
    """A printer between prints with SLOT loaded, its tip at TIP."""
    printer = build(printer_id, **(setup or {}))
    printer.vendor.hardware.place(slot, tip, **place)
    printer.command("SAVE_VARIABLE VARIABLE=last_load_slot VALUE='\"%s\"'\nSAVE_VARIABLE VARIABLE=%s VALUE=2\n"
                    "SAVE_VARIABLE VARIABLE=slot_sync VALUE='\"%s\"'" % (slot, slot, slot))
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

    def test_a_q2_with_an_edited_box_cfg_loads_once_the_box_monitor_has_been_over_it(self):
        """A Q2 refused every load after an update and blamed the Box's firmware. Its box.cfg was in QIDI's layout with
        the fan temperatures changed, so it never got [box_autofeed] (issue #1000)."""
        def edited(text):
            return text.replace("fan_0: 35", "fan_0: 45").replace("fan_1: 35", "fan_1: 45")

        printer = build("q2", filament=[("slot0", AT_INLET)], box_cfg=edited)
        self.assertIn("Box load of 1A not run: box.cfg has no working [box_autofeed]",
                      flow(printer, "LOAD_FILAMENT_CONTROL SLOT=0"))
        self.assertEqual((tip(printer, "slot0"), printer.toolhead.moves), (AT_INLET, []))
        self.assertIn("box_feed_missing", [warning["id"] for warning in box(printer).feed.printer_warnings()])

        printer = build("q2", filament=[("slot0", AT_INLET)],
                        box_cfg=lambda text: box_config.monitor().with_feed(edited(text)))
        self.assertIsNone(flow(printer, "LOAD_FILAMENT_CONTROL SLOT=0"))
        self.assert_loaded(printer, "slot0")
        self.assertEqual(box(printer).feed.printer_warnings(), [])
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
                self.assertFalse(printer.vendor.powered("slot1"), "the slot's motor stays hot until a print's end")
                checks.assert_purges_only_at_the_chute(self, printer, 0, len(printer.toolhead.moves))
                checks.assert_no_errors(self, printer, codes=("QDE_004_006",))

    def test_a_load_goes_on_when_the_load_cell_misses_readings(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, filament=[("slot0", AT_INLET)])
                cell, missed = printer.vendor.hardware.load_cell, []
                read = cell.read_mv

                def read_mv():
                    if len(missed) < 2:
                        missed.append(True)
                        raise printer.command_error("The load cell didn't answer")
                    return read()

                cell.read_mv = read_mv
                self.assertIsNone(flow(printer, "LOAD_FILAMENT_CONTROL SLOT=0"))
                self.assertEqual(len(missed), 2)
                self.assert_loaded(printer, "slot0")
                checks.assert_no_errors(self, printer)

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
                    self.assertFalse(printer.vendor.powered("slot0"))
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
                    self.assertAlmostEqual(tip(printer, "slot0"), Path().hub - park, delta=HOME_OVERSHOOT)
                    variables = printer.variables()
                    self.assertEqual((variables["slot0"], variables["last_load_slot"], variables["slot_sync"]),
                                     (1, EXTERNAL, "slot-1"))
                    hardware = printer.vendor.hardware
                    self.assertFalse(hardware.detects("hub") or hardware.detects("toolhead"))
                    self.assertFalse(box(printer).motion.geared(0))
                    unloads = [line for line in logs.output if "1A unload from the toolhead" in line]
                    self.assertEqual(len(unloads), 1, logs.output)
                    self.assertIn("toolhead sensor filament -> clear", unloads[0])
                    self.assertIn("finished", unloads[0])
                    checks.assert_no_errors(self, printer)

    def runout(self, printer):
        return printer.lookup_object("filament_switch_sensor filament_switch_sensor").runout_helper

    def assert_motors_handed_back(self, printer):
        """The extruder's motor is Klipper's again, where its G-code left it, the slot's is on no queue, and the runout
        sensor pauses prints again."""
        extruder, motor = printer.lookup_object("extruder"), printer.vendor.hardware.extruder
        self.assertEqual((motor.get_trapq(), motor.get_stepper_kinematics()), (extruder.get_trapq(), "extruder-sk"))
        self.assertAlmostEqual(motor.get_commanded_position(), extruder.last_position)
        self.assertEqual(printer.toolhead.get_position()[3], extruder.last_position)
        slot = printer.vendor.steppers["slot0"]
        self.assertIsNone(slot.stepper.get_trapq())
        self.assertEqual(slot.stepper.get_stepper_kinematics(), slot.extruder_stepper.sk_extruder)
        self.assertTrue(self.runout(printer).sensor_enabled)

    def test_the_pull_stops_as_the_toolhead_clears_and_the_hub_pull_back_follows(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = loaded(printer_id)
                self.runout(printer).sensor_enabled = True
                rail = sys.modules[type(box(printer)).__module__].SlotRail
                results, pull = [], rail.pull

                def pulled(self, *args):
                    results.append(pull(self, *args))
                    return results[-1]
                with mock.patch.object(rail, "pull", pulled):
                    self.assertIsNone(flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0"))
                result, = results
                self.assertTrue(result.cleared)
                self.assertLess(result.cleared_at, 60.)
                self.assertTrue(0. < result.pulled - result.cleared_at < 4., vars(result))
                self.assertAlmostEqual(result.slot_moved, -result.pulled, places=1)
                out, back, park = box(printer).motion.trapq.moves
                self.assertEqual((out.peak, back.peak), (30., values(printer, "slot0")["unload_speed"]))
                self.assertLess(back.start - out.cut_at, .5)
                self.assertAlmostEqual(-out.travel(NEVER), result.pulled, places=1)
                self.assert_motors_handed_back(printer)
                checks.assert_no_errors(self, printer)

    def test_a_pull_that_fails_partway_gives_both_motors_back(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = loaded(printer_id)
                self.runout(printer).sensor_enabled = True
                steps = printer.step_generation
                drip = steps.drip_update_time

                def fails(start, end, completion):
                    drip(start, start + 1., completion)
                    raise printer.command_error("lost the Box")
                with mock.patch.object(steps, "drip_update_time", fails):
                    self.assertIn("lost the Box", flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0"))
                self.expect_errors("lost the Box", "the pull fails partway")
                self.assert_motors_handed_back(printer)
                self.assertFalse(printer.vendor.powered("slot0"))
                self.assertEqual(box(printer).motion.moving(), [])
                self.assertLess(printer.vendor.hardware.extruder.travel(NEVER), -1.)
                self.assertEqual(printer.variables()["last_load_slot"], "slot0")
                self.assertFalse(printer.is_shutdown())

    def test_filament_caught_at_the_toolhead_stops_the_unload_and_frees_the_slot_motor(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = loaded(printer_id, held=Path().toolhead + 20.)
                self.runout(printer).sensor_enabled = True
                error = flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0")
                pull, = box(printer).motion.trapq.moves
                self.assertAlmostEqual(-pull.travel(NEVER), values(printer, "slot0")["unload_extruder_length"] + 50.)
                self.assert_motors_handed_back(printer)
                self.assertFalse(printer.vendor.powered("slot0"))
                self.assertIn("Something is holding the filament", error)
                self.assertEqual((task(printer)["current_step"], task(printer)["is_paused"]), ("BOX_UNLOAD", True))
                self.assertFalse(box(printer).motion.geared(0))
                self.assertEqual(printer.variables()["last_load_slot"], "slot0")
                self.expect_errors("Something is holding the filament", "the unload stops on caught filament")
                self.assertEqual(printer.responses.errors, ["!! " + error])
                self.assertFalse(printer.is_shutdown())

    def slow_pulls(self, printer, free=True):
        """Collect each slow pull's mm; with FREE, the filament that slipped comes along from there on."""
        loads, pulls = box(printer).loads, []
        original = loads._pull_slowly

        def pull(rail, slot, label):
            if free:
                printer.vendor.hardware.filaments["slot%d" % slot].held = None
            result = original(rail, slot, label)
            pulls.append(result[1])
            return result
        loads._pull_slowly = pull
        return pulls

    def test_an_unload_that_slipped_is_brought_back_by_one_slow_pull(self):
        for printer_id in PRINTERS:
            for left in (160., 480.):
                with self.subTest(printer=printer_id, left=left):
                    printer = loaded(printer_id, held=Path().hub + left)
                    self.runout(printer).sensor_enabled = True
                    pulls = self.slow_pulls(printer)
                    self.assertIsNone(flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0"))
                    # One move that ends as the hub clears, not at its limit.
                    self.assertEqual(len(pulls), 1)
                    self.assertAlmostEqual(pulls[0], left, delta=8.)
                    self.assertEqual(len([move for move in box(printer).motion.trapq.moves if round(move.peak) == 20]), 1)
                    self.assertAlmostEqual(tip(printer, "slot0"), Path().hub - values(printer, "slot0")["park_length"],
                                           delta=8.)
                    self.assertEqual(printer.variables()["last_load_slot"], "slot16")
                    self.assertIn("// Box: 1A's motor slipped as it unloaded. A slower pull brought its filament back.",
                                  printer.responses.lines)
                    self.assertFalse(task(printer)["is_paused"])
                    record = json.loads(box(printer).recorder.waiting[-1][1])
                    self.assertEqual(record["result"], "recovered")
                    self.assertEqual([(move["speed"], move["hit"]) for move in record["moves"]
                                      if move.get("sensor") == "hub"],
                                     [(values(printer, "slot0")["unload_speed"], False), (20., True)])
                    self.assert_motors_handed_back(printer)
                    checks.assert_no_errors(self, printer)

    def test_an_unload_that_didnt_slip_has_no_slow_pull(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = loaded(printer_id)
                pulls = self.slow_pulls(printer)
                self.assertIsNone(flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0"))
                self.assertEqual(pulls, [])

    def test_a_piece_in_the_hub_ends_the_slow_pull_as_the_filament_leaves_its_inlet(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = loaded(printer_id)
                # What the hub sees isn't the filament that is pulled.
                printer.vendor.hardware.place("slot1", Path().hub + 5., held=Path().hub + 5.)
                pulls = self.slow_pulls(printer, free=False)
                error = flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0")
                self.assertIn("It's out of its feeder; push it back into the inlet to load it again.", error)
                self.assertLess(pulls[0], 499.)
                self.assertAlmostEqual(tip(printer, "slot0"), 0., delta=8.)
                self.assertTrue(task(printer)["is_paused"])
                checks.assert_no_errors(self, printer, codes=("QDE_004_009",))

    def test_an_unload_whose_hub_never_clears_stops(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = loaded(printer_id, held=Path().hub + 10.)
                self.assertIn("1A's motor ran back 2000 mm to unload", flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0"))
                self.assertTrue(printer.vendor.hardware.detects("hub"))
                self.assertFalse(printer.vendor.hardware.detects("toolhead"))
                self.assertEqual(task(printer)["current_step"], "BOX_UNLOAD")
                # At the hub, and no longer at the toolhead.
                self.assertEqual(printer.variables()["last_load_slot"], "slot0")
                self.assertEqual(printer.variables()["slot_sync"], "slot-1")
                checks.assert_no_errors(self, printer, codes=("QDE_004_009",))

    def test_stranded_filament_is_pulled_back_and_parked_and_another_slots_unload_is_refused(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = loaded(printer_id, tip=Path().hub + 200.)
                self.assertIsNone(flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=1"))
                self.assertIn("// Box unload of 1B not run: the filament stopped between the Box hub and the toolhead "
                              "is 1A's (the slot last loaded). Unload 1A first.", printer.responses.lines)
                self.assertAlmostEqual(tip(printer, "slot0"), Path().hub + 200.)
                self.assertIsNone(flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0"))
                self.assertIn("// Box: unloaded 1A. Its filament is parked in the Box.", printer.responses.lines)
                park = values(printer, "slot0")["park_length"]
                self.assertLess(tip(printer, "slot0"), Path().hub)
                self.assertGreater(tip(printer, "slot0"), Path().hub - park - 40.)
                variables = printer.variables()
                self.assertEqual((variables["slot0"], variables["last_load_slot"], variables["slot_sync"]),
                                     (1, EXTERNAL, "slot-1"))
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
                self.assertEqual((variables["slot0"], variables["last_load_slot"], variables["slot_sync"]),
                                 (0, EXTERNAL, "slot-1"))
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


class QidiFirmwareTests(checks.FlowTestCase):
    """A Box still on QIDI's firmware can't load or feed, but its filament comes out."""

    SETUP = dict(box_firmware=QIDI_FIRMWARE)

    def test_a_load_is_refused(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, filament=[("slot0", AT_INLET)], **self.SETUP)
                self.assertIn("Box load of 1A not run: its Box isn't on the Valve Oil Box firmware.",
                              flow(printer, "LOAD_FILAMENT_CONTROL SLOT=0"))
                self.assertEqual(tip(printer, "slot0"), AT_INLET)
                self.assertEqual(printer.toolhead.moves, [])
                self.assertEqual([t for t in printer.toolhead.extruder.heater.targets if t > 0], [])

    def test_unloads_and_ejects_run(self):
        for printer_id in PRINTERS:
            for command, state in (("UNLOAD_FILAMENT_CONTROL SLOT=0", 1), ("EJECT_FILAMENT_CONTROL SLOT=0", 0)):
                with self.subTest(printer=printer_id, command=command):
                    printer = loaded(printer_id, setup=self.SETUP)
                    self.assertIsNone(flow(printer, command))
                    variables = printer.variables()
                    self.assertEqual((variables["slot0"], variables["last_load_slot"]), (state, EXTERNAL))
                    self.assertLess(tip(printer, "slot0"), Path().hub)
                    self.assertEqual("slot0" in printer.vendor.inlets, state == 1)
                    checks.assert_no_errors(self, printer)
            with self.subTest(printer=printer_id, command="eject of a parked slot"):
                printer = build(printer_id, filament=[("slot0", Path().hub - 40.)], **self.SETUP)
                self.assertIsNone(flow(printer, "EJECT_FILAMENT_CONTROL SLOT=0"))
                self.assertNotIn("slot0", printer.vendor.inlets)
                checks.assert_no_errors(self, printer)


class NothingMovesTests(checks.FlowTestCase):
    """Unloads that can't run say why, with nothing moved or heated."""

    def assert_refused(self, printer, command, *said):
        moves, tips = len(printer.toolhead.moves), {
            name: filament.tip for name, filament in printer.vendor.hardware.filaments.items()}
        target = printer.status("extruder")["target"]
        printer.responses.lines.clear()
        self.assertIsNone(flow(printer, command))
        for text in said:
            self.assertTrue(any(text in line for line in printer.responses.lines), printer.responses.lines)
        self.assertEqual(len(printer.toolhead.moves), moves)
        self.assertEqual({name: filament.tip for name, filament in printer.vendor.hardware.filaments.items()}, tips)
        self.assertEqual(printer.status("extruder")["target"], target)
        self.assertIsNone(task(printer)["flow_id"])

    def test_the_reason_is_on_the_console(self):
        stranded = Path().hub + 200.
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id, case="the hub's slot could be either"):
                printer = build(printer_id, filament=[("slot1", AT_INLET), ("slot0", stranded)])
                printer.command("SAVE_VARIABLE VARIABLE=vo_box_hub_slot VALUE='\"\"'")
                self.assert_refused(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0", "no slot is recorded as feeding",
                                    "Slots with filament: 1A, 1B")
            with self.subTest(printer=printer_id, case="nothing past the hub"):
                printer = build(printer_id, filament=[("slot0", Path().hub - 40.)])
                self.assert_refused(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0", "It's already in the Box")
            with self.subTest(printer=printer_id, case="stranded while a print is paused"):
                printer = build(printer_id, filament=[("slot0", stranded)])
                printer.start_print("G1 X150 Y150 F3000\nPAUSE\nG1 X150 F3000\n", nozzle=220)
                self.assertEqual(printer.status("print_stats")["state"], "paused")
                self.assert_refused(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0", "a print is paused",
                                    "or cancel the print and then unload")
            with self.subTest(printer=printer_id, case="the loaded slot is on no connected Box"):
                printer = loaded(printer_id)
                printer.command("SAVE_VARIABLE VARIABLE=last_load_slot VALUE='\"slot9\"'")
                self.assert_refused(printer, "UNLOAD_FILAMENT_CONTROL SLOT=16", "3B as loaded", "Unload it by hand")

    def test_stranded_filament_the_slot_cant_pull_clear_is_left_as_saved(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = loaded(printer_id, tip=Path().hub + 200., held=Path().hub + 10.)
                self.assertIn("remove the filament by hand", flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0"))
                self.assertEqual((printer.variables()["slot0"], printer.variables()["last_load_slot"]), (2, "slot0"))
                self.assertEqual(printer.toolhead.moves, [])

    def test_a_load_with_cold_says_why_it_heats(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, filament=[("slot0", AT_INLET)])
                self.assertIsNone(flow(printer, "LOAD_FILAMENT_CONTROL SLOT=0 COLD=1"))
                self.assertIn("// Box load of 1A heats the nozzle: COLD=1 covers only unloads and ejects.",
                              printer.responses.lines)
                self.assertIn(240., printer.toolhead.extruder.heater.targets)


class HotendTests(checks.FlowTestCase):
    """The hotend between prints, after an eject and before a retry."""

    def target(self, printer):
        return printer.status("extruder")["target"]

    def test_an_eject_that_only_moves_the_slot_leaves_the_hotend_as_it_was(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, filament=[("slot0", Path().hub - 40.)])
                printer.command("M104 S200")
                self.assertIsNone(flow(printer, "EJECT_FILAMENT_CONTROL SLOT=0"))
                self.assertEqual(self.target(printer), 200.)
                checks.assert_no_errors(self, printer)

    def test_a_filament_id_no_list_has_heats_as_pla_and_says_so_once(self):
        """A slot whose saved filament ID the filament library lacks stopped QIDI's load with a Klipper error."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, filament=[("slot0", AT_INLET)], variables={"filament_slot0": "QFZ99"})
                self.assertIsNone(flow(printer, "LOAD_FILAMENT_CONTROL SLOT=0"))
                self.assertIsNone(flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0 COLD=0"))
                self.assertEqual(max(printer.toolhead.extruder.heater.targets), 240.)
                told = [line for line in printer.responses.lines if "QFZ99" in line and "WARNING" not in line]
                self.assertEqual(len(told), 1)
                self.assertIn("1A's saved filament ID 'QFZ99' is not in the filament library", told[0])

    def test_box_loads_leave_no_timers_behind(self):
        """QIDI's load-cell check left a timer behind on every load, which slowed Klipper's main loop."""
        printer = build("max4", filament=[("slot0", AT_INLET)])
        timers = []
        for _ in range(3):
            self.assertIsNone(flow(printer, "LOAD_FILAMENT_CONTROL SLOT=0"))
            self.assertIsNone(flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0"))
            timers.append(len(printer.reactor.timers))
        self.assertGreater(printer.vendor.hardware.load_cell.queries, 0)
        self.assertEqual(len(set(timers[-2:])), 1, timers)

    def test_an_eject_that_ends_a_paused_load_turns_its_heat_off(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, filament=[("slot1", Path().hub - 40.)])
                # 1A has no filament, so its load stops after it heated.
                flow(printer, "LOAD_FILAMENT_CONTROL SLOT=0")
                self.assertTrue(task(printer)["is_paused"])
                self.assertGreater(self.target(printer), 0.)
                self.assertIsNone(flow(printer, "EJECT_FILAMENT_CONTROL SLOT=1"))
                self.assertEqual(self.target(printer), 0.)
                self.assertNotIn("slot1", printer.vendor.inlets)
                self.assertIsNone(task(printer)["flow_id"])

    def test_a_resume_with_no_print_ends_a_paused_unload_with_its_heat_off(self):
        printer = loaded("max4", held=Path().toolhead + 10., setup={"current_tool": 0})
        flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0 COLD=0")
        self.assertTrue(task(printer)["is_paused"])
        self.assertGreater(self.target(printer), 0.)
        printer.command("TRY_RESUME_PRINT")
        self.assertIsNone(task(printer)["flow_id"])
        self.assertEqual(self.target(printer), 0.)

    def test_a_retry_heats_again_when_the_hubs_slot_couldnt_be_told(self):
        """Neither the hub's record nor last_load_slot names a slot, and two slots have filament. The unload turns the
        hotend off and says how to name the slot. FLOW_RETRY heats again before it pulls anything back."""
        for printer_id in PRINTERS:
            for cold in (False, True):
                with self.subTest(printer=printer_id, cold=cold):
                    printer = build(printer_id, filament=[("slot1", AT_INLET), ("slot0", "nozzle")])
                    printer.command("SAVE_VARIABLE VARIABLE=vo_box_hub_slot VALUE='\"\"'")
                    self.assertIsNotNone(flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=16 COLD=%d" % cold))
                    self.assertEqual((task(printer)["current_step"], task(printer)["is_paused"]), ("BOX_UNLOAD", True))
                    self.assertEqual(self.target(printer), 0.)
                    self.assertEqual(any("FLOW_RETRY heats it again" in line for line in printer.responses.lines),
                                     not cold)
                    printer.command("G4 P600000")
                    printer.toolhead.extruder.heater.targets.clear()
                    printer.command("SAVE_VARIABLE VARIABLE=last_load_slot VALUE='\"slot0\"'")
                    printer.trace.clear()
                    self.assertIsNone(flow(printer, "FLOW_RETRY"))
                    heated = [t for t in printer.toolhead.extruder.heater.targets if t > 0]
                    self.assertEqual(heated, [] if cold else [240.])
                    self.assertEqual(sum(command.name == "M109" for command in printer.trace), 0 if cold else 1)
                    self.assertEqual(self.target(printer), 0.)
                    self.assertEqual((printer.variables()["slot0"], printer.variables()["last_load_slot"]),
                                     (1, EXTERNAL))


class OldCommandTests(checks.FlowTestCase):
    """E_LOAD and E_UNLOAD, which the Max 4's 01.01.06.05 Box code had."""

    def assert_unloaded(self, printer):
        self.assertEqual((printer.variables()["slot0"], printer.variables()["last_load_slot"]), (1, EXTERNAL))
        self.assertFalse(printer.vendor.hardware.detects("hub") or printer.vendor.hardware.detects("toolhead"))
        checks.assert_no_errors(self, printer)

    def test_e_load_and_e_unload_of_a_slot_load_and_unload_it(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, filament=[("slot0", AT_INLET)])
                self.assertIsNone(flow(printer, "E_LOAD SLOT=0 S=240"))
                self.assertEqual(printer.variables()["last_load_slot"], "slot0")
                self.assertTrue(printer.vendor.hardware.detects("toolhead"))
                self.assertIsNone(flow(printer, "E_UNLOAD SLOT=0"))
                self.assert_unloaded(printer)
