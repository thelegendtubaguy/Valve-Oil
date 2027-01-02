"""The boards Klippy talks to in the load cell tests, on one virtual clock.

The toolhead board is the image the printers run, firmware/thr-open, emulated by scripts/check_open_thr_firmware.py with
a modelled CS1237 on its pins, so every load cell command is answered by the code that answers it on a printer. The
mainboard is a model of what a Klipper board does with steppers and trigger syncs (Klipper's src/trsync.c and
src/stepper.c). Its steps are Klippy's own, read from the C helper's step history, so the nozzle is where the steps
Klippy sent put it, and stays where a trigger stopped it.

Each host connection releases messages as chelper's serialqueue does: in order within a command queue, no earlier than
a message's minimum clock, and no earlier than 0.25 s before the clock it is needed at. What isn't modelled is several
messages sharing a block and retransmission.
"""
from __future__ import annotations

import heapq
import itertools
import json
import sys
import zlib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
THR_IMAGE = next(REPO_ROOT.glob("firmware/thr-open/open-valve-oil.*.bin"))
REQUEST_AHEAD = .250        # serialqueue.c's MIN_REQTIME_DELTA
BYTE_TIME = 10 / 500_000    # Both boards' serial ports run at 500,000 baud
HOST_DELAY = .0002          # From the wire to Klippy and back, a host's scheduling
SLICE = .0005               # The most virtual time the boards run between looks at what they sent
RECEIVE_WINDOW = 192 - 64
MAIN_FREQUENCY = 168_000_000

REASON_HIT, REASON_HOST, REASON_PAST_END, REASON_TIMEOUT = 1, 2, 3, 4


def _emulator():
    """scripts/check_open_thr_firmware.py. It puts the repository's Klipper ahead on the path for its own import of
    msgproto, which is the tree's here."""
    import msgproto  # noqa: F401

    path = list(sys.path)
    from scripts import check_open_thr_firmware

    sys.path[:] = path
    return check_open_thr_firmware


class World:
    """The virtual clock, and the boards that live on it."""

    def __init__(self):
        self.now = 1000.
        self.links = []
        self._events, self._order = [], itertools.count()

    def at(self, when, action):
        """Run an action at a virtual time, between looks at the boards."""
        heapq.heappush(self._events, (when, next(self._order), action))

    def advance(self, until) -> bool:
        """Run the boards until a time, or until one says something to the host. Whether it did."""
        while True:
            for link in self.links:
                link.transmit(self.now)
            step = min(until, self.now + SLICE, *(link.next_event() for link in self.links),
                       *(event[0] for event in self._events[:1]))
            self.now = max(self.now, step)
            while self._events and self._events[0][0] <= self.now:
                heapq.heappop(self._events)[2]()
            heard = False
            for link in self.links:
                heard = link.run(self.now) or heard
            if heard:
                return True
            if self.now >= until:
                return False


class _Pending:
    def __init__(self, data, minclock, reqclock, notify):
        self.data, self.minclock, self.reqclock, self.notify = data, minclock, reqclock, notify


class Link:
    """One board's serial connection, from Klippy's side. `host` takes what the board says: received(block, sent_time,
    receive_time) and acknowledged(notify, sent_time, receive_time)."""

    def __init__(self, world, board):
        self.world, self.board = world, board
        self.log = []                   # Every command sent: (time it reached the board, its text)
        self.watchers = []              # Called with each command's name and parameters as it reaches the board
        self.cut = False                # The cable is out
        self.drop = lambda name: False  # Loses the replies it says yes to
        self.rewrite = {}               # Changes a reply's parameters: {its name: a function of them}
        self.disconnect()
        world.links.append(self)

    def disconnect(self):
        self.host, self.queues, self.clock = None, {}, None
        self.wire, self.unacked, self.notify = [], [], []
        self.idle = 0.
        self.send_seq = self.receive_seq = 1
        self.sent_time = 0.

    def connect(self, host):
        self.disconnect()
        self.host = host
        # serialqueue.c learns the board's sequence number from the first reply
        self.send_seq = self.receive_seq = 16 + self.board.connected()

    # What the host sends

    def send(self, queue, data, minclock, reqclock, notify):
        self.queues.setdefault(queue, []).append(_Pending(bytes(data), minclock, max(reqclock, minclock), notify))

    def set_clock(self, frequency, time, clock):
        self.clock = (frequency, time, clock)

    def _time_of(self, clock):
        frequency, time, base = self.clock
        return time + (clock - base) / frequency

    def _release_time(self, message):
        if self.clock is None or not message.reqclock:
            return 0.
        return max(self._time_of(message.minclock) if message.minclock else 0.,
                   self._time_of(message.reqclock) - REQUEST_AHEAD)

    def _heads(self):
        return [(self._release_time(queue[0]), index, queue) for index, queue in enumerate(self.queues.values()) if queue]

    def transmit(self, now):
        """Put every message that is due on the wire, the one needed soonest first."""
        while True:
            due = [(queue[0].reqclock, index, queue) for when, index, queue in self._heads() if when <= now]
            if not due:
                return
            _, _, queue = min(due, key=lambda item: item[:2])
            size = len(queue[0].data) + 5
            if self.unacked and sum(entry[1] for entry in self.unacked) + size > RECEIVE_WINDOW and not self.cut:
                return
            message = queue.pop(0)
            self.idle = max(self.idle, now) + size * BYTE_TIME
            self.wire.append((self.idle + HOST_DELAY, self.send_seq, message, now))
            self.unacked.append((self.send_seq, size, now))
            if message.notify is not None:
                self.notify.append((self.send_seq, message.notify))
            self.send_seq += 1

    def next_event(self):
        times = [when for when, _, _ in self._heads() if when > self.world.now]
        times += [entry[0] for entry in self.wire[:1]]
        return min([*times, self.board.next_event()])

    # What the board says

    def run(self, now) -> bool:
        self.board.run(now)
        while self.wire and self.wire[0][0] <= now:
            _, sequence, message, _ = self.wire.pop(0)
            if not self.cut:
                for name, params, text in self.board.receive(sequence, message.data):
                    self.log.append((now, text))
                    for watcher in list(self.watchers):
                        watcher(name, params)
        heard = False
        for block in self.board.said():
            if self.cut or self.host is None:
                continue
            heard = self._hear(block, now) or heard
        return heard

    def _hear(self, block, now) -> bool:
        """What serialqueue.c's handle_message does with a block."""
        sequence = self.receive_seq + ((block[1] - self.receive_seq) & 15)
        while self.unacked and self.unacked[0][0] < sequence:
            self.sent_time = self.unacked.pop(0)[2]
        self.receive_seq = max(self.receive_seq, sequence)
        wake = sequence - 1 - (len(block) > 5)
        while self.notify and self.notify[0][0] <= wake:
            self.host.acknowledged(self.notify.pop(0)[1], self.sent_time, now)
        if len(block) > 5:
            name = self.host.name_of(block)
            if self.drop(name):
                return True
            if name in self.rewrite:
                block = self.host.rewritten(block, self.rewrite[name])
            self.host.received(block, self.sent_time, now)
        return True


class ToolheadBoard:
    """The open toolhead image on its emulated chip, with what the load cell reads given by `counts(time)`."""

    frequency = 72_000_000

    def __init__(self, world, counts, image=THR_IMAGE):
        self.world, self.counts = world, counts
        self.emulator = _emulator()
        self.image = Path(image).read_bytes()
        self.chip = None
        self.power_on()

    def power_on(self):
        self.started = self.world.now
        self.dead_from = None
        self.chip = self.emulator.Chip(lambda clock: self.counts(self.started + clock / self.frequency))
        self._boot()

    def _boot(self):
        self.board = self.emulator.Board(self.image, self.chip)
        self.board.byte_ticks = 10 * self.board_clock_rate() // 500_000
        self.parser = self.board.parser
        self.dictionary, self.sequence = None, 0

    def board_clock_rate(self):
        return self.frequency

    def connected(self):
        """The host opened the port. The sequence number the board expects next."""
        self.board.tx.clear()
        return self.sequence

    def next_event(self):
        return float("inf")

    def clock(self, now):
        return int((now - self.started) * self.frequency)

    def run(self, now):
        board = self.board
        board.run(self.clock(now) - board.clock)
        if board.reset_request is not None:
            # `reset` starts the image again, and the chip keeps its power and configuration
            clock = board.clock
            self.started += clock / self.frequency
            self.chip.next_at = max(1, self.chip.next_at - clock)
            self.chip.high_since = None
            if self.chip.dies_at is not None:
                self.chip.dies_at -= clock
            self._boot()

    def receive(self, sequence, data):
        self.sequence = (sequence + 1) & 15
        body = [5 + len(data), 0x10 | sequence & 15, *data]
        proto = self.emulator.msgproto
        self.board.rx += [*body, *proto.crc16_ccitt(body), proto.MESSAGE_SYNC]
        yield from decode(self._names(), data)

    def _names(self):
        if self.dictionary is None:
            text = zlib.decompress(self.image[self._identify_at():])
            self.dictionary = self.emulator.msgproto.MessageParser()
            self.dictionary.process_identify(text, decompress=False)
        return self.dictionary

    def _identify_at(self):
        """Where the image holds its compressed data dictionary."""
        for start in range(len(self.image) - 2):
            if self.image[start] == 0x78 and self.image[start + 1] in (0x01, 0x5E, 0x9C, 0xDA):
                try:
                    if zlib.decompressobj().decompress(self.image[start:]).startswith(b"{"):
                        return start
                except zlib.error:
                    continue
        raise AssertionError("The toolhead image has no data dictionary")

    def said(self):
        tx, found = self.board.tx, []
        while tx:
            if tx[0] == 0x7E:
                del tx[0]
                continue
            length = self.parser.check_packet(tx)
            if length < 0:
                raise AssertionError(f"The toolhead board sent a broken block: {bytes(tx[:64])!r}")
            if not length:
                break
            found.append(bytes(tx[:length]))
            del tx[:length]
        return found


def decode(parser, data):
    """The commands in a message, as (name, parameters, text)."""
    pos = 0
    while pos < len(data):
        msgid, _ = parser.msgid_parser.parse(data, pos)
        message = parser.messages_by_id[msgid]
        params, pos = message.parse(data, pos)
        yield message.name, params, message.format_params(params)


class Stepper:
    """A stepper on the mainboard: the steps Klippy sent it, except from a stop until Klippy has read it back."""

    def __init__(self):
        self.planned = None     # Klippy's step history: the position at a time
        self.position = 0       # Where it is without one, by the board's count
        self.inverted = False   # Whether the board counts the other way
        self.base = 0           # What the board's count was before its resets
        self.halts = []         # (from, until, position) of each stop

    def at(self, when):
        for start, end, position in reversed(self.halts):
            if start <= when and (end is None or when <= end):
                return position
        return self.position if self.planned is None else self.planned(when)

    def halt(self, when):
        if not (self.halts and self.halts[-1][1] is None):
            self.halts.append((when, None, self.at(when)))

    def release(self, when):
        if self.halts and self.halts[-1][1] is None:
            start, _, position = self.halts[-1]
            self.halts[-1] = (start, when, position)

    def detach(self, when):
        """Klippy went away, and its step history with it."""
        self.position = self.at(when)
        self.planned, self.halts = None, []

    def reset(self, when):
        self.detach(when)
        self.base += self.position
        self.position = 0


class _Trsync:
    def __init__(self):
        self.can_trigger, self.reason, self.generation = False, 0, 0
        self.steppers = []


class MainBoard:
    """What Klipper's firmware does on the mainboard: its configuration, trigger syncs, and where its steppers are. It
    knows every message of the toolhead image, which has Klipper's whole set, and takes any pin name."""

    frequency = MAIN_FREQUENCY

    def __init__(self, world, thr: ToolheadBoard, pins):
        self.world = world
        self.proto = thr.emulator.msgproto
        dictionary = json.loads(zlib.decompress(thr.image[thr._identify_at():]))
        dictionary["config"]["CLOCK_FREQ"] = self.frequency
        for name in [name for name in dictionary["config"] if name.startswith(("RESERVE_PINS", "BUS_PINS"))]:
            del dictionary["config"][name]
        dictionary["enumerations"]["pin"] = {pin: index for index, pin in enumerate(pins)}
        dictionary["version"] = "load-cell-tests-mainboard"
        self.identify = zlib.compress(json.dumps(dictionary).encode())
        self.parser = self.proto.MessageParser()
        self.parser.process_identify(self.identify)
        self.steppers, self.trsyncs = {}, {}
        self.on_trigger = lambda when, reason: None
        self.power_on()

    def power_on(self):
        self.started = self.world.now
        self.config_crc, self.is_config, self.is_shutdown = 0, 0, 0
        self.trsyncs.clear()
        self.events, self.order, self.blocks, self.last_sequence = [], itertools.count(), [], -1
        self.rebooting = False

    def connected(self):
        self.blocks.clear()
        self.rebooting = False
        return (self.last_sequence + 1) & 15

    def clock(self, now):
        return int((now - self.started) * self.frequency)

    def _time(self, clock32, now):
        """The time of a 32-bit clock near now."""
        difference = (clock32 - self.clock(now)) & 0xFFFFFFFF
        return now + (difference - ((difference & 0x80000000) << 1)) / self.frequency

    def next_event(self):
        return self.events[0][0] if self.events else float("inf")

    def at(self, when, action):
        heapq.heappush(self.events, (when, next(self.order), action))

    def run(self, now):
        while self.events and self.events[0][0] <= now:
            when, _, action = heapq.heappop(self.events)
            action(when)

    def said(self):
        blocks, self.blocks = self.blocks, []
        return blocks

    def reply(self, name, **params):
        self._block(self.parser.messages_by_name[name].encode_by_name(**params))

    def _block(self, data=()):
        body = [5 + len(data), 0x10 | (self.last_sequence + 1) & 15, *data]
        self.blocks.append(bytes([*body, *self.proto.crc16_ccitt(body), self.proto.MESSAGE_SYNC]))

    def receive(self, sequence, data):
        now = self.world.now
        if self.rebooting:
            return
        self.last_sequence = sequence
        for name, params, text in decode(self.parser, data):
            yield name, params, text
            getattr(self, "do_" + name, lambda now, **params: None)(now, **params)
        if self.rebooting:
            return
        self._block()  # The acknowledgement goes out after the replies

    def do_identify(self, now, offset, count):
        self.reply("identify_response", offset=offset, data=self.identify[offset:offset + count])

    def do_get_uptime(self, now):
        clock = self.clock(now)
        self.reply("uptime", high=clock >> 32, clock=clock & 0xFFFFFFFF)

    def do_get_clock(self, now):
        self.reply("clock", clock=self.clock(now) & 0xFFFFFFFF)

    def do_get_config(self, now):
        self.reply("config", is_config=self.is_config, crc=self.config_crc, is_shutdown=self.is_shutdown, move_count=1024)

    def do_get_boot_reason(self, now):
        self.reply("send_boot_reason", flag=0, reg=0)

    def do_finalize_config(self, now, crc):
        self.is_config, self.config_crc = 1, crc

    def do_emergency_stop(self, now):
        self._shutdown(now, "Command request")

    def do_clear_shutdown(self, now):
        self.is_shutdown = 0

    def _shutdown(self, now, reason):
        for stepper in self.steppers.values():
            stepper.halt(now)
        if not self.is_shutdown:
            self.is_shutdown = 1
            self.reply("shutdown", clock=self.clock(now) & 0xFFFFFFFF, static_string_id=self._string(reason))

    def _string(self, text):
        return text if text in self.parser.get_enumerations()["static_string_id"] else 0

    def do_reset(self, now):
        for stepper in self.steppers.values():
            stepper.reset(now)
        self.power_on()
        self.rebooting = True  # Off the bus until Klippy opens its port again

    def do_config_stepper(self, now, oid, **params):
        self.steppers.setdefault(oid, Stepper())

    def do_stepper_stop_on_trigger(self, now, oid, trsync_oid):
        self.trsyncs[trsync_oid].steppers.append(self.steppers[oid])

    def do_stepper_get_position(self, now, oid):
        stepper = self.steppers[oid]
        position = stepper.at(now)
        self.reply("stepper_position", oid=oid, pos=-position if stepper.inverted else position)

    def do_config_trsync(self, now, oid):
        self.trsyncs[oid] = _Trsync()

    def do_trsync_start(self, now, oid, report_clock, report_ticks, expire_reason):
        sync = self.trsyncs[oid]
        sync.generation += 1
        sync.can_trigger, sync.reason, sync.steppers = True, 0, []
        sync.expire_reason = expire_reason
        generation = sync.generation
        if not report_ticks:
            sync.can_trigger = False
            return

        def report(when, clock=report_clock):
            if sync.generation == generation and sync.can_trigger and not self.is_shutdown:
                self.reply("trsync_state", oid=oid, can_trigger=1, trigger_reason=0, clock=clock)
                following = (clock + report_ticks) & 0xFFFFFFFF
                self.at(self._time(following, when), lambda when: report(when, following))
        self.at(max(now, self._time(report_clock, now)), report)

    def do_trsync_set_timeout(self, now, oid, clock):
        sync = self.trsyncs[oid]
        sync.expires = self._time(clock, now)
        generation = sync.generation

        def expire(when):
            if sync.generation == generation and sync.can_trigger and sync.expires <= when + 1e-9:
                self._trigger(when, oid, sync.expire_reason)
        self.at(max(now, sync.expires), expire)

    def _trigger(self, now, oid, reason):
        sync = self.trsyncs[oid]
        if not sync.can_trigger:
            return
        sync.can_trigger, sync.reason = False, reason
        for stepper in sync.steppers:
            stepper.halt(now)
        self.on_trigger(now, reason)
        self.reply("trsync_state", oid=oid, can_trigger=0, trigger_reason=reason, clock=0)

    def do_trsync_trigger(self, now, oid, reason):
        self._trigger(now, oid, reason)
        self.reply("trsync_state", oid=oid, can_trigger=0, trigger_reason=self.trsyncs[oid].reason, clock=0)
