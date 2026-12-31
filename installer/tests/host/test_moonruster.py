"""moonruster.sh and the launcher it puts before the two Moonrakers: off changes nothing, a Moonraker starts after a
power cut anywhere, and Moonruster goes back to QIDI's by itself when it doesn't stay up. scripts/check_moonruster.py
runs the same on the real servers."""
from __future__ import annotations

import io
import json
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stderr, suppress
from pathlib import Path
from unittest import mock

from installer.runtime import moonruster
from installer.runtime.cli import main, resolve_runtime_paths
from installer.runtime.errors import ActivePrintError, InstallerError
from installer.runtime.reporter import PlainReporter
from installer.tests.helpers import build_env, load_source, snapshot_tree, temp_path
from installer.tests.host.commands import HostCommands
from installer.tests.safety.recorder import CrashRecorder

QIDI = ["/home/qidi/moonraker-env/bin/python", "/home/qidi/moonraker/moonraker/moonraker.py", "-d",
        "/home/qidi/printer_data"]
UNIT = "[Service]\nType=simple\nExecStart=" + " ".join(QIDI) + "\nRestart=always\n"
DATA = "home/qidi/printer_data"


class Printer(HostCommands):
    """A printer with QIDI's Moonraker. A restart of moonraker.service starts what the unit and its drop-in say."""

    def __init__(self, root: Path, **kwargs) -> None:
        super().__init__(root, **kwargs)
        self.environ = {**build_env(root / DATA, moonraker_url="http://moonraker/printer/objects/query?print_stats"),
                        "VO_SYSTEM_ROOT": str(root)}
        self.paths = resolve_runtime_paths(bundle_root=moonruster.SYSTEM.parents[1], environ=self.environ)
        self.out = io.StringIO()
        self.state, self.unsupported, self.connects = "standby", "", True
        self.server: str | None = "qidi"
        self.now = 1_000_000.0

    def run(self, argv, *, sudo, input=None, binary=False):
        if argv[1:2] == ["--unsupported"]:
            from subprocess import CompletedProcess
            failed = self.unsupported.startswith("error")
            return CompletedProcess(argv, int(failed), "" if failed else self.unsupported,
                                    self.unsupported if failed else "")
        result = super().run(argv, sudo=sudo, input=input, binary=binary)
        if argv == ["systemctl", "restart", "moonraker.service"]:
            self.stop("success")
            self.start()
        return result

    def launcher(self, line: str):
        """The installed launcher that a line of the drop-in runs, on this printer's files, and its arguments."""
        words = line.split("=", 1)[1].split()
        assert words[:2] == ["/usr/bin/python3", "-I"], words
        module = load_source("vo_moonraker_launch", self.path(words[2]))
        module.NOTE = str(self.root / DATA / moonruster.NOTE)
        module.watch_apart = module.limit_memory = lambda *arguments: None
        return module, words[3:]

    def lines(self, name: str) -> list[str]:
        dropin = self.path(moonruster.DROPIN_FILE)
        text = dropin.read_text(encoding="utf-8") if dropin.exists() else ""
        return [line for line in text.splitlines() if line.startswith(name + "=/")]

    def start(self) -> list[str]:
        """What systemd starts for moonraker.service: the command that ends up running."""
        self.now += 1
        started = []
        line = next(iter(self.lines("ExecStart")), None)
        if line is None:
            started.append(QIDI)
        else:
            module, words = self.launcher(line)

            def execve(program, command, environment):
                started.append([program, *command[1:]])
                raise _Started

            with mock.patch.object(module.time, "time", return_value=self.now), suppress(_Started), \
                    redirect_stderr(io.StringIO()):
                module.start(words[1], words[2:], execve=execve)
        self.server = "qidi" if started[0][0] == QIDI[0] else "moonruster"
        return started[0]

    def stop(self, result: str) -> None:
        self.server = None
        for line in self.lines("ExecStopPost"):
            module, words = self.launcher(line)
            assert words == ["stopped"], words
            module.stopped(result, self.now)

    def answer(self, seconds: float) -> None:
        """Moonruster answers for this long after its start."""
        module, _ = self.launcher(self.lines("ExecStart")[0])
        clock = {"now": 0.0}

        def sleep(wait):
            clock["now"] += wait
            if clock["now"] > seconds:
                raise _Started

        with mock.patch.object(module, "answers", return_value=True), suppress(_Started):
            module.watch(clock=lambda: clock["now"], sleep=sleep)

    def urlopen(self, request, timeout=None):
        url = request if isinstance(request, str) else request.full_url
        if self.server is None:
            raise OSError("nothing listens")
        if url.endswith("/server/info"):
            connected = self.connects or self.server == "qidi"
            return io.BytesIO(json.dumps({"result": {"klippy_connected": connected}}).encode())
        return io.BytesIO(json.dumps({"result": {"status": {
            "print_stats": {"state": self.state}, "virtual_sdcard": {"is_active": False}}}}).encode())

    def seams(self) -> dict:
        clock = {"now": 0.0}

        def sleep(seconds):
            clock["now"] += seconds

        return {"paths": self.paths, "reporter": PlainReporter(self.out), "environ": self.environ, "run": self,
                "urlopen": self.urlopen, "sleep": sleep, "clock": lambda: clock["now"]}

    def switch(self, action: str, answer: str = "Y") -> str:
        self.out.truncate(0)
        moonruster.run_moonruster(action=action, input_stream=io.StringIO(answer + "\n"), **self.seams())
        return self.out.getvalue()

    @property
    def note(self) -> dict:
        return json.loads((self.root / DATA / moonruster.NOTE).read_text(encoding="utf-8"))


class _Started(BaseException):
    """What an exec does: the launcher never returns."""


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

    def test_off_is_the_printer_as_it_was(self):
        """Printers whose operators never asked for Moonruster run exactly what they ran before."""
        printer = self.printer
        moonruster.refresh(**printer.seams())
        moonruster.remove(**printer.seams())
        self.assertIn("Moonruster is off", printer.switch("status"))
        self.assertEqual(self.files(), self.before)
        self.assertEqual(printer.recorder.events, [])
        # Turned on and off again, only the copy of the database stays, until uninstall.
        printer.switch("on")
        self.assertEqual(printer.server, "moonruster")
        self.assertIn("is on and runs", printer.switch("status"))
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
        copy = printer.root / DATA / moonruster.DATABASE_COPY
        self.assertEqual({name for name in self.files() if name not in self.before},
                         {f"{DATA}/{moonruster.DATABASE_COPY}"})
        self.assertEqual(copy.stat().st_mode & 0o777, 0o600)
        with closing(sqlite3.connect(copy)) as database:
            self.assertEqual(database.execute("SELECT job FROM history").fetchall(), [("benchy",)])
        moonruster.remove(**printer.seams())
        self.assertEqual(self.files(), self.before)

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

    def test_what_moonruster_leaves_out_is_said_before_anything_changes(self):
        printer = self.printer
        printer.unsupported = "update_manager obico\ntheir_component\n"
        said = printer.switch("on", answer="N")
        self.assertIn("[update_manager obico]", said)
        self.assertIn("[their_component]", said)
        self.assertEqual(self.files(), self.before)
        printer.switch("on")
        self.assertEqual(printer.server, "moonruster")
        printer.switch("off")
        printer.unsupported = "error: No files matching include directive"
        with self.assertRaisesRegex(InstallerError, "No files matching"):
            printer.switch("on")
        self.assertFalse(printer.path(moonruster.DROPIN_FILE).exists())

    def test_on_puts_qidis_moonraker_back_when_moonruster_doesnt_reach_klipper(self):
        printer = self.printer
        printer.connects = False
        with self.assertRaisesRegex(InstallerError, "QIDI's Moonraker runs again"):
            printer.switch("on")
        self.assertEqual(printer.server, "qidi")
        self.assertFalse(printer.path(moonruster.DROPIN_FILE).exists())
        self.assertFalse(printer.path(moonruster.DIRECTORY).exists())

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

    def test_an_update_keeps_the_choice_and_tries_another_program(self):
        printer = self.printer
        printer.switch("on")
        restarts = len(printer.recorder.changes("service"))
        moonruster.refresh(**printer.seams())
        self.assertEqual(len(printer.recorder.changes("service")), restarts)  # nothing new, so no restart
        for _ in range(2):
            printer.stop("signal")
            printer.start()
        self.assertEqual(printer.server, "qidi")
        self.program.write_bytes(b"\x7fELF the next package's Moonruster")
        moonruster.refresh(**printer.seams())
        self.assertEqual(printer.server, "moonruster")
        folders = list(printer.path(moonruster.DIRECTORY).iterdir())
        self.assertEqual([(folder / "moonruster").read_bytes() for folder in folders], [self.program.read_bytes()])
        # QIDI's unit with another command, as a firmware update may bring.
        unit = printer.root / "etc/systemd/system/moonraker.service"
        unit.write_text(UNIT.replace("moonraker.py", "moonraker.py -v"), encoding="utf-8")
        moonruster.refresh(**printer.seams())
        self.assertIn("-v", printer.start())

    def test_a_moonraker_starts_after_a_power_cut_anywhere(self):
        """`on`, `off`, an update, and uninstall, cut before each change, with everything not flushed lost and with
        everything kept, as storage may write what wasn't flushed too."""
        def update(printer):
            self.program.write_bytes(b"\x7fELF the next package's Moonruster")
            moonruster.refresh(**printer.seams())

        operations = {"on": (False, lambda printer: printer.switch("on")),
                      "off": (True, lambda printer: printer.switch("off")),
                      "update": (True, update),
                      "uninstall": (True, lambda printer: moonruster.remove(**printer.seams()))}
        programs = {b"\x7fELF this package's Moonruster", b"\x7fELF the next package's Moonruster"}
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
                    # The next run ends where it would have.
                    after.switch("on")
                    self.assertEqual(after.server, "moonruster")
                    moonruster.remove(**after.seams())
                    left = {path: data for path, data in snapshot_tree(copy).items() if not path.startswith("systemd/")}
                    self.assertEqual(left, self.before)
            self.printer = Printer(self.printer.root)
            moonruster.remove(**self.printer.seams())
            self.assertEqual(self.files(), self.before)


class LifecycleTests(unittest.TestCase):
    def test_an_install_refreshes_it_and_uninstall_removes_it(self):
        """The installer's own install, which updates and QIDI firmware updates run too, and its uninstall."""
        from installer.tests.safety import scenarios, start_states

        fix = start_states.fixture("plus5")
        with fix.active():
            root = temp_path("vo-moonruster-lifecycle-") / "root"
            root.mkdir()
            start_states.build_installed(root, fix)
            printer = start_states._printer(root, fix)
            unit = root / "etc/systemd/system/moonraker.service"
            unit.parent.mkdir(parents=True, exist_ok=True)
            unit.write_text(UNIT, encoding="utf-8")
            host = HostCommands(root)
            seams = {"paths": printer.paths, "reporter": PlainReporter(io.StringIO()), "environ": printer.env,
                     "run": host, "urlopen": scenarios.Run(printer, host).urlopen()}
            data, dropin = printer.paths.printer_data_root, root / moonruster.DROPIN_FILE.lstrip("/")
            program = temp_path("vo-moonruster-package-") / "moonruster"
            with mock.patch.object(moonruster, "PROGRAM", program):
                program.write_bytes(b"\x7fELF")
                scenarios.by_id("install-plus5-installed").run(scenarios.Run(printer, host))
                self.assertFalse(dropin.exists())
                launcher = moonruster._launcher()
                launcher.NOTE = str(data / moonruster.NOTE)
                launcher.write_note(launcher.new_note(moonruster._sha256(program.read_bytes())))
                (data / moonruster.DATABASE_COPY).write_bytes(b"")
                moonruster._Switch(**seams).put_in_place()
                program.write_bytes(b"\x7fELF the next release's")
                scenarios.by_id("install-plus5-installed").run(scenarios.Run(printer, host))
                self.assertIn(moonruster._sha256(program.read_bytes()), dropin.read_text(encoding="utf-8"))
                scenarios.uninstall(scenarios.Run(printer, host))
            for path in (dropin, root / moonruster.DIRECTORY.lstrip("/"), data / moonruster.NOTE,
                         data / moonruster.DATABASE_COPY):
                self.assertFalse(path.exists(), path)
            self.assertEqual(unit.read_text(encoding="utf-8"), UNIT)


if __name__ == "__main__":
    unittest.main()
