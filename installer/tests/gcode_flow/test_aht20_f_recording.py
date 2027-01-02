"""QIDI's compiled aht20_f.so, which Valve Oil's Klipper has its own module for, still does what the recording says.

klipper/test_aht20_f_native.py compares Valve Oil's module with that recording. It needs vo_klippy.so, which these tests'
container doesn't have, while QIDI's file loads only here. Both run on the simulated Box in klipper/box_sensor.py."""
from __future__ import annotations

import hashlib
import json
import unittest

from installer.tests.gcode_flow.printer import FIRMWARE
from installer.tests.gcode_flow.qidi_modules import REPLACED, folder
from installer.tests.helpers import REPO_ROOT
from installer.tests.klipper import box_sensor

RECORDING = REPO_ROOT / "installer/tests/klipper/aht20_f_recording.json"
MODULE = "extras/aht20_f.so"


def as_text(seen):
    """The recording's file, with one conversion or scenario on a line."""
    conversions = ",\n".join(map(json.dumps, seen["conversions"]))
    scenarios = ",\n".join(f"{json.dumps(name)}: {json.dumps(facts)}" for name, facts in seen["scenarios"].items())
    return f'{{"conversions": [\n{conversions}\n], "scenarios": {{\n{scenarios}\n}}}}\n'


class RecordingTests(unittest.TestCase):
    maxDiff = None

    def test_qidis_module_does_what_was_recorded_on_every_printer(self):
        extras = box_sensor.load_extras()
        for path in sorted({REPLACED[firmware][MODULE]: folder() / firmware / MODULE
                            for firmware in FIRMWARE.values()}.values()):
            with self.subTest(path=path), box_sensor.quiet():
                self.assertIn(hashlib.sha256(path.read_bytes()).hexdigest(), {
                    REPLACED[firmware][MODULE] for firmware in FIRMWARE.values()})
                module = box_sensor.load_compiled(path)
                seen = {
                    "conversions": [[*raw, *box_sensor.convert(box_sensor.Box(extras, module).run(2.), *raw)]
                                    for raw in box_sensor.READINGS],
                    "scenarios": {name: box_sensor.observe(box_sensor.Box(extras, module), name)
                                  for name in box_sensor.SCENARIOS},
                }
                recorded = json.loads(RECORDING.read_text(encoding="utf-8")) if RECORDING.exists() else None
                if seen != recorded:
                    (REPO_ROOT / "build" / RECORDING.name).write_text(as_text(seen), encoding="utf-8")
                self.assertEqual(seen, recorded, "the new recording is in build/")


if __name__ == "__main__":
    unittest.main()
