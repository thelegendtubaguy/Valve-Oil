"""Resuming a print after a power loss (QIDI's SDCARD_POWER_OFF_CONTINUES_PINT_FILE, which the touchscreen sends with
the state Moonraker saved) through QIDI's own virtual_sdcard code, with parts cancelled before the power went off."""
from __future__ import annotations

import base64
import itertools
import json
import types
import unittest

from installer.tests.gcode_flow import checks, slicer
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup

WALL_LINES = 400


def two_parts():
    """A layer of two parts, the first long enough that a restart 4 KiB back still lands inside it."""
    lines = ["EXCLUDE_OBJECT_DEFINE NAME=part_1 CENTER=45,80 POLYGON=[[40,70],[50,70],[50,90],[40,90]]",
             "EXCLUDE_OBJECT_DEFINE NAME=part_2 CENTER=125,80 POLYGON=[[120,70],[130,70],[130,90],[120,90]]",
             "G90", "M83", "EXCLUDE_OBJECT_START NAME=part_1"]
    lines += ["G1 X%.1f Y%.1f E0.05 F3000 ; outer wall" % (40 + i % 10, 70 + i % 20) for i in range(WALL_LINES)]
    lines += ["EXCLUDE_OBJECT_END NAME=part_1", "EXCLUDE_OBJECT_START NAME=part_2"]
    lines += ["G1 X%.1f Y%.1f E0.05 F3000 ; outer wall" % (120 + i % 10, 70 + i % 20) for i in range(20)]
    lines += ["EXCLUDE_OBJECT_END NAME=part_2"]
    return lines


def saved_state(file_position, cancelled, **extra):
    """What QIDI's Moonraker saves for a power-loss resume (its components/database.py and virtual_sdcard.py, Max 4
    01.01.06.05 and 01.01.07.01, Plus 5 and Smart 5 01.01.02.01): positions, temperatures, the file position, every
    defined part and the cancelled ones, but not the part being printed. With more than 64 parts it saves neither
    list."""
    params = {"gcode_position": [45, 80, 2.0, 0], "base_position": [0, 0, 0, 0], "homing_position": [0, 0, 0, 0],
              "all_objects": [{"name": "PART_1"}, {"name": "PART_2"}], "exclude_objects": cancelled,
              "extruder_target": 220, "heater_bed_target": 60, "file_position": file_position,
              "absolute_coord": True, "absolute_extrude": False, "speed_factor": 1 / 60., "extrude_factor": 1.}
    params.update(extra)
    return base64.b64encode(json.dumps({"params": params}).encode()).decode()


class PowerLossResumeTests(checks.FlowTestCase):
    def test_a_cancelled_part_stays_skipped_after_a_power_loss_resume(self):
        """Issue #366: QIDI's resume cancels the saved cancelled parts again but restarts the file 4096 bytes before
        where the power went off, without the label of the part it restarts inside, so Klipper counted the print as
        outside every part and a cancelled part printed again, in the air, until its end. Valve Oil starts that
        part again once QIDI has put the toolhead back."""
        lines = two_parts()
        lost_at = sum(len(line) + 1 for line in lines[:5 + WALL_LINES - 20])
        # The Q2's QIDI virtual_sdcard resumes with the same code (01.01.03.04).
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup())
                (printer.root / ".cache/job.gcode").write_text("\n".join(lines), encoding="utf-8")
                printer.job_lines = lines
                printer.toolhead.moves.clear()
                printer.command("SDCARD_POWER_OFF_CONTINUES_PINT_FILE STATE=%s" % (saved_state(lost_at, ["PART_1"]),))

                # The restart lands partway through a line, whose rest Klipper doesn't know as a command.
                text = "\n".join(lines)
                restart = text[lost_at - 4096:].split("\n")[0]
                printer.unknown_commands = [c for c in printer.unknown_commands if c != restart]
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                printed = [m for m in printer.toolhead.moves if m.extrude > 0 and m.xy_moved]
                self.assertEqual([m.end[:2] for m in printed if m.end[0] < 90], [])
                self.assertEqual(sum(1 for m in printed if m.end[0] > 90), 20)

    def test_the_homes_log_reads_right_across_a_resume(self):
        """QIDI's own virtual_sdcard says whether a print starts or resumes from its saved state. The resume sets
        Klipper's position to the record's and counts every axis homed, so its home, after an earlier one in the same
        Klipper, gave how far the record was from the toolhead as how far the toolhead was off, 347 mm on a Max 4."""
        lines = two_parts()
        lost_at = sum(len(line) + 1 for line in lines[:5 + WALL_LINES - 20])
        for printer_id, motors_off in itertools.product((*FIRMWARE, "q2"), (True, False)):
            with self.subTest(printer=printer_id, motors_off=motors_off):
                printer = FlowPrinter(printer_id, box=BoxSetup())
                printer.print_file("G28 X Y\n" + ("M84\n" if motors_off else ""))
                (printer.root / ".cache/job.gcode").write_text("\n".join(lines), encoding="utf-8")
                printer.job_lines = lines
                printer.command("SDCARD_POWER_OFF_CONTINUES_PINT_FILE STATE=%s" % (saved_state(lost_at, []),))
                log = checks.homes_log(printer)
                self.assertRegex(log[0], r"^Klipper ready \d+ s after the printer started: stepper_x 0\.\d+ mm a step")
                marks = [line for line in log if line.startswith(("print ", "before homing"))]
                self.assertEqual([line.split(":")[0] for line in marks],
                                 ["print starts", "before homing", "print resumes from its saved state",
                                  "before homing"])
                # The record's X45 Y80 stands apart from the offset, and the motors lost nothing.
                resumed = [line for line in log[log.index("print resumes from its saved state"):]
                           if " home found " in line or "no earlier" in line]
                self.assertEqual({line[0] for line in resumed}, {"X", "Y"})
                between = r", with the motors off in between" if motors_off else ""
                for line in resumed:
                    self.assertRegex(line, r"^([XY]) home found the toolhead at \1=-?[\d.]+, [+-]0\.00\d mm off from where "
                                           r"the steps since the last \1 home put it%s\. Klipper's position was set "
                                           r"since then and had (X=45\.000|Y=80\.000)$" % between)

    def test_a_power_loss_inside_a_filament_change_in_a_cancelled_part_finishes_the_change(self):
        """Power lost during a filament change that runs inside a cancelled part (OrcaSlicer writes the change inside
        the label of the part printed before it): QIDI's resume restarts 4 KiB back, inside that part. The change has
        to run again at the chute, with its moves let through the cancelled part, while the part's own moves stay
        dropped and the next part prints (Max 4, 26.11.20.1, 2026-11-22: after a power cut and resume the cancelled
        part printed again). A change longer than that, as custom change G-code can be, restarts after its move to
        the chute, so the resume has to take the toolhead there before the flush (review, 2026-11-24: about 160 mm
        purged where QIDI put the toolhead back)."""
        filaments = [slicer.Filament(temperature=220), slicer.Filament(temperature=230, range_high=250)]
        for printer_id, slicer_name, long_change in itertools.product(FIRMWARE, slicer.PACKS, (False, True)):
            with self.subTest(printer=printer_id, slicer=slicer_name, long_change=long_change):
                change = slicer.expand(slicer.pack_file(slicer_name, printer_id, "change_filament.gcode"),
                                       slicer.change_filament_context(filaments, 0, 1, slicer.Layer())).splitlines()
                if long_change:
                    flush = change.index("; FLUSH_START")
                    change[flush:flush] = ["; custom change G-code %03d " % (i,) + "." * 40 for i in range(80)]
                lines = two_parts()
                end_1 = lines.index("EXCLUDE_OBJECT_END NAME=part_1")
                lines[end_1:end_1] = change
                # Power goes off at the change's first flush, after the tool change.
                lost_at = sum(len(line) + 1 for line in lines[:lines.index("; FLUSH_START")])
                printer = FlowPrinter(printer_id, box=BoxSetup())
                (printer.root / ".cache/job.gcode").write_text("\n".join(lines), encoding="utf-8")
                printer.job_lines = lines
                printer.toolhead.moves.clear()
                printer.command("SDCARD_POWER_OFF_CONTINUES_PINT_FILE STATE=%s"
                                % (saved_state(lost_at, ["PART_1"]),))

                restart = "\n".join(lines)[lost_at - 4096:].split("\n")[0].strip()
                printer.unknown_commands = [c for c in printer.unknown_commands if c != restart]
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                part_2 = next(i for i, m in enumerate(printer.toolhead.moves) if m.end[0] > 90 and m.extrude > 0
                              and not checks.at_chute(printer, m.end[:2]))
                checks.assert_purges_only_at_the_chute(self, printer, 0, part_2)
                checks.assert_rear_moves_around_the_chute(self, printer)
                purged = sum(out for move, out in list(checks.pushed_out(printer.toolhead.moves))[:part_2])
                self.assertGreater(purged, 0.)
                printed = [m for m in printer.toolhead.moves[part_2:] if m.extrude > 0 and m.xy_moved]
                self.assertEqual(len(printed), 20)
                self.assertTrue(all(120 <= m.end[0] <= 130 and 70 <= m.end[1] <= 90 for m in printed))


    def resumed_height(self, printer_id, **extra):
        """Resume a print of one part at Z 2.0 with Z offset 0.09 and the extras in its record, the head physically
        where `vo_toolhead_position` says, or at the record's Z with none. Returns the moves' Z changes before X and
        Y were homed and the physical Z of the first printed move."""
        lines = two_parts()
        lost_at = sum(len(line) + 1 for line in lines[:5 + 100])
        printer = FlowPrinter(printer_id, box=BoxSetup())
        (printer.root / ".cache/job.gcode").write_text("\n".join(lines), encoding="utf-8")
        printer.job_lines = lines
        printer.toolhead.moves.clear()
        state = json.loads(base64.b64decode(saved_state(lost_at, [], **extra)))["params"]
        state.update(homing_position=[0, 0, 0.09, 0], base_position=[0, 0, 0.09, 0])
        printer.command("SDCARD_POWER_OFF_CONTINUES_PINT_FILE STATE=%s"
                        % (base64.b64encode(json.dumps({"params": state}).encode()).decode(),))
        restart = "\n".join(lines)[lost_at - 4096:].split("\n")[0]
        printer.unknown_commands = [c for c in printer.unknown_commands if c != restart]
        checks.assert_no_errors(self, printer)
        moves = printer.toolhead.moves
        try:
            physical_start = json.loads(extra["vo_toolhead_position"])[2]
        except (KeyError, ValueError):
            physical_start = 2.0
        set_at = moves[0].start[2]
        first = next(m for m in moves if m.extrude > 0 and m.xy_moved)
        return moves[0], physical_start + first.end[2] - set_at

    def test_a_print_resumed_after_a_pause_carries_on_at_its_height(self):
        """2026-12-11 Max 4: Klipper stopped during a runout pause, whose raise of 5 mm nothing recorded, and QIDI's
        resume took the raised head to be at the print's height: the print carried on 5.12 mm up, in the air. With
        the toolhead's position in the record the resume starts from it, never lowers the head before X and Y are
        homed, and comes down to the print's height."""
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer=printer_id):
                lift, height = self.resumed_height(printer_id, vo_toolhead_position="[45.0,80.0,7.09,0.0]")
                self.assertGreaterEqual(lift.end[2], lift.start[2])
                self.assertAlmostEqual(height, 2.09, places=3)

    def test_a_print_stopped_while_printing_resumes_at_its_height(self):
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                _, height = self.resumed_height(printer_id, vo_toolhead_position="[45.0,80.0,2.09,0.0]")
                self.assertAlmostEqual(height, 2.09, places=3)

    def resume(self, printer_id, lines, state, *, at=None, command=None):
        """Resume `lines` from `state` as QIDI's Moonraker sends it, with `command` sent from the console `at` seconds
        in. Returns the console's errors."""
        printer = FlowPrinter(printer_id, box=BoxSetup())
        (printer.root / ".cache/job.gcode").write_text("\n".join(lines), encoding="utf-8")
        printer.job_lines = lines
        printer.toolhead.moves.clear()
        printer.trace.clear()
        errors = []
        if command is not None:
            def send(eventtime):
                try:
                    printer.lookup_object("gcode").run_script(command)
                except printer.command_error as error:
                    errors.append(str(error))
                return printer.reactor.NEVER
            printer.reactor.register_timer(send, printer.reactor.monotonic() + at)
        printer.command("SDCARD_POWER_OFF_CONTINUES_PINT_FILE STATE=%s" % (state,))
        return printer, errors

    def test_a_command_sent_during_the_restore_waits_for_it(self):
        """The ordering check, max4/power_loss_resume/no_box/C.0.1/command:G28: QIDI's restore ran without the G-code
        lock, so the operator's G28 sent while it homed X and Y failed it with "Macro G28 called recursively", and
        QIDI's error path left the nozzle at 220. Sent at any time during the restore, a command now waits for it, as
        it waits between a print's lines, and the print carries on."""
        lines = two_parts()
        lost_at = sum(len(line) + 1 for line in lines[:5 + 100])
        restart = "\n".join(lines)[lost_at - 4096:].split("\n")[0]
        for printer_id, (command, at) in itertools.product(
                (*FIRMWARE, "q2"), (("G28", .5), ("G28", 2.), ("G28", 30.), ("PARK", 2.), ("M400", 30.))):
            if printer_id == "q2" and command == "PARK":
                continue  # the Q2's QIDI macros have no PARK
            with self.subTest(printer=printer_id, command=command, at=at):
                sent = command + " ; from the console"
                printer, errors = self.resume(printer_id, lines, saved_state(lost_at, []), at=at, command=sent)
                printer.unknown_commands = [c for c in printer.unknown_commands if c != restart]
                self.assertEqual(errors, [])
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                trace = [c.line for c in printer.trace]
                # QIDI's restore ends by setting the extrusion mode, the extruder, and the coordinates, and waiting
                # for its moves.
                restored = next(i for i in range(len(trace)) if trace[i:i + 4] == ["M83", "G92 E0", "G90", "M400"])
                self.assertGreater(trace.index(sent), restored + 3)

    def test_a_pause_or_cancel_waiting_for_the_print_gets_the_restore(self):
        """PAUSE and CANCEL_PRINT hold the G-code lock and wait for the print loop to stop. One sent as the resume
        starts, which has the lock first, would wait for the restore while the restore waited for the lock. The
        restore then runs without the lock, as QIDI's does, and the pause or cancel ends the print as usual."""
        lines = two_parts()
        lost_at = sum(len(line) + 1 for line in lines[:5 + 100])
        for printer_id, command in itertools.product((*FIRMWARE, "q2"), ("PAUSE", "CANCEL_PRINT")):
            with self.subTest(printer=printer_id, command=command):
                printer, errors = self.resume(printer_id, lines, saved_state(lost_at, []), at=0., command=command)
                self.assertEqual(errors, [])
                self.assertEqual(printer.status("print_stats")["state"],
                                 "paused" if command == "PAUSE" else "cancelled")
                trace = [c.line for c in printer.trace]
                restored = next(i for i in range(len(trace)) if trace[i:i + 4] == ["M83", "G92 E0", "G90", "M400"])
                self.assertLess(trace.index(command), restored)
                self.assertEqual(printer.lookup_object("virtual_sdcard").recorder.lines, [])

    def test_a_failed_restore_turns_the_heaters_off(self):
        """QIDI's restore error path skips on_error_gcode, so a restore that failed after it set the heaters, here on
        a move outside the bed, left the nozzle at 220 and the bed at 60 with the print stopped. It now ends as a print
        line that fails does."""
        self.expect_errors("Move out of range", "the restore's move outside the bed, which this test makes fail")
        lines = two_parts()
        lost_at = sum(len(line) + 1 for line in lines[:5 + 100])
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer=printer_id):
                printer, _ = self.resume(printer_id, lines, saved_state(lost_at, [], gcode_position=[9999, 80, 2., 0]))
                self.assertIn(printer.status("print_stats")["state"], ("cancelled", "error"))
                heaters = printer.lookup_object("heaters")
                for name in ("extruder", "heater_bed"):
                    self.assertEqual(heaters.lookup_heater(name).target_temp, 0., name)
                sdcard = printer.lookup_object("virtual_sdcard")
                self.assertFalse(sdcard.is_active())
                self.assertEqual(sdcard.recorder.lines, [])

    def start_and_first_layer(self, slicer_name, printer_id):
        """A whole print as the slicer writes it: the pack's start G-code, its layer-change G-code before the first
        layer, and the first layer's moves. Returns the lines and the index of the layer-change line."""
        job = slicer.print_from_start(slicer_name, printer_id, filaments=[slicer.Filament()], tool=0)
        lines = job.text.split("\n")
        layer = slicer.layer_change(slicer_name, printer_id, 0)
        lines[job.change_lines:job.change_lines] = layer
        at = job.change_lines + next(i for i, line in enumerate(layer) if line.startswith("SET_PRINT_STATS_INFO"))
        lines[-1:-1] = ["G1 X%.1f Y%.1f E0.05 F3000" % (150 + i % 10, 150 + i % 10) for i in range(40)]
        return lines, at

    def test_the_start_g_code_doesnt_run_again_over_the_first_layer(self):
        """The ordering check (S2.8, S2.9): a record early in the first layer put QIDI's restart, 4 KiB back, inside the
        start G-code, which homed, probed, and primed again over the part and moved the print's Z. The restart is now
        no earlier than the first layer's layer-change line. A record still inside the start G-code restarts as
        QIDI's, which runs the start G-code again as a print start does."""
        for printer_id, slicer_name in itertools.product((*FIRMWARE, "q2"), slicer.PACKS):
            with self.subTest(printer=printer_id, slicer=slicer_name):
                lines, layer = self.start_and_first_layer(slicer_name, printer_id)
                offsets = list(itertools.accumulate((len(line.encode()) + 1 for line in lines), initial=0))
                self.assertLess(offsets[-1] - 4096, offsets[layer])
                # Recorded partway through the first layer.
                state = saved_state(offsets[len(lines) - 11], [], gcode_position=[160., 160., .2, 0.])
                printer, _ = self.resume(printer_id, lines, state)
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                sent = [position for position, _ in printer.lookup_object("virtual_sdcard").recorder.lines]
                self.assertEqual(sent[0], offsets[layer])
                trace = [c.name for c in printer.trace]
                # From the first line of the file the print sent, after QIDI's restore.
                trace = trace[trace.index("SET_PRINT_STATS_INFO"):]
                for command in ("OPTIMIZED_PRINT_START_HOME", "OPTIMIZED_START_PRINT_FILAMENT_PREP", "G28",
                                "Z_TILT_ADJUST", "BED_MESH_CALIBRATE", "_VO_PRIME_LINE_DRAW"):
                    self.assertNotIn(command, trace)

    def resumed_where_it_stopped(self, printer_id, lines, recorded, line_left, **extra):
        """Resume from a record of where the nozzle was. Returns the printer, and what Klipper's toolhead got to do
        before the file goes on (installer/tests/klipper/test_print_file_pause.py runs it)."""
        printer = FlowPrinter(printer_id, box=BoxSetup())
        (printer.root / ".cache/job.gcode").write_text("\n".join(lines), encoding="utf-8")
        printer.job_lines = lines
        printer.toolhead.moves.clear()
        left = []
        printer.toolhead.print_hold = types.SimpleNamespace(
            in_print=True, set_points_left=lambda position, points: left.append((position, points)))
        printer.command("SDCARD_POWER_OFF_CONTINUES_PINT_FILE STATE=%s"
                        % (saved_state(recorded, [], vo_line_left=line_left, **extra),))
        return printer, left

    def test_the_file_goes_on_from_where_the_nozzle_was(self):
        """Klipper reads a print seconds ahead of the nozzle. QIDI's record is what it had read, and its resume goes
        back 4 KiB from there, which on a dense print is a fraction of a second, and on a sparse one a hundred lines
        printed twice. A record of where the nozzle was goes on from that byte, with the rest of the line before
        it."""
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer=printer_id):
                lines, layer = self.start_and_first_layer("orca", printer_id)
                lines[-1:-1] = ["G1 X%.1f Y%.1f E0.05 F3000" % (150 + i % 10, 150 + i % 10) for i in range(300)]
                offsets = list(itertools.accumulate((len(line.encode()) + 1 for line in lines), initial=0))
                recorded = offsets[len(lines) - 11]
                printer, left = self.resumed_where_it_stopped(
                    printer_id, lines, recorded, "[[155.0,155.0,0.2,0.03]]", gcode_position=[154., 154., .2, 0.])
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(left, [(recorded, [[155., 155., .2, .03]])])
                sent = [position for position, _ in printer.lookup_object("virtual_sdcard").recorder.lines]
                self.assertEqual(sent[0], recorded)

    def test_the_print_goes_on_with_its_height_speed_and_pressure_advance(self):
        """2027-01-02 Plus 5: a ring resumed after a power cut printed 0.03 mm lower from there on, at 100 % speed where
        it had been set to 10 %. M1006 in the start G-code raises the print with G92, which only the recorded base
        position has, QIDI's restore doesn't use it, and the X/Y home sends M220 S100. Pressure advance and
        acceleration a file sets only once were the config's and the home's from there on."""
        for printer_id, shift in itertools.product((*FIRMWARE, "q2"), (0., .03)):
            with self.subTest(printer=printer_id, shift=shift):
                lines, layer = self.start_and_first_layer("orca", printer_id)
                lines[layer:layer] = ["SET_PRESSURE_ADVANCE ADVANCE=0.0613 ; the filament's",
                                      "SET_VELOCITY_LIMIT ACCEL=4321 ACCEL_TO_DECEL=2160", ";" + "x" * 70000]
                lines[-1:-1] = ["G1 X%.1f Y%.1f E0.05 F3000" % (150 + i % 10, 150 + i % 10) for i in range(300)]
                offsets = list(itertools.accumulate((len(line.encode()) + 1 for line in lines), initial=0))
                printer, _ = self.resumed_where_it_stopped(
                    printer_id, lines, offsets[len(lines) - 11], "[]", gcode_position=[154., 154., .2, 0.],
                    homing_position=[0, 0, .02, 0], base_position=[0, 0, .02 + shift, 7.], speed_factor=.5 / 60., speed=25.)
                checks.assert_no_errors(self, printer)
                printed = [m for m in printer.toolhead.moves if m.extrude > 0 and m.xy_moved][-5:]
                for move in printed:
                    self.assertAlmostEqual(move.end[2], .22 + shift, places=6)
                    self.assertAlmostEqual(move.speed, 25.)
                sent = [command.line for command in printer.trace]
                last = [next(line for line in reversed(sent) if line.startswith(name)) for name in
                        ("SET_PRESSURE_ADVANCE", "SET_VELOCITY_LIMIT")]
                self.assertEqual(last, ["SET_PRESSURE_ADVANCE ADVANCE=0.0613",
                                        "SET_VELOCITY_LIMIT ACCEL=4321 ACCEL_TO_DECEL=2160"])

    def test_a_place_in_the_start_g_code_or_one_that_cant_be_read_restarts_as_qidis(self):
        for printer_id, line_left in itertools.product(FIRMWARE, ("[]", "nonsense", "[[1,2]]", "[[NaN,0,0,0]]")):
            with self.subTest(printer=printer_id, line_left=line_left):
                lines, layer = self.start_and_first_layer("orca", printer_id)
                lines[-1:-1] = ["G1 X%.1f Y%.1f E0.05 F3000" % (150 + i % 10, 150 + i % 10) for i in range(300)]
                offsets = list(itertools.accumulate((len(line.encode()) + 1 for line in lines), initial=0))
                recorded = offsets[layer - 2] if line_left == "[]" else offsets[len(lines) - 11]
                if line_left != "[]":
                    self.expect_errors("can't tell where the nozzle was", "the record this test damages")
                printer, left = self.resumed_where_it_stopped(printer_id, lines, recorded, line_left,
                                                              gcode_position=[150., 150., 1., 0])
                self.assertEqual(left, [])
                sent = [position for position, _ in printer.lookup_object("virtual_sdcard").recorder.lines]
                self.assertEqual(sent[0], max(recorded - 4096, 0))

    def test_a_filament_change_isnt_a_place_to_go_on_from(self):
        """A resume starts a filament change over from before it, so the record stays there until the change ends."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup())
                hold = printer.toolhead.print_hold = types.SimpleNamespace(in_print=True)
                recovery = printer.lookup_object("vo_box_flow_recovery")
                recovery.start_filament_change()
                self.assertFalse(hold.in_print)
                recovery.end_filament_change()
                self.assertTrue(hold.in_print)

    def test_a_record_inside_the_start_g_code_restarts_as_qidis(self):
        """Recorded before the first layer's layer-change line, or in a file without one, the restart is QIDI's, 4 KiB
        before the record."""
        for printer_id, without_layer_line in itertools.product((*FIRMWARE, "q2"), (False, True)):
            with self.subTest(printer=printer_id, without_layer_line=without_layer_line):
                lines, layer = self.start_and_first_layer("orca", printer_id)
                if without_layer_line:
                    del lines[layer]
                offsets = list(itertools.accumulate((len(line.encode()) + 1 for line in lines), initial=0))
                recorded = offsets[layer - 2] if not without_layer_line else offsets[len(lines) - 11]
                # The part the file defines, as exclude_object lists it.
                part = {"name": "PART_1", "center": [150., 150.],
                        "polygon": [[140., 140.], [160., 140.], [160., 160.], [140., 160.]]}
                printer, _ = self.resume(printer_id, lines, saved_state(recorded, [], gcode_position=[150., 150., 1., 0],
                                                                        all_objects=[part]))
                sent = [position for position, _ in printer.lookup_object("virtual_sdcard").recorder.lines]
                self.assertEqual(sent[0], max(recorded - 4096, 0))

    def test_a_record_without_a_usable_toolhead_position_resumes_as_qidis(self):
        for printer_id, extra in itertools.product(FIRMWARE, ({}, {"vo_toolhead_position": "[45.0,80.0,9999.0,0]"},
                                                              {"vo_toolhead_position": "nonsense"})):
            with self.subTest(printer=printer_id, extra=extra):
                lift, _ = self.resumed_height(printer_id, **extra)
                # QIDI's script: Klipper takes the head to be at the record's G-code Z and lifts 5 mm.
                self.assertEqual((lift.start[2], lift.end[2]), (2.0, 7.0))


if __name__ == "__main__":
    unittest.main()
