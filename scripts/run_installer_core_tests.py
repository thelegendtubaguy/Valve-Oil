#!/usr/bin/env python3
"""Run the G-code path checker and the installer's tests, one test module per worker process.

The tests come in two parts, which run side by side. The printer tests build a fake printer that runs QIDI's compiled
Klipper modules, so they run under the printers' Python, in a container where this machine's isn't it
(scripts/printer_python.py). They are the test modules that import the fake printer, themselves or through a helper. The
native tests are the rest, and run under this Python. `--part` runs one part. Test modules, classes, or tests named on
the command line run alone.

Every Klipper module under installer/klipper/extras/ needs a test of what it must and must not do on the printer;
one that no test module names fails the run. One that sends G-code also needs a flow test that has it send some
(installer/tests/gcode_flow/gcode_senders.py). Shards of the printer tests each write what they saw with
`--senders-out`, and `--check-senders` checks them together.
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import io
import json
import logging
import multiprocessing
import os
import re
import subprocess
import sys
import tempfile
import time
import traceback
import unittest
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

TESTS_ROOT = REPO_ROOT / "installer/tests"
REQUIREMENTS = TESTS_ROOT / "requirements.txt"
TEST_VENV = REPO_ROOT / "build/test-venv"
EXTRAS = REPO_ROOT / "installer/klipper/extras"
PARTS = ("native", "printer")
# How long each test module took last time, so the slowest start first. A file for each part, as each runs elsewhere.
DURATIONS = REPO_ROOT / "build/test-durations.json"
PRINTER_DURATIONS = REPO_ROOT / "build/printer-test-durations.json"
# The modules of the fake printer, which need the printers' Python and QIDI's modules.
FAKE_PRINTER = ("installer.tests.gcode_flow.printer", "installer.tests.gcode_flow.qidi",
                "installer.tests.motors.compare", "installer.tests.load_cell.printer",
                "installer.tests.load_cell.run")
# Where each worker notes the Valve Oil modules it saw send G-code (gcode_senders.py's SEEN_ENV).
SENDERS_ENV = "VO_GCODE_SENDERS"
# The safety checks send every operator command there is, and only when their cache of what each does is gone, which
# isn't a test of the module that sends it.
NO_SENDERS = "installer.tests.safety."
# A module that took this long last time runs a test at a time where its tests allow.
SPLIT_SECONDS = 10


def test_modules() -> list[str]:
    return sorted(
        ".".join(path.relative_to(REPO_ROOT).with_suffix("").parts)
        for path in TESTS_ROOT.glob("*/test_*.py")
    )


def _imports(path: Path) -> set[str]:
    """Every module a file imports, anywhere in it, and each name it imports from one."""
    package = path.relative_to(REPO_ROOT).parts[:-1]
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(name.name for name in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = package[:len(package) - node.level + 1] if node.level else ()
            source = ".".join((*base, *filter(None, [node.module])))
            found.add(source)
            found.update(f"{source}.{name.name}" for name in node.names)
    return found


def printer_modules() -> list[str]:
    """The test modules that import the fake printer, themselves or through another module of the tests."""
    imports = {".".join(path.relative_to(REPO_ROOT).with_suffix("").parts): _imports(path)
               for path in TESTS_ROOT.rglob("*.py") if "fixtures" not in path.parts}
    needing, last = set(FAKE_PRINTER), None
    while len(needing) != last:
        last = len(needing)
        needing |= {module for module, found in imports.items() if found & needing}
    return [module for module in test_modules() if module in needing]


def untested_extras() -> list[str]:
    """Klipper modules (those Klipper loads with load_config) that no test module names."""
    tests = "\n".join(path.read_text(encoding="utf-8") for path in TESTS_ROOT.rglob("test_*.py"))
    return [path.name for path in sorted(EXTRAS.glob("*.py"))
            if re.search(r"^def load_config(?:_prefix)?\(", path.read_text(encoding="utf-8"), re.MULTILINE)
            and not re.search(rf"\b{re.escape(path.stem)}\b", tests)]


class _CurrentStderr(logging.StreamHandler):
    """Logs to whatever sys.stderr is now, so each test's log lines land in that test's captured output."""

    @property
    def stream(self):
        return sys.stderr

    @stream.setter
    def stream(self, value):
        pass


def run_module(module: str) -> tuple[str, int, bool, str, float]:
    """Run one module's tests. What passing tests print or log is dropped; a failing test's is in its report."""
    started = time.monotonic()
    senders = os.environ.pop(SENDERS_ENV, None) if module.startswith(NO_SENDERS) else None
    module, tests, passed, report = _run_module(module)
    if senders is not None:
        os.environ[SENDERS_ENV] = senders
    return module, tests, passed, report, time.monotonic() - started


def _run_module(module: str) -> tuple[str, int, bool, str]:
    root = logging.getLogger()
    if not any(isinstance(handler, _CurrentStderr) for handler in root.handlers):
        handler = _CurrentStderr()
        handler.setFormatter(logging.Formatter(logging.BASIC_FORMAT))
        root.addHandler(handler)
    stream = io.StringIO()
    try:
        suite = unittest.defaultTestLoader.loadTestsFromName(module)
    except Exception:  # a module that cannot be imported fails the run like a failing test
        return module, 0, False, traceback.format_exc()
    # unittest also copies a failing test's captured output to the real stdout and stderr; the report has it already.
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        result = unittest.TextTestRunner(stream=stream, verbosity=1, buffer=True).run(suite)
    return module, result.testsRun, result.wasSuccessful(), stream.getvalue()


def ensure_requirements(argv: list[str]) -> None:
    """Run under a Python with installer/tests/requirements.txt: this one, or build/test-venv, made on first use."""
    try:
        import greenlet  # noqa: F401
        import jinja2  # noqa: F401
        return
    except ImportError:
        pass
    python = TEST_VENV / "bin/python"
    if Path(sys.prefix).resolve() == TEST_VENV.resolve():
        raise SystemExit(f"{TEST_VENV} lacks {REQUIREMENTS.relative_to(REPO_ROOT)}; remove it and run again")
    if not python.exists():
        print(f"Setting up {TEST_VENV.relative_to(REPO_ROOT)} for the tests", file=sys.stderr)
        subprocess.run([sys.executable, "-m", "venv", str(TEST_VENV)], check=True)
    if subprocess.run([str(python), "-c", "import greenlet, jinja2"], capture_output=True).returncode:
        subprocess.run([str(python), "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                        "-r", str(REQUIREMENTS)], check=True)
    os.execv(str(python), [str(python), str(Path(__file__).resolve()), *argv])


def split(module: str) -> list[str]:
    """A module's parts to run on their own: each test, or a whole class when its tests share setup (a setUpClass,
    such as a listener on a fixed port). Just the module when all its tests share setup (setUpModule) or it can't be
    imported here."""
    try:
        suite = unittest.defaultTestLoader.loadTestsFromName(module)
    except Exception:
        return [module]
    tests = []
    stack = [suite]
    while stack:
        for test in stack.pop():
            (stack if isinstance(test, unittest.TestSuite) else tests).append(test)
    # By the module's own name for each class: the interface tests' classes are made in their harness.
    named = [(type(test).__name__, getattr(test, "_testMethodName", "")) for test in tests]
    module_object = sys.modules.get(module)
    if hasattr(module_object, "setUpModule") or not named or any(
            getattr(module_object, cls, None) is not type(test) or not hasattr(test, method)
            for test, (cls, method) in zip(tests, named)):
        return [module]
    parts: list[str] = []
    for test, (cls, method) in zip(tests, named):
        shared = any(getattr(type(test), hook).__func__ is not getattr(unittest.TestCase, hook).__func__
                     for hook in ("setUpClass", "tearDownClass"))
        part = f"{module}.{cls}" if shared else f"{module}.{cls}.{method}"
        if part not in parts:
            parts.append(part)
    return parts


def plan(modules: list[str], took_before: dict[str, float], shards: int) -> dict[str, int]:
    """Each part to run, with the shard (1 to `shards`) that runs it. A module that took SPLIT_SECONDS or more last
    time, or has no time yet, is split into parts. Slowest first, each part goes to the shard with the least time so
    far, so the shards take about as long. Shards that plan from the same times plan alike, so together they run each
    part once."""
    parts = {module: split(module) if took_before.get(module, SPLIT_SECONDS) >= SPLIT_SECONDS else [module]
             for module in modules}

    def estimate(part: str, module: str) -> float:
        if part in took_before:
            return took_before[part]
        # A part not timed before: its share of its module's time, or a slow test's.
        return took_before.get(module, SPLIT_SECONDS * len(parts[module])) / len(parts[module])

    estimates = {part: estimate(part, module) for module in modules for part in parts[module]}
    loads = [0.] * shards
    shard_of = {}
    for part in sorted(estimates, key=lambda part: (-estimates[part], part)):
        shard = loads.index(min(loads))
        loads[shard] += estimates[part]
        shard_of[part] = shard + 1
    return shard_of


def _keep_times(durations: Path, took_before: dict, modules: list[str], shard_of: dict, unit_results) -> None:
    """Save how long each part this shard ran took, with the other shards' earlier times."""
    with contextlib.suppress(OSError):
        durations.parent.mkdir(parents=True, exist_ok=True)
        # Earlier times of this run's modules and their parts; a removed module's go.
        kept = {name: seconds for name, seconds in took_before.items()
                if any(name == module or name.startswith(module + ".") for module in modules)}
        took = {**kept, **{result[0]: round(result[4], 2) for result in unit_results}}
        # A module's time is its parts', this shard's from this run and the others' from before.
        for module in modules:
            module_parts = [part for part in shard_of if part == module or part.startswith(module + ".")]
            if any(part in took for part in module_parts) and all(part in took for part in module_parts):
                took[module] = round(sum(took[part] for part in module_parts), 2)
        durations.write_text(json.dumps(took, indent=0, sort_keys=True), encoding="utf-8")


def run_modules(modules: list[str], jobs: int, durations: Path = DURATIONS, shard: int = 1, shards: int = 1,
                plan_out: Path | None = None, keep_times: bool = True) -> list[tuple[str, int, bool, str, float]]:
    """Run this shard's parts of the modules (plan), each in a worker process, the slowest last time first, so a slow
    one doesn't start last. Print the failures and the slowest parts, and return each module this shard ran a part of
    as (name, tests run, passed, report, seconds), seconds summed over its parts. `durations` keeps the times between
    runs unless `keep_times` is off, and `plan_out` gets the whole plan, the same in every shard that planned alike."""
    try:
        took_before = json.loads(durations.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        took_before = {}
    os.chdir(REPO_ROOT)
    shard_of = plan(modules, took_before, shards)
    if plan_out is not None:
        plan_out.parent.mkdir(parents=True, exist_ok=True)
        plan_out.write_text(json.dumps(shard_of, indent=0, sort_keys=True), encoding="utf-8")
    # A part not timed before goes first, as it may be slow.
    units = sorted((part for part, part_shard in shard_of.items() if part_shard == shard),
                   key=lambda unit: (-took_before.get(unit, float("inf")), unit))
    # Spawned workers exit as any Python process does, so tests' temporary folders, removed at exit, are removed.
    # Forked ones, Linux's default, exit without that.
    workers = max(1, jobs)
    context = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(workers, mp_context=context) as pool:
        unit_results = list(pool.map(run_module, units))
    results = []
    for module in modules:
        parts = [result for result in unit_results if result[0] == module or result[0].startswith(module + ".")]
        if parts:
            results.append((module, sum(part[1] for part in parts), all(part[2] for part in parts),
                            "".join(part[3] for part in parts if not part[2]), sum(part[4] for part in parts)))
    if keep_times:
        _keep_times(durations, took_before, modules, shard_of, unit_results)
    for module, _, passed, output, _ in results:
        if not passed:
            print(f"{module}\n{output}", file=sys.stderr)
    slowest = sorted(unit_results, key=lambda result: -result[4])[:5]
    print(f"{len(units)} parts" + (f" of {len(shard_of)} (shard {shard} of {shards})" if shards > 1 else "")
          + "; slowest: " + ", ".join(
              f"{result[0].removeprefix('installer.tests.')} {result[4]:.0f} s" for result in slowest))
    return results


def _named(names: list[str]) -> dict[str, list[str]]:
    """Test modules, classes, or tests by name, or modules by path, as {part: names}."""
    printer, found = set(printer_modules()), {part: [] for part in PARTS}
    modules = test_modules()
    for name in names:
        if name.endswith(".py"):
            name = ".".join(Path(name).resolve().relative_to(REPO_ROOT).with_suffix("").parts)
        module = next((module for module in modules if name == module or name.startswith(module + ".")), None)
        if module is None:
            raise SystemExit(f"No test module {name}; name one as installer.tests.gcode_flow.test_lights, or by its path")
        found["printer" if module in printer else "native"].append(name)
    return found


def _summary(results) -> str:
    return f"{sum(result[1] for result in results)} tests in {len(results)} modules"


def run_native(args, names: list[str], shard: int, shards: int) -> tuple[bool, str]:
    """Run this shard of the native tests, and the checks that don't split in the first. (passed, summary)."""
    whole = not args.tests
    untested = untested_extras() if whole and shard == 1 else []
    if untested:
        print(f"No test names these Klipper modules in {EXTRAS.relative_to(REPO_ROOT)}: {', '.join(untested)}; "
              "add one under installer/tests/ for what each must and must not do on the printer", file=sys.stderr)
    # The checkers run alongside the tests; their output prints after.
    checkers = [subprocess.Popen([sys.executable, str(REPO_ROOT / "scripts" / checker)], cwd=REPO_ROOT,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                for checker in ("check_gcode_paths.py",) if whole and shard == 1]
    results = run_modules(names, args.jobs or os.cpu_count() or 1, shard=shard, shards=shards,
                          plan_out=args.plan_out, keep_times=whole)
    passed = not untested and all(result[2] for result in results)
    for checker in checkers:
        output, _ = checker.communicate()
        print(output, end="")
        passed = passed and not checker.returncode
    return passed, _summary(results)


def run_printer(args, names: list[str], shard: int, shards: int) -> tuple[bool, str]:
    """Run this shard of the printer tests under this Python, the printers', then check what sent G-code when it's
    the only shard. (passed, summary)."""
    whole = not args.tests
    with tempfile.TemporaryDirectory(prefix="vo-gcode-senders-") as senders:
        os.environ[SENDERS_ENV] = senders
        results = run_modules(names, args.jobs or os.cpu_count() or 1, PRINTER_DURATIONS, shard, shards, args.plan_out,
                              keep_times=whole)
        seen = sorted(path.name for path in Path(senders).iterdir())
    passed = all(result[2] for result in results)
    if args.senders_out is not None:
        args.senders_out.parent.mkdir(parents=True, exist_ok=True)
        args.senders_out.write_text(json.dumps(seen, indent=0), encoding="utf-8")
    # A failed test may be the one that has a module send.
    if whole and shards == 1 and passed and args.senders_out is None:
        passed = check_senders(seen)
    return passed, _summary(results)


def check_senders(seen) -> bool:
    from installer.tests.gcode_flow import gcode_senders

    found = gcode_senders.problems(seen)
    for problem in found:
        print(problem, file=sys.stderr)
    return not found


def _printer_command(args, names: list[str]) -> list[str]:
    """This script's command for the printer tests under the printers' Python. Its files are in build/, which the
    container writes to."""
    from scripts import printer_python

    argv = ["--part", "printer", "--shard", args.shard]
    if args.jobs:
        argv += ["--jobs", str(args.jobs)]
    for option, path in (("--plan-out", args.plan_out), ("--senders-out", args.senders_out)):
        if path is not None:
            path = Path(path).resolve()
            if not path.is_relative_to(REPO_ROOT / "build"):
                raise SystemExit(f"{option} takes a file in build/ for the printer tests")
            argv += [option, str(path.relative_to(REPO_ROOT))]
    return printer_python.command(["scripts/run_installer_core_tests.py", *argv, *(names if args.tests else ())])


def run_both(args, names: dict[str, list[str]]) -> int:
    """Run the two parts side by side. The printer tests' output prints once the native tests' has."""
    command = _printer_command(args, names["printer"])
    with tempfile.TemporaryFile() as output:
        container = subprocess.Popen(command, cwd=REPO_ROOT, stdin=subprocess.DEVNULL, stdout=output,
                                     stderr=subprocess.STDOUT)
        try:
            native, summary = run_native(args, names["native"], 1, 1)
            print(f"{'OK' if native else 'FAILED'}: native tests, {summary}; the printer tests' output follows",
                  flush=True)
            printer = container.wait() == 0
        finally:
            container.terminate()
        output.seek(0)
        print(output.read().decode("utf-8", "replace"), end="")
    failed = [part for part, passed in (("native", native), ("printer", printer)) if not passed]
    if failed:
        print(f"FAILED: the {' and '.join(failed)} tests", file=sys.stderr)
        return 1
    print("OK: the native and printer tests")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tests", nargs="*", metavar="TEST",
                        help="run only these test modules, classes, or tests, by dotted name or a module's path")
    parser.add_argument("--part", choices=PARTS, help="run only the native tests or only the printer tests")
    parser.add_argument("--jobs", type=int, help="worker processes for each part (default: one per CPU)")
    parser.add_argument("--shard", default="1/1", metavar="K/N",
                        help="run the Kth of N even shares of a part, as CI's runners do (default: 1/1, all of it)")
    parser.add_argument("--plan-out", type=Path, metavar="FILE",
                        help="write which shard runs each test of the part to FILE; shards that wrote the same file ran "
                             "every test")
    parser.add_argument("--senders-out", type=Path, metavar="FILE",
                        help="write the Klipper modules the printer tests saw send G-code to FILE instead of checking them")
    parser.add_argument("--check-senders", type=Path, nargs="+", metavar="FILE",
                        help="check the modules in these files, one for each shard, and run no tests")
    args = parser.parse_args(argv)
    if args.check_senders:
        return 0 if check_senders({name for path in args.check_senders
                                   for name in json.loads(path.read_text(encoding="utf-8"))}) else 1
    try:
        shard, shards = (int(number) for number in args.shard.split("/"))
    except ValueError:
        parser.error("--shard takes K/N, such as 2/3")
    if not 1 <= shard <= shards:
        parser.error("--shard K/N needs 1 <= K <= N")
    if args.part is None and (args.plan_out or shards > 1):
        parser.error("--shard and --plan-out need --part, as each part is shared out on its own")
    if args.part != "printer":
        ensure_requirements(argv)

    os.chdir(REPO_ROOT)
    if args.tests:
        names = _named(args.tests)
    else:
        printer = printer_modules()
        names = {"native": [module for module in test_modules() if module not in printer], "printer": printer}
    parts = [part for part in ([args.part] if args.part else PARTS) if names[part] or not args.tests]
    if not parts:
        parser.error(f"none of those are {args.part} tests")

    from scripts import printer_python

    # Under the printers' Python, which is how the container starts it.
    if parts == ["printer"] and printer_python.is_printers():
        printer_python.fetch_modules()
        passed, summary = run_printer(args, names["printer"], shard, shards)
    elif parts == ["printer"]:
        return subprocess.run(_printer_command(args, names["printer"]), cwd=REPO_ROOT,
                              stdin=subprocess.DEVNULL).returncode
    elif parts == ["native"]:
        passed, summary = run_native(args, names["native"], shard, shards)
    else:
        return run_both(args, names)
    if not passed:
        print(f"FAILED ({summary} run)", file=sys.stderr)
        return 1
    print(f"OK: {summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
