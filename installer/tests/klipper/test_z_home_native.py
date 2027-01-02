"""The last touches of a Z home, in both homing.py files, as vo_klippy.so has vo_z_home.py make them. Which touches set Z 0
is tested in rust/crates/vo-klippy/src/z_home/tests.rs, and with a real load cell's readings in installer/tests/load_cell/.

It needs VO_KLIPPY_LIB, a host build of vo_klippy, which scripts/check_vo_services.py makes."""
from __future__ import annotations

import os
import sys
import types
import unittest

from installer.tests.helpers import REPO_ROOT
from installer.tests.klipper_fakes import CommandError, load_source, load_vo_klippy

KLIPPY = REPO_ROOT / "klipper/klippy"
SOURCES = (KLIPPY / "extras/homing.py", REPO_ROOT / "klipper/printers/smart5/klippy/extras/homing.py")
STEP = .00125


class Toolhead:
    def __init__(self):
        self.position = [150., 150., 10., 0.]
        self.moving = False

    def get_position(self):
        return list(self.position)

    def set_position(self, newpos, homing_axes=()):
        self.position = list(newpos)

    def move(self, newpos, speed):
        self.position[:len(newpos)] = newpos
        self.moving = True

    manual_move = move

    def dwell(self, delay):
        pass

    def wait_moves(self):
        self.moving = False


def home(source, touches, library):
    """A home whose touches end at `touches`, in the frame the first two start in. What it did, where Z 0 is in that
    frame, Klipper's Z there, and its error."""
    vo_klippy = types.SimpleNamespace(get_lib=lambda: library)
    vo_z_home = load_source("vo_test_z_home", KLIPPY / "vo_z_home.py", stand_ins={"vo_klippy": vo_klippy})
    homing = load_source("vo_test_homing_z", source)
    log, touches = [], list(touches)
    toolhead = Toolhead()
    contact = [None]

    class HomingMove:
        def __init__(self, printer, endstops, toolhead=None):
            self.endstops = endstops

        def homing_move(self, movepos, speed, probe_pos=False):
            start, contact[0] = toolhead.position[2], touches.pop(0)
            log.append("touch" if probe_pos else "last touch")
            self.stepper_positions = [types.SimpleNamespace(
                start_pos=0, trig_pos=round((contact[0] - start) / STEP),
                stepper=types.SimpleNamespace(get_step_dist=lambda: STEP))]
            toolhead.position[2] = contact[0] if probe_pos else movepos[2]
            return toolhead.get_position()

    def home_zero():
        above = toolhead.position[2] - contact[0]
        log.append("zero" if not toolhead.moving and above > 1. else "zero on the bed")

    homing.HomingMove = HomingMove
    printer = types.SimpleNamespace(command_error=CommandError, lookup_object=lambda name, default=None: {
        "toolhead": toolhead}.get(name, types.SimpleNamespace()))
    hi = types.SimpleNamespace(retract_dist=10., retract_speed=10., second_homing_speed=5.)
    endstops = [(types.SimpleNamespace(home_zero=home_zero), "z")]
    error = None
    sys.modules["vo_z_home"] = vo_z_home
    try:
        homing.Homing(printer).home_second_genera([None], [None, None, -10., None], [None, None, 0., None], hi, endstops, None)
    except CommandError as e:
        error = str(e)
    finally:
        del sys.modules["vo_z_home"]
    return log, contact[0], toolhead.position[2], error


CHECK = ["touch", "touch", "last touch"]
AGAIN = ["zero", "touch", "zero", "touch", "zero", "last touch"]


class WithoutLibraryTest(unittest.TestCase):
    def test_z_does_not_home_without_the_library(self):
        for source in SOURCES:
            with self.subTest(source=source):
                log, _, _, error = home(source, [], None)
                self.assertEqual(log, [])
                self.assertIn("vo_klippy.so", error)


@unittest.skipUnless(os.environ.get("VO_KLIPPY_LIB"), "needs VO_KLIPPY_LIB naming a host build of vo_klippy and cffi")
class ZHomeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.library = load_vo_klippy("vo_test_z_home_vo_klippy").get_lib()

    def check(self, touches, log, contact):
        for source in SOURCES:
            with self.subTest(source=source):
                self.assertEqual(home(source, touches, self.library), (log, contact, 0., None))

    def test_touches_that_agree_set_z(self):
        self.check([.100, .120, .110], CHECK, .110)

    def test_a_last_touch_in_the_air_is_made_again_from_a_new_zero(self):
        # The next touches are still in the frame of the first two
        self.check([.02, .023, .75, .01, .01, .01], CHECK + AGAIN, .01)

    def test_checking_touches_that_disagree_are_made_again(self):
        self.check([0., 1.5, .1, .1, .1], CHECK[:2] + AGAIN, .1)

    def test_touches_that_never_agree_fail_the_home(self):
        for source in SOURCES:
            with self.subTest(source=source):
                log, _, _, error = home(source, [0., 0., .2] * 50, self.library)
                self.assertEqual(log, CHECK + AGAIN * 9)
                self.assertIn("10 times in a row, the last by 0.200 mm", error)


if __name__ == "__main__":
    unittest.main()
