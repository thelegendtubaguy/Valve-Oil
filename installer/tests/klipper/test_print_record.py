"""The last print's power-loss record goes before another print starts (vo_print_guard, vo_print_starter). QIDI's
Moonraker keeps it when that print failed or the power went off during it, and QIDI's resume prints whichever file is in
.cache from its layer and position. The guard's module needs greenlet."""
from __future__ import annotations

import os
import sqlite3
import threading
import time
import types
import unittest

from installer.tests.helpers import temp_path
from installer.tests.klipper_fakes import CommandError, Reactor, load_extra

print_guard = load_extra("print_guard")
print_starter = load_extra("print_starter")

ROWS = [("print_state", "current_layer", "53"), ("print_state", "file_position", "900000"),
        ("ai", "enable", "0")]


class _Gcode:
    """Klipper's command table, with the commands a print starts with."""

    def __init__(self, started):
        self.gcode_help = {}
        self.commands = {name: self._start(name, started) for name in print_guard.PRINT_COMMANDS + ("M23",)}

    @staticmethod
    def _start(name, started):
        return lambda gcmd: started(name)

    def register_command(self, name, handler, desc=None):
        previous = self.commands.pop(name, None)
        if handler is not None:
            self.commands[name] = handler
        return previous


class PrintRecordTests(unittest.TestCase):
    def setUp(self):
        self.data = temp_path("vo-print-record-")
        for folder in ("config", "database", "gcodes", ".cache"):
            (self.data / folder).mkdir()
        self.database = self.data / "database/moonraker-sql.db"
        connection = self.connect()
        # QIDI's table (Moonraker's components/database.py).
        connection.execute("CREATE TABLE config (id INTEGER PRIMARY KEY AUTOINCREMENT, section TEXT NOT NULL, "
                           "key TEXT NOT NULL, value TEXT, UNIQUE(section, key))")
        connection.executemany("INSERT INTO config (section, key, value) VALUES (?, ?, ?)", ROWS)
        connection.commit()
        connection.close()
        self.reactor = Reactor()
        self.reactor.on_pause = lambda waketime: time.sleep(.001)
        self.print_stats = types.SimpleNamespace(state="standby", filename="")
        self.sdcard = types.SimpleNamespace(is_active=lambda: False, cache_dir=str(self.data / ".cache"),
                                            sdcard_dirname=str(self.data / "gcodes"))
        self.started = []
        self.gcode = _Gcode(lambda name: self.started.append((name, self.record())))
        self.objects = {"gcode": self.gcode, "print_stats": self.print_stats, "virtual_sdcard": self.sdcard}
        self.events = {}
        self.printer = types.SimpleNamespace(
            get_reactor=lambda: self.reactor, command_error=CommandError,
            get_start_args=lambda: {"config_file": str(self.data / "config/printer.cfg")},
            lookup_object=lambda name, default=None: self.objects.get(name, default),
            register_event_handler=self.events.__setitem__)
        self.guard = print_guard.PrintGuard(types.SimpleNamespace(get_printer=lambda: self.printer))
        self.objects["vo_print_guard"] = self.guard
        self.events["klippy:ready"]()

    def connect(self, **options):
        return sqlite3.connect(self.database, **options)

    def record(self):
        """The record's keys a power cut now would leave."""
        connection = self.connect()
        try:
            rows = connection.execute("SELECT section, key, value FROM config ORDER BY id").fetchall()
        finally:
            connection.close()
        self.assertIn(ROWS[2], rows, "QIDI's other settings stay")
        return [key for section, key, _ in rows if section == "print_state"]

    def run_command(self, name):
        self.gcode.commands[name](types.SimpleNamespace(error=CommandError))

    def test_the_record_is_gone_when_a_print_starts(self):
        for state in ("standby", "error", "cancelled", "complete"):
            for name in ("SDCARD_PRINT_FILE", "M24"):
                with self.subTest(state=state, command=name):
                    self.doCleanups()
                    self.setUp()
                    self.print_stats.state, self.print_stats.filename = state, "next.gcode"
                    self.run_command(name)
                    self.assertEqual(self.started, [(name, [])])

    def test_a_resumed_print_keeps_its_record(self):
        kept = ["current_layer", "file_position"]
        self.run_command("SDCARD_POWER_OFF_CONTINUES_PINT_FILE")
        # M24 on the file a resume loaded, which it names by its whole path, and with none loaded.
        self.print_stats.filename = "/home/qidi/printer_data/.cache/part.gcode"
        self.run_command("M24")
        self.print_stats.filename = ""
        self.run_command("M24")
        self.assertEqual([record for _, record in self.started], [kept] * 3)

    def test_a_refused_start_keeps_it(self):
        kept = ["current_layer", "file_position"]
        self.objects["vo_bed_dry"] = types.SimpleNamespace(drying=lambda: True, REFUSAL="drying")
        with self.assertRaisesRegex(CommandError, "drying"):
            self.run_command("SDCARD_PRINT_FILE")
        # The print's own M24 after a pause.
        del self.objects["vo_bed_dry"]
        self.print_stats.state, self.print_stats.filename = "paused", "part.gcode"
        self.run_command("M24")
        self.assertEqual((self.started, self.record()), ([("M24", kept)], kept))

    def test_the_start_waits_for_moonraker_to_let_go_of_its_database(self):
        writer = self.connect(check_same_thread=False)
        writer.execute("UPDATE config SET value = '54' WHERE key = 'current_layer'")
        release = threading.Timer(.3, writer.commit)
        release.start()
        self.run_command("SDCARD_PRINT_FILE")
        release.join()
        writer.close()
        self.assertEqual(self.started, [("SDCARD_PRINT_FILE", [])])

    def test_a_record_that_cant_be_deleted_stays_whole_and_the_print_starts(self):
        kept = ["current_layer", "file_position"]
        writer = self.connect()
        writer.execute("BEGIN IMMEDIATE")
        self.addCleanup(writer.close)
        print_guard.DATABASE_TIMEOUT, timeout = .05, print_guard.DATABASE_TIMEOUT
        self.addCleanup(setattr, print_guard, "DATABASE_TIMEOUT", timeout)
        with self.assertLogs(level="ERROR"):
            self.run_command("SDCARD_PRINT_FILE")
        self.assertEqual(self.started, [("SDCARD_PRINT_FILE", kept)])

    def test_a_printer_without_the_database_starts(self):
        os.unlink(self.database)
        self.guard.forget_record()
        self.assertFalse(self.database.exists())

    def test_a_queued_or_scheduled_start_deletes_it_before_the_file_in_the_cache(self):
        cached = self.data / ".cache/part.gcode"
        cached.write_text("G1 X1\n")
        (self.data / "gcodes/next.gcode").write_text("G1 X2\n")
        forget, seen = self.guard.forget_record, []

        def watched():
            seen.append(cached.exists())
            forget()
            seen.append(self.record())
        self.guard.forget_record = watched
        starter = print_starter.PrintStarter(self.printer)
        # A file that isn't there starts nothing.
        with self.assertRaisesRegex(CommandError, "No file named"):
            starter._fill_cache("missing.gcode")
        self.assertEqual((seen, self.record()), ([], ["current_layer", "file_position"]))
        starter._fill_cache("next.gcode")
        self.assertEqual(seen, [True, []])
        self.assertEqual(os.listdir(self.data / ".cache"), ["next.gcode"])


if __name__ == "__main__":
    unittest.main()
