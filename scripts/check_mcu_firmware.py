#!/usr/bin/env python3
"""Offline checks for the Max 4 mainboard closed-loop reply fix.

Always: the patch applies only to the pinned stock image and changes only the
manifest regions; the data dictionary served by `identify` (run in emulation)
differs from stock only in its version; and the firmware's own closed-loop
reply parser and idle-timeout check, run in emulation on stock and patched
images, show that:

- every reply in the manifest's length table reaches the host on its last
  byte, where stock holds all but 0x37 and 0x40 for 50 ms of bus silence;
- back-to-back replies and a corrupted reply followed by a good one parse;
- replies of every other function code, and randomized streams of them with
  noise and gaps, reach the host exactly as they do on stock.

--predecessor-image: checks each of the manifest's predecessors (QIDI's image of
an earlier version) by size, hash, and the version its own data dictionary
reports, and that the transfer tool admits it as a board's firmware, finds it in
a snapshot, and never programs it.

--bootloader-backup: runs the transfer tool against the captured mainboard
bootloader's own code (clock, GPIO, and USB core stubbed; CDC packets injected
into its class buffer; the GD32 flash controller's page erase modelled at
register level): stock and patched transfers, lost acknowledgements, a
resident bootloader, an unacknowledged packet 0, and a non-erasing probe. For
a build with inert bytes, it checks that the manifest names the backup's own
values there, that the backup with all of them changed is admitted as that build
and runs the same transfers without reading one, and that a change to any other
vector or to the code is refused.

Requires firmware/check-requirements.txt. No binaries are shipped; pass your own.
"""
from __future__ import annotations

import argparse
import json
import random
import struct
import sys
import zlib
from pathlib import Path

from capstone import CS_ARCH_ARM, CS_MODE_THUMB, Cs
from unicorn import (UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MODE_MCLASS, UC_MODE_THUMB, Uc,
                     UcError)
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flash_box_firmware as tool  # noqa: E402
from build_mcu_firmware import load_manifest, patch_mcu  # noqa: E402
from flash_box_firmware import digest  # noqa: E402

BASE = 0x08008000
# Application (stock 02.01.01.12) addresses.
IDENTIFY, SENDF = 0x08008A64, 0x080085DC
REPLY_LENGTH = 0x0800DB0C
CL_PARSE_BYTE, CL_IDLE_CHECK = 0x0800E460, 0x0800E708
TICKS_PER_US = 168
BYTE_US = 260  # one 8N1 character at 38400 baud
IDLE_TIMEOUT_US = 50_000
SENTINEL = 0x08000001
# Recovered hooks for the admitted DRIVER BOOT bootloader build.
BOOTLOADER_HOOKS = {
    "60be62899f94afb00dc733baf3620f6a1a48ca7d210e477875cbe123139cbec4": dict(
        reset=0x0800350C, main_entry=0x08003504, main_loop=0x080032BC, systick=0x0800242C,
        tx=0x080027BC, jump=0x08002954,
        error=(0x0800241A, 0x0800241C, 0x0800241E, 0x08002420, 0x08002422, 0x08003446, 0x08003470, 0x0800355C),
        # SystemInit, clocks, GPIO, delay, USB core init, CDC sent (returns 1), CDC re-arm, USB deinit.
        stubs=(0x080002C0, 0x080033F4, 0x080026CC, 0x080003EC, 0x0800283C, 0x08000DEC, 0x08000E28, 0x080028B0),
        sent_check=0x08000DEC, device=0x200003F8),
    # Later build: frames end after a run of empty receive polls instead of at their
    # header length, the last packet is written as a full 1 KiB with a zero-filled
    # tail, and a programming session that times out resets the chip.
    "d180a22cbe4155c1a3355e1016de78938fb13b257c2e8a0b8105c8d0ad8dfee2": dict(
        reset=0x08003424, main_entry=0x08003418, main_loop=0x08003184, systick=0x08002478,
        tx=0x08002814, jump=0x080029AC, system_reset=0x080029D8,
        error=(0x08002466, 0x08002468, 0x0800246A, 0x0800246C, 0x0800246E, 0x08003360, 0x08003386, 0x08003474),
        stubs=(0x0800030C, 0x08003308, 0x08002724, 0x08000438, 0x08002894, 0x08000E38, 0x08000E74, 0x08002908),
        sent_check=0x08000E38, device=0x200003F8, polls_per_ms=10, packet_fill=0x00),
}
# The same code as d180a22c: only the IRQ 24 vector's inert byte at 0xA2 differs (issue #424).
BOOTLOADER_HOOKS["5faba2064e6e794074de9d9e5a1b3c42a295aeb92b49ec3bbd258a210722b867"] = BOOTLOADER_HOOKS[
    "d180a22cbe4155c1a3355e1016de78938fb13b257c2e8a0b8105c8d0ad8dfee2"]
FLASH_END = 0x08080000
PAGE = 0x1000
FMC = 0x40023C00
FMC_KEY, FMC_STAT, FMC_CTL, FMC_PECFG = FMC + 0x04, FMC + 0x0C, FMC + 0x10, FMC + 0x20
CDC = 0x20020000
BOOT_SENTINEL = 0x2003F001


class CheckFailed(Exception):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise CheckFailed(message)


def frame(address: int, function: int, payload: bytes) -> bytes:
    body = bytes([0xFB, address, function]) + payload
    return body + bytes([sum(body) & 0xFF])


# ---- application image -----------------------------------------------------

def _machine(image: bytes) -> Uc:
    mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    mu.mem_map(0x08000000, 0x100000)
    mu.mem_write(BASE, image)
    mu.mem_map(0x20000000, 0x20000)
    return mu


def emulate_identify(image: bytes) -> bytes:
    mu = _machine(image)
    captured = []

    def hook(uc, address, size, user):
        captured.append((uc.reg_read(UC_ARM_REG_R1), uc.reg_read(UC_ARM_REG_R2), uc.reg_read(UC_ARM_REG_R3)))
        uc.emu_stop()

    mu.hook_add(UC_HOOK_CODE, hook, begin=SENDF, end=SENDF + 1)
    data = b""
    while True:
        mu.mem_write(0x20001000, struct.pack("<II", len(data), 40))
        mu.reg_write(UC_ARM_REG_R0, 0x20001000)
        mu.reg_write(UC_ARM_REG_SP, 0x2001F000)
        mu.reg_write(UC_ARM_REG_LR, SENTINEL)
        captured.clear()
        mu.emu_start(IDENTIFY | 1, SENTINEL & ~1, count=200)
        require(len(captured) == 1, "identify did not send a response")
        offset, count, pointer = captured[0]
        require(offset == len(data), "identify answered the wrong offset")
        chunk = bytes(mu.mem_read(pointer, count)) if count else b""
        data += chunk
        if len(chunk) < 40:
            return data


def check_image(stock: bytes, manifest: dict) -> bytes:
    mcu = manifest["mcu"]
    require(digest(stock) == mcu["stock_sha256"] and len(stock) == mcu["size"], "stock image is not the pinned 02.01.01.12 image")
    patched = patch_mcu(stock, manifest)
    require(digest(patched) == mcu["patched_sha256"], "patched image hash differs from the manifest")
    for bad in (patched, stock[:-1], stock[:-1] + bytes([stock[-1] ^ 1])):
        try:
            patch_mcu(bad, manifest)
        except ValueError:
            continue
        raise CheckFailed("patch accepted an image that is not the pinned stock image")
    allowed = set()
    for patch in mcu["patches"]:
        offset = int(patch["offset"], 0)
        allowed.update(range(offset, offset + len(bytes.fromhex(patch["after"]))))
    require(all(i in allowed for i in range(len(stock)) if stock[i] != patched[i]), "bytes changed outside the manifest")
    stub = next(Cs(CS_ARCH_ARM, CS_MODE_THUMB).disasm(patched[REPLY_LENGTH - BASE:REPLY_LENGTH - BASE + 4], REPLY_LENGTH))
    require(stub.mnemonic == "b.w", "reply-length function does not branch to the table")
    stock_dictionary = json.loads(zlib.decompress(emulate_identify(stock)))
    patched_dictionary = json.loads(zlib.decompress(emulate_identify(patched)))
    require(stock_dictionary["version"] == mcu["stock_version"], "stock dictionary version")
    require(patched_dictionary["version"] == mcu["patched_version"], "patched dictionary version")
    patched_dictionary["version"] = stock_dictionary["version"]
    require(patched_dictionary == stock_dictionary, "patched dictionary differs beyond the version")
    print("image: patch, changed regions, branch, and identify dictionary OK")
    return patched


def embedded_dictionary(image: bytes) -> dict:
    """The data dictionary a Klipper image carries: the zlib stream of a JSON object (read statically, since a
    predecessor's identify handler is at another address)."""
    for offset in range(len(image) - 2):
        if image[offset] != 0x78 or image[offset + 1] not in (0x01, 0x5E, 0x9C, 0xDA):
            continue
        stream = zlib.decompressobj()
        try:
            data = stream.decompress(image[offset:])
        except zlib.error:
            continue
        if stream.eof and data.startswith(b"{"):
            try:
                return json.loads(data)
            except ValueError:
                continue
    raise CheckFailed("no data dictionary found")


def check_predecessors(images: list[bytes], stock: bytes, manifest: dict) -> None:
    """Each of the manifest's predecessors is QIDI's image of its version: given every one, check its size, hash, and
    the version its own data dictionary reports; that the transfer tool admits it as a board's firmware, finds it in a
    snapshot region, and never programs it; and that its dictionary differs from stock only in what Klipper reads."""
    mcu = manifest["mcu"]
    entries = {entry["sha256"]: entry for entry in mcu.get("predecessors", ())}
    require({digest(image) for image in images} == set(entries), "pass exactly the manifest's predecessor images")
    stock_dictionary = embedded_dictionary(stock)
    for image in images:
        entry = entries[digest(image)]
        require(len(image) == entry["size"] and entry["version"] != mcu["stock_version"], f"{entry['version']}: size")
        dictionary = embedded_dictionary(image)
        require(dictionary["version"] == entry["version"], f"{entry['version']}: its dictionary reports {dictionary['version']}")
        require(dictionary.get("config") == stock_dictionary.get("config") and dictionary.get("app") == "Klipper",
                f"{entry['version']}: build constants differ from stock")
        require(tool.image_identity(image, manifest) == "predecessor", f"{entry['version']}: not admitted")
        sizes = tool.application_sizes(manifest)
        region = image + b"\xff" * (((max(sizes) + 1023) // 1024 + 1) * 1024 - len(image))
        found = next((size for size in sizes if tool.image_identity(region[:size], manifest)), None)
        require(found == len(image), f"{entry['version']}: not found in a snapshot region")
        try:
            tool.programmable_image(image, manifest)
        except ValueError:
            pass
        else:
            raise CheckFailed(f"{entry['version']}: the transfer tool would program it")
        added = sorted(set(stock_dictionary["commands"]) - set(dictionary["commands"]))
        print(f"predecessor {entry['version']}: size, hash, dictionary version, never programmed OK; "
              f"stock adds commands {added or 'none'}")


# ---- closed-loop reply parser ----------------------------------------------

class Parser:
    """The mainboard's cl task: each run checks the idle timeout, then parses
    the bytes drained from the UART ring, as the task at 0x0800e928 does."""

    def __init__(self, image: bytes):
        self.uc = uc = _machine(image)
        self.replies: list[tuple[int, bytes]] = []
        self.now = 1_000_000
        uc.hook_add(UC_HOOK_CODE, self._sendf, begin=SENDF, end=SENDF + 1)

    def _sendf(self, uc, address, size, user):
        length, pointer = uc.reg_read(UC_ARM_REG_R1), uc.reg_read(UC_ARM_REG_R2)
        self.replies.append((self.now, bytes(uc.mem_read(pointer, length))))
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def _call(self, function: int, *arguments: int) -> None:
        for register, value in zip((UC_ARM_REG_R0, UC_ARM_REG_R1), arguments):
            self.uc.reg_write(register, value)
        self.uc.reg_write(UC_ARM_REG_SP, 0x2001F000)
        self.uc.reg_write(UC_ARM_REG_LR, SENTINEL)
        self.uc.emu_start(function | 1, SENTINEL & ~1, count=100_000)

    def task(self, data: bytes = b"") -> None:
        clock = (self.now * TICKS_PER_US) & 0xFFFFFFFF
        self._call(CL_IDLE_CHECK, clock)
        for byte in data:
            self._call(CL_PARSE_BYTE, byte, clock)

    def receive(self, data: bytes, *, batched: bool = False) -> None:
        """Bytes arrive one character time apart; the task runs per byte, or once at the end."""
        if batched:
            self.now += BYTE_US * len(data)
            self.task(data)
            return
        for byte in data:
            self.now += BYTE_US
            self.task(bytes([byte]))

    def idle(self, microseconds: int, step: int = 1000) -> None:
        end = self.now + microseconds
        while self.now < end:
            self.now = min(end, self.now + step)
            self.task()


def run_stream(image: bytes, events) -> list[tuple[int, bytes]]:
    parser = Parser(image)
    for kind, value in events:
        if kind == "bytes":
            parser.receive(value)
        else:
            parser.idle(value)
    parser.idle(IDLE_TIMEOUT_US * 2)
    return parser.replies


def check_parser(stock: bytes, patched: bytes, manifest: dict) -> None:
    lengths = {int(code, 0): length for code, length in manifest["mcu"]["reply_lengths"].items()}
    rng = random.Random(20261107)
    for code, length in sorted(lengths.items()):
        reply = frame(1, code, bytes(rng.randrange(256) for _ in range(length - 4)))
        for batched in (False, True):
            outcome = {}
            for name, image in (("stock", stock), ("patched", patched)):
                parser = Parser(image)
                parser.receive(reply, batched=batched)
                done = parser.now
                parser.idle(IDLE_TIMEOUT_US * 2)
                outcome[name] = [(at - done, data) for at, data in parser.replies]
            require(outcome["patched"] == [(0, reply)], f"{code:#04x}: patched did not deliver the reply on its last byte")
            if code in (0x37, 0x40):
                require(outcome["stock"] == [(0, reply)], f"{code:#04x}: stock reference changed")
            else:
                require(len(outcome["stock"]) == 1 and outcome["stock"][0][1] == reply
                        and outcome["stock"][0][0] >= IDLE_TIMEOUT_US, f"{code:#04x}: stock reference did not wait for the idle timeout")
    print("parser: " + ", ".join(f"{code:#04x}" for code in sorted(lengths)) + " delivered on the last byte (stock waits 50 ms) OK")

    position_error, encoder, temperature = frame(1, 0x39, bytes(4)), frame(3, 0x31, bytes(range(6))), frame(3, 0x3B, b"\x0b\x90")
    parser = Parser(patched)
    parser.receive(position_error + encoder + temperature)
    require([data for _, data in parser.replies] == [position_error, encoder, temperature], "back-to-back replies were not all delivered")
    corrupt = position_error[:-1] + bytes([position_error[-1] ^ 1])
    for batched in (False, True):
        parser = Parser(patched)
        parser.receive(corrupt, batched=batched)
        parser.receive(encoder, batched=batched)
        require([data for _, data in parser.replies] == [encoder], "a corrupted reply affected the next one")
    print("parser: back-to-back replies and a corrupted reply followed by a good one OK")

    unlisted = [code for code in range(256) if code not in lengths and code != 0xFB]
    sizes = {0x47: 38, 0x48: 24, 0x4A: 9, 0x43: 6, 0x42: 8, 0x30: 10, 0x38: 14, 0xF0: 13, 0xF2: 12, 0xF9: 20, 0x80: 5, 0x91: 5}
    for code in unlisted:
        reply = frame(1, code, bytes(rng.randrange(256) for _ in range(sizes.get(code, 5) - 4)))
        events = [("bytes", reply)]
        require(run_stream(stock, events) == run_stream(patched, events), f"{code:#04x}: unlisted reply differs from stock")
    for _ in range(40):
        events = []
        for _ in range(rng.randrange(1, 5)):
            code = rng.choice(unlisted)
            body = frame(rng.choice((1, 3)), code, bytes(rng.randrange(256) for _ in range(sizes.get(code, 5) - 4)))
            if rng.random() < 0.3:
                body = bytes(rng.choice([b for b in range(256) if b != 0xFB]) for _ in range(rng.randrange(1, 4))) + body
            if rng.random() < 0.2:
                body = body[:-1] + bytes([body[-1] ^ 0x5A])
            events += [("bytes", body), ("idle", rng.choice((300, 5_000, 30_000, 60_000)))]
        require(run_stream(stock, events) == run_stream(patched, events), "a randomized unlisted stream differs from stock")
    print(f"parser: {len(unlisted)} unlisted function codes and 40 randomized streams match stock OK")


# ---- bootloader emulation --------------------------------------------------

class Board:
    def __init__(self, boot: bytes, app_region: bytes, hooks: dict, inert: frozenset = frozenset()):
        self.hooks, self.inert = hooks, inert
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        for base, size in ((0x08000000, 0x80000), (0x1FFF0000, 0x10000), (0x20000000, 0x40000),
                           (0x40000000, 0x30000), (0x50000000, 0x40000), (0xE0000000, 0x100000)):
            uc.mem_map(base, size)
        uc.mem_write(0x08000000, boot)
        uc.mem_write(BASE, b"\xff" * (FLASH_END - BASE))
        uc.mem_write(BASE, app_region)
        uc.mem_write(FMC_CTL, struct.pack("<I", 0x80000000))
        self.sent, self.erases, self.bad, self.keys = [], [], [], []
        self.halted, self.ms, self.pending = None, 0, None
        uc.hook_add(UC_HOOK_CODE, self._code)
        if inert:
            uc.hook_add(UC_HOOK_MEM_READ, self._inert_read, begin=0x08000000, end=0x08007FFF)
        uc.hook_add(UC_HOOK_MEM_WRITE, self._flash_write, begin=0x08000000, end=FLASH_END - 1)
        uc.hook_add(UC_HOOK_MEM_WRITE, self._controller, begin=FMC, end=FMC + 0x2F)
        uc.reg_write(UC_ARM_REG_SP, 0x20030000)
        self._run(hooks["reset"] | 1, hooks["main_entry"])
        require(self.halted is None, f"bootloader startup halted: {self.halted}")
        self.main_sp = uc.reg_read(UC_ARM_REG_SP)
        # USB configured, with the CDC class data in scratch RAM.
        uc.mem_write(hooks["device"] + 0x430, struct.pack("<I", CDC))
        uc.mem_write(hooks["device"] + 0xCE, b"\x03")
        self.sent.clear()

    def _reg(self, address):
        return struct.unpack("<I", self.uc.mem_read(address, 4))[0]

    def _inert_read(self, uc, access, address, size, value, user):
        if any(at - 0x08000000 in self.inert for at in range(address, address + size)):
            self.bad.append(("inert byte read", address))

    def _return(self, value=0):
        self.uc.reg_write(UC_ARM_REG_R0, value)
        self.uc.reg_write(UC_ARM_REG_PC, self.uc.reg_read(UC_ARM_REG_LR))

    def _code(self, uc, address, size, user):
        if self.pending:
            target, value = self.pending
            self.pending = None
            uc.mem_write(target, struct.pack("<I", value))
        hooks = self.hooks
        if address in hooks["stubs"]:
            self._return(1 if address == hooks["sent_check"] else 0)
        elif address == hooks["tx"]:
            self.sent.append(bytes(uc.mem_read(uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1))))
            self._return()
        elif address == hooks["jump"] or address == hooks.get("system_reset") or address in hooks["error"]:
            self.halted = {hooks["jump"]: "jump", hooks.get("system_reset"): "reset"}.get(address, f"error at {address:#x}")
            uc.emu_stop()

    def _controller(self, uc, access, address, size, value, user):
        if address == FMC_STAT:
            self.pending = (FMC_STAT, self._reg(FMC_STAT) & ~value)  # write 1 to clear
        elif address == FMC_KEY:
            self.keys.append(value)
            if self.keys[-2:] == [0x45670123, 0xCDEF89AB]:
                uc.mem_write(FMC_CTL, struct.pack("<I", self._reg(FMC_CTL) & 0x7FFFFFFF))
        elif address == FMC_CTL and value & (1 << 16) and value & 2:
            pecfg = self._reg(FMC_PECFG)
            if self._reg(FMC_CTL) & 0x80000000 or not pecfg & 0x80000000:
                self.bad.append(f"locked or sector erase {value:#x}")
            else:
                page = (pecfg & 0x0FFFFFFF | 0x08000000) & ~(PAGE - 1)
                self.erases.append(page)
                if page < BASE:
                    self.bad.append(f"erase {page:#x}")
                uc.mem_write(page, b"\xff" * PAGE)
            self.pending = (FMC_CTL, value & ~(1 << 16))

    def _flash_write(self, uc, access, address, size, value, user):
        control = self._reg(FMC_CTL)
        if not control & 1 or control & 0x80000000 or address < BASE or size != 4:
            self.bad.append(f"write {address:#x}")
        previous = struct.unpack("<I", uc.mem_read(address & ~3, 4))[0]
        if previous & value != value:
            self.bad.append(f"unerased write {address:#x}")
        self.pending = (address, previous & value)

    def _run(self, start, until):
        try:
            self.uc.emu_start(start, until, count=50_000_000)
        except UcError as error:
            self.halted = "fault " + str(error)
        if self.pending:
            target, value = self.pending
            self.pending = None
            self.uc.mem_write(target, struct.pack("<I", value))

    def call(self, function):
        if self.halted:
            return
        self.uc.reg_write(UC_ARM_REG_SP, self.main_sp)
        self.uc.reg_write(UC_ARM_REG_LR, BOOT_SENTINEL)
        self._run(function | 1, BOOT_SENTINEL & ~1)

    def tick(self, milliseconds=1):
        for _ in range(milliseconds):
            self.ms += 1
            self.call(self.hooks["systick"])
            for _ in range(self.hooks.get("polls_per_ms", 2)):
                self.call(self.hooks["main_loop"])

    def usb_out(self, raw: bytes):
        for offset in range(0, len(raw), 64):
            chunk = raw[offset:offset + 64]
            self.uc.mem_write(CDC, chunk.ljust(64, b"\0"))
            self.uc.mem_write(CDC + 0x4C, struct.pack("<I", len(chunk)))
            self.call(self.hooks["main_loop"])
        self.call(self.hooks["main_loop"])

    def flash(self, address, length):
        return bytes(self.uc.mem_read(address, length))


class EmulatedPort:
    def __init__(self, board: Board, drop=()):
        self.board, self.output, self.seen, self.drop = board, bytearray(), 0, set(drop)

    def _collect(self):
        for raw in self.board.sent[self.seen:]:
            key = ("data", int.from_bytes(raw[4:8], "big")) if raw[1] == 2 else ("kind", raw[1])
            if key in self.drop:
                self.drop.discard(key)
                continue
            self.output.extend(raw)
        self.seen = len(self.board.sent)

    def write(self, raw):
        self.board.usb_out(raw)
        self._collect()
        return len(raw)

    def flush(self):
        pass

    def read(self, count):
        if not self.output:
            self.board.tick(5)
            self._collect()
        chunk = bytes(self.output[:count])
        del self.output[:count]
        return chunk


def check_transfers(boot: bytes, stock: bytes, patched: bytes, manifest: dict) -> None:
    profile = tool.bootloader_profile(boot, manifest)
    hooks = BOOTLOADER_HOOKS[profile["sha256"]]
    inert = frozenset(inert_offsets(profile))
    padded = (len(stock) + 1023) // 1024 * 1024
    fill = bytes([hooks.get("packet_fill", 0xFF)]) * (padded - len(stock))
    installed = stock + fill

    def board(app_region=installed):
        b = Board(boot, app_region, hooks, inert)
        b.tick(600)
        return b

    def client(b, drop=()):
        return tool.Bootloader(EmulatedPort(b, drop), profile, clock=lambda: b.ms / 1000)

    def intact(b):
        return b.flash(0x08000000, 0x8000) == boot and not b.bad

    cases = (("stock", stock, (), installed), ("patched", patched, (), installed),
             ("patched, lost ack on packet 5", patched, (("data", 5),), installed),
             ("patched, lost ack on last packet", patched, (("data", padded // 1024 - 1),), installed),
             ("patched, bootloader resident", patched, (), b"\xff" * PAGE))
    for name, image, drop, region in cases:
        b = board(region)
        result = client(b, drop).transfer(image, manifest)
        b.tick(3000)
        require(result["transfer_acknowledged"] and b.flash(BASE, FLASH_END - BASE) == image + fill + b"\xff" * (FLASH_END - BASE - padded),
                f"{name}: flash differs from the image")
        require(intact(b) and b.halted == "jump", f"{name}: bootloader changed, bad write, or application not started")
        print(f"transfer: {name} OK")

    b = board()
    try:
        client(b, (("data", 0),)).transfer(patched, manifest)
        raise CheckFailed("packet 0 failure was not reported")
    except tool.TransferFailed:
        pass
    b.tick(27000)
    if b.halted == "reset":
        # A build that resets after the expired session must come back up resident.
        require(intact(b), "packet 0 failure: bootloader changed or bad write before the reset")
        b = board(b.flash(BASE, FLASH_END - BASE))
        b.tick(27000)
    require(set(b.flash(BASE, PAGE)) == {0xFF} and intact(b) and b.halted is None,
            "packet 0 failure: first application page not blank, bootloader changed, or bootloader left")
    print("transfer: unacknowledged packet 0 leaves the bootloader resident OK")

    b = board()
    reply = client(b).probe()
    b.tick(12000)  # the session expires after 10 s, then the bootloader jumps 1 s later
    require(reply == bytes.fromhex(profile["identity_reply"]) and not b.erases and b.halted == "jump"
            and b.flash(BASE, len(installed)) == installed, "probe erased or did not return to the application")
    print("transfer: non-erasing probe returns to the application OK")


def inert_offsets(profile: dict) -> dict[int, int]:
    """Each inert byte's offset and the build's own value there."""
    return {offset + index: byte for offset, value in tool.inert_ranges(profile) for index, byte in enumerate(value)}


def check_inert_bytes(boot: bytes, stock: bytes, patched: bytes, manifest: dict) -> None:
    profile = tool.bootloader_profile(boot, manifest)
    inert = inert_offsets(profile)
    if not inert or digest(boot) != profile["sha256"]:
        return  # a variant itself; its build's own backup checks the declared values
    require(all(boot[offset] == value for offset, value in inert.items()), "inert bytes: not the build's own values")
    for name, change in (("inverted", lambda value: value ^ 0xFF), ("0x20", lambda value: 0x20)):
        variant = bytearray(boot)
        for offset, value in inert.items():
            variant[offset] = change(value)
        require(tool.admitted_bootloader(bytes(variant), manifest) == profile["sha256"], f"inert bytes {name}: not admitted")
        print(f"all {len(inert)} inert bytes {name}: admitted as {profile['sha256'][:8]}, none read; transfers:")
        check_transfers(bytes(variant), stock, patched, manifest)
    for offset in (offset for offset in (*range(0x200), 0x1000, 0x2000, 0x3000) if offset not in inert):
        variant = bytearray(boot)
        variant[offset] ^= 0x01
        require(tool.admitted_bootloader(bytes(variant), manifest) is None, f"byte {offset:#x} changed: admitted")
    print("inert bytes: any other changed byte is refused OK")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--stock-image", type=Path, required=True)
    parser.add_argument("--bootloader-backup", type=Path)
    parser.add_argument("--predecessor-image", type=Path, action="append", default=[],
                        help="QIDI's image of each of the manifest's predecessors (02.01.01.11 from 01.01.06.03)")
    args = parser.parse_args()
    try:
        manifest = load_manifest()
        require({entry["sha256"] for entry in manifest["bootloaders"]} <= set(BOOTLOADER_HOOKS),
                "an admitted bootloader has no emulation profile")
        stock = args.stock_image.read_bytes()
        patched = check_image(stock, manifest)
        check_parser(stock, patched, manifest)
        if args.predecessor_image:
            check_predecessors([path.read_bytes() for path in args.predecessor_image], stock, manifest)
        if args.bootloader_backup:
            boot = args.bootloader_backup.read_bytes()
            require(tool.admitted_bootloader(boot, manifest) is not None, "bootloader backup is not an admitted build")
            check_transfers(boot, stock, patched, manifest)
            check_inert_bytes(boot, stock, patched, manifest)
    except CheckFailed as failure:
        print(f"Mainboard firmware check failed: {failure}", file=sys.stderr)
        return 1
    print("Mainboard firmware checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
