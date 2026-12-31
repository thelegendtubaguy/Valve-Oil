"""Update now: the run the vo-status service starts when the operator asks Fluidd or Valve Oil UI to apply what is
waiting, whether or not automatic updates are on.

The service starts it detached, in its own session, as
`python3 -I -S ~/valve-oil/installer/runtime/bootstrap.py update-now`, and returns at once. Its progress
and result go to the pending-work status file (valve_oil_status), and its output to the service's job log.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
import urllib.request
from contextlib import ExitStack
from pathlib import Path

from . import auto_update, firmware_update, safety, valve_oil_status
from .auto_update import (KIND_ENV, selected_update_channel, record_available_build, record_fetched_release,
                          record_installed_build, release_archive_url, release_checksum_url, run_latest_installer,
                          write_state, fetch_latest_release)
from .errors import InstallerError, LockAcquisitionError
from .locking import acquire
from .models import RuntimePaths
from .reporter import create_reporter

STOPPED = "The update stopped before it finished."
CHANGED = "Another installer run changed Valve Oil while this update waited for a paired printer or copied from it."
DOWNLOADING = "Downloading the latest Valve Oil release"
# The VO screen translates it by its start (progress_step in vo_status.rs).
COPYING = "Copying the latest Valve Oil release from {printer}"
CHECK_ENDS_SECONDS = 60
# The vo-status service's id for this run's job; the status file's run carries it, so the job names its run.
JOB_ENV = "VO_STATUS_JOB"


def run_update_now(*, paths: RuntimePaths, reporter, environ: dict[str, str], urlopen=urllib.request.urlopen, run=subprocess.run) -> bool:
    """Apply everything waiting for this printer; True when it finished.

    This is the one seam between the status service and the update run. A QIDI firmware update that is recorded and
    not finished is continued, or followed while it runs, and nothing else is started. Otherwise it installs the newest
    published release, downloaded and checksum-verified exactly as an enrolled automatic update does, under the
    installer lock and only while the printer is idle; that release's installer brings the printer to the release's
    target QIDI firmware when it can update from the installed one (firmware_update.py, run kind "update_now") and
    does the board work installs do.
    """
    job = environ.get(JOB_ENV) or None
    record = None
    try:
        pending = firmware_update.load_record(paths)
        if pending is not None:
            # The firmware update's own run reports progress; this job follows it.
            if job is not None and not valve_oil_status.attach_job(paths, job):
                with acquire(paths.lock_path):
                    # A run may have started since the first attach attempt.
                    if not valve_oil_status.attach_job(paths, job):
                        record = valve_oil_status.begin_run(paths, kind="update_now", step="resume",
                                                            step_label="Continuing the firmware update", job=job,
                                                            firmware_update=pending.get("id"))
            # The firmware unit needs the installer lock itself; do not hold it while following.
            result = firmware_update.resume_firmware_update(paths=paths, reporter=reporter, environ=environ, run=run,
                                                            urlopen=urlopen)
            if result.state != firmware_update.NOT_NEEDED:
                if record is not None:  # a no-op once the firmware update's run has replaced it
                    valve_oil_status.finish_run(paths, record.id, message=result.message, state=(
                        valve_oil_status.SUCCEEDED if result.state == firmware_update.SUCCEEDED
                        else valve_oil_status.FAILED))
                return result.state == firmware_update.SUCCEEDED
            # Another release's record, dropped as nothing of it was installed: go on with the latest release.
            if record is not None:
                valve_oil_status.finish_run(paths, record.id, state=valve_oil_status.SUCCEEDED, message=result.message)
            record = None
        with ExitStack() as waiting:
            with acquire(paths.lock_path):
                record = valve_oil_status.begin_run(
                    paths, kind="update_now", step="check", step_label="Checking that the printer is idle", job=job)
                _ensure_free(paths, urlopen)
                # An automatic run that waits for a paired printer or copies goes on, and this one downloads the release.
                asks = auto_update.paired(paths) and waiting.enter_context(auto_update.release_wait(paths))
                if asks:
                    before = auto_update.installation(paths)
                else:
                    _install_latest(paths, record, reporter=reporter, environ=environ, urlopen=urlopen, run=run)
            if asks:
                # Without the lock, so a print can start and an install run during the wait for a paired printer and the copy.
                valve_oil_status.set_run_step(paths, record.id, step="download", step_label=DOWNLOADING)
                channel = selected_update_channel(paths)
                checksum, _version = fetch_latest_release(release_checksum_url(environ, channel), urlopen=urlopen)
                copy = auto_update.copy_from_paired_printer(
                    paths, checksum, urlopen=urlopen, held=lambda: auto_update.printer_held(paths, urlopen=urlopen),
                    copying=lambda name: _report_download(paths, record, reporter, COPYING.format(printer=name)))
                _ensure_same(paths, before)
                with ExitStack() as held:
                    _enter_after_check(held, paths.lock_path)
                    _ensure_same(paths, before)
                    _ensure_free(paths, urlopen)
                    _install_latest(paths, record, reporter=reporter, environ=environ, urlopen=urlopen, run=run, copy=copy)
    except InstallerError as exc:
        reporter.line(exc.message)
        # An uninstall during the wait took the status file with it.
        if record is not None and valve_oil_status.status_path(paths).exists():
            valve_oil_status.finish_run(paths, record.id, state=valve_oil_status.FAILED, message=exc.message)
        return False
    except BaseException:
        if record is not None:
            valve_oil_status.finish_run(paths, record.id, state=valve_oil_status.FAILED, message=STOPPED)
        raise
    reporter.line("The latest Valve Oil release is installed.")
    return True


def _ensure_free(paths: RuntimePaths, urlopen) -> None:
    safety.ensure_no_recovery_sentinel(paths.recovery_sentinel_path)
    safety.ensure_printer_idle(paths.moonraker_url, urlopen=urlopen)
    # Update now never installs onto a Klipper that isn't ready; ./install.sh is what may repair one.
    safety.ensure_klipper_ready(paths.moonraker_url, urlopen=urlopen)


def _report_download(paths: RuntimePaths, record, reporter, label: str) -> None:
    valve_oil_status.set_run_step(paths, record.id, step="download", step_label=label)
    reporter.line(f"{label}...")


def _ensure_same(paths: RuntimePaths, before) -> None:
    if auto_update.installation(paths) != before:
        raise InstallerError(CHANGED)


def _enter_after_check(held: ExitStack, lock_path: Path) -> None:
    """Take the installer lock, after an update check that took it during the wait, which ends within the minute."""
    give_up = time.monotonic() + CHECK_ENDS_SECONDS
    while True:
        try:
            held.enter_context(acquire(lock_path))
            return
        except LockAcquisitionError:
            if time.monotonic() >= give_up:
                raise
            time.sleep(2)


def _install_latest(paths: RuntimePaths, record, *, reporter, environ: dict[str, str], urlopen, run, copy=None) -> None:
    """Under the installer lock, on an idle printer."""
    if copy is None or copy.file is None:
        _report_download(paths, record, reporter, DOWNLOADING)
    channel = selected_update_channel(paths)
    checksum, version = fetch_latest_release(release_checksum_url(environ, channel), urlopen=urlopen)
    record_fetched_release(paths, channel, checksum, version)
    record_available_build(paths, checksum, channel)
    valve_oil_status.set_run_step(paths, record.id, step="install", step_label="Installing the latest Valve Oil release")
    reporter.line("Installing the latest Valve Oil release...")
    run_latest_installer(
        paths=paths, archive_url=release_archive_url(environ, channel), expected_checksum=checksum, urlopen=urlopen, run=run,
        environ={**environ, KIND_ENV: "update_now"}, copy=copy,
    )
    write_state(paths, checksum, channel=channel)
    record_installed_build(paths, checksum, channel)
    valve_oil_status.clear_pending(paths, kind=valve_oil_status.RELEASE)
    valve_oil_status.finish_run(paths, record.id, state=valve_oil_status.SUCCEEDED,
                                message="The latest Valve Oil release is installed.")


def main(*, argv: list[str], bundle_root: Path) -> int:
    from .cli import resolve_runtime_paths

    parser = argparse.ArgumentParser(prog="update-now", description="Apply the Valve Oil update waiting for this printer.")
    parser.add_argument("--plain", action="store_true", help="Use plain text output.")
    args = parser.parse_args(argv)
    environ = dict(os.environ)
    paths = resolve_runtime_paths(bundle_root=bundle_root, environ=environ)
    reporter = create_reporter(sys.stdout, prefer_plain=args.plain, bundle_root=bundle_root, environ=environ)
    return 0 if run_update_now(paths=paths, reporter=reporter, environ=environ) else 1
