"""An install takes out the operator's temperature sensors that read a chip Valve Oil's own sensors read
(duplicate_sensors.py). Klipper doesn't start with both, and a new install on a Q2 with a sensor for the toolhead
board's chip left Klipper unable to start (issue #1106)."""
from __future__ import annotations

import io
import unittest
import zipfile

from installer.runtime import klipper_cfg
from installer.runtime.cli import resolve_runtime_paths
from installer.runtime.errors import InstallerError
from installer.runtime.manifest import load_manifest
from installer.runtime.reporter import PlainReporter
from installer.runtime.runner import run_install
from installer.tests.helpers import REPO_ROOT, build_env, moonraker_urlopen, snapshot_tree, stock_printer_data
from installer.tests.klipper_fakes import KLIPPY, load_source

FIRMWARE = {"max4": "01.01.07.02", "plus5": "01.01.02.02", "smart5": "smart5-01.01.02.01", "q2": "q2-01.01.03.04"}
# The reporter's own file.
REPORTED = """[temperature_sensor Host_CPU]
sensor_type: temperature_host
min_temp: 10
max_temp: 100

# The board on the toolhead.
[temperature_sensor toolhead]
sensor_type: temperature_mcu
sensor_mcu: THR
min_temp: 0
max_temp: 100

[gcode_macro MINE]
gcode:
  M117 mine
"""
pins = load_source("vo_test_duplicate_sensors_pins", KLIPPY / "pins.py")


class DuplicateSensorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.manifest = load_manifest(REPO_ROOT / "installer/package.yaml")

    def use(self, printer: str) -> None:
        self.root = stock_printer_data(self.manifest, FIRMWARE[printer])
        self.paths = resolve_runtime_paths(
            bundle_root=REPO_ROOT,
            environ=build_env(self.root, moonraker_url="http://moonraker.invalid/printer/objects/query?print_stats"))
        (self.paths.managed_klipper_root / "klippy/extras").mkdir(parents=True, exist_ok=True)

    def include(self, name: str) -> None:
        printer_cfg = self.root / "config/printer.cfg"
        printer_cfg.write_text(f"[include {name}]\n" + printer_cfg.read_text(encoding="utf-8"), encoding="utf-8")

    def own_file(self, text: str, name: str = "mine.cfg"):
        path = self.root / "config" / name
        path.write_text(text, encoding="utf-8")
        self.include(name)
        return path

    def install(self, **options) -> str:
        output = io.StringIO()
        run_install(self.paths, self.manifest, PlainReporter(output),
                    urlopen=moonraker_urlopen(saved_variables_path=self.paths.config_root / "saved_variables.cfg"),
                    **options)
        return output.getvalue()

    def claim_chips(self) -> None:
        """Klipper's own pin check over every chip sensor in the config it reads, with two Boxes' sensors, which
        vo_box_mcu_temperature adds. Raises as Klipper does at its start."""
        chips = pins.PrinterPins()
        boards = ("mcu", "THR", "mcu_box1", "mcu_box2")
        for board in boards:
            chips.register_chip(board, type("Chip", (), {"setup_pin": lambda *args: None})())
        sections: dict[str, dict[str, str]] = {}
        for path in klipper_cfg.config_files(self.root / "config/printer.cfg"):
            lines = klipper_cfg.read_text(path).splitlines(keepends=True)
            for span in klipper_cfg._section_spans(lines):
                for line in lines[span.option_start:span.option_end]:
                    option = klipper_cfg.parse_option_line(line)
                    if option is not None:
                        sections.setdefault(span.name, {})[option.key] = option.value
        for name, options in sections.items():
            if not name.startswith("temperature_sensor "):
                continue
            if options.get("sensor_type") == "temperature_mcu":
                chips.setup_pin("adc", options.get("sensor_mcu", "mcu") + ":ADC_TEMPERATURE")
            elif options.get("sensor_pin", "").endswith("ADC_TEMPERATURE"):
                chips.setup_pin("adc", options["sensor_pin"])
        for board in boards[2:]:
            chips.setup_pin("adc", board + ":ADC_TEMPERATURE")

    def test_the_reported_sensor_goes_and_the_rest_of_the_file_stays(self) -> None:
        for printer in FIRMWARE:
            with self.subTest(printer=printer):
                self.use(printer)
                mine = self.own_file(REPORTED)
                output = self.install()
                self.claim_chips()
                text = mine.read_text(encoding="utf-8")
                self.assertEqual(text, REPORTED.replace(
                    "[temperature_sensor toolhead]\nsensor_type: temperature_mcu\nsensor_mcu: THR\nmin_temp: 0\n"
                    "max_temp: 100\n", ""))
                self.assertIn("Removed [temperature_sensor toolhead] from config/mine.cfg.", output)
                self.assertIn("Toolhead_MCU", output)
                backup = next(self.paths.backup_root.glob("*.zip"))
                self.assertIn(str(backup), output)
                with zipfile.ZipFile(backup) as archive:
                    name = next(name for name in archive.namelist() if name.endswith("mine.cfg"))
                    self.assertEqual(archive.read(name).decode(), REPORTED)
                self.assertNotIn("Removed [temperature_sensor", self.install())

    def test_sensors_on_the_mainboard_and_box_chips_go_only_where_valve_oil_has_one(self) -> None:
        """The Smart 5 has no Mainboard_MCU, so the operator's stays."""
        for printer in FIRMWARE:
            with self.subTest(printer=printer):
                self.use(printer)
                mine = self.own_file("[temperature_sensor board]\nsensor_type: temperature_mcu\n\n"
                                     "[temperature_sensor box]\nsensor_type = temperature_mcu\nsensor_mcu = mcu_box1\n\n"
                                     "[temperature_sensor by_pin]\nsensor_type: Generic 3950\n"
                                     "sensor_pin: THR:ADC_TEMPERATURE\n\n"
                                     "[temperature_sensor bay]\nsensor_type: Generic 3950\nsensor_pin: THR:PA3\n")
                self.install()
                self.claim_chips()
                text = mine.read_text(encoding="utf-8")
                self.assertEqual(klipper_cfg.has_section(text, "temperature_sensor board"), printer == "smart5")
                self.assertFalse(klipper_cfg.has_section(text, "temperature_sensor box"))
                self.assertFalse(klipper_cfg.has_section(text, "temperature_sensor by_pin"))
                self.assertTrue(klipper_cfg.has_section(text, "temperature_sensor bay"))

    def test_a_correction_under_valve_oils_name_stays(self) -> None:
        """Issue #1023's reporter was given this for a chip that reads 60 °C high."""
        self.use("q2")
        correction = "[temperature_sensor Toolhead_MCU]\nsensor_temperature1: 28\nsensor_adc1: 0.352\n"
        mine = self.own_file(correction)
        self.install()
        self.claim_chips()
        self.assertEqual(mine.read_text(encoding="utf-8"), correction)

    def test_a_dry_run_says_it_and_changes_nothing(self) -> None:
        self.use("q2")
        mine = self.own_file(REPORTED)
        self.assertIn("Would remove [temperature_sensor toolhead] from config/mine.cfg", self.install(dry_run=True))
        self.assertEqual(mine.read_text(encoding="utf-8"), REPORTED)

    def test_a_linked_file_stops_the_install_before_it_changes_anything(self) -> None:
        """The config backup holds a link, not what it points to, so the installer doesn't edit one."""
        self.use("q2")
        outside = self.root.parent / "my-configs.cfg"
        outside.write_text(REPORTED, encoding="utf-8")
        (self.root / "config/mine.cfg").symlink_to(outside)
        self.include("mine.cfg")
        before = snapshot_tree(self.root / "config")
        with self.assertRaisesRegex(InstallerError, "Nothing was installed.*temperature_sensor toolhead"):
            self.install()
        self.assertEqual(snapshot_tree(self.root / "config"), before)
        self.assertEqual(outside.read_text(encoding="utf-8"), REPORTED)


if __name__ == "__main__":
    unittest.main()
