"""vo_hotend_fan: the hotend fan's pin and speed check from saved variables, on every printer.

A hotend fan on THR:PB10 instead of QIDI's pin, or one with two wires, which reports no speed, makes QIDI's speed check
shut Klipper down (QDE_002_002) once the nozzle is hot, and each QIDI package puts printer.cfg back.
"""
from __future__ import annotations

import shutil
import types
import unittest

from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter, installed_printer_data
from installer.tests.gcode_flow.qidi import BoxSetup
from installer.tests.helpers import REPO_ROOT, load_source, temp_path
from installer.tests.klipper.test_max4_fans import STOCK, Config, Printer, klipper_config, run_for
from installer.tests.klipper_fakes import load_extra

hotend_fan = load_extra("hotend_fan")
FAN = "heater_fan hotend_fan"
TACHOMETER = ("tachometer_pin", "tachometer_ppr", "tachometer_poll_interval")
STOCK_PINS = {"max4": "THR:PA15", "plus5": "THR:PA11", "q2": "THR:PA11", "smart5": "THR:PA11"}
TWO_WIRES = "".join(line for line in STOCK.splitlines(keepends=True) if not line.startswith("tachometer_"))
# An owner's fan with two wires on THR:PB10, as it was in their printer.cfg before Valve Oil.
OWN_FAN = b"""[heater_fan hotend_fan]
pin: THR:PB10
max_power: 1.0
shutdown_speed: 0
cycle_time: 0.010
hardware_pwm: False
kick_start_time: 0.100
heater: extruder
heater_temp: 50.0
fan_speed: 1.0
off_below: 0

"""
SECOND_FAN = "\n[fan_generic fan_2]\npin:%s\n"


def start(variables=None, text=STOCK, stock_pin="THR:PA15"):
    """Klipper's start as far as [vo_hotend_fan], which loads before the fan, then ready and what it saves."""
    printer = Printer(variables)
    fileconfig = klipper_config(text + "\n[vo_hotend_fan]\nstock_pin: %s\n" % (stock_pin,))
    module = hotend_fan.load_config(Config(printer, fileconfig, "vo_hotend_fan"))
    printer.send_event("klippy:ready")
    for callback in printer.reactor.callbacks:
        callback(printer.reactor.now)
    return printer, fileconfig, module


def pin(variables, text=STOCK, stock_pin="THR:PA15"):
    _, fileconfig, module = start(variables, text, stock_pin)
    configured = fileconfig.get(FAN, "pin")
    assert module.get_status()["pin"] == configured
    return configured


class PinTests(unittest.TestCase):
    def test_pb10_moves_the_fan_and_changes_nothing_else(self):
        _, fileconfig, module = start({"vo_hotend_fan_pin": "thr:pb10"})
        self.assertEqual(module.get_status(), {"stock_pin": "THR:PA15", "pin": "THR:PB10", "speed_check": True})
        expected = dict(klipper_config().items(FAN), pin="THR:PB10")
        self.assertEqual(dict(fileconfig.items(FAN)), expected)

    def test_each_printers_own_pin_and_hand_typed_case(self):
        for stock_pin in ("THR:PA15", "THR:PA11"):
            stock = STOCK.replace("THR:PA15", stock_pin)
            edited = STOCK.replace("THR:PA15", "THR:PB10")
            with self.subTest(stock_pin=stock_pin):
                self.assertEqual(pin({"vo_hotend_fan_pin": stock_pin.lower()}, edited, stock_pin), stock_pin)
                self.assertEqual(pin({"vo_hotend_fan_pin": " THR:PB10 "}, stock, stock_pin), "THR:PB10")
                self.assertEqual(pin({}, stock, stock_pin), stock_pin)
                self.assertEqual(pin({}, edited, stock_pin), "THR:PB10")

    def test_other_values_are_ignored_and_logged(self):
        # Another printer's pin too.
        for value in ("thr:pa11", "thr:pa0", "PB10", "thr:pb10!", 1, None, ["thr:pb10"]):
            with self.subTest(value=value), self.assertLogs(level="WARNING") as logs:
                self.assertEqual(pin({"vo_hotend_fan_pin": value}), "THR:PA15")
            self.assertIn("vo_hotend_fan_pin", logs.output[0])

    def test_a_pin_another_section_uses_is_left_alone(self):
        # Klipper doesn't start with a pin used twice.
        for used in ("THR:PB10", "!THR:PB10", "THR: PB10", "thr:pb10"):
            with self.subTest(used=used), self.assertLogs(level="WARNING") as logs:
                self.assertEqual(pin({"vo_hotend_fan_pin": "thr:pb10"}, STOCK + SECOND_FAN % (used,)), "THR:PA15")
            self.assertIn("fan_generic fan_2", logs.output[0])
        for other in ("PB10", "THR:PB1", "THR:PB100", "mcu_THR:PB10"):
            with self.subTest(other=other):
                self.assertEqual(pin({"vo_hotend_fan_pin": "thr:pb10"}, STOCK + SECOND_FAN % (other,)), "THR:PB10")
        # The Q2's stock config lists its hotend fan pin as one that may be shared.
        listed = STOCK + "\n[duplicate_pin_override]\npins:\n  THR:PB10\n"
        self.assertEqual(pin({"vo_hotend_fan_pin": "thr:pb10"}, listed), "THR:PB10")

    def test_a_fan_built_first_is_left_alone(self):
        printer = Printer({"vo_hotend_fan_pin": "thr:pb10", "vo_hotend_fan_speed_check": 0})
        printer.objects[FAN] = object()
        fileconfig = klipper_config(STOCK + "\n[vo_hotend_fan]\nstock_pin: THR:PA15\n")
        with self.assertLogs(level="WARNING"):
            hotend_fan.load_config(Config(printer, fileconfig, "vo_hotend_fan"))
        self.assertEqual(dict(fileconfig.items(FAN)), dict(klipper_config().items(FAN)))

    def test_no_hotend_fan_changes_nothing(self):
        printer, _, module = start({"vo_hotend_fan_pin": "thr:pb10"}, "[save_variables]\nfilename = x\n")
        self.assertEqual(module.get_status(), {"stock_pin": "THR:PA15", "pin": None, "speed_check": None})
        self.assertEqual(printer.scripts, [])


class SpeedCheckTests(unittest.TestCase):
    def checked(self, variables, text=STOCK):
        _, fileconfig, module = start(variables, text)
        kept = {option for option in TACHOMETER if fileconfig.has_option(FAN, option)}
        self.assertIn(kept, (set(), set(TACHOMETER)))
        self.assertEqual(module.get_status()["speed_check"], bool(kept))
        return bool(kept)

    def test_only_a_value_that_says_off_turns_it_off(self):
        for value in (0, "0", "off", "False", False):
            with self.subTest(value=value):
                self.assertFalse(self.checked({"vo_hotend_fan_speed_check": value}))
        for value in (1, "on", True, None, "", "maybe", 2):
            with self.subTest(value=value):
                self.assertTrue(self.checked({"vo_hotend_fan_speed_check": value}))
        self.assertTrue(self.checked({}))

    def test_it_is_turned_off_on_either_pin(self):
        for saved in ("thr:pa15", "thr:pb10"):
            self.assertFalse(self.checked({"vo_hotend_fan_pin": saved, "vo_hotend_fan_speed_check": 0}))

    def test_it_stays_on_when_the_saved_pin_is_not_in_use(self):
        # The fan may then not be on the pin Klipper runs, and nothing else would notice it isn't turning.
        for saved, text in (("thr:pa0", STOCK), ("thr:pb10", STOCK + SECOND_FAN % ("THR:PB10",))):
            with self.subTest(saved=saved), self.assertLogs(level="WARNING"):
                self.assertTrue(self.checked({"vo_hotend_fan_pin": saved, "vo_hotend_fan_speed_check": 0}, text))


class HandEditedConfigTests(unittest.TestCase):
    """What an owner changed in printer.cfg is saved, since QIDI's next package puts printer.cfg back."""

    PIN = "SAVE_VARIABLE VARIABLE=vo_hotend_fan_pin VALUE='\"thr:pb10\"'"
    CHECK = "SAVE_VARIABLE VARIABLE=vo_hotend_fan_speed_check VALUE=0"

    def test_edits_are_saved_while_nothing_is(self):
        moved = STOCK.replace("pin:THR:PA15", "pin: thr:pb10")
        moved_two_wires = TWO_WIRES.replace("pin:THR:PA15", "pin: thr:pb10")
        for variables, text, saved in (
                ({}, STOCK, []), ({}, moved, [self.PIN]), ({}, TWO_WIRES, [self.CHECK]),
                ({}, moved_two_wires, [self.PIN, self.CHECK]),
                ({"vo_hotend_fan_pin": "thr:pa15"}, moved, []), ({"vo_hotend_fan_pin": "x"}, moved, []),
                ({"vo_hotend_fan_speed_check": 1}, TWO_WIRES, [])):
            with self.subTest(variables=variables, saved=saved):
                self.assertEqual(start(variables, text)[0].scripts, saved)


class KlipperSpeedCheckTests(unittest.TestCase):
    """Klipper's own heater_fan and fan, with a hotend fan that reports no speed, and the nozzle hot."""

    def shutdown(self, variables):
        printer, fileconfig, _ = start(variables)
        reactor, shutdowns, pwm = printer.reactor, [], []
        heater = types.SimpleNamespace(get_temp=lambda eventtime: (210., 210.), get_name=lambda: "extruder",
                                       target_temp=210., set_temp=lambda degrees: None)
        mcu = types.SimpleNamespace(estimated_print_time=lambda eventtime: eventtime)
        mcu_pwm = types.SimpleNamespace(get_mcu=lambda: mcu, setup_max_duration=lambda duration: None,
                                        setup_cycle_time=lambda cycle_time, hardware_pwm: None,
                                        setup_start_value=lambda start_value, shutdown_value: None,
                                        set_pwm=lambda print_time, value: pwm.append(value))
        pins = []
        printer.invoke_shutdown = shutdowns.append
        printer.objects["heaters"] = types.SimpleNamespace(lookup_heater=lambda name: heater)
        printer.objects["toolhead"] = types.SimpleNamespace(
            get_extruder=lambda: types.SimpleNamespace(get_heater=lambda: heater))
        printer.objects["gcode"].respond_info = lambda message: None
        printer.objects["pins"] = types.SimpleNamespace(
            setup_pin=lambda kind, name: pins.append(name) or mcu_pwm)

        class Queue:
            def __init__(self, config, mcu, callback):
                self.callback = callback

            def send_async_request(self, value, print_time=None):
                result = self.callback(reactor.now, value)
                if result and result[0] == "repeat":
                    self.callback(result[1], value)

        class Options(Config):
            def getfloat(self, option, default=None, minval=None, maxval=None, above=None, below=None):
                return float(self.get(option, default))

            def getboolean(self, option, default=None):
                return self.fileconfig.getboolean(self.section, option, fallback=default)

        extras = REPO_ROOT / "klipper/klippy/extras"
        fan = load_source("extras.fan", extras / "fan.py", stand_ins={"extras": types.SimpleNamespace(
            __path__=[], output_pin=types.SimpleNamespace(GCodeRequestQueue=Queue),
            pulse_counter=types.SimpleNamespace(FrequencyCounter=lambda *args: types.SimpleNamespace(
                get_frequency=lambda: 0.)))})
        heater_fan = load_source("extras.heater_fan", extras / "heater_fan.py",
                                 stand_ins={"extras": types.SimpleNamespace(__path__=[], fan=fan)})
        printer.handlers.clear()
        heater_fan.load_config_prefix(Options(printer, fileconfig, FAN))
        printer.send_event("klippy:ready")
        run_for(printer, 60.)
        self.assertEqual(pwm[-1], 1.)
        return pins, [message.split(";")[0] for message in shutdowns]

    def test_a_fan_without_a_speed_wire_runs_with_the_check_off(self):
        self.assertEqual(self.shutdown({"vo_hotend_fan_pin": "thr:pb10"}), (["THR:PB10"], ["Code:QDE_002_002"]))
        self.assertEqual(self.shutdown({"vo_hotend_fan_pin": "thr:pb10", "vo_hotend_fan_speed_check": 0}),
                         (["THR:PB10"], []))
        self.assertEqual(self.shutdown({"vo_hotend_fan_speed_check": 0}), (["THR:PA15"], []))


class InstalledConfigTests(unittest.TestCase):
    """Valve Oil installed on each printer's newest stock config, read with Klipper's own config reader and loaded in
    Klipper's section order."""

    def test_every_printer_sets_its_fan_before_it_loads(self):
        self.assertEqual(set(STOCK_PINS), {*FIRMWARE, "q2"})
        for printer_id, stock_pin in STOCK_PINS.items():
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup())
                fan = printer.config.getsection(FAN)
                self.assertEqual(fan.get("pin"), stock_pin)
                self.assertEqual(printer.status("vo_hotend_fan"),
                                 {"stock_pin": stock_pin, "pin": stock_pin, "speed_check": True})

                printer = FlowPrinter(printer_id, box=BoxSetup(), variables={
                    "vo_hotend_fan_pin": "thr:pb10", "vo_hotend_fan_speed_check": 0})
                order = list(printer.objects)
                self.assertLess(order.index("vo_hotend_fan"), order.index(FAN))
                fan = printer.config.getsection(FAN)
                self.assertEqual(fan.get("pin"), "THR:PB10")
                self.assertEqual([option for option in TACHOMETER if fan.get(option, None) is not None], [])

    def test_a_hand_edited_fan_is_saved_and_outlasts_a_qidi_package(self):
        data = temp_path("own-hotend-fan-") / "printer_data"
        shutil.copytree(installed_printer_data("q2"), data, symlinks=True)
        BoxSetup().write_config(data / "config")
        printer_cfg = data / "config/printer.cfg"
        stock = printer_cfg.read_bytes()
        head, _, rest = stock.partition(b"[heater_fan hotend_fan]")
        _, bracket, tail = rest.partition(b"[")
        printer_cfg.write_bytes(head + OWN_FAN + bracket + tail)
        printer = FlowPrinter("q2", box=BoxSetup(), printer_data=data)
        printer.reactor.advance(printer.reactor.monotonic() + 1.)
        saved = printer.objects["save_variables"].allVariables
        self.assertEqual((saved["vo_hotend_fan_pin"], saved["vo_hotend_fan_speed_check"]), ("thr:pb10", 0))

        (printer.root / "config/printer.cfg").write_bytes(stock)
        printer = FlowPrinter("q2", box=BoxSetup(), printer_data=printer.root)
        self.assertEqual(printer.status("vo_hotend_fan"),
                         {"stock_pin": "THR:PA11", "pin": "THR:PB10", "speed_check": False})


if __name__ == "__main__":
    unittest.main()
