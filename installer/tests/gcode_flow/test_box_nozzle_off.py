"""The nozzle after a load or unload that failed with no print running: it goes off 5 minutes later, if nothing else
has taken over its heat by then, and every way to go on heats it before anything feeds or pulls. On every printer."""
from __future__ import annotations

import contextlib

from installer.tests.gcode_flow import checks
from installer.tests.gcode_flow.box_hardware import Path
from installer.tests.gcode_flow.printer import FlowPrinter
from installer.tests.gcode_flow.qidi import EMPTY_SLOT, BoxSetup
from installer.tests.gcode_flow.test_box_load import AT_INLET, PRINTERS, SNAG, box, build, flow, loaded

HEAT_LEFT = 300.
LOAD, RETRY = "LOAD_FILAMENT_CONTROL SLOT=0", "FLOW_RETRY"
SAID = "// The nozzle turned off, 5 minutes after a filament load or unload failed. Retry heats it again when it needs to."


def nozzle(printer):
    return printer.toolhead.extruder.heater


def wait(printer, seconds):
    printer.reactor.advance(printer.reactor.monotonic() + seconds)


def failed_load(printer_id):
    """A load that stopped short of the toolhead sensor and left the nozzle at 240 °C."""
    printer = build(printer_id, filament=[("slot1", AT_INLET)], inlets=frozenset())
    printer.vendor.hardware.place("slot0", AT_INLET, jam=SNAG)
    assert flow(printer, LOAD) is not None
    return printer


def free(printer):
    printer.vendor.hardware.filaments["slot0"].jam = None
    printer.vendor.caught = False


@contextlib.contextmanager
def moves_watched(printer):
    """The nozzle's temperature each time a slot's motor is taken for a move."""
    motion, seen = box(printer).motion, []
    borrow = motion.borrow

    def watched(*args, **kwargs):
        seen.append(nozzle(printer).smoothed_temp)
        return borrow(*args, **kwargs)
    motion.borrow = watched
    try:
        yield seen
    finally:
        motion.borrow = borrow


class NozzleOffTests(checks.FlowTestCase):
    def assert_off_in_time(self, printer):
        """On until 5 minutes after the failure, then off, said once, with the failed step still there."""
        self.assertEqual(nozzle(printer).target_temp, 240.)
        task = box(printer).task
        self.assertTrue(task["is_paused"])
        wait(printer, HEAT_LEFT - 2.)
        self.assertEqual(nozzle(printer).target_temp, 240.)
        wait(printer, 4.)
        self.assertEqual(nozzle(printer).target_temp, 0.)
        self.assertEqual(printer.responses.lines.count(SAID), 1)
        self.assertEqual(box(printer).task, task)
        wait(printer, 2 * HEAT_LEFT)
        self.assertEqual(printer.responses.lines.count(SAID), 1)

    def test_a_failed_load_or_unload_turns_the_nozzle_off_and_each_way_on_heats_it_first(self):
        for printer_id in PRINTERS:
            for line in (RETRY, LOAD, "E_LOAD SLOT=0 S=240", "LOAD_FILAMENT_CONTROL SLOT=1"):
                with self.subTest(printer=printer_id, then=line):
                    printer = failed_load(printer_id)
                    self.assert_off_in_time(printer)
                    self.assertLess(nozzle(printer).smoothed_temp, 60.)
                    free(printer)
                    if line.endswith("SLOT=1"):
                        # 1A's filament is out of the way, as the operator takes it out.
                        printer.vendor.hardware.place("slot0", AT_INLET)
                    with moves_watched(printer) as seen:
                        self.assertIsNone(flow(printer, line))
                    self.assertTrue(seen)
                    self.assertGreaterEqual(min(seen), 235.)
                    self.assertTrue(printer.vendor.hardware.detects("toolhead"))
                    self.assertEqual((box(printer).task["flow_id"], nozzle(printer).target_temp), (None, 0.))

    def test_a_failed_heated_unload_turns_the_nozzle_off_and_each_way_on_heats_it_first(self):
        for printer_id in PRINTERS:
            for line in (RETRY, "UNLOAD_FILAMENT_CONTROL SLOT=0 COLD=0", "EJECT_FILAMENT_CONTROL SLOT=0 COLD=0"):
                with self.subTest(printer=printer_id, then=line):
                    printer = loaded(printer_id)
                    printer.vendor.caught = True
                    self.assertIsNotNone(flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0 COLD=0"))
                    self.assert_off_in_time(printer)
                    free(printer)
                    with moves_watched(printer) as seen:
                        self.assertIsNone(flow(printer, line))
                    self.assertTrue(seen)
                    self.assertGreaterEqual(min(seen), 235.)
                    self.assertEqual(printer.variables()["last_load_slot"], EMPTY_SLOT)
                    self.assertEqual(nozzle(printer).target_temp, 0.)

    def test_a_retry_as_the_nozzle_goes_off_heats_it_first(self):
        """The retry comes before, as, or after the time runs out, and then while the nozzle cools."""
        for printer_id in PRINTERS:
            for late in (-.01, 0., .01, 30.):
                with self.subTest(printer=printer_id, late=late):
                    printer = failed_load(printer_id)
                    free(printer)
                    due = box(printer).engine.heat_timer.waketime
                    errors = []

                    def retry(eventtime):
                        try:
                            printer.gcode.run_script(RETRY)
                        except printer.command_error as e:
                            errors.append(str(e))
                    with moves_watched(printer) as seen:
                        printer.reactor.register_callback(retry, due + late)
                        wait(printer, HEAT_LEFT + 600.)
                    self.assertEqual(errors, [])
                    self.assertTrue(seen)
                    self.assertGreaterEqual(min(seen), 235.)
                    self.assertTrue(printer.vendor.hardware.detects("toolhead"))
                    self.assertEqual((box(printer).task["flow_id"], nozzle(printer).target_temp), (None, 0.))

    def test_a_retry_waits_for_a_nozzle_that_was_only_just_turned_on(self):
        for printer_id in PRINTERS:
            for target in (240, 250, 200):
                with self.subTest(printer=printer_id, target=target):
                    printer = failed_load(printer_id)
                    wait(printer, HEAT_LEFT + 600.)
                    free(printer)
                    with moves_watched(printer) as seen:
                        self.assertIsNone(flow(printer, "M104 S%d\nFLOW_RETRY" % (target,)))
                    self.assertGreaterEqual(min(seen), 235.)

    def test_heat_that_is_someone_elses_by_then_stays(self):
        """A target set since, also the same one or one set and put back, and a print that started."""
        for name, script, target in (
                ("the same target", "M104 S240", 240.), ("another target", "M104 S200", 200.),
                ("the heater's own command", "SET_HEATER_TEMPERATURE HEATER=extruder TARGET=240", 240.),
                ("off and on again", "M104 S0\nM104 S240", 240.)):
            for printer_id in PRINTERS:
                with self.subTest(printer=printer_id, case=name):
                    printer = failed_load(printer_id)
                    wait(printer, 200.)
                    printer.command(script)
                    wait(printer, 2 * HEAT_LEFT)
                    self.assertEqual(nozzle(printer).target_temp, target)
                    self.assertNotIn(SAID, printer.responses.lines)

    def test_a_flow_that_runs_or_ended_is_left_alone(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id, case="stopped, then heated"):
                printer = failed_load(printer_id)
                printer.command("FLOW_STOP")
                self.assertEqual(nozzle(printer).target_temp, 0.)
                printer.command("M104 S240")
                wait(printer, 2 * HEAT_LEFT)
                self.assertEqual(nozzle(printer).target_temp, 240.)
            with self.subTest(printer=printer_id, case="a retry that fails again has its own 5 minutes"):
                printer = failed_load(printer_id)
                wait(printer, 200.)
                self.assertIsNotNone(flow(printer, RETRY))
                self.assert_off_in_time(printer)

    def test_a_command_that_runs_at_the_time_is_waited_out(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = failed_load(printer_id)
                printer.command("G4 P400000\nM400")
                self.assertEqual(nozzle(printer).target_temp, 240.)
                wait(printer, 11.)
                self.assertEqual(nozzle(printer).target_temp, 0.)

    def test_a_cold_unload_that_fails_after_a_failed_load_keeps_the_time_running(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = loaded(printer_id)
                printer.vendor.caught = True
                self.assertIsNotNone(flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0 COLD=0"))
                wait(printer, 200.)
                self.assertIsNotNone(flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0 COLD=1"))
                self.assert_off_in_time(printer)

    def test_the_operators_own_heat_stays_on_after_a_failed_cold_unload(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = loaded(printer_id)
                printer.command("M109 S200")
                printer.vendor.caught = True
                self.assertIsNotNone(flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0"))
                wait(printer, 2 * HEAT_LEFT)
                self.assertEqual(nozzle(printer).target_temp, 200.)

    def test_print_starts_load_sent_by_hand_turns_the_nozzle_off_only_when_it_fails(self):
        for printer_id in PRINTERS:
            for jam in (SNAG, None):
                with self.subTest(printer=printer_id, fails=jam is not None):
                    printer = build(printer_id)
                    printer.vendor.hardware.place("slot0", AT_INLET, jam=jam)
                    flow(printer, "BOX_PRINT_START EXTRUDER=0 HOTENDTEMP=240")
                    self.assertEqual(nozzle(printer).target_temp, 240.)
                    wait(printer, HEAT_LEFT + 2.)
                    self.assertEqual(nozzle(printer).target_temp, 240. if jam is None else 0.)

    def test_a_load_that_waits_for_the_external_spool_hasnt_failed(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id)
                flow(printer, "LOAD_FILAMENT_CONTROL SLOT=16")
                self.assertEqual(box(printer).task["current_step"], "EXT_BITE")
                target = nozzle(printer).target_temp
                self.assertGreater(target, 0.)
                wait(printer, 2 * HEAT_LEFT)
                self.assertEqual(nozzle(printer).target_temp, target)

    def test_a_failed_load_in_a_paused_print_is_left_as_it_is(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, filament_detected=False, box=BoxSetup(
                    boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot=EMPTY_SLOT, current_tool=0, hub=None,
                    inlets=frozenset({"slot0"})))
                printer.vendor.hardware.place("slot0", AT_INLET, jam=Path().toolhead - 10.)
                printer.start_print("G1 X100 Y100 F6000\nPAUSE\nG1 X110 Y100\nG1 X100 Y100")
                self.assertTrue(printer.status("pause_resume")["is_paused"])
                self.assertIsNotNone(flow(printer, LOAD))
                target = nozzle(printer).target_temp
                self.assertGreater(target, 0.)
                wait(printer, 2 * HEAT_LEFT)
                self.assertEqual(nozzle(printer).target_temp, target)
                self.assertNotIn(SAID, printer.responses.lines)
