"""vo_filament_library: the Box status, and QIDI's Box code through it, have Valve Oil's filament library, and QIDI's
own list when the library can't be read."""
from __future__ import annotations

import contextlib
import importlib
import json
import logging
import sqlite3
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup
from installer.tests.helpers import REPO_ROOT
from installer.tests.klipper_fakes import Reactor, load_extra

library_module = load_extra("filament_library")
status_module = importlib.import_module("extras.multi_color_controller")

SCHEMA = (REPO_ROOT / "installer/filaments/schema.sql").read_text(encoding="utf-8")


def entry(filament_id, vendor, kind, nozzle):
    return {"filament_id": filament_id, "filament_vendor": vendor, "type": kind, "nozzle_temperature": list(nozzle)}


# QIDI's own list, as filament-0.4.json holds it.
QIDI = {"QIDI PLA Basic": entry("QFA00", "QIDI", "PLA", (190, 240)),
        "QIDI PETG Basic": entry("QFG00", "QIDI", "PETG", (220, 260)),
        "Generic PLA": entry("QFA90", "Generic", "PLA", (190, 240))}
PRINTERS = (*FIRMWARE, "q2")
FORM = ("QFJ01", "Förm PETG Ö", entry("QFJ01", "Förm", "PETG", (230, 250)))
OWN = ("QFJ00", "MyBrand PETG HT", entry("QFJ00", "MyBrand", "PETG", (245, 285)))


class GCode:
    def __init__(self):
        self.responses = []

    def respond_info(self, message):
        self.responses.append(message)


class Printer:
    def __init__(self, root):
        self.reactor = Reactor()
        self.gcode = GCode()
        self.handlers = {}
        self.objects = {"gcode": self.gcode}
        self.config_file = str(root / "printer_data/config/printer.cfg")

    def get_reactor(self):
        return self.reactor

    def get_start_args(self):
        return {"config_file": self.config_file}

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def register_event_handler(self, event, handler):
        self.handlers.setdefault(event, []).append(handler)

    def send_event(self, event):
        for handler in self.handlers.get(event, []):
            handler()

    def tick(self, seconds):
        """Move the clock, running the timers that come due."""
        end = self.reactor.now + seconds
        while True:
            due = [timer for timer in self.reactor.timers if timer.waketime <= end]
            if not due:
                break
            timer = min(due, key=lambda t: t.waketime)
            self.reactor.now = max(self.reactor.now, timer.waketime)
            timer.waketime = timer.callback(self.reactor.now)
        self.reactor.now = end


class FilamentLibraryTests(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "printer_data/valve_oil").mkdir(parents=True)
        self.path = self.root / "printer_data/valve_oil/filaments.db"
        qidi_file = self.root / "filament-0.4.json"
        qidi_file.write_text(json.dumps(QIDI), encoding="utf-8")
        self.qidi_file = qidi_file

    def database(self, own=(OWN,)):
        """The library the installer creates: QIDI's list shipped, and the operator's own filaments."""
        writer = sqlite3.connect(str(self.path))
        self.addCleanup(writer.close)
        writer.executescript(SCHEMA)
        for position, (name, value) in enumerate(QIDI.items()):
            writer.execute("INSERT INTO shipped VALUES (?, ?, ?, ?, '')",
                           (value["filament_id"], position, name, json.dumps(value)))
        for position, (filament_id, name, value) in enumerate(own):
            writer.execute("INSERT INTO operator VALUES (?, 'own', ?, ?, ?, NULL)",
                           (filament_id, position, name, json.dumps(value)))
        writer.commit()
        return writer

    def start(self):
        """A printer with the library, and the filaments the Box status shows slots from."""
        printer = Printer(self.root)
        library = library_module.load_config(types.SimpleNamespace(get_printer=lambda: printer))
        printer.objects.update(vo_filament_library=library)
        self.addCleanup(library._close)
        listed = mock.patch.object(status_module, "FILAMENT_LIST", str(self.qidi_file))
        listed.start()
        self.addCleanup(listed.stop)
        printer.send_event("klippy:ready")
        return printer, library, status_module.Filaments(printer)

    def top(self, filaments, filament_id):
        return filaments.get_filament_info_by_id(filament_id)["nozzle_temperature"][1]

    def test_an_operators_filament_has_its_own_temperatures(self):
        self.database()
        printer, library, filaments = self.start()
        self.assertEqual(library.get_status(0), {"available": True})
        self.assertEqual(self.top(filaments, "QFJ00"), 285)
        self.assertEqual(filaments.list_name(), "the filament library")
        self.assertEqual(library.by_id("QFJ00"), {"id": "QFJ00", "name": "MyBrand PETG HT", "entry": OWN[2]})
        self.assertEqual(json.loads(filaments.text()), library.entries())
        self.assertEqual(printer.gcode.responses, [])

    def test_slot_status_names_the_library_filament(self):
        """QIDI's touchscreen labels a Box slot from the slot status, and Valve Oil UI and the VO screen read it too.
        A slot holding an operator filament named nothing before, and an edited filament showed QIDI's values. An
        edit while Klipper runs shows too."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup(boxes=1, enable_box=1),
                                      variables={"filament_slot0": "QFJ00", "filament_slot1": "QFG00",
                                                 "filament_slot2": "QFJ01"})
                # The library the install created.
                writer = sqlite3.connect(str(printer.root / "valve_oil/filaments.db"))
                self.addCleanup(writer.close)
                writer.execute("INSERT INTO operator VALUES ('QFG00', 'edited', 0, 'QIDI PETG Basic', ?, '')",
                               (json.dumps(entry("QFG00", "QIDI", "PETG", (230, 250))),))
                for filament_id, name, value in (OWN, FORM):
                    writer.execute("INSERT INTO operator VALUES (?, 'own', 0, ?, ?, NULL)",
                                   (filament_id, name, json.dumps(value, ensure_ascii=False)))
                writer.commit()
                before = printer.lookup_object("box_extras").get_status(0)["boxes"][0]["filament_info"][0]
                self.assertEqual(before["filament_str"], "Unknown")
                printer.reactor.advance(printer.reactor.monotonic() + library_module.CHECK_TIME + 1.)
                own, edited, form = printer.lookup_object("box_extras").get_status(0)["boxes"][0]["filament_info"][:3]
                shown = {"filament_id": "QFJ00", "filament_str": "PETG HT", "vendor_str": "MyBrand",
                         "filament_type": "PETG", "min_temp": 245, "max_temp": 285}
                self.assertEqual({key: own[key] for key in shown}, shown)
                self.assertEqual((edited["min_temp"], edited["max_temp"]), (230, 250))
                self.assertEqual((form["vendor_str"], form["filament_str"]), ("Förm", "PETG Ö"))

    def test_a_missing_or_damaged_library_leaves_qidis_list(self):
        """Klipper has to start and the Box has to load with or without the library. When it can't be read, QIDI's
        own list stays, the console says so once however often it's checked, and the library is taken up once it
        can be read."""
        cases = {"missing": lambda: None,
                 "damaged": lambda: self.path.write_bytes(b"not a database" * 100),
                 "without the view": lambda: self.path.write_bytes(b""),
                 "empty": lambda: self.database(own=()).execute("DELETE FROM shipped").connection.commit()}
        for name, make in cases.items():
            with self.subTest(name):
                for suffix in ("", "-wal", "-shm"):
                    Path(str(self.path) + suffix).unlink(missing_ok=True)
                make()
                printer, library, filaments = self.start()
                printer.tick(10.)
                self.assertEqual(library.get_status(0), {"available": False})
                self.assertIsNone(library.entries())
                self.assertIsNone(library.by_id("QFA00"))
                self.assertEqual(filaments.entries(), QIDI)
                self.assertEqual(json.loads(filaments.text()), QIDI)
                self.assertEqual(self.top(filaments, "QFG00"), 260)
                self.assertEqual(filaments.list_name(), "QIDI's filament list")
                self.assertEqual(printer.gcode.responses,
                                 ["Valve Oil's filament library can't be read, so the Box uses QIDI's filament list."])
                if name == "missing":
                    self.database()
                    printer.tick(2.)
                    self.assertEqual(library.get_status(0), {"available": True})
                    self.assertEqual(self.top(filaments, "QFJ00"), 285)
                    self.assertEqual(len(printer.gcode.responses), 2)

    def test_without_the_library_and_qidis_list_no_filament_is_known(self):
        self.qidi_file.write_text("[1, 2")
        _printer, _library, filaments = self.start()
        self.assertEqual((filaments.entries(), filaments.text()), ({}, "{}"))
        self.assertIsNone(filaments.get_filament_info_by_id("QFA00"))

    def test_a_tags_id_and_name_lead_to_the_filament_that_had_them(self):
        """A pair that two filaments had is that of the one that had it on this printer, and one that doesn't settle
        reads as before. A database from an earlier release has no pairs."""
        attic = ("QFJ04", "Attic PETG", entry("QFJ04", "Attic", "PETG", (220, 250)))
        writer = self.database(own=(OWN, attic))
        printer, library, _filaments = self.start()
        self.assertIsNone(library.tag_filament("QFJ00", "MyBrand PETG HT"))
        # Klipper reads the view's columns alone.
        writer.execute("CREATE TABLE tag_names (tag_id, tag_name, id, own)")
        writer.executemany("INSERT INTO tag_names VALUES (?, ?, ?, ?)", [
            ("QFJ00", "MyBrand PETG HT", "QFJ00", 1), ("QFJ00", "MyBrand PETG", "QFJ00", 1),
            ("QFJ00", "Attic PETG", "QFJ04", 0), ("QFJ04", "Attic PETG", "QFJ04", 1),
            ("QFJ00", "Shared name", "QFJ04", 0), ("QFJ00", "Shared name", "QFJ00", 1),
            ("QFJ07", "Elsewhere", "QFJ04", 0), ("QFJ07", "Elsewhere", "QFJ00", 0),
            ("QFJ08", "Deleted", "QFJ08", 1)])
        writer.commit()
        printer.tick(library_module.CHECK_TIME)
        for tag_id, name, found in (("QFJ00", "MyBrand PETG", "QFJ00"), ("QFJ00", "Attic PETG", "QFJ04"),
                                    ("QFJ04", "Attic PETG", "QFJ04"), ("QFJ00", "Shared name", "QFJ00"),
                                    ("QFJ07", "Elsewhere", None), ("QFJ08", "Deleted", None),
                                    ("QFJ01", "Attic PETG", None)):
            with self.subTest(tag_id=tag_id, name=name):
                self.assertEqual(library.tag_filament(tag_id, name), found)
        # A tag read looks only in memory, and one while another connection writes keeps what was read.
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("DELETE FROM tag_names")
        self.assertEqual(library.tag_filament("QFJ00", "Attic PETG"), "QFJ04")
        writer.rollback()

    def test_a_library_change_reaches_the_box_at_the_next_check(self):
        """An operator edits filaments in Valve Oil UI while Klipper runs. The Box takes the change within a check,
        without a restart, and the library isn't read again while nothing changes."""
        writer = self.database()
        printer, library, filaments = self.start()
        entries = library.entries()
        printer.tick(10.)
        self.assertIs(library.entries(), entries)
        writer.execute("INSERT INTO operator VALUES ('QFJ01', 'own', 1, 'MyBrand PA', ?, NULL)",
                       (json.dumps(entry("QFJ01", "MyBrand", "PA", (260, 300))),))
        writer.execute("UPDATE operator SET entry = ? WHERE id = 'QFJ00'",
                       (json.dumps(entry("QFJ00", "MyBrand", "PETG", (240, 270))),))
        writer.commit()
        self.assertIsNone(filaments.get_filament_info_by_id("QFJ01"))
        printer.tick(library_module.CHECK_TIME)
        self.assertEqual((self.top(filaments, "QFJ01"), self.top(filaments, "QFJ00")), (300, 270))
        self.assertEqual(list(json.loads(filaments.text()))[-2:], ["MyBrand PETG HT", "MyBrand PA"])
        self.assertEqual(printer.gcode.responses, [])

    def test_a_commit_that_changes_no_filament_parses_none(self):
        """Parsing every entry runs on the thread that prints, and a paired printer's edit is saved in the same file
        during a print without changing the library yet. Whatever does change is taken at the next check, a tag's
        name, a filament's name, and the order included, and so is a library put back in the file's place."""
        writer = self.database()
        writer.execute("CREATE TABLE tag_names (tag_id, tag_name, id, own)")
        writer.commit()
        printer, library, filaments = self.start()

        def check(statement=None):
            """How many entries the next check parses, and whether the Box has another list after it."""
            before = filaments.entries()
            if statement:
                writer.execute(statement)
                writer.commit()
            with mock.patch.object(library_module.json, "loads", wraps=json.loads) as loads:
                printer.tick(library_module.CHECK_TIME)
            self.assertIs(filaments.entries(), library.entries())
            return loads.call_count, filaments.entries() is not before

        count = len(QIDI) + 1
        self.assertEqual(check("INSERT INTO meta VALUES ('shared', 'an edit that waits')"), (0, False))
        self.assertEqual(check("INSERT INTO tag_names VALUES ('QFJ07', 'Elsewhere', 'QFJ00', 0)"), (count, True))
        self.assertEqual(library.tag_filament("QFJ07", "Elsewhere"), "QFJ00")
        self.assertEqual(check("UPDATE operator SET name = 'MyBrand PETG'"), (count, True))
        self.assertEqual(library.by_id("QFJ00")["name"], "MyBrand PETG")
        self.assertEqual(check("UPDATE shipped SET position = 9 WHERE id = 'QFA00'"), (count, True))
        self.assertEqual(check("UPDATE meta SET value = 'another'"), (0, False))
        # The same library in another file, and then another one. What this one's log has isn't theirs.
        writer.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        for own, changed in ((None, (0, False)), ("DELETE FROM operator", (len(QIDI), True))):
            copy = self.root / "copy.db"
            with contextlib.closing(sqlite3.connect(str(copy))) as other:
                writer.backup(other)
                if own:
                    other.execute(own)
                    other.commit()
            copy.replace(self.path)
            self.assertEqual(check(), changed)
        self.assertEqual(printer.gcode.responses, [])


if __name__ == "__main__":
    unittest.main()
