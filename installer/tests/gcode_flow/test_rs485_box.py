"""A printer with QIDI's RS-485 Box, which Valve Oil doesn't support. QIDI's own box485 finds the Box (simulated by
box_hardware.Rs485Box). Nobody has reported one, so these tests are what shows that its owner's printer still starts and
prints, and hears that the Box isn't used."""
from __future__ import annotations

import contextlib
import json
import unittest
from unittest import mock

from installer.tests.gcode_flow import checks, slicer
from installer.tests.gcode_flow.box_hardware import Rs485Box
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup

WARNING = "rs485_box_unsupported"
USB_BOX = dict(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot0", current_tool=0)
MINUTE = 60.
PRINTERS = (*FIRMWARE, "q2")


class Rs485BoxTests(checks.FlowTestCase):
    @contextlib.contextmanager
    def printer(self, printer_id, box=None, *, rs485=None, seconds=MINUTE, **kwargs):
        """A printer some time after Klipper started, with this on QIDI's RS-485 port, or nothing there."""
        with mock.patch("serial.Serial", (rs485 or self.absent()).open):
            printer = FlowPrinter(printer_id, box=box or BoxSetup(), filament_detected=True, **kwargs)
            printer.idle()
            self.wait(printer, seconds)
            yield printer

    @staticmethod
    def absent():
        rs485 = Rs485Box()
        rs485.plugged = False
        return rs485

    @staticmethod
    def wait(printer, seconds):
        reactor = printer.get_reactor()
        reactor.pause(reactor.monotonic() + seconds)

    @staticmethod
    def warned(printer):
        return WARNING in [warning["id"] for warning in printer.status("vo_printer_warnings")["warnings"]]

    def test_an_rs485_box_is_named_and_prints_use_the_external_spool(self):
        """An automatic update can bring a printer here with Use QIDI Box on and its Box counted in the saved variables.
        The print must run, from the external spool, rather than pause or fail on slots nothing can load."""
        for printer_id in PRINTERS:
            for slicer_name in slicer.PACKS:
                with self.subTest(printer=printer_id, slicer=slicer_name), \
                        self.printer(printer_id, BoxSetup(enable_box=1, tools={0: "slot0"}), rs485=Rs485Box(),
                                     variables={"box_count": 1}) as printer:
                    self.assertTrue(printer.status("vo_box485_monitor")["connected"])
                    self.assertTrue(self.warned(printer))
                    self.assertFalse(printer.status("vo_macro_status")["box_available"])
                    job = slicer.print_from_start(slicer_name, printer_id, filaments=[slicer.Filament()], tool=0)
                    printer.print_file(job.text)
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    self.assertEqual(printer.variables()["enable_box"], 0)
                    self.assertNotIn("BOX_PRINT_START", [command.name for command in printer.trace])
                    self.assertTrue(any("No USB QIDI Box is attached" in line for line in printer.responses.lines))

    def test_an_external_runout_pauses_and_resumes_with_an_rs485_box_connected(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id), self.printer(printer_id, rs485=Rs485Box()) as printer:
                sensor = printer.lookup_object("filament_switch_sensor filament_switch_sensor").runout_helper

                def trip(gcmd):
                    sensor.filament_present = False
                printer.gcode.register_command("TEST_RUNS_OUT", trip)
                printer.start_print("G1 X100 Y100 E1 F3000\nTEST_RUNS_OUT\nVO_FILAMENT_SENSOR_RUNOUT\nG1 X110 Y100 E1 F3000")
                self.assertTrue(printer.status("pause_resume")["is_paused"])
                printer.set_filament_detected(True)
                printer.operator("RESUME")
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")

    def test_a_box_that_drops_off_or_fails_leaves_the_print_running(self):
        """QIDI's box485 pauses a print for these, although the print doesn't use the Box."""
        self.expect_errors("device disconnected", "QIDI's box485 logs a port that went away")
        for printer_id in PRINTERS:
            rs485 = Rs485Box()
            with self.subTest(printer=printer_id), self.printer(printer_id, rs485=rs485) as printer:
                device, = printer.lookup_object("box485").addr_to_dev.values()

                def fail(gcmd):
                    # The Smart 5's firmware has no such error to report.
                    report = getattr(device, "_handle_error_pause", None)
                    if report is not None:
                        report(1)
                printer.gcode.register_command("TEST_BOX_ERROR", fail)
                printer.gcode.register_command("TEST_UNPLUG", lambda gcmd: setattr(rs485, "plugged", False))
                printer.start_print("G1 X100 Y100 E1 F3000\nTEST_BOX_ERROR\nG4 P10000\nTEST_UNPLUG\nG4 P60000\n"
                                    "G1 X110 Y100 E1 F3000")
                self.assertFalse(printer.is_shutdown(), printer.shutdown_message)
                self.assertTrue(any("Detected BOX offline" in line for line in printer.responses.lines))
                self.assertEqual(printer.status("print_stats")["state"], "complete", printer.responses.lines[-12:])
                self.assertNotIn("PAUSE", [command.name for command in printer.trace])

    def test_a_usb_box_works_as_before_beside_an_rs485_box(self):
        """The slot loaded for the print and the moves are the same as on a printer without the RS-485 Box."""
        for printer_id in PRINTERS:
            ends = []
            for rs485 in (None, Rs485Box()):
                # Homing Z goes to a random spot near the middle of the bed (kinematics.cfg).
                with self.subTest(printer=printer_id, rs485=rs485 is not None), \
                        mock.patch("random.choice", lambda spots: spots[0]), \
                        self.printer(printer_id, BoxSetup(**{**USB_BOX, "tools": {0: "slot1"}}), rs485=rs485) as printer:
                    self.assertEqual(self.warned(printer), rs485 is not None)
                    job = slicer.print_from_start("orca", printer_id, filaments=[slicer.Filament()], tool=0)
                    printer.print_file(job.text)
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    ends.append((printer.variables()["last_load_slot"], printer.variables()["enable_box"],
                                 [[round(x, 3) for x in move.end] for move in printer.toolhead.moves]))
            self.assertEqual(ends[0], ends[1])
            self.assertEqual(ends[0][:2], ("slot1", 1))

    def test_another_device_with_the_adapters_chip_is_no_box(self):
        """The adapter's CH340 is in many USB devices, and by-id names them all alike."""
        for printer_id in PRINTERS:
            rs485 = Rs485Box(answers=False)
            with self.subTest(printer=printer_id), self.printer(printer_id, rs485=rs485) as printer:
                self.assertIn(Rs485Box.PORT, rs485.opened)
                self.assertFalse(printer.status("vo_box485_monitor")["connected"])
                self.assertFalse(self.warned(printer))
                self.assertEqual([name for name, value in printer.variables().items() if name.endswith("_mcu_id") and value],
                                 [])

    def test_a_box_that_answered_leaves_its_id_and_clearing_it_saves_no_id(self):
        """What the support bundle takes for a Box seen earlier (rust/vo-services/src/status/rs485.rs): a whole chip ID.
        QIDI's BOX_CLEAR_MCU_IDS saves 0 for all four, which printers that never had one turned up with (issue #479)."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id), self.printer(printer_id, rs485=Rs485Box()) as printer:
                self.assertEqual(printer.variables()["box0_mcu_id"], Rs485Box.CHIP_ID.hex())
                counted = printer.status("box485")
                self.assertEqual((counted["box_count"], counted["buffer"]), (1, {}), json.dumps(counted))
                printer.command("BOX_CLEAR_MCU_IDS")
                self.assertEqual({str(printer.variables()["box%d_mcu_id" % index]) for index in range(4)}, {"0"})

    def test_qidis_code_never_opens_a_klipper_mcu_port(self):
        """Owners quiet QIDI's "Can not find 485 device" by giving [box485] a USB Box's id. box485 polls its port for
        reads, so it would take that Box's replies from Klipper and the Box would drop mid-print."""
        rs485 = self.absent()
        with self.printer("max4", BoxSetup(**USB_BOX), rs485=rs485) as printer:
            manager = printer.lookup_object("box485")
            box_port = printer.lookup_object("vo_box485_monitor").mcu_serials[-1][1]
            self.assertIn("usb-Klipper_", box_port)
            for port in (box_port, "/dev/serial/by-id/usb-Klipper_stm32f401xc_%s-if00" % ("E0" * 12)):
                with self.subTest(port=port):
                    manager.port = port
                    rs485.opened.clear()
                    printer.lookup_object("vo_box485_monitor")._conflict_reported = False
                    manager.connect()
                    self.wait(printer, 2 * MINUTE)
                    self.assertEqual(rs485.opened, [])
                    self.assertTrue(any("[box485] serial_port in printer.cfg is the serial port of" in line
                                        for line in printer.responses.lines))

    def test_qidis_code_looks_for_a_missing_adapter_every_30_seconds(self):
        """QIDI's looks every 2 s on Klipper's main loop, on every printer, for hardware almost none has."""
        for printer_id in PRINTERS:
            rs485 = self.absent()
            with self.subTest(printer=printer_id), self.printer(printer_id, rs485=rs485) as printer:
                rs485.opened.clear()
                self.wait(printer, 10 * MINUTE)
                self.assertLessEqual(len(rs485.opened), 21)
                self.assertGreater(len(rs485.opened), 15)
                # One plugged in later is found.
                rs485.plugged = True
                self.wait(printer, MINUTE)
                self.assertTrue(self.warned(printer))


if __name__ == "__main__":
    unittest.main()
