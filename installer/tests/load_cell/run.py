"""One printer's Klipper, with QIDI's load cell modules or Valve Oil's, run through scenarios in a process of its own.

    python3 -m installer.tests.load_cell.run <qidi or own> <printer> <scenario>...

prints what each did as JSON. `run_all` is that for a test. `--log` prints klippy.log too.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

from . import boards, scenarios

# Klipper's own running commentary, which says nothing of the load cell
NOISE = re.compile(r"^(Stats |Generating|bed_mesh:|ENABLE delay|Loaded MCU|MCU '.*' (config|kconfig|shutdown)|No build file"
                   r"|Start printer|Configured MCU|Sending MCU|Dumping|clocksync|gcode state|Reactor garbage|Reset|DEBUG:"
                   r"|.*\| Tool Adjusted|\s*\d+\s*\||.*points \d+ through|Once the underlying|MCU .*boot|Read MCU|\s*$|Heap"
                   r"|toolhead|Attempting|vo_klippy: loaded|Deprecated MCU)")
# What Klippy says to a board whoever asks: finding it, its clock, and the renewals of a touch's timeout
ROUTINE = ("identify", "get_clock", "get_uptime", "trsync_set_timeout", "get_boot_reason", "clear_shutdown")

# The longest scenarios take about a minute each
LIMIT = 600


class Run:
    """A scenario in progress, and what it records."""

    DIAGNOSTICS = ("WEIGHTING_DEBUG_QUERY", "WEIGHTING_DEBUG_ZERO_DATA", "WEIGHTING_TEST", "CS_WEIGHT_READ_CONFIG",
                   "CS_WEIGHT_BEGIN", "WEIGH_CALIBRATE")

    def __init__(self, printer):
        self.printer, self.bed = printer, printer.bed
        self.steps, self.notes, self.commands = [], {}, []
        self.zeros, self.zero_actions, self.touch_actions, self.stop_actions = 0, [], [], []
        printer.thr.watchers.append(self._heard)
        printer.main.board.on_trigger = self._stopped
        self.stops = []
        self.console_from = self.log_from = 0

    @property
    def probe(self):
        return self.lookup("probe")

    def lookup(self, name):
        return self.printer.klippy.lookup_object(name)

    # When to act

    def _heard(self, name, params):
        now, board = self.printer.world.now, self.printer.thr.board
        if name not in ROUTINE:
            # A clock as the seconds from now to it
            said = {key: "%+.4f" % (((value - board.clock(now) + 2 ** 31) % 2 ** 32 - 2 ** 31) / board.frequency)
                    if value and key.endswith("clock") else value for key, value in params.items()}
            self.commands.append(" ".join(["%.4f" % self._since(now), name, *("%s=%s" % each for each in said.items())]))
        if name == "query_cs1237_zero":
            self.zeros += 1
            for count, action in list(self.zero_actions):
                if count == self.zeros:
                    # Once the nine readings are in
                    self.printer.world.at(now + .02, lambda action=action: action(self.printer.world.now))
        elif name == "cs1237_setup_home" and params["threshold"] and self.touch_actions:
            ahead = ((params["clock"] - board.clock(now)) & 0xFFFFFFFF) / board.frequency
            delay, action = self.touch_actions.pop(0)
            self.printer.world.at(now + ahead + delay, lambda: action(self.printer.world.now))

    def after_zero(self, count, action):
        """action(now) once the count-th zero from here has been taken."""
        self.zero_actions.append((self.zeros + count, action))

    def at_touch(self, delay, action):
        """action(now) this long into the next touch's move."""
        self.touch_actions.append((delay, action))

    def on_stop(self, action):
        self.stop_actions.append(action)

    def _stopped(self, when, reason):
        if self.printer.klippy is not None and hasattr(self.printer, "toolhead"):
            height = min(self.printer._nozzle(when)[2:]) - self.bed.height(*self.printer._nozzle(when)[:2])
            self.stops.append({"at": self._since(when), "reason": reason, "height": round(height, 6)})
        for action in self.stop_actions:
            action(when, reason)

    # What to do

    def all_of(self, scenario):
        """Run it, and let what Klippy still has to send go out."""
        scenario(self)
        if self.printer.state() == "ready":
            self.printer.wait(.05)

    def _since(self, when):
        return round(when - 1000., 6)

    def settle(self):
        """Let klippy:ready's handlers finish."""
        self.printer.wait(1.5)

    def step(self, script):
        self.call(script, self.printer.command, script, returns="error")

    def call(self, name, function, *args, returns="returned"):
        printer = self.printer
        began, stops = printer.world.now, len(self.stops)
        try:
            result = function(*args)
        except Exception as error:  # what a caller of this module would get
            result, returns = "%s: %s" % (type(error).__name__, error), "raised"
        entry = {"step": name, "took": round(printer.world.now - began, 6)}
        if result is not None:
            entry[returns] = _plain(result)
        if printer.state() != "ready":
            entry["klipper"] = [printer.state(), printer.message()]
        if hasattr(printer, "toolhead"):
            entry["position"] = [round(value, 6) for value in printer.toolhead.get_position()[:3]]
            entry["nozzle"] = round(printer.nozzle_height(), 6)
        if len(self.stops) > stops:
            entry["stops"] = self.stops[stops:]
        console = printer.console[self.console_from:]
        self.console_from = len(printer.console)
        if console:
            entry["console"] = console
        self.steps.append(entry)

    def reading(self):
        """One raw reading, in the bytes QIDI's module gives its Box modules."""
        cell = self.probe.mcu_probe
        if hasattr(cell, "read_counts"):
            return (cell.read_counts() & 0xffffff).to_bytes(4, "little")
        helper = cell._sensor_helper
        return helper.query_cs1237_end_cmd.send([helper.oid, 0, 0])["data"]

    def note(self, **values):
        self.notes.update({name: _plain(value) for name, value in values.items()})

    def kill_load_cell(self):
        chip = self.printer.thr.board.chip
        chip.dies_at = self.printer.thr.board.clock(self.printer.world.now)

    def emergency_stop(self):
        self.printer.klippy.invoke_async_shutdown("Shutdown due to M112 command")

    def restart(self, reason):
        self.restarting = reason
        self.printer.klippy.request_exit(reason)

    def until_down(self):
        """Wait until Klipper has noticed a lost board."""
        began = self.printer.world.now
        while self.printer.state() == "ready" and self.printer.world.now < began + 60:
            self.printer.wait(.05)
        self.steps.append({"step": "until Klipper stops", "took": round(self.printer.world.now - began, 2),
                           "klipper": [self.printer.state(), self.printer.message()]})


def _plain(value):
    """A value as JSON has it, floats at a nanometre."""
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, dict):
        return {str(key): _plain(each) for key, each in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(each) for each in value]
    if value is None or isinstance(value, (bool, int, str)):
        return value
    return type(value).__name__


def run(tree, name) -> dict:
    from . import printer as printers

    setup = scenarios.SCENARIOS[name]
    changes = list(setup.get("changes", ()))
    if name == "screws":
        changes += printers.screws(tree.printer)
    printer = printers.Printer(tree, changes, setup.get("noise", 100), setup.get("max_virtual", 600.),
                               setup.get("start_height", printers.START_HEIGHT))
    if setup.get("dead"):
        printer.thr.board.chip.dies_at = 0
    printer.thr.board.chip.keeps_config = setup.get("keeps_config", True)
    printer.thr.rewrite = setup.get("rewrite", {})
    if "drop" in setup:
        printer.thr.drop = lambda said: said == setup["drop"]
    recorded = Run(printer)
    try:
        ended = printer.start(lambda _: recorded.all_of(setup["run"]))[1]
        if "then" in setup:
            recorded.steps.append({"step": "Klipper restarts", "ended": ended})
            printer.start(lambda _: recorded.all_of(setup["then"]), reason=ended)
        elif printer.klippy.get_state_message()[1] in ("error",):
            recorded.steps.append({"step": "Klipper doesn't start", "klipper": [printer.state(), printer.message()]})
    finally:
        printer.close()
    return {
        "steps": recorded.steps, "notes": recorded.notes,
        "deepest": round(printer.bed.deepest, 6),
        "commands": recorded.commands,
        "renewals": sum(text.startswith("trsync_set_timeout") for _, text in printer.thr.log),
        "log": [line for line in printer.log.lines if not NOISE.match(line)],
        "all_log": printer.log.lines,
    }


def run_all(modules, printer, names, environ=None) -> dict:
    """{scenario: what it did}, from a process of its own."""
    result = subprocess.run([sys.executable, "-X", "faulthandler", "-m", __spec__.name, modules, printer, *names],
                            cwd=boards.REPO_ROOT, capture_output=True, text=True, timeout=LIMIT, env={**os.environ, **(environ or {})})
    if result.returncode:
        # A negative number is the signal that ended it, as when the emulator crashes
        raise AssertionError(f"{modules} on {printer}, {', '.join(names)}, ended with {result.returncode}:\n"
                             f"{result.stderr[-6000:]}")
    return json.loads(result.stdout)


def main(argv):
    log = "--log" in argv
    modules, printer, *names = [arg for arg in argv if arg != "--log"]
    from . import printer as printers

    tree = printers.Tree(printer, qidi_modules=modules == "qidi")
    try:
        found = {}
        for name in names or [name for name, setup in scenarios.SCENARIOS.items() if printer in setup["printers"]]:
            found[name] = run(tree, name)
            lines = found[name].pop("all_log")
            if log:
                print("\n".join(lines), file=sys.stderr)
        json.dump(found, sys.stdout, ensure_ascii=False, indent=1)
    finally:
        tree.remove()


if __name__ == "__main__":
    main(sys.argv[1:])
