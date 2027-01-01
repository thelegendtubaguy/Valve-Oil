"""QIDI's compiled Klipper modules (box_extras.so, box_stepper.so, multi_color_controller.so, and the rest), which the
flow tests run as the printers do.

They are QIDI's own files, so the repository doesn't hold them. Each firmware's come from its Qidi-*-Defaults
repository, at the commit below, and each must have the sha256 the printer's file has: installer/package.yaml pins them
for the printers Valve Oil's Klipper runs on, and installer/tests/fixtures/qidi_box/q2.json has the Q2's. fetch() keeps
them in ~/.cache/valve-oil/qidi-modules/<firmware>/extras/.

They load only under Python 3.9 on arm64 Linux, which scripts/run_installer_core_tests.py runs in a container.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import sys
import types
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
# The newest firmware of each printer, which the flows run on. The Q2's name differs from the others' because
# installer/package.yaml offers it no Klipper of Valve Oil's.
Q2_FIRMWARE = "q2-01.01.03.04"
FIRMWARE = {"max4": "01.01.07.02", "plus5": "01.01.02.02", "smart5": "smart5-01.01.02.01", "q2": Q2_FIRMWARE}
# Each firmware's klipper folder: the repository and the commit that has its files. The older ones are what a QIDI
# firmware update starts on in the safety check (installer/tests/safety/start_states.py update_from).
SOURCES = {
    "01.01.07.01": ("Qidi-Max4-Defaults", "a92b41236ea8942e12e748106393bb8b32f31c54"),
    "01.01.02.01": ("Qidi-Plus5-Defaults", "25001402d9025dc9f494e51f2cba907f8e1b45d6"),
    "01.01.07.02": ("Qidi-Max4-Defaults", "612598a3abd502dd50e5319834cc5ad7a0b8994a"),
    "01.01.02.02": ("Qidi-Plus5-Defaults", "296f85c626823de979e853c8a91744126517be98"),
    "smart5-01.01.02.01": ("Qidi-Smart5-Defaults", "706373df8574104551ccb95b3c3807aab3f303b2"),
    Q2_FIRMWARE: ("Qidi-Q2-Defaults", "3bc54e2c31fe43ead9a0c1f14b2e07d06875fbdb"),
}
URL = "https://raw.githubusercontent.com/thelegendtubaguy/{repository}/{commit}/klipper/klippy/{path}"
# QIDI's modules Valve Oil's Klipper has its own of, by firmware. The printers don't run them, and only the tests that
# compare Valve Oil's with them do.
_AHT20 = "370e737caad9aee2af97cc90c5217da93d2fb91bef1370128140abfe6b75014b"
# The Max 4's motor drivers', and the Smart 5's motors' (installer/tests/motors/)
_DRIVERS = {"extras/cl_interface.so": "6bb1aa52b15371f8122b9be3e1454b744e00c00990ab65b14bd05031ee23e378",
            "extras/upgrade_motor.so": "e7a958f7e94be289a4c5d76fdff05d67fb0503370c3ce695c345243b03e726fe"}
_STALL = {"extras/cuc.so": "afcc4d7d6669f2430fc421776413d7b83ddcd586fce0cf89adc949df8f368372"}
# The load cell's, the same on every firmware (installer/tests/load_cell/)
LOAD_CELL = {
    "extras/air.cpython-39-aarch64-linux-gnu.so": "6d7af36d1061216b7aa5f1cd0eb9ae1c25158f8df9926ec7e69be7e411c67d69",
    "extras/cs1237.cpython-39-aarch64-linux-gnu.so": "7beb56413a902356d0aee2d0580e820342083b3b7f7194d1f5d7217f4b7ff4b5",
    "extras/hx711.cpython-39-aarch64-linux-gnu.so": "8109cbbf207c0cca9707ae28d75444c8f9e4ef65bfa8e4d2bf7e7d4b12a37221",
}
REPLACED = {firmware: {"extras/aht20_f.so": _AHT20, **LOAD_CELL} for firmware in SOURCES}
REPLACED["smart5-01.01.02.01"]["extras/aht20_f.so"] = "43b24623c3a9628a7222f94a93e5ccb02e8c5540c5c99120125ea6aea5edfca1"
REPLACED["01.01.07.02"].update(_DRIVERS)
REPLACED["smart5-01.01.02.01"].update(_STALL)
# Where the modules are, set for the container the tests run in.
FOLDER_ENV = "VO_QIDI_MODULES"


def folder() -> Path:
    return Path(os.environ.get(FOLDER_ENV) or Path.home() / ".cache/valve-oil/qidi-modules")


def q2_builds() -> dict:
    """{file: sha256} of QIDI's files on Q2 firmware 01.01.03.04. The fixture installer/tests/fixtures/qidi_box/q2.json
    was recorded on a Q2 with QIDI's earlier 01.01.03.02, so the files 01.01.03.04 changed replace those builds."""
    builds = json.loads((REPO_ROOT / "installer/tests/fixtures/qidi_box/q2.json").read_text(encoding="utf-8"))
    return {**builds["sha256"], **builds["sha256_01.01.03.04"]}


@lru_cache(maxsize=None)
def builds(firmware: str) -> dict:
    """{path under klippy/: sha256} of QIDI's compiled modules on a firmware."""
    from installer.runtime.klipper_tree import UNUSED_MODULES, module_name
    from installer.runtime.manifest import load_manifest

    if firmware == Q2_FIRMWARE:
        return {"extras/" + name: sha256 for name, sha256 in q2_builds().items()
                if name.endswith(".so") and name != "c_helper.so" and module_name("extras/" + name) not in UNUSED_MODULES}
    manifest = load_manifest(REPO_ROOT / "installer/package.yaml")
    for key, files in manifest.system_optimizations.klipper_tree.qidi_modules:
        if key == firmware:
            return {**{path: pin.sha256 for path, pin in files}, **REPLACED[firmware]}
    raise KeyError(f"installer/package.yaml pins no QIDI modules for {firmware}")


def _matches(path: Path, sha256: str) -> bool:
    return path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == sha256


def fetch() -> Path:
    """Every firmware's modules, downloaded where they're missing or aren't the pinned files. The folder they're in."""
    root = folder()
    wanted = [(firmware, path, sha256) for firmware in SOURCES for path, sha256 in builds(firmware).items()]

    def get(item):
        firmware, path, sha256 = item
        target = root / firmware / path
        if _matches(target, sha256):
            return
        repository, commit = SOURCES[firmware]
        url = URL.format(repository=repository, commit=commit, path=path)
        with urllib.request.urlopen(url, timeout=120) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != sha256:
            raise SystemExit(f"{url} isn't the module QIDI ships on {firmware}")
        target.parent.mkdir(parents=True, exist_ok=True)
        # Written beside it and renamed, so two runs at once leave a whole file.
        part = target.with_name(f"{target.name}.{os.getpid()}.part")
        part.write_bytes(data)
        part.replace(target)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(get, wanted))
    return root


# Python modules in klippy/extras that import QIDI's by name, so each firmware needs its own import of them.
IMPORTS_QIDIS = ("box_config", "box485")
BOX_MODULES = ("box", "multi_color_controller")


class Modules:
    """One firmware's compiled modules in Klipper's extras package.

    Every firmware's modules have the same names, so a printer built after another's takes the names over (activate).
    Each firmware keeps one import of each, as Python loads a compiled module once. Valve Oil's modules add to QIDI's
    classes, and a printer starts with them as QIDI ships them, so activate also puts back what was changed."""

    _loaded: dict = {}

    def __new__(cls, firmware):
        if firmware not in cls._loaded:
            self = super().__new__(cls)
            self.firmware = firmware
            self.path = folder() / firmware / "extras"
            if not self.path.is_dir():
                raise RuntimeError(f"QIDI's modules aren't in {self.path}; run the flow tests with "
                                   "scripts/run_installer_core_tests.py, which fetches them")
            # The Box's. The rest need Python packages only the printers have, and box_hardware's objects stand for them.
            self.names = sorted({path.split("/")[1].split(".")[0] for path in builds(firmware)
                                 if path.split("/")[1].startswith(BOX_MODULES)} | set(IMPORTS_QIDIS))
            self.modules, self.original = {}, {}
            cls._loaded[firmware] = self
        return cls._loaded[firmware]

    def activate(self):
        package = importlib.import_module("extras")
        others = {str(modules.path) for modules in self._loaded.values()}
        package.__path__[:] = [path for path in package.__path__ if path not in others] + [str(self.path)]
        for name in self.names:
            sys.modules.pop("extras." + name, None)
            if hasattr(package, name):
                delattr(package, name)
        for name, module in self.modules.items():
            sys.modules["extras." + name] = module
            setattr(package, name, module)
            self._restore(name, module)
        importlib.invalidate_caches()
        # All of them now, before a Valve Oil module adds to one.
        for name in self.names if not self.modules else ():
            module = self.modules[name] = importlib.import_module("extras." + name)
            self.original[name] = (dict(vars(module)), {
                item: dict(vars(item)) for item in vars(module).values()
                # A compiled module's classes name it without its package.
                if isinstance(item, type) and item.__module__ in (name, module.__name__)})

    def load(self, name) -> types.ModuleType:
        return self.modules[name]

    def _restore(self, name, module):
        names, classes = self.original[name]
        for key in [key for key in vars(module) if key not in names]:
            delattr(module, key)
        for key, value in names.items():
            if vars(module)[key] is not value:
                setattr(module, key, value)
        for item, attributes in classes.items():
            for key in [key for key in vars(item) if key not in attributes]:
                delattr(item, key)
            for key, value in attributes.items():
                if key not in ("__dict__", "__weakref__") and vars(item).get(key) is not value:
                    setattr(item, key, value)


if __name__ == "__main__":
    print(fetch())
