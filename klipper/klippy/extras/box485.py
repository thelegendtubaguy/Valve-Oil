# Valve Oil: whether QIDI's RS-485 Box is connected, in place of QIDI's
# compiled box485_multicolor.so and the modules it loads
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# QIDI's printer.cfg has [box485] and [box2base] on every printer, for a Box,
# buffer, or filament rack on a USB-to-RS-485 adapter. Valve Oil doesn't
# support one, and only says that it's there. This module opens the adapter's
# port and asks who is on it, as QIDI's did, until something answers. It never
# gives a device an address or tells it to do anything, so the device stays
# idle, and no print depends on it.
#
# An adapter alone doesn't count, since other USB devices have its chip. The
# port of one of Klipper's own boards is never opened, as reading it would take
# the board's messages from Klipper.
import logging, os
import serial

BAUD = 115200
LOOK_TIME, ANSWER_TIME = 30., .5
# A frame is HEADER, an address, a command, the payload's length, the payload,
# and a CRC. A device answers GET_UUID, sent to every address with a number
# that changes each time, with its 12-byte chip ID and what it is.
HEADER = b"\xaa\x55"
EVERYONE, GET_UUID, UUID_ACK = 0, 1, 2
BOX, BUFFER = 1, 2
NAMES = {BOX: "Box", BUFFER: "buffer", 3: "filament rack"}

def crc16(data):
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xa001 if crc & 1 else crc >> 1
    return crc.to_bytes(2, "big")

def question(number):
    body = HEADER + bytes([EVERYONE, GET_UUID, 4]) + number.to_bytes(4, "big")
    return body + crc16(body)

# {chip ID: what it is} of the devices whose answers are in data
def devices(data):
    found = {}
    start = data.find(HEADER)
    while start >= 0:
        frame = data[start:start + 5]
        if len(frame) == 5 and frame[3] == UUID_ACK and frame[4] >= 13:
            frame = data[start:start + 7 + frame[4]]
            if len(frame) == 7 + frame[4] and crc16(frame[:-2]) == frame[-2:]:
                found[frame[5:17].hex()] = frame[17]
        start = data.find(HEADER, start + 1)
    return found

class Box485:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        # QIDI's other options are for its own code
        for option in config.get_prefix_options(""):
            config.get(option)
        self.port = config.get("serial_port", "")
        self.mcu_ports = [
            section.get("serial", None)
            for section in config.get_prefix_sections("mcu")]
        self.serial = None
        self.is_asked = self.is_failing = False
        self.devices = {}
        self.status = {"box_count": 0, "boxes": [], "buffer": {}}
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.register_event_handler("klippy:disconnect", self._close)
    def _ready(self):
        self.reactor.register_timer(self._check, self.reactor.NOW)
    def _is_klippers(self):
        real = os.path.realpath(self.port)
        return (os.path.basename(self.port).startswith("usb-Klipper_")
                or any(port and os.path.realpath(port) == real
                       for port in self.mcu_ports))
    def _check(self, eventtime):
        try:
            return eventtime + self._look(eventtime)
        except OSError:
            # No adapter, or it was unplugged
            pass
        except Exception:
            if not self.is_failing:
                logging.exception("box485: can't look for an RS-485 Box")
            self.is_failing = True
        self._close()
        self._found({})
        return eventtime + LOOK_TIME
    def _look(self, eventtime):
        if self.serial is None:
            if not self.port or self._is_klippers():
                return LOOK_TIME
            self.serial = serial.Serial(self.port, BAUD, timeout=0,
                                        write_timeout=0)
        # Fails once the adapter is unplugged
        data = self.serial.read(self.serial.in_waiting)
        if self.devices:
            return LOOK_TIME
        if self.is_asked:
            self.is_asked = False
            self._found(devices(data))
            return LOOK_TIME
        self.serial.write(question(int(eventtime * 1000.) & 0xffffffff))
        self.is_asked = True
        return ANSWER_TIME
    def _close(self):
        self.is_asked = False
        if self.serial is not None:
            try:
                self.serial.close()
            except OSError:
                pass
            self.serial = None
    def _found(self, found):
        if found == self.devices:
            return
        self.devices = found
        kinds = list(found.values())
        # As QIDI's has it, for the clients that read it
        self.status = {"box_count": kinds.count(BOX), "boxes": [],
                       "buffer": {"is_online": 1} if BUFFER in kinds else {}}
        logging.info("box485: RS-485 devices connected: %s", ", ".join(
            "%s %s" % (NAMES.get(kind, "type %d" % (kind,)), chip_id)
            for chip_id, kind in found.items()) or "none")
    def is_connected(self):
        return bool(self.devices)
    def get_status(self, eventtime):
        return self.status

def load_config(config):
    return Box485(config)
