"""The rank-2 regressions: each patch under installer/tests/safety/regressions/rank2/ takes out a fix the ordering
check must catch. Its header names the property the patched code must break and the run that shows it:

    # Property: S2.9
    # Run: --printer max4 --flow external_unload --start box_motors_off_part

run() applies each patch to a temporary git worktree of HEAD and runs the ordering check there with --expect, which
passes only if the property fails. Regressions the harness can't express are in NOT_EXPRESSIBLE, with why.
"""
from __future__ import annotations

import shlex
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from installer.tests.helpers import REPO_ROOT

PATCHES = REPO_ROOT / "installer/tests/safety/regressions/rank2"
NOT_EXPRESSIBLE = {
    "#452 (step loss monitor and the cutter strike)": "the step loss monitor reads the closed-loop drivers' encoder "
    "deviation, which the harness doesn't model, so a cutter strike never looks like lost steps; and the monitor's "
    "pause or cancel is an S2.6 exception",
    "#228 (a runout from an unload handled after it)": "in every flow the stand-ins run, the toolhead sensor is off "
    "while a Box unload clears it (T_MANAGER and both slicer packs' filament change turn it off), so no trip "
    "queues the runout G-code behind an unload; with the fix taken out, tool_change, runout, box_unload, box_load, "
    "print, and pause_cancel still pass S2.6",
    "#687 (Box slots grabbed mid-print)": "QIDI's RELOAD_ALL it replaced moved only a slot the print doesn't use and "
    "stalled the print through the G-code queue; no rank-2 property covers a stall, and S2.1 covers only a motor "
    "another flow uses",
}


@dataclass
class Regression:
    name: str
    path: Path
    property: str
    args: list


def regressions() -> list[Regression]:
    found = []
    for path in sorted(PATCHES.glob("*.patch")):
        fields = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.startswith("# "):
                break
            key, _, value = line[2:].partition(": ")
            if key in ("Property", "Run"):
                fields[key] = value.strip()
        found.append(Regression(path.stem, path, fields["Property"], shlex.split(fields.get("Run", ""))))
    return found


def run(names=None, log=print) -> int:
    """Run each regression (or those named); 0 when every one breaks its property."""
    failed = 0
    for regression in regressions():
        if names and regression.name not in names:
            continue
        started = time.monotonic()
        broke, output = check(regression)
        log("%s: %s %s (%.0f s)" % (regression.name, regression.property,
                                    "fails as it must" if broke else "DOESN'T fail", time.monotonic() - started))
        if not broke:
            failed += 1
            log(output[-3000:])
    for name, why in NOT_EXPRESSIBLE.items():
        log("not expressible: %s: %s" % (name, why))
    return 1 if failed else 0


def check(regression) -> tuple[bool, str]:
    folder = Path(tempfile.mkdtemp(prefix="vo-regression-"))
    worktree = folder / "tree"
    try:
        subprocess.run(["git", "worktree", "add", "--detach", "--quiet", str(worktree), "HEAD"], cwd=REPO_ROOT,
                       check=True, capture_output=True)
        subprocess.run(["git", "apply", str(regression.path)], cwd=worktree, check=True, capture_output=True)
        result = subprocess.run([sys.executable, "-m", "installer.tests.safety.ordering", *regression.args,
                                 "--expect", regression.property], cwd=worktree, capture_output=True, text=True)
        return result.returncode == 0, result.stdout + result.stderr
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", str(worktree)], cwd=REPO_ROOT, capture_output=True)
        folder.rmdir()
