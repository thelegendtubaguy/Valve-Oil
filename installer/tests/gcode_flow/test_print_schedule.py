"""A scheduled print (vo_print_schedule) started through QIDI's own virtual_sdcard, on every printer."""
from __future__ import annotations

import shutil
import types
import unittest
import zipfile

from installer.tests.gcode_flow import checks, sdcard
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup

PRINTERS = (*FIRMWARE, "q2")


class ScheduledPrintTests(checks.FlowTestCase):
    """QIDI's virtual_sdcard reads every print from printer_data/.cache by its bare name, and only Moonraker's print
    start puts the file there. A scheduled print sends SDCARD_PRINT_FILE itself, so it never started unless .cache
    still held a file of that name, and then it printed that one, whatever had been uploaded since (issue #977)."""

    def printer(self, printer_id):
        printer = FlowPrinter(printer_id, box=BoxSetup())
        sdcard.point_at(printer)
        self.cache = printer.root / ".cache"
        self.gcodes = printer.root / "gcodes"
        (self.gcodes / "parts").mkdir(parents=True, exist_ok=True)
        printer.lookup_object("virtual_sdcard").sdcard_dirname = str(self.gcodes)
        # The wall clock the schedule reads moves with the printer's.
        module = printer.lookup_object("vo_print_schedule")
        clock = types.SimpleNamespace(time=printer.reactor.monotonic, strftime=lambda *args: "", localtime=lambda at: at)
        scope = type(module)._check.__globals__
        self.addCleanup(scope.__setitem__, "time", scope["time"])
        scope["time"] = clock
        return printer

    def upload_3mf(self, name, plate, text):
        """A sliced 3MF, which holds the one plate it was sliced from."""
        with zipfile.ZipFile(self.gcodes / name, "w") as archive:
            archive.writestr("Metadata/slice_info.config", '<config><plate><metadata key="index" value="%d"/></plate>'
                                                           "</config>" % plate)
            archive.writestr("Metadata/plate_%d.gcode" % plate, text)

    def schedule(self, printer, name, wait=61., choice=""):
        printer.operator('VO_PRINT_SCHEDULE FILE="%s" AT=%f%s' % (name, printer.reactor.monotonic() + 60., choice))
        printer.reactor.advance(printer.reactor.monotonic() + wait)

    def assert_printed(self, printer, name, text):
        checks.assert_no_errors(self, printer)
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual(printer.status("print_stats")["filename"], name)
        self.assertEqual([line for line in printer.responses.lines if "printed " in line], ["echo: printed " + text])
        # QIDI's power-loss resume prints the first file in .cache, so the print's own is the only one there.
        self.assertEqual([path.name for path in self.cache.iterdir()], [name.split("/")[-1]])
        self.assertEqual(printer.status("vo_print_schedule"), {"file": "", "at": None, "joins_queue": False, "notice": None})

    def test_an_uploaded_file_starts_at_its_time(self):
        """Issue #977: the file had been uploaded and never started, so .cache held only the last print's."""
        for printer_id in PRINTERS:
            # Klipper's saved variables can't hold a "%", and scheduling a file with one shut Klipper down.
            for name in ("parts/cube.gcode", "cube.gcode.3mf", "cube 15%.gcode"):
                with self.subTest(printer=printer_id, file=name):
                    printer = self.printer(printer_id)
                    (self.cache / "last print.gcode").write_text("M118 printed the last one\n")
                    if name.endswith(".3mf"):
                        # Sliced from the second plate, as a Start without a plate prints it.
                        self.upload_3mf(name, 2, "M118 printed the upload\n")
                    else:
                        (self.gcodes / name).write_text("M118 printed the upload\n")
                    self.schedule(printer, name)
                    self.assert_printed(printer, name, "the upload")

    def test_a_file_uploaded_again_prints_as_it_is_now(self):
        """The file was printed, sliced again, and uploaded under the same name, or one of that name was printed from
        another folder. .cache holds the old one, which would print with nobody there."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                (self.cache / "cube.gcode").write_text("M118 printed the old one\n")
                (self.gcodes / "parts/cube.gcode").write_text("M118 printed the new one\n")
                # The same size and time, as two files written at once can have, don't make it the same file.
                shutil.copystat(self.cache / "cube.gcode", self.gcodes / "parts/cube.gcode")
                self.schedule(printer, "parts/cube.gcode")
                self.assert_printed(printer, "parts/cube.gcode", "the new one")

    def test_a_large_file_is_copied_whole(self):
        """It's copied in pieces, with Klipper's other work between them."""
        for size in (256 * 1024, 700 * 1024):
            with self.subTest(size=size):
                printer = self.printer("max4")
                end = "\nM118 printed the upload\n"
                text = ";" + "x" * (size - len(end) - 1) + end
                (self.gcodes / "cube.gcode").write_text(text)
                self.schedule(printer, "cube.gcode")
                self.assert_printed(printer, "cube.gcode", "the upload")
                self.assertEqual((self.cache / "cube.gcode").read_text(), text)

    def test_a_3mf_that_cannot_start_is_tried_again_and_then_says_why(self):
        """QIDI's virtual_sdcard reports a 3MF as extracting before it opens it. The schedule took that for a started
        print and was dropped with no message on Home (issue #977)."""
        self.expect_errors("BadZipFile", "QIDI's virtual_sdcard logs a 3MF it can't open")
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                (self.gcodes / "cube.gcode.3mf").write_text("not a 3MF")
                self.schedule(printer, "cube.gcode.3mf")
                self.assertEqual(printer.status("vo_print_schedule")["file"], "cube.gcode.3mf")
                # Fixed before the schedule runs out, it prints.
                self.upload_3mf("cube.gcode.3mf", 1, "M118 printed the upload\n")
                printer.reactor.advance(printer.reactor.monotonic() + 31.)
                self.assertEqual(printer.status("print_stats")["state"], "complete")

                (self.gcodes / "cube.gcode.3mf").write_text("not a 3MF")
                self.schedule(printer, "cube.gcode.3mf", wait=60. + 11 * 60., choice=' MESH_PROFILE=""')
                status = printer.status("vo_print_schedule")
                self.assertEqual((status["file"], status["notice"]["reason"]), ("", "failed"))
                self.assertIn("not a zip file", status["notice"]["message"])
                # Its mesh isn't left for the next print.
                self.assertIsNone(printer.status("vo_print_choice")["mesh_profile"])


if __name__ == "__main__":
    unittest.main()
