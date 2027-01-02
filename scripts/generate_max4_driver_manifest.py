#!/usr/bin/env python3
"""Regenerate firmware/max4-driver-valve-oil-v1.json from QIDI's Max 4 X/Y motor driver image 03.01.10.15.

Maintainer tool. It assembles firmware/max4-driver/lag.S in the container scripts/build_open_thr_firmware.py uses, and
records the calls in QIDI's detector that go to it instead. scripts/build_max4_driver_firmware.py needs only the
manifest. Needs docker.
"""
from __future__ import annotations

import argparse
import json
import struct
import subprocess
import sys
import tempfile
from hashlib import sha256
from pathlib import Path

if __package__:
    from .build_open_thr_firmware import BUILD_IMAGE, PACKAGES, SNAPSHOT
else:
    from build_open_thr_firmware import BUILD_IMAGE, PACKAGES, SNAPSHOT

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "firmware/max4-driver"
OUTPUT = ROOT / "firmware/max4-driver-valve-oil-v1.json"

BASE = 0x08003000
STOCK_SIZE = 116736
STOCK_SHA256 = "d670e9104f4844d38669312104355837d4a92a06b03ed8157d487e87286b1be4"
STOCK_VERSION = "03.01.10.15"
# The blank bytes behind QIDI's code. From END the driver writes its own serial number check at the first start.
CODE, END = 0x0801F76C, 0x0801F7E0
SYMBOLS = {"SEEN": 0x20006834, "BEHIND": 0x20003864, "QIDI_START": 0x0801236D, "QIDI_END": 0x08013C63,
           "QIDI_LOADER": 0x08012B79, "QIDI_ABS": 0x08011525}
# Calls in QIDI's detector: where, what they call, what they call instead.
CALLS = ((0x08013BFC, "QIDI_START", "start", "The detector's start also forgets the last touch."),
         (0x08013C16, "QIDI_LOADER", "waiting", "While it waits for the motor to move, the limit ends the touch."),
         (0x08013C46, "QIDI_LOADER", "waiting", "While it waits for the motor to be fast enough, too."),
         (0x08011DF0, "QIDI_ABS", "falling", "While it waits for the motor to slow down, too."))
# Where the driver picks how much of its current to keep once the motor stands still. It eases down to half within
# 140 ms, and a motor that presses on the frame then slips. So a driver in homing state, which is when its run current is
# the homing current, keeps all of it: ldr.w r2, [pc, #1928]; ldr r3, [r2, #12]; ldr r2, [r2, #64]; cmp r3, r2; it ne;
# vmovne.f32 s17, s24. s17 is 1.0 up to there, and the word at SETTINGS_AT is QIDI's pointer to its settings. QIDI's code
# there also keeps 0.9 in the first 51 ms after power-up, which goes.
HOLD = 0x080168BC
SETTINGS_AT, SETTINGS = 0x08017048, 0x20006878
HOLD_OLD, HOLD_NEW = bytes.fromhex("baf81020002a0cbfdfed4c8af0ee4c8a"), bytes.fromhex("dff88827d368126c934218bff0ee4c8a")
# movs r1, #0 -> movs r1, #1, which both places that set the version store as its third byte.
VERSION_BYTES = (0x08013F64, 0x08018A52)

BUILD_SCRIPT = r"""
set -eu
rm -f /etc/apt/sources.list.d/*
echo "deb [check-valid-until=no] http://snapshot.debian.org/archive/debian/$SNAPSHOT bullseye main" \
    > /etc/apt/sources.list
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --allow-downgrades --no-install-recommends \
    $PACKAGES >/dev/null 2>&1
cd /out
arm-none-eabi-as /source/lag.S -o lag.o
arm-none-eabi-ld -Ttext=$CODE -e start $SYMBOLS lag.o -o lag.elf
arm-none-eabi-objcopy -O binary lag.elf lag.bin
arm-none-eabi-nm lag.elf > lag.nm
"""


def call(at: int, target: int) -> bytes:
    """Thumb-2 bl from `at` to `target`."""
    offset = (target & ~1) - (at + 4)
    sign, i1, i2 = offset >> 24 & 1, offset >> 23 & 1, offset >> 22 & 1
    return struct.pack("<HH", 0xF000 | sign << 10 | offset >> 12 & 0x3FF,
                       0xD000 | (1 ^ i1 ^ sign) << 13 | (1 ^ i2 ^ sign) << 11 | offset >> 1 & 0x7FF)


def assemble(output_dir: Path) -> tuple[bytes, dict[str, int]]:
    symbols = " ".join(f"--defsym={name}={value:#x}" for name, value in SYMBOLS.items())
    subprocess.run(
        ["docker", "run", "--rm", "--platform", "linux/arm64", "-v", f"{SOURCE}:/source:ro",
         "-v", f"{output_dir.resolve()}:/out", "-e", f"SNAPSHOT={SNAPSHOT}", "-e", f"PACKAGES={' '.join(PACKAGES)}",
         "-e", f"CODE={CODE:#x}", "-e", f"SYMBOLS={symbols}", BUILD_IMAGE, "bash", "-c", BUILD_SCRIPT], check=True)
    names = {line.split()[-1]: int(line.split()[0], 16) for line in (output_dir / "lag.nm").read_text().splitlines()}
    return (output_dir / "lag.bin").read_bytes(), names


def xor(before: bytes, after: bytes) -> str:
    return bytes(a ^ b for a, b in zip(before, after, strict=True)).hex()


def build_manifest(stock: bytes, code: bytes, names: dict[str, int]) -> dict:
    if len(stock) != STOCK_SIZE or sha256(stock).hexdigest() != STOCK_SHA256:
        raise ValueError(f"Not QIDI's Max 4 motor driver image {STOCK_VERSION}")
    if CODE + len(code) > END:
        raise ValueError(f"The code is {len(code)} bytes, and only {END - CODE} are blank")
    changes = [{"offset": hex(at - BASE), "xor": xor(call(at, SYMBOLS[old]), call(at, names[new])),
                "description": description} for at, old, new, description in CALLS]
    changes += [{"offset": hex(at - BASE), "xor": "01", "description": "The version's third byte is 1."}
                for at in VERSION_BYTES]
    changes.append({"offset": hex(HOLD - BASE), "xor": xor(HOLD_OLD, HOLD_NEW),
                    "description": "A motor that stands still in homing state keeps its whole current."})
    changes.append({"offset": hex(CODE - BASE), "xor": xor(b"\xff" * len(code), code),
                    "description": "firmware/max4-driver/lag.S, in blank bytes."})
    patched = bytearray(stock)
    for change in changes:
        for index, value in enumerate(bytes.fromhex(change["xor"])):
            patched[int(change["offset"], 0) + index] ^= value
    return {"schema_version": 1, "patch_id": "max4-driver-valve-oil-v1",
            "driver": {"size": STOCK_SIZE, "load_address": hex(BASE), "stock_version": STOCK_VERSION,
                       "stock_sha256": STOCK_SHA256, "patched_sha256": sha256(patched).hexdigest(),
                       "changes": changes}}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock-image", type=Path, required=True,
                        help="QD_MAX4_CLOSED_LOOP_03.01.10.15_20260907.bin from QIDI's package")
    parser.add_argument("--check", action="store_true", help="fail if the committed manifest differs instead of writing it")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=ROOT) as workdir:  # in the repository, which Docker on a Mac can mount
        code, names = assemble(Path(workdir))
    text = json.dumps(build_manifest(args.stock_image.read_bytes(), code, names), indent=2) + "\n"
    if args.check:
        if not OUTPUT.is_file() or OUTPUT.read_text() != text:
            print(f"{OUTPUT.relative_to(ROOT)} is out of date", file=sys.stderr)
            return 1
        print(f"{OUTPUT.relative_to(ROOT)} matches the source")
        return 0
    OUTPUT.write_text(text)
    print(f"Wrote {OUTPUT.relative_to(ROOT)} (patched SHA-256 {json.loads(text)['driver']['patched_sha256']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
