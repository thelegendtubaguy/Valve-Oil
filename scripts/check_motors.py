#!/usr/bin/env python3
"""Check the Max 4's motor drivers' bus and the Smart 5's stall homing, with Valve Oil's own modules and with QIDI's
compiled ones, on a simulated mainboard and drivers (installer/tests/motors/).

Both need the printers' Python, and Valve Oil's their build of vo_klippy.so, so this runs in their container with the
checkout's build (scripts/build_vo_services.py), or the one `--library` names. CI runs it where it builds that. Needs
Docker, and takes about two minutes once its image and the library are built.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scripts import build_vo_services  # noqa: E402

# The container sees the checkout and can't write to it outside build/
LIBRARY = REPO_ROOT / "build/motors-library/vo_klippy.so"
TESTS = ("installer/tests/motors/test_motor_modules.py",)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--library", type=Path, help="a build of vo_klippy.so for the printers")
    args = parser.parse_args()
    LIBRARY.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(args.library or build_vo_services.builds() / build_vo_services.LIBRARY, LIBRARY)
    return subprocess.run([sys.executable, "scripts/run_installer_core_tests.py", *TESTS], cwd=REPO_ROOT,
                          env={**os.environ, "VO_KLIPPY_LIB": str(LIBRARY.relative_to(REPO_ROOT))}).returncode


if __name__ == "__main__":
    raise SystemExit(main())
