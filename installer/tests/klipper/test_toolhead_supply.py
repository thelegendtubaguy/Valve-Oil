"""vo_toolhead_supply reads the toolhead board's supply from the chip's 1.2 V reference once per Klipper start and leaves
the ADC as Klipper's firmware needs it. Diagnostics finds a supply over 3.6 V in the line it writes (issue #1023)."""
from __future__ import annotations

import types
import unittest

from installer.runtime import diagnostics
from installer.tests.helpers import temp_path
from installer.tests.klipper_fakes import CommandError, Reactor, load_extra

module = load_extra("toolhead_supply")
STRT, JSTRT, JEOC, EOC = 1 << 4, 1 << 3, 1 << 2, 1 << 1
# What Klipper's firmware sets: every sample time at 41.5 cycles, and CR2 with ADON, SWSTART's trigger and TSVREFE.
SMPR1 = 0x924924
CR2 = (1 << 23) | (1 << 20) | (7 << 17) | 1


class Adc:
    """The chip's ADC, which converts the reference to `counts` when its injected conversion starts."""

    def __init__(self, counts):
        self.counts = list(counts)
        self.converts = True
        self.regs = {module.SR: STRT | EOC, module.CR2: CR2, module.SMPR1: SMPR1, module.JSQR: 0, module.JDR1: 0}

    def read(self, args):
        return {"val": self.regs[args[1]]}

    def write(self, args):
        _order, addr, value = args
        if addr == module.SR:
            # Its flags are cleared by writing 0, and stay as they are with 1.
            self.regs[addr] &= value
            return
        if addr == module.CR2:
            assert not value & module.SWSTART, "started a conversion of Klipper's"
            assert value != self.regs[addr], "CR2 written unchanged starts a conversion of Klipper's"
            if value & module.JSWSTART and self.converts:
                assert self.regs[module.JSQR] == 17 << 15
                self.regs[module.JDR1] = self.counts.pop(0)
                self.regs[module.SR] |= JEOC | JSTRT
                value &= ~module.JSWSTART
        self.regs[addr] = value


class Printer:
    command_error = CommandError

    def __init__(self, counts, chip="stm32f103xe"):
        self.reactor, self.adc, self.handlers = Reactor(), Adc(counts), {}
        self.state, self.target, self.shutdown = "standby", 0., False
        heater = types.SimpleNamespace(get_temp=lambda eventtime: (30.6, self.target))
        self.objects = {
            "mcu THR": types.SimpleNamespace(
                get_constants=lambda: {"MCU": chip},
                lookup_query_command=lambda *formats: types.SimpleNamespace(send=self.adc.read),
                lookup_command=lambda form: types.SimpleNamespace(send=self.adc.write)),
            "heaters": types.SimpleNamespace(heaters={"extruder": heater}),
            "print_stats": types.SimpleNamespace(get_status=lambda eventtime: {"state": self.state}),
            "extruder": types.SimpleNamespace(get_status=lambda eventtime: {"temperature": 30.6}),
            "temperature_sensor Toolhead_MCU": types.SimpleNamespace(
                get_status=lambda eventtime: {"temperature": 89.}),
        }
        self.supply = module.load_config(types.SimpleNamespace(get_printer=lambda: self))
        self.handlers["klippy:ready"]()

    def get_reactor(self):
        return self.reactor

    def register_event_handler(self, event, handler):
        self.handlers[event] = handler

    def lookup_object(self, name, *default):
        return self.objects.get(name, *default) if default else self.objects[name]

    def is_shutdown(self):
        return self.shutdown

    def run(self, seconds):
        end = self.reactor.now + seconds
        while self.reactor.timers:
            timer = min(self.reactor.timers, key=lambda t: t.waketime)
            if timer.waketime > end:
                break
            self.reactor.now = timer.waketime
            timer.waketime = timer.callback(self.reactor.now)
        self.reactor.now = end


def found(line):
    path = temp_path("vo-supply-") / "klippy.log"
    path.write_text(f"2026-12-30 12:00:00 - {line}\n")
    return [finding["meaning"] for finding in diagnostics.check([path])["findings"]]


class ToolheadSupplyTest(unittest.TestCase):
    def measured(self, printer):
        with self.assertLogs(level="INFO") as logs:
            printer.run(3600)
        [record] = logs.records
        return record.getMessage()

    def test_a_high_supply_is_logged_and_diagnostics_finds_it(self) -> None:
        # One reading far off changes nothing.
        printer = Printer([1202, 1203, 1201, 1202, 4095, 1202, 1200, 1202, 1204])
        line = self.measured(printer)
        self.assertEqual(line, "vo_toolhead_supply: the toolhead board's 3.3 V supply reads high, 4.09 V (1.2 V "
                               "reference 1202 of 4095, temperature_sensor Toolhead_MCU 89.0 C, extruder 30.6 C)")
        self.assertEqual(printer.supply.get_status(), {"volts": 4.09})
        self.assertEqual(found(line), ["The toolhead board's 3.3 V supply reads about 4.1 V. The board may be faulty "
                                       "and cause incorrect temperature readings."])

    def test_a_normal_supply_is_logged_and_diagnostics_lists_nothing(self) -> None:
        printer = Printer([1475] * 9)
        line = self.measured(printer)
        self.assertIn("supply reads 3.33 V (1.2 V reference 1475 of 4095", line)
        self.assertEqual(found(line), [])

    def test_klippers_own_conversions_are_left_alone(self) -> None:
        printer = Printer([1475] * 9)
        self.measured(printer)
        regs = printer.adc.regs
        self.assertEqual(regs[module.SR] & (STRT | EOC), STRT | EOC)
        # Every channel but the reference keeps its sample time, and the ADC its trigger and power bits.
        self.assertEqual(regs[module.SMPR1] & ~(7 << 21), SMPR1 & ~(7 << 21))
        self.assertEqual(regs[module.CR2] & CR2, CR2)

    def test_it_waits_for_a_print_and_the_heaters(self) -> None:
        printer = Printer([1475] * 9)
        printer.state = "paused"
        printer.run(600)
        printer.state, printer.target = "complete", 60.
        printer.run(600)
        self.assertEqual(printer.supply.get_status(), {"volts": None})
        printer.target = 0.
        self.assertIn("3.33 V", self.measured(printer))

    def test_a_failed_reading_is_logged_once_and_klipper_carries_on(self) -> None:
        printer = Printer([])
        printer.adc.converts = False
        self.assertIn("check failed", self.measured(printer))
        self.assertEqual(printer.supply.get_status(), {"volts": None})

    def test_another_chip_or_a_stopped_klipper_isnt_read(self) -> None:
        self.assertEqual(Printer([], chip="stm32g431xx").reactor.timers, [])
        printer = Printer([])
        printer.shutdown = True
        with self.assertNoLogs():
            printer.run(3600)


if __name__ == "__main__":
    unittest.main()
