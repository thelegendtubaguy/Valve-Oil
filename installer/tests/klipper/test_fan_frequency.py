from __future__ import annotations

import types
import unittest

from installer.tests.klipper_fakes import load_extra


fan_frequency = load_extra("fan_frequency")
EXHAUST = "fan_generic chamber_circulation_fan"
PART_FAN = "fan_generic cooling_fan"
BOX_FANS = ["box_heater_fan heater_fan_a_box1", "box_heater_fan heater_fan_b_box1", "box_heater_fan heater_fan_a_box2"]
BOARD_FAN = "box_heater_fan board_fan_box1"


class Pwm:
    """Klipper's MCU_pwm, which keeps its cycle time until the MCU is configured."""

    def __init__(self, hardware_pwm=False):
        self._cycle_time, self._hardware_pwm = .01, hardware_pwm

    def setup_cycle_time(self, cycle_time, hardware_pwm=False):
        self._cycle_time, self._hardware_pwm = cycle_time, hardware_pwm


class Printer:
    def __init__(self, variables, hardware_pwm):
        self.handlers = {}
        self.fans = {name: types.SimpleNamespace(fan=types.SimpleNamespace(mcu_fan=Pwm(hardware_pwm)))
                     for name in (EXHAUST, PART_FAN, *BOX_FANS, BOARD_FAN)}
        self.objects = dict(self.fans)
        if variables is not None:
            self.objects["save_variables"] = types.SimpleNamespace(allVariables=variables)

    def register_event_handler(self, event, callback):
        self.handlers[event] = callback

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def lookup_objects(self, module):
        return [(name, obj) for name, obj in self.objects.items() if name.startswith(module + " ")]


def frequencies(variables, hardware_pwm=False):
    """Starts Klippy up to MCU configuration and returns the fans that no longer run at 100 Hz."""
    printer = Printer(variables, hardware_pwm)
    fan_frequency.load_config(types.SimpleNamespace(get_printer=lambda: printer))
    printer.handlers["klippy:mcu_identify"]()
    found = {name: round(1. / fan.fan.mcu_fan._cycle_time, 3) for name, fan in printer.fans.items()}
    return {name: frequency for name, frequency in found.items() if frequency != 100.}


class FanFrequencyTests(unittest.TestCase):
    def test_unset_leaves_every_fan(self):
        for variables in (None, {}):
            self.assertEqual(frequencies(variables), {})

    def test_the_exhaust_fan_has_its_own_frequency(self):
        self.assertEqual(frequencies({"vo_exhaust_fan_frequency": 250}), {EXHAUST: 250.})

    def test_every_boxs_circulation_fans_share_one(self):
        self.assertEqual(frequencies({"vo_box_fan_frequency": 30}), dict.fromkeys(BOX_FANS, 30.))

    def test_values_out_of_range_are_ignored(self):
        for value in (0, 29, 1001, True, "fast", None, float("nan")):
            with self.subTest(value=value), self.assertLogs(level="WARNING"):
                self.assertEqual(frequencies({"vo_exhaust_fan_frequency": value}), {})

    def test_a_fan_on_hardware_pwm_is_left_alone(self):
        with self.assertLogs(level="WARNING"):
            self.assertEqual(frequencies({"vo_exhaust_fan_frequency": 250}, hardware_pwm=True), {})


if __name__ == "__main__":
    unittest.main()
