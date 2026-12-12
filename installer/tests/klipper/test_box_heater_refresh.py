from __future__ import annotations

import unittest

from installer.tests.klipper_fakes import load_extra


box_heater_refresh = load_extra("box_heater_refresh", "extras.vo_box_heater_refresh")


class Pwm:
    """Klipper's MCU_pwm keeps its cycle time and limit until the MCU is configured. Valve Oil's Klipper gives
    every heater upstream's 3 s limit."""

    def __init__(self):
        self.cycle_time = 0.1
        self.max_duration = 3.0

    def setup_cycle_time(self, cycle_time, hardware_pwm=False):
        self.cycle_time = cycle_time

    def setup_max_duration(self, max_duration):
        self.max_duration = max_duration


class Heater:
    def __init__(self, pwm_delay=0.8):
        self.mcu_pwm = Pwm()
        self.pwm_delay = pwm_delay


class Heaters:
    def __init__(self, heaters):
        self.heaters = heaters


class SaveVariables:
    def __init__(self, variables):
        self.allVariables = variables


class Printer:
    def __init__(self, objects):
        self.objects = objects
        self.handlers = {}

    def register_event_handler(self, event, callback):
        self.handlers.setdefault(event, []).append(callback)

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def send_event(self, event):
        for callback in self.handlers.get(event, []):
            callback()


class Config:
    def __init__(self, printer):
        self.printer = printer

    def get_printer(self):
        return self.printer


def configure_mcus(variables, *, box_pwm_delay=0.8):
    """Starts Klippy up to MCU configuration and returns each heater's MCU pin."""
    heaters = {
        "heater_bed": Heater(),
        "chamber": Heater(),
        "heater_box1": Heater(box_pwm_delay),
        "heater_box2": Heater(box_pwm_delay),
    }
    objects = {"heaters": Heaters(heaters)}
    if variables is not None:
        objects["save_variables"] = SaveVariables(variables)
    printer = Printer(objects)
    box_heater_refresh.load_config(Config(printer))
    printer.send_event("klippy:mcu_identify")
    return {name: heater.mcu_pwm for name, heater in heaters.items()}


def mcu_cycle_times(variables, *, box_pwm_delay=0.8):
    return {name: pwm.cycle_time for name, pwm in configure_mcus(variables, box_pwm_delay=box_pwm_delay).items()}


class BoxHeaterLimitTests(unittest.TestCase):
    def test_box_heaters_get_qidis_five_second_limit(self):
        for variables in (None, {"vo_box_heater_pwm_cycle_time": 0.02}):
            with self.subTest(variables=variables):
                limits = {name: pwm.max_duration for name, pwm in configure_mcus(variables).items()}
                self.assertEqual(limits, {"heater_bed": 3.0, "chamber": 3.0, "heater_box1": 5.0, "heater_box2": 5.0})

    def test_unexpected_heater_layout_is_left_alone(self):
        heater = Heater()
        heater.mcu_pwm = object()
        printer = Printer({"heaters": Heaters({"heater_box1": heater})})
        box_heater_refresh.load_config(Config(printer))
        with self.assertLogs(level="WARNING"):
            printer.send_event("klippy:mcu_identify")


class BoxHeaterCycleTimeTests(unittest.TestCase):
    def test_saved_cycle_time_reaches_only_box_heaters(self):
        for value in (0.0167, "0.02", 0.01, 0.1):
            with self.subTest(value=value):
                times = mcu_cycle_times({"vo_box_heater_pwm_cycle_time": value})
                self.assertEqual(times["heater_box1"], float(value))
                self.assertEqual(times["heater_box2"], float(value))
                self.assertEqual(times["heater_bed"], 0.1)
                self.assertEqual(times["chamber"], 0.1)

    def test_box_heaters_keep_stock_cycle_time_without_a_usable_setting(self):
        for variables in (None, {}, {"vo_box_heater_pwm_cycle_time": 0.005},
                          {"vo_box_heater_pwm_cycle_time": 0.5},
                          {"vo_box_heater_pwm_cycle_time": 0},
                          {"vo_box_heater_pwm_cycle_time": True},
                          {"vo_box_heater_pwm_cycle_time": "fast"},
                          {"vo_box_heater_pwm_cycle_time": float("nan")}):
            with self.subTest(variables=variables):
                times = mcu_cycle_times(variables)
                self.assertEqual(set(times.values()), {0.1})

    def test_cycle_time_stays_within_the_sensor_report_time(self):
        times = mcu_cycle_times({"vo_box_heater_pwm_cycle_time": 0.05}, box_pwm_delay=0.02)
        self.assertEqual(times["heater_box1"], 0.1)


if __name__ == "__main__":
    unittest.main()
