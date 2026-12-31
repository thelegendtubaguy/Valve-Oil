"""3MF files with several plates, as a slicer's Print all sends them: each plate is a print of its own, on every printer."""
from __future__ import annotations

import os
import shutil
import unittest
import zipfile
from pathlib import Path

from installer.tests.gcode_flow import checks
from installer.tests.gcode_flow.test_print_queue import PRINTERS, PrintQueueCase


class PrintPlatesTests(PrintQueueCase):
    def plates(self, name="toy", numbers=((1, (1, 3)), (2, (2,)), (3, (1,))), modified=None):
        """A 3MF with these plates: (number, the filaments it uses, from 1)."""
        path = self.gcodes / f"{name}.gcode.3mf"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("Metadata/slice_info.config", "<config>%s</config>" % "".join(
                '<plate><metadata key="index" value="%d"/>%s</plate>' % (
                    number, "".join('<filament id="%d" used_m="1"/>' % tool for tool in tools))
                for number, tools in numbers))
            for number, _ in numbers:
                archive.writestr("Metadata/plate_%d.gcode" % number, "M118 printed plate %d\n" % number)
        if modified is not None:
            os.utime(path, (modified, modified))
        return path.name

    def slicer_start(self, printer, name, plate, path=None):
        """Moonraker's start after a slicer's upload, which names the plate."""
        cache = Path(printer.lookup_object("virtual_sdcard").cache_dir)
        cache.mkdir(parents=True, exist_ok=True)
        for old in cache.iterdir():
            old.unlink()
        shutil.copy2(self.gcodes / name, cache / name)
        printer.responses.lines.clear()
        printer.operator(f'SDCARD_PRINT_FILE FILENAME="{path or name}" PLATEINDEX="{plate}" UID="native"')
        printer.reactor.advance(printer.reactor.monotonic())

    def queued_plates(self, printer):
        return [(entry["plateindex"], entry["copies"], entry["slots"]) for entry in self.queue(printer)["entries"]]

    def test_print_all_queues_the_other_plates(self):
        """OrcaSlicer's Print all sends every plate in one file and starts the one selected."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id, {"value_t0": "slot0", "value_t1": "slot1", "value_t2": "slot2",
                                                    "enable_box": 1})
                self.change(printer, "add", file="one.gcode", slots={"0": 0})
                self.slicer_start(printer, self.plates(), 2)
                checks.assert_no_errors(self, printer)
                self.assertEqual(self.printed(printer), ["plate 2"])
                # First in the queue, each with its own filaments' slots.
                self.assertEqual(self.queued_plates(printer),
                                 [(1, 1, {"0": 0, "2": 2}), (3, 1, {"0": 0}), (None, 1, {"0": 0})])
                printer.reactor.advance(printer.reactor.monotonic() + 3600.)
                self.assertEqual(self.printed(printer), ["plate 2"], "nothing starts by itself")
                for number in (1, 3):
                    self.start(printer, id=self.queue(printer)["next"])
                    self.assertEqual(self.printed(printer), [f"plate {number}"])
                    self.assertEqual(printer.status("print_stats")["plateindex"], str(number))
                self.assertEqual(self.names(printer), [("one", 1)])

    def test_a_percent_sign_in_the_name_still_queues_the_other_plates(self):
        printer = self.printer("max4")
        self.slicer_start(printer, self.plates("toy 50%"), 2)
        checks.assert_no_errors(self, printer)
        self.assertEqual([(entry["file"], entry["plateindex"]) for entry in self.queue(printer)["entries"]],
                         [("toy 50%.gcode.3mf", 1), ("toy 50%.gcode.3mf", 3)])

    def test_one_plate_queues_nothing(self):
        printer = self.printer("max4")
        self.slicer_start(printer, self.plates(numbers=((2, (1,)),)), 2)
        self.assertEqual(self.printed(printer), ["plate 2"])
        self.assertEqual(self.names(printer), [])

    def test_plates_sent_again_replace_the_ones_left(self):
        printer = self.printer("max4")
        name = self.plates(modified=1000)
        self.slicer_start(printer, name, 1)
        self.assertEqual([plate for plate, _, _ in self.queued_plates(printer)], [2, 3])
        # The same file again: the plates still queued aren't queued twice.
        self.change(printer, "edit", id=self.queue(printer)["entries"][0]["id"], copies=4)
        self.slicer_start(printer, name, 1)
        self.assertEqual([entry[:2] for entry in self.queued_plates(printer)], [(2, 4), (3, 1)])
        # Sliced again, with another plate.
        self.plates(numbers=((1, (1,)), (2, (1,)), (4, (1,))), modified=2000)
        self.slicer_start(printer, name, 4)
        self.assertEqual([entry[:2] for entry in self.queued_plates(printer)], [(1, 1), (2, 1)])
        self.assertEqual({entry["problem"] for entry in self.queue(printer)["entries"]}, {""})

    def test_a_file_with_plates_is_added_and_started_as_all_of_them(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                slots = {"0": 0, "1": 1, "2": 2}
                self.change(printer, "add", file=self.plates(), slots=slots, copies=2)
                expected = [(1, 2, {"0": 0, "2": 2}), (2, 2, {"1": 1}), (3, 2, {"0": 0})]
                self.assertEqual(self.queued_plates(printer), expected)
                for entry in self.queue(printer)["entries"]:
                    self.change(printer, "remove", id=entry["id"])
                self.start(printer, file="toy.gcode.3mf", slots=slots, copies=2)
                self.assertEqual(self.printed(printer), ["plate 1"])
                self.assertEqual(self.queued_plates(printer), [(1, 1, {"0": 0, "2": 2}), *expected[1:]])

    def test_one_plate_can_be_started_alone(self):
        """Printing the last one again, and a copy that a paired printer took."""
        printer = self.printer("max4")
        name = self.plates()
        self.start(printer, file=name, slots={"1": 1}, plateindex=2)
        self.assertEqual((self.printed(printer), self.names(printer)), (["plate 2"], []))
        self.start(printer, file=name, slots={"0": 0}, plateindex=3, take="t1", plate=self.queue(printer)["plate"])
        self.assertEqual((self.printed(printer), self.names(printer)), (["plate 3"], []))
        for wrong in (0, "2", True):
            with self.assertRaisesRegex(Exception, "plateindex"):
                self.start(printer, file=name, slots={"0": 0}, plateindex=wrong)

    def test_a_power_loss_resume_queues_nothing(self):
        """QIDI's resume prints its copy in .cache, by the path below. The other plates may have been printed already."""
        printer = self.printer("max4")
        name = self.plates()
        self.start(printer, file=name, slots={"0": 0}, plateindex=3)
        self.slicer_start(printer, name, 3, path=f"/home/qidi/printer_data/.cache/{name}")
        self.assertEqual((self.printed(printer), self.names(printer)), (["plate 3"], []))

    def test_plates_survive_a_restart(self):
        printer = self.printer("max4")
        self.slicer_start(printer, self.plates(modified=1000), 1)
        before = self.queued_plates(printer)
        again = self.printer("max4", dict(printer.lookup_object("save_variables").allVariables))
        self.plates(modified=1000)
        self.assertEqual(self.queued_plates(again), before)
        # A queue saved by an earlier release has no plates.
        saved = [{key: value for key, value in entry.items() if key != "plateindex"}
                 for entry in again.lookup_object("vo_print_queue").entries]
        old = self.printer("max4", {"vo_print_queue": saved})
        self.assertEqual([plate for plate, _, _ in self.queued_plates(old)], [None, None])

    def test_a_plate_the_new_file_lacks_becomes_its_first_when_edited(self):
        printer = self.printer("max4")
        self.change(printer, "add", file=self.plates(modified=1000), slots={"0": 0, "1": 1, "2": 2})
        self.plates(numbers=((1, (1,)), (2, (1,))), modified=2000)
        third = self.queue(printer)["entries"][2]
        self.assertEqual((third["plateindex"], third["problem"]), (3, "file_changed"))
        self.change(printer, "edit", id=third["id"], slots={"0": 0})
        self.assertEqual(self.queued_plates(printer)[2], (1, 1, {"0": 0}))

    def test_a_scheduled_file_joins_the_queue_with_every_plate(self):
        printer = self.printer("max4")
        queue = printer.lookup_object("vo_print_queue")
        entry = queue.entry(self.plates(), {0: 0, 1: 1, 2: 2}, None, None)
        # Put there twice, as after a power cut between the queue's save and the schedule's.
        queue.put_first(entry)
        queue.put_first(entry)
        self.assertEqual(self.queued_plates(printer), [(1, 1, {"0": 0, "2": 2}), (2, 1, {"1": 1}), (3, 1, {"0": 0})])


if __name__ == "__main__":
    unittest.main()
