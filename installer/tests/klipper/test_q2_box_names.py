"""What Valve Oil's Box modules use from QIDI's compiled Box code on the Q2.

The fixture lists names only: the Class.method names each Q2 Box module
contains (from its compiled function names), the keys of a get_status
recorded on a Q2 with one Box, the keys of every object's get_status and the
object names in standby, and each file's SHA-256. Compiled modules
name every method they define, so a method missing from the list is missing
from the build; instance attributes are not named that way, so those stay
unproven until a trace shows them.

The Q2's Box reports its firmware as KLP_MCU_MKS_V2_1.1.3, which is what
identifies it, with the file hashes; QIDI's release number for the Box
image is not what the Box reports.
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

# Per module: methods it calls or replaces (module.Class.method), status keys it reads, methods it uses
# when present that this build lacks, and attributes the fixture can't show.
HOOKS = {
    "save_variables_fast": {
        "methods": ("box_extras.BoxExtras.save_variable", "box2base.boxbase.save_variable",
                    "box485_multicolor.Box485Manager._save_variable"),
        "unproven": ("save_variables", "sv"),
    },
    "box_slot_jog": {"status": ("print_stats.state",)},
    "box_loaded_slot": {"status": ("multi_color_controller.box.b_endstop_state",)},
    "box_filament_guard": {
        "methods": ("multi_color_controller.MaterialDatabase.get_fila_id",
                    "multi_color_controller.BaseAdapter.set_filament_information"),
        "unproven": ("extre", "material_db"),
    },
    "filament_library": {
        "methods": ("multi_color_controller.MaterialDatabaseJosn.get_filament_info_by_id",
                    "multi_color_controller.MaterialDatabaseJosn.get_max_temp_id"),
        "unproven": ("fila_json", "material_data", "_id_to_name_map"),
    },
    "box_spool_roll": {
        "status": ("print_stats.state", "heater_generic heater_box1.target",
                   "save_variables.variables.slot_sync", "save_variables.variables.last_load_slot"),
        "unproven": ("stepper", "r_endstop_state"),
    },
    "box_spare_slots": {
        "status": ("print_stats.state", "multi_color_controller.box.b_endstop_state",
                   "save_variables.variables.slot_sync", "save_variables.variables.last_load_slot"),
        "unproven": ("slot_not_unload", "r_endstop_state", "is_drying"),
    },
    "box_motion": {
        # SlotMover replaces the slot's drip_move and keeps its next_cmd_time.
        "methods": ("box_stepper.BoxExtruderStepper.drip_move",),
        "status": ("multi_color_controller.box.b_endstop_state", "save_variables.variables.slot_sync",
                   "save_variables.variables.last_load_slot"),
        "unproven": ("next_cmd_time", "bind_stepper", "extruder_stepper"),
    },
    "box_motion_insert": {
        # vo_box_motion cuts the inlet callback and takes RELOAD_ALL for it.
        "methods": ("box_stepper.BoxExtruderStepper.runout_button_callback", "box_rfid.BoxRFID.start_rfid_read",
                    "box_extras.BoxExtras.cmd_RELOAD_ALL"),
        "status": ("save_variables.variables.auto_read_rfid", "save_variables.variables.auto_init_detect",
                   "save_variables.variables.slot_sync", "save_variables.variables.last_load_slot"),
        "unproven": ("r_endstop_state", "read_rfid_timer"),
    },
    "box_humidity": {
        "status": ("aht20_f heater_box1.humidity", "aht20_f heater_box1.temperature",
                   "save_variables.variables.box_count", "print_stats.state"),
    },
    "box_runout_continue": {
        "status": ("box_stepper slot0.runout_button", "pause_resume.is_paused", "print_stats.state",
                   "box_extras.boxes.filament_info.index", "box_extras.boxes.filament_info.filament_type",
                   "box_extras.boxes.filament_info.vendor_str", "box_extras.boxes.filament_info.filament_str",
                   "save_variables.variables.extrude_state", "save_variables.variables.box_count"),
        "unproven": ("current_sub_status",),
    },
    "box_flow_recovery": {
        "status": ("multi_color_controller.box.b_endstop_state", "print_stats.state",
                   "save_variables.variables.last_load_slot"),
    },
    # It reads box_extras' b_endstop_state, which the Q2 build reports under this status key; the values it takes on
    # a Q2 are untraced.
    "macro_status": {"status": ("multi_color_controller.box.b_endstop_state",)},
    "box_heater_refresh": {
        "methods": ("aht20_f.AHT20_F._sample_aht20_f",),
        "status": ("temperature_sensor heater_temp_a_box1.temperature",
                   "temperature_sensor heater_temp_b_box1.temperature"),
        "unproven": ("sample_timer",),
    },
    "box_link_monitor": {
        "status": LINK_STATS + ("print_stats.state", "heater_generic heater_box1.target",
                                "heater_generic heater_box1.temperature", "heater_generic heater_box1.power",
                                "temperature_sensor heater_temp_a_box1.temperature",
                                "temperature_sensor heater_temp_b_box1.temperature"),
    },
    "box_watch": {
        "status": ("print_stats.state", "mcu mcu_box1.mcu_constants.CLOCK_FREQ"),
        "unproven": ("stepper", "extruder_stepper"),
    },
    "box_circulation": {
        "status": ("temperature_sensor heater_temp_a_box1.temperature",
                   "temperature_sensor heater_temp_b_box1.temperature"),
        "unproven": ("heaters", "heater_temp", "fan_speed", "idle_speed", "idle_timeout", "last_on"),
    },
}


def has_method(qualified):
    module, cls, method = qualified.split(".")
    return method in Q2["methods"].get(module, {}).get(cls, ())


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


def all_names():
    names = set()
    for classes in Q2["methods"].values():
        for cls, methods in classes.items():
            names.add(cls)
            names.update(methods)

    def walk(node):
        if isinstance(node, dict):
            names.update(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
    walk(Q2["status"])
    return names


class Q2BoxNamesTest(unittest.TestCase):
    def test_modules_find_the_methods_they_use(self) -> None:
        for module, hooks in HOOKS.items():
            for name in hooks.get("methods", ()):
                with self.subTest(module=module, method=name):
                    self.assertTrue(has_method(name))

    def test_modules_find_the_status_keys_they_read(self) -> None:
        for module, hooks in HOOKS.items():
            for path in hooks.get("status", ()):
                with self.subTest(module=module, status=path):
                    self.assertTrue(has_status(path))

    def test_unproven_names_are_not_in_the_fixture_yet(self) -> None:
        # Move a name out of unproven once a trace shows it.
        names = all_names()
        for module, hooks in HOOKS.items():
            for name in hooks.get("unproven", ()):
                with self.subTest(module=module, name=name):
                    self.assertNotIn(name, names)

    def test_every_listed_name_is_used_by_its_module(self) -> None:
        for module, hooks in HOOKS.items():
            source = (EXTRAS / f"{module}.py").read_text(encoding="utf-8")
            for kind in ("methods", "unproven"):
                for name in hooks.get(kind, ()):
                    if kind == "methods" and module == "box_heater_refresh":
                        continue  # it wraps the sampler through its timer, not by name
                    with self.subTest(module=module, name=name):
                        self.assertTrue(any(part in source for part in name.split(".")[-2:]))
            for path in hooks.get("status", ()):
                with self.subTest(module=module, status=path):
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
        self.assertTrue(has_method("multi_color_controller.MultiColorController.cmd_BOX_START_DRYING"))
        self.assertTrue(has_method("multi_color_controller.MultiColorController.cmd_disable_box_heater"))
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
                     "box485_multicolor.so", "aht20_f.so", "save_variables.py"):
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
