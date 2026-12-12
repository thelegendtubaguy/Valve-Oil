from __future__ import annotations

import io
import subprocess
import unittest
from unittest import mock
from datetime import datetime, timezone
from pathlib import Path

from installer.runtime import host_reboot, messages, printer_disruption
from installer.runtime.host_reboot import (
    HostRebootError,
    arm_auto_update_reboot_followup,
    clear_host_reboot_marker,
    maybe_schedule_host_reboot,
    maybe_schedule_recommended_reboot,
    perform_scheduled_host_reboot,
    read_host_reboot_marker,
    recommend_reboot,
    schedule_reboot_after_firmware_update,
    verify_completed_host_reboot,
    write_host_reboot_marker,
)
from installer.runtime.models import RuntimePaths
from installer.runtime.reporter import PlainReporter
from installer.tests.helpers import FakeKlipperSocket, _JsonResponse, add_merged_usr, moonraker_urlopen, temp_path
from installer.runtime import boot_path, messages, zram_swap


def _printer():
    root = temp_path("host-reboot-test-")
    boot_id = root / "boot-id"
    boot_id.write_text("boot-one\n", encoding="utf-8")
    paths = RuntimePaths(
        bundle_root=root / "bundle",
        installer_root=root / "bundle/installer",
        printer_data_root=root / "printer_data",
        config_root=root / "printer_data/config",
        firmware_manifest_path=root / "firmware.json",
        moonraker_url="http://moonraker.invalid/query",
        lock_path=root / "printer_data/lock",
        recovery_sentinel_path=root / "printer_data/recovery",
        backup_root=root / "printer_data",
        boot_id_path_override=boot_id,
    )
    return root, boot_id, paths


class HostRebootTests(unittest.TestCase):
    def setUp(self):
        self.root, self.boot_id, self.paths = _printer()

    def _write_marker(self, **kwargs):
        return write_host_reboot_marker(
            self.paths,
            package_version="1.2.3",
            source=kwargs.pop("source", "interactive_install"),
            now=lambda: datetime(2026, 7, 26, 12, 0, tzinfo=timezone.utc),
            **kwargs,
        )

    def test_marker_is_cleared_only_after_successful_post_reboot_verification(self):
        self._write_marker()
        marker = read_host_reboot_marker(self.paths)
        self.assertEqual(marker.boot_id, "boot-one")
        self.assertEqual(self.paths.host_reboot_marker_path.stat().st_mode & 0o777, 0o600)

        self.boot_id.write_text("boot-two\n", encoding="utf-8")
        with self.assertRaises(HostRebootError):
            verify_completed_host_reboot(
                self.paths,
                verify_operation=lambda: (_ for _ in ()).throw(RuntimeError("failed")),
                reporter=PlainReporter(io.StringIO()),
            )
        self.assertTrue(self.paths.host_reboot_marker_path.exists())

        self.assertTrue(
            verify_completed_host_reboot(
                self.paths,
                verify_operation=lambda: None,
                reporter=PlainReporter(io.StringIO()),
            )
        )
        self.assertFalse(self.paths.host_reboot_marker_path.exists())

    def test_idle_reboot_is_delayed_and_rechecks_printer_state_before_execution(self):
        self._write_marker()
        calls: list[list[str]] = []

        def run(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0)

        self.assertTrue(
            maybe_schedule_host_reboot(
                self.paths,
                reporter=PlainReporter(io.StringIO()),
                input_stream=None,
                environ={},
                automatic=True,
                urlopen=moonraker_urlopen("standby"),
                run=run,
            )
        )
        self.assertEqual(len(calls), 1)
        self.assertIn("systemd-run", calls[0])
        self.assertIn("--on-active=5s", calls[0])
        self.assertNotIn("reboot", calls[0])

        calls.clear()
        self.assertFalse(
            perform_scheduled_host_reboot(
                self.paths,
                reporter=PlainReporter(io.StringIO()),
                environ={},
                urlopen=moonraker_urlopen("printing"),
                run=run,
            )
        )
        self.assertEqual(calls, [])

        self.assertTrue(
            perform_scheduled_host_reboot(
                self.paths,
                reporter=PlainReporter(io.StringIO()),
                environ={},
                urlopen=moonraker_urlopen("standby"),
                run=run,
            )
        )
        self.assertEqual(calls[-1][-2:], ["systemctl", "reboot"])

    def test_a_print_started_after_the_idle_check_is_never_rebooted_under(self):
        # Moonraker answered idle; a print started before the reboot command. Klipper is asked again right before
        # it, and the reboot waits for a later run.
        self._write_marker()
        klipper = FakeKlipperSocket(status={"print_stats": {"state": "printing"}, "virtual_sdcard": {"is_active": True}})
        self.addCleanup(klipper.close)
        calls: list[list[str]] = []

        def run(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0)

        stream = io.StringIO()
        with mock.patch.object(printer_disruption, "klipper_sockets", lambda paths=None: [klipper.path]):
            self.assertFalse(perform_scheduled_host_reboot(self.paths, reporter=PlainReporter(stream), environ={},
                                                           urlopen=moonraker_urlopen("standby"), run=run))
        self.assertFalse([command for command in calls if command[-2:] == ["systemctl", "reboot"]])
        self.assertIsNotNone(read_host_reboot_marker(self.paths))

    def test_a_printer_that_would_not_start_again_is_never_rebooted(self):
        # QIDI's Format External Storage replaced /sbin with a directory: no /sbin/init, so the next start would stop
        # at the boot logo. No reboot path restarts it, whoever asks.
        system = add_merged_usr(self.root / "system")
        (system / "sbin").unlink()
        (system / "sbin").mkdir()
        environ = {boot_path.SYSTEM_ROOT_ENV: str(system)}
        self._write_marker()
        recommend_reboot(self.paths)
        calls: list[list[str]] = []

        def run(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0)

        stream = io.StringIO()
        reporter = PlainReporter(stream)
        self.assertFalse(maybe_schedule_host_reboot(self.paths, reporter=reporter, input_stream=None, environ=environ,
                                                    automatic=True, urlopen=moonraker_urlopen("standby"), run=run))
        self.assertFalse(maybe_schedule_recommended_reboot(self.paths, reporter=reporter, environ=environ,
                                                           urlopen=moonraker_urlopen("standby"), run=run))
        self.assertFalse(maybe_schedule_host_reboot(self.paths, reporter=reporter, input_stream=None, environ=environ,
                                                    explicit=True, urlopen=moonraker_urlopen("standby"), run=run))
        for recommended in (False, True):
            self.assertFalse(perform_scheduled_host_reboot(self.paths, reporter=reporter, environ=environ,
                                                           recommended=recommended, require_ready=False,
                                                           urlopen=moonraker_urlopen("standby"), run=run))
        self.assertFalse(schedule_reboot_after_firmware_update(self.paths, run=run, reporter=reporter,
                                                               environ=environ))
        self.assertEqual(calls, [])
        self.assertIn(boot_path.RECOVERY_DOC_URL, stream.getvalue())

        # Put back, it reboots as before.
        (system / "sbin").rmdir()
        (system / "sbin").symlink_to("usr/sbin")
        self.assertTrue(perform_scheduled_host_reboot(self.paths, reporter=reporter, environ=environ,
                                                      urlopen=moonraker_urlopen("standby"), run=run))
        self.assertEqual(calls[-1][-2:], ["systemctl", "reboot"])

    def test_busy_unknown_or_not_ready_printer_leaves_reboot_pending(self):
        # A run that leaves Klipper halted on an error or shut down is never followed by a reboot.
        for name, urlopen in (
            ("printing", moonraker_urlopen("printing")),
            ("unknown", moonraker_urlopen(raw_payload={})),
            ("halted", _klipper_not_ready("error")),
            ("shut down", _klipper_not_ready("shutdown")),
        ):
            with self.subTest(name):
                self._write_marker()
                calls = []
                report = io.StringIO()
                self.assertFalse(
                    maybe_schedule_host_reboot(
                        self.paths,
                        reporter=PlainReporter(report),
                        input_stream=None,
                        environ={},
                        automatic=True,
                        urlopen=urlopen,
                        run=lambda command, **kwargs: calls.append(command),
                    )
                )
                self.assertEqual(calls, [])
                self.assertTrue(self.paths.host_reboot_marker_path.exists())
                if name in ("halted", "shut down"):
                    self.assertIn("The printer was not restarted: Klipper isn't ready", report.getvalue())
                    # A scheduled reboot that finds Klipper not ready when it runs is held too.
                    self.assertFalse(perform_scheduled_host_reboot(
                        self.paths, reporter=PlainReporter(io.StringIO()), environ={}, urlopen=urlopen,
                        run=lambda command, **kwargs: calls.append(command), **_Clock().seams()))
                    self.assertEqual(calls, [])

    def test_a_reboot_the_operator_approved_does_not_wait_for_klipper(self):
        self._write_marker()
        calls: list[list[str]] = []

        def run(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0)

        self.assertTrue(maybe_schedule_host_reboot(
            self.paths, reporter=PlainReporter(io.StringIO()), input_stream=None, environ={}, explicit=True,
            urlopen=_klipper_not_ready("error"), run=run))
        self.assertIn("--operator-approved", calls[-1])
        self.assertTrue(perform_scheduled_host_reboot(
            self.paths, reporter=PlainReporter(io.StringIO()), environ={}, require_ready=False,
            urlopen=_klipper_not_ready("error"), run=run))
        self.assertEqual(calls[-1][-2:], ["systemctl", "reboot"])

    def test_idle_check_reads_the_printer_again_when_klipper_goes_away_between_its_reads(self):
        # QIDI's touchscreen app restarts Klipper as it starts; a read that fails meanwhile is not the answer.
        from unittest import mock

        from installer.runtime import safety
        from installer.runtime.errors import HeaterOnError, PrinterStateError

        def flaky(targets):
            answers = moonraker_urlopen("standby", heater_targets=targets)
            failed = []

            def urlopen(request, timeout=0):
                url = getattr(request, "full_url", str(request))
                if "heater_bed" in url and not failed:
                    failed.append(url)
                    raise OSError("Klippy Disconnected")
                return answers(request, timeout=timeout)

            return urlopen

        with mock.patch.object(safety.time, "sleep"):
            with self.assertRaises(PrinterStateError):
                safety.ensure_printer_idle(self.paths.moonraker_url, urlopen=flaky({"heater_bed": 0.0}))
            self.assertEqual(
                safety.ensure_printer_idle(
                    self.paths.moonraker_url, urlopen=flaky({"heater_bed": 0.0}), wait_seconds=30.0
                ),
                "standby",
            )
            with self.assertRaises(HeaterOnError):
                safety.ensure_printer_idle(
                    self.paths.moonraker_url, urlopen=flaky({"heater_bed": 60.0}), wait_seconds=30.0
                )

    def test_auto_update_arms_followup_without_rebooting(self):
        self.paths.bundle_root.mkdir(parents=True)
        (self.paths.bundle_root / "auto-update.sh").write_text("#!/bin/sh\n", encoding="utf-8")
        self._write_marker(source="auto_update_child", auto_update_checksum_before="a" * 64)
        calls: list[list[str]] = []

        self.assertTrue(
            arm_auto_update_reboot_followup(
                self.paths,
                reporter=PlainReporter(io.StringIO()),
                run=lambda command, **kwargs: (
                    calls.append(command) or subprocess.CompletedProcess(command, 0)
                ),
            )
        )
        self.assertEqual(len(calls), 1)
        self.assertIn("systemd-run", calls[0])
        self.assertIn("--on-active=30s", calls[0])
        self.assertNotIn("reboot", calls[0])

    def test_recommended_reboot_is_scheduled_once_per_boot_and_rechecks_idle_before_rebooting(self):
        calls: list[list[str]] = []

        def run(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0)

        def schedule(state="standby"):
            report = io.StringIO()
            scheduled = maybe_schedule_recommended_reboot(
                self.paths,
                reporter=PlainReporter(report),
                environ={},
                urlopen=moonraker_urlopen(state),
                run=run,
            )
            return scheduled, report.getvalue()

        # Nothing applied, no reboot.
        self.assertEqual(schedule(), (False, ""))
        recommend_reboot(self.paths)
        # During a print the installer says to reboot and does nothing else.
        scheduled, report = schedule("printing")
        self.assertFalse(scheduled)
        self.assertIn("sudo reboot", report)
        self.assertEqual(calls, [])
        # Otherwise it reboots without asking, delayed through complete-host-reboot.
        self.assertTrue(schedule()[0])
        self.assertIn("--on-active=5s", calls[-1])
        self.assertIn("complete-host-reboot", calls[-1])
        calls.clear()
        self.assertFalse(
            perform_scheduled_host_reboot(
                self.paths, reporter=PlainReporter(io.StringIO()), environ={}, recommended=True,
                urlopen=moonraker_urlopen("printing"), run=run,
            )
        )
        self.assertEqual(calls, [])
        self.assertTrue(
            perform_scheduled_host_reboot(
                self.paths, reporter=PlainReporter(io.StringIO()), environ={}, recommended=True,
                urlopen=moonraker_urlopen("standby"), run=run,
            )
        )
        self.assertEqual(calls[-1][-2:], ["systemctl", "reboot"])
        # Any reboot satisfies the recommendation.
        self.boot_id.write_text("boot-two\n", encoding="utf-8")
        self.assertEqual(schedule(), (False, ""))
        self.assertFalse(self.paths.reboot_recommended_path.exists())

    def test_recommended_reboot_names_zram_swap_only_where_its_service_is_installed(self):
        # A kernel without swap support never gets the zram service, so the reboot can't start it there.
        system = add_merged_usr(self.root / "system")
        environ = {boot_path.SYSTEM_ROOT_ENV: str(system)}
        recommend_reboot(self.paths)

        def report():
            stream = io.StringIO()
            self.assertFalse(maybe_schedule_recommended_reboot(
                self.paths, reporter=PlainReporter(stream), environ=environ,
                urlopen=moonraker_urlopen("printing"), run=lambda command, **kwargs: None,
            ))
            return stream.getvalue()

        without = report()
        self.assertIn("systemctl reboot", without)
        self.assertNotIn("zram", without)
        unit = system / zram_swap.UNIT_FILE.lstrip("/")
        unit.parent.mkdir(parents=True, exist_ok=True)
        unit.write_text(zram_swap.UNIT_CONTENT, encoding="utf-8")
        self.assertIn(messages.REBOOT_RECOMMENDED + "\n", report())

    def test_automatic_update_reboots_only_after_klipper_has_been_idle(self):
        def klipper(*, still_for=600.0, target=0.0, print_state="standby", command="Ready", webhooks="ready"):
            return moonraker_urlopen(raw_payload={"result": {"status": {
                "heaters": {"available_heaters": ["extruder", "heater_generic heater_box1"]},
                "print_stats": {"state": print_state},
                "virtual_sdcard": {"is_active": False},
                "webhooks": {"state": webhooks},
                "idle_timeout": {"state": command},
                "toolhead": {"print_time": 1000.0, "estimated_print_time": 1000.0 + still_for},
                "extruder": {"target": 0.0},
                "heater_generic heater_box1": {"target": target},
            }}})

        calls: list[list[str]] = []

        def run(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0)

        recommend_reboot(self.paths)
        self._write_marker(source="auto_update_reconcile")
        busy = {
            "moved recently": klipper(still_for=599.0),
            "Box drying": klipper(target=50.0),
            "running a command": klipper(command="Printing"),
            "paused": klipper(print_state="paused"),
            "shut down": klipper(webhooks="shutdown"),
            "unreadable": moonraker_urlopen("standby"),
        }
        for reason, urlopen in busy.items():
            with self.subTest(reason=reason):
                self.assertFalse(maybe_schedule_recommended_reboot(
                    self.paths, reporter=PlainReporter(io.StringIO()), environ={},
                    require_klipper_idle=True, urlopen=urlopen, run=run,
                ))
                self.assertFalse(maybe_schedule_host_reboot(
                    self.paths, reporter=PlainReporter(io.StringIO()), input_stream=None, environ={},
                    automatic=True, require_klipper_idle=True, urlopen=urlopen, run=run,
                ))
                self.assertFalse(perform_scheduled_host_reboot(
                    self.paths, reporter=PlainReporter(io.StringIO()), environ={},
                    require_klipper_idle=True, urlopen=urlopen, run=run, **_Clock().seams(),
                ))
                self.assertEqual(calls, [])

        self.assertTrue(maybe_schedule_host_reboot(
            self.paths, reporter=PlainReporter(io.StringIO()), input_stream=None, environ={},
            automatic=True, require_klipper_idle=True, urlopen=klipper(), run=run,
        ))
        # The delayed reboot checks Klipper again before it runs.
        self.assertEqual(calls[-1][-3:], ["complete-host-reboot", "--plain", "--require-klipper-idle"])
        self.assertTrue(perform_scheduled_host_reboot(
            self.paths, reporter=PlainReporter(io.StringIO()), environ={},
            require_klipper_idle=True, urlopen=klipper(), run=run,
        ))
        self.assertEqual(calls[-1][-2:], ["systemctl", "reboot"])

    def test_scheduled_reboot_reads_a_printer_that_is_starting_again_for_a_few_minutes(self):
        # After a QIDI firmware update the touchscreen app restarts Klipper several times as it finds the boards.
        self._write_marker()
        calls: list[list[str]] = []

        def run(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0)

        def starting(reads_until_ready):
            unreadable, ready = moonraker_urlopen(raw_payload={}), moonraker_urlopen("standby")
            reads = []

            def urlopen(request, timeout=0):
                reads.append(request)
                return (unreadable if len(reads) <= reads_until_ready else ready)(request, timeout=timeout)

            return urlopen

        clock = _Clock()
        self.assertTrue(perform_scheduled_host_reboot(
            self.paths, reporter=PlainReporter(io.StringIO()), environ={}, urlopen=starting(5), run=run,
            **clock.seams()))
        self.assertEqual(calls[-1][-2:], ["systemctl", "reboot"])
        self.assertLess(clock.now, host_reboot.STATE_WAIT_SECONDS)

        calls.clear()
        clock = _Clock()
        report = io.StringIO()
        self.assertFalse(perform_scheduled_host_reboot(
            self.paths, reporter=PlainReporter(report), environ={}, urlopen=starting(10 ** 6), run=run,
            **clock.seams()))
        self.assertEqual(calls, [])
        self.assertGreaterEqual(clock.now, host_reboot.STATE_WAIT_SECONDS)
        self.assertIn("could not be verified", report.getvalue())
        self.assertTrue(self.paths.host_reboot_marker_path.exists())

    def test_a_firmware_update_schedules_the_reboot_its_install_needs(self):
        calls: list[list[str]] = []

        def run(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0)

        self.assertFalse(schedule_reboot_after_firmware_update(self.paths, run=run))
        self.assertEqual(calls, [])
        for pending in (recommend_reboot, lambda paths: self._write_marker(source="auto_update_child")):
            with self.subTest(pending=pending):
                pending(self.paths)
                self.assertTrue(schedule_reboot_after_firmware_update(self.paths, run=run))
                self.assertIn("systemd-run", calls[-1])
                self.assertIn("--on-active=5s", calls[-1])
                self.assertEqual(calls[-1][-2:], ["complete-host-reboot", "--plain"])



class RebootWithoutPasswordTests(unittest.TestCase):
    """The reboot an install or update schedules, and an automatic update's follow-up, get root without the qidi
    password. Arming either starts a transient unit through systemd-run, which QIDI's polkit rule lets qidi start, or
    through the root helper of a run started as root. The units start as root, so their bootstrap.py keeps a root
    helper and runs as the printer's user. sudo is never run, so a changed password, or a sudo that refuses qidi as
    the Q2's does, changes nothing."""

    # What sudo would do with what an installer run could give it, for each printer.
    PRINTERS = {
        "sudo takes QIDI's default": True,
        "password changed": False,
        "sudo refuses qidi": False,
    }

    def setUp(self):
        _, _, self.paths = _printer()
        self.paths.bundle_root.mkdir(parents=True)
        (self.paths.bundle_root / "auto-update.sh").write_text("#!/bin/sh\n", encoding="utf-8")

    def _marker(self, source):
        write_host_reboot_marker(self.paths, package_version="1.2.3", source=source)

    def test_scheduling_and_rebooting_never_use_sudo(self):
        for printer, sudo_accepts in self.PRINTERS.items():
            with self.subTest(printer):
                host = _Host(sudo_accepts)
                answers = _NoAnswers()
                report = io.StringIO()
                reporter = PlainReporter(report)

                # An install over SSH as qidi: no root helper.
                self._marker("interactive_install")
                self.assertTrue(maybe_schedule_host_reboot(
                    self.paths, reporter=reporter, input_stream=answers, environ={}, automatic=True,
                    urlopen=moonraker_urlopen("standby"), run=host.run))
                clear_host_reboot_marker(self.paths)
                recommend_reboot(self.paths)
                self.assertTrue(maybe_schedule_recommended_reboot(
                    self.paths, reporter=reporter, environ={}, urlopen=moonraker_urlopen("standby"), run=host.run))
                self.assertTrue(schedule_reboot_after_firmware_update(self.paths, run=host.run, reporter=reporter,
                                                                      environ={}))
                # An automatic update's install arms the check that reboots once Klipper has been idle.
                self._marker("auto_update_child")
                self.assertTrue(arm_auto_update_reboot_followup(self.paths, reporter=reporter, run=host.run))

                units = host.commands
                self.assertEqual(len(units), 4)
                for unit in units:
                    self.assertEqual(unit[:2], ["systemd-run", "--no-ask-password"])
                    # Started as root: no --uid and no User=, so bootstrap.py forks the root helper.
                    self.assertFalse([item for item in unit if item.startswith(("--uid", "--property=User"))])
                self.assertEqual(units[-1][-3:], ["/bin/sh", str(self.paths.bundle_root / "auto-update.sh"), "--run"])
                self.assertTrue(all("complete-host-reboot" in unit for unit in units[:3]))

                # The unit's run, started as root, reboots through its helper.
                with _helper() as helper:
                    self.assertTrue(perform_scheduled_host_reboot(
                        self.paths, reporter=reporter, environ={}, urlopen=moonraker_urlopen("standby"),
                        run=_no_run))
                self.assertEqual(helper.commands, [["systemctl", "reboot"]])
                # One a release before this armed as qidi has no helper, and reboots through polkit.
                self.assertTrue(perform_scheduled_host_reboot(
                    self.paths, reporter=reporter, environ={}, urlopen=moonraker_urlopen("standby"), run=host.run))
                self.assertEqual(host.commands[-1], ["systemctl", "reboot"])

                self.assertEqual(host.sudo, [])
                self.assertEqual(host.piped, [])
                self.assertEqual(host.stdin, [subprocess.DEVNULL] * len(host.commands))
                self.assertFalse(answers.asked)
                self.assertNotIn(messages.AUTO_UPDATE_SUDO_PASSWORD_PROMPT, report.getvalue())
                self.assertNotIn(messages.AUTO_UPDATE_SUDO_INITIAL_FAILED, report.getvalue())
                clear_host_reboot_marker(self.paths)

    def test_a_run_started_as_root_arms_through_its_helper(self):
        # The update check, Update now, a USB install, and the QIDI firmware update start as root.
        self._marker("auto_update_child")
        recommend_reboot(self.paths)
        reporter = PlainReporter(io.StringIO())
        with _helper() as helper:
            self.assertTrue(arm_auto_update_reboot_followup(self.paths, reporter=reporter, run=_no_run))
            self.assertTrue(schedule_reboot_after_firmware_update(self.paths, run=_no_run, reporter=reporter,
                                                                  environ={}))
            self.assertTrue(maybe_schedule_host_reboot(
                self.paths, reporter=reporter, input_stream=None, environ={}, automatic=True,
                require_klipper_idle=True, urlopen=_idle_klipper(), run=_no_run))
        self.assertEqual([unit[:2] for unit in helper.commands], [["systemd-run", "--no-ask-password"]] * 3)
        self.assertIn(f"--unit={host_reboot.HOST_REBOOT_FOLLOWUP_UNIT}", helper.commands[0])
        self.assertEqual(helper.commands[2][-3:], ["complete-host-reboot", "--plain", "--require-klipper-idle"])

    def test_a_refused_unit_leaves_the_reboot_pending_without_trying_sudo(self):
        # With polkit's rule removed the reboot stays pending, as it did when sudo failed, and nobody is asked.
        self._marker("auto_update_child")
        host = _Host(True, refuse_units=True)
        report = io.StringIO()
        reporter = PlainReporter(report)
        self.assertFalse(maybe_schedule_host_reboot(
            self.paths, reporter=reporter, input_stream=_NoAnswers(), environ={}, automatic=True,
            urlopen=moonraker_urlopen("standby"), run=host.run))
        self.assertFalse(arm_auto_update_reboot_followup(self.paths, reporter=reporter, run=host.run))
        self.assertFalse(perform_scheduled_host_reboot(
            self.paths, reporter=reporter, environ={}, urlopen=moonraker_urlopen("standby"), run=host.run))
        self.assertEqual((host.sudo, host.piped), ([], []))
        self.assertIn(messages.HOST_REBOOT_SCHEDULE_FAILED, report.getvalue())
        self.assertIn(messages.HOST_REBOOT_FOLLOWUP_FAILED, report.getvalue())
        self.assertIsNotNone(read_host_reboot_marker(self.paths))


class _Host:
    """A printer's commands: sudo and su answer as the printer's sudo would, and units start unless refused."""

    def __init__(self, sudo_accepts: bool, *, refuse_units: bool = False):
        self.sudo_accepts, self.refuse_units = sudo_accepts, refuse_units
        self.commands: list[list[str]] = []
        self.sudo: list[list[str]] = []
        self.piped: list[object] = []
        self.stdin: list[object] = []

    def run(self, command, **kwargs):
        command = list(command)
        if "input" in kwargs:
            self.piped.append(kwargs["input"])
        if command[0] in ("sudo", "su"):
            self.sudo.append(command)
            return subprocess.CompletedProcess(command, 0 if self.sudo_accepts else 1)
        self.commands.append(command)
        self.stdin.append(kwargs.get("stdin"))
        return subprocess.CompletedProcess(command, 1 if self.refuse_units else 0)


class _NoAnswers(io.StringIO):
    """An operator's terminal that is never asked anything."""

    asked = False

    def readline(self, *args):
        self.asked = True
        raise AssertionError("asked for a password")

    def isatty(self):
        return True


def _no_run(command, **kwargs):
    raise AssertionError(f"ran without the root helper: {command}")


class _helper:
    """A root helper for the run: host_reboot sends its commands there."""

    def __enter__(self):
        self.commands: list[list[str]] = []

        def run_as_root(command, **kwargs):
            self.commands.append(list(command))
            if "input" in kwargs:
                raise AssertionError("input sent to the root helper")
            return subprocess.CompletedProcess(command, 0)

        self._patches = [mock.patch.object(host_reboot, "root_helper_active", return_value=True),
                         mock.patch.object(host_reboot, "run_as_root", side_effect=run_as_root)]
        for patch in self._patches:
            patch.start()
        return self

    def __exit__(self, *exc):
        for patch in reversed(self._patches):
            patch.stop()
        return False


def _idle_klipper():
    return moonraker_urlopen(raw_payload={"result": {"status": {
        "heaters": {"available_heaters": ["extruder"]},
        "print_stats": {"state": "standby"},
        "virtual_sdcard": {"is_active": False},
        "webhooks": {"state": "ready"},
        "idle_timeout": {"state": "Ready"},
        "toolhead": {"print_time": 1000.0, "estimated_print_time": 1600.0},
        "extruder": {"target": 0.0},
    }}})


class _Clock:
    """time.monotonic and time.sleep for a run that waits."""

    def __init__(self):
        self.now = 0.0

    def seams(self):
        return {"sleep": self._sleep, "clock": lambda: self.now}

    def _sleep(self, seconds):
        self.now += seconds


def _klipper_not_ready(state):
    """Moonraker for a Klipper halted on an error (no print state) or shut down (print state kept)."""
    answers = moonraker_urlopen("standby") if state == "shutdown" else moonraker_urlopen(raw_payload={"result": {}})

    def urlopen(request, timeout=0):
        url = getattr(request, "full_url", str(request))
        if url.endswith("/printer/info"):
            return _JsonResponse({"result": {"state": state, "state_message": "Klipper says why", "process_id": 1}})
        return answers(request, timeout=timeout)

    return urlopen


if __name__ == "__main__":
    unittest.main()
