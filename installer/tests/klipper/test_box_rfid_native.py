"""Valve Oil's spool tag readers for a QIDI Box (klipper/klippy/extras/box_rfid.py, with vo_klippy.so), against what
QIDI's compiled box_rfid.so did on the same simulated Boxes (box_reader_runs.py).

box_rfid_recording.json is QIDI's module, recorded and checked by gcode_flow/test_box_rfid_recording.py. DIFFERENCES has
each way Valve Oil's module differs from it, with why. vo_box_rfid, which adds every maker's tags on the Valve Oil Box
firmware, is in test_box_rfid.py.

The tests with the library need a host build of it (scripts/check_vo_services.py)."""
from __future__ import annotations

import json
import os
import types
import unittest
from pathlib import Path

from installer.tests.klipper import box_reader, box_reader_runs as runs
from installer.tests.klipper.box_sensor import quiet

RECORDED = json.loads(Path(__file__).with_name("box_rfid_recording.json").read_text(encoding="utf-8"))
FIRMWARES = {"QIDI's Box firmware": False, "Valve Oil's Box firmware": True}
QIDIS, VALVE_OILS = FIRMWARES
LAST_LOOK = "Ours looks once more 30 s after the first look, where QIDI's read ends without one."
TWO_TAGS = ("QIDI's read ends without a word when the second look that finds a tag gives another block than the first. Ours "
            "goes on until two looks agree or its time is up.")
SILENT = ("QIDI's read lets the missing reply's error out of its timer, which shuts Klipper down, or waits for an unplugged "
          "Box for good. A failed tag read may not stop a print.")
# (facts, scenarios, the Box's firmwares, why)
DIFFERENCES = (
    (("looks", "last look"), ("no tag", "a tag that comes past for one look", "a reader that doesn't answer the Box",
                              "a reader stuck busy"), FIRMWARES, LAST_LOOK),
    (("last look",), ("the slot's read starts again", "the reader's other slot starts a read"), FIRMWARES, LAST_LOOK),
    (("looks", "last look"), ("a tag lost while it is read", "a tag with another key", "an NTAG"), (VALVE_OILS,),
     LAST_LOOK),
    (("looks", "last look", "ended", "console"), ("two tags in turn",), FIRMWARES, TWO_TAGS),
    (("looks", "last look", "ended", "console", "saved"), ("one tag and then another",), FIRMWARES, TWO_TAGS),
    (("looks", "last look", "saved", "ended"), (
        "a reply with half its bytes", "a reply with no bytes", "a reply with an unknown status"), FIRMWARES,
     "The odd reply is the first one. QIDI's first look, in its caller, gets it and doesn't count. Ours takes it for a "
     "look without a tag, so the tag is taken a look later."),
    (("first looks", "last look", "saved", "ended"), ("one reply lost", "three replies lost"), FIRMWARES,
     "QIDI's read asks up to six times through Klipper's reactor. Ours gives a reply 0.4 s and looks again, as a tag "
     "that passes is gone by then, and a reply on a USB link isn't lost by itself."),
    (("looks", "last look", "console", "ended", "still reading"), ("the board stops answering", "the Box is unplugged"),
     FIRMWARES, SILENT),
    (("shutdown", "crashes"), ("the board stops answering",), FIRMWARES, SILENT),
    (("looks", "last look", "console", "ended"), ("Klipper shuts down",), FIRMWARES,
     "QIDI's read goes on for its 30 s and then says it found no tag."),
    (("console",), ("the reader's other slot starts a read",), FIRMWARES,
     "QIDI's module names the slot whose read starts instead of the one whose read it ends."),
)

NATIVE = bool(os.environ.get("VO_KLIPPY_LIB"))
MODULE, FFI = box_reader.load_module()


def without_the_callers_look(facts):
    """What QIDI's module did, without the look start_rfid_read makes before it returns. Ours makes none, as Klipper
    would wait for it. QIDI's timer makes the next one at once, and that look decides like ours."""
    readers = max(len(facts["ended"]), 1)
    return since_the_first_look({**facts, "looks": facts["looks"] - readers, "first looks": facts["first looks"][readers:]})


def since_the_first_look(facts):
    """FACTS with the first looks' times from the first one's, as far as QIDI's has them."""
    first = facts["first looks"]
    return {**facts, "first looks": [round(when - first[0], 1) for when in first[:2 * max(len(facts["ended"]), 1)]]}


class WithoutTheLibraryTests(unittest.TestCase):
    def test_no_tag_is_read_and_klipper_runs(self):
        """A Klipper whose vo_klippy.so is missing or another release's starts as it does for the library's other users.
        A slot's read ends at once, so the slot parks, and the console says why."""
        with quiet():
            module, _ = box_reader.load_module(library=False)
            printer = runs.Printer(module)
            printer.readers[0].tag = runs.spool()
            printer.read(0)
            printer.run(.1)
            self.assertFalse(printer.reading())
            printer.run(5.)
            printer.modules[0].stop_read()
        self.assertEqual((printer.saved, printer.crashes, printer.shutdown), ([], [], None))
        self.assertEqual(printer.console, ["Slot 1A's spool tag can't be read: Klipper's vo_klippy.so can't be used"])


@unittest.skipUnless(NATIVE, "needs VO_KLIPPY_LIB naming a host build of vo_klippy and cffi")
class ReaderTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        with quiet():
            cls.seen = json.loads(json.dumps(runs.record(MODULE, FFI)))

    def printer(self, **options):
        return runs.Printer(MODULE, ffi=FFI, **options)

    def test_every_difference_from_qidis_module_is_listed_with_why(self):
        differs = set()
        for firmware in FIRMWARES:
            self.assertEqual(set(self.seen[firmware]), set(RECORDED[firmware]))
            differs |= {(name, fact, firmware) for name, seen in self.seen[firmware].items()
                        for fact, value in without_the_callers_look(RECORDED[firmware][name]).items()
                        if since_the_first_look(seen)[fact] != value}
        listed = {(name, fact, firmware) for facts, names, firmwares, why in DIFFERENCES if why
                  for fact in facts for name in names for firmware in firmwares}
        self.assertEqual(sorted(differs - listed), [], "differences without a reason")
        self.assertEqual(sorted(listed - differs), [], "reasons without a difference")

    def test_every_block_names_the_filament_and_colors_it_does_with_qidis_module(self):
        for kind, recorded in RECORDED["blocks"].items():
            with self.subTest(kind):
                self.assertEqual(self.seen["blocks"][kind], recorded)

    def test_the_readers_are_set_up_as_qidis_module_does(self):
        self.assertEqual(self.seen["set up"], RECORDED["set up"])

    def test_no_failure_stops_klipper_or_keeps_a_read_going(self):
        """A failed tag read may never stop a print, and a read that never ended would keep its slot from parking."""
        for firmware in FIRMWARES:
            for name, seen in self.seen[firmware].items():
                with self.subTest(firmware=firmware, name=name):
                    self.assertEqual(seen["crashes"], [])
                    self.assertEqual(seen["shutdown"], "Test shutdown" if name == "Klipper shuts down" else None)
                    self.assertFalse(seen["still reading"])
                    self.assertTrue(all(when <= 32.5 for when in seen["ended"].values()), seen["ended"])

    def test_nothing_waits_for_the_board(self):
        """Klipper's main loop starts another greenlet for its timers when one waits."""
        for valve_oil in (False, True):
            with self.subTest(valve_oil=valve_oil), quiet():
                printer = self.printer(valve_oil=valve_oil)
                printer.readers[0].tag = runs.spool()
                printer.reactor.pause = lambda waketime: self.fail("waited")
                printer.read(0)
                printer.run(2.)
                self.assertEqual(printer.crashes, [])
                self.assertEqual(len(printer.saved), 2)

    def test_the_serial_thread_sends_the_next_command_itself(self):
        """A tag passes the reader in a few looks, so each exchange follows the reply before it at once and not at the
        main loop's next pass."""
        with quiet():
            printer = self.printer(valve_oil=True)
            printer.readers[0].tag = runs.spool()
            # vo_box_rfid's place, whose reads select the tag and then open it
            printer.modules[0].listener = types.SimpleNamespace(
                read_begins=lambda: None, looked=lambda found: bytes(found.tag.block), read_ended=lambda found: None)
            printer.read(0)
            printer.run(.2)
        times = [when for when, *_ in printer.links[0].sent]
        self.assertGreater(len(times), 3)
        for before, after in zip(times, times[1:]):
            self.assertLess(after - before, 2 * box_reader.LINK_TIME + 3 * box_reader.EXCHANGE_TIME + .002)

    def test_a_restart_after_the_box_is_plugged_in_again(self):
        """Klipper makes everything new on a restart, and the link of before hands over nothing more."""
        with quiet():
            printer = self.printer(valve_oil=True)
            printer.readers[0].tag = runs.spool()
            printer.read(0)
            printer.links[0].gone = True
            printer.run(2.)
            sinks = printer.links[0].sinks
            self.assertGreater(len(sinks), 0)
            sent = len(printer.links[0].sent)
            printer.send_event("klippy:disconnect")
            self.assertEqual(sinks, [])
            # Another handler may still wait, and the link is no longer there to send on.
            printer.run(2.)
            self.assertEqual(len(printer.links[0].sent), sent)
            again = self.printer(valve_oil=True)
            again.readers[0].tag = runs.spool()
            again.read(0)
            again.run(2.)
        self.assertEqual(len(again.saved), 2)


if __name__ == "__main__":
    unittest.main()
