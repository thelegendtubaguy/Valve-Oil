"""RELOAD_GCODE_MACROS on Valve Oil's Klipper: macros edited in the installed config take effect without a restart."""
from __future__ import annotations

import unittest

from installer.tests.gcode_flow import checks
from installer.tests.gcode_flow.printer import FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup

AUTOSAVE_MARK = "#*# <---------------------- SAVE_CONFIG ---------------------->"


class ReloadMacrosTests(checks.FlowTestCase):
    def setUp(self):
        super().setUp()
        self.printer = FlowPrinter("max4", box=BoxSetup())
        macros = self.printer.lookup_objects("gcode_macro")
        # A macro of QIDI's or Valve Oil's that every config has, changed by a later section of the same name.
        self.section, self.macro = next((name, obj) for name, obj in sorted(macros)
                                        if name.startswith("gcode_macro ") and obj.rename_existing is None)
        self.edits = self.printer.config_root / "vo_reload_test.cfg"
        printer_cfg = self.printer.config_root / "printer.cfg"
        text = printer_cfg.read_text(encoding="utf-8")
        at = text.find(AUTOSAVE_MARK)
        at = len(text) if at < 0 else at
        printer_cfg.write_text(text[:at] + "\n[include vo_reload_test.cfg]\n\n" + text[at:], encoding="utf-8")

    def edit(self, gcode, extra=""):
        self.edits.write_text(f"[{self.section}]\ngcode:\n  {gcode}\n{extra}", encoding="utf-8")

    def replies(self):
        lines, self.printer.responses.lines[:] = list(self.printer.responses.lines), []
        return lines

    def test_an_edited_macro_runs_its_new_gcode(self):
        self.edit('RESPOND MSG="reloaded"', "[gcode_macro VO_RELOAD_ADDED]\ngcode:\n  M117\n")
        self.replies()
        self.printer.command("RELOAD_GCODE_MACROS")
        self.assertEqual(self.replies(), [
            f"// Reloaded {self.macro.alias}. New macros load at the next restart: VO_RELOAD_ADDED."])
        self.printer.command(self.macro.alias)
        self.assertTrue(any("reloaded" in line for line in self.replies()))

    def test_nothing_changed(self):
        self.edits.write_text("", encoding="utf-8")
        self.replies()
        self.printer.command("RELOAD_GCODE_MACROS")
        self.assertEqual(self.replies(), ["// No macro's G-code changed."])

    def test_a_template_error_reloads_no_macro(self):
        before = self.macro.template
        self.edit("{% if %}")
        with self.assertRaises(self.printer.command_error) as raised:
            self.printer.run("RELOAD_GCODE_MACROS")
        self.assertIn("No macros reloaded. Error loading template", str(raised.exception))
        self.assertIs(self.macro.template, before)


if __name__ == "__main__":
    unittest.main()
