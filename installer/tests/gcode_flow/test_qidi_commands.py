"""Every command QIDI's Box modules had is Valve Oil's now or listed as dropped, and none sent from the console shuts
Klipper down. The safety check's ordering part sends one command for all those that leave the same state, so one that
shut Klipper down hid the others."""
from __future__ import annotations

import json
import unittest

from installer.tests.gcode_flow import checks
from installer.tests.gcode_flow.printer import FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup
from installer.tests.gcode_flow.test_box_modules_recording import ALL, RECORDING

# Klipper's multi_color_controller's, which QIDI's compiled one had.
STATUS_COMMANDS = ("BOX_TEMP_SET", "DISABLE_BOX_HEATER", "EXTRUSION_AND_FLUSH", "SET_BOX_TEMP_CONTROL",
                   "SET_ENABLE_AUTO_RELOAD", "SET_ENABLE_INIT_READ_RFID", "SET_ENABLE_RFID_READ",
                   "UPDATE_FILAMENT_INFORMATION")
# box_extras.so's, box_stepper.so's and box_autofeed.so's that Klipper no longer has. No G-code, macro or app of QIDI's
# or Valve Oil's sends one on any supported firmware.
FEED = "it set up or ran the feed by hand, which vo_box_motion does"
DROPPED = {
    "MCB_CONFIG": FEED, "MCB_QUERY": FEED, "MCB_AUTO_START": FEED, "MCB_AUTO_ABORT": FEED, "SET_LIMIT_A": FEED,
    "INIT_BUFFER_STATE": "it took up the loaded slot's slack, which the feed does",
    "SET_INIT_ROTATION_DISTANCE": "it set the slot's gearing for QIDI's Q2 buffer, which the feed replaces",
    "DIS_STEP": "it switched a slot's motor off, as SET_STEPPER_ENABLE does",
    "RUN_STEPPER": "it turned a slot by hand, as VO_BOX_SLOT_JOG does",
    "SLOT_PROMPT_MOVE": "it turned a slot for QIDI's own screen",
    "RFID_READ_BOX1": "it read a slot's tag, as READ_RFID does",
    "INIT_MAPPING_VALUE": "it set the tool mappings back, as VO_RESET_TOOL_MAPPINGS does",
    "CLEAR_RUNOUT_NUM": "it cleared QIDI's runout counts, which nothing reads",
}
LOADED = dict(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot0", current_tool=0)


def had(printer_id):
    """The commands of QIDI's three modules on a printer, as recorded (test_box_modules_recording.py)."""
    recorded = json.loads(RECORDING.read_text(encoding="utf-8"))
    start = "Klipper's start with 1 Box"
    return set((recorded.get(printer_id, {}).get(start) or {}).get("commands") or recorded[ALL][start]["commands"])


class QidiCommandTests(checks.FlowTestCase):
    def assert_commands_work(self, printer_id):
        self.expect_errors("vo_box_motion: ", "a command that fails in the Box code is logged")

        def built():
            printer = FlowPrinter(printer_id, box=BoxSetup(**LOADED), filament_detected=True)
            printer.idle()
            return printer
        printer = built()
        commands = had(printer_id) | set(STATUS_COMMANDS)
        known = set(printer.gcode.ready_gcode_handlers)
        self.assertEqual(commands - known, commands & set(DROPPED))
        self.assertEqual(known & set(DROPPED), set())
        for command in sorted(commands & known):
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
        self.assert_commands_work("max4")

    def test_plus5(self):
        self.assert_commands_work("plus5")

    def test_smart5(self):
        self.assert_commands_work("smart5")

    def test_q2(self):
        self.assert_commands_work("q2")


if __name__ == "__main__":
    unittest.main()
