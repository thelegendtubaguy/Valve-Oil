"""QIDI's own multi_color_controller on a flow test's printer, beside Valve Oil's that Klipper has in its place."""
from __future__ import annotations

import contextlib
import functools
from unittest.mock import patch

from installer.tests.gcode_flow.printer import FlowPrinter
from installer.tests.gcode_flow.qidi import STATUS, filament_database, filament_list


class QidiStatus:
    """QIDI's module on a printer that runs Valve Oil's. Its commands and endpoints are kept here, and it runs only when
    a test has it."""

    def __init__(self, printer, config):
        self.printer = printer
        self.commands, self.endpoints = {}, {}
        module = printer.vendor.modules.load_replaced(STATUS)
        module.MaterialDatabaseJosn = functools.partial(filament_database(printer.printer_id),
                                                        file_path=str(filament_list(printer)))
        webhooks = printer.lookup_object("webhooks")
        with patch.object(printer.gcode, "register_command",
                          lambda name, handler, *_args, **_kwargs: self.commands.__setitem__(name, handler)), \
                patch.object(webhooks, "register_endpoint",
                             lambda path, handler: self.endpoints.__setitem__(path, handler)):
            self.controller = module.load_config(config)

    @contextlib.contextmanager
    def in_place(self):
        """QIDI's box_extras finds QIDI's module, which its status is made of, and nothing it kept from Valve Oil's."""
        printer, extras = self.printer, self.printer.vendor.box_extras
        own = printer.objects[STATUS]
        forget = extras._filament_info_cache.clear if extras is not None else lambda: None
        forget()
        printer.objects[STATUS] = self.controller
        try:
            yield
        finally:
            printer.objects[STATUS] = own
            forget()


class PrinterWithQidiStatus(FlowPrinter):
    def _load_section(self, config, section):
        super()._load_section(config, section)
        if section == STATUS:
            self.qidi = QidiStatus(self, config.getsection(section))
