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
# QIDI's modules Valve Oil's Klipper has its own of, by firmware, with those that only the replaced ones load, and QIDI's
# box_config.py, which loads some of them. The printers don't run them. Only the tests that compare Valve Oil's with
# them, or run an uninstalled printer, do.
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
for _firmware, _files in {
    "01.01.07.02": {
        "extras/box_autofeed.so": "03a38b456e1d95b3bd26fe5133f2a9714a2bd31bd0881d439040ea5a885b17da",
        "extras/box_extras.so": "e055928801a6958f9b42bb0d4c8f24e9e490cf7761bcb07c6899fb95ef045b25",
        "extras/box_stepper.so": "aedb3ea85c40d51d888acf148beb904c7b3175b20591c33606c0ccf774c38d75",
        "extras/box_config.py": "4b6778d985facbd52443375bec0cf7cc2927defdad6e8a4b7ef12759d4246221",
    },
    "01.01.02.02": {
        "extras/box_autofeed.so": "03a38b456e1d95b3bd26fe5133f2a9714a2bd31bd0881d439040ea5a885b17da",
        "extras/box_extras.so": "17076e7222952df198a41bd0c2c527d2aff50029d467b9ea8c747e5a69b487f0",
        "extras/box_stepper.so": "c622d664d8e2cdecf01d4347b7fbf5c96ba3ba25ff83adabb4c1b3c760f65401",
        "extras/box_config.py": "261f1e69f54a42715de76c2e841c88db6c4da30ee509d06be2101d99cbd03da9",
    },
    "smart5-01.01.02.01": {
        "extras/box_autofeed.so": "b97bbbcfb686aea460bf405b6d1b3e460bd76ef64d1a26b72e12b81f9f701c6d",
        "extras/box_extras.so": "2d0228552d50dfe28e443745b7b54a0e36603c5f524376555b69375a4e67a8da",
        "extras/box_stepper.so": "6adf93a01d6a8969e4bffa85d01d9130f503676aca65d77f130bb8e7e902df56",
        "extras/box_config.py": "261f1e69f54a42715de76c2e841c88db6c4da30ee509d06be2101d99cbd03da9",
    },
    Q2_FIRMWARE: {
        "extras/box_autofeed.so": "03a38b456e1d95b3bd26fe5133f2a9714a2bd31bd0881d439040ea5a885b17da",
        "extras/box_extras.so": "9246a7cd4508660bd1f137afa46835102bbb8116af4eb9f72735ffa1530883ab",
        "extras/box_stepper.so": "a4605558372251f45408cffb9816ef1d597467cd7c2ec15c2e901d8ec16e2aed",
        "extras/box_config.py": "261f1e69f54a42715de76c2e841c88db6c4da30ee509d06be2101d99cbd03da9",
    },
}.items():
    REPLACED[_firmware].update(_files)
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
        pinned = {"extras/" + name: sha256 for name, sha256 in q2_builds().items()
                  if name.endswith(".so") and name != "c_helper.so" and module_name("extras/" + name) not in UNUSED_MODULES}
        return {**pinned, **REPLACED[firmware]}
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


# The replaced modules that import others of them. The Box's own ask the status module for a slot with nothing saved, and
# two others for what an old tag's numbers mean.
IMPORTS = {"box_rfid": ("multi_color_controller",), "box2base": ("multi_color_controller",), "box_device": ("box_protocol",),
           "box_extras": ("multi_color_controller",), "box_stepper": ("box_extras",), "box_config": ("box_stepper",),
           "box485_multicolor": ("box_protocol", "box_device", "box485_rack", "box485_buffer")}


class Modules:
    """One firmware's modules of QIDI's, each imported once, as Python loads a compiled module once.

    Every firmware's have the same names, and Klipper's own have them too, so no module stays in sys.modules."""

    _loaded: dict = {}

    def __new__(cls, firmware):
        if firmware not in cls._loaded:
            self = cls._loaded[firmware] = super().__new__(cls)
            self.firmware = firmware
            self.path = folder() / firmware / "extras"
            if not self.path.is_dir():
                raise RuntimeError(f"QIDI's modules aren't in {self.path}; run the flow tests with "
                                   "scripts/run_installer_core_tests.py, which fetches them")
            self.replaced = {}
        return cls._loaded[firmware]

    def load_replaced(self, name) -> types.ModuleType:
        """QIDI's NAME, which Valve Oil's Klipper has its own of. It finds Klipper's modules in Klipper's extras package,
        and the ones of QIDI's it imports (IMPORTS) ahead of them."""
        if name not in self.replaced:
            source = self.path / f"{name}.py"
            loader = importlib.machinery.SourceFileLoader(f"extras.{name}", str(source)) if source.exists() \
                else importlib.machinery.ExtensionFileLoader(f"extras.{name}", str(self.path / f"{name}.so"))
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


def load_replaced(firmware, name) -> types.ModuleType:
    """QIDI's NAME on a firmware (Modules.load_replaced), in a test that builds no printer first."""
    importlib.import_module("extras")
    return Modules(firmware).load_replaced(name)


if __name__ == "__main__":
    print(fetch())
