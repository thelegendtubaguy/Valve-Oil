"""What Valve Oil's Box modules read on a Q2, by the names recorded on one.

The fixture lists names only: the keys of a get_status recorded on a Q2 with one Box, the keys of every object's
get_status and the object names in standby, the commands its compiled Box modules had, and each file's SHA-256.

The Q2's Box reports its firmware as KLP_MCU_MKS_V2_1.1.3, which is what identifies it, with the file hashes; QIDI's
release number for the Box image is not what the Box reports.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from installer.tests.klipper.test_box_monitors import box_chip_sensors
from installer.tests.klipper_fakes import load_extra


ROOT = Path(__file__).resolve().parents[3]
EXTRAS = ROOT / "installer" / "klipper" / "extras"
Q2 = json.loads((ROOT / "installer" / "tests" / "fixtures" / "qidi_box" / "q2.json").read_text(encoding="utf-8"))
# Each file's SHA-256 on QIDI firmware 01.01.03.04. The fixture was recorded on a Q2 with 01.01.03.02, so the files
# 01.01.03.04 changed replace those builds. The names it lists are the earlier builds'.
Q2_SHA256 = {**Q2["sha256"], **Q2["sha256_01.01.03.04"]}

LINK_STATS = tuple("mcu mcu_box1.last_stats." + field for field in (
    "bytes_retransmit", "bytes_invalid", "send_seq", "receive_seq", "retransmit_seq", "ready_bytes",
    "upcoming_bytes", "rto", "srtt", "rttvar", "mcu_awake", "freq", "adj"))

# The status keys of Klipper's and the boards' that each module reads.
STATUS = {
    "box_slot_jog": ("print_stats.state",),
    "box_spool_roll": ("print_stats.state", "heater_generic heater_box1.target", "save_variables.variables.slot_sync",
                       "save_variables.variables.last_load_slot"),
    "box_motion_insert": ("save_variables.variables.auto_read_rfid", "save_variables.variables.auto_init_detect",
                          "save_variables.variables.slot_sync", "save_variables.variables.last_load_slot"),
    "box_humidity": ("aht20_f heater_box1.humidity", "aht20_f heater_box1.temperature",
                     "save_variables.variables.box_count", "print_stats.state"),
    "box_runout_continue": ("box_stepper slot0.runout_button", "pause_resume.is_paused", "print_stats.state",
                            "save_variables.variables.extrude_state", "save_variables.variables.box_count"),
    "box_heater_refresh": ("temperature_sensor heater_temp_a_box1.temperature",
                           "temperature_sensor heater_temp_b_box1.temperature"),
    "box_link_monitor": LINK_STATS + ("print_stats.state", "heater_generic heater_box1.target",
                                      "heater_generic heater_box1.temperature", "heater_generic heater_box1.power",
                                      "temperature_sensor heater_temp_a_box1.temperature",
                                      "temperature_sensor heater_temp_b_box1.temperature"),
    "box_watch": ("print_stats.state", "mcu mcu_box1.mcu_constants.CLOCK_FREQ"),
    "box_circulation": ("temperature_sensor heater_temp_a_box1.temperature",
                        "temperature_sensor heater_temp_b_box1.temperature"),
}


def has_status(path):
    return any(_has_key(root, path) for root in (Q2["status"], Q2["standby_status"]))


def _has_key(node, path):
    for key in path.split("."):
        if isinstance(node, list):
            node = node[0] if node else {}
        if not isinstance(node, dict) or key not in node:
            return False
        node = node[key]
    return True


class Q2BoxNamesTest(unittest.TestCase):
    def test_modules_find_the_status_keys_they_read(self) -> None:
        for module, paths in STATUS.items():
            source = (EXTRAS / f"{module}.py").read_text(encoding="utf-8")
            for path in paths:
                with self.subTest(module=module, status=path):
                    self.assertTrue(has_status(path))
                    self.assertIn(path.rsplit(".", 1)[-1], source)

    def test_standby_status_holds_names_only(self) -> None:
        def leaves(node):
            if isinstance(node, dict):
                for value in node.values():
                    yield from leaves(value)
            elif isinstance(node, list):
                for value in node:
                    yield from leaves(value)
            else:
                yield node
        self.assertEqual(set(leaves(Q2["standby_status"])), {None})

    def test_box_objects_match_the_names_modules_look_for(self) -> None:
        heater_refresh = load_extra("box_heater_refresh")
        objects = Q2["objects"]
        sensors = box_chip_sensors(*(name for name in objects if name == "mcu" or name.startswith("mcu ")))
        self.assertEqual({name: options["sensor_mcu"] for name, options in sensors.items()},
                         {"temperature_sensor Box1_MCU": "mcu_box1"})
        self.assertEqual([name.split()[-1] for name in objects if name.startswith("heater_generic ")
                          and heater_refresh.BOX_HEATER_NAME.match(name.split()[-1])], ["heater_box1"])
        self.assertIn("aht20_f heater_box1", objects)
        self.assertEqual([name for name in objects if name.startswith("box_stepper ")],
                         ["box_stepper slot%d" % slot for slot in range(4)])
        for name in ("box_extras", "multi_color_controller", "save_variables", "print_stats", "virtual_sdcard",
                     "heaters", "toolhead", "stepper_enable", "gcode_move", "filament_switch_sensor filament_switch_sensor"):
            with self.subTest(object=name):
                self.assertIn(name, objects)

    def test_box_circulation_finds_both_fans_of_the_q2_box(self) -> None:
        circulation = load_extra("box_circulation")
        self.assertEqual([name for name in Q2["objects"] if circulation.BOX_FAN.match(name)],
                         ["box_heater_fan heater_fan_a_box1", "box_heater_fan heater_fan_b_box1"])

    def test_box_heat_takes_the_q2_drying_commands(self) -> None:
        heat = load_extra("box_heat")
        commands = {method[4:] for classes in Q2["methods"].values() for methods in classes.values()
                    for method in methods if method.startswith("cmd_")}
        # This build has BOX_START_DRYING and BOX_STOP_DRYING, not the Max 4 01.01.06 pair.
        self.assertEqual(sorted((set(heat.START_COMMANDS) | set(heat.STOP_COMMANDS)) & commands),
                         ["BOX_START_DRYING", "BOX_STOP_DRYING"])
        self.assertIn("box_extras", Q2["objects"])
        self.assertIn("heater_generic heater_box1", Q2["objects"])
        # On the Q2, PRINT_END and DISABLE_BOX_HEATER are the commands wrapped; nothing defines _KM_IDLE_TIMEOUT,
        # which QIDI's idle G-code names, so it isn't wrapped there.
        stock = ROOT / "installer" / "stock" / "qidi-q2-defaults" / "firmwares" / "01.01.03.04" / "config"
        tree = [stock, ROOT / "installer" / "klipper" / "macros", ROOT / "installer" / "klipper" / "printers" / "q2"]
        macros = {line.strip()[len("[gcode_macro "):-1].strip().upper()
                  for folder in tree for path in folder.rglob("*.cfg")
                  for line in path.read_text(encoding="utf-8", errors="replace").splitlines()
                  if line.strip().lower().startswith("[gcode_macro ")}
        idle = (stock / "printer.cfg").read_text(encoding="utf-8").split("[idle_timeout]", 1)[1].split("\n[", 1)[0]
        self.assertIn("_KM_IDLE_TIMEOUT", heat.KEEP_COMMANDS)
        self.assertIn("_KM_IDLE_TIMEOUT", idle)
        self.assertNotIn("_KM_IDLE_TIMEOUT", macros)
        self.assertIn("PRINT_END", macros)
        self.assertIn("DISABLE_BOX_HEATER", idle)
        for name in ("PRINT_END", "DISABLE_BOX_HEATER"):
            with self.subTest(command=name):
                self.assertIn(name, heat.KEEP_COMMANDS)

    def test_box_mcu_reports_the_constants_klipper_needs(self) -> None:
        # temperature_mcu picks its calibration from MCU and scales by ADC_MAX; the heater scales by PWM_MAX.
        constants = Q2["standby_status"]["mcu mcu_box1"]["mcu_constants"]
        for name in ("MCU", "ADC_MAX", "PWM_MAX", "CLOCK_FREQ"):
            with self.subTest(constant=name):
                self.assertIn(name, constants)

    def test_build_is_identified_by_box_firmware_and_hashes(self) -> None:
        self.assertEqual(Q2["box_firmware"], "KLP_MCU_MKS_V2_1.1.3")
        self.assertNotIn("02.03.01.13", json.dumps(Q2))
        for name in ("box_extras.so", "box2base.so", "box_stepper.so", "multi_color_controller.so",
                     "box485_multicolor.so", "save_variables.py"):
            with self.subTest(file=name):
                self.assertRegex(Q2_SHA256[name], r"\A[0-9a-f]{64}\Z")

    def test_q2_chelper_library_is_the_reviewed_build(self) -> None:
        # Read on a Q2 with Valve Oil installed: its klippy/chelper sources and __init__.py are upstream ca815f52c
        # and its compiler and C library packages are the ones the rebuild uses, so QIDI's library is the stock one.
        from installer.runtime import klipper_chelper
        (stock,) = klipper_chelper.BUILDS
        self.assertEqual(klipper_chelper.stock_sha256(Q2_SHA256["c_helper.so"]), stock)


if __name__ == "__main__":
    unittest.main()
