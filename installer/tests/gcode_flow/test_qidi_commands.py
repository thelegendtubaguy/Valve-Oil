"""Every command QIDI's Box modules register, and those of Valve Oil's Box status, sent from the console. Several shut Klipper down on an error of their own.
The safety check's ordering part sends one command for all those that leave the same state, so one that shut Klipper
down hid the others."""
from __future__ import annotations

import unittest

from installer.tests.gcode_flow import checks
from installer.tests.gcode_flow.printer import FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup

# Klipper's multi_color_controller's, which QIDI's compiled one had.
STATUS_COMMANDS = ("BOX_TEMP_SET", "DISABLE_BOX_HEATER", "EXTRUSION_AND_FLUSH", "SET_BOX_TEMP_CONTROL",
                   "SET_ENABLE_AUTO_RELOAD", "SET_ENABLE_INIT_READ_RFID", "SET_ENABLE_RFID_READ",
                   "UPDATE_FILAMENT_INFORMATION")
LOADED = dict(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot0", current_tool=0)


class QidiCommandTests(checks.FlowTestCase):
    def assert_none_shuts_klipper_down(self, printer_id):
        self.expect_errors("vo_box_motion: ", "a command that fails in QIDI's code is logged")

        def built():
            printer = FlowPrinter(printer_id, box=BoxSetup(**LOADED), filament_detected=True)
            printer.idle()
            return printer
        printer = built()
        commands = sorted({*printer.vendor.registered, *STATUS_COMMANDS})
        self.assertGreater(len(commands), 60)
        for command in commands:
            for line in (command, command + " SLOT=0", command + " SLOT=slot0"):
                with self.subTest(line=line):
                    try:
                        printer.command(line)
                    except printer.command_error:
                        pass
                    shut_down, message = printer.is_shutdown(), printer.shutdown_message
                    if shut_down:
                        printer = built()
                    self.assertFalse(shut_down, message)

    def test_max4(self):
        self.assert_none_shuts_klipper_down("max4")

    def test_plus5(self):
        self.assert_none_shuts_klipper_down("plus5")

    def test_smart5(self):
        self.assert_none_shuts_klipper_down("smart5")

    def test_q2(self):
        self.assert_none_shuts_klipper_down("q2")


if __name__ == "__main__":
    unittest.main()
