"""Queued prints (vo_print_queue) started through QIDI's own virtual_sdcard, on every printer."""
from __future__ import annotations

import shutil
import unittest

from installer.tests.gcode_flow import checks, sdcard, slicer
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.test_runout_continue import (
    BLACK, PETG_BASIC, PLA_BASIC, PLA_MATTE, WHITE, box, filaments)
from installer.tests.gcode_flow.test_tool_without_slot import ToolWithoutSlotCase, metadata
from installer.tests.gcode_flow.test_tool_without_slot import box as four_tools

PRINTERS = (*FIRMWARE, "q2")
# 1A white and 1B black PLA Basic, 1C orange PETG, 1D empty.
LOADED = filaments(slot0=(PLA_BASIC, WHITE), slot1=(PLA_BASIC, BLACK), slot2=(PETG_BASIC, "FF8000"),
                   slot3=(PLA_BASIC, BLACK))


class PrintQueueCase(checks.FlowTestCase):
    def printer(self, printer_id, variables=None, saved_meshes=(), **setup):
        printer = FlowPrinter(printer_id, box=box(**setup), variables=dict(LOADED, **(variables or {})),
                              saved_meshes=saved_meshes)
        sdcard.point_at(printer)
        self.gcodes = printer.root / "gcodes"
        self.gcodes.mkdir(parents=True, exist_ok=True)
        printer.lookup_object("virtual_sdcard").sdcard_dirname = str(self.gcodes)
        for name in ("one", "two", "three"):
            (self.gcodes / f"{name}.gcode").write_text(f"M118 printed {name}\n")
        return printer

    def change(self, printer, action, **params):
        return printer.lookup_object("webhooks").call("vo_print_queue/change", action=action, **params)["id"]

    def start(self, printer, **params):
        printer.responses.lines.clear()
        try:
            printer.lookup_object("webhooks").call("vo_print_queue/start", **params)
        finally:
            printer.reactor.end_command()
        printer.reactor.advance(printer.reactor.monotonic())

    def printed(self, printer):
        return [line.split("printed ")[1] for line in printer.responses.lines if "printed " in line]

    def queue(self, printer):
        printer.lookup_object("vo_print_queue").files_read = None
        return printer.status("vo_print_queue")

    def names(self, printer):
        return [(entry["file"].split(".")[0], entry["copies"]) for entry in self.queue(printer)["entries"]]

    def slots(self, printer):
        return [entry["slots"] for entry in self.queue(printer)["entries"]]


class PrintQueueTests(PrintQueueCase):
    """A queued print starts hours after its slots were chosen and with other prints between. Started too early it runs
    into the last part, and started without a look at the Box it prints in whatever is there now."""

    def test_only_an_answer_starts_the_next_print(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                one = self.change(printer, "add", file="one.gcode", slots={"0": 2}, copies=2)
                self.change(printer, "add", file="two.gcode", slots={"0": 1})
                printer.reactor.advance(printer.reactor.monotonic() + 3600.)
                self.assertEqual(self.printed(printer), [])

                self.start(printer, id=one)
                checks.assert_no_errors(self, printer)
                self.assertEqual(self.printed(printer), ["one"])
                self.assertEqual(printer.lookup_object("save_variables").allVariables["value_t0"], "slot2")
                self.assertEqual(self.names(printer), [("one", 1), ("two", 1)])

                # The print ended, and nothing follows it by itself.
                printer.reactor.advance(printer.reactor.monotonic() + 3600.)
                self.assertEqual(self.printed(printer), ["one"])
                self.start(printer, id=one)
                self.assertEqual(self.names(printer), [("two", 1)])

    def test_a_second_answer_starts_nothing(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                one = self.change(printer, "add", file="one.gcode", slots={"0": 0})
                self.change(printer, "add", file="two.gcode", slots={"0": 1})
                self.start(printer, id=one)
                with self.assertRaisesRegex(Exception, "no longer in the queue"):
                    self.start(printer, id=one)
                self.assertEqual(self.names(printer), [("two", 1)])

    def test_a_print_running_or_paused_refuses_the_start(self):
        printer = self.printer("max4")
        one = self.change(printer, "add", file="one.gcode", slots={"0": 0})
        for state in ("printing", "paused"):
            with self.subTest(state=state):
                printer.lookup_object("print_stats").state = state
                with self.assertRaisesRegex(Exception, "already running"):
                    self.start(printer, id=one)
                # The queue still takes changes.
                two = self.change(printer, "add", file="two.gcode", slots={"0": 1})
                self.change(printer, "remove", id=two)
        self.assertEqual(self.names(printer), [("one", 1)])

    def test_the_same_filament_in_another_slot_takes_over(self):
        """The print before used up 1B, and 1D holds the same black PLA."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id, inlets=frozenset({"slot0", "slot1", "slot2", "slot3"}))
                one = self.change(printer, "add", file="one.gcode", slots={"0": 1, "1": 0})
                printer.vendor.pull("slot1")
                printer.reactor.advance(printer.reactor.monotonic() + 1.)
                self.assertEqual(self.slots(printer), [{"0": 3, "1": 0}])
                self.start(printer, id=one)
                self.assertEqual(self.printed(printer), ["one"])
                saved = printer.lookup_object("save_variables").allVariables
                self.assertEqual((saved["value_t0"], saved["value_t1"]), ("slot3", "slot0"))

    def test_another_color_brand_or_type_never_starts(self):
        """Whatever the runout setting allows during a print, one that hasn't started asks."""
        for held in ((PLA_BASIC, WHITE, 1), (PLA_BASIC, BLACK, 2), (PLA_MATTE, BLACK, 1), (PETG_BASIC, BLACK, 1)):
            with self.subTest(held=held):
                printer = self.printer("max4", {"vo_box_runout": "type"},
                                       inlets=frozenset({"slot0", "slot1", "slot2", "slot3"}))
                one = self.change(printer, "add", file="one.gcode", slots={"0": 1})
                two = self.change(printer, "add", file="two.gcode", slots={"0": 2})
                printer.vendor.pull("slot1")
                variables = printer.lookup_object("save_variables").allVariables
                variables["filament_slot3"], variables["color_slot3"], variables["vendor_slot3"] = (
                    held[0], [held[1]], held[2])
                printer.reactor.advance(printer.reactor.monotonic() + 1.)
                status = self.queue(printer)
                self.assertEqual(status["entries"][0]["missing"], ["0"])
                self.assertEqual(status["next"], two)
                with self.assertRaisesRegex(Exception, "Choose a slot for T0"):
                    self.start(printer, id=one)
                self.assertEqual(self.printed(printer), [])

                # Skipping it keeps its place, and the slot the operator chooses is used.
                self.start(printer, id=two)
                self.assertEqual(self.names(printer), [("one", 1)])
                self.change(printer, "edit", id=one, slots={"0": 3})
                self.start(printer, id=one)
                self.assertEqual(self.printed(printer), ["one"])

    def test_the_status_says_which_slots_take_over(self):
        """The UIs count these slots' spools, so they are the ones a runout then goes on to."""
        everything = frozenset({"slot0", "slot1", "slot2", "slot3"})
        cases = (
            ({"vo_box_runout": "pause"}, {"0": [], "1": [], "2": [], "3": []}),
            # 1D holds the same black as 1B, so it comes before 1A's white.
            ({"vo_box_runout": "type"}, {"0": [1, 3], "1": [3, 0], "2": [], "3": [1, 0]}),
            ({"vo_box_runout": "type_color"}, {"0": [], "1": [3], "2": [], "3": [1]}),
            # A saved order comes before the setting, and the print pauses at its end.
            ({"vo_box_runout": "type", "vo_box_backups": {"1": [0]}}, {"0": [1], "1": [0], "2": [], "3": [1, 0]}),
        )
        for variables, expected in cases:
            with self.subTest(variables=variables):
                printer = self.printer("max4", variables, inlets=everything)
                self.assertEqual(self.queue(printer)["takes_over"], expected)
                continues = printer.lookup_object("vo_box_runout_continue")
                now = printer.reactor.monotonic()
                self.assertEqual({slot: continues.pick(int(slot), None, now)[0] for slot in expected},
                                 {slot: (chain or [None])[0] for slot, chain in expected.items()})

    def test_a_missing_filament_still_has_its_name(self):
        printer = self.printer("max4")
        self.change(printer, "add", file="one.gcode", slots={"0": 1, "1": None})
        printer.vendor.pull("slot1")
        printer.reactor.advance(printer.reactor.monotonic() + 1.)
        entry = self.queue(printer)["entries"][0]
        self.assertEqual(entry["missing"], ["0", "1"])
        self.assertEqual((entry["filaments"]["0"]["type"], entry["filaments"]["0"]["color"].lstrip("#")), ("PLA", BLACK))
        self.assertEqual(entry["filaments"]["1"], {"type": "", "name": "", "vendor": "", "color": ""})

    def test_the_external_spool_is_compared_by_its_saved_filament(self):
        """Nothing on the printer sees which spool feeds it, so only the filament saved for it can say it changed."""
        printer = self.printer("max4", filaments(slot16=(PLA_BASIC, WHITE)))
        one = self.change(printer, "add", file="one.gcode", slots={"0": 16})
        self.assertEqual(self.queue(printer)["next"], one)
        # A Box slot with the same filament never stands in for it.
        printer.command('SAVE_VARIABLE VARIABLE=filament_slot16 VALUE="\'%s\'"' % (PETG_BASIC,))
        self.assertEqual(self.queue(printer)["entries"][0]["missing"], ["0"])
        printer.command('SAVE_VARIABLE VARIABLE=filament_slot16 VALUE="\'%s\'"' % (PLA_BASIC,))
        self.start(printer, id=one)
        self.assertEqual(self.printed(printer), ["one"])

    def test_two_filaments_never_share_a_replacement(self):
        printer = self.printer("max4", inlets=frozenset({"slot0", "slot1", "slot2", "slot3"}))
        self.change(printer, "add", file="one.gcode", slots={"0": 1, "1": 3})
        printer.vendor.pull("slot1")
        printer.reactor.advance(printer.reactor.monotonic() + 1.)
        self.assertEqual(self.queue(printer)["entries"][0]["missing"], ["0"])

    def test_a_file_uploaded_again_or_deleted_does_not_start(self):
        printer = self.printer("max4")
        one = self.change(printer, "add", file="one.gcode", slots={"0": 0})
        two = self.change(printer, "add", file="two.gcode", slots={"0": 0})
        three = self.change(printer, "add", file="three.gcode", slots={"0": 0})
        (self.gcodes / "one.gcode").write_text("M118 printed something else\n")
        (self.gcodes / "two.gcode").unlink()
        status = self.queue(printer)
        self.assertEqual([entry["problem"] for entry in status["entries"]], ["file_changed", "file_missing", ""])
        self.assertEqual(status["next"], three)
        for entry, message in ((one, "uploaded again"), (two, "was deleted")):
            with self.assertRaisesRegex(Exception, message):
                self.start(printer, id=entry)
        self.change(printer, "edit", id=one, slots={"0": 0})
        self.start(printer, id=one)
        self.assertEqual(self.printed(printer), ["something else"])

    def test_a_refused_start_leaves_the_print_queued(self):
        """vo_print_guard refuses it as it does any print start."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                one = self.change(printer, "add", file="one.gcode", slots={"0": 0}, copies=3, mesh_profile="")
                (printer.root / ".vo_firmware_update_pending.json").write_text("{}")
                with self.assertRaises(Exception):
                    self.start(printer, id=one)
                # Its mesh isn't left for the next print.
                self.assertIsNone(printer.status("vo_print_choice")["mesh_profile"])
                with self.assertRaises(Exception):
                    self.start(printer, file="two.gcode", slots={"0": 0}, copies=4)
                self.assertEqual(self.printed(printer), [])
                self.assertEqual(self.names(printer), [("one", 3)])

    def test_several_copies_started_now_follow_first(self):
        printer = self.printer("max4")
        self.change(printer, "add", file="one.gcode", slots={"0": 0})
        self.start(printer, file="two.gcode", slots={"0": 1}, copies=4)
        self.assertEqual(self.printed(printer), ["two"])
        self.assertEqual(self.names(printer), [("two", 3), ("one", 1)])

    def test_the_queue_survives_a_restart_and_starts_nothing(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                self.change(printer, "add", file="one.gcode", slots={"0": 1}, copies=2)
                two = self.change(printer, "add", file="two.gcode", slots={"0": None})
                self.change(printer, "move", id=two, to=0)
                saved = printer.lookup_object("save_variables").allVariables["vo_print_queue"]
                again = self.printer(printer_id, {"vo_print_queue": [*saved, {"id": "broken"}, 7]})
                again.reactor.advance(again.reactor.monotonic() + 3600.)
                self.assertEqual(self.printed(again), [])
                self.assertEqual(self.names(again), [("two", 1), ("one", 2)])
                self.assertEqual(self.queue(again)["entries"][0]["missing"], ["0"])

    def test_the_queue_takes_changes_while_a_print_start_holds_the_lock(self):
        """A print start holds the G-code lock for minutes, and the operator adds the next print meanwhile."""
        printer = self.printer("max4")
        with printer.gcode.get_mutex():
            one = self.change(printer, "add", file="one.gcode", slots={"0": 0})
            self.change(printer, "edit", id=one, copies=2)
        self.assertEqual(self.names(printer), [("one", 2)])

    def test_a_full_queue_refuses_another_print(self):
        printer = self.printer("max4")
        for _ in range(50):
            self.change(printer, "add", file="one.gcode", slots={"0": 0})
        with self.assertRaisesRegex(Exception, "holds 50 prints"):
            self.change(printer, "add", file="two.gcode", slots={"0": 0})
        self.assertEqual(len(self.names(printer)), 50)

    def run_three(self, printer_id, during, tools=(0,), ends="complete", name="three", **setup):
        """A print of NAME.gcode started as a slicer starts it, with `during(printer)` run partway through, once its
        tools have been read. The simulated clock runs a print to its end, so the checks are a line of it."""
        printer = self.printer(printer_id, **setup)

        def partway(gcmd):
            printer.reactor.pause(printer.reactor.monotonic() + 10.)
            during(printer)
        printer.gcode.register_command("TEST_PARTWAY", partway)
        used = ", ".join("10.0" if tool in tools else "0.0" for tool in range(4))
        file = f"{name}.gcode"
        (self.gcodes / file).write_text(f"TEST_PARTWAY\nM118 printed {name}\n; filament used [mm] = {used}\n"
                                        "; filament_type = PLA;PLA;PLA;PLA\n")
        cache = printer.root / ".cache"
        cache.mkdir(exist_ok=True)
        shutil.copy2(self.gcodes / file, cache / file)
        printer.command(f'SDCARD_PRINT_FILE FILENAME="{file}"')
        checks.assert_no_errors(self, printer)
        self.assertEqual(printer.status("print_stats")["state"], ends)
        printer.gcode.register_command("TEST_PARTWAY", None)
        printer.gcode.register_command("TEST_PARTWAY", lambda gcmd: None)
        return printer

    def last(self, printer):
        return self.queue(printer)["last"]

    def test_more_of_a_slicers_print_and_running_it_again(self):
        def during(printer):
            self.change(printer, "add", file="one.gcode", slots={"0": 0})
            self.assertEqual(self.last(printer)["slots"], {"0": 0, "1": 2})
            self.change(printer, "more", copies=2)
            self.change(printer, "more", copies=1)
            self.assertEqual(self.names(printer), [("three", 3), ("one", 1)])
            self.assertEqual(self.slots(printer)[0], {"0": 0, "1": 2})
            with self.assertRaisesRegex(Exception, "up to 100 copies"):
                self.change(printer, "more", copies=98)

        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.run_three(printer_id, during, tools=(0, 1))
                with self.assertRaisesRegex(Exception, "No print is running"):
                    self.change(printer, "more", copies=1)
                self.start(printer, id="last")
                self.assertEqual(self.printed(printer), ["three"])
                self.assertEqual(self.names(printer), [("three", 3), ("one", 1)])

    def test_a_percent_sign_in_a_name_is_kept(self):
        """Klipper's saved variables can't hold one. Queueing such a file shut Klipper down, also during a print, and
        Print more queued the print before it."""
        name, mesh = "Benchy 15% infill", "PEI 50%"

        def during(printer):
            self.change(printer, "add", file=f"{name}.gcode", slots={"0": 0}, mesh_profile=mesh)
            self.change(printer, "more", copies=2)
            self.assertEqual(self.names(printer), [(name, 2), (name, 1)])

        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.run_three(printer_id, during, name=name, saved_meshes=(mesh,))
                self.assertFalse(printer.in_shutdown_state)
                file = self.gcodes / f"{name}.gcode"
                self.assertNotIn("%", (printer.config_root / "saved_variables.cfg").read_text(encoding="utf-8"))

                again = self.printer(printer_id, {key: value for key, value in printer.variables().items()
                                                  if key.startswith("vo_print_queue")}, saved_meshes=(mesh,))
                shutil.copy2(file, self.gcodes / file.name)
                status = self.queue(again)
                self.assertEqual([(entry["file"], entry["mesh_profile"], entry["problem"])
                                  for entry in (*status["entries"], status["last"])],
                                 [(file.name, None, ""), (file.name, mesh, ""), (file.name, None, "")])
                again.gcode.register_command("TEST_PARTWAY", lambda gcmd: None)
                for entry in ("last", status["entries"][1]["id"]):
                    self.start(again, id=entry)
                    checks.assert_no_errors(self, again)
                    self.assertEqual(self.printed(again), [name])
                self.assertEqual(self.names(again), [(name, 2)])

    def test_a_queue_that_cannot_be_saved_leaves_klipper_running(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                one = self.change(printer, "add", file="one.gcode", slots={"0": 0})
                variables = printer.lookup_object("save_variables").allVariables
                variables["odd"] = "50%"
                with self.assertRaisesRegex(printer.command_error, "Unable to save variable"):
                    self.change(printer, "add", file="two.gcode", slots={"0": 1})
                with self.assertRaisesRegex(printer.command_error, "Unable to save variable"):
                    printer.operator("SAVE_VARIABLE VARIABLE=vo_start_bed_mesh_profile VALUE='\"PEI 50%\"'")
                self.assertFalse(printer.in_shutdown_state)
                self.assertEqual(self.names(printer), [("one", 1)])
                del variables["odd"]
                self.change(printer, "add", file="two.gcode", slots={"0": 1})
                self.start(printer, id=one)
                self.assertEqual((self.printed(printer), self.names(printer)), (["one"], [("two", 1)]))

    def test_a_cancelled_print_runs_again_and_nothing_follows_it_by_itself(self):
        def during(printer):
            self.change(printer, "add", file="one.gcode", slots={"0": 0})
            printer.idle()
            printer.gcode.run_script_from_command("PAUSE")

        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.run_three(printer_id, during, ends="paused")
                printer.operator("CANCEL_PRINT")
                self.assertEqual(printer.status("print_stats")["state"], "cancelled")
                printer.responses.lines.clear()
                self.wait(printer, 3600.)
                self.assertEqual(self.printed(printer), [])
                self.start(printer, id="last")
                self.assertEqual(self.printed(printer), ["three"])
                self.assertEqual(self.names(printer), [("one", 1)])

    def test_running_it_again_asks_for_the_color_it_started_with(self):
        """The print began on white in 1A, ran out, and ended on black in 1B."""
        def during(printer):
            printer.vendor.pull("slot0")
            printer.lookup_object("save_variables").allVariables["value_t0"] = "slot1"
            self.change(printer, "more", copies=1)

        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.run_three(printer_id, during)
                status = self.queue(printer)
                self.assertEqual((status["last"]["missing"], status["entries"][0]["missing"]), (["0"], ["0"]))
                with self.assertRaisesRegex(Exception, "Choose a slot for T0"):
                    self.start(printer, id="last")
                self.assertEqual(self.printed(printer), [])

    def runs_dry(self, printer, slot):
        """The end of SLOT's spool passes its inlet, between two of Klipper's looks at the status."""
        self.queue(printer)
        printer.vendor.pull(slot)
        printer.reactor.pause(printer.reactor.monotonic() + 1.)

    def ran_out(self, printer):
        return [(entry["missing"], entry["ran_out"]) for entry in self.queue(printer)["entries"]]

    def test_a_spool_that_ran_out_during_a_print_is_told_from_one_taken_out(self):
        """Only the first gives a notification. The print prints from 1A, and the operator pulls out 1B meanwhile."""
        def during(printer):
            self.change(printer, "add", file="one.gcode", slots={"0": 0})
            self.change(printer, "add", file="two.gcode", slots={"0": 1})
            self.runs_dry(printer, "slot1")
            self.assertEqual(self.ran_out(printer), [([], []), (["0"], [])])
            self.runs_dry(printer, "slot0")
            self.assertEqual(self.ran_out(printer), [(["0"], ["0"]), (["0"], [])])

        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.run_three(printer_id, during)
                # It stays after the print, and until the operator has seen to the entry.
                self.assertEqual(self.ran_out(printer), [(["0"], ["0"]), (["0"], [])])
                saved = printer.lookup_object("save_variables").allVariables["vo_print_queue"]
                self.change(printer, "edit", id=self.queue(printer)["entries"][0]["id"], slots={"0": 0})
                self.assertEqual(self.ran_out(printer), [(["0"], []), (["0"], [])])
                # A Klipper restart finds the slot empty, which is nothing new.
                again = self.printer(printer_id, {"vo_print_queue": saved}, inlets=frozenset({"slot2"}))
                self.wait(again, 1.)
                self.assertEqual(self.ran_out(again), [(["0"], []), (["0"], [])])

    def test_a_slot_changed_or_emptied_by_the_operator_did_not_run_out(self):
        def edited(printer):
            self.change(printer, "add", file="one.gcode", slots={"0": 0})
            self.queue(printer)
            printer.lookup_object("save_variables").allVariables["color_slot0"] = ["FF8000"]
            self.assertEqual(self.ran_out(printer), [(["0"], [])])
        self.run_three("max4", edited)
        printer = self.printer("max4")
        self.change(printer, "add", file="one.gcode", slots={"0": 0})
        self.runs_dry(printer, "slot0")
        self.assertEqual(self.ran_out(printer), [(["0"], [])])

    def test_a_spool_with_the_same_filament_elsewhere_ran_out_only_with_the_last_of_them(self):
        """1B and 1D hold the same black PLA, and the print goes from one to the other."""
        def during(printer):
            self.change(printer, "add", file="one.gcode", slots={"0": 1})
            self.runs_dry(printer, "slot1")
            self.assertEqual((self.slots(printer), self.ran_out(printer)), ([{"0": 3}], [([], [])]))
            printer.lookup_object("save_variables").allVariables["last_load_slot"] = "slot3"
            self.runs_dry(printer, "slot3")
            self.assertEqual(self.ran_out(printer), [(["0"], ["0"])])
        self.run_three("max4", during, loaded_slot="slot1", tools={0: "slot1", 1: "slot2"},
                       inlets=frozenset({"slot0", "slot1", "slot2", "slot3"}))

    def test_the_last_print_is_known_after_a_restart_and_a_power_cut(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.run_three(printer_id, lambda printer: None)
                file = self.gcodes / "three.gcode"
                saved = printer.lookup_object("save_variables").allVariables["vo_print_queue_last"]
                again = self.printer(printer_id, {"vo_print_queue_last": saved, "value_t0": "slot1"})
                shutil.copy2(file, self.gcodes / "three.gcode")
                self.assertEqual((self.last(again)["slots"], self.last(again)["problem"]), ({"0": 0}, ""))
                # QIDI's resume after a power cut prints its own copy, by its path.
                stats = again.lookup_object("print_stats")
                stats.set_current_file("/home/qidi/printer_data/.cache/three.gcode", "1", "native")
                stats.note_start()
                self.assertEqual(self.last(again)["slots"], {"0": 0})
                stats.note_complete()
                # The record of one print never stands in for another.
                stats.set_current_file("gone.gcode", "1", "native")
                stats.note_start()
                self.assertIsNone(self.last(again))

    def test_a_print_whose_filaments_are_unknown_is_not_offered_again(self):
        """Without the tools, a rerun would print from whatever the tools are set to by then."""
        def during(printer):
            self.assertIsNone(self.last(printer))
            with self.assertRaisesRegex(Exception, "No print is running to print more of"):
                self.change(printer, "more", copies=1)
        printer = self.run_three("max4", during, tools=())
        with self.assertRaisesRegex(Exception, "no print to run again"):
            self.start(printer, id="last")

    def test_use_qidi_box_changed_since_asks(self):
        """With the Box off print start prints every filament from the external spool, and with it on from the slots
        the tools were last set to, neither of which the operator chose for this print."""
        printer = self.printer("max4")
        one = self.change(printer, "add", file="one.gcode", slots={"0": 0})
        two = self.change(printer, "add", file="two.gcode")
        problems = lambda: [entry["problem"] for entry in self.queue(printer)["entries"]]  # noqa: E731
        self.assertEqual(problems(), ["", "box_on"])
        with self.assertRaisesRegex(Exception, "Box is on now"):
            self.start(printer, id=two)
        printer.command("SAVE_VARIABLE VARIABLE=enable_box VALUE=0")
        self.assertEqual(problems(), ["box_off", ""])
        with self.assertRaisesRegex(Exception, "Box is off now"):
            self.start(printer, id=one)
        # Off only for the last print's external spool, the next print's start turns it on.
        printer.lookup_object("save_variables").allVariables["vo_box_off_for_external_tool"] = 1
        self.assertEqual(problems(), ["", "box_on"])

    def timelapse(self, printer, progress):
        printer.lookup_object("webhooks").call("vo_print_queue/timelapse", progress=progress)

    def wait_action(self, printer, action):
        printer.lookup_object("webhooks").call("vo_print_queue/wait", action=action)

    def wait(self, printer, seconds):
        printer.reactor.advance(printer.reactor.monotonic() + seconds)

    def test_a_confirmed_print_waits_for_the_timelapse(self):
        """Selecting its file deletes the frames the last print's video is made from."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                one = self.change(printer, "add", file="one.gcode", slots={"0": 0})
                two = self.change(printer, "add", file="two.gcode", slots={"0": 0})
                self.timelapse(printer, 40)
                self.start(printer, id=one)
                status = self.queue(printer)
                self.assertEqual((status["saving"], status["waiting"]), (40, {"id": one, "file": "one.gcode", "plateindex": None}))
                with self.assertRaisesRegex(Exception, "already waits for the timelapse"):
                    self.start(printer, id=two)
                self.wait(printer, 50.)
                self.assertEqual(self.printed(printer), [])
                self.timelapse(printer, 90)
                self.wait(printer, 50.)
                self.assertEqual(self.printed(printer), [])
                self.timelapse(printer, None)
                self.wait(printer, 2.)
                self.assertEqual(self.printed(printer), ["one"])
                self.assertEqual(self.names(printer), [("two", 1)])
                self.assertIsNone(self.queue(printer)["waiting"])

    def test_the_wait_ends_without_moonraker_and_without_the_video(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                for file in ("one", "two"):
                    self.change(printer, "add", file=file + ".gcode", slots={"0": 0})
                first, second = [entry["id"] for entry in self.queue(printer)["entries"]]
                # Moonraker stopped, and says nothing more.
                self.timelapse(printer, 10)
                self.start(printer, id=first)
                self.wait(printer, 65.)
                self.assertEqual(self.printed(printer), ["one"])

                # Given up by the operator, with a Moonraker that doesn't end it.
                self.timelapse(printer, 10)
                self.start(printer, id=second)
                self.wait_action(printer, "skip")
                self.assertEqual(self.printed(printer), [])
                self.wait(printer, 20.)
                self.assertEqual(self.printed(printer), ["two"])

    def test_a_wait_that_is_cancelled_or_overtaken_starts_nothing(self):
        for ends in ("cancel", "another print"):
            with self.subTest(ends):
                printer = self.printer("max4")
                one = self.change(printer, "add", file="one.gcode", slots={"0": 0})
                self.timelapse(printer, 10)
                self.start(printer, id=one)
                if ends == "cancel":
                    self.wait_action(printer, "cancel")
                else:
                    # From a slicer. Its part is then on the plate.
                    cache = printer.root / ".cache"
                    cache.mkdir(exist_ok=True)
                    shutil.copy2(self.gcodes / "three.gcode", cache / "three.gcode")
                    printer.command('SDCARD_PRINT_FILE FILENAME="three.gcode"')
                self.timelapse(printer, None)
                self.wait(printer, 120.)
                self.assertNotIn("one", self.printed(printer))
                self.assertEqual(self.names(printer), [("one", 1)])
                with self.assertRaisesRegex(Exception, "No print is waiting"):
                    self.wait_action(printer, "skip")

    def test_a_start_refused_after_the_wait_says_why(self):
        printer = self.printer("max4")
        one = self.change(printer, "add", file="one.gcode", slots={"0": 0})
        self.timelapse(printer, 10)
        self.start(printer, id=one)
        printer.vendor.pull("slot0")
        self.timelapse(printer, None)
        self.wait(printer, 2.)
        self.assertEqual(self.printed(printer), [])
        status = self.queue(printer)
        self.assertEqual((status["error"], status["waiting"]), ("Choose a slot for T0.", None))
        self.assertEqual(self.names(printer), [("one", 1)])
        # What is missing already is said at once, without a wait.
        self.timelapse(printer, 10)
        with self.assertRaisesRegex(Exception, "Choose a slot for T0"):
            self.start(printer, id=one)
        self.assertIsNone(self.queue(printer)["waiting"])

    def test_requests_that_make_no_sense_change_nothing(self):
        printer = self.printer("max4")
        for params in (dict(file="../one.gcode"), dict(file=""), dict(file="four.gcode"),
                       dict(file="one.gcode", slots={"0": 17}), dict(file="one.gcode", slots={"T0": 1}),
                       dict(file="one.gcode", copies=0), dict(file="one.gcode", copies=101),
                       dict(file="one.gcode", mesh_profile="no such mesh")):
            with self.subTest(**params), self.assertRaises(Exception):
                self.change(printer, "add", **params)
        self.assertEqual(self.names(printer), [])

    # ---- A paired printer takes a copy (vo-services peers) ----

    def aside(self, printer, action, take="t1", **params):
        if action == "set_aside":
            params = dict({"printer": "p2", "name": "Max 4 left"}, **params)
        return printer.lookup_object("webhooks").call("vo_print_queue/change", action=action, take=take, **params)

    def away(self, printer):
        return [(copy["take"], copy["file"].split(".")[0], copy["place"]) for copy in self.queue(printer)["away"]]

    def test_a_copy_set_aside_starts_nowhere_here_and_goes_back_in_its_place(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                one, two, three = (self.change(printer, "add", file=name + ".gcode", slots={"0": 0}, copies=copies)
                                   for name, copies in (("one", 1), ("two", 1), ("three", 2)))
                answer = self.aside(printer, "set_aside", id=two)
                self.assertEqual((answer["ok"], answer["file"], answer["size"]),
                                 (True, "two.gcode", (self.gcodes / "two.gcode").stat().st_size))
                # The answer was lost, and it is asked for again.
                self.assertEqual(self.aside(printer, "set_aside", id=two), answer)
                self.assertEqual(self.names(printer), [("one", 1), ("three", 2)])
                self.assertEqual(self.away(printer), [("t1", "two", 1)])
                with self.assertRaisesRegex(Exception, "no longer in the queue"):
                    self.start(printer, id=two)
                # Another printer comes too late.
                self.assertEqual(self.aside(printer, "set_aside", "t2", id=two), {"ok": False, "reason": "taken"})

                # One of two copies, given back twice.
                self.aside(printer, "set_aside", "t3", id=three)
                self.assertEqual(self.names(printer), [("one", 1), ("three", 1)])
                for _ in range(2):
                    self.aside(printer, "give_back", "t3")
                self.assertEqual(self.names(printer), [("one", 1), ("three", 2)])

                self.start(printer, id=one)
                self.assertEqual(self.away(printer), [("t1", "two", 0)])
                self.aside(printer, "give_back")
                self.assertEqual(self.names(printer), [("two", 1), ("three", 2)])
                self.start(printer, id=two)
                self.assertEqual(self.printed(printer), ["two"])

    def test_a_copy_that_was_printed_there_is_gone(self):
        printer = self.printer("max4")
        one = self.change(printer, "add", file="one.gcode", slots={"0": 0})
        self.aside(printer, "set_aside", id=one)
        self.assertEqual(self.aside(printer, "commit"), {"ok": True})
        self.assertEqual(self.aside(printer, "commit"), {"ok": True})
        for _ in range(2):
            self.aside(printer, "drop")
        self.assertEqual((self.names(printer), self.away(printer)), ([], []))

    def test_a_copy_taken_back_by_hand_is_refused_to_the_other_printer(self):
        printer = self.printer("max4")
        one = self.change(printer, "add", file="one.gcode", slots={"0": 0})
        self.aside(printer, "set_aside", id=one)
        self.aside(printer, "give_back")
        self.assertEqual(self.aside(printer, "commit"), {"ok": False, "reason": "taken_back"})
        self.aside(printer, "drop")
        self.assertEqual(self.names(printer), [("one", 1)])

    def test_a_copy_set_aside_survives_a_restart_and_never_comes_back_by_itself(self):
        printer = self.printer("max4")
        one = self.change(printer, "add", file="one.gcode", slots={"0": 0}, copies=2)
        self.aside(printer, "set_aside", id=one)
        saved = printer.lookup_object("save_variables").allVariables["vo_print_queue"]
        # One that can't be read may be printed there, so it isn't queued here.
        broken = dict(saved[1], away={"take": 7})
        again = self.printer("max4", {"vo_print_queue": [*saved, broken]})
        again.reactor.advance(again.reactor.monotonic() + 7 * 24 * 3600.)
        self.assertEqual((self.names(again), self.away(again)), ([("one", 1)], [("t1", "one", 1)]))
        self.aside(again, "give_back")
        self.assertEqual(self.names(again), [("one", 2)])

    def test_an_edited_print_takes_its_copy_back_on_its_own(self):
        printer = self.printer("max4")
        one = self.change(printer, "add", file="one.gcode", slots={"0": 0}, copies=2)
        self.aside(printer, "set_aside", id=one)
        self.change(printer, "edit", id=one, slots={"0": 1})
        self.aside(printer, "give_back")
        self.assertEqual(self.names(printer), [("one", 1), ("one", 1)])
        self.assertEqual(self.slots(printer), [{"0": 1}, {"0": 0}])
        self.assertEqual(len({entry["id"] for entry in self.queue(printer)["entries"]}), 2)

    def test_what_starts_here_or_changed_is_not_given_away(self):
        printer = self.printer("max4")
        one = self.change(printer, "add", file="one.gcode", slots={"0": 0})
        two = self.change(printer, "add", file="two.gcode", slots={"0": 0})
        (self.gcodes / "two.gcode").write_text("M118 printed something else\n")
        self.assertEqual(self.aside(printer, "set_aside", id=two), {"ok": False, "reason": "changed"})
        # Its plate was cleared here, and it waits for the timelapse.
        self.timelapse(printer, 10)
        self.start(printer, id=one)
        self.assertEqual(self.aside(printer, "set_aside", id=one), {"ok": False, "reason": "taken"})

    def take(self, printer, **params):
        """What became of the take t1 on the printer that took it."""
        return printer.lookup_object("webhooks").call("vo_print_queue/take", take="t1", **params)["state"]

    def test_a_taken_print_starts_once_and_is_known_after_a_restart(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                plate = self.queue(printer)["plate"]
                self.assertEqual(self.take(printer), "none")
                self.start(printer, file="one.gcode", slots={"0": 1}, take="t1", plate=plate)
                checks.assert_no_errors(self, printer)
                self.assertEqual(self.printed(printer), ["one"])
                self.assertEqual(printer.lookup_object("save_variables").allVariables["value_t0"], "slot1")
                self.assertEqual((self.take(printer), self.take(printer, end=True)), ("started", "started"))
                self.assertEqual(self.names(printer), [])
                self.assertNotEqual(self.queue(printer)["plate"], plate)
                with self.assertRaisesRegex(Exception, "already"):
                    self.start(printer, file="one.gcode", slots={"0": 1}, take="t1",
                               plate=self.queue(printer)["plate"])
                again = self.printer(printer_id, dict(printer.lookup_object("save_variables").allVariables))
                self.assertEqual(self.take(again), "started")

    def test_an_ended_take_never_starts(self):
        """Its copy went back to the other printer, and the start request was still on the way."""
        printer = self.printer("max4")
        self.assertEqual(self.take(printer, end=True), "none")
        with self.assertRaisesRegex(Exception, "given back"):
            self.start(printer, file="one.gcode", slots={"0": 1}, take="t1", plate=self.queue(printer)["plate"])
        self.assertEqual(self.printed(printer), [])

    def test_a_plate_cleared_before_another_print_starts_nothing(self):
        """The file took minutes to arrive, and a print ran and was cancelled meanwhile."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                plate = self.queue(printer)["plate"]
                self.start(printer, file="two.gcode", slots={"0": 0})
                with self.assertRaisesRegex(Exception, "Another print started"):
                    self.start(printer, file="one.gcode", slots={"0": 1}, take="t1", plate=plate)
                self.assertEqual((self.printed(printer), self.take(printer)), ([], "none"))

    def test_a_refused_take_did_not_start(self):
        printer = self.printer("max4")
        (printer.root / ".vo_firmware_update_pending.json").write_text("{}")
        with self.assertRaises(Exception):
            self.start(printer, file="one.gcode", slots={"0": 1}, take="t1", plate=self.queue(printer)["plate"])
        self.assertEqual((self.printed(printer), self.take(printer, end=True)), ([], "none"))

    def test_a_take_that_waits_for_the_timelapse_is_starting_until_it_ends(self):
        for ends in ("started", "ended", "cancelled", "refused"):
            with self.subTest(ends):
                printer = self.printer("max4")
                self.timelapse(printer, 10)
                self.start(printer, file="one.gcode", slots={"0": 0}, take="t1", plate=self.queue(printer)["plate"])
                self.assertEqual(self.take(printer), "starting")
                if ends == "ended":
                    self.assertEqual(self.take(printer, end=True), "none")
                elif ends == "cancelled":
                    self.wait_action(printer, "cancel")
                elif ends == "refused":
                    printer.vendor.pull("slot0")
                self.timelapse(printer, None)
                self.wait(printer, 5.)
                started = ends == "started"
                self.assertEqual((self.printed(printer), self.take(printer)),
                                 (["one"], "started") if started else ([], "none"))

    def test_a_take_that_waits_for_the_lock_is_starting(self):
        """Another G-code command holds it, so nobody can say yet that the print won't start."""
        printer = self.printer("max4")
        plate, seen = self.queue(printer)["plate"], []
        inner = printer.lookup_object("vo_print_queue")._confirmed

        def confirmed(*args, **kwargs):
            seen.append(self.take(printer, end=True))
            return inner(*args, **kwargs)
        printer.lookup_object("vo_print_queue")._confirmed = confirmed
        self.start(printer, file="one.gcode", slots={"0": 0}, take="t1", plate=plate)
        self.assertEqual((seen, self.printed(printer), self.take(printer)), (["starting"], ["one"], "started"))


class StartAnswerTests(ToolWithoutSlotCase):
    def test_a_slot_given_during_the_start_is_the_one_run_again(self):
        """The file names a fifth filament, and print start asks where it is."""
        printer = FlowPrinter("max4", box=four_tools())
        printer.set_filament_detected(False)
        text = slicer.print_from_start("orca", "max4", filaments=[slicer.Filament()] * 8, tool=3,
                                       toolchanges=9).text + metadata((3, 4))
        gcodes = printer.root / "gcodes"
        gcodes.mkdir(exist_ok=True)
        printer.lookup_object("virtual_sdcard").sdcard_dirname = str(gcodes)
        (gcodes / "job.gcode").write_text(text)
        printer.print_file(text)
        self.assert_asks(printer, 4)
        printer.command("VO_RUNOUT_CONTINUE SLOT=1")
        self.assert_printed(printer)
        saved = printer.variables()["vo_print_queue_last"]
        self.assertEqual({tool: held["slot"] for tool, held in saved["tools"].items()}, {3: 3, 4: 1})


if __name__ == "__main__":
    unittest.main()
