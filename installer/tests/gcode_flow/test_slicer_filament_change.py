"""A slicer filament change during a print (OrcaSlicer's change of filament at a layer, QIDI Studio's tool change),
on every printer and from both slicer packs, through every branch of T_MANAGER (vo_box_motion_print):
what the printer does from the change's first line until the print carries on or pauses."""
from __future__ import annotations

import unittest
from dataclasses import dataclass
from unittest import mock

from installer.tests.gcode_flow import checks, hardware, slicer
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup

ONE_BOX = dict(boxes=1, current_tool=0)


@dataclass(frozen=True)
class Case:
    name: str
    why: str
    box: BoxSetup
    following: int = 1
    toolhead_filament: bool = True
    cuts: int = 0
    pauses: bool = False
    armed: str | None = None


CASES = (
    Case("no Box",
         "T_MANAGER does nothing without the Box, so the change, which hands the cut and the chute move to it, "
         "must still reach the chute before the purge. It didn't, and on the Max 4 the toolhead drove into the back "
         "of the printer and shifted the print (issue #397).",
         BoxSetup()),
    Case("Box off",
         "With Use QIDI Box off, as for an external spool on a Box printer, T_MANAGER does nothing either (#397).",
         BoxSetup(enable_box=0, tools={0: "slot0", 1: "slot1"}, loaded_slot="slot0", **ONE_BOX)),
    Case("another Box slot",
         "T_MANAGER cuts, unloads, and loads; the macros must not cut a second time or purge before it is "
         "back at the chute.",
         BoxSetup(enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot="slot0", **ONE_BOX), cuts=1),
    Case("two tools on one slot",
         "T_MANAGER returns at once when both tools map to the same slot; the purge still has to be at the chute.",
         BoxSetup(enable_box=1, tools={0: "slot0", 1: "slot0"}, loaded_slot="slot0", **ONE_BOX)),
    Case("the new tool's slot already loaded",
         "T_MANAGER returns without moving when the new tool's slot is the one loaded, as after a resume reloaded "
         "it; the purge still has to be at the chute.",
         BoxSetup(enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot="slot1", **ONE_BOX), armed="slot1"),
    Case("the new tool's slot at the hub, toolhead empty",
         "T_MANAGER unloads and reloads the slot without cutting; nothing may be pushed out away from the chute.",
         BoxSetup(enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot="slot1", **ONE_BOX),
         toolhead_filament=False),
    Case("a tool with no Box slot",
         "A change to a tool beyond the connected Boxes' slots pauses the print to ask for one (issue #903, "
         "test_tool_without_slot.py); the pause has to park at the chute, not over the print.",
         BoxSetup(enable_box=1, tools={0: "slot0"}, loaded_slot="slot0", **ONE_BOX), following=5, pauses=True),
)


class SlicerFilamentChangeTests(checks.FlowTestCase):
    def test_filament_changes_purge_at_the_chute_cut_once_and_carry_on(self):
        filaments = [slicer.Filament(temperature=220)] + [slicer.Filament(temperature=230, range_high=250)] * 5
        for printer_id in FIRMWARE:
            for slicer_name in slicer.PACKS:
                for case in CASES:
                    with self.subTest(printer=printer_id, slicer=slicer_name, case=case.name, why=case.why):
                        printer = FlowPrinter(printer_id, box=case.box, filament_detected=case.toolhead_filament)
                        job = slicer.print_with_change(slicer_name, printer_id, filaments=filaments, current=0,
                                                       following=case.following)
                        printer.start_print(job.text)

                        checks.assert_no_errors(self, printer)
                        first = printer.moves_from_line(job.change_line)
                        checks.assert_rear_moves_around_the_chute(self, printer)
                        self.assertEqual(checks.cuts(printer), case.cuts)
                        if case.armed:
                            # Valve Oil's Box feed was armed on the slot and no slot is geared to the extruder.
                            box = printer.vendor.hardware
                            self.assertTrue(box.commands("mcb_auto_start"))
                            self.assertEqual(box.mcus[0].feed.slot, case.armed)
                            self.assertFalse(any(map(printer.vendor.hardware.geared, printer.vendor.steppers)))
                        if case.pauses:
                            self.assertTrue(printer.status("pause_resume")["is_paused"])
                            self.assertEqual(printer.status("print_stats")["state"], "paused")
                            self.assertTrue(checks.at_chute(printer, printer.toolhead.commanded_pos[:2]))
                            checks.assert_purges_only_at_the_chute(self, printer, first, len(printer.toolhead.moves))
                            continue
                        self.assertEqual(printer.status("print_stats")["state"], "complete")
                        self.assertFalse(printer.status("pause_resume")["is_paused"])
                        checks.assert_purges_only_at_the_chute(
                            self, printer, first, printer.moves_from_line(job.change_line + job.change_lines))
                        state = printer.status("gcode_move")
                        self.assertTrue(state["absolute_coordinates"])
                        self.assertFalse(state["absolute_extrude"])
                        self.assertEqual(printer.toolhead.moves[-1].end[:2],
                                         (job.resume_xy[0] + 5, job.resume_xy[1]))
                        self.assertEqual(printer.status("extruder")["target"], filaments[1].temperature)


class SameCutOnEveryPrinterTests(checks.FlowTestCase):
    """Every printer runs one cut and one move to the chute, and only the positions differ. From the bed the toolhead
    goes diagonally to its cutter at the printer's top speed, presses it once at 83 mm/s, pulls the filament back
    4 mm at 30 mm/s, and backs out at 83 mm/s. It then goes diagonally to the chute's entrance at the printer's top
    speed and pushes in at 58 mm/s. The extruder is never released and nothing waits before the press. The Max 4's
    and Plus 5's cut used to release the extruder and wait before its first move, so the nozzle sat about 1.5 s over
    the part it had just printed (Plus 5 field report, 2026-12-11)."""

    def run_cut(self, printer_id, start):
        """Runs `start` on a new printer and returns it with the extruder releases it made."""
        released = []
        original = hardware.StepperEnable.cmd_SET_STEPPER_ENABLE

        def release(stepper_enable, gcmd):
            if gcmd.get("STEPPER") == "extruder" and not gcmd.get_int("ENABLE", 1):
                released.append(gcmd.get_commandline())
            return original(stepper_enable, gcmd)

        with mock.patch.object(hardware.StepperEnable, "cmd_SET_STEPPER_ENABLE", release):
            box = BoxSetup(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot="slot0",
                           current_tool=0)
            printer = FlowPrinter(printer_id, box=box)
            start(printer)
        checks.assert_no_errors(self, printer)
        return printer, released

    def assert_one_cut_at_the_cutter(self, printer, released, from_the_bed=True):
        data = printer.lookup_object("gcode_macro _vo_printer").variables
        top_speed = printer.toolhead.max_velocity
        self.assertEqual(checks.cuts(printer), 1)
        self.assertEqual(released, [])
        # Nothing waits between the start of the cut and the press.
        lines = [c.line for c in printer.trace]
        press = lines.index(f"G1 X{data['cutter_press_x']} F5000")
        cut = max(i for i, c in enumerate(printer.trace[:press]) if c.name == "CUT_FILAMENT_1")
        self.assertEqual([c.line for c in printer.trace[cut:press] if c.name in ("G4", "M400")], [])
        approach = (float(data["cutter_approach_x"]), float(data["cutter_approach_y"]))
        diagonal = f"G1 X{data['cutter_approach_x']} Y{data['cutter_approach_y']} F{top_speed * 60}"
        self.assertEqual(lines[cut:press].count(diagonal), 1)
        moves = printer.toolhead.moves
        cutting = [i for i, m in enumerate(moves) if "CUT_FILAMENT_1" in " ".join(m.stack)]
        xy = [moves[i] for i in cutting if moves[i].start[:2] != moves[i].end[:2]]
        if from_the_bed:
            # One diagonal move from over the bed to the cutter, at the printer's top speed.
            self.assertEqual(xy[0].end[:2], approach)
            self.assertNotEqual(xy[0].start[0], approach[0])
            self.assertNotEqual(xy[0].start[1], approach[1])
            self.assertEqual(xy[0].speed, top_speed)
        self.assertEqual([(m.end[:2], m.speed) for m in xy[-2:]],
                         [((float(data["cutter_press_x"]), approach[1]), 5000 / 60),
                          ((float(data["cutter_exit_x"]), approach[1]), 5000 / 60)])
        strike = [m for m in moves if any(line.startswith("_VO_CUTTER_STRIKE ") for line in m.stack)]
        self.assertEqual([(m.extrude, m.speed) for m in strike if m.extrude], [(-4., 30.)])
        # Back out of the cutter straight after the pull-back, with no dwell or wait between.
        pull = lines.index("G1 E-4 F1800", press)
        self.assertEqual([line for line in lines[pull + 1:] if line.split()[0] in ("G4", "M400", "G1")][0],
                         f"G1 X{float(data['cutter_exit_x']):.3f} F5000.000")
        return cutting[-1]

    def assert_diagonal_to_the_chute(self, printer, after):
        """From the move at `after`, one diagonal move to the chute's entrance at the printer's top speed, then the
        push into the chute at 58 mm/s, and on the Max 4 the slide along it."""
        data = printer.lookup_object("gcode_macro _vo_printer").variables
        km = printer.lookup_object("gcode_macro _km_globals").variables
        entrance = (float(data["chute_entrance_x"]), float(data["chute_entrance_y"]))
        park = (float(km["park_x"]), float(km["park_y"]))
        moves = [m for m in printer.toolhead.moves[after + 1:]
                 if "_VO_CHUTE_MOVES" in " ".join(m.stack) and m.start[:2] != m.end[:2]]
        expected = [(entrance, printer.toolhead.max_velocity), ((entrance[0], park[1]), 3500 / 60)]
        if entrance[0] != park[0]:
            expected.append((park, 3500 / 60))
        self.assertEqual([(m.end[:2], m.speed) for m in moves[:len(expected)]], expected)
        self.assertNotEqual(moves[0].start[0], entrance[0])
        self.assertNotEqual(moves[0].start[1], entrance[1])

    def test_a_slicer_filament_change_cuts_and_goes_to_the_chute_the_same_way_on_every_printer(self):
        filaments = [slicer.Filament(temperature=220), slicer.Filament(temperature=230, range_high=250)]
        for printer_id in (*FIRMWARE, "q2"):
            for slicer_name in slicer.PACKS:
                with self.subTest(printer=printer_id, slicer=slicer_name):
                    job = slicer.print_with_change(slicer_name, printer_id, filaments=filaments, current=0,
                                                   following=1)
                    printer, released = self.run_cut(printer_id, lambda p: p.start_print(job.text))
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    last_cut_move = self.assert_one_cut_at_the_cutter(printer, released)
                    self.assert_diagonal_to_the_chute(printer, last_cut_move)

    def test_a_cut_from_the_console_goes_diagonally_to_the_cutter(self):
        """From over the bed, and from the cutter's side of the frame, where the cut first moves along X off it."""
        cutter_side = {"max4": 10., "plus5": 10., "smart5": 180., "q2": 10.}
        for printer_id in (*FIRMWARE, "q2"):
            for x in (150., cutter_side[printer_id]):
                with self.subTest(printer=printer_id, x=x):
                    def cut(printer, x=x):
                        printer.idle(at=(x, 150., 20.))
                        printer.command("VO_CUT_FILAMENT")
                    printer, released = self.run_cut(printer_id, cut)
                    self.assert_one_cut_at_the_cutter(printer, released, from_the_bed=x == 150.)
                    data = printer.lookup_object("gcode_macro _vo_printer").variables
                    if x != 150.:
                        first, second = printer.toolhead.moves[:2]
                        self.assertEqual((first.start[1], first.end[0], first.speed),
                                         (150., float(data["cutter_clear_x"]), printer.toolhead.max_velocity))
                        self.assertEqual((second.end[:2], second.speed),
                                         ((float(data["cutter_approach_x"]), float(data["cutter_approach_y"])),
                                          printer.toolhead.max_velocity))
                    checks.assert_rear_moves_around_the_chute(self, printer)

    def test_every_move_to_the_chute_goes_diagonally_to_its_entrance(self):
        for printer_id in (*FIRMWARE, "q2"):
            for macro in ("MOVE_TO_TRASH", "_VO_CHUTE_APPROACH"):
                with self.subTest(printer=printer_id, macro=macro):
                    printer = FlowPrinter(printer_id, box=BoxSetup())
                    printer.idle(at=(60., 60., 20.))
                    printer.command(macro)
                    checks.assert_no_errors(self, printer)
                    self.assert_diagonal_to_the_chute(printer, -1)
                    checks.assert_rear_moves_around_the_chute(self, printer)

    def test_an_infinite_max_accel_survives_the_macros_that_save_and_restore_it(self):
        """printer.cfg can set max_accel to inf, and these macros then send SET_VELOCITY_LIMIT ACCEL=inf mid-print."""
        for printer_id in (*FIRMWARE, "q2"):
            for macro in ("_VO_CHUTE_APPROACH", "VO_CUT_FILAMENT"):
                with self.subTest(printer=printer_id, macro=macro):
                    printer = FlowPrinter(printer_id, box=BoxSetup())
                    printer.idle(at=(150., 150., 20.))
                    printer.toolhead.max_accel = printer.toolhead.max_accel_cap = float("inf")
                    limits, set_limits = [], printer.toolhead.set_max_velocities
                    printer.toolhead.set_max_velocities = lambda velocity, accel, *rest: (
                        limits.append(accel), set_limits(velocity, accel, *rest))[1]
                    printer.command(macro)
                    checks.assert_no_errors(self, printer)
                    self.assertIn(float("inf"), limits)
                    self.assertEqual(printer.toolhead.max_accel, float("inf"))


class HumidBoxFilamentChangeTests(checks.FlowTestCase):
    def test_a_change_to_moisture_sensitive_filament_in_a_humid_box_warns_and_changes_as_usual(self):
        """With a Box at 55 % humidity and PETG in the new tool's slot, vo_box_humidity warns in the console and
        Fluidd's warnings, and the change cuts once, purges at the chute, and the print completes, as with a dry Box.
        The check reads only and must never hold up, pause, or alter a print's tool change."""
        filaments = [slicer.Filament(temperature=220), slicer.Filament(temperature=230, range_high=250)]
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                box = BoxSetup(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot="slot0",
                               current_tool=0)
                printer = FlowPrinter(printer_id, box=box, variables={"filament_slot1": "QFG00"})
                printer.objects["aht20_f heater_box1"] = hardware.StatusOnly({"humidity": 55., "temperature": 30.})
                job = slicer.print_with_change("orca", printer_id, filaments=filaments, current=0, following=1)
                printer.start_print(job.text)

                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(checks.cuts(printer), 1)
                first = printer.moves_from_line(job.change_line)
                checks.assert_purges_only_at_the_chute(
                    self, printer, first, printer.moves_from_line(job.change_line + job.change_lines))
                self.assertTrue(any("Box 1 is at 55 % humidity with QIDI PETG Basic (PETG) in 1B" in line
                                    for line in printer.responses.lines))
                warnings = printer.status("vo_printer_warnings")["warnings"]
                self.assertIn("box_humidity_box1", [warning["id"] for warning in warnings])


FAILURES = (
    ("filament caught at the toolhead",
     "Issue #348: QIDI's unload pulled on filament the toolhead held for a minute and a half. Valve Oil stops at "
     "the end of its pull and pauses the print saying so; once the filament is free, RESUME finishes the change.",
     dict(caught=True), "Something is holding the filament", "caught"),
    ("a Box motor error in the unload",
     "A Box homing timeout raised out of QIDI's unload and the print was cancelled through on_error_gcode (test "
     "printer klippy.log, 2026-11-03). Valve Oil pauses it instead, and RESUME redoes the change.",
     dict(unload_error="Error during homing b_endstop: Communication timeout during homing"),
     "Communication timeout during homing", "unload_error"),
)


class FailedFilamentChangeTests(checks.FlowTestCase):
    @staticmethod
    def unload_raises_as_vendor_says(printer):
        """vo_box_motion's Box unload raises vendor.unload_error, as a Box motor's homing timeout does, until a test
        clears it."""
        steps = printer.lookup_object("vo_box_motion").engine.methods
        unload = steps["BOX_UNLOAD"]

        def box_unload(flow):
            if printer.vendor.unload_error:
                raise printer.command_error(printer.vendor.unload_error)
            return unload(flow)
        steps["BOX_UNLOAD"] = box_unload

    def test_a_change_that_fails_pauses_the_print_and_resume_finishes_it(self):
        filaments = [slicer.Filament(temperature=220), slicer.Filament(temperature=230, range_high=250)]
        for printer_id in FIRMWARE:
            for name, why, fault, message, cleared in FAILURES:
                with self.subTest(printer=printer_id, case=name, why=why):
                    box = BoxSetup(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot="slot0",
                                   current_tool=0, **fault)
                    printer = FlowPrinter(printer_id, box=box)
                    self.unload_raises_as_vendor_says(printer)
                    job = slicer.print_with_change("orca", printer_id, filaments=filaments, current=0, following=1)
                    printer.start_print(job.text)

                    self.assertFalse(printer.is_shutdown(), printer.shutdown_message)
                    self.assertEqual(printer.status("print_stats")["state"], "paused")
                    self.assertEqual(len(printer.responses.errors), 1)
                    self.assertIn(message, printer.responses.errors[0])
                    self.assertTrue(checks.at_chute(printer, printer.toolhead.commanded_pos[:2]))
                    first = printer.moves_from_line(job.change_line)
                    checks.assert_purges_only_at_the_chute(self, printer, first, len(printer.toolhead.moves))

                    if cleared:
                        setattr(printer.vendor, cleared, None)
                    printer.responses.lines.clear()
                    printer.command("RESUME")
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    self.assertEqual(printer.variables()["last_load_slot"], "slot1")
                    checks.assert_purges_only_at_the_chute(
                        self, printer, first, printer.moves_from_line(job.change_line + job.change_lines))
                    checks.assert_rear_moves_around_the_chute(self, printer)
                    self.assertEqual(printer.toolhead.moves[-1].end[:2], (job.resume_xy[0] + 5, job.resume_xy[1]))


    def change_paused_cold(self, printer_id):
        """A print whose change to 1B paused on filament caught at the toolhead, since freed, with the nozzle cooled
        down during the pause."""
        filaments = [slicer.Filament(temperature=220), slicer.Filament(temperature=230, range_high=250)]
        printer = FlowPrinter(printer_id, box=BoxSetup(
            boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot="slot0", current_tool=0, caught=True))
        job = slicer.print_with_change("orca", printer_id, filaments=filaments, current=0, following=1)
        printer.start_print(job.text)
        self.assertEqual(printer.status("print_stats")["state"], "paused")
        self.assertEqual(printer.status("extruder")["target"], 0.)
        self.cool(printer)
        printer.vendor.caught = None
        printer.responses.lines.clear()
        return printer, job

    def cool(self, printer):
        give_up = printer.reactor.monotonic() + 1800.
        while printer.status("extruder")["temperature"] > 50.:
            self.assertLess(printer.reactor.monotonic(), give_up)
            printer.reactor.advance(printer.reactor.monotonic() + 5.)

    def test_retry_heats_the_nozzle_the_pause_turned_off_and_leaves_the_print_paused(self):
        """The pause turned the nozzle off, and Retry on the Box card 17 minutes later loaded 1C with it at 35 C, which
        ended with "Extrude below minimum temp" (Max 4, 2026-12-30)."""
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer=printer_id):
                printer, job = self.change_paused_cold(printer_id)
                printer.command("FLOW_RETRY")
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.variables()["last_load_slot"], "slot1")
                self.assertGreaterEqual(printer.status("extruder")["temperature"], 200.)
                self.assertEqual(printer.status("extruder")["target"], 0.)
                self.assertEqual(printer.status("print_stats")["state"], "paused")
                checks.assert_purges_only_at_the_chute(
                    self, printer, printer.moves_from_line(job.change_line), len(printer.toolhead.moves))
                self.cool(printer)
                printer.command("RESUME")
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")

    def test_resume_finishes_a_load_that_stopped_at_the_toolhead(self):
        """That Retry left 1C recorded as loaded and at the toolhead sensor, with the extruder not holding it. RESUME
        took it for loaded and went on with the print."""
        for printer_id in (*FIRMWARE, "q2"):
            for stop in (False, True):
                with self.subTest(printer=printer_id, stopped=stop):
                    printer, job = self.change_paused_cold(printer_id)
                    loads = printer.lookup_object("vo_box_motion").loads
                    check, finished = loads._check, []

                    def fails(*args):
                        raise printer.command_error("Extrude below minimum temp")
                    loads._check = fails
                    with self.assertRaisesRegex(printer.command_error, "Extrude below minimum temp"):
                        printer.command("FLOW_RETRY")
                    self.assertEqual(printer.status("extruder")["target"], 0.)
                    self.assertTrue(printer.status("filament_switch_sensor filament_switch_sensor")["filament_detected"])
                    if stop:
                        printer.command("FLOW_STOP")
                        self.assertEqual(printer.responses.lines[-1], "// Box flow stopped.")
                    loads._check = lambda *args: finished.append(check(*args)) or finished[-1]
                    self.cool(printer)
                    printer.responses.lines.clear()
                    cuts = checks.cuts(printer)
                    printer.command("RESUME")
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    self.assertTrue(finished and finished[-1])
                    self.assertEqual(checks.cuts(printer), cuts)
                    self.assertFalse(printer.lookup_object("vo_box_motion").engine.load_unfinished(1))
                    checks.assert_purges_only_at_the_chute(
                        self, printer, printer.moves_from_line(job.change_line),
                        printer.moves_from_line(job.change_line + job.change_lines))

    def test_a_resume_that_fails_again_turns_the_nozzle_off(self):
        """The print stays paused, for up to three days, and RESUME had heated the nozzle for the load."""
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer=printer_id):
                printer, _change = self.change_paused_cold(printer_id)
                printer.vendor.caught = True
                printer.command("RESUME")
                self.assertEqual(printer.status("print_stats")["state"], "paused")
                self.assertEqual(printer.status("extruder")["target"], 0.)


class RanOutInAChangeTests(checks.FlowTestCase):
    """A change away from a slot that ran out with its tail still at the toolhead, with QIDI's auto_reload_detect on.
    QIDI's tool change purged the rest and then raised AttributeError before switching slots (harness, 2026-11-20;
    operator klippy.log the same day). vo_box_motion purges the rest at the chute with the part fan at full until the
    toolhead sensor clears, moves the slot's tools to its backup, loads the new tool's slot, and the print carries on
    with its own fan speed."""

    CYCLE = "G1 E100 F300"

    def change(self, printer_id, clears_after=None):
        """A print whose T1 changes away from 1A, which ran out, its tail passing the toolhead sensor in the purge
        numbered CLEARS_AFTER, or never. Returns the printer, the job, the part fan's speed at each waste drop, and
        the speed after the change."""
        filaments = [slicer.Filament(temperature=220), slicer.Filament(temperature=230, range_high=250)]
        box = BoxSetup(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot="slot0",
                       current_tool=0, auto_reload_detect=1, inlets=frozenset({"slot1", "slot2"}))
        # PLA Matte and PLA Basic in QIDI's filament list.
        variables = {"filament_slot0": 2, "color_slot0": 2, "filament_slot2": 7, "color_slot2": 1,
                     "vo_box_runout": "pause", "vo_box_backups": {"0": [2]}}
        printer = FlowPrinter(printer_id, box=box, variables=variables)
        fan = printer.lookup_object("fan_generic cooling_fan")

        def speed():
            return fan.get_status(printer.reactor.monotonic())["speed"]
        drops, after = [], []
        drop = printer.gcode.register_command("_VO_CHUTE_DROP", None)

        def chute_drop(gcmd):
            drops.append(speed())
            if len(drops) == clears_after:
                self.tail_leaves(printer)
            return drop(gcmd)

        printer.gcode.register_command("_VO_CHUTE_DROP", chute_drop)
        printer.gcode.register_command("TEST_FAN", lambda gcmd: after.append(speed()))
        job = slicer.print_with_change("orca", printer_id, filaments=filaments, current=0, following=1)
        lines = job.text.split("\n")
        change = lines.index("T1", job.change_line)
        printer.start_print("\n".join(lines[:change] + ["M106 S128", "T1", "TEST_FAN"] + lines[change + 1:]))
        return printer, job, drops, after

    @staticmethod
    def tail_leaves(printer):
        printer.set_filament_detected(False)
        printer.vendor.hub_slot = None

    def count(self, printer, line):
        return sum(command.line == line for command in printer.trace)

    def assert_changed(self, printer):
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        variables = printer.variables()
        self.assertEqual((variables["value_t0"], variables["value_t1"], variables["last_load_slot"]),
                         ("slot2", "slot1", "slot1"))
        self.assertTrue(any("1A's tools now use 1C." in line for line in printer.responses.lines))

    def test_the_rest_is_purged_at_the_chute_and_the_change_carries_on(self):
        """The nozzle is wiped and the waste dropped after each purge and after the last push."""
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer=printer_id):
                printer, job, drops, after = self.change(printer_id, clears_after=3)
                checks.assert_no_errors(self, printer)
                self.assert_changed(printer)
                self.assertEqual(self.count(printer, self.CYCLE), 3)
                self.assertEqual(self.count(printer, "VO_WIPE_NOZZLE_DROP"), 4)
                self.assertEqual(drops, [1.] * 4)
                self.assertAlmostEqual(after[0], 128 / 255., places=2)
                first = printer.moves_from_line(job.change_line)
                checks.assert_purges_only_at_the_chute(
                    self, printer, first, printer.moves_from_line(job.change_line + job.change_lines))
                checks.assert_rear_moves_around_the_chute(self, printer)

    def test_a_purge_that_never_clears_pauses_after_4_m_and_resumes_once_the_tail_is_out(self):
        """The rest can be the whole tube from the Box, so the purge goes on for 40 cycles of 100 mm. Then the print
        pauses, and the status says why with no flow to retry. With the tail pulled out the resume loads the new
        tool's slot, and the empty slot's tools still move to its backup."""
        for printer_id in (*FIRMWARE, "q2"):
            for ending in ("resume", "cancel"):
                with self.subTest(printer=printer_id, ending=ending):
                    printer, job, drops, _after = self.change(printer_id)
                    checks.assert_no_errors(self, printer, codes=("QDE_004_017",))
                    self.assertEqual(printer.status("print_stats")["state"], "paused")
                    self.assertEqual(self.count(printer, self.CYCLE), 40)
                    self.assertEqual(drops[:40], [1.] * 40)
                    checks.assert_purges_only_at_the_chute(
                        self, printer, printer.moves_from_line(job.change_line), len(printer.toolhead.moves))
                    task = printer.status("vo_box_motion")["task"]
                    self.assertEqual((task["flow_id"], task["is_paused"]), (None, False))
                    self.assertEqual(task["pause_error"]["code"], "QDE_004_017")
                    self.assertIn("Pull it out of the toolhead, then resume.", task["pause_error"]["message"])
                    self.assertEqual(printer.variables()["value_t0"], "slot0")

                    self.tail_leaves(printer)
                    printer.command("RESUME" if ending == "resume" else "CANCEL_PRINT")
                    self.assertIsNone(printer.status("vo_box_motion")["task"]["pause_error"])
                    checks.assert_no_errors(self, printer, codes=("QDE_004_017",))
                    if ending == "resume":
                        self.assert_changed(printer)
                        self.assertEqual(self.count(printer, self.CYCLE), 40)


# Where a part after the change sits so that a diagonal from each printer's chute would leave its rear limits.
BEYOND_A_DIAGONAL = {"max4": (330., 390.), "plus5": (20., 300.), "smart5": (165., 120.), "q2": (60., 150.)}
SAME_SLOT = dict(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot0"}, loaded_slot="slot0", current_tool=0)


class SameSlotChangeExitTests(checks.FlowTestCase):
    """A change between two tools on one Box slot parks at the chute and QIDI drops every move until
    TOOL_CHANGE_END, the pack's straight exit from the chute among them; Valve Oil leaves the chute straight forward
    at the print's next travel instead, without upsetting Klipper's cancelled parts."""

    def job(self, printer_id, *, pause=False, cancel_next=False, slicer_name="orca"):
        filaments = [slicer.Filament(temperature=220), slicer.Filament(temperature=230, range_high=250)]
        # With cancel_next, the change's own part is cancelled too, so Klipper has learned the extruder's position
        # by then and drops all of part_2.
        lines = slicer.print_with_change(slicer_name, printer_id, filaments=filaments, current=0, following=1,
                                         cancelled=cancel_next).text.splitlines()
        x, y = BEYOND_A_DIAGONAL[printer_id]
        if cancel_next:
            lines.insert(2, "EXCLUDE_OBJECT NAME=part_2")
        lines.insert(0, f"EXCLUDE_OBJECT_DEFINE NAME=part_3 CENTER={x:g},{y:g} "
                        f"POLYGON=[[{x - 1:g},{y - 1:g}],[{x + 1:g},{y - 1:g}],[{x + 1:g},{y:g}],[{x - 1:g},{y:g}]]")
        if pause:
            end = lines.index("TOOL_CHANGE_END")
            lines.insert(end + 1, "PAUSE")
        lines += ["EXCLUDE_OBJECT_START NAME=part_3", f"G1 X{x - 1:g} Y{y:g} F12000", "G1 Z0.2 F600",
                  "G1 E0.8 F2100", f"G1 X{x:g} Y{y:g} E0.25 F3000", "EXCLUDE_OBJECT_END NAME=part_3"]
        return "\n".join(lines), (x, y)

    def test_the_next_travel_leaves_the_chute_straight_even_past_a_cancelled_part(self):
        """With the part after the change cancelled, Klipper drops its travel and the exit came with it, so the
        toolhead crossed from the chute to the next part diagonally (review, 2026-11-23)."""
        for printer_id in FIRMWARE:
            for cancel_next in (False, True):
                with self.subTest(printer=printer_id, next_part_cancelled=cancel_next):
                    printer = FlowPrinter(printer_id, box=BoxSetup(**SAME_SLOT))
                    text, part_3 = self.job(printer_id, cancel_next=cancel_next)
                    printer.start_print(text)
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    checks.assert_rear_moves_around_the_chute(self, printer)
                    self.assertEqual(printer.toolhead.moves[-1].end[:2], part_3)
                    if cancel_next:
                        # part_2 prints at X155 Y150.
                        self.assertNotIn((155., 150.), [m.end[:2] for m in printer.toolhead.moves if m.extrude > 0])

    def test_the_q2_leaves_its_chute_pocket_straight_to_a_part_left_of_it(self):
        """On the Q2 the chute sits in a pocket behind the bed from X85; a diagonal from it to a part left of X85
        strikes the pocket's wall."""
        for slicer_name in slicer.PACKS:
            with self.subTest(slicer=slicer_name):
                printer = FlowPrinter("q2", box=BoxSetup(**SAME_SLOT))
                text, part_3 = self.job("q2", slicer_name=slicer_name)
                # The slicer's next travel, to a part left of the pocket.
                lines = text.splitlines()
                lines.insert(lines.index("TOOL_CHANGE_END") + 1 + lines[lines.index("TOOL_CHANGE_END") + 1:].index(
                    "ENABLE_ALL_SENSOR") + 1, "G1 X60 Y150 F12000")
                printer.start_print("\n".join(lines))
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                checks.assert_rear_moves_around_the_chute(self, printer)
                self.assertEqual(printer.toolhead.moves[-1].end[:2], part_3)

    def test_a_part_cancelled_while_paused_after_the_change_stays_cancelled(self):
        """A one-shot transform put on top at TOOL_CHANGE_END took Klipper's cancelled-part transform out of the chain
        when a part was first cancelled while it waited, and the cancelled part printed after RESUME (review,
        2026-11-23)."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup(**SAME_SLOT))
                text, part_3 = self.job(printer_id, pause=True)
                printer.start_print(text)
                self.assertEqual(printer.status("print_stats")["state"], "paused")
                printer.command("EXCLUDE_OBJECT NAME=part_2")
                printer.command("RESUME")
                printer.reactor.advance(printer.reactor.monotonic())
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                checks.assert_rear_moves_around_the_chute(self, printer)
                # part_2 prints at X155 Y150; part_3 still prints.
                self.assertEqual([m.end[:2] for m in printer.toolhead.moves if m.extrude > 0 and m.xy_moved
                                  and m.end[:2] == (155., 150.)], [])
                self.assertEqual(printer.toolhead.moves[-1].end[:2], part_3)


class CancelledPartFilamentChangeTests(checks.FlowTestCase):
    def test_a_change_inside_a_cancelled_part_still_cuts_unloads_and_loads(self):
        """Klipper drops every move inside a cancelled part, extruder moves too, and OrcaSlicer writes a filament
        change inside the label of the part printed just before it. After an operator cancelled a part, its change
        ran without the toolhead: no cut, an unload that stopped with filament at the toolhead, and a paused print
        whose retracts did nothing (Max 4, 26.11.20.1, 2026-11-22). Valve Oil lets the change's moves through, first
        raising the nozzle to where the change expects it, while the cancelled part's own moves stay dropped."""
        filaments = [slicer.Filament(temperature=220), slicer.Filament(temperature=230, range_high=250)]
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                box = BoxSetup(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot="slot0",
                               current_tool=0)
                printer = FlowPrinter(printer_id, box=box)
                job = slicer.print_with_change("orca", printer_id, filaments=filaments, current=0, following=1,
                                               cancelled=True)
                printer.start_print(job.text)
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(checks.cuts(printer), 1)
                self.assertEqual(printer.variables()["last_load_slot"], "slot1")
                first = printer.moves_from_line(job.change_line)
                resumed = printer.moves_from_line(job.change_line + job.change_lines)
                checks.assert_purges_only_at_the_chute(self, printer, first, resumed)
                purged = sum(out for move, out in list(checks.pushed_out(printer.toolhead.moves))[first:resumed])
                self.assertGreater(purged, 0.)
                self.assertEqual(printer.toolhead.moves[-1].end[:2], (job.resume_xy[0] + 5, job.resume_xy[1]))
                # The cancelled part's moves after Klipper's five learning extrusions are dropped.
                part_moves = printer.toolhead.moves[:first]
                self.assertEqual([m for m in part_moves if m.end[:3] == (*job.resume_xy, 2.) and m.extrude > 0], [])
                lift = printer.toolhead.moves[first]
                self.assertEqual(lift.start[:2], lift.end[:2])
                self.assertGreaterEqual(lift.end[2], 5.)

    def test_a_cancelled_part_stays_cancelled_after_a_change_that_never_ends(self):
        """Valve Oil lets moves through a cancelled part from TOOL_CHANGE_START until TOOL_CHANGE_END. When the end
        never comes, the cancelled part would print, in the air, for the rest of the print or into the next one. The
        part's next label ends the change (G-code that starts a change without ending it, such as an operator's own
        change G-code), and so does a new print (a print cancelled while paused in a failed change)."""
        defined = ["EXCLUDE_OBJECT_DEFINE NAME=part_1 CENTER=45,80 POLYGON=[[40,70],[50,70],[50,90],[40,90]]",
                   "EXCLUDE_OBJECT_DEFINE NAME=part_2 CENTER=125,80 POLYGON=[[120,70],[130,70],[130,90],[120,90]]"]

        def part(name, x, moves):
            return [f"EXCLUDE_OBJECT_START NAME={name}", *(f"G1 X{x + i} Y80 E0.2 F3000" for i in range(moves)),
                    f"EXCLUDE_OBJECT_END NAME={name}"]
        # part_2's six extrusions first, while Klipper learns the extruder's position.
        relabelled = "\n".join(defined + ["EXCLUDE_OBJECT NAME=part_1"] + part("part_2", 120, 6) + [
            "EXCLUDE_OBJECT_START NAME=part_1", "TOOL_CHANGE_START F=0 T=1", "EXCLUDE_OBJECT_END NAME=part_1"]
            + part("part_1", 40, 6) + part("part_2", 126, 1))
        filaments = [slicer.Filament(temperature=220), slicer.Filament(temperature=230, range_high=250)]
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id, case="the part's next label"):
                printer = FlowPrinter(printer_id, box=BoxSetup())
                printer.start_print(relabelled, at=(120., 80., 2.))
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                printed = [m.end[:2] for m in printer.toolhead.moves if m.extrude > 0]
                self.assertEqual([xy for xy in printed if xy[0] < 90], [])
                self.assertEqual(printed[-1], (126., 80.))

            with self.subTest(printer=printer_id, case="a new print"):
                box = BoxSetup(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot="slot0",
                               current_tool=0, caught=True)
                printer = FlowPrinter(printer_id, box=box)
                job = slicer.print_with_change("orca", printer_id, filaments=filaments, current=0, following=1,
                                               cancelled=True)
                printer.start_print(job.text)
                self.assertEqual(printer.status("print_stats")["state"], "paused")
                printer.command("CANCEL_PRINT")
                self.assertEqual(printer.status("print_stats")["state"], "cancelled")
                printer.responses.lines.clear()
                printer.vendor.caught = False

                printer.start_print("\n".join(defined + ["EXCLUDE_OBJECT NAME=part_1"] + part("part_2", 120, 6)
                                              + part("part_1", 40, 6) + part("part_2", 126, 1)), at=(120., 80., 2.))
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                printed = [m.end[:2] for m in printer.toolhead.moves if m.extrude > 0]
                self.assertEqual([xy for xy in printed if xy[0] < 90], [])
                self.assertEqual(printed[-1], (126., 80.))


if __name__ == "__main__":
    unittest.main()
