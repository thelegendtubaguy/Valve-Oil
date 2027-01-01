"""vo_box_motion's flow engine and its takeover of QIDI's Box commands and triggers (designs D1, D2, and D4).

The flows here run steps the tests give the engine, so what is tested is the engine: its published task, a failed or
raising step pausing the flow, FLOW_RETRY, FLOW_STOP with and without a print, Klipper shutting down, the flow choice
against the decision table in each printer's own QIDI module, and which of QIDI's commands and
triggers Valve Oil takes."""
from __future__ import annotations

import contextlib
import itertools
import types
import unittest

from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup
from installer.tests.klipper.test_box_motion import MODULE, GCode, Printer
from installer.tests.klipper_fakes import CommandError

QDE_LOAD = "QDE_004_006"
PRINTERS = (*FIRMWARE, "q2")


# Valve Oil's own, which purge the rest of a slot that ran out.
VALVE_OIL_FLOWS = (14, 15, 16)


class EngineGCode(GCode):
    """Klipper's G-code dispatch as the takeover sees it: unregistering returns the handler a name had."""

    def __init__(self):
        super().__init__()
        self.scripts = []

    def register_command(self, name, handler, desc=None):
        old = self.commands.pop(name, None)
        if handler is not None:
            self.commands[name] = handler
        return old

    def respond_raw(self, message):
        self.responses.append(message)

    def run_script_from_command(self, script):
        self.scripts.append(script)


class Heaters:
    """Klipper's heaters with the nozzle's."""

    def __init__(self):
        self.targets, self.target = [], 240.
        self.nozzle = types.SimpleNamespace(set_temp=self._set_temp)

    def _set_temp(self, temp):
        self.targets.append(temp)
        self.target = temp

    def set_temperature(self, heater, temp, wait=False):
        heater.set_temp(temp)


def start(state="standby", qidi_commands=(), before_ready=None):
    """A printer with vo_box_motion, print_stats in STATE, and QIDI_COMMANDS registered as QIDI's before Klipper is
    ready; BEFORE_READY(box) runs just before it is."""
    printer = Printer({1: 50.})
    gcode = printer.gcode = printer.objects["gcode"] = EngineGCode()
    printer.shut_down = False
    printer.is_shutdown = lambda: printer.shut_down
    printer.qidi = {}
    for name in qidi_commands:
        printer.qidi[name] = []

        def handler(gcmd, name=name):
            printer.qidi[name].append(gcmd)
        gcode.register_command(name, handler)
    printer.objects["print_stats"] = types.SimpleNamespace(state=state)
    printer.objects["heaters"] = heaters = Heaters()
    printer.objects["extruder"].get_heater = lambda: heaters.nozzle
    printer.objects["extruder"].get_status = lambda eventtime: {"target": heaters.target}
    printer.heaters = heaters
    box = MODULE.BoxMotion(printer.config)
    printer.objects["vo_box_motion"] = box
    if before_ready is not None:
        before_ready(box)
    printer.send_event("klippy:ready")
    return printer, box


def steps(engine, **methods):
    for name, method in methods.items():
        engine.step(name, method)


class FlowTests(unittest.TestCase):
    def test_a_flow_runs_its_steps_in_order_and_publishes_each(self):
        printer, box = start()
        seen = []

        def step(flow):
            seen.append((flow.current_step, box.get_status()["task"]))
            return True
        steps(box.engine, BOX_HEAT=step, BOX_LOAD=step, BOX_WIPE=step)
        self.assertTrue(box.engine.run(1, 3, unloading_slot=None))
        self.assertEqual([name for name, _task in seen], ["BOX_HEAT", "BOX_LOAD", "BOX_WIPE"])
        heat = seen[0][1]
        self.assertEqual(heat, {"flow_id": 1, "current_queue": ["BOX_HEAT", "BOX_LOAD", "BOX_WIPE"],
                                "current_step": "BOX_HEAT", "is_paused": False, "active_slot": 3,
                                "unloading_slot": None, "wipe_started": False, "error": None, "pause_error": None,
                                "purged": None})
        self.assertEqual(seen[2][1]["current_queue"], ["BOX_WIPE"])
        # Each change is a new task, so Klipper's status updates see it.
        self.assertIsNot(seen[0][1], seen[1][1])
        self.assertEqual(box.get_status()["task"], MODULE.IDLE_TASK)

    def test_the_start_up_check_leaves_a_running_flows_slot_sync_alone(self):
        printer, box = start()
        saved = []

        def load(flow):
            box.engine.save("slot_sync", "slot1")
            box.inserts.check_saved_slot()
            saved.append(box.engine.variables()["slot_sync"])
            return True
        steps(box.engine, BOX_HEAT=load, BOX_LOAD=lambda flow: True, BOX_WIPE=lambda flow: True)
        box.engine.run(1, 1)
        box.inserts.check_saved_slot()
        self.assertEqual(saved + [box.engine.variables()["slot_sync"]], ["slot1", "slot-1"])

    def test_the_wipe_start_is_published(self):
        printer, box = start()
        tasks = []

        def wipe(flow):
            tasks.append(box.get_status()["task"]["wipe_started"])
            box.engine.start_wipe()
            tasks.append(box.get_status()["task"]["wipe_started"])
            return True
        steps(box.engine, BOX_EJECT=wipe)
        box.engine.run(4, 2)
        self.assertEqual(tasks, [False, True])
        self.assertFalse(box.get_status()["task"]["wipe_started"])

    def test_a_failed_step_pauses_the_flow_with_its_error_and_the_hotend_as_it_was(self):
        printer, box = start()
        steps(box.engine, BOX_HEAT=lambda flow: True,
              BOX_LOAD=lambda flow: box.engine.fail("Extruder loading failure.", QDE_LOAD))
        self.assertFalse(box.engine.run(1, 5))
        task = box.get_status()["task"]
        self.assertTrue(task["is_paused"])
        self.assertEqual(task["current_step"], "BOX_LOAD")
        self.assertEqual(task["current_queue"], ["BOX_LOAD", "BOX_WIPE"])
        self.assertEqual(task["error"], {"code": QDE_LOAD, "message": "Extruder loading failure."})
        self.assertEqual(printer.gcode.responses[-2:], ["!! Code:QDE_004_006; Message:Extruder loading failure.",
                                                        "Step BOX_LOAD failed. Pausing flow."])
        self.assertEqual(printer.heaters.targets, [])

    def test_a_step_that_fails_without_saying_why_is_named(self):
        printer, box = start()
        steps(box.engine, BOX_EJECT=lambda flow: False)
        box.engine.run(4, 0)
        self.assertEqual(box.get_status()["task"]["error"], {"code": None, "message": "Step BOX_EJECT failed."})

    def test_retry_reruns_the_failed_step_then_the_rest(self):
        printer, box = start(qidi_commands=("FLOW_RETRY",))
        runs = []
        results = iter([False, True])

        def load(flow):
            runs.append("BOX_LOAD")
            return next(results)
        steps(box.engine, BOX_HEAT=lambda flow: runs.append("BOX_HEAT") or True, BOX_LOAD=load,
              BOX_WIPE=lambda flow: runs.append("BOX_WIPE") or True)
        box.engine.run(1, 5)
        printer.gcode.run("FLOW_RETRY")
        self.assertEqual(runs, ["BOX_HEAT", "BOX_LOAD", "BOX_LOAD", "BOX_WIPE"])
        self.assertEqual(box.get_status()["task"]["flow_id"], None)
        self.assertEqual(printer.qidi["FLOW_RETRY"], [])

    def test_retry_keeps_a_cold_flow_cold(self):
        printer, box = start()
        colds = []
        results = iter([False, True])
        steps(box.engine, BOX_HEAT=lambda flow: True, BOX_CUT=lambda flow: True,
              BOX_UNLOAD=lambda flow: colds.append(flow.cold) or next(results))
        box.engine.run(3, 2, unloading_slot=2, cold=True)
        printer.gcode.run("FLOW_RETRY")
        self.assertEqual(colds, [True, True])

    def test_retry_with_no_failed_step_says_so(self):
        printer, box = start()
        printer.gcode.run("FLOW_RETRY")
        self.assertEqual(printer.gcode.responses[-1], "No failed step to retry.")

    def test_a_step_that_raises_pauses_the_flow_and_the_error_goes_on(self):
        printer, box = start()
        attempts = []

        def load(flow):
            attempts.append(1)
            if len(attempts) == 1:
                raise CommandError("Communication timeout during homing")
            return True
        steps(box.engine, BOX_HEAT=lambda flow: True, BOX_LOAD=load, BOX_WIPE=lambda flow: True)
        with self.assertRaisesRegex(CommandError, "Communication timeout during homing"):
            box.engine.run(1, 5)
        task = box.get_status()["task"]
        self.assertTrue(task["is_paused"])
        self.assertEqual(task["current_step"], "BOX_LOAD")
        self.assertEqual(task["error"], {"code": None, "message": "Communication timeout during homing"})
        self.assertEqual(printer.gcode.responses[-1], "Step BOX_LOAD failed. Pausing flow.")
        self.assertEqual(printer.heaters.targets, [])
        printer.gcode.run("FLOW_RETRY")
        self.assertEqual(len(attempts), 2)
        self.assertIsNone(box.get_status()["task"]["flow_id"])

    def test_a_python_error_in_a_step_pauses_the_flow_as_a_command_error(self):
        printer, box = start()

        def unload(flow):
            raise KeyError("slot9")
        steps(box.engine, BOX_HEAT=lambda flow: True, BOX_CUT=lambda flow: True, BOX_UNLOAD=unload)
        with self.assertRaisesRegex(CommandError, "Step BOX_UNLOAD failed: 'slot9'"), self.assertLogs(level="ERROR"):
            box.engine.run(3, 1, unloading_slot=1)
        self.assertTrue(box.get_status()["task"]["is_paused"])

    def test_a_step_not_implemented_yet_pauses_the_flow(self):
        printer, box = start()
        box.engine.methods.pop("BOX_EJECT", None)
        with self.assertRaisesRegex(CommandError, "Valve Oil has no BOX_EJECT step"), self.assertLogs(level="ERROR"):
            box.engine.run(4, 0)
        self.assertTrue(box.get_status()["task"]["is_paused"])

    def test_a_flow_running_refuses_another_and_a_paused_one_is_replaced(self):
        printer, box = start()
        inner = []

        def heat(flow):
            with self.assertRaisesRegex(CommandError, "A Box flow is running at BOX_HEAT"):
                box.engine.run(4, 0)
            inner.append(flow.flow_id)
            return False
        steps(box.engine, BOX_HEAT=heat, BOX_EJECT=lambda flow: True)
        box.engine.run(1, 0)
        self.assertEqual(inner, [1])
        self.assertTrue(box.engine.run(4, 2))
        self.assertIsNone(box.get_status()["task"]["flow_id"])
        self.assertIsNone(box.get_status()["task"]["error"])

    def test_completion_runs_after_the_last_step(self):
        printer, box = start()
        order = []
        steps(box.engine, BOX_EJECT=lambda flow: order.append("BOX_EJECT") or True)
        box.engine.run(4, 0, on_complete=lambda flow: order.append(("done", box.get_status()["task"]["flow_id"])))
        self.assertEqual(order, ["BOX_EJECT", ("done", 4)])

    def test_a_flows_own_methods_replace_the_engines_for_it(self):
        printer, box = start()
        ran = []
        steps(box.engine, BOX_CUT=lambda flow: ran.append("engine") or True,
              BOX_UNLOAD=lambda flow: True, BOX_LOAD=lambda flow: True)
        box.engine.run(MODULE.TOOL_CHANGE_FLOW, 4, unloading_slot=1,
                       methods={"BOX_CUT": lambda flow: ran.append("tool change") or True})
        self.assertEqual(ran, ["tool change"])


class StopTests(unittest.TestCase):
    def paused(self, state="standby", qidi_commands=()):
        printer, box = start(state, qidi_commands)
        steps(box.engine, BOX_HEAT=lambda flow: True, BOX_LOAD=lambda flow: box.engine.fail("stuck", QDE_LOAD))
        box.engine.run(1, 5)
        return printer, box

    def test_stopping_a_paused_flow_while_idle_ends_it_and_turns_the_hotend_off(self):
        printer, box = self.paused(qidi_commands=("FLOW_STOP",))
        printer.gcode.run("FLOW_STOP")
        task = box.get_status()["task"]
        self.assertIsNone(task["flow_id"])
        self.assertFalse(task["is_paused"])
        # The last error stays until the next flow starts.
        self.assertEqual(task["error"]["code"], QDE_LOAD)
        self.assertEqual(printer.heaters.targets, [0.])
        self.assertEqual(printer.gcode.responses[-1], "Box flow stopped. Nozzle heater off.")
        # It sends no G-code, so it never waits for the G-code lock it runs under (#174).
        self.assertEqual(printer.gcode.scripts, [])
        self.assertEqual(printer.qidi["FLOW_STOP"], [])

    def test_stopping_during_a_print_keeps_the_hotend_hot(self):
        for state in ("printing", "paused"):
            with self.subTest(state=state):
                printer, box = self.paused(state)
                printer.gcode.run("FLOW_STOP")
                self.assertIsNone(box.get_status()["task"]["flow_id"])
                self.assertEqual(printer.heaters.targets, [])
                self.assertEqual(printer.gcode.responses[-1],
                                 "Box flow stopped. The nozzle stays hot because a print is %s." % (state,))

    def test_stopping_during_a_pause_that_turned_the_hotend_off_doesnt_call_it_hot(self):
        printer, box = self.paused("paused")
        printer.heaters.target = 0.
        printer.gcode.run("FLOW_STOP")
        self.assertEqual(printer.heaters.targets, [])
        self.assertEqual(printer.gcode.responses[-1], "Box flow stopped.")

    def test_stopping_with_no_flow_changes_nothing(self):
        printer, box = start()
        before = box.get_status()["task"]
        printer.gcode.run("FLOW_STOP")
        self.assertEqual(printer.gcode.responses[-1],
                         "No Box flow is running or paused, so there's nothing to stop.")
        self.assertEqual(box.get_status()["task"], before)
        self.assertEqual(printer.heaters.targets, [])

    def test_a_flow_stopped_while_its_step_runs_ends_there(self):
        printer, box = start()
        ran = []

        def heat(flow):
            box.engine.stop()
            return True
        steps(box.engine, BOX_HEAT=heat, BOX_LOAD=lambda flow: ran.append("BOX_LOAD") or True)
        self.assertFalse(box.engine.run(1, 0))
        self.assertEqual(ran, [])
        self.assertIsNone(box.get_status()["task"]["flow_id"])

    def test_a_flow_stopped_before_its_step_heats_ends_with_the_heater_off(self):
        # The endpoint stops a flow without the G-code lock, so BOX_HEAT's M109 can come after the stop.
        for raises in (False, True):
            for state, last in (("standby", 0.), ("paused", 240.)):
                with self.subTest(state=state, raises=raises):
                    printer, box = start(state)

                    def heat(flow):
                        box.engine.stop()
                        printer.heaters.set_temperature(printer.heaters.nozzle, 240.)
                        if raises:
                            raise CommandError("Heater extruder not heating at expected rate")
                        return True
                    steps(box.engine, BOX_HEAT=heat)
                    with self.assertRaises(CommandError) if raises else contextlib.nullcontext():
                        box.engine.run(1, 0)
                    self.assertEqual(printer.heaters.targets[-1], last)

    def test_a_retry_whose_reheat_fails_leaves_the_flow_paused(self):
        printer, box = start()
        fail = []

        @contextlib.contextmanager
        def scope(flow):
            if fail:
                raise CommandError("Must home axis first")
            yield
        steps(box.engine, BOX_HEAT=lambda flow: True, BOX_LOAD=lambda flow: False)
        box.engine.run(1, 0, scope=scope)
        fail.append(True)
        with self.assertRaisesRegex(CommandError, "Must home axis first"):
            box.engine.retry()
        task = box.get_status()["task"]
        self.assertEqual((task["is_paused"], task["current_step"]), (True, "BOX_LOAD"))
        self.assertEqual(task["error"]["message"], "Must home axis first")
        fail.clear()
        steps(box.engine, BOX_LOAD=lambda flow: True, BOX_WIPE=lambda flow: True)
        self.assertTrue(box.engine.retry())
        self.assertIsNone(box.engine.flow)

    def test_qidis_flow_stop_endpoint_stops_valve_oils_flow(self):
        # QIDI's own handler stops the flow QIDI's code runs, which is never one.
        path, qidi_calls = "multi_color_controller/flow_stop", []
        webhooks = types.SimpleNamespace(_endpoints={path: qidi_calls.append})
        printer, box = start(before_ready=lambda box: box.printer.objects.update(webhooks=webhooks))
        steps(box.engine, BOX_HEAT=lambda flow: box.engine.fail("stuck", QDE_LOAD))
        box.engine.run(1, 5)
        webhooks._endpoints[path](None)
        self.assertIsNone(box.get_status()["task"]["flow_id"])
        self.assertEqual(printer.heaters.targets, [0.])
        self.assertEqual(qidi_calls, [])


class RestartTests(unittest.TestCase):
    def test_klipper_shutting_down_drops_a_paused_flow(self):
        printer, box = start()
        steps(box.engine, BOX_EJECT=lambda flow: False)
        box.engine.run(4, 0)
        printer.send_event("klippy:shutdown")
        self.assertEqual(box.get_status()["task"]["flow_id"], None)
        printer.gcode.run("FLOW_RETRY")
        self.assertEqual(printer.gcode.responses[-1], "No failed step to retry.")

    def test_a_step_ended_by_a_shutdown_drops_the_flow_instead_of_pausing_it(self):
        printer, box = start()
        saved = []

        def unload(flow):
            box.engine.save("slot1", 0)
            saved.append(dict(printer.variables()))
            printer.shut_down = True
            raise CommandError("Klipper shut down")
        steps(box.engine, BOX_HEAT=lambda flow: True, BOX_CUT=lambda flow: True, BOX_UNLOAD=unload)
        with self.assertRaises(CommandError):
            box.engine.run(3, 1, unloading_slot=1)
        self.assertEqual(box.get_status()["task"]["flow_id"], None)
        self.assertFalse(any("Pausing flow" in line for line in printer.gcode.responses))
        # What the last step saved stays saved.
        self.assertEqual(printer.variables(), saved[0])

    def test_after_a_restart_no_flow_runs(self):
        printer, box = start()
        steps(box.engine, BOX_EJECT=lambda flow: False)
        box.engine.run(4, 0)
        # A restart builds Klipper's objects again, so the flow is gone.
        printer, box = start()
        self.assertEqual(box.get_status()["task"], MODULE.IDLE_TASK)


class FlowChoiceTests(unittest.TestCase):
    def test_flow_choice_follows_qidis_decision_table(self):
        for printer_id in PRINTERS:
            printer = FlowPrinter(printer_id, box=BoxSetup(boxes=1, enable_box=1))
            adapter = printer.vendor.controller.box_adapter
            sensor = printer.lookup_object("filament_switch_sensor filament_switch_sensor").runout_helper
            variables = printer.lookup_object("save_variables").allVariables
            for action, slot, toolhead, hub, loaded in itertools.product(
                    ("LOAD", "UNLOAD", "EJECT"), (0, 1, 16), (False, True), (False, True),
                    (None, "slot0", "slot1", "slot16")):
                if slot == 16 and action != "LOAD":
                    continue
                with self.subTest(printer=printer_id, action=action, slot=slot, toolhead=toolhead, hub=hub,
                                  loaded=loaded):
                    sensor.filament_present = toolhead
                    printer.vendor.box_extras.b_endstop_state = int(not hub)
                    variables.pop("last_load_slot", None)
                    if loaded is not None:
                        variables["last_load_slot"] = loaded
                    number = MODULE.slot_number(loaded)
                    self.assertEqual(MODULE.flow_for(action, slot, toolhead, hub,
                                                     MODULE.EXTERNAL_SLOT if number is None else number),
                                     adapter.flow_decision_func(action, slot))

    def test_every_flow_has_qidis_steps(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup(boxes=1, enable_box=1))
                # The Smart 5's flows have no EXT_BITE, whose filament its EXT_LOAD waits for instead.
                left_out = ("EXT_BITE",) if printer_id == "smart5" else ()
                self.assertEqual({flow: [step for step in found if step not in left_out]
                                  for flow, found in MODULE.FLOW_MAP.items() if flow not in VALVE_OIL_FLOWS},
                                 printer.vendor.controller.task_queue_manager.FLOW_MAP)

    def test_where_qidi_has_no_flow_for_stranded_filament_valve_oil_pulls_it_back_first(self):
        printer, box = start()
        printer.objects["box_extras"] = extras = types.SimpleNamespace(b_endstop_state=1)
        printer.sensor.runout_helper.filament_present = True
        printer.objects["save_variables"].allVariables = {"last_load_slot": "slot2"}
        pulls = []

        def pull_back(action, slot):
            pulls.append((action, slot))
            printer.sensor.runout_helper.filament_present = False
        box.loads.pull_back_stranded = pull_back
        self.assertEqual(box.engine.select_flow("UNLOAD", 2), 0)
        self.assertEqual(pulls, [("UNLOAD", 2)])
        extras.b_endstop_state = 0
        printer.sensor.runout_helper.filament_present = True
        self.assertEqual(box.engine.select_flow("LOAD", 3), 2)
        self.assertEqual(len(pulls), 1)


class Buttons:
    """Klipper's buttons: each MCU's (mask, shift, callback) entries."""

    def __init__(self):
        self.mcu_buttons = {}

    def add(self, mcu, callback):
        entries = self.mcu_buttons.setdefault(mcu, types.SimpleNamespace(callbacks=[])).callbacks
        entries.append((1 << len(entries), len(entries), callback))


class QidiParts:
    """QIDI's Box objects whose callbacks D2 cuts, recording what they do."""

    def __init__(self, printer):
        self.calls = []
        self.printer = printer
        buttons = printer.objects["buttons"] = Buttons()
        for slot, box in printer.box.items():
            box.r_endstop_state = 1
            box.runout_button_callback = self._recorder("inlet slot%d" % (slot,))
            box.slot_sync = self._recorder("slot_sync slot%d" % (slot,))
            buttons.add("mcu_box%d" % (slot // 4 + 1,), box.runout_button_callback)
        self.extras = printer.objects["box_extras"] = types.SimpleNamespace(
            b_endstop_state=1, b_button_callback=self._recorder("hub"))
        buttons.add("mcu_box2", self.extras.b_button_callback)
        autofeed = printer.autofeed
        autofeed.limit_a_state = 0
        autofeed.limit_a_event = self._recorder("buffer")
        autofeed.auto_start = self._recorder("auto_start")
        autofeed.auto_abort = self._recorder("auto_abort")
        # box_autofeed reads the buffer switch through its own button on the Box MCU.
        autofeed.irq_btn = types.SimpleNamespace(callbacks=[(1, 0, autofeed.limit_a_event)])

    def _recorder(self, name):
        def call(*args):
            self.calls.append(name)
        return call

    def fire_all(self, state):
        holders = [*self.printer.objects["buttons"].mcu_buttons.values(), self.printer.autofeed.irq_btn]
        for entries in holders:
            for _mask, _shift, callback in entries.callbacks:
                callback(200., state)


class TakeoverTests(unittest.TestCase):
    def test_only_commands_valve_oil_runs_are_taken(self):
        printer, box = start(qidi_commands=("CLEAR_FLUSH", "E_LOAD", "FLOW_RETRY", "FLOW_STOP"))
        taken = {name: handler for name, (handler, _) in box.takeover.commands.items()}
        self.assertIs(taken["FLOW_STOP"].__self__, box.engine)
        self.assertIs(taken["FLOW_RETRY"].__self__, box.engine)
        self.assertIs(taken["E_LOAD"].__self__, box.loads)
        printer.gcode.run("CLEAR_FLUSH")
        self.assertEqual(len(printer.qidi["CLEAR_FLUSH"]), 1)
        # Every command of QIDI's that Valve Oil runs has a handler from vo_box_motion's parts.
        self.assertEqual(sorted(box.takeover.commands), sorted(MODULE.QIDI_COMMANDS))

    def test_a_command_valve_oil_doesnt_take_from_qidi_is_refused(self):
        printer, box = start()
        with self.assertRaises(ValueError):
            box.takeover.command("VO_BOX_MOTION", lambda gcmd: None)
        with self.assertRaises(ValueError):
            box.takeover.cut("toolhead")

    def test_a_trigger_stays_qidis_until_a_handler_is_given(self):
        parts = None

        def before_ready(box):
            nonlocal parts
            parts = QidiParts(box.printer)
            box.takeover.cuts.pop("inlet", None)
            box.takeover.cuts.pop("hub", None)
        printer, box = start(before_ready=before_ready)
        parts.fire_all(0)
        self.assertEqual(sorted(call for call in parts.calls if call != "buffer"),
                         sorted(["inlet slot%d" % (slot,) for slot in range(8)] + ["hub"]))
        self.assertNotIn("inlet", box.takeover.cut_at)
        self.assertNotIn("hub", box.takeover.cut_at)

    def test_cut_triggers_run_valve_oils_handlers_and_never_qidis(self):
        handled = []
        parts = None

        def before_ready(box):
            nonlocal parts
            parts = QidiParts(box.printer)
            box.takeover.cut("inlet", lambda slot, eventtime, state: handled.append(("inlet", slot, state)))
            box.takeover.cut("hub", lambda eventtime, state: handled.append(("hub", state)))
            box.takeover.cut("buffer", lambda eventtime, state: handled.append(("buffer", state)))
            box.takeover.cut("auto_feed")
            box.takeover.cut("slot_sync")
        printer, box = start(before_ready=before_ready)
        parts.fire_all(0)
        printer.autofeed.auto_start(40, 40, 18, 1, printer.box[0])
        printer.autofeed.auto_abort()
        for slot_box in printer.box.values():
            slot_box.slot_sync(True)
        self.assertEqual(parts.calls, [])
        self.assertEqual(sorted(handled), sorted(
            [("inlet", slot, 0) for slot in range(8)] + [("hub", 0), ("buffer", 0)]))
        # The sensor states QIDI's callbacks kept, which Valve Oil UI, the VO screen, and Valve Oil's modules read.
        self.assertEqual({box_.r_endstop_state for box_ in printer.box.values()}, {0})
        self.assertEqual(parts.extras.b_endstop_state, 0)
        self.assertEqual(printer.autofeed.limit_a_state, 0)
        self.assertEqual(box.takeover.cut_at["inlet"], ", ".join(MODULE.slot_label(n) for n in range(8)))


if __name__ == "__main__":
    unittest.main()
