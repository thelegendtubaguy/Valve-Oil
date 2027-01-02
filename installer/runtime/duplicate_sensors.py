"""Removing the operator's [temperature_sensor] sections that read a board's own chip where Valve Oil's do too.

Klipper doesn't start with two sensors on one chip, whatever their names: "pin ADC_TEMPERATURE used multiple times in
config". A sensor for the toolhead board's chip is a common addition, and a new install over one left Klipper unable
to start (issue #1106). The install takes the operator's section out before Klipper restarts, and its config backup
holds it. A section with the name of Valve Oil's sensor stays: Klipper reads the two as one, which is how a chip that
reads wrong gets its correction (issue #1023).
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from . import klipper_cfg, messages
from .config_transaction import FileChangePlan
from .errors import InstallerError
from .models import RemovedSensor
from .shaketune_takeover import without_section

KIND = "temperature_sensor"
CHIP_PIN = "ADC_TEMPERATURE"
# vo_box_mcu_temperature adds a sensor for the chip of every Box Klipper has.
BOX_CHIP = re.compile(r"mcu_box(\d+)")


def _sensors(texts) -> dict[str, dict[str, str]]:
    """Each [temperature_sensor] section's options, with sections of one name merged as Klipper merges them."""
    sensors: dict[str, dict[str, str]] = {}
    for text in texts:
        lines = text.splitlines(keepends=True)
        for span in klipper_cfg._section_spans(lines):
            if span.name.split()[:1] != [KIND]:
                continue
            options = sensors.setdefault(span.name, {})
            for line in lines[span.option_start:span.option_end]:
                option = klipper_cfg.parse_option_line(line)
                if option is not None:
                    options[option.key.lower()] = option.value
    return sensors


def _chip(options: dict[str, str]) -> str | None:
    """The board whose own chip a sensor reads, by its name in the config, or None for any other sensor."""
    if options.get("sensor_type") == "temperature_mcu":
        return options.get("sensor_mcu", "mcu")
    board, _, pin = options.get("sensor_pin", "").lstrip("^~! ").rpartition(":")
    return (board.strip() or "mcu") if pin.strip() == CHIP_PIN else None


def plan(file_plan: FileChangePlan, *, printer_data_root: Path, managed_tree: Path, sources) -> tuple[RemovedSensor, ...]:
    """Plan the operator's clashing sections out of the config files Klipper reads. `sources`: the files the install
    puts in `managed_tree`. Raises, before anything changes, for a section in a file the install can't edit."""
    ours = _sensors(klipper_cfg.read_text(path) for path in sources if path.suffix == ".cfg")
    chips = {chip: name for name, options in ours.items() if (chip := _chip(options)) is not None}
    texts: dict[Path, str] = {}
    for path in klipper_cfg.config_files(printer_data_root / "config/printer.cfg"):
        if managed_tree in path.parents:
            continue
        try:
            texts[path] = file_plan.text(path)
        except UnicodeDecodeError:
            continue
    removed = []
    for section, options in _sensors(texts.values()).items():
        chip = _chip(options)
        box = BOX_CHIP.fullmatch(chip or "")
        kept = f"{KIND} Box{box[1]}_MCU" if box else chips.get(chip)
        if kept is None or section in ours or section == kept:
            continue
        for path in texts:
            text = file_plan.text(path)
            if not klipper_cfg.has_section(text, section):
                continue
            file = os.path.relpath(path, printer_data_root)
            if file.startswith("..") or os.path.realpath(path) != os.path.join(os.path.realpath(printer_data_root), file):
                raise InstallerError(messages.DUPLICATE_SENSOR_IN_LINKED_FILE.format(
                    section=section, file=path, kept=kept.split()[1]))
            file_plan.replace_text(path, without_section(text, section))
            removed.append(RemovedSensor(file=file, section=section, kept=kept.split()[1]))
    return tuple(removed)
