"""vo_printer_state: what Valve Oil's Klipper modules ask the printer, in one place."""
from __future__ import annotations

import sys
import types
import unittest
from unittest import mock

from installer.tests.klipper_fakes import load_extra

STATE = load_extra("printer_state")


class Printer:
    def __init__(self, **objects):
        self.objects = objects

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def get_reactor(self):
        return types.SimpleNamespace(monotonic=lambda: 7.)


class PrinterStateTests(unittest.TestCase):
    def test_a_status_that_cant_be_read_is_empty(self):
        # An error in a timer would stop Klipper.
        fails = types.SimpleNamespace(get_status=mock.Mock(side_effect=ValueError))
        printer = Printer(fails=fails, bare=object(), none=types.SimpleNamespace(get_status=lambda eventtime: None),
                          heater=types.SimpleNamespace(get_status=lambda eventtime: {"at": eventtime}))
        with self.assertLogs(level="ERROR"):
            self.assertEqual(STATE.status_of(printer, "fails"), {})
        for name in ("missing", "bare", "none"):
            self.assertEqual(STATE.status_of(printer, name), {}, name)
        self.assertEqual(STATE.status_of(printer, "heater"), {"at": 7.})
        self.assertEqual(STATE.status_of(printer, "heater", 3.), {"at": 3.})

    def test_a_subscription_pass_reads_a_status_once(self):
        printer = Printer(box=types.SimpleNamespace(get_status=mock.Mock()))
        webhooks = types.SimpleNamespace(status_pass=(3., lambda name: {"read": name}))
        with mock.patch.dict(sys.modules, webhooks=webhooks):
            self.assertEqual(STATE.status_of(printer, "box", 3.), {"read": "box"})
        printer.objects["box"].get_status.assert_not_called()

    def test_print_states(self):
        for state, printing, active in (("standby", False, False), ("printing", True, True), ("paused", True, True),
                                        ("extracting", False, True), ("cancelled", False, False),
                                        (None, False, False)):
            for reading in (False, True):
                printer = Printer(virtual_sdcard=types.SimpleNamespace(is_active=lambda reading=reading: reading))
                if state is not None:
                    printer.objects["print_stats"] = types.SimpleNamespace(state=state)
                with self.subTest(state=state, reading=reading):
                    self.assertEqual(STATE.print_state(printer), state)
                    self.assertEqual(STATE.printing(printer), printing)
                    self.assertEqual(STATE.print_active(printer), active or reading)

    def test_paused_from_the_start_of_the_pause(self):
        self.assertFalse(STATE.paused(Printer()))
        printer = Printer(pause_resume=types.SimpleNamespace(is_paused=True),
                          print_stats=types.SimpleNamespace(state="printing"))
        self.assertTrue(STATE.paused(printer))

    def test_a_save_goes_through_save_variable(self):
        saved = []
        gcode = types.SimpleNamespace(create_gcode_command=lambda command, line, params: params)
        variables = types.SimpleNamespace(allVariables={"a": 1}, cmd_SAVE_VARIABLE=saved.append)
        printer = Printer(gcode=gcode, save_variables=variables)
        self.assertEqual(STATE.saved_variables(printer), {"a": 1})
        STATE.save_variable(printer, "b", "it's")
        self.assertEqual(saved, [{"VARIABLE": "b", "VALUE": '"it\'s"'}])
        self.assertEqual(STATE.saved_variables(Printer()), {})
        STATE.save_variable(Printer(), "b", 1)

    def test_slot_names(self):
        for value, number, label in (("slot0", 0, "1A"), ("slot5", 5, "2B"), ("'slot15'", 15, "4D"),
                                     ("slot16", 16, "the external spool"), ("slot-1", None, "slot-1"),
                                     ("slot17", None, "slot17"), (None, None, "None")):
            self.assertEqual(STATE.slot_number(value), number, value)
            self.assertEqual(STATE.slot_label(value), label)
            if number is not None:
                self.assertEqual(STATE.slot_label(number), label)


if __name__ == "__main__":
    unittest.main()
