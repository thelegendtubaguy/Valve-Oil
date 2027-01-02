"""Real Klipper command admission versus the installer's OS lock, without hardware."""
import json
import types
import unittest
from unittest import mock

from installer.runtime import safety
from installer.runtime.errors import ActivePrintError, LockAcquisitionError, PrinterStateError
from installer.runtime.locking import acquire, acquire_shared
from installer.tests.gcode_flow import checks, hardware, slicer
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup
from installer.tests.gcode_flow.test_operator_moves import operator
from installer.tests.helpers import MOONRAKER_QUERY_URL, moonraker_urlopen
from installer.tests.klipper_fakes import load_extra


def tangle(printer):
    """The Box's eighth push in a row that leaves the buffer asking."""
    feed = printer.lookup_object("vo_box_motion").feed
    for _ in range(8):
        feed._happened("pushed", box=0, asks=True)


class PrintGuardTests(checks.FlowTestCase):
    def printer(self, printer_id="max4"):
        return FlowPrinter(printer_id, box=BoxSetup())

    def test_installer_run_refuses_every_print_and_drying_start_on_every_printer(self):
        """Slicer and API starts, the touchscreen's M24, QIDI's power-loss resume and Box drying."""
        module = load_extra("print_guard")
        for printer_id in FIRMWARE:
            printer = self.printer(printer_id)
            for command in module.COMMANDS:
                if command not in printer.gcode.ready_gcode_handlers:
                    continue  # not every printer's firmware has QIDI's recovery or ENABLE_BOX_DRY
                with self.subTest(printer=printer_id, command=command):
                    with acquire(printer.root / module.INSTALLER_LOCK), \
                            self.assertRaisesRegex(printer.command_error, "installer is running"):
                        printer.run(command)
                    self.assertFalse(printer.status("virtual_sdcard")["is_active"])
                    self.assertEqual(printer.status("extruder")["target"], 0.)
            # Once the installer run ends, prints start again.
            printer.print_file("M118 MSG=print_admission_pass\n")
            self.assertEqual(printer.status("print_stats")["state"], "complete")

    def test_probe_offset_reset_holds_print_starts_until_acknowledged(self):
        """A probe offset the installer reset moves the nozzle, so no print starts on it before the operator has seen
        that. Box drying doesn't depend on it and still starts."""
        module = load_extra("print_guard")
        notice_file = load_extra("probe_offset_notice").NOTICE_FILE
        printer = self.printer()
        notice = printer.lookup_object("vo_probe_offset_notice")
        record = {"schema_version": 1, "reset": True, "from": -0.12, "to": -0.05, "acknowledged": False}
        (printer.root / notice_file).write_text(json.dumps(record))
        notice.record = notice._read()
        self.assertEqual(notice.get_status(), {"pending": True, "from": -0.12, "to": -0.05, "adjust": 0.07})
        self.assertTrue(any(w["id"] == "probe_offset_reset" for w in printer.status("vo_printer_warnings")["warnings"]))
        for command in module.PRINT_COMMANDS:
            if command not in printer.gcode.ready_gcode_handlers:
                continue
            with self.subTest(command=command), self.assertRaisesRegex(printer.command_error, "VO_PROBE_OFFSET_ACKNOWLEDGE"):
                printer.run(command)
            self.assertFalse(printer.status("virtual_sdcard")["is_active"])
        printer.run("VO_PROBE_OFFSET_ACKNOWLEDGE")
        self.assertFalse(printer.status("vo_probe_offset_notice")["pending"])
        self.assertTrue(json.loads((printer.root / notice_file).read_text())["acknowledged"])
        self.assertFalse(any(w["id"] == "probe_offset_reset" for w in printer.status("vo_printer_warnings")["warnings"]))
        printer.print_file("M118 MSG=acknowledged_pass\n")
        self.assertEqual(printer.status("print_stats")["state"], "complete")

    def test_power_loss_resume_waits_for_filament_at_the_toolhead(self):
        """QIDI's power-loss resume heats, homes X and Y, and prints at once. A print paused for a runout when the power
        went off, or when Klipper stopped (Max 4, 2026-12-11), has no filament at the toolhead, so the resume is refused
        until there is."""
        module = load_extra("print_guard")
        for printer_id in FIRMWARE:
            printer = self.printer(printer_id)
            if module.RESUME_COMMAND not in printer.gcode.ready_gcode_handlers:
                continue
            with self.subTest(printer=printer_id):
                printer.set_filament_detected(False)
                with self.assertRaisesRegex(printer.command_error, "Load filament before resuming"):
                    printer.run(module.RESUME_COMMAND)
                self.assertFalse(printer.status("virtual_sdcard")["is_active"])
                self.assertEqual(printer.status("extruder")["target"], 0.)
                # With filament loaded the resume gets past the guard to QIDI's code, which needs its saved state.
                printer.set_filament_detected(True)
                with self.assertRaises(printer.command_error) as refused:
                    printer.run(module.RESUME_COMMAND)
                self.assertNotIn("Load filament", str(refused.exception))

    def test_paused_print_resumes_while_the_installer_lock_is_held(self):
        for printer_id in (*FIRMWARE, "q2"):
            for command in ("RESUME", "M24"):
                with self.subTest(printer=printer_id, command=command):
                    printer = self.printer(printer_id)
                    printer.start_print(slicer.print_with_pause("orca", printer_id).text, nozzle=220.)
                    self.assertEqual(printer.status("print_stats")["state"], "paused")
                    with acquire(printer.root / ".vo_installer.lock"):
                        printer.run(command)
                        printer.reactor.advance(printer.reactor.monotonic())
                    self.assertEqual(printer.status("print_stats")["state"], "complete")

    def test_m24_on_a_paused_print_goes_back_down_to_it(self):
        """QIDI's Q2 firmware has no m24 macro, and Klipper's own M24 printed on from the pause's lift, 5 mm above the
        part (ordering check, S2.8, 2026-12-21, q2/runout/box/L.1.1.79/command:M24)."""
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                printer.start_print("G1 X155 Y150 E0.5 F3000\nPAUSE\nG1 X160 Y150 E0.5 F3000")
                self.assertGreater(printer.toolhead.commanded_pos[2], 2.)
                self.assertIsNone(operator(printer, "M24"))
                printer.reactor.advance(printer.reactor.monotonic())
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertAlmostEqual(printer.toolhead.moves[-1].end[2], 2.)
                checks.assert_no_errors(self, printer)

    def test_pause_with_no_print_in_progress_changes_nothing(self):
        """QIDI's Q2 PAUSE paused an idle printer and set its 72-hour idle timeout, so whatever heated next stayed hot
        (ordering check, S2.4, 2026-12-21, q2/motors_off/no_box/C.0.1/command:M0)."""
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                printer.idle()
                idle = printer.lookup_object("idle_timeout")
                timeout = idle.idle_timeout
                for command in ("PAUSE", "M0", "M25"):
                    operator(printer, command)
                    self.assertFalse(printer.lookup_object("pause_resume").is_paused, command)
                    self.assertEqual(idle.idle_timeout, timeout, command)
                    self.assertEqual(printer.toolhead.moves, [], command)

    def test_an_update_check_that_only_reads_lets_prints_start(self):
        printer = self.printer()
        with acquire_shared(printer.root / ".vo_installer.lock"):
            printer.print_file("M118 MSG=shared_lock_pass\n")
        self.assertEqual(printer.status("print_stats")["state"], "complete")

    def test_slicer_print_start_does_not_readmit_an_active_sd_print(self):
        from installer.tests.gcode_flow import sdcard, slicer

        for printer_id in FIRMWARE:
            printer = self.printer(printer_id)
            sdcard.point_at(printer)
            path = printer.root / ".cache" / "already-admitted.gcode"
            printer.set_filament_detected(True)
            path.write_text(slicer.print_from_start("orca", printer_id, filaments=[slicer.Filament()] * 8, tool=0).text)
            printer.run("SDCARD_PRINT_FILE FILENAME=already-admitted.gcode")
            self.assertTrue(printer.status("virtual_sdcard")["is_active"])
            with acquire(printer.root / ".vo_installer.lock"):
                printer.reactor.advance(printer.reactor.monotonic())
            self.assertEqual(printer.status("print_stats")["state"], "complete")

    def test_print_admission_holds_lock_until_sd_work_is_visible(self):
        """An update loses during start; after start it sees active SD before print_stats updates."""
        printer = self.printer()
        sd = printer.lookup_object("virtual_sdcard")
        (printer.root / ".cache" / "guard.gcode").write_text("M118 MSG=pass\n")
        original = sd._load_file
        admitted = []

        def load(*args, **kwargs):
            with self.assertRaises(LockAcquisitionError):
                with acquire(printer.root / ".vo_installer.lock"):
                    self.fail("Updater entered during print admission")
            admitted.append(True)
            return original(*args, **kwargs)

        from installer.tests.gcode_flow import sdcard
        sdcard.point_at(printer)
        with mock.patch.object(sd, "_load_file", side_effect=load):
            printer.run("SDCARD_PRINT_FILE FILENAME=guard.gcode")
        self.assertEqual(admitted, [True])
        self.assertEqual(printer.status("print_stats")["state"], "standby")
        self.assertTrue(printer.status("virtual_sdcard")["is_active"])
        payload = {"result": {"status": {name: printer.status(name) for name in ("print_stats", "virtual_sdcard")}}}
        with acquire(printer.root / ".vo_installer.lock"):
            with self.assertRaises(ActivePrintError):
                safety.ensure_printer_idle(MOONRAKER_QUERY_URL, urlopen=moonraker_urlopen(raw_payload=payload))
        printer.reactor.advance(printer.reactor.monotonic())
        self.assertEqual(printer.status("print_stats")["state"], "complete")

    def test_a_calibration_keeps_the_installer_out_until_it_has_finished(self):
        module = load_extra("print_guard")
        printer = self.printer()
        gcode, ran = printer.gcode, []

        def calibrate(gcmd):
            with self.assertRaises(LockAcquisitionError), acquire(printer.root / module.INSTALLER_LOCK):
                self.fail("Updater entered during a calibration")
            ran.append(gcmd.get_command())

        guard = printer.lookup_object("vo_print_guard")
        for name in ("VO_PHASE_CORRECTION_CALIBRATE", "VO_CHOPPER_TUNING_CALIBRATE", "AXES_SHAPER_CALIBRATION"):
            gcode.register_command(name, None)
            gcode.register_command(name, guard._guarded(name, calibrate))
            printer.run(name)
            self.assertEqual(ran.pop(), name)
            with acquire(printer.root / module.INSTALLER_LOCK), \
                    self.assertRaisesRegex(printer.command_error, "installer is running"):
                printer.run(name)
            self.assertEqual(ran, [])

    def test_pending_firmware_survives_process_unlock_and_failed_start_releases_lock(self):
        printer = self.printer()
        marker = printer.root / ".vo_firmware_update_pending.json"
        marker.write_text(json.dumps({"id": "test-update"}))
        with self.assertRaisesRegex(printer.command_error, "firmware update hasn.t finished"):
            printer.run("SDCARD_PRINT_FILE FILENAME=missing.gcode")
        with acquire(printer.root / ".vo_installer.lock"):
            pass
        marker.unlink()
        with self.assertRaises(printer.command_error):
            printer.run("SDCARD_PRINT_FILE FILENAME=missing.gcode")
        with acquire(printer.root / ".vo_installer.lock"):
            pass
        printer.print_file("M118 MSG=recovered\n")
        self.assertEqual(printer.status("print_stats")["state"], "complete")

    def test_extracting_and_unknown_sd_state_are_not_idle(self):
        for state in ("printing", "paused", "extracting"):
            with self.subTest(state=state), self.assertRaises(ActivePrintError):
                safety.ensure_printer_idle(MOONRAKER_QUERY_URL, urlopen=moonraker_urlopen(state))
        for sd in ({}, {"is_active": None}, {"is_active": "false"}):
            payload = {"result": {"status": {"print_stats": {"state": "standby"}, "virtual_sdcard": sd}}}
            with self.subTest(sd=sd), self.assertRaises(PrinterStateError):
                safety.ensure_printer_idle(MOONRAKER_QUERY_URL, urlopen=moonraker_urlopen(raw_payload=payload))


class LostPositionTests(checks.FlowTestCase):
    """The motors going off during a print, as a homing move that fails turns them off, leave Z unhomed with the part
    on the bed. QIDI's PAUSE parks, and its park homes Z, so nothing may pause the print from then on. A tool
    change left in the file failed cold and paused, and so Z came down onto the part (ordering check, S2.9, 2026-12-21,
    max4/tool_change/box/L.1.1.262/command:PRINT_END). The operator's PRINT_END and M84 are refused during a print."""

    PRINTERS = (*FIRMWARE, "q2")
    BOX = dict(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot="slot0", current_tool=0)
    MOVES = "G1 X160 Y150 E0.5 F3000\nG1 X150 Y150 E0.5 F3000"

    def printer(self, printer_id, **box):
        printer = FlowPrinter(printer_id, box=BoxSetup(**{**self.BOX, **box}))
        printer.homed_axes = []
        printer.register_event_handler("homing:home_axes",
                                       lambda homing: printer.homed_axes.extend(homing.get_axes()))
        return printer

    def print_change(self, printer, first=""):
        """Prints a change to T1, with FIRST on the line before the T1."""
        filaments = [slicer.Filament(temperature=220), slicer.Filament(temperature=230, range_high=250)]
        job = slicer.print_with_change("orca", printer.printer_id, filaments=filaments, current=0, following=1)
        lines = job.text.split("\n")
        lines.insert(lines.index("T1", job.change_line), first)
        printer.start_print("\n".join(lines))

    def motors_off(self, printer):
        printer.lookup_object("stepper_enable").motor_off()

    def settle(self, printer):
        printer.reactor.advance(printer.reactor.monotonic() + 60.)

    def assert_ended(self, printer, cancelled=False):
        """The print ended with the heaters off and Z left alone, because the operator cancelled it or because of an
        error that the print's status still gives."""
        self.settle(printer)
        self.assertNotIn(2, printer.homed_axes, "Z homed onto the part")
        self.assertFalse(printer.status("pause_resume")["is_paused"])
        stats = printer.status("print_stats")
        self.assertEqual((stats["state"], bool(stats["message"])), ("cancelled", False) if cancelled else ("error", True))
        for heater in ("extruder", "heater_bed"):
            self.assertEqual(printer.status(heater)["target"], 0.)
        self.assertFalse(printer.is_shutdown(), printer.shutdown_message)
        self.assertIsNone(printer.lookup_object("vo_box_motion").engine.flow)
        self.assertEqual(hardware.GAPS, [])

    def test_a_tool_change_after_the_motors_went_off_moves_nothing_and_ends_the_print(self):
        for printer_id in self.PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                motors = printer.vendor.hardware.steppers

                def goes_off(gcmd):
                    self.motors_off(printer)
                    printer.fed = [len(motor.moves) for motor in motors.values()]
                printer.gcode.register_command("TEST_MOTORS_OFF", goes_off)
                self.print_change(printer, "TEST_MOTORS_OFF")
                self.assert_ended(printer)
                self.assertIn("T1 not run: the motors turned off during this print",
                              "\n".join(printer.responses.lines))
                self.assertEqual([len(motor.moves) for motor in motors.values()], printer.fed)
                self.assertEqual(printer.variables()["last_load_slot"], "slot0")

    def test_a_tool_change_whose_own_step_loses_the_position_ends_the_print(self):
        """Klipper turns the motors off when a home fails."""
        for printer_id in self.PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)

                def fails_to_home(flow):
                    self.motors_off(printer)
                    raise printer.command_error("No trigger on x after full movement")
                printer.lookup_object("vo_box_motion").engine.methods["BOX_UNLOAD"] = fails_to_home
                self.print_change(printer)
                self.assert_ended(printer)

    def test_a_tool_change_that_fails_in_a_live_print_still_pauses_without_homing_z(self):
        for printer_id in self.PRINTERS:
            for ending in ("RESUME", "CANCEL_PRINT"):
                with self.subTest(printer=printer_id, ending=ending):
                    printer = self.printer(printer_id, caught=True)
                    self.print_change(printer)
                    self.assertTrue(printer.status("pause_resume")["is_paused"])
                    self.assertNotIn(2, printer.homed_axes)
                    self.assertTrue(printer.status("vo_box_motion")["task"]["is_paused"])
                    if ending == "CANCEL_PRINT":
                        # Nothing is left to retry.
                        printer.command(ending)
                        self.assert_ended(printer, cancelled=True)
                        continue
                    printer.vendor.caught = False
                    printer.command(ending)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    self.assertNotIn(2, printer.homed_axes)

    def race(self, printer, script, then):
        """A print during which the operator sends SCRIPT, or with no SCRIPT the motors go off, while a line holds the
        G-code lock, and THEN happens behind it."""
        def waiting(eventtime):
            if script is None:
                self.motors_off(printer)
            else:
                self.assertIsNone(operator(printer, script))

        def both_wait(gcmd):
            printer.reactor.register_callback(waiting)
            printer.reactor.register_callback(lambda eventtime: then())
            printer.reactor.pause(printer.reactor.monotonic() + 1.)
        printer.gcode.register_command("TEST_BOTH_WAIT", both_wait)
        printer.start_print("SET_FILAMENT_SENSOR SENSOR=filament_switch_sensor ENABLE=1\nG1 X155 Y150 E0.5 F3000\n"
                            "TEST_BOTH_WAIT\n" + self.MOVES)
        self.settle(printer)

    def test_a_tangled_spool_behind_the_operators_command_pauses_only_a_print_still_running(self):
        for printer_id in self.PRINTERS:
            for script in (None, "CANCEL_PRINT", "PAUSE"):
                with self.subTest(printer=printer_id, script=script):
                    printer = self.printer(printer_id)
                    self.race(printer, script, lambda: tangle(printer))
                    self.assertIn("QDE_004_013", "\n".join(printer.responses.lines))
                    if script == "PAUSE":
                        self.assertTrue(printer.status("pause_resume")["is_paused"])
                        self.assertNotIn(2, printer.homed_axes)
                    else:
                        self.assert_ended(printer, cancelled=script == "CANCEL_PRINT")

    def test_a_runout_after_the_motors_went_off_doesnt_pause(self):
        self.expect_errors("Script running error: CommandError: PAUSE not run: the motors turned off during this print",
                           "Klipper logs a refused runout script")
        for printer_id in self.PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                self.race(printer, None, lambda: printer.set_filament_detected(False))
                self.assertIn("PAUSE not run: the motors turned off during this print",
                              "\n".join(printer.responses.lines))
                self.assert_ended(printer)

    def fails_behind(self, printer, waits):
        """A print whose line fails while WAITS waits for the G-code lock that line holds, so WAITS has the lock before
        on_error_gcode."""
        def fails(gcmd):
            printer.reactor.register_callback(lambda eventtime: waits())
            printer.reactor.pause(printer.reactor.monotonic() + 1.)
            printer.failed_at = len(printer.toolhead.moves), len(printer.trace)
            raise gcmd.error("a line that fails")
        printer.gcode.register_command("TEST_FAILS", fails)
        printer.start_print("SET_FILAMENT_SENSOR SENSOR=filament_switch_sensor ENABLE=1\nG1 X155 Y150 E0.5 F3000\n"
                            "TEST_FAILS\n" + self.MOVES)
        self.settle(printer)

    def test_nothing_pauses_or_corrects_a_print_whose_line_failed(self):
        """The failed print reads as printing until on_error_gcode has the G-code lock, and a pause that had waited for
        the lock first parked its toolhead (ordering check, S2.1, 2026-12-21, max4/tangle/box/W.1.18/error:at G4).
        Klipper's print loop doesn't hang on it, as PAUSE doesn't wait for a loop that is inside a line."""
        def corrects(printer):
            monitor = printer.lookup_object("vo_step_loss_monitor")
            # The monitor looks the print up only on a printer with closed-loop drivers, which the harness lacks.
            monitor.print_stats = printer.lookup_object("print_stats")
            monitor._recover()
            self.assertEqual(monitor.recoveries, 1)

        waiting = {
            "tangle": tangle,
            "runout": lambda printer: printer.set_filament_detected(False),
            "operator": lambda printer: operator(printer, "PAUSE"),
            "slip": lambda printer: printer.lookup_object("vo_step_loss_monitor")._pause(),
            "correction": corrects,
        }
        for printer_id in self.PRINTERS:
            for name, waits in waiting.items():
                with self.subTest(printer=printer_id, waiting=name):
                    printer = self.printer(printer_id)
                    self.fails_behind(printer, lambda: waits(printer))
                    self.assert_ended(printer)
                    self.assertFalse(printer.status("virtual_sdcard")["is_active"])
                    self.assertFalse(printer.gcode.get_mutex().test())
                    moves, trace = printer.failed_at
                    self.assertNotIn("_VO_STEP_LOSS_RECOVER", [c.name for c in printer.trace[trace:]])
                    # Only the error cancel's bed drop moves anything.
                    self.assertEqual([move.start[:2] for move in printer.toolhead.moves[moves:]],
                                     [move.end[:2] for move in printer.toolhead.moves[moves:]])
                    self.assertEqual(sum(move.extrude for move in printer.toolhead.moves[moves:]), 0.)
                    # The next print pauses as usual.
                    printer.start_print("G1 X155 Y150 E0.5 F3000\nPAUSE\n" + self.MOVES)
                    self.assertTrue(printer.status("pause_resume")["is_paused"])

    def test_a_slip_pauses_a_live_print_and_not_one_that_ended_first(self):
        self.expect_errors("PAUSE not run: the motors turned off during this print",
                           "the monitor logs a pause refused once the motors went off")
        for printer_id in self.PRINTERS:
            for script in ("M400", "CANCEL_PRINT", None):
                with self.subTest(printer=printer_id, script=script):
                    printer = self.printer(printer_id)
                    self.race(printer, script, printer.lookup_object("vo_step_loss_monitor")._pause)
                    if script == "M400":
                        self.assertTrue(printer.status("pause_resume")["is_paused"])
                        self.assertNotIn(2, printer.homed_axes)
                    else:
                        self.assert_ended(printer, cancelled=script == "CANCEL_PRINT")

    def test_a_pause_in_on_error_gcode_still_runs(self):
        for printer_id in self.PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                printer.lookup_object("virtual_sdcard").on_error_gcode.template = types.SimpleNamespace(
                    render=lambda: "PAUSE")
                self.fails_behind(printer, lambda: None)
                self.assertTrue(printer.status("pause_resume")["is_paused"])


if __name__ == "__main__":
    unittest.main()
