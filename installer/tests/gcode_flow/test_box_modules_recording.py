"""QIDI's compiled box_extras.so, box_stepper.so and box_autofeed.so still do what the recording says, on every printer
with one to four Boxes.

The recording is what a module of Valve Oil's own in their place is held to. box_modules_runs.py has the runs, on an
uninstalled printer, where QIDI's modules do everything. The other printers have what differs from the Max 4's."""
from __future__ import annotations

import hashlib
import json
import unittest

from installer.tests.gcode_flow import box_modules_runs as runs
from installer.tests.gcode_flow.printer import close_printers
from installer.tests.gcode_flow.qidi_modules import FIRMWARE, REPLACED, folder
from installer.tests.helpers import REPO_ROOT

RECORDING = REPO_ROOT / "installer/tests/klipper/box_modules_recording.json"
ALL = "max4"


class RecordingTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.recorded = json.loads(RECORDING.read_text(encoding="utf-8")) if RECORDING.exists() else {}

    def assert_recorded(self, printer_id):
        firmware = FIRMWARE[printer_id]
        for module in runs.MODULES:
            path = f"extras/{module}.so"
            self.assertEqual(hashlib.sha256((folder() / firmware / path).read_bytes()).hexdigest(),
                             REPLACED[firmware][path])
        seen = {"modules": {module: REPLACED[firmware][f"extras/{module}.so"] for module in runs.MODULES}}
        for name, facts in runs.every(printer_id):
            seen[name] = facts
            close_printers()
        seen = json.loads(json.dumps(seen))
        same = {} if printer_id == ALL else self.recorded.get(ALL, {})
        recorded = runs.whole(self.recorded.get(printer_id, {}), same)
        if seen != recorded:
            (REPO_ROOT / "build" / f"box_modules_{printer_id}.json").write_text(
                json.dumps(runs.without(seen, same)), encoding="utf-8")
        for name in {**recorded, **seen}:
            with self.subTest(run=name):
                self.assertEqual(seen.get(name), recorded.get(name), "the new recording is in build/")

    def test_max4(self):
        self.assert_recorded("max4")

    def test_plus5(self):
        self.assert_recorded("plus5")

    def test_smart5(self):
        self.assert_recorded("smart5")

    def test_q2(self):
        self.assert_recorded("q2")


if __name__ == "__main__":
    unittest.main()
