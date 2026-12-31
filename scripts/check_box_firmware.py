#!/usr/bin/env python3
"""Offline checks for the Valve Oil QIDI Box firmware (shutdown fix, RFID commands, reader wait, and auto-feed) and
the Box transfer tool.

Always: the patch applies only to the pinned stock image, changes only the
manifest regions, the patched data dictionary served by `identify` (run in
emulation) differs from stock only in its version, FM17550 commands, and the
two sdio commands whose bodies hold auto-feed code, and
the fm17550_select and fm17550_transceive handlers run in emulation against
modelled NTAG and MIFARE Classic tags (QIDI's reader routines stubbed at their
entry points), and QIDI's tag read, its card poll, and those handlers run
with QIDI's reader routines against FM17550 readers modelled at register
level: unchanged while the reader answers; with a reader silent from any
frame, every wait in a task loop pass ends 200 ms after the watchdog reload;
and QIDI's tag read answers no tag with cleared data when its login or block
read fails after a good read, where stock repeats the earlier tag's data.
QIDI's auto-feed runs in emulation from both images (command handlers and the
timer dispatch): a feed is unchanged with the slot motor idle; behind a step
Klipper queued seconds ahead, stock piles up move slots and patched waits; a
re-arm during a feed puts the slot's clock back; an abort of a feed whose
steps are all queued disarms it; and a full move pool leaves interrupts as
they were. The feed settings vo_box_motion allows arm the patched image, some
only with an acceleration a few mm/s² higher, which it answers MCB_ERR to
without, and a push armed that way feeds.

--bootloader-backup: runs the transfer tool against the captured bootloader's
own code (USB stack, delays, PLL setup, and the final jump or reset stubbed;
flash controller modelled at register level): stock and patched transfers,
lost acknowledgements, an unacknowledged packet 0, a non-erasing probe, and a
resident bootloader. For a build with inert bytes, the manifest names the
backup's own values there, the backup with all of them changed is admitted as
that build and runs the same transfers without reading one, and a change to any
other vector or to the code is refused.

--ram-dump: runs the application's shutdown handlers from a configured Box's
RAM (read with debug_read): stock must re-enter shutdown(), patched must reach
the shutdown report with the original reason.

--carried-image: QIDI's Box image a printer's package carries in place of the
stock image (the Q2's 02.03.01.13), which the manifest lists as carried: its
hash and size match the entry, its data dictionary's version is the entry's
`reports`, its config and pin and bus enumerations equal the stock image's,
and every command and response it serves is in the stock image with the same
format, so Klipper's host code that drives it can drive the Valve Oil build.

Requires firmware/check-requirements.txt. No binaries are shipped; pass your own.
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
import zlib
from pathlib import Path

from capstone import CS_ARCH_ARM, CS_MODE_THUMB, Cs
from unicorn import (UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MODE_MCLASS, UC_MODE_THUMB, Uc,
                     UcError)
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_PRIMASK, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R10, UC_ARM_REG_SP)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flash_box_firmware as tool  # noqa: E402
from build_box_firmware import load_manifest, patch_box  # noqa: E402

BASE = 0x08008000
# Application (stock 02.03.01.21) addresses.
IDENTIFY, SENDF = 0x08009524, 0x080083A4
SHUTDOWN_HANDLERS, SHUTDOWN, SHUTDOWN_REPORT = 0x08009048, 0x0800831C, 0x08009392
DICTIONARY, DICTIONARY_BYTES = 0x080103F8, 3156
# Recovered hooks for the admitted bootloader build.
BOOTLOADER_HOOKS = {
    "64962da860449bd3af7ead7cc194ec01192493b0b3e7eedc70e384f61bf7b1e4": dict(
        reset=0x080049DC, main_loop=0x08004494, main_entry=0x080049D0, systick=0x0800363C, cdc_rx=0x08003774,
        tx=0x08003820, jump=0x08003C78, system_reset=0x08003CE4, error=0x08004810,
        stubs=(0x080045EC, 0x08003684, 0x08000AFC, 0x080029B2, 0x08002A00, 0x08002A66)),
    # COLOR_BOOT build: no NVIC reset path; leaves the rest of the last page erased.
    "1e00811df777a8cf21098b1386319a440c90e04aa2a9ab0aeef11dc810891b1e": dict(
        reset=0x08004AB4, main_loop=0x08004584, main_entry=0x08004AAC, systick=0x080035C0, cdc_rx=0x080036F8,
        tx=0x08003784, jump=0x08003BDC, system_reset=None, error=0x080048E0, fill=0xFF,
        stubs=(0x080046BC, 0x08003608, 0x08000A80, 0x08002936, 0x08002984, 0x080029EA)),
}
# The same code as 1e00811d: only the IRQ 0 vector's inert byte at 0x43 differs (issue #1047).
BOOTLOADER_HOOKS["78a40301e48ba57c781a78c487ada67bce264aa34450c89c06daf4c972e3a51f"] = BOOTLOADER_HOOKS[
    "1e00811df777a8cf21098b1386319a440c90e04aa2a9ab0aeef11dc810891b1e"]
SECTORS = [(0x08000000, 0x4000), (0x08004000, 0x4000), (0x08008000, 0x4000), (0x0800C000, 0x4000),
           (0x08010000, 0x10000), (0x08020000, 0x20000)]
FLASH_CR = 0x40023C10
SENTINEL = 0x2000F001


class CheckFailed(Exception):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise CheckFailed(message)


# ---- application image -----------------------------------------------------

def emulate_identify(image: bytes) -> bytes:
    mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    mu.mem_map(0x08000000, 0x40000)
    mu.mem_write(BASE, image)
    mu.mem_map(0x20000000, 0x10000)
    captured = []

    def hook(uc, address, size, user):
        captured.append((uc.reg_read(UC_ARM_REG_R1), uc.reg_read(UC_ARM_REG_R2), uc.reg_read(UC_ARM_REG_R3)))
        uc.emu_stop()

    mu.hook_add(UC_HOOK_CODE, hook, begin=SENDF, end=SENDF + 1)
    data = b""
    while True:
        mu.mem_write(0x20001000, struct.pack("<II", len(data), 40))
        mu.reg_write(UC_ARM_REG_R0, 0x20001000)
        mu.reg_write(UC_ARM_REG_SP, 0x2000F000)
        mu.reg_write(UC_ARM_REG_LR, 0x08000001)
        captured.clear()
        mu.emu_start(IDENTIFY | 1, 0x08000000, count=200)
        require(len(captured) == 1, "identify did not send a response")
        offset, count, pointer = captured[0]
        require(offset == len(data), "identify answered the wrong offset")
        chunk = bytes(mu.mem_read(pointer, count)) if count else b""
        data += chunk
        if len(chunk) < 40:
            return data


def check_image(stock: bytes, manifest: dict) -> bytes:
    box = manifest["box"]
    require(tool.image_identity(stock, manifest) == "stock", "stock image is not the pinned 02.03.01.21 image")
    patched = patch_box(stock, manifest)
    require(tool.image_identity(patched, manifest) == "patched", "patched image hash differs from the manifest")
    for bad in (patched, stock[:-1], stock[:-1] + bytes([stock[-1] ^ 1])):
        try:
            patch_box(bad, manifest)
        except ValueError:
            continue
        raise CheckFailed("patch accepted an image that is not the pinned stock image")
    allowed = set()
    for patch in box["patches"]:
        offset = int(patch["offset"], 0)
        allowed.update(range(offset, offset + len(bytes.fromhex(patch["after"]))))
    require(all(i in allowed for i in range(len(stock)) if stock[i] != patched[i]), "bytes changed outside the manifest")
    disassembler = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    stock_dictionary = json.loads(zlib.decompress(emulate_identify(stock)))
    served = emulate_identify(patched)
    patched_dictionary = json.loads(zlib.decompress(served))
    length = len(served)
    expected = {0x080090B6: ("b", "#0x80090ec"), 0x08009528: ("movw", f"r3, #{length - 1:#x}"),
                0x08009534: ("movw", f"r3, #{length:#x}"), 0x0800953C: ("rsb.w", f"r2, r1, #{length & 0xFF:#x}")}
    for address, (mnemonic, operands) in expected.items():
        instruction = next(disassembler.disasm(patched[address - BASE:address - BASE + 4], address))
        require((instruction.mnemonic, instruction.op_str) == (mnemonic, operands), f"unexpected instruction at {address:#x}")
    require(stock_dictionary["version"] == box["stock_version"], "stock dictionary version")
    require(patched_dictionary["version"] == box["patched_version"], "patched dictionary version")
    expected_dictionary = json.loads(json.dumps(stock_dictionary))
    expected_dictionary["version"] = box["patched_version"]
    for name in RFID_COMMANDS_REMOVED:
        del expected_dictionary["commands"][name]
    for name in RFID_RESPONSES_REMOVED:
        del expected_dictionary["responses"][name]
    for name in SDIO_COMMANDS_REMOVED:
        del expected_dictionary["commands"][name]
    expected_dictionary["commands"].update(RFID_COMMANDS)
    expected_dictionary["responses"].update(RFID_RESPONSES)
    require(patched_dictionary == expected_dictionary,
            "patched dictionary differs beyond the version, FM17550 commands, and sdio commands")
    print("image: patch, changed regions, instructions, and identify dictionary OK")
    return patched


# ---- carried image -------------------------------------------------------------

def image_dictionary(image: bytes) -> dict:
    """The data dictionary compressed in a Klipper image, found by its zlib stream rather than by an address."""
    for offset in range(len(image) - 2):
        if image[offset] != 0x78 or image[offset + 1] not in (0x01, 0x5E, 0x9C, 0xDA):
            continue
        try:
            text = zlib.decompressobj().decompress(image[offset:])
            dictionary = json.loads(text)
        except (zlib.error, ValueError):
            continue
        if isinstance(dictionary, dict) and {"commands", "responses", "config", "version"} <= set(dictionary):
            return dictionary
    raise CheckFailed("no data dictionary in the image")


ENUMERATIONS = ("pin", "spi_bus", "i2c_bus", "sdio_bus")


def compare_carried(carried: dict, stock: dict, reports: str) -> None:
    """A carried image's dictionary against the stock image's: what Klipper's host code may send it, the stock image
    serves the same way."""
    require(carried["version"] == reports, f"carried image reports {carried['version']}, not {reports}")
    require(carried["config"] == stock["config"], "carried image's build constants differ from the stock image's")
    for name in ENUMERATIONS:
        require(carried.get("enumerations", {}).get(name) == stock.get("enumerations", {}).get(name),
                f"carried image's {name} enumeration differs from the stock image's")
    for section in ("commands", "responses"):
        missing = sorted(set(carried[section]) - set(stock[section]))
        require(not missing, f"stock image lacks the carried image's {section}: {', '.join(missing)}")


def check_carried(carried_image: bytes, stock: bytes, manifest: dict) -> None:
    entries = manifest["box"].get("carried", ())
    entry = next((entry for entry in entries if entry["sha256"] == tool.digest(carried_image)), None)
    require(entry is not None and len(carried_image) == entry["size"], "image is not a carried image of the manifest")
    require(tool.image_identity(carried_image, manifest) == "carried", "carried image is not admitted as carried")
    carried, stock_dictionary = image_dictionary(carried_image), image_dictionary(stock)
    compare_carried(carried, stock_dictionary, entry["reports"])
    # The comparison fails on a dictionary that differs: another pin, another build constant, a command the stock
    # image serves another way, or another reported version.
    changes = (lambda d: d["enumerations"]["pin"].update(PZ9=999), lambda d: d["config"].update(CLOCK_FREQ=1),
               lambda d: d["commands"].update({"get_uptime oid=%c": 0}), lambda d: d.update(version="02.03.01.21"))
    for change in changes:
        altered = json.loads(json.dumps(carried))
        change(altered)
        try:
            compare_carried(altered, stock_dictionary, entry["reports"])
        except CheckFailed:
            continue
        raise CheckFailed("the carried image comparison accepted a dictionary that differs")
    print(f"carried: {entry['version']} ({entry['reports']}) serves a subset of the stock image's dictionary with its "
          "build constants and pins OK")


# ---- RFID handler emulation ------------------------------------------------

RFID_COMMANDS = {"fm17550_select oid=%c": 15, "fm17550_transceive oid=%c data=%*s": 17}
RFID_RESPONSES = {"fm17550_select_return oid=%c status=%c data=%*s": -24,
                  "fm17550_transceive_return oid=%c status=%c data=%*s": -22}
RFID_COMMANDS_REMOVED = ("fm17550_write_card_cb oid=%c", "fm17550_read_fifo_cb oid=%c",
                         "fm17550_read_regs_cb oid=%c", "fm17550_init_cb oid=%c")
SDIO_COMMANDS_REMOVED = ("sdio_set_speed oid=%c speed=%u", "sdio_read_data_buffer oid=%c offset=%u len=%c")
RFID_RESPONSES_REMOVED = ("fm17550_write_card_return oid=%c status=%c", "fm17550_read_fifo_return oid=%c data=%*s",
                          "fm17550_read_regs_return oid=%c data=%*s", "fm17550_init_return oid=%c")
COMMAND_TABLE, FM17550_TYPE = 0x0801121C, 0x08009755
SPI_TRANSFER, INVALID_OID = 0x0800CC48, 0x08009708
FM_SET_BITS, FM_INIT, FM_TIMEOUT, FM_EXECUTE = 0x0800FBFC, 0x0800FC4C, 0x0800F9D4, 0x0800A970
FM_ANTICOLLISION, FM_SELECT = 0x0800AC8C, 0x0800ADF0
SELECT_ENCODER, TRANSCEIVE_ENCODER = 0x080102C8, 0x080102D8
OID_COUNT, OID_TABLE = 0x20000244, 0x20000248
READER, SPI, ARGS, FRAME, FAKE_TABLE = 0x20003000, 0x20003800, 0x20001000, 0x20001100, 0x20002000
RETURN = 0x08000000


class Tag:
    """ISO14443A tag at frame level: NTAG-style Type 2 (7-byte UID) or MIFARE Classic 1K (4-byte UID)."""

    def __init__(self, kind):
        self.kind = kind
        self.uid = bytes.fromhex("04a1b2c3d4e5f6") if kind == "ntag" else bytes.fromhex("c0ffee42")
        self.memory = bytearray(range(256)) if kind == "ntag" else bytearray(1024)
        self.state, self.pending_write = "idle", None

    def cascade(self, level):
        uid = self.uid
        if len(uid) == 4:
            parts = [uid]
        else:
            parts = [b"\x88" + uid[:3], uid[3:]]
        if level >= len(parts):
            return None
        part = parts[level]
        return part + bytes([part[0] ^ part[1] ^ part[2] ^ part[3]]), (0x04 if level < len(parts) - 1 else
                                                                       (0x00 if self.kind == "ntag" else 0x08))


class Reader:
    def __init__(self, image: bytes, tag=None, *, faulty=False):
        self.tag, self.faulty, self.crypto = tag, faulty, False
        self.regs = {0x14: 0x80, 0x15: 0x00}
        self.pending_read, self.sent, self.calls, self.outcome = None, [], [], None
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(0x08000000, 0x40000)
        uc.mem_write(BASE, image)
        uc.mem_map(0x20000000, 0x10000)
        uc.mem_write(OID_COUNT, bytes([3]))
        uc.mem_write(OID_TABLE, struct.pack("<I", FAKE_TABLE))
        uc.mem_write(FAKE_TABLE, struct.pack("<IIIIII", FM17550_TYPE, READER, 0x08009001, READER, FM17550_TYPE, READER))
        uc.mem_write(READER + 0x10, struct.pack("<I", SPI))
        uc.hook_add(UC_HOOK_CODE, self._code)

    # Reader registers through QIDI's two-transfer read and two-byte write pattern.
    def _spi(self, receive, length, buffer):
        data = bytearray(self.uc.mem_read(buffer, length))
        if receive:
            require(length == 1, "register read with more than one byte")
            value = self.regs.get(self.pending_read, 0) if self.pending_read is not None else 0
            self.pending_read = (data[0] >> 1) & 0x3F if data[0] & 0x80 else None
            self.uc.mem_write(buffer, bytes([value]))
        else:
            require(length == 2 and not data[0] & 0x80, "unexpected register write")
            self.regs[data[0] >> 1] = data[1]
            if data[0] >> 1 == 0x08:
                self.crypto = bool(data[1] & 0x08)

    def _execute(self, command, frame):
        """QIDI's fm_execute contract: error flags in r0, received bytes and bit count."""
        tag, regs = self.tag, self.regs
        if command == 0x0E:
            ok = (tag is not None and tag.kind == "classic" and tag.state == "active" and len(frame) == 12
                  and frame[0] in (0x60, 0x61) and frame[2:8] == b"\xff" * 6 and frame[8:12] == tag.uid)
            self.crypto = ok
            regs[0x08] = (regs.get(0x08, 0) & ~0x08) | (0x08 if ok else 0)
            return (0, b"", 0) if ok else (0x01, b"", 0)
        if tag is None:
            return 0x01, b"", 0
        if regs.get(0x0D, 0) & 7 == 7:
            if frame == b"\x52" or (frame == b"\x26" and tag.state == "idle"):
                tag.state = "ready"
                return 0, bytes([0x44 if tag.kind == "ntag" else 0x04, 0x00]), 16
            return 0x01, b"", 0
        require(regs.get(0x12, 0) & 0x80 and regs.get(0x13, 0) & 0x80, "frame sent without CRC")
        if tag.state != "active":
            return 0x01, b"", 0
        if tag.pending_write is not None:
            address, tag.pending_write = tag.pending_write, None
            require(len(frame) == 16, "MIFARE write data phase is not 16 bytes")
            tag.memory[address * 16:address * 16 + 16] = frame
            return 0, b"\x0a", 4
        if frame == b"\x50\x00":
            tag.state = "halt"
            return 0x01, b"", 0
        if tag.kind == "ntag":
            if frame[0] == 0x30 and len(frame) == 2:
                start = frame[1] * 4
                return 0, bytes(tag.memory[(start + i) % 256] for i in range(16)), 128
            if frame[0] == 0xA2 and len(frame) == 6:
                tag.memory[frame[1] * 4:frame[1] * 4 + 4] = frame[2:]
                return 0, b"\x0a", 4
            if frame[0] == 0x3A:  # FAST_READ start..end, longer than the reply limit
                count = (frame[2] - frame[1] + 1) * 4
                return 0, bytes(tag.memory[frame[1] * 4:frame[1] * 4 + count]), count * 8
            return 0x01, b"", 0
        if not self.crypto:
            return 0x01, b"", 0
        if frame[0] == 0x30 and len(frame) == 2:
            return 0, bytes(tag.memory[frame[1] * 16:frame[1] * 16 + 16]), 128
        if frame[0] == 0xA0 and len(frame) == 2:
            tag.pending_write = frame[1]
            return 0, b"\x0a", 4
        return 0x01, b"", 0

    def _return(self, value=None):
        uc = self.uc
        if value is not None:
            uc.reg_write(UC_ARM_REG_R0, value)
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def _code(self, uc, address, size, user):
        r = [uc.reg_read(reg) for reg in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)]
        stack = lambda n: struct.unpack("<I", uc.mem_read(uc.reg_read(UC_ARM_REG_SP) + 4 * n, 4))[0]
        if address == SPI_TRANSFER:
            require(r[0] == SPI, "SPI transfer on the wrong device")
            self._spi(r[1], r[2], r[3])
            self._return()
        elif address == FM_SET_BITS:
            if not (self.faulty and r[1] in (0x14, 0x15)):
                self.regs[r[1]] = self.regs.get(r[1], 0) | r[2]
            self._return()
        elif address == FM_INIT:
            self.regs.update({0x12: 0, 0x13: 0})
            if not self.faulty:
                self.regs[0x15] = self.regs.get(0x15, 0) | 0x40
            self.calls.append("init")
            self._return()
        elif address == FM_TIMEOUT:
            self.calls.append(("timeout", r[1]))
            self._return()
        elif address == FM_EXECUTE:
            frame = bytes(uc.mem_read(r[2], r[3]))
            self.calls.append(("execute", r[1], frame))
            error, reply, bits = self._execute(r[1], frame)
            uc.mem_write(stack(0), reply)
            uc.mem_write(stack(1), struct.pack("<i", bits))
            self._return(error)
        elif address == FM_ANTICOLLISION:
            level = (r[1] - 0x93) // 2
            found = self.tag.cascade(level) if self.tag and self.tag.state == "ready" else None
            self.regs.update({0x0D: 0, 0x12: self.regs.get(0x12, 0) & 0x7F, 0x13: self.regs.get(0x13, 0) & 0x7F})
            if found:
                uc.mem_write(r[2], found[0])
            self._return(0 if found else 1)
        elif address == FM_SELECT:
            level = (r[1] - 0x93) // 2
            found = self.tag.cascade(level) if self.tag else None
            ok = found is not None and bytes(uc.mem_read(r[2], 5)) == found[0]
            if ok:
                uc.mem_write(r[3], bytes([found[1]]))
                if not found[1] & 0x04:
                    self.tag.state = "active"
            self.regs.update({0x0D: 0, 0x12: self.regs.get(0x12, 0) | 0x80, 0x13: self.regs.get(0x13, 0) | 0x80,
                              0x08: self.regs.get(0x08, 0) & ~0x08})
            self.crypto = False
            self._return(0 if ok else 1)
        elif address == SENDF:
            self.sent.append((r[0], r[1], r[2], bytes(uc.mem_read(stack(0), r[3]))))
            self._return()
        elif address == INVALID_OID:
            self.outcome = "shutdown"
            uc.emu_stop()
        elif address == RETURN:
            uc.emu_stop()

    def call(self, handler, args, frame=b""):
        uc = self.uc
        uc.mem_write(FRAME, frame)
        uc.mem_write(ARGS, struct.pack("<III", *(list(args) + [0, 0, 0])[:3]))
        uc.reg_write(UC_ARM_REG_R0, ARGS)
        uc.reg_write(UC_ARM_REG_SP, 0x2000F000)
        uc.reg_write(UC_ARM_REG_LR, RETURN | 1)
        self.sent.clear()
        self.outcome = None
        uc.emu_start(handler | 1, RETURN, count=200_000)
        if self.outcome:
            return self.outcome
        require(len(self.sent) == 1, f"handler sent {len(self.sent)} responses")
        return self.sent[0]

    def select(self, oid=0):
        result = self.call(SELECT_HANDLER, [oid])
        if isinstance(result, str):
            return result
        encoder, reply_oid, status, data = result
        require(encoder == SELECT_ENCODER and reply_oid == oid and len(data) == 20, "select response shape")
        return status, data

    def transceive(self, command, timeout, frame, oid=0):
        payload = bytes([command, timeout]) + frame
        result = self.call(TRANSCEIVE_HANDLER, [oid, len(payload), FRAME], payload)
        if isinstance(result, str):
            return result
        encoder, reply_oid, status, data = result
        require(encoder == TRANSCEIVE_ENCODER and reply_oid == oid and len(data) >= 4, "transceive response shape")
        bits = data[2] | data[3] << 8
        return status, data[0], data[1], bits, data[4:]


SELECT_HANDLER, TRANSCEIVE_HANDLER = 0x0800B228, 0x08009990


# QIDI's reader code (tag read, card poll, select cascade, authentication, block read, halt) and Valve Oil's
# handlers, run unstubbed against FM17550 chips modelled at register level, with DWT->CYCCNT advancing on every SPI
# transfer.
CLOCK_FREQ = 84_000_000
READER_WAIT_LIMIT = 16_800_000  # 200 ms after the watchdog reload, in DWT->CYCCNT at 84 MHz
WATCHDOG_MIN = CLOCK_FREQ * 4096 * 4 // 47_000  # IWDG PR=0, RLR=0xfff at the LSI's fastest, about 349 ms
PERIODIC_WAKE = CLOCK_FREQ // 10  # Klipper's periodic timer wakes the task loop every 100 ms
CYCCNT, CYCLES_PER_TRANSFER = 0xE0001004, 2_000  # a register access is two 1-byte SPI transfers
TAG_LATENCY = CLOCK_FREQ // 2000  # a tag answers 0.5 ms after its frame went out
KICK_STAMP = 0x200003AC  # the watchdog reload's cycle count, padding before the u64 at 0x200003b0
TASK_KICK, TASK_KICK_END = 0x0800880C, 0x0800881A  # IWDG->KR = 0xaaaa; ldr.w r2, [sl, #4]
READER_WAIT_SITES = (0x08008814, 0x0800AA58)  # the reload's cycle count read; the reader wait's ComIrqReg load
READ_CARD, SELECT_TAG = 0x0800B0D0, 0x0800AEB8  # fm17550_read_card_cb; the select cascade the card poll runs
READ_CARD_ENCODER = 0x080102D0


def crc_a(data: bytes) -> bytes:
    crc = 0x6363
    for byte in data:
        byte ^= crc & 0xFF
        byte = (byte ^ (byte << 4)) & 0xFF
        crc = ((crc >> 8) ^ (byte << 8) ^ (byte << 3) ^ (byte >> 4)) & 0xFFFF
    return bytes([crc & 0xFF, crc >> 8])


class Fm17550:
    """An FM17550 at register level with a Tag in its field: CommandReg Transceive (sent on StartSend after
    LoAlert) and MFAuthent, the FIFO, ComIrqReg, ErrorReg, Status2Reg's Crypto1 bit, CRC on frames, and the timer
    QIDI's timeout setup programs (TAuto), which raises TimerIRq when no tag answers. From frame SILENT_FROM on
    (counted from 0), the reader raises no interrupt bit again, as a reader that stops answering."""

    def __init__(self, tag=None, silent_from=None):
        self.tag, self.silent_from = tag, silent_from
        self.regs = {0x14: 0x80}
        self.fifo, self.pending, self.frames, self.writes = bytearray(), None, 0, []
        self.irq, self.command, self.event = 0, 0, None

    @property
    def silent(self):
        return self.silent_from is not None and self.frames >= self.silent_from

    def _timer(self):
        regs = self.regs
        prescaler = (regs.get(0x2A, 0) & 0x0F) << 8 | regs.get(0x2B, 0)
        reload = regs.get(0x2C, 0) << 8 | regs.get(0x2D, 0)
        return (2 * prescaler + 1) * (reload + 1) * CLOCK_FREQ // 13_560_000

    def _send(self, clock, frame):
        silent, self.frames = self.silent, self.frames + 1
        if silent:
            self.event = None
            return
        reply = self._answer(frame)
        if reply is None:
            self.event = (clock + self._timer(), 0x01, b"")
        else:
            self.event = (clock + TAG_LATENCY, 0x10 if self.command == 0x0E else 0x70, reply)

    def _answer(self, frame):
        """The tag's reply as the FIFO receives it, or None when it doesn't answer."""
        tag, regs = self.tag, self.regs
        if self.command == 0x0E:
            ok = (tag is not None and tag.kind == "classic" and tag.state == "active" and len(frame) == 12
                  and frame[0] in (0x60, 0x61) and frame[2:8] == b"\xff" * 6 and frame[8:12] == tag.uid)
            regs[0x08] = regs.get(0x08, 0) & ~0x08 | (0x08 if ok else 0)
            return b"" if ok else None
        if tag is None:
            return None
        crc_out, crc_in = regs.get(0x12, 0) & 0x80, regs.get(0x13, 0) & 0x80
        if regs.get(0x0D, 0) & 7 == 7:
            if frame == b"\x52" or (frame == b"\x26" and tag.state == "idle"):
                tag.state = "ready"
                return bytes([0x44 if tag.kind == "ntag" else 0x04, 0x00])
            return None
        level = (frame[0] - 0x93) // 2 if frame[0] in (0x93, 0x95, 0x97) else None
        if level is not None and frame[1:] == b"\x20" and not crc_out:
            found = tag.cascade(level) if tag.state == "ready" else None
            return found[0] if found else None
        if level is not None and len(frame) == 7 and frame[1] == 0x70 and crc_out:
            found = tag.cascade(level) if tag.state == "ready" else None
            if not found or frame[2:] != found[0]:
                return None
            if not found[1] & 0x04:
                tag.state = "active"
            sak = bytes([found[1]])
            return sak if crc_in else sak + crc_a(sak)
        if tag.state != "active":
            return None
        if frame == b"\x50\x00":
            tag.state = "halt"
            return None
        if len(frame) == 2 and frame[0] == 0x30 and (tag.kind == "ntag" or regs.get(0x08, 0) & 0x08):
            size = 4 if tag.kind == "ntag" else 16
            data = bytes(tag.memory[(frame[1] * size + i) % len(tag.memory)] for i in range(16))
            return data if crc_in else data + crc_a(data)
        return None

    def _irqs(self, clock):
        if self.event and clock >= self.event[0]:
            _, bits, reply = self.event
            self.event = None
            self.irq |= bits
            self.fifo = bytearray(reply)
            self.regs.update({0x06: 0, 0x0C: 0})
        return self.irq

    def read(self, reg, clock):
        if reg == 0x04:
            return self._irqs(clock)
        if reg == 0x0A:
            self._irqs(clock)
            return len(self.fifo)
        if reg == 0x09:
            return self.fifo.pop(0) if self.fifo else 0
        return self.regs.get(reg, 0)

    def write(self, reg, value, clock, more=b""):
        if reg == 0x09:
            self.fifo += bytes([value]) + more
        elif reg == 0x04:  # ComIrqReg: bit 7 set, else clear, the bits written
            self.irq = self.irq | value & 0x7F if value & 0x80 else self.irq & ~value
        elif reg == 0x0A:
            if value & 0x80:
                self.fifo.clear()
        else:
            self.regs[reg] = value
            if reg == 0x01:
                self.command = value & 0x0F
                if self.command == 0x0E:
                    self._send(clock, bytes(self.fifo))
                    self.fifo.clear()
                elif self.command == 0x0C and not self.silent:
                    self.irq |= 0x04  # LoAlert: the FIFO is below its water level
            elif reg == 0x0D and value & 0x80 and self.command == 0x0C:
                self.regs[0x0D] = value & 0x7F
                frame = bytes(self.fifo)
                self.fifo.clear()
                self._send(clock, frame)


class ReaderBox:
    """A Box image with one Fm17550 per reader oid (0, 1, ...). Calls run in task context from a watchdog reload
    at kick(); elapsed() is the time since it."""

    def __init__(self, image: bytes, chips, start=0):
        self.chips, self.clock, self.sent, self.limit = chips, start, [], None
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        uc.mem_map(0x08000000, 0x40000)
        uc.mem_write(BASE, image)
        uc.mem_map(0x20000000, 0x10000)
        uc.mem_map(0x40000000, 0x10000)
        uc.mem_map(0xE0000000, 0x100000)
        self.objects = [READER + 0x100 * i for i in range(len(chips))]
        self.by_spi = {}
        uc.mem_write(OID_COUNT, bytes([len(chips)]))
        uc.mem_write(OID_TABLE, struct.pack("<I", FAKE_TABLE))
        for oid, (obj, chip) in enumerate(zip(self.objects, chips)):
            uc.mem_write(FAKE_TABLE + 8 * oid, struct.pack("<II", FM17550_TYPE, obj))
            uc.mem_write(obj + 0x10, struct.pack("<I", SPI + 0x20 * oid))
            self.by_spi[SPI + 0x20 * oid] = chip
        uc.hook_add(UC_HOOK_CODE, self._spi, begin=SPI_TRANSFER, end=SPI_TRANSFER + 1)
        uc.hook_add(UC_HOOK_CODE, self._sendf, begin=SENDF, end=SENDF + 1)
        uc.hook_add(UC_HOOK_CODE, self._stop, begin=RETURN, end=RETURN + 1)
        self._tick(0)
        self.kick()

    def _tick(self, cycles):
        self.clock += cycles
        self.uc.mem_write(CYCCNT, struct.pack("<I", self.clock & 0xFFFFFFFF))

    def kick(self, before=0):
        """The task loop's watchdog reload, BEFORE cycles ago, as the patched loop records it."""
        self.kicked = self.clock - before
        self.uc.mem_write(KICK_STAMP, struct.pack("<I", self.kicked & 0xFFFFFFFF))

    def elapsed(self):
        return self.clock - self.kicked

    def _spi(self, uc, address, size, user):
        spi, receive, length, buffer = (uc.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                                                                    UC_ARM_REG_R3))
        chip, data = self.by_spi[spi], bytes(uc.mem_read(buffer, length))
        self._tick(CYCLES_PER_TRANSFER // 2 * length)
        if receive:
            require(length == 1, "register read with more than one byte")
            value = chip.read(chip.pending, self.clock) if chip.pending is not None else 0
            chip.pending = (data[0] >> 1) & 0x3F if data[0] & 0x80 else None
            uc.mem_write(buffer, bytes([value]))
        else:
            chip.writes.append(data)
            chip.pending = None
            chip.write(data[0] >> 1, data[1], self.clock, data[2:])
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
        if self.clock > self.limit:
            uc.emu_stop()

    def _sendf(self, uc, address, size, user):
        encoder, oid, status, count = (uc.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                                                                  UC_ARM_REG_R3))
        pointer, = struct.unpack("<I", uc.mem_read(uc.reg_read(UC_ARM_REG_SP), 4))
        self.sent.append((encoder, oid, status, bytes(uc.mem_read(pointer, count))))
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def _stop(self, uc, address, size, user):
        uc.emu_stop()

    def _call(self, function, registers):
        """True once FUNCTION returned; False while it still waits when the watchdog would reset the Box."""
        uc = self.uc
        for register, value in registers + [(UC_ARM_REG_SP, 0x2000E000), (UC_ARM_REG_LR, RETURN | 1)]:
            uc.reg_write(register, value)
        self.limit = self.kicked + WATCHDOG_MIN
        uc.emu_start(function | 1, RETURN, count=20_000_000)
        return uc.reg_read(UC_ARM_REG_PC) & ~1 == RETURN

    def command(self, handler, args, payload=b""):
        self.uc.mem_write(FRAME, payload)
        self.uc.mem_write(ARGS, struct.pack("<III", *(list(args) + [0, 0, 0])[:3]))
        return self._call(handler, [(UC_ARM_REG_R0, ARGS)])

    def read_card(self, oid=0):
        return self.command(READ_CARD, [oid])

    def card_poll(self, oid=0):
        """The task loop's card poll for one reader: QIDI's select cascade into the reader object."""
        obj = self.objects[oid]
        return self._call(SELECT_TAG, [(UC_ARM_REG_R0, obj), (UC_ARM_REG_R1, obj + 0xC2), (UC_ARM_REG_R2, obj + 0xC4),
                                       (UC_ARM_REG_R3, obj + 0xD3)])

    def select(self, oid=0):
        return self.command(SELECT_HANDLER, [oid])

    def transceive(self, command, timeout, frame, oid=0):
        payload = bytes([command, timeout]) + frame
        return self.command(TRANSCEIVE_HANDLER, [oid, len(payload), FRAME], payload)


# Every reader command, the card poll, and Valve Oil's tag read as box_rfid.py sends it: (name, in QIDI's image,
# tag kind, steps).
READER_PATHS = (
    ("fm17550_read_card_cb, MIFARE Classic", True, "classic", lambda box: [box.read_card()]),
    ("fm17550_read_card_cb, NTAG", True, "ntag", lambda box: [box.read_card()]),
    ("fm17550_read_card_cb, no tag", True, None, lambda box: [box.read_card()]),
    ("card poll", True, "classic", lambda box: [box.card_poll()]),
    ("fm17550_select and Classic READ", False, "classic",
     lambda box: [box.select(), box.transceive(0x0E, 2, b"\x60\x04" + b"\xff" * 6 + bytes.fromhex("c0ffee42")),
                  box.transceive(0x0C, 3, b"\x30\x04")]),
    ("fm17550_select and NTAG READ", False, "ntag", lambda box: [box.select(), box.transceive(0x0C, 3, b"\x30\x04")]),
)


def run_path(image, kind, steps, silent_from=None, start=0, before=0):
    box = ReaderBox(image, [Fm17550(Tag(kind) if kind else None, silent_from)], start=start)
    box.kick(before)
    done = all(step for step in steps(box))
    return box, done


def check_reader_wait(stock: bytes, patched: bytes) -> None:
    # The task loop records each watchdog reload's cycle count; stock reloads the same way.
    require(not any(0x200003AB <= struct.unpack_from("<I", stock, offset)[0] < 0x200003B0
                    for offset in range(0, len(stock) - 3, 2)), "stock code refers to the reload's record")
    for image, recorded in ((stock, False), (patched, True)):
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        uc.mem_map(0x08000000, 0x40000)
        uc.mem_write(BASE, image)
        uc.mem_map(0x20000000, 0x10000)
        uc.mem_map(0x40003000, 0x1000)
        uc.mem_map(0xE0000000, 0x100000)
        uc.mem_write(CYCCNT, struct.pack("<I", 0x12345678))
        uc.reg_write(UC_ARM_REG_R10, CYCCNT - 4)
        uc.reg_write(UC_ARM_REG_SP, 0x2000E000)
        uc.emu_start(TASK_KICK | 1, TASK_KICK_END)
        stamp, = struct.unpack("<I", uc.mem_read(KICK_STAMP, 4))
        require(uc.mem_read(0x40003000, 4) == struct.pack("<I", 0xAAAA) and uc.reg_read(UC_ARM_REG_R2) == 0x12345678
                and (stamp == 0x12345678) == recorded, "task loop watchdog reload")
    # The patched image without its wait limit: the two reader wait sites put back to stock (QIDI's tag read keeps
    # its status fix, checked in check_read_card).
    unbounded = bytearray(patched)
    for site in READER_WAIT_SITES:
        offset = site - BASE
        require(patched[offset:offset + 4] != stock[offset:offset + 4], f"reader wait site {site:#x} not patched")
        unbounded[offset:offset + 4] = stock[offset:offset + 4]
    unbounded = bytes(unbounded)
    # A reader that answers: the same frames and replies as without the limit, and for QIDI's own commands the same
    # reader traffic as stock, also when the task loop pass starts 100 ms after the reload.
    for name, qidi, kind, steps in READER_PATHS:
        for before in (0, PERIODIC_WAKE):
            runs = []
            for image in (stock, unbounded, patched) if qidi else (unbounded, patched):
                box, done = run_path(image, kind, steps, before=before)
                runs.append((done, box.sent, box.chips[0].writes, box.clock, box.chips[0].frames))
            require(runs[-2] == runs[-1] and runs[-1][0], f"{name}: patched differs with a reader that answers")
            require(runs[0][0] and runs[0][2:] == runs[-1][2:], f"{name}: reader traffic differs from stock")
            status = {"fm17550_read_card_cb, MIFARE Classic": 1, "fm17550_read_card_cb, NTAG": 0,
                      "fm17550_read_card_cb, no tag": 0}.get(name)
            require(status is None or runs[-1][1][-1][:3] == (READ_CARD_ENCODER, 0, status), f"{name}: status")
            require(not name.startswith("fm17550_select") or [sent[2] for sent in runs[-1][1]] == [1] * len(runs[-1][1]),
                    f"{name}: tag not read")
    # A reader that stops answering at any frame: without the limit it still waits when the watchdog fires; patched
    # returns within the budget, also across the cycle counter's wrap.
    for name, qidi, kind, steps in READER_PATHS:
        frames = run_path(patched, kind, steps)[0].chips[0].frames
        for silent_from in range(frames + 1):
            for start in (0, 0x100000000 - READER_WAIT_LIMIT // 2):
                box, done = run_path(patched, kind, steps, silent_from, start)
                require(done and box.elapsed() <= READER_WAIT_LIMIT + 2 * CLOCK_FREQ // 1000,
                        f"{name}, reader silent from frame {silent_from}: {box.elapsed() / CLOCK_FREQ * 1000:.1f} ms")
            if silent_from < frames:
                for image in (stock, unbounded) if qidi else (unbounded,):
                    require(not run_path(image, kind, steps, silent_from)[1], f"{name}: returned from a silent reader "
                                                                              "without the limit")
    # One task loop pass with both of a Box's readers silent: the card poll for each, QIDI's tag read, and Valve
    # Oil's select and read, as the USB task dispatches them, end well before the watchdog.
    box = ReaderBox(patched, [Fm17550(Tag("classic"), 3), Fm17550(Tag("ntag"), 0)])
    box.kick(PERIODIC_WAKE)
    done = (box.card_poll(0) and box.card_poll(1) and box.read_card(0) and box.read_card(1) and box.select(1)
            and box.transceive(0x0C, 3, b"\x30\x04", oid=1))
    require(done and box.elapsed() <= READER_WAIT_LIMIT + 5 * CLOCK_FREQ // 1000 < WATCHDOG_MIN,
            f"silent readers: a task loop pass took {box.elapsed() / CLOCK_FREQ * 1000:.1f} ms")
    print("rfid: reader commands unchanged while the reader answers; silent at any frame, every wait in a task loop "
          "pass ends 200 ms after the watchdog reload OK")


def check_read_card(stock: bytes, patched: bytes) -> None:
    """QIDI's tag read answers status 1 only with block 4 as read; a failed login or read answers no tag."""
    block = bytes(range(0x41, 0x51))

    def classic():
        tag = Tag("classic")
        tag.memory[64:80] = block
        return tag

    def answer(box):
        encoder, oid, status, data = box.sent[-1]
        require(encoder == READ_CARD_ENCODER and oid == 0 and len(data) == 16, "tag read response shape")
        return status, data

    for image in (stock, patched):
        box = ReaderBox(image, [Fm17550(classic())])
        require(box.read_card() and answer(box) == (1, block), "MIFARE Classic tag read")
    # After a good read: a tag that refuses QIDI's login (NTAG), or a reader silent from the login, the read, or
    # the halt. Stock answers status 1 with the earlier tag's block; patched answers no tag with cleared data.
    for name, later, stock_answer, patched_answer in (
            ("refused login", lambda: Fm17550(Tag("ntag")), (1, block), (0, bytes(16))),
            ("silent from the login", lambda: Fm17550(classic(), silent_from=9), None, (0, bytes(16))),
            ("silent from the block read", lambda: Fm17550(classic(), silent_from=10), None, (0, bytes(16))),
            ("silent from the halt", lambda: Fm17550(classic(), silent_from=11), None, (1, block))):
        for image, expected in ((stock, stock_answer), (patched, patched_answer)):
            box = ReaderBox(image, [Fm17550(classic())])
            require(box.read_card(), "first tag read")
            chip = later()  # a new tag in the field of the same reader, frames counted on from the first read
            chip.frames, box.by_spi[SPI], box.chips = 6, chip, [chip]
            box.kick()
            done = box.read_card()
            require((answer(box) if done else None) == expected,
                    f"tag read, {name}: {answer(box) if done else 'no answer'}, expected {expected}")
    print("rfid: QIDI's tag read answers no tag with cleared data when its login or block read fails OK")


# ---- auto-feed emulation ----------------------------------------------------

SENDF, SHUTDOWN, SYSTICK = 0x080083A4, 0x0800831C, 0x0800DAD0
TIMER_LIST, FREE_LIST = 0x20000000, 0x20000238
STEPPER_TYPE, PWM_TYPE = 0x0800A7BD, 0x0800D375
OVERFLOW_ENCODER = 0x080102B0  # output("Move queue overflow")
MCB_STATE_ENCODER = 0x080102F0  # MCB_STATE, sent as a feed starts
MCB_ERR_ENCODER = 0x080102F8  # MCB_ERR, a push mcb_auto_start can't plan
FEED_HANDLERS = dict(
    allocate_oids=0x08008334, finalize_config=0x08009690, config_stepper=0x0800A7BC, queue_step=0x0800B504,
    reset_step_clock=0x0800A768, mcb_config=0x08009D94, mcb_config_stepper=0x08009B28, mcb_query=0x08009DC0,
    mcb_auto_start=0x08009E58, mcb_auto_abort=0x0800A4C4, set_limit_a=0x08009B90, queue_pwm_out=0x0800D4EC)
STEPPER, MCB = 0, 1  # oids
# Feed speed and length in steps: five chunks of up to 128 steps, a fiftieth of a stock feed at a fiftieth of its
# speed, so a feed takes as long with a fiftieth of the steps to emulate.
FEED_V, FEED_LMAX = 470, 564
# vo_box_motion's FEED_SPEED, FEED_ACCEL, and FEED_LENGTH bounds and defaults (box_motion.py), one slot motor step in
# mm, and the most a rejected push's acceleration has to rise for the Box to take it, of all of them.
FEED_SPEEDS, FEED_ACCELS, FEED_LENGTHS = range(10, 27), range(20, 101), range(5, 121)
DEFAULT_ACCEL, DEFAULT_LENGTH = 40, 18
STEP_DIST, MOST_NUDGES = 13.6 / 3200, 4


def pin(port: str, number: int) -> int:
    return (ord(port) - ord("A")) * 16 + number


class FeedBox:
    """A Box application image in emulation: its command handlers, called as the command dispatcher calls them, and
    its timer dispatch (SysTick), driven by a modelled DWT->CYCCNT. Peripheral registers are plain memory. Set up as
    QIDI's host sets up a slot stepper and auto-feed, with a host step HOLD seconds ahead when HOLD is given."""

    def __init__(self, image: bytes, hold: float = 0):
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        uc.mem_map(0x08000000, 0x40000)
        uc.mem_write(BASE, image)
        uc.mem_map(0x20000000, 0x10000)
        uc.mem_map(0x30000000, 0x1000)
        for base, size in ((0x40000000, 0x80000), (0x50000000, 0x40000), (0xE0000000, 0x100000)):
            uc.mem_map(base, size)
        # .data and .bss as the reset handler sets them, then the heap start alloc_init sets.
        uc.mem_write(0x20000000, image[0x080119AC - BASE:0x080119AC - BASE + 0x34])
        uc.mem_write(0x20000038, struct.pack("<I", 0x200004C4) + bytes(0x200004C4 - 0x2000003C))
        self.clock, self.sent, self.stopped = 1000, [], None
        self._write_clock()
        uc.hook_add(UC_HOOK_MEM_READ, self._read_clock, begin=CYCCNT, end=CYCCNT + 3)
        uc.hook_add(UC_HOOK_CODE, self._code, begin=SENDF, end=SENDF + 1)
        uc.hook_add(UC_HOOK_CODE, self._code, begin=SHUTDOWN, end=SHUTDOWN + 1)
        uc.hook_add(UC_HOOK_CODE, self._code, begin=INVALID_OID, end=INVALID_OID + 1)
        self.command("allocate_oids", 4)
        self.command("config_stepper", STEPPER, pin("C", 14), pin("C", 13), 0, 168)
        self.command("mcb_config", MCB)
        self.command("finalize_config", 0x1234)
        self.pool = self.free()
        self.command("reset_step_clock", STEPPER, self.clock)
        if hold:
            self.command("queue_step", STEPPER, int(hold * CLOCK_FREQ), 1, 0)
        self.arm()

    def arm(self):
        """As QIDI's box_autofeed.auto_start arms a slot with stock feed settings."""
        self.command("mcb_config_stepper", MCB, STEPPER)
        self.command("mcb_query", MCB, self.clock + 84000, 8400, 0, 0)
        self.command("mcb_auto_start", MCB, FEED_V, 0, FEED_LMAX, 0, pin("C", 15), 1)

    def _write_clock(self):
        self.uc.mem_write(CYCCNT, struct.pack("<I", self.clock & 0xFFFFFFFF))

    def _read_clock(self, uc, access, address, size, value, user):
        self.clock += 1  # every read takes a tick, so busy-waits end
        self._write_clock()

    def _code(self, uc, address, size, user):
        if address == SENDF:
            self.sent.append((self.clock, uc.reg_read(UC_ARM_REG_R0)))
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
        else:
            self.stopped = "shutdown" if address == SHUTDOWN else "invalid oid"
            uc.emu_stop()

    def _run(self, function, r0):
        uc = self.uc
        uc.reg_write(UC_ARM_REG_SP, 0x30000700)
        uc.reg_write(UC_ARM_REG_LR, RETURN | 1)
        uc.reg_write(UC_ARM_REG_R0, r0)
        uc.emu_start(function | 1, RETURN, count=2_000_000)
        require(self.stopped is None, f"auto-feed emulation: {self.stopped}")
        require(uc.reg_read(UC_ARM_REG_PC) & ~1 == RETURN, f"auto-feed emulation: {function:#x} did not return")

    def command(self, name, *args):
        self.uc.mem_write(0x30000800, struct.pack(f"<{len(args)}I", *[a & 0xFFFFFFFF for a in args]))
        self._run(FEED_HANDLERS[name], 0x30000800)

    def u32(self, address):
        return struct.unpack("<I", self.uc.mem_read(address, 4))[0]

    def chain(self, address, limit=100_000):
        count, node = 0, self.u32(address)
        while node and count < limit:
            count, node = count + 1, self.u32(node)
        return count

    def free(self):
        return self.chain(FREE_LIST)

    def obj(self, oid):
        return self.u32(self.u32(OID_TABLE) + 8 * oid + 4)

    def state(self):
        return self.uc.mem_read(self.obj(MCB) + 0x27, 1)[0]

    def step_clock(self):
        return self.u32(self.obj(STEPPER) + 0x18)

    def queued(self):
        return self.chain(self.obj(STEPPER) + 0x34)

    def run(self, seconds, until=None):
        """Run every timer due in the next SECONDS; returns the most moves queued for the slot stepper, or stops once
        UNTIL()."""
        end, most = self.clock + int(seconds * CLOCK_FREQ), 0
        while True:
            head = self.u32(TIMER_LIST)
            due = (self.u32(head + 8) - (self.clock & 0xFFFFFFFF)) & 0xFFFFFFFF
            due = 0 if due >= 0x80000000 else due
            if self.clock + due >= end:
                self.clock = end
                self._write_clock()
                return most
            self.clock += due
            self._write_clock()
            self._run(SYSTICK, 0)
            most = max(most, self.queued())
            if until is not None and until():
                return most


def check_autofeed(stock: bytes, patched: bytes) -> None:
    # With the slot motor idle, a feed is unchanged: the same messages at the same clocks, and the same step clock.
    runs = []
    for image in (stock, patched):
        box = FeedBox(image)
        box.command("set_limit_a", MCB, 1)
        box.run(5)
        box.command("set_limit_a", MCB, 0)
        box.run(5)
        runs.append((box.sent, box.step_clock(), box.free() == box.pool))
    require(runs[0] == runs[1] and runs[1][2] and len(runs[1][0]) > 6,
            "auto-feed with the slot motor idle differs from stock")
    # Behind a host step HOLD seconds ahead, stock keeps starting feeds and piles up their chunks; patched waits.
    for hold in (5, 10):
        box = FeedBox(stock, hold)
        box.command("set_limit_a", MCB, 1)
        most = box.run(hold)
        require(most > 3 * hold, f"stock auto-feed behind a {hold} s hold queued only {most} moves")
        box = FeedBox(patched, hold)
        box.command("set_limit_a", MCB, 1)
        most = box.run(hold + 5)
        feeds = sum(1 for _, encoder in box.sent if encoder == MCB_STATE_ENCODER)
        box.command("set_limit_a", MCB, 0)
        box.run(3)
        require(most <= 5 and box.free() == box.pool and feeds >= 2,
                f"auto-feed behind a {hold} s hold: {most} moves queued, {feeds} feeds")
    # Arming again during a feed: stock leaves the slot's step clock where the feed had it; patched puts it back.
    for image, restored in ((stock, False), (patched, True)):
        box = FeedBox(image)
        before = box.step_clock()
        box.command("set_limit_a", MCB, 1)
        box.run(5, until=lambda: box.state() == 2)
        box.run(0.2)
        box.command("set_limit_a", MCB, 0)
        box.arm()
        box.run(5)
        require((box.step_clock() == before) == restored and box.queued() == 0,
                f"auto-feed armed again during a feed: step clock {box.step_clock()}, was {before}")
    # An abort once a feed's steps are all queued (state 3): stock stays armed; patched stops the feed and disarms.
    for image, after in ((stock, 1), (patched, 0)):
        box = FeedBox(image)
        before = box.step_clock()
        box.command("set_limit_a", MCB, 1)
        box.run(5, until=lambda: box.state() == 3)
        require(box.state() == 3, "auto-feed never reached state 3")
        box.command("set_limit_a", MCB, 0)
        box.command("mcb_auto_abort", MCB)
        box.run(1)
        require((box.state(), box.step_clock(), box.queued()) == (after, before, 0),
                f"auto-feed aborted in state 3: state {box.state()}, step clock {box.step_clock()}")
    # A full move pool: both images report the overflow; stock leaves interrupts masked, patched as they were.
    for image, mask in ((stock, 1), (patched, 0)):
        box = FeedBox(image, hold=30)
        for _ in range(box.pool + 1):
            box.uc.reg_write(UC_ARM_REG_PRIMASK, 0)
            box.command("queue_step", STEPPER, 1000, 1, 0)
        pwm = 0x2000C000
        box.uc.mem_write(pwm, bytes(0x40))
        box.uc.mem_write(box.u32(OID_TABLE) + 8 * 2, struct.pack("<II", PWM_TYPE, pwm))
        box.uc.reg_write(UC_ARM_REG_PRIMASK, 0)
        box.command("queue_pwm_out", 2, box.clock + CLOCK_FREQ, 100)
        overflows = [encoder for _, encoder in box.sent if encoder == OVERFLOW_ENCODER]
        require(len(overflows) == 2 and box.uc.reg_read(UC_ARM_REG_PRIMASK) == mask,
                f"move pool overflow: {len(overflows)} reports, interrupt mask {box.uc.reg_read(UC_ARM_REG_PRIMASK)}")
        box.uc.reg_write(UC_ARM_REG_PRIMASK, 0)
        box.command("queue_step", STEPPER, 1000, 1, 0)
        require(box.uc.reg_read(UC_ARM_REG_PRIMASK) == mask, "move_alloc overflow: interrupt mask")
    check_feed_settings(patched)
    print("auto-feed: feeds unchanged with the slot idle, no pile-up behind a held step, clock put back on re-arm, "
          "abort in state 3 disarms, overflow keeps the interrupt mask OK")


def check_feed_settings(patched: bytes) -> None:
    box = FeedBox(patched)

    def nudges(speed, accel, length):
        for nudge in range(MOST_NUDGES + 1):
            box.sent.clear()
            # As box_motion_feed.py's _start_pushes sends it.
            box.command("mcb_auto_start", MCB, round(speed / STEP_DIST), int((accel + nudge) / STEP_DIST),
                        round(length / STEP_DIST), 1, pin("C", 15), 1)
            if box.state() == 1:
                return nudge
            require([encoder for _, encoder in box.sent] == [MCB_ERR_ENCODER], "a rejected feed isn't answered MCB_ERR")
        raise CheckFailed(f"auto-feed can't take {length} mm at {speed} mm/s and {accel} mm/s²")

    pushes = {(speed, accel, DEFAULT_LENGTH) for speed in FEED_SPEEDS for accel in FEED_ACCELS}
    pushes |= {(speed, DEFAULT_ACCEL, length) for speed in FEED_SPEEDS for length in FEED_LENGTHS}
    needed = {push: nudges(*push) for push in sorted(pushes)}
    require(not any(nudge for (_, accel, _), nudge in needed.items() if accel == DEFAULT_ACCEL),
            "auto-feed rejects a push at the default acceleration")
    # One that needs correcting feeds, and puts the slot's step clock back.
    before = box.step_clock()
    require(nudges(26, 37, 9) > 0, "a push known to be rejected wasn't")
    box.sent.clear()
    box.command("set_limit_a", MCB, 1)
    box.run(2)
    box.command("set_limit_a", MCB, 0)
    box.run(2)
    require(sum(encoder == MCB_STATE_ENCODER for _, encoder in box.sent) >= 2 and box.step_clock() == before,
            "a push armed again after MCB_ERR didn't feed")


def check_rfid(patched: bytes) -> None:
    def table(number):
        return struct.unpack_from("<HBBB3xII", patched, COMMAND_TABLE + 16 * number - BASE)

    def encoder(address):
        msgid, max_size, count, types = struct.unpack_from("<HBBI", patched, address - BASE)
        return msgid, max_size, list(patched[types - BASE:types - BASE + count])

    require(table(15)[5] == SELECT_HANDLER | 1 and table(15)[1:4:2] == (1, 1), "command 15 is not fm17550_select oid=%c")
    t17 = table(17)
    require(t17[5] == TRANSCEIVE_HANDLER | 1 and (t17[1], t17[3]) == (3, 2)
            and list(patched[t17[4] - BASE:t17[4] - BASE + 2]) == [4, 7], "command 17 is not fm17550_transceive oid=%c data=%*s")
    require(table(18)[5] == table(19)[5] == table(9)[5], "commands 18 and 19 do not point at debug_nop")
    require(encoder(SELECT_ENCODER) == (0x68, 0x40, [4, 4, 7]) and encoder(TRANSCEIVE_ENCODER) == (0x6A, 0x40, [4, 4, 7]),
            "response encoders are not oid=%c status=%c data=%*s")

    reader = Reader(patched)
    require(reader.select() == (0, bytes(20)), "no tag: select did not report status 0 with empty data")
    require(reader.select(oid=1) == "shutdown" and reader.select(oid=3) == "shutdown", "invalid oid did not shut down")
    require(Reader(patched, Tag("ntag"), faulty=True).select()[0] == 2, "unresponsive reader not reported as status 2")
    print("rfid: tables, encoders, no tag, invalid oid, reader fault OK")

    tag = Tag("ntag")
    reader = Reader(patched, tag)
    status, data = reader.select()
    expected = bytes([0x44, 0]) + b"\x88" + tag.uid[:3] + bytes([0x88 ^ tag.uid[0] ^ tag.uid[1] ^ tag.uid[2]]) \
        + tag.uid[3:] + bytes([tag.uid[3] ^ tag.uid[4] ^ tag.uid[5] ^ tag.uid[6]]) + bytes(5) + bytes([0x04, 0x00, 0x00])
    require(status == 1 and data == expected, f"NTAG select: {status} {data.hex()}")
    require(("execute", 0x0C, b"\x52") in reader.calls, "select did not send WUPA")
    status, error, _status2, bits, reply = reader.transceive(0x0C, 3, b"\x30\x04")
    require((status, error, bits, reply) == (1, 0, 128, bytes(range(16, 32))), "NTAG READ page 4")
    require(reader.transceive(0x0C, 10, b"\xa2\x04QIDI")[1:] == (0, reader.regs.get(0x08, 0), 4, b"\x0a"), "NTAG WRITE ack")
    require(reader.transceive(0x0C, 3, b"\x30\x04")[4][:4] == b"QIDI", "NTAG write did not read back")
    status, error, _status2, bits, reply = reader.transceive(0x0C, 3, b"\x3a\x00\x0f")
    require(status == 1 and bits == 512 and reply == bytes(tag.memory[:44]), "long reply not capped at 44 bytes")
    reader.transceive(0x0C, 1, b"\x50\x00")
    require(tag.state == "halt" and reader.select()[0] == 1, "WUPA did not wake a halted tag")
    calls = len(reader.calls)
    for command, frame in ((0x01, b"\x00"), (0x0C, b""), (0x0C, bytes(33))):
        require(reader.transceive(command, 1, frame) == (0, 0xFF, 0, 0, b""), "invalid transceive input was not refused")
    require(len(reader.calls) == calls, "invalid transceive input reached the reader")
    print("rfid: NTAG select, WUPA, READ, WRITE, reply cap, HLTA, input limits OK")

    tag = Tag("classic")
    reader = Reader(patched, tag)
    status, data = reader.select()
    require(status == 1 and data[:7] == bytes([0x04, 0]) + tag.uid + bytes([tag.uid[0] ^ tag.uid[1] ^ tag.uid[2] ^ tag.uid[3]])
            and data[17:] == bytes([0x08, 0, 0]), f"Classic select: {status} {data.hex()}")
    require(reader.transceive(0x0C, 3, b"\x30\x04")[0] == 0, "Classic READ before authentication succeeded")
    reader.select()
    status, error, status2, _bits, _reply = reader.transceive(0x0E, 2, b"\x60\x04" + b"\xff" * 6 + tag.uid)
    require(status == 1 and error == 0 and status2 & 0x08, "MIFARE authentication with the default key")
    block = bytes.fromhex("41001155667700000000000000000000")
    require(reader.transceive(0x0C, 3, b"\xa0\x04")[3:] == (4, b"\x0a"), "Classic WRITE command ack")
    require(reader.transceive(0x0C, 10, block)[3:] == (4, b"\x0a"), "Classic WRITE data ack")
    require(reader.transceive(0x0C, 3, b"\x30\x04")[4] == block, "Classic block 4 did not read back")
    reader.select()
    require(reader.transceive(0x0E, 2, b"\x60\x04" + b"\x00" * 6 + tag.uid)[2] & 0x08 == 0, "wrong key authenticated")
    print("rfid: MIFARE Classic select, authentication, block 4 READ and WRITE OK")


# ---- bootloader emulation --------------------------------------------------

class Board:
    def __init__(self, boot: bytes, app_region: bytes, hooks: dict, inert: frozenset = frozenset()):
        self.hooks, self.inert = hooks, inert
        self.boot = boot
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        for base, size in ((0x08000000, 0x40000), (0x1FFF0000, 0x10000), (0x20000000, 0x10000),
                           (0x40000000, 0x30000), (0x50000000, 0x40000), (0xE0000000, 0x100000)):
            uc.mem_map(base, size)
        uc.mem_write(0x08000000, boot)
        uc.mem_write(BASE, b"\xff" * 0x38000)
        uc.mem_write(BASE, app_region)
        uc.mem_write(FLASH_CR, struct.pack("<I", 0x80000000))
        self.sent, self.erases, self.bad, self.keys = [], [], [], []
        self.halted, self.ms, self.pending = None, 0, None
        uc.hook_add(UC_HOOK_CODE, self._code)
        if inert:
            uc.hook_add(UC_HOOK_MEM_READ, self._inert_read, begin=0x08000000, end=0x08007FFF)
        uc.hook_add(UC_HOOK_MEM_WRITE, self._flash_write, begin=0x08000000, end=0x0803FFFF)
        uc.hook_add(UC_HOOK_MEM_WRITE, self._controller, begin=0x40023C00, end=0x40023C1F)
        uc.reg_write(UC_ARM_REG_SP, 0x20010000)
        self._run(self.hooks["reset"] | 1, self.hooks["main_entry"])
        self.main_sp = uc.reg_read(UC_ARM_REG_SP)
        # Frames sent before USB enumeration never reach the host.
        self.sent.clear()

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
            self._return()
        elif address == hooks["tx"]:
            self.sent.append(bytes(uc.mem_read(uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1))))
            self._return()
        elif address in (hooks["jump"], hooks["system_reset"], hooks["error"]):
            self.halted = {hooks["jump"]: "jump", hooks["system_reset"]: "system_reset", hooks["error"]: "error"}[address]
            uc.emu_stop()

    def _controller(self, uc, access, address, size, value, user):
        if address == 0x40023C04:
            self.keys.append(value)
            if self.keys[-2:] == [0x45670123, 0xCDEF89AB]:
                control = struct.unpack("<I", uc.mem_read(FLASH_CR, 4))[0]
                uc.mem_write(FLASH_CR, struct.pack("<I", control & 0x7FFFFFFF))
        elif address == FLASH_CR and value & (1 << 16) and value & 2:
            sector = (value >> 3) & 0xF
            self.erases.append(sector)
            if sector < len(SECTORS):
                start, length = SECTORS[sector]
                uc.mem_write(start, b"\xff" * length)
            self.pending = (FLASH_CR, value & ~(1 << 16))

    def _flash_write(self, uc, access, address, size, value, user):
        control = struct.unpack("<I", uc.mem_read(FLASH_CR, 4))[0]
        if not control & 1 or control & 0x80000000 or address < BASE:
            self.bad.append(hex(address))
        previous = struct.unpack("<I", uc.mem_read(address & ~3, 4))[0]
        if size == 4:
            if previous & value != value:
                self.bad.append(hex(address))
            self.pending = (address, previous & value)

    def _run(self, start, until):
        try:
            self.uc.emu_start(start, until, count=20_000_000)
        except UcError as error:
            self.halted = "fault " + str(error)
        if self.pending:
            target, value = self.pending
            self.pending = None
            self.uc.mem_write(target, struct.pack("<I", value))

    def call(self, function, *arguments):
        if self.halted:
            return
        self.uc.reg_write(UC_ARM_REG_SP, self.main_sp)
        self.uc.reg_write(UC_ARM_REG_LR, SENTINEL)
        for register, value in zip((UC_ARM_REG_R0, UC_ARM_REG_R1), arguments):
            self.uc.reg_write(register, value)
        self._run(function | 1, SENTINEL & ~1)

    def tick(self, milliseconds=1):
        for _ in range(milliseconds):
            if self.halted:
                return
            self.ms += 1
            self.call(self.hooks["systick"])
            self.call(self.hooks["main_loop"])
            self.call(self.hooks["main_loop"])

    def usb_out(self, raw: bytes):
        # A transfer that ends on a packet boundary is closed by a zero-length packet.
        for offset in range(0, len(raw) + (0 if len(raw) % 64 else 1), 64):
            chunk = raw[offset:offset + 64]
            self.uc.mem_write(0x2000E000, chunk.ljust(64, b"\0"))
            self.uc.mem_write(0x2000E100, struct.pack("<I", len(chunk)))
            self.call(self.hooks["cdc_rx"], 0x2000E000, 0x2000E100)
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
    padded = (len(stock) + 1023) // 1024 * 1024
    hooks = BOOTLOADER_HOOKS[profile["sha256"]]
    inert = frozenset(inert_offsets(profile))
    fill = hooks.get("fill", 0)
    installed = stock + bytes([fill]) * (padded - len(stock))

    def board(app_region=installed):
        b = Board(boot, app_region, hooks, inert)
        b.tick(600)
        return b

    def written(b, image):
        region = b.flash(BASE, 0x18000)
        return region[:len(image)] == image and set(region[len(image):padded]) == {fill} and set(region[padded:]) == {0xFF}

    cases = (("stock", stock, (), installed), ("patched", patched, (), installed),
             ("patched, lost ack on packet 5", patched, (("data", 5),), installed),
             ("patched, lost ack on last packet", patched, (("data", padded // 1024 - 1),), installed),
             ("patched, bootloader resident", patched, (), b"\xff" * 0x1000))
    for name, image, drop, region in cases:
        b = board(region)
        result = tool.Bootloader(EmulatedPort(b, drop), profile, clock=lambda b=b: b.ms / 1000).transfer(image, manifest)
        b.tick(3000)
        require(result["transfer_acknowledged"] and written(b, image), f"{name}: flash differs from the image")
        require(b.flash(0x08000000, 0x8000) == boot and not b.bad, f"{name}: bootloader or unerased write")
        require(b.halted == "jump", f"{name}: application not started")
        print(f"transfer: {name} OK")

    b = board()
    try:
        tool.Bootloader(EmulatedPort(b, (("data", 0),)), profile, clock=lambda: b.ms / 1000).transfer(patched, manifest)
        raise CheckFailed("packet 0 failure was not reported")
    except tool.TransferFailed:
        pass
    b.tick(12000)  # the slower build gives up on a session after 10 s
    require(set(b.flash(BASE, 0x1000)) == {0xFF} and b.flash(0x08000000, 0x8000) == boot,
            "packet 0 failure: first application sector not blank or bootloader changed")
    print("transfer: unacknowledged packet 0 leaves the bootloader resident OK")

    b = board()
    reply = tool.Bootloader(EmulatedPort(b), profile, clock=lambda: b.ms / 1000).probe()
    b.tick(12000)  # the slower build gives up on a session after 10 s
    require(reply == bytes.fromhex(profile["identity_reply"]) and not b.erases and b.halted == "jump"
            and b.flash(BASE, len(installed)) == installed, "probe erased or did not return to the application")
    print("transfer: non-erasing probe returns to the application OK")


def inert_offsets(profile: dict) -> dict[int, int]:
    """Each inert byte's offset and the build's own value there."""
    return {offset + index: byte for offset, value in tool.inert_ranges(profile) for index, byte in enumerate(value)}


def check_inert_bytes(boot: bytes, stock: bytes, patched: bytes, manifest: dict) -> None:
    profile = tool.bootloader_profile(boot, manifest)
    inert = inert_offsets(profile)
    if not inert or tool.digest(boot) != profile["sha256"]:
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


def check_shutdown(boot: bytes, ram: bytes, stock: bytes, patched: bytes) -> None:
    for name, image, expect_report in (("stock", stock, False), ("patched", patched, True)):
        for reason in (0x0A, 0x1C, 0x20):
            mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
            for base in (0x00000000, 0x08000000):
                mu.mem_map(base, 0x40000)
                mu.mem_write(base, boot)
                mu.mem_write(base + 0x8000, image)
            mu.mem_map(0x20000000, 0x10000)
            mu.mem_write(0x20000000, ram)
            for base, size in ((0x40000000, 0x80000), (0x50000000, 0x40000), (0xE0000000, 0x100000)):
                mu.mem_map(base, size)
            outcome = {}

            def hook(uc, address, size, user, outcome=outcome):
                if address == SHUTDOWN:
                    outcome["reentered"] = uc.reg_read(UC_ARM_REG_R0)
                    uc.emu_stop()
                elif address == SHUTDOWN_REPORT:
                    outcome["reported"] = uc.reg_read(UC_ARM_REG_R2)
                    uc.emu_stop()

            mu.hook_add(UC_HOOK_CODE, hook)
            mu.reg_write(UC_ARM_REG_SP, 0x2000FC00)
            mu.reg_write(UC_ARM_REG_R0, reason)
            mu.emu_start(SHUTDOWN_HANDLERS | 1, 0xFFFFFFFF, count=5_000_000)
            if expect_report:
                require(outcome.get("reported") == reason, f"patched shutdown reason {reason} not reported: {outcome}")
            else:
                require("reentered" in outcome, f"stock shutdown reason {reason} did not reproduce the fault: {outcome}")
        print(f"shutdown: {name} {'reports the original reason' if expect_report else 're-enters shutdown()'} OK")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--stock-image", type=Path, required=True)
    parser.add_argument("--bootloader-backup", type=Path)
    parser.add_argument("--ram-dump", type=Path, help="64 KiB RAM read from a configured Box; needs --bootloader-backup")
    parser.add_argument("--carried-image", type=Path, action="append", default=[],
                        help="QIDI's Box image a printer's package carries (the manifest's carried entries)")
    args = parser.parse_args()
    if args.ram_dump and not args.bootloader_backup:
        parser.error("--ram-dump needs --bootloader-backup")
    try:
        manifest = load_manifest()
        require({entry["sha256"] for entry in manifest["bootloaders"]} <= set(BOOTLOADER_HOOKS),
                "an admitted bootloader has no emulation profile")
        stock = args.stock_image.read_bytes()
        patched = check_image(stock, manifest)
        check_rfid(patched)
        check_reader_wait(stock, patched)
        check_read_card(stock, patched)
        check_autofeed(stock, patched)
        for carried in args.carried_image:
            check_carried(carried.read_bytes(), stock, manifest)
        if args.bootloader_backup:
            boot = args.bootloader_backup.read_bytes()
            require(tool.admitted_bootloader(boot, manifest) is not None, "bootloader backup is not an admitted build")
            check_transfers(boot, stock, patched, manifest)
            check_inert_bytes(boot, stock, patched, manifest)
            if args.ram_dump:
                check_shutdown(boot, args.ram_dump.read_bytes(), stock, patched)
    except CheckFailed as failure:
        print(f"Box firmware check failed: {failure}", file=sys.stderr)
        return 1
    print("Box firmware checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
