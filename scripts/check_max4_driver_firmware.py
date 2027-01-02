#!/usr/bin/env python3
"""Offline checks for the Max 4's X/Y motor driver firmware with Valve Oil's stall detector.

- The changes apply only to QIDI's pinned image, make the image the manifest names, and leave the last 32 bytes of the
  page alone, where the driver keeps its own serial number check.
- Each call the changes redirect, run in emulation, goes on to what QIDI's code called with the registers it needs, for
  every limit that is off and whenever the motor isn't too far behind. Past a limit it ends the touch, whichever way the
  motor is behind, and whole cycles don't count.
- At standstill a driver in homing state keeps its whole current, and one that isn't keeps as much as with QIDI's.
- The furthest the motor was behind is kept with and without a limit, and forgotten at the next touch.

Requires firmware/check-requirements.txt. No binaries are shipped; pass your own.
"""
from __future__ import annotations

import argparse
import json
import math
import struct
import sys
from hashlib import sha256
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_MODE_MCLASS, UC_MODE_THUMB, Uc
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R4,
                               UC_ARM_REG_S17, UC_ARM_REG_S24, UC_ARM_REG_SP, UC_CPU_ARM_CORTEX_M4)

from build_max4_driver_firmware import MANIFEST, patch_driver
from generate_max4_driver_manifest import BASE, CALLS, CODE, END, HOLD, HOLD_OLD, SETTINGS, SETTINGS_AT, SYMBOLS, call

SEEN, BEHIND = SYMBOLS["SEEN"], SYMBOLS["BEHIND"]
LIMIT = SEEN + 0x4E  # 0x89's setting
STACK = 0x20010000
SPEED = 5
OFF, ON = (0, 1, 159, 251, 400, 0xFFFF), (160, 180, 200, 250)
SAVED = [UC_ARM_REG_R4 + i for i in range(8)]  # r4 to r11, which QIDI's detector keeps its state in


class CheckFailed(Exception):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise CheckFailed(message)


def changed(manifest: dict) -> dict[int, bytes]:
    return {BASE + int(change["offset"], 0): bytes.fromhex(change["xor"]) for change in manifest["driver"]["changes"]}


def check_image(stock: bytes, manifest: dict) -> None:
    patched = patch_driver(stock, manifest)
    for bad in (patched, stock[:-1], stock[:-1] + bytes([stock[-1] ^ 1])):
        try:
            patch_driver(bad, manifest)
        except ValueError:
            continue
        raise CheckFailed("the changes went into an image that isn't QIDI's")
    require(patched[END - BASE:] == stock[END - BASE:], "the driver's serial number check would be written over")
    places = {address + i for address, xor in changed(manifest).items() for i in range(len(xor))}
    require({BASE + i for i, (a, b) in enumerate(zip(stock, patched)) if a != b} <= places, "other bytes changed")


def machine(manifest: dict) -> Uc:
    """The changed calls and the code they go to. The rest of QIDI's firmware is left out."""
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    uc.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_M4)
    for address, size in ((0x08000000, 0x20000), (0x20000000, 0x20000), (0xE000E000, 0x1000)):
        uc.mem_map(address, size)
    uc.mem_write(0xE000ED88, struct.pack("<I", 0xF << 20))  # the FPU is on
    changes = changed(manifest)
    code = bytes(value ^ 0xFF for value in changes[CODE])
    require(CODE + len(code) <= END, "the code is too long")
    uc.mem_write(CODE, code)
    for at, old, _, _ in CALLS:
        uc.mem_write(at, bytes(a ^ b for a, b in zip(call(at, SYMBOLS[old]), changes[at], strict=True)))
    return uc


def run(uc: Uc, at: int) -> tuple[int, int, int]:
    """Runs the call at `at` until it returns or goes on into QIDI's code. Where to, r0, and the return address."""
    kept = [0x1000 + i for i in range(8)]
    for register, value in zip(SAVED, kept):
        uc.reg_write(register, value)
    uc.reg_write(UC_ARM_REG_R0, SPEED)
    uc.reg_write(UC_ARM_REG_SP, STACK)
    uc.ctl_exits_enabled(True)
    uc.ctl_set_exits([at + 4, *(SYMBOLS[name] & ~1 for name in SYMBOLS if name.startswith("QIDI"))])
    uc.emu_start(at | 1, 0, count=200)
    require(uc.reg_read(UC_ARM_REG_SP) == STACK and [uc.reg_read(register) for register in SAVED] == kept,
            f"the call at {at:#x} doesn't keep QIDI's registers")
    return uc.reg_read(UC_ARM_REG_PC), uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_LR)


def check_calls(manifest: dict) -> None:
    uc = machine(manifest)
    half = struct.Struct("<HH")
    places = {name: [at for at, _, new, _ in CALLS if new == name] for _, _, name, _ in CALLS}
    for at in places["start"]:
        uc.mem_write(SEEN, half.pack(300, 1))
        where, _, back = run(uc, at)
        require((where, back) == (SYMBOLS["QIDI_START"] & ~1, at + 5), "the detector doesn't start")
        require(half.unpack(uc.mem_read(SEEN, 4)) == (0, 0), "the last touch isn't forgotten")
    lags = sorted({0, 1, 100, 159, 255, 300, 500, *(limit + by for limit in ON for by in (0, 1))})
    for limit in OFF + ON:
        uc.mem_write(LIMIT, struct.pack("<H", limit))
        for lag, sign, cycles in ((lag, sign, cycles) for lag in lags for sign in (1, -1) for cycles in (0, 1, -3, 60)):
            counts = sign * (lag + 0.5) + cycles * 1024  # halfway, so that rounding doesn't matter
            behind = lag + (sign * cycles < 0)  # the conversion rounds toward 0
            uc.mem_write(BEHIND, struct.pack("<f", counts * 2 * math.pi / 1024))
            stalls = limit in ON and behind > limit
            case = f"limit {limit}, {counts:+.1f} counts behind"
            for at in places["waiting"] + places["falling"]:
                for before in (0, 400):
                    uc.mem_write(SEEN, half.pack(before, 0))
                    where, r0, back = run(uc, at)
                    furthest, mark = half.unpack(uc.mem_read(SEEN, 4))
                    require(furthest == max(before, behind), f"{case}: {furthest} kept as the furthest")
                    if at in places["waiting"]:
                        require(where == SYMBOLS["QIDI_END" if stalls else "QIDI_LOADER"] & ~1, f"{case}: wrong way out")
                        require(stalls or back == at + 5, f"{case}: QIDI's code wouldn't come back to its detector")
                    elif stalls:
                        require((where, r0) == (at + 4, 0) and mark, f"{case}: the touch doesn't end")
                    else:
                        require((where, r0, back, mark) == (SYMBOLS["QIDI_ABS"] & ~1, SPEED, at + 5, 0),
                                f"{case}: QIDI's detector doesn't get the speed")


def check_hold(manifest: dict) -> None:
    uc = machine(manifest)
    uc.mem_write(SETTINGS_AT, struct.pack("<I", SETTINGS))
    uc.mem_write(HOLD, bytes(a ^ b for a, b in zip(HOLD_OLD, changed(manifest)[HOLD], strict=True)))
    word = lambda value: struct.unpack("<I", struct.pack("<f", value))[0]  # noqa: E731
    for run_current, home_current, keeps in ((0.7, 0.7, 1.0), (1.5, 0.7, 0.5), (0.5, 0.7, 0.5)):
        uc.mem_write(SETTINGS + 12, struct.pack("<f", run_current))
        uc.mem_write(SETTINGS + 64, struct.pack("<f", home_current))
        uc.reg_write(UC_ARM_REG_S17, word(1.0))
        uc.reg_write(UC_ARM_REG_S24, word(0.5))
        uc.emu_start(HOLD | 1, HOLD + len(HOLD_OLD), count=20)
        require(uc.reg_read(UC_ARM_REG_S17) == word(keeps),
                f"at {run_current} A with a homing current of {home_current} A it doesn't keep {keeps}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock-image", type=Path, required=True,
                        help="QD_MAX4_CLOSED_LOOP_03.01.10.15_20260907.bin from QIDI's package")
    args = parser.parse_args()
    manifest = json.loads(MANIFEST.read_text())
    stock = args.stock_image.read_bytes()
    try:
        require(sha256(stock).hexdigest() == manifest["driver"]["stock_sha256"], "not QIDI's image")
        check_image(stock, manifest)
        check_calls(manifest)
        check_hold(manifest)
    except CheckFailed as error:
        print(f"Max 4 motor driver firmware: {error}", file=sys.stderr)
        return 1
    print("Max 4 motor driver firmware checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
