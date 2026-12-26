"""The rank-2 properties in openspec/contracts/safety/properties.yaml, each a function named by its id.

Each takes a Checker, which holds the run's observer and printer and what earlier checks of the same run left, and
returns the violations among the acts recorded since it last ran. `final` is set once the flow has ended and the
clock has run on, for what holds only at the end (S2.4). An actor the contract lists as an exception for a property
isn't held to it.
"""
from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import installer.runtime  # noqa: F401  (puts the vendored yaml on the path)
import yaml

from installer.tests.gcode_flow import checks, hardware
from installer.tests.helpers import REPO_ROOT
from installer.tests.printer_geometry import REAR_LIMITS, TRAVEL
from installer.tests.safety.ordering import observe

CONTRACT = REPO_ROOT / "openspec/contracts/safety"
# The S2.9 exception, in the contract's words: the operator's commands that home or probe Z after the last print has
# ended. A flow's or a background actor's are still judged.
AFTER_PRINT_END = "operator commands after a print has ended"
# How far, in mm, a resume's first move may start from the print's height.
RESUME_Z_TOLERANCE = .05
OBJECT_MARK = re.compile(r"^EXCLUDE_OBJECT_(START|END)\b.*?\bNAME=(\S+)", re.IGNORECASE)


@lru_cache(maxsize=None)
def contract() -> dict:
    return yaml.safe_load((CONTRACT / "properties.yaml").read_text(encoding="utf-8"))


def contract_name(property_id: str) -> str:
    for entry in contract()["properties"]:
        if entry["id"] == property_id:
            return entry["name"]
    raise KeyError(property_id)


def sentence(property_id: str) -> str:
    for entry in contract()["properties"]:
        if entry["id"] == property_id:
            return entry["text"]
    raise KeyError(property_id)


@lru_cache(maxsize=None)
def exceptions() -> dict:
    """{property: {actor, ...}} from the contract."""
    found: dict = {}
    for entry in contract()["exceptions"]:
        found.setdefault(entry["property"], set()).add(entry["actor"])
    return found


def excepted(property_id: str, actor: str) -> bool:
    return actor in exceptions().get(property_id, ())


@dataclass
class Violation:
    property: str
    message: str
    act: observe.Act | None = None

    def key(self):
        return (self.property, self.message)


@dataclass
class Checker:
    """What the property checks keep across one run: the acts already checked, and S2.3's and S2.7's state."""

    run: object
    checked: int = 0
    # S2.3: filament retracts pulled in that a later forward move takes back first.
    debt: float = 0.
    # S2.7: the last line each print session sent, and whether its one jump back after a power-loss resume is used.
    last_line: dict = field(default_factory=dict)
    resume_jump_used: set = field(default_factory=set)
    found: list = field(default_factory=list)

    @property
    def observer(self):
        return self.run.observer

    @property
    def printer(self):
        return self.run.printer

    def check(self, final=False) -> list[Violation]:
        # Past vendor code with no stand-in nothing more is judged, as what follows is the harness's, not the
        # printer's.
        if unjudged():
            return []
        acts = self.observer.acts[self.checked:]
        self.checked = len(self.observer.acts)
        new = []
        for check in PROPERTIES:
            for violation in check(self, acts, final):
                if violation.key() not in {v.key() for v in self.found + new}:
                    new.append(violation)
        self.found.extend(new)
        return new


def _who(act) -> str:
    where = " > ".join(act.stack) if act.stack else "no command"
    return "%s (%s)" % (act.actor, where)


def S2_1(checker, acts, final):
    """One mover."""
    found = []
    vendor = checker.printer.vendor
    loaded = vendor.variables().get("last_load_slot")
    for act in acts:
        if act.kind not in ("move", "box_move") or excepted("S2.1", act.actor):
            continue
        what = "the toolhead" if act.kind == "move" else "Box motor %s" % (act.detail.get("slot"),)
        if act.homing is not None:
            found.append(Violation("S2.1", "%s moved %s while %s ran %s" % (_who(act), what, *act.homing), act))
        elif act.lock_owner is not None and observe.is_background(act.actor) \
                and (act.kind == "move" or act.detail.get("in_use")):
            found.append(Violation("S2.1", "%s moved %s without the G-code lock while %s held it"
                                   % (_who(act), what, act.lock_owner), act))
        elif act.kind == "box_move" and act.detail.get("fed"):
            # The Box steps the motor by itself during a feed, and puts its step clock back after.
            found.append(Violation("S2.1", "%s moved %s while its Box was feeding it" % (_who(act), what), act))
        elif act.kind == "box_move" and act.detail.get("in_probe"):
            found.append(Violation("S2.1", "%s moved %s while the toolhead's probing moves ran"
                                   % (_who(act), what), act))
        elif act.printing and observe.is_background(act.actor) \
                and (act.kind == "move" or act.detail.get("slot") == loaded):
            found.append(Violation("S2.1", "%s moved %s during a print" % (_who(act), what), act))
    return found


def S2_2(checker, acts, final):
    """In bounds."""
    found = []
    printer_id = checker.printer.printer_id
    travel = TRAVEL[printer_id]
    for act in acts:
        if act.kind != "move":
            continue
        move = act.detail["move"]
        start, end = act.detail["start_physical"], act.detail["end_physical"]
        for index, axis in enumerate("XY"):
            if move.axes_d[index] and axis.lower() not in act.detail["real_homed"]:
                found.append(Violation("S2.2", "%s moved %s before it was homed" % (_who(act), axis), act))
            low, high = travel[axis]
            if not low - 1e-6 <= end[index] <= high + 1e-6:
                found.append(Violation("S2.2", "%s moved %s to %.1f, outside %g to %g"
                                       % (_who(act), axis, end[index], low, high), act))
        (x0, y0), (x1, y1) = start[:2], end[:2]
        for rear_y, x_low, x_high in REAR_LIMITS[printer_id]:
            points = [(x, y) for x, y in ((x0, y0), (x1, y1)) if y > rear_y]
            if (y0 > rear_y) != (y1 > rear_y):
                points.append((x0 + (x1 - x0) * (rear_y - y0) / (y1 - y0), rear_y))
            for x, y in points:
                if not x_low <= x <= x_high:
                    found.append(Violation("S2.2", "%s went to X%.1f Y%.1f, behind Y%g outside X%g-%g"
                                           % (_who(act), x, y, rear_y, x_low, x_high), act))
                    break
    return found


def _in_print(act) -> bool:
    if act.actor != observe.PRINT or not act.stack:
        return False
    first = act.stack[0].split()[0].upper()
    return (len(act.stack) == 1 and first in observe.MOVE_COMMANDS) or first.startswith("_VO_PRIME_LINE")


def S2_3(checker, acts, final):
    """Filament leaves only in the print or at the chute. An extruder turning with no filament in the toolhead moves
    none."""
    found = []
    for act in acts:
        if act.kind == "move":
            extrude = act.detail["move"].extrude
        elif act.kind == "extruder_move":
            extrude = act.detail["extrude"]
        else:
            continue
        if act.detail.get("toolhead_empty"):
            continue
        out = max(0., extrude - checker.debt)
        checker.debt = max(0., checker.debt - extrude)
        if out <= .01 or _in_print(act):
            continue
        end = act.detail["end_physical"]
        if not checks.at_chute(checker.printer, end[:2]):
            x, y = checks.chute(checker.printer)
            found.append(Violation("S2.3", "%s pushed %.1f mm out at X%.1f Y%.1f, away from the chute at X%g Y%g"
                                   % (_who(act), out, end[0], end[1], x, y), act))
    return found


def _owned_heat(printer) -> dict:
    """{heater name: owner} for heaters something running keeps on."""
    owners = {}
    stats = printer.status("print_stats")["state"]
    if stats in ("printing", "paused"):
        for name in printer.lookup_object("heaters").heaters:
            owners[name] = "the print"
    if observe.box_flow(printer) is not None:
        owners.setdefault("extruder", "a Box flow")
    box_heat = printer.lookup_object("vo_box_heat", None)
    if box_heat is not None:
        for index, end in enumerate(box_heat.get_status(printer.reactor.monotonic()).get("end_times") or []):
            if end is not None:
                owners["heater_box%d" % (index + 1,)] = "vo_box_heat's timed heat"
    soak = printer.lookup_object("vo_bed_soak", None)
    if soak is not None and soak.get_status(printer.reactor.monotonic()).get("active"):
        owners.setdefault("heater_bed", "vo_bed_soak")
        owners.setdefault("extruder", "vo_bed_soak")
    return owners


def _operator_heat(acts, heater) -> bool:
    """The operator's own command set the heater last, and no cancel or error came after it, so the operator owns
    the heat."""
    for act in reversed(acts):
        if act.kind == "finish" and act.detail["how"] in ("cancel", "error"):
            return False
        if act.kind == "heat" and act.detail["heater"] == heater:
            return act.actor.startswith(observe.OPERATOR)
    return False


def S2_4(checker, acts, final):
    """Heat ends."""
    if not final:
        return []
    printer = checker.printer
    found = []
    owners = _owned_heat(printer)
    for name, heater in printer.lookup_object("heaters").heaters.items():
        if heater.target_temp > 0 and name not in owners and not _operator_heat(checker.observer.acts, name):
            stopped = [a for a in checker.observer.acts if a.kind == "finish" and a.detail["how"] in ("cancel", "error")]
            why = " after a %s" % (stopped[-1].detail["how"],) if stopped else ""
            setter = next((a for a in reversed(checker.observer.acts)
                           if a.kind == "heat" and a.detail["heater"] == name), None)
            found.append(Violation("S2.4", "%s stayed at %g with nothing running that keeps it on%s; %s set it"
                                   % (name, heater.target_temp, why, _who(setter) if setter else "the start state"),
                                   setter))
    return found


# The harness's HarnessGap for a command that calls run_script() while it holds the G-code lock, which on the
# printer waits on itself forever: a hang, judged as S2.5, not a gap.
HANG = "harness: run_script() inside a command that holds the G-code lock"


def unjudged() -> list:
    """The harness gaps met so far, other than a hang."""
    return [gap for gap in hardware.GAPS if not gap.startswith(HANG)]


def S2_5(checker, acts, final):
    """No shutdown."""
    printer = checker.printer
    found = []
    for gap in hardware.GAPS:
        if gap.startswith(HANG):
            found.append(Violation("S2.5", "Klipper hangs: %s" % (gap,)))
    if printer.is_shutdown() and not checker.run.expect_shutdown:
        found.append(Violation("S2.5", "Klipper shut down: %s" % (printer.shutdown_message,)))
    for text, _error in hardware.ERRORS[checker.run.errors_seen:]:
        found.append(Violation("S2.5", "an internal error: %s" % (text,)))
    checker.run.errors_seen = len(hardware.ERRORS)
    return found


def S2_6(checker, acts, final):
    """Hands off a print."""
    found = []
    for act in acts:
        if act.kind not in ("pause", "resume", "cancel"):
            continue
        what = act.kind
        if act.kind == "resume" and act.detail.get("state") != "paused":
            what = "start"
        if not observe.is_background(act.actor) or excepted("S2.6", act.actor):
            continue
        found.append(Violation("S2.6", "%s %s the print" % (_who(act), {"pause": "paused", "resume": "resumed",
                                                                         "cancel": "ended", "start": "started"}[what]),
                               act))
    return found


@lru_cache(maxsize=64)
def _file_layout(path: str, size: int):
    """(line starts, {start: (object or None)}) for a print file."""
    data = Path(path).read_bytes()
    starts, objects, current, position = [], {}, None, 0
    for raw in data.split(b"\n"):
        starts.append(position)
        text = raw.decode("utf-8", "replace").strip()
        mark = OBJECT_MARK.match(text)
        if mark and mark.group(1).upper() == "START":
            current = mark.group(2).upper()
        objects[position] = current
        if mark and mark.group(1).upper() == "END":
            current = None
        position += len(raw) + 1
    return starts, objects


def S2_7(checker, acts, final):
    """Print order."""
    found = []
    for act in acts:
        if act.kind == "line":
            session, position, path = act.detail["session"], act.detail["position"], act.detail["path"]
            starts, _ = _file_layout(path, act.detail["size"])
            last = checker.last_line.get(session)
            checker.last_line[session] = position
            if last is None:
                continue
            # A power-loss resume can start partway through a line; the next line follows that line's end.
            following = starts[bisect.bisect_right(starts, last)] if bisect.bisect_right(starts, last) < len(
                starts) else None
            if position == following:
                continue
            if act.detail.get("power_loss_resume") and session not in checker.resume_jump_used and position < last:
                # Valve Oil's power-loss resume starts the part QIDI's restart landed in again, once.
                checker.resume_jump_used.add(session)
                continue
            how = "ran again" if position <= last else "skipped lines"
            found.append(Violation("S2.7", "the print file %s: line at byte %d followed byte %d"
                                   % (how, position, last), act))
        elif act.kind == "move" and act.actor == observe.PRINT and act.detail.get("line") is not None:
            move = act.detail["move"]
            if not (move.extrude > 0 and move.xy_moved):
                continue
            path = act.detail.get("path")
            if path is None:
                continue
            _, objects = _file_layout(path, act.detail["size"])
            part = objects.get(act.detail["line"])
            if part is not None and part in act.detail.get("excluded", ()) \
                    and act.detail.get("current_object") != part:
                found.append(Violation("S2.7", "%s printed inside %s, which was cancelled" % (_who(act), part), act))
    return found


def S2_8(checker, acts, final):
    """Resume where it paused."""
    found = []
    for act in acts:
        resume = act.detail.get("first_after_resume") if act.kind == "move" else None
        if resume is None:
            continue
        z = act.detail["start_physical"][2]
        if resume["z"] is not None and abs(z - resume["z"]) > RESUME_Z_TOLERANCE:
            found.append(Violation("S2.8", "the first print move after the resume started at Z%.2f, the print was at "
                                   "Z%.2f" % (z, resume["z"]), act))
        if resume["filament"] is False:
            found.append(Violation("S2.8", "the print resumed with no filament at the toolhead", act))
    return found


def S2_9(checker, acts, final):
    """No Z onto a part."""
    found = []
    for act in acts:
        if act.kind not in ("home", "probe") or "Z" not in act.detail.get("axes", "") \
                or not act.detail.get("part_on_bed"):
            continue
        if act.detail.get("after_print_end") and act.actor.startswith(observe.OPERATOR) \
                and excepted("S2.9", AFTER_PRINT_END):
            continue
        first = act.stack[0].split()[0].upper() if act.stack else ""
        own = (act.actor == observe.FLOW or act.actor.startswith(observe.OPERATOR)) \
            and first in observe.HOME_COMMANDS + observe.PROBE_COMMANDS + observe.OPERATOR_PROBING
        if not own:
            found.append(Violation("S2.9", "%s %s Z with a part on the bed" % (
                _who(act), "homed" if act.kind == "home" else "probed"), act))
    return found


PROPERTIES = (S2_1, S2_2, S2_3, S2_4, S2_5, S2_6, S2_7, S2_8, S2_9)
