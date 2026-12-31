"""Firmware of the boards on a serial port, which one tool (scripts/flash_thr_firmware.py) flashes: the THR, and the Smart
5's mainboard. A flash keeps a record from before its first erase, and the boot unit or the next run finishes it."""
from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from . import messages
from .board_guard import SERVICES, critical_window, detached, service_states
from .touchscreen import RUNNING_STATES
from .board_images import BOARD_MANIFESTS, board_manifest_path, installed_printer, pinned_for_installed_printer, runs_target_firmware
from . import printer_disruption
from .errors import InstallerError, PrinterStateError
from .fs_atomic import atomic_delete, atomic_write_bytes, atomic_write_text, fsync_directory
from .naming import ISSUES_URL
from .path_safety import ensure_runtime_path_has_no_symlink_components
from .safety import THR_RECOVERY_MARKER, klipper_state
from .sudo import authenticate_sudo, run_sudo


class ThrFirmwareError(InstallerError):
    pass


@dataclass(frozen=True)
class SerialBoard:
    kind: str  # board_images' name for it
    name: str  # within a sentence
    klipper: str  # its Klipper MCU name
    backups: str  # the folder in printer_data, and the start of each run's folder name in it
    prefix: str
    script: str
    catch: str  # its serial port as vo_thr_catch.py's argument, none for the THR's

    @property
    def label(self) -> str:
        return self.name[0].upper() + self.name[1:]

    @property
    def mcu_object(self) -> str:
        return "mcu" if self.klipper == "mcu" else "mcu " + self.klipper


BACKUP_DIRECTORY = ".vo_thr_firmware_backups"
THR = SerialBoard("thr", "THR", "THR", BACKUP_DIRECTORY, "thr-", "./thr-firmware.sh", "")
MAINBOARD = SerialBoard("mcu", "mainboard", "mcu", ".vo_mainboard_firmware_backups", "mainboard-",
                        "./mainboard-firmware.sh", " /dev/ttyS1")


def takes_serial_tool(manifest_path: str | None) -> bool:
    """Whether the board whose firmware manifest this is (board_images.board_manifest_path) is on a serial port."""
    from scripts.flash_thr_firmware import MANIFESTS
    return manifest_path is not None and Path(manifest_path).name in MANIFESTS


class ThrPrinterNotReady(ThrFirmwareError):
    pass


# Covers QIDI's start-up commands after a Klipper restart. Its Box RFID read, the longest of them (about 30 s for each
# slot with filament whose tag it can't read), doesn't run during an install (startup_rfid_skip.py) unless the printer's
# Klipper still has an earlier release's vo_box_rfid.
READY_TIMEOUT_SECONDS = 240


WARNING = "{} firmware: do not power off the printer until this finishes."
CALIBRATE = ("Run input shaper calibration now, before bed leveling or printing. Your saved calibration was measured with "
             "the old THR firmware. The installer has not run calibration.")


def _query(paths, names, urlopen, subject="THR firmware"):
    parts = urllib.parse.urlsplit(paths.moonraker_url)
    url = urllib.parse.urlunsplit(parts._replace(query="&".join(urllib.parse.quote(n, safe="") for n in names)))
    with urlopen(url, timeout=5) as response:
        status = json.load(response)["result"]["status"]
    if status["print_stats"]["state"] not in {"standby", "complete", "cancelled", "error"}:
        raise ThrFirmwareError(subject + " requires an idle printer.")
    if status["webhooks"]["state"] != "ready" or status["idle_timeout"]["state"] not in {"Ready", "Idle"}:
        raise ThrPrinterNotReady(subject + " requires Klipper ready and idle.")
    return status


def check_thr_printer_ready(paths, *, urlopen=urllib.request.urlopen, subject="THR firmware"):
    try:
        names = ("print_stats", "webhooks", "idle_timeout", "heaters")
        status = _query(paths, names, urlopen, subject)
        heaters = status["heaters"]["available_heaters"]
        if (not isinstance(heaters, list) or not 1 <= len(heaters) <= 32
                or not all(isinstance(n, str) and n for n in heaters)
                or len(set(heaters)) != len(heaters)
                # Every heater Klipper lists is checked below; the Smart 5 has no chamber heater.
                or not {"extruder", "heater_bed"}.issubset(heaters)):
            raise ValueError("Incomplete heater registry")
        status = _query(paths, (*names, *heaters), urlopen, subject)
        if status["heaters"]["available_heaters"] != heaters:
            raise ValueError("Heater registry changed during preflight")
        for name in heaters:
            target = status[name]["target"]
            if (isinstance(target, bool) or not isinstance(target, (int, float))
                    or not math.isfinite(target) or target != 0):
                raise ThrFirmwareError(subject + " requires every heater target at zero: " + name)
    except ThrFirmwareError:
        raise
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ThrPrinterNotReady("Could not verify idle/ready state and all heater targets for " + subject + ".") from exc


def _startup_rfid_read_running(paths, urlopen) -> bool:
    """Whether vo_box_rfid reports QIDI's start-up Box RFID read running."""
    url = urllib.parse.urlunsplit(urllib.parse.urlsplit(paths.moonraker_url)._replace(query="vo_box_rfid=init_read"))
    try:
        with urlopen(url, timeout=5) as response:
            return json.load(response)["result"]["status"]["vo_box_rfid"]["init_read"] is True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _klipper_stopped(paths, urlopen) -> str | None:
    """The first line of Klipper's message when it stopped in error or shutdown, as it does when the THR doesn't
    connect; None while it is ready, starting, or can't be read."""
    try:
        state, message = klipper_state(paths.moonraker_url, urlopen=urlopen)
    except PrinterStateError:
        return None
    if state not in ("error", "shutdown"):
        return None
    return (message.strip().splitlines() or [state])[0]


def wait_for_thr_printer_ready(paths, *, urlopen, sleep, clock, reporter=None, subject="THR firmware",
                               stopped_ok=False) -> str | None:
    """Wait for Klipper ready, idle, and every heater target at zero. stopped_ok (a restore): a Klipper stopped in error
    or shutdown can't print or heat either, so its message is returned instead of waiting; None once Klipper is ready."""
    deadline = clock() + READY_TIMEOUT_SECONDS
    said = set()
    while True:
        try:
            check_thr_printer_ready(paths, urlopen=urlopen, subject=subject)
            return None
        except ThrPrinterNotReady:
            stopped = _klipper_stopped(paths, urlopen) if stopped_ok else None
            if stopped is not None:
                return stopped
            if clock() >= deadline:
                raise
            if reporter is not None:
                if "rfid" not in said and _startup_rfid_read_running(paths, urlopen):
                    said.update(("rfid", "waiting"))
                    reporter.line("Klipper is running QIDI's start-up Box RFID read, about 30 s for each slot with "
                                  "filament whose tag it can't read; waiting for it to finish before " + subject + ".")
                elif "waiting" not in said:
                    said.add("waiting")
                    reporter.line("Waiting for Klipper to be ready before " + subject + " (up to 4 minutes)...")
            sleep(1)


# Outcomes of a THR run, as board_firmware reports them.
CURRENT, FLASHED, FELL_BACK, NOT_ADMITTED = "current", "flashed", "fell_back", "not_admitted"
# Finishes, at boot, a flash that the installer started and didn't finish: the record (THR_RECOVERY_MARKER) is in place
# from the first erase until the board is verified. Installed and enabled before the first erase; it runs nothing while
# no record exists.
RESCUE_UNIT = "vo-thr-firmware.service"
RESCUE_UNIT_MARKER = "# valve-oil:thr-firmware-rescue\n"
SYSTEMD_DIR = Path("/etc/systemd/system")
# The unit's first step, root-owned: it reaches the THR before the THR tool can (installer/system/vo_thr_catch.py).
CATCH_SCRIPT = Path("/usr/local/lib/vo_thr_catch.py")
# The same catch compiled on the printer (installer/system/vo_thr_catch.c), which starts about 0.4 s sooner; the generator
# starts it when it is in place, and vo_thr_catch.py --early otherwise.
CATCH_BINARY = Path("/usr/local/lib/vo_thr_catch")
# Starts that catch about a second after the kernel, before any unit, while a record exists.
GENERATOR = Path("/etc/systemd/system-generators/vo-thr-catch")
GENERATOR_MARKER = "# valve-oil:thr-catch-generator\n"
RESCUE_WAIT_SECONDS = 30 * 60
POWER_CYCLE = ("Turn the printer off with its power switch, wait 10 seconds, and turn it on again: Valve Oil finishes the "
               "{} firmware as the printer starts.")
# An image that was written whole and doesn't answer: the boot rescue then writes QIDI's image over it.
PUT_BACK = ("The {1} doesn't answer with its new firmware. Turn the printer off with its power switch, wait 10 seconds, "
            "and turn it on again: Valve Oil puts QIDI's {0} firmware back as the printer starts. If the {0} still "
            "doesn't answer, do it again. Each start tries again.")
# In the board's backup folder: the image that was written whole to this board and didn't answer. An install or update doesn't
# write it here again, since each try could leave the printer waiting for another power cycle; the board's script does.
UNANSWERED_FILE = "unanswered.json"


def _unanswered(paths, board=THR) -> str | None:
    try:
        return json.loads((paths.printer_data_root / board.backups / UNANSWERED_FILE).read_text())["sha256"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _stock_image(paths, board, manifest, held=None) -> bytes | None:
    """QIDI's image from the board's firmware backups or ~/update, or rebuilt from the image the board holds."""
    from scripts.build_box_firmware import board_spec
    from scripts.flash_thr_firmware import digest, stock_from_patched
    spec = board_spec(manifest)
    backup_root = paths.printer_data_root / board.backups
    candidates = sorted(backup_root.glob(board.prefix + "*/before/application.bin"))
    candidates += sorted(backup_root.glob(board.prefix + "*/stock/application.bin"))
    # QIDI names the image after the printer's package (QD_MAX4_, QD_PLUS5_, S5_); the hash says which it is.
    candidates += sorted((paths.printer_data_root.parent / "update").glob(
        f"*_{board.kind.upper()}_{spec['stock_version']}_*.bin"))
    for candidate in candidates:
        try:
            data = candidate.read_bytes()
        except OSError:
            continue
        if len(data) == spec["size"] and digest(data) == spec["stock_sha256"]:
            return data
    return None if held is None else stock_from_patched(held, manifest)


def flash_thr_firmware(
    *, paths, reporter, dry_run=False, input_stream=None, environ=None,
    run=None, urlopen=urllib.request.urlopen, sleep=time.sleep, clock=time.monotonic,
    pinned=None, services_stopped=False, restore=False, again=False, board=THR,
) -> str | None:
    """Bring the board, the THR unless given, to the image pinned for the printer's target firmware; returns CURRENT, FLASHED, FELL_BACK, or
    NOT_ADMITTED, or None for a dry run.

    services_stopped: the caller already checked the printer and stopped Klipper, the touchscreen, and the update timer,
    and starts them again itself, as a firmware update does.
    restore: bring it to QIDI's stock image instead (thr-firmware.sh restore), on any supported QIDI firmware. The
    write is the same, with the same recovery to QIDI's image; FELL_BACK then means the board still runs the firmware it
    held before.
    again: write the image even when it didn't answer on this board before (UNANSWERED_FILE).
    """
    from scripts import flash_thr_firmware as protocol
    from scripts.build_box_firmware import board_spec
    from .board_firmware import existing_installation

    run = subprocess.run if run is None else run
    env = {} if environ is None else environ
    pinned = pinned_for_installed_printer(paths, board.kind) if pinned is None else pinned
    subject = board.label + " firmware"
    # Valve Oil's firmware is validated under the Klipper of the firmware it is pinned for, so a printer on an
    # older QIDI firmware gets it only after the QIDI firmware update.
    if not restore and not runs_target_firmware(paths, board.kind, pinned.firmware):
        try:
            target = installed_printer(paths)[1].soc_version(pinned.firmware)
        except (InstallerError, ValueError, OSError):
            target = pinned.firmware
        raise ThrFirmwareError(f"The {board.name} will be updated after the QIDI firmware update to {target}.")
    if paths.restart_marker_path.exists():
        raise ThrFirmwareError(f"Complete pending Klipper source activation before {board.name} firmware programming.")
    if not restore and not again and _unanswered(paths, board) == pinned.sha256:
        raise ThrFirmwareError(f"Valve Oil's {board.name} firmware {pinned.version} didn't answer on this board before, "
                               f"so the {board.name} keeps the firmware it has. To try it again, run {board.script} "
                               "install.")
    reporter.line(WARNING.format(board.label))
    # Set when a restore goes ahead with Klipper stopped in error or shutdown, as it is when the THR doesn't connect.
    stopped = None
    if not services_stopped:
        stopped = wait_for_thr_printer_ready(paths, urlopen=urlopen, sleep=sleep, clock=clock, reporter=reporter,
                                             subject=subject, stopped_ok=restore)
    if dry_run:
        reporter.line(f"{subject} dry-run: would back up and admit it, skip a board already on Valve Oil's firmware, or "
                      "flash and verify it. No UART or services accessed.")
        return None

    release, printer, _ = installed_printer(paths)
    manifest_path = board_manifest_path(paths.bundle_root, printer, board.kind)
    manifest = json.loads((paths.bundle_root / manifest_path).read_text())
    spec = board_spec(manifest)
    tool = paths.bundle_root / "scripts/flash_thr_firmware.py"
    python = paths.printer_data_root.parent / "klippy-env/bin/python"
    if not tool.is_file() or tool.is_symlink() or not python.is_file():
        raise ThrFirmwareError(subject + " requires the packaged tool and existing klippy-env Python.")
    marker = paths.printer_data_root / THR_RECOVERY_MARKER
    backup_root = paths.printer_data_root / board.backups
    for target in (marker, backup_root):
        ensure_runtime_path_has_no_symlink_components(printer_data_root=paths.printer_data_root, target=target)
    if marker.exists():
        raise ThrFirmwareError("Unresolved board firmware operation: " + str(marker))
    states = {} if services_stopped else service_states(run, ThrFirmwareError)
    password = authenticate_sudo(run=run, environ=env, reporter=reporter, input_stream=input_stream)
    if not services_stopped:
        stopped = wait_for_thr_printer_ready(paths, urlopen=urlopen, sleep=sleep, clock=clock, reporter=reporter,
                                             subject=subject, stopped_ok=restore)
    if stopped is not None:
        reporter.line("Klipper is stopped (" + stopped + "), so the printer can't print or heat. The restore goes ahead "
                      f"if the {board.name} answers.")
    backup_root.mkdir(mode=0o700, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix=board.prefix, dir=backup_root))
    fsync_directory(backup_root)
    record = {"board": board.kind, "backup_directory": str(directory), "services": states, "phase": protocol.UNSTARTED}
    atomic_write_text(marker, json.dumps(record, indent=2) + "\n", mode=0o600)
    reporter.line(board.label + " recovery files: " + str(directory))
    firmware_may_have_changed = False
    verified = False
    fell_back = calibrate = False
    unsupported_summary = None

    # From here to the services' restart the terminal's hangup and Ctrl-C can't stop the work (board_guard).
    session = detached(run)
    command = _tool_command(session, python, tool, Path(manifest_path).name, directory, board)

    def service_action(action, service):
        result = run_sudo(printer_disruption.systemctl(paths, action, service), run=session, password=password, timeout=60)
        if result.returncode:
            raise ThrFirmwareError("Could not " + action + " " + service)

    with critical_window(reporter) as reporter:
        try:
            for service in reversed(SERVICES):
                if service in states:
                    service_action("stop", service)
            before = directory / "before"
            reporter.line(f"Reading and admitting the {board.name}'s application and bootloader...")
            snapshot = command("snapshot", "--output-dir", before, allow=(protocol.UNSUPPORTED_BOOTLOADER,))
            if snapshot.returncode == protocol.UNSUPPORTED_BOOTLOADER:
                fsync_directory(before)
                fsync_directory(directory)
                unsupported_summary = before / "report.json"
                return NOT_ADMITTED
            boot, app = protocol.load_backup(before, manifest)
            for path in before.iterdir():
                with path.open("rb") as handle:
                    os.fsync(handle.fileno())
            fsync_directory(before)
            fsync_directory(directory)
            wanted = spec["stock_sha256"] if restore else pinned.sha256
            if protocol.digest(app) == wanted:
                evidence = protocol.verify_readback(app, before, manifest)
                reporter.line(("QIDI's " if restore else "Valve Oil's ") + board.name
                              + " firmware is already installed; no reset, erase, or transfer required.")
            else:
                stock_backup = before
                if protocol.digest(app) != spec["stock_sha256"]:
                    # An earlier image of Valve Oil's: the update and the restore fall back to QIDI's stock image, which
                    # the board no longer holds.
                    stock = _stock_image(paths, board, manifest, app)
                    if stock is None:
                        raise ThrFirmwareError(("Restoring" if restore else f"Updating the {board.name} firmware")
                                               + f" needs QIDI's {board.name} firmware {spec['stock_version']} from the "
                                               f"{board.name} firmware backups or ~/update; none was found. {subject} "
                                               "was not changed.")
                    stock_backup = directory / "stock"
                    stock_backup.mkdir(mode=0o700)
                    atomic_write_bytes(stock_backup / "application.bin", stock, mode=0o600)
                    atomic_write_bytes(stock_backup / "bootloader.bin", boot, mode=0o600)
                    fsync_directory(stock_backup)
                    fsync_directory(directory)
                    if not restore:
                        reporter.line(board.label + " has an earlier build of Valve Oil's firmware; updating it.")
                held, app = protocol.digest(app), stock_backup.joinpath("application.bin").read_bytes()
                image = (project_image(paths.bundle_root, manifest, app) if pinned.is_project_build and not restore
                         else app)
                if protocol.digest(image) != wanted:
                    raise ThrFirmwareError(f"The {board.name} image does not match the image pinned for QIDI firmware " + pinned.firmware)
                image_path = directory / f"patched-{board.kind}.bin"
                atomic_write_bytes(image_path, image, mode=0o600)
                progress = directory / "progress.json"
                # Before the first erase: what the boot unit, or a later run, needs to finish the flash.
                install_rescue_unit(paths, run=session, password=password, board=board)
                record.update(phase="programming", rescue={
                    "image": str(image_path), "backup": str(stock_backup), "progress": str(progress),
                    "firmware": pinned.firmware, "restore": restore, "held": held})
                atomic_write_text(marker, json.dumps(record, indent=2) + "\n", mode=0o600)
                firmware_may_have_changed = True
                reporter.line("Flashing " + ("QIDI's" if restore else "Valve Oil's") + f" {board.name} firmware; keep "
                              "printer power on...")
                try:
                    transfer = command("transfer", "--image", image_path, "--backup-dir", stock_backup, "--reset",
                                       "--confirm-write", "--firmware", pinned.firmware, "--progress", progress,
                                       allow=(protocol.FELL_BACK, protocol.END_UNCONFIRMED))
                    # A restore that fell back still wrote QIDI's image, which is what it was asked for.
                    fell_back = transfer.returncode == protocol.FELL_BACK and not restore
                    # The board starts its application a second after it acknowledges the end.
                    sleep(12 if transfer.returncode else 2)
                    after = directory / "after"
                    reporter.line(f"Reading back the {board.name}'s complete application and bootloader...")
                    command("snapshot", "--output-dir", after)
                    evidence = protocol.verify_readback(app if fell_back else image, after, manifest, expected_bootloader=boot)
                except Exception as exc:
                    reporter.line(f"The {board.name} flash didn't finish (" + str(exc) + "). Finishing it...")
                    try:
                        outcome, evidence = rescue(paths, record, command=command, manifest=manifest)
                    except ThrFirmwareError:
                        _note_unanswered(paths, record, manifest)
                        raise
                    fell_back = outcome == FELL_BACK
                calibrate = _note_outcome(paths, record, manifest, evidence, installed=existing_installation(paths, release))
                # From here a power-on reads the board and doesn't write to it.
                _set_phase(marker, record, protocol.VERIFIED)
            verified = True
            atomic_write_text(directory / "verification.json", json.dumps(evidence, indent=2) + "\n", mode=0o600)
        except Exception as exc:
            unchanged = f" {subject} was not changed." if stopped is not None and not firmware_may_have_changed else ""
            raise ThrFirmwareError(subject + " operation failed; configuration installation is retained. Recovery files: " + str(directory) + ". " + str(exc) + unchanged) from exc
        finally:
            if verified or not firmware_may_have_changed:
                try:
                    if states.get("klipper.service") == "active":
                        reporter.line(messages.KLIPPER_SERVICE_RESTARTING)
                    # Every service is started even when one fails; the record stays until all of them run.
                    failed = []
                    for service in SERVICES:
                        if states.get(service) == "active":
                            try:
                                service_action("start", service)
                            except ThrFirmwareError:
                                failed.append(service)
                    if failed:
                        raise ThrFirmwareError("Could not start " + ", ".join(failed))
                    if states.get("klipper.service") == "active":
                        # Klipper may stop again as it did before the restore, and the board's firmware is settled.
                        stopped = _wait_for_klipper(
                            paths, marker, record, None if restore or fell_back or not firmware_may_have_changed
                            else pinned.version, stopped_ok=stopped is not None, urlopen=urlopen, sleep=sleep, clock=clock)
                    atomic_delete(marker)
                except ThrSilent:
                    raise
                except BaseException as exc:
                    raise ThrFirmwareError(board.label + " service restoration/readiness is incomplete; recovery marker retained: " + str(marker)) from exc
                if unsupported_summary is not None:
                    reporter.line(f"Valve Oil's {board.name} firmware is unavailable for this bootloader. Your {board.name} firmware was not changed. Please attach this shareable summary to a GitHub issue at " + ISSUES_URL + ": " + str(unsupported_summary))
            else:
                reporter.line(subject + " is unverified. Serial-owning services remain stopped. Recovery files: " + str(directory))
                reporter.line(next_step(record, manifest))
    if fell_back:
        reporter.line((f"QIDI's {board.name} firmware was not restored" if restore else
                       f"Valve Oil's {board.name} firmware was not applied")
                      + f": the transfer failed and the {board.name} runs a verified firmware it held before. Previous service "
                      "states restored. Recovery files: " + str(directory))
        return FELL_BACK
    reporter.line(subject + " verified; bootloader unchanged and previous service states restored.")
    if stopped is not None:
        reporter.line("Klipper is still stopped (" + stopped + ").")
    if not firmware_may_have_changed:
        return CURRENT
    if calibrate:
        reporter.line(CALIBRATE)
    return FLASHED


class ThrSilent(ThrFirmwareError):
    """Klipper can't connect to the board on its new image."""


def thr_image(bundle_root, manifest) -> bytes:
    """Valve Oil's THR image from the bundle; the caller checks its hash."""
    return (bundle_root / "firmware/thr-open" / (manifest["thr"]["patched_version"] + ".bin")).read_bytes()


def project_image(bundle_root, manifest, stock) -> bytes:
    """Valve Oil's image for the board: the THR's from the bundle, or the mainboard's made from QIDI's."""
    from scripts.build_mcu_firmware import patch_mcu
    return thr_image(bundle_root, manifest) if "thr" in manifest else patch_mcu(stock, manifest)


def record_board(record) -> SerialBoard:
    """The board a flash record is for. An earlier release's names none, and is the THR's."""
    return MAINBOARD if record is not None and record.get("board") == MAINBOARD.kind else THR


def _set_phase(marker, record, phase) -> None:
    record["phase"] = phase
    atomic_write_text(marker, json.dumps(record, indent=2) + "\n", mode=0o600)


def _silent_image(record, manifest) -> str | None:
    """The image the record's flash wrote whole, when QIDI's goes back over it at the next power-on unless the board
    is read back first."""
    from scripts import flash_thr_firmware as protocol
    from scripts.build_box_firmware import board_spec
    try:
        job = record["rescue"]
        journal = protocol.load_journal(Path(job["progress"]))
        image = protocol.digest(Path(job["image"]).read_bytes())
    except (OSError, KeyError, TypeError):
        return None
    if journal.get("image_sha256") != image or image != board_spec(manifest)["patched_sha256"] or journal["next_packet"] is None:
        return None
    mode, _ = protocol.rescue_plan(image, manifest, journal, verified=False, at_boot=True)
    return image if mode == protocol.OVERWRITE else None


def _power_cycle(board) -> str:
    return POWER_CYCLE.format(board.name)


def _put_back(board) -> str:
    return PUT_BACK.format(board.name, "toolhead board (THR)" if board is THR else board.name)


def next_step(record, manifest) -> str:
    """What the operator does about a board that couldn't be verified: what the boot rescue does at the next power-on."""
    board = record_board(record)
    return _power_cycle(board) if _silent_image(record, manifest) is None else _put_back(board)


def pending_board(paths) -> SerialBoard | None:
    """The board of an unfinished flash; None without one."""
    marker = paths.printer_data_root / THR_RECOVERY_MARKER
    if not marker.exists():
        return None
    try:
        record = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        record = None
    return record_board(record if isinstance(record, dict) else None)


def pending_step(paths) -> str | None:
    """What the operator does about an unfinished flash; None without one."""
    board = pending_board(paths)
    if board is None:
        return None
    record = _record(paths)
    try:
        if record is None or record["phase"] != "programming":
            return _power_cycle(board)
        return next_step(record, _manifest(paths, record))
    except ThrFirmwareError:
        return _power_cycle(board)


def _note_unanswered(paths, record, manifest) -> None:
    """After a read the board didn't answer: note the image, when it was written whole (UNANSWERED_FILE)."""
    image = _silent_image(record, manifest)
    if image is not None:
        atomic_write_text(paths.printer_data_root / record_board(record).backups / UNANSWERED_FILE,
                          json.dumps({"sha256": image}) + "\n", mode=0o600)


def _wait_for_klipper(paths, marker, record, version, *, stopped_ok, urlopen, sleep, clock) -> str | None:
    """Wait for Klipper after a flash; returns its message when it stopped for a reason the board's firmware settles.

    version: what a board on its new image reports; None when it holds an image it ran before. A Klipper that isn't ready
    but has connected to the board has shown that the image works. One that can't connect to it arms the boot rescue
    again. With any other failure the board isn't blamed, and the record stays for the next run or start to settle."""
    from scripts import flash_thr_firmware as protocol
    try:
        return wait_for_thr_printer_ready(paths, urlopen=urlopen, sleep=sleep, clock=clock, stopped_ok=stopped_ok)
    except ThrFirmwareError:
        board = record_board(record)
        stopped, reported = _klipper_stopped(paths, urlopen), _board_version(paths, urlopen, board)
        if reported is not None and version in (None, reported):
            return stopped
        if version is None or stopped is None or f"'{board.klipper}'" not in stopped:
            raise
        manifest = _manifest(paths, record)
        _unverified(paths, marker, record, manifest)
        raise ThrSilent(stopped + ". " + next_step(record, manifest)) from None


def _tool_command(session, python, tool, manifest_name, directory, board=THR):
    """The board's tool, with its output kept in the run's backup directory."""
    def command(operation, *arguments, allow=()):
        result = session(
            [str(python), str(tool), operation, *map(str, arguments), "--printer-idle-confirmed",
             "--manifest", manifest_name],
            capture_output=True, text=True, timeout=None if operation == "rescue" else 960,
        )
        atomic_write_text(directory / (operation + ".stdout"), result.stdout or "", mode=0o600)
        atomic_write_text(directory / (operation + ".stderr"), result.stderr or "", mode=0o600)
        if result.returncode and result.returncode not in allow:
            raise ThrFirmwareError(board.label + " " + operation + " failed; see recovery files: " + str(directory) + ".")
        return result
    return command


def rescue(paths, record, *, command, manifest):
    """Finish the record's flash with the tool's rescue and settle it; returns (FLASHED or FELL_BACK, evidence)."""
    from scripts import flash_thr_firmware as protocol
    directory = Path(record["backup_directory"])
    (directory / protocol.RESCUE_RESULT).unlink(missing_ok=True)
    command("rescue", "--record", paths.printer_data_root / THR_RECOVERY_MARKER, allow=(protocol.FELL_BACK,))
    return settle(record, manifest)


def settle(record, manifest):
    """The verified outcome of the record's last rescue: (FLASHED, evidence) when the board holds the image the record's
    flash writes, (FELL_BACK, evidence) when it holds another admitted image. Raises ThrFirmwareError otherwise."""
    from scripts import flash_thr_firmware as protocol
    job = record["rescue"]
    directory = Path(record["backup_directory"])
    try:
        result = json.loads((directory / protocol.RESCUE_RESULT).read_text())
        readback = Path(result["readback"])
        image = Path(job["image"]).read_bytes()
        boot = (Path(job["backup"]) / "bootloader.bin").read_bytes()
        if result["exit"] not in (0, protocol.FELL_BACK):
            raise ThrFirmwareError("The board rescue did not finish the flash; the board's state is unknown.")
        held = (readback / "application.bin").read_bytes()
        evidence = protocol.verify_readback(held, readback, manifest, expected_bootloader=boot)
    except ThrFirmwareError:
        raise
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ThrFirmwareError("The board rescue's readback could not be verified: " + str(exc)) from exc
    atomic_write_text(directory / "verification.json", json.dumps(evidence, indent=2) + "\n", mode=0o600)
    return (FLASHED if held == image else FELL_BACK), evidence


def _note_outcome(paths, record, manifest, evidence, *, installed=True) -> bool:
    """Note what a verified board holds now. Returns whether the saved input shaper calibration no longer fits a THR."""
    from scripts.build_box_firmware import board_spec
    from .board_firmware import mark_thr_changed
    spec, board = board_spec(manifest), record_board(record)
    now = evidence["application_sha256"]
    if now == _unanswered(paths, board):
        atomic_delete(paths.printer_data_root / board.backups / UNANSWERED_FILE)
    # A record from an earlier release doesn't say what the THR held, so it counts as QIDI's image.
    held = record["rescue"].get("held", spec["stock_sha256"])
    record["rescue"]["held"] = now  # a record that stays asks for no second calibration
    return installed and board is THR and mark_thr_changed(paths, spec, held, now)


def _record(paths):
    marker = paths.printer_data_root / THR_RECOVERY_MARKER
    try:
        record = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) and isinstance(record.get("rescue"), dict) else None


def _unstarted(paths):
    """The record of a flash that was stopped before its first erase, while it read the board; None otherwise."""
    from scripts import flash_thr_firmware as protocol
    try:
        record = json.loads((paths.printer_data_root / THR_RECOVERY_MARKER).read_text(encoding="utf-8"))
        return record if record["phase"] == protocol.UNSTARTED and "rescue" not in record else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _manifest_path(paths, record) -> Path:
    """This release's manifest for the record's stock image. An earlier release's record names one it had."""
    from scripts.build_box_firmware import board_spec
    stock = hashlib.sha256((Path(record["rescue"]["backup"]) / "application.bin").read_bytes()).hexdigest()
    for name in BOARD_MANIFESTS[record_board(record).kind]:
        path = paths.bundle_root / name
        if board_spec(json.loads(path.read_text()))["stock_sha256"] == stock:
            return path
    raise ThrFirmwareError("The unfinished board flash is for an image this release doesn't know.")


def _manifest(paths, record):
    try:
        return json.loads(_manifest_path(paths, record).read_text())
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ThrFirmwareError("The unfinished board flash's files can't be read: " + str(exc)) from exc


def _unit_active(run, unit=RESCUE_UNIT) -> bool:
    try:
        result = run(["systemctl", "is-active", unit], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return (result.stdout or "").strip() in ("active", "activating", "deactivating", "reloading")


def finish_pending(*, paths, reporter, environ=None, input_stream=None, run=None, urlopen=urllib.request.urlopen,
                   sleep=time.sleep, clock=time.monotonic) -> str | None:
    """A flash an earlier run left unfinished, finished before this run does anything else, as the boot unit would.
    Returns FLASHED or FELL_BACK, or None when there is nothing to finish here, as after a flash that was stopped
    before its first erase. A record an early release left after its erase has no rescue in it, and stays for
    ensure_no_pending_firmware to stop at. Raises ThrFirmwareError when the flash can't be finished; the record
    stays."""
    from scripts import flash_thr_firmware as protocol
    from scripts.build_box_firmware import board_spec

    run = subprocess.run if run is None else run
    env = {} if environ is None else environ
    marker = paths.printer_data_root / THR_RECOVERY_MARKER
    if _record(paths) is None and _unstarted(paths) is None:
        return None
    deadline = clock() + RESCUE_WAIT_SECONDS
    while _unit_active(run):
        if clock() >= deadline:
            raise ThrFirmwareError(f"{RESCUE_UNIT} is still finishing the {pending_board(paths).name} firmware; try again when it has stopped.")
        sleep(5)
    unstarted = _unstarted(paths)
    if unstarted is not None:
        # The board holds what it held. Only the services that flash stopped are left to start.
        password = authenticate_sudo(run=run, environ=env, reporter=reporter, input_stream=input_stream)
        for service in SERVICES:
            if (unstarted.get("services") or {}).get(service) == "active":
                run_sudo(["systemctl", "start", service], run=run, password=password, timeout=60)
        atomic_delete(marker)
        reporter.line(f"An earlier {record_board(unstarted).name} firmware flash stopped before it changed anything.")
        return None
    record = _record(paths)
    if record is None:
        return None  # the boot unit finished it
    board = record_board(record)
    manifest = _manifest(paths, record)
    reporter.line(f"A {board.name} firmware flash didn't finish; finishing it now. Keep the printer powered on.")
    try:
        check_thr_printer_ready(paths, urlopen=urlopen, subject=board.label + " firmware")
    except ThrPrinterNotReady:
        # Klipper is never ready without a working board. One that is ready runs a command, which a stop would break off.
        with suppress(PrinterStateError):
            if klipper_state(paths.moonraker_url, urlopen=urlopen, klipper_fallback=True)[0] == "ready":
                raise
    password = authenticate_sudo(run=run, environ=env, reporter=reporter, input_stream=input_stream)
    states = {}
    for service in SERVICES:
        result = run(["systemctl", "is-active", service], capture_output=True, text=True, timeout=5)
        states[service] = "active" if ((result.stdout or "").strip() in RUNNING_STATES
                                       or (record.get("services") or {}).get(service) == "active") else "inactive"
    session = detached(run)
    directory = Path(record["backup_directory"])
    python = paths.printer_data_root.parent / "klippy-env/bin/python"
    command = _tool_command(session, python, paths.bundle_root / "scripts/flash_thr_firmware.py",
                            _manifest_path(paths, record).name, directory, board)
    with critical_window(reporter) as reporter:
        # The boot unit this bundle writes, should this rescue not finish either.
        install_rescue_unit(paths, run=session, password=password, board=board)
        for service in reversed(SERVICES):
            if states[service] == "active":
                run_sudo(printer_disruption.systemctl(paths, "stop", service), run=session, password=password, timeout=60)
        try:
            outcome, evidence = rescue(paths, record, command=command, manifest=manifest)
        except ThrFirmwareError as exc:
            _unverified(paths, marker, record, manifest)
            reporter.line(f"The {board.name} firmware could not be finished: " + exc.message + " " + next_step(record, manifest))
            raise
        calibrate = _note_outcome(paths, record, manifest, evidence)
        _set_phase(marker, record, protocol.VERIFIED)
        for service in SERVICES:
            if states[service] == "active" or service == "klipper.service":
                run_sudo(["systemctl", "start", service], run=session, password=password, timeout=60)
        restored = record["rescue"].get("restore")
        _wait_for_klipper(paths, marker, record, board_spec(manifest)["patched_version"]
                          if outcome == FLASHED and not restored else None, stopped_ok=False, urlopen=urlopen, sleep=sleep, clock=clock)
        atomic_delete(marker)
    name = board.name
    reporter.line(f"The {name} firmware is finished and verified." if outcome == FLASHED else
                  f"The {name} runs a verified firmware it held before; run {board.script} restore again to put QIDI's "
                  f"{name} firmware back." if restored else
                  f"The {name} runs a verified firmware it held before. Valve Oil's {name} firmware didn't answer on it; "
                  f"to try it again, run {board.script} install."
                  if _unanswered(paths, board) == board_spec(manifest)["patched_sha256"] else
                  f"The {name} runs a verified firmware it held before; Valve Oil's {name} firmware is flashed again on "
                  "the next install or update.")
    if calibrate:
        reporter.line(CALIBRATE)
    return outcome


def _unverified(paths, marker, record, manifest) -> None:
    """The board doesn't answer. One that was read back before may be written to again at the next power-on."""
    from scripts import flash_thr_firmware as protocol
    # The boot unit's second step must not settle on an earlier rescue's result.
    (Path(record["backup_directory"]) / protocol.RESCUE_RESULT).unlink(missing_ok=True)
    if record["phase"] == protocol.VERIFIED:
        _set_phase(marker, record, "programming")
    _note_unanswered(paths, record, manifest)


def boot_main(argv, *, bundle_root) -> int:
    """The boot unit's second step, after the tool's rescue: settle the record. Klipper starts after the unit, so no
    service is touched here."""
    from .cli import resolve_runtime_paths

    paths = resolve_runtime_paths(bundle_root=bundle_root, environ=dict(os.environ))
    marker = paths.printer_data_root / THR_RECOVERY_MARKER
    if _unstarted(paths) is not None:
        atomic_delete(marker)
    record = _record(paths)
    if record is None:
        return 0
    try:
        manifest = _manifest(paths, record)
        try:
            _, evidence = settle(record, manifest)
        except ThrFirmwareError as exc:
            _unverified(paths, marker, record, manifest)
            raise ThrFirmwareError(exc.message + " " + next_step(record, manifest)) from exc
    except ThrFirmwareError as exc:
        sys.stderr.write(exc.message + "\n")
        return 1
    _note_outcome(paths, record, manifest, evidence)
    atomic_delete(marker)
    return 0


# ---- the boot unit --------------------------------------------------------------------------------------------------


def rescue_unit_text(paths, bundle: Path, board=THR) -> str:
    from .auto_update import current_user
    record = paths.printer_data_root / THR_RECOVERY_MARKER
    klippy = paths.printer_data_root.parent / "klippy-env/bin/python"
    python = sys.executable or "/usr/bin/python3"
    return (RESCUE_UNIT_MARKER
            + "# Finishes, at boot, a board firmware flash the installer didn't finish, before Klipper starts. Runs only "
            "while its record exists. Installed by Valve Oil.\n"
            "[Unit]\n"
            "Description=Valve Oil board firmware rescue\n"
            "DefaultDependencies=no\n"
            "After=local-fs.target\n"
            "Before=klipper.service vo-screen.service qidi-client.service vo-auto-update.service vo-firmware-update.service\n"
            f"ConditionPathExists={record}\n\n"
            "[Service]\n"
            "Type=oneshot\n"
            f"User={current_user()}\n"
            f"WorkingDirectory={bundle}\n"
            f"Environment=VO_PRINTER_DATA_ROOT={paths.printer_data_root}\n"
            # Reach the board inside its startup window, and give its port, still root's alone, the group udev gives it
            # later in boot.
            f"ExecStartPre=-+/usr/bin/python3 -I -S {CATCH_SCRIPT}{board.catch}\n"
            # The tool next, without the installer's imports.
            f"ExecStart=-{klippy} {bundle / 'scripts/flash_thr_firmware.py'} rescue --record {record} "
            "--printer-idle-confirmed --at-boot\n"
            # The installer last, started as root (+) so it keeps a root helper and needs no password (bootstrap.py).
            f"ExecStart=+{python} -I -S {bundle / 'installer/runtime/bootstrap.py'} thr-rescue --plain\n"
            f"TimeoutStartSec={RESCUE_WAIT_SECONDS}\n\n"
            "[Install]\n"
            "WantedBy=sysinit.target\n")


def generator_text(paths, board=THR) -> str:
    record = paths.printer_data_root / THR_RECOVERY_MARKER
    return ("#!/bin/sh\n" + GENERATOR_MARKER
            + f"# While a {board.name} firmware flash is unfinished, reaches its bootloader inside its startup window, before\n"
            "# any unit starts: the catch, compiled where it could be, holds it until vo-thr-firmware.service joins it.\n"
            "# Once per boot and only in its first 30 seconds, since systemd also runs generators at every daemon-reload,\n"
            "# when Klipper may own the board's port. Installed by Valve Oil.\n"
            f"[ -e '{record}' ] || exit 0\n"
            "[ -e /run/vo-thr-catch.started ] && exit 0\n"
            "read -r up _ < /proc/uptime\n"
            '[ "${up%%.*}" -lt 30 ] || exit 0\n'
            ": > /run/vo-thr-catch.started\n"
            f"if [ -x {CATCH_BINARY} ]; then\n"
            f"  setsid {CATCH_BINARY} --early{board.catch} < /dev/null > /dev/null 2>&1 &\n"
            "else\n"
            f"  setsid /usr/bin/python3 -I -S {CATCH_SCRIPT} --early{board.catch} < /dev/null > /dev/null 2>&1 &\n"
            "fi\n"
            "exit 0\n")


def _catch_build(run, binary: Path) -> str | None:
    """What `binary --check` reports: the sha256 of the source it was built from; None when it doesn't run."""
    try:
        result = run([str(binary), "--check"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def install_catch_binary(paths, bundle, *, run, password, board=THR) -> bool:
    """Compile the catch with the printer's gcc and install it at CATCH_BINARY, unless the one there was built from
    this source. True when it is in place; otherwise none is, and the generator starts vo_thr_catch.py --early."""
    source = bundle / "installer/system/vo_thr_catch.c"
    source_sha256 = hashlib.sha256(source.read_bytes()).hexdigest()
    if _catch_build(run, CATCH_BINARY) == source_sha256:
        return True
    staged = paths.printer_data_root / board.backups / CATCH_BINARY.name
    staged.parent.mkdir(parents=True, exist_ok=True)
    staged.unlink(missing_ok=True)
    try:
        try:
            built = run(["gcc", "-O2", f'-DSOURCE_SHA256="{source_sha256}"', "-o", str(staged), str(source)],
                        capture_output=True, text=True, timeout=120).returncode == 0
        except (OSError, subprocess.SubprocessError):
            built = False
        if built and _catch_build(run, staged) == source_sha256 and not run_sudo(
                ["install", "-m", "0755", str(staged), str(CATCH_BINARY)], run=run, password=password,
                timeout=60).returncode:
            return True
    finally:
        staged.unlink(missing_ok=True)
    # Never leave a catch built from other source for the generator to start.
    run_sudo(["rm", "-f", str(CATCH_BINARY)], run=run, password=password, timeout=60)
    return False


def _install_file(paths, target, text, mode, *, run, password, board=THR, marker="") -> None:
    """Put text at target as root, unless it is there. A file that doesn't start with marker isn't Valve Oil's."""
    try:
        current = target.read_text(encoding="utf-8")
    except OSError:
        current = None
    if current is not None and not current.startswith(marker):
        raise ThrFirmwareError(f"Existing {target} is unrecognized and was preserved; {board.name} firmware was not changed.")
    if current == text:
        return
    staged = paths.printer_data_root / board.backups / target.name
    atomic_write_text(staged, text, mode=0o644)
    try:
        for step in (["mkdir", "-p", str(target.parent)], ["install", "-m", mode, str(staged), str(target)]):
            if run_sudo(step, run=run, password=password, timeout=60).returncode:
                raise ThrFirmwareError(f"Could not install {target}; {board.name} firmware was not changed.")
    finally:
        staged.unlink(missing_ok=True)


def install_rescue_unit(paths, *, run, password, board=THR) -> None:
    from .firmware_update import _settled_bundle
    bundle = _settled_bundle(paths)
    sudo = {"run": run, "password": password}
    root = {**sudo, "board": board}
    _install_file(paths, CATCH_SCRIPT, (bundle / "installer/system/vo_thr_catch.py").read_text(encoding="utf-8"), "0644", **root)
    install_catch_binary(paths, bundle, **root)
    _install_file(paths, GENERATOR, generator_text(paths, board), "0755", marker="#!/bin/sh\n" + GENERATOR_MARKER, **root)
    _install_file(paths, SYSTEMD_DIR / RESCUE_UNIT, rescue_unit_text(paths, bundle, board), "0644", marker=RESCUE_UNIT_MARKER, **root)
    for step in (["systemctl", "daemon-reload"], ["systemctl", "enable", RESCUE_UNIT]):
        if run_sudo(step, timeout=60, **sudo).returncode:
            raise ThrFirmwareError(f"Could not enable {RESCUE_UNIT}; {board.name} firmware was not changed.")
    # Neither install nor systemctl writes through to storage; a power cut after the first erase must find the unit.
    os.sync()


def remove_rescue_unit(*, run, password) -> None:
    """Uninstall: disable and remove the unit, which an uninstall leaves only when no flash record exists."""
    target = SYSTEMD_DIR / RESCUE_UNIT
    try:
        if not target.read_text(encoding="utf-8").startswith(RESCUE_UNIT_MARKER):
            return
    except OSError:
        return
    for step in (["systemctl", "disable", RESCUE_UNIT],
                 ["rm", "-f", str(target), str(CATCH_SCRIPT), str(CATCH_BINARY), str(GENERATOR)],
                 ["systemctl", "daemon-reload"]):
        run_sudo(step, run=run, password=password, timeout=60)


# ---- thr-firmware.sh, and mainboard-firmware.sh on a printer whose mainboard is on a serial port --------------------------


CONFIRMATION = "FLASH"


def _board_version(paths, urlopen, board) -> str | None:
    from .board_firmware import reported_versions
    return reported_versions(paths, {board.kind: board.mcu_object}, urlopen)[board.kind]


def _describe(version: str | None, spec: dict, name: str = "THR") -> str:
    if version is None:
        return "not connected or Klipper not ready"
    if version == spec["patched_version"]:
        return f"Valve Oil's {name} firmware ({version})"
    earlier = {entry["version"] for entry in spec.get("superseded", ())}
    if version in earlier and version != spec["stock_version"]:
        return f"an earlier build of Valve Oil's {name} firmware ({version})"
    if version == spec["stock_version"]:
        if version in earlier:
            # The earlier build of the fix kept QIDI's version; only reading the board tells them apart.
            return ("QIDI's version (" + version + "): QIDI's THR firmware, or the earlier build of the fix, which "
                    "reports the same version; restore reads the board to tell")
        return f"QIDI's {name} firmware ({version})"
    return "firmware Valve Oil doesn't manage (" + version + ")"


def run_thr_firmware(*, paths, reporter, action, input_stream=None, environ=None, run=None,
                     urlopen=urllib.request.urlopen, sleep=time.sleep, clock=time.monotonic, confirmed=False,
                     board=THR) -> int:
    """The board's script: status, install (Valve Oil's firmware), or restore (QIDI's), each write after FLASH.

    confirmed: the operator already chose this by running the uninstall, so no FLASH prompt.

    Restore works on a printer Valve Oil was uninstalled from, from the board's firmware backups or ~/update: the boot
    rescue unit it needs while the write is unfinished is removed again once the board is verified."""
    from .auto_update import LOCK_HELD_ENV
    from scripts.build_box_firmware import board_spec
    from .board_firmware import existing_installation

    run = subprocess.run if run is None else run
    env = {} if environ is None else environ
    try:
        manifest, printer, _ = installed_printer(paths)
    except InstallerError as exc:
        raise ThrFirmwareError(board.label + " firmware needs a supported QIDI firmware: " + exc.message) from exc
    name = board.name
    manifest_path = board_manifest_path(paths.bundle_root, printer, board.kind)
    if manifest_path is None:
        raise ThrFirmwareError(f"Valve Oil doesn't read or flash the {printer.display_name} {name}; it keeps QIDI's "
                               "firmware.")
    spec = board_spec(json.loads((paths.bundle_root / manifest_path).read_text()))
    version = _board_version(paths, urlopen, board)
    reporter.line(f"{board.label}: " + _describe(version, spec, name))
    if action == "status":
        pending = pending_board(paths)
        if pending is not None and pending_step(paths) == _put_back(pending):
            reporter.line(_put_back(pending))
        elif pending is not None:
            reporter.line(f"A {pending.name} firmware flash didn't finish. Turn the printer off and on, or run "
                          f"{pending.script} restore, and it is finished first.")
        elif _unanswered(paths, board) == spec["patched_sha256"]:
            reporter.line(f"Valve Oil's {name} firmware {spec['patched_version']} didn't answer on this board, so installs "
                          f"and updates leave the {name} as it is. To try it again, run {board.script} install.")
        return 0
    if env.get(LOCK_HELD_ENV) == "1":
        raise ThrFirmwareError(board.script[2:-3] + " is not run by automatic updates.")
    def without_valve_oil():
        """Valve Oil isn't installed, so nothing else uses the boot rescue unit a write put in place."""
        if (not existing_installation(paths, manifest) and (SYSTEMD_DIR / RESCUE_UNIT).exists()
                and not (paths.printer_data_root / THR_RECOVERY_MARKER).exists()):
            remove_rescue_unit(run=run, password=authenticate_sudo(run=run, environ=env, reporter=reporter,
                                                                   input_stream=input_stream))

    if version == spec["stock_version" if action == "restore" else "patched_version"] and not (
            action == "restore" and any(entry["version"] == version for entry in spec.get("superseded", ()))):
        reporter.line("Nothing to flash.")
        without_valve_oil()
        return 0
    if version is not None and version not in {spec["stock_version"], spec["patched_version"],
                                               *(entry["version"] for entry in spec.get("superseded", ()))}:
        raise ThrFirmwareError(f"The {name} reports firmware Valve Oil doesn't manage ({version}); {name} firmware was "
                               "not changed.")
    restore = action == "restore"
    reporter.line((f"Restore QIDI's stock {name} firmware" if restore else f"Install Valve Oil's {name} firmware")
                  + ". Klipper and the touchscreen stop for about a minute; the printer can't move or heat until they "
                  "start again.")
    if not confirmed:
        if input_stream is None:
            raise ThrFirmwareError(board.script[2:-3] + " needs an interactive terminal to confirm.")
        reporter.emit_prompt(question=f"Type {CONFIRMATION} to continue", instruction="Anything else cancels.")
        if input_stream.readline().strip() != CONFIRMATION:
            reporter.line(f"Cancelled. {board.label} firmware was not changed.")
            return 1
    seams = dict(environ=env, input_stream=input_stream, run=run, urlopen=urlopen, sleep=sleep, clock=clock)
    outcome = flash_thr_firmware(paths=paths, reporter=reporter, restore=restore, again=True, board=board, **seams)
    without_valve_oil()
    return 0 if outcome in (CURRENT, FLASHED) else 1
