# Valve Oil: what the slots of every QIDI Box share, in place of QIDI's
# compiled box_extras.so
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# The hub's sensor and the toolhead's aren't wired to the pins a slot's homes
# stop on, b_endstop_pin and e_endstop_pin of the last Box. This module copies
# the sensor to its pin while a home on it runs. Each slot's white and red
# light show what the slot's saved variable says, as vo_klippy.so works out
# (rust/crates/vo-klippy/src/box_lights.rs). What moves a slot and when is
# vo_box_motion's.
import contextlib
from . import led
import vo_klippy

HUB, TOOLHEAD = "hub", "toolhead"
TOOLHEAD_SENSOR = "filament_switch_sensor filament_switch_sensor"
# How often a home's sensor is copied, how long before its time the copy is
# sent, and how long it runs before the home starts, s
COPY_TIME, COPY_LEAD, COPY_FIRST = .010, .010, .050
# A light that doesn't change is looked at again after this, ms
LIGHTS_TIME = 500

# A pin a slot's home stops on, which this module also sets
class CopiedEndstop:
    def __init__(self, config, option, read):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.read = read
        self.copied = None
        self.name = option[:-len("_pin")]
        pin = config.get(option)
        ppins = self.printer.lookup_object("pins")
        self.endstop = ppins.setup_pin("endstop", pin)
        # Set up after the endstop, so that the board leaves the pin an output
        params = ppins.parse_pin(pin, can_invert=True, can_pullup=True)
        self.output = params["chip"].setup_pin("digital_out", params)
        self.output.setup_max_duration(0.)
        self.output.setup_start_value(0., 0.)
        self.printer.load_object(config, "query_endstops").register_endstop(
            self.endstop, self.name)
    def _copy(self, eventtime):
        state = self.read()
        if state != self.copied:
            self.copied = state
            # Not from eventtime, which is old when another timer ran long. A
            # board can shut down over a change that comes too late.
            self.output.set_digital(self.output.get_mcu().estimated_print_time(
                self.reactor.monotonic()) + COPY_LEAD, state)
        return eventtime + COPY_TIME
    @contextlib.contextmanager
    def copying(self):
        self.copied = None
        timer = self.reactor.register_timer(self._copy, self.reactor.NOW)
        try:
            self.reactor.pause(self.reactor.monotonic() + COPY_FIRST)
            yield
        finally:
            self.reactor.unregister_timer(timer)

# Each slot's two lights
class Lights:
    def __init__(self, printer):
        self.printer = printer
        # By slot number
        self.lights = {}
        self.shown = None
        self.printer.register_event_handler("klippy:ready", self._ready)
    def add(self, number, config):
        self.lights[number] = led.PrinterPWMLED(config)
    def _ready(self):
        loaded = vo_klippy.get_lib()
        if loaded is None or not self.lights:
            return
        ffi, self.lib = loaded
        count = max(self.lights) + 1
        self.states = ffi.new("int8_t[]", count)
        self.levels = ffi.new("uint8_t[]", 2 * count)
        self.saved = self.printer.lookup_object("save_variables", None)
        reactor = self.printer.get_reactor()
        reactor.register_timer(self._show, reactor.NOW)
    def _show(self, eventtime):
        if self.printer.is_shutdown():
            return self.printer.get_reactor().NEVER
        variables = getattr(self.saved, "allVariables", None) or {}
        for number in self.lights:
            state = variables.get("slot%d" % (number,))
            self.states[number] = state if type(state) is int \
                and -128 <= state < 128 else 0
        wait = self.lib.vo_box_lights(self.states, len(self.states), eventtime,
                                      self.levels)
        # White and red of every slot, in tenths
        levels = list(self.levels)
        for number, light in self.lights.items():
            white, red = mine = levels[2 * number:2 * number + 2]
            if self.shown is None \
                    or self.shown[2 * number:2 * number + 2] != mine:
                light.led_helper.set_color(None, (red / 10., 0., 0.,
                                                  white / 10.))
                light.led_helper.check_transmit()
        self.shown = levels
        return eventtime + min(wait, LIGHTS_TIME) / 1000.

class BoxExtras:
    def __init__(self, config):
        self.printer = config.get_printer()
        # The hub's reading, 0 with filament, which is also what it counts as
        # until the Box has said
        self.b_endstop_state = 0
        # Called with the time and the reading
        self.hub_changed = []
        self.printer.load_object(config, "buttons").register_buttons(
            [config.get("b_button_pin")], self._hub_switched)
        # The Q2's own layout has the buffer's switch here. [box_autofeed]
        # has it in the one the Boxes are fed with.
        config.get("buffer_pin", None)
        self.endstops = {
            HUB: CopiedEndstop(config, "b_endstop_pin",
                               lambda: self.b_endstop_state),
            TOOLHEAD: CopiedEndstop(config, "e_endstop_pin",
                                    self._read_toolhead)}
        self.lights = Lights(self.printer)
    def _hub_switched(self, eventtime, state):
        self.b_endstop_state = state
        for callback in self.hub_changed:
            callback(eventtime, state)
    # As the Box's sensors read, 0 with filament
    def _read_toolhead(self):
        sensor = self.printer.lookup_object(TOOLHEAD_SENSOR, None)
        return int(not getattr(getattr(sensor, "runout_helper", None),
                               "filament_present", False))
    # Has a home on the sensor stop this motor too, and gives Klipper's
    # [(MCU_endstop, name)] for it
    def add_stepper(self, sensor, stepper):
        copied = self.endstops[sensor]
        copied.endstop.add_stepper(stepper)
        return [(copied.endstop, copied.name)]
    # Copies the sensor to its pin meanwhile
    def relayed(self, sensor):
        return self.endstops[sensor].copying()
    # QIDI's macros read is_tool_change, which its module left at 0, and
    # Fluidd the slots' filament
    def get_status(self, eventtime=None):
        controller = self.printer.lookup_object("multi_color_controller", None)
        return {"b_endstop_state": self.b_endstop_state, "is_tool_change": 0,
                "boxes": [] if controller is None
                else controller.spools_by_box(eventtime)}

def load_config(config):
    return BoxExtras(config)
