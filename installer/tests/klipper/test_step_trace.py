"""Two batch-mode runs of Valve Oil's Klipper can be compared exactly (step_trace.py): the same G-code gives the same
messages to the boards in the same order with the same clocks, and a changed message, exit code or log line is found."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from installer.runtime import klipper_tree
from installer.tests import step_trace
from installer.tests.klipper import test_phase_shift_steps as steps_test

RUN = step_trace.Run(["mcu 0 5 9 0a", "mcu 1 5 9 0b"], 0,
                     "2027-01-15 08:00:00 - Start printer at Fri (1800000000.0 3.0)\nStats 1.0: a\nb", "")


class StepTraceTest(unittest.TestCase):
    def test_differences_are_found_and_the_hosts_own_values_are_not(self) -> None:
        later = RUN._replace(log="2027-01-15 08:00:09 - Start printer at Fri (1800000009.0 7.0)\nb\nStats 2.0: c")
        self.assertEqual(step_trace.differences(RUN, later), [])
        for changed, found in ((RUN._replace(trace=RUN.trace[::-1]), "message 0 of 2 and 2"),
                               (RUN._replace(trace=RUN.trace[:1]), "message 1 of 2 and 1"),
                               (RUN._replace(code=1), "exit code 0 against 1"),
                               (RUN._replace(log=RUN.log + "\nc"), "+c")):
            with self.subTest(found):
                self.assertIn(found, "\n".join(step_trace.differences(RUN, changed)))
        nothing = RUN._replace(trace=[], code=1)
        self.assertIn("sent no messages", "\n".join(step_trace.differences(nothing, nothing)))

    def test_only_the_test_copy_has_the_trace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            step_trace.copy_tree(steps_test.KLIPPY, Path(tmp))
            self.assertIn("VO_STEP_TRACE", (Path(tmp) / "klippy/chelper/serialqueue.c").read_text())
        self.assertNotIn(b"VO_STEP_TRACE", klipper_tree.CHELPER_PAYLOAD.read_bytes())

    @unittest.skipUnless(steps_test.CAN_RUN, steps_test.WHY_NOT)
    def test_the_same_gcode_gives_the_same_trace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tree = steps_test.Tree(Path(tmp))
            text = steps_test.gcode("", steps_test.MOVES)
            first, second = step_trace.run(tree.root, text), step_trace.run(tree.root, text)
            other = step_trace.run(tree.root, text.replace("X240", "X240.01"))
        self.assertEqual((first.code, len(first.trace) > 100), (0, True), first.log[-3000:])
        self.assertEqual(step_trace.differences(first, second), [])
        self.assertRegex("\n".join(step_trace.differences(first, other)), r"^message \d+ of ")


if __name__ == "__main__":
    unittest.main()
