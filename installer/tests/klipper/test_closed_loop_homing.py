"""X and Y homes with Valve Oil's closed_loop module: the tree's homing.py, the homing guard and closed_loop.py run
together on closed_loop_drivers.py's drivers, whose detectors end the touches."""
from __future__ import annotations

import types
import unittest

from installer.tests.helpers import load_source
from installer.tests.klipper.closed_loop_drivers import ADDRS, HARDWARE_1_3, VERSION_13, VERSION_15, Driver, Printer
from installer.tests.klipper.test_homing_guard import AXES, Endstop, Stepper, homing_guard
from installer.tests.klipper_fakes import KLIPPY

closed_loop = load_source("vo_test_closed_loop", KLIPPY / "extras/closed_loop.py")
OTHER = {"x": "y", "y": "x"}
MOTORS_OFF = "SET_STEPPER_ENABLE STEPPER=stepper_x ENABLE=0\nSET_STEPPER_ENABLE STEPPER=stepper_y ENABLE=0"
RIGHT = {"run_current": 1500, "home_current": 700, "microsteps": 32, "trigger": (400, 4), "tlr_error": 0}


class Toolhead:
    """A CoreXY toolhead that knows how far it really is from each axis's homing end."""

    def __init__(self, printer):
        self.printer, self.position = printer, [150., 150., 5., 0.]
        self.gap = {"x": 150., "y": 200.}
        self.moves = 0
        self.stops_at = None    # when the moves queued ahead are done
        self.steppers = [Stepper("stepper_" + axis) for axis in "xyz"]

    def get_kinematics(self):
        return self

    def get_steppers(self):
        return self.steppers

    def get_position(self):
        return list(self.position)

    def set_position(self, position, homing_axes=()):
        self.position = list(position)

    def moving(self):
        self.moves += 1
        for line in self.printer.objects["stepper_enable"].lines.values():
            line.set(True)

    def manual_move(self, position, speed):
        self.moving()
        for index, axis in enumerate(ADDRS):
            self.gap[axis] += abs(position[index] - self.position[index])
        self.position = list(position)

    def dwell(self, seconds):
        self.printer.reactor.pause(self.printer.reactor.monotonic() + seconds)

    def wait_moves(self):
        if self.stops_at is not None:
            self.printer.reactor.pause(self.stops_at)

    def flush_step_generation(self):
        pass

    def home(self, homing_state):
        for index in homing_state.get_axes():
            axis = AXES["xy"[index]]
            low, high = axis["range"]
            end, positive = axis["endstop"], axis["positive_dir"]
            endstop = Endstop([self.steppers[index]])
            endstop.home_zero = lambda: None
            rail = types.SimpleNamespace(
                get_name=lambda axis=axis: axis["rail"], get_range=lambda axis=axis: axis["range"],
                get_endstops=lambda endstop=endstop, axis=axis: [(endstop, axis["rail"])],
                get_homing_info=lambda positive=positive: types.SimpleNamespace(
                    positive_dir=positive, retract_dist=20., retract_speed=500., speed=65., second_homing_speed=55.,
                    tolerance=1., retries=10))
            force, move = [None] * 4, [None] * 4
            force[index] = end - 1.5 * (end - low) if positive else end + 1.5 * (high - end)
            move[index] = end
            homing_state.home_rails([rail], force, move)


class HomingMove:
    """A touch that the homing driver's detector ends at the end of the axis, as long as it was armed."""

    during = None    # called with the axis in the middle of each touch

    def __init__(self, printer, endstops, toolhead=None):
        self.printer, self.endstops, self.stepper_positions = printer, endstops, []

    def get_mcu_endstops(self):
        return [endstop for endstop, _ in self.endstops]

    def homing_move(self, movepos, speed, probe_pos=False):
        printer, reactor = self.printer, self.printer.reactor
        toolhead = printer.objects["toolhead"]
        [(endstop, name)] = self.endstops
        axis = name[-1]
        driver = printer.drivers[axis]
        endstop.trsync._trsync_trigger_cmd.sent.clear()
        printer.send_event("homing:homing_move_begin", self)
        printer.touches.append((axis, reactor.monotonic(), dict(driver.live), driver.armed))
        toolhead.moving()
        reactor.pause(reactor.monotonic() + .3)
        if self.during is not None:
            self.during(printer, axis)
        reactor.pause(reactor.monotonic() + .3)
        ended = driver.update().armed and driver.fault is None and not endstop.trsync._trsync_trigger_cmd.sent
        if ended:
            driver.fire()
            index = "xy".index(axis)
            sign = 1. if movepos[index] > toolhead.position[index] else -1.
            toolhead.position[index] += sign * toolhead.gap[axis]
            toolhead.gap[axis] = 0.
        printer.touch_ends.append(reactor.monotonic())
        printer.send_event("homing:homing_move_end", self)
        if not ended:
            raise printer.command_error("No trigger on %s after full movement" % name)
        return toolhead.get_position()


def load(printer=None, guard=True, during=None, sections=True, **options):
    printer = printer or Printer()
    printer.touches, printer.touch_ends = [], []
    toolhead = printer.objects["toolhead"] = Toolhead(printer)
    toolhead.get_status = lambda eventtime: {}
    homing = load_source("vo_test_closed_loop_homing", KLIPPY / "extras/homing.py")
    homing.HomingMove = type("HomingMove", (HomingMove,), {"during": staticmethod(during) if during else None})
    printer.load(homing, "homing")
    printer.objects["save_variables"] = types.SimpleNamespace(
        get_status=lambda eventtime: {"variables": {homing_guard.ENABLE_VARIABLE: guard}})
    if sections:
        printer.load_drivers(**options)
    if guard is not None:
        printer.load(homing_guard, "vo_homing_guard")
    return printer


def started(drivers=None, **changes):
    return load(Printer(drivers), **changes).start()


def restarted(printer, **changes):
    printer.finalize()
    return load(Printer(after=printer), **changes).start()


def errors(printer):
    return [line for line in printer.console if line.startswith("!!")]


def touching(printer, axis):
    """The functions the homing driver of `axis` was sent during its touches."""
    touches = [(touch[1], end) for touch, end in zip(printer.touches, printer.touch_ends) if touch[0] == axis]
    return [data[2] for when, data in printer.bus.sent for start, end in touches
            if data[1] == ADDRS[axis] and start < when < end]


class ClosedLoopHomingTest(unittest.TestCase):
    def assert_homed(self, printer, touches):
        self.assertEqual([touch[0] for touch in printer.touches], touches)
        for axis, _, live, armed in printer.touches:
            self.assertEqual((live["run_current"], armed), (700, 1))
            self.assertEqual(live["trigger"], (400, 4))
            self.assertEqual(touching(printer, axis), [])
        for axis, driver in printer.drivers.items():
            self.assertEqual(driver.update().armed, 0)
            self.assertEqual(printer.objects["closed_loop " + axis].homes, 0)

    def test_the_check_waits_for_the_toolhead_to_stop(self) -> None:
        # Writing a setting turns the motor off for a moment.
        printer = started()
        printer.run(1.)
        stops_at = printer.objects["toolhead"].stops_at = printer.reactor.now + 2.
        since = printer.reactor.now
        printer.gcode("G28 X")
        self.assertGreaterEqual(min(when for when, _ in printer.bus.sent if when > since), stops_at)

    def test_a_home_waits_out_a_reboot(self) -> None:
        printer = started()
        x = printer.drivers["x"]
        x.saved["run_current"] = 1200
        printer.gcode("SET_RESET_MOTOR STEPPER=x")
        since = printer.reactor.now
        printer.gcode("G28 X")
        asked = min(when for when, data in printer.bus.sent if when > since and data[1] == ADDRS["x"])
        self.assertGreaterEqual(asked, since + 5.)
        self.assert_homed(printer, ["x", "x"])
        self.assertEqual(x.live["run_current"], 1500)

    def test_a_driver_that_goes_silent_during_its_setup_fails_the_home(self) -> None:
        for guard in (True, False):
            for version in (VERSION_15, VERSION_13):
                printer = started({axis: Driver(axis, version) for axis in ADDRS}, guard=guard)
                x = printer.drivers["x"]
                x.live["run_current"] = 1200
                receive = x.receive

                def leave(request):
                    x.silent = x.silent or request[2] == 0x56
                    return receive(request)
                x.receive = leave
                self.refused(printer, "G28 X", "The X motor's driver isn't answering")

    def test_a_driver_that_answers_too_little_is_reported_and_homes(self) -> None:
        printer = started(guard=False)
        x = printer.drivers["x"]
        x.live["run_current"], x.unanswered = 1200, {0x40}
        printer.gcode("G28 X\nG28 X")
        self.assertEqual([touch[0] for touch in printer.touches], ["x"] * 4)
        [line] = errors(printer)
        self.assertIn("The X motor's driver didn't take all its settings. It answered too few requests to tell.", line)
        self.assertFalse(printer.objects["closed_loop x"].is_set_up())

    def refused(self, printer, line, message):
        """G-code that fails before X or Y moves. Then the poll goes on."""
        moves, touches = printer.objects["toolhead"].moves, len(printer.touches)
        with self.assertRaisesRegex(printer.command_error, message) as caught:
            printer.gcode(line)
        self.assertEqual((printer.objects["toolhead"].moves, len(printer.touches)), (moves, touches))
        self.assertEqual([printer.objects["closed_loop " + axis].homes for axis in ADDRS], [0, 0])
        return str(caught.exception)

    def test_right_drivers(self) -> None:
        for guard in (True, False):
            printer = started(guard=guard)
            printer.run(20.)
            since = printer.reactor.now
            printer.gcode("G28 X Y")
            self.assert_homed(printer, ["x", "x", "y", "y"])
            stores = [driver.stores for driver in printer.drivers.values()]
            printer.gcode("G28 X Y")
            for axis, driver in printer.drivers.items():
                functions = printer.bus.functions(axis, since)
                self.assertEqual(functions[:3], [0x37, 0x47, 0x51])
                self.assertEqual({0x93, 0x88, 0x83, 0x84, 0x40, 0x41, 0x4a} & set(functions), set())
                self.assertEqual({name: driver.live[name] for name in RIGHT}, RIGHT)
            self.assertEqual(([driver.stores for driver in printer.drivers.values()], errors(printer)), (stores, []))

    def test_a_home_the_moment_klipper_is_ready(self) -> None:
        printer = load(Printer({axis: Driver(axis, run_current=700) for axis in ADDRS}))
        seen = []
        printer.register_event_handler("klippy:ready", lambda: seen.extend(
            (printer.objects["closed_loop " + axis].is_set_up(),
             printer.objects["closed_loop " + axis].get_status()["stepper_version"]) for axis in ADDRS))
        printer.start().gcode("G28 X Y")
        self.assertEqual(seen, [(True, "03.01.10.15")] * 2)
        self.assert_homed(printer, ["x", "x", "y", "y"])

    def test_a_driver_that_lost_its_settings_gets_them_back_before_the_first_touch(self) -> None:
        def reboot(driver):
            driver.saved["run_current"] = 1200
            driver.boot()

        def homing_mode(driver):
            driver._homing_state(1)
            driver._arm(1)

        def thresholds(driver):
            driver.live["trigger"] = driver.saved["trigger"] = (1, 1)

        def thresholds_on_homing_current(driver):
            homing_mode(driver)
            thresholds(driver)

        for guard in (True, False):
            for change in (reboot, homing_mode, thresholds, thresholds_on_homing_current):
                for axis in ADDRS:
                    with self.subTest(change=change.__name__, axis=axis):
                        printer = started(guard=guard).run(20.)
                        driver = printer.drivers[axis]
                        change(driver)
                        printer.gcode("G28 Y X")
                        self.assert_homed(printer, ["x", "x", "y", "y"])
                        self.assertEqual({name: driver.live[name] for name in RIGHT}, RIGHT)
                        self.assertEqual({name: driver.saved[name] for name in RIGHT}, RIGHT)
                        self.assertEqual(errors(printer), [])

    def test_a_driver_never_set_up(self) -> None:
        for guard in (True, False):
            printer = load(guard=guard)
            x = printer.drivers["x"]
            x.boot()
            x.live["run_current"] = x.saved["run_current"] = 700
            x.silent = True
            printer.start()
            x.silent = False
            self.assertFalse(printer.objects["closed_loop x"].is_set_up())
            printer.gcode("G28 X")
            self.assert_homed(printer, ["x", "x"])
            self.assertTrue(printer.objects["closed_loop x"].is_set_up())
            self.assertEqual((x.live["run_current"], x.saved["run_current"]), (1500, 1500))

    def test_a_silent_driver_fails_the_home_before_anything_moves(self) -> None:
        for guard in (True, False):
            for axis, version in (("x", VERSION_15), ("y", VERSION_15), ("x", VERSION_13), ("y", VERSION_13)):
                printer = started({name: Driver(name, version) for name in ADDRS}, guard=guard)
                printer.drivers[axis].silent = True
                for home in ("G28 X", "G28 Y"):
                    message = self.refused(printer, home, "The %s motor's driver isn't answering" % axis.upper())
                    self.assertIn("homing stopped before moving. Check that motor's cable", message)
                printer.drivers[axis].silent = False
                since = printer.reactor.now
                printer.run(25.)
                self.assertIn(0x3b, printer.bus.functions(axis, since))
                printer.gcode("G28 X Y")
                self.assert_homed(printer, ["x", "x", "y", "y"])

    def test_a_home_during_an_update_is_refused_and_sends_nothing(self) -> None:
        for guard in (True, False):
            for axis in ADDRS:
                printer = started(guard=guard)
                printer.bus.mark_upgrading(ADDRS[axis])
                since = printer.reactor.now
                self.refused(printer, "G28 X", "The %s motor's driver is getting new firmware" % axis.upper())
                self.assertEqual(printer.bus.functions(since=since), [])

    def test_drivers_without_the_long_settings_reply(self) -> None:
        for guard in (True, False):
            for version in (VERSION_15, VERSION_13):
                pair = {axis: Driver(axis, version) for axis in ADDRS}
                for driver in pair.values():
                    driver.long_dump = False
                printer = started(pair, guard=guard)
                since = printer.reactor.now
                pair["x"].live["trigger"] = (1, 1)
                printer.gcode("G28 X Y")
                self.assert_homed(printer, ["x", "x", "y", "y"])
                self.assertNotIn(0x47, printer.bus.functions(since=since))
                self.assertEqual(pair["x"].saved["run_current"], 1500)

    def test_changed_thresholds_dont_save_a_homing_current_nothing_shows(self) -> None:
        # Its settings reply is missing, or printer.cfg gives no run current to compare with.
        for long_dump, options in ((False, {}), (True, {"run_current": 0})):
            for value in (1, 2):
                with self.subTest(options=options, value=value):
                    pair = {axis: Driver(axis) for axis in ADDRS}
                    x = pair["x"]
                    x.long_dump = long_dump
                    printer = started(pair, **options)
                    x._homing_state(value)
                    x.live["trigger"] = (1, 1)
                    printer.gcode("G28 X")
                    self.assertEqual((x.saved["run_current"], x.live["run_current"]), (1500, 1500))
                    self.assertEqual(x.saved["trigger"], (400, 4))

    def test_hardware_1_3(self) -> None:
        printer = started({axis: Driver(axis, HARDWARE_1_3) for axis in ADDRS}, guard=False)
        since = printer.reactor.now
        # homing.py's script names SET_HOMING_MODE, which is 0xA5 there.
        printer.gcode("G28 X")
        self.assertEqual([touch[0] for touch in printer.touches], ["x", "x"])
        self.assertNotIn(0x56, printer.bus.functions(since=since))

    def test_a_lost_arm_acknowledgement_after_a_setup_is_still_caught(self) -> None:
        printer = started()
        x, guard = printer.drivers["x"], printer.objects["vo_homing_guard"]
        x.live["run_current"] = 1200
        receive = x.receive
        x.receive = lambda request: (
            None if guard.arming and request[2:4] == b"\x56\x01" else receive(request))
        since = printer.reactor.now
        self.refused(printer, "G28 X", "X driver didn't confirm homing mode")
        self.assertIn(0x83, printer.bus.functions("x", since))

    def test_a_console_run_current_survives_homes_and_isnt_stored(self) -> None:
        for reboots in (False, True):
            printer = started()
            x = printer.drivers["x"]
            printer.gcode("SET_OPERATING_CURRENT STEPPER=x VALUE=1200").run(1.)
            if reboots:
                x.boot()
            since = printer.reactor.now
            printer.gcode("G28 X Y\nG28 X Y")
            self.assertEqual((x.live["run_current"], x.saved["run_current"], x.stores), (1200, 1500, 0))
            self.assertEqual([data for when, data in printer.bus.sent
                              if when >= since and data[2] == 0x83 and len(data) == 6], [])
            # Back to printer.cfg's at the next start.
            printer = restarted(printer)
            self.assertEqual(x.live["run_current"], 1500)

    def test_a_console_run_current_survives_homes_without_a_settings_reply(self) -> None:
        for lacks_it in (True, False):
            with self.subTest(lacks_it=lacks_it):
                x = Driver("x")
                if lacks_it:
                    x.long_dump = False
                else:
                    x.drop = [0x47, 0x47]
                printer = started({"x": x, "y": Driver("y")})
                printer.gcode("G28 X\nSET_OPERATING_CURRENT STEPPER=x VALUE=1200").run(1.)
                for _ in range(2):
                    printer.gcode("G28 X")
                    self.assertEqual((x.live["run_current"], x.saved["run_current"]), (1200, 1500))
                x.unanswered = {0x47}    # known to have it, so nothing tells what it holds
                printer.gcode("G28 X")
                self.assertEqual(x.live["run_current"], 1200)

    def test_a_console_run_current_equal_to_the_homing_current_survives_homes(self) -> None:
        printer = started()
        x = printer.drivers["x"]
        printer.gcode("G28 X\nSET_OPERATING_CURRENT STEPPER=x VALUE=700").run(1.)
        printer.gcode("G28 X").run(1.)
        self.assertEqual(x.live["run_current"], 700)
        printer.gcode("SET_OPERATING_CURRENT STEPPER=x VALUE=1300\nG28 X").run(1.)
        self.assertEqual((x.live["run_current"], x.saved["run_current"]), (1300, 1500))

    def test_two_lost_settings_replies_dont_end_the_comparison(self) -> None:
        x = Driver("x")
        x.drop = [0x47, 0x47]
        printer = started({"x": x, "y": Driver("y")})
        printer.gcode("G28 X")
        x.saved["home_current"] = 1000
        x.boot()
        printer.gcode("G28 X")
        self.assertEqual([touch[2]["run_current"] for touch in printer.touches], [700] * 4)

    def test_a_driver_that_stops_giving_its_settings_gets_them_again(self) -> None:
        printer = started()
        x = printer.drivers["x"]
        x.unanswered = {0x47}
        x.saved["home_current"] = 1000
        x.boot()
        printer.gcode("G28 X")
        self.assertEqual([touch[2]["run_current"] for touch in printer.touches], [700] * 2)
        self.assertFalse(printer.objects["closed_loop x"].is_set_up())
        self.assertIn("It answered too few requests to tell.", errors(printer)[0])

    def test_a_home_stores_the_run_current_of_a_driver_with_another(self) -> None:
        printer = started()
        x = printer.drivers["x"]
        x.saved["run_current"] = 700
        x.boot()
        printer.gcode("G28 X")
        self.assertEqual(x.stores, 1)
        x.boot()
        self.assertEqual(x.live["run_current"], 1500)

    def test_a_driver_that_wont_take_its_settings_is_tried_and_reported_once(self) -> None:
        for how, codes, code in (("ignores", {0x93}, 0x93), ("refuses", {0x51}, 0x51), ("ignores", {0x84}, 0x84)):
            with self.subTest(how=how, code=code):
                x = Driver("x", home_current=900, microsteps=16)
                setattr(x, how, codes)
                printer = started({"x": x, "y": Driver("y")})
                self.assertEqual((len(errors(printer)), printer.bus.functions("x").count(code)), (1, 3))
                since = printer.reactor.now
                for _ in range(3):
                    printer.gcode("G28 X Y")
                self.assertEqual(len(printer.touches), 12)
                self.assertEqual(len(errors(printer)), 1)
                self.assertNotIn(0x84, printer.bus.functions("x", since))
                self.assertNotIn(0x93, printer.bus.functions("x", since))
                # It's set up again after losing one, which isn't news either.
                x.live["run_current"] = 1200
                printer.gcode("G28 X")
                self.assertEqual((x.live["run_current"], len(errors(printer))), (1500, 1))
                # A different one is said.
                getattr(x, how).add(0x88)
                x.live["tlr_error"] = 1
                printer.gcode("G28 X")
                if how == "ignores":
                    self.assertEqual(len(errors(printer)), 2)

    def test_batch_mode_homes(self) -> None:
        # Nothing answers there, and Klipper's own batch homing move always ends.
        printer = load(Printer(start_args={"debugoutput": "out", "debuginput": "in"}), guard=False,
                       during=lambda printer, axis: setattr(printer.drivers[axis], "armed", 1)).start()
        printer.gcode("G28 X Y")
        self.assertEqual(len(printer.touches), 4)
        self.assertEqual({data[2] for _, data in printer.bus.sent} - {0x55, 0x56}, set())

    def test_homes_without_these_drivers_send_nothing_more(self) -> None:
        printer = load(sections=False, guard=None)
        for command in ("SET_HOMING_STATE", "SET_HOMING_MODE"):
            for axis in ADDRS:
                printer.gcode_dispatch.register_mux_command(command, "STEPPER", axis, lambda gcmd: None)
        printer.start()
        for driver in printer.drivers.values():
            driver.armed = 1
        with self.assertRaisesRegex(printer.command_error, "No trigger"):
            printer.gcode("G28 X")
        self.assertEqual(printer.bus.sent, [])

    def test_the_poll_is_silent_during_a_home(self) -> None:
        for offset in (0., .5, 1., 1.5):
            with self.subTest(offset=offset):
                self.check_the_poll(offset)

    def check_the_poll(self, offset):
        printer = started(query_cycle=2)
        printer.run(20. + offset)
        printer.gcode("G28 X Y")
        until = printer.reactor.now
        # From each axis's first touch to its last, after the home's own check.
        for first, last in ((0, 1), (2, 3)):
            start, end = printer.touches[first][1], printer.touch_ends[last]
            self.assertEqual({data[2] for when, data in printer.bus.sent if start <= when <= end} & {0x37, 0x3b}, set())
        printer.run(5.)
        self.assertIn(0x3b, printer.bus.functions("x", until))

    def test_the_guards_x_home_inside_a_y_home(self) -> None:
        def block(printer, axis):
            if axis == "y" and len([touch for touch in printer.touches if touch[0] == "y"]) <= 2:
                printer.drivers["x"].error = 9 * homing_guard.CYCLE
                homes.append(printer.objects["closed_loop x"].homes)
            elif axis == "x":
                homes.append(printer.objects["closed_loop x"].homes)

        def clear(printer):
            printer.drivers["x"].error = None

        homes = []
        printer = started(during=block, query_cycle=2)
        x = printer.drivers["x"]
        printer.register_event_handler("homing:homing_move_end", lambda hmove: clear(printer))
        printer.run(10.)
        since = printer.reactor.now
        printer.gcode("G28 Y")
        self.assertEqual([touch[0] for touch in printer.touches], ["y", "y", "x", "x", "y", "y"])
        self.assertEqual(homes, [1, 1, 2, 2])
        self.assertNotIn(0x3b, printer.bus.functions(since=since))
        self.assertEqual([printer.objects["closed_loop " + axis].homes for axis in ADDRS], [0, 0])
        self.assertEqual(x.live["run_current"], 1500)


class HeldOffTest(unittest.TestCase):
    """The test for a 03.01.10.15 driver that keeps its motor off after an overcurrent."""

    def test_one_a_reboot_frees_homes(self) -> None:
        for guard in (True, False):
            for axis in ADDRS:
                for home in ("X", "Y"):
                    with self.subTest(guard=guard, axis=axis, home=home):
                        printer = started(guard=guard)
                        driver = printer.drivers[axis]
                        driver.held = True
                        since = printer.reactor.now
                        printer.gcode("G28 " + home)
                        self.assertEqual([touch[0] for touch in printer.touches], [home.lower()] * 2)
                        self.assertEqual(printer.bus.functions(axis, since).count(0x41), 1)
                        self.assertNotIn(0x41, printer.bus.functions(OTHER[axis], since))
                        self.assertEqual((driver.held, driver.live["run_current"], driver.update().armed),
                                         (False, 1500, 0))
                        reboot = next(when for when, data in printer.bus.sent
                                      if when >= since and data[2] == 0x41)
                        self.assertGreaterEqual(min(when for when, data in printer.bus.sent
                                                    if when > reboot and data[1] == ADDRS[axis]) - reboot, 5.)

    def test_one_that_misses_its_reboot_gets_another(self) -> None:
        for axis in ADDRS:
            printer = started()
            driver = printer.drivers[axis]
            driver.held, driver.drop = True, [0x41]
            printer.gcode("G28 X")
            self.assertEqual((driver.boots, printer.bus.functions(axis).count(0x41)), (1, 2))
            self.assertEqual(len(printer.touches), 2)

    def test_an_overcurrent_hidden_by_turning_the_motors_off_is_found(self) -> None:
        # The Max 4's homing macro turns X and Y off first, which clears the status and sends no motor_off event.
        for guard in (True, False):
            for axis in ADDRS:
                for home in ("X", "Y"):
                    with self.subTest(guard=guard, axis=axis, home=home):
                        driven = []
                        printer = started(guard=guard, during=lambda printer, _: driven.extend(
                            driver.drives_motor for driver in printer.drivers.values()))
                        printer.gcode("G28 Y X").run(21.)
                        del driven[:]
                        driver = printer.drivers[axis]
                        driver.moving = True
                        driver.trip(9)
                        printer.run(1.)
                        self.assertEqual(printer.shutdowns, [])
                        printer.gcode(MOTORS_OFF)
                        self.assertEqual((driver.held, driver.status), (True, 1))
                        printer.gcode("G28 " + home)
                        self.assertEqual(driven, [True] * 4)
                        self.assertEqual((driver.held, driver.boots), (False, 1))

    def test_one_a_reboot_doesnt_free_fails_the_home_before_moving(self) -> None:
        for guard in (True, False):
            for axis in ADDRS:
                for home in ("X", "Y"):
                    with self.subTest(guard=guard, axis=axis, home=home):
                        printer = started(guard=guard)
                        driver = printer.drivers[axis]
                        driver.held = driver.stuck = True
                        for _ in range(2):
                            since = printer.reactor.now
                            with self.assertRaisesRegex(
                                    printer.command_error,
                                    "The %s motor's driver keeps its motor off" % axis.upper()) as caught:
                                printer.gcode("G28 " + home)
                            self.assertIn("Turn the printer off", str(caught.exception))
                            self.assertEqual((printer.objects["toolhead"].moves, printer.touches), (0, []))
                            self.assertEqual(printer.bus.functions(axis, since).count(0x41), 1)
                            self.assertEqual(driver.update().armed, 0)

    def test_when_it_runs(self) -> None:
        def tests(printer, line):
            since = printer.reactor.now
            printer.gcode(line)
            return [printer.bus.functions(axis, since).count(0xf2) for axis in ADDRS]

        printer = started(guard=False)
        self.assertNotIn(0xf2, printer.bus.functions())
        for counts in (tests(printer, "G28 X"), tests(printer.gcode("M84"), "G28 Y"),
                       tests(printer, MOTORS_OFF + "\nG28 Y X")):
            self.assertTrue(all(2 <= count <= 5 for count in counts), counts)
        self.assertEqual(tests(printer, "G28 X Y"), [0, 0])
        x, y = tests(printer.gcode("SET_STEPPER_ENABLE STEPPER=stepper_x ENABLE=0"), "G28 X")
        self.assertEqual((x > 0, y), (True, 0))
        self.assertTrue(all(tests(restarted(printer, guard=False), "G28 X")))
        self.assertEqual(printer.bus.functions().count(0x41), 0)

    def test_other_firmware_doesnt_get_it(self) -> None:
        for version in (VERSION_13, HARDWARE_1_3):
            printer = started({axis: Driver(axis, version) for axis in ADDRS}, guard=False)
            printer.gcode("G28 X Y")
            self.assertNotIn(0xf2, printer.bus.functions())

    def test_one_that_goes_silent_during_the_test_isnt_rebooted(self) -> None:
        printer = started(guard=False)
        x = printer.drivers["x"]
        receive, reads = x.receive, []

        def falter(request):
            if request[2] == 0xf2:
                reads.append(request)
                if 3 <= len(reads) <= 5:    # after the count and one "not started"
                    return None
            return receive(request)
        x.receive = falter
        printer.gcode("G28 X")
        self.assertGreaterEqual(len(reads), 5)
        self.assertEqual((printer.bus.functions("x").count(0x41), len(printer.touches)), (0, 2))

    def test_a_driver_that_doesnt_say_homes(self) -> None:
        printer = started({axis: Driver(axis) for axis in ADDRS}, guard=False)
        printer.drivers["x"].unanswered = {0xf2}
        printer.gcode("G28 X")
        self.assertEqual(len(printer.touches), 2)
        self.assertNotIn(0x41, printer.bus.functions())


class HomeFaultTest(unittest.TestCase):
    def test_a_fault_during_a_touch_stops_klipper(self) -> None:
        # The failed G28 turns the motors off, which clears it.
        for guard in (True, False):
            for axis in ADDRS:
                for home in ("X", "Y"):
                    for fault, text in ((9, "overcurrent"), (3, "phase loss"), (6, "position error")):
                        with self.subTest(guard=guard, axis=axis, home=home, fault=fault):
                            def trip(printer, _, axis=axis, fault=fault):
                                printer.drivers[axis].trip(fault)
                                printer.drivers[home.lower()].armed = 0
                            printer = started(guard=guard, during=trip)
                            with self.assertRaisesRegex(printer.command_error, "shutdown"):
                                printer.gcode("G28 " + home)
                            [message] = printer.shutdowns
                            self.assertIn("The %s motor's driver reported" % axis.upper(), message)
                            self.assertIn(text, message)
                            self.assertEqual(printer.objects["closed_loop x"].homes, 0)

    def test_a_touch_the_guard_stops_isnt_backed_off_from_with_a_dead_motor(self) -> None:
        for axis, other in OTHER.items():
            for lost in (0, 1):
                with self.subTest(axis=axis, lost=lost):
                    def trip(printer, _):
                        driver = printer.drivers[other]
                        driver.trip(9)
                        driver.error = 9 * homing_guard.CYCLE
                        driver.drop = [0x37] * lost
                    printer = started(during=trip).run(20.)
                    with self.assertRaisesRegex(printer.command_error, "shutdown"):
                        printer.gcode("G28 " + axis)
                    # The touch, and nothing after it.
                    self.assertEqual((printer.objects["toolhead"].moves, len(printer.touches)), (1, 1))
                    self.assertIn("The %s motor's driver reported an overcurrent" % other.upper(), printer.shutdowns[0])
                    self.assertFalse(any("Backing off" in line for line in printer.console))

    def test_a_home_that_fails_without_a_fault_doesnt(self) -> None:
        def lose(printer, axis):
            printer.drivers[axis].armed = 0
        for guard in (True, False):
            printer = started(guard=guard, during=lose)
            since = printer.reactor.now
            with self.assertRaisesRegex(printer.command_error, "No trigger"):
                printer.gcode("G28 X")
            self.assertEqual((printer.shutdowns, printer.state), ([], "ready"))
            printer.run(12.)
            self.assertIn(0x3b, printer.bus.functions("x", since))

    def test_a_fault_before_the_home_stops_klipper_before_moving(self) -> None:
        printer = started()
        printer.drivers["y"].trip(4)
        printer.drivers["y"].booted -= 20.
        with self.assertRaisesRegex(printer.command_error, "shutdown"):
            printer.gcode("G28 X")
        self.assertIn("overvoltage", printer.shutdowns[0])
        self.assertEqual(printer.objects["toolhead"].moves, 0)

    def test_a_shutdown_during_the_check_ends_it(self) -> None:
        printer = started()
        printer.drivers["x"].silent = True
        printer.reactor.register_callback(lambda eventtime: printer.invoke_shutdown("stop"), printer.reactor.now + .4)
        since = printer.reactor.now
        with self.assertRaisesRegex(printer.command_error, "shutdown"):
            printer.gcode("G28 X")
        self.assertLess(printer.reactor.now - since, 1.)
        self.assertEqual(printer.objects["toolhead"].moves, 0)


class PrintTest(unittest.TestCase):
    def test_a_driver_that_drops_out_mid_print_is_only_asked_until_the_next_home(self) -> None:
        # Paused or not, the poll writes nothing. A home during the pause sets the driver up.
        for outage, paused in ((4., True), (4., False), (120., True), (120., False)):
            printer = load()
            printer.objects["webhooks"] = types.SimpleNamespace(register_endpoint=lambda path, handler: None)
            for command in ("SAVE_GCODE_STATE", "RESTORE_GCODE_STATE"):
                printer.gcode_dispatch.register_command(command, lambda gcmd: None)
            pause_resume = printer.load(load_source("vo_test_pause_resume", KLIPPY / "extras/pause_resume.py"),
                                        "pause_resume")
            printer.start().gcode("G28 X Y").run(20.)
            if paused:
                printer.gcode("PAUSE")
            self.assertEqual(pause_resume.is_paused, paused)
            x = printer.drivers["x"]
            x.enable(True)
            x.saved["run_current"] = 700
            since = printer.reactor.now
            x.boot(after=outage)
            printer.run(300.)
            self.assertEqual(x.live["run_current"], 700)
            self.assertLessEqual(set(printer.bus.functions("x", since)), {0x37, 0x3b, 0x40, 0x4a})
            self.assertEqual((printer.state, printer.objects["closed_loop x"].get_status()["stepper_state"]),
                             ("ready", "idle"))
            del printer.touches[:], printer.touch_ends[:]
            printer.gcode("G28 X Y")
            self.assertEqual(len(printer.touches), 4)
            self.assertEqual(x.live["run_current"], 1500)
            since = printer.reactor.now
            printer.run(60.)
            self.assertLessEqual(set(printer.bus.functions(since=since)), {0x37, 0x3b, 0x40, 0x4a})
            if paused:
                printer.gcode("RESUME").run(60.)
                self.assertLessEqual(set(printer.bus.functions(since=since)), {0x37, 0x3b, 0x40, 0x4a})


if __name__ == "__main__":
    unittest.main()
