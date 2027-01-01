"""A QIDI Box's tag readers, the tags at them, and the Box's serial link, for the unit tests and the flow tests'
simulated Box (gcode_flow/box_hardware.py) alike.

A Reader answers fm17550_select and fm17550_transceive as the Valve Oil Box firmware does (firmware/box-rfid/), and
fm17550_read_card_cb as QIDI's firmware does or, with the Valve Oil firmware's fix, as that one does
(openspec/observations/qidi-box/mcu-firmware.md, "RFID"). A tag answers as an NTAG or a MIFARE Classic 1K does.

A Link carries Klipper's messages to the readers and back. It has the parts of serialhdl's SerialReader that Klipper's
own query commands use, and chelper's functions that vo_klippy.so takes a reply from and sends the next command with
(SerialFfi). How long an exchange takes isn't measured. The times here keep to what firmware/BOX_FIRMWARE.md says of
the longest."""
from __future__ import annotations

import itertools
import json
import os
import types
from types import SimpleNamespace

from installer.tests import klipper_fakes
from installer.tests.helpers import load_source
from installer.tests.klipper import box_sensor

SELECT, SELECT_REPLY = "fm17550_select oid=%c", "fm17550_select_return oid=%c status=%c data=%*s"
TRANSCEIVE = "fm17550_transceive oid=%c data=%*s"
TRANSCEIVE_REPLY = "fm17550_transceive_return oid=%c status=%c data=%*s"
READ_CARD, READ_CARD_REPLY = "fm17550_read_card_cb oid=%c", "fm17550_read_card_return oid=%c status=%c data=%*s"
COMMANDS = {SELECT: 90, TRANSCEIVE: 91, READ_CARD: 92}
REPLIES = {SELECT_REPLY: 100, TRANSCEIVE_REPLY: 101, READ_CARD_REPLY: 102}
# One way over USB.
LINK_TIME = .001
# A reader's exchange with a tag, the wake-up no tag answers, and a tag's own write of a page.
EXCHANGE_TIME, EMPTY_TIME, WRITE_TIME = .003, .002, .008
# How long a reader that stopped answering holds the Valve Oil Box firmware (firmware/BOX_FIRMWARE.md).
SILENT_TIME = .2
DEFAULT_KEY = b"\xff" * 6


def dictionary(valve_oil=True):
    """The Box's reader messages, with the Valve Oil firmware's or without."""
    commands, replies = dict(COMMANDS), dict(REPLIES)
    if not valve_oil:
        commands, replies = {READ_CARD: commands[READ_CARD]}, {READ_CARD_REPLY: replies[READ_CARD_REPLY]}
    # Klipper's SPI helper, which the readers' bus is set up with, looks these up
    commands.update({"spi_send oid=%c data=%*s": 60, "spi_transfer oid=%c data=%*s": 61})
    replies["spi_transfer_response oid=%c response=%*s"] = 62
    return {"commands": commands, "responses": replies, "config": {}, "version": "test"}


class Tag:
    """KEYS has the key A of each of a MIFARE Classic tag's sectors."""

    def __init__(self, kind, memory=b"", key=DEFAULT_KEY, block4=bytes(16), blocks=None, keys=None, uid=None):
        self.kind = kind
        self.uid = uid or (bytes.fromhex("04a1b2c3d4e5f6") if kind == "ntag" else bytes.fromhex("c0ffee42"))
        self.memory = bytearray(memory.ljust(180, b"\0"))  # an NTAG213's 45 pages, or an NTAG215's 135
        self.blocks = {4: bytearray(block4), **(blocks or {})}
        self.sector_keys = list(keys or [key] * 16)

    @property
    def sak(self):
        return 0x08 if self.kind == "classic" else 0x00

    def select_answer(self):
        """ATQA, each cascade level's four UID bytes and their check byte, and each level's SAK."""
        with_check = lambda part: part + bytes([part[0] ^ part[1] ^ part[2] ^ part[3]])
        if len(self.uid) == 4:
            return b"\x04\x00" + with_check(self.uid) + bytes(10) + bytes([self.sak, 0, 0])
        parts = with_check(b"\x88" + self.uid[:3]) + with_check(self.uid[3:])
        # 0x04 says that another level comes, and the last SAK is the tag's own.
        return b"\x44\x00" + parts + bytes(5) + bytes([0x04, self.sak, 0])


class Reader:
    """One FM17550 with the tag at it now. AT, when set, gives that tag for each select. FAULT is what is wrong with it:
    "missing" for one that doesn't answer the Box, or "silent" for one that stops answering."""

    def __init__(self, tag=None, valve_oil=True):
        self.tag, self.valve_oil = tag, valve_oil
        self.at = None
        self.crypto, self.halted, self.log, self.lost_after = False, False, [], None
        self.pending = None
        # With drops, the tag the last select left active ignores the next one, as real tags do (Plus 5, 2026-12-26).
        self.drops, self.active = False, None
        self.fault = None
        # What QIDI's read answers from: the bytes of the last block it read.
        self.buffer = bytes(16)

    def _look(self):
        if self.at is not None:
            self.tag = self.at()
        return self.tag

    def select(self, args=None):
        self._look()
        if self.fault == "missing":
            return {"status": 2, "data": bytes(20)}
        if self.fault == "silent":
            return {"status": 0, "data": bytes(20)}
        dropped = self.drops and self.tag is not None and self.active is self.tag
        self.active = None if dropped else self.tag
        if dropped:
            return {"status": 0, "data": bytes(20)}
        self.crypto = self.halted = False
        self.pending = None
        if self.tag is None:
            return {"status": 0, "data": bytes(20)}
        return {"status": 1, "data": self.tag.select_answer()}

    def transceive(self, args):
        """ARGS is the oid and the data: the reader's command, a timeout, and the frame."""
        command, frame = args[1][0], bytes(args[1][2:])
        self.log.append(frame)
        tag = self.tag

        def reply(data=b"", ok=True, bits=None):
            bits = len(data) * 8 if bits is None else bits
            return {"status": 1 if ok else 0,
                    "data": bytes([0 if ok else 0x20, 0x08 if self.crypto else 0, bits & 0xFF, bits >> 8]) + data}

        if self.fault or tag is None or self.halted or self.lost_after is not None and len(self.log) > self.lost_after:
            return reply(ok=False)
        if command == 0x0E:
            # A refused login leaves the tag silent until it is selected again. The frame names the last cascade
            # level's four UID bytes, which is all of a four-byte UID.
            self.crypto = (tag.kind == "classic" and frame[0] in (0x60, 0x61)
                           and frame[2:8] == tag.sector_keys[frame[1] // 4] and frame[8:12] == tag.uid[-4:])
            self.halted = not self.crypto
            if self.halted:
                self.active = None  # idle, so it answers the next select
            return reply(ok=self.crypto)
        # A tag's four bits, whose missing CRC sets the reader's CRCErr flag (Plus 5, 2026-11-16).
        ack = {"status": 0, "data": bytes([0x04, 0x08 if self.crypto else 0, 4, 0, 0x0A])}
        if self.crypto and self.pending is not None:
            tag.blocks[self.pending], self.pending = bytearray(frame), None
            return ack
        if self.crypto and frame[0] == 0xA0:
            self.pending = frame[1]
            return ack
        if tag.kind == "ntag":
            size = len(tag.memory)
            if frame[0] in (0xA2, 0x30) and frame[1] * 4 >= size:
                return reply(ok=False)  # past the last page: a NAK
            if frame[0] == 0xA2:
                tag.memory[frame[1] * 4:frame[1] * 4 + 4] = frame[2:6]
                return ack
            if frame == b"\x60":
                return reply(bytes.fromhex("0053040201000f03" if size == 180 else "0053040201001103"))
            if frame[0] == 0x30:
                start = frame[1] * 4
                return reply(bytes(tag.memory[(start + i) % size] for i in range(16)))
        elif self.crypto and frame[0] == 0x30:
            return reply(bytes(tag.blocks.get(frame[1], bytes(16))))
        return reply(ok=False)

    def read_card(self, args=None):
        """QIDI's own read: block 4 with the default key. QIDI's firmware answers a tag it can't open with whatever its
        last read left, which the Valve Oil firmware answers as no tag."""
        tag = self._look()
        if self.fault == "missing":
            return {"status": 2, "data": bytes(16)}
        if tag is None or self.fault:
            self.buffer = bytes(16)
            return {"status": 0, "data": self.buffer}
        opens = tag.kind == "classic" and tag.sector_keys[1] == DEFAULT_KEY
        if opens and self.lost_after is None:
            self.buffer = bytes(tag.blocks.get(4, bytes(16)))
        elif self.valve_oil:
            self.buffer = bytes(16)
            return {"status": 0, "data": self.buffer}
        return {"status": 1, "data": self.buffer}

    def answer(self, name, args):
        """The answer to a command by its name, and how long it takes."""
        if name == "fm17550_select":
            answer = self.select(args)
        elif name == "fm17550_transceive":
            answer = self.transceive(args)
        else:
            answer = self.read_card(args)
        if self.fault == "silent":
            return answer, SILENT_TIME
        if name == "fm17550_transceive":
            return answer, WRITE_TIME if args[1][1] == 10 else EXCHANGE_TIME
        exchanges = 3 if name == "fm17550_select" else 6
        return answer, exchanges * EXCHANGE_TIME if answer["status"] == 1 else EMPTY_TIME


class Link:
    """A Box's board on its USB link, for the messages of its readers. READERS has each Reader by its oid, and SCHEDULE
    runs a function at a time of REACTOR's. SENT has each command as (time, oid, name, its data or None)."""

    def __init__(self, reactor, valve_oil=True):
        self.reactor, self.msgproto = reactor, box_sensor.msgproto
        self.parser = self.msgproto.MessageParser()
        self.parser.process_identify(json.dumps(dictionary(valve_oil)).encode(), decompress=False)
        self.readers = {}
        self.sent, self.handlers, self.sinks = [], {}, []
        self.sequence = itertools.count()
        # The board's own time: a command waits for the one before.
        self.free_at = 0.
        # Unplugged, or shut down so it answers nothing.
        self.gone = self.shut_down = False
        # How many of the next replies the board drops, as with a full USB buffer.
        self.drop = 0

    # serialhdl's SerialReader, as Klipper's commands use it
    def get_reactor(self):
        return self.reactor

    def get_msgparser(self):
        return self.parser

    def get_serialqueue(self):
        return self.handle

    def get_default_command_queue(self):
        return None

    def register_response(self, callback, name, oid=None):
        if callback is None:
            self.handlers.pop((name, oid), None)
        else:
            self.handlers[name, oid] = callback

    def raw_send(self, cmd, minclock, reqclock, cmd_queue):
        self.send(bytes(cmd))

    def raw_send_wait_ack(self, cmd, minclock, reqclock, cmd_queue):
        acknowledged = self.reactor.completion()
        self.send(bytes(cmd), acknowledged)
        if acknowledged.wait() is None:
            raise self.error("No communication with MCU")

    error = box_sensor.serialhdl.error

    # The board
    def send(self, cmd, acknowledged=None):
        block = [self.msgproto.MESSAGE_MIN + len(cmd), self.msgproto.MESSAGE_DEST, *cmd, 0, 0,
                 self.msgproto.MESSAGE_SYNC]
        params = self.parser.parse(bytes(block))
        data = params.get("data")
        now = self.reactor.monotonic()
        self.sent.append((now, params["oid"], params["#name"], None if data is None else bytes(data)))
        if self.gone:
            return
        begins = max(now + LINK_TIME, self.free_at)
        reader = self.readers.get(params["oid"])
        answered = reader is not None and not self.shut_down

        def run(eventtime):
            # What the reader finds is there when it looks.
            answer, takes = reader.answer(params["#name"], [params["oid"], bytes(data or b"")]) if answered \
                else (None, 0.)
            self.free_at = eventtime + takes
            self.reactor.register_callback(lambda eventtime: self.arrive(params, answer, acknowledged),
                                           eventtime + takes + LINK_TIME)
        self.free_at = begins
        self.reactor.register_callback(run, begins)

    def arrive(self, params, answer, acknowledged):
        """The board's reply and its acknowledgement of the command, in one USB packet."""
        if self.gone:
            return
        if answer is not None and self.drop:
            self.drop -= 1
        elif answer is not None:
            name = next(reply for reply in REPLIES if reply.startswith(params["#name"].replace("_cb", "") + "_return"))
            self.receive(self.parser.lookup_command(name).encode([params["oid"], answer["status"], answer["data"]]))
        if acknowledged is not None:
            acknowledged.complete({})

    def receive(self, message):
        block = [self.msgproto.MESSAGE_MIN + len(message),
                 self.msgproto.MESSAGE_DEST | next(self.sequence) % 16, *message]
        block += [*self.msgproto.crc16_ccitt(block), self.msgproto.MESSAGE_SYNC]
        block = bytes(block)
        for sink in self.sinks:
            if block[2:2 + len(sink.prefix)] == sink.prefix:
                return sink.call(self.reactor.monotonic(), block)
        params = self.parser.parse(block)
        handler = self.handlers.get((params["#name"], params["oid"]))
        if handler is not None:
            handler(params)


class SerialFfi:
    """chelper's FFI and the serialqueue functions vo_klippy.so works with, on a Link in place of a serialqueue. FFI is
    one with chelper's declarations, and the library's functions are called at their addresses, as serialqueue's thread
    calls them."""

    def __init__(self, ffi):
        self.ffi, self.NULL, self.cast, self.new = ffi, ffi.NULL, ffi.cast, ffi.new
        self.handles = []

        def send(serialqueue, command_queue, message, length, min_clock, req_clock, notify_id):
            ffi.from_handle(ffi.cast("void *", serialqueue)).send(bytes(ffi.buffer(message, length)))
        self.serialqueue_send = ffi.callback(
            "void(struct serialqueue *, struct command_queue *, uint8_t *, int, uint64_t, uint64_t, uint64_t)", send)

    def attach(self, link):
        """Gives LINK a handle, which stands for its serialqueue."""
        link.handle = self.ffi.new_handle(link)
        self.handles.append(link.handle)
        return link

    def get_ffi(self):
        return self, self

    def serialqueue_add_fastsink(self, serialqueue, prefix, prefix_len, sink, memory):
        link = self.ffi.from_handle(serialqueue)

        def call(now, block):
            sink(memory, now, self.ffi.new("uint8_t[]", block), len(block))
        entry = SimpleNamespace(prefix=bytes(self.ffi.buffer(prefix, prefix_len)), call=call)
        link.sinks.append(entry)
        return entry

    def serialqueue_free_fastsink(self, serialqueue, entry):
        self.ffi.from_handle(serialqueue).sinks.remove(entry)


class Board(box_sensor.Board):
    """The Box's board as Klipper's MCU, for its readers."""

    def __init__(self, printer, name, link):
        self.printer, self._serial, self.name = printer, link, name
        self.configured, self.oids = [], itertools.count()

    def get_name(self):
        return self.name

    def alloc_command_queue(self):
        # A pointer to one, which the link does without
        return 1

    def get_enumerations(self):
        return {"spi_bus": {"spi2": 0}}


def load_module(library=True):
    """Klipper's box_rfid with a host build of vo_klippy.so, and the SerialFfi it works with. With no VO_KLIPPY_LIB, or
    without LIBRARY, the module is as on a Klipper without vo_klippy.so, and the SerialFfi is None."""
    package = types.ModuleType("vo_test_box_reader")
    package.__path__ = []
    names = {**box_sensor._names, "vo_test_box_reader": package}
    serial = None
    if library and os.environ.get("VO_KLIPPY_LIB"):
        vo_klippy = klipper_fakes.load_vo_klippy("vo_test_box_reader_vo_klippy")
        assert vo_klippy.get_lib() is not None, "VO_KLIPPY_LIB is set, so the library must load"
        serial = names["chelper"] = SerialFfi(vo_klippy.get_lib()[0])
    else:
        vo_klippy = klipper_fakes.vo_klippy_without_library()
    names["vo_klippy"] = vo_klippy
    for name in ("bus", "bulk_sensor", "box_rfid"):
        module = load_source(f"vo_test_box_reader.{name}", box_sensor.KLIPPY / f"extras/{name}.py", stand_ins=names)
        setattr(package, name, module)
        names[f"vo_test_box_reader.{name}"] = module
    return package.box_rfid, serial
