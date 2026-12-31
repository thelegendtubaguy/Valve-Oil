from __future__ import annotations

import errno
import math
import os
import threading
import types
import unittest
from unittest import mock

from installer.tests.helpers import REPO_ROOT, temp_path
from installer.tests.klipper_fakes import NEVER, CommandError, Reactor, load_extra, load_source


homing_guard = load_extra("homing_guard", "vo_homing_guard")
# Both Max 4 variants of Valve Oil's QIDI homing.py carry the same touch loop.
# Valve Oil's Klipper (v0.14) carries the same loop in its own homing.py.
HOMING_SOURCES = ("installer/klipper/qidi/homing.py",
                  "installer/klipper/qidi/homing-sync-reset.py",
                  "klipper/klippy/extras/homing.py")

ADDRS = {"x": 1, "y": 3}
CYCLE = 1024


def reply(addr, value):
    frame = [0xfb, addr, 0x39] + list(value.to_bytes(4, "big", signed=True))
    return bytes(frame + [sum(frame) & 0xff])


# --------------------------------------------------------------- guard fakes
class ClInterface:
    def __init__(self):
        self.name2addr = dict(ADDRS)
        self.sent = []
        self.upgrading = False

    def send_command(self, addr, msg, expects_response=True, timeout=0.5):
        self.sent.append(bytes(msg))

    def is_any_upgrading(self):
        return self.upgrading


class TriggerCommand:
    def __init__(self):
        self.sent = []

    def send(self, data, minclock=0, reqclock=0):
        self.sent.append(list(data))


class Trsync:
    REASON_HOST_REQUEST = 2

    def __init__(self):
        self._trsync_trigger_cmd = TriggerCommand()

    def get_oid(self):
        return 7


class Endstop:
    """Klipper's MCU_endstop: its TriggerDispatch holds the trsyncs."""

    def __init__(self, steppers=()):
        self.trsync = Trsync()
        self._dispatch = types.SimpleNamespace(_trsyncs=[self.trsync])
        self.steppers = list(steppers)

    def get_steppers(self):
        return list(self.steppers)


class Stepper:
    def __init__(self, name):
        self.name = name

    def get_name(self):
        return self.name

    def get_rotation_distance(self):
        return 39., 200

    def get_step_dist(self):
        return .00609375


class Status:
    def __init__(self, **status):
        self.status = status

    def get_status(self, eventtime=None):
        return self.status


class Console:
    def __init__(self):
        self.lines = []
        self.commands = {}

    def respond_raw(self, message):
        self.lines.append(message)

    def register_command(self, name, handler, when_not_ready=False, desc=None):
        self.commands[name] = handler


def homing_move(endstop, name):
    """Klipper's HomingMove, as the guard's events see it."""
    return types.SimpleNamespace(endstops=[(endstop, name)],
                                 get_mcu_endstops=lambda: [endstop])


class GuardPrinter:
    command_error = CommandError

    def __init__(self, closed_loop=True, variables=None, log_file=None):
        self.start_args = {"log_file": str(log_file)} if log_file else {}
        self.reactor = Reactor()
        self.cl = ClInterface()
        self.console = Console()
        self.handlers = {}
        kinematics = types.SimpleNamespace(get_steppers=lambda: [
            Stepper("stepper_x"), Stepper("stepper_y"), Stepper("stepper_z")])
        self.objects = {
            "toolhead": types.SimpleNamespace(
                get_kinematics=lambda: kinematics),
            "save_variables": Status(variables=dict(variables or {})),
            "gcode": self.console,
        }
        if closed_loop:
            self.objects["cl_interface"] = self.cl
        self.guard = homing_guard.load_config(self)
        self.send_event("klippy:ready")

    def get_printer(self):
        return self

    def get_start_args(self):
        return self.start_args

    def is_shutdown(self):
        return False

    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def lookup_objects(self, module=None):
        return [(name, obj) for name, obj in self.objects.items()
                if module is None or name == module
                or name.startswith(module + " ")]

    def register_event_handler(self, event, handler):
        self.handlers.setdefault(event, []).append(handler)

    def send_event(self, event, *args):
        for handler in self.handlers.get(event, []):
            handler(*args)

    # Test drivers.
    def begin(self, name="x"):
        stepper = Stepper(name if name.startswith("stepper_")
                          else "stepper_" + name)
        endstop = Endstop([stepper])
        self.hmove = homing_move(endstop, name)
        self.send_event("homing:homing_move_begin", self.hmove)
        return endstop

    def end(self):
        self.send_event("homing:homing_move_end", self.hmove)

    def box_home(self, slot=1):
        """A QIDI Box slot's home on its hub sensor, begin and end."""
        box_stepper = self.objects.setdefault(
            "box_stepper slot%d" % slot,
            types.SimpleNamespace(stepper=Stepper("slot%d" % slot)))
        hmove = homing_move(Endstop([box_stepper.stepper]), "b_endstop")
        self.send_event("homing:homing_move_begin", hmove)
        self.send_event("homing:homing_move_end", hmove)

    def silence(self):
        """Run the poll timer when due and leave its query unanswered."""
        timer = self.reactor.timers[0]
        if timer.waketime >= NEVER:
            return False
        self.reactor.now = max(self.reactor.now, timer.waketime)
        timer.waketime = timer.callback(self.reactor.now)
        return True

    def read(self, name, value):
        """Run the poll timer when due and answer its query with value."""
        if not self.reactor.timers:
            return False
        timer = self.reactor.timers[0]
        if timer.waketime >= NEVER:
            return False
        self.reactor.now = max(self.reactor.now, timer.waketime)
        before = len(self.cl.sent)
        timer.waketime = timer.callback(self.reactor.now)
        if len(self.cl.sent) == before:
            return False
        self.reactor.now += 0.008
        self.send_event("cl:" + name, reply(ADDRS[name], value))
        while self.reactor.callbacks:
            self.reactor.callbacks.pop(0)(self.reactor.now)
        return True


class HomingGuardTest(unittest.TestCase):
    def test_blocked_touch_is_stopped_from_the_host(self) -> None:
        printer = GuardPrinter()
        endstop = printer.begin("x")
        # Moving, the error swings and returns; held by the frame it climbs.
        for value in (1024, 1100, 900, 1024, 3000, 6000, 1024 + 8 * CYCLE):
            self.assertTrue(printer.read("y", value))
        self.assertEqual(endstop.trsync._trsync_trigger_cmd.sent,
                         [[7, Trsync.REASON_HOST_REQUEST]])
        # Stopped: no more queries while Klipper winds the move down.
        self.assertFalse(printer.read("y", 1024 + 9 * CYCLE))
        printer.end()
        message, retry = printer.guard.take_stop()
        self.assertTrue(retry)
        self.assertIn("Stopped homing X", message)
        self.assertIn("6.2 mm behind", message)
        self.assertIsNone(printer.guard.take_stop())
        # Asking the homing driver itself makes it end the touch early, so
        # only the other driver is asked.
        self.assertEqual(set(printer.cl.sent), {bytes([0xfa, 3, 0x39, 0x36])})

    def test_valve_oil_klipper_endstop_names_are_watched(self) -> None:
        # Klipper v0.14 names the X/Y endstops after the stepper. On
        # 2026-11-26 a Max 4 on Valve Oil's Klipper drove X into the frame
        # with the guard idle, because it only knew QIDI's "x" and "y".
        for name, driver in (("stepper_x", "y"), ("stepper_y", "x")):
            printer = GuardPrinter()
            endstop = printer.begin(name)
            for value in (1024, 1100, 3000, 1024 + 8 * CYCLE):
                self.assertTrue(printer.read(driver, value))
            self.assertEqual(endstop.trsync._trsync_trigger_cmd.sent,
                             [[7, Trsync.REASON_HOST_REQUEST]])
            printer.end()
            message, retry = printer.guard.take_stop()
            self.assertTrue(retry)
            self.assertIn("Stopped homing %s" % name[-1].upper(), message)

    def test_touch_ending_normally_changes_nothing(self) -> None:
        printer = GuardPrinter()
        endstop = printer.begin("y")
        # A touch the driver ends leaves at most a few cycles behind.
        for value in (-2, 40, -140, 3 * CYCLE, 4 * CYCLE):
            self.assertTrue(printer.read("x", value))
        printer.end()
        self.assertEqual(endstop.trsync._trsync_trigger_cmd.sent, [])
        self.assertIsNone(printer.guard.take_stop())
        self.assertEqual(set(printer.cl.sent), {bytes([0xfa, 1, 0x39, 0x34])})
        # Between moves the guard is quiet.
        self.assertFalse(printer.read("x", 0))

    def test_reply_to_an_earlier_move_is_not_the_next_ones_start(self) -> None:
        printer = GuardPrinter()
        printer.begin("x")
        timer = printer.reactor.timers[0]
        timer.waketime = timer.callback(printer.reactor.now)
        printer.end()
        # The next move starts before the last request is answered.
        endstop = printer.begin("x")
        timer.waketime = timer.callback(printer.reactor.now)
        self.assertEqual(len(printer.cl.sent), 1)
        printer.send_event("cl:y", reply(ADDRS["y"], 9 * CYCLE))
        while printer.reactor.callbacks:
            printer.reactor.callbacks.pop(0)(printer.reactor.now)
        for value in (0, 40, 4 * CYCLE):
            self.assertTrue(printer.read("y", value))
        printer.end()
        self.assertEqual(endstop.trsync._trsync_trigger_cmd.sent, [])
        self.assertIsNone(printer.guard.take_stop())

    def test_drivers_that_stop_answering_stop_the_touch(self) -> None:
        printer = GuardPrinter()
        endstop = printer.begin("x")
        self.assertTrue(printer.read("y", 0))
        # One unanswered question is asked again.
        printer.silence()
        self.assertTrue(printer.read("y", 40))
        self.assertEqual(endstop.trsync._trsync_trigger_cmd.sent, [])
        # Two in a row stop the move, and homing must not touch again.
        printer.silence()
        printer.silence()
        printer.silence()
        self.assertEqual(endstop.trsync._trsync_trigger_cmd.sent,
                         [[7, Trsync.REASON_HOST_REQUEST]])
        self.assertFalse(printer.silence())
        printer.end()
        message, retry = printer.guard.take_stop()
        self.assertFalse(retry)
        self.assertIn("stopped answering", message)

    def test_no_questions_while_a_motor_firmware_upgrade_runs(self) -> None:
        # QIDI's UPGRADE_MOTOR returns before the transfer ends, and a
        # question sent into the transfer can corrupt it.
        printer = GuardPrinter()
        printer.cl.upgrading = True
        endstop = printer.begin("x")
        self.assertFalse(printer.read("y", 50 * CYCLE))
        printer.end()
        self.assertEqual(printer.cl.sent, [])
        self.assertIsNone(printer.guard.take_stop())

        # An upgrade that starts during a touch: no more questions, and the
        # driver going quiet doesn't stop the move.
        printer.cl.upgrading = False
        endstop = printer.begin("x")
        self.assertTrue(printer.read("y", 0))
        printer.cl.upgrading = True
        self.assertFalse(printer.read("y", 50 * CYCLE))
        for _ in range(4):
            printer.silence()
        printer.end()
        self.assertEqual(len(printer.cl.sent), 1)
        self.assertEqual(endstop.trsync._trsync_trigger_cmd.sent, [])
        self.assertIsNone(printer.guard.take_stop())

        # Once the upgrade is over, touches are watched again.
        printer.cl.upgrading = False
        endstop = printer.begin("x")
        self.assertTrue(printer.read("y", 0))
        self.assertTrue(printer.read("y", 9 * CYCLE))
        self.assertEqual(endstop.trsync._trsync_trigger_cmd.sent,
                         [[7, Trsync.REASON_HOST_REQUEST]])

    def test_box_slot_home_leaves_the_touch_and_its_stop(self) -> None:
        # A QIDI Box slot homes on Klipper's homing events, also during a
        # print and during an X or Y touch.
        printer = GuardPrinter()
        endstop = printer.begin("x")
        self.assertTrue(printer.read("y", 1024))
        printer.box_home()
        for value in (3000, 6000, 1024 + 8 * CYCLE):
            self.assertTrue(printer.read("y", value))
        self.assertEqual(endstop.trsync._trsync_trigger_cmd.sent,
                         [[7, Trsync.REASON_HOST_REQUEST]])
        printer.end()
        printer.box_home(2)
        message, retry = printer.guard.take_stop()
        self.assertTrue(retry)
        self.assertIn("Stopped homing X", message)
        # A Box home on its own asks the drivers nothing.
        sent = len(printer.cl.sent)
        printer.box_home()
        self.assertFalse(printer.read("y", 50 * CYCLE))
        self.assertEqual(len(printer.cl.sent), sent)
        self.assertIsNone(printer.guard.take_stop())

    def test_guard_off_z_probe_and_printers_without_closed_loop(self) -> None:
        cases = (
            (GuardPrinter(variables={"vo_homing_guard": 0}), "x"),
            (GuardPrinter(), "z"),
            (GuardPrinter(), "probe"),
            (GuardPrinter(closed_loop=False), "x"),
        )
        for printer, name in cases:
            with self.subTest(name=name):
                endstop = printer.begin(name)
                self.assertFalse(printer.read("y", 50 * CYCLE))
                printer.end()
                self.assertEqual(printer.cl.sent, [])
                self.assertEqual(endstop.trsync._trsync_trigger_cmd.sent, [])
                self.assertIsNone(printer.guard.take_stop())


# ---------------------------------------------------------------- arming
def frame(addr, fun, *data):
    body = [0xfb, addr, fun] + list(data)
    return bytes(body + [sum(body) & 0xff])


class Drivers:
    """QIDI's X and Y closed-loop drivers on firmware 03.01.10.15, as far as
    arming goes. Replies arrive 4 ms after each frame; frames listed in drop
    (as (name, function) pairs, used up one at a time) never arrive."""

    def __init__(self, printer, version="03.01.10.15"):
        self.printer = printer
        self.state = {name: {"armed": 0, "starts": 1, "fires": 0}
                      for name in ADDRS}
        self.drop = []
        self.fire_on_arm = False
        self.pending = []
        self.frames = []
        printer.cl.device_properties = {
            addr: {"version": version} for addr in ADDRS.values()}
        printer.cl.send_command = self.receive
        printer.reactor.on_pause = self.run

    def receive(self, addr, msg, expects_response=True, timeout=0.5):
        msg = bytes(msg)
        name = {a: n for n, a in ADDRS.items()}[addr]
        self.frames.append((name, msg[2]) + tuple(msg[3:-1]))
        if (name, msg[2]) in self.drop:
            self.drop.remove((name, msg[2]))
            return
        st = self.state[name]
        if msg[2] == 0x56:
            if msg[3] == 1 and not st["armed"]:
                st["armed"] = 1
                st["starts"] += 1
                if self.fire_on_arm:
                    st["armed"] = 0
                    st["fires"] += 1
            elif msg[3] == 2:
                st["armed"] = 0
        if msg[2] in (0x55, 0x56):
            reply = frame(addr, msg[2], 1)
        elif msg[2] == 0xf2:
            reply = frame(addr, 0xf2, st["armed"], st["starts"], st["fires"],
                          0, 0, 0, 0, 0)
        else:
            return
        self.pending.append((self.printer.reactor.now + .004, name, reply))

    def run(self, waketime):
        reactor = self.printer.reactor
        reactor.now = max(reactor.now, waketime)
        for item in [p for p in self.pending if p[0] <= reactor.now]:
            self.pending.remove(item)
            self.printer.send_event("cl:" + item[1], item[2])
        while reactor.callbacks:
            reactor.callbacks.pop(0)(reactor.now)


def x_arm_script(printer):
    """QIDI's X arm script: homing state to both drivers, then X's mode."""
    def run():
        for addr, fun in ((1, 0x55), (3, 0x55), (1, 0x56)):
            body = [0xfa, addr, fun, 1]
            printer.cl.send_command(addr, bytes(body + [sum(body) & 0xff]))
        run.count += 1
    run.count = 0
    return run


class ArmTest(unittest.TestCase):
    def test_arms_once_both_drivers_confirm_and_the_detector_started(self):
        printer = GuardPrinter()
        drivers = Drivers(printer)
        run = x_arm_script(printer)
        with self.assertLogs(level="INFO") as logs:
            printer.guard.arm("x", run)
        self.assertEqual(run.count, 1)
        self.assertEqual(drivers.state["x"]["armed"], 1)
        self.assertTrue(any("X armed" in line and "starts 1 to 2" in line
                            for line in logs.output))
        self.assertEqual(printer.console.lines, [])
        # Only the homing driver is asked, before and after arming.
        self.assertEqual([f for f in drivers.frames if f[1] == 0xf2],
                         [("x", 0xf2)] * 2)

    def test_lost_frame_is_armed_again(self):
        # The Max 4 in the field: an X touch started with no reply to any of
        # its arm frames, and the driver never ended it.
        for lost in (("x", 0x55), ("y", 0x55), ("x", 0x56)):
            with self.subTest(lost=lost):
                printer = GuardPrinter()
                drivers = Drivers(printer)
                drivers.drop = [lost]
                run = x_arm_script(printer)
                with self.assertLogs(level="WARNING"):
                    printer.guard.arm("x", run)
                self.assertEqual(run.count, 2)
                self.assertEqual(drivers.state["x"]["armed"], 1)
                self.assertIn("Arming it again", printer.console.lines[0])
                self.assertIn("%s 0x%02X" % (lost[0].upper(), lost[1]),
                              printer.console.lines[0])

    def test_drivers_that_never_confirm_stop_homing_before_moving(self):
        printer = GuardPrinter()
        drivers = Drivers(printer)
        drivers.drop = [("x", 0x56)] * 2
        run = x_arm_script(printer)
        with self.assertRaisesRegex(CommandError,
                                    "X driver didn't confirm homing mode"
                                    r" \(no reply to X 0x56\), so homing X"
                                    " stopped before moving"), \
                self.assertLogs(level="WARNING"):
            printer.guard.arm("x", run)
        self.assertEqual(run.count, 2)

    def test_detector_that_fired_before_the_touch_is_armed_again(self):
        printer = GuardPrinter()
        drivers = Drivers(printer)
        drivers.fire_on_arm = True
        run = x_arm_script(printer)
        with self.assertRaisesRegex(CommandError, "fired before the touch"), \
                self.assertLogs(level="WARNING"):
            printer.guard.arm("x", run)
        self.assertEqual(run.count, 2)

    def test_an_arming_wait_wakes_at_the_reply_and_at_shutdown(self):
        printer = GuardPrinter()
        Drivers(printer)
        run = x_arm_script(printer)
        started = printer.reactor.now
        with self.assertLogs(level="INFO") as logs:
            printer.guard.arm("x", run)
        # Arm frames and two 0xF2 reads, each answered 4 ms later. Woken by
        # the replies, the whole arm takes a few of those, not a timeout.
        self.assertLess(printer.reactor.now - started, .05)
        self.assertTrue(any("replies in 4 ms" in line for line in logs.output))
        self.assertEqual(printer.guard.arming, 0)
        waiter = printer.guard.arm_waiter = printer.reactor.completion()
        printer.send_event("klippy:shutdown")
        self.assertTrue(waiter.test())
        self.assertIsNone(printer.guard.arm_waiter)

    def test_replies_nothing_waits_for_skip_the_reactor(self):
        # Every step-loss monitor read's reply reaches the guard too.
        printer = GuardPrinter()
        printer.send_event("cl:y", reply(ADDRS["y"], 0))
        self.assertEqual(printer.reactor.callbacks, [])
        printer.guard.arming = 1
        printer.send_event("cl:x", frame(ADDRS["x"], 0x56, 1))
        self.assertEqual(len(printer.reactor.callbacks), 1)
        printer.guard.arming = 0
        printer.begin("x")
        printer.send_event("cl:y", reply(ADDRS["y"], 0))
        self.assertEqual(len(printer.reactor.callbacks), 2)

    def test_driver_still_armed_is_disarmed_first(self):
        printer = GuardPrinter()
        drivers = Drivers(printer)
        drivers.state["x"]["armed"] = 1
        run = x_arm_script(printer)
        with self.assertLogs(level="INFO"):
            printer.guard.arm("x", run)
        self.assertEqual(run.count, 1)
        self.assertEqual(drivers.frames[:3],
                         [("x", 0xf2), ("x", 0x56, 2), ("x", 0xf2)])
        self.assertEqual(drivers.state["x"], {"armed": 1, "starts": 2,
                                              "fires": 0})

    def test_other_driver_firmware_is_checked_by_its_replies(self):
        printer = GuardPrinter()
        drivers = Drivers(printer, version="03.01.10.13")
        run = x_arm_script(printer)
        with self.assertLogs(level="INFO"):
            printer.guard.arm("x", run)
        self.assertNotIn(0xf2, [f[1] for f in drivers.frames])
        drivers.drop = [("y", 0x55)] * 2
        with self.assertRaisesRegex(CommandError, "no reply to Y 0x55"), \
                self.assertLogs(level="WARNING"):
            printer.guard.arm("x", run)

    def test_no_homing_while_a_motor_firmware_upgrade_runs(self):
        printer = GuardPrinter()
        Drivers(printer)
        printer.cl.upgrading = True
        run = x_arm_script(printer)
        with self.assertRaisesRegex(CommandError, "firmware upgrade is"
                                    " running, so homing X stopped"):
            printer.guard.arm("x", run)
        self.assertEqual(run.count, 0)

    def test_guard_off_or_no_closed_loop_just_arms(self):
        for printer in (GuardPrinter(variables={"vo_homing_guard": 0}),
                        GuardPrinter(closed_loop=False)):
            with self.subTest():
                drivers = Drivers(printer)
                drivers.drop = [("x", 0x56)] * 3
                run = x_arm_script(printer)
                printer.guard.arm("x", run)
                self.assertEqual(run.count, 1)


# ------------------------------------------------------------- homing fakes
class Toolhead:
    def __init__(self):
        self.position = [150., 150., 0., 0.]
        self.moves = []
        self.x_homes = []

    def get_position(self):
        return list(self.position)

    def set_position(self, newpos, homing_axes=()):
        self.position = list(newpos)

    def manual_move(self, newpos, speed):
        axis = HomingMove.axis
        self.moves.append((self.position[axis], newpos[axis]))
        self.position = [p if n is None else n
                         for p, n in zip(self.position, newpos)]

    def get_kinematics(self):
        return self

    # Kinematics: homing X leaves the toolhead at the X endstop.
    def home(self, homing_state):
        self.x_homes.append((homing_state.get_axes(), list(self.position)))
        self.position[0] = 392.


ARM = "SET_HOMING_STATE STEPPER=x VALUE=1"
RECOVER = "SET_HOMING_STATE STEPPER=x VALUE=2"


class Gcode:
    def __init__(self, fail_recover=False):
        self.scripts = []
        self.console = []
        self.fail_recover = fail_recover

    def run_script_from_command(self, script):
        self.scripts.append(script)
        if self.fail_recover and RECOVER in script:
            raise CommandError("Unable to set the drivers' homing state")

    def homing_scripts(self):
        """The arm and recover scripts run, in order."""
        return ["arm" if ARM in script else "recover"
                for script in self.scripts
                if ARM in script or RECOVER in script]

    def respond_raw(self, message):
        self.console.append(message)


class Guard:
    def __init__(self):
        self.last_stop = None
        self.arms = []
        # The arm (counting from 1) whose drivers don't confirm homing mode.
        self.fail_arm = None

    def arm(self, name, run_arm):
        run_arm()
        self.arms.append(name)
        if len(self.arms) == self.fail_arm:
            raise CommandError("The %s driver didn't confirm homing mode"
                               % name.upper())

    def take_stop(self):
        stop, self.last_stop = self.last_stop, None
        return stop


class HomingPrinter:
    command_error = CommandError

    def __init__(self, guard=True, fail_recover=False):
        self.toolhead = Toolhead()
        self.gcode = Gcode(fail_recover)
        self.guard = Guard()
        self.objects = {"toolhead": self.toolhead, "gcode": self.gcode}
        if guard:
            self.objects["vo_homing_guard"] = self.guard

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def lookup_objects(self, module=None):
        return []

    def send_event(self, event, *args):
        pass

    def is_shutdown(self):
        return False


class HomingMove:
    """Each touch: start, end, then how it ended. An int is the distance the
    driver ended it after; "guard" and "error" end it without a trigger."""

    outcomes = []
    touches = []
    axis = 0

    def __init__(self, printer, endstops, toolhead=None):
        self.printer = printer

    def homing_move(self, movepos, speed, probe_pos=False):
        toolhead = self.printer.toolhead
        axis = HomingMove.axis
        start, end = toolhead.position[axis], movepos[axis]
        outcome = HomingMove.outcomes.pop(0)
        HomingMove.touches.append((start, end))
        if outcome in ("guard", "silent"):
            self.printer.guard.last_stop = (
                "Stopped homing %s because %s." % ("XY"[axis], outcome),
                outcome == "guard")
            raise CommandError("No trigger on %s after full movement"
                               % "xy"[axis])
        if outcome == "error":
            raise CommandError("Communication timeout during homing")
        # A touch whose move runs out before the frame: the driver sees the
        # motor slow down at the end of the move and ends it there.
        outcome = min(outcome, abs(end - start) - 2.)
        epos = list(toolhead.position)
        epos[axis] = start + math.copysign(outcome, end - start)
        return epos


class Endstopish:
    def home_zero(self):
        pass


# Max 4 axes: X homes to the right end at 392, Y to the front at -1.
AXES = {
    "x": dict(index=0, rail="stepper_x", range=(-2., 392.), endstop=392.,
              positive_dir=True),
    "y": dict(index=1, rail="stepper_y", range=(-5., 410.), endstop=-1.,
              positive_dir=False),
}


def home(source, outcomes, axis="x", guard=True, fail_recover=False,
         setup=None):
    a = AXES[axis]
    module = load_source("qidi_homing", REPO_ROOT / source)
    module.HomingMove = HomingMove
    HomingMove.outcomes = list(outcomes)
    HomingMove.touches = []
    HomingMove.axis = a["index"]
    printer = HomingMove.printer = HomingPrinter(guard=guard,
                                                fail_recover=fail_recover)
    if setup is not None:
        setup(printer)
    homing = module.Homing(printer)
    rail = types.SimpleNamespace(get_name=lambda: a["rail"],
                                 get_range=lambda: a["range"])
    hi = types.SimpleNamespace(positive_dir=a["positive_dir"],
                               retract_dist=20., retract_speed=500., speed=65.,
                               second_homing_speed=55., tolerance=1.,
                               retries=10)
    # QIDI's force position: 1.5 times the axis before the endstop.
    low, high = a["range"]
    forcepos = [None, None, None, None]
    movepos = [None, None, None, None]
    forcepos[a["index"]] = (a["endstop"] - 1.5 * (a["endstop"] - low)
                            if a["positive_dir"]
                            else a["endstop"] + 1.5 * (high - a["endstop"]))
    movepos[a["index"]] = a["endstop"]
    endstops = [(Endstopish(), axis)]
    try:
        homing.xy_home_second_genera([rail], forcepos, movepos, hi, endstops,
                                     endstops[0][0])
    finally:
        printer.touches = list(HomingMove.touches)
    return printer


class GuardedHomingTest(unittest.TestCase):
    def test_touches_drive_no_further_than_the_axis(self) -> None:
        for source in HOMING_SOURCES:
            with self.subTest(source=source):
                printer = home(source, [150, 20])
                lengths = [end - start for start, end in printer.touches]
                self.assertEqual(lengths, [400., 400.])

    def test_touch_ended_early_by_the_driver_is_homed_again(self) -> None:
        # Seen on a Max 4 with QIDI's homing: the driver ends the first touch
        # in the middle of the bed, and the next touch has to reach the frame
        # for the check to send it round again.
        for source in HOMING_SOURCES:
            with self.subTest(source=source):
                printer = home(source, [25, 369, 20, 20])
                self.assertEqual(len(printer.touches), 4)

    def test_stopped_touch_backs_off_and_homes_again(self) -> None:
        for source in HOMING_SOURCES:
            with self.subTest(source=source):
                printer = home(source, ["guard", 20, 20])
                self.assertEqual(len(printer.touches), 3)
                # Backed off 20 mm from the end of the axis, then touched again.
                self.assertEqual(printer.toolhead.moves[0], (392., 372.))
                self.assertEqual(
                    sum("SET_HOMING_MODE STEPPER=x VALUE=1" in script
                        for script in printer.gcode.scripts), 3)
                self.assertTrue(any("Backing off and homing X again" in line
                                    for line in printer.gcode.console))

    def test_silent_drivers_fail_homing_without_another_touch(self) -> None:
        for source in HOMING_SOURCES:
            with self.subTest(source=source):
                with self.assertRaisesRegex(CommandError, "because silent"):
                    home(source, [150, "silent"])
                self.assertEqual(len(HomingMove.touches), 2)

    def test_second_stop_fails_homing(self) -> None:
        for source in HOMING_SOURCES:
            with self.subTest(source=source):
                with self.assertRaisesRegex(CommandError, "happened twice"):
                    home(source, [150, "guard", "guard"])

    def test_y_stopped_twice_homes_x_then_y_again(self) -> None:
        # Seen on a Max 4: Y homing from the front left runs into the
        # filament cutter, and moving the toolhead to the right clears it.
        for source in HOMING_SOURCES:
            with self.subTest(source=source):
                printer = home(source, ["guard", "guard", 20, 20], axis="y")
                self.assertEqual(len(printer.touches), 4)
                # X homed once, after Y backed off from what stopped it.
                [(axes, at)] = printer.toolhead.x_homes
                self.assertEqual(axes, [0])
                self.assertEqual(at[1], 19.)
                # Y touched from the full axis length again, and X kept the
                # position homing X gave it.
                start, end = printer.touches[2]
                self.assertEqual(start - end, 421.)
                self.assertEqual(printer.toolhead.position[:2], [392., -1.])
                self.assertTrue(any("homing X" in line
                                    for line in printer.gcode.console))

    def test_homing_x_clears_y_only_once(self) -> None:
        cases = (
            (["guard", "guard", "guard"], "again after homing X"),
            (["guard", "guard", 20, "guard", "guard"], "happened twice"),
        )
        for source in HOMING_SOURCES:
            for outcomes, error in cases:
                with self.subTest(source=source, outcomes=outcomes):
                    with self.assertRaisesRegex(CommandError, error):
                        home(source, outcomes, axis="y")
                    self.assertEqual(len(HomingMove.touches), len(outcomes))

    def test_every_touch_leaves_the_drivers_in_working_mode(self) -> None:
        # QIDI's homing arms the drivers before each touch and sets them back
        # to working mode after it; a touch that raised skipped that, leaving
        # both on their homing current and stall detection armed.
        cases = (
            ("x", [150, 20]),
            ("x", ["error"]),
            ("x", [150, "error"]),
            ("x", ["guard", "error"]),
            ("x", [150, "silent"]),
            ("x", [150, "guard", "guard"]),
            ("y", ["guard", "guard", "guard"]),
        )
        for source in HOMING_SOURCES:
            for axis, outcomes in cases:
                with self.subTest(source=source, axis=axis, outcomes=outcomes):
                    try:
                        home(source, outcomes, axis=axis)
                    except CommandError:
                        pass
                    self.assertEqual(len(HomingMove.touches), len(outcomes))
                    # Each arm is followed by exactly one recover, whether the
                    # touch succeeded or raised.
                    scripts = HomingMove.printer.gcode.homing_scripts()
                    self.assertEqual(scripts,
                                     ["arm", "recover"] * len(outcomes))

    def test_every_arm_goes_through_the_guard(self) -> None:
        cases = (("x", [150, 20]), ("x", ["guard", 20, 20]),
                 ("y", ["guard", "guard", 20, 20]))
        for source in HOMING_SOURCES:
            for axis, outcomes in cases:
                with self.subTest(source=source, axis=axis, outcomes=outcomes):
                    printer = home(source, outcomes, axis=axis)
                    self.assertEqual(printer.guard.arms,
                                     [axis] * len(outcomes))

    def test_unconfirmed_arm_stops_homing_before_the_touch(self) -> None:
        for source in HOMING_SOURCES:
            for fail_arm in (1, 2, 3):
                with self.subTest(source=source, fail_arm=fail_arm):
                    def setup(printer, fail_arm=fail_arm):
                        printer.guard.fail_arm = fail_arm
                    with self.assertRaisesRegex(CommandError,
                                                "didn't confirm homing mode"):
                        home(source, ["guard", 20, 20], setup=setup)
                    # The touch after the failed arm never started, and the
                    # drivers went back to working mode.
                    self.assertEqual(len(HomingMove.touches), fail_arm - 1)
                    scripts = HomingMove.printer.gcode.homing_scripts()
                    self.assertEqual(scripts[-1], "recover")

    def test_recover_failure_keeps_the_touch_error(self) -> None:
        for source in HOMING_SOURCES:
            with self.subTest(source=source):
                with self.assertRaisesRegex(CommandError,
                                            "Communication timeout"), \
                        self.assertLogs(level="ERROR"):
                    home(source, ["error"], fail_recover=True)

    def test_other_homing_errors_are_unchanged(self) -> None:
        for source in HOMING_SOURCES:
            for guard in (True, False):
                with self.subTest(source=source, guard=guard):
                    with self.assertRaisesRegex(CommandError,
                                                "Communication timeout"):
                        home(source, ["error"], guard=guard)


if __name__ == "__main__":
    unittest.main()


# --------------------------------------------------------------- home shift
class ShiftStepper:
    def __init__(self, name, steps=0):
        self.name = name
        self.steps = steps

    def get_name(self):
        return self.name

    def get_rotation_distance(self):
        return 39., 200

    def get_step_dist(self):
        return 0.01

    def get_mcu_position(self):
        return self.steps

    def mcu_to_commanded_position(self, steps):
        a, b = self.toolhead.position[:2]
        return a + b if self.name == "stepper_x" else a - b


class ShiftDriver:
    """A TMC2240 whose microstep counter follows its motor's steps, 8 a microstep."""

    def __init__(self, stepper):
        self.stepper = stepper
        self.reads = 0
        self.unreadable = self.unsettled = False
        self.fields = types.SimpleNamespace(get_field=lambda name, value: value)
        self.mcu_tmc = types.SimpleNamespace(get_register=self._register)

    def _register(self, name):
        self.reads += 1
        if self.unreadable:
            raise CommandError("Unable to read register MSCNT")
        return (4 + 8 * self.stepper.steps + (self.reads if self.unsettled else 0)) % 1024


class ShiftKinematics:
    """CoreXY, as Klipper's corexy.py: A = X + Y, B = X - Y."""

    def __init__(self):
        self.steppers = [ShiftStepper("stepper_x"), ShiftStepper("stepper_y"),
                         ShiftStepper("stepper_z")]

    def get_steppers(self):
        return self.steppers

    def calc_position(self, positions):
        a, b = positions["stepper_x"], positions["stepper_y"]
        return [0.5 * (a + b), 0.5 * (a - b), positions["stepper_z"]]

    def drive(self, dx, dy):
        """Turn the motors to move the toolhead dx, dy mm."""
        self.steppers[0].steps += round((dx + dy) / 0.01)
        self.steppers[1].steps += round((dx - dy) / 0.01)


class ShiftToolhead:
    def __init__(self, kinematics):
        self.kinematics = kinematics
        for stepper in kinematics.steppers:
            stepper.toolhead = self
        self.position = [0., 0., 0., 0.]
        self.homed_axes = ""
        self.flushes = 0

    def get_kinematics(self):
        return self.kinematics

    def get_position(self):
        return list(self.position)

    def get_status(self, eventtime):
        return {"homed_axes": self.homed_axes}

    def flush_step_generation(self):
        self.flushes += 1


class ShiftGcmd:
    error = CommandError

    def __init__(self, **params):
        self.params = params

    def get(self, name, default=None):
        return self.params.get(name, default)


class HomeShiftTest(unittest.TestCase):
    """Valve Oil's Max 4 homing marks the toolhead before an X/Y home and
    reports each axis once it is homed and backed off."""

    def setUp(self):
        self.printer = GuardPrinter()
        self.kin = ShiftKinematics()
        self.toolhead = ShiftToolhead(self.kin)
        self.printer.objects["toolhead"] = self.toolhead
        self.commands = self.printer.console.commands

    def mark(self, axes="XY", made_up=None):
        params = {"AXES": axes}
        if made_up is not None:
            params["MADE_UP"] = made_up
        self.commands["_VO_HOME_SHIFT_MARK"](ShiftGcmd(**params))

    def report(self, axis):
        with self.assertLogs(level="INFO") as logs:
            self.commands["_VO_HOME_SHIFT_REPORT"](ShiftGcmd(AXIS=axis))
        return "\n".join(logs.output)

    def home(self, axes, found, start=(135., 403.), made_up="XY", fail=None, moved_to=None):
        """Home the axes with the toolhead at start in Klipper's position and
        at found in fact: each home drives it from there to its axis's
        backed-off home position, and Klipper's position is then right. The
        home of axis `fail` fails before its report. The moves before it end
        at start, or at moved_to, from where Klipper's position is then set to
        start without a step."""
        at = self.toolhead.position[:2]
        self.kin.drive(*(end - begin for end, begin in zip(moved_to or start, at)))
        self.toolhead.position[:2] = start
        self.mark("".join(sorted(axes)), made_up)
        # Homing sets made-up positions on the way; only the motors count.
        for index, axis in enumerate("XY"):
            if axis in axes or axis in made_up:
                self.toolhead.position[index] = 150.
        lines = {}
        homes = {"Y": (1, 373.), "X": (0, 368.)}
        for axis in axes:
            if axis == fail:
                self.toolhead.homed_axes = "xy"
                return lines
            index, target = homes[axis]
            move = [0., 0.]
            move[index] = target - found[index]
            self.kin.drive(*move)
            self.toolhead.position[index] = target
            lines[axis] = self.report(axis)
        self.toolhead.homed_axes = "".join(
            sorted(set(self.toolhead.homed_axes) | {a.lower() for a in axes}))
        return lines

    def test_home_finding_the_toolhead_where_klipper_had_it_reports_zero(self):
        self.home("YX", found=(135., 403.))
        lines = self.home("YX", found=(135., 403.))
        self.assertIn("Y home found the toolhead at Y=403.000 where Klipper"
                      " had Y=403.000, +0.000 mm off", lines["Y"])
        self.assertIn("X home found the toolhead at X=135.000 where Klipper"
                      " had X=135.000, +0.000 mm off", lines["X"])
        self.assertTrue(self.toolhead.flushes)

    def test_toolhead_off_from_klipper_is_reported_per_axis(self):
        self.home("YX", found=(135., 403.))
        lines = self.home("YX", found=(135.78, 402.61))
        self.assertIn("found the toolhead at Y=402.610 where Klipper had"
                      " Y=403.000, -0.390 mm off", lines["Y"])
        self.assertIn("found the toolhead at X=135.780 where Klipper had"
                      " X=135.000, +0.780 mm off", lines["X"])

    def test_first_home_has_nothing_to_compare(self):
        lines = self.home("YX", found=(135., 403.))
        self.assertIn("Y home, no earlier Y home to compare with", lines["Y"])
        self.assertIn("X home, no earlier X home to compare with", lines["X"])

    def test_axis_made_up_by_an_x_only_home_is_not_compared(self):
        self.home("YX", found=(135., 403.))
        self.home("X", found=(135., 403.))
        lines = self.home("YX", found=(135., 403.))
        self.assertIn("no earlier Y home", lines["Y"])
        self.assertIn("+0.000 mm off", lines["X"])

    def test_axis_an_x_only_home_leaves_alone_is_compared(self):
        # The Plus 5 and Smart 5 home X alone without touching Y's position.
        self.home("YX", found=(135., 403.), made_up="")
        self.home("X", found=(135., 403.), made_up="")
        lines = self.home("YX", found=(135., 403.), made_up="")
        self.assertIn("+0.000 mm off", lines["Y"])
        self.assertIn("+0.000 mm off", lines["X"])

    def test_axis_whose_home_failed_is_not_compared(self):
        self.home("YX", found=(135., 403.))
        self.home("YX", found=(135., 403.), fail="X")
        lines = self.home("YX", found=(135., 403.))
        self.assertIn("+0.000 mm off", lines["Y"])
        self.assertIn("no earlier X home", lines["X"])

    def test_other_axes_are_refused_at_the_mark(self):
        with self.assertRaises(CommandError):
            self.mark("XZ")

    def test_the_next_prints_home_says_how_far_off_the_last_one_ended(self):
        """A print's end turns the motors off, so the next print's home was compared with nothing, and a print that
        ended a cycle off where Klipper had it left no line. On a Plus 5 whose resumed print came out shifted, that
        took working back from step counts: the toolhead parked at X77 stood at X76.1."""
        self.home("YX", found=(135., 403.), made_up="")
        # The print's moves end at the park, and a motor that slipped on the way leaves the steps as they are.
        self.toolhead.homed_axes = ""
        lines = self.home("YX", found=(76.12, 338.), start=(77., 338.), made_up="")
        self.assertIn("X home found the toolhead at X=76.120 where Klipper had X=77.000, -0.880 mm off, with the motors"
                      " off in between", lines["X"])
        self.assertIn("+0.000 mm off, with the motors off in between", lines["Y"])

    SET_SINCE = ("X home found the toolhead at X=%.3f, %+.3f mm off from where the steps since the last X home put it%s."
                 " Klipper's position was set since then and had X=%.3f")

    def test_a_made_up_position_is_never_given_as_an_offset(self):
        """A move without homing and QIDI's resume set a position that says nothing about where the toolhead is, and
        SET_KINEMATIC_POSITION counts it as homed. The steps since the last home do say."""
        off = ", with the motors off in between"
        for motors_off, homed_axes, between in ((True, "", off), (True, "xyz", off), (False, "xyz", "")):
            with self.subTest(motors_off=motors_off, homed_axes=homed_axes):
                self.setUp()
                self.home("YX", found=(135., 403.), made_up="")
                if motors_off:
                    self.printer.send_event("stepper_enable:motor_off")
                self.toolhead.homed_axes = homed_axes
                lines = self.home("YX", found=(134.61, 403.), start=(45., 403.), moved_to=(135., 403.),
                                  made_up="")
                self.assertIn(self.SET_SINCE % (134.61, -.39, between, 45.), lines["X"])
                self.assertIn("Y home found the toolhead at Y=403.000 where Klipper had Y=403.000, +0.000 mm off"
                              + between, lines["Y"])
                # The home puts Klipper's position right and the motors are on again.
                lines = self.home("YX", found=(135., 403.), made_up="")
                self.assertTrue(lines["X"].splitlines()[0].endswith("had X=135.000, +0.000 mm off"), lines["X"])

    def test_a_step_loss_correction_leaves_the_slip_to_the_next_home(self):
        """VO_STEP_LOSS_CORRECT moves Klipper's position by the cycles the monitor counted. The next home says how far
        the toolhead really slipped, and where the correction had put it, also once the print's end has turned the
        motors off. That line was left out."""
        for motors_off in (False, True):
            with self.subTest(motors_off=motors_off):
                self.setUp()
                self.home("YX", found=(135., 403.), made_up="")
                if motors_off:
                    self.printer.send_event("stepper_enable:motor_off")
                    self.toolhead.homed_axes = ""
                # The steps say X135, and the toolhead slipped 0.78 mm short, which the correction took off.
                lines = self.home("YX", found=(134.22, 403.), start=(134.22, 403.),
                                  moved_to=(135., 403.), made_up="")
                self.assertIn(self.SET_SINCE % (134.22, -.78, ", with the motors off in between" if motors_off else "",
                                                134.22), lines["X"])

    def test_an_axis_whose_report_failed_is_not_compared(self):
        self.home("YX", found=(135., 403.), made_up="")
        self.mark(made_up="")
        with mock.patch.object(self.kin, "calc_position", side_effect=ValueError("no position")):
            self.assertIn("home shift report failed", self.report("X"))
        self.report("Y")
        lines = self.home("YX", found=(135., 403.), made_up="")
        self.assertIn("no earlier X home", lines["X"])
        self.assertNotIn("no earlier", lines["Y"])

    def test_a_home_whose_motors_were_off_before_the_one_before_it_says_nothing_of_them(self):
        self.home("YX", found=(135., 403.), made_up="")
        self.printer.send_event("stepper_enable:motor_off")
        self.home("YX", found=(135., 403.), start=(368., 373.), made_up="")
        self.assertNotIn("motors off", "".join(self.home("YX", found=(368., 373.), start=(368., 373.),
                                                         made_up="").values()))

    def drivers(self):
        drivers = [ShiftDriver(stepper) for stepper in self.kin.steppers[:2]]
        for driver in drivers:
            self.printer.objects["tmc2240 " + driver.stepper.name] = driver
        return drivers

    def test_each_home_logs_both_motors_at_one_standstill(self):
        """The counter, the steps, and where Klipper commands the motor together place one home against another across a
        power loss. The home's own motor alone doesn't, since the other moves too."""
        drivers = self.drivers()
        self.toolhead.position[:2] = (135., 403.)
        with self.assertLogs(level="INFO") as logs:
            self.mark(made_up="")
        self.assertIn("before homing: stepper_x counter 4, step 0, commanded 538.0000 mm; stepper_y counter 4, step 0,"
                      " commanded -268.0000 mm", "\n".join(logs.output))
        self.kin.drive(0., -30.)
        self.toolhead.position[1] = 373.
        self.assertIn("after the Y home: stepper_x counter 580, step -3000, commanded 508.0000 mm; stepper_y counter"
                      " 452, step 3000, commanded -238.0000 mm", self.report("Y"))
        # Two reads each at the mark and at the report, and none otherwise.
        self.assertEqual([driver.reads for driver in drivers], [4, 4])

    def test_motors_without_a_counter_log_their_steps(self):
        line = self.home("YX", found=(135., 403.))["X"]
        self.assertRegex(line, r"after the X home: stepper_x step -?\d+, commanded .* stepper_y step -?\d+, commanded ")
        self.assertNotIn("counter", line)

    def test_a_driver_that_cant_be_read_doesnt_fail_a_home(self):
        for fault in ("unreadable", "unsettled"):
            with self.subTest(fault=fault):
                self.setUp()
                self.home("YX", found=(135., 403.), made_up="")
                setattr(self.drivers()[1], fault, True)
                lines = self.home("YX", found=(135.78, 403.), made_up="")
                self.assertIn("+0.780 mm off", lines["X"])
                # The other motor's line and this one's steps are still there.
                self.assertRegex(lines["X"], r"after the X home: stepper_x counter \d+, step -?\d+, commanded \S+ mm; "
                                             r"stepper_y counter not read \(.+\), step -?\d+, commanded \S+ mm")

    def test_report_without_a_mark_logs_nothing(self):
        handler = self.commands["_VO_HOME_SHIFT_REPORT"]
        with self.assertNoLogs(level="INFO"):
            handler(ShiftGcmd(AXIS="X"))

    def test_other_axes_are_refused(self):
        with self.assertRaises(CommandError):
            self.commands["_VO_HOME_SHIFT_REPORT"](ShiftGcmd(AXIS="Z"))

    def test_every_printers_homing_marks_before_positions_change_and_reports_after_back_off(self):
        for printer, made_up in (("max4", " MADE_UP=XY"), ("plus5", ""), ("smart5", ""), ("q2", "")):
            with self.subTest(printer=printer):
                text = (REPO_ROOT / "installer/klipper/printers" / printer / "homing.cfg").read_text()
                override = text.split("[homing_override]")[1]
                mark = override.index("_VO_HOME_SHIFT_MARK AXES={shift_axes}%s\n" % made_up)
                for first_change in ("_VO_PREP_XY_HOME", "_VO_HOME_Y_AND_BACKOFF", "_VO_HOME_X_AND_BACKOFF"):
                    self.assertLess(mark, override.index("\n      " + first_change))
                for axis in "YX":
                    macro = text.split("[gcode_macro _VO_HOME_%s_AND_BACKOFF]" % axis)[1]
                    lines = [line.strip() for line in macro.split("\n[")[0].splitlines()
                             if line.strip()]
                    self.assertEqual(lines[-2:], ["M400", "_VO_HOME_SHIFT_REPORT AXIS=%s" % axis])


class HomesLogTest(unittest.TestCase):
    """vo_homes.log, the X/Y homes' own log. A print that carried on beside its part after a power loss was reported with
    the homes at its start gone from the bundle's part of klippy.log, so these lines have a file that keeps weeks of
    them. It is written while the printer homes, just before the power may go, on storage that can be full, slow, or
    gone."""

    def setUp(self):
        self.logs = temp_path("vo-homes-")
        self.path = self.logs / "vo_homes.log"

    def printer(self):
        """A printer that has started, with a toolhead that can home."""
        printer = GuardPrinter(log_file=self.logs / "klippy.log")
        printer.objects["toolhead"] = ShiftToolhead(ShiftKinematics())
        return printer

    def home(self, printer, axes="YX"):
        commands = printer.console.commands
        commands["_VO_HOME_SHIFT_MARK"](ShiftGcmd(AXES="XY"))
        for axis in axes:
            commands["_VO_HOME_SHIFT_REPORT"](ShiftGcmd(AXIS=axis))

    @staticmethod
    def written(printer):
        """Wait for the lines so far, however long this machine's disk takes."""
        writer = printer.guard.home_shift.log.writer
        if writer is not None:
            writer.join()

    def lines(self, path=None):
        return (path or self.path).read_text(encoding="utf-8").splitlines()

    def test_klippers_start_line_tells_a_power_cut_from_a_restart(self):
        """The same resume runs after both. The printer's own uptime is short only after a power cut."""
        for uptime in (41.4, 90061.2):
            with mock.patch.object(homing_guard.time, "monotonic", return_value=uptime):
                self.written(self.printer())
        self.assertEqual([line[20:].split(":")[0] for line in self.lines()],
                         ["Klipper ready 41 s after the printer started",
                          "Klipper ready 90061 s after the printer started"])

    def test_the_two_files_hold_weeks_of_homes(self):
        """The rotated copy alone holds 300 of the longest homes, a Plus 5's: X and Y twice each, with counters."""
        printer = self.printer()
        self.written(printer)
        kin = printer.objects["toolhead"].kinematics
        for stepper in kin.steppers[:2]:
            stepper.steps = -123456
            driver = printer.objects["tmc2240 " + stepper.name] = ShiftDriver(stepper)
            driver.fields.get_field = lambda name, value: 1016
        printer.objects["toolhead"].position[:2] = [-100., 325.]
        self.home(printer, "YXYX")
        self.written(printer)
        before = self.path.stat().st_size
        printer.send_event("stepper_enable:motor_off")
        printer.objects["toolhead"].position[:2] = [-110., 335.]
        printer.send_event("print_stats:printer_stats_changed", "standby", "printing")
        self.home(printer, "YXYX")
        self.written(printer)
        home = self.path.stat().st_size - before
        self.assertIn("with the motors off in between. Klipper's position was set", self.lines()[-2])
        self.assertIn("counter 1016, step -123456", self.lines()[-1])
        self.assertGreaterEqual(homing_guard.HOMES_LOG_BYTES, 300 * home)

    def test_a_restarted_klippers_log_waits_for_the_last_ones_thread(self):
        """RESTART makes a new log in the same process. Both moving a full file aside at once would lose the copy."""
        syncing, go, syncs = threading.Event(), threading.Event(), []

        def held_sync(handle):
            syncs.append(threading.current_thread())
            syncing.set()
            go.wait(60.)
        self.addCleanup(go.set)
        with mock.patch.object(homing_guard.os, "fsync", held_sync):
            first = self.printer().guard.home_shift.log.writer
            self.assertTrue(syncing.wait(60.))
            second = self.printer().guard.home_shift.log.writer
            second.join(.3)
            self.assertEqual(syncs, [first])
            go.set()
            second.join()
            self.assertEqual(syncs, [first, second])
        self.assertEqual(len(self.lines()), 2)

    def test_klippers_end_waits_for_the_last_lines(self):
        go = threading.Event()
        self.addCleanup(go.set)
        with mock.patch.object(homing_guard.os, "fsync", lambda handle: go.wait(60.)), \
                mock.patch.object(homing_guard, "HOMES_LOG_END_WAIT", 60.):
            printer = self.printer()
            threading.Timer(.1, go.set).start()
            printer.send_event("klippy:disconnect")
            self.assertTrue(go.is_set())
            self.assertIsNone(printer.guard.home_shift.log.writer)

    def test_a_print_a_power_cut_and_its_resume_read_from_the_file_alone(self):
        printer = self.printer()
        sdcard = printer.objects["virtual_sdcard"] = types.SimpleNamespace(_printer_off_power_resume=None)
        with self.assertLogs(level="INFO") as klippy_log:
            printer.send_event("print_stats:printer_stats_changed", "standby", "printing")
            self.home(printer)
            # A pause and its end start nothing.
            printer.send_event("print_stats:printer_stats_changed", "printing", "paused")
            printer.send_event("print_stats:printer_stats_changed", "paused", "printing")
            self.written(printer)
        printer = self.printer()
        # QIDI's virtual_sdcard holds its restore while it tells of the print's start, and runs it next.
        sdcard = printer.objects["virtual_sdcard"] = types.SimpleNamespace(_printer_off_power_resume=lambda: None)
        printer.send_event("print_stats:printer_stats_changed", "standby", "printing")
        sdcard._printer_off_power_resume = None
        self.home(printer)
        self.written(printer)

        homes = [r"before homing: stepper_x step -?\d+, commanded \S+ mm; stepper_y step -?\d+, commanded \S+ mm",
                 r"Y home, no earlier Y home to compare with", r"after the Y home: stepper_x step .*",
                 r"X home, no earlier X home to compare with", r"after the X home: stepper_x step .*"]
        ready = r"Klipper ready \d+ s after the printer started: " \
                r"stepper_x 0\.00609375 mm a step, stepper_y 0\.00609375 mm a step"
        wanted = [ready, "print starts", *homes, ready, "print resumes from its saved state", *homes]
        lines = self.lines()
        self.assertEqual(len(lines), len(wanted), lines)
        for line, pattern in zip(lines, wanted):
            self.assertRegex(line, r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d %s$" % pattern)
        # klippy.log has them too.
        self.assertEqual([line.split("vo_homing_guard: ")[1] for line in klippy_log.output],
                         [line[20:] for line in lines[1:7]])

    def test_a_full_log_moves_to_one_copy_and_the_two_stay_small(self):
        self.path.write_text("older\n" * (homing_guard.HOMES_LOG_BYTES // 6 + 1), encoding="utf-8")
        printer = self.printer()
        self.written(printer)
        self.assertEqual(sorted(os.listdir(self.logs)), ["vo_homes.log", "vo_homes.log.1"])
        self.assertEqual(set(self.lines(self.logs / "vo_homes.log.1")), {"older"})
        self.assertEqual(len(self.lines()), 1)
        with mock.patch.object(homing_guard, "HOMES_LOG_BYTES", 4000):
            for _ in range(40):
                self.home(printer)
                self.written(printer)
        self.assertEqual(sorted(os.listdir(self.logs)), ["vo_homes.log", "vo_homes.log.1"])
        for name in ("vo_homes.log", "vo_homes.log.1"):
            self.assertLess((self.logs / name).stat().st_size, 4000 + 1300)
        # The newest home is there whole, across the two.
        both = self.lines(self.logs / "vo_homes.log.1") + self.lines()
        self.assertIn("after the X home", both[-1])
        self.assertIn("before homing", both[-5])

    def test_each_line_is_synced_to_the_disk_off_klippers_main_thread(self):
        """The storage can take seconds, and a home waits for nothing. Lines written meanwhile are kept in order."""
        synced, first, go = [], threading.Event(), threading.Event()
        sync = os.fsync

        def slow_sync(handle):
            synced.append(threading.current_thread())
            first.set()
            self.assertTrue(go.wait(10.))
            sync(handle)
        with mock.patch.object(homing_guard.os, "fsync", slow_sync):
            printer = self.printer()
            self.addCleanup(go.set)
            self.assertTrue(first.wait(10.))
            for _ in range(3):
                self.home(printer)
            self.assertEqual(len(synced), 1)
            go.set()
            self.written(printer)
        self.assertNotIn(threading.current_thread(), synced)
        self.assertEqual(len(synced), 2)
        lines = self.lines()
        self.assertEqual(len(lines), 1 + 3 * 5)
        self.assertEqual([i for i, line in enumerate(lines) if "before homing" in line], [1, 6, 11])

    def test_a_disk_that_never_answers_holds_up_neither_homes_nor_klippers_end(self):
        go = threading.Event()
        self.addCleanup(go.set)
        with mock.patch.object(homing_guard.os, "fsync", lambda handle: go.wait(30.)), \
                mock.patch.object(homing_guard, "HOMES_LOG_END_WAIT", .05):
            printer = self.printer()
            for _ in range(100):
                self.home(printer)
            self.assertLessEqual(len(printer.guard.home_shift.log.waiting), homing_guard.HOMES_LOG_WAITING)
            printer.send_event("klippy:disconnect")
            self.assertFalse(go.is_set())
            go.set()
            printer.guard.home_shift.log.writer.join(10.)

    def test_a_log_that_cant_be_written_costs_only_its_lines(self):
        def full(*args, **kwargs):
            raise OSError(errno.ENOSPC, "No space left on device")
        faults = {
            "no logs folder": lambda: mock.patch.object(homing_guard, "HOMES_LOG", "gone/vo_homes.log"),
            "a folder in its place": lambda: mock.patch.object(homing_guard, "HOMES_LOG", "folder"),
            "a full disk": lambda: mock.patch.object(homing_guard.os, "fsync", full),
            "no thread": lambda: mock.patch.object(homing_guard.threading.Thread, "start", side_effect=RuntimeError),
        }
        (self.logs / "folder").mkdir()
        for name, fault in faults.items():
            with self.subTest(fault=name), self.assertLogs(level="INFO") as klippy_log:
                with fault():
                    printer = self.printer()
                    self.written(printer)
                    for _ in range(3):
                        self.home(printer)
                        self.written(printer)
                output = "\n".join(klippy_log.output)
                self.assertEqual(output.count("after the X home"), 3)
                self.assertEqual(output.count("not written"), 1)
        # A log that can't be moved aside stops growing.
        self.path.write_text("older\n" * (homing_guard.HOMES_LOG_BYTES // 6 + 1), encoding="utf-8")
        size = self.path.stat().st_size
        with mock.patch.object(homing_guard.os, "replace", full), self.assertLogs(level="WARNING"):
            self.written(self.printer())
        self.assertEqual(self.path.stat().st_size, size)

    def test_lines_are_written_again_once_the_disk_has_room(self):
        (self.logs / "vo_homes.log").mkdir()
        printer = self.printer()
        self.written(printer)
        (self.logs / "vo_homes.log").rmdir()
        self.home(printer)
        self.written(printer)
        self.assertEqual(len(self.lines()), 5)

    def test_a_line_a_power_cut_tore_ends_before_the_next(self):
        self.path.write_bytes(b"2026-12-28 21:34:07 after the X ho\0\0")
        self.written(self.printer())
        lines = self.lines()
        self.assertEqual(len(lines), 2)
        self.assertRegex(lines[1], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d Klipper ready ")

    def test_klipper_starts_where_the_motors_cant_be_read(self):
        with mock.patch.object(Stepper, "get_step_dist", side_effect=AttributeError("no such call")):
            self.written(self.printer())
        self.assertIn("step sizes not read", self.lines()[0])


class UnhomeTest(unittest.TestCase):
    """_VO_UNHOME on QIDI's Klipper, whose kinematics keep an empty range for
    an axis that isn't homed, and on Valve Oil's, which clears it itself."""

    def unhome(self, kin, axes):
        commands = {}
        gcode = types.SimpleNamespace(
            register_command=lambda name, handler, desc=None: commands.__setitem__(name, handler))
        toolhead = types.SimpleNamespace(get_kinematics=lambda: kin)
        objects = {"gcode": gcode, "toolhead": toolhead}
        printer = types.SimpleNamespace(lookup_object=lambda name, default=None: objects[name])
        homing_guard.HomedAxes(printer)
        commands["_VO_UNHOME"](ShiftGcmd(AXES=axes))

    def test_qidis_klipper_empties_the_axes_ranges(self):
        kin = types.SimpleNamespace(limits=[(0., 392.), (0., 410.), (0., 342.)])
        self.unhome(kin, "YZ")
        self.assertEqual(kin.limits, [(0., 392.), (1.0, -1.0), (1.0, -1.0)])

    def test_valve_oils_klipper_clears_them_itself(self):
        cleared = []
        kin = types.SimpleNamespace(clear_homing_state=cleared.append, limits=[(0., 1.)] * 3)
        self.unhome(kin, "Z")
        self.assertEqual(cleared, ["z"])

    def test_other_axes_are_refused(self):
        with self.assertRaises(CommandError):
            self.unhome(types.SimpleNamespace(limits=[(0., 1.)] * 3), "E")

    def test_a_klipper_that_cant_only_logs(self):
        """Homing restores its acceleration after this, so it never raises for the kinematics."""
        with self.assertLogs(level="WARNING"):
            self.unhome(types.SimpleNamespace(), "Z")


# ------------------------------------------------------- Z second home
# QIDI's Z homing touches the bed twice and compares the touches. Every copy of
# that loop, both QIDI Klipper variants and the Smart 5's, and Valve Oil's
# Klipper and its Smart 5 tree, stops after VO_Z_CHECKS pairs that disagree.
Z_SOURCES = HOMING_SOURCES + ("installer/klipper/qidi/homing-smart5.py",
                              "klipper/printers/smart5/klippy/extras/homing.py")


class ZToolhead:
    def __init__(self):
        self.position = [150., 150., 10., 0.]

    def get_position(self):
        return list(self.position)

    def set_position(self, newpos, homing_axes=()):
        self.position = list(newpos)

    def move(self, newpos, speed):
        self.position = list(newpos)

    manual_move = move

    def dwell(self, delay):
        pass


class ZProbe:
    """Each probing touch ends at the next Z in `touches`; the last homing
    move, which sets Z, isn't a probing touch."""

    def __init__(self, printer, endstops, toolhead=None):
        self.printer = printer

    def homing_move(self, movepos, speed, probe_pos=False):
        printer = self.printer
        if not probe_pos:
            printer.homed = True
            return list(movepos)
        printer.probes += 1
        epos = list(printer.toolhead.position)
        epos[2] = printer.touches.pop(0)
        return epos


class ZEndstop:
    def __init__(self):
        self.zeroed = 0

    def home_zero(self):
        self.zeroed += 1


def home_z(source, touches):
    module = load_source("qidi_homing_z", REPO_ROOT / source)
    module.HomingMove = ZProbe
    toolhead = ZToolhead()
    printer = types.SimpleNamespace(
        command_error=CommandError, toolhead=toolhead, touches=list(touches),
        probes=0, homed=False,
        lookup_object=lambda name, default=None: {"toolhead": toolhead}.get(
            name, types.SimpleNamespace()))
    homing = module.Homing(printer)
    hi = types.SimpleNamespace(retract_dist=10., retract_speed=10.,
                               second_homing_speed=5.)
    endstop = ZEndstop()
    error = None
    try:
        homing.home_second_genera([None], [None, None, -10., None],
                                  [None, None, 0., None], hi,
                                  [(endstop, "z")], endstop)
    except CommandError as e:
        error = str(e)
    return printer, endstop, error, module


class ZSecondHomeTest(unittest.TestCase):
    def test_touches_that_agree_home_z(self) -> None:
        for source in Z_SOURCES:
            with self.subTest(source=source):
                printer, endstop, error, _ = home_z(source, [0.10, 0.12])
                self.assertIsNone(error)
                self.assertEqual((printer.probes, printer.homed), (2, True))
                self.assertEqual(endstop.zeroed, 0)

    def test_touches_that_agree_after_qidis_rezero_home_z(self) -> None:
        # QIDI re-zeroes the sensor from the third pair that disagrees on.
        for source in Z_SOURCES:
            with self.subTest(source=source):
                touches = [0., .2] * 4 + [.1, .1]
                printer, endstop, error, _ = home_z(source, touches)
                self.assertIsNone(error)
                self.assertEqual((printer.probes, printer.homed), (10, True))
                self.assertEqual(endstop.zeroed, 2)

    def test_touches_that_never_agree_stop_homing(self) -> None:
        for source in Z_SOURCES:
            with self.subTest(source=source):
                printer, endstop, error, module = home_z(source, [0., .2] * 50)
                self.assertEqual(module.VO_Z_CHECKS, 10)
                self.assertEqual(printer.probes, 20)
                self.assertFalse(printer.homed)
                self.assertIn("disagreed by more than 0.03 mm 10 times in a"
                              " row, the last by 0.200 mm", error)
