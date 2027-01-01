"""vo_beeper: sets QIDI's beeper pin up to play notes when no beeper section is left, and plays M300 notes in the
G-code stream. Every change is in order, at least 100 ms after the last and ahead of the MCU's clock, and the beeper
ends off."""
from __future__ import annotations

import unittest

from installer.tests.klipper_fakes import BeeperPin, ConfigError, Reactor, load_extra

beeper_module = load_extra("beeper")


class FileConfig:
    def __init__(self, sections):
        self.sections = {name: {} for name in sections}

    def has_section(self, name):
        return name in self.sections

    def add_section(self, name):
        if name in self.sections:
            raise ValueError(name)
        self.sections[name] = {}

    def set(self, section, option, value):
        self.sections[section][option] = value


class Config:
    def __init__(self, printer, pin, sections):
        self.printer, self.pin = printer, pin
        self.fileconfig = FileConfig(sections)

    def get_printer(self):
        return self.printer

    def get(self, name, default=None):
        return self.pin if name == "pin" else default


class GCmd:
    def __init__(self, params):
        self.params = params

    def get(self, name, default=None):
        return self.params.get(name, default)


class GCode:
    def __init__(self, defined=()):
        self.commands = {name: object() for name in defined}

    def register_command(self, name, handler, desc=None):
        if name in self.commands:
            raise ConfigError("gcode command %s already registered" % name)
        self.commands[name] = handler

    def command(self, name, **params):
        self.commands[name](GCmd({k: str(v) for k, v in params.items()}))


class Toolhead:
    """Klipper's toolhead between moves: a lookahead callback runs at once at the last move's time, which starts a
    buffer ahead of the MCU's clock, and a dwell moves that time on."""

    BUFFER = 0.25

    def __init__(self, reactor, mcu):
        self.reactor, self.mcu = reactor, mcu
        self.print_time = 0.

    def register_lookahead_callback(self, callback):
        est = self.mcu.estimated_print_time(self.reactor.monotonic())
        self.print_time = max(self.print_time, est + self.BUFFER)
        callback(self.print_time)

    def dwell(self, delay):
        self.print_time += delay


class Printer:
    config_error = ConfigError

    def __init__(self, *, pin=BeeperPin.PWM, sections=None, config_pin="PC2", defined=()):
        self.reactor = Reactor()
        self.gcode = GCode(defined)
        self.beeper = BeeperPin(self.reactor, pin) if pin else None
        self.toolhead = Toolhead(self.reactor, self.beeper.mcu_pin.mcu if self.beeper else None)
        self.objects = {"gcode": self.gcode, "toolhead": self.toolhead}
        self.loaded = []
        self.handlers = {}
        self.shut_down = False
        if sections is None:
            sections = () if pin == BeeperPin.PWM else (self.beeper.section,) if self.beeper else ()
        self.config = Config(self, config_pin, sections)
        self.module = beeper_module.load_config(self.config)
        if self.beeper is not None:
            self.objects[self.beeper.section] = self.beeper
        self.handlers["klippy:connect"]()

    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def load_object(self, config, name):
        self.loaded.append(name)

    def register_event_handler(self, event, handler):
        self.handlers[event] = handler

    def is_shutdown(self):
        return self.shut_down

    def m300(self, **params):
        self.gcode.command("M300", **params)

    def run(self, until):
        reactor = self.reactor
        while True:
            due = [t for t in reactor.timers if t.waketime <= until]
            if not due:
                reactor.now = until
                return
            timer = min(due, key=lambda t: t.waketime)
            reactor.now = max(reactor.now, timer.waketime)
            timer.waketime = timer.callback(reactor.now)

    def changes(self):
        """The beeper's changes as (print time, Hz), 0 for off."""
        return [(pt, round(1. / cycle) if value and cycle else (1 if value else 0))
                for (pt, value, _), cycle in zip(self.beeper.sent, self.beeper.cycles)]


class SetupTest(unittest.TestCase):
    def test_with_no_beeper_section_the_pin_plays_notes(self):
        printer = Printer()
        self.assertEqual(printer.config.fileconfig.sections[beeper_module.PWM],
                         {"pin": "PC2", "value": "0", "shutdown_value": "0"})
        self.assertEqual(printer.loaded, [beeper_module.PWM])
        self.assertTrue(printer.module.tones)

    def test_a_beeper_section_left_in_the_config_is_kept(self):
        for pin, section in ((BeeperPin.ON_OFF, beeper_module.ON_OFF), (BeeperPin.PWM, beeper_module.PWM)):
            with self.subTest(section=section):
                printer = Printer(pin=pin, sections=(section,))
                self.assertEqual(set(printer.config.fileconfig.sections), {section})
                self.assertEqual(printer.loaded, [])
                self.assertTrue(printer.module.ready())
                self.assertEqual(printer.module.tones, pin == BeeperPin.PWM)

    def test_no_pin_and_no_beeper(self):
        printer = Printer(pin=None, config_pin=None)
        self.assertEqual(printer.config.fileconfig.sections, {})
        self.assertFalse(printer.module.ready())
        printer.m300(S=440, P=200)
        self.assertEqual(printer.toolhead.print_time, 0.)

    def test_an_m300_already_defined_is_kept(self):
        printer = Printer(defined=("M300",))
        self.assertIsNot(printer.gcode.commands["M300"], printer.module.cmd_M300)


class M300Test(unittest.TestCase):
    def assert_safe(self, printer):
        sent = printer.beeper.sent
        for (a, _, _), (b, _, _) in zip(sent, sent[1:]):
            self.assertGreaterEqual(b - a, beeper_module.MIN_GAP - 1e-9)
        for print_time, _, host_print_time in sent:
            self.assertGreaterEqual(print_time - host_print_time, beeper_module.MIN_LEAD - 1e-9)
        self.assertEqual(sent[-1][1], 0, "the beeper ends off")

    def test_a_note_plays_its_pitch_for_its_length_and_the_dwell_keeps_time(self):
        printer = Printer()
        printer.m300(S=440, P=500)
        start = printer.toolhead.print_time - .5
        printer.run(110.)
        self.assertEqual(printer.changes(), [(start, 440), (start + .5, 0)])
        self.assertEqual(printer.beeper.sent[0][1], beeper_module.DUTY)
        self.assert_safe(printer)

    def test_notes_back_to_back_change_pitch_with_no_gap(self):
        printer = Printer()
        for hz in (523, 659, 784):
            printer.m300(S=hz, P=200)
        printer.run(110.)
        changes = printer.changes()
        start = changes[0][0]
        self.assertEqual([hz for _, hz in changes], [523, 659, 784, 0])
        for (pt, _), offset in zip(changes, (0., .2, .4, .6)):
            self.assertAlmostEqual(pt, start + offset)
        self.assert_safe(printer)

    def test_the_same_pitch_twice_sounds_as_two_notes(self):
        printer = Printer()
        printer.m300(S=1174, P=400)
        printer.m300(S=1174, P=400)
        printer.run(110.)
        changes = printer.changes()
        start = changes[0][0]
        self.assertEqual([hz for _, hz in changes], [1174, 0, 1174, 0])
        for (pt, _), offset in zip(changes, (0., .3, .4, .8)):
            self.assertAlmostEqual(pt, start + offset)
        self.assert_safe(printer)

    def test_s0_rests(self):
        printer = Printer()
        printer.m300(S=880, P=200)
        printer.m300(S=0, P=300)
        printer.m300(S=880, P=200)
        printer.run(110.)
        changes = printer.changes()
        start = changes[0][0]
        self.assertEqual([hz for _, hz in changes], [880, 0, 880, 0])
        for (pt, _), offset in zip(changes, (0., .2, .5, .7)):
            self.assertAlmostEqual(pt, start + offset)
        self.assert_safe(printer)

    def test_a_note_after_its_stop_went_out_starts_after_it(self):
        printer = Printer()
        printer.m300(S=880, P=300)
        printer.run(printer.reactor.now + 1.)
        printer.m300(S=660, P=300)
        printer.run(110.)
        self.assertEqual([hz for _, hz in printer.changes()], [880, 0, 660, 0])
        self.assert_safe(printer)

    def test_short_or_odd_notes_never_stop_a_print(self):
        printer = Printer()
        printer.m300(S=99999, P=20)
        printer.m300(S=5, P=-4)
        printer.m300(S="abc", P="inf")
        printer.m300()
        printer.run(110.)
        self.assertEqual([hz for _, hz in printer.changes()],
                         [beeper_module.MAX_HZ, beeper_module.MIN_HZ, beeper_module.DEFAULT_HZ, 0,
                          beeper_module.DEFAULT_HZ, 0])
        self.assertAlmostEqual(printer.toolhead.print_time - printer.changes()[0][0], 4 * beeper_module.MIN_GAP)
        self.assert_safe(printer)

    def test_a_shutdown_drops_the_stop(self):
        """Klipper sends nothing to an MCU after a shutdown, which has turned the beeper off itself."""
        printer = Printer()
        printer.m300(S=440, P=500)
        printer.shut_down = True
        printer.run(110.)
        self.assertEqual([hz for _, hz in printer.changes()], [440])

    def test_an_on_off_beeper_beeps_each_note(self):
        printer = Printer(pin=BeeperPin.ON_OFF)
        printer.m300(S=523, P=200)
        printer.m300(S=659, P=200)
        printer.run(110.)
        self.assertEqual([value for _, value, _ in printer.beeper.sent], [1., 0., 1., 0.])
        self.assert_safe(printer)


if __name__ == "__main__":
    unittest.main()
