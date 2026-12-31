"""QIDI's compiled load cell modules, the reference the tests hold Valve Oil's to.

They are the same three files on every firmware Valve Oil supports. qidi_modules.py downloads them beside QIDI's other
modules, and they load only under the printers' Python (scripts/printer_python.py).
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from installer.tests.gcode_flow import qidi_modules

SUFFIX = ".cpython-39-aarch64-linux-gnu.so"
SHA256 = {
    "cs1237": "7beb56413a902356d0aee2d0580e820342083b3b7f7194d1f5d7217f4b7ff4b5",
    "air": "6d7af36d1061216b7aa5f1cd0eb9ae1c25158f8df9926ec7e69be7e411c67d69",
    "hx711": "8109cbbf207c0cca9707ae28d75444c8f9e4ef65bfa8e4d2bf7e7d4b12a37221",
}
# probe_air.py as Valve Oil's Klipper had it around QIDI's air.so
WRAPPER = Path(__file__).with_name("qidi_probe_air.py")


def modules(printer) -> dict[str, Path]:
    firmware = qidi_modules.FIRMWARE.get(printer, "")
    folder = qidi_modules.folder()
    # A printer whose own firmware isn't downloaded with them has the Max 4's, the same files
    for name in (firmware, qidi_modules.FIRMWARE["max4"]):
        paths = {module: folder / name / "extras" / (module + SUFFIX) for module in SHA256}
        if name and all(path.is_file() for path in paths.values()):
            break
    for module, path in paths.items():
        if hashlib.sha256(path.read_bytes()).hexdigest() != SHA256[module]:
            raise AssertionError(f"{path} isn't the module these tests were recorded with")
    return paths
