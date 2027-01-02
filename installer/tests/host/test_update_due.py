"""The timer starts auto-update.sh every hour. A check took 6.3 s of CPU on a Plus 5, and most hours found nothing to do, so
auto-update.sh starts one only when it is due, by what the last check left (update_due.py)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import unittest

from installer.runtime import auto_update, closed_loop_firmware, update_due, update_window
from installer.runtime.cli import resolve_runtime_paths
from installer.runtime.manifest import load_manifest
from installer.runtime.naming import BUNDLE_ROOT_NAME
from installer.runtime.state_file import state_paths
from installer.tests.helpers import REPO_ROOT, build_env, temp_path

HOUR = 3600
# When the last check began.
BEGAN = 1_798_539_600


class UpdateDueTests(unittest.TestCase):
    def setUp(self):
        self.home = temp_path("vo-update-due-")
        self.data = self.home / "printer_data"
        (self.data / "config").mkdir(parents=True)
        self.bundle = self.home / BUNDLE_ROOT_NAME
        (self.bundle / "installer/runtime").mkdir(parents=True)
        (self.bundle / "installer/runtime/bootstrap.py").write_text("")
        shutil.copy(REPO_ROOT / "installer/release/auto-update.sh", self.bundle)
        self.boot = self.home / "boot_id"
        self.boot.write_text("0b1e-1\n")
        self.paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ=build_env(
            self.data, moonraker_url="http://moonraker.invalid") | {"VO_BOOT_ID_PATH": str(self.boot)})
        self.now, self.hour, self.printer = BEGAN, 10, "standby"
        self.tools = self.home / "bin"
        self.tools.mkdir()
        for name, does in (("python3", 'echo "ran $*"'),
                           ("wget", 'echo "{\\"status\\": {\\"print_stats\\": {\\"state\\": \\"$PRINTER\\"}}}"'),
                           ("date", 'case $1 in +%s) echo "$NOW";; +%H) echo "$HOUR";; esac')):
            (self.tools / name).write_text(f"#!/bin/sh\n{does}\n")
            (self.tools / name).chmod(0o755)
        # The installed state and its copy.
        self.states = state_paths(self.data / load_manifest(REPO_ROOT / "installer/package.yaml").state_file)
        for state in self.states:
            self.write(state)

    def write(self, name, text="1\n"):
        """A file of the printer's, from an hour before the last check."""
        path = self.data / name
        path.write_text(text)
        os.utime(path, (BEGAN - HOUR,) * 2)
        return path

    def checks(self, after=HOUR, *arguments, timer=True, hour=None):
        """Whether the timer's run so long after the last check starts one."""
        environ = {"PATH": f"{self.tools}:/usr/bin:/bin", "NOW": str(BEGAN + int(after)), "PRINTER": self.printer,
                   "HOUR": f"{self.hour if hour is None else hour:02d}", "VO_BOOT_ID_PATH": str(self.boot)}
        if timer:
            environ[auto_update.IF_DUE_ENV] = "1"
        result = subprocess.run(["/bin/sh", str(self.bundle / "auto-update.sh"), "--run", *arguments], env=environ,
                                capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return result.stdout != ""

    def recorded(self, *, left=False):
        update_due.record(self.paths, began=BEGAN + .7, left=left)

    def test_the_whole_check_runs_as_often_as_the_operator_chose(self):
        self.recorded()
        self.assertEqual([hour for hour in range(1, 8) if self.checks(hour * HOUR)], [6, 7])
        # The timer's runs drift, so one a few minutes early counts.
        self.assertTrue(self.checks(6 * HOUR - 300))
        for hours in (1, 24):
            self.write(update_window.SETTINGS_FILE, '{"check_hours": %d}' % hours)
            self.recorded()
            self.assertFalse(self.checks(hours * HOUR - 900))
            self.assertTrue(self.checks(hours * HOUR))

    def test_a_check_someone_asks_for_runs_at_once(self):
        self.recorded()
        self.assertTrue(self.checks(60, timer=False))
        self.assertTrue(self.checks(60, "--check-only", timer=False))

    def test_the_first_run_after_a_start_an_install_or_a_failed_check_is_a_whole_one(self):
        self.assertTrue(self.checks(300), "no check has been through")
        self.recorded()
        self.assertFalse(self.checks(300))
        update_due.forget(self.paths)
        self.assertTrue(self.checks(300), "the last one failed")
        self.recorded()
        for state in self.states:
            os.utime(state, (BEGAN + 60,) * 2)
            self.assertTrue(self.checks(300), "Valve Oil was installed")
            self.write(state)
        self.states[1].unlink()
        self.assertTrue(self.checks(300), "QIDI's firmware package emptied the config folder")
        self.write(self.states[1])
        self.assertFalse(self.checks(300))
        self.boot.write_text("0b1e-2\n")
        self.assertTrue(self.checks(300), "the printer started again")

    def test_a_motor_driver_that_waits_for_its_firmware_is_due_every_hour(self):
        # Automatic updates are off, and a window would be closed: X and Y don't home until the driver has it.
        self.write(update_window.SETTINGS_FILE, '{"window": {"start": 2, "end": 5}}')
        self.recorded()
        self.assertFalse(self.checks())
        self.write(closed_loop_firmware.UNFINISHED_FILE, '{"admitted": {"y": {}}, "verified": []}\n')
        self.assertTrue(self.checks())
        for state in ("printing", "paused"):
            self.printer = state
            self.assertFalse(self.checks())
        self.printer = "standby"
        # It was sent it in this boot, or in the one before.
        for boot, due in (("0b1e-1", False), ("0b1e-0", True)):
            self.write(closed_loop_firmware.UNFINISHED_FILE, json.dumps(
                {"admitted": {"y": {}}, "verified": [], "boot": boot}) + "\n")
            self.assertEqual(self.checks(), due)

    def test_a_file_it_cant_read_or_a_clock_set_back_is_due(self):
        self.recorded()
        self.assertTrue(self.checks(-60))
        for text in ("", "0b1e-1\n", "0b1e-1 0 0 x y 0 any any\n", "0b1e-1 0 0 5\n"):
            with self.subTest(text=text):
                update_due.path(self.paths).write_text(text)
                self.assertTrue(self.checks())

    def test_changing_the_updates_settings_is_seen_within_the_hour(self):
        for name in (auto_update.ENROLLMENT_FILE, auto_update.EXPERIMENTAL_FILE):
            for present in (True, False):
                with self.subTest(name=name, turned="on" if present else "off"):
                    self.recorded()
                    self.assertFalse(self.checks())
                    self.write(name) if present else (self.data / name).unlink()
                    self.assertTrue(self.checks())
        self.recorded()
        # Also one saved while the check ran, which had read the old settings.
        settings = self.write(update_window.SETTINGS_FILE, '{"check_hours": 24}')
        os.utime(settings, (BEGAN + 2,) * 2)
        self.assertTrue(self.checks())

    def test_a_waiting_update_is_tried_every_hour_in_its_window_while_nothing_prints(self):
        self.write(auto_update.ENROLLMENT_FILE)
        self.recorded(left=True)
        self.assertTrue(self.checks())
        for self.printer in ("printing", "paused"):
            self.assertFalse(self.checks())
            self.assertTrue(self.checks(6 * HOUR), "the chosen time is up")
        for self.printer in ("complete", ""):  # "" stands for a Moonraker that doesn't answer
            self.assertTrue(self.checks())
        for (start, end), inside in (((2, 5), {2, 3, 4}), ((22, 4), {22, 23, 0, 1, 2, 3}), ((0, 9), set(range(9)))):
            with self.subTest(start=start, end=end):
                update_window.set_window(self.paths, update_window.Window(start, end))
                os.utime(self.data / update_window.SETTINGS_FILE, (BEGAN - HOUR,) * 2)
                self.recorded(left=True)
                self.assertEqual({hour for hour in range(24) if self.checks(hour=hour)}, inside)
                self.recorded(left=False)
                self.assertFalse(self.checks(hour=start))

    def test_the_timers_runs_say_so(self):
        self.assertIn(f"Environment={auto_update.IF_DUE_ENV}=1\n", auto_update.SERVICE_CONTENT)


if __name__ == "__main__":
    unittest.main()
