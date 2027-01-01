"""The mainboard Klippy talks to in the motor tests, and the virtual clock it lives on.

`MainBoard` is a model of what Klipper's firmware does with steppers, trigger syncs, endstops and output pins (Klipper's
src/trsync.c, src/endstop.c and src/stepper.c). Its steps are Klippy's own, read from the C helper's step history, so
the toolhead is where the steps Klippy sent put it, and stays where a trigger stopped it. What QIDI added to the
firmware for the motors is in `closed_loop_bus.py` (Max 4) and `cuc_motors.py` (Smart 5), which say where each part of
them comes from.

A host connection releases messages as chelper's serialqueue does: in order within a command queue, no earlier than a
message's minimum clock, and no earlier than 0.25 s before the clock it is needed at. Several messages sharing a block
and retransmission aren't modelled.
"""
from __future__ import annotations

import heapq
import itertools
import json
import zlib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
THR_IMAGE = next(REPO_ROOT.glob("firmware/thr-open/open-valve-oil.*.bin"))
REQUEST_AHEAD = .250        # serialqueue.c's MIN_REQTIME_DELTA
BYTE_TIME = 10 / 500_000    # The mainboards' serial ports run at 500,000 baud
HOST_DELAY = .0002          # From the wire to Klippy and back, a host's scheduling
SLICE = .0005               # The most virtual time the board runs between looks at what it sent

REASON_HIT, REASON_HOST, REASON_PAST_END, REASON_TIMEOUT = 1, 2, 3, 4


class World:
    """The virtual clock, the board's link, and what happens at set times."""

    def __init__(self):
        self.now = 1000.
        self.link = None
        self._events, self._order = [], itertools.count()

    def at(self, when, action):
        """Run an action at a virtual time, between looks at the board."""
        heapq.heappush(self._events, (when, next(self._order), action))

    def advance(self, until) -> bool:
        """Run the board until a time, or until it says something to the host. Whether it did."""
        link = self.link
        while True:
            link.transmit(self.now)
            step = min(until, self.now + SLICE, link.next_event(), *(event[0] for event in self._events[:1]))
            self.now = max(self.now, step)
            while self._events and self._events[0][0] <= self.now:
                heapq.heappop(self._events)[2]()
            if link.run(self.now):
                return True
            if self.now >= until:
                return False


class _Pending:
    def __init__(self, data, minclock, reqclock, notify):
        self.data, self.minclock, self.reqclock, self.notify = data, minclock, reqclock, notify


class Link:
    """The board's serial connection, from Klippy's side. `host` takes what the board says: received(block, sent_time,
    receive_time) and acknowledged(notify, sent_time, receive_time)."""

    def __init__(self, world, board):
        self.world, self.board = world, board
        self.watchers = []              # Called with each command's name, parameters and text as it reaches the board
        self.cut = False                # The cable is out
        self.disconnect()
        world.link = self

    def disconnect(self):
        self.host, self.queues, self.clock = None, {}, None
        self.wire, self.unacked, self.notify = [], [], []
        self.fast_readers = []          # Called with each block the board says, and true from one that takes it
        self.idle = 0.
        self.send_seq = self.receive_seq = 1
        self.sent_time = 0.

    def connect(self, host):
        self.disconnect()
        self.host = host
        # serialqueue.c learns the board's sequence number from the first reply
        self.send_seq = self.receive_seq = 16 + self.board.connected()

    def send(self, queue, data, minclock, reqclock, notify):
        self.queues.setdefault(queue, []).append(_Pending(bytes(data), minclock, max(reqclock, minclock), notify))

    def set_clock(self, frequency, time, clock):
        self.clock = (frequency, time, clock)

    def _release_time(self, message):
        if self.clock is None or not message.reqclock:
            return 0.
        frequency, time, base = self.clock
        minimum, required = (time + (clock - base) / frequency for clock in (message.minclock, message.reqclock))
        return max(minimum if message.minclock else 0., required - REQUEST_AHEAD)

    def _heads(self):
        return [(self._release_time(queue[0]), index, queue) for index, queue in enumerate(self.queues.values()) if queue]

    def transmit(self, now):
        """Put every message that is due on the wire, the one needed soonest first."""
        while True:
            due = [(queue[0].reqclock, index, queue) for when, index, queue in self._heads() if when <= now]
            if not due:
                return
            message = min(due, key=lambda item: item[:2])[2].pop(0)
            size = len(message.data) + 5
            self.idle = max(self.idle, now) + size * BYTE_TIME
            self.wire.append((self.idle + HOST_DELAY, self.send_seq, message))
            self.unacked.append((self.send_seq, now))
            if message.notify is not None:
                self.notify.append((self.send_seq, message.notify))
            self.send_seq += 1

    def next_event(self):
        times = [when for when, _, _ in self._heads() if when > self.world.now]
        times += [entry[0] for entry in self.wire[:1]]
        return min([*times, self.board.next_event()])

    def run(self, now) -> bool:
        self.board.run(now)
        while self.wire and self.wire[0][0] <= now:
            _, sequence, message = self.wire.pop(0)
            if not self.cut:
                for name, params, text in self.board.receive(sequence, message.data):
                    for watcher in list(self.watchers):
                        watcher(name, params, text)
        heard = False
        for block in self.board.said():
            if not self.cut and self.host is not None:
                heard = self._hear(block, now)
        return heard

    def _hear(self, block, now) -> bool:
        """What serialqueue.c's handle_message does with a block."""
        sequence = self.receive_seq + ((block[1] - self.receive_seq) & 15)
        while self.unacked and self.unacked[0][0] < sequence:
            self.sent_time = self.unacked.pop(0)[1]
        self.receive_seq = max(self.receive_seq, sequence)
        wake = sequence - 1 - (len(block) > 5)
        while self.notify and self.notify[0][0] <= wake:
            self.host.acknowledged(self.notify.pop(0)[1], self.sent_time, now)
        if len(block) > 5:
            self.host.received(block, self.sent_time, now)
        return True


class Stepper:
    """A stepper on the mainboard: the steps Klippy sent it, except from a stop until Klippy has read it back."""

    def __init__(self):
        self.planned = None     # Klippy's step history: the position at a time
        self.position = 0       # Where it is without one, by the board's count
        self.inverted = False   # Whether the board counts the other way
        self.base = 0           # What the board's count was before its resets
        self.halts = []         # [from, until, position] of each stop

    def at(self, when):
        for start, end, position in reversed(self.halts):
            if start <= when and (end is None or when <= end):
                return position
        return self.position if self.planned is None else self.planned(when)

    def halt(self, when):
        if not (self.halts and self.halts[-1][1] is None):
            self.halts.append([when, None, self.at(when)])

    def release(self, when):
        if self.halts and self.halts[-1][1] is None:
            self.halts[-1][1] = when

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


class _Endstop:
    def __init__(self, pin):
        self.pin, self.generation, self.homing = pin, 0, 0
        self.next_clock = 0     # A rest after the look that found it pressed, which Klippy takes the rest off


def dictionary(frequency, pins, commands, responses, strings=()):
    """A mainboard's identify data: Klipper's whole message set, which the toolhead board's image has, with the
    mainboard's clock and pins, and QIDI's messages added."""
    image = THR_IMAGE.read_bytes()
    for start in range(len(image) - 2):
        if image[start] == 0x78 and image[start + 1] in (0x01, 0x5E, 0x9C, 0xDA):
            try:
                found = json.loads(zlib.decompress(image[start:]))
                break
            except (zlib.error, ValueError):
                continue
    found["config"] = {name: value for name, value in found["config"].items()
                       if not name.startswith(("RESERVE_PINS", "BUS_PINS"))}
    found["config"]["CLOCK_FREQ"] = frequency
    found["enumerations"]["pin"] = {pin: index for index, pin in enumerate(pins)}
    texts = found["enumerations"]["static_string_id"]
    texts.update((text, max(texts.values()) + 1 + index) for index, text in enumerate(strings))
    for group, added in (("commands", commands), ("responses", responses)):
        names = {line.split()[0] for line in added}
        found[group] = {line: number for line, number in found[group].items() if line.split()[0] not in names}
    # One number space for both, and free of the ones the image's messages have
    number = 1 + max(abs(each) for group in ("commands", "responses", "output") for each in found.get(group, {}).values())
    for group, added in (("commands", commands), ("responses", responses)):
        for line in added:
            found[group][line] = number
            number += 1
    found["version"] = "motor-tests-mainboard"
    return zlib.compress(json.dumps(found).encode())


class MainBoard:
    frequency = 168_000_000
    COMMANDS, RESPONSES, STRINGS = (), (), ()

    def __init__(self, world, pins):
        import msgproto

        self.world, self.proto = world, msgproto
        self.identify = dictionary(self.frequency, pins, self.COMMANDS, self.RESPONSES, self.STRINGS)
        self.parser = msgproto.MessageParser()
        self.parser.process_identify(self.identify)
        self.steppers = {}
        self.stepper_pins = {}              # step pin: oid
        self.on_trigger = lambda when, reason: None
        self.drop = lambda name, params: False  # Loses the replies it says yes to
        self.power_on()

    def power_on(self):
        self.started = self.world.now
        self.config_crc, self.is_config, self.is_shutdown = 0, 0, 0
        self.trsyncs, self.endstops, self.outputs, self.pins = {}, {}, {}, {}
        self.events, self.order, self.blocks, self.last_sequence = [], itertools.count(), [], -1
        self.rebooting = False

    def connected(self):
        self.blocks.clear()
        self.rebooting = False
        return (self.last_sequence + 1) & 15

    def clock(self, now):
        return int((now - self.started) * self.frequency)

    def time_of(self, clock32, now):
        """The time of a 32-bit clock near now."""
        difference = (clock32 - self.clock(now)) & 0xFFFFFFFF
        return now + (difference - ((difference & 0x80000000) << 1)) / self.frequency

    def next_event(self):
        return self.events[0][0] if self.events else float("inf")

    def at(self, when, action):
        """action(when) on the board, gone with a reset."""
        heapq.heappush(self.events, (when, next(self.order), action))

    def run(self, now):
        while self.events and self.events[0][0] <= now:
            when, _, action = heapq.heappop(self.events)
            action(when)

    def said(self):
        blocks, self.blocks = self.blocks, []
        return blocks

    def reply(self, name, **params):
        if not self.drop(name, params):
            self._block(self.parser.messages_by_name[name].encode_by_name(**params))

    def _block(self, data=()):
        body = [5 + len(data), 0x10 | (self.last_sequence + 1) & 15, *data]
        self.blocks.append(bytes([*body, *self.proto.crc16_ccitt(body), self.proto.MESSAGE_SYNC]))

    def receive(self, sequence, data):
        now = self.world.now
        if self.rebooting:
            return
        self.last_sequence = sequence
        pos = 0
        while pos < len(data):
            msgid, _ = self.parser.msgid_parser.parse(data, pos)
            message = self.parser.messages_by_id[msgid]
            params, pos = message.parse(data, pos)
            yield message.name, params, message.format_params(params)
            getattr(self, "do_" + message.name, lambda now, **params: None)(now, **params)
        if not self.rebooting:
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
        self.shutdown(now, "Command request")

    def do_clear_shutdown(self, now):
        self.is_shutdown = 0

    def shutdown(self, now, reason):
        for stepper in self.steppers.values():
            stepper.halt(now)
        for oid in self.outputs:
            self._set_output(oid, self.outputs[oid][1], now)
        if not self.is_shutdown:
            self.is_shutdown = 1
            texts = self.parser.get_enumerations()["static_string_id"]
            self.reply("shutdown", clock=self.clock(now) & 0xFFFFFFFF, static_string_id=reason if reason in texts else 0)

    def do_reset(self, now):
        for stepper in self.steppers.values():
            stepper.reset(now)
        self.power_on()
        self.rebooting = True  # Off the bus until Klippy opens its port again

    # Steppers, trigger syncs and endstops
    def do_config_stepper(self, now, oid, step_pin, **params):
        self.steppers.setdefault(oid, Stepper())
        self.stepper_pins[step_pin] = oid

    def do_reset_step_clock(self, now, oid, clock):
        # Klippy's first word to a mainboard that kept its config, which lets a stepper stopped before step again. After a
        # touch its step history says where the stepper goes on from.
        stepper = self.steppers[oid]
        if stepper.planned is None:
            stepper.detach(now)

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
                self.at(self.time_of(following, when), lambda when: report(when, following))
        self.at(max(now, self.time_of(report_clock, now)), report)

    def do_trsync_set_timeout(self, now, oid, clock):
        sync = self.trsyncs[oid]
        sync.expires = self.time_of(clock, now)
        generation = sync.generation

        def expire(when):
            if sync.generation == generation and sync.can_trigger and sync.expires <= when + 1e-9:
                self.trigger(when, oid, sync.expire_reason)
        self.at(max(now, sync.expires), expire)

    def trigger(self, now, oid, reason):
        sync = self.trsyncs[oid]
        if not sync.can_trigger:
            return
        sync.can_trigger, sync.reason = False, reason
        for stepper in sync.steppers:
            stepper.halt(now)
        self.on_trigger(now, reason)
        self.reply("trsync_state", oid=oid, can_trigger=0, trigger_reason=reason, clock=0)

    def do_trsync_trigger(self, now, oid, reason):
        self.trigger(now, oid, reason)
        self.reply("trsync_state", oid=oid, can_trigger=0, trigger_reason=self.trsyncs[oid].reason, clock=0)

    def do_config_endstop(self, now, oid, pin, pull_up):
        self.endstops[oid] = _Endstop(pin)

    def do_endstop_home(self, now, oid, clock, sample_ticks, sample_count, rest_ticks, pin_value, trsync_oid,
                        trigger_reason):
        endstop = self.endstops[oid]
        endstop.generation += 1
        endstop.homing = int(bool(sample_count))
        if not sample_count:
            return
        generation = endstop.generation

        def sample(when):
            """Looks every rest_ticks, and triggers once the pin has held for sample_count looks."""
            if endstop.generation != generation or not endstop.homing or self.is_shutdown:
                return
            if self.pins.get(endstop.pin, 1) == pin_value:
                endstop.next_clock = (self.clock(when) + rest_ticks) & 0xFFFFFFFF

                def check(later):
                    if endstop.generation == generation and self.pins.get(endstop.pin, 1) == pin_value:
                        endstop.homing = 0
                        self.trigger(later, trsync_oid, trigger_reason)
                    else:
                        self.at(when + rest_ticks / self.frequency, sample)
                self.at(when + (sample_count - 1) * sample_ticks / self.frequency, check)
            else:
                self.at(when + rest_ticks / self.frequency, sample)
        self.at(max(now, self.time_of(clock, now)), sample)

    def do_endstop_query_state(self, now, oid):
        endstop = self.endstops[oid]
        self.reply("endstop_state", oid=oid, homing=endstop.homing, next_clock=endstop.next_clock,
                   pin_value=self.pins.get(endstop.pin, 1))

    # Output pins
    def do_config_digital_out(self, now, oid, pin, value, default_value, max_duration):
        self.outputs[oid] = (pin, default_value)
        self._set_output(oid, value, now)

    def do_queue_digital_out(self, now, oid, clock, on_ticks):
        self.at(max(now, self.time_of(clock, now)), lambda when: self._set_output(oid, int(bool(on_ticks)), when))

    def do_update_digital_out(self, now, oid, value):
        self._set_output(oid, value, now)

    def _set_output(self, oid, value, when):
        pin = self.outputs[oid][0]
        if self.pins.get(pin) != value:
            self.pins[pin] = value
            self.output_changed(pin, value, when)

    def output_changed(self, pin, value, when):
        pass
