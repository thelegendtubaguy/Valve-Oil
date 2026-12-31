"""Spools never touch a print. Klipper follows the loaded slot's spool while the printer moves, and asks Moonraker about
it, so a print with a filament change and a pause must run move for move as with spools off, whatever Moonraker does: its
library answering, silent, or failing, a restart during the change, or the operator changing where spools are kept while
the print is paused."""
from __future__ import annotations

import re

from installer.tests.gcode_flow import checks, slicer
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup

LIBRARY = ("vo_spool_library_slot", "vo_spool_library_set_active")
SPOOLMAN = ("spoolman_set_active_spool", "vo_spoolman_find_tag")
AWAY = None
SPOOLS = {"vo_spool_library_spools": {"slot0": 5}, "vo_spoolman_spools": {"slot0": 29, "slot1": 30}}
# Moonraker as the print starts, during the filament change, and while the print is paused, and the library's answer.
CASES = {
    "the library": ((LIBRARY, LIBRARY, LIBRARY), "SPOOL=17"),
    "a library that never answers": ((LIBRARY, LIBRARY, LIBRARY), None),
    "a library that fails": ((LIBRARY, LIBRARY, LIBRARY), "SPOOL=0 CHECK=1"),
    "Moonraker restarting during the change": ((LIBRARY, AWAY, LIBRARY), "SPOOL=17"),
    "the library, then Spoolman": ((LIBRARY, LIBRARY, SPOOLMAN), "SPOOL=17"),
    "Spoolman, then the library": ((SPOOLMAN, AWAY, LIBRARY), "SPOOL=17"),
}


class SpoolLibraryPrintTests(checks.FlowTestCase):
    def print(self, printer_id, places, answer):
        printer = FlowPrinter(printer_id, box=BoxSetup(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"},
                                                       loaded_slot="slot0", current_tool=0),
                              variables=SPOOLS, filament_detected=True)
        webhooks = printer.lookup_object("webhooks")
        call = webhooks.call_remote_method

        def called(method, **params):
            call(method, **params)
            if method == "vo_spool_library_slot" and answer:
                printer.reactor.register_callback(lambda eventtime: printer.gcode.run_script(
                    "_VO_SPOOL_LIBRARY_TAG SLOT=%d READ=%s %s" % (params["slot"], params["read"], answer)))
        webhooks.call_remote_method = called

        def moonraker(place):
            if place is AWAY:
                webhooks.disconnect_moonraker()
            else:
                webhooks.connect_moonraker(*place)
        printer.gcode.register_command("TEST_MOONRAKER", lambda gcmd: moonraker(places[1]))
        moonraker(places[0])
        printer.reactor.advance(printer.reactor.monotonic() + 2.)
        printer.responses.lines.clear()
        lines = slicer.print_with_change("orca", printer_id, filaments=[slicer.Filament()] * 2, current=0,
                                         following=1).text.split("\n")
        change = next(i for i, line in enumerate(lines) if re.match(r"T1\b", line))
        after = [f"G1 X{150 + i % 10} Y150 E0.1 F3000" for i in range(40)]
        printer.start_print("\n".join([*lines[:change], "TEST_MOONRAKER", *lines[change:], "PAUSE", *after]))
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        moonraker(places[2])
        printer.reactor.advance(printer.reactor.monotonic() + 30.)
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        printer.command("RESUME")
        printer.reactor.advance(printer.reactor.monotonic() + 60.)
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        checks.assert_no_errors(self, printer)
        return printer

    def test_a_print_runs_the_same_whatever_moonraker_does(self):
        for printer_id in (*FIRMWARE, "q2"):
            off = self.print(printer_id, ((), (), ()), None)
            moves = [(move.start, move.end) for move in off.toolhead.moves]
            for name, (places, answer) in CASES.items():
                with self.subTest(printer=printer_id, case=name):
                    printer = self.print(printer_id, places, answer)
                    self.assertEqual([(move.start, move.end) for move in printer.toolhead.moves], moves)
                    self.assertEqual(printer.responses.lines, off.responses.lines)
                    active = [params["spool_id"] for method, params in printer.lookup_object("webhooks").remote_calls
                              if method.endswith(("set_active", "set_active_spool"))]
                    self.assertEqual(active[-1], 30 if places[2] is SPOOLMAN else 17 if answer == "SPOOL=17" else None)
                    status = printer.status("vo_spool_library")
                    self.assertEqual(status["place"], "spoolman" if places[2] is SPOOLMAN else "library")
                    self.assertEqual(status["loaded_slot"], "slot1")

    def test_a_printer_without_a_box_counts_the_external_spool(self):
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup(), variables={
                    "filament_slot16": "QFA00", "color_slot16": ["FF0000"]})
                webhooks = printer.lookup_object("webhooks")
                webhooks.connect_moonraker(*LIBRARY)
                printer.reactor.advance(printer.reactor.monotonic() + 2.)
                asked, = [params for method, params in webhooks.remote_calls if method == "vo_spool_library_slot"]
                self.assertEqual((asked["action"], asked["slot"], asked["tag"]), ("start", 16, None))
                self.assertEqual((asked["filament"]["library"], asked["filament"]["colors"]), ("QFA00", ["FF0000"]))
                printer.command("_VO_SPOOL_LIBRARY_TAG SLOT=16 READ=%s SPOOL=4" % asked["read"])
                self.assertEqual(webhooks.remote_calls[-1], ("vo_spool_library_set_active", {"spool_id": 4}))
                self.assertEqual(printer.variables()["vo_spool_library_spools"], {"slot16": 4})
                checks.assert_no_errors(self, printer)

    def test_an_earlier_releases_slots_tags_and_command_names_still_work(self):
        saved = {"vo_spoolman_spools": {"slot0": 29, "slot1": 30},
                 "vo_spoolman_tags": {"links": {"1a2b3c4d": 41}, "slots": {"slot0": ""}}}
        printer = FlowPrinter("max4", box=BoxSetup(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"},
                                                   loaded_slot="slot0"), variables=saved)
        printer.lookup_object("webhooks").connect_moonraker(*SPOOLMAN)
        printer.reactor.advance(printer.reactor.monotonic() + 2.)
        self.assertEqual(printer.status("vo_spool_library")["spools"], {"slot0": 29, "slot1": 30})
        self.assertEqual(printer.variables()["vo_spoolman_tags"], saved["vo_spoolman_tags"])
        printer.operator("VO_SPOOLMAN_SLOT SLOT=1 SPOOL=31")
        printer.operator("TLTG_SPOOLMAN_SLOT SLOT=2 SPOOL=32")
        self.assertEqual(printer.status("vo_spool_library")["spools"], {"slot0": 29, "slot1": 31, "slot2": 32})
        checks.assert_no_errors(self, printer)
