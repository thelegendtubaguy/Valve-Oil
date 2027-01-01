"""Moonruster, a Moonraker server written in Rust, in place of QIDI's Moonraker, and moonruster.sh, which turns it off.

Each install and update turns it on or brings it to this package's program (settle), unless the operator turned it off,
which OFF records until they turn it on again or uninstall. It also stays off, and QIDI's Moonraker runs, while
moonraker.conf has sections Moonruster has nothing for that the operator hasn't agreed to lose, and after this program
didn't run here. An install never fails over it.

On, one drop-in for moonraker.service runs the launcher (installer/system/vo_moonraker_launch.py), which becomes
Moonruster or QIDI's Moonraker and goes back to QIDI's by itself. The launcher and the program are in a root-owned
folder of DIRECTORY named for their content, so the drop-in, renamed into place once they are on storage, changes both
at once, and a power cut leaves the server the printer had or the new one. Uninstall removes everything (remove).

QIDI's Moonraker keeps Valve Oil's changes to it either way, as the launcher can go back to it at any start. So an
install that changes it restarts into it first (qidis_start), and into Moonruster once QIDI's has answered.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import sqlite3
import subprocess
import time
import urllib.error
import urllib.request
from contextlib import closing, contextmanager, suppress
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
OFF = ".vo_moonruster_off"
NEW_DROPIN = NOTE + ".dropin"  # the drop-in, while it is put in place
# How long each server gets to answer after a restart, and Klipper to connect to one that answers.
QIDI_SECONDS, MOONRUSTER_SECONDS, KLIPPER_SECONDS = 120, 60, 30
# After this many programs in a row that didn't run here, updates leave it until the operator turns it on.
TRIES = 3
ON_ANYWAY = "./moonruster.sh on turns it on anyway."
DROPIN = """\
# vo:moonruster
# Starts Moonruster in place of QIDI's Moonraker, or QIDI's when Moonruster doesn't run. Made by Valve Oil, and removed
# by `moonruster.sh off`.
[Service]
NotifyAccess=main
ExecStart=
ExecStart={launcher} start {sha256} {command}
ExecStopPost={launcher} stopped
"""


class MoonrusterError(InstallerError):
    pass


def run_moonruster(*, paths, action: str, environ: dict[str, str], **seams) -> int:
    """`moonruster.sh on|off|status`. The caller holds the installer's lock for on and off."""
    switch = _Switch(paths, environ=environ, **seams)
    if action == "status":
        for line in switch.status():
            switch.reporter.line(line)
        return 0
    if install_started_path(paths).exists() or (paths.printer_data_root / SYSTEM_JOURNAL).exists():
        raise MoonrusterError("An install of Valve Oil didn't finish. Run ./install.sh first.")
    switch.refuse_during_print()
    if action == "on":
        switch.turn_on()
        return 0
    # First, so an install finishes what a power cut stopped.
    (paths.printer_data_root / OFF).touch()
    fsync_directory(paths.printer_data_root)
    if switch.turn_off():
        switch.reporter.line("Moonruster is off, and QIDI's Moonraker runs. Updates keep it off.")
    return 0


def settle(*, paths, environ: dict[str, str], **seams) -> None:
    """Near the end of an install or update: this package's Moonruster, unless the operator or the printer rules it out.
    Whatever goes wrong, a Moonraker runs, one line says what, and the install goes on."""
    if not _host_allowed(paths, environ):
        return
    switch = _Switch(paths, environ=environ, **seams)
    was_on = switch.is_on()
    try:
        switch.settle()
    except (ActivePrintError, PrinterStateError):
        switch.reporter.line("The printer is busy, so " + (
            "this release's Moonruster starts the next time Moonraker does." if switch.is_on() else
            "its Moonraker stays as it is until the next install or update."))
    except (InstallerError, OSError) as exc:
        switch.reporter.line(f"Warning: Moonruster was not {'updated' if was_on else 'turned on'}. {exc} "
                             "The next install or update tries again.")


def remove(*, paths, environ: dict[str, str], **seams) -> None:
    """Uninstall: QIDI's Moonraker, with nothing of Moonruster left."""
    if not _host_allowed(paths, environ):
        return
    switch = _Switch(paths, environ=environ, **seams)
    switch.turn_off()
    switch.delete(DATABASE_COPY, DATABASE_COPY + PARTIAL, OFF)


@contextmanager
def qidis_start(paths, root: Path):
    """In this, moonraker.service starts QIDI's Moonraker also where Moonruster is on. An install that changed QIDI's
    restarts it here to see that it still runs, as the launcher may go back to it at any time. settle starts Moonruster
    again."""
    note = _note(paths) if _at(root, DROPIN_FILE).exists() else {}
    if note:
        with suppress(OSError):
            _write_note(paths, {**note, "only_qidi": True})
    try:
        yield
    finally:
        note = _note(paths)
        if note.pop("only_qidi", None):
            with suppress(OSError):
                _write_note(paths, note)


def _at(root: Path, path: str) -> Path:
    return root / path.lstrip("/")


def _note(paths) -> dict:
    try:
        note = json.loads((paths.printer_data_root / NOTE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return note if isinstance(note, dict) else {}


def _write_note(paths, note: dict) -> None:
    launcher = _launcher()
    launcher.NOTE = str(paths.printer_data_root / NOTE)
    launcher.write_note(note)
    fsync_directory(paths.printer_data_root)


def _sections(names) -> str:
    return ", ".join(f"[{name}]" for name in names)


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
        self.restarted = False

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

    def status(self) -> list[str]:
        note = _note(self.paths)
        fell_back = note.get("fell_back")
        if (self.paths.printer_data_root / OFF).exists():
            lines = ["Moonruster is off, as you chose, and QIDI's Moonraker is this printer's Moonraker."]
        elif fell_back:
            lines = [f"QIDI's Moonraker runs since {fell_back['at']} in place of Moonruster. {fell_back['reason']}",
                     "Run ./moonruster.sh on to try Moonruster again." + (
                         " Updates no longer do." if note.get("failed", 0) >= TRIES else "")]
        elif not self.is_on():
            lines = ["Moonruster is off, and QIDI's Moonraker is this printer's Moonraker."]
            with suppress(InstallerError, OSError):
                left_out = self.left_out()
                if left_out:
                    lines.append(f"It can't use {_sections(left_out)} of moonraker.conf. {ON_ANYWAY}")
        elif note.get("running") == "moonruster":
            lines = ["Moonruster is on and runs."]
        else:
            lines = ["Moonruster is on and starts the next time Moonraker does."]
        if not self.server_info():
            lines.append("Moonraker doesn't answer now.")
        return lines

    def turn_on(self) -> None:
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
        self.delete(OFF)
        self.reporter.line("Turning Moonruster on...")
        try:
            # A new note forgets an earlier fallback.
            self.put_in_place({**_launcher().new_note(_sha256(PROGRAM.read_bytes())), "accepted": left_out})
            runs = self.start_moonruster()
        except BaseException:
            self.reporter.line("Going back to QIDI's Moonraker...")
            self.turn_off()
            raise
        if not runs:
            self.reporter.line("Going back to QIDI's Moonraker...")
            raise MoonrusterError("Moonruster didn't start, or didn't connect to Klipper."
                                  + (" QIDI's Moonraker runs again." if self.fall_back() else ""))
        self.reporter.line("Moonruster is on and runs. Run ./moonruster.sh off to go back to QIDI's Moonraker.")

    def settle(self) -> None:
        if (self.paths.printer_data_root / OFF).exists():
            self.turn_off()
            return
        if not PROGRAM.is_file():
            return  # a checkout, where nothing built it
        note, program = _note(self.paths), _sha256(PROGRAM.read_bytes())
        note.pop("only_qidi", None)  # a power cut left it
        if note.get("fell_back") and (note.get("program") == program or note.get("failed", 0) >= TRIES):
            self.start_qidis()  # without the launcher, whose command may be of an earlier QIDI firmware
            return
        left_out = [section for section in self.left_out() if section not in note.get("accepted", ())]
        if left_out:
            self.turn_off()
            self.reporter.line(f"QIDI's Moonraker runs, as Moonruster can't use {_sections(left_out)} of moonraker.conf. "
                               + ON_ANYWAY)
            return
        printer_disruption.ensure_no_print(self.paths, action="Moonruster's start")
        try:
            self.qidi_command()
        except MoonrusterError:
            self.turn_off()  # a drop-in would start QIDI's with a command that may not be QIDI's any more
            raise
        if not self.answers(KLIPPER_SECONDS, connected=True):
            # Whether that's Moonruster's doing shows when QIDI's runs.
            if self.is_on() and self.fall_back() and _note(self.paths).get("fell_back"):
                self.reporter.line("QIDI's Moonraker runs, as Moonruster didn't connect to Klipper.")
            else:
                self.reporter.line("Moonraker isn't connected to Klipper, so Moonruster stays off until the next install "
                                   "or update.")
            return
        self.copy_database()
        was_on, same = self.is_on(), note.get("program") == program
        if not same:
            note = {**_launcher().new_note(program, note), "running": note.get("running")}
        try:
            if not self.put_in_place(note) and same and note["running"] == "moonruster":
                return
            self.reporter.line("Starting Moonruster, this printer's Moonraker server...")
            runs = self.start_moonruster()
        except (ActivePrintError, PrinterStateError):
            raise
        except InstallerError:
            if self.restarted:
                runs = False
            else:
                if not was_on:
                    self.turn_off()
                raise
        if not runs:
            self.fall_back()
            self.reporter.line("Moonruster didn't start, or didn't connect to Klipper, so QIDI's Moonraker runs. "
                               "./moonruster.sh on tries it again.")
        elif not was_on:
            self.reporter.line("Moonruster runs. ./moonruster.sh off goes back to QIDI's Moonraker.")

    def start_moonruster(self) -> bool:
        """Restart Moonraker with the drop-in in place. Whether Moonruster runs and reached Klipper."""
        self.restart()
        if not self.answers(MOONRUSTER_SECONDS, connected=True):
            return False
        note = _note(self.paths)
        if note.get("running") != "moonruster":
            return False
        # The launcher looks every few seconds, and a restart before it does would count as a start that didn't answer.
        with suppress(OSError):
            _write_note(self.paths, {**note, "answered": True})
        return True

    def fall_back(self) -> bool:
        """QIDI's Moonraker in place of a Moonruster that didn't run or connect. Whether it answers. Recorded, so this
        program isn't tried again, unless QIDI's doesn't reach Klipper either."""
        note = _note(self.paths)
        if note and not note.get("fell_back"):
            _launcher().fall_back(note, "install", time.time())
            with suppress(OSError):
                _write_note(self.paths, note)
        answers = self.start_qidis()
        if not self.answers(KLIPPER_SECONDS, connected=True):
            self.forget()
        return answers

    def turn_off(self) -> bool:
        """QIDI's Moonraker, with no record of Moonruster. Whether it answers."""
        answers = self.start_qidis()
        self.forget()
        return answers

    def forget(self) -> None:
        self.delete(NOTE, NOTE + ".tmp", NEW_DROPIN)

    def delete(self, *names: str) -> None:
        for name in names:
            (self.paths.printer_data_root / name).unlink(missing_ok=True)

    def start_qidis(self) -> bool:
        """QIDI's Moonraker from QIDI's unit alone. Whether it answers."""
        answers = True
        if self.is_on():
            try:
                self.sudo("rm", "-f", DROPIN_FILE)
                self.sudo("sync", str(Path(DROPIN_FILE).parent))
                self.sudo("systemctl", "daemon-reload")
            finally:
                # The launcher, when it's still there, starts QIDI's for a note that says Moonruster failed.
                running = _note(self.paths).get("running", "moonruster")
                if running == "moonruster" or running is None and self.restarted:
                    self.restart()
            answers = self.answers(QIDI_SECONDS)
            if not answers:
                self.reporter.line("Moonraker didn't answer in time after its restart.")
        self.tidy()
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
        source = (self.paths.printer_data_root / DATABASE).resolve().as_uri() + "?mode=ro"
        try:
            os.close(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))  # it has the logins
            with closing(sqlite3.connect(source, uri=True, timeout=30)) as database, \
                    closing(sqlite3.connect(partial)) as target:
                target.execute("PRAGMA journal_mode=MEMORY")  # no file beside it for a power cut to leave
                database.backup(target)
            with partial.open("rb") as handle:
                os.fsync(handle.fileno())
            partial.replace(copy)
        except (sqlite3.Error, OSError) as exc:
            self.delete(partial.name)
            raise MoonrusterError(f"Moonraker's database couldn't be copied. {exc}.") from exc
        fsync_directory(copy.parent)

    def put_in_place(self, note: dict) -> bool:
        """This package's launcher and program, its note, and then the drop-in that runs them. Whether anything changed.
        When it fails, nothing but the earlier drop-in's files stays."""
        launcher, program = LAUNCHER.read_bytes(), PROGRAM.read_bytes()
        folder = f"{DIRECTORY}/{_sha256(launcher + program)[:16]}"
        dropin = DROPIN.format(launcher=f"/usr/bin/python3 -I {folder}/{LAUNCHER.name}", sha256=_sha256(program),
                               command=self.qidi_command())
        changed = False
        try:
            for name, source, content, mode in ((LAUNCHER.name, LAUNCHER, launcher, "0644"),
                                                (PROGRAM.name, PROGRAM, program, "0755")):
                if not _holds(self.at(f"{folder}/{name}"), content):
                    self.write(source, f"{folder}/{name}", mode)
                    changed = True
            if changed:
                self.sudo("sync", DIRECTORY, str(Path(DIRECTORY).parent))
            if note != _note(self.paths):
                _write_note(self.paths, note)  # before the drop-in, which starts QIDI's Moonraker without it
            if changed or not _holds(self.at(DROPIN_FILE), dropin.encode()):
                written = self.paths.printer_data_root / NEW_DROPIN
                written.write_text(dropin, encoding="utf-8")
                self.write(written, DROPIN_FILE, "0644")
                self.delete(NEW_DROPIN)
                self.sudo("sync", str(Path(DROPIN_FILE).parents[1]))
                self.sudo("systemctl", "daemon-reload")
                changed = True
        except BaseException:
            if not self.is_on():
                self.forget()
            raise
        finally:
            self.tidy()
        return changed

    def tidy(self) -> None:
        """Remove what the drop-in doesn't run, and everything without one."""
        directory, dropin = self.at(DIRECTORY), self.at(DROPIN_FILE)
        unfinished = self.at(f"{DROPIN_FILE}.new")
        if unfinished.exists():
            self.sudo("rm", "-f", f"{DROPIN_FILE}.new")
        if not dropin.exists():
            if directory.exists():
                self.sudo("rm", "-rf", DIRECTORY)
            return
        runs = dropin.read_text(encoding="utf-8")
        for folder in directory.iterdir() if directory.is_dir() else ():
            if f"{DIRECTORY}/{folder.name}/" not in runs:
                self.sudo("rm", "-rf", f"{DIRECTORY}/{folder.name}")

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

    def restart(self) -> None:
        self.restarted = True
        self.sudo(*printer_disruption.systemctl(self.paths, "restart", SERVICE))

    def answers(self, seconds: float, *, connected: bool = False) -> bool:
        """Whether Moonraker answers within this time, and has reached Klipper when `connected`."""
        deadline = self.clock() + seconds
        while True:
            info = self.server_info()
            if info and (info.get("klippy_connected") or not connected):
                return True
            if self.clock() >= deadline:
                return False
            self.sleep(1)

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
