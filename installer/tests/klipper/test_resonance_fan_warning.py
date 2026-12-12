"""Valve Oil's Klipper names the fans running when SHAPER_CALIBRATE or TEST_RESONANCES starts."""
from __future__ import annotations

import types
import unittest

from installer.tests.helpers import REPO_ROOT, load_source


def _resonance_tester():
    package = types.ModuleType("extras")
    package.__path__ = []
    return load_source("extras.resonance_tester", REPO_ROOT / "klipper/klippy/extras/resonance_tester.py",
                       stand_ins={"extras": package, "extras.shaper_calibrate": types.ModuleType("shaper_calibrate")})


resonance_tester = _resonance_tester()


class Fan:
    def __init__(self, speed):
        self.speed = speed

    def get_status(self, eventtime):
        return {"speed": self.speed, "rpm": None}


class BrokenFan:
    def get_status(self, eventtime):
        raise RuntimeError("no status")


class Printer:
    def __init__(self, objects):
        self.objects = objects

    def lookup_objects(self, module=None):
        return list(self.objects.items())

    def get_reactor(self):
        return types.SimpleNamespace(monotonic=lambda: 0.)


class Command:
    def __init__(self):
        self.replies = []

    def respond_info(self, message):
        self.replies.append(message)


def warn(objects):
    tester = resonance_tester.ResonanceTester.__new__(resonance_tester.ResonanceTester)
    tester.printer = Printer(objects)
    gcmd = Command()
    tester._warn_running_fans(gcmd)
    return gcmd.replies


class FanWarningTest(unittest.TestCase):
    def test_running_fans_are_named(self):
        # The Max 4's fans: the part fan and the hotend fan running, the side fan off, and the board fan, which runs
        # with the motors, left out.
        replies = warn({
            "fan_generic cooling_fan": Fan(0.4),
            "fan_generic auxiliary_cooling_fan": Fan(0.),
            "heater_fan hotend_fan": Fan(1.),
            "controller_fan board_fan": Fan(0.6),
            "controller_fan chamber_fan": Fan(1.),
            "toolhead": object(),
        })
        self.assertEqual(replies, [
            "Fans running: cooling_fan, hotend_fan. Their vibration can show up in the measurement. For the most"
            " accurate result, turn them off, or let the nozzle cool for the hotend fan, and run the test again."])

    def test_a_plain_fan_section_is_named_fan(self):
        self.assertIn("Fans running: fan.", warn({"fan": Fan(1.)})[0])

    def test_no_warning_when_no_fan_runs(self):
        self.assertEqual(warn({"fan_generic cooling_fan": Fan(0.), "controller_fan board_fan": Fan(0.6)}), [])

    def test_a_fan_without_status_is_skipped(self):
        self.assertEqual(warn({"temperature_fan chamber": BrokenFan(), "fan_generic cooling_fan": Fan(0.)}), [])

    def test_both_commands_warn_before_the_test(self):
        source = (REPO_ROOT / "klipper/klippy/extras/resonance_tester.py").read_text()
        for command in ("def cmd_TEST_RESONANCES", "def cmd_SHAPER_CALIBRATE"):
            body = source[source.index(command):]
            self.assertLess(body.index("self._warn_running_fans(gcmd)"), body.index("self._run_test("), command)


if __name__ == "__main__":
    unittest.main()
