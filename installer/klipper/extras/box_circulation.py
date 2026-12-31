# QIDI Box circulation fans for Valve Oil: hysteresis and speed.
#
# QIDI's box_heater_fan runs each USB Box's two circulation fans while the Box
# air (heater_boxN) reads above the fan's heater_temp, 35 C in box.cfg, while
# the Box heats or a slot motor is on, and for 60 s after. It has no
# hysteresis, so a Box held near 35 C, as on top of a printer with a hot
# chamber, switches its fans on and off over and over.
#
# Each second this module sets each fan's heater_temp, which QIDI's fan reads
# each second: the threshold until the air goes above it, then the threshold
# less the hysteresis until the air falls to that. QIDI's fan still decides
# everything else: heating, motors, the run-on and the fan output.
#
# The saved variables vo_box_fan_threshold (35 to 45 C, box.cfg's value when
# unset) and vo_box_fan_hysteresis (0 to 2 C, 0.5 when unset) apply to every
# USB Box at the next check. A value outside its range is ignored and logged.
#
# QIDI runs both fans at full speed. The saved variables
# vo_box<N>_left_fan_speed (fan A, over the left two spools) and
# vo_box<N>_right_fan_speed (fan B), 0 to 100 %, set each fan's speed while
# the NTC sensor on its side of the heating plate reads up to
# vo_box_fan_ramp_start (80 C). From there it rises to full speed at
# vo_box_fan_ramp_full (100 C), and it is at full speed while that sensor
# gives no reading. The operator decides how slow a fan may run, also while the
# Box heats: vo_box_heater_refresh holds the heater back as the plate passes
# 110 C. A fan whose speed was just saved runs for PREVIEW_TIME, so it can be
# heard. Unset, a fan keeps box.cfg's speeds, QIDI's full speed.

import logging
import re

THRESHOLD_VARIABLE = "vo_box_fan_threshold"
HYSTERESIS_VARIABLE = "vo_box_fan_hysteresis"
THRESHOLD_RANGE = (35., 45.)
HYSTERESIS_RANGE = (0., 2.)
DEFAULT_HYSTERESIS = .5
SPEED_VARIABLE = "vo_box%s_%s_fan_speed"
SPEED_RANGE = (0., 100.)
RAMP_START_VARIABLE = "vo_box_fan_ramp_start"
RAMP_FULL_VARIABLE = "vo_box_fan_ramp_full"
RAMP_RANGE = (40., 130.)
DEFAULT_RAMP = (80., 100.)
# The smallest change of speed sent while the plate warms or cools.
SPEED_STEP = .02
PREVIEW_TIME = 20
BOX_FAN = re.compile(r"box_heater_fan heater_fan_([ab])_box(\d+)$")
SIDES = {"a": "left", "b": "right"}
PLATE_SENSOR = "temperature_sensor heater_temp_%s_box%s"
SPEED_ATTRS = ("fan_speed", "idle_speed", "idle_timeout", "last_on")
CHECK_TIME = 1.


class CirculationFan:
    def __init__(self, printer, fan, side, box):
        self.fan = fan
        # box.cfg's threshold, and whether the air went above the one in use.
        self.threshold = fan.heater_temp
        self.warm = False
        self.variable = SPEED_VARIABLE % (box, SIDES[side])
        self.plate = printer.lookup_object(PLATE_SENSOR % (side, box), None)
        self.has_speed = all(isinstance(getattr(fan, attr, None), (int, float))
                             for attr in SPEED_ATTRS)
        if self.has_speed:
            self.configured = (fan.fan_speed, fan.idle_speed)
        else:
            logging.warning("vo_box_circulation: Box %s's %s fan has an"
                            " unexpected layout; speed left alone", box,
                            SIDES[side])
        self.saved = None  # the saved speed at the last check
        self.checked = False

    def update_threshold(self, eventtime, threshold, hysteresis):
        start = self.threshold if threshold is None else threshold
        air = max(heater.get_temp(eventtime)[0] for heater in self.fan.heaters)
        if air > start:
            self.warm = True
        elif air <= start - hysteresis:
            self.warm = False
        self.fan.heater_temp = start - hysteresis if self.warm else start

    def update_speed(self, eventtime, saved, ramp):
        fan = self.fan
        if saved is None:
            if self.saved is not None:
                fan.fan_speed, fan.idle_speed = self.configured
        else:
            low = saved / 100.
            speed = self._curve(eventtime, low, *ramp)
            if (saved != self.saved or speed in (low, 1.)
                    or abs(speed - fan.fan_speed) >= SPEED_STEP):
                fan.fan_speed = fan.idle_speed = speed
        if saved != self.saved and self.checked:
            # QIDI's fan counts last_on up to idle_timeout, a second at a
            # time, and stops there.
            fan.last_on = min(fan.last_on,
                              max(0, fan.idle_timeout - PREVIEW_TIME))
        self.saved = saved
        self.checked = True

    def _curve(self, eventtime, low, start, full):
        if low >= 1.:
            return 1.
        temp = self.plate.get_temp(eventtime)[0] if self.plate else 0.
        # A sensor with no reading gives 0 or NaN.
        if not temp > 0. or temp >= full:
            return 1.
        if temp <= start:
            return low
        return low + (1. - low) * (temp - start) / (full - start)


class BoxCirculation:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.fans = []
        self.ignored = {}
        self.printer.register_event_handler("klippy:ready", self._ready)

    def _ready(self):
        for name, fan in self.printer.lookup_objects("box_heater_fan"):
            match = BOX_FAN.match(name)
            if match and getattr(fan, "heaters", None) \
                    and isinstance(getattr(fan, "heater_temp", None), float):
                self.fans.append(CirculationFan(self.printer, fan,
                                                *match.groups()))
        if self.fans:
            reactor = self.printer.get_reactor()
            # vo-actor: nothing; every check, print or not, sets QIDI's Box
            # heater fan thresholds and speeds from the saved settings.
            reactor.register_timer(self._update, reactor.NOW)

    def _saved(self, variables, name, low, high):
        if name not in variables:
            return None
        value = variables[name]
        try:
            number = float(value)
        except (TypeError, ValueError):
            number = None
        if isinstance(value, bool) or number is None or not low <= number <= high:
            if self.ignored.get(name) != repr(value):
                self.ignored[name] = repr(value)
                logging.warning("vo_box_circulation: %s=%r is not between %g"
                                " and %g; ignored", name, value, low, high)
            return None
        self.ignored.pop(name, None)
        return number

    def _update(self, eventtime):
        variables = getattr(self.printer.lookup_object("save_variables", None),
                            "allVariables", None) or {}
        threshold = self._saved(variables, THRESHOLD_VARIABLE, *THRESHOLD_RANGE)
        hysteresis = self._saved(variables, HYSTERESIS_VARIABLE,
                                 *HYSTERESIS_RANGE)
        if hysteresis is None:
            hysteresis = DEFAULT_HYSTERESIS
        ramp = [default if value is None else value for value, default in zip(
            (self._saved(variables, name, *RAMP_RANGE)
             for name in (RAMP_START_VARIABLE, RAMP_FULL_VARIABLE)),
            DEFAULT_RAMP)]
        for fan in self.fans:
            fan.update_threshold(eventtime, threshold, hysteresis)
            if fan.has_speed:
                fan.update_speed(
                    eventtime,
                    self._saved(variables, fan.variable, *SPEED_RANGE), ramp)
        return eventtime + CHECK_TIME


def load_config(config):
    return BoxCirculation(config)
