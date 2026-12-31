"""A print scheduled to start at a set time (vo_print_schedule): it starts at its time with the choices made for it,
once another print starts first it joins the queue instead, it survives a Klipper restart but never starts late, and a schedule dropped
without the operator leaves a notice saying why."""
from __future__ import annotations

import ast
import contextlib
import os
import shlex
import tempfile
import time
import types
import unittest

from installer.tests.klipper_fakes import CommandError, Reactor, load_extra

print_schedule = load_extra("print_schedule")
print_choice = load_extra("print_choice")
print_queue = load_extra("print_queue")

DAY = 24 * 3600.


class _Command:
    """VO_PRINT_SCHEDULE's parameters as Klipper reads them."""

    def __init__(self, **params):
        self.params = {name: str(value) for name, value in params.items()}
        self.info = []

    def get(self, name, default=None):
        return self.params.get(name, default)

    def get_int(self, name, default=None, minval=None, maxval=None):
        if name not in self.params:
            return default
        value = int(self.params[name])
        if (minval is not None and value < minval) or (maxval is not None and value > maxval):
            raise CommandError("%s out of range" % name)
        return value

    def get_float(self, name, default=None):
        if name not in self.params:
            if default is None:
                raise CommandError("Error on '%s': missing %s" % (name, name))
            return default
        return float(self.params[name])

    def error(self, message):
        return CommandError(message)

    def respond_info(self, message):
        self.info.append(message)


class _SaveVariables:
    def __init__(self, variables=None):
        self.allVariables = dict(variables or {})

    def cmd_SAVE_VARIABLE(self, gcmd):
        if "%" in gcmd.params["VALUE"]:
            raise CommandError("Unable to save variable")
        self.allVariables[gcmd.params["VARIABLE"]] = ast.literal_eval(gcmd.params["VALUE"])


class _PrintStats:
    def __init__(self):
        self.state = "standby"

    def get_status(self, eventtime):
        return {"state": self.state}


class _Printer:
    """The printer objects vo_print_schedule reads, with print_stats sending its state event as Klipper's does."""

    command_error = CommandError

    def __init__(self, reactor, gcodes, variables=None):
        self.reactor = reactor
        self.events = {}
        self.commands = {}
        self.scripts = []
        self.refusal = None
        self.shutdown = False
        self.raw = []
        self.print_stats = _PrintStats()
        self.save_variables = _SaveVariables(variables)
        self.gcode = types.SimpleNamespace(
            register_command=lambda name, func, desc=None: self.commands.__setitem__(name, func),
            create_gcode_command=lambda command, line, params: types.SimpleNamespace(params=params),
            run_script=self.run_script, run_script_from_command=self.run_script,
            get_mutex=contextlib.nullcontext, respond_raw=self.raw.append)
        self.objects = {
            "gcode": self.gcode, "print_stats": self.print_stats, "save_variables": self.save_variables,
            "virtual_sdcard": types.SimpleNamespace(
                sdcard_dirname=gcodes, cache_dir=os.path.join(os.path.dirname(gcodes), ".cache") + "/"),
            "bed_mesh": types.SimpleNamespace(get_status=lambda eventtime: {"profiles": {"cold plate": {}}}),
            "output_pin polar_cooler": object(),
            "webhooks": types.SimpleNamespace(register_endpoint=lambda path, handler: None),
        }
        for name, module in (("vo_print_choice", print_choice), ("vo_print_queue", print_queue)):
            self.objects[name] = module.load_config(types.SimpleNamespace(get_printer=lambda: self))

    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def register_event_handler(self, event, handler):
        self.events.setdefault(event, []).append(handler)

    def send_event(self, event, *args):
        for handler in self.events.get(event, []):
            handler(*args)

    def is_shutdown(self):
        return self.shutdown

    def set_state(self, state):
        old, self.print_stats.state = self.print_stats.state, state
        self.send_event("print_stats:printer_stats_changed", old, state)

    def run_script(self, script):
        self.scripts.append(script)
        if self.refusal and "SDCARD_PRINT_FILE" in script:
            raise CommandError(self.refusal)
        if "SDCARD_PRINT_FILE" in script:
            # As QIDI's virtual_sdcard, which opens the bare name in .cache.
            name = shlex.split(script.split("SDCARD_PRINT_FILE FILENAME=")[1])[0]
            if not os.path.isfile(self.objects["virtual_sdcard"].cache_dir + os.path.basename(name)):
                raise CommandError("Unable to open file")
            self.set_state("printing")


class PrintScheduleTest(unittest.TestCase):
    def setUp(self):
        self.clock = 1_800_000_000.
        print_schedule.time = types.SimpleNamespace(
            time=lambda: self.clock, strftime=time.strftime, localtime=time.localtime)
        self.addCleanup(setattr, print_schedule, "time", time)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.gcodes = os.path.join(folder.name, "gcodes")
        os.makedirs(os.path.join(self.gcodes, "parts"))
        for name in ("cube.gcode", "parts/my \"cube\".gcode", "other.gcode"):
            with open(os.path.join(self.gcodes, name), "w"):
                pass
        self.reactor = Reactor()
        self.boot()

    def boot(self, variables=None):
        """Klipper starting, with the variables saved before."""
        self.printer = _Printer(self.reactor, self.gcodes, variables)
        self.reactor.timers = []
        self.module = print_schedule.load_config(types.SimpleNamespace(get_printer=lambda: self.printer))
        self.printer.send_event("klippy:connect")
        self.printer.send_event("klippy:ready")

    def schedule(self, **params):
        gcmd = _Command(**params)
        self.printer.commands["VO_PRINT_SCHEDULE"](gcmd)
        return gcmd

    def advance(self, seconds):
        """Wall clock and Klipper's clock move on together, running each timer that comes due."""
        end = self.reactor.now + seconds
        while True:
            due = [timer for timer in self.reactor.timers if timer.waketime <= end]
            if not due:
                break
            timer = min(due, key=lambda t: t.waketime)
            step = max(0., timer.waketime - self.reactor.now)
            self.reactor.now += step
            self.clock += step
            timer.waketime = timer.callback(self.reactor.now)
        self.clock += end - self.reactor.now
        self.reactor.now = end

    def status(self):
        return self.module.get_status(self.reactor.now)

    def saved(self):
        return self.printer.save_variables.allVariables

    def test_the_print_starts_at_its_time_with_its_choices(self) -> None:
        gcmd = self.schedule(FILE="/parts/my \"cube\".gcode", AT=self.clock + 3600, SLOTS="1:16,0:3",
                             MESH_PROFILE="cold plate", POLAR_COOLER=0)
        self.assertIn("will start at", gcmd.info[0])
        self.assertEqual(self.status(), {"file": 'parts/my "cube".gcode', "at": self.clock + 3600,
                                         "joins_queue": False, "notice": None})
        self.assertEqual(self.saved()["vo_print_schedule"]["slots"], {0: 3, 1: 16})
        self.advance(3599)
        self.assertEqual(self.printer.scripts, [])
        self.advance(2)
        self.assertEqual(self.printer.scripts, ["\n".join((
            "SAVE_VARIABLE VARIABLE=value_t0 VALUE=\"'slot3'\"",
            "SAVE_VARIABLE VARIABLE=value_t1 VALUE=\"'slot16'\"",
            'VO_PRINT_CHOICE FILE="parts/my \\"cube\\".gcode" MESH_PROFILE="cold plate" POLAR_COOLER=0',
            'SDCARD_PRINT_FILE FILENAME="parts/my \\"cube\\".gcode"'))])
        self.assertEqual(self.status(), {"file": "", "at": None, "joins_queue": False, "notice": None})
        self.assertIsNone(self.saved()["vo_print_schedule"])

    def test_without_choices_only_the_file_starts(self) -> None:
        self.schedule(FILE="cube.gcode", AT=self.clock + 60)
        self.advance(61)
        self.assertEqual(self.printer.scripts, ['SDCARD_PRINT_FILE FILENAME="cube.gcode"'])

    def queued(self):
        return [entry["file"] for entry in self.printer.objects["vo_print_queue"].entries]

    def test_once_another_print_started_it_joins_the_queue_at_its_time(self) -> None:
        """The other print's part is on the bed, whether that print still runs then or ended long before."""
        for first, ended in (("printing", True), ("extracting", True), ("printing", False)):
            with self.subTest(first=first, ended=ended):
                self.boot()
                at = self.clock + 3600
                self.schedule(FILE="other.gcode", AT=self.clock + 7200)
                self.schedule(FILE="cube.gcode", AT=at, SLOTS="0:3", MESH_PROFILE="cold plate")
                self.printer.set_state(first)
                if ended:
                    self.printer.set_state("complete")
                self.assertEqual(self.status(), {"file": "cube.gcode", "at": at, "joins_queue": True, "notice": None})
                self.advance(3590)
                self.assertEqual(self.queued(), [])
                self.advance(20)
                self.assertEqual(self.queued(), ["cube.gcode"])
                entry = self.printer.objects["vo_print_queue"].entries[0]
                self.assertEqual((entry["tools"][0]["slot"], entry["mesh_profile"]), (3, "cold plate"))
                self.assertEqual(self.status()["file"], "")
                self.printer.set_state("complete")
                self.advance(DAY)
                self.assertEqual(self.printer.scripts, [])

    def test_its_time_passing_with_the_printer_off_still_queues_it(self) -> None:
        """It starts nothing, so it's never too late for the queue."""
        for saved_before_the_queue in (False, True):
            with self.subTest(saved_before_the_queue=saved_before_the_queue):
                self.boot()
                self.schedule(FILE="cube.gcode", AT=self.clock + 3600, SLOTS="0:3")
                self.printer.set_state("printing")
                saved = dict(self.saved())
                if saved_before_the_queue:
                    saved["vo_print_schedule"] = {key: value for key, value in saved["vo_print_schedule"].items()
                                                  if key != "entry"}
                self.clock += DAY
                self.boot(saved)
                self.advance(0)
                self.assertEqual(self.queued(), ["cube.gcode"])
                self.assertIsNone(self.status()["notice"])
                entry = self.printer.objects["vo_print_queue"].entries[0]
                self.assertEqual(entry["tools"][0]["slot"], None if saved_before_the_queue else 3)
                self.assertEqual(self.printer.scripts, [])

    def test_a_name_with_a_percent_sign_is_kept_through_a_restart(self) -> None:
        name = "Benchy 15% infill.gcode"
        with open(os.path.join(self.gcodes, name), "w"):
            pass
        self.schedule(FILE=name, AT=self.clock + 3600)
        self.boot(self.saved())
        self.assertEqual(self.status()["file"], name)
        self.printer.refusal = "Unable to open file"
        self.advance(3600 + print_schedule.GRACE + print_schedule.RETRY)
        self.boot(self.saved())
        self.assertEqual((self.status()["file"], self.status()["notice"]["file"]), ("", name))

        self.schedule(FILE=name, AT=self.clock + 3600)
        self.printer.set_state("printing")
        self.boot(self.saved())
        self.advance(3601)
        self.assertEqual(self.queued(), [name])

    def test_a_queue_that_cannot_be_saved_is_tried_again(self) -> None:
        self.schedule(FILE="cube.gcode", AT=self.clock + 60)
        self.printer.set_state("printing")
        queue = self.printer.objects["vo_print_queue"]
        put_first, queue.put_first = queue.put_first, lambda entry: 1 / 0
        self.advance(61)
        self.assertEqual(self.status()["file"], "cube.gcode")
        queue.put_first = put_first
        self.advance(print_schedule.RETRY)
        self.assertEqual((self.queued(), self.status()["file"]), (["cube.gcode"], ""))

    def test_cancelled_after_another_print_started_it_joins_nothing(self) -> None:
        self.schedule(FILE="cube.gcode", AT=self.clock + 60)
        self.printer.set_state("printing")
        self.schedule(CANCEL=1)
        self.advance(3600)
        self.assertEqual(self.queued(), [])

    def test_a_resume_does_not_count_as_a_print_starting(self) -> None:
        self.printer.print_stats.state = "paused"
        self.module.schedule = {"file": "cube.gcode", "at": self.clock + 60, "slots": {}, "mesh_profile": None,
                                "polar_cooler": None, "queued": False}
        self.printer.set_state("printing")
        self.assertFalse(self.status()["joins_queue"])

    def test_a_schedule_the_printer_cannot_keep_is_refused(self) -> None:
        cases = (
            ("no file", {"AT": self.clock + 60}, "FILE="),
            ("missing file", {"FILE": "gone.gcode", "AT": self.clock + 60}, "No file named gone.gcode"),
            ("passed", {"FILE": "cube.gcode", "AT": self.clock - 1}, "has passed"),
            ("too far", {"FILE": "cube.gcode", "AT": self.clock + 7 * DAY + 1}, "7 days"),
            ("slots", {"FILE": "cube.gcode", "AT": self.clock + 60, "SLOTS": "0:17"}, "SLOTS"),
            ("mesh", {"FILE": "cube.gcode", "AT": self.clock + 60, "MESH_PROFILE": "gone"}, "No saved bed mesh"),
        )
        for label, params, message in cases:
            with self.subTest(label):
                with self.assertRaisesRegex(CommandError, message):
                    self.schedule(**params)
        for state in ("printing", "paused", "extracting"):
            with self.subTest(state):
                self.printer.print_stats.state = state
                with self.assertRaisesRegex(CommandError, "print is running"):
                    self.schedule(FILE="cube.gcode", AT=self.clock + 60)
        self.assertEqual(self.status()["file"], "")
        self.assertNotIn("vo_print_schedule", self.saved())

    def test_a_new_schedule_replaces_the_last_and_cancel_drops_it(self) -> None:
        self.schedule(FILE="cube.gcode", AT=self.clock + 60)
        self.schedule(FILE="other.gcode", AT=self.clock + 120)
        self.advance(100)
        self.assertEqual(self.printer.scripts, [])
        self.schedule(CANCEL=1)
        self.advance(1000)
        self.assertEqual(self.printer.scripts, [])
        self.assertEqual(self.status(), {"file": "", "at": None, "joins_queue": False, "notice": None})
        self.assertIsNone(self.saved()["vo_print_schedule"])

    def test_one_that_cannot_be_saved_leaves_what_was_there(self) -> None:
        def fail(gcmd):
            raise CommandError("Unable to save variable")

        for before in ("", "cube.gcode"):
            with self.subTest(before=before):
                self.boot({})
                if before:
                    self.schedule(FILE=before, AT=self.clock + 60)
                status, saved = self.status(), dict(self.saved())
                self.printer.save_variables.cmd_SAVE_VARIABLE, save = fail, self.printer.save_variables.cmd_SAVE_VARIABLE
                with self.assertRaisesRegex(CommandError, "Unable to save"):
                    self.schedule(FILE="other.gcode", AT=self.clock + 30)
                self.printer.save_variables.cmd_SAVE_VARIABLE = save
                self.assertEqual((self.status(), self.saved()), (status, saved))
                self.advance(100)
                started = [script for script in self.printer.scripts if "SDCARD_PRINT_FILE" in script]
                self.assertEqual(["cube.gcode" in script for script in started], [True] if before else [])

    def test_it_survives_a_restart_and_starts_within_the_grace(self) -> None:
        self.schedule(FILE="cube.gcode", AT=self.clock + 3600)
        saved = dict(self.saved())
        self.clock += 3600 + print_schedule.GRACE - 60
        self.boot(saved)
        self.advance(0)
        self.assertEqual(self.printer.scripts, ['SDCARD_PRINT_FILE FILENAME="cube.gcode"'])

    def test_one_whose_time_passed_while_klipper_was_down_is_never_started(self) -> None:
        at = self.clock + 3600
        self.schedule(FILE="cube.gcode", AT=at)
        saved = dict(self.saved())
        self.clock += 3600 + print_schedule.GRACE + 1
        self.boot(saved)
        self.advance(3600)
        self.assertEqual(self.printer.scripts, [])
        self.assertEqual(self.status(), {"file": "", "at": None, "joins_queue": False, "notice": {
            "file": "cube.gcode", "at": at, "reason": "missed", "message": ""}})
        # The notice survives a restart until it's dismissed.
        self.boot(dict(self.saved()))
        self.assertEqual(self.status()["notice"]["reason"], "missed")
        self.schedule(DISMISS=1)
        self.assertIsNone(self.status()["notice"])
        self.assertIsNone(self.saved()["vo_print_schedule_notice"])

    def test_a_refused_start_is_tried_again_then_dropped_with_klippers_message(self) -> None:
        at = self.clock + 60
        self.schedule(FILE="cube.gcode", AT=at, POLAR_COOLER=1)
        self.printer.refusal = "Filament is drying on the bed."
        self.advance(61)
        self.assertEqual(self.printer.scripts[-1], "VO_PRINT_CHOICE CLEAR=1")
        self.assertEqual(self.status()["file"], "cube.gcode")
        # The refusal ends within the grace: the print starts then.
        self.printer.refusal = None
        self.advance(print_schedule.RETRY)
        self.assertIn("SDCARD_PRINT_FILE", self.printer.scripts[-1])
        self.assertEqual(self.status(), {"file": "", "at": None, "joins_queue": False, "notice": None})

        self.printer.set_state("complete")
        at = self.clock + 60
        self.schedule(FILE="cube.gcode", AT=at)
        self.printer.refusal = "Filament is drying on the bed."
        self.advance(60 + print_schedule.GRACE + print_schedule.RETRY)
        starts = [s for s in self.printer.scripts if "SDCARD_PRINT_FILE" in s]
        self.assertGreater(len(starts), 10)
        self.assertEqual(self.status()["notice"], {"file": "cube.gcode", "at": at, "reason": "failed",
                                                    "message": "Filament is drying on the bed."})
        self.assertIn("didn't start: Filament is drying on the bed.", self.printer.raw[-1])
        count = len(self.printer.scripts)
        self.advance(3600)
        self.assertEqual(len(self.printer.scripts), count)

    def test_klipper_stopped_at_the_time_waits_then_misses(self) -> None:
        at = self.clock + 60
        self.schedule(FILE="cube.gcode", AT=at)
        self.printer.shutdown = True
        self.advance(60 + print_schedule.GRACE + print_schedule.RETRY)
        self.assertEqual(self.printer.scripts, [])
        self.assertEqual(self.status()["notice"]["reason"], "missed")

    def test_a_clock_set_while_waiting_is_followed(self) -> None:
        self.schedule(FILE="cube.gcode", AT=self.clock + 6 * 3600)
        # The wall clock jumps forward five hours, as when the printer's clock is set.
        self.clock += 5 * 3600
        self.advance(print_schedule.LONGEST_WAIT)
        self.assertEqual(self.printer.scripts, [])
        self.advance(3600)
        self.assertEqual(len(self.printer.scripts), 1)


if __name__ == "__main__":
    unittest.main()
