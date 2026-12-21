from __future__ import annotations

import hashlib
import os
import tempfile
import unittest

from installer.tests.klipper_fakes import load_extra


MAX4_BUILD = "58ee8c61bffc3d4e18edc9e56a326495b6a218348bbfb13f7a012a946039b0a5"
PLUS5_BUILD = "fc20d82a58b740c0d5e23a4043c23f3d2b9dcb386e72cda4e4619292331f6589"
SMART5_BUILD = "6adf93a01d6a8969e4bffa85d01d9130f503676aca65d77f130bb8e7e902df56"
Q2_BUILD = "a4605558372251f45408cffb9816ef1d597467cd7c2ec15c2e901d8ec16e2aed"


class GCode:
    def __init__(self):
        self.responses = []

    def respond_info(self, message):
        self.responses.append(message)


class SaveVariables:
    def __init__(self):
        self.allVariables = {}


class BoxExtras:
    """QIDI's box_extras lookup: the saved variable if set, else the default passed."""

    def __init__(self, save_variables):
        self.save_variables = save_variables

    def get_value_by_key(self, key, default):
        return self.save_variables.allVariables.get(key, default)


class BoxStepper:
    def __init__(self):
        self.calls = []

    def do_home_three_steps(self, *args):
        self.calls.append(("load", args))

    def do_home_double_steps(self, *args):
        self.calls.append(("unload", args))


class Printer:
    def __init__(self, slots):
        self.gcode = GCode()
        self.save_variables = SaveVariables()
        self.box_extras = BoxExtras(self.save_variables)
        self.steppers = {"box_stepper slot%d" % i: BoxStepper() for i in range(slots)}
        self.handlers = {}

    def lookup_object(self, name, default=None):
        return {"gcode": self.gcode, "save_variables": self.save_variables, "box_extras": self.box_extras}.get(
            name, default
        )

    def lookup_objects(self, module):
        return list(self.steppers.items())

    def register_event_handler(self, event, handler):
        self.handlers[event] = handler


class Config:
    def __init__(self, printer):
        self.printer = printer

    def get_printer(self):
        return self.printer


ENDSTOPS_E = [(object(), "e_endstop")]
ENDSTOPS_B = [(object(), "b_endstop")]


class BuildHashTest(unittest.TestCase):
    def test_a_replaced_box_stepper_is_hashed_again(self):
        # The hash is kept for RESTART, FIRMWARE_RESTART, and SAVE_CONFIG, which keep the module loaded; a QIDI update
        # that replaces box_stepper.so between them must still be recognized as the build it is.
        module = load_extra("box_feed_motion")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = os.path.join(folder.name, "box_stepper.so")
        for content in (b"first build", b"first build", b"second build!", b"second build!"):
            if not os.path.exists(path) or open(path, "rb").read() != content:
                with open(path, "wb") as handle:
                    handle.write(content)
            self.assertEqual(module._hash_file(path), hashlib.sha256(content).hexdigest())


class BoxFeedMotionTests(unittest.TestCase):
    def start(self, build):
        module = load_extra("box_feed_motion")
        module._hash_file = lambda path: build
        printer = Printer(4)
        motion = module.BoxFeedMotion(Config(printer))
        printer.handlers["klippy:ready"]()
        return module, printer, motion

    def lookup(self, printer, key, default):
        return printer.box_extras.get_value_by_key(key, default)

    @staticmethod
    def save(module, printer, **settings):
        """Save settings for all slots as VO_BOX_MOTION does, which vo_box_motion registers now; None unsets one."""
        names = {key.upper(): name for key, name, *_rest in module.SETTINGS}
        variables = dict(printer.save_variables.allVariables)
        variables.update((names[key], value) for key, value in settings.items())
        printer.save_variables.allVariables = variables

    def test_plus5_unset_settings_keep_qidi_values(self):
        _module, printer, motion = self.start(PLUS5_BUILD)

        for key, default in (
            ("extruder_load_length_2", 720),
            ("extruder_load_length_1_speed", 85),
            ("extruder_load_length_2_speed", 100),
            ("extruder_load_length_3_speed", 25),
            ("extruder_unload_length_1_speed", 100),
            ("extruder_unload_length_2_speed", 80),
            ("exl_2", 100),
            ("extruder_load_length_3", 250),
        ):
            with self.subTest(key=key):
                self.assertEqual(self.lookup(printer, key, default), default)

        status = motion.get_status()
        self.assertTrue(status["active"])
        self.assertEqual(status["layout"], "single")
        self.assertEqual(status["fields"], status["global_only"])
        self.assertIn("hub_speed", status["fields"])
        self.assertNotIn("fast_speed_1", status["fields"])
        self.assertEqual(status["effective"]["fast_length"], 720)
        self.assertEqual(status["slots"], {})

    def test_plus5_settings_answer_qidis_lookups(self):
        module, printer, motion = self.start(PLUS5_BUILD)

        self.save(module, printer, HUB_SPEED=120, PARK_SPEED=110, FAST_LENGTH=900, FAST_SPEED=130,
                          APPROACH_SPEED=30, UNLOAD_SPEED=140)
        self.assertEqual(self.lookup(printer, "extruder_load_length_1_speed", 85), 120)
        self.assertEqual(self.lookup(printer, "extruder_unload_length_2_speed", 80), 110)
        self.assertEqual(self.lookup(printer, "extruder_load_length_2", 720), 900)
        self.assertEqual(self.lookup(printer, "extruder_load_length_2_speed", 100), 130)
        self.assertEqual(self.lookup(printer, "extruder_load_length_3_speed", 25), 30)
        self.assertEqual(self.lookup(printer, "extruder_unload_length_1_speed", 100), 140)

        self.save(module, printer, FAST_LENGTH=None, HUB_SPEED=None)
        self.assertEqual(self.lookup(printer, "extruder_load_length_2", 720), 720)
        self.assertEqual(self.lookup(printer, "extruder_load_length_1_speed", 85), 85)

    def test_max4_staged_load_takes_the_saved_approach_speed(self):
        module, printer, motion = self.start(MAX4_BUILD)
        stepper = printer.steppers["box_stepper slot0"]

        stepper.do_home_three_steps(ENDSTOPS_E, 550, 380, 240, 85, 65, 10, 100, False)
        self.assertEqual(stepper.calls[-1][1][1:8], (550, 380, 240, 85, 65, 10, 100))

        self.save(module, printer, APPROACH_SPEED=25)
        stepper.do_home_three_steps(ENDSTOPS_E, 550, 380, 240, 85, 65, 10, 100, False)
        _kind, args = stepper.calls[-1]
        self.assertEqual(args[6], 25)
        self.assertEqual(args[1] + args[2], 930)
        self.assertEqual(motion.get_status()["slots"]["slot0"]["load"]["approach_speed"], 25)

    def test_max4_hub_and_park_speeds_answer_qidis_lookups(self):
        module, printer, motion = self.start(MAX4_BUILD)

        self.assertEqual(self.lookup(printer, "extruder_load_length_1_speed", 85), 85)
        self.save(module, printer, HUB_SPEED=120, PARK_SPEED=100)
        self.assertEqual(self.lookup(printer, "extruder_load_length_1_speed", 85), 120)
        self.assertEqual(self.lookup(printer, "extruder_unload_length_2_speed", 80), 100)
        # The Max 4's load lengths stay with its three-stage home.
        self.assertEqual(self.lookup(printer, "extruder_load_length_2", 720), 720)

        status = motion.get_status()
        self.assertEqual(status["layout"], "staged")
        self.assertIn("park_speed", status["global_only"])
        self.assertNotIn("fast_speed_1", status["global_only"])

    def test_park_settings_answer_both_of_qidis_parks(self):
        # QIDI parks behind the hub after an unload (extruder_unload_length_2) and after the slot load it runs at
        # insertion and for RELOAD_ALL (slot_load_length_3), passing the distance as a negative length.
        parks = (("extruder_unload_length_2", -260, 80, 50), ("slot_load_length_3", -260, 80, 50))
        for build in (MAX4_BUILD, PLUS5_BUILD, SMART5_BUILD, Q2_BUILD):
            with self.subTest(build=build[:8]):
                module, printer, motion = self.start(build)
                for key, length, speed, accel in parks:
                    self.assertEqual(self.lookup(printer, key, length), length)
                    self.assertEqual(self.lookup(printer, key + "_speed", speed), speed)
                    self.assertEqual(self.lookup(printer, key + "_accel", accel), accel)

                self.save(module, printer, PARK_LENGTH=500, PARK_SPEED=100, PARK_ACCEL=120)
                for key, length, speed, accel in parks:
                    self.assertEqual(self.lookup(printer, key, length), -500)
                    self.assertEqual(self.lookup(printer, key + "_speed", speed), 100)
                    self.assertEqual(self.lookup(printer, key + "_accel", accel), 120)
                status = motion.get_status()
                self.assertEqual(status["vendor"]["park_length"], 260)
                self.assertEqual((status["effective"]["park_length"], status["effective"]["park_accel"]), (500, 120))
                self.assertTrue({"park_length", "park_accel"} <= set(status["global_only"]))

                self.save(module, printer, PARK_LENGTH=None, PARK_ACCEL=None)
                self.assertEqual(self.lookup(printer, "slot_load_length_3", -260), -260)
                self.assertEqual(self.lookup(printer, "extruder_unload_length_2_accel", 50), 50)

    def test_smart5_and_q2_settings_answer_qidis_lookups(self):
        # The Smart 5, Q2, and Q2C run the Plus 5's single-move Box code with QIDI values of their own, and take the
        # same settings (issue #856). The Q2's load pushes 200 mm before its run to the hub, at the hub speed too.
        for build, vendor in ((SMART5_BUILD, {"fast_length": 610, "approach_speed": 10, "unload_extruder_length": 120}),
                              (Q2_BUILD, {"hub_speed": 10, "fast_length": 660, "load_accel": 300})):
            with self.subTest(build=build[:8]):
                module, printer, motion = self.start(build)
                status = motion.get_status()
                self.assertTrue(status["active"])
                self.assertEqual(status["layout"], "single")
                self.assertEqual(status["fields"], status["global_only"])
                self.assertEqual({key: status["vendor"][key] for key in vendor}, vendor)
                self.assertEqual(self.lookup(printer, "extruder_load_length_2", 610), 610)

                self.save(module, printer, HUB_SPEED=60, FAST_LENGTH=700, FAST_SPEED=90, APPROACH_SPEED=15,
                                  LOAD_ACCEL=120, UNLOAD_SPEED=80, UNLOAD_ACCEL=60, UNLOAD_EXTRUDER_LENGTH=90)
                for key, default, answer in (("load_hub_length_1_speed", 80, 60), ("extruder_load_length_1_speed", 10, 60),
                                             ("extruder_load_length_2", 660, 700), ("extruder_load_length_2_speed", 100, 90),
                                             ("extruder_load_length_2_accel", 300, 120),
                                             ("extruder_load_length_3_speed", 10, 15),
                                             ("extruder_unload_length_1_speed", 65, 80),
                                             ("extruder_unload_length_1_accel", 50, 60), ("exl_2", 120, 90)):
                    self.assertEqual(self.lookup(printer, key, default), answer)

    def test_an_invalid_saved_park_length_keeps_qidis(self):
        _module, printer, motion = self.start(MAX4_BUILD)
        printer.save_variables.allVariables = {"vo_box_park_length": 5000}

        self.assertEqual(self.lookup(printer, "extruder_unload_length_2", -260), -260)
        self.assertTrue(any("park_length" in problem for problem in motion.get_status()["problems"]))

    def test_unknown_build_stays_inactive(self):
        _module, printer, motion = self.start("0" * 64)

        self.assertFalse(motion.get_status()["active"])
        self.assertEqual(self.lookup(printer, "extruder_load_length_2", 720), 720)


if __name__ == "__main__":
    unittest.main()
