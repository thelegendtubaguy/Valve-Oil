"""The Max 4's mainboard with the bus to its X and Y drivers, and the drivers behind it.

The drivers are `klipper/closed_loop_drivers.py`'s, which answer as their firmware was seen to. The mainboard passes
what `cl_send` gives it to the bus, and a reply on as `cl_idx_rx`, within about 7 ms when it knows the reply's length and
after 50 ms of quiet when it doesn't (openspec/observations/qidi-platform.md, measured on a printer). In upgrade mode it
passes bytes both ways one by one. A driver's loader then takes an image as YMODEM. Nobody has its code, so this one takes what
QIDI's module sends a real one.
"""
from __future__ import annotations

import binascii

from installer.tests.klipper import closed_loop_drivers as drivers

from .board import MainBoard

WALLS = {"x": (1, 392.), "y": (-1, -1.)}    # Which way each axis homes, and where its end stands
# How far the toolhead is pushed into the end before the driver says so. A driver takes the motor's slowing down for the
# end of the axis, and this stands for that. What it really takes is not known to a tenth of a millimetre.
GIVE = .35
PIN_TIME = .05              # How long a driver holds its end-stop line. Assumed
LOOK = .0005                # How often the model looks where the toolhead is
ENABLE_PINS = {"PC15": "x", "PB5": "y"}
ENDSTOP_PINS = {"x": "PC0", "y": "PB8"}


class Loader:
    """A driver's loader, from the moment the mainboard passes bytes on. `answers(packet, tries)` says what becomes of a
    whole packet that arrives, and None is no answer."""

    ACK, READY = 0x06, ord("C")

    def __init__(self):
        self.asks = True
        self.comes_back = True
        self.answers = lambda packet, tries: self.ACK
        self.received, self.packets, self.image, self.tries = bytearray(), 0, bytearray(), 0
        self.damaged = 0

    def take(self, data) -> list:
        """The answers to some bytes, and "started" once the image is whole."""
        self.received += data
        said = []
        while self.received:
            size = {1: 128, 2: 1024}.get(self.received[0], -4)
            if len(self.received) < size + 5:
                break
            packet, self.received = bytes(self.received[:size + 5]), self.received[size + 5:]
            content = packet[3:-2]
            if len(packet) > 1 and (packet[1] ^ packet[2] != 255
                                    or binascii.crc_hqx(content, 0) != int.from_bytes(packet[-2:], "big")):
                self.damaged += 1
                continue
            self.tries += 1
            answer = self.answers(self.packets, self.tries)
            if answer is None:
                continue
            said.append(answer)
            if answer == self.ACK:
                self.packets, self.tries = self.packets + 1, 0
                if len(content) == 1024:
                    self.image += content
                elif self.packets > 2 and len(packet) > 1:
                    said.append("started")
        return said


class Max4Board(MainBoard):
    # As 02.01.01.12's dictionary has them
    COMMANDS = ("config_clmotor oid=%c addr=%u", "cl_send oid=%c write=%*s", "cl_receive oid=%c",
                "cl_set_baudrate oid=%c baud=%u", "cl_set_upgrade oid=%c enable=%c", "endstop_sync_reset oid=%c")
    RESPONSES = ("cl_idx_rx rx_data=%*s", "clu c=%u")

    def __init__(self, world, pins):
        self.drivers = {axis: drivers.Driver(axis) for axis in drivers.ADDRS}
        for driver in self.drivers.values():
            driver.clock = lambda: world.now
        self.qidi_mainboard = False     # QIDI's own firmware holds most replies back 50 ms
        self.upgrade_mode, self.sent = 0, []
        self.baud, self.loader = 38400, Loader()
        self.answer = lambda request, reply: reply      # What becomes of a reply on the way: bytes, a list, or None
        self.toolhead = lambda when: None               # (x, y), set by the printer
        super().__init__(world, pins)

    def power_on(self):
        super().power_on()
        self.upgrade_mode, self.baud = 0, 38400
        self.at(self.world.now + LOOK, self._look)

    def output_changed(self, pin, value, when):
        if pin in ENABLE_PINS:
            self.drivers[ENABLE_PINS[pin]].enable(not value)

    def do_cl_set_upgrade(self, now, oid, enable):
        self.upgrade_mode = enable
        if enable and self._in_loader() and self.loader.asks:
            self.at(now + .5, lambda when: self.reply("clu", c=Loader.READY))

    def do_cl_set_baudrate(self, now, oid, baud):
        self.baud = baud

    def _in_loader(self):
        return next((driver for driver in self.drivers.values() if driver.in_loader), None)

    def _pass_on(self, now, data):
        driver = self._in_loader()
        if driver is None or self.baud != 115200:
            return
        for said in self.loader.take(data):
            if said != "started":
                self.at(now + .003, lambda when, said=said: self.reply("clu", c=said))
            elif self.loader.comes_back:
                driver.boot(after=driver.BOOT_TIME)
            else:
                driver.in_loader, driver.silent = False, True

    def do_cl_send(self, now, oid, write):
        request = bytes(write)
        self.sent.append((now, request))
        if self.upgrade_mode and not self.is_shutdown:
            self._pass_on(now, request)
            return
        if self.is_shutdown or len(request) < 4 or request[0] != 0xFA \
                or request[-1] != sum(request[:-1]) & 0xFF:
            return
        for driver in self.drivers.values():
            if request[1] not in (0, driver.addr):
                continue
            try:
                reply = driver.receive(request)
            except LookupError:
                continue
            func = request[2] or request[3]
            replies = self.answer(request, reply)
            for each in replies if isinstance(replies, list) else [replies]:
                if each is not None:
                    self.at(now + driver.delays.get(func, self._reply_time(func)),
                            lambda when, each=each: self.say(each))

    def _reply_time(self, func):
        known = func in (0x37, 0x40) if self.qidi_mainboard else func not in (0x47, 0x4A)
        return .007 if known else .06

    def say(self, data):
        """A frame from the bus to Klippy, as the mainboard passes it on."""
        if not self.is_shutdown:
            self.reply("cl_idx_rx", rx_data=bytes(data))

    def _look(self, when):
        """Where the toolhead is, for the drivers' detectors, their position errors and their encoders."""
        self.at(when + LOOK, self._look)
        place, before = self.toolhead(when), self.last_place
        self.last_place = place
        if place is None:
            return
        for axis, (way, wall) in WALLS.items():
            driver = self.drivers[axis]
            beyond = way * (place["xy".index(axis)] - wall)
            driver.update()
            # A motor at rest isn't slowing down, wherever it stands
            if beyond > GIVE and place != before and driver.armed and driver.starts != getattr(driver, "fired_at", None) \
                    and not driver.silent and not getattr(driver, "blind", False):
                driver.fired_at = driver.starts
                driver.fire()
                pin = ENDSTOP_PINS[axis]
                self.pins[pin] = 0
                self.at(when + PIN_TIME, lambda later, pin=pin: self.pins.update({pin: 1}))
            # Both motors of a CoreXY fall behind against either end: 51200 counts a turn of 39 mm
            self.behind[axis] = max(0., beyond)
        behind = int(sum(self.behind.values()) * 51200 / 39.)
        for driver in self.drivers.values():
            driver.error = 5 + behind

    behind = {"x": 0., "y": 0.}
    last_place = None
