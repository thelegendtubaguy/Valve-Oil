"""Valve Oil's shipped filament library in installer/filaments/, as scripts/generate_filament_catalog.py writes it.

Saved Box slots, the external spool, and spool tags carry filament IDs, so an ID that moved to another vendor or type
would change what an operator's slots hold. Migration tells an operator's edits from values QIDI or Valve Oil shipped
by known.json, so a value missing there would import a shipped filament as the operator's edit.
"""
from __future__ import annotations

import hashlib
import json
import unittest
from pathlib import Path

from scripts import generate_filament_catalog as generator

REPO_ROOT = Path(__file__).resolve().parents[3]
FILAMENTS = REPO_ROOT / "installer/filaments"
# design.md, "Contract": QIDI's entry with all its fields.
FIELDS = {"filament_id", "filament_vendor", "type", "nozzle_temperature", "box_temperature_range_low",
          "box_temperature_range_high", "chamber_temperatures", "filament_dev_chamber_drying_bed_temperature",
          "filament_dev_chamber_drying_time", "filament_is_support"}
PREFIXES = ("filament_dev_ams_drying_", "filament_dev_drying_")


def read(name: str):
    return json.loads((FILAMENTS / name).read_text(encoding="utf-8"))


class ShippedLibraryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.library = read("library.json")
        cls.ids = read("ids.json")
        cls.known = read("known.json")
        cls.lists = generator.target_lists()
        cls.newest = generator.newest_list(cls.lists)
        cls.catalog = generator.read_catalog()

    def test_library_is_qidis_newest_list_then_the_catalogs_own_filaments(self):
        self.assertEqual(set(self.library), {"schema", "qidi_list", "filaments"})
        self.assertEqual(self.library["schema"], 1)
        self.assertEqual(self.library["qidi_list"], hashlib.sha256(self.newest["path"].read_bytes()).hexdigest())
        # Max 4 01.01.07.02, Plus 5 01.01.02.02, and Q2 01.01.03.04 share the newest list.
        newest = self.newest["path"].read_bytes()
        sharing = [item["printer"] for item in self.lists if item["path"].read_bytes() == newest]
        self.assertGreaterEqual(len(sharing), 3, sharing)

        filaments = self.library["filaments"]
        for filament in filaments:
            with self.subTest(filament.get("name")):
                self.assertEqual(set(filament), {"id", "name", "entry"})
                self.assertEqual(filament["entry"]["filament_id"], filament["id"])
                self.assertLessEqual(FIELDS, set(filament["entry"]))
                for prefix in PREFIXES:
                    self.assertTrue(any(key.startswith(prefix) for key in filament["entry"]), prefix)
        self.assertEqual(len({f["id"] for f in filaments}), len(filaments))
        self.assertEqual(len({f["name"] for f in filaments}), len(filaments))

        qidi = self.newest["entries"]
        self.assertEqual([(f["name"], f["entry"]) for f in filaments[:len(qidi)]],
                         [(name, generator.with_bed_drying(entry)) for name, entry in qidi.items()])
        qidi_ids = {entry["filament_id"] for entry in qidi.values()}
        own = [(name, generator.with_bed_drying(item["entry"])) for name, item in self.catalog["filaments"].items()
               if "0.4" in item["nozzles"] and name not in qidi and item["entry"]["filament_id"] not in qidi_ids]
        self.assertEqual([(f["name"], f["entry"]) for f in filaments[len(qidi):]], own)
        self.assertGreater(len(own), 100)

    def test_bed_drying_is_valve_oils_temperature_for_the_type(self):
        # QIDI gives PLA 70 °C, which softens a PLA spool on the bed.
        expected = {"PLA": "50", "PVA": "50", "TPU": "50", "PEBA": "50", "PETG": "65", "ABS": "80", "ASA": "80",
                    "PA": "90", "PC": "90"}
        for filament in self.library["filaments"]:
            entry = filament["entry"]
            with self.subTest(filament["name"]):
                temperatures = set(entry["filament_dev_chamber_drying_bed_temperature"])
                self.assertEqual(len(temperatures), 1)
                if entry["type"] in expected:
                    self.assertEqual(temperatures, {expected[entry["type"]]})

    def test_every_type_has_a_generic_for_a_brand_the_library_lacks(self):
        types = {}
        for filament in self.library["filaments"]:
            types.setdefault(filament["entry"]["type"], set()).add(filament["entry"]["filament_vendor"])
        self.assertEqual({kind for kind, vendors in types.items() if "Generic" not in vendors}, generator.QIDI_ONLY)
        for kind in generator.QIDI_ONLY:
            self.assertEqual(types[kind], {"QIDI"})

    def test_a_generic_heats_within_what_the_brands_of_its_type_take(self):
        """Loading heats to the maximum, so a Generic goes no hotter than a listed filament of its type, and a support
        stays one."""
        entries = [filament["entry"] for filament in self.library["filaments"]]
        for name, item in self.catalog["filaments"].items():
            if name not in generator.GENERICS:
                continue
            entry = item["entry"]
            others = [e for e in entries if e["type"] == entry["type"] and e["filament_vendor"] != "Generic"]
            with self.subTest(name):
                # The only listed PAHT, Elegoo's, has PLA's range, too cold for a nylon.
                hottest = 290 if entry["type"] == "PAHT" else max(e["nozzle_temperature"][1] for e in others)
                self.assertLessEqual(entry["nozzle_temperature"][1], hottest)
                self.assertEqual({e["filament_is_support"] for e in others}, {entry["filament_is_support"]})
                self.assertEqual({tuple(e["box_temperature_range_high"]) for e in others},
                                 {tuple(entry["box_temperature_range_high"])})

    def test_a_type_without_a_bed_drying_temperature_fails_generation(self):
        with self.assertRaisesRegex(ValueError, "BED_DRYING"):
            generator.with_bed_drying({"type": "HIPS", "filament_dev_chamber_drying_bed_temperature": ["70"]})

    def test_every_library_id_is_registered_with_its_vendor_and_type(self):
        for filament in self.library["filaments"]:
            with self.subTest(filament["id"]):
                self.assertEqual(self.ids[filament["id"]], {"vendor": filament["entry"]["filament_vendor"],
                                                            "type": filament["entry"]["type"]})
        for entries in generator.stock_lists():
            for entry in entries.values():
                self.assertEqual(self.ids[entry["filament_id"]],
                                 {"vendor": entry["filament_vendor"], "type": entry["type"]})

    def test_a_registered_id_never_changes_vendor_or_type(self):
        registry = {"QFX00": {"vendor": "Anycubic", "type": "PLA"}}
        same = {"filament_id": "QFX00", "filament_vendor": "Anycubic", "type": "PLA"}
        self.assertEqual(generator.update_registry(registry, [same]), registry)
        for changed in ({**same, "filament_vendor": "Elegoo"}, {**same, "type": "PETG"}):
            with self.subTest(changed), self.assertRaises(ValueError):
                generator.update_registry(registry, [changed])
        # The committed registry already holds every shipped ID as it is now.
        shipped = [f["entry"] for f in self.library["filaments"]]
        shipped += [entry for entries in generator.stock_lists() for entry in entries.values()]
        shipped += [item["entry"] for item in self.catalog["filaments"].values()]
        self.assertEqual(generator.update_registry(self.ids, shipped), self.ids)

    def test_known_values_cover_the_library_both_qidi_lists_and_the_catalog(self):
        for filament_id, hashes in self.known.items():
            self.assertEqual(hashes, sorted(set(hashes)), filament_id)
        for filament in self.library["filaments"]:
            self.assertIn(generator.filament_hash(filament["name"], filament["entry"]), self.known[filament["id"]])
        # QIDI's two list versions, each in all four nozzle sizes: 0.2, 0.6, and 0.8 mm differ from 0.4 mm in places.
        lists = generator.stock_lists()
        versions = {json.dumps(entries, sort_keys=True) for entries in lists}
        self.assertGreaterEqual(len(versions), 8)
        for entries in lists:
            for name, entry in entries.items():
                self.assertIn(generator.filament_hash(name, entry), self.known[entry["filament_id"]], name)
        for name, item in self.catalog["filaments"].items():
            self.assertIn(generator.filament_hash(name, item["entry"]), self.known[item["entry"]["filament_id"]], name)
        self.assertEqual(set(self.known), set(self.ids))


if __name__ == "__main__":
    unittest.main()
