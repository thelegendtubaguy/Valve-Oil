"""The installer's part of Valve Oil's filament library (openspec/changes/add-valve-oil-filament-library, design.md
"Migration plan" and "Contract"; qidi-box-heat-and-spools "Migration into the library", "Operator filaments are kept
across updates", and "Uninstall leaves saved filaments resolvable").

Earlier releases kept the operator's filaments only in QIDI's filament files, which a QIDI firmware update replaces.
The first install of the library must import them, every classification row of the design's table, without losing or
duplicating any across a power cut at any phase, and put QIDI's files back to QIDI's stock bytes. Later installs replace
only the shipped filaments. Uninstall must leave every saved slot resolvable by stock QIDI code, which otherwise stops
Klipper on an unknown ID."""
from __future__ import annotations

import copy
import dataclasses
import hashlib
import io
import json
import re
import sqlite3
import unittest
import zipfile
from collections import OrderedDict
from pathlib import Path
from subprocess import CompletedProcess
from unittest import mock

from installer.runtime import filament_library, filaments_service, moonraker_fixes, runner
from installer.runtime.cli import resolve_runtime_paths
from installer.runtime.compatibility import load_supported_upgrade_sources
from installer.runtime.errors import InstallerError
from installer.runtime.manifest import load_manifest
from installer.runtime.reporter import PlainReporter
from installer.runtime.runner import run_install
from installer.runtime.system_optimizations import SYSTEM_ROOT_ENV
from installer.runtime.uninstall import run_uninstall
from installer.tests.gcode_flow.qidi import filament_database
from installer.tests.helpers import (
    without_klipper_tree_refusal,
    REPO_ROOT,
    build_env,
    fake_host_run,
    fake_system_root,
    moonraker_urlopen,
    snapshot_tree,
    stock_printer_data,
    temp_path,
)

MANIFEST = load_manifest(REPO_ROOT / "installer/package.yaml")
PACKAGE = filament_library.load_package()
SHIPPED = PACKAGE.by_id()
SHIPPED_BY_NAME = {filament.name: filament for filament in PACKAGE.filaments}
QIDI = filament_library.QIDI_DIR
# Every firmware key whose stock snapshot has QIDI's filament files.
REPLAYED = ("01.01.07.01", "01.01.07.02", "01.01.02.01", "01.01.02.02", "smart5-01.01.02.01", "q2-01.01.03.04",
            "q2c-01.01.03.04")


class PowerCut(BaseException):
    """The printer loses power: nothing after it runs, not even an except clause's clean-up."""


def stock_file(firmware: str, nozzle: str) -> Path:
    printer = MANIFEST.printer_for_firmware(firmware)
    return filament_library.stock_dir(REPO_ROOT / "installer", printer, firmware) / filament_library.file_name(nozzle)


def read(path: Path) -> OrderedDict:
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=OrderedDict)


def dump(entries) -> str:
    return json.dumps(entries, ensure_ascii=False, indent=2) + "\n"


def unknown_ids(count: int) -> list[str]:
    """IDs in QIDI's shape that no release shipped."""
    found = []
    for letter in "JKM":
        for number in range(100):
            filament_id = f"QF{letter}{number:02d}"
            if filament_id not in PACKAGE.ids and filament_id not in PACKAGE.known:
                found.append(filament_id)
                if len(found) == count:
                    return found
    raise AssertionError("not enough unused IDs")


def catalog() -> list[filament_library.Filament]:
    """The library's catalog part: what earlier releases' box_rfid merged into QIDI's 0.4 mm file."""
    stock_ids = {entry["filament_id"] for entry in read(stock_file("01.01.02.02", "0.4")).values()}
    return [filament for filament in PACKAGE.filaments if filament.id not in stock_ids]


class Printer:
    """printer_data, QIDI's filament folder under a stand-in for /, and the package's stock snapshots."""

    def __init__(self, firmware: str = "01.01.02.02", *, files: bool = True):
        root = temp_path("filament-library-")
        self.data = root / "printer_data"
        (self.data / "config").mkdir(parents=True)
        self.system = root / "system"
        self.qidi = self.system / QIDI.lstrip("/")
        self.env = {SYSTEM_ROOT_ENV: str(self.system)}
        self.firmware = firmware
        self.printer = MANIFEST.printer_for_firmware(firmware)
        self.backup = str(root / "valve-oil-install-backup.zip")
        if files:
            self.qidi.mkdir(parents=True)
            for nozzle in filament_library.NOZZLES:
                (self.qidi / filament_library.file_name(nozzle)).write_bytes(stock_file(firmware, nozzle).read_bytes())

    def file(self, nozzle: str = "0.4") -> Path:
        return self.qidi / filament_library.file_name(nozzle)

    def entries(self, nozzle: str = "0.4") -> OrderedDict:
        return read(self.file(nozzle))

    def write(self, entries, nozzle: str = "0.4") -> None:
        self.file(nozzle).write_text(dump(entries), encoding="utf-8")

    def is_stock(self, nozzle: str = "0.4") -> bool:
        return self.file(nozzle).read_bytes() == stock_file(self.firmware, nozzle).read_bytes()

    @property
    def record(self) -> Path:
        return self.data / filament_library.REMOVED_RECORD

    def slots(self, **slots: str) -> None:
        lines = ["[Variables]"] + [f"filament_{slot} = '{value}'" for slot, value in slots.items()]
        (self.data / "config/saved_variables.cfg").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def prepare(self, **options) -> filament_library.Outcome:
        return filament_library.prepare(
            printer_data_root=self.data, config_root=self.data / "config", installer_root=REPO_ROOT / "installer",
            environ=self.env, printer=self.printer, firmware=self.firmware, backup=self.backup, **options)

    @property
    def database(self) -> Path:
        return filament_library.database_path(self.data)

    def query(self, sql: str, *args):
        connection = sqlite3.connect(f"{self.database.as_uri()}?mode=ro", uri=True)
        try:
            return connection.execute(sql, args).fetchall()
        finally:
            connection.close()

    def meta(self) -> dict[str, str]:
        return dict(self.query("SELECT key, value FROM meta"))

    def report(self) -> dict:
        return json.loads(self.meta()["report"])

    def operator(self) -> dict[str, tuple]:
        return {row[0]: (row[1], row[2], json.loads(row[3]), row[4])
                for row in self.query("SELECT id, origin, name, entry, base_hash FROM operator ORDER BY position")}

    def merged(self) -> dict[str, tuple]:
        return {row[0]: (row[1], json.loads(row[2]), row[3]) for row in self.query("SELECT id, name, entry, origin FROM merged")}


def edited(entry: dict, **changes) -> dict:
    entry = copy.deepcopy(entry)
    entry.update(changes)
    return entry


class ClassificationTests(unittest.TestCase):
    """Each row of the design's classification table, in one printer's files as an earlier release left them."""

    def test_every_row_of_the_classification_table(self):
        printer = Printer("01.01.02.02")
        live = printer.entries()
        names = list(live)
        own_id, small_id, name_clash_id, nowhere = unknown_ids(4)
        pla = names[0]
        self.assertEqual(live[pla]["filament_id"], "QFA00")
        # Same as QIDI's stock entry, and catalog entries as box_rfid merged them: nothing to import.
        merged_catalog = catalog()
        for filament in merged_catalog[:5]:
            live[filament.name] = copy.deepcopy(filament.entry)
        # An earlier firmware's value for a stock ID (01.01.02.01 named it differently): nothing to import.
        older = read(stock_file("01.01.02.01", "0.4"))
        older_name = next(name for name, entry in older.items() if entry["filament_id"] in SHIPPED
                          and SHIPPED[entry["filament_id"]].name != name)
        renamed_from = SHIPPED[older[older_name]["filament_id"]].name
        del live[renamed_from]
        live[older_name] = older[older_name]
        # A stock filament and a catalog filament the operator edited.
        live[pla] = edited(live[pla], nozzle_temperature=[195, 235])
        changed_catalog = merged_catalog[5]
        live[changed_catalog.name] = edited(changed_catalog.entry, filament_dev_chamber_drying_time=["6.0"])
        # The operator's own, one under a shipped ID that names another filament, one under a shipped name.
        mine = {"filament_id": own_id, "filament_vendor": "Tuba", "type": "PLA", "nozzle_temperature": [200, 230],
                "box_temperature_range_low": ["0"], "box_temperature_range_high": ["0"]}
        live["Tuba PLA"] = mine
        taken = merged_catalog[6]
        live["Tuba Glow"] = edited(mine, filament_id=taken.id, filament_vendor="Tuba", type="PETG")
        same_name = merged_catalog[7]
        live[same_name.name] = edited(mine, filament_id=name_clash_id, filament_vendor=same_name.entry["filament_vendor"])
        # Not importable: missing fields, unreadable temperatures, an ID not in QF shape, and a second entry with an ID.
        live["No Temps"] = {k: v for k, v in mine.items() if k != "nozzle_temperature"} | {"filament_id": "QFM90"}
        live["Hot Temps"] = edited(mine, filament_id="QFM91", nozzle_temperature=["hot", "hotter"])
        live["Odd ID"] = edited(mine, filament_id="QF123")
        live["Tuba Copy"] = edited(mine)
        # A QIDI stock filament the operator deleted comes back as Valve Oil's.
        untouched = [name for name in names[1:] if name != renamed_from]
        deleted = untouched[2]
        del live[deleted]
        # Moved out for the nozzle limit by box_rfid, one as QIDI ships it and one the operator had edited.
        after, recorded_stock, recorded_edit = untouched[8:11]
        record = {"schema": 1, "database_dir": QIDI, "filaments": {"0.4": [
            {"name": recorded_stock, "after": after, "entry": live.pop(recorded_stock)},
            {"name": recorded_edit, "after": after, "entry": edited(live.pop(recorded_edit), chamber_temperatures="60")},
        ]}}
        printer.record.write_text(json.dumps(record), encoding="utf-8")
        printer.write(live)
        # An entry only the 0.2 mm file has.
        small = printer.entries("0.2")
        small["Tuba Small"] = edited(mine, filament_id=small_id)
        printer.write(small, "0.2")
        found = {nozzle: printer.file(nozzle).read_bytes() for nozzle in filament_library.NOZZLES}
        printer.slots(slot0=own_id, slot1="QFA00", slot16=nowhere)

        outcome = printer.prepare()

        operator = printer.operator()
        self.assertEqual(operator["QFA00"], ("edited", pla, live[pla], SHIPPED["QFA00"].hash))
        self.assertEqual(operator[changed_catalog.id][:2], ("edited", changed_catalog.name))
        self.assertEqual(operator[changed_catalog.id][3], changed_catalog.hash)
        self.assertEqual(operator[own_id][:3], ("own", "Tuba PLA", mine))
        self.assertEqual(operator[taken.id][:2], ("own", "Tuba Glow"))
        self.assertEqual(operator[name_clash_id][:2], ("own", same_name.name))
        self.assertEqual(operator[small_id][:2], ("own", "Tuba Small"))
        recorded_id = record["filaments"]["0.4"][1]["entry"]["filament_id"]
        self.assertEqual(operator[recorded_id][:3], ("edited", recorded_edit, record["filaments"]["0.4"][1]["entry"]))
        self.assertEqual(set(operator), {"QFA00", changed_catalog.id, own_id, taken.id, name_clash_id, small_id,
                                         recorded_id})
        report = printer.report()
        self.assertEqual(report["imported"], ["Tuba PLA", "Tuba Glow", same_name.name, "Tuba Small"])
        self.assertEqual(report["edited"], [pla, changed_catalog.name, recorded_edit])
        self.assertEqual([(clash["id"], clash["name"]) for clash in report["clashes"]],
                         [(taken.id, "Tuba Glow"), (name_clash_id, same_name.name)])
        self.assertEqual({item["name"]: item["reason"] for item in report["skipped"]}, {
            "No Temps": "its nozzle temperatures are missing",
            "Hot Temps": "its nozzle temperatures aren't numbers",
            "Odd ID": "its ID QF123 isn't shaped like QIDI's (QF, a letter, two digits)",
            "Tuba Copy": f"another filament in QIDI's file has its ID {own_id}",
        })
        self.assertEqual(report["returned"], [SHIPPED[read(stock_file("01.01.02.02", "0.4"))[deleted]["filament_id"]].name])
        self.assertEqual(report["unresolved_slots"], [nowhere])
        self.assertEqual(report["backup"], printer.backup)
        for line in ("Imported 4 of your own filaments", "Kept your changes to 3 filaments", "Hot Temps wasn't imported",
                     f"A copy is in {printer.backup}.", nowhere):
            self.assertIn(line, "\n".join(outcome.lines))
        # Each clash keeps the operator's filament and leaves the shipped one out on this printer.
        merged = printer.merged()
        self.assertEqual(merged[taken.id][0], "Tuba Glow")
        self.assertEqual(merged[name_clash_id][2], "own")
        self.assertNotIn(same_name.id, merged)
        self.assertEqual(merged["QFA00"][1:], (live[pla], "edited"))
        # QIDI's files are QIDI's stock bytes again, and the record is retired.
        for nozzle in filament_library.NOZZLES:
            self.assertTrue(printer.is_stock(nozzle), nozzle)
        self.assertFalse(printer.record.exists())
        meta = printer.meta()
        self.assertIn("qidi_restored", meta)
        self.assertEqual(json.loads(meta["migrated"])["sources"][str(printer.file("0.4"))],
                         hashlib.sha256(found["0.4"]).hexdigest())
        self.assertEqual(meta["shipped_qidi_list"], PACKAGE.qidi_list)

    def test_a_stock_filament_no_longer_shipped_that_a_slot_holds_is_kept(self):
        printer = Printer("01.01.02.02")
        dropped = next(filament for filament in PACKAGE.filaments if filament.id == "QFA01")
        package = dataclasses.replace(PACKAGE, filaments=tuple(f for f in PACKAGE.filaments if f.id != dropped.id))
        printer.slots(slot3=dropped.id)
        # The retired entry is QIDI's, from the printer's file, whose bed drying temperature isn't Valve Oil's.
        stock = printer.entries()[dropped.name]
        printer.prepare(package=package)
        self.assertEqual(printer.operator()[dropped.id], ("retired", dropped.name, stock, None))
        self.assertEqual(printer.merged()[dropped.id][2], "retired")
        self.assertEqual(printer.report()["unresolved_slots"], [])


class InterruptionTests(unittest.TestCase):
    """A power cut after each phase leaves Box operations on QIDI's files or on the complete library, and the next
    install finishes without importing anything twice."""

    def operator_printer(self) -> tuple[Printer, OrderedDict]:
        printer = Printer("01.01.02.02")
        live = printer.entries()
        own_id = unknown_ids(1)[0]
        live["Tuba PLA"] = {"filament_id": own_id, "filament_vendor": "Tuba", "type": "PLA",
                            "nozzle_temperature": [200, 230]}
        printer.write(live)
        small = printer.entries("0.2")
        small[next(iter(small))]["nozzle_temperature"] = [180, 200]
        printer.write(small, "0.2")
        printer.record.write_text(json.dumps({"schema": 1, "database_dir": QIDI, "filaments": {}}), encoding="utf-8")
        printer.slots(slot1=own_id)
        return printer, live

    def test_a_cut_before_the_import_commits_changes_nothing(self):
        printer, live = self.operator_printer()
        before = {nozzle: printer.file(nozzle).read_bytes() for nozzle in filament_library.NOZZLES}
        with mock.patch.object(filament_library, "_insert_rows", side_effect=PowerCut):
            with self.assertRaises(PowerCut):
                printer.prepare()
        # No library at its name, so Klipper keeps QIDI's list; QIDI's files and the record as they were.
        self.assertFalse(printer.database.exists())
        self.assertEqual({nozzle: printer.file(nozzle).read_bytes() for nozzle in filament_library.NOZZLES}, before)
        self.assertTrue(printer.record.exists())
        printer.prepare()
        self.assertEqual(printer.operator()[live["Tuba PLA"]["filament_id"]][1], "Tuba PLA")
        self.assertTrue(printer.is_stock("0.4"))
        self.assertEqual([path.name for path in printer.database.parent.iterdir() if ".vo-new" in path.name], [])

    def test_a_cut_after_the_import_leaves_the_stock_restore_to_the_next_install(self):
        printer, live = self.operator_printer()
        before = printer.file().read_bytes()
        # As before a QIDI firmware update, or a cut between the commit and the restore.
        printer.prepare(restore_qidi=False)
        meta = printer.meta()
        self.assertIn("migrated", meta)
        self.assertNotIn("qidi_restored", meta)
        self.assertEqual(printer.file().read_bytes(), before)
        self.assertTrue(printer.record.exists())
        imported, report = printer.operator(), meta["report"]

        with mock.patch.object(filament_library, "read_live", side_effect=AssertionError("imported again")):
            printer.prepare()
        self.assertEqual(printer.operator(), imported)
        self.assertEqual(printer.meta()["report"], report)
        for nozzle in filament_library.NOZZLES:
            self.assertTrue(printer.is_stock(nozzle), nozzle)
        self.assertFalse(printer.record.exists())
        self.assertIn("qidi_restored", printer.meta())

    def test_a_cut_during_the_stock_restore_finishes_at_the_next_install(self):
        printer, live = self.operator_printer()
        real = filament_library.atomic_write_bytes
        writes = []

        def cut_second(path, data, **options):
            writes.append(path)
            if len(writes) == 2:
                raise PowerCut
            real(path, data, **options)

        with mock.patch.object(filament_library, "atomic_write_bytes", side_effect=cut_second):
            with self.assertRaises(PowerCut):
                printer.prepare()
        self.assertNotIn("qidi_restored", printer.meta())
        self.assertTrue(printer.is_stock("0.2"))
        self.assertFalse(printer.is_stock("0.4"))
        imported = printer.operator()
        printer.prepare()
        self.assertEqual(printer.operator(), imported)
        self.assertTrue(printer.is_stock("0.4"))
        self.assertIn("qidi_restored", printer.meta())

    def test_a_cut_while_an_update_replaces_the_shipped_filaments_keeps_the_last(self):
        printer, _ = self.operator_printer()
        printer.prepare()
        before = printer.query("SELECT id, hash FROM shipped ORDER BY position")
        later = dataclasses.replace(PACKAGE, filaments=PACKAGE.filaments[:10], qidi_list="later")
        real = filament_library._replace_shipped

        def cut_after(connection, package, **options):
            real(connection, package, **options)
            raise PowerCut

        with mock.patch.object(filament_library, "_replace_shipped", side_effect=cut_after):
            with self.assertRaises(PowerCut):
                printer.prepare(package=later)
        self.assertEqual(printer.query("SELECT id, hash FROM shipped ORDER BY position"), before)
        self.assertEqual(printer.meta()["shipped_qidi_list"], PACKAGE.qidi_list)

    def test_a_later_install_neither_reads_nor_writes_qidis_files(self):
        printer, _ = self.operator_printer()
        printer.prepare()
        imported, report = printer.operator(), printer.meta()["report"]
        # What a QIDI update or the operator puts in QIDI's files after the library took over stays as it is.
        changed = printer.entries()
        changed["Later PLA"] = {"filament_id": "QFM55", "filament_vendor": "Later", "type": "PLA",
                                "nozzle_temperature": [200, 220]}
        printer.write(changed)
        written = printer.file().read_bytes()
        with mock.patch.object(filament_library, "read_live", side_effect=AssertionError("read QIDI's files")):
            outcome = printer.prepare()
        self.assertEqual(outcome.lines, [])
        self.assertEqual(printer.file().read_bytes(), written)
        self.assertEqual(printer.operator(), imported)
        self.assertEqual(printer.meta()["report"], report)


class EdgeTests(unittest.TestCase):

    def test_an_unreadable_file_is_left_as_it_is_and_reported(self):
        printer = Printer("01.01.02.02")
        printer.file().write_bytes(b'{"QIDI PLA Basic": {"filament_id": "QFA00",')
        small = printer.entries("0.2")
        small[next(iter(small))]["nozzle_temperature"] = [180, 200]
        printer.write(small, "0.2")
        broken = printer.file().read_bytes()
        outcome = printer.prepare()
        self.assertEqual(printer.file().read_bytes(), broken)
        self.assertTrue(printer.is_stock("0.2"))
        report = printer.report()
        self.assertEqual(report["skipped"], [{"name": "QIDI's filament-0.4.json", "reason": "it isn't valid JSON"}])
        self.assertIn(f"QIDI's filament-0.4.json wasn't imported into Valve Oil's filament library because it isn't "
                      f"valid JSON. A copy is in {printer.backup}.", outcome.lines)
        # The install carries on with the shipped library.
        self.assertEqual(len(printer.merged()), len(PACKAGE.filaments))

    def test_a_printer_with_nothing_to_import(self):
        # A Max 4 on 01.01.06.x has no filament files at all; on a printer a QIDI update already reset, they're stock.
        for printer in (Printer("01.01.06.05", files=False), Printer("01.01.07.02")):
            with self.subTest(firmware=printer.firmware):
                outcome = printer.prepare()
                self.assertEqual(outcome.lines,
                                 ["Nothing in QIDI's filament files needed importing into Valve Oil's filament library."])
                report = printer.report()
                self.assertEqual([report[key] for key in ("imported", "edited", "clashes", "skipped", "returned")],
                                 [[]] * 5)
                self.assertEqual(printer.operator(), {})
                self.assertEqual(list(printer.merged()), [filament.id for filament in PACKAGE.filaments])

    def test_replays_of_each_printers_files(self):
        """QIDI's stock files for every admitted firmware with filament files, as found, as an earlier release's
        box_rfid left them (the catalog merged in, and on the Smart 5 entries above its 315 C nozzle moved out to the
        record), and with an operator's edit and filament on top."""
        snapshots = sorted(path.parent.relative_to(REPO_ROOT / "installer")
                           for path in (REPO_ROOT / "installer/stock").glob("*/firmwares/*/filament_config"))
        self.assertEqual(snapshots, sorted(Path(MANIFEST.printer_for_firmware(firmware).stock_snapshot(firmware))
                                           for firmware in REPLAYED))
        for firmware in REPLAYED:
            for case in ("stock", "merged", "edited"):
                with self.subTest(firmware=firmware, case=case):
                    self.replay(firmware, case)

    def replay(self, firmware: str, case: str) -> None:
        printer = Printer(firmware)
        limit = 315 if firmware.startswith("smart5-") else None
        expected_operator = set()
        if case != "stock":
            live = printer.entries()
            catalog_names = {filament.name for filament in PACKAGE.filaments}
            for filament in catalog():
                if filament.name not in live and filament.id not in {e["filament_id"] for e in live.values()}:
                    live[filament.name] = copy.deepcopy(filament.entry)
            record = []
            if limit is not None:
                names = list(live)
                for index, name in enumerate(names):
                    if int(live[name]["nozzle_temperature"][1]) > limit:
                        entry = live.pop(name)
                        if name not in catalog_names or SHIPPED_BY_NAME[name].entry != entry:
                            record.append({"name": name, "after": names[index - 1] if index else None, "entry": entry})
            if record:
                printer.record.write_text(json.dumps({"schema": 1, "database_dir": QIDI, "filaments": {"0.4": record}}),
                                          encoding="utf-8")
            if case == "edited":
                first = next(iter(live))
                live[first] = edited(live[first], nozzle_temperature=[205, 225])
                own_id = unknown_ids(1)[0]
                live["Tuba PLA"] = {"filament_id": own_id, "filament_vendor": "Tuba", "type": "PLA",
                                    "nozzle_temperature": [200, 230]}
                expected_operator = {live[first]["filament_id"], own_id}
            printer.write(live)
        outcome = printer.prepare()
        report = printer.report()
        self.assertEqual(set(printer.operator()), expected_operator, outcome.lines)
        self.assertEqual(report["skipped"], [])
        self.assertEqual(report["clashes"], [])
        self.assertEqual(report["returned"], [])
        if case != "edited":
            self.assertEqual(outcome.lines,
                             ["Nothing in QIDI's filament files needed importing into Valve Oil's filament library."])
        for nozzle in filament_library.NOZZLES:
            self.assertTrue(printer.is_stock(nozzle), nozzle)
        self.assertFalse(printer.record.exists())


class ShippedReplacementTests(unittest.TestCase):
    """Every install replaces the shipped filaments and keeps the operator's."""

    def test_an_update_changes_only_valve_oils_unedited_filaments(self):
        printer = Printer("01.01.02.02")
        printer.prepare()
        own_id = unknown_ids(1)[0]
        pla, petg, dropped_unused, dropped_used = (SHIPPED[i] for i in ("QFA00", "QFA01", "QFA02", "QFA03"))
        connection = sqlite3.connect(str(printer.database))
        connection.executemany("INSERT INTO operator (id, origin, position, name, entry, base_hash) VALUES (?, ?, ?, ?, ?, ?)", [
            (pla.id, "edited", 0, pla.name, json.dumps(edited(pla.entry, filament_dev_chamber_drying_time=["8.0"])), pla.hash),
            (own_id, "own", 1, "Tuba PLA", json.dumps({"filament_id": own_id, "filament_vendor": "Tuba", "type": "PLA",
                                                       "nozzle_temperature": [200, 230]}), None),
        ])
        connection.commit()
        connection.close()
        printer.slots(slot2=dropped_used.id)
        operator = printer.operator()
        later = [filament for filament in PACKAGE.filaments if filament.id not in (dropped_unused.id, dropped_used.id)]
        later = [dataclasses.replace(filament, entry=edited(filament.entry, nozzle_temperature=[200, 250]))
                 if filament.id in (pla.id, petg.id) else filament for filament in later]
        printer.prepare(package=dataclasses.replace(PACKAGE, filaments=tuple(later)))

        shipped = {row[0]: row[1] for row in printer.query("SELECT id, hash FROM shipped")}
        self.assertEqual(shipped[petg.id], later[[f.id for f in later].index(petg.id)].hash)
        # The edit and the operator's own are kept; the edit's base hash now differs from what ships.
        self.assertEqual({key: value for key, value in printer.operator().items() if key != dropped_used.id}, operator)
        self.assertNotEqual(shipped[pla.id], printer.operator()[pla.id][3])
        merged = printer.merged()
        self.assertEqual(merged[petg.id][1]["nozzle_temperature"], [200, 250])
        self.assertEqual(merged[pla.id][2], "edited")
        # A dropped filament a slot holds is kept, and one nothing uses goes.
        self.assertEqual(printer.operator()[dropped_used.id], ("retired", dropped_used.name, dropped_used.entry, None))
        self.assertEqual(merged[dropped_used.id][2], "retired")
        self.assertNotIn(dropped_unused.id, merged)


class UninstallTests(unittest.TestCase):

    def test_uninstall_exports_the_slots_filaments_and_a_reinstall_takes_them_back(self):
        printer = Printer("01.01.02.02")
        printer.prepare()
        own_id, other_id = unknown_ids(2)
        mine = {"filament_id": own_id, "filament_vendor": "Tuba", "type": "PETG", "nozzle_temperature": [230, 255],
                "box_temperature_range_low": ["0"], "box_temperature_range_high": ["0"]}
        connection = sqlite3.connect(str(printer.database))
        connection.executemany("INSERT INTO operator (id, origin, position, name, entry, base_hash) VALUES (?, ?, ?, ?, ?, ?)", [
            (own_id, "own", 0, "Tuba PETG", json.dumps(mine), None),
            (other_id, "own", 1, "Tuba Unused", json.dumps(edited(mine, filament_id=other_id)), None),
        ])
        connection.commit()
        connection.close()
        catalog_filament = catalog()[0]
        printer.slots(slot2=own_id, slot5="QFA00", slot16=catalog_filament.id)

        lines = filament_library.export_for_uninstall(printer_data_root=printer.data, config_root=printer.data / "config",
                                                      environ=printer.env)
        self.assertEqual(lines, [f"Added to QIDI's filament-0.4.json the library filaments your slots use: Tuba PETG, "
                                 f"{catalog_filament.name}."])
        self.assertEqual(json.loads(printer.meta()["exported"]), sorted([own_id, catalog_filament.id]))
        self.assertTrue(printer.database.is_file())
        # Stock QIDI code, which reads only this file, resolves each slot: the load heats to the filament's own values.
        qidi = filament_database("plus5")(file_path=str(printer.file()))
        self.assertEqual(qidi.get_max_temp_by_single_id(own_id), 255)
        self.assertEqual((qidi.get_filament_name_by_id(own_id), qidi.get_filament_type_by_id(own_id)), ("PETG", "PETG"))
        self.assertEqual(qidi.get_max_temp_id(own_id, catalog_filament.id),
                         max(255, int(catalog_filament.entry["nozzle_temperature"][1])))
        self.assertIsNone(qidi.get_filament_info_by_id(other_id))

        # Reinstalled: the library is as it was, and what uninstall added goes, unless the operator changed it since.
        entries = printer.entries()
        entries[catalog_filament.name] = edited(entries[catalog_filament.name], chamber_temperatures="40")
        printer.write(entries)
        outcome = printer.prepare()
        after = printer.entries()
        self.assertNotIn("Tuba PETG", after)
        self.assertIn(catalog_filament.name, after)
        self.assertIn("Took the filaments the last uninstall added back out of QIDI's filament-0.4.json: Tuba PETG.",
                      outcome.lines)
        self.assertNotIn("exported", printer.meta())
        self.assertEqual(printer.operator()[own_id][1], "Tuba PETG")


@without_klipper_tree_refusal
class InstallRunTests(unittest.TestCase):
    """Through ./install.sh and uninstall on a Max 4 01.01.07.02."""

    FIRMWARE = "01.01.07.02"

    def setUp(self) -> None:
        self.data = stock_printer_data(MANIFEST, self.FIRMWARE)
        self.system = fake_system_root(include_moonraker_cache=True, include_filament_config=True)
        self.qidi = self.system / QIDI.lstrip("/")
        for nozzle in filament_library.NOZZLES:
            (self.qidi / filament_library.file_name(nozzle)).write_bytes(stock_file(self.FIRMWARE, nozzle).read_bytes())
        self.host_run = fake_host_run(self.system)
        self.env = build_env(self.data, moonraker_url="http://moonraker.invalid")
        self.env[SYSTEM_ROOT_ENV] = str(self.system)
        boot = self.data / "boot-id"
        boot.write_text("test-boot\n")
        self.env["VO_BOOT_ID_PATH"] = str(boot)
        self.paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ=self.env)
        live = read(self.qidi / "filament-0.4.json")
        self.own_id = unknown_ids(1)[0]
        live["Tuba PLA"] = {"filament_id": self.own_id, "filament_vendor": "Tuba", "type": "PLA",
                            "nozzle_temperature": [200, 230]}
        (self.qidi / "filament-0.4.json").write_text(dump(live), encoding="utf-8")
        self.found = (self.qidi / "filament-0.4.json").read_bytes()
        (self.data / filament_library.REMOVED_RECORD).write_text('{"schema": 1, "filaments": {}}\n', encoding="utf-8")
        variables = self.data / "config/saved_variables.cfg"
        variables.write_text(variables.read_text(encoding="utf-8").rstrip("\n")
                             + f"\nfilament_slot1 = '{self.own_id}'\n", encoding="utf-8")

    def install(self, output=None):
        return run_install(
            self.paths, MANIFEST, PlainReporter(output or io.StringIO()), input_stream=io.StringIO("yes\nno\n"),
            urlopen=moonraker_urlopen(saved_variables_path=self.paths.config_root / "saved_variables.cfg"),
            environ=self.env, run=self.host_run)

    def meta(self) -> dict:
        connection = sqlite3.connect(str(filament_library.database_path(self.data)))
        try:
            return dict(connection.execute("SELECT key, value FROM meta"))
        finally:
            connection.close()

    def test_the_install_imports_before_klipper_files_change_and_backs_up_what_it_found(self):
        module = self.paths.managed_klipper_root / "klippy/extras/vo_filament_library.py"
        seen = {}
        real_prepare, real_host = filament_library.prepare, runner.maybe_apply_system_optimizations

        def prepare(**options):
            seen["module before import"] = module.exists()
            return real_prepare(**options)

        def host(**options):
            # Host changes restart Klipper: by then the library is complete and QIDI's files are stock.
            seen["at host changes"] = (dict(self.meta()).keys() >= {"migrated", "qidi_restored"},
                                       (self.qidi / "filament-0.4.json").read_bytes()
                                       == stock_file(self.FIRMWARE, "0.4").read_bytes())
            seen["restarted"] = options["restart_units"]
            return real_host(**options)

        output = io.StringIO()
        with mock.patch.object(filament_library, "prepare", side_effect=prepare), \
                mock.patch.object(runner, "maybe_apply_system_optimizations", side_effect=host):
            result = self.install(output)
        self.assertEqual(seen, {"module before import": False, "at host changes": (True, True),
                                "restarted": (filaments_service.UNIT,)})
        self.assertTrue(module.exists())
        self.assertIn("Imported 1 of your own filaments into Valve Oil's filament library: Tuba PLA.", output.getvalue())
        with zipfile.ZipFile(result.backup_zip_path) as backup:
            self.assertEqual(backup.read("valve_oil/qidi_filament_config/filament-0.4.json"), self.found)
            self.assertEqual(backup.read(f"valve_oil/{filament_library.REMOVED_RECORD}"),
                             b'{"schema": 1, "filaments": {}}\n')
            self.assertNotIn("valve_oil/filaments.db", backup.namelist())
        self.assertEqual(json.loads(self.meta()["report"])["backup"], str(result.backup_zip_path))

        # The next install backs up the library itself, and no longer QIDI's files.
        result = self.install()
        with zipfile.ZipFile(result.backup_zip_path) as backup:
            names = backup.namelist()
            copy_path = temp_path("filament-backup-") / "filaments.db"
            copy_path.write_bytes(backup.read("valve_oil/filaments.db"))
        self.assertFalse(any(name.startswith("valve_oil/qidi_filament_config/") for name in names))
        connection = sqlite3.connect(str(copy_path))
        self.assertEqual(connection.execute("SELECT origin, name FROM operator WHERE id = ?", (self.own_id,)).fetchone(),
                         ("own", "Tuba PLA"))
        connection.close()

    def test_a_failed_install_takes_the_library_back_with_the_rest(self):
        database = filament_library.database_path(self.data)
        with mock.patch.object(runner, "maybe_apply_system_optimizations", side_effect=InstallerError("host failed")):
            with self.assertRaises(InstallerError):
                self.install()
        # The first: no library, and QIDI's files and the record as found, so the next install imports them again.
        self.assertFalse(database.exists())
        self.assertEqual((self.qidi / "filament-0.4.json").read_bytes(), self.found)
        self.assertTrue((self.data / filament_library.REMOVED_RECORD).exists())
        self.install()
        connection = sqlite3.connect(str(database))
        connection.execute("INSERT INTO meta (key, value) VALUES ('report_dismissed', 'then')")
        connection.commit()
        connection.close()
        installed = self.library()

        # An update: the shipped filaments, the retired row it adds for a dropped one a slot holds, and the meta it
        # changes all go back.
        dropped = PACKAGE.by_id()["QFA01"]
        later = dataclasses.replace(PACKAGE, filaments=tuple(f for f in PACKAGE.filaments if f.id != dropped.id),
                                    qidi_list="later")
        variables = self.data / "config/saved_variables.cfg"
        variables.write_text(variables.read_text(encoding="utf-8") + f"filament_slot2 = '{dropped.id}'\n", encoding="utf-8")
        seen = {}

        def fail(**options):
            seen["changed"] = self.library() != installed
            raise InstallerError("host failed")

        with mock.patch.object(filament_library, "load_package", return_value=later), \
                mock.patch.object(runner, "maybe_apply_system_optimizations", side_effect=fail):
            with self.assertRaises(InstallerError):
                self.install()
        self.assertEqual(seen, {"changed": True})
        self.assertEqual(self.library(), installed)

    def library(self) -> tuple:
        connection = sqlite3.connect(str(filament_library.database_path(self.data)))
        try:
            return tuple(connection.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
                         for table in ("shipped", "operator", "meta"))
        finally:
            connection.close()

    def test_a_damaged_library_stops_the_install_with_what_to_do_and_changes_nothing(self):
        database = filament_library.database_path(self.data)
        database.parent.mkdir(parents=True)
        database.write_bytes(b"SQLite format 3\x00" + b"\xff" * 4080)
        before = (snapshot_tree(self.data), snapshot_tree(self.system))
        with self.assertRaises(filament_library.DamagedLibrary) as raised:
            self.install()
        self.assertRegex(raised.exception.message,
                         rf"\AValve Oil's filament library at {re.escape(str(database))} can't be read \([^)]+\)\. "
                         r"Restore it from a backup \(see docs/troubleshooting\.md#restore-a-backup\), or rename the "
                         r"file to start an empty library, then run the install again\.\Z")
        self.assertEqual((snapshot_tree(self.data), snapshot_tree(self.system)), before)
        # Every way in says the same: the import itself, the dry run, and the firmware update's import.
        for run in (lambda: filament_library.prepare(
                        printer_data_root=self.data, config_root=self.data / "config",
                        installer_root=REPO_ROOT / "installer", environ=self.env,
                        printer=MANIFEST.printer_for_firmware(self.FIRMWARE), firmware=self.FIRMWARE, backup=None),
                    lambda: filament_library.backup_members(self.data, self.env)):
            with self.assertRaises(filament_library.DamagedLibrary) as again:
                run()
            self.assertEqual(again.exception.message, raised.exception.message)
        self.assertEqual(filament_library.dry_run_line(self.data), f"  - would stop. {raised.exception.message}")
        self.assertEqual((snapshot_tree(self.data), snapshot_tree(self.system)), before)
        # Uninstall doesn't stop for it, and keeps the file as it is in its backup.
        self.assertEqual(filament_library.backup_members(self.data, self.env, keep_damaged=True)[0],
                         ("valve_oil/filaments.db", database.read_bytes()))

    def test_uninstall_leaves_the_slots_filaments_in_qidis_file_and_the_library_in_place(self):
        self.install()
        compatibility = load_supported_upgrade_sources(REPO_ROOT / "installer/supported_upgrade_sources.yaml")
        output = io.StringIO()
        run_uninstall(self.paths, MANIFEST, compatibility, PlainReporter(output),
                      input_stream=io.StringIO("yes\nyes\nno\n"), urlopen=moonraker_urlopen(), environ=self.env,
                      run=self.host_run)
        self.assertIn("Added to QIDI's filament-0.4.json the library filaments your slots use: Tuba PLA.", output.getvalue())
        qidi = filament_database("plus5")(file_path=str(self.qidi / "filament-0.4.json"))
        self.assertEqual(qidi.get_max_temp_by_single_id(self.own_id), 230)
        self.assertTrue(filament_library.database_path(self.data).is_file())
        self.assertEqual(json.loads(self.meta()["exported"]), [self.own_id])

        self.install()
        self.assertEqual(read(self.qidi / "filament-0.4.json"), read(stock_file(self.FIRMWARE, "0.4")))
        self.assertNotIn("exported", self.meta())

    def test_spools_stay_as_they_are_whatever_the_installer_does(self):
        """qidi-box-heat-and-spools: installs, failed ones, and uninstall leave spools.db alone, and no backup has it."""
        spools = self.data / "valve_oil/spools.db"
        moonraker_conf = self.data / "config/moonraker.conf"
        component = self.system / moonraker_fixes.SPOOL_LIBRARY_FILE.lstrip("/")
        without_spoolman = moonraker_conf.read_bytes()
        self.assertNotIn(b"[spoolman]", without_spoolman)
        self.install()
        self.assertEqual(component.read_bytes(), moonraker_fixes.SPOOL_LIBRARY_PAYLOAD.read_bytes())
        # The service writes it. What the installer does with it can't depend on what it holds.
        kept = b"SQLite format 3\x00" + b"the operator's spools" * 200
        spools.write_bytes(kept)
        spools.chmod(0o600)
        found = spools.stat()

        def unchanged():
            now = spools.stat()
            self.assertEqual((spools.read_bytes(), now.st_ino, now.st_mtime_ns, now.st_mode),
                             (kept, found.st_ino, found.st_mtime_ns, found.st_mode))
            self.assertEqual([path.name for path in spools.parent.glob("spools.db*")], ["spools.db"])

        def left_out(backup_zip):
            with zipfile.ZipFile(backup_zip) as backup:
                self.assertIn("valve_oil/filaments.db", backup.namelist())
                self.assertFalse([name for name in backup.namelist() if "spools" in name])

        def update(run=self.host_run):
            return run_install(
                self.paths, MANIFEST, PlainReporter(io.StringIO()), input_stream=io.StringIO("yes\nno\n"),
                urlopen=moonraker_urlopen(saved_variables_path=self.paths.config_root / "saved_variables.cfg"),
                environ=self.env, run=run)

        def moonraker_restart_fails(command, **kwargs):
            if list(command)[-3:] == ["systemctl", "restart", "moonraker.service"] and not failed:
                failed.append(component.read_bytes())
                return CompletedProcess(command, 1, stdout="", stderr="restart failed")
            return self.host_run(command, **kwargs)

        # The component is there with a Spoolman server too, and finds the choice when Moonraker starts.
        current = moonraker_fixes.spool_library_source()
        for release, conf in enumerate((without_spoolman,
                                        without_spoolman + b"\n[spoolman]\nserver: http://192.0.2.1:7912\n")):
            with self.subTest("update", spoolman=conf != without_spoolman):
                moonraker_conf.write_bytes(conf)
                later = current + f"# release {release}\n"
                with mock.patch.object(moonraker_fixes, "spool_library_source", return_value=later):
                    failed = []
                    before = component.read_bytes()
                    with self.assertRaises(InstallerError):
                        update(moonraker_restart_fails)
                    self.assertEqual(failed, [later.encode()])
                    self.assertEqual(component.read_bytes(), before)
                    unchanged()
                    left_out(update().backup_zip_path)
                self.assertEqual(component.read_bytes(), later.encode())
                self.assertEqual(moonraker_conf.read_bytes(), conf)
                unchanged()
        with self.subTest("uninstall"):
            compatibility = load_supported_upgrade_sources(REPO_ROOT / "installer/supported_upgrade_sources.yaml")
            result = run_uninstall(self.paths, MANIFEST, compatibility, PlainReporter(io.StringIO()),
                                   input_stream=io.StringIO("yes\nyes\nno\n"), urlopen=moonraker_urlopen(),
                                   environ=self.env, run=self.host_run)
            self.assertFalse(component.exists())
            left_out(result.backup_zip_path)
            unchanged()


class BackupMemberTests(unittest.TestCase):

    def test_backup_members_never_land_in_the_restored_config(self):
        printer = Printer("01.01.02.02")
        members = filament_library.backup_members(printer.data, printer.env)
        self.assertEqual([name for name, _ in members],
                         [f"valve_oil/qidi_filament_config/filament-{nozzle}.json" for nozzle in filament_library.NOZZLES])
        self.assertTrue(all(not name.startswith(("config/", "external/")) for name, _ in members))


if __name__ == "__main__":
    unittest.main()
