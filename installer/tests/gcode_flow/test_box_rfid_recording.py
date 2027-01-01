"""QIDI's compiled box_rfid.so, which Valve Oil's Klipper has its own module for, still does what the recording says.

klipper/test_box_rfid_native.py compares Valve Oil's module with that recording. Both run on the simulated Boxes in
klipper/box_reader_runs.py. QIDI's module sends the same command to a Box on its own firmware and on Valve Oil's, and the
two firmwares answer it differently for a tag it can't open."""
from __future__ import annotations

import hashlib
import json
import unittest

from installer.tests.gcode_flow import printer  # noqa: F401  (puts Klipper's extras on the path)
from installer.tests.gcode_flow.qidi_modules import FIRMWARE, REPLACED, folder, load_replaced
from installer.tests.helpers import REPO_ROOT
from installer.tests.klipper import box_reader_runs as runs, box_sensor

RECORDING = REPO_ROOT / "installer/tests/klipper/box_rfid_recording.json"
MODULE = "extras/box_rfid.so"


def as_text(seen):
    """The recording's file, with one scenario or one kind of block on a line."""
    return "{\n" + ",\n".join(
        json.dumps(part) + ": {\n" + ",\n".join(f"{json.dumps(name)}: {json.dumps(facts)}" for name, facts in
                                               entries.items()) + "\n}"
        for part, entries in seen.items()) + "\n}\n"


class RecordingTests(unittest.TestCase):
    maxDiff = None

    def test_qidis_module_does_what_was_recorded_on_every_printer(self):
        for firmware in {REPLACED[firmware][MODULE]: firmware for firmware in FIRMWARE.values()}.values():
            with self.subTest(firmware=firmware), box_sensor.quiet():
                self.assertEqual(hashlib.sha256((folder() / firmware / MODULE).read_bytes()).hexdigest(),
                                 REPLACED[firmware][MODULE])
                seen = json.loads(json.dumps(runs.record(load_replaced(firmware, "box_rfid"))))
                recorded = json.loads(RECORDING.read_text(encoding="utf-8")) if RECORDING.exists() else None
                if seen != recorded:
                    (REPO_ROOT / "build" / RECORDING.name).write_text(as_text(seen), encoding="utf-8")
                self.assertEqual(seen, recorded, "the new recording is in build/")


if __name__ == "__main__":
    unittest.main()
