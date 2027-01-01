"""Moonruster in place of QIDI's Moonraker: an install turns it on unless the operator or the printer rules it out and
never fails over it, a Moonraker starts after a power cut anywhere, and the launcher goes back to QIDI's by itself when
Moonruster doesn't stay up. scripts/check_moonruster.py runs the same on the real servers."""
from __future__ import annotations

import io
import json
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing, suppress
from pathlib import Path
from unittest import mock

from installer.runtime import moonruster, system_optimizations
from installer.runtime.cli import main, resolve_runtime_paths
from installer.runtime.errors import ActivePrintError, InstallerError
from installer.runtime.reporter import PlainReporter
from installer.tests.helpers import build_env, snapshot_tree, temp_path
from installer.tests.host import moonraker_unit
from installer.tests.host.commands import HostCommands
from installer.tests.safety.recorder import CrashRecorder

QIDI = ["/home/qidi/moonraker-env/bin/python", "/home/qidi/moonraker/moonraker/moonraker.py", "-d",
        "/home/qidi/printer_data"]
UNIT = "[Service]\nType=simple\nExecStart=" + " ".join(QIDI) + "\nRestart=always\n"
DATA = "home/qidi/printer_data"
RESTART = ["systemctl", "restart", "moonraker.service"]


class Printer(HostCommands):
    """A printer with QIDI's Moonraker, and what goes wrong on it."""

    def __init__(self, root: Path, **kwargs) -> None:
        super().__init__(root, **kwargs)
        self.environ = {**build_env(root / DATA, moonraker_url="http://moonraker/printer/objects/query?print_stats"),
                        "VO_SYSTEM_ROOT": str(root)}
        self.paths = resolve_runtime_paths(bundle_root=moonruster.SYSTEM.parents[1], environ=self.environ)
        self.out = io.StringIO()
        self.state = "standby"
        self.connects = {"qidi", "moonruster"}  # the servers that reach Klipper
        self.fails: list[str] | None = None  # a command that fails, by its first words
        self.seconds = 0.0  # how long the last run took, by its waits
        self.now = 1_000_000.0

    @property
    def server(self) -> str | None:
        return moonraker_unit.server(self.root)

    def run(self, argv, *, sudo, input=None, binary=False):
        if self.fails and argv[:len(self.fails)] == self.fails:
            from subprocess import CompletedProcess
            return CompletedProcess(argv, 1, "", "No space left on device")
        return super().run(argv, sudo=sudo, input=input, binary=binary)

    def start(self) -> list[str]:
        self.now += 1
        return moonraker_unit.start(self.root, self.now)

    def stop(self, result: str) -> None:
        moonraker_unit.stop(self.root, result, self.now)

    def crash(self, times: int = 1, result: str = "signal") -> None:
        for _ in range(times):
            self.stop(result)
            self.start()

    def answer(self, seconds: float) -> None:
        """Moonruster answers for this long after its start."""
        module = moonraker_unit.launcher(self.root, moonraker_unit.lines(self.root, "ExecStart")[0][2])
        clock = {"now": 0.0}

        def sleep(wait):
            clock["now"] += wait
            if clock["now"] > seconds:
                raise moonraker_unit.Started

        with mock.patch.object(module, "answers", return_value=True), suppress(moonraker_unit.Started):
            module.watch(clock=lambda: clock["now"], sleep=sleep)

    def new_boot(self) -> None:
        """The power went, and came back."""
        boot = self.root / moonraker_unit.BOOT_ID
        boot.parent.mkdir(parents=True, exist_ok=True)
        boot.write_text(f"{self.now}\n")
        self.start()

    def urlopen(self, request, timeout=None):
        url = request if isinstance(request, str) else request.full_url
        if self.server is None:
            raise OSError("nothing listens")
        if url.endswith("/server/info"):
            return io.BytesIO(json.dumps({"result": {"klippy_connected": self.server in self.connects}}).encode())
        return io.BytesIO(json.dumps({"result": {"status": {
            "print_stats": {"state": self.state}, "virtual_sdcard": {"is_active": False}}}}).encode())

    def seams(self) -> dict:
        self.seconds = 0.0

        def sleep(seconds):
            self.seconds += seconds

        return {"paths": self.paths, "reporter": PlainReporter(self.out), "environ": self.environ, "run": self,
                "urlopen": self.urlopen, "sleep": sleep, "clock": lambda: self.seconds}

    def said(self) -> str:
        said = self.out.getvalue()
        self.out.truncate(0)
        self.out.seek(0)
        return said

    def switch(self, action: str, answer: str = "Y") -> str:
        self.said()
        moonruster.run_moonruster(action=action, input_stream=io.StringIO(answer + "\n"), **self.seams())
        return self.said()

    def update(self) -> str:
        """An install's or update's part, which nobody answers a question of."""
        self.said()
        moonruster.settle(input_stream=None, **self.seams())
        return self.said()

    def change_qidis(self) -> None:
        """An install changed QIDI's Moonraker, and restarts it."""
        with mock.patch.object(system_optimizations.time, "sleep"):
            restarts = system_optimizations._ServiceRestarts(paths=self.paths, root=self.root, sudo_password="",
                                                             run=self, urlopen=self.urlopen)
            restarts._restart_moonraker(required=True)

    def restarts(self) -> int:
        return sum(change.detail.get("verb") == "restart" for change in self.recorder.changes("service"))

    @property
    def note(self) -> dict:
        return json.loads((self.root / DATA / moonruster.NOTE).read_text(encoding="utf-8"))


class MoonrusterTests(unittest.TestCase):
    def setUp(self):
        self.package = temp_path("vo-moonruster-package-")
        self.program = self.package / "moonruster"
        self.program.write_bytes(b"\x7fELF this package's Moonruster")
        patcher = mock.patch.object(moonruster, "PROGRAM", self.program)
        patcher.start()
        self.addCleanup(patcher.stop)
        root = temp_path("vo-moonruster-printer-")
        for path, text in {"etc/systemd/system/moonraker.service": UNIT,
                           "etc/systemd/system/moonraker.service.d/vo-priority.conf": "[Service]\nNice=-5\n",
                           "usr/local/lib/other": "", f"{DATA}/config/moonraker.conf": "[server]\n"}.items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text(text, encoding="utf-8")
        (root / DATA / "database").mkdir()
        with closing(sqlite3.connect(root / DATA / moonruster.DATABASE)) as database, database:
            database.execute("CREATE TABLE history (job TEXT)")
            database.execute("INSERT INTO history VALUES ('benchy')")
        self.printer = Printer(root)
        self.before = self.files()

    def files(self) -> dict:
        """The printer's files, without the stand-in's own."""
        return {name: data for name, data in snapshot_tree(self.printer.root).items() if not name.startswith("systemd/")}

    def program_of_the_next_release(self, name: str = "the next") -> None:
        self.program.write_bytes(f"\x7fELF {name} release's Moonruster".encode())

    def test_an_install_turns_it_on_and_uninstall_leaves_the_printer_as_it_was(self):
        printer = self.printer
        said = printer.update()
        self.assertEqual(printer.server, "moonruster")
        self.assertIn("./moonruster.sh off", said)
        self.assertIn("is on and runs", printer.switch("status"))
        self.assertEqual(printer.restarts(), 1)
        copy = printer.root / DATA / moonruster.DATABASE_COPY
        self.assertEqual(copy.stat().st_mode & 0o777, 0o600)
        with closing(sqlite3.connect(copy)) as database:
            self.assertEqual(database.execute("SELECT job FROM history").fetchall(), [("benchy",)])
        # The same package again changes nothing and restarts nothing.
        before = self.files()
        self.assertEqual(printer.update(), "")
        self.assertEqual((self.files(), printer.restarts()), (before, 1))
        moonruster.remove(**printer.seams())
        self.assertEqual(printer.server, "qidi")
        self.assertEqual(self.files(), self.before)

    def test_off_is_remembered_until_on_or_uninstall(self):
        printer = self.printer
        printer.update()
        printer.recorder.clear()
        printer.switch("off")
        self.assertEqual(printer.server, "qidi")
        # The drop-in is gone for good before what it runs goes.
        done = [(change.kind, printer.recorder.printer_path(change.paths[0])) for change in printer.recorder.events
                if change.paths]
        dropin = Path(moonruster.DROPIN_FILE)
        self.assertLess(done.index(("remove", str(dropin))), done.index(("flush", str(dropin.parent))))
        self.assertLess(done.index(("flush", str(dropin.parent))), next(
            index for index, (kind, path) in enumerate(done) if kind == "remove" and path.startswith(moonruster.DIRECTORY)))
        self.assertEqual({name for name in self.files() if name not in self.before},
                         {f"{DATA}/{moonruster.DATABASE_COPY}", f"{DATA}/{moonruster.OFF}"})
        self.assertIn("off, as you chose", printer.switch("status"))
        for _ in range(2):
            self.program_of_the_next_release()
            self.assertEqual(printer.update(), "")
            self.assertEqual(printer.server, "qidi")
        printer.switch("on")
        self.assertEqual(printer.server, "moonruster")
        self.program_of_the_next_release("another")
        printer.update()
        self.assertEqual(printer.server, "moonruster")
        printer.switch("off")
        moonruster.remove(**printer.seams())
        self.assertEqual(self.files(), self.before)

    def test_an_install_never_drops_what_moonruster_cant_use(self):
        printer = self.printer
        printer.unsupported_sections = "update_manager obico\n"
        for _ in range(2):
            said = printer.update()
            self.assertIn("can't use [update_manager obico] of moonraker.conf. ./moonruster.sh on", said)
            self.assertEqual(len(said.splitlines()), 1)
            self.assertEqual(self.files(), self.before)
            self.assertIn("[update_manager obico]", printer.switch("status"))
        # The operator turns it on without it, which updates keep to, but not for a section added since.
        printer.switch("on")
        self.program_of_the_next_release()
        printer.update()
        self.assertEqual(printer.server, "moonruster")
        printer.unsupported_sections += "their_component\n"
        said = printer.update()
        self.assertIn("can't use [their_component] of", said)
        self.assertEqual(printer.server, "qidi")
        self.assertFalse(printer.path(moonruster.DROPIN_FILE).exists())
        printer.unsupported_sections = ""
        printer.update()
        self.assertEqual(printer.server, "moonruster")

    def test_an_install_goes_on_when_moonruster_doesnt_run_here(self):
        """QIDI's Moonraker is back from QIDI's unit, and this program isn't tried again, but another one is, until three
        in a row didn't run."""
        printer = self.printer
        printer.connects = {"qidi"}
        said = printer.update()
        self.assertIn("so QIDI's Moonraker runs", said)
        self.assertLessEqual(printer.seconds, moonruster.MOONRUSTER_SECONDS)
        self.assertEqual(printer.server, "qidi")
        self.assertFalse(printer.path(moonruster.DROPIN_FILE).exists())
        self.assertFalse(printer.path(moonruster.DIRECTORY).exists())
        self.assertIn("didn't connect to Klipper", printer.switch("status"))
        for program in range(2, 6):
            restarts = printer.restarts()
            self.assertEqual(printer.update(), "")
            self.assertEqual(printer.restarts(), restarts)
            self.program_of_the_next_release(str(program))
            tried = bool(printer.update())
            self.assertEqual((tried, printer.server), (program <= moonruster.TRIES, "qidi"))
        self.assertIn("Updates no longer do", printer.switch("status"))
        printer.connects = {"qidi", "moonruster"}
        printer.switch("on")
        self.assertEqual(printer.server, "moonruster")
        self.assertEqual(printer.note["failed"], 0)

    def test_an_install_goes_on_when_moonruster_cant_be_put_in_place(self):
        printer = self.printer
        unit = printer.root / "etc/systemd/system/moonraker.service"
        database = printer.root / DATA / moonruster.DATABASE

        def unknown_unit():
            unit.write_text(UNIT + "ExecStart=/another\n")
            return lambda: unit.write_text(UNIT)

        def no_database():
            data = database.read_bytes()
            database.unlink()
            return lambda: database.write_bytes(data)

        def failing(*command):
            def fail():
                printer.fails = list(command)
                return lambda: setattr(printer, "fails", None)
            return fail

        def no_password():
            (printer.root / "sudo.json").write_text(json.dumps({"qidi": {"password": "changed"}}))
            return (printer.root / "sudo.json").unlink

        for what, break_it in {"an unknown unit": unknown_unit, "no database": no_database,
                               "no space for the files": failing("install"), "no space for the drop-in": failing("mv"),
                               "a full disk": failing("sync"), "no password": no_password,
                               "systemd": failing("systemctl", "daemon-reload"),
                               "the restart": failing(*RESTART)}.items():
            with self.subTest(what):
                put_right = break_it()
                said = printer.update()
                self.assertEqual(len([line for line in said.splitlines() if "not turned on" in line or "didn't" in line]),
                                 1, said)
                self.assertEqual(printer.server, "qidi")
                put_right()
                self.assertEqual(printer.start(), QIDI)
                moonruster.remove(**printer.seams())
                self.assertEqual(self.files(), self.before)
        # A printer it runs on keeps the server it has, but for a unit whose command Valve Oil can't tell.
        for what, break_it, server in (("no space", failing("install"), "moonruster"),
                                       ("no password", no_password, "moonruster"), ("unit", unknown_unit, "qidi")):
            with self.subTest(what, on=True):
                printer.update()
                self.assertEqual(printer.server, "moonruster")
                self.program_of_the_next_release(what)
                put_right = break_it()
                self.assertIn("not updated", printer.update())
                self.assertEqual(printer.server, server)
                put_right()
                printer.start()
                self.assertEqual(printer.server, server)

    def test_an_install_waits_for_klipper_and_for_a_print(self):
        printer = self.printer
        printer.connects = set()
        said = printer.update()
        self.assertIn("isn't connected to Klipper", said)
        self.assertEqual((self.files(), printer.restarts()), (self.before, 0))
        printer.connects = {"qidi", "moonruster"}
        busy = "installer.runtime.printer_disruption.ensure_no_print"
        with mock.patch(busy, side_effect=ActivePrintError()):
            self.assertIn("The printer is busy", printer.update())
        self.assertEqual((self.files(), printer.restarts()), (self.before, 0))
        # A print that started since: the files are there, and the next start is Moonruster's.
        with mock.patch(busy, side_effect=(None, ActivePrintError())):
            self.assertIn("starts the next time Moonraker does", printer.update())
        self.assertEqual((printer.server, printer.restarts()), ("qidi", 0))
        printer.update()
        self.assertEqual(printer.server, "moonruster")
        # Klipper gone while it's on: Moonruster's doing when QIDI's Moonraker reaches it, and otherwise not recorded.
        printer.connects = {"qidi"}
        self.assertIn("as Moonruster didn't connect", printer.update())
        self.assertTrue(printer.note["fell_back"])
        self.program_of_the_next_release()
        printer.connects = {"qidi", "moonruster"}
        printer.update()
        printer.connects = set()
        self.assertIn("isn't connected to Klipper", printer.update())
        printer.connects = {"qidi", "moonruster"}
        printer.update()
        self.assertEqual(printer.server, "moonruster")

    def test_an_install_sees_qidis_moonraker_run_with_what_it_changed(self):
        """The launcher goes back to QIDI's Moonraker at any time, so an install that broke it has to find out."""
        printer = self.printer
        printer.change_qidis()
        self.assertEqual(printer.server, "qidi")
        printer.update()
        servers = []
        with mock.patch.object(Printer, "urlopen", lambda printer, *_, **__: servers.append(printer.server) or io.BytesIO()):
            printer.change_qidis()
        self.assertEqual(servers, ["qidi"])
        self.assertIn("starts the next time", printer.switch("status"))
        self.assertNotIn("only_qidi", printer.note)
        printer.update()
        self.assertEqual(printer.server, "moonruster")
        # One that never answers ends the install, as where Moonruster is off.
        with mock.patch.object(system_optimizations, "MOONRAKER_READY_TIMEOUT_SECONDS", 0), \
                mock.patch.object(Printer, "urlopen", side_effect=OSError), self.assertRaises(InstallerError):
            printer.change_qidis()
        printer.start()
        self.assertEqual(printer.server, "moonruster")

    def test_moonruster_gets_the_options_of_qidis_moonraker(self):
        self.printer.switch("on")
        self.assertEqual(self.printer.start()[1:], QIDI[1:])
        dropin = self.printer.path(moonruster.DROPIN_FILE).read_text(encoding="utf-8")
        # Settings here would be for QIDI's Moonraker too, which sends the watchdog nothing and needs more memory.
        self.assertNotRegex(dropin, "WatchdogSec|Limit|Memory")

    def test_a_change_waits_for_the_print_and_for_an_unfinished_install(self):
        printer = self.printer
        for state in ("printing", "paused"):
            printer.state = state
            for action in ("on", "off"):
                with self.subTest(state=state, action=action), self.assertRaises(ActivePrintError):
                    printer.switch(action)
        printer.state = "standby"
        for marker in (".vo_install_started", ".vo_system_journal.json"):
            (printer.root / DATA / marker).write_text("{}")
            with self.subTest(marker=marker), self.assertRaisesRegex(InstallerError, "./install.sh"):
                printer.switch("on")
            (printer.root / DATA / marker).unlink()
        # The markers the command line checks for every run, such as a board flash that didn't finish.
        for marker in (".vo_recovery_required", ".vo_box_firmware_pending.json", ".vo_thr_firmware_pending.json"):
            (printer.root / DATA / marker).write_text("{}")
            out = io.StringIO()
            with self.subTest(marker=marker):
                self.assertEqual(main(["moonruster", "on"], stream=out, environ=printer.environ,
                                      bundle_root=printer.paths.bundle_root), 1, out.getvalue())
            (printer.root / DATA / marker).unlink()
        self.assertFalse(printer.path(moonruster.DROPIN_FILE).exists())

    def test_on_asks_before_it_leaves_sections_out(self):
        printer = self.printer
        printer.unsupported_sections = "update_manager obico\ntheir_component\n"
        said = printer.switch("on", answer="N")
        self.assertIn("[update_manager obico]", said)
        self.assertIn("[their_component]", said)
        self.assertEqual(self.files(), self.before)
        printer.switch("on")
        self.assertEqual(printer.server, "moonruster")
        printer.switch("off")
        printer.fails = [str(self.program)]
        with self.assertRaisesRegex(InstallerError, "can't read moonraker.conf. No space"):
            printer.switch("on")
        self.assertFalse(printer.path(moonruster.DROPIN_FILE).exists())

    def test_on_puts_qidis_moonraker_back_when_moonruster_doesnt_reach_klipper(self):
        printer = self.printer
        printer.connects = {"qidi"}
        with self.assertRaisesRegex(InstallerError, "QIDI's Moonraker runs again"):
            printer.switch("on")
        self.assertEqual(printer.server, "qidi")
        self.assertFalse(printer.path(moonruster.DROPIN_FILE).exists())
        self.assertFalse(printer.path(moonruster.DIRECTORY).exists())
        self.assertEqual(printer.update(), "")

    def test_it_goes_back_after_two_starts_that_never_answered_for_a_minute(self):
        printer = self.printer
        printer.switch("on")
        printer.answer(40)
        printer.stop("exit-code")
        printer.start()
        self.assertEqual(printer.server, "moonruster")
        printer.stop("watchdog")
        printer.start()
        self.assertEqual(printer.server, "qidi")
        self.assertIn("without answering", printer.switch("status"))
        # It stays, also over a restart of the printer, until the operator turns it on again.
        printer.now += 100_000
        printer.start()
        self.assertEqual(printer.server, "qidi")
        printer.switch("on")
        self.assertEqual(printer.server, "moonruster")
        self.assertIsNone(printer.note["fell_back"])

    def test_it_goes_back_after_three_crashes_in_an_hour(self):
        for apart, server in ((1000, "qidi"), (2000, "moonruster")):
            with self.subTest(seconds_apart=apart):
                printer = self.printer
                printer.switch("on")
                for _ in range(3):
                    printer.answer(100)
                    self.assertEqual(printer.note["starts"], 0)
                    printer.now += apart
                    printer.stop("signal")
                    printer.start()
                self.assertEqual(printer.server, server)

    def test_the_power_going_within_a_minute_never_counts(self):
        printer = self.printer
        printer.switch("on")
        for _ in range(5):
            printer.answer(0)
            printer.new_boot()
        self.assertEqual(printer.server, "moonruster")
        # It counts when Moonruster never answered, as turning a printer that doesn't answer off and on must help.
        for server in ("moonruster", "qidi"):
            printer.new_boot()
            self.assertEqual(printer.server, server)

    def test_restarts_someone_asked_for_never_count(self):
        """Installs restart Moonraker, and operators do after each change to moonraker.conf, within seconds."""
        printer = self.printer
        printer.switch("on")
        for _ in range(10):
            printer.answer(0)
            printer.stop("success")
            printer.start()
        self.assertEqual(printer.server, "moonruster")

    def test_it_goes_back_when_anything_about_it_is_wrong(self):
        def in_folder(name):
            return next(self.printer.path(moonruster.DIRECTORY).iterdir()) / name

        note = self.printer.root / DATA / moonruster.NOTE
        damage = {
            "the program is gone": lambda: in_folder("moonruster").unlink(),
            "the program is another": lambda: in_folder("moonruster").write_bytes(b"\x7fELF another"),
            "the note is gone": note.unlink,
            "the note is empty": lambda: note.write_bytes(b""),
            "the note isn't one": lambda: note.write_text('{"starts": "many"}'),
            "the note's folder can't be written": lambda: (note.unlink(), note.mkdir()),
        }
        for what, do in damage.items():
            with self.subTest(what):
                self.printer.switch("on")
                do()
                self.assertEqual(self.printer.start(), QIDI)
                if note.is_dir():
                    note.rmdir()
                else:
                    self.assertTrue(self.printer.note["fell_back"]["reason"])
                self.printer.switch("off")

    def test_an_update_tries_another_program_after_qidis_took_over(self):
        printer = self.printer
        printer.update()
        printer.crash(2)
        self.assertEqual(printer.server, "qidi")
        # The next install of the same program leaves it, and takes the launcher out.
        restarts = printer.restarts()
        self.assertEqual(printer.update(), "")
        self.assertEqual((printer.start(), printer.restarts()), (QIDI, restarts))
        self.assertIn("without answering", printer.switch("status"))
        self.program_of_the_next_release()
        printer.update()
        self.assertEqual(printer.server, "moonruster")
        folders = list(printer.path(moonruster.DIRECTORY).iterdir())
        self.assertEqual([(folder / "moonruster").read_bytes() for folder in folders], [self.program.read_bytes()])
        # QIDI's unit with another command, as a firmware update may bring.
        unit = printer.root / "etc/systemd/system/moonraker.service"
        unit.write_text(UNIT.replace("moonraker.py", "moonraker.py -v"), encoding="utf-8")
        printer.update()
        self.assertIn("-v", printer.start())

    def test_a_moonraker_starts_after_a_power_cut_anywhere(self):
        """An install, an update, one that QIDI's Moonraker takes over in, `off`, `on`, and uninstall, cut before each
        change, with everything not flushed lost and with everything kept, as storage may write what wasn't flushed
        too."""
        def update(printer):
            self.program_of_the_next_release()
            printer.update()

        def failing_install(printer):
            printer.connects = {"qidi"}
            printer.update()

        operations = {"install": (False, Printer.update), "failing install": (False, failing_install),
                      "on": (False, lambda printer: printer.switch("on")),
                      "off": (True, lambda printer: printer.switch("off")),
                      "update": (True, update),
                      "QIDI's changed": (True, lambda printer: (printer.change_qidis(), printer.update())),
                      "uninstall": (True, lambda printer: moonruster.remove(**printer.seams()))}
        programs = {b"\x7fELF this package's Moonruster", b"\x7fELF the next release's Moonruster"}
        for name, (on, operation) in operations.items():
            self.program.write_bytes(b"\x7fELF this package's Moonruster")
            if on:
                self.printer.switch("on")
            cuts = []

            def cut(recorder, index):
                folder = Path(tempfile.mkdtemp(dir=self.package))
                recorder.cut_copy(str(folder / "lost"))
                shutil.copytree(self.printer.root, folder / "kept")
                cuts.extend(((index, folder / "lost"), (index, folder / "kept")))

            recorder = CrashRecorder(self.printer.root, points=range(200), on_point=cut)
            printer = Printer(self.printer.root, recorder=recorder)
            with recorder:
                operation(printer)
            self.assertGreater(len(cuts), 5)
            for index, copy in cuts:
                with self.subTest(operation=name, cut=index, unflushed=copy.name):
                    after = Printer(copy)
                    started = after.start()
                    if started != QIDI:
                        self.assertIn(after.path(started[0]).read_bytes(), programs)
                        self.assertEqual(started[1:], QIDI[1:])
                    # The next install ends where it would have.
                    after.update()
                    off, fell_back = (copy / DATA / moonruster.OFF).exists(), name == "failing install"
                    if not fell_back:
                        self.assertEqual(after.server, "qidi" if off else "moonruster")
                    after.switch("on")
                    self.assertEqual(after.server, "moonruster")
                    moonruster.remove(**after.seams())
                    left = {path: data for path, data in snapshot_tree(copy).items() if not path.startswith("systemd/")}
                    self.assertEqual(left, self.before)
            self.printer = Printer(self.printer.root)
            moonruster.remove(**self.printer.seams())
            self.assertEqual(self.files(), self.before)


class LifecycleTests(unittest.TestCase):
    def test_a_qidi_firmware_update_leaves_it_running(self):
        """QIDI's package stops Moonraker and replaces it, and Valve Oil's install for the new firmware follows."""
        from installer.tests.safety import scenarios, start_states

        scenario = scenarios.by_id("firmware_update-max4-installed")
        fix = start_states.fixture("max4", scenario.firmware_version)
        with fix.active():
            root = temp_path("vo-moonruster-firmware-") / "root"
            printer = start_states.make_printer(fix, "installed", root)
            self.assertEqual(moonraker_unit.server(root), "moonruster")
            scenario.run(scenarios.Run(printer, HostCommands(root)))
            self.assertEqual(moonraker_unit.server(root), "moonruster")

    def test_installs_turn_it_on_and_uninstall_removes_it(self):
        """The installer's own install, which updates and QIDI firmware updates run too, and its uninstall."""
        from installer.tests.safety import scenarios, start_states

        fix = start_states.fixture("plus5")
        with fix.active():
            root = temp_path("vo-moonruster-lifecycle-") / "root"
            root.mkdir()
            start_states.build_stock(root, fix)
            unit = root / "etc/systemd/system/moonraker.service"
            qidis = unit.read_bytes()
            printer = start_states._printer(root, fix)
            install = scenarios.by_id("install-plus5-stock").run

            def installed() -> str | None:
                install(scenarios.Run(printer, HostCommands(root)))
                return moonraker_unit.server(root)

            self.assertEqual(installed(), "moonruster")
            moonruster.PROGRAM.write_bytes(b"\x7fELF the next release's")
            self.assertEqual(installed(), "moonruster")
            dropin = root / moonruster.DROPIN_FILE.lstrip("/")
            self.assertIn(moonruster._sha256(moonruster.PROGRAM.read_bytes()), dropin.read_text(encoding="utf-8"))
            run = scenarios.Run(printer, HostCommands(root))
            moonruster.run_moonruster(paths=printer.paths, reporter=run.reporter, action="off", environ=printer.env,
                                      run=run.host, urlopen=run.urlopen())
            self.assertEqual(installed(), "qidi")
            data = printer.paths.printer_data_root
            self.assertTrue((data / moonruster.OFF).exists())
            scenarios.uninstall(run)
            for path in (dropin, root / moonruster.DIRECTORY.lstrip("/"), data / moonruster.NOTE,
                         data / moonruster.DATABASE_COPY, data / moonruster.OFF):
                self.assertFalse(path.exists(), path)
            self.assertEqual(unit.read_bytes(), qidis)


if __name__ == "__main__":
    unittest.main()
