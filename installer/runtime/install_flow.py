"""Every question first, one summary, then a run that needs no input.

An install has two steps that every front end drives:

- plan_install looks at the printer and returns an Overview: what it found (printer, QIDI firmware, the installed
  Valve Oil, Boxes, boards that get firmware) and the questions that apply. It changes nothing.
- the run (runner.run_install, then the board firmware) takes the Answers and asks nothing: Box support, tool-slot
  mappings, restarting Klipper, and the reboot after host tuning are not questions.

The terminal installer (ask_in_terminal) and the touchscreen (usb_install.py) both collect the answers and show the
summary before the run starts. A QIDI firmware update that the run starts installs Valve Oil in a process of its own;
the answers wait for it in a file (save_pending_answers) that the install it runs reads and removes.
"""
from __future__ import annotations

import json
import subprocess
import urllib.request
from dataclasses import dataclass, field

from . import messages, progress, touchscreen
from .auto_update import auto_update_enrolled
from .board_images import managed_boards
from .errors import InstallerError, OperationCancelled
from .fs_atomic import atomic_delete, atomic_write_text
from .interaction import prompt_yes

AUTO_UPDATES = "auto_updates"
PENDING_ANSWERS = ".vo_install_answers.json"  # in printer_data, for the install a firmware update runs

# The two kinds of run a front end offers on a printer: install or update with the settings it has, or change them.
INSTALL = "install"
CHANGE_SETTINGS = "change_settings"


@dataclass(frozen=True)
class Question:
    id: str
    title: str  # the touchscreen's heading and the terminal's question
    text: str  # what it means
    yes: str  # the answer that turns the feature on
    no: str
    instruction: str  # how to answer in the terminal


QUESTIONS = {
    AUTO_UPDATES: Question(
        AUTO_UPDATES,
        "Keep Valve Oil updated?",
        "The printer checks for a new release every 6 hours and installs it by itself. It never updates during a "
        "print, while a print is paused, or while a heater is on. You can turn this off later.",
        "Yes, update automatically",
        "No, I'll update by hand",
        messages.AUTO_UPDATE_PROMPT_INSTRUCTION,
    ),
}


@dataclass(frozen=True)
class Overview:
    """What an install found before it changes anything, and what it asks."""

    printer_id: str
    printer_name: str
    firmware: str  # the installed QIDI firmware
    target_firmware: str  # the QIDI firmware this release brings the printer to, as QIDI numbers it
    firmware_update: bool  # QIDI's firmware update runs first
    package_version: str
    installed_version: str | None  # the Valve Oil installed now, None for a new install
    new_install: bool
    auto_updates_on: bool
    ai_detection_on: bool  # QIDI's AI detection service runs now; the install turns it off
    box_count: int | None  # QIDI Boxes in the saved variables; None when Klipper couldn't say
    box_support_on: bool | None
    legacy_manual_install: bool  # hand-copied configs that the install resets to QIDI's first
    boards: tuple[str, ...] = ()  # boards that get firmware: "Toolhead", "mainboard", "Box 1", ...
    questions: tuple[Question, ...] = ()
    box_firmware_managed: bool = True  # this release brings the printer's USB Boxes to its Box firmware (board_images)
    community_supported: bool = False  # releases may ship untested on this printer (PrinterSpec.support)
    replaces_qidi_app: bool = False  # an earlier release kept QIDI's app on the touchscreen (touchscreen.retire_choice)
    unused_boxes: tuple[str, ...] = ()  # Boxes a new install goes on without, since this release doesn't support them
    qidi_firmware: str = ""  # `firmware` as QIDI numbers it, for a firmware update's wording

    @property
    def update_from(self) -> str:
        return self.qidi_firmware or self.firmware

    @property
    def turns_box_support_on(self) -> bool:
        return self.new_install and bool(self.box_count) and self.box_support_on is False


@dataclass(frozen=True)
class Answers:
    auto_updates: bool | None = None  # None leaves automatic updates as they are
    asked: tuple[str, ...] = field(default=())

    def to_json(self) -> dict:
        return {"auto_updates": self.auto_updates}

    @classmethod
    def from_json(cls, data) -> "Answers":
        if not isinstance(data, dict):
            return cls()
        value = data.get("auto_updates")
        return cls(auto_updates=value if isinstance(value, bool) else None)


def plan_install(paths, manifest, *, environ, admission=None, kind: str = INSTALL, run=subprocess.run,
                 urlopen=urllib.request.urlopen) -> Overview:
    """Look at the printer and return what the install found and asks. Changes nothing.

    kind CHANGE_SETTINGS asks about automatic updates whatever they are now; an install asks only while they are off.
    """
    from .board_firmware import NEEDS_IMAGE, existing_installation
    from .firmware import detect_supported_firmware
    from .legacy_manual_install import detect_legacy_manual_install
    from .state_file import load_installed_state, state_present
    from .system_optimizations import ai_detection_running

    printer, firmware = detect_supported_firmware(paths.firmware_manifest_path, manifest)
    target = printer.target_firmware
    installed_version = None
    state_path = paths.printer_data_root / manifest.state_file
    if state_present(state_path):
        try:
            installed_version = load_installed_state(state_path).package_version
        except Exception:  # the run's own checks say what is wrong with it
            installed_version = None
    new_install = not existing_installation(paths, manifest)
    enrolled = auto_update_enrolled(paths)
    ai_on = ai_detection_running(manifest, paths=paths, environ=environ, run=run)
    box_count, box_on = _box_state(paths, urlopen=urlopen)
    boards = ()
    if admission is not None:
        boards = tuple(_board_name(status) for status in admission.boards if status.state == NEEDS_IMAGE
                       and (admission.delivery_admitted or status.kind == "box"))
    questions = []
    if kind == CHANGE_SETTINGS or not enrolled:
        questions.append(QUESTIONS[AUTO_UPDATES])
    return Overview(
        printer_id=printer.id,
        printer_name=printer.display_name,
        firmware=firmware,
        qidi_firmware=printer.soc_version(firmware),
        target_firmware=target.soc_version,
        firmware_update=target.can_update_from(firmware),
        package_version=manifest.package.version,
        installed_version=installed_version,
        new_install=new_install,
        auto_updates_on=enrolled,
        ai_detection_on=ai_on,
        box_count=box_count,
        box_support_on=box_on,
        legacy_manual_install=detect_legacy_manual_install(paths=paths, manifest=manifest) is not None,
        boards=boards,
        questions=tuple(questions),
        box_firmware_managed="box" in managed_boards(paths.bundle_root, printer),
        community_supported=printer.community_supported,
        replaces_qidi_app=touchscreen.qidi_app_recorded(paths.printer_data_root),
        unused_boxes=unsupported_boxes(admission) if admission is not None and admission.new_install else (),
    )


def unsupported_boxes(admission) -> tuple[str, ...]:
    return tuple(status.label for status in admission.unadmitted if status.kind == "box")


def _listed(boxes, joined: str = "and") -> str:
    return f" {joined} ".join(filter(None, (", ".join(boxes[:-1]), boxes[-1])))


def without_boxes_text(admission) -> tuple[str, list[str]]:
    """What a new install asks before it goes on without the Boxes this release doesn't support: a heading, and what
    it means. The touchscreen and the terminal say the same."""
    boxes = unsupported_boxes(admission)
    names = _listed(boxes)
    others = sum(status.kind == "box" for status in admission.boards) > len(boxes)
    several = len(boxes) > 1
    return (f"{names} {'aren' if several else 'isn'}'t supported yet",
            [f"Valve Oil can't use {names} until a release supports {'them' if several else 'it'}. Until then, the "
             f"printer prints from {'your other Boxes or ' if others else ''}the external spool.",
             f"If filament from {_listed(boxes, 'or')} is in the toolhead, unload it before you install."])


def confirm_without_boxes(admission, *, reporter, input_stream) -> bool:
    """Ask in the terminal whether to install without the Boxes this release doesn't support."""
    _, text = without_boxes_text(admission)
    for paragraph in text:
        reporter.line(paragraph)
    return prompt_yes(reporter=reporter, input_stream=input_stream,
                      question=messages.WITHOUT_BOXES_PROMPT.format(boxes=_listed(unsupported_boxes(admission))),
                      instruction=messages.WITHOUT_BOXES_PROMPT_INSTRUCTION)


def without_rs485_box_text() -> tuple[str, list[str]]:
    """What a new install asks on a printer with QIDI's RS-485 Box: a heading, and what it means."""
    return ("The RS-485 Box isn't supported",
            ["Valve Oil can't use a QIDI Box that connects through an RS-485 adapter. The printer prints from the "
             "external spool, or from a USB Box if you have one.",
             "If filament from the RS-485 Box is in the toolhead, unload it before you install."])


def confirm_without_rs485_box(*, reporter, input_stream) -> bool:
    """Ask in the terminal whether to install without the RS-485 Box."""
    _, text = without_rs485_box_text()
    for paragraph in text:
        reporter.line(paragraph)
    return prompt_yes(reporter=reporter, input_stream=input_stream,
                      question=messages.WITHOUT_BOXES_PROMPT.format(boxes="the RS-485 Box"),
                      instruction=messages.WITHOUT_BOXES_PROMPT_INSTRUCTION)


def refuse_rs485_box_on_new_install(paths, manifest, *, reporter, confirm, urlopen=urllib.request.urlopen) -> None:
    """Before a new install reads a board or changes anything: on a printer with an RS-485 Box, `confirm()` asks
    whether to install without it. Without `confirm`, the install can't ask, and stops. An update goes ahead, and the
    printer warning says the Box isn't used."""
    from .board_firmware import existing_installation
    from .box_enablement import rs485_box_connected

    if existing_installation(paths, manifest) or not rs485_box_connected(paths, urlopen=urlopen):
        return
    installs = confirm is not None and confirm()
    reporter.debug(event="install.without_rs485_box", installs=installs)
    if not installs:
        raise InstallerError(messages.RS485_BOX_NOT_INSTALLED)


def _box_state(paths, *, urlopen) -> tuple[int | None, bool | None]:
    from .box_enablement import SavedVariablePersistenceError, read_live_saved_variables

    try:
        variables = read_live_saved_variables(paths, urlopen=urlopen)
    except (SavedVariablePersistenceError, OSError):
        return None, None
    try:
        count = int(str(variables.get("box_count", "0")).strip() or 0)
    except ValueError:
        count = 0
    try:
        enabled = int(str(variables.get("enable_box", "0")).strip() or 0) != 0
    except ValueError:
        enabled = False
    return count, enabled


def _board_name(status) -> str:
    return {"thr": "Toolhead", "mcu": "mainboard"}.get(status.board) or status.label


def summary_rows(overview: Overview, answers: Answers) -> list[tuple[str, str]]:
    """The summary's rows: every answer and what the run will do, in the touchscreen's words."""
    rows = [("Valve Oil", f"{overview.package_version} on {overview.printer_name}")]
    if overview.firmware_update:
        rows.append(("QIDI firmware", f"{overview.update_from} updated to {overview.target_firmware} first"))
    rows.append(("Automatic updates", "On" if _auto_updates_after(overview, answers) else "Off"))
    if overview.ai_detection_on:
        rows.append(("QIDI AI detection", "Turned off"))
    if overview.replaces_qidi_app:
        rows.append(("Touchscreen", "VO screen, in place of QIDI's app"))
    if overview.box_count:
        support = ("Box support turned on" if overview.turns_box_support_on else
                   "Box support on" if overview.box_support_on else "Box support off")
        rows.append(("QIDI Box", f"{overview.box_count} found, {support}"))
    if overview.unused_boxes:
        rows.append(("Not supported yet", ", ".join(overview.unused_boxes) + ", not used until a release supports it"))
    if overview.boards:
        rows.append(("Board firmware", ", ".join(overview.boards)))
    if overview.legacy_manual_install:
        rows.append(("Hand-copied configs", "Backed up, then reset to QIDI's before the install"))
    return rows


def _auto_updates_after(overview: Overview, answers: Answers) -> bool:
    return overview.auto_updates_on if answers.auto_updates is None else answers.auto_updates


def ask_in_terminal(overview: Overview, *, reporter, input_stream) -> Answers:
    """Ask the questions, show the summary, and return the answers once the operator confirms it.

    Quitting at the summary raises OperationCancelled before anything has changed."""
    if overview.community_supported:
        reporter.line(messages.COMMUNITY_PRINTER_NOTICE.format(printer=overview.printer_name))
        reporter.line("")
    values: dict[str, bool] = {}
    for question in overview.questions:
        values[question.id] = prompt_yes(reporter=reporter, input_stream=input_stream, question=question.title,
                                         instruction=question.instruction)
        reporter.debug(event="install.answer", question=question.id, answer=values[question.id])
    answers = Answers(auto_updates=values.get(AUTO_UPDATES), asked=tuple(values))
    reporter.line("")
    reporter.line(messages.INSTALL_SUMMARY_HEADER)
    for label, value in summary_rows(overview, answers):
        reporter.line(f"  {label}: {value}")
    if overview.community_supported:
        reporter.line(f"  Printer support: {messages.COMMUNITY_PRINTER_SUMMARY}")
    if not prompt_yes(reporter=reporter, input_stream=input_stream, question=messages.INSTALL_SUMMARY_PROMPT,
                      instruction=messages.INSTALL_SUMMARY_PROMPT_INSTRUCTION):
        reporter.debug(event="install.summary.declined")
        reporter.line(messages.INSTALL_SUMMARY_DECLINED)
        raise OperationCancelled(messages.INSTALL_SUMMARY_DECLINED)
    reporter.debug(event="install.summary.confirmed")
    return answers


def install_steps(overview: Overview | None) -> list[str]:
    """The steps an install expects, in the order it runs them, for its progress (progress.py)."""
    steps = [progress.CHECK]
    if overview is not None and overview.firmware_update:
        steps.append(progress.QIDI_FIRMWARE.format(target=overview.target_firmware))
    steps += [progress.BACKUP, progress.CONFIGURATION, progress.SYSTEM_CHANGES, progress.RESTART_KLIPPER]
    boards = overview.boards if overview is not None else ()
    if any(board in ("Toolhead", "mainboard") for board in boards):
        steps.append(progress.BOARDS)
    boxes = [int(board.split()[-1]) for board in boards if board.startswith("Box ")]
    if boxes:
        steps.append(progress.box_firmware(boxes))
    steps.append(progress.FINISH)
    return steps


def save_pending_answers(paths, answers: Answers) -> None:
    """Keep the answers for the install a QIDI firmware update runs in a process of its own."""
    atomic_write_text(paths.printer_data_root / PENDING_ANSWERS, json.dumps(answers.to_json()) + "\n", mode=0o600)


def load_pending_answers(paths) -> Answers:
    path = paths.printer_data_root / PENDING_ANSWERS
    try:
        return Answers.from_json(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return Answers()


def clear_pending_answers(paths) -> None:
    path = paths.printer_data_root / PENDING_ANSWERS
    if path.exists() or path.is_symlink():
        atomic_delete(path)
