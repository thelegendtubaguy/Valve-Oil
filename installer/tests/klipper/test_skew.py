"""Skew profiles (vo_skew) and Klipper's skew_correction, which corrects with them: the calculator line they are saved
from (issue #936), what is refused, and the correction's place among Klipper's move transforms. Whole prints are in
installer/tests/gcode_flow/test_skew.py."""
from __future__ import annotations

import ast
import json
import math
import types
import unittest

from installer.tests.helpers import REPO_ROOT, load_source
from installer.tests.klipper_fakes import CommandError, Reactor, load_extra

skew = load_extra("skew")
skew_correction = load_source("vo_test_skew_correction", REPO_ROOT / "klipper/klippy/extras/skew_correction.py")

REPORTED = {"XY": "141.3363,141.5064,99.8692", "XZ": "141.4426,141.4001,99.8692", "YZ": "141.4166,141.4261,99.8417"}
FACTORS = (-0.0012027932, 0.0003005214, -0.0000671755)
DEGREE = math.radians(1.)
START = [100., 100., 10., 0.]


class Command:
    error = CommandError

    def __init__(self, **params):
        self.params = params

    def get(self, name, default=None):
        return self.params.get(name, default)

    def get_int(self, name, default=None):
        return int(self.params.get(name, default))

    def respond_info(self, message):
        pass


class Toolhead:
    def __init__(self):
        self.commanded_pos = list(START)
        self.moves = []

    def get_position(self):
        return list(self.commanded_pos)

    def move(self, newpos, speed):
        self.moves.append([round(value, 6) for value in newpos])
        self.commanded_pos[:] = newpos

    def get_status(self, eventtime):
        return {"axis_minimum": [-2., -5., 0., 0.], "axis_maximum": [392., 410., 340., 0.]}


class GcodeMove:
    """Klipper's gcode_move as far as its transforms go."""

    def __init__(self, toolhead):
        self.toolhead, self.move_transform, self.last_position = toolhead, None, list(START)

    def set_move_transform(self, transform, force=False):
        old, self.move_transform = self.move_transform or self.toolhead, transform
        return old

    def reset_last_position(self):
        self.last_position = (self.move_transform or self.toolhead).get_position()

    def g1(self, x=None, y=None, z=None, e=0.):
        for axis, value in enumerate((x, y, z)):
            if value is not None:
                self.last_position[axis] = value
        self.last_position[3] += e
        (self.move_transform or self.toolhead).move(self.last_position, 100.)


class Raised:
    """A transform that raises Z, as the bed mesh does, or passes moves on, as quiet hours does."""

    def __init__(self, gcode_move, z=0., link="next_transform"):
        self.z, self.link = z, link
        setattr(self, link, gcode_move.set_move_transform(self, force=True))

    def get_position(self):
        x, y, z, e = getattr(self, self.link).get_position()
        return [x, y, z - self.z, e]

    def move(self, newpos, speed):
        x, y, z, e = newpos
        getattr(self, self.link).move([x, y, z + self.z, e], speed)


class Printer:
    def __init__(self, variables=None, own_section=False, own_profiles=None):
        self.reactor, self.toolhead, self.events = Reactor(), Toolhead(), {}
        self.gcode_move = GcodeMove(self.toolhead)
        self.commands = {}
        self.off_the_part = False
        self.own_section, self.own_profiles = own_section, own_profiles or {}
        gcode = types.SimpleNamespace(
            register_command=self._register_command,
            create_gcode_command=lambda name, line, params: Command(**params))
        saved = types.SimpleNamespace(allVariables=dict(variables or {}))
        self.saves = 0

        def save(gcmd):
            self.saves += 1
            saved.allVariables[gcmd.params["VARIABLE"]] = ast.literal_eval(gcmd.params["VALUE"])
        saved.cmd_SAVE_VARIABLE = save
        self.variables = saved.allVariables
        self.objects = {"gcode": gcode, "gcode_move": self.gcode_move, "toolhead": self.toolhead,
                        "save_variables": saved, "print_stats": types.SimpleNamespace(state="standby"),
                        "vo_box_flow_recovery": types.SimpleNamespace(off_the_part=lambda: self.off_the_part)}
        self.vo_skew = skew.load_config(self)
        self.skew = self.objects["skew_correction"]
        self.send_event("klippy:connect")
        self.send_event("klippy:ready")

    # Klipper's config
    def get_printer(self):
        return self

    def has_section(self, name):
        return self.own_section

    def get_name(self):
        return "skew_correction"

    def get_prefix_sections(self, name):
        return [types.SimpleNamespace(get_name=lambda name=name: f"skew_correction {name}",
                                      getfloat=lambda option, factors=factors: dict(
                                          zip(("xy_skew", "xz_skew", "yz_skew"), factors))[option])
                for name, factors in self.own_profiles.items()]

    # Klipper's printer
    def load_object(self, config, name):
        self.objects[name] = skew_correction.load_config(config)
        return self.objects[name]

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def get_reactor(self):
        return self.reactor

    def register_event_handler(self, name, handler):
        self.events.setdefault(name, []).append(handler)

    def send_event(self, name, *args):
        for handler in self.events.get(name, []):
            handler(*args)

    def _register_command(self, name, handler, desc=None):
        if handler is None:
            return self.commands.pop(name, None)
        self.commands[name] = handler

    def run(self, name, **params):
        self.commands[name](Command(**params))

    def status(self):
        return self.vo_skew.get_status(0.)

    def print_state(self, state):
        old, self.objects["print_stats"].state = self.objects["print_stats"].state, state
        self.send_event("print_stats:printer_stats_changed", old, state)

    def start_print(self):
        self.print_state("printing")
        self.send_event("vo_prime_handoff:retract")


class ProfileTests(unittest.TestCase):
    def refused(self, printer, message, **params):
        with self.assertRaisesRegex(CommandError, message):
            printer.run("VO_SKEW_PROFILE", **params)
        self.assertEqual(printer.saves, 0)

    def test_the_calculators_line_is_saved_and_chosen(self):
        printer = Printer()
        printer.run("VO_SKEW_PROFILE", SAVE=" Calilantern ", **REPORTED)
        status = printer.status()
        self.assertEqual(status["profile"], "Calilantern")
        self.assertEqual(status["profiles"], [{"name": "Calilantern", "removable": True,
                                               "xy": -0.0689, "xz": 0.0172, "yz": -0.0038}])
        for saved, factor, plane in zip(printer.variables["vo_skew_profiles"]["Calilantern"], FACTORS, REPORTED):
            self.assertAlmostEqual(saved, factor, places=10)
            # What Klipper's own SET_SKEW makes of the same lengths.
            lengths = [float(length) for length in REPORTED[plane].split(",")]
            self.assertEqual(saved, skew_correction.calc_skew_factor(*lengths))

    def test_a_plane_the_line_leaves_out_has_no_correction_and_a_name_used_again_is_replaced(self):
        printer = Printer()
        printer.run("VO_SKEW_PROFILE", SAVE="PLA", **REPORTED)
        printer.run("VO_SKEW_PROFILE", SAVE="PLA", XZ=REPORTED["XZ"])
        self.assertEqual(printer.status()["profiles"], [{"name": "PLA", "removable": True, "xy": 0., "xz": 0.0172,
                                                         "yz": 0.}])

    def test_a_line_that_cant_be_right_is_refused_and_saves_nothing(self):
        for value in ("99.8692,141.5064,141.3363", "1,2", "a,b,c", "141,141,0", "-141,141,99", "nan,141,99", "",
                      "141,141,99,1", "inf,inf,inf", "100,100,200"):
            with self.subTest(value=value):
                self.refused(Printer(), "has no XY, XZ, or YZ" if not value else "XY isn't a possible measurement",
                             SAVE="PLA", XY=value)
        self.refused(Printer(), "XZ is 1.41° off", SAVE="PLA", XY=REPORTED["XY"], XZ="140,143.5,100")
        for name in ("", "  ", "100% PLA", "a" * 41, "a\nb"):
            with self.subTest(name=name):
                self.refused(Printer(), "Name the skew profile", SAVE=name, **REPORTED)
        self.refused(Printer(), "No skew profile named PLA", USE="PLA")
        self.refused(Printer(), "No skew profile named PLA", REMOVE="PLA")
        self.refused(Printer(), "needs SAVE=")

    def test_the_page_and_the_printer_read_a_line_the_same_way(self):
        # Valve Oil UI's skew.test.ts reads the same file.
        lines = json.loads((REPO_ROOT / "ui/src/components/tune/fixtures/skew/lines.json").read_text(encoding="utf-8"))
        for case in lines:
            with self.subTest(case["line"]):
                printer = Printer()
                params = dict(word.split("=", 1) for word in case["line"].split()[1:])
                try:
                    printer.run("VO_SKEW_PROFILE", SAVE="PLA", **params)
                    profile, = printer.status()["profiles"]
                    result = {plane: profile[plane] for plane in ("xy", "xz", "yz")}
                except CommandError as error:
                    result = {"error": str(error)}
                self.assertEqual(result, {key: value for key, value in case.items() if key != "line"})

    def test_removing_the_chosen_profile_chooses_off(self):
        printer = Printer()
        for name in ("PLA", "ASA"):
            printer.run("VO_SKEW_PROFILE", SAVE=name, **REPORTED)
        printer.run("VO_SKEW_PROFILE", REMOVE="PLA")
        self.assertEqual(printer.status()["profile"], "ASA")
        printer.run("VO_SKEW_PROFILE", REMOVE="ASA")
        self.assertEqual((printer.status()["profile"], printer.status()["profiles"]), ("", []))
        self.assertEqual(printer.variables, {"vo_skew_profiles": {}, "vo_skew_profile": ""})

    def test_an_operators_own_profiles_are_listed_and_chosen_but_not_removed(self):
        printer = Printer(own_section=True, own_profiles={"mine": FACTORS, "bent frame": (.03, 0., 0.)})
        self.assertEqual([(profile["name"], profile["removable"]) for profile in printer.status()["profiles"]],
                         [("mine", False)])
        printer.run("VO_SKEW_PROFILE", USE="mine")
        with self.assertRaisesRegex(CommandError, "No skew profile named mine to remove"):
            printer.run("VO_SKEW_PROFILE", REMOVE="mine")
        printer.start_print()
        self.assertEqual(printer.status()["print_factors"], list(FACTORS))
        # Klipper's own commands stay.
        printer.run("SKEW_PROFILE", LOAD="bent frame")
        self.assertEqual(printer.status()["print_factors"], [.03, 0., 0.])

    def test_without_the_operators_section_klipper_cant_save_one(self):
        """SKEW_PROFILE SAVE and SAVE_CONFIG would leave a [skew_correction <name>] section, on which QIDI's Klipper
        doesn't start after an uninstall."""
        self.assertNotIn("SKEW_PROFILE", Printer().commands)
        self.assertIn("SKEW_PROFILE", Printer(own_section=True).commands)

    def test_unreadable_saved_variables_mean_off(self):
        for saved in (None, 3, "x", {"PLA": None}, {"PLA": [1, 2]}, {"PLA": ["a", "b", "c"]}, {"PLA": [.5, 0, 0]},
                      {3: [0, 0, 0]}):
            with self.subTest(saved=saved):
                printer = Printer({"vo_skew_profiles": saved, "vo_skew_profile": "PLA"})
                self.assertEqual((printer.status()["profile"], printer.status()["profiles"]), ("", []))
                printer.start_print()
                self.assertIsNone(printer.gcode_move.move_transform)

    def test_the_status_is_the_same_object_until_it_changes(self):
        """Klipper sends Moonraker what changed by comparing with the last one."""
        printer = Printer()
        printer.run("VO_SKEW_PROFILE", SAVE="PLA", **REPORTED)
        self.assertIs(printer.status(), printer.status())


class CorrectionTests(unittest.TestCase):
    def printer(self, factors=(DEGREE, 0., 0.)):
        return Printer({"vo_skew_profiles": {"PLA": list(factors)}, "vo_skew_profile": "PLA"})

    def chain(self, printer):
        names, current = [], printer.gcode_move.move_transform
        while current is not None and current is not printer.toolhead:
            names.append(current)
            current = getattr(current, "next_transform", None) or getattr(current, "normal_transform", None)
        return names

    def test_moves_pass_through_it_only_while_it_corrects(self):
        """Between the bed mesh below, which has to see where the nozzle goes, and a cancelled part's or the tuning
        tower's transform above, wherever they join."""
        printer = self.printer()
        mesh = Raised(printer.gcode_move, .2)
        printer.print_state("printing")
        self.assertEqual(self.chain(printer), [mesh])
        printer.send_event("vo_prime_handoff:retract")
        self.assertEqual(self.chain(printer), [printer.skew, mesh])
        cancelled = Raised(printer.gcode_move)
        printer.gcode_move.g1(200., 200., 5.)
        self.assertEqual(printer.toolhead.moves[-1], [round(200. - 200. * DEGREE, 6), 200., 5.2, 0.])
        printer.send_event("print_stats_manager:main_stats_changed", "printing", "print_end")
        self.assertEqual(self.chain(printer), [cancelled, mesh])

        tower = Raised(printer.gcode_move, link="normal_transform")
        printer.run("SET_SKEW", XY=REPORTED["XY"])
        printer.run("SET_SKEW", XZ=REPORTED["XZ"])
        self.assertEqual(self.chain(printer), [printer.skew, tower, cancelled, mesh])
        top = Raised(printer.gcode_move, link="normal_transform")
        printer.run("SET_SKEW", CLEAR=1)
        self.assertEqual(self.chain(printer), [top, tower, cancelled, mesh])

    def test_taking_it_out_or_putting_it_in_moves_nothing(self):
        printer = self.printer()
        printer.start_print()
        self.assertEqual(printer.toolhead.moves, [])
        # Klipper's G-code position is the one that puts the nozzle where it is.
        printer.gcode_move.g1(z=11.)
        printer.gcode_move.g1(200., 200.)
        printer.print_state("cancelled")
        self.assertEqual(printer.gcode_move.last_position[:2], [200. - 200. * DEGREE, 200.])
        self.assertEqual(len(printer.toolhead.moves), 2)

    def test_a_filament_change_or_a_pause_leaves_the_part_and_comes_back_in_place(self):
        """The pause's retract and lift go straight up from where the line ended. The move away goes to the printer's
        own position, and the line after the return starts where it does on the layer below, not at the resume's
        uncorrected return."""
        printer = self.printer()
        printer.start_print()
        shift = 200. * DEGREE
        printer.gcode_move.g1(200., 200., 5., 1.)
        printer.off_the_part = True
        printer.gcode_move.g1(e=-1.)
        printer.gcode_move.g1(z=10.)
        self.assertEqual([move[0] for move in printer.toolhead.moves], [round(200. - shift, 6)] * 3)
        printer.gcode_move.g1(y=403.)
        self.assertEqual(printer.toolhead.moves[-1][:2], [200., 403.])
        printer.gcode_move.g1(200., 200.)
        printer.gcode_move.reset_last_position()
        self.assertEqual(printer.toolhead.moves[-1][:2], [200., 200.])
        printer.toolhead.moves.clear()
        printer.off_the_part = False
        printer.gcode_move.g1(z=5.)
        printer.gcode_move.g1(210., e=2.)
        self.assertEqual(printer.toolhead.moves, [
            [200., 200., 5., 0.], [round(200. - shift, 6), 200., 5., 0.], [round(210. - shift, 6), 200., 5., 2.]])

    def test_a_travel_after_a_filament_change_goes_straight_to_its_corrected_place(self):
        printer = self.printer()
        printer.start_print()
        printer.off_the_part = True
        printer.gcode_move.g1(135., 403.)
        printer.off_the_part = False
        # The slicer's change primes at the chute after TOOL_CHANGE_END.
        printer.gcode_move.g1(e=3.)
        self.assertEqual(printer.toolhead.moves[-1], [135., 403., 10., 3.])
        printer.gcode_move.g1(200., 200.)
        self.assertEqual(printer.toolhead.moves[-1], [round(200. - 200. * DEGREE, 6), 200., 10., 3.])
        self.assertEqual(len(printer.toolhead.moves), 3)

    def test_the_way_straight_out_of_the_chute_stays_straight(self):
        """The Q2's change G-code leaves its chute pocket with G1 Y270 after TOOL_CHANGE_END."""
        printer = self.printer()
        printer.start_print()
        printer.off_the_part = True
        printer.gcode_move.g1(85., 287.5)
        printer.off_the_part = False
        printer.gcode_move.g1(y=270.)
        self.assertEqual(printer.toolhead.moves[-1][:2], [85., 270.])
        # Travels along one axis at a time, then a line: it starts and ends in its own place.
        printer.gcode_move.g1(y=200.)
        printer.gcode_move.g1(x=200.)
        self.assertEqual(printer.toolhead.moves[-1][:2], [200., 200.])
        printer.gcode_move.g1(x=210., e=1.)
        shift = 200. * DEGREE
        self.assertEqual([move[0] for move in printer.toolhead.moves[-2:]],
                         [round(200. - shift, 6), round(210. - shift, 6)])
        printer.gcode_move.g1(x=220.)
        self.assertEqual(printer.toolhead.moves[-1][0], round(220. - shift, 6))

    def test_a_home_during_a_print_takes_the_position_it_left(self):
        printer = self.printer()
        printer.start_print()
        printer.gcode_move.g1(200., 200.)
        printer.toolhead.commanded_pos[:2] = [390., 200.]
        printer.gcode_move.reset_last_position()
        self.assertAlmostEqual(printer.gcode_move.last_position[0], 390. + 200. * DEGREE)
        printer.gcode_move.g1(200., 200.)
        self.assertAlmostEqual(printer.toolhead.commanded_pos[0], 200. - 200. * DEGREE, places=5)

    def test_a_corrected_move_stops_at_the_travels_end(self):
        """The Max 4's X runs from -2 to 392 mm and its bed to 390."""
        for sign, corner, place in ((1., (0., 390.), -2.), (-1., (390., 390.), 392.)):
            with self.subTest(sign=sign):
                printer = self.printer((sign * DEGREE, 0., 0.))
                printer.start_print()
                printer.gcode_move.g1(*corner)
                self.assertEqual(printer.toolhead.moves[-1][:2], [place, 390.])
                # The print's own position isn't lost at the end of the travel.
                printer.gcode_move.reset_last_position()
                self.assertEqual(printer.gcode_move.last_position[:2], list(corner))
                printer.gcode_move.g1(500., 390.)
                self.assertEqual(printer.toolhead.moves[-1][:2], [500., 390.])

    def test_a_power_loss_resume_goes_on_with_its_factors(self):
        printer = self.printer()
        for unreadable in (None, [], [1.], ["x", 0, 0], [.5, 0., 0.], [0., 0., 0.]):
            printer.vo_skew.resume(unreadable)
            self.assertEqual(self.chain(printer), [])
        printer.print_state("printing")
        printer.vo_skew.resume([DEGREE, 0., 0.])
        self.assertEqual(printer.status()["print_profile"], "PLA")
        self.assertEqual(printer.status()["print_factors"], [DEGREE, 0., 0.])
        printer.gcode_move.g1(110., e=1.)
        shift = 100. * DEGREE
        self.assertEqual([move[0] for move in printer.toolhead.moves], [round(100. - shift, 6), round(110. - shift, 6)])
        printer.print_state("complete")
        self.assertEqual(self.chain(printer), [])

    def test_a_correction_that_cant_be_set_doesnt_fail_the_print(self):
        printer = self.printer()
        printer.toolhead.get_status = lambda eventtime: {}
        with self.assertLogs(level="ERROR"):
            printer.start_print()
        printer.gcode_move.g1(200., 200.)
        self.assertEqual(printer.toolhead.moves, [[200., 200., 10., 0.]])


if __name__ == "__main__":
    unittest.main()
