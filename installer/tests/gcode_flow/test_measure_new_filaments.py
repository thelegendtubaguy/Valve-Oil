"""New filaments measured by a print itself (vo_measure_new_filaments), with both slicer packs' G-code: the first at
print start after its load, and each other one at the print's first change to it. The measurement holds a print for
minutes with a part on the bed, so whatever ends it, the print has to go on as if it hadn't run."""
from __future__ import annotations

import unittest

from installer.tests.gcode_flow import checks, slicer
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup
from installer.tests.gcode_flow.test_pressure_curve import NAMES, OTHER, PLA, HotEnd, saved

PRINTERS = (*FIRMWARE, "q2")
GENERIC = "00001"
FILAMENTS = [slicer.Filament(temperature=220, range_high=240), slicer.Filament(temperature=230, range_high=260)]
SETTINGS = ["; nozzle_temperature = 220,230", "; nozzle_temperature_range_high = 240,260", ""]
CURVE_AND_FLOW = ("vo_pressure_curves", "vo_max_flows")


def flow_of(name):
    return {"name": name, "temp": 220, "at": 1, "flow": 22, "least": False}


MEASURED = {"vo_pressure_curves": {PLA: saved(NAMES[PLA]), OTHER: saved(NAMES[OTHER])},
            "vo_max_flows": {PLA: flow_of(NAMES[PLA]), OTHER: flow_of(NAMES[OTHER])}}


class Melting(HotEnd):
    melts_to = 14.


class Slipping(Melting):
    slips_at = 1.


class NewFilamentTests(checks.FlowTestCase):
    def printer(self, printer_id="max4", *, hot_end=Melting, box=None, on=1, **variables):
        box = BoxSetup(**(box or dict(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"})))
        printer = FlowPrinter(printer_id, box=box, variables={
            "filament_slot0": PLA, "filament_slot1": OTHER, "vo_measure_new_filaments": on, **variables},
            filament_detected=not box.boxes or box.current_tool >= 0)
        module = printer.lookup_object("vo_pressure_curve")
        names = module._refusal.__func__.__globals__
        # test_pressure_curve reads the module's own from here, in whichever order the tests run
        names.setdefault("ModulesRecording", names["Recording"])
        names["Recording"] = hot_end
        module.load_cell = (None, 0, None)
        # The maths has tests of its own (installer/tests/interface/test_pressure_curve.py)
        curve = saved("")
        module._analyze = lambda path: dict(curve, points=[[4., .1]])
        self.runs, self.stages = [], []
        measure = module._measure

        def noted(kind, temperature, purge=0.):
            self.runs.append((module.loaded()[0], kind, temperature, purge))
            stages = printer.status("vo_start_stages")
            self.stages.append(stages["stages"][stages["current"] - 1:][:3] if stages["stages"] else [])
            before = self.settings(printer)
            try:
                return measure(kind, temperature, purge)
            finally:
                if printer.status("print_stats")["state"] != "cancelled":
                    self.assertEqual(self.settings(printer), before)
                self.assertTrue(checks.at_chute(printer, printer.toolhead.commanded_pos[:2]))
        module._measure = noted
        return printer

    def settings(self, printer):
        """What a measurement changes and a print relies on."""
        move, toolhead = printer.status("gcode_move"), printer.status("toolhead")
        return (printer.status("extruder")["target"], printer.status("extruder")["pressure_advance"],
                toolhead["max_accel"], toolhead["minimum_cruise_ratio"], move["speed_factor"], move["extrude_factor"],
                move["absolute_coordinates"], move["absolute_extrude"], printer.toolhead.commanded_pos[2])

    def job(self, printer, slicer_name="orca", *, changes=(), start=True, settings=SETTINGS):
        """A print that starts on T0 and changes filament to each tool of `changes`."""
        lines, self.change_lines = [], []
        if start:
            lines += slicer.print_from_start(slicer_name, printer.printer_id, filaments=FILAMENTS, tool=0,
                                             toolchanges=len(changes)).text.split("\n")
        current = 0
        for tool in changes:
            change = slicer.expand(slicer.pack_file(slicer_name, printer.printer_id, "change_filament.gcode"),
                                   slicer.change_filament_context(FILAMENTS, current, tool, slicer.Layer()))
            self.change_lines.append((len(lines), len(change.splitlines())))
            lines += [*change.splitlines(), "G1 X150 Y150 F12000", "G1 Z2 F600", "G1 X155 Y150 E0.25 F3000"]
            current = tool
        return "\n".join([*lines, *settings])

    def assert_printed(self, printer):
        checks.assert_no_errors(self, printer)
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertFalse(printer.status("vo_pressure_curve")["running"])
        checks.assert_rear_moves_around_the_chute(self, printer)

    def names(self, printer):
        return [command.name for command in printer.trace]

    def test_each_filament_is_measured_once_as_it_first_loads(self):
        for printer_id in PRINTERS:
            for slicer_name in slicer.PACKS:
                with self.subTest(printer=printer_id, slicer=slicer_name):
                    printer = self.printer(printer_id)
                    printer.print_file(self.job(printer, slicer_name, changes=(1, 0, 1)))
                    self.assert_printed(printer)
                    # At the file's temperature for each, after a purge hot enough for the filament before too
                    self.assertEqual([run[:3] for run in self.runs], [
                        (PLA, "advance", 220.), (PLA, "flow", 220.), (OTHER, "advance", 230.), (OTHER, "flow", 230.)])
                    self.assertEqual([run[3] > 0. for run in self.runs], [True, False, True, False])
                    self.assertEqual(self.runs[2][3], 260.)
                    # Only print start has stages
                    at_start = ["load", "measure_filament", "clean_nozzle"]
                    self.assertEqual(self.stages, [at_start, at_start, [], []])
                    for variable in CURVE_AND_FLOW:
                        self.assertEqual(set(printer.variables()[variable]), {PLA, OTHER})
                    # The first one before the nozzle is cleaned and the bed probed
                    names = self.names(printer)
                    first = names.index("_VO_MEASURE_NEW_FILAMENT")
                    self.assertLess(names.index("BOX_PRINT_START"), first)
                    self.assertLess(first, names.index("BED_MESH_CALIBRATE"))
                    # The other over the part, at the height the change had, with the print's own settings after it
                    line, count = self.change_lines[0]
                    during = printer.toolhead.moves[printer.moves_from_line(line):printer.moves_from_line(line + count)]
                    self.assertEqual(len({round(move.end[2], 3) for move in during if "T_MANAGER" in " ".join(move.stack)}), 1)
                    checks.assert_purges_only_at_the_chute(
                        self, printer, printer.moves_from_line(line), printer.moves_from_line(line + count))
                    # The change's part fan, at full since before the cut, is put back once the measurement is over
                    trace = [command.line for command in printer.trace]
                    measured = max(i for i, line in enumerate(trace) if line == "RESTORE_GCODE_STATE NAME=vo_pressure_curve")
                    self.assertIn("SET_FAN_SPEED FAN=cooling_fan SPEED=1.000", trace[measured:])
                    self.assertEqual(printer.status("extruder")["target"], 230.)
                    self.assertGreater(printer.status("heater_bed")["target"], 0.)
                    self.assertEqual(printer.lookup_object("extruder").extruder_stepper.curve[2], NAMES[OTHER])
                    self.assertEqual(printer.lookup_object("extruder").max_flow,
                                     printer.variables()["vo_max_flows"][OTHER]["flow"])

    def test_a_print_measures_only_whats_missing_and_only_with_the_setting_on(self):
        cases = {
            "off": (dict(on=0), []),
            "all measured": (MEASURED, []),
            "no max flow": ({"vo_pressure_curves": MEASURED["vo_pressure_curves"]}, [(PLA, "flow"), (OTHER, "flow")]),
            "generic": ({**MEASURED, "filament_slot0": GENERIC, "filament_slot1": GENERIC}, []),
            "not in the library": ({**MEASURED, "filament_slot0": "QZZ99", "filament_slot1": "QZZ99"}, []),
        }
        for name, (variables, expected) in cases.items():
            with self.subTest(name):
                printer = self.printer(**variables)
                printer.print_file(self.job(printer, changes=(1,)))
                self.assert_printed(printer)
                self.assertEqual([run[:2] for run in self.runs], expected)

    def test_a_print_without_valve_oils_start_measures_nothing(self):
        printer = self.printer(box=dict(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot="slot0",
                                        current_tool=0))
        printer.start_print(self.job(printer, changes=(1,), start=False))
        self.assert_printed(printer)
        self.assertEqual(self.runs, [])

    def test_a_slicers_test_measures_nothing(self):
        for name in ("pa_pattern.gcode", "Max_volumetric_speed_test.gcode"):
            with self.subTest(name):
                printer = self.printer()
                printer.print_file(self.job(printer), name=name)
                self.assert_printed(printer)
                self.assertEqual(self.runs, [])

    def test_a_print_measures_for_the_chosen_hotend_and_keeps_the_others(self):
        failed = {PLA: {"name": NAMES[PLA], "kinds": ["advance", "flow"]}}
        printer = self.printer(**MEASURED, vo_hotend="bimetal-0.6", vo_unmeasured_filaments=failed)
        printer.print_file(self.job(printer, changes=(1,)))
        self.assert_printed(printer)
        self.assertEqual([run[:2] for run in self.runs],
                         [(PLA, "advance"), (PLA, "flow"), (OTHER, "advance"), (OTHER, "flow")])
        for variable in CURVE_AND_FLOW:
            found = printer.variables()[variable]
            self.assertEqual(set(found), {PLA, OTHER, f"{PLA}@bimetal-0.6", f"{OTHER}@bimetal-0.6"})
            self.assertEqual({key: found[key] for key in (PLA, OTHER)}, MEASURED[variable])
        self.assertEqual(printer.variables()["vo_unmeasured_filaments"], failed)
        self.runs.clear()
        printer.print_file(self.job(printer, changes=(1,)))
        self.assert_printed(printer)
        self.assertEqual(self.runs, [])

    def test_the_external_spool_is_measured_before_the_nozzle_is_cleaned(self):
        for printer_id in PRINTERS:
            with self.subTest(printer_id):
                printer = self.printer(printer_id, box={}, last_load_slot="slot16", filament_slot16=PLA,
                                       vo_pressure_curves={PLA: saved(NAMES[PLA])})
                # No temperature in the file, so the first layer's
                printer.print_file(self.job(printer, settings=[""]))
                self.assert_printed(printer)
                self.assertEqual([run[:3] for run in self.runs], [(PLA, "flow", 220.)])
                names = self.names(printer)
                self.assertLess(names.index("_VO_MEASURE_NEW_FILAMENT"), names.index("_VO_REAR_BED_SCRAPE"))

    def test_a_filament_kept_loaded_is_purged_after_its_measured(self):
        """The prep for a kept filament only wipes a nozzle at the probing temperature. After a measurement the nozzle
        is hot and full, and probing with it would leave plastic on the plate."""
        kept = dict(vo_keep_loaded_between_prints=1, retained_tool_ready=1, retained_tool=0, retained_slot="slot0",
                    retained_filament_id=PLA, retained_vendor_id=0, vendor_slot0=0, slot_sync="slot0")
        loaded = dict(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot="slot0", current_tool=0)
        for known, runs in ((MEASURED, 0), ({"vo_pressure_curves": MEASURED["vo_pressure_curves"]}, 1)):
            with self.subTest(runs=runs):
                printer = self.printer(box=loaded, **kept, **known)
                printer.print_file(self.job(printer))
                self.assert_printed(printer)
                self.assertEqual(len(self.runs), runs)
                self.assertEqual("VO_EXTRUSION_AND_FLUSH" in self.names(printer), bool(runs))
                self.assertEqual(checks.cuts(printer), 0)

    def test_a_filament_that_cant_be_measured_doesnt_stop_the_print_or_try_again(self):
        for printer_id in PRINTERS:
            with self.subTest(printer_id):
                printer = self.printer(printer_id, hot_end=Slipping)
                printer.print_file(self.job(printer, changes=(1,)))
                self.assert_printed(printer)
                self.assertEqual([run[:2] for run in self.runs if run[1] == "advance"],
                                 [(PLA, "advance"), (OTHER, "advance")])
                self.assertIn("the extruder slips above 2 mm3/s", "\n".join(printer.responses.lines))
                failed = printer.variables()["vo_unmeasured_filaments"]
                self.assertEqual({key: "advance" in each["kinds"] for key, each in failed.items()},
                                 {PLA: True, OTHER: True})
                self.runs.clear()
                printer.print_file(self.job(printer, changes=(1,)))
                self.assert_printed(printer)
                self.assertNotIn("advance", [run[1] for run in self.runs])
                printer.command(f"VO_PRESSURE_CURVE_REMOVE FILAMENT={PLA}")
                self.assertEqual(set(printer.variables()["vo_unmeasured_filaments"]), {OTHER})

    def ended_by(self, act, *, at_change, printer_id="max4"):
        """A print whose measurement `act` interrupts part way."""
        known = {PLA: flow_of(NAMES[PLA])} if at_change else {}
        curves = {PLA: saved(NAMES[PLA])} if at_change else {}

        class Interrupted(Melting):
            done = False

            def end_block(self):
                super().end_block()
                if not Interrupted.done:
                    Interrupted.done = True
                    act(self.owner.printer)
        printer = self.printer(printer_id, hot_end=Interrupted, vo_max_flows=known, vo_pressure_curves=curves)
        printer.print_file(self.job(printer, changes=(1,)))
        printer.reactor.advance(printer.reactor.monotonic() + 5.)
        self.assertFalse(printer.is_shutdown())
        self.assertTrue(Interrupted.done)
        self.assertNotIn("vo_unmeasured_filaments", printer.variables())
        self.assertFalse(printer.status("vo_pressure_curve")["running"])
        return printer

    def test_skipping_goes_on_with_the_print(self):
        for printer_id in PRINTERS:
            for at_change in (False, True):
                with self.subTest(printer=printer_id, at_change=at_change):
                    printer = self.ended_by(
                        lambda printer: setattr(printer.lookup_object("vo_pressure_curve"), "stopping", True),
                        at_change=at_change, printer_id=printer_id)
                    self.assert_printed(printer)
                    # Nothing more of that filament, and the next one is measured as usual
                    self.assertEqual([run[0] for run in self.runs].count(OTHER if at_change else PLA), 1)

    def test_filament_running_out_ends_the_measurement(self):
        printer = self.ended_by(lambda printer: printer.report_filament_detected(False), at_change=True)
        self.assertIn("the filament ran out", "\n".join(printer.responses.lines))

    def test_a_pause_ends_the_measurement(self):
        """A pause waits for the print's line to end, which a measurement holds for minutes."""
        def pause(printer):
            printer.reactor.register_callback(lambda eventtime: printer.lookup_object("webhooks").call("pause_resume/pause"))
        for at_change in (False, True):
            with self.subTest(at_change=at_change):
                printer = self.ended_by(pause, at_change=at_change)
                self.assertEqual(printer.status("print_stats")["state"], "paused")
                self.assertEqual(len(self.runs), 1)

    def test_a_cancel_ends_the_measurement(self):
        def cancel(printer):
            printer.reactor.register_callback(lambda eventtime: printer.lookup_object("webhooks").call("pause_resume/cancel"))
        for printer_id in PRINTERS:
            for at_change in (False, True):
                with self.subTest(printer=printer_id, at_change=at_change):
                    printer = self.ended_by(cancel, at_change=at_change, printer_id=printer_id)
                    self.assertEqual(printer.status("print_stats")["state"], "cancelled")
                    self.assertEqual(len(self.runs), 1)
                    self.assertEqual(printer.status("extruder")["target"], 0.)


if __name__ == "__main__":
    unittest.main()
