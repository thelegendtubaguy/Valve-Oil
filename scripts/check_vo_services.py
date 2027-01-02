#!/usr/bin/env python3
"""The `rust` check of vo-services' source, its interface tests, and its license notices.

1. `cargo fmt --check`, `cargo clippy -D warnings`, and `cargo test` in rust/, on this machine's toolchain, which
   rust/rust-toolchain.toml pins.
2. The interface tests in installer/tests/interface/ against a build of the program for this machine, one test module
   per worker process.
3. The Klipper tests that cross-check vo_klippy.so's functions against Klipper's own Python, with a build of the
   library for this machine named by VO_KLIPPY_LIB. They need cffi (installer/tests/requirements.txt).
4. scripts/rust_licenses.py --check.

It doesn't build the printers' program, which CI does for every change to it (scripts/build_vo_services.py).
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = REPO_ROOT / "rust"
BUILDS = Path(os.environ.get("CARGO_TARGET_DIR") or WORKSPACE / "target").resolve() / "debug"
INTERFACE_TESTS = REPO_ROOT / "installer/tests/interface"
PROGRAM_ENV = "VO_SERVICES_BIN"
LIBRARY_ENV = "VO_KLIPPY_LIB"
# The Klipper tests with a class that runs only where LIBRARY_ENV names a build of the library
LIBRARY_TESTS = ("installer.tests.klipper.test_aht20_f_native",
                 "installer.tests.klipper.test_box_motion_feed",
                 "installer.tests.klipper.test_box_rfid",
                 "installer.tests.klipper.test_box_rfid_native",
                 "installer.tests.klipper.test_usb_tag_reader",
                 "installer.tests.klipper.test_bulk_sensor_native",
                 "installer.tests.klipper.test_closed_loop",
                 "installer.tests.klipper.test_closed_loop_drivers",
                 "installer.tests.klipper.test_closed_loop_homing",
                 "installer.tests.klipper.test_phase_correction",
                 "installer.tests.klipper.test_step_loss_monitor",
                 "installer.tests.klipper.test_resonance_sweep_native",
                 "installer.tests.klipper.test_z_home_native")


def step(name: str, command: list[str], *, cwd: Path = REPO_ROOT, env: dict[str, str] | None = None) -> bool:
    print(f"-- {name}: {' '.join(command)}", flush=True)
    result = subprocess.run(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL)
    if result.returncode:
        print(f"-- {name} failed", flush=True)
    return result.returncode == 0


def interface_tests(program: Path, jobs: int) -> bool:
    """Run each interface test module in a worker process of its own, as scripts/run_installer_core_tests.py does."""
    sys.path.insert(0, str(REPO_ROOT))
    from scripts.run_installer_core_tests import run_modules

    modules = sorted(".".join(path.relative_to(REPO_ROOT).with_suffix("").parts)
                     for path in INTERFACE_TESTS.glob("test_*.py"))
    print(f"-- interface tests: {len(modules)} modules, {jobs} at a time", flush=True)
    os.environ[PROGRAM_ENV] = str(program)  # spawned workers inherit it
    results = run_modules(modules, jobs, REPO_ROOT / "build/interface-test-durations.json")
    failed = [result for result in results if not result[2]]
    tests = sum(result[1] for result in results)
    print(f"-- interface tests: {len(results) - len(failed)} of {len(results)} modules passed ({tests} tests)",
          flush=True)
    return not failed


def library_tests(cargo: list[str], failed: list[str]) -> None:
    """Build vo_klippy for this machine and run the Klipper tests that cross-check it."""
    if not step("library build", [*cargo, "build", "--locked", "-p", "vo-klippy"], cwd=WORKSPACE):
        failed.append("library build")
        return
    suffix = ".dylib" if sys.platform == "darwin" else ".so"
    env = dict(os.environ, **{LIBRARY_ENV: str(BUILDS / f"libvo_klippy{suffix}")})
    if not step("library tests", [sys.executable, "-m", "unittest", *LIBRARY_TESTS], env=env):
        failed.append("library tests")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 1,
                        help="interface test modules to run at once (default: one per CPU)")
    args = parser.parse_args(argv)

    cargo = ["cargo"]
    failed = []
    for name, command in (
        ("format", [*cargo, "fmt", "--all", "--check"]),
        ("clippy", [*cargo, "clippy", "--workspace", "--all-targets", "--locked", "--", "-D", "warnings"]),
        ("unit tests", [*cargo, "test", "--workspace", "--locked"]),
        ("host build", [*cargo, "build", "--locked", "-p", "vo-services"]),
    ):
        if not step(name, command, cwd=WORKSPACE):
            failed.append(name)
    if "host build" not in failed:
        if not interface_tests(BUILDS / "vo-services", args.jobs):
            failed.append("interface tests")
    try:
        import cffi  # noqa: F401
    except ImportError:
        print("-- library tests need cffi: python3 -m pip install -r installer/tests/requirements.txt", flush=True)
        failed.append("library tests")
    else:
        library_tests(cargo, failed)
    if not step("license notices", [sys.executable, "scripts/rust_licenses.py", "--check"]):
        failed.append("license notices")

    if failed:
        print(f"Failed: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
