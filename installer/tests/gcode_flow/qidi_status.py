"""QIDI's own multi_color_controller on a flow test's printer, beside Valve Oil's that Klipper has in its place."""
from __future__ import annotations

import contextlib
import functools
from unittest.mock import patch

from installer.tests.gcode_flow.printer import FlowPrinter
from installer.tests.gcode_flow.qidi import RS485, STATUS, filament_database, filament_list


class QidiStatus:
    """QIDI's module on a printer that runs Valve Oil's. Its commands and endpoints are kept here, and it runs only when
    a test has it."""

    def __init__(self, printer, config):
        self.printer = printer
        self.endpoints = {}
        module = printer.vendor.modules.load_replaced(STATUS)
        module.MaterialDatabaseJosn = functools.partial(filament_database(printer.printer_id),
                                                        file_path=str(filament_list(printer)))
        webhooks = printer.lookup_object("webhooks")
        ready = []
        with patch.object(printer.gcode, "register_command") as register, \
                patch.object(webhooks, "register_endpoint",
                             lambda path, handler: self.endpoints.__setitem__(path, handler)), \
                patch.object(printer, "register_event_handler",
                             lambda event, handler: ready.append(handler) if event == "klippy:ready" else None):
            self.controller = module.load_config(config.getsection(STATUS))
            self.commands = {call.args[0]: call.args[1] for call in register.call_args_list}
            # Without a USB Box it makes the status from QIDI's RS-485 modules, which look each other up as Klipper starts.
            self.rs485 = {section: printer.vendor.qidis_rs485(section).load_config(config.getsection(section))
                          for section in RS485}

        def start():
            with self.in_place():
                for handler in ready:
                    handler()
        printer.register_event_handler("klippy:ready", start)

    @contextlib.contextmanager
    def in_place(self):
        """QIDI's box_extras finds QIDI's module, which its status is made of, and nothing it kept from Valve Oil's."""
        printer, extras = self.printer, self.printer.vendor.box_extras
        qidis = {STATUS: self.controller, **self.rs485}
        own = {name: printer.objects.get(name) for name in qidis}
        forget = extras._filament_info_cache.clear if extras is not None else lambda: None
        forget()
        printer.objects.update(qidis)
        try:
            yield
        finally:
            printer.objects.update(own)
            forget()


class PrinterWithQidiStatus(FlowPrinter):
    def _load_section(self, config, section):
        super()._load_section(config, section)
        if section == STATUS:
            self.qidi = QidiStatus(self, config)
