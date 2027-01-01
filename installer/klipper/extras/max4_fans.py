# Max 4 hotend fan pin and mainboard fan speed for Valve Oil.
#
# Some Max 4s have the hotend fan wired to the toolhead board's PB10 instead of
# QIDI's PA15. QIDI's printer.cfg names THR:PA15, and every QIDI package puts
# it back, after which QIDI's speed check (QDE_002_002) shuts Klipper down once
# the nozzle passes 50 C with the fan on the wrong pin.
#
# The saved variable vo_hotend_fan_pin, "thr:pa15" or "thr:pb10" in any case,
# sets [heater_fan hotend_fan] pin in the config Klipper has read, before the
# fan is built. Klipper loads sections in the order they first appear, includes
# in place, and printer.cfg includes vo-macros/*.cfg, where this module's
# section is, long before [heater_fan hotend_fan]. Every other option of the
# fan, its tachometer included, stays as configured. Unset leaves the
# configured pin; any other value is logged and ignored. It applies at
# Klipper's next start. Unset with THR:PB10 in the config, as an owner who
# edited printer.cfg by hand has it, the pin is saved once Klipper is ready,
# so the next QIDI package's printer.cfg doesn't put the fan back on PA15.
#
# The saved variable vo_board_fan_speed sets [controller_fan board_fan]'s
# speed in %, from 60 (QIDI's) to 100, within a second and without a restart.
# controller_fan reads fan_speed at each of its once-a-second checks, and
# idle_speed for the 30 s after, which is set too when it followed fan_speed
# in the config. Unset, or any other value, keeps the configured speeds.

import logging

from .vo_printer_state import saved_variables

PIN_VARIABLE = "vo_hotend_fan_pin"
SPEED_VARIABLE = "vo_board_fan_speed"
HOTEND_FAN = "heater_fan hotend_fan"
BOARD_FAN = "controller_fan board_fan"
PINS = ("THR:PA15", "THR:PB10")
SPEED_RANGE = (60., 100.)
CHECK_TIME = 1.


class Max4Fans:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.board_fan = None
        self.configured = None  # the board fan's (fan_speed, idle_speed)
        self.idle_follows = False
        self.applied = None
        self.ignored = None
        self.adopt = None  # the configured pin to save, while unsaved
        self.status = {"hotend_fan_pin": None, "board_fan_speed": None}
        variables = {}
        if config.has_section("save_variables"):
            save_vars = self.printer.load_object(config, "save_variables")
            variables = getattr(save_vars, "allVariables", None) or {}
        self._set_hotend_pin(config, variables)
        self.printer.register_event_handler("klippy:ready", self._ready)

    def get_status(self, eventtime=None):
        return self.status

    def _set_hotend_pin(self, config, variables):
        fileconfig = config.fileconfig
        if not fileconfig.has_section(HOTEND_FAN):
            logging.info("vo_max4_fans: no [%s]; pin left alone", HOTEND_FAN)
            return
        configured = fileconfig.get(HOTEND_FAN, "pin", fallback=None)
        self.status = dict(self.status, hotend_fan_pin=configured)
        if PIN_VARIABLE not in variables:
            pin = configured.strip().upper() if configured else None
            if pin in PINS[1:]:
                self.adopt = pin.lower()
            return
        value = variables[PIN_VARIABLE]
        pin = value.strip().upper() if isinstance(value, str) else None
        if pin not in PINS:
            logging.warning("vo_max4_fans: %s=%r is not %s; the hotend fan"
                            " stays on %s", PIN_VARIABLE, value,
                            " or ".join(PINS), configured)
            return
        if self.printer.lookup_object(HOTEND_FAN, None) is not None:
            logging.warning("vo_max4_fans: [%s] loaded before [vo_max4_fans];"
                            " the hotend fan stays on %s", HOTEND_FAN,
                            configured)
            return
        fileconfig.set(HOTEND_FAN, "pin", pin)
        self.status = dict(self.status, hotend_fan_pin=pin)
        logging.info("vo_max4_fans: hotend fan on %s (%s in the config)", pin,
                     configured)

    def _ready(self):
        if self.adopt is not None:
            # vo-actor: Klipper start with a hand-edited pin and none saved;
            # only saves the pin.
            self.printer.get_reactor().register_callback(self._adopt_pin)
        fan = self.printer.lookup_object(BOARD_FAN, None)
        if fan is None or not all(isinstance(getattr(fan, attr, None), float)
                                  for attr in ("fan_speed", "idle_speed")):
            logging.info("vo_max4_fans: no %s with fan_speed and idle_speed;"
                         " its speed left alone", BOARD_FAN)
            return
        self.board_fan = fan
        self.configured = (fan.fan_speed, fan.idle_speed)
        self.idle_follows = fan.idle_speed == fan.fan_speed
        self.applied = fan.fan_speed
        self.status = dict(self.status, board_fan_speed=fan.fan_speed)
        reactor = self.printer.get_reactor()
        # vo-actor: nothing; every check, print or not, sets the mainboard
        # fan's speed from the saved setting.
        reactor.register_timer(self._update, reactor.NOW)

    def _adopt_pin(self, eventtime):
        script = "SAVE_VARIABLE VARIABLE=%s VALUE='\"%s\"'" % (PIN_VARIABLE,
                                                              self.adopt)
        try:
            self.printer.lookup_object("gcode").run_script(script)
        except Exception:
            logging.exception("vo_max4_fans: saving %s failed", PIN_VARIABLE)

    def _saved_speed(self):
        """The saved speed as a fraction, or None for the configured one."""
        variables = saved_variables(self.printer)
        if SPEED_VARIABLE not in variables:
            self.ignored = None
            return None
        value = variables[SPEED_VARIABLE]
        try:
            percent = float(value)
        except (TypeError, ValueError):
            percent = None
        if isinstance(value, bool) or percent is None \
                or not SPEED_RANGE[0] <= percent <= SPEED_RANGE[1]:
            if self.ignored != repr(value):
                self.ignored = repr(value)
                logging.warning("vo_max4_fans: %s=%r is not between %g and"
                                " %g %%; the mainboard fan keeps %g %%",
                                SPEED_VARIABLE, value, SPEED_RANGE[0],
                                SPEED_RANGE[1], self.configured[0] * 100.)
            return None
        self.ignored = None
        return percent / 100.

    def _update(self, eventtime):
        speed = self._saved_speed()
        fan_speed, idle_speed = self.configured
        if speed is not None:
            fan_speed = speed
            if self.idle_follows:
                idle_speed = speed
        if fan_speed != self.applied:
            self.board_fan.fan_speed = fan_speed
            self.board_fan.idle_speed = idle_speed
            self.applied = fan_speed
            self.status = dict(self.status, board_fan_speed=fan_speed)
            logging.info("vo_max4_fans: mainboard fan at %g %%",
                         fan_speed * 100.)
        return eventtime + CHECK_TIME


def load_config(config):
    return Max4Fans(config)
