"""An update takes a release from a paired printer that has it, through vo-peers, and otherwise from GitHub in the same
run (openspec/changes/archive/2026-12-27-pair-printers, install-and-update and "A release is downloaded once"). What a paired printer sends
is installed only with the checksum GitHub gave, so it can cost an update time but never its outcome. A run waits for a
printer that is still downloading, and copies, without the installer lock, which would stop prints from starting; the
hourly check's side of that is in test_source_patch_lifecycle_matrix.

vo-peers and GitHub are servers on the loopback, and the updater's clock is a fake one."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import tarfile
import threading
import types
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from installer.runtime import auto_update, peers_service, update_now, valve_oil_status
from installer.runtime.cli import resolve_runtime_paths
from installer.runtime.locking import acquire, acquire_shared
from installer.runtime.reporter import create_reporter
from installer.tests.helpers import temp_path

DAY = 24 * 3600


def archive() -> bytes:
    """A release large enough to notice how fast it arrives."""
    written = io.BytesIO()
    with tarfile.open(fileobj=written, mode="w:gz") as tar:
        for name, data in (("install.sh", b"#!/bin/sh\n"), ("release", b"new"), ("filler", os.urandom(2 << 20))):
            member = tarfile.TarInfo(f"valve-oil/{name}")
            member.size = len(data)
            tar.addfile(member, io.BytesIO(data))
    return written.getvalue()


ARCHIVE = archive()
CHECKSUM = hashlib.sha256(ARCHIVE).hexdigest()
NEWER = archive()  # published while the other is copied


class Clock:
    """time, as the updater uses it: every look at the monotonic clock takes `step` seconds."""

    def __init__(self, step: float = 0.0) -> None:
        self.now, self.step, self.slept = 1000.0, step, []
        self.meanwhile = lambda: None  # what happens during a wait

    def monotonic(self) -> float:
        self.now += self.step
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds
        self.meanwhile()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def do_GET(self) -> None:
        self.server.asked.append(self.path)
        if self.path == "/github.tar.gz":
            self.send(200, self.server.github)
        elif self.path == f"/release/{CHECKSUM}":
            answers = self.server.answers
            self.send(*(answers.pop(0) if len(answers) > 1 else answers[0]))
        elif self.path == "/github.tar.gz.sha256":
            self.send(200, f"{hashlib.sha256(self.server.github).hexdigest()}  valve-oil.tar.gz\n".encode())
        elif self.path == "/printer/info":
            self.send(200, b'{"result": {"state": "ready"}}')
        elif self.path.startswith("/printer/objects/query"):
            status = {"print_stats": {"state": self.server.printing}, "webhooks": {"state": "ready"},
                      "virtual_sdcard": {"is_active": False}, "heaters": {"available_heaters": []},
                      "idle_timeout": {"state": "Idle"}, "manual_probe": {"is_active": False},
                      "bed_screws": {"is_active": False}}
            self.send(200, json.dumps({"result": {"status": status}}).encode())
        else:
            self.send(404)

    def send(self, status: int, body: bytes = b"", length: int | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Length", str(len(body) if length is None else length))
        if self.server.keep:
            self.send_header("X-VO-Keep", "1")
        if status == 200 and self.path.startswith("/release/"):
            self.send_header("X-VO-From", json.dumps("Büro Max 4"))
        self.end_headers()
        with contextlib.suppress(ConnectionError):
            half = len(body) // 2 if self.path.startswith("/release/") else 0
            self.wfile.write(body[:half])
            if half:
                self.server.midway()
            self.wfile.write(body[half:])


class InstallDuringTheWaitTests(unittest.TestCase):
    def test_a_real_install_by_hand_runs_while_update_now_waits(self):
        """On a paired printer with this release installed, the installer itself, not a stand-in for it."""
        from installer.runtime import safety
        from installer.tests.host.commands import HostCommands
        from installer.tests.safety import scenarios, start_states

        fix = start_states.fixture("plus5")
        with fix.active():
            root = temp_path("vo-install-in-wait-") / "root"
            root.mkdir()
            start_states.build_paired(root, fix)
            printer = start_states._printer(root, fix)
            by_hand, waiting = (scenarios.Run(printer, HostCommands(root)) for _ in range(2))
            installs = []

            def meanwhile(_seconds: float) -> None:
                if not installs:
                    installs.append(True)
                    scenarios.by_id("install-plus5-paired").run(by_hand)

            answers = scenarios._release_urlopen

            def urlopen_for(run):
                answer = answers(run)

                def urlopen(request, *args, **kwargs):
                    response = answer(request, *args, **kwargs)
                    if str(getattr(request, "full_url", request)).startswith(auto_update.PEER_RELEASE_URL):
                        response.status = 202
                    return response
                return urlopen

            clock = Clock()
            fake_time = types.SimpleNamespace(**{**vars(auto_update.time), "sleep": meanwhile, "monotonic": clock.monotonic})
            with mock.patch.object(scenarios, "_release_urlopen", urlopen_for), \
                    mock.patch.object(auto_update, "time", fake_time):
                scenarios.by_id("update_now-plus5-paired").run(waiting)
            self.assertEqual(installs, [True])
            self.assertIn(update_now.CHANGED, waiting.output.getvalue())
            safety.ensure_no_recovery_sentinel(printer.paths.recovery_sentinel_path)
            self.assertFalse((root / "home/qidi/.cache/valve-oil/auto-update").exists())


class ReleaseCopyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.server.asked, self.server.answers, self.server.keep, self.server.github = [], [(404,)], True, ARCHIVE
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.server.printing, self.server.midway = "standby", lambda: None
        self.address = f"http://127.0.0.1:{self.server.server_port}"
        self.home = temp_path("vo-release-copies-")
        self.paths = resolve_runtime_paths(bundle_root=self.home / "valve-oil",
                                           environ={"VO_PRINTER_DATA_ROOT": str(self.home / "printer_data"),
                                                    "VO_MOONRAKER_URL": f"{self.address}/printer/objects/query?print_stats"})
        self.group = self.paths.printer_data_root / peers_service.GROUP_FILE
        self.group.parent.mkdir(parents=True)
        self.group.write_text("{}", encoding="utf-8")
        self.kept = self.home / auto_update.RELEASE_DIRECTORY
        self.copy = self.home / auto_update.PEER_COPY
        self.free = 5 * 10**9
        self.old_bundle()

    def old_bundle(self) -> None:
        self.paths.bundle_root.mkdir(exist_ok=True)
        (self.paths.bundle_root / "release").write_text("old", encoding="utf-8")

    def update(self, *, clock: Clock | None = None, peers: str | None = None, installer_exit: int = 0) -> Clock:
        clock = clock or Clock()
        with self.seams(clock, peers):
            with auto_update.release_wait(self.paths):
                copy = (auto_update.copy_from_paired_printer(self.paths, CHECKSUM, held=lambda: None)
                        if auto_update.paired(self.paths) else None)
                auto_update.run_latest_installer(
                    copy=copy,
                    paths=self.paths, archive_url=self.address + "/github.tar.gz", expected_checksum=CHECKSUM,
                    urlopen=auto_update.urllib.request.urlopen, environ={},
                    run=lambda *_args, **_kwargs: subprocess.CompletedProcess([], installer_exit))
        return clock

    @contextlib.contextmanager
    def seams(self, clock: Clock, peers: str | None = None):
        fake_time = types.SimpleNamespace(monotonic=clock.monotonic, sleep=clock.sleep, time=auto_update.time.time,
                                          strftime=auto_update.time.strftime, gmtime=auto_update.time.gmtime)
        with mock.patch.object(auto_update, "PEER_RELEASE_URL", (peers or self.address) + "/release/"), \
                mock.patch.object(auto_update, "time", fake_time), mock.patch.object(update_now, "time", fake_time), \
                self.disk():
            yield

    def update_now(self, meanwhile=lambda: None) -> tuple[bool, Clock]:
        """Update now, with `meanwhile` run at each step of a wait."""
        clock = Clock()
        clock.meanwhile = meanwhile
        archive = f"{self.address}/github.tar.gz"
        self.output = io.StringIO()
        with self.seams(clock):
            done = update_now.run_update_now(
                paths=self.paths, reporter=create_reporter(self.output, prefer_plain=True),
                environ={"VO_AUTO_UPDATE_ARCHIVE_URL": archive, "VO_AUTO_UPDATE_CHECKSUM_URL": f"{archive}.sha256"},
                run=lambda *_args, **_kwargs: subprocess.CompletedProcess([], 0))
        return done, clock

    def last_run(self):
        run = valve_oil_status.load_status(self.paths).run
        assert run is not None
        return run

    def disk(self):
        return mock.patch.object(auto_update.shutil, "disk_usage", lambda _path: types.SimpleNamespace(free=self.free))

    def assert_installed(self) -> None:
        self.assertEqual((self.paths.bundle_root / "release").read_text(encoding="utf-8"), "new")
        self.assertEqual(list(auto_update.staging_root(self.paths).iterdir()), [])
        self.assertFalse(self.copy.exists())

    def kept_files(self) -> list[str]:
        return sorted(path.name for path in self.kept.iterdir()) if self.kept.is_dir() else []

    def test_a_paired_printers_copy_is_installed_and_kept_for_the_others(self):
        self.server.answers = [(200, ARCHIVE)]
        self.update()
        self.assert_installed()
        self.assertEqual(self.server.asked, [f"/release/{CHECKSUM}"])
        self.assertEqual(self.kept_files(), [f"{CHECKSUM}.tar.gz"])
        self.assertEqual((self.kept / f"{CHECKSUM}.tar.gz").read_bytes(), ARCHIVE)

    def test_a_copy_that_cant_be_had_ends_with_githubs_in_the_same_run(self):
        other = ARCHIVE[:-1] + bytes([ARCHIVE[-1] ^ 1])
        # vo-peers also answers 404 while the printer that has it prints.
        for name, answer, step in (("none has it", (404,), 0), ("another checksum", (200, other), 0),
                                   ("cut off", (200, ARCHIVE[: 1 << 20], len(ARCHIVE)), 0),
                                   ("too slow", (200, ARCHIVE), 5), ("vo-peers fails", (500, b"{}"), 0)):
            with self.subTest(name):
                self.old_bundle()
                self.server.asked.clear()
                self.server.answers = [answer]
                self.update(clock=Clock(step))
                self.assert_installed()
                self.assertEqual(self.server.asked, [f"/release/{CHECKSUM}", "/github.tar.gz"])
                self.assertEqual((self.kept / f"{CHECKSUM}.tar.gz").read_bytes(), ARCHIVE)

    def test_a_copy_larger_than_any_release_is_given_up(self):
        self.server.answers = [(200, ARCHIVE)]
        with mock.patch.object(auto_update, "PEER_LARGEST_BYTES", 1 << 20):
            self.update()
        self.assert_installed()
        self.assertIn("/github.tar.gz", self.server.asked)

    def test_a_copy_that_goes_silent_is_given_up(self):
        silent = threading.Event()
        self.addCleanup(silent.set)
        self.server.answers, self.server.midway = [(200, ARCHIVE)], silent.wait
        with mock.patch.object(auto_update, "PEER_LOOK_SECONDS", 0.05), \
                mock.patch.object(auto_update, "PEER_SILENT_SECONDS", 0.2):
            self.update()
        self.assert_installed()
        self.assertIn("/github.tar.gz", self.server.asked)

    def test_a_copy_needs_room_for_itself_beside_the_free_gigabyte(self):
        self.server.answers = [(200, ARCHIVE)]
        self.free = 10**9 + len(ARCHIVE) - 1
        with mock.patch.object(auto_update.select, "select", side_effect=AssertionError("it copies")):
            self.update()
            self.assert_installed()
            self.assertIn("/github.tar.gz", self.server.asked)
            self.free += 1
            with self.assertRaisesRegex(AssertionError, "it copies"):
                self.update()

    def test_a_stopped_vo_peers_costs_nothing(self):
        self.update(peers="http://127.0.0.1:1")
        self.assert_installed()
        self.assertEqual((self.server.asked, self.kept_files()), (["/github.tar.gz"], []))

    def test_a_printer_that_was_never_paired_asks_nobody_and_keeps_nothing(self):
        self.group.unlink()
        self.update()
        self.assert_installed()
        self.assertEqual((self.server.asked, self.kept_files()), (["/github.tar.gz"], []))

    def test_an_update_waits_for_a_download_under_way_but_not_past_ten_minutes(self):
        self.server.answers = [(202,), (202,), (202,), (200, ARCHIVE)]
        clock = self.update()
        self.assert_installed()
        self.assertEqual((clock.slept, "/github.tar.gz" in self.server.asked), ([10, 10, 10], False))
        self.old_bundle()
        self.server.answers = [(202,)]
        clock = self.update()
        self.assert_installed()
        self.assertEqual((sum(clock.slept), self.server.asked[-1]), (600, "/github.tar.gz"))

    def test_update_now_waits_without_the_lock_and_takes_the_copy(self):
        free, steps = [], []

        def meanwhile() -> None:
            # Klipper's print guard takes it shared, and an install by hand alone.
            with acquire_shared(self.paths.lock_path), acquire_shared(self.paths.lock_path):
                pass
            with acquire(self.paths.lock_path):
                free.append(True)
            with auto_update.release_wait(self.paths) as alone:
                self.assertFalse(alone)
            steps.append(self.last_run().state)

        self.server.answers = [(202,), (202,), (200, ARCHIVE)]
        done, clock = self.update_now(meanwhile)
        self.assertTrue(done, self.output.getvalue())
        self.assert_installed()
        self.assertEqual((clock.slept, free, steps), ([10, 10], [True, True], ["running"] * 2))
        self.assertNotIn("/github.tar.gz", self.server.asked)
        self.assertEqual(self.last_run().state, "succeeded")

    def during_the_copy(self, happens) -> tuple[bool, list[bool]]:
        """Update now, with `happens` halfway through the copy, and whether the copy was there and the lock free then."""
        found = []

        def midway() -> None:
            deadline = auto_update.time.monotonic() + 10
            while not self.copy.exists() and auto_update.time.monotonic() < deadline:
                threading.Event().wait(0.01)
            with acquire(self.paths.lock_path):
                found.append(self.copy.exists())
            happens()

        self.server.answers, self.server.midway = [(200, ARCHIVE)], midway
        with mock.patch.object(auto_update, "PEER_PIECE_BYTES", 1 << 18):
            done, _clock = self.update_now()
        self.assertFalse(self.copy.exists())
        return done, found

    def test_a_print_started_during_the_copy_ends_it_and_nothing_is_installed(self):
        done, found = self.during_the_copy(lambda: setattr(self.server, "printing", "printing"))
        self.assertEqual((done, found), (False, [True]))
        self.assertEqual((self.paths.bundle_root / "release").read_text(encoding="utf-8"), "old")
        self.assertNotIn("/github.tar.gz", self.server.asked)
        self.assertEqual(self.kept_files(), [])

    def test_update_now_names_the_printer_it_copies_from(self):
        labels = []
        done, _found = self.during_the_copy(lambda: labels.append(self.last_run().step_label))
        self.assertTrue(done, self.output.getvalue())
        self.assertEqual(labels, ["Copying the latest Valve Oil release from Büro Max 4"])
        self.assertIn(labels[0], self.output.getvalue())
        self.assertNotIn(update_now.DOWNLOADING, self.output.getvalue())

    def test_update_now_says_it_downloads_after_a_copy_that_failed(self):
        self.server.answers = [(200, ARCHIVE[: 1 << 20], len(ARCHIVE))]
        done, _clock = self.update_now()
        self.assertTrue(done, self.output.getvalue())
        self.assertIn(update_now.DOWNLOADING, self.output.getvalue())

    def test_an_install_by_hand_during_the_copy_ends_it(self):
        done, found = self.during_the_copy(
            lambda: (self.paths.bundle_root / "release").rename(self.paths.bundle_root / "by-hand"))
        self.assertEqual((done, found), (False, [True]))
        self.assertIn(update_now.CHANGED, self.output.getvalue())
        self.assertNotIn("/github.tar.gz", self.server.asked)

    def test_a_copy_of_a_release_github_no_longer_names_isnt_installed(self):
        """Another release came out during the copy, so its checksum differs from the one read with the lock."""
        done, found = self.during_the_copy(lambda: setattr(self.server, "github", NEWER))
        self.assertEqual((done, found), (True, [True]), self.output.getvalue())
        self.assert_installed()
        self.assertIn("/github.tar.gz", self.server.asked)
        newer = hashlib.sha256(NEWER).hexdigest()
        self.assertEqual(self.kept_files(), [f"{newer}.tar.gz"])
        self.assertEqual(json.loads(auto_update.state_path(self.paths).read_text())["installed_checksum"], newer)

    def test_a_copy_a_power_cut_left_is_cleared_but_not_one_under_way(self):
        self.copy.parent.mkdir(parents=True)
        self.copy.write_bytes(b"half")
        with auto_update.release_wait(self.paths) as alone:
            self.assertTrue(alone)
            self.assertFalse(self.copy.exists())
            self.copy.write_bytes(b"under way")
            with auto_update.release_wait(self.paths) as second:
                self.assertFalse(second)
            self.assertTrue(self.copy.exists())
        self.assertFalse(self.copy.exists())

    def test_a_print_started_while_update_now_waits_goes_on_and_nothing_is_installed(self):
        def meanwhile() -> None:
            with acquire_shared(self.paths.lock_path):
                self.server.printing = "printing"

        self.server.answers = [(202,)]
        done, clock = self.update_now(meanwhile)
        self.assertEqual((done, clock.slept), (False, [10]))
        self.assertEqual((self.paths.bundle_root / "release").read_text(encoding="utf-8"), "old")
        self.assertNotIn("/github.tar.gz", self.server.asked)
        self.assertEqual(self.last_run().state, "failed")
        with auto_update.release_wait(self.paths) as alone:
            self.assertTrue(alone)

    def test_update_now_goes_to_github_while_another_run_waits(self):
        self.server.answers = [(202,)]
        with auto_update.release_wait(self.paths) as alone:
            self.assertTrue(alone)
            done, clock = self.update_now()
        self.assertEqual((done, clock.slept), (True, []))
        self.assert_installed()

    def test_update_now_lets_a_check_that_came_at_the_end_of_its_wait_finish(self):
        check = acquire_shared(self.paths.lock_path)
        steps = iter((check.__enter__, lambda: check.__exit__(None, None, None)))

        def meanwhile() -> None:
            next(steps)()

        self.server.answers = [(202,), (200, ARCHIVE)]
        done, clock = self.update_now(meanwhile)
        self.assertEqual((done, clock.slept), (True, [10, 2]))
        self.assert_installed()

    def test_an_install_by_hand_or_an_uninstall_during_the_wait_ends_it(self):
        for name in ("install", "uninstall"):
            with self.subTest(name):
                self.old_bundle()

                def meanwhile() -> None:
                    with acquire(self.paths.lock_path):
                        shutil.rmtree(self.paths.bundle_root)
                        if name == "install":
                            self.old_bundle()
                            (self.paths.bundle_root / "release").write_text("by hand", encoding="utf-8")
                        else:
                            valve_oil_status.remove_status(self.paths)
                    self.paths.lock_path.unlink()

                self.server.asked.clear()
                self.server.answers = [(202,)]
                done, clock = self.update_now(meanwhile)
                self.assertEqual((done, clock.slept), (False, [10]))
                self.assertIn(update_now.CHANGED, self.output.getvalue())
                self.assertNotIn("/github.tar.gz", self.server.asked)
                if name == "install":
                    self.assertEqual((self.paths.bundle_root / "release").read_text(encoding="utf-8"), "by hand")
                    self.assertEqual(self.last_run().message, update_now.CHANGED)
                else:  # and nothing of Valve Oil comes back
                    self.assertFalse(self.paths.bundle_root.exists())
                    self.assertFalse(valve_oil_status.status_path(self.paths).exists())
                    self.assertFalse(self.paths.lock_path.exists())

    def test_a_restart_during_the_wait_leaves_nothing_behind(self):
        class PowerCut(BaseException):
            pass

        def meanwhile() -> None:
            raise PowerCut

        self.server.answers = [(202,)]
        with self.assertRaises(PowerCut):
            self.update_now(meanwhile)
        self.assertFalse(auto_update.staging_root(self.paths).exists())
        self.assertEqual(self.kept_files(), [])
        self.server.answers = [(200, ARCHIVE)]
        done, _clock = self.update_now()
        self.assertTrue(done, self.output.getvalue())
        self.assert_installed()

    def test_nothing_unverified_is_installed_or_kept(self):
        bad = ARCHIVE + b"x"
        self.server.answers, self.server.github = [(200, bad)], bad
        with self.assertRaises(auto_update.AutoUpdateError):
            self.update()
        self.assertEqual((self.paths.bundle_root / "release").read_text(encoding="utf-8"), "old")
        self.assertEqual(self.kept_files(), [])
        self.assertEqual(list(auto_update.staging_root(self.paths).iterdir()), [])

    def test_the_archive_is_kept_only_for_paired_printers_and_with_room_for_it(self):
        self.server.keep = False
        self.update()
        self.assertEqual(self.kept_files(), [])
        self.server.keep, self.free = True, 10**9 - 1
        self.old_bundle()
        self.update()
        self.assert_installed()
        self.assertEqual(self.kept_files(), [])

    def test_a_failed_installer_puts_the_bundle_back_and_the_others_still_get_the_release(self):
        with self.assertRaises(auto_update.AutoUpdateError):
            self.update(installer_exit=1)
        self.assertEqual((self.paths.bundle_root / "release").read_text(encoding="utf-8"), "old")
        self.assertEqual(self.kept_files(), [f"{CHECKSUM}.tar.gz"])

    def test_only_the_newest_is_kept_and_none_past_7_days_or_without_room(self):
        def keep(ages: dict[str, float]) -> None:
            self.kept.mkdir(parents=True, exist_ok=True)
            for name, days in ages.items():
                (self.kept / name).write_bytes(b"archive")
                at = auto_update.time.time() - days * DAY
                os.utime(self.kept / name, (at, at))
            with self.disk():
                auto_update.prune_kept_releases(self.paths)

        keep({"a.tar.gz": 2, "b.tar.gz": 1, "c.tar.gz": 3})
        self.assertEqual(self.kept_files(), ["b.tar.gz"])
        keep({"b.tar.gz": 6.9})
        self.assertEqual(self.kept_files(), ["b.tar.gz"])
        for days in (7.1, -30):  # and one from before the clock was set back
            keep({"b.tar.gz": days})
            self.assertEqual(self.kept_files(), [])
        self.free = 10**9 - 1
        keep({"b.tar.gz": 1})
        self.assertEqual(self.kept_files(), [])
        # A link in its place is left alone, and so is what it leads to.
        outside = self.home / "elsewhere"
        outside.mkdir()
        (outside / "mine").write_text("mine", encoding="utf-8")
        self.kept.rmdir()
        self.kept.symlink_to(outside)
        keep({})
        self.assertTrue((outside / "mine").exists())


if __name__ == "__main__":
    unittest.main()
