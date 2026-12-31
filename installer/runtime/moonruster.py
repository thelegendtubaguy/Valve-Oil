"""moonruster.sh: Moonruster, a Moonraker server written in Rust, in place of QIDI's Moonraker, for operators who try it.

It is off unless the operator turns it on, and then nothing of it is on the printer outside this package. On, one
drop-in for moonraker.service runs the launcher (installer/system/vo_moonraker_launch.py), which becomes Moonruster or
QIDI's Moonraker and goes back to QIDI's by itself. The launcher and the program are in a root-owned folder of
DIRECTORY named for their content, so the drop-in, renamed into place once they are on storage, changes both at once,
and a power cut leaves the server the printer had or the new one. The drop-in is the operator's choice. Installs and
updates bring it to this package's program (refresh), and uninstall removes everything (remove).

QIDI's Moonraker keeps Valve Oil's changes to it either way, as the launcher can go back to it at any start.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import closing, suppress
from pathlib import Path

from . import printer_disruption, safety
from .addons_cli import _host_allowed
from .errors import ActivePrintError, InstallerError, PrinterStateError
from .fs_atomic import fsync_directory
from .interaction import confirm_yes
from .legacy_manual_install import install_started_path
from .process_restart import server_info_url
from .sudo import authenticate_sudo, run_sudo_or_raise
from .system_optimizations import SYSTEM_JOURNAL
from .touchscreen import system_root

SERVICE = "moonraker.service"
DIRECTORY = "/usr/local/lib/vo-moonruster"
DROPIN_FILE = f"/etc/systemd/system/{SERVICE}.d/vo-moonruster.conf"
UNIT_FILES = tuple(f"{folder}/{SERVICE}" for folder in ("/etc/systemd/system", "/lib/systemd/system"))
SYSTEM = Path(__file__).resolve().parents[1] / "system"
# scripts/build_moonruster.py builds it into the bundle.
PROGRAM = SYSTEM / "moonruster/moonruster"
LAUNCHER = SYSTEM / "vo_moonraker_launch.py"
NOTE = ".vo_moonruster.json"
DATABASE = "database/moonraker-sql.db"
DATABASE_COPY = ".vo_moonruster_database.db"
PARTIAL = ".partial"
ANSWER_SECONDS = 120
DROPIN = """\
# vo:moonruster
# Starts Moonruster in place of QIDI's Moonraker, or QIDI's when Moonruster doesn't run. Made by Valve Oil's
# moonruster.sh, and removed by `moonruster.sh off`.
[Service]
NotifyAccess=main
ExecStart=
ExecStart={launcher} start {sha256} {command}
ExecStopPost={launcher} stopped
"""


class MoonrusterError(InstallerError):
    pass


def run_moonruster(*, paths, reporter, action: str, environ: dict[str, str], input_stream=None, **seams) -> int:
    """`moonruster.sh on|off|status`. The caller holds the installer's lock for on and off."""
    if action == "status":
        for line in status_lines(paths, system_root(environ), seams.get("run", subprocess.run)):
            reporter.line(line)
        return 0
    if install_started_path(paths).exists() or (paths.printer_data_root / SYSTEM_JOURNAL).exists():
        raise MoonrusterError("An install of Valve Oil didn't finish. Run ./install.sh first.")
    switch = _Switch(paths, reporter=reporter, environ=environ, input_stream=input_stream, **seams)
    if action == "on":
        switch.turn_on()
    else:
        switch.refuse_during_print()
        if switch.turn_off():
            reporter.line("Moonruster is off, and QIDI's Moonraker runs.")
    return 0


def refresh(*, paths, reporter, environ: dict[str, str], input_stream=None, **seams) -> None:
    """After an install or update: this package's program and launcher, for an operator who has Moonruster on."""
    if not _host_allowed(paths, environ):
        return
    switch = _Switch(paths, reporter=reporter, environ=environ, input_stream=input_stream, **seams)
    if not switch.is_on():
        return
    try:
        if switch.put_in_place():
            reporter.line("Updated Moonruster. Restarting Moonraker...")
            switch.restart()
    except (InstallerError, OSError) as exc:
        reporter.line(f"Warning: Moonruster was not updated. {exc}")


def remove(*, paths, reporter, environ: dict[str, str], input_stream=None, **seams) -> None:
    """Uninstall: QIDI's Moonraker, with nothing of Moonruster left."""
    if not _host_allowed(paths, environ):
        return
    _Switch(paths, reporter=reporter, environ=environ, input_stream=input_stream, **seams).turn_off()
    for name in (DATABASE_COPY, DATABASE_COPY + PARTIAL):
        (paths.printer_data_root / name).unlink(missing_ok=True)


def status_lines(paths, root: Path, run) -> list[str]:
    if not _at(root, DROPIN_FILE).exists():
        return ["Moonruster is off. QIDI's Moonraker is this printer's Moonraker."]
    note = _note(paths)
    fell_back = note.get("fell_back")
    if fell_back:
        lines = [f"Moonruster is on, but QIDI's Moonraker runs since {fell_back['at']}. {fell_back['reason']}",
                 "Run ./moonruster.sh on to try Moonruster again."]
    else:
        lines = ["Moonruster is on and runs." if note.get("running") == "moonruster" else
                 "Moonruster is on and hasn't started yet."]
    active = run(["systemctl", "is-active", SERVICE], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    if active.stdout.strip() not in ("active", ""):
        lines.append(f"{SERVICE} isn't running now.")
    return lines


def _at(root: Path, path: str) -> Path:
    return root / path.lstrip("/")


def _note(paths) -> dict:
    try:
        note = json.loads((paths.printer_data_root / NOTE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return note if isinstance(note, dict) else {}


def _launcher():
    spec = importlib.util.spec_from_file_location("vo_moonraker_launch", LAUNCHER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Switch:
    def __init__(self, paths, *, reporter, environ, input_stream=None, run=subprocess.run,
                 urlopen=urllib.request.urlopen, sleep=time.sleep, clock=time.monotonic) -> None:
        self.paths, self.reporter, self.environ, self.input_stream = paths, reporter, environ, input_stream
        self.run, self.urlopen, self.sleep, self.clock = run, urlopen, sleep, clock
        self.root = system_root(environ)
        self.password: str | None = None

    def at(self, path: str) -> Path:
        return _at(self.root, path)

    def sudo(self, *command: str) -> None:
        if self.password is None:
            self.password = authenticate_sudo(run=self.run, environ=self.environ, reporter=self.reporter,
                                              input_stream=self.input_stream)
        run_sudo_or_raise(list(command), f"`{' '.join(command)}` failed.", run=self.run, password=self.password)

    def is_on(self) -> bool:
        return self.at(DROPIN_FILE).exists()

    def refuse_during_print(self) -> None:
        """Refuse during a print, running or paused. A Klipper that doesn't answer can't be printing."""
        with suppress(PrinterStateError):
            if safety.query_printer_state(self.paths.moonraker_url, urlopen=self.urlopen,
                                          klipper_fallback=True) in safety.BUSY_PRINT_STATES:
                raise ActivePrintError()

    def turn_on(self) -> None:
        self.refuse_during_print()
        if not self.server_info().get("klippy_connected"):
            raise MoonrusterError("Moonraker isn't connected to Klipper. Moonruster can be turned on once it is.")
        left_out = self.left_out()
        if left_out:
            self.reporter.line("Moonruster leaves out these sections of moonraker.conf, and what they do won't work:")
            for section in left_out:
                self.reporter.line(f"  [{section}]")
            if not confirm_yes(reporter=self.reporter, input_stream=self.input_stream,
                               question="Turn Moonruster on without them?", instruction="Type Y or N.",
                               cancel_message="Moonruster was not turned on."):
                return
        self.copy_database()
        try:
            self.reporter.line("Turning Moonruster on...")
            # Before the drop-in, which starts QIDI's Moonraker without it. A new one forgets an earlier fallback.
            launcher = _launcher()
            launcher.NOTE = str(self.paths.printer_data_root / NOTE)
            launcher.write_note(launcher.new_note(_sha256(PROGRAM.read_bytes())))
            self.put_in_place()
            if not self.restart(connected=True) or _note(self.paths).get("running") != "moonruster":
                raise MoonrusterError("Moonruster didn't start, or didn't connect to Klipper.")
        except BaseException as exc:
            self.reporter.line("Going back to QIDI's Moonraker...")
            answers = self.turn_off()
            if isinstance(exc, (InstallerError, OSError)):
                raise MoonrusterError(f"{exc} " + ("QIDI's Moonraker runs again." if answers else "")) from exc
            raise
        self.reporter.line("Moonruster is on and runs. Run ./moonruster.sh off to go back to QIDI's Moonraker.")

    def turn_off(self) -> bool:
        """QIDI's Moonraker, as before Moonruster. Whether it answers."""
        answers = True
        if self.is_on():
            self.sudo("rm", "-f", DROPIN_FILE)
            self.sudo("sync", str(Path(DROPIN_FILE).parent))
            self.sudo("systemctl", "daemon-reload")
            answers = self.restart()
        if self.at(DIRECTORY).exists():
            self.sudo("rm", "-rf", DIRECTORY)
        for name in (NOTE, NOTE + ".tmp"):
            (self.paths.printer_data_root / name).unlink(missing_ok=True)
        return answers

    def left_out(self) -> list[str]:
        """The sections of the operator's configuration Moonruster has nothing for."""
        result = self.run([str(PROGRAM), "--unsupported", str(self.paths.config_root / "moonraker.conf")],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if result.returncode:
            raise MoonrusterError(f"Moonruster can't read moonraker.conf. {result.stderr.strip()}")
        return result.stdout.splitlines()

    def copy_database(self) -> None:
        """Moonraker's database as it was before Moonruster first ran, kept until uninstall."""
        copy = self.paths.printer_data_root / DATABASE_COPY
        if copy.exists():
            return
        partial = copy.with_name(copy.name + PARTIAL)
        partial.unlink(missing_ok=True)
        partial.touch(mode=0o600)  # it has the logins
        source = (self.paths.printer_data_root / DATABASE).resolve().as_uri() + "?mode=ro"
        try:
            with closing(sqlite3.connect(source, uri=True, timeout=30)) as database, \
                    closing(sqlite3.connect(partial)) as target:
                database.backup(target)
        except sqlite3.Error as exc:
            raise MoonrusterError(f"Moonraker's database couldn't be copied. {exc}") from exc
        partial.replace(copy)
        fsync_directory(copy.parent)

    def put_in_place(self) -> bool:
        """This package's launcher and program, and then the drop-in that runs them. Whether anything changed."""
        launcher, program = LAUNCHER.read_bytes(), PROGRAM.read_bytes()
        folder = f"{DIRECTORY}/{_sha256(launcher + program)[:16]}"
        dropin = DROPIN.format(launcher=f"/usr/bin/python3 -I {folder}/{LAUNCHER.name}", sha256=_sha256(program),
                               command=self.qidi_command())
        changed = False
        for name, source, content, mode in ((LAUNCHER.name, LAUNCHER, launcher, "0644"),
                                            (PROGRAM.name, PROGRAM, program, "0755")):
            if not _holds(self.at(f"{folder}/{name}"), content):
                self.write(source, f"{folder}/{name}", mode)
                changed = True
        if changed:
            self.sudo("sync", DIRECTORY, str(Path(DIRECTORY).parent))
        if changed or not _holds(self.at(DROPIN_FILE), dropin.encode()):
            with tempfile.NamedTemporaryFile("w", encoding="utf-8") as handle:
                handle.write(dropin)
                handle.flush()
                self.write(Path(handle.name), DROPIN_FILE, "0644")
            self.sudo("sync", str(Path(DROPIN_FILE).parents[1]))
            self.sudo("systemctl", "daemon-reload")
            changed = True
        for other in self.at(DIRECTORY).iterdir():
            if other.name != Path(folder).name:
                self.sudo("rm", "-rf", f"{DIRECTORY}/{other.name}")
        return changed

    def write(self, source: Path, target: str, mode: str) -> None:
        """A root-owned file, whole on storage before it has its name."""
        self.sudo("install", "-D", "-m", mode, str(source), f"{target}.new")
        self.sudo("sync", f"{target}.new")
        self.sudo("mv", "-f", f"{target}.new", target)
        self.sudo("sync", str(Path(target).parent))

    def qidi_command(self) -> str:
        """What QIDI's unit starts."""
        for unit in UNIT_FILES:
            with suppress(OSError):
                found = re.findall(r"^ExecStart=(/\S+.*)$", self.at(unit).read_text(encoding="utf-8"), re.MULTILINE)
                if len(found) == 1 and not found[0].endswith("\\"):
                    return found[0].strip()
        raise MoonrusterError(f"QIDI's {SERVICE} isn't one Valve Oil knows.")

    def restart(self, *, connected: bool = False) -> bool:
        """Restart Moonraker. Whether it answers in time, and has reached Klipper when `connected`."""
        self.sudo(*printer_disruption.systemctl(self.paths, "restart", SERVICE))
        deadline = self.clock() + ANSWER_SECONDS
        while self.clock() < deadline:
            self.sleep(1)
            info = self.server_info()
            if info and (info.get("klippy_connected") or not connected):
                return True
        self.reporter.line("Moonraker didn't answer in time after its restart.")
        return False

    def server_info(self) -> dict:
        try:
            with self.urlopen(server_info_url(self.paths.moonraker_url), timeout=5) as response:
                return json.load(response)["result"]
        except (OSError, ValueError, KeyError, TypeError):
            return {}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _holds(path: Path, content: bytes) -> bool:
    try:
        return path.read_bytes() == content
    except OSError:
        return False
