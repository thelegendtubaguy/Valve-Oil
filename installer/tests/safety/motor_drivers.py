"""The Max 4's two closed-loop motor drivers, as the crash check has them, and the Klipper they are reached through.

Each driver is a file in `drivers/` under the printer's root that holds the image it runs, so the power-loss rule keeps
what was written and a start state copies the drivers with the rest. `UPGRADE_MOTOR` erases the driver and returns; the
image is in once Klipper's status has been read twice more. A power cut before that leaves the file empty: a driver that
waits in its loader for a whole image and answers nothing, in every boot, until it gets one."""
from __future__ import annotations

import hashlib
import os
import urllib.parse
from pathlib import Path
from unittest import mock

from installer.runtime import closed_loop_firmware
from installer.tests.helpers import _JsonResponse

FOLDER = "drivers"
VERSION = "03.01.10.15"
# QIDI's image as the stand-in of its package holds it (start_states.qidi_package), and Valve Oil's made from it.
QIDIS = f"QIDI's CLOSED_LOOP_MOTOR image {VERSION}\n".encode("utf-8")
OURS = b"V" + QIDIS[1:]
BUILD = {"stock_version": VERSION, "size": len(QIDIS), "stock_sha256": hashlib.sha256(QIDIS).hexdigest(),
         "patched_sha256": hashlib.sha256(OURS).hexdigest(),
         "changes": [{"offset": "0x0", "xor": bytes([QIDIS[0] ^ OURS[0]]).hex()}]}
ADDRESSES = {"x": 1, "y": 3}
# Valve Oil's Klipper, which tells whose firmware a driver runs. QIDI's doesn't.
VALVE_OIL_KLIPPER = "home/qidi/vo-klipper"


def build(root: Path) -> None:
    """Both drivers with QIDI's firmware, as the printer is shipped."""
    (root / FOLDER).mkdir(exist_ok=True)
    for axis in ADDRESSES:
        (root / FOLDER / axis).write_bytes(QIDIS)


def patches() -> list:
    return [mock.patch.object(closed_loop_firmware, "KlipperAPI", Klipper),
            mock.patch.object(closed_loop_firmware, "_build_for", lambda printer: BUILD)]


def silent(root: Path) -> list[str]:
    """The drivers that hold no whole image."""
    return [axis for axis in ADDRESSES if (root / FOLDER).is_dir()
            and (root / FOLDER / axis).read_bytes() not in (QIDIS, OURS)]


def _write(path: Path, data: bytes) -> None:
    with open(path, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


class Klipper(closed_loop_firmware.KlipperAPI):
    """Klipper's API socket, answered in this process for the printer whose run is going (`root`, scenarios.Run)."""

    root: Path

    def __init__(self, path: Path, **options) -> None:
        super().__init__(path, **options)
        self.transfer: list | None = None  # the axis, its image, and how often Klipper's status was read since

    def connect(self) -> None:
        self.sock = True

    def close(self) -> None:
        self.sock = None

    def call(self, method, params=None, *, timeout=None):
        if method == "info":
            return {"state": "ready"}
        if method == "objects/query":
            return {"status": {name: self._object(name) for name in params["objects"]}}
        words = params["script"].split()
        if words[0] == "UPGRADE_MOTOR":
            given = dict(word.split("=", 1) for word in words[1:])
            self.transfer = [given["STEPPER"], Path(given["FILE"]).read_bytes(), 0]
            _write(self.root / FOLDER / self.transfer[0], b"")
        return {}

    def _object(self, name: str) -> dict:
        kind, _, axis = name.partition(" ")
        if kind == "cl_interface":
            return {"upgrading_addrs": [ADDRESSES[self.transfer[0]]] if self.transfer else []}
        if kind == "closed_loop":
            return driver(self.root, axis, self._upgrade(axis))
        return {"print_stats": {"state": "standby"}, "virtual_sdcard": {"is_active": False},
                "heaters": {"available_heaters": []}}.get(name, {})

    def _upgrade(self, axis: str) -> dict:
        if self.transfer is None or self.transfer[0] != axis:
            return {"is_upgrading": False, "status": "success", "percentage": 100.0}
        self.transfer[2] += 1
        if self.transfer[2] > 2:
            _write(self.root / FOLDER / axis, self.transfer[1])
            self.transfer = None
            return self._upgrade(axis)
        return {"is_upgrading": True, "status": "in_progress", "percentage": 50.0}


def driver(root: Path, axis: str, upgrade: dict) -> dict:
    """`closed_loop <axis>` in Klipper's status."""
    image = (root / FOLDER / axis).read_bytes()
    runs = image in (QIDIS, OURS)
    status = {"stepper_addr": ADDRESSES[axis], "stepper_version": VERSION if runs else None,
              "stepper_hd_version": closed_loop_firmware.HARDWARE if runs else None, "version_ok": runs,
              "stepper_state": "idle" if runs else "not ready", "upgrade_status": upgrade}
    if (root / VALVE_OIL_KLIPPER).is_dir():
        status["valve_oil_firmware"] = image == OURS
    return status


def moonraker(root: Path, urlopen):
    """Moonraker's stand-in, with the drivers in Klipper's status."""
    def answer(request, *args, **kwargs):
        url = request if isinstance(request, str) else request.full_url
        names = [urllib.parse.unquote(name) for name in urllib.parse.urlsplit(url).query.split("&")]
        if all(name.startswith("closed_loop ") for name in names):
            return _JsonResponse({"result": {"status": {name: driver(root, name.split()[1], {}) for name in names}}})
        return urlopen(request, *args, **kwargs)

    return answer
