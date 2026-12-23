from __future__ import annotations

import logging
import threading
import types
import unittest

from installer.tests.klipper_fakes import CommandError, load_extra

cold_cut = load_extra("cold_cut")
box_flow_recovery = load_extra("box_flow_recovery")
box_motion_load = load_extra("box_motion_load")

MIN_EXTRUDE_TEMP = 135.


class Params:
    """Klipper's GCodeCommand for a command line."""

    def __init__(self, line):
        self.line = line
        self.params = dict(arg.split("=", 1) for arg in line.split()[1:] if "=" in arg)

    def get(self, name, default=None):
        return self.params.get(name, default)

    def get_float(self, name, default=None, above=None):
        if name not in self.params:
            if default is None:
                raise CommandError("Error on '%s': missing %s" % (self.line, name))
            return default
        value = float(self.params[name])
        if above is not None and value <= above:
            raise CommandError("Error on '%s': %s must be above %s" % (self.line, name, above))
        return value


class Heater:
    """QIDI's heater: can_extrude follows every temperature reading."""

    def __init__(self, temp):
        self.lock = threading.Lock()
        self.min_extrude_temp = MIN_EXTRUDE_TEMP
        self.smoothed_temp = temp
        self.can_extrude = temp >= MIN_EXTRUDE_TEMP

    def temperature_callback(self):
        with self.lock:
            self.can_extrude = self.smoothed_temp >= self.min_extrude_temp


class Extruder:
    """QIDI's extruder check, which refuses retracts too."""

    def __init__(self, heater):
        self.heater = heater

    def get_heater(self):
        return self.heater

    def check_move(self, move):
        if not self.heater.can_extrude:
            raise CommandError("Extrude below minimum temp")


class Printer:
    def __init__(self, temp, print_state="standby", task=None, cut_error=None):
        self.heater = Heater(temp)
        self.extruder = Extruder(self.heater)
        self.command_error = CommandError
        self.scripts = []
        self.moves = []
        self.handlers = {}
        self.cut_error = cut_error
        self.shutdown = False
        # Events sent, with the queued moves' end when each was sent.
        self.events = []
        self.last_move_time = 0.
        printer = self
        toolhead = types.SimpleNamespace(
            get_extruder=lambda: self.extruder,
            get_status=lambda e: {"max_accel": 20000.},
            get_position=lambda: [0., 0., 0., sum(self.moves)],
            get_last_move_time=lambda: self.last_move_time,
        )
        statuses = {
            "toolhead": toolhead,
            "print_stats": types.SimpleNamespace(get_status=lambda e: {"state": print_state}),
            "vo_box_motion": types.SimpleNamespace(
                get_status=lambda e: {"task": task or {"flow_id": None, "current_queue": [],
                                                       "current_step": None, "is_paused": False}}),
        }

        class GCode:
            def register_command(self, name, handler, desc=None):
                printer.handlers[name] = handler

            def run_script_from_command(self, script):
                printer.scripts.append(script)
                command = script.split()[0]
                if command in printer.handlers:
                    printer.handlers[command](Params(script))
                elif script == cold_cut.CUT_MACRO:
                    self.run_script_from_command("_VO_CUTTER_STRIKE EXIT_X=15 EXIT_F=8000")
                elif script == cold_cut.STRIKE_MACRO:
                    printer.heater.temperature_callback()
                    printer.move(-4.)
                    if printer.cut_error:
                        raise CommandError(printer.cut_error)

        self.objects = dict(statuses, gcode=GCode())

    def move(self, e):
        self.extruder.check_move(types.SimpleNamespace(axes_d=[0., 0., 0., e]))
        self.moves.append(e)
        self.last_move_time += 1.

    def send_event(self, event, *params):
        self.events.append((event,) + params)

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def get_reactor(self):
        return types.SimpleNamespace(monotonic=lambda: 0., pause=lambda waketime: waketime, NEVER=9e15,
                                     register_timer=lambda callback, waketime=9e15: callback,
                                     update_timer=lambda timer, waketime: None)

    def is_shutdown(self):
        return self.shutdown


class GCmd:
    def __init__(self):
        self.messages = []

    def error(self, message):
        return CommandError(message)

    def respond_info(self, message):
        self.messages.append(message)


def make(printer):
    config = types.SimpleNamespace(get_printer=lambda: printer)
    return cold_cut.ColdCut(config)


class ColdRetractsTest(unittest.TestCase):
    """Only retracts get past the cold-extrusion check, and only while held."""

    def test_cold_nozzle_retracts_but_does_not_extrude_while_held(self) -> None:
        printer = Printer(25.)
        module = make(printer)
        with self.assertRaises(CommandError):
            printer.move(-4.)
        with module.cold_retracts():
            printer.heater.temperature_callback()
            printer.move(-4.)
            printer.move(-120.)
            with self.assertRaises(CommandError):
                printer.move(5.)
        with self.assertRaises(CommandError):
            printer.move(-4.)
        printer.heater.temperature_callback()
        self.assertEqual(printer.moves, [-4., -120.])
        self.assertEqual(printer.heater.min_extrude_temp, MIN_EXTRUDE_TEMP)
        self.assertFalse(printer.heater.can_extrude)
        self.assertNotIn("check_move", vars(printer.extruder))

    def test_hot_nozzle_still_extrudes_while_held(self) -> None:
        printer = Printer(200.)
        with make(printer).cold_retracts():
            printer.move(5.)
        printer.move(5.)
        self.assertEqual(printer.moves, [5., 5.])
        self.assertTrue(printer.heater.can_extrude)

    def test_error_inside_restores_the_check(self) -> None:
        printer = Printer(25.)
        with self.assertRaises(RuntimeError):
            with make(printer).cold_retracts():
                raise RuntimeError("step failed")
        with self.assertRaises(CommandError):
            printer.move(-4.)


class CutterStrikeTest(unittest.TestCase):
    """Every cut presses the cutter through _VO_CUTTER_STRIKE, which pulls
    back at any nozzle temperature and always leaves the cutter."""

    LEAVE = "G1 X15.000 F8000.000"

    def strike(self, printer):
        make(printer)
        printer.handlers["_VO_CUTTER_STRIKE"](Params("_VO_CUTTER_STRIKE EXIT_X=15 EXIT_F=8000"))

    def test_cold_cut_by_hand_or_while_paused_pulls_back_and_leaves(self) -> None:
        for state in ("standby", "paused", "printing"):
            with self.subTest(state=state):
                printer = Printer(25., print_state=state)
                self.strike(printer)
                self.assertEqual(printer.moves, [-4.])
                self.assertEqual(printer.scripts[-1], self.LEAVE)
                with self.assertRaises(CommandError):
                    printer.move(-4.)

    def test_failed_strike_still_leaves_the_cutter(self) -> None:
        printer = Printer(25., cut_error="Move out of range")
        with self.assertRaisesRegex(CommandError, "Move out of range"):
            self.strike(printer)
        self.assertEqual(printer.scripts[-1], self.LEAVE)
        with self.assertRaises(CommandError):
            printer.move(-4.)

    def test_strike_is_announced_to_the_step_loss_monitor(self) -> None:
        # The end event carries the print time the strike's last queued move
        # ends, the pull-back here, so the monitor waits for the strike to
        # happen, not only to be queued; also after a failed strike.
        for cut_error in (None, "Move out of range"):
            with self.subTest(cut_error=cut_error):
                printer = Printer(25., cut_error=cut_error)
                try:
                    self.strike(printer)
                except CommandError:
                    pass
                self.assertEqual(printer.events, [(cold_cut.STRIKE_BEGIN_EVENT,),
                                                  (cold_cut.STRIKE_END_EVENT, 1.)])

    def test_no_move_after_a_shutdown(self) -> None:
        printer = Printer(25., cut_error="MCU shutdown")
        printer.shutdown = True
        with self.assertRaises(CommandError):
            self.strike(printer)
        self.assertNotIn(self.LEAVE, printer.scripts)
        self.assertEqual(printer.events[-1], (cold_cut.STRIKE_END_EVENT, None))


class ColdCutCommandTest(unittest.TestCase):
    def run_cut(self, printer):
        make(printer)
        gcmd = GCmd()
        printer.handlers["VO_CUT_FILAMENT"](gcmd)
        return gcmd

    def test_cuts_cold_after_homing_and_restores_state(self) -> None:
        printer = Printer(25.)
        gcmd = self.run_cut(printer)
        self.assertEqual(printer.scripts[:3], [
            "SAVE_GCODE_STATE NAME=vo_cut_filament",
            "G28 O X Y",
            "_VO_CUT_FILAMENT_MOTION",
        ])
        self.assertEqual(printer.scripts[-2:], [
            "G1 X15.000 F8000.000",
            "SET_VELOCITY_LIMIT ACCEL=20000.000\nRESTORE_GCODE_STATE NAME=vo_cut_filament",
        ])
        self.assertEqual(printer.moves, [-4.])
        self.assertEqual(gcmd.messages, ["Filament cut."])
        with self.assertRaises(CommandError):
            printer.move(-4.)

    def test_failed_cut_still_restores_state_and_the_check(self) -> None:
        printer = Printer(25., cut_error="Move out of range")
        with self.assertRaises(CommandError):
            self.run_cut(printer)
        self.assertEqual(printer.scripts[-1],
                         "SET_VELOCITY_LIMIT ACCEL=20000.000\nRESTORE_GCODE_STATE NAME=vo_cut_filament")
        with self.assertRaises(CommandError):
            printer.move(-4.)

    def test_refused_during_a_print_or_box_flow(self) -> None:
        for kwargs in ({"print_state": "printing"}, {"print_state": "paused"},
                       {"task": {"flow_id": 3, "current_queue": ["BOX_UNLOAD"],
                                 "current_step": "BOX_UNLOAD", "is_paused": False}},
                       {"task": {"flow_id": 1, "current_queue": [],
                                 "current_step": "BOX_LOAD", "is_paused": True}}):
            with self.subTest(**kwargs):
                printer = Printer(25., **kwargs)
                with self.assertRaises(CommandError):
                    self.run_cut(printer)
                self.assertEqual((printer.scripts, printer.moves), ([], []))



def recovery(printer):
    printer.register_event_handler = lambda event, handler: None
    return box_flow_recovery.BoxFlowRecovery(types.SimpleNamespace(get_printer=lambda: printer))


class ColdRequestTest(unittest.TestCase):
    """COLD=1 refused while a print runs. Kept here because the G-code flow harness can't send a console command while
    QIDI's print loop runs: the loop is one timer there, and its timers aren't greenlets. The paused case and the cold
    flows themselves are gcode_flow/test_box_flows.py's."""

    def test_cold_refused_while_a_print_runs(self) -> None:
        """COLD=1 skips the flow's heating and lets cold pull-backs through; a running print's filament and
        temperature aren't the operator's to change that way."""
        printer = Printer(25., print_state="printing")
        printer.objects["vo_cold_cut"] = make(printer)
        gcmd = types.SimpleNamespace(get_int=lambda name, default=None, **limits: {"COLD": 1}.get(name, default),
                                     error=CommandError)
        with self.assertRaises(CommandError):
            recovery(printer).cold_request("UNLOAD", gcmd)


class ToolheadUnloadTest(unittest.TestCase):
    """Filament caught at the toolhead stops a Box unload 20 mm past its pull-back, instead of grinding it. The
    caught-filament flows themselves are gcode_flow's."""

    def setUp(self) -> None:
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def setup(self, clears_after, objects=None):
        """A printer whose toolhead sensor clears once the extruder has pulled CLEARS_AFTER mm, None for never."""
        printer = Printer(260.)
        self.start = 0

        class Sensor:
            @property
            def filament_present(sensor):
                pulled = -sum(printer.moves[self.start:])
                return int(clears_after is None or pulled < clears_after)

        def run(script):
            for line in script.split("\n"):
                if line.startswith("G1 E"):
                    printer.move(float(line[4:].split()[0]))
        printer.objects["gcode"].run_script_from_command = run
        printer.objects[box_flow_recovery.TOOLHEAD_SENSOR] = types.SimpleNamespace(runout_helper=Sensor())
        printer.objects["box_extras"] = types.SimpleNamespace(b_endstop_state=0)
        printer.objects.update(objects or {})
        return printer, recovery(printer)

    def unload(self, module, stepper=None):
        """vo_box_motion_load's extruder pulls of slot2, with a 55 mm extruder retract."""
        self.start = len(module.printer.moves)
        flows = types.SimpleNamespace(printer=module.printer, engine=types.SimpleNamespace(
            toolhead_filament=lambda: bool(module._toolhead_filament())))
        with module.unload_watch("slot2", types.SimpleNamespace(stepper=stepper)) as watch:
            box_motion_load.LoadFlows._pulls(flows, watch, {"unload_extruder_length": 55.})

    def test_filament_that_clears_within_two_pulls_unloads(self) -> None:
        for clears_after, pulls in ((40., []), (95., [-10.]), (105., [-10., -10.])):
            with self.subTest(clears_after=clears_after):
                printer, module = self.setup(clears_after)
                self.unload(module)
                self.assertEqual(printer.moves, [-30., -55.] + pulls)

    def test_filament_that_never_clears_stops_20_mm_past_the_pull_back(self) -> None:
        printer, module = self.setup(None)
        with self.assertRaisesRegex(CommandError, "Something is holding the filament"):
            self.unload(module)
        self.assertEqual(printer.moves, [-30., -55., -10., -10.])

    def test_pulls_klipper_did_not_move_say_so(self) -> None:
        printer, module = self.setup(40.)
        printer.move = lambda e: None
        with self.assertRaises(CommandError) as caught:
            self.unload(module)
        message = str(caught.exception)
        self.assertIn("didn't move the extruder for the 105 mm", message)
        self.assertNotIn("Something is holding", message)

    def test_unload_log_counts_the_box_feeds_before_and_during_it(self) -> None:
        logging.disable(logging.NOTSET)
        # vo_box_watch counts the feeds each Box starts.
        boxes = {"mcu_box1": types.SimpleNamespace(feeds=0), "mcu_box2": types.SimpleNamespace(feeds=0)}
        feed = types.SimpleNamespace(wants=0)
        printer, module = self.setup(
            40., objects={"vo_box_watch": types.SimpleNamespace(boxes=boxes), "vo_box_motion": types.SimpleNamespace(feed=feed)})
        boxes["mcu_box1"].feeds += 2
        boxes["mcu_box2"].feeds += 1
        move = printer.move

        def pull(e):
            if len(printer.moves) == self.start:
                boxes["mcu_box1"].feeds += 1
                feed.wants = 1
            move(e)
        printer.move = pull
        stepper = types.SimpleNamespace(get_mcu_position=lambda: sum(printer.moves) * 100, get_step_dist=lambda: .01)
        with self.assertLogs(level="INFO") as logs:
            self.unload(module, stepper)
            self.unload(module, stepper)
        first, second = [line for line in logs.output if "1C unload from the toolhead" in line]
        self.assertIn("slot motor moved -85 mm during the pulls", first)
        self.assertIn("Box auto-feed 3 feeds before it since the last unload from the toolhead, 1 during it, "
                      "buffer switch asking for filament", first)
        self.assertIn("Box auto-feed 0 feeds before it since the last unload from the toolhead, 1 during it", second)

    def test_unload_log_has_the_slot_motor_when_the_first_pull_clears_the_toolhead(self) -> None:
        logging.disable(logging.NOTSET)
        printer, module = self.setup(20.)
        stepper = types.SimpleNamespace(get_mcu_position=lambda: sum(printer.moves) * 100, get_step_dist=lambda: .01)
        with self.assertLogs(level="INFO") as logs:
            self.unload(module, stepper)
        self.assertIn("cleared after 30 mm", "".join(logs.output))
        self.assertIn("slot motor moved -30 mm during the pulls", "".join(logs.output))


if __name__ == "__main__":
    unittest.main()
