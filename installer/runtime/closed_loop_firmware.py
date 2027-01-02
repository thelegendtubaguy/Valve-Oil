"""The Max 4's closed-loop X/Y motor drivers during a QIDI firmware update (design D13), and Valve Oil's own firmware for
them during an install, update, or uninstall (deliver_driver_firmware, restore_driver_firmware) and, for a driver one of
those left without it, from the hourly update check (finish_driver_firmware).

The drivers are updated with the running Klipper's command and QIDI's image, as QIDI's updater does, before QIDI's
package is installed: `UPGRADE_MOTOR STEPPER=<x|y> FILE=<image>` (Valve Oil's `motor_update`, or QIDI's `upgrade_motor`
on a printer without Valve Oil's Klipper) silences the bus, tells the driver to enter its loader, switches the mainboard to a passthrough at 115200 baud
and sends the image with YMODEM, then waits for the driver to answer again. The G-code returns after about 4 s and
the transfer runs on in Klipper's timers; its progress is `closed_loop <axis>.upgrade_status`.

QIDI's module leaves gaps this code closes (from running QIDI's modules against a simulated mainboard and driver):
it calls any status reply after a transfer a success, so success here also needs the driver to report the target
version; it checks nothing about the file, so the image is checked here, by exact size and SHA-256, immediately before
each send; its hardware gate passes a driver it knows nothing about, so a driver is sent an image only when it reported
QIDI's previous version, hardware "9.1", and an idle state before the first transfer (an unknown driver is retried only
when this run recorded it as admitted); and nothing stops other traffic on the bus, so the caller first stops
Moonraker and the touchscreen and talks to Klipper only through its API socket, and `M84` turns the motors off.
`UPGRADE_MOTOR_V13`, for the other driver family, is never sent.

A transfer run to its end was checked on a Max 4 (both drivers, about 51 s each). After a power
cut partway through one, the driver's loader, which the update never overwrites, waits for an image at each power-on,
since it clears its flag only once it has written a whole one (openspec/observations/qidi-platform.md).

Valve Oil's firmware is QIDI's image with changes and reports QIDI's version. Valve Oil's Klipper, which installs it, tells
the two apart (`valve_oil_firmware`) and keeps every other request off the bus itself, so nothing is stopped for it.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import stat
import subprocess
import time
import urllib.parse
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import printer_disruption, progress, valve_oil_status
from .board_guard import critical_window
from .errors import InstallerError, PrinterStateError
from .fs_atomic import atomic_delete, atomic_write_bytes, atomic_write_text
from .host_reboot import HostRebootError, current_boot_id
from .safety import COMMAND_OBJECTS, command_running, print_in_progress, query_objects
from .update_folder import copy_dir, update_dir

AXES = ("x", "y")
HARDWARE = "9.1"  # what the admitted drivers report: 0x80 | encoder direction << 4 | 1, not a board identity
MAX_TRANSFERS = 3  # per driver per run
START_SECONDS = 6.0  # after the G-code's reply, for the transfer to show as in progress
PREPARE_SECONDS = 25.0  # for a session Klipper shows as started (address, upgrading) to reach in progress
STALL_SECONDS = 25.0  # without progress; QIDI's own timeouts (15-20 s) end a stalled transfer first
AWAIT_SECONDS = 70.0  # waiting for the driver to answer after the image was sent
VERIFY_SECONDS = 45.0  # after QIDI's success, for the driver to report the new version
SETTLE_SECONDS = 45.0  # after Klipper starts, for the drivers to report a version (at least 4 query cycles)
READY_SECONDS = 180.0  # for Klipper to be ready, as after a boot or a FIRMWARE_RESTART
# For the first G-code after Klipper starts: QIDI's start-up macro holds the G-code queue for its Box check and RFID
# read, over a minute with one Box and spools loaded.
QUEUE_SECONDS = 600.0
POLL_SECONDS = 1.0
# In printer_data: the drivers an install or uninstall was writing, kept until both are done, since a driver whose transfer
# was cut short can't say what it is; and the image, while it is sent.
UNFINISHED_FILE = ".vo_motor_driver_firmware.json"
IMAGE_FILE = ".vo_motor_driver_firmware.bin"


class KlipperError(Exception):
    pass


class KlipperClosed(KlipperError):
    """Klipper closed its API socket after the request was written, as it does when it restarts."""


class DriverRefused(Exception):
    """Klipper refused to start a driver's first transfer; nothing was sent to that driver."""

    def __init__(self, axis: str, message: str):
        super().__init__(message)
        self.axis, self.message = axis, message


class DriverUpdateFailed(Exception):
    """A driver could not be updated after it was sent an image; the bus was reset with FIRMWARE_RESTART."""

    def __init__(self, axis: str, message: str):
        super().__init__(message)
        self.axis, self.message = axis, message
        self.reset = False  # FIRMWARE_RESTART reached Klipper afterwards


@dataclass(frozen=True)
class Driver:
    axis: str
    addr: int | None = None
    version: str | None = None  # stepper_version
    hardware: str | None = None  # stepper_hd_version
    version_ok: bool = False
    state: str | None = None  # stepper_state
    upgrading: bool = False  # upgrade_status.is_upgrading
    status: str | None = None  # upgrade_status.status
    percentage: float = 0.0
    ours: bool | None = None  # valve_oil_firmware; None from a Klipper that doesn't tell

    def runs(self, version: str, ours: bool | None) -> bool:
        """`ours`: Valve Oil's firmware (True), QIDI's (False), or whichever reports `version` (None)."""
        return self.version == version and ours in (None, self.ours)

    def describe(self) -> str:
        return (f"{self.axis.upper()} driver reports firmware {self.version or 'unknown'}, hardware "
                f"{self.hardware or 'unknown'}, state {self.state or 'unknown'}")


@dataclass
class ClosedLoopResult:
    changes: bool  # QIDI's target package carries another driver version than the installed firmware's
    target: str | None  # the driver version QIDI's target package carries
    outcome: str  # "unchanged", "current", "flashed", "not_admitted", or "failed"
    drivers: list[dict] = field(default_factory=list)  # each driver as last read
    flashed: list[str] = field(default_factory=list)
    detail: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


# ---- Klipper's API socket -------------------------------------------------------------------------------------------


def klipper_api_path(paths, *, run=subprocess.run) -> Path:
    """The socket the running Klipper serves its API on: its `-a` argument, else Moonraker's `klippy_uds_address`,
    else Moonraker's default."""
    try:
        pid = run(["systemctl", "show", "klipper.service", "--property=MainPID", "--value"], capture_output=True,
                  text=True, timeout=10).stdout.strip()
        arguments = Path(f"/proc/{int(pid)}/cmdline").read_bytes().split(b"\0") if pid and pid != "0" else []
    except (OSError, ValueError, subprocess.SubprocessError):
        arguments = []
    for index, argument in enumerate(arguments):
        text = argument.decode(errors="replace")
        if text in ("-a", "--api-server") and index + 1 < len(arguments):
            return Path(arguments[index + 1].decode(errors="replace"))
        if text.startswith("--api-server="):
            return Path(text.split("=", 1)[1])
    try:
        conf = (paths.config_root / "moonraker.conf").read_text(encoding="utf-8", errors="replace")
        match = re.search(r"^\s*klippy_uds_address\s*[:=]\s*(\S+)", conf, re.M)
        if match:
            return Path(os.path.expanduser(match.group(1)))
    except OSError:
        pass
    return paths.printer_data_root / "comms/klippy.sock"


class KlipperAPI:
    """Klipper's API socket, as Moonraker talks to it: one JSON request at a time, each ended by 0x03. Console
    output Klipper sends meanwhile is kept, so a refusal can be read."""

    def __init__(self, path: Path, *, timeout: float = 10.0):
        self.path, self.timeout = Path(path), timeout
        self.sock = None
        self.buffer = b""
        self.next_id = 0
        self.output: list[str] = []

    def connect(self) -> None:
        self.close()
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        try:
            sock.connect(str(self.path))
        except OSError:
            sock.close()
            raise
        self.sock, self.buffer = sock, b""
        self.call("gcode/subscribe_output", {"response_template": {"vo": "output"}})

    def close(self) -> None:
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None

    def call(self, method: str, params: dict | None = None, *, timeout: float | None = None):
        if self.sock is None:
            raise KlipperError("not connected to Klipper")
        self.next_id += 1
        request_id = self.next_id
        written = False
        try:
            self.sock.sendall(json.dumps({"id": request_id, "method": method, "params": params or {}}).encode()
                              + b"\x03")
            written = True
            deadline = time.monotonic() + (timeout or self.timeout)
            while True:
                while b"\x03" not in self.buffer:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise KlipperError(f"Klipper didn't answer {method}")
                    self.sock.settimeout(remaining)
                    data = self.sock.recv(65536)
                    if not data:
                        self.close()
                        raise KlipperClosed("Klipper closed its API socket")
                    self.buffer += data
                raw, self.buffer = self.buffer.split(b"\x03", 1)
                message = json.loads(raw)
                if message.get("id") == request_id:
                    if "error" in message:
                        error = message["error"]
                        raise KlipperError(error.get("message") if isinstance(error, dict) else str(error))
                    return message.get("result")
                params = message.get("params")
                if isinstance(params, dict) and isinstance(params.get("response"), str):
                    self.output.append(params["response"])
        except (OSError, ValueError) as exc:
            self.close()
            if written and isinstance(exc, ConnectionError):
                raise KlipperClosed(f"Klipper closed its API socket: {exc}") from exc
            raise KlipperError(f"Klipper's API socket failed: {exc}") from exc

    def state(self) -> str | None:
        try:
            return (self.call("info") or {}).get("state")
        except KlipperError:
            return None

    def query(self, *names: str) -> dict:
        result = self.call("objects/query", {"objects": {name: None for name in names}})
        return (result or {}).get("status") or {}

    def gcode(self, script: str, *, timeout: float = 60.0) -> None:
        self.call("gcode/script", {"script": script}, timeout=timeout)

    def wait_ready(self, *, sleep, clock, seconds: float = READY_SECONDS) -> bool:
        deadline = clock() + seconds
        while True:
            if self.sock is None:
                try:
                    self.connect()
                except (OSError, KlipperError):
                    pass
            if self.sock is not None and self.state() == "ready":
                return True
            if clock() >= deadline:
                return False
            sleep(1.0)

    def firmware_restart(self, *, sleep, clock, seconds: float = 60.0) -> bool:
        """Send FIRMWARE_RESTART, which resets the mainboard and so takes it out of the driver passthrough whatever
        happened, reconnecting first when the socket was lost; then wait for Klipper to be ready. Returns whether
        Klipper took the command: it answered, or closed its socket after it as it restarted. A refusal, a timeout,
        or no socket is tried again (a second reset is harmless) until `seconds` have passed."""
        deadline = clock() + seconds
        sent = False
        while True:
            if self.sock is None:
                try:
                    self.connect()
                except (OSError, KlipperError):
                    pass
            if self.sock is not None:
                try:
                    # Raises ActivePrintError during a print, which no retry changes.
                    self.gcode(printer_disruption.firmware_restart_script(self), timeout=15)
                    sent = True
                except KlipperClosed:
                    sent = True
                except (KlipperError, PrinterStateError):
                    pass
            if sent or clock() >= deadline:
                break
            sleep(1.0)
        self.close()
        if sent:
            sleep(2.0)
            self.wait_ready(sleep=sleep, clock=clock)
        return sent


# ---- reading the printer --------------------------------------------------------------------------------------------


def idle_blocker(api: KlipperAPI) -> str | None:
    """Why the drivers can't be updated now, as a status-file blocker code, or None: Klipper must be ready, with no
    print running or paused, no command running, and every heater target 0."""
    if api.state() != "ready":
        return "printer_state_unknown"
    try:
        status = api.query("print_stats", "virtual_sdcard", "pause_resume", *COMMAND_OBJECTS, "heaters")
        if print_in_progress(status) or (status.get("pause_resume") or {}).get(
                "is_paused"):
            return "printing"
        if command_running(status):
            return "klipper_busy"
        # Klipper has no heaters object on a machine without heaters.
        heaters = (status.get("heaters") or {}).get("available_heaters") or []
        targets = api.query(*heaters) if heaters else {}
        if any(float((targets.get(name) or {}).get("target") or 0) != 0 for name in heaters):
            return "heaters_on"
    except (KlipperError, PrinterStateError, KeyError, TypeError, ValueError):
        return "printer_state_unknown"
    return None


def read_drivers(api: KlipperAPI) -> tuple[dict[str, Driver], tuple[int, ...]]:
    status = api.query(*(f"closed_loop {axis}" for axis in AXES), "cl_interface")
    drivers = {}
    for axis in AXES:
        raw = status.get(f"closed_loop {axis}") or {}
        upgrade = raw.get("upgrade_status") or {}
        drivers[axis] = Driver(
            axis=axis, addr=raw.get("stepper_addr") if isinstance(raw.get("stepper_addr"), int) else None,
            version=_text(raw.get("stepper_version")), hardware=_text(raw.get("stepper_hd_version")),
            version_ok=raw.get("version_ok") is True, state=_text(raw.get("stepper_state")),
            upgrading=upgrade.get("is_upgrading") is True, status=_text(upgrade.get("status")),
            percentage=float(upgrade.get("percentage") or 0), ours=raw.get("valve_oil_firmware"))
    upgrading = (status.get("cl_interface") or {}).get("upgrading_addrs") or ()
    return drivers, tuple(addr for addr in upgrading if isinstance(addr, int))


def reported_versions(moonraker_url: str, *, urlopen) -> tuple[str | None, ...] | None:
    """The drivers' versions as Klipper reports them through Moonraker (read only, for the status), or None when they
    can't be read."""
    parts = urllib.parse.urlsplit(moonraker_url)
    prefix = parts.path.removesuffix("/printer/objects/query")
    query = "&".join(urllib.parse.quote(f"closed_loop {axis}") + "=stepper_version" for axis in AXES)
    url = urllib.parse.urlunsplit((parts.scheme, parts.netloc, f"{prefix}/printer/objects/query", query, ""))
    try:
        with urlopen(url, timeout=10) as response:
            status = json.loads(response.read().decode("utf-8"))["result"]["status"]
        return tuple(_text((status.get(f"closed_loop {axis}") or {}).get("stepper_version")) for axis in AXES)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def verify_image(path: Path, *, size: int, sha256: str) -> None:
    """The image is a regular, readable file of exactly the pinned size and SHA-256, at a path that goes into a G-code
    line as it is, or this raises: QIDI's module sends whatever it is given, and a path it can't read stops Klipper
    with the bus left in upgrade mode."""
    if not str(path).isprintable() or any(character.isspace() or character in ";#\"'*" for character in str(path)):
        raise ValueError(f"the driver image's path {str(path)!r} can't go into a G-code command")
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_size != size:
        raise ValueError(f"the driver image {path.name} is not the pinned file")
    with open(path, "rb") as handle:
        if hashlib.sha256(handle.read()).hexdigest() != sha256:
            raise ValueError(f"the driver image {path.name} doesn't match its pinned SHA-256")


# ---- the update ---------------------------------------------------------------------------------------------------


def update_drivers(*, api: KlipperAPI, image: Path, size: int, sha256: str, target: str, previous: tuple[str, ...],
                   state: dict, attempt: str, save, reporter, sleep, clock, ours: bool | None = None) -> ClosedLoopResult:
    """Bring both drivers to `target`, X then Y, from a version in `previous`. `ours` is as for Driver.runs.

    `state` is kept in the pending record and saved with `save()` before every send: which drivers were admitted and
    what they reported, how many transfers each had in this attempt of the run, which are verified. A resumed run
    passes it back. `unfinished` in it has what earlier runs admitted and didn't finish, which admits a driver that
    answers nothing now. Returns "not_admitted" (nothing sent to either driver) when a driver is not exactly as expected.
    Raises DriverUpdateFailed when a driver that was sent an image can't be verified, or anything goes wrong once one
    was, after FIRMWARE_RESTART was sent to reset the bus (`reset` says whether Klipper took it); the other driver is
    not touched. Before anything was sent, a problem is raised as it is.
    """
    try:
        return _update(api=api, image=image, size=size, sha256=sha256, target=target, previous=previous, state=state,
                       attempt=attempt, save=save, reporter=reporter, sleep=sleep, clock=clock, ours=ours)
    except DriverUpdateFailed as failed:
        failed.reset = api.firmware_restart(sleep=sleep, clock=clock)
        raise
    except Exception as exc:  # noqa: BLE001 - once a driver was sent an image, every way out resets the bus
        if not state.get("sent"):
            raise
        axis = (state.get("sending") or {}).get("axis") or state.get("axis") or "?"
        failed = DriverUpdateFailed(axis, str(getattr(exc, "message", None) or exc) or type(exc).__name__)
        failed.reset = api.firmware_restart(sleep=sleep, clock=clock)
        raise failed from exc


def _update(*, api, image, size, sha256, target, previous, state, attempt, save, reporter, sleep, clock, ours):
    result = ClosedLoopResult(changes=True, target=target, outcome="current")
    # Right after Klipper starts a healthy driver reports no version for a few seconds: wait for one before deciding.
    drivers, upgrading = _settled(api, AXES, sleep=sleep, clock=clock)
    result.drivers = [asdict(driver) for driver in drivers.values()]
    if state.get("attempt") != attempt:
        state.update(attempt=attempt, transfers={})
    admitted = state.get("admitted")
    if admitted is None:
        # First look, before anything is sent: both drivers exactly as expected, or neither is touched.
        admitted, refusals = {}, []
        for axis, driver in drivers.items():
            if driver.runs(target, ours):
                continue
            if (driver.version in previous and driver.hardware == HARDWARE and driver.version_ok
                    and driver.state == "idle" and not driver.upgrading and not upgrading):
                admitted[axis] = {"version": driver.version, "hardware": driver.hardware, "addr": driver.addr}
            elif driver.version is None and not upgrading and axis in state.get("unfinished", {}):
                admitted[axis] = state["unfinished"][axis]
            else:
                refusals.append(driver.describe())
        if refusals:
            result.outcome = "not_admitted"
            result.detail = "; ".join(refusals)
            return result
        state.update(admitted=admitted, verified=[], sent=False)
        save()
    verified = state.setdefault("verified", [])
    for axis in AXES:
        if axis not in admitted or axis in verified:
            continue
        driver = drivers[axis]
        if driver.runs(target, ours) and driver.version_ok and driver.state == "idle":
            verified.append(axis)  # a resumed run finds it already done
            save()
            continue
        if driver.version not in (*previous, None) or (driver.version is not None and driver.hardware != HARDWARE):
            if not state.get("sent"):
                result.outcome, result.detail = "not_admitted", driver.describe()
                return result
            # After a transfer this run started, a driver reporting anything else is left for an operator.
            raise DriverUpdateFailed(axis, driver.describe() + ", which this update didn't expect")
        state["axis"] = axis
        try:
            _flash(api, axis, admitted[axis], image=image, size=size, sha256=sha256, target=target, state=state,
                   save=save, reporter=reporter, sleep=sleep, clock=clock, ours=ours)
        except DriverRefused as refused:
            # Nothing reached this driver; it and any driver after it keep their firmware.
            result.outcome = "flashed" if verified else "not_admitted"
            result.detail = refused.message
            result.drivers = [asdict(driver) for driver in read_drivers(api)[0].values()]
            return result
        verified.append(axis)
        result.flashed.append(axis)
        save()
        drivers, _ = read_drivers(api)
    result.drivers = [asdict(driver) for driver in read_drivers(api)[0].values()]
    result.outcome = "flashed" if result.flashed or state.get("sent") else "current"
    return result


def _settle_seconds(api) -> float:
    """SETTLE_SECONDS, or four of the drivers' configured query cycles when that is longer."""
    try:
        settings = (api.call("objects/query", {"objects": {"configfile": ["settings"]}}) or {})["status"]
        cycles = [float(settings["configfile"]["settings"].get(f"closed_loop {axis}", {}).get("query_cycle") or 0)
                  for axis in AXES]
        return max(SETTLE_SECONDS, 4 * max(cycles) + 5)
    except (KlipperError, KeyError, TypeError, ValueError, AttributeError):
        return SETTLE_SECONDS


def _settled(api, axes, *, sleep, clock):
    """The drivers once each of `axes` reports a version, or as they are after the settle time: only then does a
    driver without a version count as silent."""
    deadline = None
    while True:
        drivers, upgrading = read_drivers(api)
        if all(drivers[axis].version is not None for axis in axes):
            return drivers, upgrading
        deadline = deadline if deadline is not None else clock() + _settle_seconds(api)
        if clock() >= deadline:
            return drivers, upgrading
        sleep(POLL_SECONDS)


def _flash(api, axis, identity, *, image, size, sha256, target, state, save, reporter, sleep, clock, ours) -> None:
    """Up to MAX_TRANSFERS transfers of the image to one driver, until it is verified. A problem before a send is raised
    as it is (update_drivers decides what it means); a failed transfer is followed by the next, or DriverUpdateFailed."""
    transfers = state.setdefault("transfers", {})
    name = target if ours is None else "Valve Oil's firmware" if ours else f"QIDI's firmware {target}"
    reason = ""
    retry = False
    while transfers.get(axis, 0) < MAX_TRANSFERS:
        if api.state() != "ready" and not api.wait_ready(sleep=sleep, clock=clock):
            raise KlipperError("Klipper didn't become ready")
        if retry:
            # A transfer that looked failed may still have taken; don't send the image again to a driver on target.
            driver = _settled(api, (axis,), sleep=sleep, clock=clock)[0][axis]
            if driver.runs(target, ours) and driver.version_ok and driver.state == "idle":
                state.pop("sending", None)
                save()
                reporter.line(f"  The {axis.upper()} motor driver runs {name}.")
                return
        verify_image(image, size=size, sha256=sha256)
        drivers, upgrading = read_drivers(api)
        if upgrading:
            raise KlipperError("a driver update was already running in Klipper")
        if not state.get("motors_off"):
            # The driver resets into its loader with the motor outputs off; nothing may hold or move X/Y meanwhile.
            api.gcode("M84", timeout=QUEUE_SECONDS)
            state["motors_off"] = True
        touched = state.setdefault("touched", [])
        # A transfer cut short by a power loss left `sending` behind: that driver may be partly written.
        if (state.get("sending") or {}).get("axis") == axis and axis not in touched:
            touched.append(axis)
        transfers[axis] = transfers.get(axis, 0) + 1
        state.update(sent=True, sending={"axis": axis, "reported": asdict(drivers[axis]), "identity": identity})
        save()
        reporter.line(f"  Updating the {axis.upper()} motor driver to {name} (transfer {transfers[axis]} of "
                      f"{MAX_TRANSFERS})...")
        output = len(api.output)
        try:
            api.gcode(f"UPGRADE_MOTOR STEPPER={axis} FILE={image}", timeout=60)
            outcome, reason = _watch(api, axis, identity.get("addr"), target, sleep=sleep, clock=clock, ours=ours)
        except KlipperError as exc:
            # No answer, or a lost socket: the command may have started a transfer, so it counts as one.
            outcome, reason = "failed", str(exc)
        if outcome == "refused":
            transfers[axis] -= 1
            refusal = " ".join(api.output[output:]).strip() or reason
            reason = f"Klipper refused the update: {refusal}"
            if axis not in touched:
                state["sent"] = bool(touched)
                state.pop("sending", None)
                save()
                raise DriverRefused(axis, f"The {axis.upper()} motor driver was not updated: {reason}")
            break
        if axis not in touched:
            touched.append(axis)
        if outcome == "success":
            state.pop("sending", None)
            save()
            reporter.line(f"  The {axis.upper()} motor driver runs {name}.")
            return
        reporter.line(f"  The {axis.upper()} motor driver update didn't finish: {reason}.")
        retry = True
        # The next transfer needs QIDI's session over and Klipper ready; a reset clears whatever is left.
        if not _session_over(api, sleep=sleep, clock=clock) or api.state() != "ready":
            if not api.firmware_restart(sleep=sleep, clock=clock):
                reason = f"{reason}; Klipper didn't take FIRMWARE_RESTART"
                break
        save()
    raise DriverUpdateFailed(axis, f"the {axis.upper()} motor driver could not be updated ({reason})")


def _session_over(api, *, sleep, clock, seconds: float = 30.0) -> bool:
    deadline = clock() + seconds
    while True:
        try:
            if not read_drivers(api)[1]:
                return True
        except KlipperError:
            return False
        if clock() >= deadline:
            return False
        sleep(POLL_SECONDS)


def _watch(api, axis, addr, target, *, sleep, clock, ours) -> tuple[str, str]:
    """("success" | "refused" | "failed", why). Only a transfer seen in progress in this attempt counts, as QIDI's
    status keeps "success" and "timeout" from earlier ones; success needs the driver to report `target`. "refused"
    needs every read to show no session at all; one Klipper shows as started (the driver's address on the bus's
    upgrading list, the driver upgrading) is watched as a transfer and can only fail."""
    started = clock()
    seen = session = False
    best, last_change, waiting_since = -1.0, clock(), None
    while True:
        if api.state() != "ready":
            return "failed", "Klipper stopped during the transfer"
        drivers, upgrading = read_drivers(api)
        driver = drivers[axis]
        if not seen:
            if driver.status == "in_progress" and (addr is None or addr in upgrading):
                seen, last_change = True, clock()
            else:
                session = session or bool(upgrading) or driver.upgrading or driver.state == "upgrading"
                if session and clock() - started > PREPARE_SECONDS:
                    return "failed", "the transfer started but never showed progress"
                if not session and clock() - started > START_SECONDS:
                    return "refused", "the transfer didn't start"
                sleep(0.25)
                continue
        if driver.status == "success" and not driver.upgrading:
            break
        if driver.status not in ("in_progress", "await_motor_status") or not driver.upgrading:
            return "failed", f"Klipper reported {driver.status}"
        if driver.percentage > best:
            best, last_change = driver.percentage, clock()
        if driver.status == "await_motor_status":
            waiting_since = waiting_since or clock()
            if clock() - waiting_since > AWAIT_SECONDS:
                return "failed", "the driver didn't answer after the transfer"
        elif clock() - last_change > STALL_SECONDS:
            return "failed", f"no progress at {best:.0f}%"
        sleep(POLL_SECONDS)
    deadline = clock() + VERIFY_SECONDS
    while True:
        driver = read_drivers(api)[0][axis]
        if driver.runs(target, ours) and driver.version_ok and driver.state == "idle":
            return "success", ""
        if clock() >= deadline:
            return "failed", f"after the transfer the driver reports {driver.version or 'no firmware version'}"
        sleep(POLL_SECONDS)


def _text(value) -> str | None:
    return value if isinstance(value, str) and value else None


# ---- Valve Oil's own firmware -----------------------------------------------------------------------------------------


def deliver_driver_firmware(*, paths, reporter, printer, dry_run=False, run=None, urlopen, sleep, clock) -> str | None:
    """The last of an install's or update's boards: Valve Oil's firmware on both motor drivers of a printer whose QIDI
    firmware carries the image it is made from. It never raises: what stood in the way is said and returned, and the next
    install or update tries again."""
    failed = None
    try:
        build = _build_for(printer)
        if build is None:
            return None
        if dry_run:
            reporter.line("Board firmware dry-run: the X and Y motor drivers would get Valve Oil's firmware if they "
                          "don't have it. No board or service was touched.")
            return None
        try:
            if not _write_both(True, build, paths=paths, reporter=reporter, run=run, urlopen=urlopen, sleep=sleep,
                               clock=clock):
                return None
        except DriverUpdateFailed as exc:
            failed = _failure(exc, "installer")
            reporter.line(failed)
        # An automatic update has nobody reading its output.
        valve_oil_status.record_boards(paths, (valve_oil_status.BoardStatus(
            id="closed_loop", state=valve_oil_status.NEEDS_IMAGE if failed else valve_oil_status.CURRENT,
            firmware=None if failed else build["stock_version"], pinned=build["stock_version"], detail=failed,
            checked_at=valve_oil_status.now()),))
    except Exception as exc:  # noqa: BLE001 - the install is done, and no driver is left on part of an image
        failed = (f"Valve Oil's firmware isn't on both the X and Y motor drivers. {_reason(exc)} The next install or "
                  "update tries again.")
        reporter.line(failed)
    return failed


def finish_driver_firmware(*, paths, reporter, run=None, urlopen, sleep, clock) -> None:
    """The hourly update check's: a driver that a power cut or a failed write left waiting for its image gets it once the
    printer is idle, since X and Y don't home until then. Automatic updates may be off and the update window closed, as
    for a THR flash, which the printer finishes as it starts (vo-thr-firmware.service). Not again in a boot that sent a
    driver an image already, so one that takes none doesn't hold up prints every hour."""
    from .board_images import installed_printer
    from .firmware_update import printer_blockers

    record = paths.printer_data_root / UNFINISHED_FILE
    if not _unfinished(paths):
        forget_unfinished(paths)
        return
    tried = json.loads(record.read_text(encoding="utf-8")).get("boot")
    if (tried is not None and tried == _boot(paths)) or paths.recovery_sentinel_path.exists():
        return
    blockers = printer_blockers(paths, urlopen=urlopen)
    if blockers:
        reporter.line(f"A motor driver waits for its firmware, which can't be written now because {blockers[0].message}.")
        return
    _, printer, _ = installed_printer(paths)
    status = valve_oil_status.begin_run(paths, kind="automatic", step="boards", step_label="Updating the board firmware")
    problem = deliver_driver_firmware(paths=paths, reporter=reporter, printer=printer, run=run, urlopen=urlopen,
                                      sleep=sleep, clock=clock)
    valve_oil_status.finish_run(
        paths, status.id, state=valve_oil_status.SUCCEEDED if problem is None else valve_oil_status.FAILED,
        message=problem or "The X and Y motor drivers have their firmware.")


def restore_driver_firmware(*, paths, reporter, printer, run, urlopen, sleep, clock) -> None:
    """An uninstall's first board, while Valve Oil's Klipper still runs: QIDI's firmware on each driver that has Valve
    Oil's or was left waiting for an image. Raises only when a driver is left waiting for one, or can't be verified after it
    was sent one, which stops the uninstall: nothing of QIDI's would write it."""
    build = _build_for(printer)
    if build is None:
        return
    reported = [driver.get("valve_oil_firmware") for driver in _reported(paths, urlopen)]
    if not any(reported) and not _unfinished(paths):
        if None in reported:
            reporter.line("The X and Y motor drivers didn't report their firmware to Klipper, so it was not checked.")
        forget_unfinished(paths)
        return
    try:
        _write_both(False, build, paths=paths, reporter=reporter, run=run, urlopen=urlopen, sleep=sleep, clock=clock)
    except DriverUpdateFailed as exc:
        raise InstallerError(_failure(exc, "uninstaller") + " Nothing was uninstalled.") from exc
    except Exception as exc:  # noqa: BLE001 - nothing more was sent to a driver
        waiting = [axis.upper() for axis, driver in zip(AXES, _reported(paths, urlopen))
                   if driver and not driver.get("stepper_version") and axis in _unfinished(paths)]
        if waiting:
            raise InstallerError(f"The {' and '.join(waiting)} motor driver still needs its firmware. {_reason(exc)} "
                                 "Nothing was uninstalled.") from exc
        reporter.line(f"QIDI's firmware isn't back on both the X and Y motor drivers. {_reason(exc)} They work with "
                      "QIDI's Klipper as they are. To put it back later, install Valve Oil and uninstall it again.")


def _build_for(printer) -> dict | None:
    """What makes Valve Oil's image from QIDI's, on a printer whose target firmware carries that image."""
    from scripts.build_max4_driver_firmware import MANIFEST

    build = json.loads(MANIFEST.read_text(encoding="utf-8"))["driver"]
    pin = printer.target_firmware.closed_loop_image
    return build if pin is not None and pin.sha256 == build["stock_sha256"] else None


def _write_both(ours: bool, build: dict, **options) -> bool:
    """Both drivers to Valve Oil's image or QIDI's. Returns whether one needed it. Raises DriverUpdateFailed as
    update_drivers does, and anything else when no driver was left on part of an image by this run."""
    wrote = _write_needed(ours, build, **options)
    forget_unfinished(options["paths"])
    return wrote


def forget_unfinished(paths) -> None:
    """Both drivers run one whole image: nothing is left of this run, or of one a power cut ended after its last write."""
    for name in (UNFINISHED_FILE, IMAGE_FILE):
        atomic_delete(paths.printer_data_root / name)


def _write_needed(ours: bool, build: dict, *, paths, reporter, run, urlopen, sleep, clock) -> bool:
    from scripts.build_max4_driver_firmware import patch_driver

    from .thr_firmware import wait_for_thr_printer_ready

    version = build["stock_version"]
    record, image = paths.printer_data_root / UNFINISHED_FILE, paths.printer_data_root / IMAGE_FILE
    if all(driver.get("stepper_version") == version and driver.get("valve_oil_firmware") is ours
           for driver in _reported(paths, urlopen)):
        return False
    stopped = wait_for_thr_printer_ready(paths, urlopen=urlopen, sleep=sleep, clock=clock, reporter=reporter,
                                         subject="Motor driver firmware", stopped_ok=True)
    if stopped:
        raise InstallerError(f'Klipper has stopped with "{stopped}".')
    if any("valve_oil_firmware" not in driver for driver in _reported(paths, urlopen)):
        raise InstallerError("Valve Oil's Klipper isn't running yet.")
    api = KlipperAPI(klipper_api_path(paths, run=run or subprocess.run))
    state, boot = {"unfinished": _unfinished(paths), "motors_off": True}, _boot(paths)
    try:
        if not api.wait_ready(sleep=sleep, clock=clock, seconds=PREPARE_SECONDS):
            raise InstallerError("Klipper didn't answer.")
        drivers, _ = _settled(api, AXES, sleep=sleep, clock=clock)
        if all(driver.runs(version, ours) for driver in drivers.values()):
            return False
        stock = _stock_image(paths, build)
        if stock is None:
            raise InstallerError(f"QIDI's firmware {version} for them isn't in {update_dir(paths)}.")
        data = patch_driver(stock, {"driver": build}) if ours else stock
        # Ctrl-C would end the installer with a driver half written, and the next run might restart Klipper over it.
        with critical_window(reporter, "The motor drivers are getting their firmware, so Ctrl-C is ignored until they have "
                             "it. Keep the printer powered on.") as reporter:
            blocker = idle_blocker(api)
            if blocker is not None:
                raise InstallerError(f"Nothing was written, because {valve_oil_status.BLOCKERS[blocker]}.")
            progress.step(progress.BOARDS, reporter)
            reporter.line("Writing the X and Y motor drivers' firmware, about a minute each. Keep the printer powered on.")
            atomic_write_bytes(image, data, mode=0o644)
            _motors_off(api, sleep=sleep, clock=clock)
            result = update_drivers(
                api=api, image=image, size=len(data), sha256=hashlib.sha256(data).hexdigest(), target=version,
                previous=(version,), state=state, attempt="", ours=ours, reporter=reporter, sleep=sleep, clock=clock,
                save=lambda: atomic_write_text(record, json.dumps(
                    {"admitted": state["admitted"], "verified": state["verified"], "boot": boot}) + "\n", mode=0o600))
            if not all(driver["version"] == version and driver["ours"] is ours for driver in result.drivers):
                raise InstallerError(result.detail)
            reporter.line("The X and Y motor drivers are done. Home the printer before you move it.")
            return True
    finally:
        api.close()
        atomic_delete(image)


def _motors_off(api, *, sleep, clock) -> None:
    """M84, and the wait for the drivers to report it: one whose motor is on isn't idle, and isn't admitted."""
    api.gcode("M84", timeout=QUEUE_SECONDS)
    deadline = clock() + _settle_seconds(api)
    while any(driver.state == "running" for driver in read_drivers(api)[0].values()) and clock() < deadline:
        sleep(POLL_SECONDS)


def _reported(paths, urlopen) -> list[dict]:
    """Each driver as Klipper reports it through Moonraker, empty when it can't be read."""
    try:
        status = query_objects(paths.moonraker_url, tuple(f"closed_loop {axis}" for axis in AXES), urlopen=urlopen)
    except PrinterStateError:
        status = {}
    return [status.get(f"closed_loop {axis}") or {} for axis in AXES]


def _unfinished(paths) -> dict:
    """What each driver that an earlier run admitted and didn't verify was then."""
    try:
        kept = json.loads((paths.printer_data_root / UNFINISHED_FILE).read_text(encoding="utf-8"))
        return {axis: dict(identity) for axis, identity in kept["admitted"].items() if axis not in kept["verified"]}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def _boot(paths) -> str | None:
    try:
        return current_boot_id(paths)
    except HostRebootError:
        return None


def _stock_image(paths, build: dict) -> bytes | None:
    """QIDI's image, by its hash, from QIDI's update folder or the copy Valve Oil keeps of it."""
    for folder in (update_dir(paths), copy_dir(paths)):
        try:
            for path in sorted(folder.iterdir()):
                if path.is_file() and path.stat().st_size == build["size"]:
                    data = path.read_bytes()
                    if hashlib.sha256(data).hexdigest() == build["stock_sha256"]:
                        return data
        except OSError:
            continue
    return None


def _failure(exc: DriverUpdateFailed, program: str) -> str:
    text = f"{exc.message[:1].upper()}{exc.message[1:]}. X and Y may not home until it has its firmware."
    if program == "installer":
        return (f"{text} Turn the printer off and on again and leave it idle, and Valve Oil tries again after about 5 minutes. "
                "If that fails too, run the installer again.")
    power = "" if exc.reset else " Turn the printer off and on again first."
    return f"{text}{power} Run the {program} again while the printer is idle."


def _reason(exc: Exception) -> str:
    return (str(exc) or type(exc).__name__).rstrip(".") + "."
