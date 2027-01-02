"""When the timer runs the whole update check again.

vo-auto-update.timer starts auto-update.sh every hour. A check takes seconds of CPU, and most hours it has nothing to do, so
the unit marks its run (IF_DUE_ENV) and auto-update.sh first looks at the file a check leaves here, without starting
Python. The check runs when:

- the time the operator chose between checks (update_window.CHECK_HOURS) is up,
- there is no file, as after a check that failed, found another run going, or installed something,
- the printer has started since, Valve Oil was installed since, or a setting of the updates changed since, or
- automatic updates are on and the last check left something to do: an update that waits for the update window or an idle
  printer, or a reboot. It then runs every hour inside the window while no print runs, as every check did before, or
- a Max 4's motor driver waits for its firmware (closed_loop_firmware.finish_driver_firmware) and wasn't sent it in this
  boot. It then runs every hour while no print runs, with automatic updates on or off.

A check someone asks for runs whenever they ask. The file is one line, which auto-update.sh reads: the boot it was written
in, whether automatic updates were on, whether experimental ones were, when the check began, when the next one is due,
whether something is left, and the update window's hours, or any. Its own time is when the check began, so a setting
changed while the check ran is newer.
"""
from __future__ import annotations

import os
from contextlib import suppress
from pathlib import Path

from . import auto_update, host_reboot, update_window, valve_oil_status
from .fs_atomic import atomic_write_text
from .naming import CACHE_DIRECTORY

FILE = f"{CACHE_DIRECTORY}/next-check"
# A check is due a little after release_check_due says so, whose time counts from GitHub's answer, not from the check's
# beginning. Otherwise one could run without asking GitHub, and the next would come a whole interval later.
ANSWER_SECONDS = 2 * 60


def path(paths) -> Path:
    return paths.printer_data_root.parent / FILE


def forget(paths) -> None:
    """The timer's next run is a whole check."""
    with suppress(OSError):
        path(paths).unlink()


def record(paths, *, began: float, left: bool) -> None:
    """A check that began then has ended, with or without something left to do."""
    settings = update_window.load_settings(paths)
    window = settings.window
    try:
        boot = host_reboot.current_boot_id(paths)
        fields = (boot, int(auto_update.auto_update_enrolled(paths)), int(auto_update.experimental_updates(paths)),
                  int(began), int(began) + settings.check_hours * 3600 - auto_update.DUE_SLACK_SECONDS + ANSWER_SECONDS,
                  int(left),
                  "any" if window is None else window.start, "any" if window is None else window.end)
        path(paths).parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path(paths), " ".join(map(str, fields)) + "\n", mode=0o644)
        os.utime(path(paths), (int(began) - 1,) * 2)
    except (OSError, host_reboot.HostRebootError):
        forget(paths)


def something_left(paths) -> bool:
    """Whether an automatic run that did all it could still has something to do."""
    return bool(valve_oil_status.load_status(paths).pending) or host_reboot.reboot_pending(paths) \
        or paths.restart_marker_path.exists()
