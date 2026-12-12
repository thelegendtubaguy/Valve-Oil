from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from . import messages
from .errors import FirmwareDetectionError, UnsupportedFirmwareError
from .models import Manifest, PrinterSpec


@dataclass(frozen=True)
class DetectedFirmware:
    version: str
    soc_file: str | None


def detect_firmware(path: Path) -> DetectedFirmware:
    try:
        with path.open("r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise FirmwareDetectionError() from exc

    try:
        soc = raw["SOC"]
        version = soc["version"]
    except (KeyError, TypeError) as exc:
        raise FirmwareDetectionError() from exc
    if not isinstance(version, str) or not version:
        raise FirmwareDetectionError()
    soc_file = soc.get("file")
    return DetectedFirmware(version=version, soc_file=soc_file if isinstance(soc_file, str) else None)


def detect_firmware_version_best_effort(path: Path) -> Optional[str]:
    """QIDI's SOC version as the firmware manifest gives it, without a printer's key prefix; for display only."""
    try:
        return detect_firmware(path).version
    except FirmwareDetectionError:
        return None


def firmware_key(manifest: Manifest, detected: DetectedFirmware) -> str:
    """The detected firmware as the installer records it: the SOC version, with the printer's key prefix.

    Firmware the installer doesn't support keeps its printer's prefix when the SOC file names a known printer,
    so a state record or backup from another printer's firmware never matches it.
    """
    printer = manifest.printer_for_soc_file(detected.soc_file) if detected.soc_file is not None else None
    return printer.firmware_key(detected.version) if printer is not None else detected.version


def supported_printer(manifest: Manifest, detected: DetectedFirmware) -> PrinterSpec | None:
    if detected.soc_file is not None:
        printer = manifest.printer_for_soc_file(detected.soc_file)
        if printer is None or printer.firmware_key(detected.version) not in printer.firmware:
            return None
        return printer
    # Without a SOC file name, only a version that a single printer lists identifies the printer.
    candidates = [
        printer for printer in manifest.printers if printer.firmware_key(detected.version) in printer.firmware
    ]
    return candidates[0] if len(candidates) == 1 else None


def _version_tuple(version: str) -> tuple[int, ...] | None:
    try:
        return tuple(int(part) for part in version.split("."))
    except ValueError:
        return None


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + ("," if len(items) > 2 else "") + " and " + items[-1]


def unsupported_firmware_error(manifest: Manifest, detected: DetectedFirmware) -> UnsupportedFirmwareError:
    """The error for firmware no printer lists; firmware_not_listed's when the SOC file names a printer this release
    knows."""
    printer = manifest.printer_for_soc_file(detected.soc_file) if detected.soc_file is not None else None
    return UnsupportedFirmwareError() if printer is None else firmware_not_listed(manifest, printer, detected.version)


def firmware_not_listed(manifest: Manifest, printer: PrinterSpec, version: str) -> UnsupportedFirmwareError:
    """The refusal for a printer this release knows, on QIDI firmware `version` that it doesn't list. It names the QIDI
    firmware this release supports there. On firmware older than the newest of those, it says to update the printer to
    that one with QIDI's own update before installing, since the installer updates only from firmware it lists."""
    target = printer.target_firmware.soc_version
    message = messages.PRINTER_FIRMWARE_NOT_SUPPORTED.format(
        printer=printer.display_name, version=version, release=manifest.package.version,
        supported=_join([printer.soc_version(key) for key in printer.firmware]))
    found, newest = _version_tuple(version), _version_tuple(target)
    if found is not None and newest is not None and len(found) == len(newest) and found < newest:
        return UnsupportedFirmwareError(f"{message} {messages.UPDATE_QIDI_FIRMWARE_FIRST.format(target=target)}",
                                        printer=printer, version=version, update_to=target)
    return UnsupportedFirmwareError(f"{message} {messages.NEWER_RELEASE_MAY_SUPPORT_FIRMWARE.format(version=version)}",
                                    printer=printer, version=version)


def detect_supported_firmware(path: Path, manifest: Manifest) -> tuple[PrinterSpec, str]:
    detected = detect_firmware(path)
    printer = supported_printer(manifest, detected)
    if printer is None:
        raise unsupported_firmware_error(manifest, detected)
    return printer, printer.firmware_key(detected.version)


def detect_supported_firmware_best_effort(path: Path, manifest: Manifest) -> tuple[PrinterSpec, str] | None:
    try:
        return detect_supported_firmware(path, manifest)
    except (FirmwareDetectionError, UnsupportedFirmwareError):
        return None


def detect_firmware_key_best_effort(path: Path, manifest: Manifest) -> Optional[str]:
    try:
        return firmware_key(manifest, detect_firmware(path))
    except FirmwareDetectionError:
        return None
