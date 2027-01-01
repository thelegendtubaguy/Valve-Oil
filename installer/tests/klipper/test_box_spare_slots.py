"""vo_box_spare_slots with vo_box_motion's insert part: inserted Box filament grabs at once without holding the
print, idle grabs run to the hub for their tags one at a time, and a slot the print doesn't use can be ejected
mid-print. Issue #662. The run to the hub itself is in installer/tests/gcode_flow/test_box_inserts.py."""
from __future__ import annotations

import ast
import contextlib
import math
import os
import tempfile
import types
import unittest
import zipfile
from unittest import mock

from installer.tests.klipper_fakes import CommandError, EXTRAS_ROOT, PrintStats, load_extra

NEVER = 9999999999999999.


class Trapq:
    def __init__(self, name):
        self.name = name
        self.moves = []


class Ffi:
    def __init__(self):
        self.count = 0

    def gc(self, obj, free):
        return obj

    def trapq_alloc(self):
        self.count += 1
        return Trapq("vo-%d" % self.count)

    def cartesian_stepper_alloc(self, axis):
        self.count += 1
        return "vo-sk-%d" % self.count

    def free(self, obj):
        pass

    trapq_free = free

    def trapq_append(self, trapq, start, accel_t, cruise_t, decel_t, pos, y, z, axis_r, ay, az, start_v,
                     cruise_v, accel):
        distance = (start_v + cruise_v) * accel_t / 2. + cruise_v * cruise_t + (cruise_v - accel * decel_t / 2.) * decel_t
        trapq.moves.append(types.SimpleNamespace(
            start=start, end=start + accel_t + cruise_t + decel_t, distance=axis_r * distance, peak=cruise_v,
            accel=accel, pos=pos, start_v=start_v if accel_t else cruise_v,
            end_v=cruise_v - accel * decel_t))

    def trapq_finalize_moves(self, trapq, free_time, clear_history_time):
        pass


def calc_move_time(dist, speed, accel):
    # Klipper's force_move.calc_move_time.
    axis_r = 1. if dist >= 0. else -1.
    dist = abs(dist)
    accel_t = speed / accel
    cruise_t = (dist - accel_t * speed) / speed
    if cruise_t < 0.:
        speed = math.sqrt(dist * accel)
        accel_t = speed / accel
        cruise_t = 0.
    return axis_r, accel_t, cruise_t, speed


class MotionQueuing:
    """Klipper 0.14's motion_queuing: steps are generated up to `generated`."""

    def __init__(self, ffi):
        self.ffi = ffi
        self.generated = 0.
        self.activity = []

    def allocate_trapq(self):
        return self.ffi.trapq_alloc()

    def lookup_trapq_append(self):
        return self.ffi.trapq_append

    def calc_step_gen_restart(self, est):
        return self.generated

    def note_mcu_movequeue_activity(self, mq_time, is_step_gen=True):
        self.activity.append(mq_time)

    def wipe_trapq(self, trapq):
        pass


def load_modules(ffi):
    extras = types.ModuleType("extras")
    extras.__path__ = []
    force_move = types.ModuleType("extras.force_move")
    force_move.calc_move_time = calc_move_time
    chelper = types.ModuleType("chelper")
    chelper.get_ffi = lambda: (ffi, ffi)
    stand_ins = {"extras": extras, "extras.force_move": force_move, "chelper": chelper,
                 "extras.homing": types.ModuleType("extras.homing")}
    # vo_box_motion's parts, which it imports from beside it as Klipper installs them.
    for part in sorted((*EXTRAS_ROOT.glob("box_motion_*.py"), EXTRAS_ROOT / "box_flow_record.py")):
        stand_ins["extras.vo_" + part.stem] = load_extra(part.stem, "extras.vo_" + part.stem)
    motion = load_extra("box_motion", "extras.vo_box_motion", stand_ins=stand_ins)
    stand_ins["extras.vo_box_motion"] = motion
    stand_ins["extras.vo_box_runout_continue"] = load_extra("box_runout_continue", "extras.vo_box_runout_continue")
    roll = load_extra("box_spool_roll", "extras.vo_box_spool_roll", stand_ins=stand_ins)
    stand_ins["extras.vo_box_spool_roll"] = roll
    return motion, load_extra("box_spare_slots", "extras.vo_box_spare_slots", stand_ins=stand_ins)


class Mcu:
    def __init__(self, printer):
        self.printer = printer

    def estimated_print_time(self, eventtime):
        return eventtime + self.printer.clock_offset


class Stepper:
    def __init__(self, printer, number):
        self.mcu = Mcu(printer)
        self.name = "slot%d" % number
        self.vendor_tq = Trapq("vendor-%d" % number)
        self.trapq = self.vendor_tq
        self.sk = "vendor-sk"

    def get_name(self):
        return self.name

    def get_mcu(self):
        return self.mcu

    def get_trapq(self):
        return self.trapq

    def set_trapq(self, tq):
        old, self.trapq = self.trapq, tq
        return old

    def get_stepper_kinematics(self):
        return self.sk

    def set_stepper_kinematics(self, sk):
        old, self.sk = self.sk, sk
        return old

    def set_position(self, pos):
        pass


class Slot:
    """box_stepper.so's BoxExtruderStepper for one slot, as far as the modules touch it (Max 4 01.01.07.02,
    box_stepper.so aedb3ea8..., static-recovered)."""

    def __init__(self, printer, number, inlet):
        self.printer = printer
        self.number = number
        self.stepper = Stepper(printer, number)
        self.stepper_name = "slot%d" % number
        self.r_endstop_state = 0 if inlet else 1
        self.slot_not_unload = True
        self.is_drying = False
        self.next_cmd_time = 0.


class Enable:
    def __init__(self):
        self.enabled = False
        self.events = []

    def is_motor_enabled(self):
        return self.enabled

    def motor_enable(self, print_time):
        self.enabled = True
        self.events.append(("on", print_time))

    def motor_disable(self, print_time):
        self.enabled = False
        self.events.append(("off", print_time))


class StepperEnable:
    def __init__(self):
        self.lines = {}

    def lookup_enable(self, name):
        return self.lines.setdefault(name, Enable())


class Toolhead:
    def __init__(self):
        self.print_time = 0.
        self.last_flush_time = 0.
        self.min_restart_time = 0.
        self.kin_flush_delay = 0.001
        self.dwells = []

    def note_mcu_movequeue_activity(self, mq_time, set_step_gen_time=False):
        pass

    def dwell(self, delay):
        self.dwells.append(delay)


class Status:
    def __init__(self, status):
        self.status = status

    def get_status(self, eventtime):
        return self.status


class Gcode:
    error = CommandError

    def __init__(self, printer):
        self.printer = printer
        self.handlers = {}
        self.scripts = []
        self.responses = []

    def register_command(self, name, func, desc=None):
        if func is None:
            return self.handlers.pop(name, None)
        assert name not in self.handlers, name
        self.handlers[name] = func

    def run_script(self, script):
        # vo_box_motion's start-up runs 7 s after Klipper is ready, during these tests' moves (test_startup).
        if script != "_VO_BOX_START_UP":
            self.scripts.append(script)
        for line in script.strip().split("\n"):
            parts = line.split()
            params = dict(part.split("=", 1) for part in parts[1:])
            self.handlers[parts[0]](GCmd(parts[0], params))

    def respond_info(self, msg):
        self.responses.append(msg)

    def respond_raw(self, msg):
        self.responses.append(msg)

    def create_gcode_command(self, cmd, line, params):
        return GCmd(cmd, params)


class GCmd:
    error = CommandError

    def __init__(self, cmd, params):
        self.cmd, self.params = cmd, params
        self.responses = []

    def get(self, name, default=None):
        return self.params.get(name, default)

    def get_int(self, name, default=None, minval=None, maxval=None):
        if name not in self.params:
            if default is None:
                raise CommandError("missing " + name)
            return default
        return int(self.params[name])

    def respond_info(self, msg):
        self.responses.append(msg)


class SaveVariables:
    def __init__(self, variables):
        self.allVariables = variables

    def cmd_SAVE_VARIABLE(self, gcmd):
        self.allVariables[gcmd.get("VARIABLE")] = ast.literal_eval(gcmd.get("VALUE"))


class Takeover:
    """vo_box_motion's takeover at klippy:ready: the parts' commands replace QIDI's, and their inlet handler
    replaces QIDI's inlet callback (Printer.press)."""

    def __init__(self, gcode):
        self.gcode = gcode
        self.cuts = {}

    def command(self, name, handler, desc=None):
        self.gcode.register_command(name, None)
        self.gcode.register_command(name, handler)

    def cut(self, trigger, handler=None):
        self.cuts.setdefault(trigger, []).append(handler)


class Reactor:
    NOW = 0.
    NEVER = NEVER

    def __init__(self):
        self.now = 100.
        self.timers = []

    def monotonic(self):
        return self.now

    def register_timer(self, callback, waketime=NEVER):
        timer = types.SimpleNamespace(callback=callback, waketime=waketime)
        self.timers.append(timer)
        return timer

    def update_timer(self, timer, waketime):
        timer.waketime = waketime

    def pause(self, waketime):
        self.advance(waketime)
        return self.now

    def advance(self, until):
        while True:
            due = [t for t in self.timers if t.waketime <= until and not getattr(t, "running", False)]
            if not due:
                self.now = max(self.now, until)
                return
            timer = min(due, key=lambda t: t.waketime)
            self.now = max(self.now, timer.waketime)
            timer.running = True
            try:
                timer.waketime = timer.callback(self.now)
            finally:
                timer.running = False


class RollMover:
    """vo_box_spool_roll's SlotMover turning slot 0's spool until `end` (print time), holding its turn in
    vo_box_motion's slot-move queue."""

    def __init__(self, printer, end):
        self.printer = printer
        self.held = {"end": end}
        self.trapq, self.sk = "roll-tq", "roll-sk"
        assert printer.motion.queue.try_take(0)

    def finish(self):
        self.held = None
        self.printer.motion.queue.release(0)


class Runout:
    """The parts of vo_box_runout_continue that vo_box_spare_slots reads: the runout setting and each slot's
    (type, filament, vendor, color)."""

    def __init__(self, printer, mode):
        self.printer, self.runout_mode = printer, mode
        self.reads = 0

    def resolved(self, eventtime):
        self.reads += 1
        return None, None

    def mode(self):
        return self.runout_mode

    def filament(self, slot, eventtime, resolved):
        variables = self.printer.variables
        return (str(variables.get("type_slot%d" % slot, "")), str(variables.get("filament_slot%d" % slot, "")), "",
                str(variables.get("color_slot%d" % slot, "")))

    def orders(self):
        return {}

    def order_for(self, tool, slot, orders):
        return None


class Printer:
    """One USB QIDI Box, slots 0-3; slot 0 is loaded and printing T0, the rest empty unless given. The file's tools are
    read in the first half second."""

    def __init__(self, *, print_state="printing", inlets=(True, False, False, False), variables=None,
                 file_text=b"; used_extruders = 0\n", runout=None, plate_text=None):
        self.ffi = Ffi()
        self.box_motion, self.module = load_modules(self.ffi)
        self.reactor = Reactor()
        self.clock_offset = 10.
        self.print_state = print_state
        self.variables = {"slot0": 2, "slot1": 0, "slot2": 0, "slot3": 0, "slot_sync": "slot0",
                          "last_load_slot": "slot0", "value_t0": "slot0", "box_count": 1, "auto_read_rfid": 1}
        self.variables.update(variables or {})
        # Each run to the hub: (slot, whether it read the tag, when it started).
        self.loads = []
        # Slots whose run to the hub never reaches the hub.
        self.hub_fails = set()
        # Runs inside a run to the hub, as other reactor work can while it waits.
        self.on_load = None
        self.gcode = Gcode(self)
        self.gcode.register_command("M400", lambda gcmd: self.toolhead.dwell(0.))
        self.toolhead = Toolhead()
        self.stepper_enable = StepperEnable()
        self.box_extras = types.SimpleNamespace(
            b_endstop_state=0 if print_state in ("printing", "paused") else 1)
        self.file = None
        self.extracted = None
        current_file = None
        if plate_text is not None:
            # A 3MF prints from the plate G-code the virtual SD card extracts. Its file object names the 3MF and
            # lists the files it extracted, which it removes on close.
            handle, self.file = tempfile.mkstemp(suffix=".gcode.3mf")
            os.close(handle)
            with zipfile.ZipFile(self.file, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("Metadata/plate_1.gcode", plate_text)
            handle, self.extracted = tempfile.mkstemp(suffix="_plate_1.gcode")
            os.write(handle, plate_text)
            os.close(handle)
            current_file = types.SimpleNamespace(name=self.file, physical_paths=[self.extracted, "plate_1.png"])
        elif file_text is not None:
            handle, self.file = tempfile.mkstemp(suffix=".gcode")
            os.write(handle, file_text)
            os.close(handle)
        self.objects = {
            "gcode": self.gcode,
            "toolhead": self.toolhead,
            "stepper_enable": self.stepper_enable,
            "save_variables": SaveVariables(self.variables),
            "print_stats": PrintStats(lambda: self.print_state),
            "multi_color_controller": types.SimpleNamespace(),
            "box_extras": self.box_extras,
            "extruder": types.SimpleNamespace(get_trapq=lambda: "extruder-tq"),
            "virtual_sdcard": types.SimpleNamespace(file_path=lambda: self.file, current_file=current_file),
        }
        if runout is not None:
            self.objects["vo_box_runout_continue"] = Runout(self, runout)
        self.endpoints = {"gcode/script": lambda request: self.gcode.run_script(request.get_str("script"))}
        self.objects["webhooks"] = types.SimpleNamespace(
            _endpoints=self.endpoints, register_endpoint=self.endpoints.__setitem__)
        self.motion_queuing = MotionQueuing(self.ffi)
        self.objects["motion_queuing"] = self.motion_queuing
        self.handlers = {}
        self.motion = self.box_motion.SlotMotion(self, self.motion_queuing)
        self.slots = {n: Slot(self, n, inlet) for n, inlet in enumerate(inlets)}
        for number, slot in self.slots.items():
            self.objects["box_stepper slot%d" % number] = slot
        self.motion.hardware.find()
        # vo_box_motion with its flow engine and insert part, whose run to the hub is recorded here.
        box = types.SimpleNamespace(
            printer=self, reactor=self.reactor, gcode=self.gcode, motion=self.motion,
            takeover=Takeover(self.gcode), recorder=mock.Mock(),
            feed=types.SimpleNamespace(usable=lambda slot: True, refusal=lambda slot: None,
                                       armed=("mcu_box1", 0)),
            prints=mock.Mock(),
            _variables=lambda: self.variables, _save=self.variables.__setitem__,
            values=lambda slot: dict(self.box_motion.DEFAULTS))
        box.engine = self.box_motion.FlowEngine(box)
        self.inserts = box.inserts = self.box_motion.InsertMotion(box)
        self.inserts.hub_run = self.hub_run
        self.objects["vo_box_motion"] = box
        self.spare = self.module.load_config(types.SimpleNamespace(get_printer=lambda: self))
        self.objects["vo_box_spare_slots"] = self.spare
        for event in ("klippy:connect", "klippy:ready"):
            for callback in self.handlers.get(event, []):
                callback()
        self.run(0.5)

    def close(self):
        for path in (self.file, self.extracted):
            if path:
                os.unlink(path)

    # Klipper's Printer
    command_error = CommandError

    def get_reactor(self):
        return self.reactor

    def register_event_handler(self, event, callback):
        self.handlers.setdefault(event, []).append(callback)

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def lookup_objects(self, module):
        return [(name, obj) for name, obj in self.objects.items() if name.split()[0] == module]

    def load_object(self, config, name):
        return self.objects[name]

    def is_shutdown(self):
        return False

    def hub_run(self, slot, read=False):
        self.loads.append((slot, read, self.reactor.now))
        if self.on_load is not None:
            self.on_load()
        if slot in self.hub_fails:
            self.variables["slot%d" % slot] = -1
            return False
        self.variables["slot%d" % slot] = 1
        return True

    # What the test does
    def press(self, number, state):
        """The slot's inlet sensor changes, which vo_box_motion's cut of QIDI's inlet callback hands to the insert
        part."""
        self.slots[number].r_endstop_state = state
        for handler in self.objects["vo_box_motion"].takeover.cuts["inlet"]:
            handler(number, self.reactor.now, state)

    def insert(self, *numbers):
        for number in numbers:
            self.press(number, 0)

    def run(self, seconds):
        self.reactor.advance(self.reactor.now + seconds)

    def endpoint(self, script):
        """The operator's G-code, as Moonraker sends it to Klipper."""
        self.endpoints["gcode/script"](types.SimpleNamespace(get_str=lambda name: script))

    def box_flow(self, running):
        self.inserts.engine.flow = self.box_motion.Flow(13, 0) if running else None

    def moves(self, number):
        """The slot's moves on Valve Oil's queues."""
        mover = self.spare.movers.get(number)
        return list(mover.trapq.moves) if mover else []

    def status(self):
        return self.spare.get_status(self.reactor.now)


class GrabTests(unittest.TestCase):
    def printer(self, **kwargs):
        printer = Printer(**kwargs)
        self.addCleanup(printer.close)
        return printer

    def test_insert_while_printing_grabs_without_touching_the_gcode_queue(self):
        # QIDI's insert callback sends RELOAD_ALL and M400 mid-print, and the M400 waits for every queued move.
        printer = self.printer()
        printer.toolhead.print_time = 113.
        printer.insert(2)
        self.assertEqual(printer.gcode.scripts, [])
        self.assertEqual(printer.toolhead.dwells, [])
        self.assertEqual(printer.variables["slot2"], 3)
        self.assertEqual(printer.status()["queued"], [2])
        printer.run(0.2)
        self.assertEqual(printer.status()["moving"], [2])
        (move,) = printer.moves(2)
        self.assertGreater(move.start, 113.)
        self.assertAlmostEqual(move.distance, 50.)
        self.assertAlmostEqual(move.end - move.start, 2.)
        self.assertAlmostEqual(move.peak, 50.)
        printer.run(10.)
        stepper = printer.slots[2].stepper
        self.assertEqual((stepper.get_trapq(), stepper.get_stepper_kinematics()), (stepper.vendor_tq, "vendor-sk"))
        self.assertFalse(printer.stepper_enable.lookup_enable("slot2").enabled)
        self.assertEqual(printer.variables["slot2"], 3)
        self.assertEqual(printer.status(), {"print_slots": [0], "print_tools": [0], "moving": [], "queued": []})
        # A slot grabbed mid-print keeps its tag unread after the print.
        printer.print_state = "complete"
        printer.box_extras.b_endstop_state = 1
        printer.run(5.)
        self.assertEqual((printer.loads, printer.gcode.scripts), ([], []))
        self.assertNotIn("runout_2", printer.variables)

    def test_several_inserts_grab_together_staggered(self):
        printer = self.printer(print_state="standby", variables={"auto_read_rfid": 0})
        printer.insert(1, 2, 3)
        printer.run(0.2)
        starts = [printer.moves(n)[0].start for n in (1, 2, 3)]
        self.assertEqual(printer.status()["moving"], [1, 2, 3])
        self.assertAlmostEqual(starts[1] - starts[0], self_stagger(printer))
        self.assertAlmostEqual(starts[2] - starts[1], self_stagger(printer))
        self.assertEqual(len({id(printer.spare.movers[n].trapq) for n in (1, 2, 3)}), 3)
        printer.run(10.)
        self.assertEqual(printer.status()["moving"], [])
        self.assertEqual(printer.loads, [])

    def test_grabs_take_their_turns_in_the_slot_move_queue(self):
        # vo_box_motion's slot-move queue: while printing a grab waits for any other Valve Oil slot move and then
        # holds the Box alone; between prints grabs hold their turns together.
        printer = self.printer(inlets=(True, False, False, False))
        queue = printer.motion.queue
        self.assertTrue(queue.try_take(3))
        printer.insert(1, 2)
        printer.run(2.)
        self.assertEqual((printer.moves(1), printer.moves(2)), ([], []))
        queue.release(3)
        printer.run(0.2)
        self.assertEqual(queue.slots(), [1])
        printer.run(10.)
        self.assertEqual((len(printer.moves(1)), len(printer.moves(2))), (1, 1))
        self.assertFalse(queue.busy())
        idle = self.printer(print_state="standby", variables={"auto_read_rfid": 0})
        idle.insert(1, 2)
        idle.run(0.2)
        self.assertEqual(idle.motion.queue.slots(), [1, 2])
        idle.run(10.)
        self.assertFalse(idle.motion.queue.busy())

    def test_idle_inserts_run_to_the_hub_one_at_a_time_for_their_tags(self):
        printer = self.printer(print_state="standby")
        printer.insert(3, 1)
        printer.run(0.2)
        self.assertEqual(printer.loads, [])
        printer.run(10.)
        # Slot order, each through Valve Oil's command, reading its tag.
        self.assertEqual([(slot, read) for slot, read, _ in printer.loads], [(1, True), (3, True)])
        self.assertEqual(printer.gcode.scripts, ["_VO_BOX_HUB_RUN SLOT=1", "_VO_BOX_HUB_RUN SLOT=3"])
        self.assertEqual((printer.variables["slot1"], printer.variables["slot3"]), (1, 1))
        # Every grab had run and handed its motor back before the first hub run.
        last_grab_end = max(printer.moves(n)[0].end for n in (1, 3))
        self.assertGreater(printer.loads[0][2] + printer.clock_offset, last_grab_end)
        self.assertEqual(printer.inserts.hub_runs, [])

    def test_idle_insert_is_the_grab_only_without_tag_reads_or_with_filament_at_the_hub(self):
        for name, kwargs, hub in (("RFID read off", {"variables": {"auto_read_rfid": 0}}, 1),
                                  ("hub occupied", {}, 0)):
            with self.subTest(name):
                printer = self.printer(print_state="standby", **kwargs)
                printer.box_extras.b_endstop_state = hub
                printer.insert(2)
                printer.run(10.)
                self.assertEqual(len(printer.moves(2)), 1)
                self.assertEqual((printer.loads, printer.gcode.scripts), ([], []))
                self.assertEqual(printer.variables["slot2"], 3)

    def test_a_hub_run_is_sent_once_when_the_timer_runs_again_during_it(self):
        # Stock Klipper runs a timer again when it's woken while its callback waits in run_script.
        printer = self.printer(print_state="standby")

        def again():
            printer.on_load = None
            printer.inserts._tick(printer.reactor.now)
            printer.gcode.run_script("_VO_BOX_HUB_RUN SLOT=1")
        printer.on_load = again
        printer.insert(1, 2)
        printer.run(10.)
        hub_runs = [script for script in printer.gcode.scripts if script.startswith("_VO_BOX_HUB_RUN")]
        self.assertEqual(hub_runs, ["_VO_BOX_HUB_RUN SLOT=1", "_VO_BOX_HUB_RUN SLOT=1", "_VO_BOX_HUB_RUN SLOT=2"])
        self.assertEqual([slot for slot, _, _ in printer.loads], [1, 2])

    def test_a_failed_hub_run_stops_the_rest(self):
        printer = self.printer(print_state="standby")
        printer.hub_fails.add(1)
        printer.insert(1, 2)
        printer.run(10.)
        self.assertEqual(printer.variables["slot1"], -1)
        self.assertEqual(printer.variables["slot2"], 3)
        self.assertEqual(printer.gcode.scripts, ["_VO_BOX_HUB_RUN SLOT=1"])
        self.assertEqual((printer.status()["queued"], printer.inserts.hub_runs), ([], []))

    def test_grabs_wait_while_the_box_is_busy_and_drop_a_cleared_inlet(self):
        cases = {
            "Box flow": lambda p, on: p.box_flow(on),
            "tool change": lambda p, on: p.inserts.engine.set_tool_change(on),
        }
        for name, busy in cases.items():
            with self.subTest(name):
                printer = self.printer()
                busy(printer, True)
                printer.insert(2, 3)
                printer.run(5.)
                self.assertEqual(printer.moves(2) + printer.moves(3), [])
                self.assertEqual(printer.status()["queued"], [2, 3])
                printer.press(3, 1)
                busy(printer, False)
                printer.run(0.2)
                self.assertEqual(len(printer.moves(2)), 1)
                self.assertEqual(printer.moves(3), [])
                self.assertEqual(printer.status()["queued"], [])

    def test_insert_while_paused_grabs_at_once_and_runs_nothing_on(self):
        # As QIDI's own grab did while paused, as during a runout, without its run to the hub or a runout counted.
        printer = self.printer(print_state="paused", inlets=(True, False, True, True))
        printer.insert(2)
        printer.gcode.run_script("RELOAD_ALL FIRST=3")
        printer.run(5.)
        self.assertEqual((len(printer.moves(2)), len(printer.moves(3))), (1, 1))
        self.assertEqual((printer.variables["slot2"], printer.variables.get("runout_2")), (3, None))
        self.assertEqual((printer.loads, printer.gcode.scripts, printer.status()["queued"]),
                         ([], ["RELOAD_ALL FIRST=3"], []))
        self.assertEqual(printer.inserts.hub_runs, [])

    def test_an_eject_waits_while_the_print_is_paused_and_a_grab_doesnt(self):
        printer = self.printer(inlets=(True, False, True, False), variables={"slot2": 3})
        printer.gcode.handlers["VO_BOX_SLOT_EJECT"](GCmd("VO_BOX_SLOT_EJECT", {"SLOT": "2"}))
        printer.print_state = "paused"
        printer.insert(3)
        printer.run(5.)
        self.assertEqual((printer.moves(2), len(printer.moves(3))), ([], 1))
        self.assertEqual(printer.status()["queued"], [2])
        printer.print_state = "printing"
        printer.run(0.2)
        self.assertEqual(printer.status()["moving"], [2])

    def test_while_printing_one_slot_moves_at_a_time_in_queue_order(self):
        printer = self.printer(inlets=(True, False, True, False), variables={"slot2": 3})
        printer.gcode.handlers["VO_BOX_SLOT_EJECT"](GCmd("VO_BOX_SLOT_EJECT", {"SLOT": "2"}))
        printer.insert(3, 1)
        printer.run(0.2)
        self.assertEqual((printer.status()["moving"], printer.status()["queued"]), ([2], [1, 3]))
        printer.run(5.)
        printer.press(2, 1)
        printer.run(20.)
        eject_end = printer.moves(2)[-1].end
        (grab_3,), (grab_1,) = printer.moves(3), printer.moves(1)
        self.assertGreater(grab_3.start, eject_end)
        self.assertGreater(grab_1.start, grab_3.end)
        self.assertEqual(printer.status()["moving"], [])

    def test_while_printing_nothing_starts_during_a_spool_roll(self):
        printer = self.printer()
        roll = RollMover(printer, NEVER)
        printer.objects["vo_box_spool_roll"] = types.SimpleNamespace(mover=roll, trapq=roll.trapq, sk=roll.sk)
        printer.insert(2)
        printer.run(2.)
        self.assertEqual(printer.moves(2), [])
        roll.finish()
        printer.run(0.2)
        self.assertEqual(len(printer.moves(2)), 1)

    def test_a_motor_on_no_queue_grabs(self):
        printer = self.printer()
        printer.slots[2].stepper.trapq = None
        printer.insert(2)
        printer.run(10.)
        self.assertEqual(len(printer.moves(2)), 1)
        self.assertIsNone(printer.slots[2].stepper.trapq)
        self.assertEqual(printer.status()["moving"], [])

    def test_the_loaded_fed_and_geared_slots_never_grab(self):
        printer = self.printer(inlets=(True, True, True, True),
                               variables={"slot1": 1, "slot_sync": "slot0", "last_load_slot": "slot0"})
        printer.slots[2].stepper.trapq = "extruder-tq"
        printer.objects["vo_box_motion"].feed.armed = ("mcu_box1", 3)
        for slot in (0, 1, 3):
            printer.gcode.run_script("RELOAD_ALL FIRST=%d" % slot)
        printer.run(5.)
        self.assertEqual([n for n in range(4) if printer.moves(n)], [])
        # A slot geared to the extruder waits rather than moving.
        printer.variables.update(slot2=3)
        printer.gcode.run_script("RELOAD_ALL FIRST=2")
        printer.run(5.)
        self.assertEqual(printer.moves(2), [])

    def ran_out(self, print_state, toolhead=False, hub=False, **variables):
        """Slot 0 ran out while printing: still saved as loaded, with its inlet clear and its feed stopped."""
        printer = self.printer(print_state=print_state, inlets=(False, False, False, False),
                               variables={"slot0": 0, **variables})
        printer.objects["vo_box_motion"].feed.armed = None
        printer.box_extras.b_endstop_state = 0 if hub else 1
        printer.objects["filament_switch_sensor filament_switch_sensor"] = types.SimpleNamespace(
            runout_helper=types.SimpleNamespace(filament_present=toolhead))
        return printer

    def test_a_slot_that_ran_out_grabs_its_new_spool(self):
        for print_state, slot_sync, loads in (("standby", "slot-1", [0]), ("cancelled", "slot0", [0]),
                                              ("paused", "slot0", []), ("printing", "slot0", [])):
            with self.subTest(print_state):
                printer = self.ran_out(print_state, slot_sync=slot_sync)
                printer.insert(0)
                printer.run(10.)
                self.assertEqual(len(printer.moves(0)), 1)
                # Between prints it runs on to the hub and reads its tag.
                self.assertEqual([slot for slot, _read, _time in printer.loads], loads)

    def test_a_loaded_slot_isnt_grabbed_while_a_sensor_sees_its_filament(self):
        for print_state in ("standby", "paused", "printing"):
            for sensors in ({"toolhead": True}, {"hub": True}):
                with self.subTest(print_state, **sensors):
                    printer = self.ran_out(print_state, **sensors)
                    printer.insert(0)
                    printer.run(10.)
                    self.assertEqual(printer.moves(0), [])

    def test_console_reload_all_queues_its_slot_and_never_raises(self):
        printer = self.printer(inlets=(True, False, True, False))
        printer.gcode.run_script("RELOAD_ALL FIRST=2")
        for bad in ("RELOAD_ALL FIRST=x", "RELOAD_ALL FIRST=9"):
            printer.gcode.run_script(bad)
        self.assertEqual(printer.status()["queued"], [2])

    def test_filament_put_back_in_a_slot_being_ejected_isnt_grabbed(self):
        printer = self.printer(inlets=(True, False, True, False), variables={"slot2": 3})
        printer.gcode.handlers["VO_BOX_SLOT_EJECT"](GCmd("VO_BOX_SLOT_EJECT", {"SLOT": "2"}))
        printer.run(3.)
        printer.press(2, 1)
        printer.insert(2)
        printer.run(10.)
        self.assertTrue(all(move.distance < 0 for move in printer.moves(2)))
        self.assertEqual(printer.status()["queued"], [])
        self.assertEqual(printer.gcode.scripts, [])

    def test_a_grab_starts_after_generated_steps(self):
        printer = self.printer()
        printer.motion_queuing.generated = 140.
        printer.insert(2)
        printer.run(0.2)
        (move,) = printer.moves(2)
        self.assertGreater(move.start, 140.)
        self.assertIn(move.end, printer.motion_queuing.activity)


class HubRunTests(unittest.TestCase):
    """vo_box_motion's run to the hub: one home, then the park, reached or not. QIDI's slot_load homed to the hub at
    least twice more before it parked."""

    class Rail:
        def __init__(self, outcomes):
            self.outcomes, self.moves = list(outcomes), []

        def home(self, sensor, distance, speed, accel):
            reached = self.outcomes.pop(0) == "R"
            self.moves.append(("home", distance, "R" if reached else "M"))
            return types.SimpleNamespace(triggered=reached, moved=distance)

        def move(self, distance, speed, accel):
            self.moves.append(("move", distance))
            return distance

    def test_touches_the_hub_once_then_parks(self):
        for outcome, succeeds in (("R", True), ("M", False)):
            with self.subTest(outcome):
                printer = Printer(print_state="standby", inlets=(False, True, False, False), variables={"slot1": 3})
                self.addCleanup(printer.close)
                rail = self.Rail(outcome)
                park, runs = printer.inserts.box.values(1)["park_length"], []
                printer.inserts.box.measure = lambda *run: runs.append(run)
                with mock.patch.object(printer.motion, "borrow", lambda slot: contextlib.nullcontext(rail)):
                    result = type(printer.inserts).hub_run(printer.inserts, 1)
                self.assertEqual(result, succeeds)
                self.assertEqual(rail.moves, [("home", 3000., outcome), ("move", -park)])
                self.assertEqual(runs, [("run", 1, 3000.)] if succeeds else [])
                self.assertEqual(printer.variables["slot1"], 1 if succeeds else -1)
                missed = [r for r in printer.gcode.responses if "QDE_004_001" in r]
                self.assertEqual(len(missed), 0 if succeeds else 1)


def self_stagger(printer):
    return printer.module.STAGGER


class EjectTests(unittest.TestCase):
    def printer(self, **kwargs):
        kwargs.setdefault("inlets", (True, False, True, False))
        variables = {"slot2": 3}
        variables.update(kwargs.pop("variables", {}))
        printer = Printer(variables=variables, **kwargs)
        self.addCleanup(printer.close)
        return printer

    def one_run(self, moves):
        """The moves are one run that speeds up to 100 mm/s once and stops once."""
        for before, after in zip(moves, moves[1:]):
            self.assertAlmostEqual(before.end, after.start)
            self.assertAlmostEqual(before.end_v, 100.)
            self.assertAlmostEqual(after.start_v, 100.)
        self.assertAlmostEqual(moves[0].start_v, 0.)
        self.assertAlmostEqual(moves[-1].end_v, 0.)

    def eject(self, printer, slot):
        gcmd = GCmd("VO_BOX_SLOT_EJECT", {"SLOT": str(slot)})
        printer.gcode.handlers["VO_BOX_SLOT_EJECT"](gcmd)
        return gcmd

    def test_eject_backs_out_until_the_inlet_clears_then_frees_the_filament(self):
        printer = self.printer()
        gcmd = self.eject(printer, 2)
        self.assertEqual(printer.status()["queued"], [2])
        printer.run(0.2)
        self.assertEqual(printer.status()["moving"], [2])
        self.assertFalse(printer.slots[2].slot_not_unload)
        self.assertEqual(printer.variables["slot2"], 3)
        printer.run(6.)
        printer.press(2, 1)
        cleared = printer.reactor.now + printer.clock_offset
        printer.run(20.)
        moves = printer.moves(2)
        self.assertTrue(all(move.distance < 0 for move in moves))
        self.one_run(moves)
        self.assertEqual(moves[0].accel, 50.)
        # Far enough past the sensor to free the filament, and no further than what was queued and the stop.
        past = sum(-move.distance for move in moves if move.start >= cleared)
        self.assertGreater(past, printer.module.EJECT_FREE)
        self.assertLess(moves[-1].end - cleared, 3.5)
        self.assertEqual(printer.variables["slot2"], 0)
        # Not counted as a runout, as QIDI's callback would.
        self.assertNotIn("runout_2", printer.variables)
        self.assertTrue(printer.slots[2].slot_not_unload)
        self.assertFalse(printer.stepper_enable.lookup_enable("slot2").enabled)
        self.assertEqual(printer.status(), {"print_slots": [0], "print_tools": [0], "moving": [], "queued": []})
        self.assertEqual(printer.toolhead.dwells, [])
        self.assertIn("Box slot 1C ejected.", printer.gcode.responses)
        self.assertEqual(gcmd.responses, ["Ejecting Box slot 1C."])

    def test_eject_that_never_clears_stops_at_qidis_limit(self):
        printer = self.printer()
        self.eject(printer, 2)
        printer.run(400.)
        moved = -sum(move.distance for move in printer.moves(2))
        self.assertAlmostEqual(moved, printer.module.EJECT_LIMIT)
        self.assertEqual(printer.variables["slot2"], -1)
        self.assertTrue(printer.slots[2].slot_not_unload)
        self.assertTrue(any(line.startswith("!! Box slot 1C eject stopped") for line in printer.gcode.responses))
        self.assertEqual(printer.status()["queued"], [])

    def test_an_eject_hands_its_motor_back_for_a_box_flow_and_carries_on_after(self):
        # A flow's moves wait for the eject's turn, and a hub trigger stops every slot motor on the Box.
        for name, clears in (("the inlet still has filament", False), ("the inlet clears during the flow", True)):
            with self.subTest(name):
                printer = self.printer()
                self.eject(printer, 2)
                printer.run(0.2)
                printer.box_flow(True)
                asked = printer.reactor.now + printer.clock_offset
                printer.run(10.)
                pieces = len(printer.moves(2))
                self.one_run(printer.moves(2))
                self.assertLess(printer.moves(2)[-1].end - asked, 3.5)
                self.assertFalse(printer.motion.queue.busy())
                self.assertTrue(printer.slots[2].slot_not_unload)
                self.assertEqual(printer.status()["queued"], [2])
                if clears:
                    printer.press(2, 1)
                    printer.run(5.)
                    self.assertEqual(len(printer.moves(2)), pieces)
                printer.box_flow(False)
                printer.run(1.)
                self.assertGreater(len(printer.moves(2)), pieces)
                if clears:
                    printer.run(10.)
                    self.assertAlmostEqual(printer.moves(2)[-1].distance, -printer.module.EJECT_FREE)
                    self.assertIn("Box slot 1C ejected.", printer.gcode.responses)

    def test_an_inlet_that_clears_during_the_last_piece_is_ejected_not_failed(self):
        printer = self.printer()
        self.eject(printer, 2)
        limit = printer.module.EJECT_LIMIT - .001
        while True:
            printer.run(0.05)
            moves = printer.moves(2)
            # The stop at the limit is queued and still runs.
            if -sum(m.distance for m in moves) >= limit \
                    and printer.reactor.now + printer.clock_offset > moves[-1].end - 0.2:
                break
        printer.press(2, 1)
        printer.run(10.)
        self.assertEqual(printer.variables["slot2"], 0)
        self.assertAlmostEqual(printer.moves(2)[-1].distance, -printer.module.EJECT_FREE)
        self.assertFalse(any(line.startswith("!!") for line in printer.gcode.responses))
        self.assertIn("Box slot 1C ejected.", printer.gcode.responses)

    def test_an_eject_doesnt_wait_for_the_toolheads_planned_moves_between_pieces(self):
        # While a print moves, Klipper has 2.5 s of moves planned and 2.2 s of steps generated.
        printer = self.printer()

        def printing(eventtime):
            est = eventtime + printer.clock_offset
            printer.toolhead.print_time = est + 2.5
            printer.motion_queuing.generated = est + 2.2
            return eventtime + 0.05
        printer.reactor.register_timer(printing, 0.)
        self.eject(printer, 2)
        printer.run(12.)
        printer.press(2, 1)
        printer.run(10.)
        self.one_run(printer.moves(2))
        self.assertIn("Box slot 1C ejected.", printer.gcode.responses)

    def test_an_eject_carries_on_from_a_stop_after_klipper_was_held_up(self):
        printer = self.printer()
        self.eject(printer, 2)
        printer.run(4.)
        first = printer.moves(2)
        printer.motion_queuing.generated = first[-1].end + 0.5
        printer.run(3.)
        after = printer.moves(2)[len(first):]
        self.assertTrue(after)
        self.assertGreaterEqual(after[0].start, first[-1].end + 0.5)
        self.assertAlmostEqual(after[0].start_v, 0.)
        printer.press(2, 1)
        printer.run(10.)
        self.one_run(printer.moves(2)[len(first):])
        self.assertIn("Box slot 1C ejected.", printer.gcode.responses)

    def homing(self, printer, event, toolhead=None):
        hmove = types.SimpleNamespace(toolhead=toolhead or printer.toolhead)
        for callback in printer.handlers["homing:homing_move_" + event]:
            callback(hmove)

    def test_an_eject_stops_for_homing_and_probing_and_carries_on_after(self):
        printer = self.printer()
        self.eject(printer, 2)
        printer.run(3.)
        # Klipper waits for what is queued right after this event, so the stop must be queued during it.
        self.homing(printer, "begin")
        moves = printer.moves(2)
        self.one_run(moves)
        self.assertEqual(printer.motion_queuing.activity[-1], moves[-1].end)
        for _ in range(3):
            printer.run(4.)
            self.homing(printer, "end")
            printer.run(2.)
            self.homing(printer, "begin")
        self.assertEqual(len(printer.moves(2)), len(moves))
        self.homing(printer, "end")
        printer.run(printer.module.HOMING_REST + 1.)
        self.assertGreater(len(printer.moves(2)), len(moves))
        # A Box slot's own home holds nothing.
        running = len(printer.moves(2))
        self.homing(printer, "begin", toolhead=object())
        printer.run(1.)
        self.assertGreater(len(printer.moves(2)), running)
        printer.press(2, 1)
        printer.run(10.)
        self.assertIn("Box slot 1C ejected.", printer.gcode.responses)

    def test_an_eject_asked_during_a_tool_change_runs_once_its_done(self):
        printer = self.printer()
        printer.inserts.engine.set_tool_change(True)
        gcmd = self.eject(printer, 2)
        self.assertIn("ejects once", gcmd.responses[0])
        printer.run(5.)
        self.assertEqual(printer.moves(2), [])
        printer.inserts.engine.set_tool_change(False)
        printer.run(1.)
        self.assertTrue(printer.moves(2))

    def test_the_operators_eject_skips_the_gcode_queue(self):
        # PRINT_START holds the G-code lock until the print's first line, so run_script would wait for it.
        printer = self.printer()
        printer.endpoint("  vo_box_slot_eject slot=2 ")
        self.assertEqual(printer.gcode.scripts, [])
        printer.run(1.)
        self.assertTrue(printer.moves(2))
        with self.assertRaises(CommandError):
            printer.endpoint("VO_BOX_SLOT_EJECT SLOT=0")
        self.assertIn("!! VO_BOX_SLOT_EJECT: the print uses slot 1A", printer.gcode.responses[-1])
        self.assertEqual(printer.gcode.scripts, [])
        # Anything else goes through the queue, a script with more in it included.
        for script in ("M400", "M400\nVO_BOX_SLOT_EJECT SLOT=2"):
            with contextlib.suppress(CommandError):
                printer.endpoint(script)
            self.assertEqual(printer.gcode.scripts[-1], script)

    def test_an_eject_before_the_file_is_read_refuses_an_unmapped_tools_slot(self):
        # With QIDI's Box controller an unmapped T2 prints from slot 2.
        printer = self.printer(file_text=None)
        self.assertEqual(printer.status()["print_slots"], [0, 1, 2, 3])
        with self.assertRaises(CommandError):
            self.eject(printer, 2)

    def test_eject_refuses_slots_the_print_may_use_and_outside_printing(self):
        cases = {
            "not printing": ({"print_state": "paused"}, 2),
            "the loaded slot": ({}, 0),
            "no filament at the inlet": ({}, 1),
            "a slot a tool maps": ({"variables": {"value_t1": "slot2"}, "file_text": b"; used_extruders = 0;1\n"}, 2),
            "a runout would continue from it": (
                {"runout": "type_color", "variables": {"type_slot0": "PLA", "color_slot0": 3,
                                                       "type_slot2": "PLA", "color_slot2": 3}}, 2),
        }
        for name, (kwargs, slot) in cases.items():
            with self.subTest(name):
                printer = self.printer(**kwargs)
                with self.assertRaises(CommandError):
                    self.eject(printer, slot)
                printer.run(5.)
                self.assertEqual(printer.moves(slot), [])


class PrintSlotsTests(unittest.TestCase):
    def printer(self, text, **kwargs):
        printer = Printer(file_text=text, **kwargs)
        self.addCleanup(printer.close)
        printer.run(5.)
        return printer

    def test_the_file_names_the_tools_and_value_t_maps_them(self):
        variables = {"value_t0": "slot0", "value_t1": "slot3", "value_t2": "slot2", "slot_sync": "slot0"}
        cases = {
            "QIDI Studio": b"; used_extruders = 0;2\nG1 X1\n",
            "OrcaSlicer": b"G1 X1\n; filament used [mm] = 120.5,0.00,33.1\n",
            "PrusaSlicer": b"; referenced_tools = 0,2\nG1 X1\n",
        }
        for name, text in cases.items():
            with self.subTest(name):
                printer = self.printer(text, variables=variables)
                self.assertEqual(printer.status()["print_slots"], [0, 2])

    def test_a_3mf_is_read_from_its_extracted_plate(self):
        # OrcaSlicer's plate G-code in a 3MF gives every filament's length in its config block.
        plate = b"; generated by OrcaSlicer 2.5.4\nG1 X1\n; filament used [mm] = 0.00, 748.72, 0.00, 0.00\n" * 50
        printer = Printer(file_text=None, plate_text=plate, variables={"value_t1": "slot1"})
        self.addCleanup(printer.close)
        printer.run(5.)
        self.assertEqual(printer.status()["print_slots"], [0, 1])

    def test_without_tools_every_tool_counts(self):
        # T1 maps to slot 3, and the unmapped T2 and T3 print from slots 2 and 3.
        printer = self.printer(b"G1 X1\n", variables={"value_t1": "slot3", "value_t2": "", "value_t3": ""})
        self.assertEqual(printer.status()["print_slots"], [0, 2, 3])

    def test_large_file_is_read_at_its_ends_only(self):
        middle = b"; used_extruders = 3\n"
        text = b"; HEADER\n" + b"G1 X1 Y1\n" * 200000 + middle + b"G1 X1 Y1\n" * 200000 + b"; used_extruders = 1\n"
        printer = self.printer(text, variables={"value_t1": "slot1", "value_t3": "slot3"})
        self.assertEqual(printer.status()["print_slots"], [0, 1])

    def test_slots_a_runout_could_switch_to_count(self):
        """Same type and color: a slot of the same type in another color stays free until it's edited to match."""
        variables = {"type_slot0": "PLA", "color_slot0": 3, "type_slot1": "pla", "color_slot1": 3,
                     "type_slot2": "PLA", "color_slot2": 4}
        printer = self.printer(b"; used_extruders = 0\n", variables=variables, inlets=(True, True, True, False),
                               runout="type_color")
        self.assertEqual(printer.status()["print_slots"], [0, 1])
        # A filament edit is picked up.
        printer.variables["color_slot2"] = 3
        printer.run(2.)
        self.assertEqual(printer.status()["print_slots"], [0, 1, 2])

    def test_same_type_counts_every_color_and_pause_none(self):
        variables = {"type_slot0": "PLA", "color_slot0": 3, "type_slot1": "PLA", "color_slot1": 4,
                     "type_slot2": "PETG", "color_slot2": 3}
        for mode, slots in (("type", [0, 1]), ("pause", [0])):
            with self.subTest(mode):
                printer = self.printer(b"; used_extruders = 0\n", variables=variables,
                                       inlets=(True, True, True, False), runout=mode)
                self.assertEqual(printer.status()["print_slots"], slots)

    def test_outside_a_print_there_are_none(self):
        printer = Printer(print_state="standby")
        printer.run(2.)
        self.assertIsNone(printer.status()["print_slots"])


if __name__ == "__main__":
    unittest.main()
