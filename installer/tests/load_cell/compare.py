"""What a scenario did, small enough to keep and to compare: recording.json's form of run.py's.

recording.json holds what QIDI's modules did in every scenario on every printer that runs it, with the modules'
SHA-256, and what Valve Oil's did in the scenarios of DIFFERENCES. test_qidi_modules.py runs QIDI's modules against it,
and test_probe_air.py Valve Oil's. Another toolhead image takes its readings at other moments, which moves a contact by
up to two of them, so the recording is of one image. To record both again for a new one, which takes half an hour:

    VO_KLIPPY_LIB=build/<a build>/vo_klippy.so python3 -m installer.tests.load_cell.compare qidi own
"""
from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from installer.tests.gcode_flow.qidi_modules import LOAD_CELL
from installer.tests.load_cell import boards, run, scenarios
from scripts import printer_python

RECORDING = Path(__file__).with_name("recording.json")
KEPT = Path(__file__).resolve().parents[3] / "build/load-cell"
IMAGE = re.compile(r"open-valve-oil\.\d+")
NUMBER = re.compile(r"-?\d+\.\d+")
# Scenarios main() runs at once
AT_ONCE = 6
# How far two runs of the same thing may be apart: the nozzle by a reading's worth at 5 mm/s and a step, the deepest point
# the load cell was read at by a few readings, a number in the log by what that height makes of a zero taken on the bed,
# and a command from the one before it by a few milliseconds. Klipper's waits between moves are 50 ms, so when one starts,
# stops or ends can differ by that much.
HEIGHT, DEEPEST, LOGGED, SENT, WAIT = .005, .02, .01, .003, .06
# What Klippy sends first for a touch or a zero, after such a wait
FIRST = re.compile(r"\S+ (query_cs1237_zero |query_cs1237 oid=\d+ rest_ticks=[1-9])")
# Z homes as vo_klippy.so says on both modules (klipper/klippy/vo_z_home.py), so both need the printers' build of it.
CAN_RUN = bool(os.environ.get("VO_KLIPPY_LIB")) and sys.platform == "linux" and platform.machine() == "aarch64"
NEEDS = "needs VO_KLIPPY_LIB on arm64 Linux, which scripts/check_load_cell.py gives it"
# Set to run every scenario. Without it only SHORT ones run, since the emulated board takes over an hour for them all.
ALL_ENV = "VO_LOAD_CELL_ALL"
SHORT = ("start", "home_and_probe", "probe_after_a_lost_home_state", "load_cell_dies_during_a_touch",
         "home_while_the_nozzle_heats", "nothing_under_the_nozzle", "diagnostics", "two_readings_at_once", "zero_reply_short")


def add_tests(case, modules, check) -> None:
    """A test on `case` for each scenario and printer, which runs it on `modules` in a process of its own and hands
    check(test, scenario, printer, its facts)."""
    for name, setup in scenarios.SCENARIOS.items():
        if name not in SHORT and not os.environ.get(ALL_ENV):
            continue
        for printer in setup["printers"]:
            def test(self, name=name, printer=printer):
                check(self, name, printer, facts(run.run_all(modules, printer, [name])[name]))
            test.__name__ = f"test_{name.replace('.', '_')}_on_{printer}"
            setattr(case, test.__name__, test)


def recording() -> dict:
    return json.loads(RECORDING.read_text(encoding="utf-8")) if RECORDING.exists() else {}


def keep(whose, name, printer, found) -> None:
    """Put the facts of a scenario on `whose` modules, qidi or own, in KEPT, for main() to record."""
    KEPT.mkdir(parents=True, exist_ok=True)
    (KEPT / f"{whose}--{name}--{printer}.json").write_text(json.dumps(found, ensure_ascii=False), encoding="utf-8")


def main(*modules) -> None:
    """Run every scenario on `modules`, qidi or own, under the printers' Python. Then put what's in KEPT into the
    recording, one line for each value, and print where Valve Oil's differs from QIDI's without a reason in
    DIFFERENCES."""
    def run_and_keep(job):
        whose, name, printer = job
        keep(whose, name, printer, facts(run.run_all(whose, printer, [name])[name]))
    if modules and printer_python.is_printers():
        with ThreadPoolExecutor(AT_ONCE) as pool:
            list(pool.map(run_and_keep, [(whose, name, printer) for whose in modules
                                         for name, setup in scenarios.SCENARIOS.items() for printer in setup["printers"]]))
        return
    if modules:
        subprocess.run(printer_python.command(["-m", __spec__.name, *modules]), check=True)
    found = {whose: recording().get(whose, {}) for whose in ("qidi", "own")}
    for path in sorted(KEPT.glob("*.json")):
        whose, name, printer = path.stem.split("--")
        found[whose].setdefault(name, {})[printer] = json.loads(path.read_text(encoding="utf-8"))
    for name, printers in found["own"].items():
        for printer, ours in printers.items() if name not in DIFFERENCES else ():
            for each in from_qidis(found["qidi"][name][printer], ours):
                print(f"{name} on {printer}: {each}")
    # Valve Oil's only where it does something else
    ordered = {whose: {name: {printer: scenario[name][printer] for printer in setup["printers"] if printer in scenario[name]}
                       for name, setup in scenarios.SCENARIOS.items()
                       if name in scenario and (whose == "qidi" or name in DIFFERENCES)}
               for whose, scenario in found.items()}
    RECORDING.write_text(json.dumps({"modules": LOAD_CELL, "toolhead": boards.THR_IMAGE.stem, **ordered},
                                    ensure_ascii=False, indent=0) + "\n", encoding="utf-8")


def facts(result) -> dict:
    """run.run()'s result, less what says the same twice and the toolhead image's version."""
    def brief(line):
        return IMAGE.sub("open-valve-oil", line.split("\nOnce the underlying")[0])
    steps = []
    for step in result["steps"]:
        step = dict(step)
        step["stops"] = [[stop["at"], stop["reason"], stop["height"]] for stop in step.get("stops", ())]
        step["console"] = [brief(line) for line in step.get("console", ())]
        if "error" in step:
            step["error"] = brief(step["error"])
        steps.append({name: value for name, value in step.items() if value != []})
    return {"steps": steps, "notes": result["notes"], "deepest": result["deepest"],
            "commands": result["commands"],
            "log": [brief(line) for line in result["log"]]}


def differences(theirs, ours, at="") -> list[str]:
    """Where two facts() differ by more than HEIGHT or TIME, as `place: theirs -> ours`."""
    if isinstance(theirs, dict) and isinstance(ours, dict):
        found = []
        for name in [*theirs, *(name for name in ours if name not in theirs)]:
            found += differences(theirs.get(name), ours.get(name), f"{at}.{name}" if at else name)
        return found
    if at == "commands":
        return _lines(_since_the_last(theirs), _since_the_last(ours), at)
    if isinstance(theirs, list) and isinstance(ours, list) and at.rsplit(".", 1)[-1] in ("log", "console"):
        return _lines(theirs, ours, at)
    if isinstance(theirs, list) and isinstance(ours, list) and len(theirs) == len(ours):
        return [each for index, pair in enumerate(zip(theirs, ours)) for each in differences(*pair, f"{at}[{index}]")]
    within = WAIT if at.endswith((".took", "][0]")) else DEEPEST if at == "deepest" else HEIGHT
    if _same(theirs, ours, within):
        return []
    return [f"{at}: {_text(theirs)} -> {_text(ours)}"]


def _since_the_last(commands):
    """Commands with the time since the one before instead of the time."""
    found, before = [], 0.
    for line in commands or ():
        when, said = line.split(" ", 1)
        found.append(f"{float(when) - before:.4f} {said}")
        before = float(when)
    return found


def _lines(theirs, ours, at):
    """The lines one has and the other doesn't, in order."""
    found, index = [], 0
    for line in theirs:
        match = next((place for place in range(index, len(ours)) if _same_line(line, ours[place], at)), None)
        if match is None:
            found.append(f"{at}: {_text(line)} -> nothing")
            continue
        found += [f"{at}: nothing -> {_text(extra)}" for extra in ours[index:match]]
        index = match + 1
    return found + [f"{at}: nothing -> {_text(extra)}" for extra in ours[index:]]


def _same_line(theirs, ours, at):
    if NUMBER.sub("#", theirs) != NUMBER.sub("#", ours):
        return False
    within = {"commands": WAIT if FIRST.match(theirs) else SENT, "log": LOGGED}.get(at, HEIGHT)
    return all(abs(float(one) - float(other)) <= within
               for one, other in zip(NUMBER.findall(theirs), NUMBER.findall(ours)))


def _same(theirs, ours, within):
    if isinstance(theirs, (int, float)) and isinstance(ours, (int, float)) and not isinstance(theirs, bool):
        return abs(theirs - ours) <= within
    if isinstance(theirs, str) and isinstance(ours, str):
        return _same_line(theirs, ours, "")
    return theirs == ours


def _text(value):
    return "nothing" if value is None else json.dumps(value, ensure_ascii=False)


# QIDI's console lines in Valve Oil's words, so the numbers in them are compared. The ones it prints as an unsigned
# 24-bit count have the signed one here.
def _signed(match):
    return "Load cell zero: %d counts, %s mV" % (((int(match[1]) + 2 ** 23) % 2 ** 24) - 2 ** 23, match[2])


WORDS = (
    (re.compile(r"传感器数据\([-+]\): \d+ / (-?\d+) / (\S+)\(mV\)"), r"Load cell: \1 counts, \2 mV"),
    (re.compile(r"零点数据: (\d+) / (\S+)\(mV\)"), _signed),
    (re.compile(r"^(// )?传感器配置:(0x[0-9a-f]+) --- 正确应该是0x3c"),
     lambda match: "%sLoad cell configuration: 0x%02x, and it should be 0x3c" % (match[1] or "", int(match[2], 16))),
    (re.compile(r"^(// )?传感器配置成功: 0x3c"), r"\1Load cell configured: 0x3c"),
)


# What differs in every scenario, each a pattern of differences()'s lines
EVERYWHERE = (
    # QIDI's module logs that the board took its configuration. Valve Oil's says so only when it didn't.
    re.compile(r'log: "WEIGHT----传感器配置成功: 0x3c" -> nothing'),
    # Settings QIDI's module has defaults for and no config sets
    re.compile(r"notes\.settings\.(fil|probe_accel): \S+ -> nothing"),
)

# The scenarios in which Valve Oil's module does something else than QIDI's, and why. recording.json has both.
LOST_ACCOUNT = ("QIDI's leaves the trigger synchronisation running when the board's account of a touch is lost, and the Z "
                "motors ignore the next moves. Valve Oil's always stops it.")
CUT_SHORT = "A reply cut short shuts Klipper down with an IndexError on QIDI's. Valve Oil's takes it as lost and asks again."
THRESHOLD = ("QIDI's takes 0.0001 and up, whose threshold of 0 turns the board's trigger off, and has no upper end. Valve "
             "Oil's stops Klipper at start with the range the board can use.")
VOLTAGE = "QIDI's refuses a voltage under 4.93, which it then doesn't use. Valve Oil's ignores the setting."
TRIGGER_TIME = ("QIDI's takes any clock as the contact. Valve Oil's ends the touch with an error when the board still says "
                "it's watching, or its clock isn't between the touch's start and now.")
AT_START = ("QIDI's shuts Klipper down when the load cell isn't configured as it starts, or goes on when it kept another "
            "configuration. Valve Oil's says so in the console and lets no touch start until it is configured.")
DIFFERENCES = {
    "home_state_reply_lost": LOST_ACCOUNT,
    "probe_after_a_lost_home_state": LOST_ACCOUNT,
    "zero_reply_empty": CUT_SHORT,
    "zero_reply_short": CUT_SHORT,
    "reading_reply_empty": CUT_SHORT,
    "emergency_stop_during_a_touch": LOST_ACCOUNT + " Boards that have shut down don't answer that, which takes 0.3 s.",
    "mainboard_cable_out_during_a_touch": "Klipper shuts down as the touch ends, on both. Valve Oil's tells the toolhead "
                                          "board to stop reading after that and not before, so it never does.",
    "zero_reply_at_the_limit": "QIDI's touches from a zero at the end of the load cell's range. Valve Oil's refuses it.",
    "home_state_still_armed": TRIGGER_TIME,
    "home_state_without_a_clock": TRIGGER_TIME,
    "home_state_from_before_the_touch": TRIGGER_TIME,
    "home_state_from_the_future": TRIGGER_TIME,
    "delta_v_0.0004": THRESHOLD,
    "delta_v_25": THRESHOLD,
    "config_with_no_delta_v": THRESHOLD,
    "config_with_negative_delta_v": THRESHOLD,
    "config_with_another_voltage": VOLTAGE,
    "config_with_no_voltage": VOLTAGE,
    "config_with_another_sensor": "No board has the hx711's commands. QIDI's fails on them once the boards are connected, and "
                                  "Valve Oil's names the setting.",
    "config_with_the_pins_on_two_boards": "Both refuse it, and Valve Oil's says why.",
    "its_own_acceleration": "No config sets probe_accel, which Valve Oil's ignores.",
    "load_cell_dead_at_start": AT_START,
    "load_cell_loses_its_configuration": AT_START,
    "configuration_reply_wrong": AT_START,
    "configuration_wrong_at_start": AT_START,
    "configuration_reply_lost_at_start": AT_START,
    "two_readings_at_once": "The second gets a KeyError on QIDI's. Both get a reading on Valve Oil's.",
}


def in_our_words(theirs) -> dict:
    """QIDI's facts with its console lines in Valve Oil's words."""
    def reworded(line):
        for pattern, words in WORDS:
            line = pattern.sub(words, line)
        return line
    steps = [{**step, "console": [reworded(line) for line in step["console"]]} if "console" in step else step
             for step in theirs["steps"]]
    return {**theirs, "steps": steps, "log": [reworded(line) for line in theirs["log"]]}


def from_qidis(theirs, ours) -> list[str]:
    """Where Valve Oil's facts differ from QIDI's, but for EVERYWHERE."""
    return [each for each in differences(in_our_words(theirs), ours)
            if not any(pattern.fullmatch(each) for pattern in EVERYWHERE)]


if __name__ == "__main__":
    main(*sys.argv[1:])
