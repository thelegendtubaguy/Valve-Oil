"""vo_box_humidity: a print that takes a QIDI Box slot whose filament takes up moisture, while that Box is humid,
gets a console line and a printer warning, and nothing else. The module never heats a Box or starts QIDI's drying."""
from __future__ import annotations

import logging
import tempfile
import types
import unittest
from pathlib import Path

from installer.tests.klipper_fakes import CommandError, PrintStats, Reactor, load_extra

humidity_module = load_extra("box_humidity")
runouts = load_extra("box_runout_continue")
printer_warnings = load_extra("printer_warnings")


class GCmd:
    def __init__(self, params, responses):
        self.params, self.responses = params, responses

    def get(self, name, default=None):
        return self.params.get(name, default)

    def respond_info(self, message):
        self.responses.append(message)


class GCode:
    error = CommandError

    def __init__(self):
        self.commands, self.responses, self.scripts = {}, [], []
        self.gcode_help = {}

    def register_command(self, name, handler, desc=None):
        if handler is None:
            return self.commands.pop(name, None)
        self.commands[name] = handler

    def respond_info(self, message):
        self.responses.append(message)

    def run_script(self, script):
        words = script.split()
        self.commands[words[0]](GCmd(dict(word.split("=", 1) for word in words[1:]), self.responses))

    def run_script_from_command(self, script):
        self.scripts.append(script)


class Status:
    def __init__(self, status):
        self.status = status

    def get_status(self, eventtime):
        return self.status


class Printer:
    def __init__(self, objects, config_file=None):
        self.objects = objects
        self.reactor = Reactor()
        self.handlers = {}
        self.config_file = config_file

    def get_reactor(self):
        return self.reactor

    def get_start_args(self):
        return {"config_file": self.config_file} if self.config_file else {}

    def is_shutdown(self):
        return False

    def register_event_handler(self, event, callback):
        self.handlers.setdefault(event, []).append(callback)

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)


class Config:
    def __init__(self, printer):
        self.printer = printer

    def get_printer(self):
        return self.printer


def info(index, kind, name="Generic Filament"):
    vendor, _, filament = name.partition(" ")
    return {"filament_id": "QFX%02d" % index, "filament_str": filament, "vendor_str": vendor,
            "filament_type": kind, "box_max_temp": 45}


class Box:
    """Two USB QIDI Boxes on QIDI firmware that resolves each slot's filament: Box 1 holds PETG in 1A, PLA in 1B,
    PA12-CF in 1C and TPU in 1D; Box 2 holds PLA."""

    def __init__(self, *, humidity=(52., 30.), variables=None, print_state="printing", drying=(False, False),
                 types_box1=("PETG", "PLA", "PA12-CF", "TPU"), filament_info=True, config_file=None,
                 library=None):
        self.gcode = GCode()
        self.variables = {"box_count": 2, **(variables or {})}
        spools = {}
        if filament_info:
            spools = {i: info(i, kind, "Generic " + kind) for i, kind in enumerate(types_box1)}
            spools.update({i: info(i, "PLA", "QIDI PLA Basic") for i in range(4, 8)})
        self.sensors = [Status({"humidity": humidity[0], "temperature": 31.24}),
                        Status({"humidity": humidity[1], "temperature": 29.0})]
        self.print_stats = PrintStats(print_state)
        objects = {
            "gcode": self.gcode,
            "save_variables": types.SimpleNamespace(allVariables=self.variables),
            "print_stats": self.print_stats,
            "box_extras": Status({}),
            "multi_color_controller": types.SimpleNamespace(spools=lambda eventtime: spools),
            "vo_box_heat": Status({"end_times": [1796890000 if on else None for on in drying]}),
            "aht20_f heater_box1": self.sensors[0],
            "aht20_f heater_box2": self.sensors[1],
            "heater_generic heater_box1": Status({"target": 0.}),
        }
        if library is not None:
            objects["vo_filament_library"] = library
        self.printer = Printer(objects, config_file)
        self.module = humidity_module.load_config(Config(self.printer))
        for callback in self.printer.handlers["klippy:ready"]:
            callback()
        (self.timer,) = self.printer.reactor.timers
        objects["vo_box_runout_continue"] = runouts.load_config(Config(self.printer))

    def run(self, script):
        self.gcode.run_script(script)

    def print_start(self, slot):
        """vo_box_motion's print start loads SLOT."""
        self.module.slot_taken(slot, True)

    def tool_change(self, slot):
        self.module.slot_taken(slot, False)

    def tick(self, seconds=0.):
        self.printer.reactor.now += seconds
        self.timer.callback(self.printer.reactor.now)

    def warnings(self):
        objects = {"vo_box_humidity": self.module}

        class WarningsPrinter:
            def get_printer(self):
                return self

            def get_start_args(self):
                return {}

            def register_event_handler(self, event, handler):
                pass

            def lookup_object(self, name, default=None):
                return objects.get(name, default)

        return [warning for warning in printer_warnings.PrinterWarnings(WarningsPrinter()).get_status(1.)["warnings"]
                if warning["id"].startswith("box_humidity")]


class QuietTestCase(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)


class BoxHumidityTests(QuietTestCase):
    def test_print_start_on_a_humid_box_warns_for_moisture_sensitive_filament_(self):
        box = Box()
        box.print_start(0)
        (line,) = box.gcode.responses
        for part in ("Box 1", "52 %", "Generic PETG", "1A", "40 %", "The print goes on"):
            self.assertIn(part, line)
        (warning,) = box.warnings()
        self.assertEqual((warning["id"], warning["level"]), ("box_humidity_box1", "warning"))
        self.assertIn("1A (Generic PETG)", warning["message"])
        self.assertEqual(box.module.get_status(0.)["alerts"][0]["slot"], "1A")
        self.assertEqual(box.gcode.scripts, [])

    def test_all_types_warns_once_per_known_slot_without_diagnosing_wet_filament(self):
        box = Box(humidity=(40., 39.), variables={"vo_box_humidity_all_types": 1},
                  types_box1=("ABS", "PLA", "ASA", ""))
        box.print_start(0)
        for slot in (1, 2, 3, 4, 0):
            box.tool_change(slot)
        self.assertEqual(len(box.gcode.responses), 3)
        for line, kind in zip(box.gcode.responses, ("ABS", "PLA", "ASA")):
            self.assertIn(kind, line)
            self.assertIn("40 %", line)
            self.assertNotIn("takes up moisture", line)
        warning, = box.warnings()
        self.assertIn("1A (Generic ABS)", warning["message"])
        self.assertNotIn("Dry the", warning["message"])
        self.assertNotIn("too humid for its filament", warning["title"])
        self.assertEqual(box.gcode.scripts, [])
        box.run("VO_BOX_HUMIDITY")
        self.assertIn("Warn for all filament types: on", box.gcode.responses[-1])

    def test_all_types_respects_the_master_switch_and_mixed_slots(self):
        box = Box(variables={"vo_box_humidity_all_types": 1, "vo_box_humidity_warning": 0})
        box.print_start(1)
        self.assertEqual(box.gcode.responses, [])
        box.variables["vo_box_humidity_warning"] = 1
        box.print_start(0)
        self.assertIn("PETG takes up moisture", box.warnings()[0]["message"])
        box.tool_change(1)
        warning, = box.warnings()
        self.assertIn("1B (Generic PLA)", warning["message"])
        # The PETG's advice stays, and the PLA gets none.
        self.assertIn("too humid for its filament", warning["title"])
        self.assertIn("PETG takes up moisture", warning["message"])
        self.assertIn("Dry the PETG before", warning["message"])

    def test_which_filament_types_count_as_taking_up_moisture(self):
        sensitive = ("PA", "PA-CF", "PA6-GF", "PA12-CF", "PAHT-CF", "PPA-CF", "UltraPA", "PET-CF", "PETG",
                     "PETG-CF", "TPU", "TPU-AERO 64D", "TPE", "TPEE", "PEBA", "PVA", "BVOH", "PC", "PC-ABS-FR",
                     "PPS-CF")
        not_sensitive = ("PLA", "PLA-CF", "PLA+", "ABS", "ASA", "ABS-GF", "HIPS", "")
        for kind in sensitive + not_sensitive:
            with self.subTest(kind):
                box = Box(types_box1=(kind, "PLA", "PLA", "PLA"))
                box.print_start(0)
                self.assertEqual(bool(box.warnings()), kind in sensitive)

    def test_warning_level_is_inclusive_and_set_by_a_saved_variable(self):
        cases = {
            "at the default 40 %": (40., {}, True),
            "just below it": (39.9, {}, False),
            "at a saved 55 %": (55., {"vo_box_humidity_threshold": 55}, True),
            "below a saved 55 %": (54., {"vo_box_humidity_threshold": 55}, False),
            # A level outside 10-90 % is ignored for the default.
            "saved level out of range": (45., {"vo_box_humidity_threshold": 95}, True),
            "saved level not a number": (45., {"vo_box_humidity_threshold": "high"}, True),
        }
        for name, (humidity, variables, warns) in cases.items():
            with self.subTest(name):
                box = Box(humidity=(humidity, 30.), variables=variables)
                box.print_start(0)
                self.assertEqual(bool(box.warnings()), warns)

    def test_switched_off_it_says_nothing(self):
        for value in (0, "0"):
            with self.subTest(value=value):
                box = Box(variables={"vo_box_humidity_warning": value})
                box.print_start(0)
                box.tool_change(2)
                self.assertEqual((box.gcode.responses, box.warnings()), ([], []))

    def test_tool_changes_check_each_box_slot_once_per_print(self):
        box = Box()
        box.print_start(1)      # 1B, PLA
        self.assertEqual(box.warnings(), [])
        for slot in (2, 1, 2):  # 1C, PA12-CF
            box.tool_change(slot)
        self.assertEqual(len(box.gcode.responses), 1)
        self.assertIn("1C (Generic PA12-CF)", box.warnings()[0]["message"])
        # The external spool, and a slot on no connected Box, have no humidity sensor.
        box.tool_change(16)
        box.tool_change(9)
        self.assertEqual(len(box.gcode.responses), 1)

    def test_outside_a_print_it_says_nothing(self):
        box = Box(print_state="standby")
        box.tool_change(0)
        self.assertEqual((box.gcode.responses, box.warnings()), ([], []))

    def test_warning_lasts_until_the_box_dries_or_the_next_print_starts(self):
        box = Box()
        box.print_start(0)
        box.print_stats.state = "complete"
        box.tick(5.)
        self.assertTrue(box.warnings())
        box.print_stats.state = "printing"
        box.print_start(1)
        self.assertEqual(box.warnings(), [])

        box = Box()
        box.print_start(0)
        box.sensors[0].status["humidity"] = 35.
        box.tick(5.)
        self.assertEqual(box.warnings(), [])

    def test_earlier_firmware_takes_the_filament_type_from_qidis_filament_list(self):
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder)
            (config / "officiall_filas_list.cfg").write_text(
                "[fila1]\nfilament = PLA Rapido\ntype = PLA\n\n[fila39]\nfilament = PETG Basic\ntype = PETG\n")
            box = Box(filament_info=False, config_file=str(config / "printer.cfg"),
                      variables={"filament_slot0": 1, "filament_slot1": 39})
            box.print_start(0)
            self.assertEqual(box.warnings(), [])
            box.tool_change(1)
            self.assertIn("1B (PETG Basic)", box.warnings()[0]["message"])

    def test_the_filament_library_gives_the_slots_type(self):
        """A slot holding a filament QIDI's list lacked, such as the operator's own PETG, had no type and never
        warned. Its type comes from the filament library by the ID QIDI saved, and from QIDI while the library
        can't be read."""
        own = {"filament_id": "QFJ00", "filament_vendor": "MyBrand", "type": "PETG"}
        library = types.SimpleNamespace(by_id=lambda filament_id: {"id": "QFJ00", "name": "MyBrand PETG HT",
                                                                   "entry": own} if filament_id == "QFJ00" else None)
        box = Box(types_box1=("", "PLA", "PLA", "PLA"), variables={"filament_slot0": "QFJ00"}, library=library)
        box.print_start(0)
        self.assertIn("1A (MyBrand PETG HT)", box.warnings()[0]["message"])
        unreadable = types.SimpleNamespace(by_id=lambda filament_id: None)
        box = Box(types_box1=("", "PLA", "PLA", "PLA"), variables={"filament_slot0": "QFJ00"}, library=unreadable)
        box.print_start(0)
        self.assertEqual(box.warnings(), [])

    def test_humid_idle_box_is_reported_but_never_heated_or_dried(self):
        box = Box(print_state="standby")
        for _ in range(int(3 * 3600 / humidity_module.CHECK_TIME)):
            box.tick(humidity_module.CHECK_TIME)
        self.assertEqual(box.gcode.scripts, [])
        self.assertEqual(box.printer.objects["heater_generic heater_box1"].status["target"], 0.)
        status = box.module.get_status(0.)
        box1, box2 = status["boxes"]
        self.assertEqual((box1["humidity"], box1["temperature"], box1["humid"]), (52, 31.2, True))
        self.assertGreaterEqual(box1["humid_minutes"], 179)
        self.assertEqual((box2["humid"], box2["humid_minutes"]), (False, None))
        self.assertEqual((status["warning_enabled"], status["threshold"]), (True, 40.))

    def test_status_command_lists_each_box_and_the_settings(self):
        box = Box(drying=(False, True), variables={"vo_box_humidity_threshold": 50})
        box.print_start(0)
        box.run("VO_BOX_HUMIDITY")
        report = box.gcode.responses[-1]
        for part in ("Box 1: 52 % humidity, 31.2 °C, at or above the warning level for 0 min",
                     "Box 2: 30 % humidity, 29.0 °C, heating on a timer",
                     "Warning level: 50 % (vo_box_humidity_threshold).",
                     "Humidity check at print start: on (vo_box_humidity_warning).",
                     "Warning: 1A, Generic PETG (PETG), at 52 %."):
            self.assertIn(part, report)
        no_box = Box()
        del no_box.printer.objects["aht20_f heater_box1"], no_box.printer.objects["aht20_f heater_box2"]
        no_box.run("VO_BOX_HUMIDITY")
        self.assertIn("No QIDI Box humidity sensor found.", no_box.gcode.responses[-1])


if __name__ == "__main__":
    unittest.main()
