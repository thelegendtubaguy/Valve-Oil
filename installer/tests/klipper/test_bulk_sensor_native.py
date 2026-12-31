"""Valve Oil's Klipper decodes an LIS2DW's samples in vo_klippy.so, Valve Oil's Rust library, and gives clients the
same samples the stock Python path does.

On the Max 4 an LIS2DW streaming at 1600 Hz held about 0.2 of a core in Klippy's Python, and during resonance sweeps
Klippy saturated a core and the boards ran out of steps. With the library, serialqueue's thread hands each
`sensor_bulk_data` block to the library's ring without waking Python (a chelper "fastsink"), and one call a batch
decodes the ring (klipper/klippy/extras/bulk_sensor.py, NativeBulkRing).

The risks these tests guard:
- a sample that differs from stock, which would change every shaper and phase measurement
- a reader that registers both the fastsink and Python's handler, or neither, losing or doubling samples
- a fastsink left registered after Klippy disconnects, whose ring Python then frees under the serial thread
- Klippy failing to start where the library is missing or isn't for the printer, as on QIDI's own Klipper
- samples lost to a full ring with no sign to the operator

FakeNative stands in for the library, with its C ABI's semantics written in Python. The cross-check runs the real
library on the same blocks when VO_KLIPPY_LIB names a host build of it (rust/), and needs cffi."""
from __future__ import annotations

import array
import gc
import itertools
import json
import os
import random
import struct
import threading
import types
import unittest
from collections import deque
from unittest import mock

from installer.tests.helpers import REPO_ROOT, load_source, temp_path
from installer.tests.klipper_fakes import Reactor, load_extra, load_vo_klippy

KLIPPY = REPO_ROOT / "klipper/klippy"

msgproto = load_source("vo_test_bulk_msgproto", KLIPPY / "msgproto.py")
bulk_sensor = load_source("vo_test_bulk_sensor", KLIPPY / "extras/bulk_sensor.py", stand_ins={
    "chelper": types.ModuleType("chelper"), "vo_klippy": types.ModuleType("vo_klippy")})


def _load_extras():
    package = types.ModuleType("extras")
    package.__path__ = []
    package.bus = types.ModuleType("extras.bus")
    package.bulk_sensor = bulk_sensor
    stand_ins = {"extras": package, "extras.bus": package.bus, "extras.bulk_sensor": bulk_sensor}
    package.adxl345 = load_source("extras.adxl345", KLIPPY / "extras/adxl345.py", stand_ins=stand_ins)
    stand_ins["extras.adxl345"] = package.adxl345
    return package.adxl345, load_source("extras.lis2dw", KLIPPY / "extras/lis2dw.py", stand_ins=stand_ins)


adxl345, lis2dw = _load_extras()
accel_capture = load_extra("accel_capture")

SENSOR_BULK_DATA = "sensor_bulk_data oid=%c sequence=%hu data=%*s"
SENSOR_BULK_STATUS = ("sensor_bulk_status oid=%c clock=%u query_ticks=%u next_sequence=%hu buffered=%u"
                      " possible_overflows=%hu")
# sensor_bulk_data's id takes two bytes, as on the Max 4's THR
DICTIONARY = {"commands": {"query_lis2dw_status oid=%c": 90},
              "responses": {SENSOR_BULK_DATA: 113, SENSOR_BULK_STATUS: 114}, "config": {}, "version": "test"}
OID = 3
PREFIX = bytes([0x80, 0x71, OID])
CHIP_SMOOTH = 1600 * .1 * 2
AXES_MAP = adxl345.read_axes_map(
    types.SimpleNamespace(getlist=lambda name, default, count: ["y", "z", "-x"], error=ValueError),
    lis2dw.LIS2DW_SCALE, lis2dw.LIS2DW_SCALE, lis2dw.LIS2DW_SCALE)
FIRST_SEQUENCE = 65500  # wraps within a few batches


def message_parser():
    parser = msgproto.MessageParser()
    parser.process_identify(json.dumps(DICTIONARY).encode(), decompress=False)
    return parser


class Board:
    """An LIS2DW at 1600 Hz on its board: the sensor_bulk_data blocks and sensor_bulk_status replies Klipper's MCU code
    sends, 8 samples a block."""

    RATE = 1600.
    MCU_FREQ = 64e6

    def __init__(self, seed=1):
        self.msgparser = message_parser()
        self.response = self.msgparser.lookup_command(SENSOR_BULK_DATA)
        self.rng = random.Random(seed)
        self.sequence = FIRST_SEQUENCE
        self.block_seq = 0
        self.buffered = 0
        self.overflows = 0

    def emit(self, count):
        blocks = []
        for _ in range(count):
            data = struct.pack("<24h", *(self.rng.randint(-32768, 32767) for _ in range(24)))
            cmd = self.response.encode([OID, self.sequence & 0xffff, data])
            block = [msgproto.MESSAGE_MIN + len(cmd), (self.block_seq & msgproto.MESSAGE_SEQ_MASK) | msgproto.MESSAGE_DEST]
            block += cmd
            block += msgproto.crc16_ccitt(block)
            block.append(msgproto.MESSAGE_SYNC)
            block = bytes(block)
            assert self.msgparser.check_packet(block) == len(block)
            blocks.append(block)
            self.sequence += 1
            self.block_seq += 1
        if count:
            self.buffered = self.rng.randrange(8) * 6
        return blocks

    def status(self):
        taken = (self.sequence - FIRST_SEQUENCE) * 8 + self.buffered // 6
        return {"clock": int((1. + taken / self.RATE) * self.MCU_FREQ) & 0xffffffff,
                "query_ticks": 120 + (self.block_seq % 5) * 10, "next_sequence": self.sequence & 0xffff,
                "buffered": self.buffered, "possible_overflows": self.overflows}


class Printer:
    def __init__(self):
        self.handlers = {}

    def register_event_handler(self, event, callback):
        self.handlers.setdefault(event, []).append(callback)

    def send_event(self, event):
        for callback in self.handlers.get(event, []):
            callback()


class Mcu:
    """Klipper's MCU as FixedFreqReader and BulkDataQueue use it, on the board's link."""

    def __init__(self, board, serialqueue=True):
        self.board = board
        self.printer = Printer()
        self.sq = object() if serialqueue else None
        self._serial = types.SimpleNamespace(get_serialqueue=lambda: self.sq, get_msgparser=lambda: board.msgparser)
        self.responses = {}

    def get_printer(self):
        return self.printer

    def get_name(self):
        return "toolhead"

    def lookup_query_command(self, msgformat, respformat, oid=None, cq=None, is_async=False):
        return types.SimpleNamespace(send=lambda params: self.board.status())

    def register_serial_response(self, callback, msg, oid=None):
        self.responses[(msg.split()[0], oid)] = callback

    def clock32_to_clock64(self, clock):
        return clock

    def seconds_to_clock(self, seconds):
        return int(seconds * Board.MCU_FREQ)

    def clock_to_print_time(self, clock):
        return clock / Board.MCU_FREQ


class Address:
    """An address as chelper's FFI holds it."""

    def __init__(self, ctype, address):
        self.ctype, self.address = ctype, int(address)


class ChelperFFI:
    NULL = None

    def cast(self, ctype, address):
        return Address(ctype, address)

    def new(self, ctype, init):
        assert ctype == "uint8_t[]"
        return bytes(init)


class Fastsink:
    def __init__(self, sq, prefix, callback, ctx):
        self.sq, self.prefix, self.callback, self.ctx = sq, prefix, callback, ctx


class ChelperLib:
    """chelper's fastsink functions. Rig.receive is serialqueue's thread."""

    def __init__(self):
        self.sinks = []
        self.freed = []

    def serialqueue_add_fastsink(self, sq, prefix, prefix_len, callback, ctx):
        assert callback.ctype == "fastsink_cb" and ctx.ctype == "void *"
        sink = Fastsink(sq, bytes(prefix[:prefix_len]), callback.address, ctx.address)
        self.sinks.append(sink)
        return sink

    def serialqueue_free_fastsink(self, sq, sink):
        self.freed.append((sq, sink))
        self.sinks.remove(sink)


class FakeRing:
    def __init__(self, words):
        self.words = words
        self.frames = deque()
        self.slots = self.prefix_len = None
        self.dropped = 0


class FakeVoFFI:
    """vo_klippy's FFI, with addresses as handles into one table."""

    def __init__(self, handles):
        self.handles = handles

    def new(self, ctype, init=None):
        if ctype == "uint64_t[]":
            return FakeRing(init)
        if ctype == "double[]":
            return bytearray(8 * init)
        if ctype == "struct vo_bulk_decode_args *":
            return types.SimpleNamespace(axis_index=[0] * 3, axis_scale=[0.] * 3)
        if ctype == "struct vo_bulk_decode_result *":
            return types.SimpleNamespace(samples=0, frames=0, last_chip_clock=0)
        raise AssertionError(ctype)

    def cast(self, ctype, value):
        assert ctype == "uintptr_t"
        address = len(self.handles) + 1
        self.handles[address] = value
        return address

    def buffer(self, out, size):
        return memoryview(out)[:size]


class FakeVoLib:
    """vo_klippy.so's C ABI in Python. The ring keeps whole blocks and drops new ones when full, and decode works
    as pull_samples() and LIS2DW._convert_samples() do."""

    def __init__(self):
        self.inits = []
        self.clears = 0
        self.decodes = 0

    def vo_bulk_ring_bytes(self, slots):
        return 64 + 64 * slots

    def vo_bulk_ring_init(self, ring, size, slots, prefix_len):
        assert size <= 8 * ring.words
        self.inits.append((slots, prefix_len))
        ring.slots, ring.prefix_len = slots, prefix_len
        return 0

    def vo_bulk_ring_sink(self, ring, eventtime, data, length):
        if len(ring.frames) >= ring.slots:
            ring.dropped += 1
            return
        ring.frames.append(bytes(data[:length]))

    def vo_bulk_ring_clear(self, ring):
        self.clears += 1
        ring.frames.clear()

    def vo_bulk_ring_pending(self, ring):
        return len(ring.frames)

    def vo_bulk_ring_dropped(self, ring):
        return ring.dropped

    def vo_bulk_decode(self, ring, a, out, out_samples, r):
        self.decodes += 1
        count = frames = 0
        last = 0
        while ring.frames:
            block = ring.frames[0]
            pos = msgproto.MESSAGE_HEADER_SIZE + ring.prefix_len
            sequence, pos = msgproto.PT_uint16().parse(block, pos)
            data, pos = msgproto.PT_buffer().parse(block, pos)
            n = len(data) // a.bytes_per_sample
            if count + n > out_samples:
                break
            ring.frames.popleft()
            seq_diff = (sequence - a.last_sequence) & 0xffff
            seq_diff -= (seq_diff & 0x8000) << 1
            seq = a.last_sequence + seq_diff
            msg_cdiff = seq * a.samples_per_block - a.chip_base
            for i in range(n):
                raw = struct.unpack_from("<hhh", data, i * a.bytes_per_sample)
                values = [a.time_base + (msg_cdiff + i) * a.inv_freq]
                values += [raw[a.axis_index[j]] * a.axis_scale[j] for j in range(3)]
                if a.round6:
                    values = [round(v, 6) for v in values]
                struct.pack_into("dddd", out, 32 * count, *values)
                count += 1
                last = seq * a.samples_per_block + i
            frames += 1
        r.samples, r.frames, r.last_chip_clock = count, frames, last
        return 0


class FakeNative:
    def __init__(self):
        self.handles = {}
        self.ffi = FakeVoFFI(self.handles)
        self.lib = FakeVoLib()

    def call_sink(self, callback, ctx, eventtime, block):
        self.handles[callback](self.handles[ctx], eventtime, block, len(block))


class RealNative:
    """vo_klippy.so itself, its sink called at the address the reader registered, as serialqueue's thread calls it."""

    SINK = "void (*)(void *, double, uint8_t *, int32_t)"

    def __init__(self, loaded):
        self.ffi, self.lib = loaded

    def call_sink(self, callback, ctx, eventtime, block):
        ffi = self.ffi
        ffi.cast(self.SINK, callback)(ffi.cast("void *", ctx), eventtime, ffi.new("uint8_t[]", block), len(block))


class Rig:
    """One reader and its LIS2DW on their own link to the board."""

    def __init__(self, board, native=None, fmt="<hhh", chelper_lib=None, serialqueue=True):
        self.board = board
        self.mcu = Mcu(board, serialqueue)
        self.native = native
        self.chelper_lib = ChelperLib() if chelper_lib is None else chelper_lib
        vo = types.SimpleNamespace(get_lib=lambda: None if native is None else (native.ffi, native.lib))
        chelper = types.SimpleNamespace(get_ffi=lambda: (ChelperFFI(), self.chelper_lib))
        with mock.patch.object(bulk_sensor, "vo_klippy", vo), mock.patch.object(bulk_sensor, "chelper", chelper):
            self.reader = bulk_sensor.FixedFreqReader(self.mcu, CHIP_SMOOTH, fmt)
            self.reader.setup_query_command("query_lis2dw_status oid=%c", oid=OID, cq=None)
        self.chip = object.__new__(lis2dw.LIS2DW)
        self.chip.ffreader = self.reader
        self.chip.axes_map = AXES_MAP
        self.chip.last_error_count = 0

    def receive(self, block, eventtime=0.):
        """What serialqueue's thread does with a block. One a fastsink's prefix matches goes to its callback, and
        any other to serialhdl's handlers."""
        for sink in getattr(self.chelper_lib, "sinks", ()):
            if block[msgproto.MESSAGE_HEADER_SIZE:msgproto.MESSAGE_HEADER_SIZE + len(sink.prefix)] == sink.prefix:
                self.native.call_sink(sink.callback, sink.ctx, eventtime, block)
                return
        params = self.board.msgparser.parse(block)
        handler = self.mcu.responses.get((params["#name"], params.get("oid")))
        if handler is not None:
            handler(params)


def flat(rows):
    return array.array("d", itertools.chain.from_iterable(rows)).tobytes()


def compare_with_stock(test, native, mode, batches=10):
    """Feeds the same blocks to a reader on the Python path and one on `native`, and checks each batch is the same,
    bit for bit, through sequence wraparound and an empty batch."""
    board = Board()
    stock, rig = Rig(board), Rig(board, native)
    test.assertFalse(stock.reader.is_native())
    test.assertTrue(rig.reader.is_native())
    stock.reader.note_start()
    rig.reader.note_start()
    for k in range(batches):
        for block in board.emit(0 if k == 3 else 18 + k % 5):
            stock.receive(block)
            rig.receive(block)
        with test.subTest(mode=mode, batch=k):
            if mode == "lis2dw":
                expected = stock.chip._process_batch(0.)
                got = rig.chip._process_batch(0.)
                if not expected:
                    test.assertEqual(got, {})
                    continue
                test.assertEqual(got["samples"].tobytes(), flat(expected["data"]))
                test.assertEqual(flat(got["data"]), flat(expected["data"]))
                test.assertEqual(got["overflows"], expected["overflows"])
                test.assertEqual(got["errors"], expected["errors"])
            else:
                expected = stock.reader.pull_samples()
                got = rig.reader.pull_samples()
                test.assertEqual(got, expected)
                test.assertEqual([type(v) for s in got for v in s], [type(v) for s in expected for v in s])
                test.assertEqual(flat(got), flat(expected))
            test.assertEqual(rig.reader.clock_sync.last_chip_clock, stock.reader.clock_sync.last_chip_clock)
    test.assertGreater(board.sequence, 0x10000)


class NativeReaderTests(unittest.TestCase):
    def test_the_sensor_messages_go_to_the_ring_and_never_to_python(self):
        """The fastsink matches the response's id and the oid, and no Python handler is registered for them."""
        native = FakeNative()
        rig = Rig(Board(), native)
        self.assertEqual([sink.prefix for sink in rig.chelper_lib.sinks], [PREFIX])
        self.assertEqual(native.lib.inits, [(bulk_sensor.NATIVE_RING_SLOTS, len(PREFIX))])
        self.assertEqual(rig.mcu.responses, {})
        sink = rig.chelper_lib.sinks[0]
        self.assertIs(sink.sq, rig.mcu.sq)
        self.assertEqual(native.handles[sink.callback].__name__, "vo_bulk_ring_sink")
        self.assertIs(native.handles[sink.ctx], rig.reader.native.ring)
        rig.reader.note_start()
        for block in rig.board.emit(5):
            rig.receive(block)
        self.assertEqual(native.lib.vo_bulk_ring_pending(rig.reader.native.ring), 5)

    def test_samples_match_the_stock_python_path(self):
        """An LIS2DW's batches and the raw pull_samples() other chips use are stock's, through sequence wraparound."""
        for mode in ("lis2dw", "raw"):
            compare_with_stock(self, FakeNative(), mode)

    def test_lis2dw_data_and_samples_agree(self):
        """Stock clients read 'data' and Valve Oil's capture reads 'samples'; both are the same samples."""
        rig = Rig(Board(), FakeNative())
        rig.reader.note_start()
        for block in rig.board.emit(20):
            rig.receive(block)
        msg = rig.chip._process_batch(0.)
        self.assertEqual(len(msg["data"]), 160)
        self.assertEqual(msg["samples"].typecode, "d")
        self.assertEqual(flat(msg["data"]), msg["samples"].tobytes())
        self.assertTrue(all(len(sample) == 4 for sample in msg["data"]))

    def test_lis2dw_data_is_made_only_when_read(self):
        """A batch's 'data' tuples are made for the first client that reads them, once, and not for one that takes
        'samples' whole."""
        rig = Rig(Board(), FakeNative())
        rig.reader.note_start()
        for block in rig.board.emit(20):
            rig.receive(block)
        msg = rig.chip._process_batch(0.)
        self.assertFalse(dict.__contains__(msg, "data"))
        self.assertIn("data", msg)
        self.assertEqual(msg.get("samples").typecode, "d")
        self.assertFalse(dict.__contains__(msg, "data"))
        data = msg.get("data")
        self.assertIs(msg["data"], data)
        self.assertEqual(flat(data), msg["samples"].tobytes())
        self.assertIsNone(msg.get("absent"))
        with self.assertRaises(KeyError):
            msg["absent"]

    def test_an_api_client_gets_the_batch_as_stock_sends_it(self):
        """lis2dw/dump_lis2dw's clients get JSON: the batch's 'data', errors and overflows, and no array, which JSON
        can't carry and whose encoding error would shut Klipper down."""
        rig = Rig(Board(), FakeNative())
        rig.reader.note_start()
        for block in rig.board.emit(6):
            rig.receive(block)
        msg = rig.chip._process_batch(0.)
        sent = []
        connection = types.SimpleNamespace(is_closed=lambda: False, send=sent.append)
        request = types.SimpleNamespace(get_client_connection=lambda: connection,
                                        get_dict=lambda name, default: {"method": "lis2dw/dump_lis2dw"})
        client = bulk_sensor.BatchWebhooksClient(request)
        self.assertTrue(client.handle_batch(msg))
        params = json.loads(json.dumps(sent[0]))["params"]
        self.assertEqual(set(params), {"data", "errors", "overflows"})
        self.assertEqual(flat(tuple(sample) for sample in params["data"]), msg["samples"].tobytes())
        self.assertEqual((params["errors"], params["overflows"]), (msg["errors"], msg["overflows"]))
        self.assertEqual(sent[0]["method"], "lis2dw/dump_lis2dw")

    def test_start_end_and_pull_use_the_ring(self):
        """Starting and ending a measurement empty the ring, as they empty the Python queue, and a batch decodes once."""
        native = FakeNative()
        rig = Rig(Board(), native)
        ring = rig.reader.native.ring
        for block in rig.board.emit(4):
            rig.receive(block)
        rig.reader.note_start()
        self.assertEqual((native.lib.clears, len(ring.frames)), (1, 0))
        rig.chip._process_batch(0.)
        self.assertEqual(native.lib.decodes, 0)
        for block in rig.board.emit(30):
            rig.receive(block)
        rig.chip._process_batch(0.)
        self.assertEqual((native.lib.decodes, len(ring.frames)), (1, 0))
        for block in rig.board.emit(3):
            rig.receive(block)
        rig.reader.note_end()
        self.assertEqual((native.lib.clears, len(ring.frames)), (2, 0))

    def test_a_full_ring_counts_as_overflows(self):
        """Samples the ring had no room for show in 'overflows', as the chip's own overflows do, and in the log."""
        native = FakeNative()
        with mock.patch.object(bulk_sensor, "NATIVE_RING_SLOTS", 4):
            rig = Rig(Board(), native)
        rig.board.overflows = 1
        rig.reader.note_start()
        for block in rig.board.emit(6):
            rig.receive(block)
        with self.assertLogs(level="WARNING") as logs:
            msg = rig.chip._process_batch(0.)
        self.assertIn("2 messages dropped", "\n".join(logs.output))
        self.assertEqual(len(msg["data"]), 4 * 8)
        self.assertEqual(msg["overflows"], 1 + 2)
        rig.reader.note_start()
        self.assertEqual(rig.reader.get_last_overflows(), 1)

    def test_disconnect_frees_the_fastsink_once(self):
        """Klippy's disconnect unregisters the fastsink before the reader and its ring can be freed."""
        rig = Rig(Board(), FakeNative())
        sink = rig.chelper_lib.sinks[0]
        rig.mcu.printer.send_event("klippy:disconnect")
        rig.mcu.printer.send_event("klippy:disconnect")
        self.assertEqual(rig.chelper_lib.freed, [(rig.mcu.sq, sink)])
        self.assertEqual(rig.chelper_lib.sinks, [])

    def test_a_ring_still_registered_outlives_its_reader(self):
        """A restart after a disconnect that never reached free() can't free a ring the serial thread writes to."""
        rig = Rig(Board(), FakeNative())
        ring = rig.reader.native.ring
        del rig
        gc.collect()
        self.assertTrue(any(kept is ring for kept in bulk_sensor.UNFREED_RINGS))
        bulk_sensor.UNFREED_RINGS.clear()

    def test_the_python_path_reads_when_native_mode_cannot(self):
        """Without the library, for other sample formats, without chelper's fastsink, or before the link has a
        serialqueue, the reader takes the messages in Python as stock does."""
        cases = {
            "no library": dict(native=None),
            "big-endian samples": dict(native=FakeNative(), fmt=">hhh"),
            "c_helper.so without fastsinks": dict(native=FakeNative(), chelper_lib=types.SimpleNamespace()),
            "no serialqueue": dict(native=FakeNative(), serialqueue=False),
        }
        for name, kwargs in cases.items():
            with self.subTest(name):
                rig = Rig(Board(), **kwargs)
                self.assertFalse(rig.reader.is_native())
                self.assertEqual(list(rig.mcu.responses), [("sensor_bulk_data", OID)])
                self.assertEqual(getattr(rig.chelper_lib, "sinks", []), [])
                if kwargs.get("native") is not None and "fmt" in kwargs:
                    self.assertEqual(kwargs["native"].lib.inits, [])
                if kwargs.get("fmt") is None:
                    rig.reader.note_start()
                    for block in rig.board.emit(3):
                        rig.receive(block)
                    msg = rig.chip._process_batch(0.)
                    self.assertNotIn("samples", msg)
                    self.assertEqual(len(msg["data"]), 24)


class LoaderTests(unittest.TestCase):
    """vo_klippy.get_lib() never stops Klippy: QIDI's Klipper and a Mac have no printer build of the library."""

    def load(self, path):
        # A library that isn't there never reaches chelper, and one that isn't for this machine fails to open
        def dlopen(path):
            raise OSError("%s: not a library for this machine" % (path,))
        chelper = types.SimpleNamespace(get_declared_ffi=lambda: types.SimpleNamespace(dlopen=dlopen))
        module = load_source("vo_test_vo_klippy_loader", KLIPPY / "vo_klippy.py", stand_ins={"chelper": chelper})
        with mock.patch.dict(os.environ, {"VO_KLIPPY_LIB": str(path)}):
            with self.assertLogs(level="INFO") as logs:
                first = module.get_lib()
                second = module.get_lib()
        return first, second, logs.records

    def test_a_missing_library_gives_none_and_logs_once(self):
        first, second, records = self.load(temp_path("vo-klippy-") / "vo_klippy.so")
        self.assertIsNone(first)
        self.assertIsNone(second)
        self.assertEqual(len(records), 1)

    def test_a_library_that_does_not_load_gives_none(self):
        path = temp_path("vo-klippy-") / "vo_klippy.so"
        path.write_bytes(b"\x7fELF not for this machine")
        first, second, records = self.load(path)
        self.assertIsNone(first)
        self.assertIsNone(second)
        self.assertEqual(len(records), 1)


def _host_library():
    # scripts/check_vo_services.py sets VO_KLIPPY_LIB, and a cross-check it asks for can't pass by being skipped
    if not os.environ.get("VO_KLIPPY_LIB"):
        return None
    import cffi  # noqa: F401
    return load_vo_klippy("vo_test_vo_klippy_host")


HOST_LOADER = _host_library()


@unittest.skipIf(HOST_LOADER is None, "needs VO_KLIPPY_LIB naming a host build of vo_klippy and cffi")
class HostLibraryTests(unittest.TestCase):
    def test_the_library_decodes_as_the_stock_python_path(self):
        """vo_klippy.so's decode, axes map and rounding are stock's bit for bit, fed real sensor_bulk_data blocks."""
        loaded = HOST_LOADER.get_lib()
        self.assertIsNotNone(loaded, "VO_KLIPPY_LIB is set, so the library must load")
        for mode in ("lis2dw", "raw"):
            compare_with_stock(self, RealNative(loaded), mode, batches=16)

    def test_the_library_packs_the_live_view_as_struct_does(self):
        """Shake&Tune's live view gets each sample as Python's struct packs it, '<dfff', at the offset asked for."""
        loaded = HOST_LOADER.get_lib()
        rng = random.Random(5)
        samples = array.array("d")
        for i in range(400):
            samples.extend((1000. + i / 1600., rng.uniform(-2e5, 2e5), rng.uniform(-2e5, 2e5), rng.uniform(-1, 1)))
        expected = b"".join(struct.pack("<dfff", *samples[i:i + 4]) for i in range(0, len(samples), 4))
        buf = bytearray(b"\xaa" * (7 + len(expected) + 3))
        self.assertTrue(HOST_LOADER.pack_live(samples, buf, 7))
        self.assertEqual(bytes(buf[7:-3]), expected)
        self.assertEqual(bytes(buf[:7] + buf[-3:]), b"\xaa" * 10)
        # A buffer without room for them, or samples that aren't doubles, are refused and left alone.
        short = bytearray(len(expected) - 1)
        self.assertFalse(HOST_LOADER.pack_live(samples, short, 0))
        self.assertEqual(short, bytearray(len(expected) - 1))
        self.assertFalse(HOST_LOADER.pack_live(array.array("f", samples), bytearray(len(expected)), 0))
        self.assertIsNotNone(loaded)

    def test_clear_empties_the_ring(self):
        """Starting a measurement drops what the last one left in the ring, as stock drops its Python queue."""
        loaded = HOST_LOADER.get_lib()
        rig = Rig(Board(), RealNative(loaded))
        for block in rig.board.emit(5):
            rig.receive(block)
        ring = rig.reader.native
        self.assertEqual(ring.pending(), 5)
        rig.reader.note_start()
        self.assertEqual(ring.pending(), 0)


class CaptureTests(unittest.TestCase):
    """Valve Oil's capture takes an LIS2DW's 'samples' whole, and writes what it writes from 'data'."""

    def record(self, keys):
        toolhead = types.SimpleNamespace(last=0.)
        toolhead.get_last_move_time = lambda: toolhead.last
        printer = types.SimpleNamespace(get_reactor=lambda: None, lookup_object=lambda name: toolhead)
        clients = []
        chip = types.SimpleNamespace(batch_bulk=types.SimpleNamespace(add_client=clients.append))
        written = []
        capture = types.SimpleNamespace(samples=lambda name, values: written.append((name, bytes(values))))
        stream = accel_capture.Stream(printer, chip, capture)
        stream.start()
        for name, start, end in (("a", 1., 2.), ("b", 2.5, 3.5)):
            toolhead.last = start
            stream.begin(name)
            toolhead.last = end
            stream.end()
        rng = random.Random(2)
        t = .5
        while t < 4.:
            data = []
            for _ in range(160):
                data.append((t, rng.uniform(-1e4, 1e4), rng.uniform(-1e4, 1e4), rng.uniform(-1e4, 1e4)))
                t += 1. / 1600
            samples = array.array("d", itertools.chain.from_iterable(data))
            if "native" in keys:
                msg = bulk_sensor.NativeBatch(samples=samples, errors=0, overflows=0)
                self.batches.append(msg)
            else:
                msg = {"errors": 0, "overflows": 0}
            if "data" in keys:
                msg["data"] = data
            if "samples" in keys:
                msg["samples"] = samples
            for client in clients:
                client(msg)
        return written, stream.counts

    def test_samples_write_the_same_capture_as_data(self):
        expected = self.record({"data"})
        self.assertEqual({name for name, _ in expected[0]}, {"a", "b"})
        for keys in ({"data", "samples"}, {"samples"}, {"native"}):
            with self.subTest(keys=sorted(keys)):
                self.batches = []
                self.assertEqual(self.record(keys), expected)
                # The capture never has an LIS2DW's batch made into tuples.
                self.assertFalse(any(dict.__contains__(msg, "data") for msg in self.batches))


def _record(header, payload=b""):
    return json.dumps(header, separators=(",", ":")).encode() + b"\n" + payload


class CaptureFileTests(unittest.TestCase):
    """Capture files are written off Klipper's main loop, record for record as Shake&Tune's format has them."""

    def batches(self):
        rng = random.Random(3)
        for name in ("x", 'é "quoted"', "x"):
            yield name, array.array("d", (rng.uniform(-1e4, 1e4) for _ in range(4 * rng.randint(1, 900))))

    def test_a_capture_holds_its_records_in_order(self):
        path = temp_path("vo-capture-") / "a.vost"
        capture = accel_capture.Capture(str(path), "tool", {"axis": "x"}, "fmt", 1)
        expected = b""
        for name, values in self.batches():
            capture.samples(name, values)
            expected += _record({"m": name, "n": len(values) // 4}, values.tobytes())
        capture.samples("x", array.array("d"))
        capture.cruise("x", 1.5, 2.5)
        capture.rest("x", [(0., 1.), (3., 4.)])
        capture.finish()
        expected += _record({"m": "x", "cruise": [1.5, 2.5]}) + _record({"m": "x", "rest": [[0., 1.], [3., 4.]]})
        expected += _record({"end": True})
        written = path.read_bytes()
        first, rest = written.split(b"\n", 1)
        self.assertEqual(json.loads(first)["params"], {"axis": "x"})
        self.assertEqual(rest, expected)
        self.assertTrue(capture.finished)

    def test_parameters_known_after_the_samples_go_in_the_last_record(self):
        """The samples are written once, as they come, and never read back on Klipper's main loop to put the parameters
        before them."""
        path = temp_path("vo-capture-") / "run.vopc"
        capture = accel_capture.Capture(str(path), "tool", {}, "fmt", 1)
        expected = b""
        for name, values in self.batches():
            capture.samples(name, values)
            expected += _record({"m": name, "n": len(values) // 4}, values.tobytes())
        with mock.patch("builtins.open", side_effect=AssertionError("a file was opened on the main loop")):
            capture.finish({"run": 1})
        self.assertEqual(path.read_bytes().split(b"\n", 1)[1],
                         expected + _record({"end": True, "params": {"run": 1}}))
        self.assertEqual(os.listdir(path.parent), ["run.vopc"])

    def test_two_seconds_of_batches_wait_for_the_disk_without_holding_the_main_loop(self):
        """An accelerometer gives a batch every 0.1 s, and Klipper has about 2 s of steps queued during a test."""
        release = threading.Event()
        path = temp_path("vo-capture-") / "a.vost"
        capture = accel_capture.Capture(str(path), "tool", {}, "fmt", 1)
        self.addCleanup(capture.discard)
        self.addCleanup(release.set)
        write = capture.writer.file.write

        class Stalled:
            def write(self, data):
                release.wait(10)
                return write(data)

            def close(self, close=capture.writer.file.close):
                close()
        capture.writer.file = Stalled()

        def record():
            for _ in range(20):
                capture.samples("x", array.array("d", [0.] * 640))
        thread = threading.Thread(target=record, daemon=True)
        thread.start()
        thread.join(5)
        self.assertFalse(thread.is_alive(), "Klipper's main loop waited for the disk")

    def test_an_analysis_that_ends_soon_is_seen_soon_and_one_that_hangs_is_ended(self):
        """A calibration waits for hundreds of analyses, and each wait past an analysis's end is lost time."""
        for lasts, seen, ended in ((.05, .07, True), (.3, .32, True), (3., 3.2, True), (100., 30.2, False)):
            with self.subTest(lasts=lasts):
                reactor = Reactor()
                reactor.on_pause = lambda waketime: setattr(reactor, "now", waketime)
                start, killed = reactor.now, []
                process = types.SimpleNamespace(poll=lambda: 0 if reactor.now >= start + lasts else None,
                                                kill=lambda: killed.append(1), wait=lambda: None)
                self.assertEqual(accel_capture.wait_for_analysis(reactor, process, 30.), ended)
                self.assertLessEqual(reactor.now - start, seen + 1e-6)
                self.assertEqual(len(killed), 0 if ended else 1)

    def test_a_write_error_fails_the_capture_when_it_finishes(self):
        """The disk filling mid-measurement fails the test at its end, and the capture is removed."""
        path = temp_path("vo-capture-") / "a.vost"
        capture = accel_capture.Capture(str(path), "tool", {}, "fmt", 1)
        real = capture.writer.file
        writes = []

        class Full:
            def write(self, data):
                writes.append(data)
                raise OSError(28, "No space left on device")

            def close(self):
                real.close()

        capture.writer.file = Full()
        for name, values in self.batches():
            capture.samples(name, values)
        with self.assertRaisesRegex(OSError, "No space"):
            capture.finish()
        self.assertEqual(len(writes), 1)
        capture.discard()
        self.assertEqual(os.listdir(path.parent), [])

    def test_discarding_closes_and_removes_the_capture(self):
        path = temp_path("vo-capture-") / "a.vost"
        capture = accel_capture.Capture(str(path), "tool", {}, "fmt", 1)
        for name, values in self.batches():
            capture.samples(name, values)
        capture.discard()
        self.assertTrue(capture.writer.file.closed)
        self.assertEqual(os.listdir(path.parent), [])


if __name__ == "__main__":
    unittest.main()
