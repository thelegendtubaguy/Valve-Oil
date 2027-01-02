"""QIDI's compiled Klipper modules (box_extras.so, box_stepper.so, box_autofeed.so, and the rest), which the flow tests
run as the printers do.

They are QIDI's own files, so the repository doesn't hold them. Each firmware's come from its Qidi-*-Defaults
repository, at the commit in SOURCES, and each must have the sha256 the printer's file has (REPLACED). fetch() keeps them
in ~/.cache/valve-oil/qidi-modules/<firmware>/extras/.

They load only under Python 3.9 on arm64 Linux, which scripts/run_installer_core_tests.py runs in a container.
"""
from __future__ import annotations

import contextlib
import hashlib
import importlib
import importlib.machinery
import importlib.util
import os
import sys
import types
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[3]
# The newest firmware of each printer, which the flows run on.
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
# QIDI's compiled modules, by firmware, and its box_config.py, which loads some of them. Valve Oil's Klipper has its own in
# place of each that anything uses, and the printers run none of them. Only the tests that compare Valve Oil's with them,
# or run an uninstalled printer, do.
# The load cell's, the same on every firmware (installer/tests/load_cell/)
LOAD_CELL = {
    "extras/air.cpython-39-aarch64-linux-gnu.so": "6d7af36d1061216b7aa5f1cd0eb9ae1c25158f8df9926ec7e69be7e411c67d69",
    "extras/cs1237.cpython-39-aarch64-linux-gnu.so": "7beb56413a902356d0aee2d0580e820342083b3b7f7194d1f5d7217f4b7ff4b5",
    "extras/hx711.cpython-39-aarch64-linux-gnu.so": "8109cbbf207c0cca9707ae28d75444c8f9e4ef65bfa8e4d2bf7e7d4b12a37221",
}
# The Max 4's motor drivers' (installer/tests/motors/)
_DRIVERS = {
    "extras/cl_interface.so": "6bb1aa52b15371f8122b9be3e1454b744e00c00990ab65b14bd05031ee23e378",
    "extras/upgrade_motor.so": "e7a958f7e94be289a4c5d76fdff05d67fb0503370c3ce695c345243b03e726fe",
}
# The Box's
_BOX = {
    "extras/aht20_f.so": "370e737caad9aee2af97cc90c5217da93d2fb91bef1370128140abfe6b75014b",
    "extras/box485_buffer.so": "59122be32cd1a4214cf4074ab5199e63ef499c8ffd96f6ced381876822f2e221",
    "extras/box485_rack.so": "eadce035974c9e6aac4d409eaaf9698b4439181eb916c111b5212bb51c66804f",
    "extras/box_autofeed.so": "03a38b456e1d95b3bd26fe5133f2a9714a2bd31bd0881d439040ea5a885b17da",
    "extras/box_rfid.so": "6a196c69b79a70fe97eabfaeec84be9fbbd061a6bb7618fe773853f9a890fe78",
}
_BOX_OCTOBER = {
    **_BOX,
    "extras/box2base.so": "d1cd52e412fd58a8d35b9dcd21913b7e23818b4e50e23fcb3a1bcae843f984d5",
    "extras/box485_multicolor.so": "f055bb218fa274846a984bdb53f258057dbda7b8438860e6f0b73e5e0ab6a4ad",
    "extras/box_device.so": "c700ea6a3dbc4c13d0016b00ffbc680e2c3676ae34e4477ac2c62d88765a97c4",
    "extras/box_protocol.so": "7283df8242f1e264953d70421d573708aa1b25548a7c437d5ad69002b17ec3b8",
    "extras/multi_color_controller.so": "b7e3bc21156fb9df9f5eea07f2c596a17c7ea5db852a36139ba9773160e43592",
}
_BOX_NOVEMBER = {
    **_BOX,
    "extras/box2base.so": "cc1988bd7370f6980b9176d321355dbec15e1d97c14a48711feb72a68174f99f",
    "extras/box485_multicolor.so": "e5c297a63300a181898daad85934ee1f9bd25c7909b871f1674aaa88b326e78c",
    "extras/box_device.so": "160926f2d87e9ac983fc06d11cf73515189c7bf1474048274415e7066edd3e07",
    "extras/box_protocol.so": "9b5d18ac2b151317b2daed7abe79dc100d522c5fb16892ea41750172140efcf9",
    "extras/multi_color_controller.so": "f87e3141e1d4a6cc393b3fd6bc09f185490dd2cc641ac385eac74d91426d40a0",
}
_BOX_SMART5 = {
    "extras/aht20_f.so": "43b24623c3a9628a7222f94a93e5ccb02e8c5540c5c99120125ea6aea5edfca1",
    "extras/box485_buffer.so": "3ab69377125b05af0ff716a5461fbbaf255eac50d174ac41f1d1926f1fef888f",
    "extras/box485_rack.so": "a44eacbcc0d08c33e4eaad551acf483924e3822800a01a2be1fa32e0e7b50d84",
    "extras/box_autofeed.so": "b97bbbcfb686aea460bf405b6d1b3e460bd76ef64d1a26b72e12b81f9f701c6d",
    "extras/box_rfid.so": "ee9b9ac2304cb6502ea5fdf1ec039e3fe2bce23d40ca716858d5c40a3724ddbc",
    "extras/box2base.so": "6891ffd77e987e3f40548793623a64ca71aca80139ccd81a192af7bb933297e2",
    "extras/box485_multicolor.so": "ea6b8b8eb8830e431cbbc2d1ebcf1508d599a62fa9edde1ff57bd6a31e74bd9f",
    "extras/box_device.so": "06e94b877eb3b86774273f438f7ea3351226354f37106995eb8bf2f7490fbada",
    "extras/box_protocol.so": "e737641579b9a0a7b402dc08f8269dc4fc1665700c584aaea67fdcf8dd828add",
    "extras/multi_color_controller.so": "caee552ffb7734e7ef3fd3b861ef5bad6f22e2bdacdf34a586de21fdaf316370",
}
REPLACED = {
    "01.01.07.01": {
        **LOAD_CELL, **_DRIVERS, **_BOX_OCTOBER,
        "extras/box_extras.so": "0878b5b9d48d71e6bb1a83792776a7f59a529239cc1ca35e9a55102721bde2a6",
        "extras/box_stepper.so": "58ee8c61bffc3d4e18edc9e56a326495b6a218348bbfb13f7a012a946039b0a5",
        "extras/box_config.py": "4b6778d985facbd52443375bec0cf7cc2927defdad6e8a4b7ef12759d4246221",
    },
    "01.01.07.02": {
        **LOAD_CELL, **_DRIVERS, **_BOX_NOVEMBER,
        "extras/box_extras.so": "e055928801a6958f9b42bb0d4c8f24e9e490cf7761bcb07c6899fb95ef045b25",
        "extras/box_stepper.so": "aedb3ea85c40d51d888acf148beb904c7b3175b20591c33606c0ccf774c38d75",
        "extras/box_config.py": "4b6778d985facbd52443375bec0cf7cc2927defdad6e8a4b7ef12759d4246221",
    },
    "01.01.02.01": {
        **LOAD_CELL, **_DRIVERS, **_BOX_OCTOBER,
        "extras/box_extras.so": "e668d661600c4bbb737850a28e5c935adb5fe7ffc98eb93a16f5521402ae2871",
        "extras/box_stepper.so": "fc20d82a58b740c0d5e23a4043c23f3d2b9dcb386e72cda4e4619292331f6589",
        "extras/box_config.py": "261f1e69f54a42715de76c2e841c88db6c4da30ee509d06be2101d99cbd03da9",
    },
    "01.01.02.02": {
        **LOAD_CELL, **_DRIVERS, **_BOX_NOVEMBER,
        "extras/box_extras.so": "17076e7222952df198a41bd0c2c527d2aff50029d467b9ea8c747e5a69b487f0",
        "extras/box_stepper.so": "c622d664d8e2cdecf01d4347b7fbf5c96ba3ba25ff83adabb4c1b3c760f65401",
        "extras/box_config.py": "261f1e69f54a42715de76c2e841c88db6c4da30ee509d06be2101d99cbd03da9",
    },
    "smart5-01.01.02.01": {
        **LOAD_CELL, **_DRIVERS, **_BOX_SMART5,
        "extras/box_extras.so": "2d0228552d50dfe28e443745b7b54a0e36603c5f524376555b69375a4e67a8da",
        "extras/box_stepper.so": "6adf93a01d6a8969e4bffa85d01d9130f503676aca65d77f130bb8e7e902df56",
        "extras/box_config.py": "261f1e69f54a42715de76c2e841c88db6c4da30ee509d06be2101d99cbd03da9",
        # The motors', which stop on a stall (installer/tests/motors/)
        "extras/cuc.so": "afcc4d7d6669f2430fc421776413d7b83ddcd586fce0cf89adc949df8f368372",
    },
    Q2_FIRMWARE: {
        **LOAD_CELL, **_DRIVERS, **_BOX_NOVEMBER,
        "extras/box_extras.so": "9246a7cd4508660bd1f137afa46835102bbb8116af4eb9f72735ffa1530883ab",
        "extras/box_stepper.so": "a4605558372251f45408cffb9816ef1d597467cd7c2ec15c2e901d8ec16e2aed",
        "extras/box_config.py": "261f1e69f54a42715de76c2e841c88db6c4da30ee509d06be2101d99cbd03da9",
    },
}
# Where the modules are, set for the container the tests run in.
FOLDER_ENV = "VO_QIDI_MODULES"


def folder() -> Path:
    return Path(os.environ.get(FOLDER_ENV) or Path.home() / ".cache/valve-oil/qidi-modules")


def _matches(path: Path, sha256: str) -> bool:
    return path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == sha256


def fetch() -> Path:
    """Every firmware's modules, downloaded where they're missing or aren't the pinned files. The folder they're in."""
    root = folder()
    wanted = [(firmware, path, sha256) for firmware, files in REPLACED.items() for path, sha256 in files.items()]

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
            self = super().__new__(cls)
            self.firmware = firmware
            self.path = folder() / firmware / "extras"
            if not self.path.is_dir():
                raise RuntimeError(f"QIDI's modules aren't in {self.path}; run the flow tests with "
                                   "scripts/run_installer_core_tests.py, which fetches them")
            self.replaced = {}
            cls._loaded[firmware] = self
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
