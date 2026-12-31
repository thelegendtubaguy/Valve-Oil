"""vo_box_motion's print part (vo_box_motion_print): the Box tool change during a print (QIDI's flow 13 with no heat
or wipe), TOOL_CHANGE_START and TOOL_CHANGE_END, print start's Box load, the resume that loads the running tool's slot
before RESUME_PRINT, the purge of a slot that ran out at the chute, and the QIDI commands it makes do nothing.

The load and unload steps here are the tests' own, so what is tested is this part: which steps run with what, what
G-code it sends, and when the print pauses."""
from __future__ import annotations

import contextlib
import types
import unittest
from unittest import mock

from installer.tests.klipper.test_box_motion_engine import start, steps
from installer.tests.klipper_fakes import CommandError

SENSOR_OFF = "SET_FILAMENT_SENSOR SENSOR=filament_switch_sensor ENABLE=0"
SENSOR_ON = "SET_FILAMENT_SENSOR SENSOR=filament_switch_sensor ENABLE=1"


class Cmd:
    """A G-code command with PARAMS, as the handlers read it."""

    def __init__(self, responses, **params):
        self.params = {name: str(value) for name, value in params.items()}
        self.responses = responses

    def get(self, name, default=None):
        return self.params.get(name, default)

    def get_command_parameters(self):
        return dict(self.params)

    def get_int(self, name, default=None, minval=None, maxval=None):
        if name not in self.params:
            return default
        value = int(self.params[name])
        if (minval is not None and value < minval) or (maxval is not None and value > maxval):
            raise CommandError("%s out of range" % name)
        return value

    def get_float(self, name, default=None):
        return float(self.params[name]) if name in self.params else default

    def respond_info(self, message):
        self.responses.append(message)

    def error(self, message):
        return CommandError(message)


class Feed:
    def __init__(self, unusable=()):
        self.stuck = None
        self.arms, self.stops, self.unusable = [], [], set(unusable)
        # (device, slot), as BoxFeed.armed.
        self.armed = None

    def usable(self, slot):
        return slot not in self.unusable

    def refusal(self, slot):
        return "its Box isn't on the Valve Oil Box firmware" if slot in self.unusable else None

    def arm(self, slot):
        self.arms.append(slot)
        self.armed = (None, slot)
        return True

    def stop(self, slot):
        self.stops.append(slot)
        self.armed = None


class GCodeMove:
    """Klipper's gcode_move as a move transform sees it."""

    def __init__(self):
        self.move_transform = types.SimpleNamespace(get_position=lambda: [1., 2., 3., 4.])
        self.resets = 0

    def set_move_transform(self, transform, force=False):
        old, self.move_transform = self.move_transform, transform
        return old

    def reset_last_position(self):
        self.resets += 1


class PrintFlowsTest(unittest.TestCase):
    def setUp(self):
        self.printer, self.box = start(state="printing")
        printer = self.printer
        self.variables = printer.objects["save_variables"].allVariables = {
            "enable_box": 1, "last_load_slot": "slot0", "extrude_state": 0, "auto_reload_detect": 1,
            "value_t0": "slot0", "value_t1": "slot2", "value_t2": "slot0", "value_t3": "slot12"}
        self.helper = printer.sensor.runout_helper
        self.helper.filament_present = True
        printer.objects["box_extras"] = self.extras = types.SimpleNamespace(b_endstop_state=0)
        printer.objects["gcode_move"] = self.gcode_move = GCodeMove()
        self.box.feed = self.feed = Feed()
        self.ran = []
        steps(self.box.engine, BOX_UNLOAD=self.unload, BOX_LOAD=self.load)
        self.unload_result = self.load_result = True

    # The steps vo_box_motion_load gives the engine, as far as this part sees them.
    def unload(self, flow):
        self.ran.append(("BOX_UNLOAD", flow.unloading_slot, flow.temperature))
        if self.unload_result is True:
            self.helper.filament_present = False
            self.extras.b_endstop_state = 1
        return self.result(self.unload_result)

    def load(self, flow):
        self.ran.append(("BOX_LOAD", flow.slot, flow.temperature))
        if self.load_result is True:
            self.helper.filament_present = True
            self.extras.b_endstop_state = 0
            self.box.engine.save("last_load_slot", "slot%d" % flow.slot)
        return self.result(self.load_result)

    def result(self, value):
        if isinstance(value, Exception):
            raise value
        return value

    def send(self, name, **params):
        self.printer.gcode.commands[name](Cmd(self.printer.gcode.responses, **params))

    @property
    def scripts(self):
        return self.printer.gcode.scripts

    @property
    def saved(self):
        return self.printer.objects["save_variables"].allVariables

    def from_file(self):
        self.printer.objects["virtual_sdcard"] = types.SimpleNamespace(is_cmd_from_sd=lambda: True)


class ToolChangeTests(PrintFlowsTest):
    def test_outside_a_print_nothing_moves_and_it_says_how_to_load(self):
        self.printer.objects["print_stats"].state = "standby"
        self.send("T_MANAGER", T=1)
        self.assertEqual((self.ran, self.scripts, self.saved["extrude_state"]), ([], [], 0))
        self.assertIn("T1 not run: a Box tool change runs only during a print. To load a slot, use Load on the QIDI "
                      "Box card or LOAD_FILAMENT_CONTROL SLOT=<n>.", self.printer.gcode.responses)

    def test_to_another_slot_it_cuts_unloads_and_loads_with_no_heat_or_wipe(self):
        self.send("T_MANAGER", T=1)
        self.assertEqual(self.ran, [("BOX_UNLOAD", 0, None), ("BOX_LOAD", 2, None)])
        self.assertEqual(self.scripts, [SENSOR_OFF, "CUT_FILAMENT_1\nM400", "MOVE_TO_TRASH", SENSOR_ON])
        self.assertEqual(self.printer.heaters.targets, [])
        self.assertEqual((self.saved["extrude_state"], self.saved["last_load_slot"]), (1, "slot2"))
        self.assertEqual(self.feed.arms, [2])
        self.assertIsNone(self.box.engine.flow)

    def test_to_a_tool_on_the_loaded_slot_nothing_moves_and_the_feed_stays(self):
        self.send("T_MANAGER", T=2)
        self.assertEqual((self.ran, self.scripts), ([], []))
        self.assertEqual(self.saved["extrude_state"], 2)
        self.assertEqual(self.feed.arms, [0])

    def test_the_loaded_slots_tool_after_another_slot_moves_nothing_with_filament_there(self):
        self.saved["extrude_state"] = 1
        self.send("T_MANAGER", T=0)
        self.assertEqual((self.ran, self.scripts), ([], []))
        self.assertEqual(self.feed.arms, [0])

    def test_the_operators_tool_on_no_box_is_refused_and_the_tool_kept(self):
        with self.assertRaisesRegex(CommandError, "T3 not run: it uses 4A, which is on no connected QIDI Box"):
            self.send("T_MANAGER", T=3)
        self.assertEqual((self.ran, self.scripts, self.saved["extrude_state"]), ([], [], 0))

    def test_the_operators_tool_on_a_box_left_out_is_refused(self):
        self.box.feed = Feed(unusable={2})
        with self.assertRaisesRegex(CommandError, "1C, which can't load since its Box isn't on the Valve Oil"):
            self.send("T_MANAGER", T=1)
        self.assertEqual(self.ran, [])

    def test_the_print_files_tool_on_no_box_asks_for_a_slot_and_pauses(self):
        self.from_file()
        self.send("T_MANAGER", T=3)
        self.assertEqual((self.ran, self.scripts),
                         ([], ["_VO_MOVE_TO_TRASH_MOTION", "_VO_ASK_TOOL_SLOT", "PAUSE"]))
        self.assertEqual(self.saved["extrude_state"], 3)

    def test_a_change_with_no_slot_recorded_as_loaded_pauses(self):
        self.from_file()
        self.saved["last_load_slot"] = "slot16"
        self.send("T_MANAGER", T=1)
        self.assertEqual((self.ran, self.scripts), ([], ["PAUSE"]))
        self.assertTrue(any("QDE_004_027" in line for line in self.printer.gcode.responses))

    def test_a_failed_step_pauses_the_print_with_the_flow_paused_on_it(self):
        self.from_file()
        self.load_result = False
        self.send("T_MANAGER", T=1)
        self.assertEqual(self.scripts[-2:], [SENSOR_ON, "PAUSE"])
        task = self.box.get_status()["task"]
        self.assertEqual((task["flow_id"], task["current_step"], task["is_paused"]), (13, "BOX_LOAD", True))
        self.assertIn("T1 stopped at BOX_LOAD: Step BOX_LOAD failed. The print is paused, and RESUME tries the "
                      "tool change again.", self.printer.gcode.responses)
        self.assertEqual(self.feed.arms, [])

    def test_a_step_that_raises_pauses_the_print_too(self):
        self.from_file()
        self.unload_result = CommandError("Slot 1A didn't reach the hub.")
        self.send("T_MANAGER", T=1)
        self.assertEqual(self.scripts[-2:], [SENSOR_ON, "PAUSE"])
        self.assertIn("!! T1 stopped at BOX_UNLOAD: Slot 1A didn't reach the hub. The print is paused, and RESUME "
                      "tries the tool change again.", self.printer.gcode.responses)
        self.assertTrue(self.box.get_status()["task"]["is_paused"])

    def test_after_a_shutdown_the_error_goes_on(self):
        def shut_down(flow):
            self.printer.shut_down = True
            raise CommandError("Klipper shut down")
        steps(self.box.engine, BOX_UNLOAD=shut_down)
        with self.assertRaisesRegex(CommandError, "Klipper shut down"):
            self.send("T_MANAGER", T=1)
        self.assertNotIn("PAUSE", self.scripts)
        self.assertNotIn(SENSOR_ON, self.scripts)

    def test_a_print_cancelled_during_the_change_isnt_paused_and_leaves_no_flow(self):
        def cancelled(flow):
            self.printer.objects["print_stats"].state = "cancelled"
            return False
        steps(self.box.engine, BOX_UNLOAD=cancelled)
        self.send("T_MANAGER", T=1)
        self.assertNotIn("PAUSE", self.scripts)
        self.assertIsNone(self.box.engine.flow)

    def test_the_loaded_slots_feed_stops_before_the_cut(self):
        # A tangle the Box found until then is the loaded slot's.
        stopped_at = []
        stop = self.feed.stop
        self.feed.stop = lambda slot: (stopped_at.append((self.saved["extrude_state"], list(self.scripts))), stop(slot))
        self.feed.armed = (None, 0)
        self.send("T_MANAGER", T=1)
        self.assertEqual(self.feed.stops, [0])
        self.assertEqual(stopped_at, [(1, ["SET_FILAMENT_SENSOR SENSOR=filament_switch_sensor ENABLE=0"])])
        self.assertEqual(self.feed.armed, (None, 2))
        # Another tool on the slot loaded keeps its feed.
        self.saved["value_t2"] = "slot2"
        self.send("T_MANAGER", T=2)
        self.assertEqual(self.feed.stops, [0])

    def test_a_slot_loaded_as_its_print_is_cancelled_is_fed(self):
        def cancelled(flow):
            self.printer.objects["print_stats"].state = "cancelled"
            return self.load(flow)
        steps(self.box.engine, BOX_LOAD=cancelled)
        self.send("T_MANAGER", T=1)
        self.assertEqual(self.feed.arms, [2])

    def test_a_flow_still_waiting_ends_as_a_print_starts(self):
        # The external spool's load asks for its filament again until it's there, and would extrude over the print.
        for flow_id, step in ((6, "EXT_BITE"), (4, "BOX_EJECT")):
            with self.subTest(step=step):
                steps(self.box.engine, EXT_HEAT=lambda flow: True, **{step: lambda flow: False})
                self.box.engine.run(flow_id, 0)
                self.assertTrue(self.box.engine.flow.paused)
                # Klipper resets print_stats first. Choosing a file (M23) starts no print that would set the heat.
                self.printer.objects["print_stats"].state = "standby"
                self.printer.heaters.targets.clear()
                self.printer.send_event("virtual_sdcard:reset_file")
                self.assertIsNone(self.box.engine.flow)
                self.assertEqual(self.printer.heaters.targets, [("extruder-heater", 0.)])

    def test_a_failed_change_ends_with_its_print(self):
        self.load_result = False
        self.send("T_MANAGER", T=1)
        self.assertTrue(self.box.engine.flow.paused)
        self.printer.send_event("virtual_sdcard:reset_file")
        self.assertIsNone(self.box.engine.flow)

    def test_with_the_box_off_nothing_moves(self):
        self.saved["enable_box"] = 0
        self.send("T_MANAGER", T=1)
        self.assertEqual((self.ran, self.scripts, self.saved["extrude_state"]), ([], [], 0))

    def test_filament_at_the_hub_with_no_slot_recorded_is_refused(self):
        self.from_file()
        self.saved["last_load_slot"] = "slot16"
        self.helper.filament_present = False
        self.send("BOX_PRINT_START", EXTRUDER=1, HOTENDTEMP=220)
        self.assertIn("QDE_004_021", "\n".join(self.printer.gcode.responses))
        self.assertEqual(self.ran, [])
        self.assertEqual(self.scripts[-1], "PAUSE")


class SameSlotChangeTests(PrintFlowsTest):
    def test_a_change_between_two_tools_on_one_slot_drops_its_moves_until_its_end(self):
        before = self.gcode_move.move_transform
        self.send("TOOL_CHANGE_START", F=0, T=2)
        self.assertTrue(self.box.get_status()["tool_change"])
        self.assertEqual(self.scripts, ["MOVE_TO_TRASH"])
        transform = self.gcode_move.move_transform
        self.assertIsNot(transform, before)
        transform.move([5., 5., 5., 5.], 100.)
        self.assertEqual(transform.get_position(), [1., 2., 3., 4.])
        self.send("T_MANAGER", T=2)
        self.assertEqual(self.ran, [])
        self.send("TOOL_CHANGE_END")
        self.assertIs(self.gcode_move.move_transform, before)
        self.assertEqual(self.gcode_move.resets, 1)
        self.assertFalse(self.box.get_status()["tool_change"])

    def test_a_change_left_without_its_end_ends_at_the_next_print_start_or_cancel(self):
        before = self.gcode_move.move_transform
        self.send("TOOL_CHANGE_START", F=0, T=2)
        self.printer.send_event("virtual_sdcard:reset_file")
        self.assertIs(self.gcode_move.move_transform, before)
        self.assertFalse(self.box.get_status()["tool_change"])

    def test_the_end_takes_the_change_out_from_under_a_later_transform(self):
        before = self.gcode_move.move_transform
        self.send("TOOL_CHANGE_START", F=0, T=2)
        later = types.SimpleNamespace(next_transform=self.gcode_move.move_transform)
        self.gcode_move.move_transform = later
        self.send("TOOL_CHANGE_END")
        self.assertIs(self.gcode_move.move_transform, later)
        self.assertIs(later.next_transform, before)

    def test_a_change_to_another_slot_only_marks_the_change(self):
        before = self.gcode_move.move_transform
        self.send("TOOL_CHANGE_START", F=0, T=1)
        self.assertTrue(self.box.get_status()["tool_change"])
        self.assertIs(self.gcode_move.move_transform, before)
        self.assertEqual(self.scripts, [])
        self.send("CLEAR_TOOLCHANGE_STATE")
        self.assertFalse(self.box.get_status()["tool_change"])

    def test_outside_a_print_nothing_is_marked(self):
        self.printer.objects["print_stats"].state = "standby"
        self.send("TOOL_CHANGE_START", F=0, T=2)
        self.assertFalse(self.box.get_status()["tool_change"])


class PrintStartTests(PrintFlowsTest):
    def test_print_start_heats_and_loads_the_tools_slot(self):
        self.send("BOX_PRINT_START", EXTRUDER=1, HOTENDTEMP=230)
        self.assertEqual(self.scripts[0], "MOVE_TO_TRASH\nM109 S230")
        self.assertEqual(self.ran, [("BOX_UNLOAD", 0, 230.), ("BOX_LOAD", 2, 230.)])
        self.assertEqual((self.saved["extrude_state"], self.saved["last_load_slot"]), (1, "slot2"))
        self.assertNotIn("PAUSE", self.scripts)

    def test_print_start_on_the_loaded_slot_moves_no_filament(self):
        self.send("BOX_PRINT_START", EXTRUDER=0, HOTENDTEMP=230)
        self.assertEqual(self.ran, [])
        self.assertEqual(self.feed.arms, [0])

    def test_a_failed_load_pauses(self):
        self.load_result = False
        self.send("BOX_PRINT_START", EXTRUDER=1, HOTENDTEMP=230)
        self.assertEqual(self.scripts[-1], "PAUSE")

    def test_with_the_box_off_only_the_tool_is_saved(self):
        self.saved["enable_box"] = 0
        self.send("BOX_PRINT_START", EXTRUDER=1, HOTENDTEMP=230)
        self.assertEqual((self.ran, self.scripts, self.saved["extrude_state"]), ([], [], 1))


    def test_print_start_stops_another_slots_feed_before_the_tool_changes(self):
        self.feed.armed = (None, 0)
        self.send("BOX_PRINT_START", EXTRUDER=1, HOTENDTEMP=230)
        self.assertEqual(self.feed.stops, [0])
        self.send("BOX_PRINT_START", EXTRUDER=1, HOTENDTEMP=230)
        self.assertEqual(self.feed.stops, [0])


class ResumeTests(PrintFlowsTest):
    def setUp(self):
        super().setUp()
        self.printer.objects["print_stats"].state = "paused"
        self.printer.objects["gcode_macro RESUME_PRINT"] = types.SimpleNamespace(
            variables={"saved_extruder_temp": 215., "etemp": 0})

    def test_the_loaded_slot_resumes_at_once(self):
        self.send("TRY_RESUME_PRINT")
        self.assertEqual(self.scripts, ["MOVE_TO_TRASH", "RESUME_PRINT"])

    def test_resume_print_1_loads_and_leaves_the_print_paused(self):
        self.printer.objects["pause_resume"] = types.SimpleNamespace(is_paused=True)
        self.saved["extrude_state"] = 1
        self.send("RESUME_PRINT_1", S=240)
        # To the temperature the print paused at, not RESUME_1's 240 C for any filament.
        self.assertEqual(self.scripts[:2], ["MOVE_TO_TRASH", "M109 S215"])
        self.assertEqual(self.ran, [("BOX_UNLOAD", 0, 215.), ("BOX_LOAD", 2, 215.)])
        self.assertNotIn("RESUME_PRINT", self.scripts)

    def test_another_slot_heats_loads_then_resumes(self):
        self.saved["extrude_state"] = 1
        self.send("TRY_RESUME_PRINT")
        self.assertEqual(self.scripts[:2], ["MOVE_TO_TRASH", "M109 S215"])
        self.assertEqual(self.ran, [("BOX_UNLOAD", 0, 215.), ("BOX_LOAD", 2, 215.)])
        self.assertEqual(self.scripts[-1], "RESUME_PRINT")

    def test_a_runout_with_the_toolhead_clear_loads_without_an_unload(self):
        self.helper.filament_present = False
        self.extras.b_endstop_state = 1
        self.send("TRY_RESUME_PRINT")
        self.assertEqual(self.ran, [("BOX_LOAD", 0, 215.)])
        self.assertEqual(self.scripts[-1], "RESUME_PRINT")

    def test_a_print_cancelled_during_the_resume_stays_cancelled(self):
        # QIDI's cancel ends the print without waiting for the command that runs.
        def cancel():
            self.printer.objects["print_stats"].state = "cancelled"

        def cancelled(flow):
            cancel()
            return self.load(flow)

        def at(script):
            run = self.printer.gcode.run_script_from_command
            return mock.patch.object(self.printer.gcode, "run_script_from_command",
                                     lambda line: (run(line), cancel() if line.startswith(script) else None))
        for name, tool, during, ran in (("the load", 1, None, 2), ("the heating", 1, "M109", 0),
                                        ("the move to the chute", 0, "MOVE_TO_TRASH", 0)):
            for result in (True, False) if during is None else (True,):
                with self.subTest(during=name, load=result):
                    self.setUp()
                    self.saved["extrude_state"], self.load_result = tool, result
                    if during is None:
                        steps(self.box.engine, BOX_LOAD=cancelled)
                    with at(during) if during else contextlib.nullcontext():
                        self.send("TRY_RESUME_PRINT")
                    self.assertEqual(len(self.ran), ran)
                    self.assertNotIn("RESUME_PRINT", self.scripts)
                    # Filament the load brought to the toolhead is fed.
                    self.assertEqual(self.feed.arms, [2] if during is None and result else [])
                    self.assertIsNone(self.box.engine.flow)
                    self.assertNotIn("stays paused", "\n".join(self.printer.gcode.responses))

    def test_a_failed_load_stays_paused_and_says_why(self):
        self.saved["extrude_state"] = 1
        self.load_result = False
        self.send("TRY_RESUME_PRINT")
        self.assertNotIn("RESUME_PRINT", self.scripts)
        self.assertIn("The load of 1C stopped at BOX_LOAD: Step BOX_LOAD failed, so the print stays paused.",
                      self.printer.gcode.responses)

    def test_a_retry_after_a_failed_tool_change_runs_the_change_again(self):
        self.printer.objects["print_stats"].state = "printing"
        self.from_file()
        self.load_result = False
        self.send("T_MANAGER", T=1)
        self.printer.objects["print_stats"].state = "paused"
        self.load_result = True
        self.send("TRY_RESUME_PRINT")
        self.assertEqual(self.ran[-1], ("BOX_LOAD", 2, 215.))
        self.assertEqual(self.scripts[-1], "RESUME_PRINT")
        self.assertIsNone(self.box.engine.flow)

    def test_a_print_that_starts_on_a_slot_whose_load_stopped_at_the_toolhead_finishes_it(self):
        # A cancelled print's load left 1A at the toolhead sensor, with the extruder not holding it.
        self.box.engine.save_load_started(0)
        self.send("BOX_PRINT_START", EXTRUDER=0, HOTENDTEMP=220)
        self.assertEqual(self.ran, [("BOX_LOAD", 0, 220.)])
        self.assertNotIn("CUT_FILAMENT_1\nM400", self.scripts)

    def test_a_print_that_starts_on_the_loaded_slot_loads_nothing(self):
        self.send("BOX_PRINT_START", EXTRUDER=0, HOTENDTEMP=220)
        self.assertEqual((self.ran, self.feed.arms), ([], [0]))

    def test_a_tool_on_no_box_stays_paused(self):
        self.saved["extrude_state"] = 3
        with self.assertRaisesRegex(CommandError, "The print stays paused: T3 uses 4A"):
            self.send("TRY_RESUME_PRINT")
        self.assertEqual(self.scripts, [])

    def test_with_the_box_off_it_resumes_only_with_filament_at_the_toolhead(self):
        self.saved["enable_box"] = 0
        self.send("TRY_RESUME_PRINT")
        self.helper.filament_present = False
        self.send("TRY_RESUME_PRINT")
        self.assertEqual(self.scripts, ["RESUME_PRINT", "M118 Please load filament"])


class RunoutPurgeTests(PrintFlowsTest):
    """1A ran out: its inlet is clear and its tail is still at the toolhead."""

    def setUp(self):
        super().setUp()
        self.from_file()
        self.box.motion.hardware.slots[0].r_endstop_state = 1
        self.purges = 0
        self.purges_to_clear = 3
        self.moved = []
        scripts = self.printer.gcode.scripts
        gcode = self.printer.gcode

        def run_script_from_command(script):
            scripts.append(script)
            if script.startswith("SAVE_GCODE_STATE NAME=vo_runout_purge\nM83\nG1 E100"):
                self.purges += 1
                if self.purges >= self.purges_to_clear:
                    self.helper.filament_present = False
                    self.extras.b_endstop_state = 1
        gcode.run_script_from_command = run_script_from_command
        self.printer.objects["vo_box_runout_continue"] = types.SimpleNamespace(
            move_tools=lambda ran: self.moved.append(ran) or (1, ""), tool_without_slot=lambda: None)

    def test_a_change_purges_the_rest_at_the_chute_then_loads(self):
        self.send("T_MANAGER", T=1)
        self.assertEqual(self.purges, 3)
        self.assertEqual(self.moved, [0])
        self.assertEqual(self.ran, [("BOX_LOAD", 2, None)])
        purge = [script for script in self.scripts if "vo_runout_purge" in script]
        self.assertEqual([script.count("VO_WIPE_NOZZLE_DROP") for script in purge], [1] * 4)
        self.assertIn("G1 E25 F300", purge[-1])
        self.assertNotIn("PAUSE", self.scripts)

    def test_a_purge_that_never_clears_the_toolhead_pauses(self):
        self.purges_to_clear = 10 ** 6
        self.send("T_MANAGER", T=1)
        self.assertEqual(self.scripts[-1], "PAUSE")
        self.assertTrue(any("QDE_004_017" in line for line in self.printer.gcode.responses))
        self.assertEqual(self.ran, [])
        self.assertEqual(self.purges, 40)
        self.assertEqual(self.moved, [])

    def task(self):
        return self.box.engine.task

    def pause_after_a_purge_that_never_clears(self):
        self.purges_to_clear = 10 ** 6
        self.send("T_MANAGER", T=1)
        self.print_changed("printing", "paused")

    def print_changed(self, old, new):
        self.printer.objects["print_stats"].state = new
        self.printer.send_event("print_stats:printer_stats_changed", old, new)

    def test_the_status_says_why_the_purge_paused_the_print_until_it_goes_on_or_ends(self):
        for new in ("printing", "cancelled", "complete", "error"):
            with self.subTest(new=new):
                self.setUp()
                self.pause_after_a_purge_that_never_clears()
                task = self.task()
                # Nothing is paused for FLOW_RETRY.
                self.assertEqual((task["flow_id"], task["is_paused"]), (None, False))
                self.assertEqual(task["pause_error"]["code"], "QDE_004_017")
                self.assertIn("1A's filament didn't clear the toolhead sensor after 4000 mm",
                              task["pause_error"]["message"])
                self.print_changed("paused", new)
                self.assertIsNone(self.task()["pause_error"])

    def test_a_flow_that_starts_clears_the_pauses_reason(self):
        self.pause_after_a_purge_that_never_clears()
        self.box.engine.run(4, 2, methods={"BOX_EJECT": lambda flow: True})
        self.assertIsNone(self.task()["pause_error"])

    def test_a_resume_after_the_tail_is_pulled_out_moves_the_slots_tools(self):
        self.pause_after_a_purge_that_never_clears()
        self.helper.filament_present = False
        self.extras.b_endstop_state = 1
        self.send("TRY_RESUME_PRINT")
        self.assertEqual(self.purges, 40)
        self.assertEqual(self.moved, [0])
        self.assertEqual(self.ran, [("BOX_LOAD", 2, 250.)])
        self.assertEqual(self.scripts[-1], "RESUME_PRINT")

    def test_a_refilled_slot_keeps_its_tools(self):
        self.pause_after_a_purge_that_never_clears()
        self.helper.filament_present = False
        self.extras.b_endstop_state = 1
        self.box.motion.hardware.slots[0].r_endstop_state = 0
        self.send("TRY_RESUME_PRINT")
        self.assertEqual(self.moved, [])
        self.assertEqual(self.ran, [("BOX_LOAD", 2, 250.)])

    def test_a_new_print_forgets_the_slot_the_purge_didnt_clear(self):
        self.pause_after_a_purge_that_never_clears()
        self.printer.send_event("virtual_sdcard:reset_file")
        self.helper.filament_present = False
        self.extras.b_endstop_state = 1
        self.send("TRY_RESUME_PRINT")
        self.assertEqual(self.moved, [])

    def test_without_auto_reload_detect_it_unloads_as_usual(self):
        self.saved["auto_reload_detect"] = 0
        self.send("T_MANAGER", T=1)
        self.assertEqual(self.purges, 0)
        self.assertEqual(self.ran, [("BOX_UNLOAD", 0, None), ("BOX_LOAD", 2, None)])


class IgnoredCommandsTests(PrintFlowsTest):
    def test_qidis_runout_and_buffer_commands_do_nothing(self):
        self.send("AUTO_RELOAD_FUNC", SLOT="slot0")
        self.send("BUFFER_MONITORING", ENABLE=1)
        self.send("INIT_SYNC_BUFFER_STATE")
        self.send("BOX_SAVE")
        self.assertEqual((self.ran, self.scripts), ([], []))

    def test_stock_runout_gcode_marks_a_box_runout(self):
        self.send("AUTO_RELOAD_FILAMENT")
        self.assertEqual(self.scripts, ["SET_PRINT_SUB_STATUS SUB_STATUS=box_filament_exhausted"])

    def test_the_part_takes_its_commands_from_qidi(self):
        for name in ("T_MANAGER", "TOOL_CHANGE_START", "TOOL_CHANGE_END", "CLEAR_TOOLCHANGE_STATE",
                     "BOX_PRINT_START", "TRY_RESUME_PRINT", "RESUME_PRINT_1", "BOX_SAVE",
                     "AUTO_RELOAD_FUNC", "AUTO_RELOAD_FILAMENT", "BUFFER_MONITORING", "INIT_SYNC_BUFFER_STATE"):
            self.assertIs(self.box.takeover.commands[name][0].__self__, self.box.prints)
            self.assertIn(name, self.printer.gcode.commands)


if __name__ == "__main__":
    unittest.main()
