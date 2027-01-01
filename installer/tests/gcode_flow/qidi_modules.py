"""QIDI's compiled Klipper modules (box_extras.so, box_stepper.so, box_autofeed.so, and the rest), which the flow tests
run as the printers do.

They are QIDI's own files, so the repository doesn't hold them. Each firmware's come from its Qidi-*-Defaults
repository, at the commit below, and each must have the sha256 the printer's file has: installer/package.yaml pins them
for the printers Valve Oil's Klipper runs on, and installer/tests/fixtures/qidi_box/q2.json has the Q2's. fetch() keeps
them in ~/.cache/valve-oil/qidi-modules/<firmware>/extras/.

They load only under Python 3.9 on arm64 Linux, which scripts/run_installer_core_tests.py runs in a container.
"""
from __future__ import annotations

import contextlib
import hashlib
import importlib
import importlib.machinery
import importlib.util
import json
import os
import sys
import types
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[3]
# The newest firmware of each printer, which the flows run on. The Q2's name differs from the others' because
# installer/package.yaml offers it no Klipper of Valve Oil's.
Q2_FIRMWARE = "q2-01.01.03.04"
FIRMWARE = {"max4": "01.01.07.02", "plus5": "01.01.02.02", "smart5": "smart5-01.01.02.01", "q2": Q2_FIRMWARE}
# Each firmware's klipper folder: the repository and the commit that has its files.
SOURCES = {
    "01.01.07.02": ("Qidi-Max4-Defaults", "612598a3abd502dd50e5319834cc5ad7a0b8994a"),
    "01.01.02.02": ("Qidi-Plus5-Defaults", "296f85c626823de979e853c8a91744126517be98"),
    "smart5-01.01.02.01": ("Qidi-Smart5-Defaults", "706373df8574104551ccb95b3c3807aab3f303b2"),
    Q2_FIRMWARE: ("Qidi-Q2-Defaults", "3bc54e2c31fe43ead9a0c1f14b2e07d06875fbdb"),
}
URL = "https://raw.githubusercontent.com/thelegendtubaguy/{repository}/{commit}/klipper/klippy/{path}"
# QIDI's modules Valve Oil's Klipper has its own of, by firmware, with those that only the replaced ones load. The
# printers don't run them. Only the tests that compare Valve Oil's with them, or run an uninstalled printer, do.
REPLACED = {firmware: {
    "extras/aht20_f.so": "370e737caad9aee2af97cc90c5217da93d2fb91bef1370128140abfe6b75014b",
    "extras/box_rfid.so": "6a196c69b79a70fe97eabfaeec84be9fbbd061a6bb7618fe773853f9a890fe78",
    "extras/multi_color_controller.so": "f87e3141e1d4a6cc393b3fd6bc09f185490dd2cc641ac385eac74d91426d40a0",
    "extras/box2base.so": "cc1988bd7370f6980b9176d321355dbec15e1d97c14a48711feb72a68174f99f",
    "extras/box485_multicolor.so": "e5c297a63300a181898daad85934ee1f9bd25c7909b871f1674aaa88b326e78c",
    "extras/box485_buffer.so": "59122be32cd1a4214cf4074ab5199e63ef499c8ffd96f6ced381876822f2e221",
    "extras/box485_rack.so": "eadce035974c9e6aac4d409eaaf9698b4439181eb916c111b5212bb51c66804f",
    "extras/box_device.so": "160926f2d87e9ac983fc06d11cf73515189c7bf1474048274415e7066edd3e07",
    "extras/box_protocol.so": "9b5d18ac2b151317b2daed7abe79dc100d522c5fb16892ea41750172140efcf9",
} for firmware in SOURCES}
REPLACED["smart5-01.01.02.01"] = {
    "extras/aht20_f.so": "43b24623c3a9628a7222f94a93e5ccb02e8c5540c5c99120125ea6aea5edfca1",
    "extras/box_rfid.so": "ee9b9ac2304cb6502ea5fdf1ec039e3fe2bce23d40ca716858d5c40a3724ddbc",
    "extras/multi_color_controller.so": "caee552ffb7734e7ef3fd3b861ef5bad6f22e2bdacdf34a586de21fdaf316370",
    "extras/box2base.so": "6891ffd77e987e3f40548793623a64ca71aca80139ccd81a192af7bb933297e2",
    "extras/box485_multicolor.so": "ea6b8b8eb8830e431cbbc2d1ebcf1508d599a62fa9edde1ff57bd6a31e74bd9f",
    "extras/box485_buffer.so": "3ab69377125b05af0ff716a5461fbbaf255eac50d174ac41f1d1926f1fef888f",
    "extras/box485_rack.so": "a44eacbcc0d08c33e4eaad551acf483924e3822800a01a2be1fa32e0e7b50d84",
    "extras/box_device.so": "06e94b877eb3b86774273f438f7ea3351226354f37106995eb8bf2f7490fbada",
    "extras/box_protocol.so": "e737641579b9a0a7b402dc08f8269dc4fc1665700c584aaea67fdcf8dd828add",
}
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
IMPORTS_QIDIS = ("box_config",)
# The replaced modules that import others of them. Two take what an old tag's numbers mean from the status module.
IMPORTS = {"box_rfid": ("multi_color_controller",), "box2base": ("multi_color_controller",), "box_device": ("box_protocol",),
           "box485_multicolor": ("box_protocol", "box_device", "box485_rack", "box485_buffer")}
BOX_MODULES = ("box",)


class Modules:
    """One firmware's compiled modules in Klipper's extras package.

    Every firmware's modules have the same names, so a printer built after another's takes the names over (activate).
    Each firmware keeps one import of each, as Python loads a compiled module once. Valve Oil's modules add to QIDI's
    classes, and a printer starts with them as QIDI ships them, so activate also puts back what was changed."""

    _loaded: dict = {}

    def __new__(cls, firmware):
        if firmware not in cls._loaded:
            self = cls._loaded[firmware] = super().__new__(cls)
            self.firmware = firmware
            self.path = folder() / firmware / "extras"
            if not self.path.is_dir():
                raise RuntimeError(f"QIDI's modules aren't in {self.path}; run the flow tests with "
                                   "scripts/run_installer_core_tests.py, which fetches them")
            # The Box's. The rest need Python packages only the printers have, and box_hardware's objects stand for them.
            # Klipper's own box_rfid is in the tree, and QIDI's in the folder with the rest, for the tests that compare
            # them. Python finds the tree's first.
            self.names = sorted({path.split("/")[1].split(".")[0] for path in builds(firmware)
                                 if path.split("/")[1].startswith(BOX_MODULES) and path not in REPLACED[firmware]}
                                | set(IMPORTS_QIDIS))
            self.modules, self.original, self.replaced = {}, {}, {}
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

    def load_replaced(self, name) -> types.ModuleType:
        """QIDI's NAME, which Valve Oil's Klipper has its own of, for a test that compares the two. It finds the rest of
        QIDI's modules and Klipper's in Klipper's extras package, and takes no name from the tree's."""
        if name not in self.replaced:
            loader = importlib.machinery.ExtensionFileLoader(f"extras.{name}", str(self.path / f"{name}.so"))
            module = importlib.util.module_from_spec(importlib.util.spec_from_file_location(
                loader.name, loader.path, loader=loader))
            imports = {other: self.load_replaced(other) for other in IMPORTS.get(name, ())}
            # A compiled module puts itself in sys.modules as it runs, where Klipper's own has to stay.
            names = ["extras." + other for other in (name, *imports)]
            kept = {other: sys.modules.get(other) for other in names}
            sys.modules.update({"extras." + other: found for other, found in imports.items()})
            try:
                with patch.multiple("extras", create=True, **imports) if imports else contextlib.nullcontext():
                    loader.exec_module(module)
            finally:
                for other, found in kept.items():
                    sys.modules.pop(other, None)
                    if found is not None:
                        sys.modules[other] = found
            self.replaced[name] = module
        return self.replaced[name]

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


def load_replaced(firmware, name) -> types.ModuleType:
    """QIDI's NAME on a firmware (Modules.load_replaced), in a test that builds no printer first."""
    modules = Modules(firmware)
    modules.activate()
    return modules.load_replaced(name)


if __name__ == "__main__":
    print(fetch())
