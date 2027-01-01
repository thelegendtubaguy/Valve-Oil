"""The launcher klipper.service runs at every Klipper start (installer/system/vo_klipper_launch.py): it always starts
Valve Oil's Klipper, never QIDI's, and records the start and anything in the tree that no longer fits the printer. The
tree here is built by the installer's own staging, so these cases also hold the installer and the launcher to the same
marker."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

from installer.runtime import auto_update, cli, klipper_tree, messages, safety, system_optimizations
from installer.runtime.cli import resolve_runtime_paths
from installer.runtime.errors import KlipperTreeRefusedError
from installer.runtime.manifest import load_manifest
from installer.runtime.reporter import PlainReporter
from installer.runtime.runner import run_install
from installer.tests.helpers import (
    REPO_ROOT,
    build_env,
    fake_host_run,
    fake_klipper_tree,
    fake_system_root,
    load_source,
    moonraker_urlopen,
    snapshot_tree,
    stock_printer_data,
    temp_path,
)

LAUNCHER = load_source("vo_klipper_launch", klipper_tree.LAUNCHER_PAYLOAD)
FIRMWARE = "01.01.07.01"
SOC = {"version": FIRMWARE, "file": "QD_MAX4_SOC_01.01.07.01_Release_NA"}
QIDI_ARGS = ["/home/qidi/klipper/klippy/klippy.py", "/home/qidi/printer_data/config/printer.cfg",
             "-I", "/home/qidi/printer_data/comms/klippy.serial", "-l", "/home/qidi/printer_data/logs/klippy.log",
             "-a", "/home/qidi/printer_data/comms/klippy.sock"]


class _Started(BaseException):
    """What a successful exec does: the launcher never returns."""


class LauncherTests(unittest.TestCase):
    def setUp(self):
        root = temp_path("vo-klipper-launcher-")
        manifest, tree_source = fake_klipper_tree(root, load_manifest(REPO_ROOT / "installer/package.yaml"), FIRMWARE,
                                                  unit=False)
        with tree_source:
            tree = klipper_tree.plan(
                source=klipper_tree.TREE_SOURCE, printer="max4", firmware=FIRMWARE, package_version="test",
                extra_modules=(), qidi_modules=manifest.system_optimizations.klipper_tree.modules_for(FIRMWARE),
            )
            klipper_tree.stage(tree, root / "home/qidi/vo-klipper", qidi_klippy=root / "home/qidi/klipper/klippy", soc=SOC)
        self.root = root
        self.data = root / "home/qidi/printer_data"
        self.data.mkdir(parents=True)
        self.tree = root / "home/qidi/vo-klipper"
        self.qidi = root / "home/qidi/klipper/klippy"
        self.paths = {
            "qidi_klippy": str(self.qidi),
            "tree_root": str(self.tree),
            "printer_data": str(self.data),
            "firmware_manifest": str(root / "firmware_manifest.json"),
        }
        (root / "firmware_manifest.json").write_text(json.dumps({"SOC": SOC}), encoding="utf-8")

    def start(self, argv=QIDI_ARGS, paths=None, execve=None):
        """One Klipper start: what was executed, with what arguments, environment, and folder."""
        started = {}

        def default_execve(program, args, env):
            started.update(program=program, args=args, env=env, cwd=chdir.call_args_list[-1].args[0])
            raise _Started

        with mock.patch.object(LAUNCHER.os, "chdir") as chdir, self.assertRaises(_Started):
            LAUNCHER.main(list(argv), paths={**self.paths, **(paths or {})}, execve=execve or default_execve)
        return started

    def status(self):
        return json.loads((self.data / klipper_tree.STATUS_FILE).read_text(encoding="utf-8"))

    def acknowledge(self):
        (self.data / klipper_tree.READY_FILE).write_text(json.dumps({"launch_id": self.status()["launch_id"]}))

    def test_every_start_runs_valve_oils_klipper_and_records_what_changed(self):
        def touch_later(path):
            os.utime(path, ns=(path.stat().st_mtime_ns + 5_000_000_000,) * 2)

        def replace_same_size(path):
            path.write_bytes(bytes(byte ^ 1 for byte in path.read_bytes()))

        cases = {
            # name: (change, problem code)
            "everything fits": (lambda: None, None),
            # What releases up to 26.12.17.1 read: the operator's choice, the installer's hold, and a QIDI firmware
            # update's record each made it start QIDI's Klipper.
            "QIDI's Klipper chosen by an earlier release": (
                lambda: (self.data / klipper_tree.CHOICE_FILE).write_text(json.dumps({"use": "qidi"})), None),
            "an earlier release's installer hold": (
                lambda: (self.data / klipper_tree.HOLD_FILE).write_text(json.dumps({"reason": "installer"})), None),
            "a QIDI firmware update pending": (
                lambda: (self.data / ".vo_firmware_update_pending.json").write_text("{}"), None),
            "no tree": (lambda: shutil.rmtree(self.tree), "not_installed"),
            "a tree without its marker": (lambda: (self.tree / klipper_tree.MARKER).unlink(), "not_installed"),
            "other firmware": (lambda: Path(self.paths["firmware_manifest"]).write_text(
                json.dumps({"SOC": {**SOC, "version": "01.01.07.02"}}), encoding="utf-8"), "firmware_changed"),
            "no firmware manifest": (lambda: Path(self.paths["firmware_manifest"]).unlink(), "firmware_changed"),
            "a QIDI module changed": (lambda: replace_same_size(self.qidi / "extras/box_stepper.so"),
                                      "qidi_modules_changed"),
            "a QIDI module added": (lambda: (self.qidi / "extras/new.so").write_bytes(b"new"), "qidi_modules_changed"),
            # Valve Oil's Klipper imports its own module of that name.
            "a compiled copy of a module the tree has its own of": (
                lambda: (self.qidi / "extras/heaters.cpython-39-aarch64-linux-gnu.so").write_bytes(b"heaters"), None),
            # As every printer has them, and an earlier QIDI image left a compiled heater_feng on some Max 4s.
            "QIDI modules no printer uses": (
                lambda: [(self.qidi / f"{module}.cpython-39-aarch64-linux-gnu.so").write_bytes(b"any build")
                         for module in klipper_tree.UNUSED_MODULES], None),
            "a tree file changed": (lambda: replace_same_size(self.tree / "klippy/klippy.py"), "tree_changed"),
            "a copied QIDI module removed": (lambda: (self.tree / "klippy/extras/box_stepper.so").unlink(),
                                             "tree_changed"),
            "a tree file touched, its content the same": (lambda: touch_later(self.tree / "klippy/klippy.py"), None),
            # Klipper would try to rebuild the library, and the printers have no compiler.
            "a C helper source newer than the library": (
                lambda: touch_later(self.tree / "klippy/chelper/serialqueue.c"), "tree_changed"),
            "vo_klippy.so changed": (lambda: replace_same_size(self.tree / klipper_tree.VO_KLIPPY), "tree_changed"),
            "vo_klippy.so removed": (lambda: (self.tree / klipper_tree.VO_KLIPPY).unlink(), "tree_changed"),
            "vo_klippy.so newer than the C helper library": (lambda: touch_later(self.tree / klipper_tree.VO_KLIPPY),
                                                             "tree_changed"),
        }
        for name, (change, code) in cases.items():
            with self.subTest(name):
                self.setUp()
                change()
                started = self.start()
                status = self.status()
                self.assertEqual(started["args"], ["/home/qidi/klippy-env/bin/python",
                                                   str(self.tree / "klippy/klippy.py"), *QIDI_ARGS[1:]])
                self.assertEqual(started["env"][LAUNCHER.LAUNCH_ENV], status["launch_id"])
                self.assertEqual((status["running"], status["problem_code"]), ("valve_oil", code))
                self.assertEqual(status["problem"], LAUNCHER.PROBLEMS[code] if code else None)

    def test_valve_oils_klipper_starts_from_its_tree_with_qidis_arguments(self):
        started = self.start()
        status = self.status()
        self.assertEqual(started["args"], ["/home/qidi/klippy-env/bin/python", str(self.tree / "klippy/klippy.py"),
                                           *QIDI_ARGS[1:]])
        self.assertEqual(started["cwd"], str(self.tree))
        self.assertEqual(started["env"][LAUNCHER.LAUNCH_ENV], status["launch_id"])
        self.assertEqual((status["running"], status["attempts"], status["firmware"], status["version"]),
                         ("valve_oil", 1, FIRMWARE, "v0.14.0-valve-oil-test"))
        # The Q2's stock klipper.env names QIDI's klippy.py through the /home/mks link to /home/qidi.
        started = self.start(argv=["/home/mks/klipper/klippy/klippy.py", *QIDI_ARGS[1:]])
        self.assertEqual(started["args"], ["/home/qidi/klippy-env/bin/python", str(self.tree / "klippy/klippy.py"),
                                           *QIDI_ARGS[1:]])
        # A command that names no klippy.py gets the tree's first.
        started = self.start(argv=QIDI_ARGS[1:])
        self.assertEqual(started["args"], ["/home/qidi/klippy-env/bin/python", str(self.tree / "klippy/klippy.py"),
                                           *QIDI_ARGS[1:]])

    def test_a_tree_staged_with_its_bytecode_still_starts(self):
        # Install compiles the tree with Klipper's Python, so Klipper's first start on it reads bytecode instead of
        # compiling every module. The bytecode is beside the files the marker records and changes none of them.
        for python in (Path(sys.executable), self.root / "missing-python"):
            with self.subTest(python=python.name):
                manifest, tree_source = fake_klipper_tree(self.root, load_manifest(REPO_ROOT / "installer/package.yaml"),
                                                          FIRMWARE, unit=False)
                shutil.rmtree(self.tree)
                with tree_source:
                    tree = klipper_tree.plan(
                        source=klipper_tree.TREE_SOURCE, printer="max4", firmware=FIRMWARE, package_version="test",
                        extra_modules=(), qidi_modules=manifest.system_optimizations.klipper_tree.modules_for(FIRMWARE),
                    )
                    klipper_tree.stage(tree, self.tree, qidi_klippy=self.qidi, soc=SOC, python=python)
                    self.assertEqual(klipper_tree.state(self.tree, tree), klipper_tree.CURRENT)
                    modules = [path for path in self.tree.rglob("*.py")]
                    compiled = [Path(importlib.util.cache_from_source(str(path))).is_file() for path in modules]
                    self.assertTrue(modules)
                    # A Python that can't run leaves the tree as it would be without the bytecode.
                    self.assertEqual(compiled, [python.exists()] * len(modules))
                    self.assertEqual(self.start()["args"][1], str(self.tree / "klippy/klippy.py"))
                    self.assertIsNone(self.status()["problem_code"])

    def test_starts_without_ready_are_counted_until_one_is_acknowledged(self):
        for attempt in range(1, 6):
            started = self.start()
            self.assertEqual(started["args"][1], str(self.tree / "klippy/klippy.py"))
            self.assertEqual(self.status()["attempts"], attempt)
            self.assertEqual(klipper_tree.failing_to_start(self.data), attempt >= klipper_tree.FAILED_STARTS)
        # A start Klipper acknowledged isn't failing, and the next start counts afresh.
        self.acknowledge()
        self.assertFalse(klipper_tree.failing_to_start(self.data))
        for _ in range(3):
            self.start()
            self.assertEqual(self.status()["attempts"], 1)
            self.acknowledge()
        # So does a tree installed again.
        for _ in range(2):
            self.start()
        os.utime(self.tree / klipper_tree.MARKER, ns=(1, 1))
        self.start()
        self.assertEqual(self.status()["attempts"], 1)

    def test_any_error_still_starts_valve_oils_klipper(self):
        expected = ["/home/qidi/klippy-env/bin/python", str(self.tree / "klippy/klippy.py"), *QIDI_ARGS[1:]]
        # The launcher's own checks fail.
        with mock.patch.object(LAUNCHER, "problem", side_effect=RuntimeError("broken")):
            started = self.start()
        self.assertEqual((started["args"], self.status()["problem_code"]), (expected, "error"))
        self.assertEqual(self.status()["problem"], LAUNCHER.PROBLEMS["error"])
        # The status can't be written.
        (self.data / klipper_tree.STATUS_FILE).unlink()
        (self.data / klipper_tree.STATUS_FILE).mkdir()
        self.assertEqual(self.start()["args"], expected)
        # Its folder is gone: Python then fails, and systemd starts the launcher again, never QIDI's Klipper.
        started = self.start(paths={"tree_root": str(self.root / "gone")})
        self.assertEqual(started["args"][1], str(self.root / "gone/klippy/klippy.py"))
        # An exec that fails leaves the launcher, which never runs QIDI's command.
        calls = []

        def execve(program, args, env):
            calls.append(args)
            raise OSError("exec format error")

        with mock.patch.object(LAUNCHER.os, "chdir"), self.assertRaises(OSError):
            LAUNCHER.main(list(QIDI_ARGS), paths=self.paths, execve=execve)
        self.assertEqual(calls, [expected])


class HaltedKlipperTests(unittest.TestCase):
    """An install over Valve Oil repairs a Klipper that isn't running normally (safety.klipper_halted), with Valve Oil's
    Klipper installed before the restart (runner._restart_halted_klipper)."""

    def printer_data(self, attempts, acknowledged=False):
        data = temp_path("vo-klipper-halted-")
        (data / klipper_tree.STATUS_FILE).write_text(json.dumps({"running": "valve_oil", "launch_id": "a" * 32,
                                                                 "attempts": attempts}), encoding="utf-8")
        if acknowledged:
            (data / klipper_tree.READY_FILE).write_text(json.dumps({"launch_id": "a" * 32}), encoding="utf-8")
        return data

    def urlopen_for(self, answers, posts=None):
        answers = iter(answers)

        class Response(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def urlopen(request, timeout=None):
            if not isinstance(request, str):
                posts.append(request.full_url.split("moonraker", 1)[1])
                return Response(b"{}")
            answer = next(answers)
            if answer is None:
                raise OSError("Klippy Disconnected")
            pid, state = answer
            return Response(json.dumps({"result": {"process_id": pid, "state": state}}).encode())
        return urlopen

    def halted(self, answer, data):
        return safety.klipper_halted("http://moonraker", urlopen=self.urlopen_for([answer]), printer_data_root=data)

    def test_what_counts_as_a_klipper_to_repair(self):
        failing = self.printer_data(klipper_tree.FAILED_STARTS)
        for answer, data, halted in (
            ((10, "error"), None, True),
            ((10, "shutdown"), None, True),
            ((10, "ready"), failing, False),
            # Starting, after starts that never became ready.
            ((10, "startup"), failing, True),
            ((10, "startup"), self.printer_data(klipper_tree.FAILED_STARTS - 1), False),
            # Nothing answers: neither Moonraker nor Klipper's API socket.
            (None, failing, True),
            (None, self.printer_data(klipper_tree.FAILED_STARTS, acknowledged=True), False),
            (None, self.printer_data(klipper_tree.FAILED_STARTS - 1), False),
            (None, None, False),
        ):
            with self.subTest(answer=answer, data=data):
                self.assertEqual(self.halted(answer, data), halted)
        # A Klipper whose API socket answers may be printing.
        with mock.patch.object(safety, "_klipper_api", return_value={"state": "ready"}):
            self.assertFalse(self.halted(None, failing))

    def test_a_board_left_shut_down_gets_a_firmware_restart(self):
        from installer.runtime import runner
        # The Smart 5's mainboard stays shut down across the service restart, so a firmware restart follows.
        data = temp_path("vo-klipper-restart-")
        paths = types.SimpleNamespace(printer_data_root=data, moonraker_url="http://moonraker",
                                      restart_marker_path=data / ".vo_klipper_restart_required")
        manifest = load_manifest(REPO_ROOT / "installer/package.yaml")
        lines = []
        reporter = types.SimpleNamespace(line=lines.append, debug=lambda **_k: None)
        for answers, restarted in (([(10, "shutdown"), (11, "shutdown"), (11, "startup"), (11, "ready")], True),
                                   ([(10, "error"), (11, "error"), (11, "error"), (11, "error")], False)):
            with self.subTest(restarted=restarted):
                posts = []
                urlopen = self.urlopen_for([*answers, (11, answers[-1][1])] * 3, posts)
                with mock.patch.object(runner, "restart_klipper_service",
                                       side_effect=runner.ProcessRestartError("not ready")):
                    if restarted:
                        runner._restart_halted_klipper(paths=paths, manifest=manifest, reporter=reporter,
                                                       urlopen=urlopen, sleep=lambda _s: None, attempts=3)
                    else:
                        with self.assertRaises(runner.HaltedKlipperDidNotStartError):
                            runner._restart_halted_klipper(paths=paths, manifest=manifest, reporter=reporter,
                                                           urlopen=urlopen, sleep=lambda _s: None, attempts=3)
                self.assertEqual(posts, ["/printer/firmware_restart"])


if __name__ == "__main__":
    unittest.main()


class RefusalTests(unittest.TestCase):
    """Valve Oil's Klipper is the only Klipper an installed printer runs, so an install refuses where it can't install
    it, before it changes anything (system_optimizations.klipper_tree_refusal)."""

    def printer(self, firmware="01.01.02.01", *, tree=True):
        manifest = load_manifest(REPO_ROOT / "installer/package.yaml")
        printer_root = stock_printer_data(manifest, firmware, homing=b"# QIDI's homing.py\n")
        root = fake_system_root()
        patch = contextlib.nullcontext()
        if tree:
            manifest, patch = fake_klipper_tree(root, manifest, firmware)
        env = build_env(printer_root, moonraker_url="http://moonraker.invalid")
        env[system_optimizations.SYSTEM_ROOT_ENV] = str(root)
        paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ=env)
        return paths, manifest, env, root, patch

    def refusal(self, paths, manifest, env, *, publish=True):
        output = io.StringIO()
        return system_optimizations.klipper_tree_refusal(paths, manifest, env, PlainReporter(output),
                                                         publish=publish), output.getvalue()

    def test_what_keeps_valve_oils_klipper_from_being_installed(self):
        paths, manifest, env, root, patch = self.printer()
        with patch:
            self.assertEqual(self.refusal(paths, manifest, env), (None, ""))
            # QIDI's modules aren't the ones it was checked with: the modules report and its issue link come first,
            # and a dry run publishes neither.
            module = root / klipper_tree.QIDI_KLIPPY.lstrip("/") / "extras/box_stepper.so"
            module.write_bytes(b"QIDI's newer box_stepper\n")
            report = paths.printer_data_root / "logs" / klipper_tree.MODULES_REPORT
            refusal, output = self.refusal(paths, manifest, env, publish=False)
            self.assertEqual(refusal, (system_optimizations.TREE_REFUSAL_MODULES,
                                       system_optimizations.KLIPPER_MODULES_CHANGED))
            self.assertFalse(report.exists())
            refusal, output = self.refusal(paths, manifest, env)
            self.assertEqual(refusal[0], system_optimizations.TREE_REFUSAL_MODULES)
            self.assertIn(str(report), output)
            self.assertEqual(json.loads(report.read_text(encoding="utf-8"))["changed"][0]["path"], "extras/box_stepper.so")
        # A ~/vo-klipper the installer didn't make, and a klipper.service that isn't QIDI's.
        paths, manifest, env, root, patch = self.printer()
        with patch:
            foreign = root / klipper_tree.TREE_ROOT.lstrip("/")
            (foreign / "klippy").mkdir(parents=True)
            self.assertEqual(self.refusal(paths, manifest, env)[0][0], system_optimizations.TREE_REFUSAL_FOREIGN)
            shutil.rmtree(foreign)
            unit = root / klipper_tree.UNIT_FILE.lstrip("/")
            unit.write_text(unit.read_text(encoding="utf-8").replace("$KLIPPER_ARGS", "-u $KLIPPER_ARGS"),
                            encoding="utf-8")
            self.assertEqual(self.refusal(paths, manifest, env)[0],
                             (system_optimizations.TREE_REFUSAL_UNIT, klipper_tree.UNIT_UNRECOGNIZED))
        # Firmware whose modules it wasn't checked with, as on the Max 4 before 01.01.07.01.
        paths, manifest, env, root, patch = self.printer("01.01.06.03", tree=False)
        self.assertEqual(self.refusal(paths, manifest, env)[0], (
            system_optimizations.TREE_REFUSAL_FIRMWARE,
            "Valve Oil's Klipper isn't checked with QIDI's Klipper modules of firmware 01.01.06.03 yet."))

    def test_a_section_of_a_module_it_leaves_out_is_refused_before_anything_changes(self):
        """Klipper wouldn't start with a section whose module isn't there, and an operator may have uncommented QIDI's
        [motion_accuracy_calibration] or added one of the others in a file of their own. Older firmware is refused for
        it too, before QIDI's firmware update, which would put the section back and then find the install refused."""
        for firmware, section in (("01.01.02.01", "motion_accuracy_calibration"), ("01.01.02.01", "heater_feng"),
                                  ("01.01.06.03", "heater_air")):
            with self.subTest(section=section):
                paths, manifest, env, root, patch = self.printer(firmware, tree=firmware != "01.01.06.03")
                printer_cfg = paths.printer_data_root / "config/printer.cfg"
                stock = printer_cfg.read_text(encoding="utf-8")
                (printer_cfg.parent / "own").mkdir()
                own = printer_cfg.parent / "own/heaters.cfg"
                own.write_text(f"#[{section}]\n[gcode_macro _{section}]\ngcode:\n", encoding="utf-8")
                printer_cfg.write_text("[include own/*.cfg]\n" + stock, encoding="utf-8")
                with patch:
                    self.assertNotEqual((self.refusal(paths, manifest, env)[0] or ("",))[0],
                                        system_optimizations.TREE_REFUSAL_SECTION)
                    own.write_text(f"[{section}]\nenable_calibration: True\n", encoding="utf-8")
                    self.assertEqual(self.refusal(paths, manifest, env)[0], (
                        system_optimizations.TREE_REFUSAL_SECTION,
                        messages.KLIPPER_SECTION_UNSUPPORTED.format(section=section, file="heaters.cfg")))
                    printer_before, root_before = snapshot_tree(paths.printer_data_root), snapshot_tree(root)
                    with self.assertRaisesRegex(KlipperTreeRefusedError, "heaters.cfg uses a QIDI Klipper module"):
                        run_install(paths, manifest, PlainReporter(io.StringIO()), input_stream=io.StringIO("yes\n"),
                                    urlopen=moonraker_urlopen(), environ=env, run=fake_host_run(root))
                self.assertEqual(snapshot_tree(paths.printer_data_root), printer_before)
                self.assertEqual(snapshot_tree(root), root_before)

    def test_an_automatic_update_says_why_it_was_refused(self):
        """An update's installer runs on its own, so its refusal reaches the owner only through the file the update
        gives it."""
        paths, manifest, env, root, patch = self.printer()
        stage = auto_update.staging_root(paths) / f"{auto_update.STAGING_PREFIX}test"
        stage.mkdir(parents=True)
        failure = stage / auto_update.FAILURE_FILE
        reason = messages.KLIPPER_SECTION_UNSUPPORTED.format(section="heater_feng", file="printer.cfg")
        with mock.patch.object(cli, "_install", side_effect=KlipperTreeRefusedError(reason)):
            self.assertEqual(cli.main(["install", "--yes", "--plain"], stream=io.StringIO(), bundle_root=REPO_ROOT,
                                      environ={**env, auto_update.FAILURE_FILE_ENV: str(failure)}), 1)
        self.assertIn(reason, failure.read_text(encoding="utf-8"))

    def test_an_install_that_refuses_changes_nothing(self):
        paths, manifest, env, root, _patch = self.printer("01.01.06.03", tree=False)
        printer_before, root_before = snapshot_tree(paths.printer_data_root), snapshot_tree(root)
        with self.assertRaises(KlipperTreeRefusedError) as refused:
            run_install(paths, manifest, PlainReporter(io.StringIO()), input_stream=io.StringIO("yes\n"),
                        urlopen=moonraker_urlopen(), environ=env, run=fake_host_run(root))
        self.assertEqual(str(refused.exception), messages.KLIPPER_TREE_REFUSED.format(
            reason="Valve Oil's Klipper isn't checked with QIDI's Klipper modules of firmware 01.01.06.03 yet."))
        self.assertEqual(snapshot_tree(paths.printer_data_root), printer_before)
        self.assertEqual(snapshot_tree(root), root_before)


class PackageTreeTests(unittest.TestCase):
    def test_the_prepared_c_declarations_are_the_trees_own(self):
        # chelper loads _chelper_cdef.py in place of parsing its declarations at every start, and only while it was
        # made from them; scripts/build_klipper_chelper.py makes it again after they change.
        chelper = klipper_tree.TREE_SOURCE / "klippy/chelper"
        source = load_source("vo_chelper_under_test", chelper / "__init__.py")
        prepared = (chelper / "_chelper_cdef.py").read_text(encoding="utf-8")
        self.assertIn(f"\nDEFS_SHA256 = {source.defs_sha256()!r}\n", prepared)
        try:
            import cffi
        except ImportError:
            return
        ffi = cffi.FFI()
        for declarations in source.defs_all:
            ffi.cdef(declarations)
        ffi.set_source("_chelper_cdef", None)
        generated = temp_path("vo-chelper-cdef-") / "_chelper_cdef.py"
        ffi.emit_python_code(str(generated))
        self.assertIn(generated.read_text(encoding="utf-8"), prepared)

    def test_the_vo_klippy_build_is_refused_unless_glibcs_python_can_load_it(self):
        from scripts import build_vo_services as build

        dynamic = (" 0x000000000000000e (SONAME)             Library soname: [libvo_klippy.so]\n"
                   " 0x000000000000000c (INIT)               0x1000\n")
        # readelf's view of a no_std probe built as scripts/build_vo_services.py builds the library.
        symbols = "\n".join((
            "Symbol table '.dynsym' contains 11 entries:",
            "   Num:    Value          Size Type    Bind   Vis      Ndx Name",
            "     0: 0000000000000000     0 NOTYPE  LOCAL  DEFAULT  UND ",
            "     1: 0000000000000a00     0 SECTION LOCAL  DEFAULT    9 .init",
            "     2: 0000000000000000     0 NOTYPE  WEAK   DEFAULT  UND _ITM_deregisterTMCloneTable",
            "     3: 0000000000000000     0 NOTYPE  WEAK   DEFAULT  UND _ITM_registerTMCloneTable",
            "     4: 0000000000000000     0 FUNC    WEAK   DEFAULT  UND __cxa_finalize",
            "     5: 0000000000000000     0 NOTYPE  WEAK   DEFAULT  UND __deregister_frame_info",
            "     6: 0000000000000000     0 NOTYPE  WEAK   DEFAULT  UND __register_frame_info",
            "     7: 0000000000000000     0 FUNC    GLOBAL DEFAULT  UND getauxval",
            "     8: 0000000000000000     0 FUNC    GLOBAL DEFAULT  UND memcpy",
            "     9: 0000000000000000     0 FUNC    GLOBAL DEFAULT  UND memset",
            "    10: 0000000000001234   120 FUNC    GLOBAL DEFAULT   12 vo_bulk_ring_init",
            "    12: 0000000000001334   120 FUNC    GLOBAL DEFAULT   12 vo_sweep_init",
        )) + "\n"
        self.assertEqual(build.library_problems(dynamic, symbols), [])
        needs_libc = dynamic + " 0x0000000000000001 (NEEDED)             Shared library: [libc.so]\n"
        self.assertIn("libc.so", build.library_problems(needs_libc, symbols)[0])
        calls_malloc = symbols + "    11: 0000000000000000     0 FUNC    GLOBAL DEFAULT  UND malloc\n"
        self.assertEqual(build.library_problems(dynamic, calls_malloc),
                         ["it leaves malloc to the process that loads it"])
        exports_other = symbols + "    11: 0000000000002000    16 FUNC    GLOBAL DEFAULT   12 rust_helper\n"
        self.assertEqual(build.library_problems(dynamic, exports_other),
                         ["it exports rust_helper, which isn't one of the library's functions"])
        no_exports = "".join(line + "\n" for line in symbols.splitlines() if " vo_" not in line)
        self.assertEqual(build.library_problems(dynamic, no_exports), ["it exports none of the library's functions"])

    def test_vo_klippy_is_staged_as_packaged_and_older_than_the_c_helper_library(self):
        root = temp_path("vo-klipper-vo-klippy-")
        manifest, tree_source = fake_klipper_tree(root, load_manifest(REPO_ROOT / "installer/package.yaml"), FIRMWARE,
                                                  unit=False)
        qidi = root / "home/qidi/klipper/klippy"
        pins = manifest.system_optimizations.klipper_tree.modules_for(FIRMWARE)
        with tree_source:
            tree = klipper_tree.plan(source=klipper_tree.TREE_SOURCE, printer="max4", firmware=FIRMWARE,
                                     package_version="test", extra_modules=(), qidi_modules=pins)
            target = root / "tree"
            klipper_tree.stage(tree, target, qidi_klippy=qidi, soc=SOC)
            self.assertEqual((target / klipper_tree.VO_KLIPPY).read_bytes(), klipper_tree.VO_KLIPPY_PAYLOAD.read_bytes())
            self.assertEqual(klipper_tree.read_marker(target)["files"][klipper_tree.VO_KLIPPY]["sha256"],
                             klipper_tree.sha256_file(klipper_tree.VO_KLIPPY_PAYLOAD))
            # Klipper rebuilds c_helper.so when anything beside it is newer, and the printers have no compiler.
            self.assertTrue(klipper_tree.chelper_newest(target))
            self.assertEqual(klipper_tree.state(target, tree), klipper_tree.CURRENT)
            # A library that isn't the one the plan was made with makes no tree, and neither does a package without one.
            other = root / "other_vo_klippy.so"
            other.write_bytes(b"\x7fELF another build")
            with mock.patch.object(klipper_tree, "VO_KLIPPY_PAYLOAD", other), \
                    self.assertRaises(klipper_tree.KlipperTreeError):
                klipper_tree.stage(tree, root / "changed", qidi_klippy=qidi, soc=SOC)
            self.assertFalse((root / "changed" / klipper_tree.MARKER).exists())
            unmade = klipper_tree.plan(source=klipper_tree.TREE_SOURCE, printer="max4", firmware=FIRMWARE,
                                       package_version="test", extra_modules=(), qidi_modules=pins)
            with mock.patch.object(klipper_tree, "VO_KLIPPY_PAYLOAD", root / "missing.so"), \
                    self.assertRaises(klipper_tree.KlipperTreeError):
                unmade.expected()
            # No module of Valve Oil's takes its place.
            module = root / "module.py"
            module.write_text("# a module\n", encoding="utf-8")
            with self.assertRaises(klipper_tree.KlipperTreeError):
                klipper_tree.plan(source=klipper_tree.TREE_SOURCE, printer="max4", firmware=FIRMWARE,
                                  package_version="test", extra_modules=[(module, klipper_tree.VO_KLIPPY)],
                                  qidi_modules=pins)

    def test_a_pinned_module_the_tree_has_in_python_makes_no_tree(self):
        # Python loads a compiled module ahead of a .py of the same name, so QIDI's would run without a message.
        root = temp_path("vo-klipper-own-module-")
        manifest, tree_source = fake_klipper_tree(root, load_manifest(REPO_ROOT / "installer/package.yaml"), FIRMWARE,
                                                  unit=False)
        pins = dict(manifest.system_optimizations.klipper_tree.modules_for(FIRMWARE))
        pin = next(iter(pins.values()))
        module = root / "module.py"
        module.write_text("# a module\n", encoding="utf-8")
        with tree_source:
            package = klipper_tree.TREE_SOURCE / "klippy/extras/display/__init__.py"
            package.parent.mkdir()
            package.write_text("# display\n", encoding="utf-8")

            def plan(*pinned, printer="max4"):
                return klipper_tree.plan(
                    source=klipper_tree.TREE_SOURCE, printer=printer, firmware=FIRMWARE, package_version="test",
                    extra_modules=[(module, "klippy/extras/vo_module.py")],
                    qidi_modules={**pins, **dict.fromkeys(pinned, pin)})

            for path in ("extras/heaters.so", "extras/heaters.cpython-39-aarch64-linux-gnu.so", "extras/display.so",
                         "extras/vo_module.so"):
                with self.subTest(path=path), self.assertRaises(klipper_tree.KlipperTreeError) as refused:
                    plan(path)
                self.assertIn(path, refused.exception.message)
            # The Smart 5's own files count for the Smart 5 only.
            with self.assertRaises(klipper_tree.KlipperTreeError):
                plan("mcu.so", printer="smart5")
            plan("mcu.so")
            # Another folder's module of the same name is another module.
            plan("heaters.so")

    def test_every_firmwares_tree_has_valve_oils_modules_and_not_qidis(self):
        manifest = load_manifest(REPO_ROOT / "installer/package.yaml")
        lists = manifest.system_optimizations.klipper_tree.qidi_modules
        self.assertEqual({manifest.printer_for_firmware(firmware).id for firmware, _ in lists},
                         {printer.id for printer in manifest.printers})
        for firmware, modules in lists:
            with self.subTest(firmware=firmware):
                tree = klipper_tree.plan(
                    source=klipper_tree.TREE_SOURCE, printer=manifest.printer_for_firmware(firmware).id,
                    firmware=firmware, package_version="test",
                    extra_modules=[(REPO_ROOT / "installer" / module.source, module.destination)
                                   for module in manifest.install.extra_modules],
                    qidi_modules=dict(modules))
                own = ["probe_air", "closed_loop", "cl_interface", "aht20_f", "box_rfid", "multi_color_controller",
                       "box_extras", "box_autofeed", "box2base", "box485"]
                if manifest.printer_for_firmware(firmware).id == "smart5":
                    own.append("cuc")
                for name in own:
                    self.assertEqual([path for path in tree.expected() if path.startswith(f"klippy/extras/{name}.")],
                                     [f"klippy/extras/{name}.py"])
                self.assertEqual({klipper_tree.module_name(path[len("klippy/"):]) for path in tree.expected()}
                                 & klipper_tree.UNUSED_MODULES, set())
                # QIDI's of every Box module is on the printer, and none keeps the tree from being installed.
                self.assertLess({f"extras/{name}" for name in (
                    "box_stepper", "box_extras", "box_autofeed", "box_rfid", "multi_color_controller", "aht20_f",
                    "box2base")}, tree.passed_over())

    def test_the_package_tree_has_moonrakers_config_and_docs_folders(self):
        # Moonraker warns `Supplied path (/home/qidi/vo-klipper/config) for (config_examples) is invalid` without them.
        for name in klipper_tree.MOONRAKER_DIRS:
            with self.subTest(name=name):
                self.assertTrue((klipper_tree.TREE_SOURCE / name / "README.md").is_file())
                self.assertIn(f"{name}/README.md", klipper_tree.SUPPORT_FILES)

    def test_an_update_links_qidis_modules_only_where_the_replaced_tree_holds_their_bytes(self):
        """An update builds the new tree beside the one it replaces. QIDI's modules, about 50 MB, are linked from the
        replaced tree rather than written again, and only when both QIDI's file and the replaced tree's copy hold the
        pinned bytes; a copy that doesn't is never carried into the new tree. Either way the marker is the one a full
        copy writes, and the tree checks as current."""
        root = temp_path("vo-klipper-update-")
        manifest, tree_source = fake_klipper_tree(root, load_manifest(REPO_ROOT / "installer/package.yaml"), FIRMWARE,
                                                  unit=False)
        qidi = root / "home/qidi/klipper/klippy"
        pins = manifest.system_optimizations.klipper_tree.modules_for(FIRMWARE)
        with tree_source:
            def staged(version, name, replacing=None):
                tree = klipper_tree.plan(source=klipper_tree.TREE_SOURCE, printer="max4", firmware=FIRMWARE,
                                         package_version=version, extra_modules=(), qidi_modules=pins)
                target = root / name
                klipper_tree.stage(tree, target, qidi_klippy=qidi, soc=SOC, replacing=replacing)
                self.assertEqual(klipper_tree.state(target, tree), klipper_tree.CURRENT)
                return target, klipper_tree.read_marker(target)

            def without_times(marker):
                return {**marker, "files": {key: {**value, "mtime_ns": 0} for key, value in marker["files"].items()},
                        "package_version": None, "klipper_version": None}

            first, first_marker = staged("1", "first")
            second, second_marker = staged("2", "second", replacing=first)
            copied, copied_marker = staged("2", "copied")
            self.assertEqual(without_times(second_marker), without_times(copied_marker))
            for relative in pins:
                self.assertEqual((second / "klippy" / relative).stat().st_ino, (first / "klippy" / relative).stat().st_ino)
                self.assertNotEqual((copied / "klippy" / relative).stat().st_ino, (qidi / relative).stat().st_ino)
            # The replaced tree's copy changed on the disk, its size and marker as before: QIDI's file is copied.
            damaged = next(iter(pins))
            old = first / "klippy" / damaged
            data = bytearray(old.read_bytes())
            data[0] ^= 0xFF
            old.unlink()
            old.write_bytes(bytes(data))
            third, _ = staged("3", "third", replacing=first)
            self.assertNotEqual((third / "klippy" / damaged).stat().st_ino, old.stat().st_ino)
            self.assertEqual((third / "klippy" / damaged).read_bytes(), (qidi / damaged).read_bytes())
