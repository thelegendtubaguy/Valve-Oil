"""Stopping a print from Fluidd or the touchscreen (CANCEL_PRINT), on every printer, while it prints and while it's
paused."""
from __future__ import annotations

import unittest

from installer.tests.gcode_flow import checks, slicer
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup
from installer.tests.gcode_flow.test_box_flows import LOADED
from installer.tests.gcode_flow.test_power_loss_resume import WALL_LINES, saved_state, two_parts

PRINT_TEMPERATURE = 250.
FAN_OFF_BELOW = 170.
# How far a cancel drops the bed before the toolhead leaves the print, mm, unless Z's travel ends sooner.
CLEAR_DROP = 20.
# Where a cancel of a low print leaves the bed, within 5 mm of where the slicer packs' end G-code leaves a finished one.
LOWERED = {"max4": 181., "plus5": 165., "smart5": 101., "q2": 142.5}
# How far a print error drops the bed, mm, unless Z's travel ends sooner.
ERROR_DROP = 50.
PRINT = "\n".join(["G1 X100 Y100 E1 F3000", "G1 X120 Y100 E1 F3000", "_TEST_STOP", "G1 X140 Y100 E1 F3000"])


class CancelTests(checks.FlowTestCase):
    error_printers = FIRMWARE
    box_unload_printers = FIRMWARE
    height_printers = FIRMWARE

    def printer(self, printer_id):
        # QIDI's _HOME_STATE flag (Plus 5 and Smart 5), which only QIDI's Z homing sets, stays 0 as after a power-loss
        # resume; the cancel goes by the axes Klipper has homed.
        return FlowPrinter(printer_id, box=BoxSetup())

    def register_stop(self, printer, nozzle=None, homed=None):
        """_TEST_STOP stops the print where the file has it, as Moonraker does: CANCEL_PRINT between two of the file's
        lines, with the nozzle at `nozzle` and only the axes in `homed` homed, if given."""
        stopped = {}

        def stop(gcmd):
            if nozzle is not None:
                printer.lookup_object("heaters").lookup_heater("extruder").set_smoothed_temp(nozzle)
            if homed is not None:
                printer.toolhead.homed.intersection_update(homed)
            stopped["moves"] = len(printer.toolhead.moves)
            stopped["trace"] = len(printer.trace)
            stopped["at"] = tuple(printer.toolhead.get_position()[:3])
            printer.gcode.run_script_from_command("CANCEL_PRINT")
        printer.gcode.register_command("_TEST_STOP", stop)
        return stopped

    def stop_while_printing(self, printer, nozzle=None, homed=None, z=2.):
        """Stops the print partway, with the nozzle `z` above the bed."""
        stopped = self.register_stop(printer, nozzle, homed)
        printer.start_print(PRINT, nozzle=PRINT_TEMPERATURE, at=(150., 150., z))
        return stopped

    def assert_parked(self, printer, stopped, *, bed_to, chute):
        """The cancel's moves: the bed 20 mm lower first, then, if `chute`, the toolhead into the waste chute at that
        height, the bed down to Z `bed_to`, and on the Smart 5 the toolhead straight forward out of the chute, within
        each printer's rear limits; never a home, and no filament out of the nozzle. The bed stays with `bed_to`
        None."""
        moves = printer.toolhead.moves[stopped["moves"]:]
        commands = [command.name.upper() for command in printer.trace[stopped["trace"]:]]
        self.assertEqual([name for name in commands if name.startswith("G28")], [])
        self.assertEqual([move.extrude for move in moves if move.extrude], [])
        x, y, z = stopped["at"]
        drops = [move for move in moves if move.start[2] != move.end[2]]
        travels = [move for move in moves if move not in drops]
        self.assertTrue(all(move.start[:2] == move.end[:2] for move in drops))
        if bed_to in (None, z):
            self.assertEqual(drops, [])
        else:
            clear = min(z + CLEAR_DROP, bed_to)
            self.assertEqual(moves[0].start[:3], (x, y, z))
            self.assertEqual(moves[0].end[:2], (x, y))
            self.assertAlmostEqual(moves[0].end[2], clear, places=2)
            self.assertEqual(len(drops), 1 if clear == bed_to else 2)
            self.assertAlmostEqual(drops[-1].end[2], bed_to, places=2)
            if chute and len(drops) == 2:
                self.assertTrue(checks.at_chute(printer, drops[1].start[:2]), drops[1].start)
        if chute:
            self.assertTrue(checks.at_park(printer, moves[-1].end[:2]), moves[-1].end)
        else:
            self.assertEqual(travels, [])
        checks.assert_rear_moves_around_the_chute(self, printer)

    def assert_cools_with_the_fan_until(self, printer):
        """The part fan stays at full until the nozzle is below 170°C, then turns off within the next check."""
        fan = printer.lookup_object("fan_generic cooling_fan")
        extruder = printer.lookup_object("heaters").lookup_heater("extruder")
        self.assertGreaterEqual(extruder.smoothed_temp, FAN_OFF_BELOW)
        while extruder.smoothed_temp >= FAN_OFF_BELOW:
            self.assertEqual(fan.speed, 1.)
            printer.reactor.advance(printer.reactor.monotonic() + .5)
        printer.reactor.advance(printer.reactor.monotonic() + 1.)
        self.assertEqual(fan.speed, 0.)

    def test_stop_turns_the_nozzle_off_and_the_part_fan_on_before_it_parks(self):
        """A stopped print left the nozzle heating at the print's temperature over the print through QIDI's slow lift
        to Z200 (8 mm/s), and turned it off only in PRINT_END, after parking (operator report, 2026-11-24). The nozzle
        has to go off, with the part fan at full to cool it, before the bed drops and the toolhead goes to the
        waste chute, and the fan has to stay on until the nozzle is below 170°C, through PRINT_END's M107."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                stopped = self.stop_while_printing(printer)
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "cancelled")
                self.assert_parked(printer, stopped, bed_to=LOWERED[printer.printer_id], chute=True)
                lines = [command.line for command in printer.trace[stopped["trace"]:]]
                first_park = next(i for i, line in enumerate(lines) if line.startswith("G1 Z"))
                self.assertLess(lines.index("M104 S0"), first_park)
                self.assertLess(lines.index("M106 S255"), first_park)
                self.assertEqual(printer.status("extruder")["target"], 0.)
                self.assert_cools_with_the_fan_until(printer)

    def test_stop_while_paused_cools_the_nozzle_with_the_part_fan(self):
        """A paused print is stopped as often as a running one. The pause has already turned the nozzle off, but it
        is still hot; the part fan cools it the same way."""
        for printer_id in FIRMWARE:
            for slicer_name in slicer.PACKS:
                with self.subTest(printer=printer_id, slicer=slicer_name):
                    printer = self.printer(printer_id)
                    printer.start_print(slicer.print_with_pause(slicer_name, printer_id).text, nozzle=PRINT_TEMPERATURE)
                    self.assertTrue(printer.status("pause_resume")["is_paused"])
                    printer.command("CANCEL_PRINT")
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "cancelled")
                    self.assertFalse(printer.status("pause_resume")["is_paused"])
                    checks.assert_rear_moves_around_the_chute(self, printer)
                    self.assertTrue(checks.at_park(printer, printer.toolhead.get_position()[:2]))
                    self.assert_cools_with_the_fan_until(printer)

    def test_the_smart5_ends_a_stopped_or_finished_print_straight_forward_of_its_chute(self):
        """On the Smart 5 a home with the toolhead left in the chute moved X first and hit the rear window around it
        (operator report). A cancel, and a print's end, finish at the chute, then come straight forward along Y,
        keeping X, to Y169, which clears the window (operator). The other printers stay at the chute after a cancel."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id, end="cancel"):
                printer = self.printer(printer_id)
                stopped = self.stop_while_printing(printer)
                checks.assert_no_errors(self, printer)
                x, y = checks.chute(printer)
                last = printer.toolhead.moves[-1]
                if printer_id == "smart5":
                    self.assertEqual((last.start[:2], last.end[:2]), ((x, y), (x, 169.)))
                else:
                    self.assertEqual(last.end[:2], (x, y))
                self.assert_parked(printer, stopped, bed_to=LOWERED[printer.printer_id], chute=True)
        for name, box in (("no Box", BoxSetup()), ("Box", BoxSetup(**LOADED))):
            with self.subTest(printer="smart5", end="print end", box=name):
                printer = FlowPrinter("smart5", box=box)
                printer.set_filament_detected(True)
                start = slicer.print_from_start("qidistudio", "smart5", filaments=[slicer.Filament()], tool=0)
                end = slicer.expand(slicer.pack_file("qidistudio", "smart5", "end.gcode"),
                                    {"max_print_height": 180, "max_layer_z": 10, "current_extruder": 0})
                printer.print_file("\n".join([start.text, "G1 X155 Y150 E0.5 F3000", end]) + "\n")
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                x, y = checks.chute(printer)
                last = printer.toolhead.moves[-1]
                self.assertEqual((last.start[:2], last.end[:2]), ((x, y), (x, 169.)))
                checks.assert_rear_moves_around_the_chute(self, printer)

    def test_stop_near_or_past_half_height_drops_the_bed_50_mm(self):
        """A bed already near or below where a finished print leaves it still makes room to reach in (issue #914)."""
        for printer_id in self.height_printers:
            for past_half in (-30., 20.):
                with self.subTest(printer=printer_id, past_half=past_half):
                    printer = self.printer(printer_id)
                    z = LOWERED[printer_id] + past_half
                    stopped = self.stop_while_printing(printer, z=z)
                    checks.assert_no_errors(self, printer)
                    self.assert_parked(printer, stopped, bed_to=z + 50., chute=True)

    def test_stop_drops_the_bed_only_as_far_as_z_travels(self):
        """Near the top of Z's travel the bed drops only to its end, and at the end not at all, and the toolhead still
        goes to the chute."""
        for printer_id in FIRMWARE:
            for below_max in (5., 0.):
                with self.subTest(printer=printer_id, below_max=below_max):
                    printer = self.printer(printer_id)
                    z_max = printer.status("toolhead")["axis_maximum"].z
                    stopped = self.stop_while_printing(printer, z=z_max - below_max)
                    checks.assert_no_errors(self, printer)
                    self.assert_parked(printer, stopped, bed_to=z_max, chute=True)
                    self.assertEqual(printer.toolhead.get_position()[2], z_max)

    def follow_mesh(self, printer, tilt):
        """Puts Klipper's own bed mesh, with fade off, under the toolhead's moves: a bed `tilt` mm lower at the front
        and higher at the rear, where the chute is."""
        from extras import bed_mesh  # noqa: E402, Klipper's own, from klippy/ on sys.path
        (min_x, min_y), (max_x, max_y) = (printer.lookup_object("bed_mesh").mesh_min,
                                          printer.lookup_object("bed_mesh").mesh_max)
        mesh = bed_mesh.ZMesh({"min_x": min_x, "max_x": max_x, "min_y": min_y, "max_y": max_y, "x_count": 3,
                               "y_count": 3, "mesh_x_pps": 2, "mesh_y_pps": 2, "algo": "lagrange", "tension": .2},
                              "test")
        mesh.build_mesh([[-tilt] * 3, [0.] * 3, [tilt] * 3])
        follower = object.__new__(bed_mesh.BedMesh)
        follower.printer, follower.gcode = printer, printer.gcode
        follower.fade_start = follower.fade_end = bed_mesh.BedMesh.FADE_DISABLE
        follower.fade_target = follower.tool_offset = 0.
        follower.log_fade_complete = False
        follower.last_position = [0., 0., 0., 0.]
        follower.splitter = bed_mesh.MoveSplitter(printer.config.getsection("bed_mesh"), printer.gcode)
        follower.update_status = lambda: None
        follower.toolhead = printer.lookup_object("gcode_move").set_move_transform(follower, force=True)
        printer.gcode.register_command("BED_MESH_CLEAR", None)
        printer.gcode.register_command("BED_MESH_CLEAR", follower.cmd_BED_MESH_CLEAR)
        follower.set_mesh(mesh)
        return follower

    def test_stop_with_mesh_fade_off_stays_inside_z_travel(self):
        """With vo_bed_mesh_fade_end 0 the mesh applies at every height. The drop is worked out over the print, and a
        mesh higher at the chute took one that ends at the end of Z's travel past it. Klipper refused the move and
        CANCEL_PRINT stopped there, with the print not cancelled and the bed and chamber still heating."""
        for printer_id in self.height_printers:
            for below_max in (40., 5.):
                with self.subTest(printer=printer_id, below_max=below_max):
                    printer = self.printer(printer_id)
                    z_max = printer.status("toolhead")["axis_maximum"].z
                    stopped = self.register_stop(printer)
                    printer.toolhead.set_position([150., 150., z_max - below_max, 0.], homing_axes=(0, 1, 2))
                    mesh = self.follow_mesh(printer, .3)
                    printer.start_print(PRINT, nozzle=PRINT_TEMPERATURE, at=(150., 150., z_max - below_max))
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "cancelled")
                    self.assertEqual(printer.status("heater_bed")["target"], 0.)
                    self.assertIsNone(mesh.z_mesh)
                    self.assert_parked(printer, stopped, bed_to=z_max, chute=True)

    def test_stop_lowers_the_bed_at_full_speed(self):
        """A print slowed to 10 % with M220 lowered the bed at 1 mm/s, minutes on a low print, with the bed and
        chamber heating until it was down."""
        for printer_id in self.height_printers:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                printer.command("M220 S10")
                stopped = self.stop_while_printing(printer)
                checks.assert_no_errors(self, printer)
                drops = [move for move in printer.toolhead.moves[stopped["moves"]:] if move.start[2] != move.end[2]]
                self.assertEqual(len(drops), 2)
                for move in drops:
                    self.assertAlmostEqual(move.speed, min(10., printer.toolhead.max_z_velocity))
                self.assert_parked(printer, stopped, bed_to=LOWERED[printer.printer_id], chute=True)

    def test_stop_after_a_power_loss_resume_drops_the_bed_and_goes_to_the_chute(self):
        """Plus 5, 2026-11-27: a print resumed after a power loss was cancelled and the nozzle stayed on the print.
        QIDI's resume puts X, Y, and Z back with SET_KINEMATIC_POSITION, which Klipper counts as homed, and homes X
        and Y but never Z, so QIDI's own homed flag stayed 0 and QIDI's park skipped its move. The cancel goes by the
        axes Klipper has homed."""
        lines = two_parts()
        lost_at = sum(len(line) + 1 for line in lines[:5 + WALL_LINES - 20])
        lines.insert(5 + WALL_LINES - 10, "_TEST_STOP")
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                stopped = self.register_stop(printer)
                (printer.root / ".cache/job.gcode").write_text("\n".join(lines), encoding="utf-8")
                printer.job_lines = lines
                printer.command("SDCARD_POWER_OFF_CONTINUES_PINT_FILE STATE=%s" % (saved_state(lost_at, []),))

                # The restart lands partway through a line, whose rest Klipper doesn't know as a command.
                restart = "\n".join(lines)[lost_at - 4096:].split("\n")[0]
                printer.unknown_commands = [c for c in printer.unknown_commands if c != restart]
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "cancelled")
                home_state = printer.lookup_object("gcode_macro _HOME_STATE", None)
                if home_state is not None:
                    self.assertEqual(home_state.variables["is_homed"], 0)
                self.assert_parked(printer, stopped, bed_to=LOWERED[printer.printer_id], chute=True)

    def test_stop_never_homes_and_moves_only_homed_axes(self):
        """A cancel never homes. Without X and Y homed the toolhead stays where it is; without Z homed the bed stays
        and the toolhead goes to the chute at its height, over the print."""
        cases = {"x and y not homed": ("z", False), "nothing homed": ("", False), "z not homed": ("xy", True)}
        for printer_id in FIRMWARE:
            for case, (homed, chute) in cases.items():
                with self.subTest(printer=printer_id, case=case):
                    printer = self.printer(printer_id)
                    stopped = self.stop_while_printing(printer, homed=set(homed))
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "cancelled")
                    bed_to = LOWERED[printer.printer_id] if "z" in homed else None
                    self.assert_parked(printer, stopped, bed_to=bed_to, chute=chute)

    def fail_while_printing(self, printer, homed=None, z=2.):
        """A print that stops on an error partway, with the nozzle `z` above the bed and only the axes in `homed`
        homed, if given; virtual_sdcard's on_error_gcode cancels it."""
        stopped = {}

        def fail(gcmd):
            if homed is not None:
                printer.toolhead.homed.intersection_update(homed)
            stopped["moves"] = len(printer.toolhead.moves)
            stopped["trace"] = len(printer.trace)
            stopped["at"] = tuple(printer.toolhead.get_position()[:3])
            raise gcmd.error("test print error")
        printer.gcode.register_command("_TEST_STOP", fail)
        printer.start_print(PRINT, nozzle=PRINT_TEMPERATURE, at=(150., 150., z))
        stats = printer.status("print_stats")
        self.assertEqual((stats["state"], stats["message"]), ("error", "test print error"))
        self.assertIn("!! test print error", printer.responses.errors)
        return stopped

    def test_a_print_error_drops_the_bed_without_parking(self):
        """Issue #565: a print error left the nozzle on the part, and the next unload dragged it across the bed. With
        Z homed the error cancel drops the bed 50 mm, or to the end of Z's travel, and moves nothing else; without Z
        homed it moves nothing."""
        for printer_id in self.error_printers:
            z_max = self.printer(printer_id).status("toolhead")["axis_maximum"].z
            cases = {"low": (set("xyz"), 2., ERROR_DROP), "near the end of Z": (set("xyz"), z_max - 1., 1.),
                     "at the end of Z": (set("xyz"), z_max, 0.), "z not homed": (set("xy"), 2., 0.)}
            for case, (homed, z, drop) in cases.items():
                with self.subTest(printer=printer_id, case=case):
                    printer = self.printer(printer_id)
                    stopped = self.fail_while_printing(printer, homed=homed, z=z)
                    moves = printer.toolhead.moves[stopped["moves"]:]
                    commands = [command.name.upper() for command in printer.trace[stopped["trace"]:]]
                    self.assertEqual([name for name in commands if name.startswith("G28")], [])
                    self.assertIn("VO_CANCEL_PRINT_ON_ERROR", commands)
                    x, y, z = stopped["at"]
                    if drop:
                        self.assertEqual([(move.start[:3], move.end[:3]) for move in moves],
                                         [((x, y, z), (x, y, z + drop))])
                    else:
                        self.assertEqual(moves, [])

    def test_stop_during_the_print_start_mesh_ends_it_before_its_next_probe_touch(self):
        """A cancel from Fluidd or Valve Oil UI during print start's bed mesh waited for the mesh's last point, minutes
        on a large mesh, before CANCEL_PRINT ran (operator report, 2026-11-28). Moonraker's cancel calls Klipper's
        pause_resume/cancel, which ends the file print with virtual_sdcard's do_cancel and then runs CANCEL_PRINT once
        the command running ends. The mesh now ends before its next touch, the print is cancelled, not failed, and
        the error that ends the mesh doesn't run the failed-print cancel after CANCEL_PRINT. The endpoint's
        CANCEL_PRINT waits for the G-code lock ahead of virtual_sdcard's on_error_gcode, so it runs while the print
        loop is still active, between the error and on_error_gcode."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup())
                printer.set_filament_detected(True)
                homing = printer.lookup_object("homing")
                cancelled_at = {}

                def cancel(touch):
                    if touch == 3:
                        cancelled_at["trace"] = len(printer.trace)
                        printer.lookup_object("virtual_sdcard").do_cancel()
                homing.on_probing_move = cancel
                sd = printer.lookup_object("virtual_sdcard")
                on_error = sd.on_error_gcode

                class QueuedCancel:
                    def render(self, *args, **kwargs):
                        printer.gcode.run_script("CANCEL_PRINT")
                        return on_error.render(*args, **kwargs)
                sd.on_error_gcode = QueuedCancel()
                job = slicer.print_from_start("orca", printer_id, filaments=[slicer.Filament()] * 8, tool=0)
                printer.print_file(job.text)

                # The touch under way when the cancel came finishes; the next one is refused.
                self.assertEqual(homing.probing_moves, 3)
                # Klipper reports the error again at each macro it passes through.
                self.assertEqual(set(printer.responses.errors), {"!! Probing stopped because the print was cancelled"})
                self.assertEqual(printer.status("print_stats")["state"], "cancelled")
                # Valve Oil UI shows no stage of the cancelled start.
                self.assertEqual(printer.status("vo_start_stages")["stages"], [])
                self.assertFalse(any("Print error" in line for line in printer.responses.lines))
                names = [command.name.upper() for command in printer.trace[cancelled_at["trace"]:]]
                self.assertNotIn("VO_CANCEL_PRINT_ON_ERROR", names)
                self.assertIn("_VO_CANCEL_PARK", names)
                self.assertEqual(printer.status("extruder")["target"], 0.)
                self.assertEqual(printer.status("heater_bed")["target"], 0.)

                # The next print meshes every point.
                homing.on_probing_move = None
                sd.on_error_gcode = on_error
                printer.responses.lines.clear()
                touches = homing.probing_moves
                printer.print_file(job.text)
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertGreater(homing.probing_moves - touches, 3)

    def test_stop_while_a_cancelled_part_is_skipped_turns_the_heaters_off_and_parks(self):
        """Plus 5, 2026-12-30: a print was cancelled while Klipper skipped the rest of a cancelled part, and the nozzle
        stayed at 220°C and the bed at 60°C. With no moves for a while Klipper's idle_timeout leaves Printing, and
        pause_resume/cancel ends the file print before it runs CANCEL_PRINT, so QIDI's check in CANCEL_PRINT found no
        active print and stopped it."""
        lines = two_parts()
        lines.insert(lines.index("EXCLUDE_OBJECT_START NAME=part_1") + 20, "EXCLUDE_OBJECT NAME=part_1")
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                reactor, idle = printer.reactor, printer.lookup_object("idle_timeout")
                stopped = {}

                def cancel(eventtime):
                    stopped.update(moves=len(printer.toolhead.moves), trace=len(printer.trace),
                                   at=tuple(printer.toolhead.get_position()[:3]), idle=idle.state,
                                   printing=printer.status("virtual_sdcard")["is_active"])
                    printer.lookup_object("webhooks").call("pause_resume/cancel")
                run_script = printer.gcode.run_script

                # Klipper takes a few ms to read each line, and nothing else passes the time while it skips moves.
                def read_line(script):
                    run_script(script)
                    if "outer wall" in script and printer.status("exclude_object")["excluded_objects"] and not stopped:
                        reactor.pause(reactor.monotonic() + .02)
                        if idle.state != "Printing":
                            reactor.register_callback(cancel)
                            printer.gcode.run_script = run_script
                printer.gcode.run_script = read_line
                printer.start_print("\n".join(lines), nozzle=PRINT_TEMPERATURE, at=(150., 150., 2.))

                self.assertEqual((stopped["idle"], stopped["printing"]), ("Ready", True))
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "cancelled")
                self.assertEqual(printer.status("extruder")["target"], 0.)
                self.assertEqual(printer.status("heater_bed")["target"], 0.)
                self.assert_parked(printer, stopped, bed_to=LOWERED[printer.printer_id], chute=True)

    def test_a_cold_nozzle_and_a_new_print_keep_their_fan(self):
        """The cooldown is for a hot nozzle only, and must never turn the fan off during the next print or after the
        operator set it."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id, case="a cold nozzle"):
                printer = self.printer(printer_id)
                self.stop_while_printing(printer, nozzle=FAN_OFF_BELOW - 20.)
                checks.assert_no_errors(self, printer)
                self.assertNotIn("M106 S255", [command.line for command in printer.trace])
                self.assertEqual(printer.lookup_object("fan_generic cooling_fan").speed, 0.)

            with self.subTest(printer=printer_id, case="a new print during the cooldown"):
                printer = self.printer(printer_id)
                self.stop_while_printing(printer)
                fan = printer.lookup_object("fan_generic cooling_fan")
                printer.start_print("G1 X100 Y100 E1 F3000\nM106 S128\nM109 S220\nG1 X120 Y100 E1 F3000\nPAUSE",
                                    nozzle=PRINT_TEMPERATURE)
                printer.reactor.advance(printer.reactor.monotonic() + 300.)
                self.assertAlmostEqual(fan.speed, 128 / 255.)

            # Fluidd's and Valve Oil UI's fan sliders send SET_FAN_SPEED; the cooldown turned their speed off again.
            for command, speed in (("M107", 0.), ("M106 S100", 100 / 255.),
                                   ("SET_FAN_SPEED FAN=cooling_fan SPEED=0.3", .3)):
                with self.subTest(printer=printer_id, case=f"the operator sends {command}"):
                    printer = self.printer(printer_id)
                    self.stop_while_printing(printer)
                    fan = printer.lookup_object("fan_generic cooling_fan")
                    printer.command(command)
                    printer.reactor.advance(printer.reactor.monotonic() + 300.)
                    self.assertAlmostEqual(fan.speed, speed)

    def test_a_box_unload_during_the_cooldown_leaves_the_fan_off_once_cool(self):
        """vo_box_flow_recovery runs the part fan at full through a heated unload's chute wipe and puts it back after,
        with SET_FAN_SPEED. Any part fan SET_FAN_SPEED ends the cancel's cooldown now, so without exempting the Box's
        own fan changes, unloading after a cancel put the fan back to the cooldown's full speed with nothing left to
        turn it off."""
        for printer_id in self.box_unload_printers:
            for unload in ("UNLOAD_FILAMENT_CONTROL SLOT=0 COLD=0", "UNLOAD_FILAMENT_CONTROL SLOT=0"):
                with self.subTest(printer=printer_id, unload=unload):
                    printer = FlowPrinter(printer_id, box=BoxSetup(**LOADED))
                    self.stop_while_printing(printer)
                    printer.command(unload)
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.lookup_object("fan_generic cooling_fan").speed, 1.)
                    printer.reactor.advance(printer.reactor.monotonic() + 1200.)
                    self.assertLess(printer.status("extruder")["temperature"], FAN_OFF_BELOW)
                    self.assertEqual(printer.lookup_object("fan_generic cooling_fan").speed, 0.)


    def stop_in_a_home(self, printer, home, at, action):
        """Prints a file whose start runs `home`, and runs `action` in it just after Y's first touch, where Moonraker's
        cancel can break in. Returns the moves made after it."""
        stopped = {}
        report = printer.gcode.gcode_handlers["_VO_HOME_SHIFT_REPORT"]

        def stop(gcmd):
            report(gcmd)
            if not stopped:
                stopped["moves"] = len(printer.toolhead.moves)
                action(gcmd)
                # QIDI's cancel ends the script it breaks into.
                raise gcmd.error("stopped")
        printer.gcode.register_command("_VO_HOME_SHIFT_REPORT", None)
        printer.gcode.register_command("_VO_HOME_SHIFT_REPORT", stop)
        printer.start_print(home + "\nG1 X140 Y100 E1 F3000", nozzle=PRINT_TEMPERATURE, at=at)
        self.assertIn("moves", stopped)
        return printer.toolhead.moves[stopped["moves"]:]

    def assert_made_up_axes_home_next(self, printer):
        """The next move to the chute homes X and Y first, where it skipped an axis Klipper counted as homed."""
        for axis in "xy":
            self.assertNotIn(axis, printer.status("toolhead")["homed_axes"])
        since = len(printer.trace)
        printer.command("MOVE_TO_TRASH")
        homes = [command.line for command in printer.trace[since:] if command.name.upper() == "G28.6245197"]
        self.assertTrue(homes)
        self.assertTrue(checks.at_chute(printer, printer.toolhead.get_position()[:2]))

    def test_stop_while_a_home_has_not_found_the_axes_moves_nothing(self):
        """A full home first gives X, Y, and Z made-up positions, which Klipper counts as homed, and the Max 4's X/Y
        home gives X and Y them. A cancel between the Y and X homes parked from X150 on a Max 4 and ground both
        motors against the frame for 300 mm (issue #1080's klippy.log)."""
        for printer_id in FIRMWARE:
            for home in ("G28", "G28 X Y") if printer_id == "max4" else ("G28",):
                with self.subTest(printer=printer_id, home=home):
                    printer = self.printer(printer_id)
                    moves = self.stop_in_a_home(printer, home, (100., 100., 2.), lambda gcmd:
                                                printer.gcode.run_script_from_command("CANCEL_PRINT"))
                    self.assertEqual(printer.status("print_stats")["state"], "cancelled")
                    self.assertEqual(moves, [])
                    self.assert_made_up_axes_home_next(printer)

    def test_a_print_error_while_a_home_has_not_found_the_axes_moves_nothing(self):
        """The error cancel's bed drop waits for a full home to find the axes, as the cancel's park does."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                moves = self.stop_in_a_home(printer, "G28", (100., 100., 2.), lambda gcmd: None)
                self.assertEqual(moves, [])
                self.assert_made_up_axes_home_next(printer)

    def test_a_finished_home_lets_the_cancel_park_again(self):
        """After a stopped home, the next one finds the axes, so a cancel parks as usual, also on the Max 4 after an
        X/Y home that leaves Z not homed."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                printer.command("_VO_PREP_XY_HOME SET_Z=1 MOVE_Z=5")
                printer.command("G28")
                stopped = self.stop_while_printing(printer)
                checks.assert_no_errors(self, printer)
                self.assert_parked(printer, stopped, bed_to=LOWERED[printer.printer_id], chute=True)
            with self.subTest(printer=printer_id, home="X and Y, Z not homed"):
                printer = self.printer(printer_id)
                printer.command("M84")
                printer.command("G28 X Y")
                self.assertEqual(printer.status("toolhead")["homed_axes"], "xy")
                stopped = self.stop_while_printing(printer, homed=set("xy"))
                checks.assert_no_errors(self, printer)
                self.assert_parked(printer, stopped, bed_to=None, chute=True)


class Q2CancelTests(CancelTests):
    """The Q2's cancel goes into its waste chute as every printer's does, diagonally to the chute's entrance in front
    of the bed's rear edge and then in. The chute sits in a pocket behind the bed that the toolhead may enter and
    leave only straight along Y."""

    error_printers = ("q2",)
    box_unload_printers = ("q2",)
    height_printers = ("q2",)

    def single_axis(self, moves):
        """No move changes Z with X or Y, and none crosses the bed's rear edge at Y270 except straight along Y."""
        for move in moves:
            where = f"{move.start[:3]} -> {move.end[:3]} ({' > '.join(move.stack)})"
            if move.start[2] != move.end[2]:
                self.assertEqual(move.start[:2], move.end[:2], where)
            if (move.start[1] > 270.) != (move.end[1] > 270.):
                self.assertEqual(move.start[0], move.end[0], where)

    def cancel_moves(self, printer, stopped):
        return [tuple(move.end[:3]) for move in printer.toolhead.moves[stopped["moves"]:]]

    def test_stop_drops_the_bed_then_goes_to_the_chute_one_axis_at_a_time(self):
        printer = self.printer("q2")
        stopped = self.stop_while_printing(printer)
        checks.assert_no_errors(self, printer)
        self.assertEqual(printer.status("print_stats")["state"], "cancelled")
        self.assert_parked(printer, stopped, bed_to=LOWERED[printer.printer_id], chute=True)
        self.assertEqual(self.cancel_moves(printer, stopped),
                         [(120., 100., 22.), (85., 260., 22.), (85., 287.5, 22.), (85., 287.5, 142.5)])
        self.single_axis(printer.toolhead.moves[stopped["moves"]:])
        lines = [command.line for command in printer.trace[stopped["trace"]:]]
        first_park = next(i for i, line in enumerate(lines) if line.startswith("G1 Z"))
        self.assertLess(lines.index("M104 S0"), first_park)
        self.assertEqual(printer.status("extruder")["target"], 0.)
        # QIDI's Q2 PRINT_END turns the part fan off with M106 P0 S0, which the cancel's hold leaves on.
        self.assertEqual(printer.lookup_object("fan_generic cooling_fan").speed, 1.)

    def test_stop_behind_the_bed_leaves_straight_forward(self):
        stop_behind = "\n".join(["G1 X120 Y280 F3000", "G1 X130 Y280 E1 F3000", "_TEST_STOP", "G1 X140 Y280 E1"])
        printer = self.printer("q2")
        stopped = self.register_stop(printer)
        printer.start_print(stop_behind, nozzle=PRINT_TEMPERATURE, at=(150., 150., 2.))
        checks.assert_no_errors(self, printer)
        self.assert_parked(printer, stopped, bed_to=LOWERED[printer.printer_id], chute=True)
        self.assertEqual(self.cancel_moves(printer, stopped),
                         [(130., 280., 22.), (130., 270., 22.), (85., 260., 22.), (85., 287.5, 22.), (85., 287.5, 142.5)])
        self.single_axis(printer.toolhead.moves[stopped["moves"]:])

    def test_stop_never_homes_and_moves_only_homed_axes(self):
        cases = {"x and y not homed": ("z", False), "nothing homed": ("", False), "z not homed": ("xy", True)}
        for case, (homed, chute) in cases.items():
            with self.subTest(case=case):
                printer = self.printer("q2")
                stopped = self.stop_while_printing(printer, homed=set(homed))
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "cancelled")
                bed_to = LOWERED[printer.printer_id] if "z" in homed else None
                self.assert_parked(printer, stopped, bed_to=bed_to, chute=chute)
                self.single_axis(printer.toolhead.moves[stopped["moves"]:])

    def test_stop_while_paused_goes_to_the_chute(self):
        printer = self.printer("q2")
        printer.start_print("G1 X100 Y100 E1 F3000\nPAUSE\nG1 X120 Y100 E1 F3000", nozzle=PRINT_TEMPERATURE)
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        moves = len(printer.toolhead.moves)
        printer.command("CANCEL_PRINT")
        checks.assert_no_errors(self, printer)
        self.assertEqual(printer.status("print_stats")["state"], "cancelled")
        self.assertFalse(printer.status("pause_resume")["is_paused"])
        checks.assert_rear_moves_around_the_chute(self, printer)
        self.assertTrue(checks.at_chute(printer, printer.toolhead.get_position()[:2]))
        self.single_axis(printer.toolhead.moves[moves:])


if __name__ == "__main__":
    unittest.main()
