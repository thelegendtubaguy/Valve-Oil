"""QIDI's own multi_color_controller, on an uninstalled printer beside the flow test's, whose Box it is shown."""
from __future__ import annotations

from unittest.mock import patch

from installer.tests.gcode_flow import hardware
from installer.tests.gcode_flow.box_modules_runs import stock_printer
from installer.tests.gcode_flow.printer import FlowPrinter
from installer.tests.gcode_flow.qidi import STATUS

import gcode  # noqa: E402  (Klipper's)


class QidiStatus:
    """QIDI's module, with all of QIDI's Box modules, as an uninstalled printer runs them."""

    def __init__(self, printer):
        self.valve_oils = printer
        # The handlers of QIDI's module, by name. Klipper keeps a command's wrapped.
        self.commands, self.endpoints = {}, {}
        with self._kept(gcode.GCodeDispatch, "register_command", self.commands), \
                self._kept(hardware.Webhooks, "register_endpoint", self.endpoints):
            self.printer = stock_printer(printer.printer_id, printer.box_setup, printer.variables())
        self.printer.idle()
        self.controller = self.printer.vendor.controller

    @staticmethod
    def _kept(owner, name, handlers):
        register = getattr(owner, name)

        def note(self, what, handler, *args, **kwargs):
            if type(getattr(handler, "__self__", None)).__module__.split(".")[-1] == STATUS:
                handlers[what] = handler
            return register(self, what, handler, *args, **kwargs)
        return patch.object(owner, name, note)

    def see(self):
        """Show QIDI's modules the Box, the saved variables, and the sensors of Valve Oil's printer."""
        own, qidis = self.valve_oils, self.printer
        qidis.lookup_object("save_variables").allVariables = own.lookup_object("save_variables").allVariables
        sensor = "filament_switch_sensor filament_switch_sensor"
        qidis.lookup_object(sensor).runout_helper.filament_present = \
            own.lookup_object(sensor).runout_helper.filament_present
        for name, heater in own.lookup_object("heaters").heaters.items():
            qidis.lookup_object("heaters").heaters[name].target_temp = heater.target_temp
        for name, found in own.objects.items():
            if name.split()[0] == "box_stepper":
                qidis.lookup_object(name).r_endstop_state = found.r_endstop_state
        extras = qidis.lookup_object("box_extras", None)
        if extras is not None:
            extras.b_endstop_state = own.lookup_object("box_extras").b_endstop_state
            # It keeps the temperature sensors it found, and each slot's filament while the saved values read the same.
            extras._box_aht_cache[:] = [own.lookup_object("aht20_f heater_box%d" % (number + 1), None)
                                        for number in range(len(extras._box_aht_cache))]
            extras._filament_info_cache.clear()


class PrinterWithQidiStatus(FlowPrinter):
    _qidi = None

    @property
    def qidi(self):
        if self._qidi is None:
            self._qidi = QidiStatus(self)
        return self._qidi
