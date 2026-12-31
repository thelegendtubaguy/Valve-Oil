"""Toolhead_MCU never stops Klipper, however far off the toolhead chip reads. A Q2's read about 88 C cold and passed
100 C in a print, and Klipper stopped the print (issue #1023). The sensor is Klipper's own, on the installed config."""
from __future__ import annotations

import configparser
import types
import unittest

from installer.tests.helpers import REPO_ROOT, load_source
from installer.tests.klipper_fakes import KLIPPY

SENSOR = "temperature_sensor Toolhead_MCU"
adc_temperature = types.SimpleNamespace(
    HelperTemperatureDiagnostics=lambda *args: types.SimpleNamespace(setup_diag_minmax=lambda *limits: None))
temperature_mcu = load_source("vo_test_toolhead.temperature_mcu", KLIPPY / "extras/temperature_mcu.py", stand_ins={
    "mcu": types.ModuleType("mcu"), "vo_test_toolhead": types.SimpleNamespace(adc_temperature=adc_temperature),
    "vo_test_toolhead.adc_temperature": adc_temperature})
temperature_sensor = load_source("vo_test_toolhead_sensor", KLIPPY / "extras/temperature_sensor.py")


class Adc:
    """The chip's ADC channel. The board stops Klipper on a value outside the range it's given."""

    def get_mcu(self):
        return types.SimpleNamespace(get_constants=lambda: {"MCU": "stm32f103xe"}, get_name=lambda: "THR",
                                     lookup_query_command=lambda *args: None)

    def setup_adc_callback(self, callback):
        self.callback = callback

    def setup_adc_sample(self, *args, minval=0., maxval=1., range_check_count=0):
        self.low, self.high = minval, maxval

    def read(self, reading):
        # Klipper takes 1.43 V of 3.3 V as 25 C, and 4.3 mV less for each degree more.
        value = (1.43 - (reading - 25.) * .0043) / 3.3
        if not self.low <= value <= self.high:
            raise AssertionError("MCU 'THR' shutdown: ADC out of range")
        self.callback([(0., value)])


class Config:
    def __init__(self, printer):
        parser = configparser.RawConfigParser()
        parser.read(REPO_ROOT / "installer/klipper/macros/temperatures.cfg")
        self.printer, self.options = printer, dict(parser.items(SENSOR))

    def get_printer(self):
        return self.printer

    def get_name(self):
        return SENSOR

    def get(self, name, default=None):
        return self.options.get(name, default)

    def getfloat(self, name, default=None, **limits):
        return float(self.options[name]) if name in self.options else default


class ToolheadMcuSensorTest(unittest.TestCase):
    def test_no_reading_stops_klipper(self) -> None:
        adc, handlers = Adc(), {}
        objects = {"pins": types.SimpleNamespace(setup_pin=lambda kind, pin: adc),
                   "heaters": types.SimpleNamespace(setup_sensor=temperature_mcu.PrinterTemperatureMCU,
                                                    register_sensor=lambda *args: None)}
        printer = types.SimpleNamespace(
            lookup_object=objects.__getitem__, load_object=lambda config, name: objects[name],
            get_start_args=dict, register_event_handler=handlers.__setitem__)
        sensor = temperature_sensor.load_config_prefix(Config(printer))
        handlers["klippy:mcu_identify"]()
        for reading in (-40., 28., 100.1, 150., 250.):
            with self.subTest(reading=reading):
                adc.read(reading)
                self.assertAlmostEqual(sensor.get_status(0.)["temperature"], reading, places=1)


if __name__ == "__main__":
    unittest.main()
