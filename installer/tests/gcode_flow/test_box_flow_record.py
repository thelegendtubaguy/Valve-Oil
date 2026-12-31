"""What the printer records of each QIDI Box flow (vo_box_flow_record), the lengths it measures from them
(vo_box_motion), and the cuts it counts (vo_cold_cut), on the simulated Box hardware of every printer.

An operator whose load failed had only klippy.log, which rotates, and set FAST_LENGTH by guessing. The measured lengths
move filament by themselves, so they may never push it further at full speed than the tube allows, and may never stop
an unload that would have worked."""
from __future__ import annotations

import json
import logging
import pathlib
import sys
import time
from dataclasses import replace
from unittest import mock

from installer.tests.gcode_flow import checks, slicer, test_box_inserts, test_box_spare_slots, test_slicer_filament_change
from installer.tests.gcode_flow.box_hardware import HOME_OVERSHOOT, Path
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup
from installer.tests.gcode_flow.test_box_load import AT_INLET, SNAG, box, build, flow, loaded, tip, track_pushes

PRINTERS = (*FIRMWARE, "q2")
REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
FIXTURE = REPO_ROOT / "ui/src/components/box/flows/fixtures/flows.json"
TUBE = Path().hub_to_toolhead
MARGIN, PULL_PAST, PULL_DEFAULT = 25, 50, 55


def records(printer):
    return [json.loads(text) for _number, text in box(printer).recorder.waiting]


def record(printer):
    return records(printer)[-1]


def moves(found, **match):
    return [move for move in found["moves"] if all(move.get(key) == value for key, value in match.items())]


def marks(found, name):
    return [mark for mark in found["marks"] if mark["name"] == name]


def ran_out_in_a_change(printer_id, **kwargs):
    tests = test_slicer_filament_change.RanOutInAChangeTests()
    return tests.change(printer_id, **kwargs)


def used(printer, slot, key="fast_length"):
    return box(printer).values(slot)[key]


def tube(printer, length):
    """Fit a tube LENGTH mm from the hub to the toolhead sensor."""
    printer.vendor.hardware.default_path = replace(Path(), hub_to_toolhead=float(length))


def load_and_unload(test, printer):
    test.assertIsNone(flow(printer, "LOAD_FILAMENT_CONTROL SLOT=0"))
    test.assertIsNone(flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0"))


class RecordTests(checks.FlowTestCase):
    def assert_well_formed(self, found):
        self.assertEqual(found["v"], 1)
        for kind in ("steps", "moves", "sensors", "marks"):
            for entry in found[kind]:
                self.assertTrue(0 <= entry["t"] <= found["duration"] + .5, (kind, entry, found["duration"]))
        for kind in ("steps", "moves", "sensors"):
            times = [entry["t"] for entry in found[kind]]
            self.assertEqual(times, sorted(times), kind)
        self.assertTrue(all("d" in step for step in found["steps"]), found["steps"])

    def test_a_load_and_a_cold_unload_are_recorded_with_their_distances(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, filament=[("slot0", AT_INLET)])
                load_and_unload(self, printer)
                load, unload = records(printer)
                for found, kind in ((load, "load"), (unload, "unload")):
                    self.assert_well_formed(found)
                    self.assertEqual((found["kind"], found["slot"], found["result"], found["error"]),
                                     (kind, 0, "done", None))
                self.assertEqual([step["name"] for step in load["steps"]], ["BOX_HEAT", "BOX_LOAD", "BOX_WIPE"])
                hub, = moves(load, sensor="hub")
                self.assertAlmostEqual(hub["moved"], Path().hub - AT_INLET, delta=HOME_OVERSHOOT + 1)
                pushes = moves(load, sensor="toolhead")
                self.assertAlmostEqual(sum(move["moved"] for move in pushes), TUBE, delta=2 * HOME_OVERSHOOT + 1)
                self.assertEqual([move["hit"] for move in pushes][-1], True)
                self.assertTrue(marks(load, "load_cell")[0]["passed"])
                self.assertGreater(sum(move["moved"] for move in moves(load, by="extruder")), 90.)
                changes = [(sensor["name"], sensor["on"]) for sensor in load["sensors"] if sensor["t"] > 0]
                self.assertLess(changes.index(("hub", True)), changes.index(("toolhead", True)))
                self.assertEqual(len(marks(unload, "cut")), 1)
                pull, = moves(unload, by="both", sensor="toolhead")
                self.assertTrue(pull["hit"] and pull["moved"] < 0)
                self.assertLess(moves(unload, sensor="hub")[0]["moved"], -700.)
                checks.assert_no_errors(self, printer)

    def test_a_load_with_nothing_to_unload_comes_from_no_slot(self):
        # A slot whose filament was pulled out by hand stays saved as the last one loaded.
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, filament=[("slot0", AT_INLET)], loaded_slot="slot1")
                self.assertIsNone(flow(printer, "LOAD_FILAMENT_CONTROL SLOT=0"))
                found = record(printer)
                self.assertEqual((found["kind"], found["from_slot"], found["slot"], found["result"]),
                                 ("load", None, 0, "done"))
                self.assertEqual(list(found["filaments"]), ["0"])

    def test_an_eject_is_recorded_without_a_cut(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, filament=[("slot0", AT_INLET + 200.)])
                self.assertIsNone(flow(printer, "EJECT_FILAMENT_CONTROL SLOT=0"))
                found = record(printer)
                self.assertEqual((found["kind"], found["result"], marks(found, "cut")), ("eject", "done", []))
                move, = moves(found, sensor="inlet")
                self.assertTrue(move["hit"] and move["moved"] < -200.)

    def test_a_load_that_fails_and_is_retried_is_one_record(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id)
                printer.vendor.hardware.place("slot1", AT_INLET, jam=SNAG)
                self.assertIsNotNone(flow(printer, "LOAD_FILAMENT_CONTROL SLOT=1"))
                self.assertEqual(records(printer), [])
                printer.vendor.hardware.filaments["slot1"].jam = None
                self.assertIsNone(flow(printer, "FLOW_RETRY"))
                found, = records(printer)
                self.assert_well_formed(found)
                self.assertEqual((found["result"], found["error"]), ("recovered", None))
                self.assertEqual([mark["code"] for mark in marks(found, "failed")], ["QDE_004_006"])
                self.assertEqual(len(marks(found, "retry")), 1)
                self.assertEqual([mark["worked"] for mark in marks(found, "recovery")][:3], [False] * 3)

    def test_a_stopped_flow_and_one_klipper_stops_in_say_so(self):
        printer = build("max4")
        printer.vendor.hardware.place("slot1", AT_INLET, jam=SNAG)
        flow(printer, "LOAD_FILAMENT_CONTROL SLOT=1")
        flow(printer, "FLOW_STOP")
        self.assertEqual((record(printer)["result"], record(printer)["error"]["code"]), ("failed", "QDE_004_006"))
        flow(printer, "LOAD_FILAMENT_CONTROL SLOT=1")
        printer.invoke_shutdown("test")
        self.assertEqual(record(printer)["result"], "klipper_stopped")

    def test_the_external_spools_load_is_one_record_with_one_step_for_its_wait(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id)
                printer.command("LOAD_FILAMENT_CONTROL SLOT=16")
                printer.reactor.advance(printer.reactor.monotonic() + 60.)
                printer.set_filament_detected(True)
                printer.reactor.advance(printer.reactor.monotonic() + 200.)
                found, = records(printer)
                self.assertEqual((found["kind"], found["slot"], found["result"]), ("load", 16, "done"))
                self.assertEqual([step["name"] for step in found["steps"]],
                                 ["EXT_HEAT", "EXT_BITE", "EXT_LOAD", "EXT_WIPE"])
                self.assertGreaterEqual(found["steps"][1]["d"], 55.)
                self.assertGreater(sum(move["moved"] for move in moves(found, by="extruder")), 180.)

    def test_a_prints_filament_change_is_one_record_with_its_purge(self):
        filaments = [slicer.Filament(temperature=220), slicer.Filament(temperature=230, range_high=250)]
        for printer_id in PRINTERS:
            for pack in slicer.PACKS:
                with self.subTest(printer=printer_id, slicer=pack):
                    printer = FlowPrinter(printer_id, box=BoxSetup(
                        boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot="slot0", current_tool=0))
                    printer.start_print(slicer.print_with_change(pack, printer_id, filaments=filaments, current=0,
                                                                 following=1).text)
                    checks.assert_no_errors(self, printer)
                    found, = records(printer)
                    self.assert_well_formed(found)
                    self.assertEqual((found["kind"], found["from_slot"], found["slot"], found["result"]),
                                     ("change", 0, 1, "done"))
                    self.assertTrue(found["print"])
                    self.assertEqual(len(marks(found, "cut")), 1)
                    self.assertEqual(len(marks(found, "purge")), 1)
                    self.assertGreater(marks(found, "purge")[0]["mm"], 10.)

    def test_a_change_between_two_tools_on_one_slot_is_no_record(self):
        filaments = [slicer.Filament(temperature=220), slicer.Filament(temperature=230, range_high=250)]
        printer = FlowPrinter("max4", box=BoxSetup(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot0"},
                                                   loaded_slot="slot0", current_tool=0))
        printer.start_print(slicer.print_with_change("orca", "max4", filaments=filaments, current=0, following=1).text)
        self.assertEqual(records(printer), [])
        self.assertIsNone(box(printer).recorder.current)

    def test_a_change_that_fails_and_the_resumes_are_two_records(self):
        """The print pauses at the failed step, and RESUME runs the change again from the sensors."""
        filaments = [slicer.Filament(temperature=220), slicer.Filament(temperature=230, range_high=250)]
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup(
                    boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot="slot0", current_tool=0,
                    caught=True))
                printer.start_print(slicer.print_with_change("orca", printer_id, filaments=filaments, current=0,
                                                             following=1).text)
                self.assertEqual(printer.status("print_stats")["state"], "paused")
                self.assertEqual(records(printer), [])
                printer.vendor.caught = None
                printer.command("RESUME")
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                failed, done = records(printer)
                self.assertEqual((failed["kind"], failed["result"], failed["error"]["step"]),
                                 ("change", "failed", "BOX_UNLOAD"))
                self.assertEqual((done["kind"], done["slot"], done["result"]), ("change", 1, "done"))
                self.assertEqual(len(marks(done, "purge")), 1)

    def test_a_reload_after_a_runout_has_the_rest_it_purged(self):
        printer, _job, _drops, _after = ran_out_in_a_change("max4", clears_after=3)
        found, = records(printer)
        self.assertEqual((found["kind"], found["slot"], found["result"]), ("change", 1, "done"))
        self.assertGreaterEqual(moves(found, by="extruder")[0]["moved"], 300.)
        printer, _job, _drops, _after = ran_out_in_a_change("max4")
        found, = records(printer)
        self.assertEqual((found["result"], found["error"]["code"]), ("failed", "QDE_004_017"))

    def test_a_print_starts_load_is_recorded(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, filament=[("slot0", AT_INLET)])
                printer.start_print("G28\nBOX_PRINT_START EXTRUDER=0 HOTENDTEMP=220\nG1 X150 Y150 F6000")
                checks.assert_no_errors(self, printer)
                found, = records(printer)
                self.assertEqual((found["kind"], found["slot"], found["result"]), ("start", 0, "done"))
                self.assertTrue(moves(found, sensor="toolhead"))

    def test_a_run_to_the_hub_after_insertion_is_recorded(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = test_box_inserts.build(printer_id, {"auto_read_rfid": 1})
                printer.vendor.hardware.insert("slot1")
                test_box_inserts.run_for(printer, 60.)
                found, = records(printer)
                self.assertEqual((found["kind"], found["slot"], found["result"]), ("hub", 1, "done"))
                self.assertEqual([move["hit"] for move in moves(found, sensor="hub")], [True])
                # Back from the hub for the tag, then to where the slot parks.
                back, park = found["moves"][1:]
                self.assertEqual(back["sensor"], "tag")
                self.assertAlmostEqual(back["moved"] + park["moved"], -260., delta=1.)
        printer = test_box_inserts.build("max4", {"auto_read_rfid": 1})
        printer.vendor.hardware.place("slot1", AT_INLET, jam=100.)
        with mock.patch.object(box(printer).inserts, "_refusal", return_value=None):
            self.assertFalse(box(printer).inserts.hub_run(1))
        self.assertEqual((record(printer)["result"], record(printer)["error"]["code"]), ("failed", "QDE_004_001"))

    def test_a_stranded_pull_back_is_recorded(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, filament=[("slot0", Path().hub + 200.)])
                self.assertIsNone(flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0"))
                found, = records(printer)
                self.assertEqual((found["kind"], found["slot"], found["result"]), ("unload", 0, "done"))
                self.assertLess(sum(move["moved"] for move in found["moves"]), -400.)

    def test_an_eject_beside_the_print_is_recorded_once_it_ends(self):
        tests = test_box_spare_slots.SpareSlotTests()
        setup = test_box_spare_slots.box(inlets=frozenset({"slot0", "slot1"}),
                                         inlet_ends={"slot1": test_box_spare_slots.INLET_END})
        printer, _refusals = tests.eject_print("max4", setup, 40.)
        found, = records(printer)
        self.assertEqual((found["kind"], found["slot"], found["result"]), ("eject", 1, "done"))
        self.assertLess(found["moves"][0]["moved"], -test_box_spare_slots.INLET_END)

    def test_an_error_in_the_recorder_leaves_the_flow_as_it_was(self):
        """Recording runs inside the flows, where an error pauses a print."""
        for name in ("_move", "_sample", "_end_step", "_filament", "_finish", "_extruded", "_queued_until"):
            with self.subTest(fails=name):
                printer = build("max4", filament=[("slot0", AT_INLET)])
                with mock.patch.object(type(box(printer).recorder), name, side_effect=ValueError("recorder")), \
                        self.assertLogs(level=logging.ERROR):
                    load_and_unload(self, printer)
                self.assertEqual(printer.variables()["slot0"], 1)
                checks.assert_no_errors(self, printer)

    def test_a_record_is_quick_to_finish(self):
        """It's encoded on the thread that runs the print."""
        printer = build("max4")
        printer.vendor.hardware.place("slot1", AT_INLET, jam=SNAG)
        flow(printer, "LOAD_FILAMENT_CONTROL SLOT=1")
        recorder = box(printer).recorder
        found, best = recorder.current, 1.
        for _ in range(20):
            started = time.perf_counter()
            recorder._finish(found, "failed", recorder.now())
            best = min(best, time.perf_counter() - started)
        self.assertLess(best, .005)


class UiFixtureTests(checks.FlowTestCase):
    def test_valve_oil_uis_fixture_is_what_the_recorder_writes(self):
        """Valve Oil UI's replay is tested on these records (ui/src/components/box/flows/fixtures/flows.json). When
        the recorder writes others, they go to build/box-flows.json, to copy there."""
        found = {}
        printer = build("max4", filament=[("slot0", AT_INLET)])
        tube(printer, 1008)
        load_and_unload(self, printer)
        found["load"], found["unload"] = records(printer)
        printer = build("max4")
        printer.vendor.hardware.place("slot1", AT_INLET, jam=SNAG)
        flow(printer, "LOAD_FILAMENT_CONTROL SLOT=1")
        flow(printer, "FLOW_STOP")
        found["failed"] = record(printer)
        printer = build("max4")
        printer.vendor.hardware.place("slot1", AT_INLET, jam=SNAG)
        track_pushes(printer, clear_on=2)
        flow(printer, "LOAD_FILAMENT_CONTROL SLOT=1")
        found["recovered"] = record(printer)
        printer = build("max4")
        printer.command("LOAD_FILAMENT_CONTROL SLOT=16")
        printer.reactor.advance(printer.reactor.monotonic() + 30.)
        printer.set_filament_detected(True)
        printer.reactor.advance(printer.reactor.monotonic() + 200.)
        found["external"] = record(printer)
        filaments = [slicer.Filament(temperature=220), slicer.Filament(temperature=230, range_high=250)]
        printer = FlowPrinter("max4", box=BoxSetup(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"},
                                                   loaded_slot="slot0", current_tool=0),
                              variables={"filament_slot0": "QFA00", "filament_slot1": "QFA00"})
        printer.start_print(slicer.print_with_change("orca", "max4", filaments=filaments, current=0,
                                                     following=1).text)
        found["change"] = record(printer)
        for name, entry in found.items():
            entry.update(id=name, start=1798500000., print="part.gcode" if entry["print"] else None)
        kept = json.loads(FIXTURE.read_text(encoding="utf-8")) if FIXTURE.exists() else None
        if kept != found:
            (REPO_ROOT / "build/box-flows.json").write_text(json.dumps(found) + "\n", encoding="utf-8")
        self.assertTrue(kept == found, "copy build/box-flows.json, which this wrote, to %s" % (FIXTURE,))


class MeasuredLengthTests(checks.FlowTestCase):
    def test_the_fast_push_follows_the_tube_and_never_passes_its_end(self):
        for printer_id in PRINTERS:
            default = box(build(printer_id)).settings.defaults["fast_length"]
            for change in (0, -200, 200):
                with self.subTest(printer=printer_id, tube=default + change):
                    printer = build(printer_id, filament=[("slot0", AT_INLET)])
                    tube(printer, default + change)
                    lengths = []
                    for _ in range(4):
                        lengths.append(used(printer, 0))
                        load_and_unload(self, printer)
                    self.assertEqual(lengths[:3], [default] * 3)
                    self.assertAlmostEqual(lengths[3], default + change - MARGIN, delta=2 * HOME_OVERSHOOT + 1)
                    self.assertLess(lengths[3], default + change)
                    # The Box's other slots use it, and the approach still reaches as far as before.
                    self.assertEqual(used(printer, 1), used(printer, 0))
                    settings = box(printer).settings
                    self.assertGreaterEqual(used(printer, 0) + box(printer).approach_limit(0),
                                            default + settings.approach_length)
                    checks.assert_no_errors(self, printer)

    def test_a_shorter_tube_counts_at_once_and_a_longer_one_after_ten_loads(self):
        printer = build("max4", filament=[("slot0", AT_INLET)])
        tube(printer, 1000)
        for _ in range(3):
            load_and_unload(self, printer)
        tube(printer, 800)
        load_and_unload(self, printer)
        self.assertLess(used(printer, 0), 800)
        short = used(printer, 0)
        tube(printer, 1000)
        for _ in range(9):
            load_and_unload(self, printer)
        self.assertEqual(used(printer, 0), short)
        load_and_unload(self, printer)
        self.assertAlmostEqual(used(printer, 0), 1000 - MARGIN, delta=2 * HOME_OVERSHOOT + 1)

    def test_a_load_that_needed_recovery_or_started_at_the_hub_measures_nothing(self):
        printer = build("max4")
        printer.vendor.hardware.place("slot1", AT_INLET, jam=SNAG)
        track_pushes(printer, clear_on=1)
        self.assertIsNone(flow(printer, "LOAD_FILAMENT_CONTROL SLOT=1"))
        self.assertNotIn("push", printer.variables().get("vo_box_measured") or {})
        printer = build("max4")
        printer.vendor.hardware.place("slot0", AT_INLET, jam=SNAG)
        self.assertIsNotNone(flow(printer, "LOAD_FILAMENT_CONTROL SLOT=0"))
        printer.vendor.hardware.filaments["slot0"].jam = None
        self.assertTrue(box(printer).engine.hub_filament())
        self.assertIsNone(flow(printer, "FLOW_RETRY"))
        self.assertNotIn("push", printer.variables().get("vo_box_measured") or {})

    def test_the_operators_own_length_wins_and_default_goes_back_to_the_measured_one(self):
        printer = build("max4", filament=[("slot0", AT_INLET)])
        for _ in range(3):
            load_and_unload(self, printer)
        measured = used(printer, 0)
        printer.command("VO_BOX_MOTION FAST_LENGTH=700")
        self.assertEqual(used(printer, 0), 700)
        load_and_unload(self, printer)
        printer.command("VO_BOX_MOTION FAST_LENGTH=default")
        self.assertAlmostEqual(used(printer, 0), measured, delta=2 * HOME_OVERSHOOT + 1)
        self.assertTrue(any("Measured by the printer: 1A FAST_LENGTH=" in line for line in printer.responses.lines))
        printer.command("VO_BOX_MOTION RESET=1")
        self.assertEqual(used(printer, 0), box(printer).settings.defaults["fast_length"])

    def test_the_pull_back_limit_only_rises_and_a_retry_adds_to_it(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = loaded(printer_id, tip="nozzle")
                self.assertIsNone(flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0"))
                self.assertEqual(used(printer, 0, "unload_extruder_length"), PULL_DEFAULT)

                # The filament slips until the first pull has run out, then comes free 10 mm into the retry's.
                printer = loaded(printer_id, tip="toolhead")
                motion = box(printer)
                for pull, limit in ((dict(cleared=False, pulled=105.), PULL_DEFAULT),
                                    (dict(cleared=True, cleared_at=10., pulled=12.), 115)):
                    motion.engine.flow = motion.engine.flow or mock.Mock(data={})
                    motion.loads._measure_pull(0, mock.Mock(**pull))
                    self.assertEqual(used(printer, 0, "unload_extruder_length"), limit)
                motion.engine.flow = None
                motion.loads._measure_pull(0, mock.Mock(cleared=True, cleared_at=180.))
                self.assertEqual(used(printer, 0, "unload_extruder_length"), 120)

    def test_filament_that_never_clears_still_stops_the_unload(self):
        printer = loaded("max4", tip="nozzle", setup=dict(caught=True))
        self.assertIsNotNone(flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0"))
        self.assertNotIn("vo_box_measured", printer.variables())
        pull, = [move for move in box(printer).recorder.current.data["moves"] if move["by"] == "both"]
        self.assertAlmostEqual(-pull["moved"], PULL_DEFAULT + PULL_PAST, delta=1.)

    def test_a_save_that_fails_leaves_the_load_done(self):
        printer = build("max4", filament=[("slot0", AT_INLET)])
        save = box(printer)._save

        def failing(name, value):
            if name == "vo_box_measured":
                raise printer.command_error("disk full")
            save(name, value)
        with mock.patch.object(box(printer), "_save", failing), self.assertLogs(level=logging.ERROR):
            self.assertIsNone(flow(printer, "LOAD_FILAMENT_CONTROL SLOT=0"))
        self.assertGreaterEqual(tip(printer, "slot0"), Path().toolhead)


class CutCountTests(checks.FlowTestCase):
    def cuts(self, printer):
        return printer.status("vo_cold_cut")["cuts"]

    def test_every_cut_counts_until_the_blade_is_replaced(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = loaded(printer_id)
                self.assertEqual(self.cuts(printer), {"total": 0, "blade": 0, "since": None, "replaced": None})
                printer.command("VO_CUT_FILAMENT")
                self.assertIsNone(flow(printer, "UNLOAD_FILAMENT_CONTROL SLOT=0"))
                self.assertEqual((self.cuts(printer)["total"], self.cuts(printer)["blade"]), (2, 2))
                self.assertIsNotNone(self.cuts(printer)["since"])
                printer.command("VO_BLADE_REPLACED")
                self.assertEqual((self.cuts(printer)["total"], self.cuts(printer)["blade"]), (2, 0))
                self.assertIsNotNone(self.cuts(printer)["replaced"])

    def test_a_cut_that_ends_with_an_error_counts_and_a_failed_save_doesnt_fail_a_cut(self):
        printer = loaded("max4")

        def fail(gcmd):
            raise printer.command_error("cutter")
        strike = printer.gcode.register_command("_VO_CUTTER_STRIKE_MOTION", None)
        printer.gcode.register_command("_VO_CUTTER_STRIKE_MOTION", fail)
        with self.assertRaisesRegex(printer.command_error, "cutter"):
            printer.command("VO_CUT_FILAMENT")
        self.assertEqual(self.cuts(printer)["total"], 1)
        printer.gcode.register_command("_VO_CUTTER_STRIKE_MOTION", None)
        printer.gcode.register_command("_VO_CUTTER_STRIKE_MOTION", strike)
        cutter = printer.lookup_object("vo_cold_cut")
        with mock.patch.object(sys.modules[type(cutter).__module__], "save_variable", side_effect=OSError("disk full")), \
                self.assertLogs(level=logging.ERROR):
            printer.command("VO_CUT_FILAMENT")
        self.assertEqual(self.cuts(printer)["total"], 1)
