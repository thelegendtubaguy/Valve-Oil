"""A pressure curve calibration's recording and maths (vo_pressure_curve and vo_pressure_curve_fit): the load cell's
readings and the moves behind them are written as the maths reads them, too much force is seen whichever way the cell
counts, and a recording that can't give a curve says why. The maths needs numpy, and its tests are skipped without it.
What is saved is worked out once for Klipper's status, so a change to any of it must show at once."""
from __future__ import annotations

import ast
import importlib.util
import json
import types
import unittest
from unittest import mock

from installer.tests.helpers import REPO_ROOT, load_source, temp_path
from installer.tests.klipper.test_pressure_curve import GCmd
from installer.tests.klipper_fakes import Reactor

EXTRAS = REPO_ROOT / "installer/klipper/extras"
HAS_NUMPY = importlib.util.find_spec("numpy") is not None
FREQUENCY, OID, REST = 72e6, 7, -900000
package = types.ModuleType("extras")
package.__path__ = []


class Queue:
    """Klipper's BulkDataQueue."""

    def __init__(self, mcu, name, oid):
        self.messages = mcu.messages

    def clear_queue(self):
        self.messages.clear()

    def pull_queue(self):
        messages, self.messages[:] = list(self.messages), []
        return messages


package.bulk_sensor = types.SimpleNamespace(BulkDataQueue=Queue)
measure = load_source("extras.vo_measure_z_offset", EXTRAS / "measure_z_offset.py")
module = load_source("extras.vo_pressure_curve", EXTRAS / "pressure_curve.py",
                     stand_ins={"extras": package, "extras.vo_measure_z_offset": measure,
                                "extras.vo_save_variables_fast": load_source(
                                    "extras.vo_save_variables_fast", EXTRAS / "save_variables_fast.py"),
                                # Klipper's, which only an edit uses
                                "kinematics": types.SimpleNamespace(extruder=None)})


class Printer:
    """The THR's load cell at 1280 readings a second, and the moves Klipper reports."""

    def __init__(self):
        self.reactor, self.sent, self.moved = Reactor(), [], None
        self.reactor.unregister_timer = self.reactor.timers.remove
        self.mcu = types.SimpleNamespace(
            messages=[], clock32_to_clock64=lambda clock: clock, seconds_to_clock=lambda t: int(t * FREQUENCY),
            clock_to_print_time=lambda clock: clock / FREQUENCY)
        bulk = types.SimpleNamespace(add_client=lambda client: setattr(self, "moved", client))
        self.objects = {
            "motion_report": types.SimpleNamespace(dtrapqs={"extruder": types.SimpleNamespace(batch_bulk=bulk)}),
            "toolhead": types.SimpleNamespace(register_lookahead_callback=lambda call: call(self.clock)),
        }
        self.clock, self.printer = 10., self
        self.load_cell = (self.mcu, OID, types.SimpleNamespace(send=self.sent.append))

    def lookup_object(self, name):
        return self.objects[name]

    def is_shutdown(self):
        return False

    def read(self, value, seconds=.5):
        """Readings of VALUE counts, in the THR's messages, then the recording's poll."""
        data = b""
        for _ in range(int(seconds * 1280)):
            self.clock += 1 / 1280
            raw = value & 0xffffff
            data += module.RECORD.pack(int(self.clock * FREQUENCY) & 0xffffffff, raw & 0xffff, raw >> 16)
        size = 7 * module.RECORD.size
        self.mcu.messages += [{"data": data[at:at + size]} for at in range(0, len(data), size)]
        self.reactor.timers[0].callback(0.)


class RecordingTests(unittest.TestCase):
    def setUp(self):
        self.printer, self.path = Printer(), temp_path("vo-pressure-curve-") / "last.jsonl"
        self.recording = module.Recording(self.printer, str(self.path))

    def test_the_force_is_counted_from_rest_and_the_file_holds_everything(self):
        self.printer.read(REST)
        self.assertEqual(self.recording.rest, REST)
        self.recording.mark(PHASE="steps", V=2.)
        self.printer.read(REST - 120000, 2.)
        self.recording.end_block()
        self.assertEqual(self.recording.force(), 120000)
        self.assertTrue(self.printer.moved({"data": [[10., 1., 2., 0.]]}))
        self.recording.close()
        self.assertEqual(self.printer.sent, [[OID, 1], [OID, 0]])
        # Closed, it takes no more moves and leaves the reactor alone
        self.assertFalse(self.printer.moved({"data": []}))
        self.assertEqual(self.printer.reactor.timers, [])
        rows = [json.loads(line) for line in self.path.read_text().splitlines()]
        self.assertEqual({next(iter(row)) for row in rows}, {"force", "mark", "extruder"})
        self.assertEqual(sum(len(row["force"][3]) for row in rows if "force" in row), 2.5 * 1280)

    def test_too_much_force_is_seen_either_way_and_a_stray_reading_is_not(self):
        self.printer.read(REST)
        self.recording.begin_block()
        self.printer.read(REST + module.FORCE_LIMIT + 1, 1.5 / 1280)
        self.assertFalse(self.recording.over)
        for side in (1, -1):
            self.recording.over = False
            self.printer.read(REST + side * (module.FORCE_LIMIT + 1))
            self.assertTrue(self.recording.over)

    def test_a_wipe_that_presses_past_the_limit_doesnt_count_against_the_flow_after_it(self):
        self.printer.read(REST)
        self.printer.read(REST - 2 * module.FORCE_LIMIT)
        for _ in range(2):
            self.recording.begin_block()
            self.printer.read(REST - 400000, 2.)
            self.recording.end_block()
            self.printer.read(REST - 2 * module.FORCE_LIMIT)
            self.assertFalse(self.recording.over)
            self.assertEqual(self.recording.force(), 400000)
        self.recording.begin_block()
        self.printer.read(REST - module.FORCE_LIMIT - 1)
        self.assertTrue(self.recording.over)

    def test_a_flows_force_is_read_soon_after_it_starts_and_at_its_end(self):
        self.printer.read(REST)
        self.recording.begin_block()
        self.printer.read(REST - 100000, 2.)
        self.printer.read(REST - 170000, 6.)
        self.recording.end_block()
        self.assertEqual((self.recording.early_force(), self.recording.force()), (100000, 170000))

    def test_a_load_cell_that_goes_quiet_gives_no_force(self):
        self.printer.read(REST)
        self.printer.clock += 3.
        self.recording.end_block()
        with self.assertRaisesRegex(module.NotMeasured, "gaps"):
            self.recording.force()

    def test_an_error_while_reading_ends_the_recording_and_not_klipper(self):
        self.printer.mcu.messages.append({"data": b"\0"})
        with self.assertLogs(level="ERROR"):
            self.assertEqual(self.printer.reactor.timers[0].callback(0.), self.printer.reactor.NEVER)
        self.assertTrue(self.recording.failed)
        self.assertEqual(self.printer.sent[-1], [OID, 0])


class Library:
    """vo_filament_library, which reads new entries into new objects."""

    def __init__(self):
        self.read({"QFA01": "PLA Basic", "QFB02": "PETG", "QFJ00": "My PLA"})

    def read(self, names, tags=()):
        self.names, self.tag_names = dict(names), dict(tags)
        self.library = {name: {"nozzle_temperature": ["200", "240"], "filament_vendor": "QIDI"}
                        for name in names.values()}

    def entries(self):
        return self.library

    def by_id(self, key):
        name = self.names.get(key)
        return name and {"id": key, "name": name, "entry": self.library[name]}

    def tag_filament(self, key, name):
        return self.tag_names.get((key, name))


class SavedResultsTests(unittest.TestCase):
    """A stale pressure advance or max flow would print with the wrong one, and the status and the limit take both from
    what was worked out before. After each change, they must be those a module that just started gives."""

    def setUp(self):
        curve = {"flow": [1., 8.], "extra": [.1, .3], "points": [[1., .1]], "highest": 8., "at": 1}
        flow = {"flow": 18, "least": False, "steps": [], "at": 1}
        self.variables = {
            "last_load_slot": "slot1", "filament_slot1": "QFA01", "filament_slot2": "QFB02",
            module.VARIABLE: {"QFA01": dict(curve, name="PLA Basic", temp=220), "QFB02": dict(curve, name="PETG", temp=250)},
            module.FLOW_VARIABLE: {"QFA01": dict(flow, name="PLA Basic", temp=225),
                                   "QFA01@tungsten-0.4": dict(flow, name="PLA Basic", temp=230, flow=26)}}
        self.stats = {"state": "standby", "filename": ""}
        self.objects_printed = []
        self.stepper = types.SimpleNamespace(curve=None)
        self.stepper.cmd_SET_PRESSURE_CURVE = lambda params: setattr(
            self.stepper, "curve", None if "ENABLE" in params else dict(params))
        self.extruder = types.SimpleNamespace(max_flow=0., max_flow_moves=0, extruder_stepper=self.stepper)
        self.extruder.set_max_flow = lambda flow: setattr(self.extruder, "max_flow", flow)
        self.library = Library()
        self.objects = {
            "gcode": types.SimpleNamespace(register_command=lambda *args, **kwargs: None, respond_info=lambda *args: None,
                                           create_gcode_command=lambda name, line, params: params),
            "webhooks": types.SimpleNamespace(register_endpoint=lambda *args: None),
            "save_variables": types.SimpleNamespace(allVariables=self.variables, cmd_SAVE_VARIABLE=self.save),
            "extruder": self.extruder, "vo_filament_library": self.library,
            "print_stats": types.SimpleNamespace(get_status=lambda eventtime: dict(self.stats)),
            "exclude_object": types.SimpleNamespace(get_status=lambda eventtime: {"objects": self.objects_printed})}
        self.printer = types.SimpleNamespace(
            get_reactor=Reactor, lookup_object=lambda name, default=None: self.objects.get(name, default),
            register_event_handler=lambda *args: None)
        self.curves = self.start()

    def start(self):
        return module.PressureCurve(types.SimpleNamespace(get_printer=lambda: self.printer))

    def save(self, params):
        """As vo_save_variables_fast: every variable, with the changed one, in a new dict."""
        saved = self.objects["save_variables"]
        saved.allVariables = dict(saved.allVariables, **{params["VARIABLE"]: ast.literal_eval(params["VALUE"])})

    def shown(self, curves):
        return curves.get_status(1.), curves._limit(), curves._wanted(), curves._testing(), curves._missing("QFA01")

    def test_a_change_to_anything_saved_shows_at_once(self):
        def library(names, tags=()):
            return lambda: self.library.read(names, tags)

        def printing(filename, *objects):
            def change():
                self.stats = {"state": "printing", "filename": filename}
                self.objects_printed = [{"name": name} for name in objects]
            return change
        run, names = self.curves, dict(self.library.names)
        changes = [
            ("an edit", lambda: run.cmd_EDIT(GCmd([], FILAMENT="QFA01", MAX_FLOW=12))),
            ("the edit's reset", lambda: run.cmd_EDIT(GCmd([], FILAMENT="QFA01", RESET=1))),
            ("a new measurement", lambda: run._keep("flow", "QFA01", {
                "name": "PLA Basic", "temp": 210, "flow": 20, "least": False, "steps": []})),
            ("the filament's first", lambda: run._keep("flow", "QFB02", {
                "name": "PETG", "temp": 240, "flow": 14, "least": False, "steps": []})),
            ("another hotend", lambda: run.cmd_HOTEND(GCmd([], SET="tungsten-0.4"))),
            ("a hotend added and chosen", lambda: run.cmd_HOTEND(GCmd([], NAME="Mine", SIZE=.5))),
            ("the first hotend again", lambda: run.cmd_HOTEND(GCmd([], SET="bimetal-0.4"))),
            ("the added hotend removed", lambda: run.cmd_HOTEND(GCmd([], REMOVE="own1"))),
            ("another filament loaded", lambda: self.save({"VARIABLE": "last_load_slot", "VALUE": "'slot2'"})),
            ("the first one again", lambda: self.save({"VARIABLE": "last_load_slot", "VALUE": "'slot1'"})),
            ("another name for its ID", library({**names, "QFA01": "PLA Silk"})),
            ("a name a tag gives another filament", library(
                {**names, "QFA01": "PLA Silk"}, {("QFA01", "PLA Basic"): "QFJ00"})),
            ("the first library", library(names)),
            ("a pressure advance test", printing("PA_pattern.gcode")),
            ("a print", printing("Plate 1.gcode", "BENCHY_ID_0")),
            ("a test by its object", printing("Plate 1.gcode", "pressure_advance_tower")),
            ("another print", printing("Plate 1.gcode", "BENCHY_ID_0")),
            ("a removal", lambda: run.cmd_REMOVE(GCmd([], FILAMENT="QFA01"))),
        ]
        before = self.shown(run)
        for label, change in changes:
            with self.subTest(label):
                change()
                now = self.shown(run)
                self.assertNotEqual(now, before)
                self.assertEqual(now, self.shown(self.start()))
                before = now

    def test_with_nothing_changed_what_is_saved_isnt_worked_out_again(self):
        status = self.curves.get_status(1.)
        with mock.patch.object(module.PressureCurve, "_saved", side_effect=AssertionError), \
                mock.patch.object(module.PressureCurve, "_filament_now", side_effect=AssertionError):
            again = self.curves.get_status(2.)
            self.curves._limit()
            self.curves._wanted()
        self.assertEqual(again, status)
        # What a save starts from is its own, so changing it changes nothing shown before the save.
        self.curves.flows()["QFA01"]["flow"] = 5
        self.assertEqual(self.curves.get_status(3.), status)


@unittest.skipUnless(HAS_NUMPY, "needs numpy")
class FitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fit = load_source("vo_pressure_curve_fit", EXTRAS / "pressure_curve_fit.py")

    def blocks(self, power=.6, late=lambda speed: 1.):
        """fit_block()'s answers for a hot end that stores 1.3e-6 mm for each count."""
        found = {}
        for flow in (1., 2., 4., 8., 16.):
            speed = flow / 2.4053
            gain = 100000. * power * speed ** (power - 1.)
            found[speed] = [(REST - 100000. * speed ** power, 1.3e-6 * gain * late(speed), -gain, .95)] * 3
        return found

    def test_the_curve_follows_the_forces(self):
        result = self.fit.curve(self.blocks(), REST)
        self.assertEqual((result["highest"], result["flow"][-1], result["power"]), (16., 30., .6))
        for flow, extra in zip(result["flow"], result["extra"]):
            self.assertAlmostEqual(extra, .78 * 1.3e-6 * 100000. * (flow / 2.4053) ** .6, places=4)

    def test_a_measurement_that_cannot_be_right_is_refused(self):
        few = dict(list(self.blocks().items())[:3])
        jumping = {speed: [(REST - 100000. * scale, .05, -50000., .95) for scale in (1., 2., 3.)]
                   for speed in self.blocks()}
        for found, problem in ((few, "only 3 flows"), (jumping, "didn't repeat"),
                               (self.blocks(power=1.2), "didn't grow with the flow"),
                               (self.blocks(late=lambda speed: 1. + speed), "didn't follow the extruder evenly"),
                               (self.blocks(late=lambda speed: 20.), "didn't follow the extruder evenly")):
            with self.subTest(problem), self.assertRaisesRegex(self.fit.BadMeasurement, problem):
                self.fit.curve(found, REST)

    def test_a_cut_off_or_empty_recording_says_so(self):
        for text in ("", '{"force":[1,'):
            path = temp_path("vo-pressure-curve-") / "last.jsonl"
            path.write_text(text)
            with self.assertRaises((self.fit.BadMeasurement, ValueError)):
                self.fit.analyze(path.read_text().splitlines())


if __name__ == "__main__":
    unittest.main()
