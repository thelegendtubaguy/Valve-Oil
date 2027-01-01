"""Valve Oil's cl_interface.py and cuc.py against QIDI's compiled modules, each scenario on both. Where the two differ
is in apart.json, and why in differences.py. Any other difference fails. scripts/check_motors.py runs it."""
from __future__ import annotations

import os
import re
import unittest

from installer.tests.motors import compare, printer, run, scenarios
from installer.tests.motors.differences import WHY


class ReasonTests(unittest.TestCase):
    def test_every_difference_has_a_reason(self):
        self.assertEqual(set(compare.apart()), set(WHY))


@unittest.skipUnless(compare.CAN_RUN and os.environ.get(printer.LIBRARY_ENV), compare.NEEDS)
class MotorModulesTests(unittest.TestCase):
    maxDiff = 20000


@unittest.skipUnless(compare.CAN_RUN, compare.NEEDS)
class WithoutTheLibraryTests(unittest.TestCase):
    def test_klipper_starts_and_x_doesnt_home(self):
        for model, name in (("max4", "bus_home"), ("smart5", "stall_home")):
            with self.subTest(model=model):
                found = run.run_all("own", model, [name], {printer.LIBRARY_ENV: "/nothing/vo_klippy.so"})[name]
                first = found["steps"][0]
                self.assertIn("Reinstall Valve Oil.", first["error"])
                self.assertEqual((first["steps"][:2], "klipper" in first), ([0, 0], False))
                self.assertFalse([each for each in found["commands"] if "cl_send" in each or "_cuc" in each])


for _name in scenarios.SCENARIOS:
    def _test(self, name=_name):
        found = compare.differences(*compare.both(name))
        known = compare.apart().get(name)
        if compare.digest(found) != known:
            self.fail("\n".join(["QIDI's -> Valve Oil's:", *found[:80]]) if found else "it no longer differs from QIDI's")
    setattr(MotorModulesTests, "test_" + re.sub(r"\W", "_", _name), _test)

if __name__ == "__main__":
    unittest.main()
