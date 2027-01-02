# Valve Oil: one QIDI Box from its [box_config boxN] section, in place of
# QIDI's box_config.py and compiled box_stepper.so
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# The section has the options of a Box's four slots, its heater, sensors,
# fans and tag readers together, each with a suffix. This module makes each of
# them as Klipper's own section for it would, under QIDI's names. A slot is a
# motor that can follow the extruder, its inlet sensor, and its lights. What
# moves it and when is vo_box_motion's.
import configparser
import configfile
from kinematics import extruder
from . import box_heater_fan, box_rfid, controller_fan, temperature_sensor

SLOTS = 4
# A Box gets no hotter than this, whatever its section says
MAX_TARGET = 65.
INLET, HUB, TOOLHEAD = "inlet", "hub", "toolhead"
SLOT = ("runout_pin", "step_pin", "dir_pin", "enable_pin", "white_pin",
        "red_pin")
EVERY_SLOT = ("step_pulse_duration", "rotation_distance", "microsteps")
HEATER = ("heater_pin", "sensor_type", "i2c_bus", "i2c_mcu", "i2c_address",
          "control", "pid_Kp", "pid_Ki", "pid_Kd", "min_temp", "max_temp",
          "target_max_temp")
VERIFY = ("max_error", "check_gain_time", "is_box_heater")
# The rest of a Box, as (module, its object's name for the nth of a Box, how
# many, options)
PARTS = (
    (temperature_sensor, "heater_temp_%(ab)s_box%(number)d", 2,
     ("sensor_type", "sensor_pin", "min_temp", "max_temp")),
    (box_heater_fan, "heater_fan_%(ab)s_box%(number)d", 2,
     ("pin", "heater", "heater_temp", "stepper", "idle_timeout")),
    (controller_fan, "board_fan_box%(number)d", 1,
     ("pin", "heater", "stepper")),
    (box_rfid, "card_reader_%(reader)d", 2, ("cs_pin",)))

class BoxSlot:
    def __init__(self, config, number, extras):
        self.printer = config.get_printer()
        self.number = number
        # QIDI's names, which the tag readers take a slot by
        self.stepper_name = "slot%d" % (number,)
        self.stepper_label = "%d%s" % (number // 4 + 1, "ABCD"[number % 4])
        self.extruder_stepper = extruder.ExtruderStepper(config)
        self.stepper = self.extruder_stepper.stepper
        # The inlet's reading, 0 with filament, which is also what it counts
        # as until the Box has said
        self.r_endstop_state = 0
        # Called with the slot's number, the time, and the reading
        self.inlet_changed = []
        pin = config.get("runout_pin")
        self.printer.load_object(config, "buttons").register_buttons(
            [pin], self._inlet_switched)
        # The inlet's homes stop on the same pin
        params = self.printer.lookup_object("pins").parse_pin(
            pin, can_invert=True, can_pullup=True)
        inlet = params["chip"].setup_pin("endstop", params)
        inlet.add_stepper(self.stepper)
        name = "%s_runout" % (self.stepper_name,)
        self.printer.load_object(config, "query_endstops").register_endstop(
            inlet, name)
        self.sensors = {INLET: [(inlet, name)]}
        for name in (HUB, TOOLHEAD):
            self.sensors[name] = extras.add_stepper(name, self.stepper)
        extras.lights.add(number, config)
    def _inlet_switched(self, eventtime, state):
        self.r_endstop_state = state
        for callback in self.inlet_changed:
            callback(self.number, eventtime, state)
    def mcu(self):
        return self.stepper.get_mcu()
    # Klipper's [(MCU_endstop, name)] of the sensor this slot's moves end on
    def endstops(self, sensor):
        return self.sensors[sensor]
    def get_status(self, eventtime):
        return {"runout_button": self.r_endstop_state, "rfid_state": 0}

class BoxConfig:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.config = config
        self.number = int(config.get_name().split()[1].replace("box", ""))
        first = self.number * SLOTS
        number = self.number + 1
        extras = self.printer.load_object(config, "box_extras")
        self.slots = []
        for n in range(SLOTS):
            name = "slot%d" % (first + n,)
            values = self._values(SLOT, "_%d" % (n,))
            values.update(self._values(EVERY_SLOT, ""))
            self.slots.append(BoxSlot(self._section({name: values}),
                                      first + n, extras))
            self.printer.add_object("box_stepper " + name, self.slots[-1])
        self._add_heater("heater_box%d" % (number,))
        for module, name, count, options in PARTS:
            kind = module.__name__.split(".")[-1]
            for n in range(count):
                full = "%s %s" % (kind, name % {
                    "number": number, "ab": "ab"[n],
                    "reader": self.number * 2 + n + 1})
                suffix = "_%s" % (kind,) + "_%d" % (n,) * (count > 1)
                self.printer.add_object(full, module.load_config_prefix(
                    self._section({full: self._values(options, suffix)})))
    def _values(self, options, suffix):
        return {option: self.config.get(option + suffix)
                for option in options}
    # A section of its own for one part, from {name: options}, the first
    def _section(self, sections, access_tracking=None):
        parser = configparser.RawConfigParser()
        parser.read_dict(sections)
        return configfile.ConfigWrapper(
            self.printer, parser, {} if access_tracking is None
            else access_tracking, next(iter(sections)))
    def _add_heater(self, name):
        values = self._values(HEATER, "_heater_generic")
        values["target_max_temp"] = str(min(MAX_TARGET, self.config.getfloat(
            "target_max_temp_heater_generic")))
        full = "heater_generic " + name
        # Clients read the heater's settings in the config's
        section = self._section(
            {full: values, "verify_heater " + name: self._values(
                VERIFY, "_verify_heater")}, self.config.access_tracking)
        heaters = self.printer.load_object(self.config, "heaters")
        self.printer.add_object(full, heaters.setup_heater(section))

def load_config_prefix(config):
    return BoxConfig(config)
