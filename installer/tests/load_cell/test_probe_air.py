"""Valve Oil's probe_air.py does what QIDI's compiled modules did in recording.json. In the scenarios compare.py lists
in DIFFERENCES, with their reasons, it does what recording.json has of its own.

scripts/check_load_cell.py runs it.
"""
from __future__ import annotations

import unittest

from installer.tests.load_cell import compare, printer, run

RECORDING = compare.recording()


@unittest.skipUnless(compare.CAN_RUN, compare.NEEDS)
class ProbeAirTests(unittest.TestCase):
    maxDiff = None

    def test_klipper_does_not_start_without_the_library(self):
        """There is never a probe without its checks."""
        found = compare.facts(run.run_all("own", "max4", ["home_and_probe"], {printer.LIBRARY_ENV: "/nothing.so"})
                              ["home_and_probe"])
        for step in found["steps"]:
            state, message = step["klipper"]
            self.assertEqual(state, "error")
            self.assertIn("vo_klippy.so", message)
        self.assertEqual(found["commands"], [])


def check(test, name, printer_id, found):
    from_qidis = compare.from_qidis(RECORDING["qidi"][name][printer_id], found)
    if name not in compare.DIFFERENCES:
        test.assertEqual(from_qidis, [])
        return
    differences = compare.differences(RECORDING["own"].get(name, {}).get(printer_id), found)
    if differences:
        compare.keep("own", name, printer_id, found)
    test.assertEqual(differences, [])
    test.assertTrue(from_qidis, "it no longer differs from QIDI's, so take it out of DIFFERENCES")


compare.add_tests(ProbeAirTests, "own", check)

if __name__ == "__main__":
    unittest.main()
