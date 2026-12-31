#!/usr/bin/env python3
"""Regenerate firmware/smart5-mcu-valve-oil-v1.json from QIDI's stock Smart 5 mainboard image.

Maintainer tool. It compiles firmware/smart5-mcu/step_loss.c in the container scripts/build_open_thr_firmware.py uses,
and records every change to QIDI's image: a few words changed in place, and what is appended after its end. QIDI's
start-up code copies the fast code from flash to the processor's fast memory. The image gets a second copy of that code
with the detector behind it, and the start-up code is pointed at it. stats_update, in that code, gets the comparison of
Klipper's commit 8e107b228, since QIDI's always passes at this board's 600 MHz.

Installs and scripts/build_mcu_firmware.py use only the manifest. Needs docker and the zopfli Python package.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

if __package__:
    from .build_open_thr_firmware import BUILD_IMAGE, PACKAGES, SNAPSHOT
    from .flash_thr_firmware import stock_from_patched
    from .thr_bootloaders import MAINBOARD_PROFILES
else:
    from build_open_thr_firmware import BUILD_IMAGE, PACKAGES, SNAPSHOT
    from flash_thr_firmware import stock_from_patched
    from thr_bootloaders import MAINBOARD_PROFILES

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "firmware/smart5-mcu"
OUTPUT = ROOT / "firmware/smart5-mcu-valve-oil-v1.json"

BASE = 0x60020000
STOCK_SIZE = 74484
STOCK_SHA256 = "2f1ac6ba1d1bb39791b38e6bf7572d11622a11a09917839660796a0115369b0b"
STOCK_VERSION = "02.01.01.110"
PATCHED_VERSION = "02.01.01.110-valve-oil.2"
PATCH_ID = "smart5-mcu-valve-oil-v1"
# valve-oil.1 is this build without the stats_update fix.
SUPERSEDED = [{"patch_id": "smart5-mcu-valve-oil-v1", "version": "02.01.01.110-valve-oil.1", "size": 92288,
               "sha256": "2ad77d658165ac0384fd36e8b5c1dc92b2920f1629b748ce1ae13b4639e54b1f"}]
BOOTLOADERS = [{"sha256": sha256} for sha256 in MAINBOARD_PROFILES]
TARGETS = {"smart5-01.01.02.01": "patched"}

FAST_CODE, FAST_CODE_SIZE = 0xcbfc, 0x3650  # in the image; it runs at address 0
DICTIONARY, DICTIONARY_SIZE = 0xb260, 2759
# Words of the start-up code and the motors' function table, by offset in the image.
COPY_SIZE, COPY_SOURCE, CONTROL_STEP = 0x23e0, 0x23e8, 0x7c54
QIDI_CONTROL_STEP = 0x2d41
# stats_update, in the fast code: its check of whether 5 s have passed, and the word it loads for it.
STATS_CHECK, STATS_PERIOD = 0xce2e, 0xce88
STATS_TICKS = 5 * 600_000_000
# The identify command, in the fast code: the dictionary's address, last offset, length, and its length's low byte.
IDENTIFY_ADDRESS, IDENTIFY_LAST, IDENTIFY_LENGTH, IDENTIFY_LOW = 0xe334, 0xe300, 0xe30e, 0xe31a

BUILD_SCRIPT = r"""
set -eu
rm -f /etc/apt/sources.list.d/*
echo "deb [check-valid-until=no] http://snapshot.debian.org/archive/debian/$SNAPSHOT bullseye main" \
    > /etc/apt/sources.list
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --allow-downgrades --no-install-recommends \
    $PACKAGES >/dev/null 2>&1
cd /out
arm-none-eabi-gcc -mcpu=cortex-m7 -mthumb -mfpu=fpv5-sp-d16 -mfloat-abi=hard -O2 -ffreestanding -fno-math-errno \
    -fsingle-precision-constant -Wall -Wextra -Wdouble-promotion -Werror -nostdlib \
    -Wl,-T,/source/step_loss.ld,--build-id=none,-e,slip_hook -o step_loss.elf /source/step_loss.c
arm-none-eabi-objcopy -O binary step_loss.elf step_loss.bin
arm-none-eabi-nm step_loss.elf > step_loss.nm
"""


def compile_detector(output_dir: Path) -> tuple[bytes, int]:
    """The detector's bytes, state first, and the address the motors' function table calls."""
    subprocess.run(
        ["docker", "run", "--rm", "--platform", "linux/arm64", "-v", f"{SOURCE}:/source:ro",
         "-v", f"{output_dir.resolve()}:/out", "-e", f"SNAPSHOT={SNAPSHOT}", "-e", f"PACKAGES={' '.join(PACKAGES)}",
         BUILD_IMAGE, "bash", "-c", BUILD_SCRIPT], check=True)
    symbols = {line.split()[-1]: int(line.split()[0], 16)
               for line in (output_dir / "step_loss.nm").read_text().splitlines()}
    if symbols["slip_state"] != FAST_CODE_SIZE:
        raise ValueError("The detector's state isn't right after QIDI's fast code")
    return (output_dir / "step_loss.bin").read_bytes(), symbols["slip_hook"] | 1


def dictionary(stock: bytes, version: str) -> bytes:
    """QIDI's data dictionary with this build's version, compressed."""
    import zopfli.zlib

    text = zlib.decompress(stock[DICTIONARY:DICTIONARY + DICTIONARY_SIZE])
    old = json.dumps(STOCK_VERSION).encode()
    if text.count(old) != 1 or json.loads(text)["version"] != STOCK_VERSION:
        raise ValueError("Unexpected version in QIDI's data dictionary")
    return zopfli.zlib.compress(text.replace(old, json.dumps(version).encode()), numiterations=100)


def movw_r3(value: int) -> bytes:
    """Thumb-2 movw r3, #value."""
    first = 0xF240 | ((value >> 11) & 1) << 10 | (value >> 12) & 0xF
    return struct.pack("<HH", first, ((value >> 8) & 7) << 12 | 3 << 8 | value & 0xFF)


def word(value: int) -> bytes:
    return struct.pack("<I", value)


def build_image(stock: bytes, detector: bytes, hook: int, version: str, *, stats_fix: bool = True) -> dict:
    """The image that reports `version`: its bytes, and the manifest's lists of what it changes in QIDI's and appends."""
    if len(stock) != STOCK_SIZE or hashlib.sha256(stock).hexdigest() != STOCK_SHA256:
        raise ValueError(f"Not QIDI's Smart 5 mainboard image {STOCK_VERSION}")
    detector += bytes(-len(detector) % 4)
    text = dictionary(stock, version)
    padding = bytes(b"\xff" * (-STOCK_SIZE % 16))
    copy = STOCK_SIZE + len(padding)
    copied = FAST_CODE_SIZE + len(detector)
    address = BASE + copy + copied
    # The bootloader programs half-words, and the image is read back in words.
    end = bytes(-(copy + copied + len(text)) % 16)
    stats = (
        # sub.w r0, r0, sb; cmn r0, r4; bpl send -> sub.w ip, r4, sb; cmp ip, r0; bhs send
        (STATS_CHECK, bytes.fromhex("a0eb0900e0420dd5"), bytes.fromhex("a4eb090c84450dd2"),
         "stats_update: send once cur - stats_send_time, unsigned, reaches the period. QIDI's signed comparison of "
         "their sum always passes at 600 MHz."),
        (STATS_PERIOD, word(-STATS_TICKS & 0xFFFFFFFF), word(STATS_TICKS),
         "stats_update: the period, 5 s, which QIDI's comparison took negated."),
    ) if stats_fix else ()
    changes = (
        (COPY_SIZE, word(FAST_CODE_SIZE), word(copied), "Start-up: size of the fast code, now with the detector."),
        (COPY_SOURCE, word(BASE + FAST_CODE), word(BASE + copy), "Start-up: where the fast code is copied from."),
        (CONTROL_STEP, word(QIDI_CONTROL_STEP), word(hook), "Motor function table: control step -> slip_hook."),
        *stats,
        (IDENTIFY_LAST, movw_r3(DICTIONARY_SIZE - 1), movw_r3(len(text) - 1),
         "identify: last valid offset for the new data dictionary length."),
        (IDENTIFY_LENGTH, movw_r3(DICTIONARY_SIZE), movw_r3(len(text)), "identify: new data dictionary length."),
        (IDENTIFY_LOW, bytes([DICTIONARY_SIZE & 0xFF]), bytes([len(text) & 0xFF]),
         "identify: low byte of the new data dictionary length."),
        (IDENTIFY_ADDRESS, word(BASE + DICTIONARY), word(address), "identify: address of the new data dictionary."),
    )
    patches = []
    for offset, before, after, description in changes:
        if stock[offset:offset + len(before)] != before:
            raise ValueError(f"Unexpected bytes at {offset:#x}")
        if before != after:
            patches.append({"offset": hex(offset), "before": before.hex(), "after": after.hex(),
                            "description": description})
    appended = [
        {"bytes": padding.hex(), "description": "Padding."},
        {"copy": hex(FAST_CODE), "size": FAST_CODE_SIZE, "description": "QIDI's fast code, with the changes above."},
        {"bytes": detector.hex(), "description": "The detector, from firmware/smart5-mcu/step_loss.c, state first."},
        {"bytes": (text + end).hex(), "description": f"QIDI's data dictionary with version {version}, "
                                                     "otherwise the same JSON; zopfli (100 iterations), zero-filled "
                                                     "to 16 bytes."},
    ]
    patched = bytearray(stock)
    for patch in patches:
        offset, after = int(patch["offset"], 0), bytes.fromhex(patch["after"])
        patched[offset:offset + len(after)] = after
    patched += padding + patched[FAST_CODE:FAST_CODE + FAST_CODE_SIZE] + detector + text + end
    return {"image": bytes(patched), "patches": patches, "appended": appended}


def build_manifest(stock: bytes, detector: bytes, hook: int) -> dict:
    build = build_image(stock, detector, hook, PATCHED_VERSION)
    patched = build["image"]
    manifest = {
        "schema_version": 1,
        "patch_id": PATCH_ID,
        "mcu": {
            "size": STOCK_SIZE, "load_address": hex(BASE), "stock_version": STOCK_VERSION,
            "patched_version": PATCHED_VERSION, "stock_sha256": STOCK_SHA256, "patched_size": len(patched),
            "patched_sha256": hashlib.sha256(patched).hexdigest(), "superseded": SUPERSEDED,
            "patches": build["patches"], "appended": build["appended"],
        },
        "bootloaders": BOOTLOADERS,
        "targets": TARGETS,
        # The printer works with QIDI's image, so one with a bootloader nobody has captured yet keeps it.
        "optional": True,
    }
    # The detector is still the released one, and QIDI's image can be made again from a board that runs that release.
    for entry in SUPERSEDED:
        earlier = build_image(stock, detector, hook, entry["version"], stats_fix=False)["image"]
        if (len(earlier), hashlib.sha256(earlier).hexdigest()) != (entry["size"], entry["sha256"]):
            raise ValueError(f"The sources no longer make the released {entry['version']}")
        if stock_from_patched(earlier, manifest) != stock:
            raise ValueError(f"QIDI's image can't be rebuilt from {entry['version']}")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock-image", type=Path, required=True, help="S5_MCU_02.01.01.110 application image")
    parser.add_argument("--check", action="store_true", help="fail if the committed manifest differs instead of writing it")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=ROOT) as workdir:  # in the repository, which Docker on a Mac can mount
        detector, hook = compile_detector(Path(workdir))
    text = json.dumps(build_manifest(args.stock_image.read_bytes(), detector, hook), indent=2) + "\n"
    if args.check:
        if not OUTPUT.is_file() or OUTPUT.read_text() != text:
            print(f"{OUTPUT.relative_to(ROOT)} is out of date", file=sys.stderr)
            return 1
        print(f"{OUTPUT.relative_to(ROOT)} matches the sources")
        return 0
    OUTPUT.write_text(text)
    print(f"Wrote {OUTPUT.relative_to(ROOT)} (patched SHA-256 {json.loads(text)['mcu']['patched_sha256']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
