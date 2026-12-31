"""A print paused by a runout, continued from another Box slot, the refilled one, or the external spool with
VO_RUNOUT_CONTINUE (Valve Oil's box_runout_continue module), on every printer; and the pause alert's reason
(vo_load_alert) for a runout and for the operator's own pause."""
from __future__ import annotations

import json
import sqlite3
import sys
import types
from contextlib import closing
from unittest.mock import patch

from installer.tests.gcode_flow import box_hardware, checks, hardware, slicer
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup
from installer.tests.helpers import REPO_ROOT

PRINT_TEMPERATURE = 220.
AT = (150., 150.)
TOOLS = {0: "slot0", 1: "slot2"}
END = ["OPTIMIZED_END_PRINT_FILAMENT_PREP T=0", "OPTIMIZED_END_NOZZLE_COOLDOWN_START EXHAUST_SPEED=0"]
# QIDI's filaments by ID, and colors, as QIDI's firmware saves them. It resolves the numbers its earlier firmware saved
# to QIDI PLA Basic, and a slot with no filament saved too.
PLA_BASIC, PLA_MATTE, PLA_SILK, PLA_CF, PETG_BASIC = "QFA00", "QFA01", "QFA05", "QFA50", "QFG00"
WHITE, BLACK = "FAFAFA", "060606"


def filaments(**slots):
    """Saved variables for each slot's filament: slot=(filament ID, color, or a list of them)."""
    variables = {}
    for slot, (filament, color) in slots.items():
        number = slot.removeprefix("slot")
        variables.update({f"filament_slot{number}": filament,
                          f"color_slot{number}": color if isinstance(color, list) else [color],
                          f"vendor_slot{number}": 1})
    return variables


def library(printer, **own):
    """The filament library the installer creates, with QIDI's list, and the operator's own filaments:
    name=(ID, type)."""
    path = printer.root / "valve_oil" / "filaments.db"
    path.parent.mkdir(exist_ok=True)
    qidi = printer.lookup_object("multi_color_controller").fila_json.material_data
    with closing(sqlite3.connect(str(path))) as database:
        database.executescript((REPO_ROOT / "installer/filaments/schema.sql").read_text(encoding="utf-8"))
        for position, (name, entry) in enumerate(qidi.items()):
            database.execute("INSERT OR IGNORE INTO shipped VALUES (?, ?, ?, ?, '')",
                             (entry["filament_id"], position, name, json.dumps(entry)))
        for position, (name, (filament_id, kind)) in enumerate(own.items()):
            entry = dict(qidi["Generic PLA"], filament_id=filament_id, type=kind, filament_vendor=name.split()[0])
            database.execute("INSERT INTO operator VALUES (?, 'own', ?, ?, ?, NULL)",
                             (filament_id, position, name, json.dumps(entry)))
        database.commit()


def box(**overrides):
    setup = dict(boxes=1, enable_box=1, loaded_slot="slot0", current_tool=0, tools=dict(TOOLS),
                 inlets=frozenset({"slot0", "slot1", "slot2"}))
    setup.update(overrides)
    return BoxSetup(**setup)


class RunoutContinueTests(checks.FlowTestCase):
    def runout(self, printer_id, setup=None, after=(), variables=None, hold_auto=False):
        """A print on T0 whose slot, 1A, runs out partway, then `after`. On the printer the toolhead sensor's runout
        G-code, VO_FILAMENT_SENSOR_RUNOUT, runs once the line running when the sensor tripped finishes; here the trip
        is a line and the runout G-code the next. The tail is past the hub by then. With `hold_auto` the automatic
        continue doesn't start, as when its load failed."""
        printer = FlowPrinter(printer_id, box=setup or box(), variables=variables)
        if hold_auto:
            printer.lookup_object("vo_box_runout_continue")._auto_continue = lambda pause: None
        sensor = printer.lookup_object("filament_switch_sensor filament_switch_sensor").runout_helper

        def trip(gcmd):
            printer.vendor.inlets.discard("slot0")
            printer.vendor.hub_slot = None
            printer.vendor.hardware.want_toolhead(False)
            sensor.filament_present = False

        printer.gcode.register_command("TEST_SLOT_RUNS_OUT", trip)
        x, y = AT
        before = [
            f"G1 X{x - 10:g} Y{y:g} F12000",
            "G1 Z2 F600",
            f"G1 X{x:g} Y{y:g} E0.5 F3000",
            "TEST_SLOT_RUNS_OUT",
            "VO_FILAMENT_SENSOR_RUNOUT",
        ]
        rest = [f"G1 X{x + 5:g} Y{y:g} E0.25 F3000", *after, f"G1 X{x:g} Y{y:g} E0.25 F3000"]
        printer.start_print("\n".join(before + rest), nozzle=PRINT_TEMPERATURE)
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        self.assertEqual(printer.status("print_stats_manager")["sub_status"], "box_filament_exhausted")
        return printer, len(before)

    def external_runout(self, printer_id, after=(), variables=None):
        """A print on T0 from the external spool, with Use QIDI Box off and a Box connected, whose filament runs out
        partway (it broke, or the spool ended)."""
        setup = box(enable_box=0, loaded_slot="slot16", tools={0: "slot0"})
        printer = FlowPrinter(printer_id, box=setup, variables=variables)
        printer.set_filament_detected(True)
        printer.vendor.hub_slot = None
        sensor = printer.lookup_object("filament_switch_sensor filament_switch_sensor").runout_helper

        def trip(gcmd):
            printer.vendor.hardware.want_toolhead(False)
            sensor.filament_present = False

        printer.gcode.register_command("TEST_EXTERNAL_RUNS_OUT", trip)
        x, y = AT
        before = [
            f"G1 X{x - 10:g} Y{y:g} F12000",
            "G1 Z2 F600",
            f"G1 X{x:g} Y{y:g} E0.5 F3000",
            "TEST_EXTERNAL_RUNS_OUT",
            "VO_FILAMENT_SENSOR_RUNOUT",
        ]
        rest = [f"G1 X{x + 5:g} Y{y:g} E0.25 F3000", *after, f"G1 X{x:g} Y{y:g} E0.25 F3000"]
        printer.start_print("\n".join(before + rest), nozzle=PRINT_TEMPERATURE)
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        self.assertEqual(printer.status("print_stats_manager")["sub_status"], "ext_filament_exhausted")
        return printer

    def continue_from(self, printer, slot):
        printer.trace.clear()
        printer.command("VO_RUNOUT_CONTINUE SLOT=%d" % (slot,))

    def settle(self, printer, seconds=5.):
        """Let the pause settle, as Klipper's clock moves on while the printer waits."""
        printer.reactor.advance(printer.reactor.monotonic() + seconds)

    def test_the_status_names_the_runout_the_tool_and_the_choices(self):
        """Valve Oil UI and the VO screen read which tool is paused on which slot, and what it can continue from:
        every loaded slot when the filament that ran out has no type, as one QIDI's list doesn't hold, then the
        external spool."""
        printer, _ = self.runout("max4", variables={"filament_slot0": "None"})
        status = printer.status("vo_box_runout_continue")
        self.assertEqual(status, {"backup_orders": {}, "backup_candidates": {}, "backup_editable": False,
                                  "ordered_runout": False, "mode": "pause",
                                  "runout": True, "source": "box", "cause": "runout", "tangled": [],
                                  "tool": 0, "runout_slot": 0, "family": "", "color": "",
                                  "choices": [1, 2, 16], "suggested": -1, "continuing": -1, "error": ""})

    def test_the_pause_alert_names_a_runout_and_not_the_operators_pause(self):
        """The runout pauses on its own, so vo_load_alert reports why once the pause settles; Pause from Moonraker
        is the operator's and reports nothing."""
        printer = self.external_runout("max4")
        self.settle(printer)
        self.assertEqual(printer.status("vo_load_alert")["pause"]["reason"], "external_runout")
        printer, _ = self.runout("max4")
        self.settle(printer)
        self.assertEqual(printer.status("vo_load_alert")["pause"]["reason"], "box_runout")

        printer = FlowPrinter("max4", box=box())
        job = slicer.print_with_pause("orca", "max4")
        printer.start_print(job.text, nozzle=PRINT_TEMPERATURE)
        self.settle(printer)
        self.assertEqual(printer.status("vo_load_alert")["pause"]["reason"], "paused_by_print")

        printer = FlowPrinter("max4", box=box())
        gcode = printer.gcode

        def moonraker_pause(gcmd):
            # Pause from Moonraker arrives between two lines of the file. Here it runs as a line, so its script
            # runs inside that line's hold on the G-code lock.
            with patch.object(gcode, "run_script", gcode.run_script_from_command):
                printer.lookup_object("webhooks")._endpoints["pause_resume/pause"](None)

        gcode.register_command("TEST_MOONRAKER_PAUSE", moonraker_pause)
        x, y = AT
        printer.start_print(f"G1 X{x:g} Y{y:g} E0.1 F3000\nTEST_MOONRAKER_PAUSE\nG1 X{x + 5:g} Y{y:g} E0.1 F3000",
                            nozzle=PRINT_TEMPERATURE)
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        self.settle(printer, 60.)
        self.assertIsNone(printer.status("vo_load_alert")["pause"])

    def test_slots_are_offered_by_material_family_in_any_color(self):
        """1A's black PLA Matte ran out. Another PLA, Silk or filled, is offered in any color, the one the runout
        setting would pick (here the same type and color) first, and PETG isn't; continuing from it is refused."""
        cases = {
            "another color": (filaments(slot0=(PLA_MATTE, BLACK), slot1=(PLA_SILK, WHITE),
                                        slot2=(PETG_BASIC, BLACK)), [1, 16], -1),
            "the same filament first": (filaments(slot0=(PLA_MATTE, BLACK), slot1=(PLA_SILK, WHITE),
                                                  slot2=(PLA_MATTE, BLACK)), [2, 1, 16], 2),
            "a filled filament to its plain one": (filaments(slot0=(PLA_CF, BLACK), slot1=(PLA_BASIC, WHITE),
                                                             slot2=(PETG_BASIC, BLACK)), [1, 16], -1),
        }
        for case, (variables, choices, suggested) in cases.items():
            with self.subTest(case):
                printer, _ = self.runout("max4", variables={**variables, "vo_box_runout": "type_color"},
                                         hold_auto=True)
                status = printer.status("vo_box_runout_continue")
                self.assertEqual((status["family"], status["choices"], status["suggested"]),
                                 ("PLA", choices, suggested))
        printer, _ = self.runout("max4", variables=cases["another color"][0])
        with self.assertRaisesRegex(printer.command_error, "1C holds PETG, not PLA like the filament that ran out"):
            self.continue_from(printer, 2)
        printer.responses.lines.clear()
        self.assertEqual(printer.variables()["value_t1"], "slot2")
        self.assertEqual(printer.variables()["value_t0"], "slot0")
        self.continue_from(printer, 1)
        checks.assert_no_errors(self, printer)
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual(printer.variables()["value_t0"], "slot1")
        self.assertEqual(printer.status("extruder")["target"], PRINT_TEMPERATURE)

    def test_filaments_qidi_resolves_on_newer_firmware(self):
        """01.01.07.01 on publishes each slot's filament in box_extras and the external spool's in
        multi_color_controller, with saved IDs such as QFA94 that QIDI's list file doesn't hold."""
        printer, _ = self.runout("max4", variables={"filament_slot0": "QFA94", "filament_slot1": "QFA95"})
        infos = [{"index": 0, "filament_type": "PLA-CF", "filament_str": "PLA-CF", "vendor_str": "QIDI",
                  "color_rgb_str": ["060606"]},
                 {"index": 1, "filament_type": "PLA", "filament_str": "PLA Basic", "vendor_str": "QIDI",
                  "color_rgb_str": ["FAFAFA"]},
                 {"index": 2, "filament_type": "PETG", "filament_str": "PETG Basic", "vendor_str": "QIDI",
                  "color_rgb_str": ["060606"]}]
        extras = printer.lookup_object("box_extras")
        status = extras.get_status

        def resolved(eventtime=None):
            current = dict(status(eventtime))
            current["boxes"] = [{**current["boxes"][0], "filament_info": infos}]
            return current

        with patch.object(extras, "get_status", resolved):
            runout = printer.status("vo_box_runout_continue")
        self.assertEqual((runout["family"], runout["choices"]), ("PLA", [1, 16]))

    def test_slot_types_come_from_the_filament_library(self):
        """A slot holding the operator's own filament had no type, so every loaded slot was offered after its
        runout, PETG for PLA included. Each slot's type comes from the filament library, for the ID QIDI saved."""
        printer, _ = self.runout("max4", variables={"filament_slot0": "QFJ00", "filament_slot1": "QFJ01",
                                                    "filament_slot2": "QFG00"})
        self.assertEqual(printer.status("vo_box_runout_continue")["choices"], [1, 2, 16])
        library(printer, **{"Galaxy PLA Sparkle": ("QFJ00", "PLA"), "Woody PLA Oak": ("QFJ01", "PLA")})
        self.settle(printer, 2.)
        status = printer.status("vo_box_runout_continue")
        self.assertEqual((status["family"], status["choices"]), ("PLA", [1, 16]))
        with self.assertRaisesRegex(printer.command_error, "1C holds PETG, not PLA like the filament that ran out"):
            self.continue_from(printer, 2)

    def test_an_external_runout_continues_from_a_box_slot_and_the_box_goes_back_off(self):
        """The external spool set to PLA ran out with the Box connected and Use QIDI Box off. 1C holds PLA: Use QIDI
        Box turns on for the rest of the print, QIDI's resume loads 1C through the hub, and the print's end turns
        Use QIDI Box back off."""
        variables = filaments(slot16=(PLA_BASIC, WHITE), slot0=(PETG_BASIC, WHITE), slot1=(PETG_BASIC, WHITE),
                              slot2=(PLA_MATTE, BLACK))
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer = self.external_runout(printer_id, variables=variables)
                status = printer.status("vo_box_runout_continue")
                self.assertEqual((status["runout"], status["source"], status["runout_slot"], status["family"],
                                  status["choices"]), (True, "external", 16, "PLA", [2]))
                with self.assertRaisesRegex(printer.command_error, "the external spool ran out"):
                    self.continue_from(printer, 16)
                printer.responses.lines.clear()
                self.continue_from(printer, 2)
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertIn("TRY_RESUME_PRINT", [c.name for c in printer.trace])
                self.assertEqual(printer.variables()["value_t0"], "slot2")
                self.assertEqual(printer.variables()["last_load_slot"], "slot2")
                self.assertEqual(printer.variables()["enable_box"], 1)
                self.assertEqual(printer.variables()["vo_box_on_for_runout"], 1)
                self.assertEqual(printer.status("extruder")["target"], PRINT_TEMPERATURE)

        printer = self.external_runout("max4", variables=variables, after=END)
        self.continue_from(printer, 2)
        checks.assert_no_errors(self, printer)
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual(printer.variables()["enable_box"], 0)
        self.assertEqual(printer.variables()["vo_box_on_for_runout"], 0)

    def test_a_box_slot_isnt_loaded_while_the_external_spools_load_waits(self):
        printer = self.external_runout("max4", variables=filaments(slot2=(PLA_BASIC, WHITE)))
        printer.command("M604")
        with self.assertRaisesRegex(printer.command_error, "still loading"):
            printer.command("VO_RUNOUT_CONTINUE SLOT=2")
        self.assertEqual(printer.variables()["enable_box"], 0)
        printer.command("FLOW_STOP")
        self.continue_from(printer, 2)
        self.assertFalse(printer.status("pause_resume")["is_paused"])

    def test_an_external_runout_with_no_type_offers_every_loaded_slot(self):
        """QIDI types an external spool's filament it doesn't know Unknown, which no slot's matched, so none was
        offered."""
        printer = self.external_runout("max4", variables={**filaments(slot1=(PETG_BASIC, WHITE)),
                                                          "filament_slot16": "None"})
        status = printer.status("vo_box_runout_continue")
        self.assertEqual((status["family"], status["choices"]), ("", [0, 1, 2]))

    def test_an_external_runout_takes_the_filament_qidi_resolved_for_the_external_spool(self):
        """01.01.07.01 on publishes the external spool's filament as multi_color_controller's extra, which is its
        external spool adapter's status. The adapter's own is read, not the controller's whole status."""
        printer = self.external_runout("max4", variables=filaments(slot1=(PETG_BASIC, WHITE)))
        controller = printer.lookup_object("multi_color_controller")
        info = {"filament_type": "PETG", "filament_str": "PETG Basic", "vendor_str": "QIDI",
                "color_rgb_str": ["FAFAFA"]}
        with patch.object(controller.extre, "get_status",
                          return_value={"identity": "external", "filament_info": info}), \
                patch.object(controller, "get_status", wraps=controller.get_status) as whole:
            status = printer.status("vo_box_runout_continue")
        self.assertEqual((status["family"], status["choices"]), ("PETG", [1]))
        self.assertEqual(whole.call_count, 0)
        # Firmware whose controller has no external spool adapter, the Max 4's 01.01.06, reads the controller's.
        del controller.extre
        with patch.object(controller, "get_status", wraps=lambda eventtime=None: {"extra": {"filament_info": info}}):
            status = printer.status("vo_box_runout_continue")
        self.assertEqual((status["family"], status["choices"]), ("PETG", [1]))

    def test_an_external_runout_without_a_box_leaves_the_runout_screen_to_the_pause_card(self):
        printer = self.external_runout("max4")
        printer.vendor.save_direct("box_count", 0)
        self.assertFalse(printer.status("vo_box_runout_continue")["runout"])
        self.settle(printer)
        self.assertEqual(printer.status("vo_load_alert")["pause"]["reason"], "external_runout")

    def test_a_box_runout_continues_from_the_external_spool(self):
        """1A ran out and the operator chose the external spool, with the Box's and the spool's tubes merged before
        the toolhead. Use QIDI Box turns off for the rest of the print, QIDI's external load heats and waits, the
        operator pushes filament in, and the print resumes once it's loaded. The print's end turns Use QIDI Box back
        on."""
        printer, _ = self.runout("max4", after=END)
        self.continue_from(printer, 16)
        checks.assert_no_errors(self, printer)
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        self.assertEqual(printer.variables()["enable_box"], 0)
        self.assertEqual(printer.variables()["vo_box_off_for_external_tool"], 1)
        self.assertEqual(printer.variables()["last_load_slot"], "slot16")
        self.assertIn("LOAD_FILAMENT_CONTROL", [c.name for c in printer.trace])
        self.assertEqual(printer.status("vo_box_runout_continue")["continuing"], 16)
        self.settle(printer, 30.)
        self.assertTrue(printer.status("vo_load_alert")["waiting"], "the load alert calls the operator")
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        printer.set_filament_detected(True)
        # QIDI's retry heats, loads, and purges 250 mm at 5 mm/s before the watch sees the load done.
        self.settle(printer, 120.)
        checks.assert_no_errors(self, printer)
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual(printer.status("vo_box_runout_continue")["continuing"], -1)
        self.assertEqual(printer.variables()["enable_box"], 1)
        self.assertEqual(printer.variables()["vo_box_off_for_external_tool"], 0)

    def test_resuming_before_the_external_load_is_done_leaves_the_print_to_resume_by_itself(self):
        """QIDI's load ran in the middle of that resume, and on the Q2 its M109 shut Klipper down."""
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer=printer_id):
                printer, _ = self.runout(printer_id, after=END)
                self.continue_from(printer, 16)
                printer.set_filament_detected(True)
                with self.assertRaisesRegex(printer.command_error, "still loading"):
                    printer.command("RESUME")
                self.assertTrue(printer.status("pause_resume")["is_paused"])
                self.settle(printer, 150.)
                self.assertFalse(printer.is_shutdown(), printer.shutdown_message)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(printer.variables()["enable_box"], 1)

    def test_an_external_load_that_is_stopped_turns_the_box_back_on(self):
        printer, _ = self.runout("max4")
        self.continue_from(printer, 16)
        self.settle(printer, 10.)
        printer.command("FLOW_STOP")
        self.settle(printer, 5.)
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        status = printer.status("vo_box_runout_continue")
        self.assertEqual(status["continuing"], -1)
        self.assertIn("The external spool didn't load", status["error"])
        self.assertEqual(printer.variables()["enable_box"], 1)
        self.assertEqual(printer.variables()["vo_box_off_for_external_tool"], 0)
        self.assertEqual(status["choices"], [1, 2, 16], "the operator can choose again")

    def test_continue_from_another_slot_loads_it_and_resumes_the_print(self):
        """The tool's slot becomes the chosen one, QIDI's resume loads it at the chute, and the print carries on where
        it stopped at its temperature, purging only at the chute."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer, resume_line = self.runout(printer_id)
                paused_at = len(printer.toolhead.moves)
                self.continue_from(printer, 1)

                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(printer.variables()["value_t0"], "slot1")
                self.assertEqual(printer.variables()["last_load_slot"], "slot1")
                self.assertEqual(printer.variables()["value_t1"], "slot2")
                resumed_at = printer.moves_from_line(resume_line)
                checks.assert_purges_only_at_the_chute(self, printer, paused_at, resumed_at)
                checks.assert_rear_moves_around_the_chute(self, printer)
                self.assertEqual(printer.toolhead.moves[resumed_at - 1].end[:3], (*AT, 2.))
                self.assertEqual(printer.status("extruder")["target"], PRINT_TEMPERATURE)
                self.assertEqual(printer.status("vo_box_runout_continue")["runout"], False)

    def test_the_operators_resume_print_waits_for_filament_as_resume_does(self):
        """RESUME_PRINT, the last step of QIDI's resume, sent by the operator on a runout pause went back to the print
        with no filament at the toolhead. It's refused while the toolhead's sensor sees none, with the print paused
        where it was, and the slot's continue then resumes it. With external-spool runout pausing turned off and no
        Box in use it resumes, as RESUME does."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer, _ = self.runout(printer_id)
                self.settle(printer)
                moves = len(printer.toolhead.moves)
                try:
                    printer.operator("RESUME_PRINT")
                except printer.command_error as error:
                    refusal = str(error)
                else:
                    refusal = ""
                self.assertEqual(refusal, "Load filament before resuming the print. The toolhead's filament sensor "
                                          "sees none.")
                self.assertTrue(printer.status("pause_resume")["is_paused"])
                self.assertEqual(len(printer.toolhead.moves), moves)
                printer.responses.lines.clear()
                self.continue_from(printer, 1)
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
        printer = self.external_runout("max4")
        printer.command("VO_FILAMENT_SENSOR ENABLE=0")
        printer.operator("RESUME_PRINT")
        self.assertFalse(printer.status("pause_resume")["is_paused"])

    def test_later_changes_to_the_tool_use_the_new_slot(self):
        """After the continue the print changes to T1 (2C) and back to T0, which loads 1B, not the empty 1A."""
        filaments = [slicer.Filament(temperature=220), slicer.Filament(temperature=220)]
        changes = []
        for current, following in ((0, 1), (1, 0)):
            context = slicer.change_filament_context(filaments, current, following, slicer.Layer())
            changes += slicer.expand(slicer.pack_file("orca", "max4", "change_filament.gcode"), context).splitlines()
            changes.append(f"G1 X{AT[0]:g} Y{AT[1]:g} E0.25 F3000")
        printer, _ = self.runout("max4", after=changes)
        self.continue_from(printer, 1)

        checks.assert_no_errors(self, printer)
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual([c.line for c in printer.trace if c.name == "T_MANAGER"], ["T_MANAGER T=1", "T_MANAGER T=0"])
        self.assertEqual(printer.variables()["value_t0"], "slot1")
        self.assertEqual(printer.variables()["last_load_slot"], "slot1")

    def test_continue_from_the_refilled_slot_resumes_from_it(self):
        """A new spool in the slot that ran out: QIDI feeds it to the hub, and the resume pulls it back and loads it."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer, _ = self.runout(printer_id)
                printer.vendor.inlets.add("slot0")
                printer.vendor.hub_slot = "slot0"
                self.continue_from(printer, 0)

                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(printer.variables()["value_t0"], "slot0")
                self.assertEqual(printer.variables()["last_load_slot"], "slot0")
                self.assertEqual(printer.status("extruder")["target"], PRINT_TEMPERATURE)

    def test_the_slot_that_ran_out_grabs_its_new_spool(self):
        """The slot is still saved as loaded after its runout, while the print is paused and once it's cancelled."""
        def grab(printer):
            motor = printer.vendor.steppers["slot0"].stepper
            before = motor.travel(printer.reactor.monotonic())
            printer.vendor.insert("slot0")
            self.settle(printer, 2.9)
            return motor.travel(printer.reactor.monotonic()) - before

        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest("paused", printer=printer_id):
                printer, _ = self.runout(printer_id)
                self.settle(printer)
                self.assertAlmostEqual(grab(printer), 50.)
                self.continue_from(printer, 0)
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
            with self.subTest("cancelled", printer=printer_id):
                printer, _ = self.runout(printer_id, variables={"auto_read_rfid": 0})
                self.settle(printer)
                printer.command("CANCEL_PRINT")
                self.settle(printer)
                self.assertEqual(printer.variables()["last_load_slot"], "slot0")
                self.assertAlmostEqual(grab(printer), 50.)
                checks.assert_no_errors(self, printer)

    def test_refused_without_a_runout_pause_or_filament_in_the_slot(self):
        """Nothing saves, heats, or moves when the command is refused."""
        cases = {
            "the empty slot that ran out": (0, "1A has no filament at its inlet"),
            "a slot on no Box": (5, "slot 5 isn't on a connected Box"),
        }
        for case, (slot, message) in cases.items():
            with self.subTest(case):
                printer, _ = self.runout("max4")
                moves = len(printer.toolhead.moves)
                with self.assertRaisesRegex(printer.command_error, message):
                    self.continue_from(printer, slot)
                self.assertEqual([c.name for c in printer.trace], ["VO_RUNOUT_CONTINUE"])
                self.assertEqual(len(printer.toolhead.moves), moves)
                self.assertTrue(printer.status("pause_resume")["is_paused"])
                self.assertEqual(printer.status("extruder")["target"], 0.)

        with self.subTest("a pause from the slicer"):
            printer = FlowPrinter("max4", box=box())
            job = slicer.print_with_pause("orca", "max4")
            printer.start_print(job.text, nozzle=PRINT_TEMPERATURE)
            self.assertTrue(printer.status("pause_resume")["is_paused"])
            with self.assertRaisesRegex(printer.command_error, "isn't paused for a spool that ran out"):
                self.continue_from(printer, 1)
            self.assertEqual([c.name for c in printer.trace], ["VO_RUNOUT_CONTINUE"])

        with self.subTest("a pause in the next print, after the runout print was cancelled"):
            printer, _ = self.runout("max4")
            printer.command("CANCEL_PRINT")
            job = slicer.print_with_pause("orca", "max4")
            printer.start_print(job.text, nozzle=PRINT_TEMPERATURE)
            self.assertTrue(printer.status("pause_resume")["is_paused"])
            self.assertFalse(printer.status("vo_box_runout_continue")["runout"])
            with self.assertRaisesRegex(printer.command_error, "isn't paused for a spool that ran out"):
                self.continue_from(printer, 1)

        with self.subTest("a slot whose inlet sensor isn't reported"):
            printer, _ = self.runout("max4")
            printer.vendor.steppers["slot1"].get_status = lambda eventtime=None: {}
            with self.assertRaisesRegex(printer.command_error, "1B has no filament at its inlet"):
                self.continue_from(printer, 1)
            self.assertEqual(printer.variables()["value_t0"], "slot0")

        with self.subTest("a second request after the print resumed"):
            printer, _ = self.runout("max4")
            self.continue_from(printer, 1)
            with self.assertRaisesRegex(printer.command_error, "isn't paused for a spool that ran out"):
                self.continue_from(printer, 2)
            self.assertEqual(printer.variables()["value_t0"], "slot1")

    def test_a_slot_whose_box_isnt_on_valve_oils_firmware_is_never_offered_or_picked(self):
        """1C would continue the print with either setting, but its load would be refused."""
        for printer_id in (*FIRMWARE, "q2"):
            for mode in ("pause", "type"):
                with self.subTest(printer=printer_id, mode=mode):
                    printer, _ = self.runout(
                        printer_id, box(box_firmware=box_hardware.QIDI_FIRMWARE),
                        variables={**filaments(slot0=(PLA_MATTE, BLACK), slot2=(PLA_BASIC, WHITE)),
                                   "vo_box_runout": mode})
                    self.settle(printer)
                    status = printer.status("vo_box_runout_continue")
                    self.assertEqual((status["choices"], status["suggested"], status["continuing"]), ([16], -1, -1))
                    self.assertTrue(printer.status("pause_resume")["is_paused"])
                    with self.assertRaisesRegex(printer.command_error, "isn't on the Valve Oil Box firmware"):
                        printer.command("VO_RUNOUT_CONTINUE SLOT=2")
                    self.assertEqual(printer.variables()["value_t0"], "slot0")

    def test_a_request_while_one_runs_is_refused_and_the_status_names_the_slot(self):
        printer, _ = self.runout("max4")
        steps = printer.lookup_object("vo_box_motion").engine.methods
        load = steps["BOX_LOAD"]
        seen = {}

        def loading(flow):
            seen["status"] = printer.status("vo_box_runout_continue")
            try:
                printer.gcode.run_script_from_command("VO_RUNOUT_CONTINUE SLOT=2")
            except printer.command_error as e:
                seen["refused"] = str(e)
            return load(flow)

        steps["BOX_LOAD"] = loading
        self.continue_from(printer, 1)
        self.assertEqual(seen["status"]["continuing"], 1)
        self.assertIn("already continuing from 1B", seen["refused"])
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual(printer.variables()["value_t0"], "slot1")

    def test_a_failed_load_stays_paused_keeps_the_tools_slot_and_says_why(self):
        """The resume stops before printing. The tool keeps the slot it had, so the next try starts from what the
        printer holds, and the status and the error give the load's reason."""
        cases = {
            # 1B's filament snags 100 mm in, short of the hub.
            "the load jams": (dict(hub=None), "QDE_004_006"),
            # Filament at the hub that nothing records as loaded: the resume refuses without loading.
            "the resume refuses": (dict(hub="slot1", loaded_slot="slot16"), "QDE_004_021"),
        }
        for case, (overrides, reason) in cases.items():
            for printer_id in (*FIRMWARE, "q2"):
                with self.subTest(case, printer=printer_id):
                    printer, _ = self.runout(printer_id, box(**overrides))
                    model = printer.vendor.hardware
                    if overrides["hub"] is None:
                        model.place("slot1", box_hardware.INSERT_TIP, jam=100.)
                    printer.vendor.hub_slot = overrides["hub"]
                    with self.assertRaisesRegex(printer.command_error, "1B didn't load, so the print is still paused"):
                        self.continue_from(printer, 1)

                    self.assertTrue(printer.status("pause_resume")["is_paused"])
                    self.assertEqual(printer.status("print_stats")["state"], "paused")
                    self.assertEqual(printer.variables()["value_t0"], "slot0")
                    status = printer.status("vo_box_runout_continue")
                    self.assertTrue(status["runout"])
                    self.assertEqual(status["continuing"], -1)
                    self.assertIn("1B didn't load", status["error"])
                    self.assertIn(reason, status["error"])
                    # A second try is still a runout continue, though QIDI cleared its sub status on the error.
                    printer.vendor.hub_slot = None
                    model.place("slot1", model.filaments["slot1"].tip)
                    self.continue_from(printer, 1)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    self.assertEqual(printer.variables()["value_t0"], "slot1")


AUTO = {"vo_box_runout_auto_continue": 1}


class RunoutAutoContinueTests(checks.FlowTestCase):
    """vo_box_runout_auto_continue: a Box slot runout continues by itself from the next loaded slot of the same
    filament type, in any color, so a print runs through partly used spools unattended."""

    def runout(self, printer_id="max4", slots=None, variables=None, setup=None, runouts=("slot0",), lines=None,
               auto=True):
        """A print on T0 whose slots in `runouts` run out in turn, each followed by the toolhead sensor's runout
        G-code, with printing between them. `slots` gives each slot's filament."""
        printer = FlowPrinter(printer_id, box=setup or box(), variables={**(AUTO if auto else {}), **(slots or {}), **(variables or {})})
        sensor = printer.lookup_object("filament_switch_sensor filament_switch_sensor").runout_helper

        def trip(gcmd):
            printer.vendor.inlets.discard(gcmd.get("SLOT"))
            printer.vendor.hub_slot = None
            printer.vendor.hardware.want_toolhead(False)
            sensor.filament_present = False

        printer.gcode.register_command("TEST_SLOT_RUNS_OUT", trip)
        x, y = AT
        body = [f"G1 X{x - 10:g} Y{y:g} F12000", "G1 Z2 F600", f"G1 X{x:g} Y{y:g} E0.5 F3000"]
        for slot in runouts:
            body += lines or [f"TEST_SLOT_RUNS_OUT SLOT={slot}", "VO_FILAMENT_SENSOR_RUNOUT"]
            body.append(f"G1 X{x + 5:g} Y{y:g} E0.25 F3000")
        body.append(f"G1 X{x:g} Y{y:g} E0.25 F3000")
        printer.start_print("\n".join(body), nozzle=PRINT_TEMPERATURE)
        return printer

    def settle(self, printer, seconds=5.):
        printer.reactor.advance(printer.reactor.monotonic() + seconds)

    def assert_paused_with(self, printer, error):
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        self.assertEqual(printer.variables()["value_t0"], "slot0")
        status = printer.status("vo_box_runout_continue")
        self.assertTrue(status["runout"])
        self.assertIn(error, status["error"])
        self.settle(printer)
        self.assertIsNotNone(printer.status("vo_load_alert")["pause"], "the pause alert calls the operator")

    def test_a_runout_continues_from_a_slot_of_the_same_type_in_another_color(self):
        """1A's black PLA Matte ran out; 1B holds white PLA Silk and 1C PETG. The print carries on from 1B at its
        temperature, purging at the chute, and no pause alert plays."""
        slots = filaments(slot0=(PLA_MATTE, BLACK), slot1=(PLA_SILK, WHITE), slot2=(PETG_BASIC, BLACK))
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer = self.runout(printer_id, slots)
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(printer.variables()["value_t0"], "slot1")
                self.assertEqual(printer.variables()["last_load_slot"], "slot1")
                self.assertEqual(printer.status("extruder")["target"], PRINT_TEMPERATURE)
                self.assertIn("1A ran out. Continuing from 1B automatically.", "\n".join(printer.responses.lines))
                self.assertIsNone(printer.status("vo_load_alert")["pause"])
                checks.assert_rear_moves_around_the_chute(self, printer)

    def test_the_pick_is_the_same_type_with_qidis_match_first(self):
        """PLA-CF and support aren't PLA here, though a person can pick them, and the slot holding the same filament
        and color as the one that ran out comes before slot order."""
        cases = {
            "a filled filament is skipped": (filaments(slot0=(PLA_MATTE, BLACK), slot1=(PLA_CF, BLACK),
                                                       slot2=(PLA_BASIC, WHITE)), "slot2"),
            "the same filament and color first": (filaments(slot0=(PLA_MATTE, BLACK), slot1=(PLA_SILK, WHITE),
                                                            slot2=(PLA_MATTE, BLACK)), "slot2"),
        }
        for case, (slots, picked) in cases.items():
            with self.subTest(case):
                printer = self.runout(slots=slots)
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(printer.variables()["value_t0"], picked)

    def test_a_spool_of_several_colors_matches_only_one_with_the_same_ones(self):
        """Issue 1063: only the first color counted, so a black print went on by itself from a black and red spool.
        QIDI's modules resolve every color a slot is given, more than the four a tag holds."""
        red, rainbow = "A34342", ["FF0000", "FF8800", "FFFF00", "00FF00", "0000FF", "8800FF"]
        cases = {
            "black isn't black and red": (BLACK, [BLACK, red], [BLACK, red], None),
            "nor the other way round": ([BLACK, red], BLACK, BLACK, None),
            "the same two in another order": ([BLACK, red], BLACK, [red, BLACK], "slot2"),
            "six, and not the first four of them": (rainbow, rainbow[:4], rainbow, "slot2"),
        }
        for printer_id in FIRMWARE:
            for case, (ran, first, second, picked) in cases.items():
                with self.subTest(case, printer=printer_id):
                    printer = self.runout(printer_id, slots=filaments(
                        slot0=(PLA_SILK, ran), slot1=(PLA_SILK, first), slot2=(PLA_SILK, second)),
                        variables={"vo_box_runout": "type_color"})
                    if picked is None:
                        self.assert_paused_with(printer, "No other loaded slot holds PLA in that color.")
                    else:
                        checks.assert_no_errors(self, printer)
                        self.assertEqual(printer.status("print_stats")["state"], "complete")
                        self.assertEqual(printer.variables()["value_t0"], picked)

    def test_a_queued_prints_spool_is_left_for_it_when_another_is_as_good(self):
        """1B is set aside for the next print. Taking it would leave that print without its filament for no reason,
        and pausing with it loaded would stop the print that is running."""
        same = dict(slot0=(PLA_MATTE, BLACK), slot1=(PLA_MATTE, BLACK))
        queued = {"vo_print_queue": [{
            "id": "next", "file": "next.gcode", "size": 1, "mtime": 1, "copies": 1, "mesh_profile": None,
            "polar_cooler": None, "tools": {0: {"slot": 1, "held": (PLA_MATTE, "1", str([BLACK])),
                                                  "filament": ("PLA", "PLA Matte", "QIDI", BLACK)}}}]}
        cases = {
            "another holds the same filament": (dict(same, slot2=(PLA_MATTE, BLACK)), {}, "slot2"),
            "a different color isn't as good": (dict(same, slot2=(PLA_MATTE, WHITE)), {}, "slot1"),
            "only the queued print's is left": (dict(same, slot2=(PETG_BASIC, BLACK)), {}, "slot1"),
            "the operator's order comes first": (dict(same, slot2=(PLA_MATTE, BLACK)),
                                                 {"vo_box_backups": {"0": [1, 2]}}, "slot1"),
        }
        for case, (slots, variables, picked) in cases.items():
            with self.subTest(case):
                printer = self.runout(slots={**filaments(**slots), **queued, **variables})
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(printer.variables()["value_t0"], picked)

    def test_a_print_runs_through_one_spool_after_another(self):
        slots = filaments(slot0=(PLA_MATTE, BLACK), slot1=(PLA_SILK, WHITE), slot2=(PLA_BASIC, BLACK))
        printer = self.runout(slots=slots, runouts=("slot0", "slot1"))
        checks.assert_no_errors(self, printer)
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual(printer.variables()["value_t0"], "slot2")
        self.assertIn("1B ran out. Continuing from 1C automatically.", "\n".join(printer.responses.lines))

    def test_save_reorder_and_clear_only_filled_slots_of_the_same_type(self):
        slots = filaments(slot0=(PLA_MATTE, BLACK), slot1=(PLA_SILK, WHITE), slot2=(PLA_BASIC, WHITE),
                          slot3=(PLA_CF, BLACK))
        printer = FlowPrinter("max4", box=box(inlets=frozenset({"slot0", "slot1", "slot2", "slot3"})), variables=slots)

        def status():
            return printer.status("vo_box_runout_continue")

        self.assertEqual(status()["backup_candidates"]["0"], [1, 2])
        printer.command("VO_BOX_BACKUPS SLOT=0 ORDER=1,2")
        printer.command("VO_BOX_BACKUPS SLOT=0 ORDER=2,1")
        saved = printer.lookup_object("save_variables")
        with patch.object(saved, "allVariables", {}):
            getattr(saved, "loadVariables")()
            self.assertEqual(status()["backup_orders"], {"0": [2, 1]})
        printer.vendor.inlets.discard("slot1")
        for order in ("1", "0", "2,2", "3", "4", "16", "-1", "2,"):
            with self.subTest(order=order), self.assertRaises(printer.command_error):
                printer.command(f"VO_BOX_BACKUPS SLOT=0 ORDER={order}")
        self.assertEqual(status()["backup_orders"], {"0": [2, 1]})
        printer.command("VO_BOX_BACKUPS SLOT=0 ORDER=clear")
        self.assertEqual(status()["backup_orders"], {})
        self.assertFalse(status()["ordered_runout"])

    def test_explicit_order_beats_both_defaults_and_stops_at_the_end(self):
        slots = filaments(slot0=(PLA_MATTE, BLACK), slot1=(PLA_SILK, WHITE), slot2=(PLA_MATTE, BLACK),
                          slot3=(PLA_BASIC, WHITE))
        setup = box(inlets=frozenset({"slot0", "slot1", "slot2", "slot3"}))
        orders = {"0": [3, 1], "3": [2], "1": [2]}
        printer = self.runout(slots=slots, setup=setup, variables={"vo_box_backups": orders, "auto_reload_detect": 1},
                              runouts=("slot0", "slot3", "slot1"))
        self.assertEqual(printer.variables()["value_t0"], "slot1")
        self.assertEqual(printer.variables()["vo_box_backups"], orders)
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        self.assertIn("No loaded PLA backup remains", printer.status("vo_box_runout_continue")["error"])
        self.assertEqual([c.name for c in printer.trace if c.name in ("RESUME", "AUTO_RELOAD_FILAMENT")],
                         ["RESUME", "RESUME"])
        with self.assertRaisesRegex(printer.command_error, "between prints"):
            printer.command("VO_BOX_BACKUPS SLOT=0 ORDER=clear")
        printer.command("VO_RUNOUT_CONTINUE SLOT=2")
        self.assertEqual(printer.status("print_stats")["state"], "complete")

    def test_order_skips_empty_and_changed_slots_with_global_continue_off(self):
        slots = filaments(slot0=(PLA_MATTE, BLACK), slot1=(PLA_CF, WHITE), slot2=(PLA_BASIC, BLACK))
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer = self.runout(printer_id, slots, auto=False, variables={"vo_box_backups": {"0": [3, 1, 2]}})
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.variables()["value_t0"], "slot2")
                self.assertEqual(printer.status("print_stats")["state"], "complete")

    def test_order_keeps_remaining_slots_in_use_until_the_print_ends(self):
        slots = filaments(slot0=(PLA_MATTE, BLACK), slot1=(PLA_SILK, WHITE), slot2=(PLA_BASIC, WHITE))
        printer = self.runout(slots=slots, auto=False, variables={"vo_box_backups": {"0": [2, 1]}},
                              runouts=("slot0", "slot2"), setup=box(inlets=frozenset({"slot0", "slot2"})))
        spare = printer.lookup_object("vo_box_spare_slots")
        spare.file_tools = {0}
        self.assertIn(1, spare.compute_print_slots(printer.reactor.monotonic()))
        self.assertTrue(printer.status("vo_box_runout_continue")["ordered_runout"])
        printer.command("CANCEL_PRINT")
        self.assertFalse(printer.status("vo_box_runout_continue")["ordered_runout"])

    def test_a_backup_left_in_the_order_is_kept_in_use_as_soon_as_the_tool_moves_on(self):
        """The spare slots' published list follows the order's rest at once, not at its next periodic refresh, so
        an eject can't be offered for the next backup in between."""
        slots = filaments(slot0=(PLA_MATTE, BLACK), slot1=(PLA_SILK, WHITE), slot2=(PLA_BASIC, WHITE))
        printer = self.runout(slots=slots, auto=False, variables={"vo_box_backups": {"0": [2, 1]}},
                              runouts=("slot0", "slot2"), setup=box(inlets=frozenset({"slot0", "slot2"})))
        spare = printer.lookup_object("vo_box_spare_slots")
        runout = printer.lookup_object("vo_box_runout_continue")
        spare.file_tools = {0}
        now = printer.reactor.monotonic()
        spare._update_print(now)
        self.assertIn(1, spare.print_slots)
        runout.remaining[0] = (2, [])
        spare._update_print(now + 0.1)
        self.assertNotIn(1, spare.print_slots)

    def picked_after_an_ordered_runout(self, order, pick, inlets):
        """1A runs out and its first backup, 1B, fails to load, so the print pauses. The operator picks `pick`, and
        later that slot runs out. QIDI's reload and the automatic continue are both on."""
        slots = filaments(slot0=(PLA_MATTE, BLACK), slot1=(PLA_SILK, WHITE), slot2=(PLA_BASIC, WHITE),
                          slot3=(PLA_BASIC, WHITE))
        printer = FlowPrinter("max4", box=box(inlets=frozenset(inlets)),
                              variables={**AUTO, **slots, "auto_reload_detect": 1, "vo_box_backups": {"0": order}})
        # 1B's filament snags 100 mm in, short of the hub.
        printer.vendor.hardware.place("slot1", box_hardware.INSERT_TIP, jam=100.)
        # The automatic continue's callback logs the failed load it reports.
        self.expect_errors("the automatic continue failed: CommandError: VO_RUNOUT_CONTINUE: 1B didn't load",
                           "1B's load fails on purpose")
        sensor = printer.lookup_object("filament_switch_sensor filament_switch_sensor").runout_helper

        def trip(gcmd):
            slot = gcmd.get("SLOT")
            printer.vendor.inlets.discard(slot)
            printer.vendor.hub_slot = None
            printer.vendor.hardware.want_toolhead(False)
            sensor.filament_present = False

        printer.gcode.register_command("TEST_SLOT_RUNS_OUT", trip)
        x, y = AT
        printer.start_print("\n".join([
            f"G1 X{x:g} Y{y:g} E0.5 F3000", "TEST_SLOT_RUNS_OUT SLOT=slot0", "VO_FILAMENT_SENSOR_RUNOUT",
            f"G1 X{x + 5:g} Y{y:g} E0.25 F3000", f"TEST_SLOT_RUNS_OUT SLOT={pick}", "VO_FILAMENT_SENSOR_RUNOUT",
            f"G1 X{x:g} Y{y:g} E0.25 F3000"]), nozzle=PRINT_TEMPERATURE)
        self.assert_paused_with(printer, "1B didn't load, so the print is still paused")
        printer.command(f"VO_RUNOUT_CONTINUE SLOT={pick.removeprefix('slot')}")
        return printer

    def test_a_pick_from_the_order_carries_on_with_the_rest_of_it(self):
        printer = self.picked_after_an_ordered_runout([1, 2, 3], "slot2", {"slot0", "slot1", "slot2", "slot3"})
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual(printer.variables()["value_t0"], "slot3")
        self.assertNotIn("AUTO_RELOAD_FILAMENT", [c.name for c in printer.trace])

    def test_a_pick_outside_the_order_pauses_at_its_runout(self):
        """1D holds the same spool as the picked 1C, so QIDI's reload and the automatic continue would both take it.
        The order still holds the tool, so the print pauses instead, until the next print starts."""
        printer = self.picked_after_an_ordered_runout([1], "slot2", {"slot0", "slot1", "slot2", "slot3"})
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        self.assertEqual(printer.variables()["value_t0"], "slot2")
        self.assertIn("No loaded PLA backup remains", printer.status("vo_box_runout_continue")["error"])
        self.assertNotIn("AUTO_RELOAD_FILAMENT", [c.name for c in printer.trace])
        # However this print ends, the next one starts by resetting the print file, and the order starts again.
        printer.command("CANCEL_PRINT")
        printer.command("SDCARD_RESET_FILE")
        self.assertFalse(printer.status("vo_box_runout_continue")["ordered_runout"])

    def test_the_order_goes_on_when_its_resume_fails_after_the_print_resumed(self):
        slots = filaments(slot0=(PLA_MATTE, BLACK), slot1=(PLA_SILK, WHITE), slot2=(PLA_BASIC, WHITE))
        printer = FlowPrinter("max4", box=box(inlets=frozenset({"slot0", "slot1", "slot2"})),
                              variables={**slots, "vo_box_backups": {"0": [1, 2]}})
        resume = printer.gcode.register_command("RESUME", None)

        def resume_then_fail(gcmd):
            printer.gcode.register_command("RESUME", None)
            printer.gcode.register_command("RESUME", resume)
            resume(gcmd)
            raise gcmd.error("a step after the resume failed")

        printer.gcode.register_command("RESUME", resume_then_fail)
        self.expect_errors("the automatic continue failed: CommandError: a step after the resume failed",
                           "the resume fails on purpose")
        sensor = printer.lookup_object("filament_switch_sensor filament_switch_sensor").runout_helper

        def trip(gcmd):
            printer.vendor.inlets.discard(gcmd.get("SLOT"))
            printer.vendor.hub_slot = None
            printer.vendor.hardware.want_toolhead(False)
            sensor.filament_present = False

        printer.gcode.register_command("TEST_SLOT_RUNS_OUT", trip)
        x, y = AT
        printer.start_print("\n".join([
            f"G1 X{x:g} Y{y:g} E0.5 F3000", "TEST_SLOT_RUNS_OUT SLOT=slot0", "VO_FILAMENT_SENSOR_RUNOUT",
            f"G1 X{x + 5:g} Y{y:g} E0.25 F3000", "TEST_SLOT_RUNS_OUT SLOT=slot1", "VO_FILAMENT_SENSOR_RUNOUT",
            f"G1 X{x:g} Y{y:g} E0.25 F3000"]), nozzle=PRINT_TEMPERATURE)
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual(printer.variables()["value_t0"], "slot2")

    def test_backup_candidates_are_worked_out_again_only_when_a_slot_changes(self):
        """Klipper asks for the status several times a second between prints."""
        slots = filaments(slot0=(PLA_MATTE, BLACK), slot1=(PLA_SILK, WHITE), slot2=(PLA_BASIC, WHITE))
        printer = FlowPrinter("max4", box=box(), variables=slots)
        runout = printer.lookup_object("vo_box_runout_continue")
        extras = printer.lookup_object("box_extras")
        box_status = extras.get_status
        temperatures = iter(range(25, 100))

        def wobbling(eventtime=None):
            # QIDI's Box status holds each Box's temperature, which changes every second.
            status = box_status(eventtime)
            for box in status["boxes"]:
                box["aht20_temp"] = next(temperatures) / 1000. + 30.
            return status

        controller = printer.lookup_object("multi_color_controller")
        with patch.object(runout, "_backup_candidates", wraps=getattr(runout, "_backup_candidates")) as work, \
                patch.object(extras, "get_status", wobbling), \
                patch.object(controller, "get_status", wraps=controller.get_status) as whole:
            for _ in range(3):
                self.assertEqual(printer.status("vo_box_runout_continue")["backup_candidates"]["0"], [1, 2])
            self.assertEqual(work.call_count, 0)
            # The external spool's filament comes from QIDI's external spool adapter, without the controller's
            # whole status, which takes about 2 ms on the Max 4.
            self.assertEqual(whole.call_count, 0)
            printer.vendor.inlets.discard("slot1")
            self.assertEqual(printer.status("vo_box_runout_continue")["backup_candidates"]["0"], [2])
            printer.command("SAVE_VARIABLE VARIABLE=filament_slot2 VALUE='\"QFG00\"'")
            self.assertEqual(printer.status("vo_box_runout_continue")["backup_candidates"]["0"], [])
            self.assertEqual(work.call_count, 2)

    def test_in_the_status_pass_the_box_status_is_read_once_with_the_pass(self):
        """Klipper's subscription pass reads QIDI's Box status, which takes milliseconds, and the runout status
        reads the same one in the pass rather than asking QIDI again."""
        slots = filaments(slot0=(PLA_MATTE, BLACK), slot1=(PLA_SILK, WHITE), slot2=(PLA_BASIC, WHITE))
        printer = FlowPrinter("max4", box=box(), variables=slots)
        runout = printer.lookup_object("vo_box_runout_continue")
        names = ("multi_color_controller", "box_extras")
        reads = {name: patch.object(printer.lookup_object(name), "get_status",
                                    wraps=printer.lookup_object(name).get_status) for name in names}
        counts = {name: reads[name].start() for name in names}
        for name in names:
            self.addCleanup(reads[name].stop)

        def status_pass():
            """A pass as webhooks runs it: each object's status read once, the runout status first."""
            now = printer.reactor.monotonic()
            query = {}

            def read(name):
                if name not in query:
                    query[name] = printer.lookup_object(name).get_status(now)
                return query[name]
            with patch.dict(sys.modules, {"webhooks": types.SimpleNamespace(status_pass=(now, read))}):
                status = read("vo_box_runout_continue")
                for name in names:
                    read(name)
            return status

        self.assertEqual(status_pass()["backup_candidates"]["0"], [1, 2])
        printer.vendor.inlets.discard("slot1")
        # The candidates are worked out again, from the same reads.
        self.assertEqual(status_pass()["backup_candidates"]["0"], [2])
        # QIDI's controller reads the Box's status for its own.
        self.assertEqual({name: count.call_count for name, count in counts.items()},
                         {"multi_color_controller": 2, "box_extras": 4})
        # Outside the pass, and at another time than the pass's, it reads the status itself.
        self.assertEqual(printer.status("vo_box_runout_continue")["backup_candidates"]["0"], [2])
        with patch.dict(sys.modules, {"webhooks": types.SimpleNamespace(status_pass=(-1., None))}):
            self.assertEqual(printer.status("vo_box_runout_continue")["backup_candidates"]["0"], [2])
        self.assertEqual(counts["box_extras"].call_count, 6)

    def test_the_runout_setting_applies_when_the_toolhead_sees_the_runout(self):
        """Same type and color skips 1B's white PLA for 1C's black, and Pause leaves the pick to the operator."""
        slots = filaments(slot0=(PLA_MATTE, BLACK), slot1=(PLA_SILK, WHITE), slot2=(PLA_BASIC, BLACK))
        printer = self.runout(slots=slots, variables={"vo_box_runout": "type_color"}, auto=False)
        checks.assert_no_errors(self, printer)
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual(printer.variables()["value_t0"], "slot2")
        printer = self.runout(slots=slots, variables={"vo_box_runout": "pause"}, auto=True)
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        self.assertEqual(printer.variables()["value_t0"], "slot0")

    def test_off_by_default(self):
        printer = self.runout(slots=filaments(slot0=(PLA_MATTE, BLACK), slot1=(PLA_SILK, WHITE)), auto=False)
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        self.assertEqual(printer.variables()["value_t0"], "slot0")
        self.assertEqual(printer.status("vo_box_runout_continue")["error"], "")

    def test_the_print_stays_paused_when_nothing_can_be_picked(self):
        """The operator gets the pause alert and the usual choices, and the card says why nothing was picked."""
        cases = {
            "another material only": (filaments(slot0=(PLA_MATTE, BLACK), slot1=(PETG_BASIC, WHITE),
                                                slot2=(PETG_BASIC, BLACK)),
                                      "No other loaded slot holds PLA."),
            "no filament known for the slot that ran out": ({"filament_slot0": "None"}, "1A has no filament set"),
        }
        for case, (slots, error) in cases.items():
            with self.subTest(case):
                printer = self.runout(slots=slots)
                self.assert_paused_with(printer, error)
                self.assertNotIn("LOAD_FILAMENT_CONTROL", [c.name for c in printer.trace])

    def test_a_failed_load_stays_paused_and_isnt_tried_again(self):
        self.check_failed_load(AUTO)

    def test_failed_ordered_load_does_not_try_the_next_backup(self):
        self.check_failed_load({"vo_box_backups": {"0": [1, 2]}})

    def check_failed_load(self, settings):
        """1B doesn't load. The print stays paused on 1A with the load's reason, the next slot isn't tried by itself,
        and the operator can still pick one."""
        slots = filaments(slot0=(PLA_MATTE, BLACK), slot1=(PLA_SILK, WHITE), slot2=(PLA_BASIC, WHITE))
        printer = FlowPrinter("max4", box=box(), variables={**slots, **settings})
        # 1B's filament snags 100 mm in, short of the hub.
        printer.vendor.hardware.place("slot1", box_hardware.INSERT_TIP, jam=100.)
        self.expect_errors("the automatic continue failed: CommandError: VO_RUNOUT_CONTINUE: 1B didn't load",
                           "1B's load fails on purpose")
        sensor = printer.lookup_object("filament_switch_sensor filament_switch_sensor").runout_helper

        def trip(gcmd):
            printer.vendor.inlets.discard("slot0")
            printer.vendor.hub_slot = None
            printer.vendor.hardware.want_toolhead(False)
            sensor.filament_present = False

        printer.gcode.register_command("TEST_SLOT_RUNS_OUT", trip)
        x, y = AT
        printer.start_print("\n".join([f"G1 X{x:g} Y{y:g} E0.5 F3000", "TEST_SLOT_RUNS_OUT",
                                       "VO_FILAMENT_SENSOR_RUNOUT", f"G1 X{x + 5:g} Y{y:g} E0.25 F3000"]),
                            nozzle=PRINT_TEMPERATURE)
        self.assert_paused_with(printer, "1B didn't load, so the print is still paused")
        self.assertIn("QDE_004_006", printer.status("vo_box_runout_continue")["error"])
        loads = [c.line for c in printer.trace if c.name == "RESUME"]
        self.assertEqual(len(loads), 1, "one try")
        printer.responses.lines.clear()
        printer.command("VO_RUNOUT_CONTINUE SLOT=2")
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual(printer.variables()["value_t0"], "slot2")

    def test_not_after_qidis_own_reload_failed(self):
        """QIDI's reload already tried a slot and failed, so the operator looks first."""
        slots = filaments(slot0=(PLA_MATTE, BLACK), slot1=(PLA_SILK, WHITE))
        printer = self.runout(slots=slots, lines=["TEST_SLOT_RUNS_OUT SLOT=slot0", "PAUSE",
                                                  "SET_PRINT_SUB_STATUS SUB_STATUS=auto_reloading_failed"])
        self.settle(printer)
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        self.assertEqual(printer.variables()["value_t0"], "slot0")
        self.assertEqual(printer.status("vo_box_runout_continue")["error"], "")


class BoxRunoutTests(checks.FlowTestCase):
    """QIDI's USB Box sent AUTO_RELOAD_FUNC SLOT=<slot> a while after the running slot's tail passed the hub, and its
    handler paused and purged the rest. vo_box_motion takes the hub sensor and the command, so the print uses the rest
    of the filament and the toolhead sensor takes the runout."""

    def runout(self, printer_id="max4", variables=None, sensor_on=True):
        """A print on T0 during which 1A's tail passes the hub, where QIDI's Box would have sent AUTO_RELOAD_FUNC
        650 mm later, then the tail passes the toolhead sensor."""
        slots = filaments(slot0=(PLA_MATTE, BLACK), slot1=(PETG_BASIC, BLACK), slot2=(PLA_BASIC, WHITE))
        printer = FlowPrinter(printer_id, box=box(), variables={**slots, **(variables or {})})
        sensor = printer.lookup_object("filament_switch_sensor filament_switch_sensor").runout_helper
        seen = {}

        def tail_passes_the_hub(gcmd):
            printer.vendor.inlets.discard("slot0")
            printer.vendor.hub_slot = None

        def tail_passes_the_toolhead(gcmd):
            seen.update(paused=printer.status("pause_resume")["is_paused"], qidi=list(printer.vendor.ran("AUTO_RELOAD_FUNC")))
            printer.vendor.hardware.want_toolhead(False)
            sensor.filament_present = False

        printer.gcode.register_command("TEST_TAIL_PASSES_THE_HUB", tail_passes_the_hub)
        printer.gcode.register_command("TEST_TAIL_PASSES_THE_TOOLHEAD", tail_passes_the_toolhead)
        x, y = AT
        lines = [f"G1 X{x - 10:g} Y{y:g} F12000", "G1 Z2 F600", f"G1 X{x:g} Y{y:g} E0.5 F3000",
                 # The start G-code turns the toolhead sensor on; an operator can turn it off.
                 "SET_FILAMENT_SENSOR SENSOR=filament_switch_sensor ENABLE=%d" % sensor_on,
                 "TEST_TAIL_PASSES_THE_HUB", f"G1 X{x + 5:g} Y{y:g} E0.25 F3000",
                 # box_extras' watch sends it once the print has used another 650 mm (550 mm on the Plus 5 and
                 # Smart 5), between two lines.
                 f"G1 X{x:g} Y{y:g} E660 F3000", "M400", f"G1 X{x + 5:g} Y{y:g} E0.25 F3000",
                 "TEST_TAIL_PASSES_THE_TOOLHEAD"]
        if sensor_on:
            lines.append("VO_FILAMENT_SENSOR_RUNOUT")
        lines.append(f"G1 X{x + 5:g} Y{y:g} E0.25 F3000")
        printer.start_print("\n".join(lines), nozzle=PRINT_TEMPERATURE)
        return printer, seen

    def test_the_print_uses_the_rest_and_the_toolhead_takes_the_runout(self):
        """The field case in PR #722: 1C is 1A's backup with a different PLA profile, and QIDI's Box paused and
        refused it with QDE_004_022. Now the print carries on with no purge and continues from 1C once the toolhead
        runs out."""
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer=printer_id):
                printer, seen = self.runout(printer_id, {"vo_box_runout": "pause", "vo_box_backups": {"0": [2]}})
                self.assertEqual(seen, {"paused": False, "qidi": []})
                self.assertNotIn("AUTO_RELOAD_FUNC SLOT=slot0", [c.line for c in printer.trace])
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(printer.variables()["value_t0"], "slot2")
                self.assertNotIn("G1 E150 F300", [c.line for c in printer.trace])

    def test_qidis_runout_command_does_nothing(self):
        """Sent with the running slot's inlet empty, where QIDI's handler pauses the print."""
        printer = FlowPrinter("max4", box=box())
        printer.gcode.register_command("TEST_TAIL_LEAVES_THE_INLET",
                                       lambda gcmd: printer.vendor.inlets.discard("slot0"))
        printer.start_print("\n".join([f"G1 X{AT[0]:g} Y{AT[1]:g} F12000", "TEST_TAIL_LEAVES_THE_INLET",
                                       "AUTO_RELOAD_FUNC SLOT=slot0",
                                       f"G1 X{AT[0] + 5:g} Y{AT[1]:g} E0.25 F3000"]), nozzle=PRINT_TEMPERATURE)
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual(printer.vendor.ran("AUTO_RELOAD_FUNC"), [])
        checks.assert_no_errors(self, printer)

    def test_pause_waits_for_the_toolhead(self):
        printer, seen = self.runout(variables={"vo_box_runout": "pause"})
        self.assertEqual(seen, {"paused": False, "qidi": []})
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        self.assertEqual(printer.status("print_stats_manager")["sub_status"], "box_filament_exhausted")
        self.assertNotIn("G1 E150 F300", [c.line for c in printer.trace])
        printer.command("VO_RUNOUT_CONTINUE SLOT=2")
        self.assertEqual(printer.status("print_stats")["state"], "complete")

    def test_with_the_toolhead_sensor_off_the_print_carries_on(self):
        """The operator turned the sensor off, so nothing takes the runout."""
        printer, seen = self.runout(variables={"vo_box_runout": "type"}, sensor_on=False)
        self.assertEqual(seen, {"paused": False, "qidi": []})
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual(printer.variables()["value_t0"], "slot0")


class RunoutSettingTests(checks.FlowTestCase):
    """vo_box_runout, saved on Klipper's first start from the settings it replaced, with QIDI's auto reload kept on."""

    def test_the_setting_is_saved_from_the_old_ones_and_qidis_reload_turned_on(self):
        cases = {
            "nothing on": ({}, "pause"),
            "QIDI's reload on": ({"auto_reload_detect": 1}, "type_color"),
            "the automatic continue on": ({"vo_box_runout_auto_continue": 1}, "type"),
            "both on": ({"vo_box_runout_auto_continue": 1, "auto_reload_detect": 1}, "type"),
            "already saved": ({"vo_box_runout": "type", "auto_reload_detect": 1}, "type"),
        }
        for case, (variables, mode) in cases.items():
            with self.subTest(case):
                printer = FlowPrinter("max4", box=box(), variables=variables)
                printer.reactor.advance(printer.reactor.monotonic() + 1.)
                self.assertEqual(printer.variables()["vo_box_runout"], mode)
                self.assertEqual(printer.variables()["auto_reload_detect"], 1)
                self.assertEqual(printer.status("vo_box_runout_continue")["mode"], mode)


TANGLE_SLOTS = filaments(slot0=(PETG_BASIC, BLACK), slot1=(PETG_BASIC, WHITE), slot2=(PLA_BASIC, BLACK))


class TangledSpoolTests(checks.FlowTestCase):
    """A Box spool that won't turn (field log, Plus 5, 2026-12-15): a filament cutter caught in a PETG spool's side,
    QIDI's Box code paused with QDE_004_013, and Valve Oil called it a pause by the print, offered no slot, and its
    resume loaded the stuck spool again over the slot the operator had loaded from the Box card. Now the pause
    continues like a runout once the tangled slot unloads, the slot is marked Tangled, and a Box load during a pause
    sticks."""

    def tangle(self, printer_id="max4", variables=None, setup=None, asking=(), after=()):
        """A print on T0 from 1A whose spool stops turning partway: eight of Valve Oil's Box feeds in a row end with
        the buffer still asking for filament, and the feed pauses the print with 1A's filament still in the toolhead
        and the hub."""
        printer = FlowPrinter(printer_id, box=setup or box(), variables={**TANGLE_SLOTS, **(variables or {})})
        printer.set_filament_detected(True)

        def buffer(gcmd):
            printer.vendor.hardware.set_buffer(asking=bool(gcmd.get_int("ASK")))

        printer.gcode.register_command("TEST_BUFFER", buffer)
        x, y = AT
        body = [f"G1 X{x - 10:g} Y{y:g} F12000", "G1 Z2 F600", f"G1 X{x:g} Y{y:g} E0.5 F3000", "TEST_BUFFER ASK=1",
                *asking, "G4 P12000", "TEST_BUFFER ASK=0", f"G1 X{x + 5:g} Y{y:g} E0.25 F3000", *after,
                f"G1 X{x:g} Y{y:g} E0.25 F3000"]
        printer.start_print("\n".join(body), nozzle=PRINT_TEMPERATURE)
        return printer

    def settle(self, printer, seconds=5.):
        printer.reactor.advance(printer.reactor.monotonic() + seconds)

    def test_a_tangled_spool_continues_from_a_slot_of_the_same_type(self):
        """The operator's setting is Same type: the print unloads 1A, loads 1B's PETG, and carries on, with 1A
        marked Tangled and no pause alert."""
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer=printer_id):
                printer = self.tangle(printer_id, {"vo_box_runout": "type"})
                # Valve Oil's Box feed reports the tangle with the code QIDI's Box code used.
                self.assertIn("!! Code:QDE_004_013; Message:Detected wrapping filament,please check the filament.",
                              printer.responses.errors)
                printer.responses.lines[:] = [line for line in printer.responses.lines if "QDE_004_013" not in line]
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(printer.variables()["value_t0"], "slot1")
                self.assertEqual(printer.variables()["last_load_slot"], "slot1")
                self.assertEqual(printer.variables()["vo_box_tangled"], [0])
                self.assertEqual(printer.status("extruder")["target"], PRINT_TEMPERATURE)
                lines = [c.line for c in printer.trace]
                self.assertLess(lines.index("UNLOAD_FILAMENT_CONTROL SLOT=0"), lines.index("RESUME"))
                self.assertIn("1A is tangled. Continuing from 1B automatically.", "\n".join(printer.responses.lines))
                self.assertIsNone(printer.status("vo_load_alert")["pause"])

    def test_a_tangle_found_as_the_tool_changes_is_the_fed_slots(self):
        """The Box finds 1A tangled once T1 is saved as the print's tool: 1A is marked Tangled, not T1's 1B."""
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer=printer_id):
                printer = self.tangle(printer_id, {"vo_box_runout": "type"},
                                      asking=("SAVE_VARIABLE VARIABLE=extrude_state VALUE=1",))
                self.assertTrue(printer.status("pause_resume")["is_paused"])
                self.assertEqual(printer.status("vo_box_runout_continue")["cause"], "tangled")
                self.assertEqual(printer.variables()["vo_box_tangled"], [0])

    def test_a_backup_order_takes_the_tangle(self):
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer=printer_id):
                printer = self.tangle(printer_id, {"vo_box_runout": "pause", "vo_box_backups": {"0": [1]}})
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(printer.variables()["value_t0"], "slot1")

    def test_with_pause_the_operator_gets_the_tangle_and_its_choices(self):
        """The runout card names the tangled slot and offers the other PETG slot, not the tangled one or the
        external spool, whose load needs the toolhead clear, and the pause alert says why. The Q2's pause doesn't
        set the main status, and counts too (decision 7)."""
        for printer_id in ("max4", "q2"):
            with self.subTest(printer=printer_id):
                self.operator_gets_the_tangle(printer_id)

    def operator_gets_the_tangle(self, printer_id):
        printer = self.tangle(printer_id, variables={"vo_box_runout": "pause"})
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        status = printer.status("vo_box_runout_continue")
        self.assertEqual((status["runout"], status["cause"], status["runout_slot"], status["choices"],
                          status["tangled"]), (True, "tangled", 0, [1], [0]))
        self.settle(printer)
        self.assertEqual(printer.status("vo_load_alert")["pause"]["reason"], "tangled")
        for slot, refusal in ((16, "Choose a Box slot"), (0, "1A is marked Tangled")):
            with self.assertRaisesRegex(printer.command_error, refusal):
                printer.command("VO_RUNOUT_CONTINUE SLOT=%d" % (slot,))
        printer.command("VO_RUNOUT_CONTINUE SLOT=1")
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual(printer.variables()["value_t0"], "slot1")

    def test_a_tangled_slot_that_doesnt_unload_keeps_the_print_paused(self):
        """1A's filament is held in the toolhead, so its unload stops. Nothing else loads over it, T0 keeps 1A, and
        the card says why."""
        # The tangle's callback logs the failed unload it reports.
        self.expect_errors("the automatic continue failed: CommandError: VO_RUNOUT_CONTINUE: 1A didn't unload",
                           "1A's filament is held on purpose")
        printer = self.tangle(variables={"vo_box_runout": "type"}, setup=box(caught=True))
        self.assertEqual(hardware.GAPS, [])
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        self.assertEqual(printer.variables()["value_t0"], "slot0")
        error = printer.status("vo_box_runout_continue")["error"]
        self.assertIn("1A didn't unload, so the print is still paused.", error)
        self.assertIn("The toolhead sensor still sees filament.", error)
        self.assertNotIn("LOAD_FILAMENT_CONTROL SLOT=1", [c.line for c in printer.trace])
        self.assertNotIn("RESUME", [c.name for c in printer.trace])

    def test_resuming_from_the_freed_slot_clears_tangled(self):
        """The operator frees 1A's filament by hand and resumes: the print carries on from 1A, now cleared."""
        printer = self.tangle(variables={"vo_box_runout": "pause"})
        printer.command("RESUME")
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual(printer.variables()["value_t0"], "slot0")
        self.assertEqual(printer.variables()["vo_box_tangled"], [])

    def test_a_tangled_slot_doesnt_load_until_cleared(self):
        printer = self.tangle(variables={"vo_box_runout": "pause"})
        printer.command("CANCEL_PRINT")
        printer.vendor.hub_slot = None
        printer.set_filament_detected(False)
        with self.assertRaisesRegex(printer.command_error, "1A is marked Tangled"):
            printer.command("LOAD_FILAMENT_CONTROL SLOT=0")
        printer.command("VO_BOX_TANGLE_CLEAR SLOT=0")
        self.assertEqual(printer.status("vo_box_runout_continue")["tangled"], [])

    def test_a_buffer_that_asks_between_prints_marks_nothing(self):
        """Outside a print nothing feeds, however long the buffer asks, so nothing is marked."""
        printer = FlowPrinter("max4", box=box(), variables=TANGLE_SLOTS)
        printer.vendor.hardware.set_buffer(asking=True)
        self.settle(printer, 12.)
        self.assertEqual(printer.status("vo_box_runout_continue")["tangled"], [])
        self.assertFalse(printer.status("pause_resume")["is_paused"])


class TailInTheTubeTests(checks.FlowTestCase):
    """A Box spool runs out and its tail leaves the slot's drive, so the Box's feeds no longer move it and eight in a
    row leave the buffer asking for filament. With the inlet clear the feed stops and the extruder pulls the rest of the
    tail, as QIDI's wrap check did. Valve Oil paused there and then failed to unload a tail the slot could no
    longer reach (issue #799, Max 4 field log, 2026-12-18). The print carries on until the toolhead sensor runs out,
    then continues from the backup."""

    def test_the_print_uses_the_tail_then_continues_from_a_slot_of_the_same_type(self):
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=box(),
                                      variables={**TANGLE_SLOTS, "vo_box_runout": "type"})
                vendor = printer.vendor
                sensor = printer.lookup_object("filament_switch_sensor filament_switch_sensor").runout_helper

                def runs_out(gcmd):
                    vendor.pull("slot0")
                    vendor.hardware.set_buffer(asking=True)

                def tail_passes_the_toolhead(gcmd):
                    self.assertGreaterEqual(vendor.hardware.feeds.feeds, 8)
                    self.assertFalse(printer.status("pause_resume")["is_paused"])
                    vendor.hardware.set_buffer(asking=False)
                    vendor.hub_slot = None
                    printer.vendor.hardware.want_toolhead(False)
                    sensor.filament_present = False

                printer.gcode.register_command("TEST_SPOOL_RUNS_OUT", runs_out)
                printer.gcode.register_command("TEST_TAIL_PASSES_THE_TOOLHEAD", tail_passes_the_toolhead)
                x, y = AT
                body = [f"G1 X{x - 10:g} Y{y:g} F12000", "G1 Z2 F600", f"G1 X{x:g} Y{y:g} E0.5 F3000",
                        "TEST_SPOOL_RUNS_OUT", "G4 P12000", "M400", f"G1 X{x + 5:g} Y{y:g} E0.25 F3000", "M400",
                        "TEST_TAIL_PASSES_THE_TOOLHEAD", "VO_FILAMENT_SENSOR_RUNOUT",
                        f"G1 X{x:g} Y{y:g} E0.25 F3000"]
                printer.start_print("\n".join(body), nozzle=PRINT_TEMPERATURE)
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(printer.variables()["value_t0"], "slot1")
                self.assertEqual(printer.variables()["last_load_slot"], "slot1")
                lines = [c.line for c in printer.trace]
                self.assertLess(lines.index("TEST_TAIL_PASSES_THE_TOOLHEAD"), lines.index("PAUSE"))
                self.assertNotIn("UNLOAD_FILAMENT_CONTROL SLOT=0", lines)


class BoxLoadDuringPauseTests(checks.FlowTestCase):
    """The same field log: during the pause the operator loaded 1C from the Box card, and the resume unloaded it and
    loaded the stuck 1B again. A Box load during any paused print now moves the running tool to the loaded slot."""

    def test_a_box_load_during_a_pause_is_what_the_print_resumes_from(self):
        printer = FlowPrinter("max4", box=box(), variables=TANGLE_SLOTS)
        x, y = AT
        printer.start_print("\n".join([f"G1 X{x:g} Y{y:g} E0.5 F3000", "PAUSE",
                                       f"G1 X{x + 5:g} Y{y:g} E0.25 F3000"]), nozzle=PRINT_TEMPERATURE)
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        printer.command("LOAD_FILAMENT_CONTROL SLOT=1")
        self.assertEqual(printer.variables()["value_t0"], "slot1")
        self.assertIn("T0 prints from 1B for the rest of the print.", "\n".join(printer.responses.lines))
        printer.trace.clear()
        printer.command("RESUME")
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual(printer.variables()["last_load_slot"], "slot1")
        self.assertNotIn("UNLOAD", " ".join(c.line for c in printer.trace))

    def test_a_box_load_between_prints_leaves_the_tools_alone(self):
        printer = FlowPrinter("max4", box=box(loaded_slot=None, inlets=frozenset({"slot0", "slot1"})),
                              variables=TANGLE_SLOTS)
        printer.idle()
        printer.set_filament_detected(False)
        printer.vendor.hub_slot = None
        printer.command("LOAD_FILAMENT_CONTROL SLOT=1")
        self.assertEqual(printer.variables()["value_t0"], "slot0")
