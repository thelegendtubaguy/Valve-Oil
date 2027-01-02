"""Full calibration's nozzle step, as Valve Oil UI and the VO screen send it: a home, then _VO_CALIBRATE_NOZZLE."""
from __future__ import annotations

import unittest

from installer.tests.gcode_flow import checks
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup

# How far the bed is lowered at least, mm.
BED_DROP = 20.


class NozzleCalibrationTests(checks.FlowTestCase):
    def test_it_measures_over_the_chute_then_saves_and_wipes_without_coming_near_the_bed(self):
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup())
                sent, measured = [], {}

                def measure(gcmd):
                    sent.append("MPC_CALIBRATE")
                    measured.update(at=printer.toolhead.get_position()[:3], moves=len(printer.toolhead.moves),
                                    target=gcmd.get_float("TARGET"))

                # The heater's model is measured in installer/tests/klipper/test_mpc.py.
                printer.gcode.register_command("MPC_CALIBRATE", None)
                printer.gcode.register_command("MPC_CALIBRATE", measure)
                printer.gcode.register_command("SAVE_CONFIG", None)
                printer.gcode.register_command("SAVE_CONFIG", lambda gcmd: sent.append(gcmd.get_commandline()))
                printer.operator("G28")
                z = printer.toolhead.get_position()[2]
                printer.operator("_VO_CALIBRATE_NOZZLE")

                checks.assert_no_errors(self, printer)
                self.assertEqual(sent, ["MPC_CALIBRATE", "SAVE_CONFIG RESTART=0"])
                self.assertEqual(measured["target"], 220.)
                self.assertTrue(checks.at_park(printer, measured["at"][:2]), measured["at"])
                height = measured["at"][2]
                self.assertGreaterEqual(height, z + BED_DROP)
                wipe = printer.toolhead.moves[measured["moves"]:]
                self.assertGreater(len(wipe), 5)
                self.assertEqual({round(move.end[2], 3) for move in wipe}, {round(height, 3)})
                self.assertEqual([move.extrude for move in wipe if move.extrude], [])
                self.assertTrue(checks.at_park(printer, printer.toolhead.get_position()[:2]))
                self.assertEqual(printer.status("fan_generic cooling_fan")["speed"], 0.)
                checks.assert_rear_moves_around_the_chute(self, printer)

    def test_it_needs_the_printer_homed(self):
        printer = FlowPrinter("plus5", box=BoxSetup())
        moves = len(printer.toolhead.moves)
        with self.assertRaisesRegex(Exception, "Home the printer"):
            printer.gcode.run_script("_VO_CALIBRATE_NOZZLE")
        self.assertEqual(len(printer.toolhead.moves), moves)


if __name__ == "__main__":
    unittest.main()
