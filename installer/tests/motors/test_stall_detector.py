"""The Smart 5's X and Y home with the stall detector of Valve Oil's mainboard firmware, and with QIDI's wherever the
mainboard doesn't have it or can't be asked. Klipper has to start and home either way, since the mainboard's firmware is
optional, and one that runs another build must not stop a printer."""
from __future__ import annotations

import unittest

from installer.tests.motors import compare, run

OURS = "homes with Valve Oil's stall detector"
QIDIS = "homes with QIDI's stall detector"
NAMES = ("qidis_firmware", "the_build_before", "this_build", "a_write_that_fails", "no_answer")


@unittest.skipUnless(compare.CAN_RUN, compare.NEEDS)
class StallDetectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        names = [*(f"detector_with_{name}" for name in NAMES), "detector_that_goes_quiet", "detector_without_macros",
                 "detector_after_restart", "detector_after_firmware_restart"]
        cls.found = run.run_all("own", "smart5", names)

    def homes(self, name):
        found = self.found[name]
        steps = [step for step in found["steps"] if step["step"].startswith("G28")]
        for step in steps:
            self.assertNotIn("error", step)
            self.assertNotIn("klipper", step)
        return steps, [line for line in found["log"] if line.startswith("cuc ")]

    def test_only_this_build_homes_with_it(self):
        for name in NAMES:
            with self.subTest(name):
                steps, log = self.homes("detector_with_" + name)
                ours = name == "this_build"
                self.assertEqual(len(steps), 2)
                self.assertEqual([sum(line.startswith(f"cuc {axis}: {OURS if ours else QIDIS}") for line in log)
                                  for axis in "xyz"], [1, 1, 0], log)
                self.assertEqual(sum("ended the touch" in line for line in log), 8 if ours else 0, log)

    def test_the_current_and_the_threshold_of_a_touch(self):
        """Valve Oil's detector needs the margin 0.6 A gives, and QIDI's stays clear of its voltage. Without ours, a home is
        QIDI's to the last command. A home that runs no macros must not leave the motors weak for the next print."""
        for name in NAMES:
            with self.subTest(name):
                touches, currents = [], {}
                for line in self.found["detector_with_" + name]["commands"]:
                    said = dict(part.split("=", 1) for part in line.split()[2:] if "=" in part)
                    if " config_cuc_set_current_ref " in line:
                        currents[said["mt"]] = said["current"]
                    elif " cuc_setup_home " in line and said["threshold"] != "0":
                        touches.append((currents["0"], currents["1"], said["threshold"]))
                stock = [("500", "500", "13000")] * 2 + [("450", "450", "13000")] * 2
                self.assertEqual(touches, [("600", "600", "18000")] * 8 if name == "this_build" else stock * 2)
        for name in ("detector_without_macros", "detector_that_goes_quiet"):
            notes = [step["currents"] for step in self.found[name]["steps"] if "currents" in step]
            self.assertEqual([(note["x"], note["y"]) for note in notes], [(1.6, 1.6)] * len(notes), name)
            self.assertTrue(notes, name)

    def test_a_limit_that_cant_be_checked_is_switched_off(self):
        """The mainboard keeps a limit through a restart of Klipper, and it's too close for a home on QIDI's current."""
        for name in ("a_write_that_fails", "no_answer"):
            with self.subTest(name):
                self.assertEqual(self.found["detector_with_" + name]["steps"][-1]["limits"], {"x": 0, "y": 0})

    def test_it_ends_a_touch_sooner(self):
        """Every touch of a home, in the steps it pushes past the end."""
        ours, qidis = ([each[0] for step in self.homes("detector_with_" + name)[0] for each in step["triggers"]]
                       for name in ("this_build", "qidis_firmware"))
        self.assertEqual(len(ours), len(qidis))
        self.assertLess(ours[0], qidis[0] - .002)
        log = self.homes("detector_with_this_build")[1]
        self.assertTrue(any("Valve Oil's detector ended the touch" in line and "until 20 ms before the end" in line
                            for line in log), log)

    def test_the_limit_is_set_again_after_a_restart(self):
        for name in ("restart", "firmware_restart"):
            with self.subTest(name):
                steps, log = self.homes("detector_after_" + name)
                notes = [step["limits"] for step in self.found["detector_after_" + name]["steps"] if step["step"] == "note"]
                self.assertEqual(notes, [{"x": 22, "y": 22}] * 2)
                self.assertEqual((len(steps), sum(OURS in line for line in log)), (4, 4))

    def test_a_touch_that_cant_be_read_is_still_a_touch(self):
        steps, log = self.homes("detector_that_goes_quiet")
        self.assertEqual(sum("the touch can't be read" in line for line in log), 2, log)
        # The wait for an answer must not move where the axis is taken to end.
        for step, usual in zip(steps, self.homes("detector_with_this_build")[0]):
            for place in ("position", "toolhead"):
                for axis in range(2):
                    self.assertAlmostEqual(float(step[place][axis]), float(usual[place][axis]), delta=.02)


if __name__ == "__main__":
    unittest.main()
