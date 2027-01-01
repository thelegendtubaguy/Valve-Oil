"""QIDI's compiled load cell modules still do what recording.json says, which test_probe_air.py holds Valve Oil's to.
They load only under the printers' Python, so this runs with the fake printer's tests.

    VO_LOAD_CELL_ALL=1 python3 scripts/run_installer_core_tests.py installer/tests/load_cell/test_qidi_modules.py

runs every scenario. What one did instead goes to build/load-cell/, and `python3 -m installer.tests.load_cell.compare`
puts those files into the recording. compare.py says how to record everything again for a new toolhead image."""
from __future__ import annotations

import unittest

from installer.tests.gcode_flow.qidi_modules import LOAD_CELL
from installer.tests.load_cell import boards, compare, printer, qidi

RECORDING = compare.recording()


class QidiModulesTests(unittest.TestCase):
    maxDiff = None

    def test_the_recording_is_of_these_modules_this_toolhead_image_and_every_scenario(self):
        self.assertEqual(RECORDING["modules"], LOAD_CELL)
        self.assertEqual(RECORDING["toolhead"], boards.THR_IMAGE.stem, "record the scenarios again, as compare.py says")
        for name in printer.STOCK:
            qidi.modules(name)
        every = {name: sorted(setup["printers"]) for name, setup in compare.scenarios.SCENARIOS.items()}
        self.assertEqual({name: sorted(printers) for name, printers in RECORDING["qidi"].items()}, every)
        self.assertEqual({name: sorted(printers) for name, printers in RECORDING["own"].items()},
                         {name: printers for name, printers in every.items() if name in compare.DIFFERENCES})


def check(test, name, printer_id, found):
    differences = compare.differences(RECORDING["qidi"].get(name, {}).get(printer_id), found)
    if differences:
        compare.keep("qidi", name, printer_id, found)
    test.assertEqual(differences, [])


compare.add_tests(QidiModulesTests, "qidi", check)

if __name__ == "__main__":
    unittest.main()
