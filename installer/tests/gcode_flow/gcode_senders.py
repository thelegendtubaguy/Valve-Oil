"""Which of Valve Oil's Klipper modules send G-code while the flow tests run.

A module that sends Klipper a command can pass every test of its own and still fail on the printer, when the command
needs something only the rest of Klipper does, as a scheduled print did (issue #977). So each module that sends G-code
needs a flow test that has it send some, on the fake printer with Klipper's own code. scripts/run_installer_core_tests.py
fails for one that no flow test ran, unless NOT_RUN lists it, and for one NOT_RUN lists that a flow test now runs.
"""
from __future__ import annotations

import ast
import os
import sys
from functools import lru_cache
from pathlib import Path

EXTRAS = Path(__file__).resolve().parents[2] / "klipper/extras"
# The methods of Klipper's G-code dispatcher that send G-code.
SENDERS = ("run_script", "run_script_from_command")
# Modules that send G-code and that no flow test has send any. Take one out when a flow test runs it. Add none: a new
# module gets a flow test.
NOT_RUN = frozenset((
    "accel_capture",
    "box_feed_test",
    "chopper_tuning",
    "clear_nozzle",
    "max4_fans",
    "phase_correction",
    "resonance_sweep",
    "shaketune",
    "step_loss_monitor",
    "update_lights",
))
# The folder each worker notes the modules it saw in, a file each. Nothing is noted without it.
SEEN_ENV = "VO_GCODE_SENDERS"
_seen: set[str] = set()


def _note(module: str) -> None:
    folder = os.environ.get(SEEN_ENV)
    if folder and module not in _seen:
        _seen.add(module)
        Path(folder, module).touch()


class _Sender:
    """A method of the dispatcher that notes the Valve Oil module whose code asked for it, once it's called."""

    def __init__(self, name, method):
        self.name, self.method = name, method

    def __get__(self, gcode, owner=None):
        method = self.method.__get__(gcode, owner)
        if gcode is None:
            return method
        try:
            caller = sys._getframe(1)
        except ValueError:
            # QIDI's compiled code, run by the reactor with no Python code above it.
            return method
        module = caller.f_globals.get("__name__", "").rpartition(".")[2]
        # QIDI's compiled modules have no frame of their own, so what they send shows the Valve Oil code that called
        # them. That code doesn't name the method.
        if not module.startswith("vo_") or module[3:] in _seen or self.name not in caller.f_code.co_names:
            return method

        def send(*args, **kwargs):
            _note(module[3:])
            return method(*args, **kwargs)
        return send


@lru_cache(maxsize=None)
def watched(dispatch: type) -> type:
    """Klipper's GCodeDispatch, noting which of Valve Oil's modules send G-code."""
    return type(dispatch.__name__, (dispatch,), {name: _Sender(name, getattr(dispatch, name)) for name in SENDERS})


def sending_modules(extras: Path = EXTRAS) -> set[str]:
    """The modules whose code sends G-code."""
    return {path.stem for path in extras.glob("*.py")
            if any(isinstance(node, ast.Attribute) and node.attr in SENDERS
                   for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))))}


def problems(seen, sending=None, not_run=NOT_RUN) -> list[str]:
    """What's wrong with SEEN, the modules every flow test together saw send G-code."""
    sending = sending_modules() if sending is None else set(sending)
    seen, listed = set(seen), Path(__file__).name
    found = [f"installer/klipper/extras/{name}.py sends G-code, and no flow test has it send any. Add one under "
             "installer/tests/gcode_flow/ that runs what it sends." for name in sorted(sending - seen - not_run)]
    found += [f"A flow test runs what {name} sends now. Take it out of NOT_RUN in installer/tests/gcode_flow/{listed}."
              for name in sorted(not_run & seen)]
    found += [f"{name} sends no G-code now. Take it out of NOT_RUN in installer/tests/gcode_flow/{listed}."
              for name in sorted(not_run - sending - seen)]
    return found
