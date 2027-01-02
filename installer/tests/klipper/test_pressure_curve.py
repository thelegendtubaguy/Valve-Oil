"""Valve Oil's Klipper can push extra filament from a curve of extruder speed instead of one pressure advance.

kin_extruder.c splits a move where its speed enters another piece of the curve and integrates each piece as stock
pressure advance does. The risks: a position that jumps, which the extruder motor can't follow, a curve that differs
from stock where they should match, and settings that don't take over from each other."""
from __future__ import annotations

import bisect
import shutil
import subprocess
import tempfile
import types
import unittest
from pathlib import Path

from installer.tests.helpers import REPO_ROOT, load_source

try:
    import cffi
except ImportError:
    cffi = None
CC = shutil.which("cc") or shutil.which("gcc")
CHELPER = REPO_ROOT / "klipper/klippy/chelper"
HOST = REPO_ROOT / "installer/tests/fixtures/pressure_curve/host.c"
SMOOTH = .03
PER_MM = .03304
# Extra filament (mm) at each extruder speed (mm/s), steep at low speed as measured
SPEEDS = [0., .1, .2, .4, .8, 1.6, 3.2, 6.4, 10.]
CURVE = (SPEEDS, [.09 * v ** .62 for v in SPEEDS])

_built = None


def build():
    global _built
    if _built is None:
        folder = tempfile.TemporaryDirectory()
        out = Path(folder.name) / "host.so"
        subprocess.run([CC, "-O2", "-shared", "-fPIC", "-w", "-I", str(CHELPER), str(HOST),
                        str(CHELPER / "trapq.c"), str(CHELPER / "itersolve.c"), "-o", str(out), "-lm"],
                       check=True, capture_output=True, text=True)
        ffi = cffi.FFI()
        ffi.cdef("""
            struct stepper_kinematics; struct trapq;
            struct stepper_kinematics *extruder_stepper_alloc(void);
            void extruder_stepper_free(struct stepper_kinematics *sk);
            void extruder_set_pressure_advance(struct stepper_kinematics *, double, double, double);
            int extruder_set_pressure_curve(struct stepper_kinematics *, double, const double *, const double *, int,
                                            double);
            struct trapq *trapq_alloc(void); void trapq_free(struct trapq *);
            void trapq_append(struct trapq *, double, double, double, double, double, double, double, double, double,
                              double, double, double, double);
            double host_position(struct stepper_kinematics *, struct trapq *, double);
            double host_cost(struct stepper_kinematics *, struct trapq *, double, double);
        """)
        _built = ffi, ffi.dlopen(str(out)), folder
    return _built[:2]


class Extruder:
    """The moves of a print, as extruder speed in time, and Klipper's position for them."""

    def __init__(self):
        self.ffi, self.lib = build()
        self.sk = self.ffi.gc(self.lib.extruder_stepper_alloc(), self.lib.extruder_stepper_free)
        self.tq = self.ffi.gc(self.lib.trapq_alloc(), self.lib.trapq_free)
        self.time, self.pos = 1., 0.
        self.moves = []  # start time, duration, start speed, acceleration, start position, gets pressure advance

    def move(self, start_v, cruise_v, end_v, accel, cruise_t, advance=True, direction=1.):
        up, down = (cruise_v - start_v) / accel, (cruise_v - end_v) / accel
        # As PrinterExtruder.process_move does, a retraction has negative speeds
        self.lib.trapq_append(self.tq, self.time, up, cruise_t, down, self.pos, 0., 0., 1., float(advance), 0.,
                              start_v * direction, cruise_v * direction, accel * direction)
        for length, v, a in ((up, start_v, accel), (cruise_t, cruise_v, 0.), (down, cruise_v, -accel)):
            if length > 0.:
                self.moves.append((self.time, length, v * direction, a * direction, self.pos, advance))
                self.time += length
                self.pos += direction * (v * length + .5 * a * length ** 2)

    def corners(self, top=250., accel=10000., count=3):
        self.move(0., 8. * PER_MM, 8. * PER_MM, accel * PER_MM, .05)
        for _ in range(count):
            self.move(8. * PER_MM, top * PER_MM, 8. * PER_MM, accel * PER_MM, .06)
        self.move(8. * PER_MM, 8. * PER_MM, 0., accel * PER_MM, .05)
        self.move(0., 30., 0., 2000., .01, advance=False, direction=-1.)
        self.move(0., 30., 0., 2000., .01, advance=False)

    def advance(self, value, at=0., smooth=SMOOTH):
        self.lib.extruder_set_pressure_advance(self.sk, at, value, smooth)

    def curve(self, speeds, extra, at=0., smooth=SMOOTH):
        return self.lib.extruder_set_pressure_curve(self.sk, at, speeds, extra, len(speeds), smooth)

    def position(self, t):
        return self.lib.host_position(self.sk, self.tq, t)

    def times(self, step=.0007):
        t = 1. + SMOOTH
        while t < self.time - SMOOTH:
            yield t
            t += step

    def expected(self, t, extra_at, steps=6000):
        """The position by brute force, a triangle SMOOTH wide over the asked position plus the curve's extra."""
        half, total = SMOOTH / 2., 0.
        starts = [m[0] for m in self.moves]
        for i in range(steps):
            x = t - half + SMOOTH * (i + .5) / steps
            begin, _, v, a, pos, advance = self.moves[max(bisect.bisect_right(starts, x) - 1, 0)]
            dt = x - begin
            where = pos + v * dt + .5 * a * dt * dt + (extra_at(v + a * dt) if advance else 0.)
            total += where * (half - abs(t - x))
        return total * SMOOTH / steps / half ** 2


def curve_at(v, curve=CURVE):
    speeds, extra = curve
    i = min(max(bisect.bisect_right(speeds, v) - 1, 0), len(speeds) - 2)
    return extra[i] + (extra[i + 1] - extra[i]) * (v - speeds[i]) / (speeds[i + 1] - speeds[i])


@unittest.skipUnless(CC and cffi, "needs a C compiler and cffi")
class PressureCurveTests(unittest.TestCase):
    def test_a_straight_curve_is_stock_pressure_advance(self):
        stock, curved = Extruder(), Extruder()
        for e in (stock, curved):
            e.corners()
        stock.advance(.032)
        self.assertEqual(curved.curve(SPEEDS, [.032 * v for v in SPEEDS]), 0)
        for t in stock.times():
            self.assertAlmostEqual(curved.position(t), stock.position(t), delta=1e-9)

    def test_the_curve_matches_its_definition(self):
        for top, accel in ((250., 10000.), (100., 2000.), (400., 5000.)):  # the last passes the curve's end
            e = Extruder()
            e.corners(top, accel, count=1)
            self.assertEqual(e.curve(*CURVE), 0)
            for t in e.times(.0031):
                self.assertAlmostEqual(e.position(t), e.expected(t, curve_at), delta=2e-6, msg=(top, accel, t))

    def test_a_steady_speed_holds_the_curves_extra_filament(self):
        for speed in (.05, .4, 5., 12.):
            e = Extruder()
            e.move(0., speed, 0., 200., .5)
            e.curve(*CURVE)
            t = 1. + speed / 200. + .25
            asked = speed * (.25 + speed / 200. / 2.)
            self.assertAlmostEqual(e.position(t) - asked, curve_at(speed), delta=1e-9)

    def test_the_position_never_jumps(self):
        e = Extruder()
        e.corners()
        e.curve(*CURVE)
        times = list(e.times(.00005))
        places = [e.position(t) for t in times]
        for t, a, b in zip(times, places, places[1:]):
            self.assertLess(abs(b - a) / .00005, 60., t)

    def test_the_curve_and_a_value_replace_each_other_at_their_times(self):
        both, value, curve = Extruder(), Extruder(), Extruder()
        for e in (both, value, curve):
            for _ in range(4):
                e.corners(count=1)
        value.advance(.032)
        curve.curve(*CURVE)
        change, back = both.moves[len(both.moves) // 4][0], both.moves[len(both.moves) * 3 // 4][0]
        both.advance(.032)
        self.assertEqual(both.curve(*CURVE, at=change), 0)
        both.advance(.032, at=back)
        for t in both.times():
            if t < change - SMOOTH or t > back + SMOOTH:
                self.assertAlmostEqual(both.position(t), value.position(t), delta=1e-9)
            elif change + SMOOTH < t < back - SMOOTH:
                self.assertAlmostEqual(both.position(t), curve.position(t), delta=1e-9)

    def test_a_curve_that_cant_be_used_is_refused_and_changes_nothing(self):
        e, stock = Extruder(), Extruder()
        for x in (e, stock):
            x.corners(count=1)
            x.advance(.032)
        nan = float("nan")
        for speeds, extra in (([0.], [0.]), ([0., 1., 1.], [0., .1, .2]), ([0., 1., 2.], [0., .2, .1]),
                              ([.1, 1.], [0., .1]), ([0., 1.], [.1, .2]), ([0., nan], [0., .1]), ([0., 1.], [0., nan])):
            self.assertEqual(e.curve(speeds, extra), -1)
        self.assertEqual(e.curve(*CURVE, smooth=0.), -1)
        for t in e.times():
            self.assertEqual(e.position(t), stock.position(t))


class CommandError(Exception):
    pass


class GCmd:
    error = CommandError

    def __init__(self, said, **params):
        self.said, self.params = said, {k: str(v) for k, v in params.items()}

    def get(self, name, default=None, parser=str, **limits):
        return parser(self.params[name]) if name in self.params else default

    def get_float(self, name, default=None, **limits):
        return self.get(name, default, float)

    def get_int(self, name, default=None, **limits):
        return self.get(name, default, int)

    def get_command_parameters(self):
        return self.params

    def respond_info(self, msg, log=True):
        self.said.append(msg)


class CommandTests(unittest.TestCase):
    """Which pressure advance is used, the print file's or the curve's, and that the operator is told."""

    def setUp(self):
        self.applied, self.said, self.flushes = [], [], []
        lib = types.SimpleNamespace(
            extruder_set_pressure_advance=lambda sk, at, value, smooth: self.applied.append((value, smooth)),
            extruder_set_pressure_curve=lambda sk, at, v, extra, n, smooth: self.applied.append(("curve", smooth)) or 0)
        chelper = types.ModuleType("chelper")
        chelper.get_ffi = lambda: (None, lib)
        module = load_source("vo_test_curve_extruder", REPO_ROOT / "klipper/klippy/kinematics/extruder.py",
                             stand_ins={"chelper": chelper, "stepper": types.ModuleType("stepper")})
        self.module = module
        toolhead = types.SimpleNamespace(
            flush_step_generation=lambda: self.flushes.append(1),
            register_lookahead_callback=lambda callback: callback(5.),
            get_extruder=lambda: types.SimpleNamespace(filament_area=2.4053))
        queuing = types.SimpleNamespace(check_step_generation_scan_windows=lambda: None)
        s = self.stepper = object.__new__(module.ExtruderStepper)
        s.name, s.sk_extruder = "extruder", None
        s.curve, s.curve_name, s.curve_told, s.motion_queue = None, "", False, None
        s.pressure_advance, s.pressure_advance_smooth_time = 0., .03
        s.printer = types.SimpleNamespace(
            command_error=CommandError, set_rollover_info=lambda *args, **kwargs: None,
            lookup_object=lambda name, *default: {"toolhead": toolhead, "motion_queuing": queuing,
                                                  "virtual_sdcard": None}[name])

    def value(self, **params):
        self.stepper.cmd_SET_PRESSURE_ADVANCE(GCmd(self.said, **params))

    def curve(self, **params):
        self.stepper.cmd_SET_PRESSURE_CURVE(GCmd(self.said, **params))

    def use_curve(self):
        self.curve(FLOW="1,4,16", EXTRA="0.03,0.08,0.2", NAME="Polymaker PLA")

    def test_without_a_curve_the_files_values_are_used(self):
        self.value(ADVANCE=.04)
        self.value(ADVANCE=.02)
        self.assertEqual(self.applied, [(.04, .03), (.02, .03)])
        self.assertFalse(self.stepper.get_status(0.)["pressure_curve"])

    def test_with_a_curve_the_files_values_are_ignored_and_it_is_said_once_a_print(self):
        self.value(ADVANCE=.032)
        self.use_curve()
        self.assertEqual(self.applied[-1], ("curve", .03))
        self.assertEqual(self.said[-1], "Using the pressure curve for Polymaker PLA. Pressure advance values in the"
                                        " print file are ignored.")
        applied, said = list(self.applied), len(self.said)
        for value in (.04, .02, 0., .03):
            self.value(ADVANCE=value)
        self.assertEqual(self.applied, applied)
        self.assertEqual(self.said[said:], ["Pressure advance 0.0400 ignored, using the pressure curve for Polymaker"
                                            " PLA."])
        self.stepper._handle_reset_file()
        self.value(ADVANCE=.025)
        self.assertEqual(self.said[-1], "Pressure advance 0.0250 ignored, using the pressure curve for Polymaker PLA.")
        status = self.stepper.get_status(0.)
        self.assertEqual((status["pressure_curve"], status["pressure_curve_name"]), (True, "Polymaker PLA"))

    def test_turning_the_curve_off_goes_back_to_the_files_last_value(self):
        self.value(ADVANCE=.032)
        self.use_curve()
        self.value(ADVANCE=.025)
        self.curve(ENABLE=0)
        self.assertEqual(self.applied[-1], (.025, .03))
        self.assertEqual(self.said[-1], "Pressure curve off. Pressure advance is 0.0250, and values in the print file"
                                        " are used.")
        self.assertEqual(self.stepper.get_status(0.)["pressure_curve_name"], "")
        self.value(ADVANCE=.03)
        self.assertEqual(self.applied[-1], (.03, .03))

    def test_a_curve_works_where_the_file_left_pressure_advance_at_0(self):
        self.value(ADVANCE=0)
        flushes = len(self.flushes)
        self.use_curve()
        self.assertEqual((self.applied[-1], len(self.flushes)), (("curve", .03), flushes + 1))
        self.curve(ENABLE=0)
        self.assertEqual((self.applied[-1], len(self.flushes)), ((0., 0.), flushes + 2))

    def test_asking_for_the_values_says_the_curve_is_used(self):
        self.value(ADVANCE=.032)
        self.use_curve()
        self.value()
        self.assertIn("(ignored)", self.said[-1])

    def test_a_new_smooth_time_keeps_the_curve_and_0_is_refused(self):
        self.use_curve()
        self.value(SMOOTH_TIME=.02)
        self.assertEqual(self.applied[-1], ("curve", .02))
        self.assertRaises(CommandError, self.value, SMOOTH_TIME=0)
        self.assertEqual(self.applied[-1], ("curve", .02))

    def test_a_curve_that_cant_be_used_is_refused_and_the_files_values_stay(self):
        self.value(ADVANCE=.032)
        for flow, extra in (("1", "0.1"), ("1,2", "0.1"), ("1,2", "0.2,0.1"), ("2,1", "0.1,0.2"), ("0,1", "0.1,0.2"),
                            ("1,nan", "0.1,0.2"), ("1,2", "0.1,9"), ("a,b", "0.1,0.2")):
            self.assertRaises(CommandError, self.curve, FLOW=flow, EXTRA=extra)
        self.assertEqual(self.applied, [(.032, .03)])
        self.assertFalse(self.stepper.get_status(0.)["pressure_curve"])

    def test_the_curve_passes_its_points_and_only_rises(self):
        points = [(.5, .056), (1., .092), (2., .11), (6., .3)]
        speeds, extras = self.module.pressure_curve(points)
        self.assertEqual((speeds[0], extras[0]), (0., 0.))
        for rising in (speeds, extras):
            self.assertTrue(all(b > a for a, b in zip(rising, rising[1:])), rising)
        self.assertAlmostEqual(extras[-1], .3, places=9)
        for v, extra in points:
            self.assertAlmostEqual(curve_at(v, (speeds, extras)), extra, delta=.02 * extra)


class MaxFlowTests(unittest.TestCase):
    """Printing moves over the max flow slow down to it, and nothing else about any move changes."""

    def setUp(self):
        modules = {name: types.ModuleType(name) for name in ("mcu", "chelper", "kinematics", "kinematics.extruder",
                                                            "extras", "extras.motion_queuing")}
        modules["extras"].motion_queuing = modules["extras.motion_queuing"]
        modules["extras.motion_queuing"].BGFLUSH_SG_HIGH_TIME = 2.2
        self.toolhead = load_source("vo_test_flow_toolhead", REPO_ROOT / "klipper/klippy/toolhead.py",
                                    stand_ins=modules)
        module = load_source("vo_test_flow_extruder", REPO_ROOT / "klipper/klippy/kinematics/extruder.py",
                             stand_ins={name: types.ModuleType(name) for name in ("chelper", "stepper")})
        self.head = types.SimpleNamespace(max_accel=10000., junction_deviation=.01, max_velocity=600.,
                                          mcr_pseudo_accel=5000., printer=None)
        self.extruder = e = object.__new__(module.PrinterExtruder)
        e.heater, e.printer = types.SimpleNamespace(can_extrude=True), None
        e.nozzle_diameter, e.filament_area, e.max_extrude_ratio = .4, 2.4053, .3
        e.max_e_dist, e.max_e_velocity, e.max_e_accel, e.max_flow_moves = 100., 60., 5000., 0
        e.set_max_flow(0.)

    def speed(self, end, speed, flow):
        self.extruder.set_max_flow(flow)
        move = self.toolhead.Move(self.head, [0., 0., 0., 0.], end, speed)
        accel = move.accel
        self.extruder.check_move(move, 3)
        self.assertEqual(move.accel if end[0] else accel, accel)
        return move.max_cruise_v2 ** .5

    def test_a_printing_move_slows_to_the_max_flow_along_the_same_path(self):
        area = .45 * .2  # mm2 of line, so 300 mm/s is 27 mm3/s
        line = [20., 0., 0., 20. * area / 2.4053]
        self.assertAlmostEqual(self.speed(line, 300., 18.), 200.)
        self.assertEqual(self.extruder.max_flow_moves, 1)
        for end, speed, flow in ((line, 199., 18.), (line, 300., 0.), (line, 300., 40.), ([20., 0., 0., 0.001], 300., 18.),
                                 ([20., 0., 0., -.5], 100., 4.), ([0., 0., 0., 5.], 40., 4.)):
            with self.subTest(end=end, speed=speed, flow=flow):
                self.assertAlmostEqual(self.speed(end, speed, flow), self.speed(end, speed, 0.))
        self.assertEqual(self.extruder.max_flow_moves, 1)

    def test_a_slicers_rounding_at_the_same_flow_isnt_slowing_the_print(self):
        self.assertAlmostEqual(self.speed([20., 0., 0., 20. * .0905 / 2.4053], 200., 18.), 18. / .0905)
        self.assertEqual(self.extruder.max_flow_moves, 0)


if __name__ == "__main__":
    unittest.main()
