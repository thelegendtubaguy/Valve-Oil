# Fan PWM frequency for Valve Oil.
#
# QIDI switches the exhaust fan and a USB Box's circulation fans on and off 100
# times a second to run them below full speed, which some fans make audible.
# The saved variables vo_exhaust_fan_frequency and vo_box_fan_frequency, 30 to
# 1000 Hz, set another frequency. A board gets its fans' cycle time when Klippy
# configures it, so this sets it before that, and a change applies at Klippy's
# next start, where the changed configuration makes Klippy restart the board.
# Unset, or any other value, a fan keeps its configured cycle_time.
#
# Only fans on software PWM are changed. 1000 Hz costs a board 2000 timer
# events a second for each fan, which is little beside its steppers.

import logging
import re

FREQUENCY_RANGE = (30., 1000.)
VARIABLES = {
    "vo_exhaust_fan_frequency":
        ("fan_generic", re.compile(r"fan_generic chamber_circulation_fan$")),
    "vo_box_fan_frequency":
        ("box_heater_fan",
         re.compile(r"box_heater_fan heater_fan_[ab]_box\d+$")),
}


class FanFrequency:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.printer.register_event_handler("klippy:mcu_identify", self._set)

    def _saved(self, variables, name):
        if name not in variables:
            return None
        value = variables[name]
        try:
            frequency = float(value)
        except (TypeError, ValueError):
            frequency = 0.
        low, high = FREQUENCY_RANGE
        if isinstance(value, bool) or not low <= frequency <= high:
            logging.warning("vo_fan_frequency: %s=%r is not between %g and"
                            " %g Hz; ignored", name, value, low, high)
            return None
        return frequency

    def _set(self):
        # Runs before Klippy sends the MCUs their configuration, which carries
        # each fan's cycle time.
        variables = getattr(self.printer.lookup_object("save_variables", None),
                            "allVariables", None) or {}
        for variable, (module, pattern) in VARIABLES.items():
            frequency = self._saved(variables, variable)
            if frequency is None:
                continue
            for name, obj in self.printer.lookup_objects(module):
                if not pattern.match(name):
                    continue
                pwm = getattr(getattr(obj, "fan", None), "mcu_fan", None)
                if not callable(getattr(pwm, "setup_cycle_time", None)) \
                        or getattr(pwm, "_hardware_pwm", None) is not False:
                    logging.warning("vo_fan_frequency: %s isn't on software"
                                    " PWM; frequency left unchanged", name)
                    continue
                pwm.setup_cycle_time(1. / frequency)
                logging.info("vo_fan_frequency: %s at %g Hz", name, frequency)


def load_config(config):
    return FanFrequency(config)
