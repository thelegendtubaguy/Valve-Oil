# The beeper for Valve Oil, and M300.
#
# QIDI drives the beeper's buzzer from an on/off pin ([output_pin beeper]),
# so it beeps only at the buzzer's own pitch. Switched on and off at a note's
# frequency, it plays that note. The installer removes QIDI's [output_pin
# beeper], and this module sets the pin in `pin` up as [pwm_cycle_time
# beeper], unless the config still has a beeper section: one the operator
# changed, which the installer leaves, or QIDI's on the Max 4's 01.01.06.03
# and 01.01.06.04, whose [smart_output_pin beeper] needs it. That beeper plays
# every note at the buzzer's own pitch.
#
# M300 [S<Hz>] [P<ms>] plays a note in the G-code stream, as Marlin's does,
# and S0 rests. A note that starts as the one before it ends changes pitch
# with no gap, and one at the same pitch ends the note before it MIN_GAP
# early so the two sound apart. Every note and rest lasts at least MIN_GAP,
# since the beeper's changes are at least that far apart, and a frequency
# outside MIN_HZ to MAX_HZ plays at the nearest end. M300 never raises an
# error, so a song in a print file can't stop the print.
#
# set() is how Valve Oil's modules play the beeper: every change in order, at
# least MIN_GAP after the last, and at least MIN_LEAD ahead of the MCU's
# clock, so none is ever scheduled in the past.
#
# During quiet hours with the beeper silenced (vo_quiet_hours), M300 plays
# nothing and set() sounds no note.

import logging
import math

PWM = "pwm_cycle_time beeper"
ON_OFF = "output_pin beeper"
DEFAULT_HZ = 1000.
DEFAULT_MS = 100.
MIN_HZ = 20.
MAX_HZ = 5000.
# The share of each cycle the buzzer is on.
DUTY = 0.5
MIN_GAP = 0.1
MIN_LEAD = 0.1
# How far ahead of its end a note's stop is sent, unless the next note has
# taken its place.
STOP_LEAD = 0.25
# Notes this close count as starting together.
SAME_TIME = 0.0005
NEVER = 9999999999999999.


class Beeper:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.pin = None
        self.tones = False
        self.hz = 0.
        self.last = 0.
        self.cycle = 0.1
        # A sounding M300 note's stop, not yet sent.
        self.stop_at = None
        # vo-actor: an M300 note's end; turns only the beeper off.
        self.stop_timer = self.reactor.register_timer(self._stop_due)
        pin = config.get("pin", None)
        fileconfig = config.fileconfig
        if pin and not any(fileconfig.has_section(name)
                           for name in (PWM, ON_OFF)):
            fileconfig.add_section(PWM)
            fileconfig.set(PWM, "pin", pin)
            fileconfig.set(PWM, "value", "0")
            fileconfig.set(PWM, "shutdown_value", "0")
            self.printer.load_object(config, PWM)
        self.printer.register_event_handler("klippy:connect", self._connect)

    def _connect(self):
        for name in (PWM, ON_OFF):
            pin = self.printer.lookup_object(name, None)
            if pin is not None and getattr(pin, "mcu_pin", None) is not None:
                self.pin = pin
                self.tones = name == PWM
                break
        try:
            self.gcode.register_command("M300", self.cmd_M300,
                                        desc=self.cmd_M300_help)
        except self.printer.config_error:
            logging.info("vo_beeper: M300 is already defined; keeping it")
        logging.info("vo_beeper: %s", "plays notes" if self.tones else
                     "beeps at one pitch" if self.pin else "no beeper")

    def ready(self):
        return self.pin is not None

    def print_time(self, eventtime):
        return self.pin.mcu_pin.get_mcu().estimated_print_time(eventtime)

    def set(self, print_time, hz):
        """Sounds hz (0 is off) from print_time, or as soon after it as the
        beeper allows, and returns when."""
        if hz and self._muted():
            hz = 0.
        hz = self._pitch(hz)
        if hz == self.hz:
            return self.last
        est = self.print_time(self.reactor.monotonic())
        print_time = max(print_time, est + MIN_LEAD, self.last + MIN_GAP)
        pin = self.pin
        if self.tones:
            cycle = 1. / hz if hz else getattr(pin, "last_cycle_time",
                                                self.cycle)
            pin._set_pin(print_time, DUTY if hz else 0., cycle)
            self.cycle = cycle
        elif hasattr(pin, "gcrq"):
            # Klipper 0.14 and later
            pin.gcrq.send_async_request(hz, print_time)
        else:
            pin._set_pin(print_time, hz)
        self.hz = hz
        self.last = print_time
        return print_time

    def _muted(self):
        quiet = self.printer.lookup_object("vo_quiet_hours", None)
        return quiet is not None and quiet.beeper_muted()

    def _pitch(self, hz):
        if self.tones:
            return min(max(hz, MIN_HZ), MAX_HZ) if hz > 0. else 0.
        return 1. if hz > 0. else 0.

    # ------------------------------------------------------------------ M300
    cmd_M300_help = "Plays a note on the beeper: S<Hz> (0 rests), P<ms>"

    def cmd_M300(self, gcmd):
        hz = max(_number(gcmd.get("S", None), DEFAULT_HZ), 0.)
        length = max(_number(gcmd.get("P", None), DEFAULT_MS) / 1000.,
                     MIN_GAP)
        if self.pin is None or self._muted():
            return
        toolhead = self.printer.lookup_object("toolhead")
        toolhead.register_lookahead_callback(
            lambda print_time: self._note(print_time, hz, length))
        toolhead.dwell(length)

    def _note(self, print_time, hz, length):
        stop_at, self.stop_at = self.stop_at, None
        if stop_at is not None:
            joined = hz and abs(print_time - stop_at) <= SAME_TIME
            if not joined:
                self.set(stop_at, 0.)
            elif self._pitch(hz) == self.hz:
                self.set(stop_at - MIN_GAP, 0.)
        if not hz:
            return
        self.set(print_time, hz)
        self.stop_at = print_time + length
        est = self.print_time(self.reactor.monotonic())
        self.reactor.update_timer(
            self.stop_timer,
            self.reactor.monotonic() + self.stop_at - STOP_LEAD - est)

    def _stop_due(self, eventtime):
        if self.stop_at is None:
            return NEVER
        if self.printer.is_shutdown():
            # The MCU has turned the beeper off itself.
            self.stop_at = None
            return NEVER
        wait = self.stop_at - STOP_LEAD - self.print_time(eventtime)
        if wait > 0.:
            return eventtime + wait
        stop_at, self.stop_at = self.stop_at, None
        self.set(stop_at, 0.)
        return NEVER

    def get_status(self, eventtime):
        # Klipper lists only objects with a status, and Valve Oil UI and the
        # VO screen show the setting only when this module is listed.
        return {}


def _number(value, default):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def load_config(config):
    return Beeper(config)
