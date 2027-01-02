# Hotend fan pin and speed check for Valve Oil.
#
# QIDI's printer.cfg has the hotend fan on THR:PA15 on the Max 4 and THR:PA11 on
# the other printers. Some Max 4s have it wired to THR:PB10, and fan swaps on
# the Q2 put it there, on a header with two pins, so the fan reports no speed.
# QIDI's speed check (QDE_002_002) shuts Klipper down once the nozzle is hot
# when the fan is on the other pin or reports no speed, and every QIDI package
# puts printer.cfg back.
#
# The saved variable vo_hotend_fan_pin, this section's stock_pin or THR:PB10 in
# any case, sets [heater_fan hotend_fan] pin in the config Klipper has read,
# before the fan is built. vo_hotend_fan_speed_check at 0 takes the fan's
# tachometer options out of it, and with them the check. Klipper loads sections
# in the order they first appear, includes in place, and printer.cfg includes
# vo-macros/*.cfg, where this module's section is, long before
# [heater_fan hotend_fan]. Every other option of the fan stays as configured.
# Both apply at Klipper's next start.
#
# A pin another section uses is left alone, since Klipper doesn't start with a
# pin used twice, and nothing could change the setting back then. The speed
# check stays on whenever the saved pin can't be set, since the fan may not be
# on the pin that's left.
#
# Unset, the fan stays as configured. An owner who edited printer.cfg by hand,
# for THR:PB10 or to take the tachometer out, has that saved once Klipper is
# ready, so the next QIDI package's printer.cfg doesn't undo it.

import logging
import re

PIN_VARIABLE = "vo_hotend_fan_pin"
CHECK_VARIABLE = "vo_hotend_fan_speed_check"
HOTEND_FAN = "heater_fan hotend_fan"
SECOND_PIN = "THR:PB10"
TACHOMETER_OPTIONS = ("tachometer_pin", "tachometer_ppr",
                      "tachometer_poll_interval")
FALSE_WORDS = ("0", "false", "no", "off", "disable", "disabled")


class HotendFan:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.stock_pin = config.get("stock_pin").strip().upper()
        self.pins = (self.stock_pin, SECOND_PIN)
        self.adopt = []  # what printer.cfg has to save, while unsaved
        self.status = {"stock_pin": self.stock_pin, "pin": None,
                       "speed_check": None}
        variables = {}
        if config.has_section("save_variables"):
            save_vars = self.printer.load_object(config, "save_variables")
            variables = getattr(save_vars, "allVariables", None) or {}
        self._configure(config.fileconfig, variables)
        self.printer.register_event_handler("klippy:ready", self._ready)

    def get_status(self, eventtime=None):
        return self.status

    def _configure(self, fileconfig, variables):
        if not fileconfig.has_section(HOTEND_FAN):
            logging.info("vo_hotend_fan: no [%s]; nothing set", HOTEND_FAN)
            return
        built = self.printer.lookup_object(HOTEND_FAN, None) is not None
        if built and (PIN_VARIABLE in variables
                      or CHECK_VARIABLE in variables):
            logging.warning("vo_hotend_fan: [%s] loaded before"
                            " [vo_hotend_fan]; the fan stays as configured",
                            HOTEND_FAN)
        placed = self._set_pin(fileconfig, variables, built)
        self._set_speed_check(fileconfig, variables, placed and not built)
        self.status = dict(
            self.status, pin=fileconfig.get(HOTEND_FAN, "pin", fallback=None),
            speed_check=fileconfig.has_option(HOTEND_FAN, "tachometer_pin"))

    def _set_pin(self, fileconfig, variables, built):
        """Whether the fan is on the pin that's saved, or none is saved."""
        configured = fileconfig.get(HOTEND_FAN, "pin", fallback=None)
        if PIN_VARIABLE not in variables:
            if configured and configured.strip().upper() == SECOND_PIN:
                self.adopt.append((PIN_VARIABLE,
                                   "'\"%s\"'" % (SECOND_PIN.lower(),)))
            return True
        value = variables[PIN_VARIABLE]
        pin = value.strip().upper() if isinstance(value, str) else None
        if pin not in self.pins:
            logging.warning("vo_hotend_fan: %s=%r is not %s; the hotend fan"
                            " stays on %s", PIN_VARIABLE, value,
                            " or ".join(self.pins), configured)
            return False
        if built:
            return False
        user = self._pin_user(fileconfig, pin)
        if user is not None:
            logging.warning("vo_hotend_fan: [%s] uses %s; the hotend fan"
                            " stays on %s", user, pin, configured)
            return False
        fileconfig.set(HOTEND_FAN, "pin", pin)
        logging.info("vo_hotend_fan: hotend fan on %s (%s in the config)",
                     pin, configured)
        return True

    def _pin_user(self, fileconfig, pin):
        """The section other than the hotend fan's that uses `pin`, if any."""
        chip, name = pin.split(":")
        uses = re.compile(r"(?<!\w)%s\s*:\s*%s(?!\w)" % (chip, name),
                          re.IGNORECASE)
        for section in fileconfig.sections():
            # [duplicate_pin_override] lists pins without using them.
            if section in (HOTEND_FAN, "duplicate_pin_override",
                           "vo_hotend_fan"):
                continue
            for option in fileconfig.options(section):
                if option.endswith(("pin", "pins")) \
                        and uses.search(fileconfig.get(section, option) or ""):
                    return section
        return None

    def _set_speed_check(self, fileconfig, variables, can_turn_off):
        reports = fileconfig.has_option(HOTEND_FAN, "tachometer_pin")
        if CHECK_VARIABLE not in variables:
            if not reports:
                self.adopt.append((CHECK_VARIABLE, "0"))
            return
        # Only a value that says off turns the check off.
        if str(variables[CHECK_VARIABLE]).strip().lower() not in FALSE_WORDS:
            if not reports:
                logging.warning("vo_hotend_fan: [%s] has no tachometer_pin;"
                                " its speed isn't checked", HOTEND_FAN)
            return
        if not can_turn_off:
            if reports:
                logging.warning("vo_hotend_fan: the hotend fan's speed is"
                                " still checked, since its saved pin isn't"
                                " in use")
            return
        for option in TACHOMETER_OPTIONS:
            fileconfig.remove_option(HOTEND_FAN, option)
        logging.info("vo_hotend_fan: the hotend fan's speed isn't checked")

    def _ready(self):
        if self.adopt:
            # vo-actor: Klipper start with a hand-edited fan and nothing
            # saved for it; only saves what the config has.
            self.printer.get_reactor().register_callback(self._save_adopted)

    def _save_adopted(self, eventtime):
        gcode = self.printer.lookup_object("gcode")
        for variable, value in self.adopt:
            try:
                gcode.run_script("SAVE_VARIABLE VARIABLE=%s VALUE=%s"
                                 % (variable, value))
            except Exception:
                logging.exception("vo_hotend_fan: saving %s failed", variable)


def load_config(config):
    return HotendFan(config)
