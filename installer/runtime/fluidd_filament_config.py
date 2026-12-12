"""Expose the QIDI touchscreen filament database in Fluidd's config file browser."""
from __future__ import annotations

import os
from pathlib import Path

OPERATION = "fluidd_filament_config_link"

CURRENT = "current"
ABSENT = "absent"
CONFLICT = "conflict"
TARGET_MISSING = "target_missing"


def link_state(link: Path, *, target: str, target_present: bool) -> str:
    """Classify the config entry; anything other than our own link is operator-owned."""
    if link.is_symlink():
        return CURRENT if os.readlink(link) == target else CONFLICT
    if link.exists():
        return CONFLICT
    return ABSENT if target_present else TARGET_MISSING


def create_link(link: Path, *, target: str) -> None:
    os.symlink(target, link)


def duplicate_links(link: Path, *, target: str, mapped_target: Path) -> list[dict[str, str]]:
    """Other links beside the installer's that lead to QIDI's filament folder, as {"name", "target"}. Moonraker
    watches a folder once, so a second link to it in the config root raises its "roots overlap" notice."""
    found = []
    for entry in sorted(link.parent.iterdir()):
        if entry.name == link.name or not entry.is_symlink():
            continue
        text = os.readlink(entry)
        if os.path.normpath(text) == os.path.normpath(target) or _same_folder(entry, mapped_target):
            found.append({"name": entry.name, "target": text})
    return found


def _same_folder(entry: Path, folder: Path) -> bool:
    try:
        return folder.is_dir() and entry.resolve() == folder.resolve()
    except (OSError, RuntimeError):  # a link loop
        return False


def remove_duplicate(entry: Path, *, target: str) -> None:
    if not entry.is_symlink() or os.readlink(entry) != target:
        raise FileExistsError(f"{entry} changed before it was removed.")
    entry.unlink()


def restore_duplicate(entry: Path, *, target: str) -> None:
    """Put an operator's link back, unless something else took its name since."""
    if not entry.is_symlink() and not entry.exists():
        os.symlink(target, entry)


def remove_link(link: Path, *, target: str) -> bool:
    """Remove only the installer's link; report whether the entry is now absent."""
    if link.is_symlink() and os.readlink(link) == target:
        link.unlink()
        return True
    return not link.exists() and not link.is_symlink()
