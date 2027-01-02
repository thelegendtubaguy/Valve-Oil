"""One printer's Klipper, with QIDI's motor modules or Valve Oil's, run through scenarios in a process of its own.

    python3 -m installer.tests.motors.run <qidi or own> <printer> <scenario>...

prints what each did as JSON. `run_all` is that for a test. `--log` prints klippy.log too.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

from . import board, scenarios

# Klipper's own running commentary, which says nothing of the motors
NOISE = re.compile(r"^(Stats |ENABLE delay|Loaded MCU|MCU '.*' (config|kconfig|shutdown)|No build file|Start printer"
                   r"|Configured MCU|Sending MCU|Dumping|clocksync|gcode state|Reactor garbage|Reset|DEBUG:|Generating"
                   r"|MCU .*boot|Read MCU|\s*$|Heap|toolhead|Attempting|vo_klippy: |Deprecated MCU|Once the)")
# What Klippy says to a board whoever asks: finding it, its clock, and the renewals of a touch's timeout
ROUTINE = ("identify", "get_clock", "get_uptime", "trsync_set_timeout", "get_boot_reason", "clear_shutdown",
           "allocate_oids", "get_config", "finalize_config", "config_stepper", "stepper_get_position")
LIMIT = 900


class Run:
    """A scenario in progress, and what it records."""

    def __init__(self, printer):
        self.printer, self.board, self.world = printer, printer.board, printer.world
        self.steps, self.commands, self.events = [], [], []
        self.console_from = 0
        self.watching = []
        printer.link.watchers.append(self._heard)
        printer.board.on_trigger = lambda when, reason: self.triggers.append([self.since(when), reason])
        self.triggers = []

    def since(self, when):
        return round(when - 1000., 5)

    def lookup(self, name, *default):
        return self.printer.klippy.lookup_object(name, *default)

    def attach(self, printer):
        """Listen to what the bus module tells others, from the start."""
        for name in "xy":
            printer.klippy.register_event_handler(
                "cl:" + name, lambda data, name=name: self.events.append(
                    "%.4f %s %s" % (self.since(self.world.now), name, bytes(data).hex(" "))))

    def _heard(self, name, params, text):
        now = self.world.now
        if name not in ROUTINE:
            # A clock as the seconds from now to it
            said = {key: "%+.4f" % (((value - self.board.clock(now) + 2 ** 31) % 2 ** 32 - 2 ** 31) / self.board.frequency)
                    if value and key.endswith("clock") else bytes(value).hex(" ") if isinstance(value, (bytes, bytearray))
                    else value for key, value in params.items()}
            self.commands.append(" ".join(["%.4f" % self.since(now), name, *("%s=%s" % each for each in said.items())]))
        for action in list(self.watching):
            action(name, params)

    # When to act

    def at(self, delay, action):
        self.world.at(self.world.now + delay, action)

    def on_command(self, name, action, delay=0.):
        """Once, `delay` after the board gets a command of that name."""
        def heard(said, params):
            if said == name:
                self.watching.remove(heard)
                self.at(delay, action)
        self.watching.append(heard)

    # What to do

    def all_of(self, scenario):
        """Run it, and let what Klippy still has to send go out."""
        scenario(self)
        if self.printer.state() == "ready":
            self.printer.wait(.05)

    def wait(self, seconds):
        self.printer.wait(seconds)

    def step(self, script):
        self.call(script, self.printer.command, script, returns="error")

    def call(self, name, function, *args, returns="returned"):
        printer = self.printer
        began, triggers = self.world.now, len(self.triggers)
        try:
            result = function(*args)
        except Exception as error:  # what a caller of this module would get
            result, returns = "%s: %s" % (type(error).__name__, error), "raised"
        entry = {"step": name, "took": round(self.world.now - began, 5)}
        if result is not None:
            entry[returns] = _plain(result)
        if printer.state() != "ready":
            entry["klipper"] = [printer.state(), printer.message()]
        if hasattr(printer, "toolhead"):
            # To the last digit: what Klipper takes its position for, each motor's step count, and where the toolhead is
            entry["position"] = [repr(float(value)) for value in printer.toolhead.get_position()[:3]]
            entry["steps"] = [model.at(self.world.now) for model, _ in printer.motors]
            entry["toolhead"] = [round(value, 6) for value in printer._toolhead(self.world.now)]
        if len(self.triggers) > triggers:
            entry["triggers"] = self.triggers[triggers:]
        console = printer.console[self.console_from:]
        self.console_from = len(printer.console)
        if console:
            entry["console"] = console
        self.steps.append(entry)

    def status(self, *names):
        now = self.world.now
        self.steps.append({"step": "status", "status": {
            name: _plain(self.lookup(name).get_status(now)) for name in names}})

    def note(self, **values):
        self.steps.append({"step": "note", **_plain(values)})

    def emergency_stop(self):
        self.printer.klippy.invoke_async_shutdown("Shutdown due to M112 command")

    def restart(self, reason="restart"):
        self.printer.klippy.request_exit(reason)


def _plain(value):
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, dict):
        return {str(key): _plain(each) for key, each in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_plain(each) for each in value]
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex(" ")
    if value is None or isinstance(value, (bool, int, str)):
        return value
    return type(value).__name__


def run(tree, name) -> dict:
    from . import printer as printers

    setup = scenarios.SCENARIOS.get(name) or scenarios.OWN[name]
    printer = printers.Printer(tree, setup.get("changes", ()), setup.get("max_virtual", 600.))
    recorded = Run(printer)
    if "before" in setup:
        setup["before"](recorded)
    try:
        ended = printer.start(lambda _: recorded.all_of(setup["run"]), attach=recorded.attach)[1]
        if "then" in setup:
            recorded.steps.append({"step": "Klipper restarts", "ended": ended})
            printer.start(lambda _: recorded.all_of(setup["then"]), reason=ended, attach=recorded.attach)
        if printer.state() == "error":
            recorded.steps.append({"step": "Klipper doesn't start", "klipper": [printer.state(), printer.message()]})
    finally:
        printer.close()
    return {"steps": recorded.steps, "commands": recorded.commands, "events": recorded.events,
            "log": [line for line in printer.log.lines if not NOISE.match(line)], "all_log": printer.log.lines}


def run_all(modules, printer, names, environ=None) -> dict:
    """{scenario: what it did}, from a process of its own."""
    scenarios.driver_image()
    result = subprocess.run([sys.executable, "-m", __spec__.name, modules, printer, *names], cwd=board.REPO_ROOT,
                            capture_output=True, text=True, timeout=LIMIT, env={**os.environ, **(environ or {})})
    if result.returncode:
        raise AssertionError(f"{modules} on {printer}, {', '.join(names)}:\n{result.stderr[-6000:]}")
    return json.loads(result.stdout)


def main(argv):
    log = "--log" in argv
    modules, printer, *names = [arg for arg in argv if arg != "--log"]
    from . import printer as printers

    tree = printers.Tree(printer, qidi=modules == "qidi")
    try:
        found = {}
        for name in names or [name for name, setup in scenarios.SCENARIOS.items() if setup["printer"] == printer]:
            found[name] = run(tree, name)
            lines = found[name].pop("all_log")
            if log:
                print("\n".join(lines), file=sys.stderr)
        json.dump(found, sys.stdout, ensure_ascii=False, indent=1)
    finally:
        tree.remove()


if __name__ == "__main__":
    main(sys.argv[1:])
