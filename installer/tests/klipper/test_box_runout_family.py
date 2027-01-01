"""vo_box_runout_continue's material families: every filament type in QIDI's filament lists and Valve Oil's
filament library has the family a runout continues within, so a new type fails here until it's given one. And what the
print queue and the spare slots take from it for every slot, with one read of QIDI's Box status, which takes milliseconds
of Klipper's main loop a Box."""
from __future__ import annotations

import json
import re
import types
import unittest
from pathlib import Path

from installer.tests.klipper import test_box_spare_slots
from installer.tests.klipper_fakes import CommandError, Reactor, load_extra

runout = load_extra("box_runout_continue")
print_queue = load_extra("print_queue")
spare_slots = test_box_spare_slots.load_modules(test_box_spare_slots.Ffi())[1]

REPO_ROOT = Path(__file__).resolve().parents[3]
FAMILIES = {
    "PLA": ("PLA", "PLA-CF", "PLA-S", "PLA-AERO", "PLA+"),
    "PETG": ("PETG", "PETG-CF", "PETG-GF", "PET-CF", "PET-GF", "PET"),
    "PA": ("PA", "PA-CF", "PA-S", "PA6-CF", "PA6-GF", "PA12-CF", "PAHT", "PAHT-CF", "PAHT-GF", "PAHT-S", "UltraPA",
           "UltraPA-CF25"),
    "ABS": ("ABS", "ABS-GF", "ABS-S"),
    "ASA": ("ASA", "ASA-AERO", "ASA-CF"),
    "TPU": ("TPU", "TPU-GF", "TPU-AERO", "TPU-AERO 64D"),
    "PC": ("PC", "PC-CF", "PC-GF"),
    "PC-FR": ("PC-FR",),
    "PC-ABS-FR": ("PC-ABS-FR",),
    "PPS": ("PPS-CF", "PPS-GF"),
    "PPA": ("PPA-CF",),
    "TPEE": ("TPEE",),
    "PEBA": ("PEBA",),
    "PVA": ("PVA",),
}


def listed_types():
    types = set()
    for path in REPO_ROOT.glob("installer/stock/*/firmwares/*/config/officiall_filas_list.cfg"):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            match = re.match(r"^type\s*=\s*(.*)$", line.strip())
            if match and match.group(1).strip():
                types.add(match.group(1).strip())
    for path in (*REPO_ROOT.glob("installer/stock/*/firmwares/*/filament_config/filament-*.json"),
                 REPO_ROOT / "installer/filaments/library.json"):
        listed = json.loads(path.read_text(encoding="utf-8"))
        entries = [item["entry"] for item in listed["filaments"]] if "filaments" in listed else listed.values()
        types.update(entry["type"] for entry in entries if entry.get("type"))
    return types


class FamilyTest(unittest.TestCase):
    def test_every_type_qidi_and_valve_oil_list_has_its_family(self):
        expected = {kind.upper(): name for name, kinds in FAMILIES.items() for kind in kinds}
        types = listed_types()
        self.assertGreater(len(types), 20)
        for kind in sorted(types):
            with self.subTest(kind):
                self.assertIn(kind.upper(), expected, "a type with no family here: give it one in FAMILIES")
                self.assertEqual(runout.family(kind), expected[kind.upper()])
        for kind, name in expected.items():
            with self.subTest(kind):
                self.assertEqual(runout.family(kind), name)

    def test_a_missing_type_has_no_family(self):
        for kind in ("", None, "  "):
            self.assertEqual(runout.family(kind), "")

    def test_names_and_spacing_dont_matter(self):
        self.assertEqual(runout.family(" pla-cf "), "PLA")
        self.assertEqual(runout.family("PA12-CF"), "PA")
        self.assertEqual(runout.family("ultrapa-cf25"), "PA")


class Status:
    def __init__(self, status):
        self.status, self.reads = status, 0

    def get_status(self, eventtime=None):
        self.reads += 1
        return self.status


class BoxStatus:
    """Klipper's Box status, which has each slot's filament."""

    def __init__(self, spools):
        self.slot_spools, self.reads = spools, 0

    def spools(self, eventtime=None):
        self.reads += 1
        return self.slot_spools


class Printer:
    """An idle printer whose Boxes hold `filaments`, a (type, name, vendor, color) for each slot, with every inlet
    filled, and with a print queued for each slot in `queued`."""
    command_error = CommandError

    def __init__(self, filaments, queued=(), **variables):
        self.reactor = Reactor()
        self.variables = dict(variables, box_count=len(filaments) // 4, enable_box=1)
        for slot, (kind, name, vendor, color) in enumerate(filaments):
            self.variables.update({f"filament_slot{slot}": name, f"vendor_slot{slot}": vendor,
                                   f"color_slot{slot}": color})
        self.box = BoxStatus({slot: {"filament_type": kind, "filament_str": name, "vendor_str": vendor, "color_rgb_str": color}
                              for slot, (kind, name, vendor, color) in enumerate(filaments)})
        self.objects = {
            "save_variables": types.SimpleNamespace(allVariables=self.variables),
            "multi_color_controller": self.box,
            "webhooks": types.SimpleNamespace(register_endpoint=lambda *args: None),
            "gcode": types.SimpleNamespace(register_command=lambda *args, **kwargs: None)}
        for slot in range(len(filaments)):
            self.objects[f"box_stepper slot{slot}"] = Status({"runout_button": 0})
        self.runout = self.objects["vo_box_runout_continue"] = runout.BoxRunoutContinue(self)
        self.runout.save_vars = self.objects["save_variables"]
        self.queue = self.objects["vo_print_queue"] = print_queue.PrintQueue(self)
        self.queue._stamp = lambda filename: (1, 1)
        self.queue.entries = [self.queue.entry("a.gcode", {0: slot}, None, None) for slot in queued]
        self.box.reads = 0

    def get_printer(self):
        return self

    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def register_event_handler(self, event, handler):
        pass


def chain(filaments, start, mode, queued, orders):
    """The slots a print on `start` goes on to: a saved order's, else the setting's, those with the same filament
    first and among them those no queued print uses."""
    found, ran, order = [], start, None
    while True:
        kind, name, vendor, color = filaments[ran]
        order = orders.get(str(ran)) if order is None else order
        if order is None and mode == "pause":
            return found
        left = [n for n in (range(len(filaments)) if order is None else order)
                if n not in (start, *found) and filaments[n][0] == kind
                and (order is not None or mode == "type" or filaments[n][3] == color)]
        if order is None:
            left.sort(key=lambda n: (filaments[n][1:] != (name, vendor, color), n in queued))
        if not left:
            return found
        ran = left[0]
        found.append(ran)
        order = order and order[order.index(ran) + 1:]


class BoxStatusTest(unittest.TestCase):
    BLACK, RED = "#101010", "#C01020"
    FOUR = [("PLA", "PLA Basic", "QIDI", BLACK), ("PLA", "PLA Matte", "QIDI", BLACK),
            ("PLA", "PLA Basic", "QIDI", RED), ("PLA", "PLA Basic", "QIDI", BLACK)]
    BOXES = {
        1: FOUR,
        4: FOUR + [("PETG", "PETG Basic", "QIDI", BLACK)] * 3 + [("PLA", "PLA Basic", "QIDI", RED)] + FOUR[::-1] + FOUR}

    def test_every_slots_followers_come_from_one_look_at_the_boxes(self):
        reads = {}
        for boxes, filaments in self.BOXES.items():
            for mode in ("pause", "type", "type_color"):
                for queued in ((), (0,), (3, len(filaments) - 1)):
                    for orders in ({}, {"0": [3, 1], "2": [1]}):
                        with self.subTest(boxes=boxes, mode=mode, queued=queued, orders=orders):
                            printer = Printer(filaments, queued, vo_box_runout=mode, vo_box_backups=orders)
                            status = printer.queue.get_status(1.)
                            self.assertEqual(status["takes_over"], {
                                str(slot): chain(filaments, slot, mode, queued, orders)
                                for slot in range(len(filaments))})
                            reads.setdefault(boxes, set()).add(printer.box.reads)
        self.assertEqual(reads[1], reads[4])
        self.assertLessEqual(max(reads[4]), 2)

    def test_the_spare_slots_and_a_new_entry_read_the_boxes_once(self):
        for boxes, filaments in self.BOXES.items():
            with self.subTest(boxes=boxes):
                printer = Printer(filaments)
                slots = range(len(filaments))
                spare = types.SimpleNamespace(printer=printer, slots=slots, _variables=lambda: printer.variables)
                found = spare_slots.BoxSpareSlots._filaments(spare, 1.)
                self.assertEqual(printer.box.reads, 1)
                self.assertEqual(found, {slot: printer.runout.filament(slot, 1.) for slot in slots})
                printer.box.reads = 0
                entry = printer.queue.entry("a.gcode", dict(enumerate(slots)), None, None)
                self.assertEqual(printer.box.reads, 1)
                self.assertEqual({tool: held["filament"] for tool, held in entry["tools"].items()}, found)


if __name__ == "__main__":
    unittest.main()
