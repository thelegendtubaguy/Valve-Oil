"""Each filament's pressure curve (vo_pressure_curve, from pressure_curve.py) on every printer: the loaded filament's
is used through prints, tool changes, and cancels, and a calibration at the chute saves what `vo-services pressure-curve`
makes of its recording, whose own tests are in installer/tests/interface/test_pressure_curve.py."""
from __future__ import annotations

import json
import types
import unittest
from pathlib import Path

from installer.tests.gcode_flow import checks
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup
from installer.tests.gcode_flow.test_box_flows import LOADED

FIELD = Path(__file__).parents[1] / "fixtures/pressure_curve/q2_flows.json"
PLA, OTHER = "QFA00", "QFL20"
NAMES = {PLA: "QIDI PLA Basic", OTHER: "Polymaker PLA"}
FLOW = [.5, 2., 8., 20.]


def saved(name, scale=1.):
    return {"name": name, "temp": 220, "at": 1, "highest": 20., "flow": FLOW,
            "extra": [round(scale * .04 * flow ** .6, 5) for flow in FLOW]}


VARIABLES = {"filament_slot0": PLA, "filament_slot1": OTHER,
             "vo_pressure_curves": {PLA: saved(NAMES[PLA]), OTHER: saved(NAMES[OTHER], 2.)}}
ROWS = [f"G1 X{150 + i % 9} Y170 E0.1 F600" for i in range(80)]


class HotEnd:
    """Stands in for the module's Recording: the force a hot end that stores STORED mm of filament for each count
    would show for the moves the extruder made, written as the load cell and Klipper report them."""

    STORED, POWER, FORCE = 1.3e-6, .62, 100000.
    slips_at = None  # mm/s, where the extruder slips
    melts_to = None  # mm3/s, above which the force goes on growing
    felt = True  # whether the load cell answered to anything, the wipe included

    def __init__(self, owner, path):
        self.owner, self.path = owner, path
        self.toolhead = owner.printer.lookup_object("toolhead")
        self.first = len(self.toolhead.moves)
        self.rest, self.over, self.failed, self.speed, self.marks = -900000, False, None, 0., []
        self.counting = False

    def _now(self):
        moves = self.toolhead.moves
        return moves[-1].print_time if moves else 0.

    def mark(self, **values):
        self.marks.append((self._now(), values))
        self.speed = values.get("V", self.speed)

    def begin_block(self):
        self.counting = True
        self.speed = self.marks[-1][1].get("FLOW", self.speed * 2.4053) / 2.4053

    def end_block(self):
        # The module's Recording holds only a flow it was told began to the force limit
        assert self.counting, "the flow wasn't held to the force limit"
        self.counting = False
        self.marks.append((self._now(), {"PHASE": "between"}))

    def early_force(self):
        return self.pressure(self.speed)

    def pressure(self, speed):
        return self.FORCE * speed ** self.POWER if speed > 0. else 0.

    def force(self):
        force = self.pressure(self.speed)
        if self.melts_to and self.speed * 2.4053 > self.melts_to:
            force *= 1.4
        return force * .5 if self.slips_at and self.speed > self.slips_at else force

    def follows(self, leg):
        return not (self.slips_at and self.speed > self.slips_at)

    def close(self):
        if self.path is None:
            return
        path, self.path = self.path, None
        moves = [move for move in self.toolhead.moves[self.first:] if move.duration > 0.]
        start = moves[0].print_time - moves[0].duration - 1.
        lines = [{"extruder": {"data": [[move.print_time - move.duration, move.duration,
                                         move.extrude / move.duration, 0.] for move in moves if move.extrude]}}]
        force, clock, index, counts, step = 0., start, 0, [], .001
        while clock < moves[-1].print_time:
            while index < len(moves) - 1 and moves[index].print_time < clock:
                index += 1
            move = moves[index]
            running = move.print_time - move.duration <= clock
            asked = move.extrude / move.duration if running else 0.
            out = (max(force, 0.) / self.FORCE) ** (1. / self.POWER)
            force += (asked - out) / self.STORED * step
            counts.append(round(self.rest - force))
            clock += step
        lines.append({"force": [start + .00333, step, list(range(len(counts))), counts]})
        lines += [{"mark": values, "time": when} for when, values in self.marks]
        with open(path, "w") as file:
            file.write("".join(json.dumps(line) + "\n" for line in lines))


class PressureCurveTests(checks.FlowTestCase):
    def printer(self, printer_id="max4", variables=VARIABLES, **box):
        printer = FlowPrinter(printer_id, box=BoxSetup(**dict(LOADED, tools={0: "slot0", 1: "slot1"}, **box)),
                              variables=variables)
        printer.idle()
        self.settle(printer)
        return printer

    @staticmethod
    def settle(printer, seconds=3.):
        printer.reactor.advance(printer.reactor.monotonic() + seconds)

    @staticmethod
    def in_use(printer):
        curve = printer.lookup_object("extruder").extruder_stepper.curve
        return curve and curve[2]

    def test_the_loaded_filaments_curve_is_used_on_every_printer(self):
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer_id):
                printer = self.printer(printer_id)
                self.assertEqual(self.in_use(printer), NAMES[PLA])
                printer.command("SAVE_VARIABLE VARIABLE=last_load_slot VALUE=\"'slot1'\"")
                self.settle(printer)
                self.assertEqual(self.in_use(printer), NAMES[OTHER])
                printer.command("SAVE_VARIABLE VARIABLE=last_load_slot VALUE=\"'slot2'\"")
                self.settle(printer)
                self.assertIsNone(self.in_use(printer))

    def test_a_print_changes_curve_and_max_flow_with_each_tool(self):
        flows = {each: {"name": NAMES[each], "temp": 220, "at": 1, "flow": value, "least": False}
                 for each, value in ((PLA, 22), (OTHER, 15))}
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer_id):
                printer = self.printer(printer_id, variables=dict(VARIABLES, vo_max_flows=flows))
                extruder, seen = printer.lookup_object("extruder"), []
                printer.gcode.register_command("NOTE_BOTH", lambda gcmd: seen.append(
                    (self.in_use(printer), extruder.max_flow)))
                # The first command after each tool change, as the slicer's own pressure advance and lines follow it
                part = ["NOTE_BOTH", "SET_PRESSURE_ADVANCE ADVANCE=0.04", *ROWS, "NOTE_BOTH"]
                printer.start_print("\n".join(["T0", *part, "T1", *part, "T0", *part, ""]))
                self.settle(printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                first, second = (NAMES[PLA], 22.), (NAMES[OTHER], 15.)
                self.assertEqual(seen, [first, first, second, second, first, first])

    def test_a_curve_stays_with_its_filament_and_not_with_its_id(self):
        printer = self.printer(variables={"filament_slot0": PLA, "vo_pressure_curves": {PLA: saved("Another PLA")}})
        self.assertIsNone(self.in_use(printer))

    def test_the_temperature_offered_is_the_last_one_or_the_librarys(self):
        curves = {OTHER: dict(saved(NAMES[OTHER]), temp=235)}
        printer = self.printer(variables=dict(VARIABLES, vo_pressure_curves=curves))
        low, high = printer.lookup_object("vo_filament_library").by_id(PLA)["entry"]["nozzle_temperature"]
        offered = printer.status("vo_pressure_curve")["filament"]
        self.assertEqual((offered["id"], offered["name"]), (PLA, NAMES[PLA]))
        self.assertAlmostEqual(offered["temp"], (low + high) / 2., delta=2.5)
        printer.command("SAVE_VARIABLE VARIABLE=last_load_slot VALUE=\"'slot1'\"")
        self.assertEqual(printer.status("vo_pressure_curve")["filament"]["temp"], 235)

    def test_a_filament_without_a_curve_sends_nothing(self):
        printer = self.printer(variables={"filament_slot0": PLA})
        printer.start_print("\n".join(ROWS))
        self.settle(printer, 60.)
        self.assertEqual(printer.lookup_object("extruder").extruder_stepper.curves, [])

    def test_prints_are_held_to_the_loaded_filaments_max_flow(self):
        def flow(name, least=False, value=22):
            return {"name": name, "temp": 220, "at": 1, "flow": value, "least": least}
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer_id):
                printer = self.printer(printer_id, variables=dict(
                    VARIABLES, vo_max_flows={PLA: flow(NAMES[PLA]), OTHER: flow(NAMES[OTHER], least=True)}))
                extruder = printer.lookup_object("extruder")
                self.assertEqual((extruder.max_flow, printer.status("vo_pressure_curve")["limit"]), (22., 22.))
                # The hotend kept up with every flow tried, so its limit isn't known
                printer.command("SAVE_VARIABLE VARIABLE=last_load_slot VALUE=\"'slot1'\"")
                self.settle(printer)
                self.assertEqual((extruder.max_flow, printer.status("vo_pressure_curve")["limit"]), (0., None))
                printer.command("SAVE_VARIABLE VARIABLE=last_load_slot VALUE=\"'slot0'\"")
                self.settle(printer)
                self.assertEqual(extruder.max_flow, 22.)
                printer.command(f"VO_PRESSURE_CURVE_REMOVE FILAMENT={PLA}")
                self.assertEqual(extruder.max_flow, 0.)
        for unusable in (flow("Another PLA"), flow(NAMES[PLA], value=.01), {"name": NAMES[PLA], "flow": 22}):
            with self.subTest(unusable):
                printer = self.printer(variables=dict(VARIABLES, vo_max_flows={PLA: unusable}))
                self.assertEqual(printer.lookup_object("extruder").max_flow, 0.)

    def test_a_pressure_advance_or_max_flow_test_isnt_held_to_the_max_flow(self):
        flows = {PLA: {"name": NAMES[PLA], "temp": 220, "at": 1, "flow": 22, "least": False}}
        for name, define, held in (("cube.gcode", "", 22.), ("pa_pattern.gcode", "", 0.),
                                   ("Max_volumetric_speed_test.gcode", "", 0.),
                                   ("plate.gcode", "EXCLUDE_OBJECT_DEFINE NAME=SpeedTestStructure.step_id_0", 0.)):
            with self.subTest(name):
                printer = self.printer(variables=dict(VARIABLES, vo_max_flows=flows))
                extruder, seen = printer.lookup_object("extruder"), []
                printer.gcode.register_command("NOTE_FLOW", lambda gcmd: seen.append(extruder.max_flow))
                self.printed(printer, [define, *ROWS, "NOTE_FLOW"], name=name)
                self.assertEqual(seen, [held])
                self.settle(printer)
                self.assertEqual(extruder.max_flow, 22.)

    def test_a_print_its_max_flow_slows_says_so(self):
        flows = {PLA: {"name": NAMES[PLA], "temp": 220, "at": 1, "flow": 22, "least": False}}
        printer = self.printer(variables=dict(VARIABLES, vo_max_flows=flows))
        slowing = lambda: printer.status("vo_pressure_curve")["slowing"]
        self.assertFalse(slowing())
        printer.lookup_object("extruder").max_flow_moves += 3
        self.settle(printer, 1.5)
        self.assertTrue(slowing())
        self.settle(printer, 7.)
        self.assertFalse(slowing())

    def test_a_print_can_go_over_the_max_flow_and_the_next_one_is_held_to_it(self):
        flows = {each: {"name": NAMES[each], "temp": 220, "at": 1, "flow": value, "least": False}
                 for each, value in ((PLA, 22), (OTHER, 15))}
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer_id):
                printer = self.printer(printer_id, variables=dict(VARIABLES, vo_max_flows=flows))
                extruder, seen = printer.lookup_object("extruder"), []

                def note(gcmd):
                    status = printer.status("vo_pressure_curve")
                    seen.append((extruder.max_flow, status["limit"], status["unlimited"], status["slowing"]))
                printer.gcode.register_command("NOTE_FLOW", note)
                with self.assertRaises(printer.command_error):
                    printer.command("VO_MAX_FLOW_LIMIT ENABLE=0")
                self.assertEqual(extruder.max_flow, 22.)
                extruder.max_flow_moves += 3
                slot = "SAVE_VARIABLE VARIABLE=last_load_slot VALUE=\"'slot%d'\""
                self.printed(printer, [
                    "NOTE_FLOW", "VO_MAX_FLOW_LIMIT ENABLE=0", "NOTE_FLOW", slot % 1, *ROWS, "NOTE_FLOW",
                    "VO_MAX_FLOW_LIMIT ENABLE=1", "NOTE_FLOW", slot % 0, "VO_MAX_FLOW_LIMIT ENABLE=0", *ROWS,
                    "NOTE_FLOW"])
                self.assertEqual([each[:3] for each in seen], [
                    (22., 22., False), (0., 22., True), (0., 15., True), (15., 15., False), (0., 22., True)])
                self.assertFalse(any(each[3] for each in seen if each[2]))
                # Over, without anyone clearing the file
                self.assertEqual(extruder.max_flow, 22.)
                self.assertFalse(printer.status("vo_pressure_curve")["unlimited"])
                seen.clear()
                printer.start_print("\n".join([*ROWS, "NOTE_FLOW", ""]))
                self.settle(printer)
                self.assertEqual([each[:3] for each in seen], [(22., 22., False)])

    def test_a_pause_keeps_a_print_over_its_max_flow_and_a_cancel_ends_it(self):
        flows = {PLA: {"name": NAMES[PLA], "temp": 220, "at": 1, "flow": 22, "least": False}}
        printer = self.printer(variables=dict(VARIABLES, vo_max_flows=flows))
        extruder = printer.lookup_object("extruder")
        printer.start_print("\n".join(["VO_MAX_FLOW_LIMIT ENABLE=0", *ROWS, "PAUSE", *ROWS]))
        self.settle(printer, 30.)
        self.assertEqual(printer.status("print_stats")["state"], "paused")
        self.assertEqual(extruder.max_flow, 0.)
        printer.command("CANCEL_PRINT")
        self.settle(printer)
        self.assertEqual(extruder.max_flow, 22.)

    def printed(self, printer, lines, **options):
        """What was in use at the print's end."""
        seen = []
        printer.gcode.register_command("NOTE_CURVE", lambda gcmd: seen.append(self.in_use(printer)))
        printer.start_print("\n".join([*lines, "NOTE_CURVE", ""]), **options)
        self.settle(printer)
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        return seen

    def test_a_curve_turned_off_stays_off_until_the_print_is_over(self):
        printer = self.printer()
        self.assertEqual(self.printed(printer, ["SET_PRESSURE_CURVE ENABLE=0", *ROWS]), [None])
        printer.command("SDCARD_RESET_FILE")
        self.settle(printer)
        self.assertEqual(self.in_use(printer), NAMES[PLA])

    def test_a_curve_a_print_file_left_on_goes_off(self):
        printer = self.printer(variables={"filament_slot0": PLA})
        printer.start_print("\n".join(["SET_PRESSURE_CURVE FLOW=1,2 EXTRA=0.1,0.2 NAME=file", *ROWS]))
        self.settle(printer)
        printer.command("SDCARD_RESET_FILE")
        self.settle(printer)
        self.assertIsNone(self.in_use(printer))

    def test_a_pressure_advance_test_uses_its_own_values(self):
        for name, define in (("pa_pattern_100_2000.gcode", ""),
                             ("plate.gcode", "EXCLUDE_OBJECT_DEFINE NAME=Orca-PA-Calibration-Test")):
            with self.subTest(name):
                printer = self.printer()
                self.assertEqual(self.printed(printer, [define, *ROWS], name=name), [None])
                printer.command("SDCARD_RESET_FILE")
                self.settle(printer)
                self.assertEqual(self.in_use(printer), NAMES[PLA])

    def test_a_removed_curve_goes_off(self):
        printer = self.printer()
        printer.command(f"VO_PRESSURE_CURVE_REMOVE FILAMENT={PLA}")
        self.assertIsNone(self.in_use(printer))
        self.assertEqual(list(printer.variables()["vo_pressure_curves"]), [OTHER])

    @staticmethod
    def flow(name, value=22):
        return {"name": name, "temp": 220, "at": 1, "flow": value, "least": False}

    def test_each_hotend_has_results_of_its_own(self):
        """Results saved before there was a choice are bimetal 0.4 mm's."""
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer_id):
                flows = {PLA: self.flow(NAMES[PLA]), f"{PLA}@tungsten-0.4": self.flow(NAMES[PLA], 15)}
                curves = {PLA: saved(NAMES[PLA]), f"{OTHER}@tungsten-0.4": saved(NAMES[OTHER], 2.)}
                printer = self.printer(printer_id, variables=dict(
                    VARIABLES, vo_max_flows=flows, vo_pressure_curves=curves))
                extruder = printer.lookup_object("extruder")

                def now():
                    self.settle(printer)
                    return self.in_use(printer), extruder.max_flow
                status = printer.status("vo_pressure_curve")
                self.assertEqual(status["hotend"], "bimetal-0.4")
                self.assertEqual([(each["key"], each["id"], each["hotend"], each["flow"]) for each in status["flows"]],
                                 [(PLA, PLA, "bimetal-0.4", 22), (PLA, PLA, "tungsten-0.4", 15)])
                self.assertEqual(now(), (NAMES[PLA], 22.))
                for hotend, expected in (("tungsten-0.4", (None, 15.)), ("bimetal-0.6", (None, 0.)),
                                         ("bimetal-0.4", (NAMES[PLA], 22.))):
                    printer.command(f"VO_HOTEND SET={hotend}")
                    self.assertEqual(now(), expected, hotend)
                saved_now = printer.variables()
                self.assertEqual((saved_now["vo_pressure_curves"], saved_now["vo_max_flows"]), (curves, flows))

    def test_a_hotend_chosen_during_a_print_changes_the_print(self):
        flows = {PLA: self.flow(NAMES[PLA]), f"{PLA}@bimetal-0.6": self.flow(NAMES[PLA], 30)}
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer_id):
                printer = self.printer(printer_id, variables=dict(VARIABLES, vo_max_flows=flows))
                extruder, seen = printer.lookup_object("extruder"), []
                printer.gcode.register_command("NOTE_HOTEND", lambda gcmd: seen.append(
                    (self.in_use(printer), extruder.max_flow)))
                printer.start_print("\n".join(["T0", *ROWS, "NOTE_HOTEND", "VO_HOTEND SET=bimetal-0.6", *ROWS,
                                               "NOTE_HOTEND", "VO_HOTEND SET=bimetal-0.4", *ROWS, "NOTE_HOTEND", ""]))
                self.settle(printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(seen, [(NAMES[PLA], 22.), (None, 30.), (NAMES[PLA], 22.)])

    def test_edits_and_removals_are_for_one_hotend(self):
        flows = {PLA: self.flow(NAMES[PLA]), f"{PLA}@bimetal-0.6": self.flow(NAMES[PLA], 30)}
        printer = self.printer(variables=dict(VARIABLES, vo_max_flows=flows))

        def saved_flows():
            return {key: each["flow"] for key, each in printer.variables()["vo_max_flows"].items()}
        printer.command(f"VO_PRESSURE_CURVE_EDIT FILAMENT={PLA} HOTEND=bimetal-0.6 MAX_FLOW=27")
        self.assertEqual(saved_flows(), {PLA: 22, f"{PLA}@bimetal-0.6": 27.})
        printer.command("VO_HOTEND SET=bimetal-0.6")
        printer.command(f"VO_PRESSURE_CURVE_EDIT FILAMENT={PLA} RESET=1")
        self.assertEqual(saved_flows(), {PLA: 22, f"{PLA}@bimetal-0.6": 30})
        with self.assertRaisesRegex(printer.command_error, "wasn't measured"):
            printer.command(f"VO_PRESSURE_CURVE_EDIT FILAMENT={PLA} HOTEND=tungsten-0.4 MAX_FLOW=9")
        printer.command(f"VO_PRESSURE_CURVE_REMOVE FILAMENT={PLA}")
        self.assertEqual(saved_flows(), {PLA: 22})
        self.assertIn(PLA, printer.variables()["vo_pressure_curves"])
        printer.command(f"VO_PRESSURE_CURVE_REMOVE FILAMENT={PLA} HOTEND=bimetal-0.4")
        self.assertEqual((saved_flows(), list(printer.variables()["vo_pressure_curves"])), ({}, [OTHER]))

    def test_hotends_are_added_chosen_and_removed_with_what_they_measured(self):
        printer = self.printer(variables=dict(VARIABLES, vo_max_flows={PLA: self.flow(NAMES[PLA])}))

        def own():
            status = printer.status("vo_pressure_curve")
            return status["hotend"], [(each["id"], each["name"], each["size"]) for each in status["hotends"]
                                      if each["own"]]
        printer.command('VO_HOTEND NAME="Maker\'s #1; 5% \\"HF\\"" SIZE=0.4')
        first = ("own1", "Maker's #1; 5% \"HF\"", .4)
        self.assertEqual(own(), ("own1", [first]))
        # Another size goes by the name it has already, and one that's listed is only chosen
        printer.command('VO_HOTEND NAME="maker\'s  #1; 5% \\"hf\\"" SIZE=0.25')
        second = ("own2", first[1], .25)
        self.assertEqual(own(), ("own2", [first, second]))
        printer.command('VO_HOTEND NAME="tungsten carbide" SIZE=0.6')
        self.assertEqual(own(), ("tungsten-0.6", [first, second]))
        saved_flows = {PLA: self.flow(NAMES[PLA]), f"{PLA}@own1": self.flow(NAMES[PLA], 9)}
        printer.command(f'SAVE_VARIABLE VARIABLE=vo_max_flows VALUE="{saved_flows}"')
        printer.command("VO_HOTEND SET=own1")
        for params, reason in (("REMOVE=own1", "Choose another"), ("REMOVE=bimetal-0.4", "you added"),
                               ("REMOVE=own9", "you added"), ("SET=own9", "no hotend own9"), ("", "Give SET"),
                               ("SET=own2 REMOVE=own2", "Give SET"), ('NAME=" " SIZE=0.4', "1 to 32"),
                               (f"NAME={'x' * 33} SIZE=0.4", "1 to 32"),
                               ("NAME=x\u2030 SIZE=0.4", "can't have a"), ("NAME=x SIZE=nan", "unable to parse"),
                               ("NAME=x SIZE=3", "maximum of 2"), ("NAME=x", "missing SIZE")):
            with self.subTest(params), self.assertRaisesRegex(printer.command_error, reason):
                printer.command(f"VO_HOTEND {params}")
        self.assertEqual(own(), ("own1", [first, second]))
        printer.command("VO_HOTEND SET=bimetal-0.4")
        printer.command("VO_HOTEND REMOVE=own1")
        self.assertEqual(own(), ("bimetal-0.4", [second]))
        self.assertEqual(printer.variables()["vo_max_flows"], {PLA: self.flow(NAMES[PLA])})

    def test_an_edit_changes_the_running_print_and_resets_to_what_was_measured(self):
        flows = {PLA: {"name": NAMES[PLA], "temp": 220, "at": 1, "flow": 18, "least": True, "steps": [[18, .5, .9]]}}
        variables = dict(VARIABLES, vo_max_flows=flows)
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer_id):
                printer = self.printer(printer_id, variables=variables)
                extruder, seen = printer.lookup_object("extruder"), []
                printer.gcode.register_command("NOTE_EDIT", lambda gcmd: seen.append(
                    (extruder.extruder_stepper.curve[1], extruder.max_flow)))
                edit = f"VO_PRESSURE_CURVE_EDIT FILAMENT={PLA}"
                printer.start_print("\n".join(["T0", *ROWS, "NOTE_EDIT", f"{edit} EXTRA=.03,.07,.15,.2 MAX_FLOW=15.5",
                                               *ROWS, "NOTE_EDIT", f"{edit} RESET=1", *ROWS, "NOTE_EDIT", ""]))
                self.settle(printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual([flow for _, flow in seen], [0., 15.5, 0.])
                self.assertEqual(seen[0], seen[2])
                self.assertAlmostEqual(seen[1][0][-1], .2, places=4)
                saved_now = printer.variables()
                self.assertEqual((saved_now["vo_pressure_curves"], saved_now["vo_max_flows"]),
                                 (variables["vo_pressure_curves"], flows))

    def test_edits_keep_what_was_measured_and_leave_other_filaments_alone(self):
        flows = {PLA: {"name": NAMES[PLA], "temp": 220, "at": 1, "flow": 18, "least": True}}
        printer = self.printer(variables=dict(VARIABLES, vo_max_flows=flows))
        for flow in (15, 12):
            printer.command(f"VO_PRESSURE_CURVE_EDIT FILAMENT={PLA} MAX_FLOW={flow}")
        printer.command(f"VO_PRESSURE_CURVE_EDIT FILAMENT={PLA} EXTRA=.03,.07,.15,.2")
        status = printer.status("vo_pressure_curve")
        self.assertEqual([(each["flow"], each["least"], each["measured"]) for each in status["flows"]],
                         [(12., False, {"flow": 18, "least": True})])
        curves = {each["id"]: each for each in status["curves"]}
        self.assertEqual(curves[PLA]["measured"], {"extra": saved(NAMES[PLA])["extra"]})
        self.assertNotIn("measured", curves[OTHER])
        self.settle(printer)
        self.assertAlmostEqual(printer.lookup_object("extruder").extruder_stepper.curve[1][-1], .2, places=4)

    def test_an_edit_leaves_a_print_on_its_own_values(self):
        printer = self.printer()
        self.assertEqual(self.printed(printer, [
            "SET_PRESSURE_CURVE ENABLE=0", *ROWS, f"VO_PRESSURE_CURVE_EDIT FILAMENT={PLA} EXTRA=.03,.07,.15,.2",
            *ROWS]), [None])

    def test_an_edit_that_cant_be_used_saves_nothing(self):
        flows = {PLA: {"name": NAMES[PLA], "temp": 220, "at": 1, "flow": 18, "least": False}}
        variables = dict(VARIABLES, vo_max_flows=flows)
        printer = self.printer(variables=variables)
        for params, reason in (("EXTRA=.03,.07,.06,.2 MAX_FLOW=15", "must both rise"), ("EXTRA=.03,.07", "needs 4 values"),
                               ("EXTRA=.03,.07,x,.2", "a list of numbers"), ("EXTRA=.03,.07,nan,.2", "out of range"),
                               ("EXTRA=.03,.07,.15,.2 MAX_FLOW=2", "minimum of 4"), ("MAX_FLOW=nan", "unable to parse"),
                               ("RESET=1", "Nothing was edited"), ("", "or RESET=1"), ("RESET=1 MAX_FLOW=9", "or RESET=1")):
            with self.subTest(params), self.assertRaisesRegex(printer.command_error, reason):
                printer.command(f"VO_PRESSURE_CURVE_EDIT FILAMENT={PLA} {params}")
        with self.assertRaisesRegex(printer.command_error, "wasn't measured"):
            printer.command(f"VO_PRESSURE_CURVE_EDIT FILAMENT={OTHER} MAX_FLOW=9")
        saved_now = printer.variables()
        self.assertEqual((saved_now["vo_pressure_curves"], saved_now["vo_max_flows"]),
                         (variables["vo_pressure_curves"], flows))

    def test_a_stopped_calibration_keeps_the_saved_curve(self):
        printer = self.printer()

        class Stopped(HotEnd):
            def end_block(self):
                super().end_block()
                self.owner.stopping = True
        with self.assertRaisesRegex(printer.command_error, "The measurement was stopped"):
            self.calibrate(printer, hot_end=Stopped)
        status = printer.status("vo_pressure_curve")
        self.assertEqual((status["running"], status["stage"], status["result"]),
                         (False, "", {"filament": PLA, "kind": "advance", "problem": "The measurement was stopped"}))
        self.assertEqual(printer.status("extruder")["target"], 0.)
        self.assertEqual(printer.variables()["vo_pressure_curves"], VARIABLES["vo_pressure_curves"])
        self.settle(printer)
        self.assertEqual(self.in_use(printer), NAMES[PLA])

    def calibrate(self, printer, command="VO_PRESSURE_CURVE_CALIBRATE TEMP=220", hot_end=HotEnd, answer=None):
        module = printer.lookup_object("vo_pressure_curve")
        names = module._refusal.__func__.__globals__
        names.setdefault("ModulesRecording", names["Recording"])
        names["Recording"] = hot_end
        module.load_cell = (None, 0, None)

        def analysis(argv, stdout, **options):
            self.asked = argv, [json.loads(line) for line in Path(argv[-1]).read_text().splitlines()]
            stdout.write(json.dumps(answer) if answer else "")
            return types.SimpleNamespace(poll=lambda: 0)
        module.popen = analysis
        printer.toolhead.moves.clear()
        printer.run(command)
        return module

    def test_a_calibration_at_the_chute_saves_what_the_analysis_answers(self):
        answer = dict({key: saved("")[key] for key in ("highest", "flow", "extra")}, points=[[2., .05]], stored=1.3e-6)
        for printer_id in FIRMWARE:
            with self.subTest(printer_id):
                printer = self.printer(printer_id, variables={"filament_slot0": PLA})
                height = printer.toolhead.get_position()[2]
                module = self.calibrate(printer, answer=answer)
                curve = printer.variables()["vo_pressure_curves"][PLA]
                self.assertEqual((curve["temp"], curve["highest"]), (220, 20.))
                self.assertEqual([curve[key] for key in ("flow", "extra", "points")],
                                 [answer[key] for key in ("flow", "extra", "points")])
                # The program gets every flow's steps, the moves, and the force
                argv, records = self.asked
                self.assertEqual(argv[-3:-1], ["/usr/local/lib/valve-oil/vo-services", "pressure-curve"])
                steps = [record["mark"] for record in records if record.get("mark", {}).get("PHASE") == "steps"]
                self.assertEqual(len({mark["V"] for mark in steps}), 8)
                self.assertTrue(all(set(mark) == {"PHASE", "V", "LEG"} for mark in steps), steps)
                # Each flow's force stays under the limit
                steps = printer.status("vo_pressure_curve")["steps"]
                self.assertTrue(steps and all(early is None and 0. < force < 1. for _, early, force in steps), steps)
                self.assertEqual(self.in_use(printer), NAMES[PLA])
                self.assertFalse(module.running)
                self.assertEqual(printer.status("extruder")["target"], 0.)
                self.assertEqual(printer.status("heater_bed")["target"], 0.)
                # Z never moves, and the filament goes down the chute
                self.assertEqual({round(move.end[2], 3) for move in printer.toolhead.moves}, {height})

    def test_a_calibration_is_refused_or_ends_with_everything_put_back(self):
        printer = self.printer()
        with self.assertRaisesRegex(printer.command_error, "open-valve-oil.7"):
            printer.run("VO_PRESSURE_CURVE_CALIBRATE TEMP=220")

        class Slipping(HotEnd):
            slips_at = 1.
        limits = printer.status("toolhead")["max_accel"]
        with self.assertRaisesRegex(printer.command_error, "slips above 2 mm3/s"):
            self.calibrate(printer, hot_end=Slipping)
        self.assertEqual(printer.status("toolhead")["max_accel"], limits)
        self.assertEqual(printer.status("extruder")["target"], 0.)
        self.assertEqual(printer.variables()["vo_pressure_curves"], VARIABLES["vo_pressure_curves"])
        self.settle(printer)
        self.assertEqual(self.in_use(printer), NAMES[PLA])

    def field(self, name):
        """The module's own Recording after each flow a Q2 measured, with what its load cell read."""
        names = self.printer().lookup_object("vo_pressure_curve")._refusal.__func__.__globals__
        recording = names.get("ModulesRecording", names["Recording"])
        for block in json.loads(FIELD.read_text())[name]:
            read = recording.__new__(recording)
            read.rest, read.began, read.ended = -750000, 100., 100. + block["seconds"]
            # The load cell reads 1250 times a second, and the file has every 25th
            read.level = [(100. + (index * 25 + each) * .0008, read.rest + force)
                          for index, force in enumerate(block["force"]) for each in range(25)]
            yield block, read

    def test_a_force_that_sinks_while_the_extruder_grips_isnt_slipping(self):
        flows = list(self.field("loaded"))
        self.assertGreater(flows[0][1].force(), flows[1][1].force())
        self.assertEqual([read.follows(block["leg"]) for block, read in flows], [True, True])
        self.assertEqual([read.follows(block["leg"]) for block, read in self.field("empty")], [False, False])
        for block, read in self.field("empty"):
            read.level = read.level[::40]
            self.assertTrue(read.follows(block["leg"]), "too few readings to tell")

        class Settling(HotEnd):
            def force(self):
                return super().force() * (2.5 if self.speed < .5 else 1.)
        module = self.calibrate_flows(Settling)
        self.assertEqual(sorted({flow for flow, _, _ in module.steps}), [1., 2., 4., 6., 8., 12., 16., 20.])

    def calibrate_flows(self, hot_end):
        """The module after a measurement whose maths isn't run."""
        printer = self.printer()
        module = printer.lookup_object("vo_pressure_curve")
        curve = saved("")
        module._analyze = lambda path: {key: curve[key] for key in ("highest", "flow", "extra")} | {"points": []}
        return self.calibrate(printer, hot_end=hot_end)

    def test_a_measurement_that_fails_says_what_to_check(self):
        class Limited(HotEnd):
            """Presses past the force limit above `most` mm3/s."""
            most = 2.5

            def begin_block(self):
                super().begin_block()
                self.over = self.speed * 2.4053 > self.most

        class Unfelt(HotEnd):
            def pressure(self, speed):
                return 400. / speed

            def follows(self, leg):
                return False
        curve, flow = "VO_PRESSURE_CURVE_CALIBRATE", "VO_MAX_FLOW_CALIBRATE"
        blocked = "The nozzle may be partly blocked or colder than it reads"
        for command, hot_end, reasons in (
                (curve, Limited, ("presses too hard above 2 mm3/s", blocked)),
                (flow, Limited, ("presses too hard at 4 mm3/s", blocked)),
                (flow, type("Melted", (HotEnd,), {"melts_to": 2.}), ("didn't flow steadily at 4 mm3/s", blocked)),
                *((each, Unfelt, ("felt the wipe but no filament", "Check that it's loaded")) for each in (curve, flow)),
                *((each, type("Dead", (Unfelt,), {"felt": False}), ("felt neither", "then the load cell"))
                  for each in (curve, flow))):
            with self.subTest(command, hot_end=hot_end.__name__):
                printer = self.printer()
                with self.assertRaises(printer.command_error) as raised:
                    self.calibrate(printer, f"{command} TEMP=220", hot_end)
                for reason in reasons:
                    self.assertIn(reason, str(raised.exception))
                self.assertEqual(printer.status("vo_pressure_curve")["result"]["problem"], str(raised.exception))
                self.assertEqual(printer.status("extruder")["target"], 0.)
                self.assertEqual(printer.variables()["vo_pressure_curves"], VARIABLES["vo_pressure_curves"])

    def test_a_curve_the_analysis_refuses_or_cant_work_out_keeps_the_saved_one(self):
        for answer, reason in (({"error": "the force rose too fast with the flow"}, "rose too fast with the flow"),
                               (None, "couldn't be worked out")):
            with self.subTest(reason):
                printer = self.printer()
                with self.assertRaisesRegex(printer.command_error, reason):
                    self.calibrate(printer, answer=answer)
                self.assertEqual(printer.status("extruder")["target"], 0.)
                self.assertEqual(printer.variables()["vo_pressure_curves"], VARIABLES["vo_pressure_curves"])

    def test_nothing_at_the_toolhead_is_refused_after_a_box_unload(self):
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer_id):
                printer = self.printer(printer_id, variables=dict(VARIABLES, filament_slot16=PLA))
                self.assertEqual(printer.status("vo_pressure_curve")["filament"]["id"], PLA)
                printer.command("UNLOAD_FILAMENT_CONTROL SLOT=0")
                self.assertEqual(printer.variables()["last_load_slot"], "slot16")
                self.assertIsNone(printer.status("vo_pressure_curve")["filament"])
                for command in ("VO_PRESSURE_CURVE_CALIBRATE", "VO_MAX_FLOW_CALIBRATE"):
                    with self.assertRaisesRegex(printer.command_error, "Load the filament first"):
                        self.calibrate(printer, f"{command} TEMP=220")
                    self.assertEqual((printer.toolhead.moves, printer.status("extruder")["target"]), ([], 0.))

    def test_the_max_flow_is_the_last_one_whose_force_levels_off(self):
        for printer_id in FIRMWARE:
            with self.subTest(printer_id):
                printer = self.printer(printer_id)
                height = printer.toolhead.get_position()[2]

                class Melting(HotEnd):
                    melts_to = 22.
                self.calibrate(printer, "VO_MAX_FLOW_CALIBRATE TEMP=220", Melting)
                saved = printer.variables()["vo_max_flows"][PLA]
                self.assertEqual((saved["name"], saved["temp"], saved["flow"], saved["least"]), (NAMES[PLA], 220, 22, False))
                # Each flow's force once, up to the one that didn't level off
                self.assertEqual([flow for flow, _, _ in saved["steps"]], list(range(saved["steps"][0][0], 25, 2)))
                self.assertGreater(saved["steps"][-1][2], 1.3 * saved["steps"][-1][1])
                self.assertEqual(printer.variables()["vo_pressure_curves"], VARIABLES["vo_pressure_curves"])
                self.assertEqual(printer.status("vo_pressure_curve")["flows"][0]["id"], PLA)
                self.assertEqual(printer.status("extruder")["target"], 0.)
                self.assertEqual({round(move.end[2], 3) for move in printer.toolhead.moves}, {height})
                self.settle(printer)
                self.assertEqual(self.in_use(printer), NAMES[PLA])
                # It isn't held to an earlier result while it measures, and prints are to the new one
                extruder, held = printer.lookup_object("extruder"), []
                self.assertEqual(extruder.max_flow, 22.)

                class Watching(Melting):
                    def begin_block(self):
                        super().begin_block()
                        held.append(extruder.max_flow)
                self.calibrate(printer, "VO_MAX_FLOW_CALIBRATE TEMP=220", Watching)
                self.assertEqual((set(held), extruder.max_flow), ({0.}, 22.))
                printer.command(f"VO_PRESSURE_CURVE_REMOVE FILAMENT={PLA}")
                self.assertEqual((printer.variables()["vo_max_flows"], extruder.max_flow), ({}, 0.))

    def test_the_max_flow_stays_within_the_force_limit(self):
        module = self.calibrate(self.printer(), "VO_MAX_FLOW_CALIBRATE TEMP=220", type("Stiff", (HotEnd,), {"FORCE": 200000.}))
        flow = module.flows()[PLA]["flow"]
        self.assertTrue(module.flows()[PLA]["least"], "the hotend still kept up")
        self.assertLessEqual(200000. * (flow / 2.4053) ** HotEnd.POWER, 550000)
        self.assertGreaterEqual(flow, 8)

    def test_a_slipping_extruder_ends_the_max_flow_test(self):
        module = self.calibrate(self.printer(), "VO_MAX_FLOW_CALIBRATE TEMP=220",
                                type("Slipping", (HotEnd,), {"slips_at": 15. / 2.4053}))
        self.assertEqual((module.flows()[PLA]["flow"], module.flows()[PLA]["least"]), (14, False))


if __name__ == "__main__":
    unittest.main()
