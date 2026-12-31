"""Temperature presets shared between paired printers (openspec/changes/archive/2026-12-27-pair-printers): vo-services peers reads and
writes the list both UIs and Fluidd keep in Moonraker's database, and gives its changes to the other printers."""
from __future__ import annotations

import copy
import json
import time
import unittest
import urllib.parse

from installer.tests.interface.harness import for_each_implementation
from installer.tests.interface.peers_printer import DATA, PeerPrinter, until
from installer.tests.interface.test_peers import MAX4, MODELS, PLUS5, SMART5, PeersCase

LIST = ("fluidd", "uiSettings.dashboard.tempPresets")
MARK = ("valve_oil_ui", "paired_presets")
PLA, ABS, TPU = (f"{number:08}-0000-4000-8000-000000000000" for number in range(3, 6))


def preset(name: str, identity: str | int | None = None, gcode: str = "", **targets: int) -> dict:
    """A preset as Fluidd saves it, without its ID when none is given."""
    value = {"name": name, "values": {heater: {"value": target, "type": "heater", "active": True}
                                      for heater, target in targets.items()}, "gcode": gcode}
    return value if identity is None else {"id": identity, **value}


class PresetsPrinter(PeerPrinter):
    """A printer whose Moonraker keeps presets."""

    def __init__(self, *args, **options) -> None:
        self.klipper, self.away = "ready", False
        self.commands = {"M106": {}, "M141": {}}
        self.heaters = {"extruder": {"min_temp": 0, "max_temp": 375}, "heater_bed": {"min_temp": 0, "max_temp": 125},
                        "gcode_macro _vo_printer": {"variable_advertised_nozzle_max_temp": "370"}}
        super().__init__(*args, **options)

    def _answer_7125(self, handler, body: bytes) -> None:
        url = urllib.parse.urlsplit(handler.path)
        if self.away:
            handler.close_connection = True
        elif url.path == "/server/database/item" and handler.command == "POST":
            given = json.loads(body)
            self.settings[given["namespace"], given["key"]] = given["value"]
            self._json(handler, 200, {"result": given})
        elif url.path == "/printer/objects/query":
            status = {"webhooks": {"state": self.klipper}, "print_stats": {"state": self.print_state},
                      "idle_timeout": {"state": "Idle"}, "virtual_sdcard": {"progress": 0},
                      "display_status": {"progress": 0}, "gcode": {"commands": self.commands},
                      "configfile": {"settings": self.heaters}}
            self._json(handler, 200, {"result": {"status": status}})
        else:
            super()._answer_7125(handler, body)

    @property
    def presets(self) -> list[dict]:
        return self.settings.get(LIST, [])

    @presets.setter
    def presets(self, presets: list[dict]) -> None:
        self.settings[LIST] = copy.deepcopy(presets)

    @property
    def names(self) -> list[str]:
        return [preset["name"] for preset in self.presets]

    def look(self) -> None:
        """Have the service look at the presets now, rather than within the minute."""
        body = {"kind": "presets"}
        host = {"Host": f"127.0.0.1:{self.ports[7140]}"}
        assert self.request("POST", "/share/v1/news", body, host) == (200, {})


class SharedPresetsCase(PeersCase):
    def printer(self, address: str, *presets: dict, **options) -> PresetsPrinter:
        printer = PresetsPrinter(self.implementation, self.network, address, *MODELS[address], reaches=MODELS, **options)
        self.addCleanup(printer.close)
        printer.presets = list(presets)
        return printer.start()

    def paired(self, *presets: dict) -> tuple[PresetsPrinter, PresetsPrinter]:
        """Two paired printers that have the presets the first one had."""
        one, other = self.printer(MAX4, *presets), self.printer(PLUS5)
        self.pair(one, other)
        self.agree(one, other)
        return one, other

    def agree(self, *printers: PresetsPrinter) -> None:
        """Wait until each has the presets of the first."""
        def same() -> bool:
            lists = [sorted(printer.presets, key=lambda preset: str(preset["id"])) for printer in printers]
            return all(presets == lists[0] and all(isinstance(preset["id"], str) for preset in presets)
                       for presets in lists)
        until(same, "the same presets on each printer")

    def save(self, printer: PresetsPrinter, *presets: dict) -> None:
        """A page saves the whole list, as both UIs and Fluidd do."""
        printer.presets = list(presets)
        printer.look()

    def test_presets_from_either_ui_and_fluidd_are_shared_by_uuid(self) -> None:
        one, other = self.paired(preset("PLA", 1, extruder=220), preset("ABS", ABS, extruder=270, gcode="M106 S0"))
        [pla, abs_] = one.presets
        self.assertEqual(pla, preset("PLA", pla["id"], extruder=220))
        self.assertEqual(abs_, preset("ABS", ABS, extruder=270, gcode="M106 S0"))
        # Fluidd edits one, adds one with a number, and removes one. Nobody tells the service.
        one.presets = [preset("PLA", pla["id"], extruder=215), preset("PETG", 2, heater_bed=70)]
        until(lambda: other.names == ["PLA", "PETG"], "the changes")
        self.agree(one, other)
        # A page that still has the number doesn't make another preset of it.
        petg = one.presets[1]["id"]
        self.save(one, one.presets[0], preset("PETG", 2, heater_bed=75))
        until(lambda: other.presets[1] == preset("PETG", petg, heater_bed=75), "the edit")
        self.assertEqual(one.presets, other.presets)
        self.save(other, other.presets[1])
        until(lambda: one.names == ["PETG"], "the removal on the other printer")

    def test_one_that_doesnt_fit_is_passed_on_and_arrives_once_it_does(self) -> None:
        unfit = [preset("Hot", PLA, extruder=371), preset("Macro", ABS, gcode="MY_MACRO"), preset("Warm", TPU, chamber=60)]
        one = self.printer(MAX4)
        one.heaters |= {"extruder": {"min_temp": 0, "max_temp": 400}, "heater_generic chamber": {"min_temp": 0, "max_temp": 68},
                        "gcode_macro _vo_printer": {}}
        one.commands["MY_MACRO"] = {}
        one.presets = [*unfit, preset("PLA", extruder=370) | {"id": 4}]
        other = self.printer(PLUS5)
        self.pair(one, other)
        until(lambda: other.names == ["PLA"], "the one that fits")
        # The third printer gets them from the second one alone.
        third = self.printer(SMART5)
        third.heaters, third.commands = one.heaters, one.commands
        self.network.off.add(MAX4)
        self.pair(other, third)
        until(lambda: sorted(third.names) == ["Hot", "Macro", "PLA", "Warm"], "what the second one can't use")
        # A page there saves its own list, which deletes none of them, and one arrives once Klipper has the command.
        other.commands["MY_MACRO"] = {}
        self.save(other, preset("PLA", other.presets[0]["id"], extruder=365))
        until(lambda: sorted(other.names) == ["Macro", "PLA"], "the one that fits now")
        until(lambda: preset("PLA", other.presets[0]["id"], extruder=365) in third.presets, "the edit")
        self.assertEqual(len(third.presets), 4)

    def test_one_printer_of_three_that_doesnt_share_them_keeps_its_own(self) -> None:
        one, other, third = self.printer(MAX4), self.printer(PLUS5), self.printer(SMART5, preset("Own", 1, extruder=200))
        third.ui("PATCH", "share", {"presets": False})
        self.pair(one, other)
        self.pair(third, one)
        self.together(one, other, third)
        self.save(one, preset("PLA", 1, extruder=220))
        self.save(third, *third.presets, preset("ABS", 2, extruder=270))
        until(lambda: other.names == ["PLA"], "the preset on the one that shares them")
        time.sleep(3.5)  # More than a minute there.
        self.assertEqual((one.names, other.names, third.names), (["PLA"], ["PLA"], ["Own", "ABS"]))

    def test_changes_of_others_wait_for_the_print_klipper_and_moonraker(self) -> None:
        one, other = self.paired(preset("PLA", PLA, extruder=220))
        for value, (what, away, back) in enumerate((("print_state", "printing", "complete"),
                                                    ("print_state", "paused", "complete"),
                                                    ("klipper", "startup", "ready"), ("away", True, False))):
            with self.subTest(what=what, away=away):
                before = other.names
                setattr(other, what, away)
                self.save(one, preset(f"PLA {value}", PLA, extruder=220))
                time.sleep(0.5)
                other.restart()
                time.sleep(0.5)
                self.assertEqual(other.names, before)
                setattr(other, what, back)
                until(lambda: other.names == [f"PLA {value}"], "the change")

    def test_the_same_name_on_both_is_asked_about(self) -> None:
        one = self.printer(MAX4, preset("PLA", ABS, extruder=220))
        other = self.printer(PLUS5, preset("PLA", PLA, extruder=215))
        self.pair(one, other)
        until(lambda: one.state()["questions"] == {"presets": 1} == other.state()["questions"], "the question on both")
        self.assertEqual((len(one.presets), len(other.presets)), (1, 1))
        [question] = one.ui("GET", "questions/presets")[1]["questions"]
        self.assertEqual(question, {"id": question["id"], "mine": preset("PLA", ABS, extruder=220),
                                    "theirs": preset("PLA", PLA, extruder=215), "same": False,
                                    "printer": other.state()["id"]})
        # A page changes this printer's while the question is open.
        self.save(one, preset("PLA", ABS, extruder=225))
        answers = {"answers": [{"id": question["id"], "join": "mine"}]}
        status, answer = one.ui("POST", "questions/presets", answers)
        self.assertEqual((status, list(answer)), (409, ["message"]))
        self.assertEqual([entry["id"] for entry in one.presets + other.presets], [ABS, PLA])
        [question] = one.ui("GET", "questions/presets")[1]["questions"]
        self.assertEqual(question["mine"], preset("PLA", ABS, extruder=225))
        answers["answers"][0]["id"] = question["id"]
        status, answer = one.ui("POST", "questions/presets", answers)
        self.assertEqual((status, answer["questions"]), (200, []))
        until(lambda: other.presets == one.presets and other.state()["questions"].get("presets", 0) == 0, "the answer")
        self.assertEqual([entry["values"] for entry in one.presets], [preset("", extruder=225)["values"]])

    def test_a_page_from_before_a_change_arrived_doesnt_undo_it_everywhere(self) -> None:
        one, other = self.paired(preset("PLA", PLA, extruder=220), preset("ABS", ABS, extruder=270))
        page = copy.deepcopy(other.presets)
        self.save(one, *one.presets, preset("TPU", TPU, extruder=230))
        until(lambda: "TPU" in other.names, "the new one")
        self.save(one, preset("PLA", PLA, extruder=215), *one.presets[1:])
        self.agree(one, other)
        self.save(other, *page, preset("PETG", 7, extruder=250))
        until(lambda: sorted(one.names) == sorted(other.names) == ["ABS", "PETG", "PLA", "TPU"], "all of them on both")
        self.agree(one, other)
        self.assertIn(preset("PLA", PLA, extruder=215), one.presets)
        # An operator who removes one that arrived removes it.
        self.save(other, *(entry for entry in other.presets if entry["id"] != TPU))
        until(lambda: "TPU" not in one.names, "the removal")

    def test_a_database_put_back_or_emptied_deletes_nothing_on_the_others(self) -> None:
        one, other = self.paired(preset("PLA", PLA, extruder=220), preset("ABS", ABS, extruder=270))
        backup = copy.deepcopy(one.settings)
        self.save(one, preset("PLA", PLA, extruder=230), preset("TPU", TPU, extruder=230))
        until(lambda: other.names == ["PLA", "TPU"], "the changes")
        expected = copy.deepcopy(other.presets)
        for settings in (backup, {}, None):
            # Moonraker's database changes only in a restart, not between two writes of the service's.
            until(lambda: json.loads(one.read(f"{DATA}/valve_oil/presets-shared.json"))["own"]["mark"]
                  == one.settings.get(MARK), "the mark in the database")
            if settings is None:  # only Fluidd's settings are gone
                del one.settings[LIST]
            else:
                one.settings = copy.deepcopy(settings)
            one.look()
            until(lambda: sorted(one.names) == ["PLA", "TPU"], "what the others have")
            self.agree(one, other)
            self.assertEqual(other.presets, expected)

    def test_a_list_that_cant_be_read_is_left_alone(self) -> None:
        one, other = self.printer(MAX4, preset("PLA", PLA, extruder=220)), self.printer(PLUS5)
        other.settings[LIST] = {"not": "a list"}
        self.pair(one, other)
        other.look()
        time.sleep(1)
        self.assertEqual(other.settings[LIST], {"not": "a list"})
        self.assertEqual(one.names, ["PLA"])


for_each_implementation("peers", globals(), SharedPresetsCase)

if __name__ == "__main__":
    unittest.main()
