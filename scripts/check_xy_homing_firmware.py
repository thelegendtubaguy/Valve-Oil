#!/usr/bin/env python3
"""Offline check that either X/Y motor's stall ends a touch on the Plus 5, Q2 and Q2C, on the mainboard firmware they run.

Klipper's own endstop code (klipper/klippy/mcu.py) homes on QIDI's mainboard images in emulation, with two simulated
TMC2240s whose DIAG pins go low once they measure a stall. The Plus 5's 02.01.01.12 counts the endstops a move arms and
waits for as many to trigger. The Q2's and Q2C's 02.01.01.09 doesn't, and has no command to reset a count.

- A touch ends at the first motor to stall, also when the other never does, when it stalls in free travel, and when the
  toolhead starts at the frame. Both motors stop, and Klipper gets the time of that stall, from the homing axis' endstop.
- The next touch, of the same axis, the other, or another endstop, isn't held up by the last one.
- With firmware that has no reset and isn't known to trigger at the first, a touch is the homing motor's alone.

Requires firmware/check-requirements.txt. No binaries are shipped; pass your own.
"""
from __future__ import annotations

import argparse
import struct
import sys
import types
from dataclasses import dataclass
from pathlib import Path

from unicorn import (UC_ARCH_ARM, UC_HOOK_BLOCK, UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MODE_MCLASS,
                     UC_MODE_THUMB, Uc)
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_PRIMASK, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP, UC_CPU_ARM_CORTEX_M4)

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

from check_mcu_firmware import CheckFailed, require  # noqa: E402
from installer.tests.helpers import load_source  # noqa: E402

KLIPPY = ROOT / "klipper/klippy"
BASE, END = 0x08008000, 0x08000000
STACK = 0x20020000
ARGUMENTS = 0x10000000  # memory QIDI's image doesn't use


@dataclass(frozen=True)
class Firmware:
    """Where QIDI's image has what the emulation calls and looks at."""
    startup: int  # clears the memory and calls main
    alloc_init: int
    tasks: int
    timer_dispatch: int
    sendf: int
    oids: int
    commands: dict[str, int]


MAIN_CALL = 0xA0  # in the start-up code
COMMANDS = ("allocate_oids", "config_trsync", "config_endstop", "config_stepper", "finalize_config", "trsync_start",
            "trsync_trigger", "stepper_stop_on_trigger", "set_next_step_dir", "queue_step", "reset_step_clock",
            "endstop_home", "endstop_query_state", "endstop_sync_reset")
FIRMWARES = {
    # The Plus 5's and Max 4's
    "02.01.01.12": Firmware(0x0800BBC4, 0x08008B44, 0x0800EF88, 0x08008E8C, 0x080085DC, 0x20000068, dict(zip(COMMANDS, (
        0x08008BD8, 0x08009724, 0x080096F0, 0x080093AC, 0x08009050, 0x0800985C, 0x08009ACA, 0x08009CE8, 0x08009556,
        0x080094C8, 0x08009584, 0x080097E8, 0x08009794, 0x080095F8)))),
    # The Q2's and Q2C's, which has no endstop_sync_reset
    "02.01.01.09": Firmware(0x0800D948, 0x08008B00, 0x0800F64C, 0x08008E48, 0x08008658, 0x20000060, dict(zip(COMMANDS, (
        0x08008B94, 0x080096CC, 0x08009698, 0x08009368, 0x0800900C, 0x0800A1FC, 0x0800A26C, 0x0800A174, 0x08009534,
        0x08009484, 0x08009562, 0x0800A198, 0x0800976C)))),
}
TIMERS, TASKS_STATUS = 0x20000000, 0x20000008
CLOCK, MS = 168_000_000, 168_000
START = 30 * MS
GPIO, PORTS = 0x40020000, 3
CYCCNT = 0xE0001004
TRSYNC, X_STOP, Y_STOP, X_STEPS, Y_STEPS, Z_STOP = range(6)
STOPS, OTHER = {"x": X_STOP, "y": Y_STOP}, {"x": "y", "y": "x"}
DIAG = {"x": (2, 0), "y": (1, 8)}  # each driver's pin, as port and bit
FULL_STEP, STEP_TICKS = 32, 18_613  # steps, and the time of one at 55 mm/s


def pin(name: str) -> int:
    return (ord(name[1]) - ord("A")) * 16 + int(name[2:])


class Driver:
    """A TMC2240's StallGuard, which measures once per full step."""

    def __init__(self, phase: int):
        self.steps, self.phase = 0, phase


class Board:
    """QIDI's image on a simulated mainboard: timers interrupt whatever runs, and the task loop runs when it's asked to."""

    def __init__(self, image: bytes, *, firmware: str, phases=(5, 17), contact: float = 1e9, first: str = "",
                 alone: str = ""):
        self.at = FIRMWARES[firmware]
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        uc.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_M4)
        for address, size in ((ARGUMENTS, 0x1000), (0x08000000, 0x100000), (0x20000000, 0x20000), (0x40000000, 0x80000),
                              (0x50000000, 0x40000), (0xE0000000, 0x100000)):
            uc.mem_map(address, size)
        uc.mem_write(BASE, image)
        uc.mem_write(0x20000000, b"\xA5" * 0x20000)
        self.now, self.due, self.in_timer, self.stopping = MS, 1 << 40, False, False
        self.odr, self.idr = [0] * PORTS, [0xFFFF] * PORTS
        self.sent = []
        self.drivers = {"x": Driver(phases[0]), "y": Driver(phases[1])}
        self.contact, self.first, self.alone = contact, first, alone
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.emu_start(self.at.startup | 1, self.at.startup + MAIN_CALL, count=300_000)
        require(uc.reg_read(UC_ARM_REG_PC) == self.at.startup + MAIN_CALL, "start-up didn't reach main")
        uc.reg_write(UC_ARM_REG_PRIMASK, 0)
        uc.hook_add(UC_HOOK_BLOCK, self._block)
        uc.hook_add(UC_HOOK_CODE, self._sendf, begin=self.at.sendf, end=self.at.sendf)
        uc.hook_add(UC_HOOK_MEM_READ, self._read_clock, begin=CYCCNT, end=CYCCNT + 3)
        uc.hook_add(UC_HOOK_MEM_READ, self._read_pins, begin=GPIO, end=GPIO + 0x400 * PORTS - 1)
        uc.hook_add(UC_HOOK_MEM_WRITE, self._write_pins, begin=GPIO, end=GPIO + 0x400 * PORTS - 1)
        uc.hook_add(UC_HOOK_MEM_WRITE, self._timers_changed, begin=TIMERS, end=TIMERS + 3)
        self.call(self.at.alloc_init)
        self.command("allocate_oids", 8)
        self.command("config_trsync", TRSYNC)
        for oid, name in ((X_STOP, "PC0"), (Y_STOP, "PB8"), (Z_STOP, "PC1")):
            self.command("config_endstop", oid, pin(name), 0)
        for oid, step, direction in ((X_STEPS, "PC14", "PC13"), (Y_STEPS, "PB4", "PB3")):
            self.command("config_stepper", oid, pin(step), pin(direction), 0xFFFFFFFF, 0)
        self.command("finalize_config", 1)

    # ---- the processor

    def word(self, address: int) -> int:
        return struct.unpack("<I", self.uc.mem_read(address, 4))[0]

    def _next_due(self) -> None:
        waketime = self.word(self.word(TIMERS) + 8) if self.word(TIMERS) else self.now + MS
        self.due = self.now + ((waketime - self.now + 0x80000000) & 0xFFFFFFFF) - 0x80000000

    def _timers_changed(self, uc, access, address, size, value, user):
        self.due = 0  # looked up again at the next block

    def _block(self, uc, address, size, user):
        self.now += max(1, size * 3 // 4)  # 1.5 clock ticks for each half-word of code, for flash and branches
        if self.in_timer or self.now < self.due or uc.reg_read(UC_ARM_REG_PRIMASK) & 1:
            return
        self._next_due()
        if self.now >= self.due:
            self.stopping = True
            uc.emu_stop()

    def _run(self, start: int) -> None:
        while True:
            self.uc.emu_start(start | 1, END, count=3_000_000)
            start = self.uc.reg_read(UC_ARM_REG_PC)
            if not self.stopping:
                require(start == END, f"stopped at {start:#x}")
                return
            self.stopping = False
            saved = self.uc.context_save()
            self.timers()
            self.uc.context_restore(saved)

    def timers(self) -> None:
        """Klipper's timer interrupt: every timer that is due."""
        self.in_timer = True
        sp = self.uc.reg_read(UC_ARM_REG_SP)
        self._next_due()
        while self.now >= self.due:
            self.uc.reg_write(UC_ARM_REG_SP, sp - 32)  # what the processor saves
            self.uc.reg_write(UC_ARM_REG_LR, END | 1)
            self.uc.reg_write(UC_ARM_REG_PRIMASK, 1)
            self.uc.emu_start(self.at.timer_dispatch | 1, END, count=100_000)
            require(self.uc.reg_read(UC_ARM_REG_PC) == END, "a timer didn't return")
            self._next_due()
        self.uc.reg_write(UC_ARM_REG_PRIMASK, 0)
        self.uc.reg_write(UC_ARM_REG_SP, sp)
        self.in_timer = False

    def call(self, function: int, *arguments: int) -> int:
        for register, value in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2), arguments):
            self.uc.reg_write(register, value)
        self.uc.reg_write(UC_ARM_REG_SP, STACK)
        self.uc.reg_write(UC_ARM_REG_LR, END | 1)
        self._run(function)
        return self.uc.reg_read(UC_ARM_REG_R0)

    def command(self, name: str, *arguments: int) -> list[list[int]]:
        """Run a command as Klipper sends it. Returns what the board answers, each answer's first four values."""
        self.uc.mem_write(ARGUMENTS, struct.pack(f"<{len(arguments)}I", *arguments))
        before = len(self.sent)
        self.call(self.at.commands[name], ARGUMENTS)
        return self.sent[before:]

    def _sendf(self, uc, address, size, user):
        values = [uc.reg_read(register) for register in (UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)]
        values.append(struct.unpack("<I", uc.mem_read(uc.reg_read(UC_ARM_REG_SP), 4))[0])
        self.sent.append(values)
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def run_until(self, done, limit: int) -> None:
        """Klipper's main loop: passes of the task loop when one is asked for, and sleep up to the next timer."""
        end = self.now + limit
        while self.now < end and not done():
            if self.uc.mem_read(TASKS_STATUS, 1)[0] == 0:
                self.uc.mem_write(TASKS_STATUS, b"\x01")
                self.call(self.at.tasks)
            else:
                self._next_due()
                self.now = max(self.now, min(self.due, end))
                self.timers()

    # ---- the pins

    def _read_clock(self, uc, access, address, size, value, user):
        uc.mem_write(CYCCNT, struct.pack("<I", self.now & 0xFFFFFFFF))

    def _read_pins(self, uc, access, address, size, value, user):
        port, offset = divmod(address - GPIO, 0x400)
        if offset == 0x10:
            uc.mem_write(address, struct.pack("<I", self.idr[port]))

    def _write_pins(self, uc, access, address, size, value, user):
        port, offset = divmod(address - GPIO, 0x400)
        before = self.odr[port]
        if offset == 0x18:
            after = before & ~(value >> 16) | value & 0xFFFF
            uc.mem_write(GPIO + port * 0x400 + 0x14, struct.pack("<I", after))
        elif offset == 0x14:
            after = value & 0xFFFF
        else:
            return
        self.odr[port], changed = after, before ^ after
        for name, at, step, direction in (("x", 2, 14, 13), ("y", 1, 4, 3)):
            if port == at and changed >> step & 1:
                self._step(name, 1 if after >> direction & 1 else -1)

    def _step(self, name: str, direction: int) -> None:
        driver = self.drivers[name]
        driver.steps += direction
        if (driver.steps + driver.phase) % FULL_STEP:
            return
        # A new measurement. From the frame on, the load stalls the motor in 0.7 mm, and the one named `first` in half that.
        past = -1 if self.alone not in ("", name) else abs(driver.steps) - self.contact
        self.set_diag(name, past * (2 if name == self.first else 1) < 115)

    def set_diag(self, name: str, high: bool) -> None:
        port, bit = DIAG[name]
        self.idr[port] = self.idr[port] & ~(1 << bit) | high << bit

    def triggered(self) -> bool:
        trsync = self.word(self.word(self.at.oids) + 8 * TRSYNC + 4)
        return not self.uc.mem_read(trsync + 0x20, 1)[0] & 1


def klipper_mcu():
    """mcu.py, without the C library, whose trdispatch only matters to touches over two boards."""
    library = types.SimpleNamespace(**{name: lambda *args: None for name in (
        "trdispatch_alloc", "trdispatch_mcu_alloc", "trdispatch_mcu_setup", "trdispatch_start", "trdispatch_stop", "free")})
    ffi = types.SimpleNamespace(gc=lambda value, free: value)
    stand_ins = {name: types.ModuleType(name) for name in ("serialhdl", "msgproto", "pins", "chelper", "clocksync")}
    stand_ins["chelper"].get_ffi = lambda: (ffi, library)
    return load_source("vo_check_klippy_mcu", KLIPPY / "mcu.py", stand_ins=stand_ins)


class Mcu:
    """Klipper's side of the emulated board: a command goes out at once, and a completion waits for the trigger."""

    def __init__(self, board: Board, version: str):
        self.board, self.version = board, version
        self.oids, self.config = [], []
        self._serial = types.SimpleNamespace(get_serialqueue=lambda: None)

    def get_printer(self):
        completion = types.SimpleNamespace(wait=lambda: self.board.run_until(self.board.triggered, self.travel),
                                           complete=lambda value: None)
        return types.SimpleNamespace(get_reactor=lambda: types.SimpleNamespace(completion=lambda: completion),
                                     register_event_handler=lambda *args: None, command_error=CheckFailed)

    def get_name(self):
        return "mcu"

    def get_status(self, eventtime=None):
        return {"mcu_version": self.version}

    def is_fileoutput(self):
        return False

    def create_oid(self):
        return self.oids.pop(0)

    def alloc_command_queue(self):
        return None

    def add_config_cmd(self, command, is_init=False, on_restart=False):
        pass

    def register_config_callback(self, callback):
        self.config.append(callback)

    def register_serial_response(self, callback, message, oid=None):
        return types.SimpleNamespace(unregister=lambda: None)

    def lookup_command(self, message, cq=None):
        name = message.split()[0]

        def send(arguments, minclock=0, reqclock=0):
            if name != "trsync_set_timeout":  # the emulated touches have no time limit
                self.board.command(name, *(argument & 0xFFFFFFFF for argument in arguments))
        return types.SimpleNamespace(send=send, get_command_tag=lambda: 0)

    def try_lookup_command(self, message):
        return self.lookup_command(message) if message.split()[0] in self.board.at.commands else None

    def lookup_query_command(self, message, response, oid=None, cq=None, is_async=False):
        name, keys = message.split()[0], [part.split("=")[0] for part in response.split()[1:]]
        return types.SimpleNamespace(
            send=lambda arguments: dict(zip(keys, self.board.command(name, *arguments)[0])))

    def seconds_to_clock(self, seconds):
        return int(seconds * CLOCK)

    def print_time_to_clock(self, print_time):
        return int(round(print_time * CLOCK))

    def clock_to_print_time(self, clock):
        return clock / CLOCK

    def clock32_to_clock64(self, clock):
        return self.board.now + ((clock - self.board.now + 0x80000000) & 0xFFFFFFFF) - 0x80000000


class Printer:
    def __init__(self, klippy, image: bytes, firmware: str, *, paired: bool = True, version: str = "", **options):
        self.board = Board(image, firmware=firmware, **options)
        self.mcu = Mcu(self.board, version or firmware)
        self.endstops = {}
        for axis in "xy":
            self.mcu.oids = [STOPS[axis], TRSYNC]
            self.endstops[axis] = klippy.MCU_endstop(self.mcu, {"pin": axis.upper(), "pullup": 0, "invert": 1})
            for oid in (X_STEPS, Y_STEPS):
                self.endstops[axis].add_stepper(types.SimpleNamespace(
                    get_mcu=lambda: self.mcu, get_name=lambda oid=oid: f"motor {oid}", get_oid=lambda oid=oid: oid,
                    note_homing_end=lambda: None))
        if paired:
            for axis in "xy":
                self.endstops[axis].end_at_either(self.endstops[OTHER[axis]])
        for callback in self.mcu.config:
            callback()

    def touch(self, axis: str, travel_ms: int = 600, steps: int = 60_000) -> tuple[float, int]:
        """A touch as klippy/extras/homing.py does one. Returns when Klipper says it ended, 0 for never, in clock ticks
        from the first step, and the steps of each motor."""
        board, endstop = self.board, self.endstops[axis]
        board.now = max(board.now + 100 * MS, START)
        board.timers()
        for name, driver in board.drivers.items():
            driver.steps = 0
            board.set_diag(name, True)
        self.mcu.travel = travel_ms * MS
        begin = board.now + 20 * MS
        endstop.endstop_sync_reset()
        endstop.home_start(begin / CLOCK, .000015, 4, STEP_TICKS / CLOCK)
        for oid, direction in ((X_STEPS, 1), (Y_STEPS, 0)):
            board.command("reset_step_clock", oid, begin & 0xFFFFFFFF)
            board.command("set_next_step_dir", oid, direction)
            board.command("queue_step", oid, STEP_TICKS, steps, 0)
        ended = endstop.home_wait(1e9)
        x, y = (abs(driver.steps) for driver in board.drivers.values())
        board.run_until(lambda: False, 20 * MS)
        if ended:
            require(x == y == abs(board.drivers["x"].steps), f"{axis}: steps went on after the end")
        return (ended * CLOCK - begin if ended else 0.), x


def check(klippy, image: bytes, firmware: str) -> None:
    for axis in "xy":
        for phases in ((5, 17), (30, 2)):
            options = dict(contact=700, phases=phases)
            for name, extra in (("the homing motor", {"first": axis}), ("the other motor", {"first": OTHER[axis]}),
                                ("only the other motor", {"alone": OTHER[axis]})):
                label = f"{firmware} {axis.upper()}, {name} stalls first"
                ended, steps = Printer(klippy, image, firmware, **options, **extra).touch(axis)
                alone, before = Printer(klippy, image, firmware, paired=False, **options, **extra).touch(axis, 200)
                # The stall is measured with a step, and the endstop's four samples end within three more.
                require(ended and steps % FULL_STEP in {(-phase + more) % FULL_STEP for phase in (*phases, *(-p for p in phases))
                                                        for more in range(4)}, f"{label}: {ended}, {steps}")
                require(abs(ended / STEP_TICKS - steps) < 3, f"{label}: Klipper has {ended / STEP_TICKS:.1f} for {steps}")
                if extra.get("alone"):
                    require(not alone, f"{label}: the homing motor alone ended it")
                elif name == "the homing motor":
                    require((ended, steps) == (alone, before), f"{label}: {steps}, {before} on its own")
                else:
                    require(steps < before, f"{label}: {steps}, {before} on its own")
    print(f"{firmware}: a touch ends at the first motor to stall, with its time, OK")

    for axis in "xy":
        # A load that is there from the first step
        printer = Printer(klippy, image, firmware, contact=0)
        ended, steps = printer.touch(axis)
        require(ended and steps <= 150, f"{firmware}: from the frame it took {steps} steps")
        printer = Printer(klippy, image, firmware, contact=250, alone=OTHER[axis])
        ended, steps = printer.touch(axis)
        require(ended and 250 <= steps < 400, f"{firmware}: a stall in free travel ended at {steps}")
        # Then the way is free, and the touch ends at the frame.
        board = printer.board
        board.contact, board.alone = 900, ""
        for again in (axis, OTHER[axis], axis):
            ended, steps = printer.touch(again)
            require(ended and 900 <= steps < 1050, f"{firmware}: the touch after it ended at {steps}")
        board.contact = 1e9
        ended, steps = printer.touch(axis, 40, 100)
        require(not ended and steps == 100, f"{firmware}: a touch nothing ends gave {ended}")
        # Another endstop of the mainboard's, without the reset Klipper sends before each move
        begin = board.now + 20 * MS
        board.command("trsync_start", TRSYNC, 0, 0, 4)
        board.command("endstop_home", Z_STOP, begin & 0xFFFFFFFF, 2520, 4, STEP_TICKS, 0, TRSYNC, 1)
        board.run_until(lambda: False, 30 * MS)
        require(not board.triggered(), f"{firmware}: another endstop triggered by itself")
        board.idr[2] &= ~(1 << 1)
        board.run_until(board.triggered, 5 * MS)
        # A count left from a move nothing ended would need the reset, and homing.py sends it.
        if not board.triggered() and "endstop_sync_reset" in board.at.commands:
            board.command("endstop_sync_reset", Z_STOP)
            board.run_until(board.triggered, 5 * MS)
        require(board.triggered(), f"{firmware}: the last touch held another endstop up")
    print(f"{firmware}: from the frame, a stall in free travel, and the touches after them OK")


def check_unknown(klippy, image: bytes) -> None:
    """Firmware with no reset that isn't known to trigger at the first: the other motor changes nothing."""
    for axis in "xy":
        options = dict(contact=700, first=OTHER[axis], version="02.01.01.99")
        paired, own = (Printer(klippy, image, "02.01.01.09", paired=paired, **options) for paired in (True, False))
        require(paired.endstops[axis].get_other() is None, "unknown firmware: the other motor's driver is set up too")
        require(paired.touch(axis) == own.touch(axis), "unknown firmware: the other motor changed a touch")
    print("unknown firmware: the homing motor alone ends a touch OK")


def check_count(klippy, image: bytes) -> None:
    """Why the reset goes out behind both: 02.01.01.12 waits for both motors without it."""
    printer = Printer(klippy, image, "02.01.01.12", contact=700, alone="y")
    printer.endstops["x"]._first_triggers_cmd = None
    require(printer.touch("x", 200)[0] == 0., "02.01.01.12 doesn't count its endstops any more")
    print("02.01.01.12: without the reset it would wait for both OK")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--plus5-image", type=Path, required=True, help="QD_MAX4_MCU_02.01.01.12, the Plus 5's too")
    parser.add_argument("--q2-image", type=Path, required=True, help="QD_Q2_MCU_02.01.01.09, the Q2C's too")
    args = parser.parse_args()
    klippy = klipper_mcu()
    try:
        plus5, q2 = args.plus5_image.read_bytes(), args.q2_image.read_bytes()
        check(klippy, plus5, "02.01.01.12")
        check(klippy, q2, "02.01.01.09")
        check_unknown(klippy, q2)
        check_count(klippy, plus5)
    except CheckFailed as failure:
        print(f"X/Y homing check failed: {failure}", file=sys.stderr)
        return 1
    print("X/Y homing checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
