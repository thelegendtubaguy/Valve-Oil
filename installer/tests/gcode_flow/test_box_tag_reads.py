"""The Box's spool tag readers, on every printer: that Valve Oil's (klipper/klippy/extras/box_rfid.py) sets a slot as
QIDI's box_rfid.so does, both read by QIDI's own box_stepper on QIDI's stock config, and that a reader or Box that fails
never stops the printer."""
from __future__ import annotations

import contextlib
import types
from unittest import mock

from installer.tests.gcode_flow import checks
from installer.tests.gcode_flow.qidi import EMPTY_SLOT, BoxSetup
from installer.tests.gcode_flow.qidi_modules import FIRMWARE, load_replaced
from installer.tests.gcode_flow.test_box_inserts import PRINTERS, build, run_for, uninstalled_printer
from installer.tests.klipper import box_reader, box_reader_runs
from installer.tests.klipper.box_reader import Reader, Tag

import extras.box_rfid as own  # noqa: E402  (Klipper's)

OWN = types.SimpleNamespace(load_config_prefix=own.load_config_prefix)
SETUP = dict(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot=EMPTY_SLOT, current_tool=-1)
# What reads slot1's tag, by whether its filament is in already: the command QIDI's READ_RFID sends, and an insert with
# tag reads on.
READS = {"a command": ({"slot1"}, lambda printer: printer.command("RFID_READ_BOX1 SLOT=slot1")),
         "an insert": ((), lambda printer: printer.vendor.hardware.insert("slot1"))}
TAGS = {"original layout": (Tag("classic", block4=box_reader_runs.GOOD), "QFA02"),
        "newer layout": (Tag("classic", block4=box_reader_runs.OTHER), "QFZ27"), "no tag": (None, None)}


@contextlib.contextmanager
def readers(module):
    """Boxes read their tags with MODULE."""
    with mock.patch.object(own, "load_config_prefix", module.load_config_prefix):
        yield


class BoxTagReadTests(checks.FlowTestCase):
    def stock(self, printer_id, module, inlets):
        """A printer on QIDI's stock config whose readers MODULE makes, with filament in INLETS' slots."""
        saved = build(printer_id, {"auto_read_rfid": 1}).lookup_object("save_variables").filename
        with readers(module):
            printer = uninstalled_printer(printer_id, BoxSetup(**SETUP, inlets=frozenset(inlets)), saved)
            printer.idle()
        return printer

    def test_a_slot_gets_what_qidis_reader_gives_it(self):
        for printer_id in PRINTERS:
            qidis = load_replaced(FIRMWARE[printer_id], "box_rfid")
            for how, (inlets, read) in READS.items():
                for name, (tag, filament) in TAGS.items():
                    with self.subTest(printer=printer_id, read=how, tag=name):
                        results = []
                        for module in (qidis, OWN):
                            printer = self.stock(printer_id, module, inlets)
                            printer.vendor.hardware.card_reader = Reader(tag)
                            before = len(printer.responses.lines)
                            read(printer)
                            run_for(printer, 40.)
                            saved = {name: value for name, value in printer.variables().items() if "slot1" in name}
                            results.append((saved, printer.responses.lines[before:]))
                            self.assertFalse(printer.is_shutdown(), printer.shutdown_message)
                        self.assertEqual(results[0], results[1])
                        self.assertEqual(results[1][0].get("filament_slot1"), filament)
                        self.assertEqual("1B did not recognize the filament" in "\n".join(results[1][1]), tag is None)

    def test_a_reader_or_box_that_fails_never_stops_the_printer(self):
        """The slot's filament still goes to the hub and parks, and the slot keeps what it had."""
        self.expect_errors("is not responding", "vo_box_rfid's look for the other slot's tag says so in the log")
        fails = {
            "a reader that doesn't answer the Box": lambda printer: setattr(
                printer.vendor.hardware.card_reader, "fault", "missing"),
            "a reader stuck busy": lambda printer: setattr(printer.vendor.hardware.card_reader, "fault", "silent"),
            "a board that stops answering": lambda printer: setattr(
                printer.vendor.hardware.mcus[0].get_serial(), "shut_down", True),
            "a tag that can't be read": lambda printer: setattr(
                printer.vendor.hardware.card_reader, "tag", Tag("classic", key=b"\x12" * 6)),
        }
        for printer_id in PRINTERS:
            for name, fail in fails.items():
                with self.subTest(printer=printer_id, fails=name):
                    printer = build(printer_id, {"auto_read_rfid": 1, "filament_slot1": "QFA01"})
                    printer.vendor.hardware.card_reader = Reader()
                    fail(printer)
                    printer.vendor.hardware.insert("slot1")
                    run_for(printer, 90.)
                    self.assertEqual(printer.vendor.rfid_reads, ["slot1"])
                    self.assertEqual((printer.variables()["slot1"], printer.variables()["filament_slot1"]), (1, "QFA01"))
                    self.assertFalse(printer.status("vo_box_motion")["busy"])
                    self.assertFalse(printer.is_shutdown(), printer.shutdown_message)
                    self.assertEqual(printer.responses.errors, [])

    def test_every_makers_tag_sets_its_slot_through_the_whole_box(self):
        """The tag turns past the reader with the spool, on Valve Oil's config and the Valve Oil Box firmware."""
        from installer.tests.klipper import test_box_rfid as tags
        for printer_id in PRINTERS:
            for name, tag, filament in (
                    ("Anycubic", tags.Tag("ntag", tags.ANYCUBIC), "QFX16"),
                    ("Bambu Lab", tags.Tag("classic", blocks=tags.BAMBU_BLOCKS, bambu=True), "QFZ27"),
                    ("Snapmaker", tags.Tag("classic", blocks=tags.SNAPMAKER_BLOCKS, snapmaker=True), "QFV18"),
                    ("OpenSpool", tags.Tag("ntag", tags.ntag215(tags.OPENSPOOL_BASIC)), None)):
                with self.subTest(printer=printer_id, tag=name):
                    printer = build(printer_id, {"auto_read_rfid": 1})
                    hardware = printer.vendor.hardware
                    reader = hardware.card_reader = box_reader.Reader()
                    # Once in each 550 mm turn of the spool, for 30 mm
                    reader.at = lambda: tag if "slot1" in hardware.filaments \
                        and 150. < hardware.filaments["slot1"].tip % 550. < 180. else None
                    hardware.insert("slot1")
                    run_for(printer, 90.)
                    saved = printer.variables().get("filament_slot1")
                    if filament is None:
                        self.assertTrue(saved)
                    else:
                        self.assertEqual(saved, filament, printer.responses.lines[-8:])
                    self.assertEqual(printer.status("vo_box_rfid")["slot_tags"], {"slot1": {
                        "Bambu Lab": "bambu"}.get(name, name.lower())})
                    checks.assert_no_errors(self, printer)
