"""Filament inserted into a Box slot during a print and between prints, and a slot the print doesn't use ejected while
it prints, through Valve Oil's vo_box_spare_slots and vo_box_motion's inlet handler, with QIDI's stand-ins."""
from __future__ import annotations

from installer.tests.gcode_flow import checks, hardware
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import EMPTY_SLOT, BoxSetup

PRINTERS = (*FIRMWARE, "q2")
AT = (150., 150.)
# QIDI's grab, do_move(50, 80, 50): 50 mm, peaking at 50 mm/s with 50 mm/s^2, in 2 s.
GRAB, GRAB_TIME = 50., 2.
# How far back slot 1B's filament goes before its tip passes the inlet sensor, mm.
INLET_END = 700.


def box(**overrides):
    setup = dict(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot0", current_tool=0,
                 inlets=frozenset({"slot0"}))
    setup.update(overrides)
    return BoxSetup(**setup)


def vo_moves(printer, slot):
    """The moves Valve Oil queued on the slot's motor: (start, end, mm)."""
    motor = printer.vendor.steppers[slot].stepper
    return [(move.start, move.end, move.distance) for trapq in motor.trapqs[1:] for move in trapq.moves]


def travel(printer, slot):
    return printer.vendor.steppers[slot].stepper.travel(printer.reactor.monotonic())


def run_for(printer, seconds):
    printer.reactor.advance(printer.reactor.monotonic() + seconds)


class SpareSlotTests(checks.FlowTestCase):
    def print_with(self, printer, middle):
        """A short print on T0, as QIDI Studio names its tools, with `middle` lines partway through."""
        x, y = AT
        lines = ["; used_extruders = 0", f"G1 X{x - 10:g} Y{y:g} F12000", "G1 Z2 F600",
                 f"G1 X{x:g} Y{y:g} E0.5 F3000", *middle,
                 f"G1 X{x + 5:g} Y{y:g} E0.25 F3000", f"G1 X{x:g} Y{y:g} E0.25 F3000"]
        printer.start_print("\n".join(lines))

    def register_spare_slot_timer(self, printer):
        """TEST_SPARE_SLOTS SECONDS=<s>: vo_box_spare_slots' timer running alongside the print loop for that long. On
        the printer the reactor runs both; here timers don't run inside the print loop's."""
        module = printer.lookup_object("vo_box_spare_slots")
        reactor = printer.reactor

        def run(gcmd):
            until = reactor.monotonic() + gcmd.get_float("SECONDS")
            while reactor.monotonic() < until:
                waketime = module._tick(reactor.monotonic())
                reactor.pause(min(waketime, until))
        printer.gcode.register_command("TEST_SPARE_SLOTS", run)

    def test_insert_while_printing_holds_nothing(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=box())
                self.register_spare_slot_timer(printer)
                printer.gcode.register_command("TEST_INSERT", lambda gcmd: printer.vendor.insert("slot1"))
                self.print_with(printer, ["TEST_INSERT", "TEST_SPARE_SLOTS SECONDS=3"])

                names = [command.name for command in printer.trace]
                self.assertNotIn("RELOAD_ALL", names)
                self.assertNotIn("M400", names[names.index("TEST_INSERT"):])
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                # Grabbed on its own queue while the print ran, and left at the inlet with its tag unread.
                self.assertEqual(len(vo_moves(printer, "slot1")), 1)
                self.assertAlmostEqual(travel(printer, "slot1"), GRAB)
                run_for(printer, 5.)
                self.assertEqual(printer.variables()["slot1"], 3)
                self.assertEqual(printer.vendor.slot_loads, [])
                self.assertEqual(printer.vendor.rfid_reads, [])
                self.assertEqual(printer.variables().get("runout_1", 0), 0)
                self.assertEqual(printer.status("vo_box_spare_slots")["moving"], [])
                self.assertFalse(printer.vendor.steppers["slot1"].enabled)
                checks.assert_no_errors(self, printer)

    def test_inserts_between_prints_grab_at_once_a_little_apart(self):
        """The runs to the hub after them are vo_box_motion's (test_box_inserts.py)."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=box(loaded_slot=EMPTY_SLOT, current_tool=-1),
                                      variables={"auto_read_rfid": 0})
                printer.idle()
                printer.vendor.insert("slot3")
                printer.vendor.insert("slot1")
                run_for(printer, 10.)

                starts = sorted(vo_moves(printer, slot)[0][0] for slot in ("slot1", "slot3"))
                self.assertGreaterEqual(starts[1] - starts[0], 0.29)
                self.assertLess(starts[1] - starts[0], GRAB_TIME)
                self.assertEqual((printer.variables()["slot1"], printer.variables()["slot3"]), (3, 3))
                self.assertNotIn("RELOAD_ALL", [command.name for command in printer.trace])
                self.assertEqual(printer.vendor.slot_loads, [])
                checks.assert_no_errors(self, printer)

    def test_inserts_between_prints_only_grab_without_tag_reads_or_with_the_hub_occupied(self):
        cases = {"tag reads off": (box(loaded_slot=EMPTY_SLOT, current_tool=-1), {"auto_read_rfid": 0}),
                 "hub occupied": (box(), {"auto_read_rfid": 1})}
        for case, (setup, variables) in cases.items():
            with self.subTest(case):
                printer = FlowPrinter("max4", box=setup, variables=variables)
                printer.idle()
                printer.vendor.insert("slot1")
                printer.vendor.insert("slot2")
                run_for(printer, 10.)

                for slot in ("slot1", "slot2"):
                    self.assertAlmostEqual(travel(printer, slot), GRAB)
                    self.assertEqual(printer.variables()[slot], 3)
                    self.assertFalse(printer.vendor.steppers[slot].enabled)
                self.assertEqual(printer.vendor.slot_loads, [])
                self.assertEqual(printer.vendor.rfid_reads, [])
                checks.assert_no_errors(self, printer)

    def eject_print(self, printer_id, setup, seconds):
        printer = FlowPrinter(printer_id, box=setup)
        self.register_spare_slot_timer(printer)
        refusals = []

        def eject(gcmd):
            for slot in (0, 1):
                try:
                    printer.gcode.run_script_from_command("VO_BOX_SLOT_EJECT SLOT=%d" % (slot,))
                except printer.command_error as error:
                    refusals.append((slot, str(error)))
        printer.gcode.register_command("TEST_EJECT", eject)
        # The file's tools are read first; until then every tool's slot counts as in use.
        self.print_with(printer, ["TEST_SPARE_SLOTS SECONDS=1", "TEST_EJECT",
                                  "TEST_SPARE_SLOTS SECONDS=%g" % (seconds,)])
        return printer, refusals

    def test_eject_while_printing_stops_once_the_inlet_clears(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                setup = box(inlets=frozenset({"slot0", "slot1"}), inlet_ends={"slot1": INLET_END})
                printer, refusals = self.eject_print(printer_id, setup, 40.)

                # The print's own slot is refused, and the print runs on.
                self.assertEqual([slot for slot, _ in refusals], [0])
                self.assertIn("the print uses slot 1A", refusals[0][1])
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                moves = vo_moves(printer, "slot1")
                self.assertTrue(all(distance < 0 for _, _, distance in moves))
                # Back in one run until the inlet cleared, then on to the end of what was queued.
                for before, after in zip(moves, moves[1:]):
                    self.assertAlmostEqual(before[1], after[0])
                self.assertGreater(-travel(printer, "slot1"), INLET_END + 50.)
                self.assertLess(-travel(printer, "slot1"), INLET_END + 350.)
                self.assertEqual(printer.variables()["slot1"], 0)
                self.assertEqual(printer.variables().get("runout_1", 0), 0)
                self.assertTrue(printer.vendor.steppers["slot1"].slot_not_unload)
                self.assertFalse(printer.vendor.steppers["slot1"].enabled)
                self.assertIn("Box slot 1B ejected.", "\n".join(printer.responses.lines))
                self.assertEqual(travel(printer, "slot0"), 0.)
                self.assertEqual(printer.responses.errors, ["!! " + refusals[0][1]])
                self.assertEqual(hardware.GAPS, [])
                self.assertFalse(printer.is_shutdown())

    def test_eject_that_never_clears_the_inlet_stops_and_saves_the_slot_failed(self):
        setup = box(inlets=frozenset({"slot0", "slot1"}), inlet_ends={"slot1": None})
        printer, refusals = self.eject_print("max4", setup, 100.)

        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertAlmostEqual(-travel(printer, "slot1"), 3000.)
        self.assertEqual(printer.variables()["slot1"], -1)
        self.assertEqual(printer.responses.errors[0], "!! " + refusals[0][1])
        self.assertEqual(printer.responses.errors[1:], [
            "!! Box slot 1B eject stopped after 3000 mm with filament still at its inlet sensor."])
        self.assertEqual(printer.status("vo_box_spare_slots")["queued"], [])

    def test_eject_is_refused_between_prints(self):
        printer = FlowPrinter("max4", box=box(inlets=frozenset({"slot0", "slot1"})))
        printer.idle()
        with self.assertRaisesRegex(printer.command_error, "EJECT_FILAMENT_CONTROL SLOT=1"):
            printer.run("VO_BOX_SLOT_EJECT SLOT=1")
        run_for(printer, 5.)
        self.assertEqual(vo_moves(printer, "slot1"), [])

    def test_an_eject_between_prints_waits_for_another_slots_grab(self):
        printer = FlowPrinter("max4", box=box(loaded_slot=EMPTY_SLOT, current_tool=-1,
                                               inlets=frozenset({"slot0", "slot2"})),
                              variables={"auto_read_rfid": 0})
        printer.idle()
        printer.vendor.insert("slot1")
        run_for(printer, 0.1)
        (grab_start, grab_end, _), = vo_moves(printer, "slot1")
        self.assertEqual(printer.status("vo_box_spare_slots")["moving"], [1])

        printer.command("EJECT_FILAMENT_CONTROL SLOT=2")
        run_for(printer, 10.)

        ejected = vo_moves(printer, "slot2")
        self.assertTrue(ejected)
        self.assertGreaterEqual(ejected[0][0], grab_end)
        self.assertAlmostEqual(travel(printer, "slot1"), GRAB)
        self.assertEqual(printer.variables()["slot1"], 3)

    def test_insert_while_paused_grabs_at_once(self):
        """A spool inserted while a print is paused, as during a runout, is grabbed then, as on stock, once a grab
        from before the pause has run. Valve Oil runs nothing of QIDI's, no run to the hub, and counts no runout."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=box())
                self.register_spare_slot_timer(printer)
                printer.gcode.register_command("TEST_INSERT", lambda gcmd: printer.vendor.insert("slot2"))
                self.print_with(printer, ["TEST_INSERT", "TEST_SPARE_SLOTS SECONDS=0.2", "PAUSE"])
                self.assertEqual(printer.status("print_stats")["state"], "paused")
                (grab_start, grab_end, _), = vo_moves(printer, "slot2")
                self.assertEqual(printer.status("vo_box_spare_slots")["moving"], [2])

                printer.trace.clear()
                printer.vendor.insert("slot1")
                run_for(printer, 5.)
                self.assertEqual(printer.variables()["slot1"], 3)
                (start, _, distance), = vo_moves(printer, "slot1")
                self.assertGreaterEqual(start, grab_end)
                self.assertAlmostEqual(distance, GRAB)
                self.assertEqual(printer.status("vo_box_spare_slots")["queued"], [])
                self.assertNotIn("RELOAD_ALL", [command.name for command in printer.trace])
                self.assertEqual((printer.vendor.qidi_moves, printer.vendor.slot_loads), ([], []))
                self.assertEqual(printer.variables().get("runout_1", 0), 0)

                printer.command("RESUME")
                run_for(printer, 5.)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(len(vo_moves(printer, "slot1")), 1)
                checks.assert_no_errors(self, printer)
