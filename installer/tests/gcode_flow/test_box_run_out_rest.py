"""The rest of a Box slot that ran out, still in the toolhead once its print has ended (box_motion_print.py): the slot
is remembered, VO_BOX_PURGE_REST purges it at the chute, a load purges it first, and nothing tries to pull it back."""
from __future__ import annotations

from installer.tests.gcode_flow import checks
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import EMPTY_SLOT, BoxSetup

PRINTERS = (*FIRMWARE, "q2")
PURGE = "VO_BOX_PURGE_REST"
CYCLE = "G1 E100 F300"
RECORD = "vo_box_run_out"


def ran_out(printer_id, clears_after=3, present=("slot1",), **variables):
    """A printer between prints whose 1A ran out with its tail at the hub and the toolhead. The tail passes the
    toolhead sensor in the purge numbered CLEARS_AFTER, or never. PRESENT slots have filament at their inlets."""
    printer = FlowPrinter(printer_id, box=BoxSetup(
        boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot="slot0", current_tool=0,
        inlets=frozenset(present)), variables={"slot1": 1, **variables})
    printer.idle()
    drops = []
    drop = printer.gcode.register_command("_VO_CHUTE_DROP", None)

    def chute_drop(gcmd):
        drops.append(1)
        if len(drops) == clears_after:
            tail_leaves(printer)
        return drop(gcmd)
    printer.gcode.register_command("_VO_CHUTE_DROP", chute_drop)
    printer.trace.clear()
    return printer


def tail_leaves(printer):
    printer.set_filament_detected(False)
    printer.vendor.hub_slot = None


def count(printer, line):
    return sum(command.line == line for command in printer.trace)


def names(printer):
    return [command.name for command in printer.trace]


def rest(printer):
    return printer.status("vo_box_motion")["run_out"]


class RunOutRestTests(checks.FlowTestCase):
    def assert_purged(self, printer, cycles):
        self.assertEqual(count(printer, CYCLE), cycles)
        self.assertNotIn("CUT_FILAMENT_1", names(printer))
        self.assertIsNone(rest(printer))
        self.assertIsNone(printer.variables().get(RECORD))
        checks.assert_purges_only_at_the_chute(self, printer, 0, len(printer.toolhead.moves))
        checks.assert_rear_moves_around_the_chute(self, printer)

    def test_the_rest_is_purged_with_the_nozzle_wiped_and_the_slot_no_longer_loaded(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = ran_out(printer_id)
                self.assertEqual(rest(printer), {"slot": 0, "ask": True})
                printer.operator(PURGE)
                self.assert_purged(printer, 3)
                # After each purge and after the last push, then the flow's own wipe.
                self.assertEqual(count(printer, "VO_WIPE_NOZZLE_DROP"), 4)
                variables = printer.variables()
                self.assertEqual((variables["last_load_slot"], variables["slot_sync"],
                                  variables.get("vo_box_hub_slot", "")), (EMPTY_SLOT, "slot-1", ""))
                self.assertEqual(printer.status("extruder")["target"], 0.)
                self.assertIsNone(printer.status("vo_box_motion")["task"]["flow_id"])
                checks.assert_no_errors(self, printer)

    def test_a_load_purges_the_rest_first(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = ran_out(printer_id)
                printer.operator("LOAD_FILAMENT_CONTROL SLOT=1")
                self.assertEqual(count(printer, CYCLE), 3)
                self.assertNotIn("CUT_FILAMENT_1", names(printer))
                self.assertEqual(printer.variables()["last_load_slot"], "slot1")
                self.assertTrue(printer.vendor.hardware.detects("toolhead"))
                self.assertIsNone(rest(printer))
                checks.assert_no_errors(self, printer)

    def test_a_new_spool_in_the_slot_loads_once_the_rest_is_purged(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = ran_out(printer_id, present=("slot0",), slot0=1, **{RECORD: {"slot": 0}})
                self.assertEqual(rest(printer), {"slot": 0, "ask": True})
                printer.operator("LOAD_FILAMENT_CONTROL SLOT=0")
                self.assertEqual(count(printer, CYCLE), 3)
                self.assertNotIn("CUT_FILAMENT_1", names(printer))
                self.assertEqual(printer.variables()["last_load_slot"], "slot0")
                self.assertTrue(printer.vendor.hardware.detects("toolhead"))
                self.assertIsNone(rest(printer))
                checks.assert_no_errors(self, printer)

    def test_the_external_spool_loads_once_the_rest_is_purged(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = ran_out(printer_id)
                printer.operator("LOAD_FILAMENT_CONTROL SLOT=16")
                self.assertEqual(count(printer, CYCLE), 3)
                self.assertIsNone(rest(printer))
                self.assertEqual(printer.status("vo_box_motion")["task"]["current_step"], "EXT_BITE")
                printer.set_filament_detected(True)
                printer.reactor.advance(printer.reactor.monotonic() + 60.)
                self.assertIsNone(printer.status("vo_box_motion")["task"]["flow_id"])
                self.assertEqual(printer.variables()["last_load_slot"], "slot16")
                self.assertEqual(printer.status("extruder")["target"], 0.)
                self.assertFalse(printer.is_shutdown())

    def test_the_slot_and_the_answer_outlast_a_klipper_restart(self):
        for saved, ask in (({"slot": 0}, True), ({"slot": 0, "leave": 1}, False)):
            with self.subTest(saved=saved):
                printer = ran_out("max4", **{RECORD: saved})
                printer.vendor.hub_slot = None
                printer.reactor.advance(printer.reactor.monotonic() + 30.)
                self.assertEqual(printer.variables()[RECORD], saved)
                self.assertEqual(rest(printer), {"slot": 0, "ask": ask})

    def test_nothing_pulls_the_rest_back(self):
        """The slot's motor doesn't hold it, and the extruder's pull would take it out of the extruder, where nothing
        but a hand gets it out."""
        for printer_id in PRINTERS:
            printer = ran_out(printer_id)
            for command in ("UNLOAD_FILAMENT_CONTROL SLOT=0", "EJECT_FILAMENT_CONTROL SLOT=0",
                            "UNLOAD_FILAMENT_CONTROL SLOT=16", "LOAD_FILAMENT_CONTROL SLOT=2"):
                with self.subTest(printer=printer_id, command=command):
                    moves = len(printer.toolhead.moves)
                    printer.operator(command)
                    self.assertEqual(len(printer.toolhead.moves), moves)
                    self.assertEqual(printer.status("extruder")["target"], 0.)
                    self.assertIn("not run", printer.responses.lines[-1])
                    self.assertEqual(rest(printer)["slot"], 0)
            self.assertIn("Purge it with VO_BOX_PURGE_REST", "\n".join(printer.responses.lines))

    def test_another_slot_still_ejects(self):
        printer = ran_out("max4")
        printer.operator("EJECT_FILAMENT_CONTROL SLOT=1")
        self.assertEqual(printer.variables()["slot1"], 0)
        self.assertEqual(rest(printer)["slot"], 0)
        checks.assert_no_errors(self, printer)

    def test_leaving_it_stops_the_question_and_keeps_the_purge(self):
        printer = ran_out("max4")
        printer.operator(PURGE + " LEAVE=1")
        self.assertEqual(rest(printer), {"slot": 0, "ask": False})
        self.assertEqual(count(printer, CYCLE), 0)
        printer.operator(PURGE)
        self.assert_purged(printer, 3)

    def test_a_queued_print_that_can_start_isnt_asked_about(self):
        printer = ran_out("max4")
        printer.lookup_object("vo_print_queue").status = {"next": "a"}
        self.assertEqual(rest(printer), {"slot": 0, "ask": False})

    def test_the_slot_is_remembered_past_the_hub_and_with_a_new_spool_in_it(self):
        """Then the sensors read as with the external spool loaded, or as with the slot loaded."""
        for printer_id in PRINTERS:
            for case in ("past the hub", "a new spool"):
                with self.subTest(printer=printer_id, case=case):
                    printer = ran_out(printer_id, present=("slot0", "slot1"), auto_read_rfid=0)
                    self.assertIsNone(rest(printer))
                    printer.vendor.inlets.discard("slot0")
                    printer.reactor.advance(printer.reactor.monotonic() + 2.)
                    self.assertEqual(printer.variables()[RECORD], {"slot": 0})
                    if case == "past the hub":
                        printer.vendor.hub_slot = None
                        self.assertFalse(printer.vendor.hardware.detects("hub"))
                    else:
                        printer.vendor.inlets.add("slot0")
                    printer.reactor.advance(printer.reactor.monotonic() + 2.)
                    self.assertEqual(rest(printer), {"slot": 0, "ask": True})
                    printer.operator(PURGE)
                    self.assert_purged(printer, 3)
                    printer.reactor.advance(printer.reactor.monotonic() + 20.)
                    grabbed = [move.distance for move in printer.vendor.hardware.steppers["slot0"].moves]
                    self.assertEqual(grabbed, [50.] if case == "a new spool" else [])
                    checks.assert_no_errors(self, printer)

    def test_filament_that_leaves_the_toolhead_is_forgotten(self):
        """What is fed by hand next is the external spool's, and is never purged as the slot's."""
        printer = ran_out("max4", present=("slot0", "slot1"))
        printer.vendor.inlets.discard("slot0")
        printer.reactor.advance(printer.reactor.monotonic() + 2.)
        tail_leaves(printer)
        printer.reactor.advance(printer.reactor.monotonic() + 2.)
        self.assertIsNone(printer.variables().get(RECORD))
        printer.set_filament_detected(True)
        self.assertIsNone(rest(printer))
        with self.assertRaisesRegex(printer.command_error, "no filament of a Box slot that ran out"):
            printer.command(PURGE)
        self.assertEqual(count(printer, CYCLE), 0)

    def test_stop_ends_the_purge_with_the_nozzle_off_and_the_rest_still_offered(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = ran_out(printer_id, clears_after=None)
                engine = printer.lookup_object("vo_box_motion").engine
                seen = []
                wipe = printer.gcode.register_command("_VO_WIPE_NOZZLE", None)

                def stop_in_the_second(gcmd):
                    seen.append(engine.task["purged"])
                    if len(seen) == 2:
                        engine.stop()
                    return wipe(gcmd)
                printer.gcode.register_command("_VO_WIPE_NOZZLE", stop_in_the_second)
                printer.operator(PURGE)
                self.assertEqual(seen[:2], [0., 100.])
                self.assertEqual(count(printer, CYCLE), 2)
                self.assertEqual(printer.status("extruder")["target"], 0.)
                self.assertEqual(rest(printer), {"slot": 0, "ask": True})
                self.assertFalse(printer.is_shutdown())

    def test_a_purge_that_never_clears_stops_after_4_m_and_ends_once_the_rest_is_out(self):
        printer = ran_out("max4", clears_after=None)
        printer.operator(PURGE)
        task = printer.status("vo_box_motion")["task"]
        self.assertEqual((task["current_step"], task["is_paused"], task["error"]["code"]),
                         ("BOX_PURGE", True, "QDE_004_017"))
        self.assertIn("then retry", task["error"]["message"])
        self.assertEqual(count(printer, CYCLE), 40)
        tail_leaves(printer)
        printer.operator("FLOW_RETRY")
        self.assertEqual(count(printer, CYCLE), 40)
        self.assertEqual(printer.variables()["last_load_slot"], EMPTY_SLOT)
        self.assertEqual(printer.status("extruder")["target"], 0.)

    def test_a_print_isnt_asked_about_or_purged_by_hand(self):
        printer = ran_out("max4")
        seen = []

        def look(gcmd):
            seen.append(rest(printer))
            try:
                printer.gcode.run_script_from_command(PURGE)
            except printer.command_error as e:
                seen.append(str(e))
        printer.gcode.register_command("TEST_LOOK", look)
        printer.start_print("; used_extruders = 0\nTEST_LOOK\n")
        self.assertIsNone(seen[0])
        self.assertIn("a print is printing", seen[1])
        self.assertEqual(rest(printer), {"slot": 0, "ask": True})
