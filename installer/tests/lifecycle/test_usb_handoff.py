"""The USB hand-off (installer/usb/): what QIDI's offline update runs from the drive, through the installer's start."""
from __future__ import annotations

import hashlib
import os
import subprocess
import unittest
import zipfile

from installer.runtime import touch_ui, update_screen
from installer.tests.helpers import snapshot_tree, temp_path
from installer.tests.usb_harness import STARTING_PNG, FakePrinter, make_bundle, moonraker
from scripts import usb_drive_image

ZIP = "QD_MAX4_ValveOil_test.zip"
DEB = usb_drive_image.deb_name("test")
SETS = [
    ("01.01.06.04_20260609", {"firmware_manifest.json": b'{"MCU": "first"}\n', "QD_MAX4_MCU_A.bin": b"first image"}),
    ("01.01.06.04_20260612", {"firmware_manifest.json": b'{"MCU": "second"}\n', "QD_MAX4_MCU_B.bin": b"second image"}),
    ("01.01.07.01", {"firmware_manifest.json": b'{"MCU": "07.01"}\n', "QD_MAX4_MCU_C.bin": b"07.01 image"}),
]


class UsbHandoffTests(unittest.TestCase):
    def printer(self, *, qidi_version: str | None = "01.01.06.04", sets=SETS, bundle=None) -> FakePrinter:
        root = temp_path("usb-handoff-")
        printer = FakePrinter(root, qidi_version=qidi_version)
        bundle = bundle or make_bundle(root / "bundle.tar.gz")
        printer_zip = usb_drive_image.printer_zip(
            printer_id="max4", zip_name=ZIP, deb=usb_drive_image.build_deb("test"), deb_file=DEB,
            bundle_sha256=hashlib.sha256(bundle.read_bytes()).hexdigest(), restore_sets=sets,
            starting_png=STARTING_PNG)
        printer.put_on_drive(ZIP, printer_zip, bundle)
        return printer

    def assert_installer_started(self, printer: FakePrinter, result) -> None:
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        options = printer.unit_options()
        self.assertTrue(any(option.startswith("--unit=valve-oil-usb-install-") for option in options), options)
        self.assertIn("--collect", options)
        self.assertTrue(any(option.startswith("--description=") for option in options), options)
        self.assertIn(f"--property=ExecStopPost=/bin/sh {printer.run_dir}/launch.sh cleanup", options)

    def test_restores_the_latest_package_of_the_installed_firmware_and_starts_the_installer(self):
        printer = self.printer()

        result = printer.offline_update(ZIP)

        self.assert_installer_started(printer, result)
        # QIDI published 01.01.06.04 twice; the later package's files are restored, and nothing of the zip is left.
        restored = {path.name: path.read_bytes() for path in printer.update.iterdir()}
        self.assertEqual(set(restored), {"qidi.deb", *SETS[1][1]})
        self.assertEqual({name: restored[name] for name in SETS[1][1]}, SETS[1][1])
        self.assertTrue(all(printer.update.joinpath(name).stat().st_mode & 0o777 == 0o644 for name in SETS[1][1]))
        self.assertEqual(printer.status["result"], "restored")
        self.assertEqual(printer.status["set"], "01.01.06.04_20260612")
        self.assertEqual(printer.status["drive"], str(printer.drive))
        self.assertEqual(printer.cached_bundle.read_bytes(), (printer.drive / "valve-oil/valve-oil.tar.gz").read_bytes())

        with moonraker("ready") as url:
            launched = printer.launch(moonraker_url=url)

        self.assertEqual(launched.returncode, 0, printer.log.read_text())
        self.assertEqual(printer.exec_arguments(), [
            "-I", "-S", str(printer.home / "valve-oil/installer/runtime/bootstrap.py"), "usb", "--drive",
            str(printer.drive)])
        self.assertTrue((printer.home / "valve-oil/install.sh").is_file())
        calls = printer.calls()
        self.assertIn(f"dpkg --purge {usb_drive_image.HANDOFF_PACKAGE}", calls)
        # Valve Oil's starting screen replaces the restarted app before anything else waits, and the installer finds
        # the app stopped for it to take over.
        self.assertLess(calls.index("systemctl stop qidi-client.service"), calls.index(f"draw {printer.run_dir}/starting.png"))
        self.assertLess(calls.index(f"draw {printer.run_dir}/starting.png"),
                        calls.index(f"dpkg --purge {usb_drive_image.HANDOFF_PACKAGE}"))
        self.assertNotIn("systemctl start qidi-client.service", calls)
        self.assertTrue(printer.touchscreen_stopped.is_file())
        sudoers = (printer.sudoers / "valve-oil-usb-install").read_text()
        self.assertIn(f"{printer.printer_data.owner()} ALL=(ALL) NOPASSWD: ALL", sudoers)
        self.assertIn(f"r {printer.sudoers}/valve-oil-usb-install",
                      (printer.tmpfiles / "valve-oil-usb-install.conf").read_text())

        # The unit's ExecStopPost, after an installer that never took the app over, starts it.
        printer.cleanup()
        self.assertFalse((printer.sudoers / "valve-oil-usb-install").exists())
        self.assertFalse((printer.tmpfiles / "valve-oil-usb-install.conf").exists())
        self.assertIn("systemctl start qidi-client.service", printer.calls())
        self.assertFalse(printer.touchscreen_stopped.exists())

    def test_the_app_comes_back_when_the_starting_screen_cannot_be_drawn_and_not_after_the_installer_took_it(self):
        for case in ("not drawn", "taken over"):
            with self.subTest(case):
                printer = self.printer()
                printer.offline_update(ZIP)
                if case == "not drawn":
                    (printer.fake / "screen-exit").write_text("1")

                with moonraker("ready") as url:
                    launched = printer.launch(moonraker_url=url)

                self.assertEqual(launched.returncode, 0, printer.log.read_text())
                self.assertIsNotNone(printer.exec_arguments())
                if case == "taken over":
                    printer.touchscreen_stopped.unlink()  # what install_screen.held does
                started = printer.calls().count("systemctl start qidi-client.service")
                self.assertEqual(started, 1 if case == "not drawn" else 0)
                printer.cleanup()
                self.assertEqual(printer.calls().count("systemctl start qidi-client.service"), started)

    def test_a_firmware_without_a_set_or_with_a_corrupt_set_restores_nothing_and_still_starts_the_installer(self):
        cases = {"no-set": "01.01.06.05", "bad-set": "01.01.07.01"}
        for expected, qidi_version in cases.items():
            with self.subTest(expected):
                printer = self.printer(qidi_version=qidi_version)
                if expected == "bad-set":
                    # The drive's copy of a file was changed after the build wrote SHA256SUMS.
                    path = printer.drive / "QD_Update" / ZIP
                    with zipfile.ZipFile(path) as archive:
                        members = {info.filename: archive.read(info) for info in archive.infolist()}
                    members["valve-oil-restore/01.01.07.01/QD_MAX4_MCU_C.bin"] = b"changed"
                    with zipfile.ZipFile(path, "w") as archive:
                        for name, data in members.items():
                            archive.writestr(name, data)

                result = printer.offline_update(ZIP)

                self.assert_installer_started(printer, result)
                self.assertEqual(sorted(path.name for path in printer.update.iterdir()),
                                 [".valve-oil-no-restore-set", "qidi.deb"])
                self.assertEqual(printer.status["result"], expected)
                self.assertTrue(printer.cached_bundle.is_file())

    def test_a_drive_without_the_firmwares_files_restores_valve_oils_copy_when_it_matches(self):
        # Issue #565: a drive older than the printer's QIDI firmware emptied the folder for good. The copy an install
        # keeps (installer/runtime/update_folder.py) puts it back, only when it is for that firmware, matches its sums,
        # and isn't reached through a symbolic link.
        files = {"firmware_manifest.json": b'{"MCU": "06.05"}\n', "QD_MAX4_MCU_D.bin": b"06.05 image"}

        def keep_copy(printer: FakePrinter, *, set_name="01.01.06.05", altered=False, link=False):
            copy = printer.printer_data / ".vo_qidi_update_folder"
            target = printer.root / "elsewhere" if link else copy
            target.mkdir(parents=True)
            for name, data in files.items():
                (target / name).write_bytes(b"altered" if altered and name != "firmware_manifest.json" else data)
            (target / "SHA256SUMS").write_text("".join(f"{hashlib.sha256(data).hexdigest()} {name}\n"
                                                       for name, data in files.items()))
            (target / "set").write_text(set_name + "\n")
            if link:
                copy.symlink_to(target)

        cases = {"restored-copy": {}, "other firmware": dict(set_name="01.01.07.01"), "altered": dict(altered=True),
                 "linked": dict(link=True)}
        for case, settings in cases.items():
            with self.subTest(case):
                printer = self.printer(qidi_version="01.01.06.05")
                keep_copy(printer, **settings)

                result = printer.offline_update(ZIP)

                self.assert_installer_started(printer, result)
                restored = {path.name: path.read_bytes() for path in printer.update.iterdir()}
                if case == "restored-copy":
                    self.assertEqual(printer.status["result"], "restored-copy")
                    self.assertEqual(printer.status["set"], "01.01.06.05")
                    self.assertEqual({name: restored[name] for name in files}, files)
                    self.assertNotIn(".valve-oil-no-restore-set", restored)
                    self.assertTrue(all(printer.update.joinpath(name).stat().st_mode & 0o777 == 0o644
                                        for name in files))
                else:
                    self.assertEqual(printer.status["result"], "no-set")
                    self.assertEqual(sorted(restored), [".valve-oil-no-restore-set", "qidi.deb"])

    def test_a_launch_that_fails_leaves_the_app_running_and_its_log_on_the_drive(self):
        root = temp_path("usb-handoff-bundles-")
        bundle = make_bundle(root / "bundle.tar.gz")
        cases = {
            "app never restarted": dict(restarted=False),
            "unsafe bundle": dict(bundle=make_bundle(root / "link.tar.gz", symlink="valve-oil/link")),
            "bundle outside its folder": dict(bundle=make_bundle(root / "outside.tar.gz", {
                "valve-oil/install.sh": b"", "other/file": b""})),
            "bundle changed after the copy": dict(tamper=True),
        }
        for case, settings in cases.items():
            with self.subTest(case):
                printer = FakePrinter(temp_path("usb-launch-"))
                printer.stage_launch(settings.get("bundle", bundle))
                if settings.get("tamper"):
                    printer.cached_bundle.write_bytes(b"changed")

                with moonraker("ready") as url:
                    launched = printer.launch(moonraker_url=url, restarted=settings.get("restarted", True))

                self.assertNotEqual(launched.returncode, 0)
                self.assertIsNone(printer.exec_arguments())
                self.assertIn("systemctl start qidi-client.service", printer.calls())
                self.assertFalse(printer.touchscreen_stopped.exists())
                self.assertFalse((printer.sudoers / "valve-oil-usb-install").exists())
                self.assertFalse((printer.home / "valve-oil").exists())
                logs = list((printer.drive / "valve-oil/logs").iterdir())
                self.assertEqual(len(logs), 1)
                self.assertIn("FAILED", logs[0].read_text())

    def test_a_q2_gets_its_update_folder_back_and_starts_the_installer(self):
        for qidi_version, expected in (("01.01.06.04", "restored"), ("01.01.06.05", "no-set")):
            with self.subTest(expected):
                root = temp_path("usb-q2-")
                printer = FakePrinter(root, printer_id="q2", system_package="qd-q2-system", qidi_version=qidi_version,
                                      framebuffer=(480, 272))
                bundle = make_bundle(root / "bundle.tar.gz")
                printer.put_on_drive(ZIP, usb_drive_image.printer_zip(
                    printer_id="q2", zip_name=ZIP, deb=usb_drive_image.build_deb("test"), deb_file=DEB,
                    bundle_sha256=hashlib.sha256(bundle.read_bytes()).hexdigest(), restore_sets=SETS,
                    starting_png=STARTING_PNG), bundle)

                self.assert_installer_started(printer, printer.offline_update(ZIP))
                self.assertEqual(printer.status["result"], expected)
                with moonraker("ready") as url:
                    launched = printer.launch(moonraker_url=url)

                self.assertEqual(launched.returncode, 0, printer.log.read_text())
                self.assertIn("the touchscreen is 480x272", printer.log.read_text())
                self.assertEqual(printer.exec_arguments()[2:], [
                    str(printer.home / "valve-oil/installer/runtime/bootstrap.py"), "usb", "--drive",
                    str(printer.drive)])
                self.assertEqual(expected == "restored", (printer.update / "firmware_manifest.json").is_file())
                # Without the files, the installer finds the hand-off's marker and says how to get them back.
                self.assertEqual(expected == "no-set", (printer.update / ".valve-oil-no-restore-set").is_file())

    def test_the_starting_screen_is_drawn_shrunk_on_the_q2s_touchscreen(self):
        printer = FakePrinter(temp_path("usb-q2-screen-"), framebuffer=(480, 272))
        printer.stage_launch(make_bundle(temp_path("usb-q2-bundle-") / "bundle.tar.gz"))
        starting = touch_ui.starting_screen(where="QIDI Q2", footer="Valve Oil 26.12.1.1 · USB installer")
        (printer.run_dir / "starting.png").write_bytes(starting)
        (printer.fake / "fb0").write_bytes(bytes(480 * 272 * 4))

        with moonraker("ready") as url:
            launched = printer.launch(moonraker_url=url, VO_USB_SCREEN_PYTHON=str(printer.bin / "screen-python"))

        self.assertEqual(launched.returncode, 0, printer.log.read_text())
        self.assertIn("showing the starting screen", printer.log.read_text())
        self.assertNotIn("systemctl start qidi-client.service", printer.calls())
        picture = b"".join(update_screen.decode_png(starting))
        shrunk = update_screen.shrink(picture, 800, 480)
        expected = bytearray(picture[:3] * (480 * 272))
        for row in range(270):
            expected[((1 + row) * 480 + 15) * 3:((1 + row) * 480 + 465) * 3] = shrunk[row * 1350:(row + 1) * 1350]
        data = (printer.fake / "fb0").read_bytes()
        self.assertEqual(len(data), 480 * 272 * 4)
        shown = bytearray(480 * 272 * 3)
        shown[0::3], shown[1::3], shown[2::3] = data[2::4], data[1::4], data[0::4]
        self.assertEqual(bytes(shown), bytes(expected))

    def test_a_touchscreen_of_another_size_is_refused_before_anything_changes(self):
        bundle = make_bundle(temp_path("usb-screen-bundle-") / "bundle.tar.gz")
        refused = {(272, 480): "Nothing was changed", (1024, 600): "QIDI's update folder was left empty"}
        for size in ((272, 480), (1024, 600), (800, 480), (480, 800), (480, 272)):
            with self.subTest(size=size):
                printer = FakePrinter(temp_path("usb-screen-"), framebuffer=size)
                printer.stage_launch(bundle)
                if size == (1024, 600):
                    (printer.cached_bundle.parent / "restore").write_text("result=no-set\n", encoding="utf-8")
                if os.geteuid() == 0:
                    # On a printer, printer_data belongs to the printer's user, whom the launcher gives sudo.
                    os.chown(printer.printer_data, 65534, 65534)
                before = snapshot_tree(printer.root)

                with moonraker("ready") as url:
                    launched = printer.launch(moonraker_url=url)

                if size not in refused:
                    self.assertEqual(launched.returncode, 0, printer.log.read_text())
                    self.assertEqual(printer.exec_arguments()[2:], [
                        str(printer.home / "valve-oil/installer/runtime/bootstrap.py"), "usb", "--drive",
                        str(printer.drive)])
                    continue
                self.assertNotEqual(launched.returncode, 0)
                self.assertIsNone(printer.exec_arguments())
                self.assertIn(f"the touchscreen is {size[0]}x{size[1]}, a size or pixel format the USB installer can't "
                              f"draw on: it runs on 800x480, 480x800, and 480x272 touchscreens; install Valve Oil over "
                              f"SSH instead. {refused[size]}",
                              printer.log.read_text())
                # Nothing on the printer or the drive changed but the logs; the launcher's own run folder is gone,
                # and so is what the package install left: its dpkg record, the bundle it copied, and its status file.
                logs = list((printer.drive / "valve-oil/logs").iterdir())
                self.assertEqual(len(logs), 1)
                after = snapshot_tree(printer.root)
                copied = printer.cached_bundle.relative_to(printer.root).as_posix()
                left = {copied, copied.rsplit("/", 1)[0] + "/restore"}
                self.assertLessEqual(left, set(before))
                self.assertFalse(left & set(after))
                self.assertFalse((printer.home / ".cache/valve-oil").exists())
                unchanged = {name for name in before if not name.startswith(("fake/", "run/")) and name not in left}
                self.assertEqual({name: after.get(name) for name in unchanged},
                                 {name: before[name] for name in unchanged})
                added = {name for name in after if name not in before and not name.startswith("fake/")}
                self.assertEqual(added, {printer.log.relative_to(printer.root).as_posix(),
                                         logs[0].relative_to(printer.root).as_posix()})
                self.assertIn(f"dpkg --purge {usb_drive_image.HANDOFF_PACKAGE}", printer.calls())

    def test_a_start_from_the_vo_screen_stops_whichever_app_runs_and_skips_qidis_steps(self):
        root = temp_path("usb-start-bundles-")
        bundle = make_bundle(root / "bundle.tar.gz")
        printer = FakePrinter(temp_path("usb-start-"))
        printer.stage_start(bundle)

        with moonraker("ready") as url:
            # No app restart to wait for: the invocation never changes.
            launched = printer.launch(moonraker_url=url, restarted=False)

        self.assertEqual(launched.returncode, 0, printer.log.read_text())
        self.assertEqual(printer.exec_arguments(), [
            "-I", "-S", str(printer.home / "valve-oil/installer/runtime/bootstrap.py"), "usb", "--drive",
            str(printer.drive)])
        calls = printer.calls()
        stop = "systemctl stop vo-screen.service qidi-client.service"
        self.assertIn(stop, calls)
        self.assertLess(calls.index(stop), calls.index(f"draw {printer.run_dir}/starting.png"))
        self.assertFalse(any(call.startswith("dpkg") for call in calls), calls)
        self.assertFalse(any(call.startswith("systemctl start") for call in calls), calls)
        self.assertTrue(printer.touchscreen_stopped.is_file())

        # The installer never took the app over: the cleanup starts the chosen app, whichever it is.
        printer.cleanup()
        self.assertIn("systemctl start vo-screen.service", printer.calls())
        self.assertIn("systemctl start qidi-client.service", printer.calls())
        self.assertFalse(printer.touchscreen_stopped.exists())

    def test_a_start_from_the_vo_screen_that_fails_starts_the_app_and_leaves_its_log_on_the_drive(self):
        root = temp_path("usb-start-bundles-")
        bundle = make_bundle(root / "bundle.tar.gz")
        for case in ("not drawn", "bundle changed after the copy"):
            with self.subTest(case):
                printer = FakePrinter(temp_path("usb-start-"))
                printer.stage_start(bundle, sha256="0" * 64 if case != "not drawn" else None)
                if case == "not drawn":
                    (printer.fake / "screen-exit").write_text("1")

                with moonraker("ready") as url:
                    launched = printer.launch(moonraker_url=url, restarted=False)

                calls = printer.calls()
                self.assertIn("systemctl start vo-screen.service", calls)
                self.assertFalse(printer.touchscreen_stopped.exists())
                if case == "not drawn":
                    # The installer still starts, and takes the app over itself.
                    self.assertEqual(launched.returncode, 0, printer.log.read_text())
                    self.assertIsNotNone(printer.exec_arguments())
                    continue
                self.assertNotEqual(launched.returncode, 0)
                self.assertIsNone(printer.exec_arguments())
                self.assertFalse((printer.home / "valve-oil").exists())
                self.assertFalse((printer.sudoers / "valve-oil-usb-install").exists())
                logs = list((printer.drive / "valve-oil/logs").iterdir())
                self.assertEqual(len(logs), 1)
                self.assertIn("does not match the zip's pin", logs[0].read_text())


if __name__ == "__main__":
    unittest.main()
