"""vo_max4_fans: the Max 4's mainboard fan speed from a saved variable. QIDI runs it at 60%, which owners may raise but
never lower."""
from __future__ import annotations

import configparser
import types
import unittest

from installer.tests.helpers import REPO_ROOT, load_source
from installer.tests.klipper_fakes import Reactor, load_extra

max4_fans = load_extra("max4_fans")

# QIDI's Max 4 [heater_fan hotend_fan] and [controller_fan board_fan], firmware 01.01.07.02.
STOCK = """
[save_variables]
filename = ~/printer_data/config/saved_variables.cfg

[heater_fan hotend_fan]
pin:THR:PA15
max_power: 1.0
shutdown_speed:1.0
kick_start_time: 0.5
heater: extruder
heater_temp: 50.0
fan_speed: 1.0
off_below: 0
tachometer_pin:THR:PB5
tachometer_ppr: 2
tachometer_poll_interval: 0.0005

[controller_fan board_fan]
pin:PC9
max_power:1.0
shutdown_speed:1.0
cycle_time:0.01
fan_speed: 0.6
stepper:stepper_z,stepper_z1
"""


class Fan:
    """Klipper's fan.Fan, recording the speeds controller_fan sends."""

    def __init__(self, config):
        self.rpm_error = 0
        self.speeds = []

    def set_speed(self, speed):
        self.speeds.append(speed)

    def get_status(self, eventtime):
        return {"speed": self.speeds[-1] if self.speeds else 0.}


# Klipper's controller_fan as both Klippers have it, which runs at fan_speed while a listed stepper is on or the
# extruder has a target, and at idle_speed for idle_timeout seconds after. QIDI's differs only in passing a print time to set_speed.
controller_fan = load_source(
    "extras.controller_fan", REPO_ROOT / "klipper/klippy/extras/controller_fan.py",
    stand_ins={"extras": types.SimpleNamespace(__path__=[], fan=types.SimpleNamespace(Fan=Fan))})


class Motor:
    def __init__(self):
        self.enabled = False

    def is_motor_enabled(self):
        return self.enabled


class Steppers:
    def __init__(self):
        self.motors = {name: Motor() for name in ("stepper_x", "stepper_y", "stepper_z", "stepper_z1")}

    def get_steppers(self):
        return list(self.motors)

    def lookup_enable(self, name):
        return self.motors[name]


class Heater:
    def get_temp(self, eventtime):
        return 25., 0.


class Printer:
    def __init__(self, variables=None):
        self.reactor = Reactor()
        self.handlers = {}
        self.save_variables = types.SimpleNamespace(allVariables=dict(variables or {}))
        self.scripts = []
        self.objects = {"stepper_enable": Steppers(), "save_variables": self.save_variables,
                        "heaters": types.SimpleNamespace(lookup_heater=lambda name: Heater()),
                        "gcode": types.SimpleNamespace(run_script=self.scripts.append)}

    def get_reactor(self):
        return self.reactor

    def register_event_handler(self, event, callback):
        self.handlers.setdefault(event, []).append(callback)

    def send_event(self, event):
        for callback in self.handlers.get(event, []):
            callback()

    def load_object(self, config, name):
        return self.objects[name]

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)


class Config:
    """Klipper's ConfigWrapper over one parsed config, as both Klippers hand it to each section's module."""

    def __init__(self, printer, fileconfig, section):
        self.printer, self.fileconfig, self.section = printer, fileconfig, section

    def get_printer(self):
        return self.printer

    def get_name(self):
        return self.section

    def has_section(self, section):
        return self.fileconfig.has_section(section)

    def getsection(self, section):
        return Config(self.printer, self.fileconfig, section)

    def get(self, option, default=None):
        return self.fileconfig.get(self.section, option, fallback=default)

    def getfloat(self, option, default=None, minval=None, maxval=None):
        return float(self.get(option, default))

    def getint(self, option, default=None, minval=None):
        return int(self.get(option, default))

    def getlist(self, option, default=None):
        value = self.get(option, None)
        return default if value is None else [item.strip() for item in value.split(",")]


def klipper_config(text=STOCK):
    parser = configparser.RawConfigParser(strict=False, inline_comment_prefixes=(";", "#"))
    parser.read_string(text)
    return parser


def start(variables=None, text=STOCK):
    """Klipper's start: [vo_max4_fans], then the fans as printer.cfg orders them, then connect and ready."""
    printer = Printer(variables)
    fileconfig = klipper_config(text)
    fans = max4_fans.load_config(Config(printer, fileconfig, "vo_max4_fans"))
    printer.objects["vo_max4_fans"] = fans
    board = controller_fan.load_config_prefix(Config(printer, fileconfig, "controller_fan board_fan"))
    printer.objects["controller_fan board_fan"] = board
    printer.send_event("klippy:connect")
    printer.send_event("klippy:ready")
    return printer, fileconfig, fans, board


def run_for(printer, seconds):
    """Runs the reactor's timers in order until `seconds` from now."""
    reactor = printer.reactor
    end = reactor.now + seconds
    while True:
        timer = min(reactor.timers, key=lambda t: t.waketime)
        if timer.waketime > end:
            break
        reactor.now = max(reactor.now, timer.waketime)
        timer.waketime = timer.callback(reactor.now)
    reactor.now = end


class BoardFanSpeedTests(unittest.TestCase):
    """The mainboard fan's speed, applied through Klipper's own controller_fan within a second."""

    def test_unset_keeps_qidis_60_percent(self):
        printer, _, fans, board = start()
        printer.objects["stepper_enable"].motors["stepper_z"].enabled = True
        run_for(printer, 2.)
        self.assertEqual(board.fan.speeds[-1], .6)
        self.assertEqual(fans.get_status()["board_fan_speed"], .6)

    def test_saved_speeds_apply_without_a_restart(self):
        printer, _, fans, board = start()
        printer.objects["stepper_enable"].motors["stepper_z"].enabled = True
        run_for(printer, 2.)
        for percent in (100, 80, 60):
            with self.subTest(percent=percent):
                printer.save_variables.allVariables["vo_board_fan_speed"] = percent
                run_for(printer, 2.)
                self.assertEqual(board.fan.speeds[-1], percent / 100.)
                self.assertEqual(fans.get_status()["board_fan_speed"], percent / 100.)

    def test_saved_speed_at_start_and_idle_follows(self):
        printer, _, _, board = start({"vo_board_fan_speed": 80})
        printer.objects["stepper_enable"].motors["stepper_z"].enabled = True
        run_for(printer, 2.)
        self.assertEqual(board.fan.speeds, [.8])
        # With the Z motors off, QIDI's config leaves idle_speed to follow fan_speed for the 30 s run-on.
        printer.objects["stepper_enable"].motors["stepper_z"].enabled = False
        run_for(printer, 10.)
        self.assertEqual(board.fan.speeds, [.8])
        run_for(printer, 30.)
        self.assertEqual(board.fan.speeds, [.8, 0.])

    def test_a_configured_idle_speed_is_kept(self):
        printer, _, _, board = start({"vo_board_fan_speed": 100},
                                     STOCK.replace("fan_speed: 0.6\n", "fan_speed: 0.6\nidle_speed: 0.3\n"))
        run_for(printer, 2.)
        self.assertEqual((board.fan_speed, board.idle_speed), (1., .3))

    def test_values_outside_60_to_100_keep_the_configured_speed(self):
        for value in (59, 0.8, 0, 101, "fast", True):
            with self.subTest(value=value):
                printer, _, fans, board = start()
                printer.objects["stepper_enable"].motors["stepper_z"].enabled = True
                printer.save_variables.allVariables["vo_board_fan_speed"] = value
                with self.assertLogs(level="WARNING") as logs:
                    run_for(printer, 3.)
                self.assertEqual(len(logs.output), 1)  # once, not every second
                self.assertEqual(board.fan.speeds, [.6])
                self.assertEqual((board.fan_speed, board.idle_speed), (.6, .6))

    def test_removing_the_setting_goes_back_to_the_configured_speed(self):
        printer, _, _, board = start({"vo_board_fan_speed": 90})
        printer.objects["stepper_enable"].motors["stepper_z"].enabled = True
        run_for(printer, 2.)
        del printer.save_variables.allVariables["vo_board_fan_speed"]
        run_for(printer, 2.)
        self.assertEqual(board.fan.speeds, [.9, .6])

    def test_no_board_fan_leaves_nothing_running(self):
        printer = Printer({"vo_board_fan_speed": 80})
        fans = max4_fans.load_config(Config(printer, klipper_config("[save_variables]\nfilename = x\n"),
                                            "vo_max4_fans"))
        printer.send_event("klippy:ready")
        self.assertEqual(printer.reactor.timers, [])
        self.assertEqual(fans.get_status(), {"board_fan_speed": None})


if __name__ == "__main__":
    unittest.main()
