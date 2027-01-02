"""exact_home.py: X and Y put right after a home by where their motors stand, on a CoreXY whose homes end early or late."""
from __future__ import annotations

import ast
import random
import types
import unittest
from unittest import mock

from installer.tests.klipper_fakes import load_extra, load_vo_klippy, needs_library

exact_home = load_extra("exact_home")

STEP, CYCLE = 39. / 6400, .78


class Motor:
    """A motor whose rotor stands at whole steps of the frame, with Klipper's position for it wherever a home put it.
    `place` is where its cycle begins there, and `sign` which way its counter runs."""

    def __init__(self, name, toolhead, place, sign):
        self.name, self.toolhead, self.place, self.sign = name, toolhead, place, sign
        self.steps = 0
        self.stepper = self
        self.fails = None
        self.cycles, self.counts_from = 1, 0
        toolhead.motors[name] = self

    def get_name(self):
        return self.name

    def get_step_dist(self):
        return STEP

    def phases(self):
        return 128

    def dir_sign(self):
        return self.sign

    def _of(self, xy):
        return xy[0] + xy[1] if self.name == "stepper_x" else xy[0] - xy[1]

    def turn(self):
        """Stand at the step nearest to where the toolhead is."""
        self.steps = round((self._of(self.toolhead.real) - self.place) / STEP)

    def mcu_to_commanded_position(self, steps):
        return self._of(self.toolhead.position) + (steps - self.steps) * STEP

    def read(self):
        if self.fails:
            raise self.fails
        return self.steps, self.sign * self.steps * 8 % 1024

    def read_place(self):
        return self.steps, (self.sign * self.steps * 8 + self.counts_from) % (1024 * self.cycles)


class Toolhead:
    """Also its kinematics, with each rail's homing info."""

    def __init__(self):
        self.motors, self.real, self.position, self.waited, self.sets = {}, [0., 0.], [0., 0., 5., 0.], 0, 0
        self.endstops = [-2., -4.]
        self.rails = [types.SimpleNamespace(get_homing_info=lambda i=i: types.SimpleNamespace(
            position_endstop=self.endstops[i]), get_endstops=lambda: [(self.endstop, "")]) for i in range(2)]
        self.endstop = object()

    def get_kinematics(self):
        return self

    def get_steppers(self):
        return [*self.motors.values(), types.SimpleNamespace(get_name=lambda: "stepper_z")]

    def calc_position(self, positions):
        a, b = positions["stepper_x"], positions["stepper_y"]
        return [.5 * (a + b), .5 * (a - b), positions["stepper_z"]]

    def wait_moves(self):
        self.waited += 1

    def get_position(self):
        return list(self.position)

    def set_position(self, position):
        self.position = list(position)
        self.sets += 1


class Shift:
    def __init__(self):
        self.homed, self.lines, self.off = {"x", "y"}, [], []
        self.log = types.SimpleNamespace(write=self.lines.append)

    def corrected(self, off):
        self.off.append(off)


class Printer:
    def __init__(self, places=(.13, -.31), signs=(1, -1)):
        self.toolhead = Toolhead()
        self.saves = []
        self.variables = types.SimpleNamespace(allVariables={}, cmd_SAVE_VARIABLE=self._save)
        self.phase = types.SimpleNamespace(available=True, reason=None, motors=[
            types.SimpleNamespace(name=name, source=Motor(name, self.toolhead, place, sign))
            for name, place, sign in zip(exact_home.MOTORS, places, signs)])
        self.objects = {"toolhead": self.toolhead, "save_variables": self.variables, "vo_phase_correction": self.phase,
                        "gcode": types.SimpleNamespace(
                            create_gcode_command=lambda name, line, params: params)}
        self.shift, self.handlers = Shift(), {}
        self.start()

    def start(self, boot="before"):
        self.module = exact_home.ExactHome(self, self.shift)
        self.module.boot = boot

    def register_event_handler(self, event, handler):
        self.handlers[event] = handler

    def _save(self, params):
        self.saves.append(params)
        self.variables.allVariables[params["VARIABLE"]] = ast.literal_eval(params["VALUE"])

    def lookup_object(self, name, *default):
        return self.objects.get(name, *default) if default else self.objects[name]

    def home(self, off):
        """A home that ended `off` mm from where it should, backed off to 18, 16. Where Klipper then is less where the
        toolhead is."""
        self.toolhead.real = [18. - off[0], 16. - off[1]]
        for motor in self.toolhead.motors.values():
            motor.turn()
        self.toolhead.position[:2] = [18., 16.]
        self.module.cmd_EXACT_HOME(None)
        return [ours - real for ours, real in zip(self.toolhead.position, self.toolhead.real)]


@needs_library
class ExactHomeTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict("sys.modules", vo_klippy=load_vo_klippy("vo_test_exact_home_vo_klippy"))
        patch.start()
        self.addCleanup(patch.stop)
        self.random = random.Random(4)

    def off(self):
        return [self.random.gauss(0., .03), self.random.gauss(0., .03)]

    def taught(self, **printer):
        printer = Printer(**printer)
        for _ in range(5):
            printer.home(self.off())
        self.assertEqual(printer.toolhead.sets, 1)
        return printer

    def test_every_home_ends_within_a_step_of_the_others(self):
        for signs in ((1, 1), (1, -1), (-1, -1)):
            with self.subTest(signs=signs):
                printer = self.taught(signs=signs)
                spots = [printer.home(self.off()) for _ in range(60)]
                for axis in zip(*spots):
                    self.assertLess(max(axis) - min(axis), 1.5 * STEP)
                    self.assertLess(max(map(abs, axis)), .06)
                self.assertEqual(printer.toolhead.waited, 65)
                self.assertEqual(len(printer.shift.off), 61)
                self.assertRegex(printer.shift.lines[-1], r"^X and Y put right by [+-]0\.0\d\d and [+-]0\.0\d\d mm")

    def test_it_learns_again_once_either_motor_ends_a_touch(self):
        """The Plus 5's touches then end sooner, and what it learned from the later ones could be half a cycle off."""
        printer = self.taught()
        printer.home(self.off())
        self.assertEqual(printer.toolhead.sets, 2)
        printer.toolhead.endstop = types.SimpleNamespace(get_other=lambda: None)
        printer.home(self.off())    # on one motor still
        self.assertEqual(printer.toolhead.sets, 3)
        printer.toolhead.endstop = types.SimpleNamespace(get_other=object)
        for sets in (3, 3, 3, 3, 4, 5):
            printer.home(self.off())
            self.assertEqual(printer.toolhead.sets, sets)

    def test_it_learns_again_once_the_drivers_have_other_firmware(self):
        """Seen on a Max 4: with Valve Oil's firmware its homes end 0.15 and 0.3 mm from where QIDI's ended them, and a
        home after a driver restart was then often counted a cycle off."""
        printer = Printer(signs=(1, 1))
        status = {"stepper_version": "03.01.10.15", "valve_oil_firmware": False}
        for axis in "xy":
            printer.objects["closed_loop " + axis] = types.SimpleNamespace(get_status=lambda eventtime: status)
        for _ in range(6):
            printer.home(self.off())
        self.assertEqual(printer.toolhead.sets, 2)
        saves = len(printer.saves)
        status["stepper_version"] = None    # a driver that hasn't said what it runs changes nothing
        printer.home(self.off())
        self.assertEqual((printer.toolhead.sets, len(printer.saves)), (2, saves))
        status.update(stepper_version="03.01.10.15", valve_oil_firmware=True)
        for sets in (2, 2, 2, 2, 3, 4):
            printer.home([.15 + self.off()[0], -.3 + self.off()[1]])
            self.assertEqual(printer.toolhead.sets, sets)

    def test_homes_far_apart_end_on_one_spot_with_an_encoder(self):
        """The Max 4's homes were up to 0.43 mm apart in Y, more than half a cycle."""
        printer = Printer(signs=(1, 1))
        for motor in printer.toolhead.motors.values():
            motor.cycles = 50
        spots = [printer.home([self.random.uniform(-.2, .2), self.random.uniform(-.4, .4)]) for _ in range(60)]
        self.assertEqual(printer.toolhead.sets, 56)
        for axis in zip(*spots[4:]):
            self.assertLess(max(axis) - min(axis), 1.5 * STEP)
        # A power cut, after which the drivers count from another cycle
        for motor, cycles in zip(printer.toolhead.motors.values(), (3, -23)):
            motor.counts_from = 1024 * cycles
        printer.objects["print_stats"] = types.SimpleNamespace(state="printing")
        printer.start(boot="after")
        again = [printer.home([self.random.uniform(-.2, .2), self.random.uniform(-.35, .35)]) for _ in range(5)]
        for axis, before in zip(zip(*again), zip(*spots[4:])):
            self.assertLess(max(axis) - min(axis), 1.5 * STEP)
            self.assertLess(abs(axis[0] - before[0]), 1.5 * STEP)
        self.assertEqual(printer.variables.allVariables[exact_home.VARIABLE]["whole"], [-3, 23])
        self.assertEqual(printer.variables.allVariables[exact_home.VARIABLE]["since"], 5)

    def test_a_driver_that_was_written_is_learned_at_the_next_home(self):
        """It counts from a cycle away, and nothing else says so. On a Max 4 three homes after one were 0.39 mm off."""
        printer = Printer(signs=(1, 1))
        for motor in printer.toolhead.motors.values():
            motor.cycles = 50
        before = [printer.home([0., 0.]) for _ in range(6)][-1]
        printer.handlers["closed_loop:driver_restart"]("x")
        printer.toolhead.motors["stepper_x"].counts_from = 1024
        # Its installer restarts Klipper before the home
        printer.start()
        for off in ([.05, .1], [-.1, .2]):
            for now, then in zip(printer.home(off), before):
                self.assertLess(abs(now - then), 1.5 * STEP)
        # Nothing learned yet, or damaged, has nothing to find again
        for saved in (None, 3):
            printer.variables.allVariables[exact_home.VARIABLE] = saved
            printer.handlers["closed_loop:driver_restart"]("x")
            self.assertEqual(printer.variables.allVariables[exact_home.VARIABLE], saved)

    def test_the_first_homes_stay_as_they_are(self):
        printer = Printer()
        for count in range(1, 5):
            off = self.off()
            for found, given in zip(printer.home(off), off):
                self.assertAlmostEqual(found, given)
            self.assertIn("isn't learned yet (%d homes)" % count, printer.shift.lines[-1])
        self.assertEqual((printer.toolhead.sets, printer.shift.off), (0, []))

    def test_what_was_learned_lasts_through_a_restart(self):
        printer = self.taught()
        before = printer.home([.04, .01])
        printer.start()
        for a, b in zip(before, printer.home([-.05, .03])):
            self.assertLess(abs(a - b), 1.5 * STEP)

    def test_a_printer_set_up_otherwise_is_learned_again(self):
        printer = self.taught()
        printer.toolhead.endstops[0] = -2.4
        self.assertEqual(printer.home([.04, .01])[0], 18. - (18. - .04))
        self.assertIn("(1 homes)", printer.shift.lines[-1])

    def test_a_home_too_far_off_to_tell_stays(self):
        printer = self.taught()
        sets = printer.toolhead.sets
        self.assertAlmostEqual(printer.home([.3, 0.])[0], .3)
        self.assertEqual(printer.toolhead.sets, sets)
        self.assertIn("too far to tell which way", printer.shift.lines[-1])

    def test_damaged_saved_values_are_left_out(self):
        for saved in (None, 3, {}, {"printer": 1, "seen": [], "learned": []}, {"printer": "", "seen": "xy"}):
            with self.subTest(saved=saved):
                printer = Printer()
                printer.variables.allVariables[exact_home.VARIABLE] = saved
                printer.home(self.off())
                self.assertIn("(1 homes)", printer.shift.lines[-1])
        printer = self.taught()
        printer.variables.allVariables[exact_home.VARIABLE]["seen"][2] = ["x", 1]
        printer.home(self.off())
        self.assertIn("(1 homes)", printer.shift.lines[-1])

    def test_a_home_goes_on_when_the_motors_cant_be_read(self):
        printer = self.taught()
        printer.toolhead.motors["stepper_y"].fails = ValueError("its step count moved between reads")
        with self.assertLogs(level="ERROR"):
            self.assertAlmostEqual(printer.home([.04, 0.])[0], .04)
        printer.phase.available, printer.phase.reason = False, "no accelerometer"
        with self.assertLogs(level="INFO") as logs:
            self.assertAlmostEqual(printer.home([.04, 0.])[0], .04)
        self.assertIn("no accelerometer", logs.output[0])
        # Said once
        printer.home([.04, 0.])
        del printer.objects["vo_phase_correction"]
        self.assertAlmostEqual(printer.home([.04, 0.])[0], .04)

    def test_a_home_of_one_axis_with_the_other_unknown_stays(self):
        printer = self.taught()
        printer.shift.homed = {"x"}
        self.assertAlmostEqual(printer.home([.04, 0.])[0], .04)


if __name__ == "__main__":
    unittest.main()
