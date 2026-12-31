"""QIDI's compiled load cell modules, the reference the tests hold Valve Oil's to.

They are the same three files on every firmware Valve Oil supports. qidi_modules.py downloads them beside QIDI's other
modules, and they load only under the printers' Python (scripts/printer_python.py).
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from installer.tests.gcode_flow import qidi_modules

# probe_air.py as Valve Oil's Klipper had it around QIDI's air.so
WRAPPER = Path(__file__).with_name("qidi_probe_air.py")


def modules(printer) -> dict[str, Path]:
    firmware = qidi_modules.FIRMWARE.get(printer, "")
    folder = qidi_modules.folder()
    # The Q2's own aren't downloaded, and are the Max 4's
    for name in (firmware, qidi_modules.FIRMWARE["max4"]):
        paths = {path.split("/")[1].split(".")[0]: folder / name / path for path in qidi_modules.LOAD_CELL}
        if name and all(path.is_file() for path in paths.values()):
            break
    for path, sha256 in zip(paths.values(), qidi_modules.LOAD_CELL.values()):
        if hashlib.sha256(path.read_bytes()).hexdigest() != sha256:
            raise AssertionError(f"{path} isn't the module these tests were recorded with")
    return paths
