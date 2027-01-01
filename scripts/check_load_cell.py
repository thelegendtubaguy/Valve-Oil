#!/usr/bin/env python3
"""Check the load-cell probe and the Z home, with Valve Oil's own module and with QIDI's compiled ones, on the toolhead
board's own firmware in an emulator (installer/tests/load_cell/).

Both need the printers' Python and their build of vo_klippy.so, so this runs in their container with the checkout's
build (scripts/build_vo_services.py), or the one `--library` names. CI runs it where it builds that. Needs Docker, and
takes about four minutes once its image and the library are built. `--all` runs every scenario instead of the few that
cover the most, which takes over an hour.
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
LIBRARY = REPO_ROOT / "build/load-cell-library/vo_klippy.so"
TESTS = ("installer/tests/load_cell/test_qidi_modules.py", "installer/tests/load_cell/test_probe_air.py")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--library", type=Path, help="a build of vo_klippy.so for the printers")
    parser.add_argument("--all", action="store_true", help="run every scenario")
    args = parser.parse_args()
    LIBRARY.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(args.library or build_vo_services.builds() / build_vo_services.LIBRARY, LIBRARY)
    env = {**os.environ, "VO_KLIPPY_LIB": str(LIBRARY.relative_to(REPO_ROOT))}
    if args.all:
        env["VO_LOAD_CELL_ALL"] = "1"
    return subprocess.run([sys.executable, "scripts/run_installer_core_tests.py", *TESTS], cwd=REPO_ROOT, env=env).returncode


if __name__ == "__main__":
    raise SystemExit(main())
