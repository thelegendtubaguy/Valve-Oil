#!/usr/bin/env python3
"""Offline checks for the Smart 5 mainboard firmware with the step loss and stall detectors and the `stats` fix.

- The changes apply only to the pinned stock image, touch only the bytes the manifest names, and undo to QIDI's image.
- QIDI's start-up code, run in emulation on both images, leaves the same data, the same fast code, and the detectors
  behind it.
- The data dictionary served by `identify`, run in emulation, differs from stock only in its version.
- Klipper's `stats` message, run in emulation from many places on the 32-bit clock and across its wraps, goes out on
  every pass of the task loop with QIDI's image, and once in 5 s with this one, with the right totals.
- The detector, run in emulation on a simulated motor, counts nothing while the motor follows, is at rest, reverses, or
  is first switched on, and counts the cycles a motor loses, with their direction, when it is pushed out of step.
- QIDI's control interrupt, home commands, and stall task, run in emulation on a simulated motor, belt, and toolhead:
  with the stall detector off they do what they do without it, and the toolhead at the end of its axis costs the motor
  a cycle. With it on, the touch ends before that, nothing in free travel ends one, and no value written to it does.

scripts/check_thr_flashing.py and scripts/check_thr_recovery.py check its transfers, with this board's manifest.

Requires firmware/check-requirements.txt. No binaries are shipped; pass your own.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import struct
import sys
import zlib
from hashlib import sha256
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_MCLASS, UC_MODE_THUMB, Uc
from unicorn.arm_const import (UC_ARM_REG_FPEXC, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                               UC_ARM_REG_R3, UC_ARM_REG_R7, UC_ARM_REG_R11, UC_ARM_REG_R12, UC_ARM_REG_SP, UC_CPU_ARM_CORTEX_M7)

from build_mcu_firmware import SMART5_MANIFEST, load_manifest, patch_mcu
from flash_thr_firmware import stock_from_patched
from thr_bootloaders import MAINBOARD_PROFILES

BASE = 0x60020000
FAST_CODE, FAST_CODE_SIZE = 0xCBFC, 0x3650
RESET, STARTED = BASE + 0x22A1, BASE + 0x6A6C  # the reset handler, and main once the memory is set up
IDENTIFY, SENDF = 0x1705, 0x35E0
STATS_UPDATE, STATS_PERIOD = 0x1F1, 5 * 600_000_000
STATS_COUNT, STATS_SEND_TIME, STATS_WRAPS = 0x20002674, 0x20008228, 0x2000822C  # then its sum and sum of squares
CONTROL_STEP, CONTROL_STEP_POINTER = 0x2D40, 0x7C54
STATE, MAGIC = 0x3650, 0x504C5356
MOTORS = {"y": (0x200020A8, STATE + 8), "x": (0x200021DC, STATE + 80)}
STALL_STATE, STALL_MAGIC = 0x3AF0, 0x4C545356
STALL_WAIT, STALL_HOLD = STALL_STATE + 8, STALL_STATE + 12
STALL_MOTORS = {"y": STALL_STATE + 16, "x": STALL_STATE + 80}
STALL_RESULTS = struct.Struct("<IIffIfiI")  # limit, touches, furthest, before, ended, behind, count, ticks
NOT_ENDED, BY_QIDI, BY_US = range(3)
SLIP_HOOK = 0x3AB5  # step_loss.c's, which valve-oil.2 has in the motors' function table
LOOK_TICKS = 60_000  # 0.1 ms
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
    detectors = b"".join(bytes.fromhex(part["bytes"]) for part in mcu["appended"][2:4])
    require(fast[FAST_CODE_SIZE:FAST_CODE_SIZE + len(detectors)] == detectors, "the detectors aren't behind the fast code")
    require(set(fast[FAST_CODE_SIZE + len(detectors):]) == {0xCC}, "start-up copies more than the detectors")
    require(before.mem_read(0x20000000, 0x20000) == after.mem_read(0x20000000, 0x20000), "start-up data differs")
    require(struct.unpack("<II", fast[STATE:STATE + 8]) == (MAGIC, 1), "the detector's state isn't where Klipper reads it")
    require(struct.unpack("<IIIII", fast[STALL_STATE:STALL_STATE + 20]) == (STALL_MAGIC, 1, 1500, 10, 0),
            "the stall detector's state isn't where Klipper reads it, or it isn't off")

    old, new = identify(before), identify(after)
    require((old["version"], new["version"]) == (mcu["stock_version"], mcu["patched_version"]), "dictionary version")
    require({**new, "version": None} == {**old, "version": None}, "the dictionary differs beyond the version")
    print(f"image: {len(allowed)} bytes changed in place, start-up, dictionary, and QIDI's image rebuilt OK")
    return patched


class Stats:
    """The board's stats_update, called as its task loop does."""

    def __init__(self, image: bytes):
        self.uc, self.sent = started(image), []
        self.uc.hook_add(UC_HOOK_CODE, self.sendf, begin=SENDF, end=SENDF)

    def sendf(self, uc, address, size, user) -> None:
        self.sent.append(tuple(uc.reg_read(register) for register in (UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)))
        for register in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R12):
            uc.reg_write(register, 0xDEADBEEF)  # a call may change these
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def reset(self, clock: int) -> None:
        """As after a message at `clock`."""
        self.sent.clear()
        self.uc.mem_write(STATS_COUNT, bytes(4))
        self.uc.mem_write(STATS_SEND_TIME, struct.pack("<IIII", clock & 0xFFFFFFFF, 0, 0, 0))

    def update(self, clock: int, busy: int) -> list[tuple[int, int, int]]:
        """One pass of the task loop that ends at `clock` and was awake for `busy` ticks; returns what it sent."""
        self.sent.clear()
        for register, value in ((UC_ARM_REG_R0, clock - busy), (UC_ARM_REG_R1, clock)):
            self.uc.reg_write(register, value & 0xFFFFFFFF)
        self.uc.reg_write(UC_ARM_REG_SP, STACK)
        self.uc.reg_write(UC_ARM_REG_LR, END | 1)
        self.uc.emu_start(STATS_UPDATE, END, count=200)
        require(self.uc.reg_read(UC_ARM_REG_PC) == END and self.uc.reg_read(UC_ARM_REG_SP) == STACK,
                "stats_update didn't return")
        return list(self.sent)

    def wraps(self) -> int:
        return struct.unpack("<I", self.uc.mem_read(STATS_WRAPS, 4))[0]


def squares(total: int, busy: int) -> int:
    """Klipper's sum of squares, in units of 256 ticks^2, which stays at its highest value once it reaches it."""
    if busy > 0xFFFFF:
        return 0xFFFFFFFF
    add = (busy * busy + 255) // 256 if busy <= 0xFFFF else (busy + 255) // 256 * busy
    return min(total + add, 0xFFFFFFFF)


def check_stats(stock: bytes, patched: bytes) -> None:
    seconds, phases = 44, 16  # the clock wraps every 7.16 s
    messages = {}
    for name, image, period in (("stock", stock, 0), ("patched", patched, STATS_PERIOD)):
        board, passes, messages[name] = Stats(image), 0, 0
        for phase in range(phases):
            begin = phase * (1 << 32) // phases
            loop = random.Random(phase)
            board.reset(begin)
            clock = last = begin
            count = total = square = 0
            while clock < begin + seconds * 600_000_000:
                clock += loop.randrange(300_000, 15_000_000)  # 0.5 to 25 ms
                busy = loop.choice((900, 2_500, 40_000, 90_000) if loop.random() < 0.999 else (1_200_000,))
                count, total, square = count + 1, total + busy, squares(square, busy)
                passes += 1
                sent = board.update(clock, busy)
                if clock - last < period:
                    require(not sent, f"{name}: sent stats {clock - last} ticks after the last at clock {clock:#x}")
                    continue
                require(sent == [(count, total, square)],
                        f"{name}: sent {sent} instead of {(count, total, square)} at clock {clock:#x}")
                require(board.wraps() == clock >> 32, f"{name}: counted {board.wraps()} wraps at clock {clock:#x}")
                messages[name] += 1
                last, count, total, square = clock, 0, 0, 0
        require(messages[name] == passes if not period else messages[name] == phases * (seconds // 5),
                f"{name}: {messages[name]} stats messages in {phases} runs of {seconds} s and {passes} passes")
    # The first tick a message may go out at, and the last one before the clock is back where the last message was.
    edges = {step << 20 for step in range(1 << 12)} | {(edge + near) & 0xFFFFFFFF for near in range(-2, 3)
                                                      for edge in (0, 1 << 31, STATS_PERIOD, -STATS_PERIOD)}
    for begin in sorted(edges):
        for after in (1, STATS_PERIOD - 1, STATS_PERIOD, (1 << 32) - 1):
            board.reset(begin)
            require(len(board.update(begin + after, 1)) == (after >= STATS_PERIOD),
                    f"patched: wrong {after} ticks after a message at clock {begin:#x}")
    print(f"stats: in {phases} runs of {seconds} s, QIDI's image sent {messages['stock']} messages, one a pass, and "
          f"this one {messages['patched']}, one a period, with the right totals; {len(edges)} places on the clock OK")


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


class Axis:
    """A motor that homes an axis: QIDI's own control interrupt, home commands, and stall task, in emulation, drive a
    simulated motor, belt, and toolhead, with the frame `wall` mm away."""
    INTERRUPT, INTERRUPT_END = 0x2199, END
    SETUP_HOME, QUERY, ENABLE = BASE + 0x57FD, BASE + 0x5CF1, BASE + 0x5319
    LOOK_EVENT, TASK, TASK_END = 0x2145, 0x485, 0x54C
    ADD_TIMER, DELETE_TIMER, TRIGGER = 0x94, 0x114, 0x1F28
    MEASURE, PWM = 0x2E51, 0x3231
    ADC, PWM_ON, CLOCK = 0x403B0000, 0x401C4000, 0xE0001004
    OBJECTS, OBJECT_COUNT, OBJECT_TABLE = 0x20010100, 0x200080F8, 0x200080FC
    CUC, TRSYNC = 0x20010200, 0x20010300
    CUC_TYPE, TRSYNC_TYPE = BASE + 0x5A01, 0x1D9D
    DETECTORS = {"y": 0x20002578, "x": 0x200025B4}
    AMPERE = 2048 / 2.0625          # the current measurement's steps
    TICKS = 12_000                  # of the clock, in one of the interrupt's periods
    REASON = 7
    FLUX, RESISTANCE, INDUCTANCE, DROP = 4.2e-3, 1.2, 2.5e-3, 0.65
    ROTOR, TOOLHEAD, BELT = 0.13, 0.35, 1e5     # kg, kg, N/m
    RADIUS = 39e-3 / 2 / math.pi

    def __init__(self, image: bytes, axis: str, *, current=0.5, friction=3.0, drag=6.0, frame=2e5, resistance=1.0,
                 inductance=1.0, flux=1.0, hook=None, seed=1):
        self.uc = uc = started(image)
        uc.mem_map(0xE0001000, 0x1000)
        uc.mem_write(0xE000ED88, struct.pack("<I", 0xF << 20))  # the coprocessor access register: the FPU on
        uc.reg_write(UC_ARM_REG_FPEXC, 1 << 30)
        self.threshold = 13_000  # QIDI's detector's, in thousandths
        self.axis, self.number = axis, {"y": 0, "x": 1}[axis]
        self.motor, self.slip = MOTORS[axis]
        self.detector, self.stall = self.DETECTORS[axis], STALL_MOTORS[axis]
        self.current, self.friction, self.drag, self.frame = current, friction, drag, frame
        self.resistance, self.drop = self.RESISTANCE * resistance, self.DROP
        self.inductance, self.flux = self.INDUCTANCE * inductance, self.FLUX * flux
        self.noise = random.Random(seed)
        self.clock = 0xFFFFFFFF - 20_000_000  # wraps during the first move
        self.count, self.command = 0, 0.0
        self.rotor = self.rotor_speed = self.head = self.head_speed = 0.0
        self.coil = [current, 0.0]
        self.voltage = [0.0, 0.0]
        self.wall = math.inf
        self.look_at, self.triggers, self.stalled_at = None, [], None
        self.set_up(hook or struct.unpack_from("<I", image, CONTROL_STEP_POINTER)[0])

    def word(self, address: int, value: int) -> None:
        self.uc.mem_write(address, struct.pack("<I", value & 0xFFFFFFFF))

    def real(self, address: int, value: float) -> None:
        self.uc.mem_write(address, struct.pack("<f", value))

    def read(self, address: int, kind: str = "I"):
        return struct.unpack("<" + kind, self.uc.mem_read(address, 4))[0]

    def set_up(self, hook: int) -> None:
        """What QIDI's firmware sets as Klipper configures it, for both motors."""
        for index, (motor, _) in enumerate(MOTORS.values()):
            for offset, value in ((0x0, 0x403DC000 + 0x4000 * index), (0x4, 3000), (0x8, 1500), (0xC, -1500), (0x2C, 8),
                                  (0x30, 0x20000044), (0x34, 0x20001044), (0x58, 2048), (0x5C, 2048),
                                  (0x110, self.PWM), (0x11C, self.MEASURE), (0x120, hook)):
                self.word(motor + offset, value)
            for offset, value in ((0x14, 2.0625), (0x18, 36.3), (0x38, 0.954), (0x3C, self.current),
                                  *((regulator + offset, value) for regulator in (0x70, 0xB4) for offset, value in
                                    ((0x4, 0.3), (0xC, 1.0), (0x14, 1.0), (0x18, 0.1)))):
                self.real(motor + offset, value)
        for detector in self.DETECTORS.values():
            self.real(detector, 13.0)
            self.word(detector + 0x14, 13)
        self.word(self.PWM_ON, 1 << 16)
        self.word(self.OBJECT_TABLE, self.OBJECTS)
        self.uc.mem_write(self.OBJECT_COUNT, b"\x02")
        self.uc.mem_write(self.OBJECTS, struct.pack("<IIII", self.CUC_TYPE, self.CUC, self.TRSYNC_TYPE, self.TRSYNC))
        for function in (self.ADD_TIMER, self.DELETE_TIMER, self.TRIGGER):
            self.uc.mem_write(function, b"\x70\x47")  # returns at once: this class runs the timer and notes the trigger
        self.uc.hook_add(UC_HOOK_CODE, lambda uc, *_: self.triggers.append(
            (uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1), self.clock)), begin=self.TRIGGER, end=self.TRIGGER)

    def call(self, function: int, argument: int = 0, *, end: int = END) -> None:
        uc = self.uc
        uc.mem_write(self.CLOCK, struct.pack("<I", self.clock))
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_LR, END | 1)
        uc.reg_write(UC_ARM_REG_R0, argument)
        uc.emu_start(function, end, count=5000)
        require(uc.reg_read(UC_ARM_REG_PC) == end, f"{function:#x} didn't return")

    def send(self, handler: int, *arguments: int) -> None:
        self.uc.mem_write(0x20010000, struct.pack(f"<{len(arguments)}I", *(a & 0xFFFFFFFF for a in arguments)))
        self.call(handler, 0x20010000)
        if handler == self.QUERY:
            self.look_at = self.read(self.CUC + 8) if arguments[1] else None

    def tick(self, position: float) -> None:
        """A period of the interrupt with the steps at `position`, mm."""
        uc = self.uc
        self.clock = (self.clock + self.TICKS) & 0xFFFFFFFF
        self.command = position
        self.count = math.floor(position / (CYCLE * 1e3) * 128 + 0.5)
        self.word(self.motor + 0x28, self.count)
        raw = [2048 + round((value + self.noise.gauss(0, 0.003)) * self.AMPERE)
               * (1 if self.read(self.motor + duty, "i") >= 0 else -1)
               for value, duty in zip(self.coil, (0x50, 0x54))]
        supply = round(22.2 * 4096 / 36.3)
        done, currents, rest = {"y": (1, 0x28, 0xC8), "x": (2, 0x50, 0xF0)}[self.axis]
        self.word(self.ADC + 4, done)
        self.word(self.ADC + currents, raw[0] | supply << 16)
        uc.mem_write(0x200083CA, struct.pack("<H", supply))  # both motors' supply is measured with Y's currents
        self.word(self.ADC + rest, raw[1] | supply << 16)
        self.call(self.INTERRUPT)
        if self.read(self.detector + 8) & 0xFFFF != 0x101:
            self.stalled_at = None
        elif self.stalled_at is None:
            self.stalled_at = self.clock
        if self.look_at is not None and (self.clock - self.look_at) & 0xFFFFFFFF < 1 << 31:
            self.call(self.LOOK_EVENT, self.CUC)
            self.look_at = self.read(self.CUC + 8)
            uc.reg_write(UC_ARM_REG_R7, STACK + 8)
            uc.reg_write(UC_ARM_REG_R11, self.OBJECT_TABLE)
            triggers = len(self.triggers)
            self.call(self.TASK, end=self.TASK_END)
            require(len(self.triggers) == triggers or self.clock - self.stalled_at & 0xFFFFFFFF <= LOOK_TICKS,
                    "the board took longer than 0.1 ms to end the touch")
        self.turn()
        self.voltage = [self.read(self.motor + 0x48, "f"), self.read(self.motor + 0x4C, "f")]

    def turn(self) -> None:
        """A period of the motor, the belt, and the toolhead, in units of m and N along the belt."""
        steps = 4
        time, turn = TICK / steps, 2 * math.pi / CYCLE
        belt_damping = 0.2 * math.sqrt(self.BELT * self.ROTOR)
        frame_damping = 0.3 * math.sqrt(self.frame * self.TOOLHEAD)
        for _ in range(steps):
            sin, cos = math.sin(self.rotor * turn), math.cos(self.rotor * turn)
            emf = self.flux * self.rotor_speed * turn
            for index, back in enumerate((-emf * sin, emf * cos)):
                current = self.coil[index]
                lost = self.resistance * current + self.drop * max(-1, min(1, current / 0.05))
                self.coil[index] += time * (self.voltage[index] - lost - back) / self.inductance
            force = 50 * self.flux * (self.coil[1] * cos - self.coil[0] * sin) / self.RADIUS
            belt = self.BELT * (self.rotor - self.head) + belt_damping * (self.rotor_speed - self.head_speed)
            into = self.head - self.wall
            frame = max(0.0, self.frame * into + frame_damping * self.head_speed) if into > 0 else 0.0
            self.rotor_speed += time * (force - belt) / self.ROTOR
            self.head_speed += time * (belt - self.friction * max(-1, min(1, self.head_speed / 0.002))
                                       - self.drag * self.head_speed - frame) / self.TOOLHEAD
            self.rotor += time * self.rotor_speed
            self.head += time * self.head_speed

    def behind(self) -> float:
        """Steps the simulated rotor is behind the commanded ones, 128 a cycle."""
        return (self.command * 1e-3 - self.rotor) / CYCLE * 128

    def move(self, distance: float, speed=50.0, acceleration=10000.0) -> bool:
        """Moves up to `distance` mm until the board ends the touch, and returns whether it did."""
        sign, distance, start = (1 if distance > 0 else -1), abs(distance), self.command
        ramp, triggers = speed / acceleration, len(self.triggers)
        total = distance / speed + ramp
        for index in range(1, int(total / TICK) + 2):
            at = min(index * TICK, total)
            if at < ramp:
                done = acceleration * at * at / 2
            elif at < total - ramp:
                done = speed * (at - ramp / 2)
            else:
                done = distance - acceleration * (total - at) ** 2 / 2
            self.tick(start + sign * done)
            if len(self.triggers) > triggers:
                return True
        return False

    def rest(self, seconds: float) -> None:
        for _ in range(round(seconds / TICK)):
            self.tick(self.command)

    def arm(self) -> None:
        """What klippy/extras/cuc.py sends as a touch begins, 0.25 s before the motor moves."""
        began = self.clock + 150_000_000
        self.send(self.QUERY, 0, 1000)
        self.send(self.SETUP_HOME, 0, began, self.threshold, self.number, 1, self.REASON, 5)
        self.clock = (self.clock + 117_000_000) & 0xFFFFFFFF  # nothing happens here until the board arms at 0.2 s
        self.rest(0.055)
        require(self.read(self.detector + 8) & 0xFFFF == 1, "the board didn't arm")

    def disarm(self) -> None:
        self.send(self.SETUP_HOME, 0, 0, 0, self.number, 0, 0, 0)
        self.send(self.QUERY, 0, 0)
        self.rest(0.002)

    def touch(self, travel: float, past=5.0) -> dict:
        """A touch toward the frame `travel` mm away."""
        self.wall = self.head + travel * 1e-3
        before, start = self.turns(), self.command
        self.arm()
        triggers = len(self.triggers)
        ended = self.move(travel + past)
        if ended:
            require(self.triggers[triggers:] == [(self.TRSYNC, self.REASON, self.clock)], "the wrong trigger")
            require(self.read(self.CUC + 0x20) == self.clock, "the wrong trigger clock")
            require(not self.read(self.detector + 8) & 0xFFFF and not self.uc.mem_read(self.CUC + 0x1C, 1)[0],
                    "QIDI's task left the detector on")
        # The trigger stops the steps on the board itself
        self.rest(0.001)
        found = self.found()
        self.rest(0.05)
        self.disarm()
        lost = before - self.turns()
        self.wall = math.inf
        self.rest(0.05)
        require(self.found() == found, "what the detector found changed after the touch")
        return {**found, "triggered": ended, "lost": lost, "past": self.command - start - travel}

    def turns(self) -> int:
        """Whole cycles the rotor is ahead of the steps, with the frame pushing it by less than half of one."""
        return -round(self.behind() / 128)

    def found(self) -> dict:
        values = STALL_RESULTS.unpack(self.uc.mem_read(self.stall, STALL_RESULTS.size))
        return dict(zip(("limit", "touches", "furthest", "before", "ended", "behind", "count", "ticks"), values))

    def watch(self, on: bool) -> None:
        """Runs the detectors outside of a touch, where they can't end anything."""
        self.send(self.ENABLE, 0, int(on))

    def state(self) -> bytes:
        """Everything in the board's memory but the stall detector's own state, the stack, and what calls the hook."""
        uc = self.uc
        for motor, _ in MOTORS.values():
            self.word(motor + 0x120, 0)
        return b"".join(bytes(uc.mem_read(start, end - start)) for start, end in
                        ((0, STALL_STATE), (0x20000000, 0x20010000), (0x20010100, STACK - 0x200)))


def check_stall(image: bytes) -> None:
    # Off, as the image starts, the board does what it does without the stall detector.
    for axis in "xy":
        boards = [Axis(image, axis, hook=hook) for hook in (SLIP_HOOK, None)]
        without, off = [[board.touch(travel) for travel in (9, 12)] for board in boards]
        require(boards[0].state() == boards[1].state() and boards[0].triggers == boards[1].triggers,
                f"{axis}: the stall detector changes something while it is off")
        require(all(touch["lost"] == 1 for touch in off), f"{axis}: QIDI's detector ended a touch without a lost cycle")
        require([touch["ended"] for touch in off] == [BY_QIDI, BY_QIDI] and [t["touches"] for t in off] == [1, 2],
                f"{axis}: wrong results of QIDI's touches: {off}")
        qidi = min(touch["past"] for touch in off)
        for limit, lost in ((24, 0), (28, 0), (36, None)):
            board = Axis(image, axis)
            board.word(board.stall, limit)
            for touch in (board.touch(travel) for travel in (9, 12)):
                require(touch["triggered"] and touch["ended"] == BY_US and 0 < touch["past"] < qidi - (0.1 if lost == 0 else 0),
                        f"{axis}: at a limit of {limit}, {touch} against {qidi:.2f} mm past the frame with QIDI's")
                require(lost is None or touch["lost"] == lost, f"{axis}: lost a cycle at a limit of {limit}: {touch}")
                require(limit < touch["behind"] < limit + 8 and touch["before"] < 20, f"{axis}: wrong results: {touch}")
    print("stall: off, the same as without it, with a cycle lost at each touch; at 24 and 28 steps none lost, and at "
          "36 steps a slightly shorter push OK")

    # On the current and with the threshold for QIDI's detector that klippy/extras/cuc.py homes with.
    printers = (dict(friction=5.0, drag=20.0), dict(resistance=1.25, inductance=0.9, flux=0.95),
                dict(resistance=0.85, inductance=1.1, flux=1.05, frame=5e4), dict(frame=4e5))
    for index, printer in enumerate(printers):
        for limit in (22, 16):
            board = Axis(image, "xy"[index % 2], current=0.6, **printer)
            board.threshold = 18_000
            board.word(board.stall, limit)
            touch = board.touch(9)
            require(touch["ended"] == BY_US and touch["past"] > 0 and not touch["lost"], f"{printer}: {touch}")
        board = Axis(image, "xy"[index % 2], current=0.6, **printer)
        board.threshold = 18_000
        for travel in (9, 0.3):
            touch = board.touch(travel)
            require(touch["ended"] == BY_QIDI and touch["past"] > 0 and touch["lost"] == 1, f"{printer}: {touch}")
    print("stall: on 0.6 A no cycle lost at 22 and 16 steps, and QIDI's detector ends a touch at 18 V^2 OK")

    furthest = 0.0
    for index, printer in enumerate(printers):
        board = Axis(image, "xy"[index % 2], current=0.6, **printer)
        # A limit, wait, and hold this short aren't taken.
        for address, value in ((board.stall, 1), (STALL_WAIT, 0), (STALL_HOLD, 0)):
            board.word(address, value)
        # More than QIDI's detector can see, since its own false stalls aren't what this looks for.
        board.threshold = 900_000
        board.real(board.detector, 900.0)
        board.rest(0.02)
        for distance in (40, -40):
            board.watch(True)
            board.move(distance)
            board.rest(0.01)
            board.watch(False)
            board.rest(0.001)
            found = board.found()
            require(found["ended"] == NOT_ENDED and 2 < found["furthest"] < 17, f"{printer}: in free travel, {found}")
            furthest = max(furthest, found["furthest"])
        require(not board.triggers, "a detector no touch armed ended something")
        touch = board.touch(8)
        require(touch["ended"] == BY_US and not touch["lost"], f"{printer}: {touch}")
    print(f"stall: nothing in free travel, at most {furthest:.0f} steps behind, with the least limit, wait, and hold OK")

    for limit, wait, hold in ((0xFFFFFFFF, 0, 0), (36, 0xFFFFFFFF, 25), (36, 1500, 0xFFFFFFFF), (0x80000000,) * 3):
        board = Axis(image, "x")
        for address, value in ((board.stall, limit), (STALL_WAIT, wait), (STALL_HOLD, hold)):
            board.word(address, value)
        touch = board.touch(8)
        require(touch["triggered"] and 0 < touch["past"] < 1.2, f"{limit:#x}, {wait:#x}, {hold:#x}: {touch}")
    board = Axis(image, "y")
    board.word(board.stall, 24)
    touch = board.touch(0.3)
    require(touch["triggered"] and touch["ended"] == BY_QIDI and not touch["furthest"], f"from the frame: {touch}")
    print("stall: a touch ends whatever is written, and QIDI's detector ends one that starts at the frame OK")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--stock-image", type=Path, required=True, help="S5_MCU_02.01.01.110 application image")
    args = parser.parse_args()
    manifest = load_manifest(SMART5_MANIFEST)
    stock = args.stock_image.read_bytes()
    try:
        patched = check_image(stock, manifest)
        check_stats(stock, patched)
        check_detector(patched)
        check_stall(patched)
    except CheckFailed as error:
        print(f"FAILED: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
