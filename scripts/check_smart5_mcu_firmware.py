#!/usr/bin/env python3
"""Offline checks for the Smart 5 mainboard firmware with the step loss detector.

- The changes apply only to the pinned stock image, touch only the bytes the manifest names, and undo to QIDI's image.
- QIDI's start-up code, run in emulation on both images, leaves the same data, the same fast code, and the detector
  behind it.
- The data dictionary served by `identify`, run in emulation, differs from stock only in its version.
- The detector, run in emulation on a simulated motor, counts nothing while the motor follows, is at rest, reverses, or
  is first switched on, and counts the cycles a motor loses, with their direction, when it is pushed out of step.

scripts/check_thr_flashing.py and scripts/check_thr_recovery.py check its transfers, with this board's manifest.

Requires firmware/check-requirements.txt. No binaries are shipped; pass your own.
"""
from __future__ import annotations

import argparse
import json
import math
import struct
import sys
import zlib
from hashlib import sha256
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_MCLASS, UC_MODE_THUMB, Uc
from unicorn.arm_const import (UC_ARM_REG_FPEXC, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                               UC_ARM_REG_R3, UC_ARM_REG_SP, UC_CPU_ARM_CORTEX_M7)

from build_mcu_firmware import SMART5_MANIFEST, load_manifest, patch_mcu
from flash_thr_firmware import stock_from_patched
from thr_bootloaders import MAINBOARD_PROFILES

BASE = 0x60020000
FAST_CODE, FAST_CODE_SIZE = 0xCBFC, 0x3650
RESET, STARTED = BASE + 0x22A1, BASE + 0x6A6C  # the reset handler, and main once the memory is set up
IDENTIFY, SENDF = 0x1705, 0x35E0
CONTROL_STEP, CONTROL_STEP_POINTER = 0x2D40, 0x7C54
STATE, MAGIC = 0x3650, 0x504C5356
MOTORS = {"y": (0x200020A8, STATE + 8), "x": (0x200021DC, STATE + 80)}
STACK, END = 0x2001F000, 0x1FFF0
TICK = 20e-6
CYCLE = 0.78e-3  # m of belt in an electrical cycle, 128 steps


class CheckFailed(Exception):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise CheckFailed(message)


def machine(image: bytes) -> Uc:
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    uc.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_M7)
    for address, size in ((0, 0x20000), (0x20000000, 0x20000), (0x40000000, 0x800000), (0x60000000, 0x100000),
                          (0xE000E000, 0x2000)):
        uc.mem_map(address, size)
    uc.mem_write(BASE, image)
    return uc


def started(image: bytes) -> Uc:
    """The board's memory once QIDI's start-up code has run."""
    uc = machine(image)
    uc.mem_write(0, b"\xcc" * 0x20000)
    uc.reg_write(UC_ARM_REG_SP, 0x2001FFF8)
    uc.emu_start(RESET, STARTED, count=3_000_000)
    require(uc.reg_read(UC_ARM_REG_PC) == STARTED, "start-up didn't reach main")
    return uc


def identify(uc: Uc) -> dict:
    sent = []

    def hook(uc, address, size, user):
        sent.append([uc.reg_read(register) for register in (UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)])
        uc.emu_stop()

    handle = uc.hook_add(UC_HOOK_CODE, hook, begin=SENDF, end=SENDF)
    data = b""
    while True:
        uc.mem_write(0x20010000, struct.pack("<II", len(data), 40))
        uc.reg_write(UC_ARM_REG_R0, 0x20010000)
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_LR, END | 1)
        sent.clear()
        uc.emu_start(IDENTIFY, END, count=200)
        require(len(sent) == 1 and sent[0][0] == len(data), "identify answered the wrong offset")
        chunk = bytes(uc.mem_read(sent[0][2], sent[0][1])) if sent[0][1] else b""
        data += chunk
        if len(chunk) < 40:
            break
    uc.hook_del(handle)
    return json.loads(zlib.decompress(data))


def check_image(stock: bytes, manifest: dict) -> bytes:
    mcu = manifest["mcu"]
    require([entry["sha256"] for entry in manifest["bootloaders"]] == list(MAINBOARD_PROFILES),
            "the manifest's bootloaders aren't the ones the transfer tool knows")
    patched = patch_mcu(stock, manifest)
    require(len(patched) == mcu["patched_size"] and sha256(patched).hexdigest() == mcu["patched_sha256"],
            "patched image differs from the manifest")
    require(len(patched) % 4 == 0, "the bootloader can't program the end of an image that isn't whole words")
    for bad in (patched, stock[:-1], stock[:-1] + bytes([stock[-1] ^ 1])):
        try:
            patch_mcu(bad, manifest)
        except ValueError:
            continue
        raise CheckFailed("the patch accepted an image that is not QIDI's")
    allowed = set()
    for patch in mcu["patches"]:
        offset = int(patch["offset"], 0)
        allowed.update(range(offset, offset + len(patch["after"]) // 2))
    require({i for i in range(len(stock)) if stock[i] != patched[i]} <= allowed, "bytes changed outside the manifest")
    require(stock_from_patched(patched, manifest) == stock, "QIDI's image can't be rebuilt from the patched one")

    before, after = started(stock), started(patched)
    fast = bytes(after.mem_read(0, 0x20000))
    changed = {i for i in range(FAST_CODE_SIZE) if fast[i] != before.mem_read(i, 1)[0]}
    require({i + FAST_CODE for i in changed} <= allowed, "QIDI's fast code differs beyond the manifest")
    detector = bytes.fromhex(mcu["appended"][2]["bytes"])
    require(fast[FAST_CODE_SIZE:FAST_CODE_SIZE + len(detector)] == detector, "the detector isn't behind the fast code")
    require(set(fast[FAST_CODE_SIZE + len(detector):]) == {0xCC}, "start-up copies more than the detector")
    require(before.mem_read(0x20000000, 0x20000) == after.mem_read(0x20000000, 0x20000), "start-up data differs")
    require(struct.unpack("<II", fast[STATE:STATE + 8]) == (MAGIC, 1), "the detector's state isn't where Klipper reads it")

    old, new = identify(before), identify(after)
    require((old["version"], new["version"]) == (mcu["stock_version"], mcu["patched_version"]), "dictionary version")
    require({**new, "version": None} == {**old, "version": None}, "the dictionary differs beyond the version")
    print(f"image: {len(allowed)} bytes changed in place, start-up, dictionary, and QIDI's image rebuilt OK")
    return patched


class Motor:
    """A motor on the board whose current follows the commanded angle, with the detector running on it."""
    FLUX, RESISTANCE, INDUCTANCE, DROP = 4.2e-3, 1.2, 2.5e-3, 0.65
    MASS, FRICTION, DRAG = 0.6, 3.0, 6.0  # the toolhead's: kg, N, N s/m
    RADIUS = 39e-3 / 2 / math.pi

    def __init__(self, image: bytes, axis: str, *, inductance=1.0, resistance=1.0, flux=1.0, current=1.6):
        self.uc = uc = started(image)
        self.motor, self.state = MOTORS[axis]
        self.other = MOTORS["y" if axis == "x" else "x"][1]
        self.hook = struct.unpack_from("<I", image, CONTROL_STEP_POINTER)[0]
        self.inductance, self.resistance = self.INDUCTANCE * inductance, self.RESISTANCE * resistance
        self.flux, self.current = self.FLUX * flux, current
        self.count, self.angle, self.speed = 0, 0.0, 0.0
        self.coil = (current, 0.0)
        uc.mem_write(0xE000ED88, struct.pack("<I", 0xF << 20))  # the coprocessor access register: the FPU on
        uc.reg_write(UC_ARM_REG_FPEXC, 1 << 30)
        # QIDI's control step isn't run: the current is taken to follow the command.
        uc.mem_write(CONTROL_STEP, b"\x70\x47")

    def tick(self, count: int, push: float = 0.0) -> None:
        turn = 2 * math.pi * count / 128
        coil = (self.current * math.cos(turn), self.current * math.sin(turn))
        sin, cos = math.sin(self.angle), math.cos(self.angle)
        voltage = [self.resistance * new + self.DROP * new / self.current + self.inductance * (new - old) / TICK + emf
                   for new, old, emf in zip(coil, self.coil, (-self.flux * self.speed * sin, self.flux * self.speed * cos))]
        # The voltage over this period is what the detector saw set at the end of the last one.
        self.uc.mem_write(self.state, struct.pack("<ff", *voltage))
        self.uc.mem_write(self.motor + 0x28, struct.pack("<i", count))
        self.uc.mem_write(self.motor + 0x3C, struct.pack("<f", self.current))
        self.uc.mem_write(self.motor + 0x68, struct.pack("<ff", *coil))
        self.uc.reg_write(UC_ARM_REG_SP, STACK)
        self.uc.reg_write(UC_ARM_REG_LR, END | 1)
        self.uc.reg_write(UC_ARM_REG_R0, self.motor)
        self.uc.emu_start(self.hook, END, count=2000)
        self.coil, self.count = coil, count
        for _ in range(4):
            sin, cos = math.sin(self.angle), math.cos(self.angle)
            belt = self.speed * CYCLE / 2 / math.pi
            force = 50 * self.flux * (coil[1] * cos - coil[0] * sin) / self.RADIUS
            force -= (self.FRICTION + push) * max(-1, min(1, belt / 0.002)) + self.DRAG * belt
            self.speed += TICK / 4 * force / self.MASS * 2 * math.pi / CYCLE
            self.angle += TICK / 4 * self.speed

    def move(self, distance: float, speed: float, acceleration: float, push=(0.0, 0.0, 0.0)) -> None:
        """distance in mm, speed in mm/s; push: from, to (of the move's time), and N against the motion."""
        sign, distance = (1 if distance > 0 else -1), abs(distance)
        speed = min(speed, math.sqrt(distance * acceleration))
        ramp = speed / acceleration
        total = distance / speed + ramp
        start = self.count
        for index in range(1, int(total / TICK) + 2):
            at = min(index * TICK, total)
            if at < ramp:
                done = acceleration * at * at / 2
            elif at < total - ramp:
                done = speed * (at - ramp / 2)
            else:
                done = distance - acceleration * (total - at) ** 2 / 2
            self.tick(start + sign * round(done / (CYCLE * 1e3) * 128),
                      push[2] if push[0] * total <= at < push[1] * total else 0.0)

    def rest(self, seconds: float) -> None:
        for _ in range(int(seconds / TICK)):
            self.tick(self.count)

    def counts(self, state=None) -> dict:
        values = struct.unpack("<iIII", self.uc.mem_read((state or self.state) + 56, 16))
        return dict(zip(("cycles", "slips", "stopped", "ticks"), values))

    def lost(self) -> int:
        """Cycles the simulated rotor is ahead of the command."""
        return round(self.angle / 2 / math.pi - self.count / 128)


def check_detector(image: bytes) -> None:
    moves = ((30, 300, 10000), (-12, 150, 20000), (0.6, 60, 5000), (-0.6, 60, 5000), (40, 420, 20000), (-58, 90, 3000),
             (3, 200, 20000), (-3, 200, 20000), (5, 15, 3000))
    for axis, parameters in (("x", {}), ("y", {}), ("x", dict(resistance=1.3, inductance=0.8, flux=0.88)),
                             ("y", dict(resistance=0.8, inductance=1.2, flux=1.1, current=1.2))):
        motor = Motor(image, axis, **parameters)
        motor.rest(0.02)
        for move in moves:
            motor.move(*move)
        motor.rest(0.02)
        require(motor.lost() == 0, "the simulated motor didn't follow")
        counts = motor.counts()
        require(counts["ticks"] > 0 and not (counts["cycles"] or counts["slips"] or counts["stopped"]),
                f"{axis} {parameters}: counted a slip with the motor following: {counts}")
        require(motor.counts(motor.other)["ticks"] == 0, "the other motor's detector ran")
    print("detector: nothing counted while the motor follows, on either motor, with its constants off by up to 30 % OK")

    # A motor whose step count isn't zero when it is first switched on hasn't moved.
    motor = Motor(image, "x")
    motor.count, motor.angle = 5000, 2 * math.pi * 5000 / 128
    motor.coil = tuple(motor.current * f(motor.angle) for f in (math.cos, math.sin))
    motor.rest(0.03)
    motor.move(20, 200, 10000)
    require(motor.counts()["stopped"] == motor.counts()["slips"] == 0, "counted a slip when first switched on")
    print("detector: nothing counted when a motor is first switched on OK")

    for axis, distance, speed, push in (("x", 60, 200, (0.4, 0.45, 90)), ("x", -60, 200, (0.4, 0.45, 90)),
                                        ("y", 60, 350, (0.5, 0.6, 120)), ("y", -40, 100, (0.4, 0.44, 90))):
        motor = Motor(image, axis)
        motor.rest(0.02)
        motor.move(distance, speed, 10000, push)
        motor.rest(0.05)
        counts, lost = motor.counts(), motor.lost()
        require(lost != 0, "the push didn't make the simulated motor slip")
        require(counts["slips"] + counts["stopped"] > 0, f"missed {lost} cycles at {speed} mm/s")
        require(counts["stopped"] > 0 or abs(counts["cycles"] - lost) <= 1, f"counted {counts} for {lost} cycles")
        print(f"detector: stepper_{axis} pushed out of step at {speed} mm/s lost {lost} cycles, counted "
              f"{counts['cycles']} OK")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--stock-image", type=Path, required=True, help="S5_MCU_02.01.01.110 application image")
    args = parser.parse_args()
    manifest = load_manifest(SMART5_MANIFEST)
    stock = args.stock_image.read_bytes()
    try:
        patched = check_image(stock, manifest)
        check_detector(patched)
    except CheckFailed as error:
        print(f"FAILED: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
