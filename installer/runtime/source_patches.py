from __future__ import annotations

import hashlib
import stat
from functools import lru_cache
from pathlib import Path, PurePosixPath

from .fs_atomic import atomic_write_bytes
from .models import (
    ExtraModuleSpec,
    InstalledState,
    RuntimePaths,
    SourcePatchState,
    UpgradeSources,
)
from .path_safety import ensure_external_path_has_no_symlink_components


EXTRA_MODULE_MODE = 0o644
# QIDI's own copies of the sources earlier releases patched, named <stem>-<sha256><suffix>, under the installer root.
STOCK_SOURCE_DIR = "klipper/qidi/stock"


class SourcePatchError(ValueError):
    pass


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


# Payloads are fixed bundle files, so each distinct one needs only one syntax check.
@lru_cache(maxsize=64)
def _check_python_syntax(payload: bytes, filename: str) -> None:
    compile(payload, filename, "exec")


def destination_path(paths: RuntimePaths, destination: str) -> Path:
    return paths.managed_klipper_root / PurePosixPath(destination)


def validate_source_state(
    state: InstalledState,
    *,
    upgrade_sources: UpgradeSources,
    expected_firmware: str | None,
) -> None:
    if expected_firmware is None or state.runtime_firmware != expected_firmware:
        raise SourcePatchError(
            "Source ledger firmware does not match the current printer firmware."
        )
    stored_entries = {
        (
            entry.id,
            entry.destination,
            entry.firmware,
            entry.original_sha256,
            entry.desired_sha256,
        )
        for entry in upgrade_sources.source_patches
    }
    seen_destinations: set[str] = set()
    for entry in state.source_patches:
        key = (
            entry.id,
            entry.destination,
            entry.firmware,
            entry.original_sha256,
            entry.desired_sha256,
        )
        if (
            entry.firmware != state.runtime_firmware
            or entry.destination in seen_destinations
            or key not in stored_entries
        ):
            raise SourcePatchError(
                "Source ledger does not match its stored firmware baseline."
            )
        seen_destinations.add(entry.destination)


def known_destinations(upgrade_sources: UpgradeSources) -> dict[str, str]:
    """The files in QIDI's Klipper earlier releases patched, by the id their states and backups name them with."""
    return {known.id: known.destination for known in upgrade_sources.source_patches}


def backup_files(paths: RuntimePaths, upgrade_sources: UpgradeSources) -> tuple[tuple[str, str, Path], ...]:
    """The files in QIDI's Klipper a config backup holds, patched or not. An earlier release's restore.sh, which a
    printer still has after an update that failed, takes no backup without them."""
    return tuple(
        (patch_id, destination, target)
        for patch_id, destination in known_destinations(upgrade_sources).items()
        if (target := destination_path(paths, destination)).is_file() and not target.is_symlink()
    )


def patched_sources(
    *,
    paths: RuntimePaths,
    state: InstalledState | None,
    firmware: str,
    upgrade_sources: UpgradeSources,
) -> tuple[SourcePatchState, ...]:
    """The files in QIDI's Klipper that an earlier release's version still replaces, each with QIDI's own to put back.

    Valve Oil's own Klipper is the only one that runs while Valve Oil is installed, so nothing patches QIDI's any more.
    QIDI's file comes from the install state, or from the bundle's copy when the state has none, as after a power cut
    stopped the install that patched it. A file that is neither QIDI's nor an earlier release's is the operator's and
    stays."""
    recorded = {entry.id: entry for entry in (state.source_patches if state is not None else ())}
    found = []
    for patch_id, destination in known_destinations(upgrade_sources).items():
        target = destination_path(paths, destination)
        ensure_external_path_has_no_symlink_components(root=paths.managed_klipper_root, target=target)
        if target.is_symlink() or not target.is_file():
            continue
        live = sha256_bytes(target.read_bytes())
        entry = recorded.get(patch_id)
        if entry is not None and entry.desired_sha256 == live:
            found.append(entry)
            continue
        originals = {
            known.original_sha256 for known in upgrade_sources.source_patches
            if (known.id, known.firmware, known.desired_sha256) == (patch_id, firmware, live)
        }
        if originals:
            # The firmware tells apart QIDI's files that were patched to the same bytes.
            (original,) = originals
            found.append(SourcePatchState(
                patch_id, destination, firmware, original, live, stat.S_IMODE(target.stat().st_mode),
                _bundled_original(paths, destination, original), "prior_managed"))
    return tuple(found)


def restore_source_patch(*, paths: RuntimePaths, entry: SourcePatchState) -> None:
    """Put QIDI's own file back over a patched one patched_sources found."""
    target = destination_path(paths, entry.destination)
    atomic_write_bytes(
        target, entry.original_bytes, mode=entry.original_mode, force_mode=True
    )
    if sha256_bytes(target.read_bytes()) != entry.original_sha256:
        raise SourcePatchError(
            f"Source restore hash verification failed: {entry.destination}"
        )


def _bundled_original(paths: RuntimePaths, destination: str, sha256: str) -> bytes:
    """QIDI's file from the copy the bundle ships under its SHA-256."""
    name = PurePosixPath(destination)
    source = paths.installer_root / STOCK_SOURCE_DIR / f"{name.stem}-{sha256}{name.suffix}"
    try:
        original = source.read_bytes()
    except OSError as exc:
        raise SourcePatchError(f"Bundled QIDI source can't be read: {source.name}") from exc
    if sha256_bytes(original) != sha256:
        raise SourcePatchError(f"Bundled QIDI source hash does not match: {source.name}")
    return original


def changed_extra_module_sha256(*, paths: RuntimePaths, module: ExtraModuleSpec) -> str | None:
    """SHA-256 of a module's payload when installing it changes the code at its destination.

    Klipper keeps an imported module for the life of its process, so the changed code
    runs only after the Klipper service restarts.
    """
    source = paths.installer_root / module.source
    if source.is_symlink() or not source.is_file():
        raise SourcePatchError(f"Extra module payload is not a regular file: {source}")
    payload = source.read_bytes()
    target = paths.managed_klipper_root / PurePosixPath(module.destination)
    if target.is_file() and not target.is_symlink() and target.read_bytes() == payload:
        return None
    return sha256_bytes(payload)


def install_extra_module(
    *, paths: RuntimePaths, module: ExtraModuleSpec, journal, reporter=None
) -> str:
    """Install a Python module that the installer owns into the Klipper tree."""
    source = paths.installer_root / module.source
    if source.is_symlink() or not source.is_file():
        raise SourcePatchError(f"Extra module payload is not a regular file: {source}")
    payload = source.read_bytes()
    _check_python_syntax(payload, str(source))
    target = paths.managed_klipper_root / PurePosixPath(module.destination)
    ensure_external_path_has_no_symlink_components(
        root=paths.managed_klipper_root, target=target
    )
    # Klipper may run as another user than the installer, so modules must be
    # world-readable. A module left 0600 by earlier installs is rewritten,
    # which also replaces one the installer could not chmod.
    if target.is_file() and not target.is_symlink():
        if target.read_bytes() == payload and target.stat().st_mode & 0o777 == EXTRA_MODULE_MODE:
            return "unchanged"
    journal.track_file(target)
    journal.note_write()
    atomic_write_bytes(target, payload, mode=EXTRA_MODULE_MODE, force_mode=True)
    if target.read_bytes() != payload:
        raise SourcePatchError(
            f"Extra module post-write verification failed: {module.destination}"
        )
    if reporter is not None:
        reporter.debug(
            event="install.extra_module.installed", module=module.id,
            destination=module.destination,
        )
    return "installed"


def remove_extra_module(*, paths: RuntimePaths, module: ExtraModuleSpec) -> bool:
    """Remove an installer-owned module, leaving a modified file in place."""
    source = paths.installer_root / module.source
    target = paths.managed_klipper_root / PurePosixPath(module.destination)
    if target.is_symlink() or not target.is_file():
        return False
    try:
        payload = source.read_bytes()
    except OSError:
        return False
    if target.read_bytes() != payload:
        return False
    target.unlink()
    return True
