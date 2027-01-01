"""QIDI's motor modules and Valve Oil's side by side, and where what they do differs.

Everything runs on a virtual clock, so two runs of one scenario are the same to the last digit. apart.json has every
scenario in which the two differ, with how its commands ended and where the toolhead was, and a hash over every
difference down to each command's time. differences.py says why each is there. Once the reason for a change is known, run
this under the printers' Python to write apart.json again and to see what differs without a reason:

    VO_KLIPPY_LIB=build/<a build>/vo_klippy.so python3 -m installer.tests.motors.compare [scenario...]
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from installer.tests.motors import run, scenarios
from installer.tests.motors.differences import EVERYWHERE, WHY
from scripts import printer_python

APART = Path(__file__).with_name("apart.json")
KEPT = Path(__file__).resolve().parents[3] / "build/motors"
AT_ONCE = 6
# What QIDI's modules and the C helper are built for. Valve Oil's library has to be too
CAN_RUN = sys.platform == "linux" and platform.machine() == "aarch64"
NEEDS = "needs arm64 Linux, which scripts/check_motors.py gives it"
# What a run doesn't have in common with the next: how long after the computer was switched on it was, and where Python
# put an object
CHANGES = re.compile(r"(?<=Klipper ready )\d+(?= s after)|(?<= at )0x[0-9a-f]+")


def both(name) -> tuple[dict, dict]:
    """What QIDI's modules did in a scenario, and Valve Oil's."""
    return tuple(facts(run.run_all(whose, scenarios.SCENARIOS[name]["printer"], [name])[name]) for whose in ("qidi", "own"))


def apart() -> dict:
    return json.loads(APART.read_text(encoding="utf-8")) if APART.exists() else {}


def digest(found) -> dict | None:
    """differences() as apart.json has them."""
    return {"seen": [line for line in found if line.startswith("steps") and ".console" not in line],
            "all": hashlib.sha256("\n".join(found).encode()).hexdigest()} if found else None


def main(*names) -> None:
    def keep(name):
        KEPT.mkdir(parents=True, exist_ok=True)
        (KEPT / f"{name}.json").write_text(json.dumps(both(name), ensure_ascii=False), encoding="utf-8")
    names = names or tuple(scenarios.SCENARIOS)
    if printer_python.is_printers():
        with ThreadPoolExecutor(AT_ONCE) as pool:
            list(pool.map(keep, names))
        return
    subprocess.run(printer_python.command(["-m", "installer.tests.motors.compare", *names]), check=True)
    write(names)


def write(names) -> None:
    """Put what's in KEPT into apart.json, and print the scenarios WHY doesn't cover."""
    found = apart()
    for name in names:
        each = digest(differences(*json.loads((KEPT / f"{name}.json").read_text(encoding="utf-8"))))
        found.pop(name, None)
        if each:
            found[name] = each
        if bool(each) != (name in WHY):
            print(f"== {name}", *(each["seen"] if each else ["does the same, and is in WHY"]), sep="\n  ")
    APART.write_text(json.dumps({name: found[name] for name in scenarios.SCENARIOS if name in found},
                                ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def facts(result) -> dict:
    """run.run()'s result, less what says the same twice and what EVERYWHERE has."""
    def brief(line):
        return CHANGES.sub("*", line.split("\nOnce the underlying")[0])

    def kept(lines):
        return [brief(line) for line in lines if not EVERYWHERE["lines"].match(line)]

    def status(values):
        if not isinstance(values, dict):
            return values
        return {name: status(value) for name, value in values.items() if name not in EVERYWHERE["status"]}
    steps = []
    for step in result["steps"]:
        step = {**status(step), "console": kept(step.get("console", ()))}
        for name in ("error", "raised"):
            if name in step:
                step[name] = brief(step[name])
        if isinstance(step.get("klipper"), list):
            step["klipper"] = [brief(part) for part in step["klipper"]]
        steps.append({name: value for name, value in step.items() if value != []})
    return {"steps": steps, "commands": _runs(result["commands"]), "events": _runs(result["events"]),
            "log": kept(result["log"])}


def _runs(lines) -> list[str]:
    """Lines with the time since the one before in place of the time, and the same one over and over as one."""
    found, before = [], 0.
    for line in lines:
        when, said = line.split(" ", 1)
        since, before = "+%.4f" % (float(when) - before), float(when)
        if found and found[-1][1] == said:
            found[-1][2].append(since)
        else:
            found.append([since, said, []])
    return [" ".join([since, said, *(["then", *more] if more else [])]) for since, said, more in found]


def differences(theirs, ours, at="") -> list[str]:
    """Where two facts() differ, as `place: theirs -> ours`."""
    if theirs == ours:
        return []
    if isinstance(theirs, dict) and isinstance(ours, dict):
        return [each for name in [*theirs, *(name for name in ours if name not in theirs)]
                for each in differences(theirs.get(name), ours.get(name), f"{at}.{name}" if at else name)]
    if isinstance(theirs, list) and isinstance(ours, list):
        if at.rsplit(".", 1)[-1] in ("commands", "events", "log", "console"):
            return _lines(theirs, ours, at)
        if len(theirs) == len(ours):
            return [each for index, pair in enumerate(zip(theirs, ours)) for each in differences(*pair, f"{at}[{index}]")]
    return [f"{at}: {json.dumps(theirs, ensure_ascii=False)} -> {json.dumps(ours, ensure_ascii=False)}"]


def _lines(theirs, ours, at):
    found = []
    for kind, a, b, c, d in difflib.SequenceMatcher(None, theirs, ours, autojunk=False).get_opcodes():
        if kind != "equal":
            found += [f"{at}: - {line}" for line in theirs[a:b]] + [f"{at}: + {line}" for line in ours[c:d]]
    return found


if __name__ == "__main__":
    main(*sys.argv[1:])
