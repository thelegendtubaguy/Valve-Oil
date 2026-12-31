from __future__ import annotations

import ast
import configparser
import io
import json
import re
import shlex
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping

from . import box_config, klipper_cfg, messages, safety
from .board_images import board_manifest_path, told_printer
from .bundle_swap import fsync_path
from .errors import ActivePrintError, InstallerError, PrinterStateError
from .fs_atomic import atomic_delete, atomic_write_text
from .firmware import detect_firmware, supported_printer
from .manifest import load_manifest
from .models import RuntimePaths
from .process_restart import ProcessRestartError, read_printer_info, restart_klipper_service

VALUE_T_RE = re.compile(r"^value_t(?P<tool>\d+)$")
SAVED_VARIABLE_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
MAX_SAVED_VARIABLE_VALUE_LENGTH = 96
RUNTIME_STATE_FILE = "config/vo_runtime_state.json"
SAVED_VARIABLE_VERIFY_MARKER = ".vo_saved_variables_verify_pending"
# saved_variables.cfg as it was before a run's SAVE_VARIABLE, with the values the run saves, until the file is flushed
# after it (recover_saved_variables).
SAVED_VARIABLES_BEFORE_SAVE = ".vo_saved_variables_before_save.json"
UrlOpenFn = Callable[..., object]
# The start-up Box tag read begins a few seconds after Klipper is ready and holds Klipper's
# G-code queue until it finishes, over a minute with one Box and spools loaded (issue 331). A SAVE_VARIABLE sent
# meanwhile stays queued in Moonraker and runs afterwards, so a reply that is slow to come is waited for in the saved
# variables.
SAVE_VARIABLE_REPLY_SECONDS = 10
QUEUED_SAVE_SECONDS = 600
QUEUED_SAVE_POLL_SECONDS = 2


class SavedVariablePersistenceError(InstallerError):
    """A live Klipper saved-variable operation could not be verified."""


def saved_variable_verify_marker_path(paths: RuntimePaths) -> Path:
    return paths.printer_data_root / SAVED_VARIABLE_VERIFY_MARKER


def write_saved_variable_verify_marker(paths: RuntimePaths, values: Mapping[str, str]) -> None:
    if not values:
        return
    _validate_saved_values(values)
    atomic_write_text(
        saved_variable_verify_marker_path(paths),
        json.dumps({"schema_version": 1, "values": dict(sorted(values.items()))}, sort_keys=True) + "\n",
        mode=0o600,
        force_mode=True,
    )


def verify_pending_saved_variable_expectations(
    paths: RuntimePaths,
    *,
    clear: bool = True,
    urlopen: UrlOpenFn = urllib.request.urlopen,
    earlier_run_reporter=None,
) -> bool:
    """Check that the values an install saved are still Klipper's. In the run that saved them a mismatch fails it.

    earlier_run_reporter: the check is of an earlier run's values. Klipper's values may have changed since, by the
    operator or the touchscreen, and that run already reported a loss, so a mismatch or an unreadable marker is
    reported here and the marker dropped; keeping it would stop every later install and update. Klipper not
    answering still fails the check."""
    path = saved_variable_verify_marker_path(paths)
    if not path.exists():
        return False
    if paths.restart_marker_path.exists():
        return False
    try:
        values = _read_saved_variable_marker(path)
    except SavedVariablePersistenceError as exc:
        return _drop_earlier_run_marker(path, exc, reporter=earlier_run_reporter, clear=clear)
    live = read_live_saved_variables(paths, urlopen=urlopen)
    try:
        _check_saved_values(live, values)
    except SavedVariablePersistenceError as exc:
        return _drop_earlier_run_marker(path, exc, reporter=earlier_run_reporter, clear=clear)
    if clear:
        atomic_delete(path)
    return True


def _read_saved_variable_marker(path: Path) -> dict[str, str]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        values = raw["values"] if isinstance(raw, dict) and raw.get("schema_version") == 1 else None
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise SavedVariablePersistenceError("Saved-variable verification marker is invalid.") from exc
    if not isinstance(values, dict) or not values or any(
        not isinstance(name, str) or not isinstance(value, str)
        for name, value in values.items()
    ):
        raise SavedVariablePersistenceError("Saved-variable verification marker is invalid.")
    _validate_saved_values(values)
    return values


def _drop_earlier_run_marker(path: Path, exc: SavedVariablePersistenceError, *, reporter, clear: bool) -> bool:
    if reporter is None:
        raise exc
    reporter.line(messages.SAVED_VARIABLES_CHANGED_SINCE_INSTALL)
    if hasattr(reporter, "debug"):
        reporter.debug(event="saved_variable.marker.dropped", message=exc.message)
    if clear:
        atomic_delete(path)
    return False


@dataclass(frozen=True)
class BoxEnablementOpportunity:
    saved_variables_path: Path
    box_count: int
    enable_box: int


@dataclass(frozen=True)
class RequiredToolSlotGap:
    tool: int
    variable: str
    current: str
    expected: str


@dataclass(frozen=True)
class RequiredToolSlotOpportunity:
    saved_variables_path: Path
    box_count: int
    gaps: tuple[RequiredToolSlotGap, ...]


def maybe_initialize_filament_retention(
    *,
    paths: RuntimePaths,
    reporter,
    journal=None,
    written: dict[str, str] | None = None,
    urlopen: UrlOpenFn = urllib.request.urlopen,
) -> bool:
    variables = with_earlier_names(read_live_saved_variables(paths, urlopen=urlopen))
    if "vo_keep_loaded_between_prints" in variables:
        reporter.debug(event="filament_retention_default.preserved")
        return False
    saved = save_live_variables(
        paths,
        {"vo_keep_loaded_between_prints": "1"},
        missing_only=frozenset({"vo_keep_loaded_between_prints"}),
        reporter=reporter,
        urlopen=urlopen,
    )
    if written is not None:
        written.update(saved)
    if not saved:
        reporter.debug(event="filament_retention_default.preserved")
        return False
    reporter.line(messages.FILAMENT_RETENTION_DEFAULT_ENABLED)
    return True


# The printers with QIDI Box motion settings. A new one is saved nothing: each setting starts at vo_box_motion's
# default, and the printer measures its own fast push from its loads.
BOX_MOTION_PRINTERS = ("max4", "plus5", "smart5", "q2", "q2c")
# The lengths earlier releases saved on each printer for all slots, which would count as the operator's and keep the
# printer's measurements from applying.
RELEASE_LENGTHS = {
    "max4": {"vo_box_load_fast_length": ("950",), "vo_box_unload_extruder_length": ("50", "55")},
    "plus5": {"vo_box_load_fast_length": ("850",)},
}
# Where vo_box_motion keeps what it measured. Once it's saved, a release that measures has run, and a length at one of
# the values above is the operator's.
BOX_MEASURED = "vo_box_measured"
# Settings earlier releases saved as defaults, in groups, each with what it became. Update moves a group the operator
# left at those values; a group with any setting changed is the operator's.
PREVIOUS_BOX_MOTION_DEFAULTS = {
    "max4": (
        ({"vo_box_load_approach_speed": "15"}, {"vo_box_load_approach_speed": "25"}),
    ),
    "plus5": (),
    "smart5": (),
    "q2": (),
    "q2c": (),
}
# The settings vo_box_motion reads, for all slots, and each also as <name>_slot<N> for one slot.
BOX_MOTION_SETTINGS = frozenset({
    "vo_box_hub_speed",
    "vo_box_hub_accel",
    "vo_box_load_fast_length",
    "vo_box_load_fast_speed",
    "vo_box_load_approach_speed",
    "vo_box_load_accel",
    "vo_box_unload_extruder_length",
    "vo_box_unload_speed",
    "vo_box_unload_accel",
    "vo_box_park_length",
    "vo_box_park_speed",
    "vo_box_park_accel",
    "vo_box_feed_speed",
    "vo_box_feed_accel",
    "vo_box_feed_length",
})
# The Max 4's two-stage speeds, which this release retires, by the single setting each pair is carried over to.
RETIRED_BOX_MOTION_SETTINGS = {
    "vo_box_load_fast_speed": ("vo_box_load_fast_speed_1", "vo_box_load_fast_speed_2"),
    "vo_box_unload_speed": ("vo_box_unload_speed_1", "vo_box_unload_speed_2"),
}
# The values earlier releases saved for each pair on every Max 4. A pair still at them isn't the operator's, so it isn't
# carried over and the Max 4 gets the default every printer has.
RELEASE_BOX_MOTION_STAGES = {
    "vo_box_load_fast_speed": ([120, 100], [85, 65]),
    "vo_box_unload_speed": ([115, 120], [65, 85]),
}
RETIRED_BOX_MOTION_NAME_RE = re.compile(r"(?:vo|tltg)_box_(?:load_fast_speed|unload_speed)_[12](?:_slot\d+)?")
SLOT_SUFFIX_RE = re.compile(r"_slot\d+$")


def _is_box_motion_setting(name: str) -> bool:
    return bool(RETIRED_BOX_MOTION_NAME_RE.fullmatch(name)) or SLOT_SUFFIX_RE.sub("", name) in BOX_MOTION_SETTINGS


def _box_motion_printer(paths: RuntimePaths) -> str:
    """The detected printer's id; the Max 4 when it can't be read. A printer whose package carries a Box line of its
    own, as the Q2's carries 02.03.01.13 with its own QIDI Box modules, is still told otherwise (told_printer), on
    firmware this release doesn't list or without a readable firmware manifest, so its Box keeps QIDI's motion."""
    try:
        manifest = load_manifest(paths.installer_root / "package.yaml")
        try:
            printer = supported_printer(manifest, detect_firmware(paths.firmware_manifest_path))
        except InstallerError:
            printer = None
        if printer is None:
            told = told_printer(paths, manifest)
            if told is not None and _own_box_line(paths, told):
                printer = told
    except Exception:
        return "max4"
    return printer.id if printer is not None and printer.id in BOX_MOTION_PRINTERS else "max4"


def _own_box_line(paths: RuntimePaths, printer) -> bool:
    """Whether `printer`'s target package carries a Box image other than the one the Valve Oil Box build is made from:
    none is pinned for its Box, or the Box manifest lists the package's image as carried."""
    from scripts.build_box_firmware import board_spec, carried_images

    path = board_manifest_path(paths.bundle_root, printer, "box")
    if path is None:
        return True
    spec = board_spec(json.loads((paths.bundle_root / path).read_text(encoding="utf-8")))
    return bool(carried_images(spec, printer.target_firmware.version))


def maybe_initialize_box_motion(
    *,
    paths: RuntimePaths,
    reporter,
    journal=None,
    written: dict[str, str] | None = None,
    urlopen: UrlOpenFn = urllib.request.urlopen,
) -> bool:
    printer = _box_motion_printer(paths)
    names = with_earlier_names(read_live_saved_variable_names(paths, urlopen=urlopen))
    if not any(_is_box_motion_setting(name) for name in names):
        reporter.debug(event="box_motion_defaults.preserved")
        return False
    return _update_box_motion_settings(
        paths=paths, printer=printer, names=names, reporter=reporter, written=written, urlopen=urlopen
    )


def _update_box_motion_settings(*, paths, printer, names, reporter, written, urlopen) -> bool:
    """Move groups left at earlier defaults to what they became, unset the lengths an earlier release saved, and carry
    the retired two-stage speeds over."""
    variables = with_earlier_names(read_live_saved_variables(paths, urlopen=urlopen))
    updated = {
        name: value
        for earlier, current in PREVIOUS_BOX_MOTION_DEFAULTS[printer]
        if all(variables.get(name) == value for name, value in earlier.items())
        for name, value in current.items()
    }
    if BOX_MEASURED not in variables:
        updated.update({name: "None" for name, saved in RELEASE_LENGTHS.get(printer, {}).items()
                        if variables.get(name) in saved})
    carried = _carried_box_motion_settings(variables, names)
    saved = save_live_variables(paths, {**updated, **carried}, reporter=reporter, urlopen=urlopen)
    if written is not None:
        written.update(saved)
    if saved.keys() & carried.keys():
        reporter.line(messages.BOX_MOTION_SETTINGS_CARRIED_OVER)
    if saved.keys() & updated.keys():
        reporter.line(messages.BOX_MOTION_PREVIOUS_DEFAULTS_UPDATED)
    if not saved:
        reporter.debug(event="box_motion_defaults.preserved")
    return bool(saved)


def _carried_box_motion_settings(variables: Mapping[str, str], names) -> dict[str, str]:
    """The single speed each retired pair is carried over to, for all slots and for each slot that has either: the
    fast speed takes the first stage's, and the unload speed the faster stage's, since the slower one only ramped up
    to it. A setting already saved under its new name, as after an earlier carry-over, is the operator's. A pair saved
    only as None, the default, or as values that weren't valid, which also ran QIDI's, carries nothing over, and nor
    does one still at the values a release saved."""
    carried = {}
    for target, stages in RETIRED_BOX_MOTION_SETTINGS.items():
        slots = {name[len(stage):] for name in names for stage in stages
                 if name.startswith(stage) and (name == stage or SLOT_SUFFIX_RE.fullmatch(name[len(stage):]))}
        for slot in sorted(slots):
            if target + slot in names:
                continue
            speeds = [_saved_whole_number(variables.get(stage + slot)) for stage in stages]
            if not slot and speeds in RELEASE_BOX_MOTION_STAGES[target]:
                continue
            speed = speeds[0] if target == "vo_box_load_fast_speed" else max(
                (speed for speed in speeds if speed is not None), default=None)
            if speed is not None:
                carried[target + slot] = str(speed)
    return carried


def _saved_whole_number(value: str | None) -> int | None:
    """A saved setting's whole number, as SAVE_VARIABLE can save it again, or None."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(number) if number.is_integer() and 1 <= number <= 9999 else None


def remove_retired_box_motion_settings(paths: RuntimePaths, *, reporter,
                                       urlopen: UrlOpenFn = urllib.request.urlopen) -> bool:
    """Remove the retired two-stage speeds, and their tltg_ names, from saved_variables.cfg once they are carried over,
    after the run's last save. Klipper has no command that removes a saved variable and keeps them in memory, so the
    file goes without them and Klipper loads it at the restart that ends the run. A save Klipper makes before then
    writes them again, and the next run removes them, without carrying them over again. The file is left as it is while
    it lacks a variable Klipper has, as while Klipper writes it, or while a power cut's lost variables wait to be put
    back, and when anything fails, since the names do no harm."""
    try:
        return _remove_retired_box_motion_settings(paths, reporter=reporter, urlopen=urlopen)
    except (InstallerError, OSError, UnicodeDecodeError, ValueError) as exc:
        reporter.debug(event="box_motion.retired_kept", error=str(exc))
        return False


def _remove_retired_box_motion_settings(paths: RuntimePaths, *, reporter, urlopen: UrlOpenFn) -> bool:
    names = read_live_saved_variable_names(paths, urlopen=urlopen)
    retired = {name for name in names if RETIRED_BOX_MOTION_NAME_RE.fullmatch(name)}
    if not retired or _before_save_path(paths).exists():
        return False
    variables = read_live_saved_variables(paths, urlopen=urlopen)
    if _carried_box_motion_settings(with_earlier_names(variables), with_earlier_names(names)):
        return False
    path = paths.config_root / "saved_variables.cfg"
    text = path.read_text(encoding="utf-8")
    if not names <= _klipper_variables(text).keys():
        return False
    section = klipper_cfg.resolve_unique_section(text, "Variables")
    lines = text.splitlines(keepends=True)
    kept = lines[:section.header_index + 1] + [
        line for line in lines[section.header_index + 1:section.end_index]
        if (parsed := klipper_cfg.parse_option_line(line)) is None or parsed.key not in retired
    ] + lines[section.end_index:]
    atomic_write_text(path, "".join(kept))
    _flush_saved_variables(paths)
    reporter.debug(event="box_motion.retired_removed", names=sorted(retired))
    return True


# vo_box_circulation's setting for the Box fans and the range it takes.
BOX_FAN_VARIABLE = "vo_box_fan_threshold"
BOX_FAN_RANGE = (35, 45)


def maybe_carry_box_fan_temperature(
    *,
    paths: RuntimePaths,
    reporter,
    journal,
    written: dict[str, str] | None = None,
    urlopen: UrlOpenFn = urllib.request.urlopen,
) -> bool:
    """Move a Box fan temperature an operator set in box.cfg to Valve Oil's setting for it, and put box.cfg's back. The
    Box monitor leaves an edited box.cfg alone, so a Q2's never got the section its Box needs to load (issue #1000). A
    setting already saved stays, since the fans already go by it and not by box.cfg."""
    if not box_config.fan_temperatures_edited(paths):
        return False
    found = box_config.edited_fan_temperature(paths)
    saved: dict[str, str] = {}
    if found is not None:
        low, high = BOX_FAN_RANGE
        # The setting is in whole degrees.
        value = str(int(min(max(found, low), high)))
        saved = save_live_variables(
            paths,
            {BOX_FAN_VARIABLE: value},
            missing_only=frozenset({BOX_FAN_VARIABLE}),
            reporter=reporter,
            urlopen=urlopen,
        )
    if written is not None:
        written.update(saved)
    # Only once Klipper has the setting.
    journal.track_file(paths.config_root / "box.cfg")
    journal.note_write()
    box_config.reset_fan_temperatures(paths)
    if not saved:
        reporter.line(messages.BOX_FAN_TEMPERATURE_RESET)
    elif float(saved[BOX_FAN_VARIABLE]) == found:
        reporter.line(messages.BOX_FAN_TEMPERATURE_CARRIED_OVER.format(found=found))
    else:
        reporter.line(messages.BOX_FAN_TEMPERATURE_LIMITED.format(found=found, saved=saved[BOX_FAN_VARIABLE]))
    return True


def maybe_enable_box(
    *,
    paths: RuntimePaths,
    reporter,
    new_install: bool,
    journal=None,
    written: dict[str, str] | None = None,
    urlopen: UrlOpenFn = urllib.request.urlopen,
) -> bool:
    """A new install that finds QIDI Boxes turns Box support on without asking; later runs leave it as the operator
    set it. enable_box is QIDI's per-print "use the Box" flag, which every print start rewrites, so setting it on every
    run would undo an external-spool choice made for prints started from Fluidd or a slicer."""
    if not new_install:
        reporter.debug(event="box_enablement.skipped", reason="existing_install")
        return False
    opportunity = detect_box_enablement_opportunity(paths, urlopen=urlopen)
    if opportunity is None:
        reporter.debug(event="box_enablement.skipped")
        return False
    reporter.debug(
        event="box_enablement.detected",
        box_count=opportunity.box_count,
        enable_box=opportunity.enable_box,
        saved_variables_path=opportunity.saved_variables_path,
    )
    saved = save_live_variables(paths, {"enable_box": "1"}, reporter=reporter, urlopen=urlopen)
    if written is not None:
        written.update(saved)
    reporter.line(messages.ENABLE_QIDI_BOX_ENABLED)
    return True

def maybe_write_required_tool_slot_variables(
    *,
    paths: RuntimePaths,
    reporter,
    journal=None,
    written: dict[str, str] | None = None,
    urlopen: UrlOpenFn = urllib.request.urlopen,
) -> bool:
    opportunity = detect_required_tool_slot_opportunity(paths, urlopen=urlopen)
    if opportunity is None:
        reporter.debug(event="required_tool_slots.skipped")
        return False
    reporter.debug(
        event="required_tool_slots.detected",
        box_count=opportunity.box_count,
        gaps=len(opportunity.gaps),
        saved_variables_path=opportunity.saved_variables_path,
    )
    saved = save_live_variables(
        paths,
        {gap.variable: _quote_saved_string(gap.expected) for gap in opportunity.gaps},
        missing_or_empty=frozenset(gap.variable for gap in opportunity.gaps),
        reporter=reporter,
        urlopen=urlopen,
    )
    if written is not None:
        written.update(saved)
    if not saved:
        reporter.debug(event="required_tool_slots.preserved_after_live_recheck")
        return False
    reporter.line(
        messages.REQUIRED_TOOL_SLOT_MAPPINGS_WRITTEN.format(count=len(saved))
    )
    return True


def maybe_repair_saved_variables(
    *,
    paths: RuntimePaths,
    reporter,
    written: dict[str, str] | None = None,
    urlopen: UrlOpenFn = urllib.request.urlopen,
) -> bool:
    """Repair unattended defaults only after the caller has confirmed idleness."""
    changed = maybe_initialize_filament_retention(
        paths=paths, reporter=reporter, written=written, urlopen=urlopen
    )
    changed = maybe_initialize_box_motion(
        paths=paths, reporter=reporter, written=written, urlopen=urlopen
    ) or changed
    return maybe_write_required_tool_slot_variables(
        paths=paths, reporter=reporter, written=written, urlopen=urlopen
    ) or changed


def maybe_reconcile_tool_slots_after_box_count_change(
    *,
    paths: RuntimePaths,
    reporter,
    urlopen: UrlOpenFn = urllib.request.urlopen,
) -> bool:
    try:
        safety.ensure_printer_idle(paths.moonraker_url, urlopen=urlopen)
        variables = read_live_saved_variables(paths, urlopen=urlopen)
    except ActivePrintError:
        reporter.line(messages.REQUIRED_TOOL_SLOT_RECONCILE_SKIPPED_ACTIVE_PRINT)
        return False
    except (PrinterStateError, SavedVariablePersistenceError):
        reporter.line(messages.REQUIRED_TOOL_SLOT_RECONCILE_SKIPPED_UNKNOWN_STATE)
        return False

    if not _box_stack_available(paths, urlopen=urlopen):
        reporter.debug(event="required_tool_slots.reconcile_skipped", reason="not_configured")
        return False
    box_count = _resolve_live_int(variables, "box_count", default=0)
    gaps = collect_required_tool_slot_gaps_from_variables(variables)
    # A matching count is only an observation, never proof that an older release
    # initialized every required mapping.
    state = _read_runtime_state(paths)
    observed_count = _coerce_optional_int(state.get("last_observed_box_count"))
    if not gaps and observed_count == box_count:
        reporter.debug(event="required_tool_slots.reconcile_observed", box_count=box_count, gaps=0)
        return False
    if gaps:
        saved = save_live_variables(
            paths,
            {gap.variable: _quote_saved_string(gap.expected) for gap in gaps},
            missing_or_empty=frozenset(gap.variable for gap in gaps),
            reporter=reporter,
            urlopen=urlopen,
        )
        if not saved:
            reporter.debug(event="required_tool_slots.reconcile_preserved_after_live_recheck")
            return False
        reporter.line(
            messages.REQUIRED_TOOL_SLOT_RECONCILED.format(box_count=box_count, count=len(saved))
        )
    else:
        reporter.debug(event="required_tool_slots.reconcile_observed", box_count=box_count, gaps=0)
    _write_runtime_state(paths, {**state, "last_observed_box_count": box_count})
    return bool(gaps)


def detect_box_enablement_opportunity(
    paths: RuntimePaths, *, urlopen: UrlOpenFn = urllib.request.urlopen
) -> BoxEnablementOpportunity | None:
    if not _box_stack_available(paths, urlopen=urlopen):
        return None
    variables = read_live_saved_variables(paths, urlopen=urlopen)
    box_count_value = _resolve_live_int(variables, "box_count", default=0)
    enable_box_value = _resolve_live_int(variables, "enable_box", default=0)
    if box_count_value <= 0 or enable_box_value != 0:
        return None
    return BoxEnablementOpportunity(
        saved_variables_path=paths.config_root / "saved_variables.cfg",
        box_count=box_count_value,
        enable_box=enable_box_value,
    )


def detect_required_tool_slot_opportunity(
    paths: RuntimePaths, *, urlopen: UrlOpenFn = urllib.request.urlopen
) -> RequiredToolSlotOpportunity | None:
    if not _box_stack_available(paths, urlopen=urlopen):
        return None
    variables = read_live_saved_variables(paths, urlopen=urlopen)
    box_count = _resolve_live_int(variables, "box_count", default=0)
    gaps = collect_required_tool_slot_gaps_from_variables(variables)
    if not gaps:
        return None
    return RequiredToolSlotOpportunity(
        saved_variables_path=paths.config_root / "saved_variables.cfg",
        box_count=box_count,
        gaps=gaps,
    )


def with_earlier_names(variables):
    """Adds each tltg_ variable under its vo_ name when that isn't saved, as Klipper does when it next starts.

    Saved variables were named tltg_ before 26.11.18.2. The installer saves defaults before Klipper restarts with the
    module that copies them (save_variables_fast), so a setting saved only under its tltg_ name is the operator's.
    """
    earlier = {name: "vo_" + name[len("tltg_"):] for name in variables if name.startswith("tltg_")}
    if isinstance(variables, Mapping):
        return {**{new: variables[old] for old, new in earlier.items()}, **variables}
    return frozenset(variables) | frozenset(earlier.values())


def read_live_saved_variables(
    paths: RuntimePaths, *, urlopen: UrlOpenFn = urllib.request.urlopen
) -> dict[str, str]:
    variables: dict[str, str] = {}
    for name, value in _read_live_saved_variables_raw(paths, urlopen=urlopen).items():
        if isinstance(name, str) and isinstance(value, (str, int, float, bool)):
            variables[name] = str(value)
    return variables


def read_live_saved_variable_names(
    paths: RuntimePaths, *, urlopen: UrlOpenFn = urllib.request.urlopen
) -> frozenset[str]:
    """Return every saved variable name, including those saved as None."""
    return frozenset(
        name for name in _read_live_saved_variables_raw(paths, urlopen=urlopen)
        if isinstance(name, str)
    )


def _read_live_saved_variables_raw(
    paths: RuntimePaths, *, urlopen: UrlOpenFn
) -> Mapping:
    try:
        _, state = read_printer_info(paths.moonraker_url, urlopen=urlopen)
    except ProcessRestartError as exc:
        raise SavedVariablePersistenceError("Klipper saved-variable runtime is unavailable.") from exc
    if state != "ready":
        raise SavedVariablePersistenceError("Klipper saved-variable runtime is not ready.")
    request_url = _moonraker_objects_url(paths.moonraker_url, "save_variables")
    try:
        with urlopen(request_url, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        raw = payload["result"]["status"]["save_variables"]["variables"]
    except (OSError, urllib.error.URLError, KeyError, TypeError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SavedVariablePersistenceError("Could not read Klipper saved variables.") from exc
    if not isinstance(raw, Mapping):
        raise SavedVariablePersistenceError("Moonraker returned invalid saved variables.")
    return raw


def save_live_variables(
    paths: RuntimePaths,
    values: Mapping[str, str],
    *,
    missing_only: frozenset[str] = frozenset(),
    missing_or_empty: frozenset[str] = frozenset(),
    reporter=None,
    urlopen: UrlOpenFn = urllib.request.urlopen,
) -> dict[str, str]:
    if not values:
        return {}
    if missing_only & missing_or_empty or not (missing_only | missing_or_empty) <= values.keys():
        raise ValueError("Saved-variable eligibility is invalid.")
    _validate_saved_values(values)
    # Read immediately before writing so values are sourced from Klipper memory,
    # not a potentially stale saved_variables.cfg snapshot.
    live = read_live_saved_variables(paths, urlopen=urlopen)
    pending = {}
    for name, value in values.items():
        current = live.get(name)
        if name in missing_only:
            if current is not None:
                continue
        elif name in missing_or_empty:
            if _normalize_saved_string(current or ""):
                continue
        elif _normalize_saved_string(current or "") == _normalize_saved_string(value):
            continue
        pending[name] = value
    if not pending:
        return pending
    # Klipper's SAVE_VARIABLE writes saved_variables.cfg in place without fsync, so a power cut before the flush below
    # can leave it empty. The file as it was, with what this run saves, is kept on storage until then.
    _keep_before_save(paths, pending, urlopen=urlopen)
    for name, value in pending.items():
        if not _post_save_variable(paths, name, value, urlopen=urlopen):
            _wait_for_queued_save(paths, name, value, reporter=reporter, urlopen=urlopen)
    _verify_saved_values(paths, pending, urlopen=urlopen)
    if _flush_saved_variables(paths):
        atomic_delete(_before_save_path(paths))
    return pending


def _flush_saved_variables(paths: RuntimePaths) -> bool:
    """Klipper writes saved_variables.cfg without fsync. Flush it and its folder so a power cut later in the run
    keeps what was just saved, and doesn't leave the file empty. Returns whether both were flushed."""
    path = paths.config_root / "saved_variables.cfg"
    for target in (path, path.parent):
        try:
            fsync_path(target)
        except OSError:
            # Klipper has the values; the copy kept before the save stays for the next run.
            return False
    return True


def _before_save_path(paths: RuntimePaths) -> Path:
    return paths.printer_data_root / SAVED_VARIABLES_BEFORE_SAVE


def _keep_before_save(paths: RuntimePaths, values: Mapping[str, str], *, urlopen: UrlOpenFn) -> None:
    """Write saved_variables.cfg as it is now, and the values about to be saved, flushed, beside the config folder. A
    copy an earlier run left is put back first (recover_saved_variables), so the copy never holds a file that already
    lost variables."""
    path = _before_save_path(paths)
    if path.exists():
        recover_saved_variables(paths, urlopen=urlopen)
        if path.exists():
            raise SavedVariablePersistenceError("Saved variables an earlier run lost could not be put back yet.")
    try:
        text = (paths.config_root / "saved_variables.cfg").read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    except (OSError, UnicodeDecodeError) as exc:
        raise SavedVariablePersistenceError("Could not read saved_variables.cfg before saving.") from exc
    atomic_write_text(path, json.dumps({"schema_version": 1, "file": text, "values": dict(values)}, sort_keys=True)
                      + "\n", mode=0o600, force_mode=True)


def recover_saved_variables(paths: RuntimePaths, *, reporter=None,
                            urlopen: UrlOpenFn = urllib.request.urlopen) -> None:
    """Put back the saved variables a power cut took from saved_variables.cfg while Klipper's SAVE_VARIABLE wrote it.

    The copy kept before the save (SAVED_VARIABLES_BEFORE_SAVE) holds the file as it was and the values the run saved.
    When the file lacks any of their variables, it is written again, flushed, with every variable either holds and the
    file's own values where both have one, and Klipper, which read the file without them when it started, restarts to
    load it. The copy goes once Klipper has them all, or once the file already has them. While a print runs, or Klipper
    can't say what it has, Klipper isn't restarted and the copy stays for the next run."""
    path = _before_save_path(paths)
    if not path.exists():
        return
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        original, values = record["file"], record["values"]
        if record.get("schema_version") != 1 or not isinstance(original, str) or not isinstance(values, dict):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError, UnicodeDecodeError):
        # Written whole or not at all, so an unreadable copy isn't Valve Oil's to act on.
        atomic_delete(path)
        return
    target = paths.config_root / "saved_variables.cfg"
    try:
        current_text = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        current_text = ""
    except (OSError, UnicodeDecodeError):
        current_text = ""
    current = _klipper_variables(current_text)
    wanted = {**_klipper_variables(original), **{str(name): _klipper_value(str(value))
                                                 for name, value in values.items()}, **current}
    if wanted.keys() <= current.keys():
        atomic_delete(path)
        return
    atomic_write_text(target, _klipper_variables_text(wanted))
    if reporter is not None:
        reporter.line(messages.SAVED_VARIABLES_PUT_BACK)
    try:
        _, state = read_printer_info(paths.moonraker_url, urlopen=urlopen)
    except ProcessRestartError:
        return
    if state != "ready":
        # A Klipper that isn't running reads the file as it starts.
        return
    try:
        safety.ensure_printer_idle(paths.moonraker_url, urlopen=urlopen)
        restart_klipper_service(paths, urlopen=urlopen)
        live = read_live_saved_variable_names(paths, urlopen=urlopen)
    except (ActivePrintError, PrinterStateError, ProcessRestartError, SavedVariablePersistenceError):
        return
    if wanted.keys() <= live:
        atomic_delete(path)


def _klipper_variables(text: str) -> dict[str, str]:
    """saved_variables.cfg's variables as Klipper reads them, each with its text; none when it doesn't parse."""
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(text)
    except configparser.Error:
        return {}
    return dict(parser.items("Variables")) if parser.has_section("Variables") else {}


def _klipper_value(value: str) -> str:
    """A SAVE_VARIABLE value as Klipper writes it to the file."""
    try:
        return repr(ast.literal_eval(value))
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
        return value


def _klipper_variables_text(variables: Mapping[str, str]) -> str:
    """saved_variables.cfg as Klipper's SAVE_VARIABLE writes it."""
    parser = configparser.ConfigParser(interpolation=None)
    parser.add_section("Variables")
    for name, value in sorted(variables.items()):
        parser.set("Variables", name, value)
    out = io.StringIO()
    parser.write(out)
    return out.getvalue()


def _post_save_variable(paths: RuntimePaths, name: str, value: str, *, urlopen: UrlOpenFn) -> bool:
    """Send SAVE_VARIABLE; False when Moonraker took it but Klipper hasn't run it yet."""
    request = urllib.request.Request(
        _moonraker_gcode_url(paths.moonraker_url),
        # Preserve the Python literal through Klipper's shell-style argument parser.
        data=json.dumps({"script": f"SAVE_VARIABLE VARIABLE={name} VALUE={shlex.quote(value)}"}).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=SAVE_VARIABLE_REPLY_SECONDS) as response:
            response.read()
    except socket.timeout:
        # Sent, with no reply yet. A connection that timed out is a URLError, below.
        return False
    except (OSError, urllib.error.URLError, ValueError) as exc:
        raise SavedVariablePersistenceError(f"Could not save Klipper variable {name}.") from exc
    return True


def _wait_for_queued_save(paths: RuntimePaths, name: str, value: str, *, reporter, urlopen: UrlOpenFn) -> None:
    """Wait for Klipper to run a queued SAVE_VARIABLE, without sending it again."""
    if reporter is not None:
        reporter.debug(event="saved_variable.queued", name=name)
        reporter.line(messages.SAVED_VARIABLE_WAITING_FOR_KLIPPER)
    deadline = time.monotonic() + QUEUED_SAVE_SECONDS
    while True:
        live = read_live_saved_variables(paths, urlopen=urlopen)
        if _holds_saved_value(live, name, value):
            return
        if time.monotonic() >= deadline:
            raise SavedVariablePersistenceError(
                f"Klipper was still busy after {QUEUED_SAVE_SECONDS // 60} minutes and did not save {name}."
            )
        time.sleep(QUEUED_SAVE_POLL_SECONDS)


def _verify_saved_values(paths: RuntimePaths, values: Mapping[str, str], *, urlopen: UrlOpenFn) -> None:
    _check_saved_values(read_live_saved_variables(paths, urlopen=urlopen), values)


def _holds_saved_value(live: Mapping[str, str], name: str, value: str) -> bool:
    """Whether LIVE, from read_live_saved_variables, has VALUE for NAME. It leaves out variables saved as None."""
    if value == "None":
        return name not in live
    return _normalize_saved_string(live.get(name, "")) == _normalize_saved_string(value)


def _check_saved_values(live: Mapping[str, str], values: Mapping[str, str]) -> None:
    if any(not _holds_saved_value(live, name, value) for name, value in values.items()):
        raise SavedVariablePersistenceError("Klipper did not retain saved-variable updates.")
    # `SAVE_VARIABLE` is Klipper's persistence operation. A subsequent live
    # query confirms the command completed; a verified replacement process
    # confirms the same values survive the source-patch restart path.


def _validate_saved_values(values: Mapping[str, str]) -> None:
    for name, value in values.items():
        if not SAVED_VARIABLE_NAME_RE.fullmatch(name):
            raise SavedVariablePersistenceError("Saved-variable name is invalid.")
        if not isinstance(value, str) or not value or len(value) > MAX_SAVED_VARIABLE_VALUE_LENGTH:
            raise SavedVariablePersistenceError("Saved-variable value is invalid.")
        # 0/1 flags, quoted slot names, whole-number Box motion settings, and None to unset a length an
        # earlier release saved.
        if (
            value not in {"0", "1"}
            and not (value == "None" and any(name in lengths for lengths in RELEASE_LENGTHS.values()))
            and not re.fullmatch(r"'(?:slot(?:[0-9]|1[0-5]))'", value)
            and not re.fullmatch(r"[1-9][0-9]{0,3}", value)
        ):
            raise SavedVariablePersistenceError("Saved-variable value is not authorized.")


def _moonraker_objects_url(moonraker_url: str, object_name: str) -> str:
    parts = urllib.parse.urlsplit(moonraker_url)
    prefix = parts.path.removesuffix("/printer/objects/query")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, f"{prefix}/printer/objects/query", object_name, ""))


def _moonraker_gcode_url(moonraker_url: str) -> str:
    parts = urllib.parse.urlsplit(moonraker_url)
    prefix = parts.path.removesuffix("/printer/objects/query")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, f"{prefix}/printer/gcode/script", "", ""))


def collect_required_tool_slot_gaps_from_variables(
    variables: Mapping[str, str],
) -> tuple[RequiredToolSlotGap, ...]:
    box_count = _resolve_live_int(variables, "box_count", default=0)
    gaps = []
    for tool in range(_required_tool_count(box_count)):
        variable = f"value_t{tool}"
        current = _normalize_saved_string(variables.get(variable, ""))
        if not current:
            gaps.append(RequiredToolSlotGap(tool, variable, "<missing>" if variable not in variables else "<empty>", f"slot{tool}"))
    return tuple(gaps)


# Text helpers remain for offline configuration analysis and legacy tests; live
# installer paths intentionally use the Moonraker helpers above.
def collect_required_tool_slot_gaps(text: str) -> tuple[RequiredToolSlotGap, ...]:
    variables = _variables_from_text(text)
    return collect_required_tool_slot_gaps_from_variables(variables)


def _variables_from_text(text: str) -> dict[str, str]:
    section = klipper_cfg.resolve_unique_section(text, "Variables")
    values = {}
    for line in text.splitlines(keepends=True)[section.header_index + 1 : section.end_index]:
        parsed = klipper_cfg.parse_option_line(line)
        if parsed is not None:
            values[parsed.key] = parsed.value
    return values


def _required_tool_count(box_count: int) -> int:
    return max(0, min(16, box_count * 4))


def _box_extras_configured(path: Path) -> bool:
    try:
        return klipper_cfg.has_section(klipper_cfg.read_text(path), "box_extras")
    except OSError:
        return False


def _box_stack_available(paths: RuntimePaths, *, urlopen: UrlOpenFn) -> bool:
    # Legacy USB Boxes are configured in box.cfg. The flow controller that
    # registers T_MANAGER always loads its Box objects, so only a live Box count
    # proves an attached Box there; this also covers RS-485 Boxes without box.cfg.
    if _box_extras_configured(paths.config_root / "box.cfg"):
        return True
    request_url = _moonraker_objects_url(
        paths.moonraker_url, "gcode=commands&multi_color_controller=box_count&box485=box_count"
    )
    try:
        with urlopen(request_url, timeout=10) as response:
            status = json.loads(response.read().decode("utf-8"))["result"]["status"]
        if "T_MANAGER" not in status["gcode"]["commands"]:
            return False
        counts = (
            status.get(name, {}).get("box_count", 0) for name in ("multi_color_controller", "box485")
        )
        return any((_coerce_optional_int(count) or 0) > 0 for count in counts)
    except (OSError, urllib.error.URLError, KeyError, TypeError, ValueError, AttributeError, UnicodeDecodeError, json.JSONDecodeError):
        return False


def _read_runtime_state(paths: RuntimePaths) -> dict[str, object]:
    path = paths.printer_data_root / RUNTIME_STATE_FILE
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _write_runtime_state(paths: RuntimePaths, state: dict[str, object]) -> None:
    from .fs_atomic import atomic_write_text

    path = paths.printer_data_root / RUNTIME_STATE_FILE
    atomic_write_text(path, json.dumps(state, sort_keys=True, indent=2) + "\n", mode=0o644)


def _resolve_live_int(variables: Mapping[str, str], name: str, *, default: int) -> int:
    if name not in variables:
        return default
    return _coerce_saved_int(variables[name])


def _coerce_optional_int(value: object) -> int | None:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return None
    return None


def _coerce_saved_int(value: str) -> int:
    normalized = _normalize_saved_string(value).lower()
    if normalized == "true":
        return 1
    if normalized in {"false", "none", ""}:
        return 0
    return int(normalized)


def _normalize_saved_string(value: str) -> str:
    return value.strip().strip("'\"")


def _quote_saved_string(value: str) -> str:
    return f"'{value}'"
