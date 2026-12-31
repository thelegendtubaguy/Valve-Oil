#!/usr/bin/env python3
"""Regenerate firmware/max4-box-valve-oil-v5.json from QIDI's stock Box image.

Maintainer tool. It compiles firmware/box-rfid/*.c for the Box's Cortex-M4,
places the code in handler bodies QIDI's host software never calls,
points QIDI's reader wait and auto-feed at the helpers, rewrites the data dictionary, and records every change as a
hash-locked patch.
Installs and scripts/build_box_firmware.py use only the manifest.

Needs clang with the Thumb target and the zopfli Python package.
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

ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIR = ROOT / "firmware/box-rfid"
OUTPUT = ROOT / "firmware/max4-box-valve-oil-v5.json"

BASE = 0x08008000
STOCK_SIZE = 39392
STOCK_SHA256 = "dcf6bb191d77fb2d70e2cdabce7b24f277d4eb143ed28fe55c9ce19f1531cd12"
STOCK_VERSION = "02.03.01.21"
PATCHED_VERSION = "02.03.01.21-valve-oil.5"
PATCH_ID = "max4-box-valve-oil-v5"
SUPERSEDED = [{"patch_id": "max4-box-valve-oil-v5", "version": "02.03.01.21-valve-oil.4",
               "sha256": "1b753f3a29818ee3b49ba3377d99a65250719227594f5ee55845f71117bb46eb"},
              {"patch_id": "max4-box-valve-oil-v3", "version": "02.03.01.21-valve-oil.3",
               "sha256": "5d69b4ccdde889e3febba74fa59081a90967afa91c985fb273d77691b688ac93"},
              {"patch_id": "max4-box-valve-oil-v2", "version": "02.03.01.21-valve-oil.2",
               "sha256": "5bd0e8aad0e94df409eb4aced6c5b875f4276a1283dd56a1fb383d504c944b65"},
              {"patch_id": "max4-box-valve-oil-v1", "version": "02.03.01.21-valve-oil.1",
               "sha256": "8168e5b71a079ff21be39ade6322685f061a744f1f3868305cd32249afc7bc52"},
              {"patch_id": "max4-box-rfid-v1", "version": "02.03.01.21-tltg-rfid1",
               "sha256": "564bee0576a7f11830507994cb3e0be3c7d2a919028f9d6ca3a8d8bb6b0f4f93"},
              {"patch_id": "max4-box-shutdown-fix-v1", "version": "02.03.01.21-tltg-shutdownfix1",
               "sha256": "bbd5c025ba98956cd7c5ed83d52601d55db50e1f96be4fcf597376510c863a5d"}]
# The interrupts without a vector on the Box's STM32F401.
RESERVED_IRQS = {19, 20, 21, 22, 39, 43, 44, 45, 46, 48, 52, 53, 54, 55, 61, 62, 63, 64, 65, 66, 74, 75, 76, 77, 78, 79, 80, 82, 83}


def unused_bytes(handler: int) -> list[dict]:
    """The bytes a Box bootloader never reads or runs: the vectors of the interrupts it never enables, all but IRQ 67
    (USB), which point at its default `handler`, and the blank flash after its code. It moves the vector table only to
    start the application."""
    vectors = [struct.pack("<I", 0 if irq in RESERVED_IRQS else handler) for irq in range(85)]
    return [{"offset": "0x40", "value": b"".join(vectors[:67]).hex(), "description": "Vectors of IRQ 0-66, never enabled."},
            {"offset": "0x150", "value": b"".join(vectors[68:]).hex(), "description": "Vectors of IRQ 68-84, never enabled."},
            {"offset": "0x5000", "value": "ff", "length": 0x3000, "description": "Blank flash after the code."}]


BOOTLOADERS = [
    {"sha256": "64962da860449bd3af7ead7cc194ec01192493b0b3e7eedc70e384f61bf7b1e4", "identity_reply": "0112",
     "inert_bytes": unused_bytes(0x08004a2d)},
    {"sha256": "1e00811df777a8cf21098b1386319a440c90e04aa2a9ab0aeef11dc810891b1e", "identity_reply": "01120103",
     "inert_bytes": unused_bytes(0x08004b05)},
    {"sha256": "78a40301e48ba57c781a78c487ada67bce264aa34450c89c06daf4c972e3a51f", "identity_reply": "01120103",
     "description": "1e00811d with 0x20 at 0x43, in an unused vector (issue #1047)."},
]
# The image a Box must end on for each printer's target QIDI firmware (installer/package.yaml).
TARGETS = {"01.01.07.02": "patched", "01.01.02.02": "patched", "smart5-01.01.02.01": "patched",
           "q2-01.01.03.04": "patched", "q2c-01.01.03.04": "patched"}
# QIDI's Box images a target firmware's package carries in place of the stock image: restore and rescue program them
# on those printers only. `reports` is the dictionary version Klipper reports as the Box's mcu_version.
CARRIED = [{"version": "02.03.01.13", "reports": "KLP_MCU_MKS_V2_1.1.3", "size": 33776,
            "sha256": "c09aa5e0a07161f197c597571d96a48ac1cfb3f19a3758576b3428547a424ba9",
            "firmware": ["q2-01.01.03.04", "q2c-01.01.03.04"]}]
# Builds of the Box board's maker that new Boxes ship with and no QIDI package carries (issues #1007 and #1015). `size`
# is the stock image's, not the build's own: a snapshot of a Box on an image it doesn't know hashes that much, erased
# flash after the build included, so an update recognizes a Box an earlier release read. They are replaced and never
# programmed.
MAKER = [{"reports": "KLP_MCU_MKS_V1_1.1.1", "size": STOCK_SIZE,
          "sha256": "853e432839cc6b32ece43fc590001f0550413a17c9b28fef1723499e853738c4"}]

CLANG_FLAGS = ["--target=thumbv7em-none-eabi", "-mcpu=cortex-m4", "-mthumb", "-mfloat-abi=soft", "-Os",
               "-ffreestanding", "-fno-builtin", "-fno-common", "-fno-stack-protector", "-fno-jump-tables",
               "-fno-unwind-tables", "-fno-asynchronous-unwind-tables"]

# Handler bodies replaced by the new code: (source, start, end, entry symbol, old handler).
CAVES = [
    ("select.c", 0x0800B228, 0x0800B400, "fm17550_select_cb", "QIDI's fm17550_write_card_cb, which wrote a fixed test pattern"),
    ("transceive.c", 0x08009990, 0x08009B28, "fm17550_transceive_cb", "QIDI's fm17550_init_cb and fm17550_read_regs_cb debug handlers"),
    ("rearm.c", 0x08009CB0, 0x08009D94, "mcb_stop_feed", "QIDI's fm17550_read_fifo_cb debug handler"),
    ("feed.c", 0x0800BC58, 0x0800BD00, "feed_start_gate",
     "QIDI's sdio_set_speed and sdio_read_data_buffer handlers (the Box has no SD card)"),
]
# QIDI's reader exchange (fm_execute, 0x0800a970) waits for the reader with no limit, and QIDI's tag read, card poll,
# and command dispatch run several exchanges before the task loop reloads the watchdog. The task loop records the
# time of each reload, and every reader wait ends 200 ms after it, through helpers compiled with transceive.c:
# (address, original Thumb-2 instruction, helper symbol, what it replaces).
READER_WAIT = [
    (0x08008814, "daf80420", "fm_kick_stamp", "ldr.w r2, [sl, #4], the task loop's read of the cycle counter right "
     "after it reloads the watchdog, which also records it"),
    (0x0800AA58, "9df80c40", "fm_wait_check", "ldrb.w r4, [sp, #0xc], the reader wait's load of ComIrqReg, which ends "
     "the wait once 200 ms have passed since the watchdog reload"),
]
# QIDI's tag read reported status 1 with stale data when its block 4 login or read failed: (address, original
# instruction, helper symbol compiled with transceive.c, what it replaces).
READ_CARD = [
    (0x0800B1E4, "04f0dafc", "read_card_block", "fm17550_read_card_cb's call of its block 4 login and read, so a "
     "failed login or read answers no tag with cleared data"),
]
# QIDI's auto-feed (MCB) and move allocation, pointed at helpers compiled with feed.c and rearm.c:
# (address, original instruction(s), "bl" or "b.w", helper symbol, what it replaces).
AUTOFEED = [
    (0x0800B852, "002bc3d0", "bl", "feed_start_gate",
     "the MCB timer's state 1 check of the buffer signal (cmp r3, #0; beq), so a feed starts only with the slot "
     "motor idle"),
    (0x0800B794, "744b627c", "bl", "feed_end_gate",
     "the MCB timer's state 3 loads before putting the slot's step clock back, so a feed ends only once its steps "
     "have run"),
    (0x0800A4E6, "94f82730", "bl", "abort_state", "mcb_auto_abort's load of the feed state, so it stops a feed in state 3"),
    (0x08009B48, "5c682174", "bl", "config_stepper_hook",
     "mcb_config_stepper's load of the MCB object, so it stops a running feed first"),
    (0x08009E86, "fef717fa", "bl", "auto_start_hook", "mcb_auto_start's sched_del_timer call, so it stops a running feed first"),
    (0x08009600, "fef7d0fe", "bl", "alloc_overflow",
     "move_alloc's Move queue overflow send, so it puts the saved interrupt mask back"),
    (0x0800D572, "bde83840", "b.w", "pwm_overflow",
     "queue_pwm_out's Move queue overflow exit, so it puts the saved interrupt mask back"),
]
COMMAND_TABLE = 0x0801121C  # entry n at COMMAND_TABLE + 16 * n
DEBUG_NOP = 0x08008215  # debug_nop handler (bx lr)
PARAMS_OID_BUFFER = 0x08011054  # [byte, buffer]
PARAMS_OID_STATUS_BUFFER = 0x080110B4  # [byte, byte, buffer]
ENCODERS = [(0x080102C8, 0x68, "fm17550_write_card_return -> fm17550_select_return"),
            (0x080102D8, 0x6A, "fm17550_read_fifo_return -> fm17550_transceive_return")]
DICTIONARY, DICTIONARY_BYTES = 0x080103F8, 3156
SHUTDOWN_FIX = {"offset": "0x10b6", "before": "0024", "after": "19e0",
                "description": "Shutdown fix: skip QIDI's MCB shutdown block that dereferences the NULL loop "
                               "pointer and re-enters shutdown: movs r4, #0 -> b.n 0x080090ec."}

COMMANDS_REMOVED = ["fm17550_write_card_cb oid=%c", "fm17550_read_fifo_cb oid=%c",
                    "fm17550_read_regs_cb oid=%c", "fm17550_init_cb oid=%c",
                    "sdio_set_speed oid=%c speed=%u", "sdio_read_data_buffer oid=%c offset=%u len=%c"]
SDIO_COMMANDS = (64, 60)  # sdio_set_speed, sdio_read_data_buffer: their bodies hold feed.c
COMMANDS_ADDED = {"fm17550_select oid=%c": 15, "fm17550_transceive oid=%c data=%*s": 17}
RESPONSES_REMOVED = ["fm17550_write_card_return oid=%c status=%c", "fm17550_read_fifo_return oid=%c data=%*s",
                     "fm17550_read_regs_return oid=%c data=%*s", "fm17550_init_return oid=%c"]
RESPONSES_ADDED = {"fm17550_select_return oid=%c status=%c data=%*s": -24,
                   "fm17550_transceive_return oid=%c status=%c data=%*s": -22}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def elf_text(path: Path, symbol: str) -> tuple[bytes, dict[str, int]]:
    """.text of a relocatable ELF object and its symbols' offsets, refusing relocations or a non-zero entry
    offset."""
    data = path.read_bytes()
    shoff, = struct.unpack_from("<I", data, 0x20)
    shentsize, shnum, shstrndx = struct.unpack_from("<HHH", data, 0x2E)
    sections = [struct.unpack_from("<IIIIIIIIII", data, shoff + i * shentsize) for i in range(shnum)]
    names_offset = sections[shstrndx][4]

    def name(section):
        return data[names_offset + section[0]:].split(b"\0", 1)[0].decode()

    by_name = {name(s): s for s in sections}
    if ".rel.text" in by_name or ".rela.text" in by_name:
        raise ValueError(f"{path.name}: code needs relocations; call QIDI routines by absolute address only")
    text = by_name[".text"]
    symtab, strtab = by_name[".symtab"], sections[by_name[".symtab"][6]]
    symbols = {}
    for offset in range(0, symtab[5], 16):
        st_name, st_value, _size, _info, _other, _shndx = struct.unpack_from("<IIIBBH", data, symtab[4] + offset)
        symbols[data[strtab[4] + st_name:].split(b"\0", 1)[0].decode()] = st_value & ~1
    if symbol not in symbols:
        raise ValueError(f"{path.name}: {symbol} not found")
    if symbols[symbol]:
        raise ValueError(f"{path.name}: {symbol} must start the section")
    return data[text[4]:text[4] + text[5]], symbols


def compile_handler(source: Path, symbol: str, workdir: Path) -> tuple[bytes, dict[str, int]]:
    obj = workdir / (source.stem + ".o")
    subprocess.run(["clang", *CLANG_FLAGS, "-c", str(source), "-o", str(obj)], check=True)
    return elf_text(obj, symbol)


def dictionary_json(stock: bytes) -> bytes:
    raw = stock[DICTIONARY - BASE:DICTIONARY - BASE + DICTIONARY_BYTES]
    data = json.loads(zlib.decompressobj().decompress(raw))
    for key in COMMANDS_REMOVED:
        del data["commands"][key]
    for key in RESPONSES_REMOVED:
        del data["responses"][key]
    data["commands"].update(COMMANDS_ADDED)
    data["responses"].update(RESPONSES_ADDED)
    data["version"] = PATCHED_VERSION
    return json.dumps(data, separators=(",", ":"), sort_keys=True).encode()


def movw_r3(value: int) -> bytes:
    """Thumb-2 movw r3, #value."""
    first = 0xF240 | ((value >> 11) & 1) << 10 | (value >> 12) & 0xF
    second = ((value >> 8) & 7) << 12 | 3 << 8 | value & 0xFF
    return struct.pack("<HH", first, second)


def thumb_bl(source: int, target: int) -> bytes:
    """Thumb-2 bl from SOURCE to TARGET."""
    offset = target - (source + 4)
    if offset & 1 or not -(1 << 24) <= offset < 1 << 24:
        raise ValueError(f"bl from {source:#x} cannot reach {target:#x}")
    s, imm10, imm11 = (offset >> 24) & 1, (offset >> 12) & 0x3FF, (offset >> 1) & 0x7FF
    j1, j2 = (~(offset >> 23) ^ s) & 1, (~(offset >> 22) ^ s) & 1
    return struct.pack("<HH", 0xF000 | s << 10 | imm10, 0xD000 | j1 << 13 | j2 << 11 | imm11)


def thumb_b_w(source: int, target: int) -> bytes:
    """Thumb-2 b.w from SOURCE to TARGET."""
    bl = thumb_bl(source, target)
    first, second = struct.unpack("<HH", bl)
    return struct.pack("<HH", first, second & ~0x4000)


def patch_entry(stock: bytes, address: int, after: bytes, description: str) -> dict:
    offset = address - BASE
    before = stock[offset:offset + len(after)]
    entry = {"offset": hex(offset)}
    if len(after) <= 32:
        entry["before"] = before.hex()
    else:
        entry["before_sha256"] = sha256(before)
    entry["after"] = after.hex()
    entry["description"] = description
    return entry


def build_manifest(stock: bytes, workdir: Path) -> dict:
    import zopfli.zlib

    if len(stock) != STOCK_SIZE or sha256(stock) != STOCK_SHA256:
        raise ValueError("Not QIDI's stock Box " + STOCK_VERSION + " image")
    patches = [SHUTDOWN_FIX]

    text = dictionary_json(stock)
    compressed = zopfli.zlib.compress(text, numiterations=100)
    length = len(compressed)
    if not (0x100 <= length <= DICTIONARY_BYTES):
        raise ValueError(f"Compressed dictionary is {length} bytes; it must fit the {DICTIONARY_BYTES}-byte slot")
    patches += [
        {"offset": "0x1528", "before": "40f65343", "after": movw_r3(length - 1).hex(),
         "description": f"identify: last valid offset for the new data dictionary length (movw r3, #0xc53 -> #{length - 1:#x})."},
        {"offset": "0x1534", "before": "40f65443", "after": movw_r3(length).hex(),
         "description": f"identify: new data dictionary length (movw r3, #0xc54 -> #{length:#x})."},
        {"offset": "0x153e", "before": "54", "after": f"{length & 0xFF:02x}",
         "description": f"identify: low byte of the new data dictionary length (rsb.w r2, r1, #0x54 -> #{length & 0xFF:#x})."},
    ]

    helpers = {}
    for source, start, end, symbol, old in CAVES:
        code, symbols = compile_handler(SOURCE_DIR / source, symbol, workdir)
        helpers.update({name: start + offset for name, offset in symbols.items()})
        size = end - start
        if len(code) > size:
            raise ValueError(f"{source}: {len(code)} bytes does not fit the {size}-byte handler body")
        patches.append(patch_entry(stock, start, code + bytes(size - len(code)),
                                   f"{symbol} ({len(code)} bytes from firmware/box-rfid/{source}, zero-filled) "
                                   f"in place of {old}."))

    for label, address, original, helper, what in ([("Reader wait", *site) for site in READER_WAIT]
                                                   + [("Tag read", *site) for site in READ_CARD]):
        if helper not in helpers:
            raise ValueError(f"{helper} is not compiled into a handler body")
        patch = patch_entry(stock, address, thumb_bl(address, helpers[helper]),
                            f"{label}: {what} -> bl {helper} ({helpers[helper]:#010x}).")
        if patch["before"] != original:
            raise ValueError(f"unexpected instruction at {address:#x}")
        patches.append(patch)

    for address, original, kind, helper, what in AUTOFEED:
        if helper not in helpers:
            raise ValueError(f"{helper} is not compiled into a handler body")
        encode = thumb_bl if kind == "bl" else thumb_b_w
        patch = patch_entry(stock, address, encode(address, helpers[helper]),
                            f"Auto-feed: {what} -> {kind} {helper} ({helpers[helper]:#010x}).")
        if patch["before"] != original:
            raise ValueError(f"unexpected instruction at {address:#x}")
        patches.append(patch)

    entry17 = COMMAND_TABLE + 16 * 17
    old17 = stock[entry17 - BASE:entry17 - BASE + 16]
    msgid, _nargs, flags, _nparams = struct.unpack_from("<HBBB", old17)
    new17 = struct.pack("<HBBB3xII", msgid, 3, flags, 2, PARAMS_OID_BUFFER, CAVES[1][1] | 1)
    patches.append(patch_entry(stock, entry17, new17,
                               "Command 17: fm17550_transceive oid=%c data=%*s (three argument words, "
                               "parameters [byte, buffer], handler fm17550_transceive_cb)."))
    for number in (18, 19):
        patches.append(patch_entry(stock, COMMAND_TABLE + 16 * number + 12, struct.pack("<I", DEBUG_NOP),
                                   f"Command {number}: handler -> debug_nop; its old body now holds fm17550_transceive_cb "
                                   "and the command is no longer in the data dictionary."))
    for number in SDIO_COMMANDS:
        patches.append(patch_entry(stock, COMMAND_TABLE + 16 * number + 12, struct.pack("<I", DEBUG_NOP),
                                   f"Command {number}: handler -> debug_nop; its old body now holds feed.c and the "
                                   "command is no longer in the data dictionary."))
    for address, msgid, what in ENCODERS:
        patches.append(patch_entry(stock, address, struct.pack("<HBBI", msgid, 0x40, 3, PARAMS_OID_STATUS_BUFFER),
                                   f"Response encoder {what}: oid=%c status=%c data=%*s, 64-byte maximum."))
    patches.append(patch_entry(stock, DICTIONARY, compressed + bytes(DICTIONARY_BYTES - length),
                               f"Data dictionary with version {PATCHED_VERSION}, fm17550_select and "
                               f"fm17550_transceive in place of QIDI's four FM17550 debug commands, without "
                               f"sdio_set_speed and sdio_read_data_buffer, otherwise "
                               f"identical JSON; zopfli (100 iterations) to {length} bytes, zero-filled to "
                               f"{DICTIONARY_BYTES}."))

    patched = bytearray(stock)
    for patch in patches:
        offset = int(patch["offset"], 16)
        after = bytes.fromhex(patch["after"])
        patched[offset:offset + len(after)] = after
    patches.sort(key=lambda p: int(p["offset"], 16))
    return {
        "schema_version": 1,
        "patch_id": PATCH_ID,
        "box": {
            "size": STOCK_SIZE, "load_address": hex(BASE), "stock_version": STOCK_VERSION,
            "patched_version": PATCHED_VERSION, "stock_sha256": STOCK_SHA256,
            "patched_sha256": sha256(bytes(patched)), "superseded": SUPERSEDED, "carried": CARRIED, "maker": MAKER,
            "patches": patches,
        },
        "bootloaders": BOOTLOADERS,
        "targets": TARGETS,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock-image", type=Path, required=True, help="QD_MAX4_BOX_02.03.01.21 application image")
    parser.add_argument("--check", action="store_true", help="fail if the committed manifest differs instead of writing it")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as workdir:
        manifest = build_manifest(args.stock_image.read_bytes(), Path(workdir))
    text = json.dumps(manifest, indent=2) + "\n"
    if args.check:
        if not OUTPUT.is_file() or OUTPUT.read_text() != text:
            print(f"{OUTPUT.relative_to(ROOT)} is out of date", file=sys.stderr)
            return 1
        print(f"{OUTPUT.relative_to(ROOT)} matches the sources")
        return 0
    OUTPUT.write_text(text)
    print(f"Wrote {OUTPUT.relative_to(ROOT)} (patched SHA-256 {manifest['box']['patched_sha256']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
