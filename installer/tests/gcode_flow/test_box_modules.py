"""Valve Oil's box_config, box_extras, and box_autofeed with its Box flows, against what QIDI's compiled box_stepper.so,
box_extras.so, and box_autofeed.so did on the same simulated hardware (box_modules_recording.json), on every printer.

Every difference in how a Box is set up, what its lights show, and how a run ends is listed here with its reason, and
any other fails. So does a listed one that is gone."""
from __future__ import annotations

import json
import re
import unittest

from installer.tests.gcode_flow import box_modules_runs as runs
from installer.tests.gcode_flow import checks
from installer.tests.gcode_flow.qidi_modules import FIRMWARE
from installer.tests.gcode_flow.test_box_modules_recording import ALL, RECORDING

PRINTERS = tuple(FIRMWARE)
# QIDI's Box code on the Q2 has no Box feed. It gears the loaded slot to the extruder for as long as it is loaded, with
# its motor on while the extruder turns. Valve Oil feeds the slot from its Box on every printer.
Q2_FEEDS_GEARED = ("feeds", "motors on", "geared")
# A tip this close is the same place, mm. Valve Oil's moves end elsewhere within a stop's distance, and the Q2's own
# load feeds the nozzle less.
SAME_PLACE = 6.
GRABBED = "An insert with tag reads on insertion off grabs the slot's filament and stays there. QIDI's ran it to the hub."
NOZZLE_OFF = ("Valve Oil turns the nozzle off when it can't tell whose filament is in the way. QIDI's left it hot with "
              "no print running.")
MOTOR_OFF = "QIDI's left the slot's motor on, and where it was geared to the extruder, geared."
STILL_PRINTS = ("The Q2's stock firmware doesn't watch the buffer. Valve Oil pauses for a slot its Box can't feed on "
                "every printer.")
FEEDS_AGAIN = "Valve Oil's feed stays ready for the next push of a print that paused. QIDI's went off."
EMPTY_RESUMES = "On the Q2 QIDI's paused with no print, which left every later command waiting for a resume."
# How each run ends other than with QIDI's: {run: {what: ({printer: Valve Oil's}, why)}}, with None for every printer.
ENDS = {
    "insert": {"tips": ({None: {"slot1": 70}}, GRABBED)},
    "insert that never reaches the hub": {"tips": ({None: {"slot1": 70}}, GRABBED)},
    "the Box lost during an insert": {"tips": ({None: {"slot1": 70}}, GRABBED)},
    "load": {"tips": ({"q2": {"slot0": 2059, "slot1": 740}}, "The Q2 loads as far as the other printers.")},
    "load from an empty slot": {
        "heating": ({"q2": {"extruder": 240.}}, "The failed load waits for a retry, as on the other printers."),
        "paused": ({"q2": False}, EMPTY_RESUMES)},
    "load with another slot at the hub": {"heating": ({None: {}}, NOZZLE_OFF)},
    "unload caught at the toolhead": {"heating": ({None: {}}, NOZZLE_OFF)},
    "unload whose hub never clears": {"heating": ({None: {}}, NOZZLE_OFF)},
    "a home's trigger reply missing": {"motors on": ({None: []}, MOTOR_OFF)},
    "the Box lost during a load": {"motors on": ({None: []}, MOTOR_OFF), "geared": ({None: []}, MOTOR_OFF)},
    "print with the buffer asking": {
        "feeds": ({None: {"mcu_box1": 1}}, FEEDS_AGAIN),
        "heating": ({"q2": {"heater_bed": 60.}}, STILL_PRINTS), "paused": ({"q2": True}, STILL_PRINTS),
        "print": ({"q2": "paused"}, STILL_PRINTS), "tips": ({"q2": {"slot0": 1951, "slot1": 740}}, STILL_PRINTS)},
    "print whose buffer asks on and on": {
        "heating": ({"q2": {"heater_bed": 60.}}, STILL_PRINTS), "paused": ({"q2": True}, STILL_PRINTS),
        "print": ({"q2": "paused"}, STILL_PRINTS), "tips": ({"q2": {"slot0": 1951, "slot1": 740}}, STILL_PRINTS)},
    "tool change": {"tips": ({"q2": {"slot0": 738, "slot1": 1970}}, "The Q2 loads as far as the other printers.")},
}
# What box_extras' status no longer has, which multi_color_controller's has for every client.
STATUS_GONE = ("buffer", "last_load_slot", "loaded_slot", "auto_refill")
BOX_GONE = re.compile(
    r"aht20_\w+|box_target_temp|hall_pulses|(box|filament)_inserted_\d|limit_\w+_change_count|is_online|dry_state|end_time"
    r"|test_date|slots|filament_info\[\d\]\.(info_from_rfid|read_rfid_state|filament_per|box_min_temp)")


def same(what, theirs, ours):
    if what != "tips":
        return theirs == ours
    return theirs.keys() == ours.keys() and all(abs(theirs[slot] - ours[slot]) <= SAME_PLACE for slot in ours)


def without_oids(lines):
    return [re.sub(r" oid=\d+", "", line) for line in lines]


class BoxModulesTests(checks.FlowTestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        recorded = json.loads(RECORDING.read_text(encoding="utf-8"))
        cls.qidis = {printer_id: runs.whole(recorded.get(printer_id, {}), {} if printer_id == ALL else recorded[ALL])
                     for printer_id in PRINTERS}

    def test_every_box_is_set_up_as_qidis_set_it_up(self):
        for printer_id in PRINTERS:
            for boxes in (1, 2, 3, 4):
                with self.subTest(printer=printer_id, boxes=boxes):
                    watch = runs.started(printer_id, boxes=boxes, installed=True)
                    ours = json.loads(json.dumps(runs.boot(watch)))
                    run = "Klipper's start with %d Box%s" % (boxes, "es" * (boxes > 1))
                    theirs = self.qidis[printer_id][run]
                    for what in ("pins", "steppers_on"):
                        self.assertEqual(ours[what], theirs[what])
                    # The Q2's has no feed with QIDI's. QIDI's listens for a reply its firmware names MCB_ERR.
                    feeds = self.qidis[ALL if printer_id == "q2" else printer_id][run]
                    for box in ours["config"]:
                        self.assertEqual(without_oids(ours["config"][box]), without_oids(feeds["config"][box]))
                        self.assertEqual(without_oids(ours["responses"][box]), sorted(
                            line.replace("MCB_ERROR", "MCB_ERR") for line in without_oids(feeds["responses"][box])))
                    # Nothing but the stop of a feed a Klipper that ended left running.
                    self.assertEqual({name for _, _, name, _ in ours["sent"]}, {"set_limit_a", "mcb_auto_abort"})

    def test_every_status_field_is_qidis_or_in_the_box_status(self):
        """Valve Oil's box_extras also has the hub's sensor, which Valve Oil UI and Fluidd look for there first."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                watch = runs.started(printer_id, installed=True, inlets=frozenset({"slot1"}))
                stock = runs.started(printer_id, inlets=frozenset({"slot1"}))
                for printer in (watch.printer, stock.printer):
                    printer.vendor.hub_slot = "slot1"
                    printer.reactor.advance(printer.reactor.monotonic() + 1.)
                ours, theirs = runs.statuses(watch.printer), runs.statuses(stock.printer)
                extras = theirs.pop("box_extras")
                for name in STATUS_GONE:
                    self.assertIn(name, extras)
                    del extras[name]
                own = ours.pop("box_extras")
                self.assertEqual(own.pop("b_endstop_state"), 0)
                self.assertEqual(own.keys(), extras.keys())
                # One Box is connected, and both list four.
                for number, (mine, box) in enumerate(zip(own.pop("boxes"), extras.pop("boxes"))):
                    for path, value in runs.differences(box, mine).items():
                        self.assertIsNone(value, path)
                        self.assertRegex(path, "^(%s)$" % BOX_GONE.pattern, number)
                self.assertEqual(own, extras)
                theirs = {name: {key: value for key, value in status.items() if key in ("runout_button", "rfid_state")}
                          for name, status in theirs.items() if name.startswith("box_stepper")}
                self.assertEqual({name: status for name, status in ours.items() if name.startswith("box_stepper")}, theirs)

    def test_the_lights_show_each_saved_state_as_qidis_did(self):
        def shown(printer_id, installed):
            watch = runs.started(printer_id, installed=installed)
            printer, seen = watch.printer, {}
            for state in (1, 0, 2, 3, -1, -2, -3, 4, 16, -4):
                printer.command("SAVE_VARIABLE VARIABLE=slot1 VALUE=%d" % state)
                # Both show a change within a second.
                printer.reactor.advance(printer.reactor.monotonic() + 1.1)
                held = {pin: [value for _, name, value in watch.changes if name == pin][-1:] for pin in watch.pins}
                start = len(watch.changes)
                printer.reactor.advance(printer.reactor.monotonic() + 8.)
                changes = {}
                for at, pin, value in watch.changes[start:]:
                    changes.setdefault(pin, []).append((at, value))
                seen[state] = {
                    pin: {(value, round(later - at, 1)) for (at, value), (later, _) in zip(found, found[1:])}
                    for pin, found in changes.items()}
                seen[state].update({pin: value for pin, value in held.items() if pin not in changes})
            return {state: {pin: value for pin, value in pins.items() if pin in lights} for state, pins in seen.items()}
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                lights = self.slot_lights(printer_id)
                self.assertEqual(shown(printer_id, True), shown(printer_id, False))

    def slot_lights(self, printer_id):
        """The pins of 1B's two lights, which the last run changed."""
        printer = runs.started(printer_id).printer
        section = printer.config.getsection("box_config box0")
        return {"mcu_box1:" + section.get(name + "_1").split(":")[-1].strip("!") for name in ("white_pin", "red_pin")}

    def test_every_run_ends_as_with_qidis_or_as_listed(self):
        self.expect_errors("Lost communication with MCU", "Klipper logs the print that stopped with the Box's link")
        for printer_id in PRINTERS:
            for run in runs.RUNS:
                with self.subTest(printer=printer_id, run=run):
                    self.compare_ends(printer_id, run, runs.record(printer_id, run, installed=True)["ends"])
            with self.subTest(printer=printer_id, run="Klipper restarts during a load"):
                facts = runs.restarted(printer_id, installed=True)
                theirs = self.qidis[printer_id]["Klipper restarts during a load"]
                # Nothing is on once Klipper has started again, and the next load works, with either.
                for what in ("motors on", "geared", "heating"):
                    self.assertFalse(facts["ends"][what])
                self.compare(printer_id, ENDS["load"], theirs["load"]["ends"], facts["load"]["ends"])
                self.assertEqual((facts["load"]["raises"], theirs["load"]["raises"]), (None, None))

    def compare_ends(self, printer_id, run, ours):
        self.compare(printer_id, ENDS.get(run, {}), self.qidis[printer_id][run]["ends"], ours)

    def compare(self, printer_id, listed, theirs, ours):
        ours = json.loads(json.dumps(ours))
        for what, value in ours.items():
            expected, _why = listed.get(what, ({}, None))
            if printer_id in expected or None in expected:
                self.assertFalse(same(what, theirs[what], value), "%s is as with QIDI's, though it's listed" % what)
                self.assertTrue(same(what, expected.get(printer_id, expected.get(None)), value), (what, value))
            elif printer_id == "q2" and what in Q2_FEEDS_GEARED:
                # No motor stays on and nothing stays geared.
                self.assertIn(value, ([], {"mcu_box1": 0}, {"mcu_box1": 1}), what)
            else:
                self.assertTrue(same(what, theirs[what], value), (what, theirs[what], value))


if __name__ == "__main__":
    unittest.main()
