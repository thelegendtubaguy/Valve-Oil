"""vo_box_rfid (installer/klipper/extras/box_rfid.py) on Klipper's box_rfid and vo_klippy.so, with the readers, tags and
link of box_reader.py.

The tests need a host build of the library (scripts/check_vo_services.py), and are skipped without one."""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import shutil
import tempfile
import types
import unittest
from unittest import mock
from pathlib import Path

from installer.tests.klipper import box_reader
from installer.tests.klipper.box_reader import Reader
from installer.tests.klipper_fakes import CommandError, PrintStats, load_extra

# vo_box_spool_roll's box_busy, which these tests answer from the printer's box_busy.
_spool_roll = types.ModuleType("vo_box_spool_roll")
_spool_roll.box_busy = lambda printer, eventtime: printer.box_busy
NATIVE = bool(os.environ.get("VO_KLIPPY_LIB"))
# Klipper's box_rfid, which without the library has only its names
klipper_rfid, serial_ffi = box_reader.load_module()
box_rfid = load_extra("box_rfid", stand_ins={"vo_extras.vo_box_spool_roll": _spool_roll,
                                             "vo_extras.box_rfid": klipper_rfid})
needs_library = unittest.skipUnless(NATIVE, "needs a host build of vo_klippy.so")

# Real tags read through a Max 4 Box (first 9 bytes, the UID, replaced): pages 0..44.
ANYCUBIC = bytes.fromhex(
    "04a1b2c3d4e5f60708480000e11012007b0065004148485342522d3130360000"
    "00000000000000004143000000000000000000000000000000000000504c4120"
    "48696768205370656564000000000000ff0006e1000000000000000032009600"
    "be00d20096002c01d200e6002c015802e600040137004100af004a01e8030000"
    "0000000000000000000000000000000000000000000000000000000000000000"
    "000000bd04000004470000000000000000000000"
)
ELEGOO = bytes.fromhex(
    "04a1b2c3d4e5f60708480000e11012000103a00c34030fd1010b5502656c6567"
    "6f6f2e636f6dfe00000000000000000000000000000000000000000000000000"
    "36eeeeeeee0000000080766500000000ff0000ff00be00e60000000000af03e8"
    "0036c80000000000000000000000000000000000000000000000000000000000"
    "0000000000000000000000000000000000000000000000000000000000000000"
    "000000bd040000ff000500000000000000000000"
)
QIDI_BLOCK = bytes.fromhex("41001100ff000000000000000000000a")
# A QIDI spool's own tag: QIDI's original layout (ABS, color 1, maker QIDI), sector 1 keyed D3F7D3F7D3F7.
QIDI_SPOOL = dict(key=bytes.fromhex("d3f7d3f7d3f7"), block4=bytes.fromhex("0b0101").ljust(16, b"\0"))
# Block 4 of a field tag written by the "My Filaments" app (2026-11-23 report): QIDI's layout padded with 0xFF.
QIDI_SPOOL_FF = bytes.fromhex("12030100ffffffffffffffffffffffff")
# A Creality Hyper PLA tag (orange), UID c0ffee42: sector 1's key and blocks 4-6 as OpenSSL computes them
# with Creality's two AES keys (the record is AB124 0276 A2 101001 0FF6600 0330 000001 and 14 zeros).
CREALITY_KEY = bytes.fromhex("019c0258bc0b")
CREALITY_BLOCKS = bytes.fromhex("57f25b78076d4c1797b1be35ca26954029b16ee6fe72f9f0b00ebfac8fc87c08"
                                "fac8f07509292df943d4cdf64cba06a1")
# TigerTag's own example (Rosa3D red PLA, Basic), pages 4-23 after a blank NTAG's first four pages. The
# example's brand reads 0x4E19, but Rosa3D's ID is 19961, 0x4DF9.
TIGERTAG = (bytes.fromhex("04a1b2c3d4e5f60708480000e1101200")
            + bytes.fromhex("5bf59264" "ffffffff" "954b6800" "8e384df9" "ff0000ff" "0003e815" "00c300e6"
                            "32053c3c" "2f7a0a5c" "00000000" "00000000" "00e60000") + b"Starter Red".ljust(28, b"\0"))


def opentag3d(brand, material, modifier, colors):
    """An NTAG215 holding an OpenTag3D NDEF record (spec 2.004 memory map)."""
    payload = bytearray(0x60)
    payload[0:2] = (2004).to_bytes(2, "big")
    payload[0x02:0x02 + len(material)] = material.encode()
    payload[0x07:0x07 + len(modifier)] = modifier.encode()
    payload[0x0C:0x0C + len(brand)] = brand.encode()
    for i, color in enumerate(colors):
        payload[0x3C + 4 * i:0x40 + 4 * i] = bytes.fromhex(color) + b"\xff"
    mime = b"application/opentag3d"
    record = bytes([0xD2, len(mime), len(payload)]) + mime + bytes(payload)
    return (bytes.fromhex("04a1b2c3d4e5f60708480000e1103e00" "0103a00c34")
            + bytes([0x03, len(record)]) + record + b"\xfe")


# A new NTAG213: capability container, lock control and empty NDEF TLVs, AUTH0 = 0xff.
BLANK_NTAG = (bytes.fromhex("04a1b2c3d4e5f60708480000e1101200" "0103a00c340300fe").ljust(164, b"\0")
              + bytes.fromhex("040000ff00000000"))
# Bambu Lab PLA Silk Multi-Color data blocks (layout from the Bambu Lab RFID Tag Guide).
BAMBU_BLOCKS = {
    1: b"A05-M1\0\0GFA05\0\0\0", 2: b"PLA".ljust(16, b"\0"), 4: b"PLA Silk".ljust(16, b"\0"),
    5: bytes.fromhex("ec008cfffa0000000000e03f00000000"), 6: bytes.fromhex("3700080001002d00dc00dc0000000000"),
    9: bytes.fromhex("d7ac3b89a16b47c4b061728044e1f2d5"), 16: bytes.fromhex("02000200ff0a4dff0000000000000000"),
}
# Snapmaker PLA SnapSpeed data blocks (layout from DnG-Crafts/U1-RFID, "U1 Tag Protocol"): block 1 the vendor, block 4
# the protocol version 1, PLA, SnapSpeed, tray 0, one color, and its alpha, block 5 the colors, three bytes each.
SNAPMAKER_BLOCKS = {
    1: b"Snapmaker".ljust(16, b"\0"), 4: bytes.fromhex("01000100030000000100").ljust(16, b"\0"),
    5: bytes.fromhex("1a2b3c").ljust(16, b"\0"),
    9: bytes.fromhex("37000600e600be000100410041004100"),  # drying, nozzle, and bed temperatures
}
# Snapmaker's key A for sectors 0, 1, and 15 of UID c0ffee42, as OpenSSL's HMAC computes the two HKDF steps.
SNAPMAKER_KEYS = ("267c6ee8eb5d", "ef4949fdfa0b", "f6a8b07e5e33")


def openspool(**fields):
    """An OpenSpool NDEF message from page 4, as SpoolPainter writes it: one application/json record."""
    payload, mime = json.dumps(fields).encode(), b"application/json"
    if len(payload) < 256:
        record = bytes([0xD2, len(mime), len(payload)]) + mime + payload
    else:
        record = bytes([0xC2, len(mime)]) + len(payload).to_bytes(4, "big") + mime + payload
    length = bytes([len(record)]) if len(record) < 255 else b"\xff" + len(record).to_bytes(2, "big")
    return b"\x03" + length + record + b"\xfe"


# SpoolPainter's basic OpenSpool record, the seven fields of the base spec (openspool.io): 147 bytes with its TLV.
OPENSPOOL_BASIC = openspool(protocol="openspool", version="1.0", type="PLA", color_hex="FFAABB", brand="Generic",
                            min_temp="220", max_temp="240")


def ntag215(user=bytes.fromhex("0300fe00")):
    """An NTAG215, pages 0-134: a capability container for 496 bytes, USER from page 4, AUTH0 = 0xff."""
    memory = bytearray(540)
    memory[0:16] = bytes.fromhex("04a1b2c3d4e5f60708480000e1103e00")
    memory[16:16 + len(user)] = user
    memory[0x83 * 4:0x84 * 4] = bytes.fromhex("040000ff")
    return bytes(memory)


def bambu_keys(uid):
    """Bambu Lab's key A for each of the 16 sectors: HKDF-SHA256 (RFC 5869) of the UID."""
    prk = hmac.new(bytes.fromhex("9a759cf2c4f7caff222cb9769b41bc96"), uid, hashlib.sha256).digest()
    output, block = b"", b""
    for counter in (1, 2, 3):
        block = hmac.new(prk, block + b"RFID-A\0" + bytes([counter]), hashlib.sha256).digest()
        output += block
    return [output[6 * sector:6 * sector + 6] for sector in range(16)]


def snapmaker_keys(uid):
    """Snapmaker's key A for each of the 16 sectors: HKDF-SHA256 of the UID's first four bytes."""
    prk = hmac.new(b"Snapmaker_qwertyuiop[,.;]", uid[:4], hashlib.sha256).digest()
    return [hmac.new(prk, b"key_a_%d\x01" % sector, hashlib.sha256).digest()[:6] for sector in range(16)]


class Tag(box_reader.Tag):
    def __init__(self, kind, memory=b"", *, bambu=False, snapmaker=False, **values):
        super().__init__(kind, memory, **values)
        if bambu or snapmaker:
            self.sector_keys = (bambu_keys if bambu else snapmaker_keys)(self.uid)


def qidi_block(filament_id, colors):
    """QIDI's 16-byte block for a filament (material-metadata.md)."""
    data = bytes([ord(filament_id[2]), int(filament_id[3:]), 0x10 | len(colors)]) + bytes.fromhex("".join(colors))
    return data.ljust(16, b"\0")


def name_field(name):
    """The 32 bytes after the block, with the filament's name."""
    return (b"VO\x01" + bytes([len(name.encode())]) + name.encode()).ljust(32, b"\0")


def json_record(memory):
    """The one record of an NTAG's NDEF message from page 4, which must be JSON."""
    start = 2 if memory[1] != 0xFF else 4
    long = not memory[start] & 0x10
    size = int.from_bytes(memory[start + 2:start + (6 if long else 3)], "big")
    kind = start + (6 if long else 3)
    assert memory[0] == 3 and memory[kind:kind + 16] == b"application/json"
    return json.loads(bytes(memory[kind + 16:kind + 16 + size]))


class Mcu(box_reader.Board):
    def __init__(self, printer, link, firmware):
        super().__init__(printer, "mcu_box2", link)
        self.firmware = firmware

    def get_status(self, eventtime=None):
        return {"mcu_version": self.firmware}


class Reactor:
    NOW, NEVER = 0., 9e99

    def __init__(self):
        self.now, self.timers = 0., []

    def register_timer(self, callback, waketime):
        self.timers.append([callback, waketime])
        return self.timers[-1]

    def unregister_timer(self, timer):
        timer[1] = self.NEVER
        self.timers = [other for other in self.timers if other is not timer]

    def register_callback(self, callback, waketime=NOW):
        def once(eventtime):
            self.unregister_timer(timer)
            callback(eventtime)
            return self.NEVER
        timer = self.register_timer(once, waketime)

    def advance(self, seconds):
        """Run due timers, as Klipper's reactor does, up to `seconds` from now."""
        end = self.now + seconds
        while True:
            due = min(self.timers, key=lambda timer: timer[1], default=None)
            if due is None or due[1] > end:
                break
            self.now, due[1] = max(self.now, due[1]), self.NEVER
            due[1] = due[0](self.now)
        self.now = end

    def mutex(self):
        return contextlib.nullcontext()

    def monotonic(self):
        return self.now

    def pause(self, until):
        """Klipper's reactor runs other timers while a command pauses."""
        self.advance(max(0., until - self.now))


class Gcmd:
    error = CommandError

    def __init__(self, **params):
        self.params, self.messages = {name: str(value) for name, value in params.items()}, []
        self.command = ""

    def get_command(self):
        return self.command

    def get_commandline(self):
        return " ".join([self.command, *("%s=%s" % item for item in self.params.items())])

    def get_command_parameters(self):
        return self.params

    def get(self, name):
        return self.params[name]

    def respond_info(self, message):
        self.messages.append(message)


class StartUpRead:
    """vo_box_motion's start-up tag read (InsertMotion.read_start_up_tags): with auto_init_detect on, each slot with
    filament that vo_box_rfid doesn't leave out reads its tag."""

    def __init__(self, printer):
        self.printer = printer

    def run(self, module):
        if not self.printer.save_variables.allVariables.get("auto_init_detect"):
            return
        left_out = module.start_up_left_out()
        for slot in (6, 7):
            stepper = self.printer.lookup_object("box_stepper slot%d" % (slot,))
            if stepper.r_endstop_state == 0 and slot not in left_out:
                stepper.cmd_SLOT_RFID_READ("")


class Slot:
    """Klipper's box_config.BoxSlot for a slot: its inlet sensor (r_endstop_state, 0 with filament) and its slot read, which
    feeds the slot toward the hub while its reader polls (harness, material-metadata.md)."""

    def __init__(self, printer, name):
        self.printer, self.stepper_name, self.reactor, self.r_endstop_state = printer, name, printer.reactor, 1
        self.stepper_label = box_rfid.slot_label(int(name[4:]))

    def cmd_SLOT_RFID_READ(self, gcmd):
        """vo_box_motion's hub_run with a read: the spool turns for the run to the hub and back."""
        rfid, slot = self.printer.module, int(self.stepper_name[4:])
        self.printer.slot_reads.append(self.stepper_name)
        self.printer.rfid.start_rfid_read(self)
        rfid.spool_turns(slot, *self.printer.legs)
        self.reactor.advance(self.printer.turn_seconds)
        rfid.spool_stopped(slot)
        self.reactor.advance(31 - self.printer.turn_seconds)
        return True


class SaveVariables:
    """Klipper's save_variables: QIDI's SAVE_VARIABLE replaces allVariables on every save."""

    def __init__(self, variables, saved):
        self.allVariables, self.saves, self.saved = variables, [], saved

    def cmd_SAVE_VARIABLE(self, gcmd):
        import ast
        if "%" in gcmd.get("VALUE"):
            raise CommandError("Unable to save variable")
        name, value = gcmd.get("VARIABLE"), ast.literal_eval(gcmd.get("VALUE"))
        self.saves.append((name, value))
        if name.startswith(("filament_slot", "color_slot")):
            self.saved.append((name, value))
        self.allVariables = {**self.allVariables, name: value}


class Printer:
    def __init__(self, reader, firmware, log_dir):
        self.log_dir, self.reactor, self.handlers, self.commands = log_dir, Reactor(), {}, {}
        # What a read of a slot saved for it.
        self.saved = []
        self.shutdown = False
        self.command_error = CommandError
        self.start_up = StartUpRead(self)
        # Slot 7's spool sits on the rollers with no filament fed, unless a test feeds it.
        self.save_variables = SaveVariables({"slot7": 0, "filament_slot7": "QFA90", "color_slot7": ["228332"]}, self.saved)
        self.slot6, self.slot7 = Slot(self, "slot6"), Slot(self, "slot7")
        self.slot_reads = []
        # vo_box_rfid, and hub_run's moves: (speed, acceleration) to the hub and back, and how long both take.
        self.module, self.legs, self.turn_seconds = None, ((60., 300.), (60., 300.)), 9.
        # vo_box_motion's read_tag, whose run to the hub is the slot's fake read here.
        self.box_motion = types.SimpleNamespace(inserts=types.SimpleNamespace(
            read_tag=lambda slot: self.lookup_object("box_stepper slot%d" % (slot,)).cmd_SLOT_RFID_READ("")))
        self.jog = Jog(self)
        self.events = []
        self.library = None
        self.print_stats = None
        self.box_busy = False
        self.box_extras = types.SimpleNamespace(b_endstop_state=1)  # the Box hub sensor: 1 clear, 0 filament
        self.spare_slots = None  # vo_box_spare_slots, while a test prints
        self.messages = []
        link = box_reader.Link(self.reactor, valve_oil="valve-oil" in firmware)
        serial_ffi.attach(link)
        self.mcu = Mcu(self, link, firmware)
        # Slots 6 and 7 share this reader.
        self.rfid = klipper_rfid.load_config_prefix(types.SimpleNamespace(
            get_printer=lambda: self, get_name=lambda: "box_rfid card_reader_4",
            get=lambda name, default=None: "mcu_box2:PA4" if name == "cs_pin" else default,
            getint=lambda name, default=None, **limits: default))
        for event in ("test:configure", "klippy:connect"):
            self.start(event)
        link.readers[self.rfid.oid] = reader

    def start(self, event):
        for handler in self.handlers.get(event, []):
            handler()

    def lookup_pin(self, pin, share_type=None):
        return {"chip": self.mcu, "pin": pin.split(":")[1]}

    def get_pin_resolver(self, chip):
        return None

    def is_shutdown(self):
        return self.shutdown

    def run_script(self, script):
        self.commands[script](Gcmd())

    def get_reactor(self):
        return self.reactor

    def get_start_args(self):
        return {"log_file": str(self.log_dir / "klippy.log")}

    def register_event_handler(self, event, handler):
        self.handlers.setdefault(event, []).append(handler)

    def send_event(self, event, *params):
        self.events.append((event, *params))

    def lookup_object(self, name, default=None):
        return {"gcode": self, "pins": self, "vo_box_motion": self.box_motion, "save_variables": self.save_variables,
                "box_stepper slot6": self.slot6, "box_stepper slot7": self.slot7, "vo_box_slot_jog": self.jog,
                "vo_filament_library": self.library, "print_stats": self.print_stats,
                "box_extras": self.box_extras, "vo_box_spare_slots": self.spare_slots}.get(name, default)

    def respond_info(self, message):
        self.messages.append(message)

    def create_gcode_command(self, command, commandline, params):
        return Gcmd(**params)

    def register_command(self, name, handler, desc=None):
        previous = self.commands.pop(name, None)
        if handler is not None:
            def run(gcmd):
                gcmd.command = name
                return handler(gcmd)
            self.commands[name] = run
        return previous

    def lookup_objects(self, module):
        return [("box_rfid card_reader_4", self.rfid)]


class Jog:
    """vo_box_slot_jog: turns a slot in PIECE mm moves, calling UNTIL after each."""

    def __init__(self, printer):
        self.printer, self.moves, self.on_turn = printer, [], None

    def blocker(self):
        return None

    def move(self, slot, distance, speed, until=None, piece=None):
        moved = 0.
        while abs(moved) < abs(distance):
            moved += piece if distance > 0 else -piece
            self.printer.reactor.now += piece / speed
            if self.on_turn:
                self.on_turn()
            if until():
                break
        self.moves.append((slot, moved))
        return moved, True


class Config:
    def __init__(self, printer, directory, max_temp=None, **paths):
        self.printer, self.directory, self.max_temp = printer, directory, max_temp
        self.paths = paths

    def get_printer(self):
        return self.printer

    def get(self, name, default=None):
        return {"database_dir": str(self.directory), **self.paths}.get(name) or default

    def getfloat(self, name, default=None):
        return self.max_temp if name == "max_temp" else default

    def has_section(self, name):
        return name == "extruder" and self.max_temp is not None

    def getsection(self, name):
        return self


def entry(filament_id, vendor="QIDI", nozzle=(190, 240)):
    return {"type": "PLA", "filament_id": filament_id, "filament_vendor": vendor, "nozzle_temperature": list(nozzle)}


class Library:
    """vo_filament_library: entries() gives a new dict each time the library is read again, and None while it
    can't be read."""

    def __init__(self, entries):
        self.data = entries
        self.tag_names = {}  # {(a tag's ID, its name): the filament's ID here}

    def entries(self):
        return self.data

    def text(self):
        return json.dumps(self.data)

    def tag_filament(self, tag_id, tag_name):
        return self.tag_names.get((tag_id, tag_name))

    def by_id(self, filament_id):
        return next(({"id": filament_id, "name": name, "entry": value} for name, value in (self.data or {}).items()
                     if value["filament_id"] == filament_id), None)


@needs_library
class BoxRfidTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="box-rfid-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.database = self.root / "filament_config"
        self.database.mkdir()
        self.existing = {"QIDI PLA Basic": entry("QFA00"), "Generic PLA": entry("QFA90", "Generic"),
                         "Elegoo PLA": entry("QFA94", "Elegoo"), "Mine": entry("QFX00", "Mine")}
        # QIDI's own list, which only a printer whose filament library can't be read decodes against.
        (self.database / "filament-0.4.json").write_text(json.dumps(self.existing))
        # The filament library: QIDI's list and the vendors' filaments Valve Oil ships.
        self.library = Library({**self.existing, "Anycubic PLA High Speed": entry("QFX16", "Anycubic"),
                                "Bambu PLA Silk": entry("QFZ27", "Bambu"),
                                "Creality Hyper PLA": entry("QFW27", "Creality"),
                                "Snapmaker PLA SnapSpeed": entry("QFV00", "Snapmaker")})

    def add_to_library(self, **entries):
        self.library.data = {**self.library.data, **entries}

    def module(self, tag=None, firmware="02.03.01.21-valve-oil.1", max_temp=None, variables=None, inlet=None):
        self.reader = Reader(tag)
        self.printer = Printer(self.reader, firmware, self.root)
        self.rfid = self.printer.rfid
        self.printer.library = self.library
        if variables is not None:
            self.printer.save_variables.allVariables = variables
        if inlet is not None:
            self.printer.slot7.r_endstop_state = inlet
        (self.root / "boot_id").write_text("this boot\n")
        module = box_rfid.load_config(Config(self.printer, self.database, max_temp,
                                             skip_marker=str(self.root / box_rfid.SKIP_INIT_READ),
                                             boot_id_path=str(self.root / "boot_id")))
        self.printer.module = module
        self.printer.start("klippy:ready")
        return module

    def restarted(self, tag=None):
        """Klipper restarts with the saved variables kept. QIDI's box_stepper reads 0 at its inlet until the Box
        reports a clear one (harness, 2026-12-20, all four printers), so slot 7 starts at 0."""
        return self.module(tag, variables=dict(self.printer.save_variables.allVariables), inlet=0)

    def module_reader(self):
        return self.printer.module.readers["card_reader_4"]

    def tags(self, module):
        return module.get_status(0)["slot_tags"]

    def qidi_read(self):
        """The QIDI block the tag at slot 7's reader is worth to a slot's read: zeros for one of no use, and None for no
        tag."""
        return self.module_reader().looked(self.rfid.run(klipper_rfid.READ))

    def decoded(self, tag):
        """What a vendor's TAG says."""
        self.reader.tag = tag
        return box_rfid.tag_read(self.rfid.run(klipper_rfid.READ)).decoded

    def makers(self, layout="openspool", **texts):
        """A maker's tag with TEXTS in its data."""
        ffi = klipper_rfid.vo_klippy.get_lib()[0]
        tag = ffi.new("struct vo_tag_decoded *", dict({name: text.encode() for name, text in texts.items()},
                                                      color_count=1))
        return box_rfid.decoded_tag(tag[0], layout)

    def brands(self, brand, material, kind):
        return self.makers(brand=brand, material=material, kind=kind)

    @property
    def saved(self):
        """The slot and block of each read or answer that set a slot, by what it saved."""
        filaments, colors = self.printer.saved[::2], self.printer.saved[1::2]
        for (filament, _), (color, _) in zip(filaments, colors):
            self.assertEqual((filament[:13], color[:10]), ("filament_slot", "color_slot"))
        return [("slot" + name[13:], (filament, color)) for (name, filament), (_, color) in zip(filaments, colors)]

    def holds(self, block, slot="slot7"):
        """SLOT set to what BLOCK says, as in saved."""
        return slot, klipper_rfid.filament(block)

    def said(self):
        """What the console says besides the reader's own line at the end of a read that found no tag."""
        return [message for message in self.printer.messages if not message.endswith("did not recognize the filament")]

    def each_look(self, *tags):
        """TAGS are at the reader for the next read's looks, one each."""
        reader, tags = self.module_reader(), iter(tags)
        looked, self.reader.tag = reader.looked, next(tags)

        def then_next(found):
            block = looked(found)
            self.reader.tag = next(tags, None)
            return block
        reader.looked = then_next

    def read_slot(self):
        """QIDI's read of slot 7 to its end with the spool standing still, as after a scan has found its tag."""
        self.rfid.start_rfid_read(self.printer.slot7)
        self.printer.reactor.advance(31)

    def read_turning_slot(self):
        """A read of slot 7 whose spool turns for all of it."""
        self.printer.legs, self.printer.turn_seconds = ((60., 300.), (60., 300.)), 30.
        self.printer.slot7.cmd_SLOT_RFID_READ("")

    def turn_and_read(self, own, parked=None, own_answers_first=True, start=0., speed=60., accel=300., turn=550.,
                      field=30.):
        """A read of slot 7 in a run 260 mm to the hub and back. OWN, slot 7's tag, is in the reader's FIELD, mm, once
        every TURN mm of spool, START mm into the run first; PARKED, slot 6's, stays at the reader. The reader finds
        only one of two tags in its field."""
        ramp, length = speed / accel, 260.
        leg = length / speed + ramp if length >= speed * ramp else 2 * (length / accel) ** .5
        began = self.printer.reactor.now

        def ran(seconds):
            if seconds >= leg:
                return length
            peak = min(speed, accel * leg / 2)
            up = peak / accel
            if seconds < up:
                return accel * seconds ** 2 / 2
            if seconds < leg - up:
                return peak * (seconds - up / 2)
            return length - accel * (leg - seconds) ** 2 / 2

        def at_reader():
            elapsed = self.printer.reactor.now - began
            position = ran(elapsed) if elapsed < leg else length - ran(elapsed - leg)
            here = own if (position - start) % turn < field else None
            return (here or parked) if own_answers_first else (parked or here)
        self.reader.at, self.reader.drops = at_reader, True
        self.printer.legs, self.printer.turn_seconds = ((speed, accel), (speed, accel)), min(2 * leg, 30.)
        self.printer.slot7.cmd_SLOT_RFID_READ("")

    def reports(self):
        return sorted(self.root.glob("vo_rfid_*.json"))

    def tag_passes(self, tag, *windows, parked=None):
        """From now, TAG is at slot 7's reader during WINDOWS, (from, to) in seconds, as its spool turns; otherwise
        PARKED, the other slot's tag, or nothing."""
        start = self.printer.reactor.now

        def passing():
            now = self.printer.reactor.now - start
            return tag if any(a <= now <= b for a, b in windows) else parked
        self.reader.at = passing

    def blank_tags(self, module):
        return module.get_status(0)["blank_tags"]

    def ask(self, tag=None):
        """A module whose slot 7, with filament fed, read a blank tag that came past: the question it asks."""
        module = self.module()
        self.printer.slot7.r_endstop_state = 0
        self.tag_passes(tag or Tag("ntag", BLANK_NTAG), (5, 6))
        self.read_slot()
        return module

    def test_tags_decode_against_the_library_and_qidis_list_only_while_it_cant_be_read(self):
        """Valve Oil no longer writes QIDI's filament files, so a vendor tag decodes to the filament library's
        entry, and to QIDI's own list only on a printer whose library can't be read, as QIDI's Box code then uses."""
        before = {path: path.read_bytes() for path in self.database.iterdir()}
        self.module(Tag("ntag", ANYCUBIC))
        self.assertEqual(self.qidi_read()[:2], b"X" + bytes([16]))
        self.library.data = None
        self.assertEqual(self.qidi_read()[:2], b"A" + bytes([90]))  # QIDI's list has Generic PLA
        self.assertEqual(before, {path: path.read_bytes() for path in self.database.iterdir()})
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ["boot_id", "filament_config"])

    def test_a_written_tag_is_the_filament_that_had_its_id_and_name(self):
        """Two printers each gave QFJ00 to a filament of its own, and one was renamed after its tag was written. Each
        tag sets the filament it was written for, under the ID that one has here."""
        self.add_to_library(**{"Shop PETG blue": entry("QFJ00", "Shop"), "Attic PLA": entry("QFJ04", "Attic"),
                               "Shop PETG": entry("QFJ05", "Shop")})
        self.library.tag_names = {("QFJ00", "Shop PETG"): "QFJ00", ("QFJ00", "Shop PETG blue"): "QFJ00",
                                  ("QFJ00", "Attic PLA"): "QFJ04", ("QFJ00", "Attic"): "QFJ04"}
        for held, name, read in ((0, "Shop PETG", 0),  # before the rename, though another has the name now
                                 (0, "Attic PLA", 4), (0, "Attic", 4),  # written on the other printer
                                 (9, "Shop PETG", 5),  # known by its name alone, as before
                                 (0, "Never heard of", 0), (0, None, 0)):  # by its ID, as before
            with self.subTest(held=held, name=name):
                area = qidi_block("QFJ%02d" % held, ["FF0000"]) \
                    + (name_field(name) if name else bytes(32))
                self.module(Tag("ntag", BLANK_NTAG[:16] + area + BLANK_NTAG[64:]))
                data = self.qidi_read()
                self.assertEqual(data[:2], b"J" + bytes([read]))
                self.assertEqual(data[2:], area[2:16])

    def test_tag_decode_leaves_out_filaments_beyond_the_nozzle(self):
        """Issue #414: the Smart 5's nozzle stops at 315 C, and QIDI's Box loads heat to a filament's maximum, so a
        tag that decoded to a filament above it failed every load. Such a filament isn't a tag's match, and one the
        nozzle reaches is."""
        self.add_to_library(**{"Anycubic PLA High Speed": entry("QFX16", "Anycubic", nozzle=(300, "350"))})
        self.module(Tag("ntag", ANYCUBIC), max_temp=315.)
        self.assertEqual(self.qidi_read()[:2], b"A" + bytes([90]))  # Generic PLA
        self.module(Tag("ntag", ANYCUBIC), max_temp=375.)
        self.assertEqual(self.qidi_read()[:2], b"X" + bytes([16]))

    def test_vendor_tags_become_qidi_blocks_for_their_database_entries(self):
        self.module(Tag("ntag", ANYCUBIC))
        block = self.qidi_read()
        self.assertEqual(block[:6], b"X" + bytes([16, 0x11]) + bytes.fromhex("e10600"))
        # A tag that leaves the field mid-read reads as no tag, so QIDI keeps polling.
        self.reader.lost_after = len(self.reader.log) + 2
        self.assertIsNone(self.qidi_read())
        self.module(Tag("ntag", ELEGOO))
        # The operator's own Elegoo PLA entry wins over the catalog's.
        self.assertEqual(self.qidi_read()[:6], b"A" + bytes([94, 0x11]) + bytes.fromhex("ff0000"))
        # Bambu tags open with keys from their UID; both of a two-color spool's colors are kept.
        self.module(Tag("classic", blocks=BAMBU_BLOCKS, bambu=True))
        silk = self.library.data[box_rfid.CATALOG["bambu_ids"]["GFA05"]]["filament_id"]
        self.assertEqual(self.qidi_read()[:9],
                         silk[2].encode() + bytes([int(silk[3:]), 0x12]) + bytes.fromhex("ec008cff4d0a"))
        self.reader.lost_after = len(self.reader.log) + 5  # past the logins with the two QIDI keys and Creality's
        self.assertIsNone(self.qidi_read())
        # A copy on a blank tag that kept the default key reads as Bambu, never as
        # a QIDI block made of its "PLA Silk" text, which QIDI's parser would accept.
        self.assertIsNotNone(klipper_rfid.filament(BAMBU_BLOCKS[4]))
        self.module(Tag("classic", blocks=BAMBU_BLOCKS, block4=BAMBU_BLOCKS[4]))
        self.assertEqual(self.qidi_read()[:3], silk[2].encode() + bytes([int(silk[3:]), 0x12]))
        # A Bambu filament the catalog lacks falls back to the brand's base material.
        newer = {**BAMBU_BLOCKS, 1: b"A99-K0\0\0GFA99\0\0\0", 4: b"PLA Future".ljust(16, b"\0")}
        self.add_to_library(**{"Bambu PLA": entry("QFL30", "Bambu")})
        self.module(Tag("classic", blocks=newer, bambu=True))
        self.assertEqual(self.qidi_read()[:3], b"L" + bytes([30, 0x12]))
        self.assertEqual(self.reports(), [])

    def test_snapmaker_tags_set_their_filaments_and_are_never_written(self):
        """Snapmaker U1 spools carry MIFARE Classic tags whose sectors open with keys HKDF-SHA256 derives from the UID
        (DnG-Crafts/U1-RFID, "U1 Tag Protocol"). Blocks 1, 4, and 5 name the vendor, the filament's type and subtype,
        and its colors."""
        self.add_to_library(**{"Polymaker PLA": entry("QFL24", "Polymaker")})

        def tag(replaced=None):
            """A Snapmaker tag: SNAPMAKER_BLOCKS with REPLACED blocks."""
            return Tag("classic", snapmaker=True, blocks={**SNAPMAKER_BLOCKS, **(replaced or {})})

        def header(main, subtype, colors=1):
            """Block 4: protocol version 1, the MAIN type, the SUBTYPE, tray 0, and COLORS colors."""
            return bytes.fromhex("0100%02x00%02x000000%02x00" % (main, subtype, colors)).ljust(16, b"\0")

        keys = snapmaker_keys(bytes.fromhex("c0ffee42"))
        self.assertEqual((keys[0], keys[1], keys[15]), tuple(bytes.fromhex(k) for k in SNAPMAKER_KEYS))
        self.assertEqual(len(set(keys)), 16)
        # SnapSpeed PLA sets the Snapmaker filament, with the tag's color.
        snapSpeed = tag()
        module = self.module(snapSpeed)
        self.assertEqual(self.qidi_read()[:6], b"V" + bytes([0, 0x11]) + bytes.fromhex("1a2b3c"))
        self.read_slot()
        self.assertEqual(self.tags(module), {"slot7": "snapmaker"})
        # A multicolor spool sets as many of its colors as a QIDI block holds.
        colors = bytes.fromhex("1a2b3c4d5e6f" "102030405060" "708090")
        self.module(tag({4: header(1, 3, 5), 5: colors.ljust(16, b"\0")}))
        self.assertEqual(self.qidi_read()[:15], b"V" + bytes([0, 0x14]) + colors[:12])
        # The tag's vendor names the brand. A filament the library lacks gives the brand's plain one, then Generic's.
        self.module(tag({1: b"Polymaker".ljust(16, b"\0")}))
        self.assertEqual(self.qidi_read()[:3], b"L" + bytes([24, 0x11]))
        self.module(tag({4: header(1, 2)}))  # PLA Matte
        self.assertEqual(self.qidi_read()[:6], b"A" + bytes([90, 0x11]) + bytes.fromhex("1a2b3c"))
        # A type the protocol doesn't define isn't a Snapmaker spool.
        self.module(tag({4: header(9, 3)}))
        self.assertEqual(self.qidi_read(), bytes(16))
        self.assertIn("unknown", [json.loads(path.read_text())["reason"] for path in self.reports()])
        # A tag that leaves mid-read answers no tag, so QIDI keeps polling.
        self.module(snapSpeed)
        self.reader.lost_after = len(self.reader.log) + 9  # past every refused login, on the second sector's
        self.assertIsNone(self.qidi_read())
        # Never written: the test tool and a report name it. The write dialog shows the reason after "The tag", as for
        # the other brands' tags.
        before = {block: bytes(data) for block, data in snapSpeed.blocks.items()}
        module = self.module(snapSpeed)
        self.printer.commands["VO_BOX_RFID_TEST"](Gcmd(SLOT=7, ACTION="SCAN", SECONDS=1))
        seen, = module.get_status(0)["job"]["tags"]
        self.assertEqual((seen["layout"], seen["writable"], seen["reason"]),
                         ("snapmaker", False, "holds Snapmaker data"))
        self.assertEqual({block: bytes(data) for block, data in snapSpeed.blocks.items()}, before)
        self.printer.commands["VO_BOX_RFID_REPORT"](Gcmd(SLOT=7))
        report = json.loads(max(self.reports(), key=lambda p: p.stat().st_mtime_ns).read_text())
        self.assertEqual(report["read"]["decoded"], {"format": "snapmaker", "brand": "Snapmaker",
                                                     "material": "PLA SnapSpeed", "colors": ["1A2B3C"]})
        sectors = report["read"]["readable_sectors"]
        self.assertEqual([sector["key_a"] for sector in sectors.values()], ["snapmaker"] * 16)
        self.assertEqual(sectors["2"]["blocks"][1], SNAPMAKER_BLOCKS[9].hex())  # Bambu's serial number block only
        self.assertNotIn("c0ffee42", json.dumps(report))

    def test_snapmaker_keys_come_from_the_first_four_uid_bytes(self):
        """The U1's firmware derives them from the first four UID bytes, whatever the UID's length, while the login
        names the last cascade level's four, which are other bytes on a seven-byte UID."""
        uid = bytes.fromhex("04a1b2c3d4e5f6")
        self.assertEqual(snapmaker_keys(uid), snapmaker_keys(uid[:4]))
        self.assertEqual(len(set(snapmaker_keys(uid))), 16)
        self.assertNotEqual(snapmaker_keys(uid)[1], snapmaker_keys(uid[3:])[1])

    def test_a_snapmaker_tag_with_a_seven_byte_uid_reads_too(self):
        """The Box reads a Classic tag with a seven-byte UID by its SAK, the login names the last cascade level's four
        UID bytes, and the keys come from the first four, so each step has to take its own four."""
        tag = Tag("classic", blocks=SNAPMAKER_BLOCKS, snapmaker=True, uid=bytes.fromhex("04a1b2c3d4e5f6"))
        module = self.module(tag)
        self.assertEqual(self.qidi_read()[:6], b"V" + bytes([0, 0x11]) + bytes.fromhex("1a2b3c"))
        self.read_slot()
        self.assertEqual(self.tags(module), {"slot7": "snapmaker"})
        self.printer.commands["VO_BOX_RFID_TEST"](Gcmd(SLOT=7, ACTION="SCAN", SECONDS=1))
        seen, = module.get_status(0)["job"]["tags"]
        self.assertEqual((seen["layout"], seen["writable"]), ("snapmaker", False))
        self.printer.commands["VO_BOX_RFID_REPORT"](Gcmd(SLOT=7))
        report = json.loads(max(self.reports(), key=lambda p: p.stat().st_mtime_ns).read_text())
        self.assertEqual(report["read"]["decoded"]["material"], "PLA SnapSpeed")
        self.assertEqual([sector["key_a"] for sector in report["read"]["readable_sectors"].values()], ["snapmaker"] * 16)

    def test_qidi_tags_read_as_stock_and_unusable_tags_never_return_old_data(self):
        self.module(Tag("classic", block4=QIDI_BLOCK))
        self.assertEqual(self.qidi_read(), QIDI_BLOCK)
        self.module(Tag("classic", **QIDI_SPOOL))
        self.assertEqual(self.qidi_read(), QIDI_SPOOL["block4"])
        self.module(Tag("classic", key=b"\x12" * 6))
        for _ in range(3):
            self.assertEqual(self.qidi_read(), bytes(16))
        unknown = Tag("ntag", bytes(16) + b"\x99" * 112)
        self.module(unknown)
        self.assertEqual(self.qidi_read(), bytes(16))
        self.module()
        self.assertIsNone(self.qidi_read())
        reports = [json.loads(path.read_text()) for path in self.reports()]
        self.assertEqual(sorted(report["reason"] for report in reports), ["locked", "unknown"])
        for report in reports:
            self.assertNotIn(unknown.uid.hex(), json.dumps(report))
            self.assertNotIn("c0ffee42", json.dumps(report))

    def test_a_box_on_qidis_firmware_reads_qidis_tags_and_names_none(self):
        """It has only QIDI's command, which gives no UID and opens only a QIDI spool's tag."""
        self.module(Tag("classic", block4=QIDI_BLOCK), firmware="02.03.01.21-tltg-shutdownfix1")
        self.read_slot()
        self.assertEqual(self.saved, [self.holds(QIDI_BLOCK)])
        self.assertEqual(self.printer.events, [])
        self.assertEqual({name for _, _, name, _ in self.printer.mcu.get_serial().sent}, {"fm17550_read_card_cb"})
        with self.assertRaises(CommandError):
            self.printer.commands["VO_BOX_RFID_REPORT"](Gcmd(SLOT=7))

    def test_each_slot_read_names_the_tag_qidi_accepted_for_the_slot(self):
        """Spoolman spools follow spool tags (issue 480): a new spool in a slot kept the slot's old spool, which was
        charged for it. The tag of each slot read is named by a hash, which is what logs and saved variables keep, and
        its UID is passed as Spoolman spells it for Spoolman's own tag links (issue 679); both only when both of QIDI's
        confirming reads came from it. A read with no tag, or confirmed by two tags holding the same data, names none.
        QIDI's own read and what it saves are unchanged."""
        first = Tag("classic", **QIDI_SPOOL)
        module = self.module(first)
        self.read_slot()
        self.assertEqual(self.saved, [self.holds(QIDI_SPOOL["block4"])])
        ((event, slot, tag, uid, profile),) = self.printer.events
        self.assertIsNone(profile)
        self.assertEqual((event, slot, uid), (box_rfid.SLOT_READ_EVENT, 7, first.uid.hex().upper()))
        self.assertTrue(tag)
        self.assertNotIn(first.uid.hex(), tag)
        self.read_slot()
        self.assertEqual(self.printer.events[-1], (box_rfid.SLOT_READ_EVENT, 7, tag, uid, None))

        second = Tag("classic", uid=bytes.fromhex("0badcafe"), **QIDI_SPOOL)
        self.reader.tag = second
        self.read_slot()
        other = self.printer.events[-1][2]
        self.assertTrue(other)
        self.assertNotEqual(other, tag)
        self.assertEqual(self.printer.events[-1][3], "0BADCAFE")
        self.reader.tag = Tag("ntag", ANYCUBIC)  # a 7-byte UID, without the cascade tag the reader sees
        self.read_slot()
        self.assertEqual(self.printer.events[-1][3], "04A1B2C3D4E5F6")
        self.assertEqual(self.printer.events[-1][4]["vendor"], "Anycubic")
        block = qidi_block("QFA94", ["123ABC"])
        self.reader.tag = Tag("classic", key=QIDI_SPOOL["key"], block4=block)
        self.read_slot()
        self.assertEqual(self.printer.events[-1][4], {"name": "Elegoo PLA", "vendor": "Elegoo", "material": "PLA",
                                                     "colors": ["123ABC"], "format": "qidi"})

        self.reader.tag = None
        self.read_slot()
        self.assertEqual(self.printer.events[-1], (box_rfid.SLOT_READ_EVENT, 7, None, None, None))

        self.each_look(first, second)
        self.read_slot()
        self.assertEqual(self.saved[-1], self.holds(QIDI_SPOOL["block4"]))
        self.assertEqual(self.printer.events[-1], (box_rfid.SLOT_READ_EVENT, 7, None, None, None))

    def test_a_tag_missed_between_qidis_two_reads_still_names_the_slots_tag(self):
        """On a Max 4 (2026-12-22) QIDI took 1A's tag on every read, but its UID never reached Spoolman. The spool
        turns during the read, so polls between QIDI's two reads can find no tag, or lose it partway, and QIDI keeps
        the first read through them. Two tags on either side of a missed poll still name none."""
        first = Tag("classic", **QIDI_SPOOL)
        second = Tag("classic", uid=bytes.fromhex("0badcafe"), **QIDI_SPOOL)
        for polls, named in (((first, None, first), first), ((first, None, None, None, first), first),
                             ((first, None, second), None)):
            with self.subTest(polls=len(polls), named=named is not None):
                self.module()
                self.each_look(*polls)
                self.read_slot()
                self.assertEqual(self.saved[-1], self.holds(QIDI_SPOOL["block4"]))
                self.assertEqual(self.printer.events[-1][3], named and named.uid.hex().upper())

    def test_a_read_never_takes_the_other_slots_tag_wherever_the_spools_stand(self):
        """Issue 933: with 1B's spool standing with its tag at the reader 1A shares, a read of 1A took 1B's tag, which
        moved 1B's Spoolman spool to 1A and set 1A to 1B's filament. The other slot's spool doesn't turn, so only a
        tag that turns with the slot's spool is taken, from any starting angle, at any speed the Box settings allow,
        and whichever of two tags in its field the reader finds."""
        own, other = Tag("classic", **QIDI_SPOOL), Tag("ntag", ANYCUBIC)
        taken = 0
        for speed, accel in ((60., 300.), (150., 300.), (60., 20.), (10., 400.)):
            for own_answers_first in (True, False):
                for start in range(-25, 550, 25):
                    with self.subTest(speed=speed, accel=accel, own_first=own_answers_first, start=start):
                        self.module()
                        self.turn_and_read(own, other, own_answers_first, start, speed, accel)
                        uid = self.printer.events[-1][3]
                        self.assertIn(uid, (None, own.uid.hex().upper()))
                        self.assertEqual(self.saved, [self.holds(QIDI_SPOOL["block4"])] if uid else [])
                        taken += uid is not None
        self.assertGreater(taken, 0)

    def test_a_read_takes_its_own_spools_tag_wherever_the_spool_stands(self):
        """Holding a tag back until it has turned away loses no read: with nothing else at the reader, each tag
        the reader finds twice in the run is still taken, also one at the reader as the run starts or ends, or gone past by the time
        it's known to turn."""
        own = Tag("classic", **QIDI_SPOOL)
        taken = 0
        for speed, accel in ((60., 300.), (150., 300.)):
            for start in range(-25, 550, 5):
                with self.subTest(speed=speed, start=start):
                    self.module().spool_turns = lambda slot, *legs: None  # nothing held back
                    self.turn_and_read(own, start=start, speed=speed, accel=accel)
                    before = self.printer.events[-1][3]
                    self.module()
                    self.turn_and_read(own, start=start, speed=speed, accel=accel)
                    self.assertEqual(self.printer.events[-1][3], before)
                    taken += before is not None
        self.assertGreater(taken, 0)

    def test_a_read_that_finds_only_a_tag_that_stayed_keeps_the_slots_filament_and_says_so(self):
        module = self.module()
        self.printer.slot7.r_endstop_state = 0
        other = Tag("ntag", ANYCUBIC)
        self.turn_and_read(None, other)
        self.assertEqual(self.saved, [])
        self.assertEqual(self.tags(module), {})
        self.assertEqual(self.printer.events, [(box_rfid.SLOT_READ_EVENT, 7, None, None, None)])
        message, = self.said()
        self.assertIn("Slot 2D's spool tag wasn't read", message)
        self.assertIn("slot 2C's", message)
        self.turn_and_read(None)  # nothing at the reader is a spool without a tag, and says nothing
        self.assertEqual(len(self.said()), 1)

    def test_a_read_whose_tag_turns_names_that_tags_filament(self):
        """The slot's tag has gone past by the time it's known to turn, and the other slot's tag is at the reader."""
        self.module()
        self.turn_and_read(Tag("ntag", ANYCUBIC), Tag("classic", **QIDI_SPOOL), start=-5, speed=85., accel=50.)
        self.assertEqual(self.printer.events[-1][3], "04A1B2C3D4E5F6")
        self.assertEqual(self.printer.events[-1][4]["vendor"], "Anycubic")

    def test_a_tag_whose_handling_fails_is_no_tag(self):
        """An error in what a tag means here costs that look alone. The read goes on, and ends as one of no tag."""
        self.module(Tag("classic", **QIDI_SPOOL))
        self.module_reader().looked = mock.Mock(side_effect=ValueError)
        with self.assertLogs(level="ERROR"):
            self.read_slot()
        self.assertEqual(self.saved, [])
        self.assertIsNone(self.rfid.read_rfid_timer)
        self.assertEqual(self.printer.messages, ["2D did not recognize the filament"])
        self.assertEqual(self.printer.events, [(box_rfid.SLOT_READ_EVENT, 7, None, None, None)])

    def test_a_tag_that_turns_past_is_found_on_every_poll_it_is_there_for(self):
        """On a Plus 5 (2026-12-26) 1C's tag turned past in three polls. The first read it and left it active, the
        second went unanswered, and by the third it was leaving, so the read never found it twice."""
        self.module()
        self.reader.drops = True
        tag = Tag("classic", **QIDI_SPOOL)
        self.tag_passes(tag, (2.9, 3.4))  # two polls, 0.3 s apart
        self.printer.slot7.cmd_SLOT_RFID_READ("")
        self.assertEqual(self.printer.events[-1][3], tag.uid.hex().upper())

    def test_a_tag_standing_at_the_reader_is_named_between_reads_only(self):
        """A tag left active by the last exchange drops the first wake-up (Plus 5, 2026-12-26: a still tag answered 15
        of 30 selects), so the reader is asked twice."""
        module = self.module(Tag("classic", **QIDI_SPOOL))
        select, asked = self.reader.select, []

        def every_other(args):
            asked.append(args)
            return select(args) if len(asked) % 2 == 0 else {"status": 0, "data": bytes(20)}
        self.reader.select = every_other
        tag = module.tag_at_reader(7)
        self.assertTrue(tag)
        self.assertEqual((module.tag_at_reader(6), module.tag_at_reader(0)), (tag, None))
        self.rfid.read_rfid_timer = object()
        self.assertIsNone(module.tag_at_reader(7))
        self.rfid.read_rfid_timer = None
        self.rfid.run = mock.Mock(side_effect=ValueError)
        with self.assertLogs(level="ERROR"):
            self.assertIsNone(module.tag_at_reader(7))
        self.assertIsNone(self.module().tag_at_reader(7))

    def test_a_scan_after_a_turning_read_still_takes_the_tag_it_stopped_at(self):
        """A run to the hub that a scan's read cuts off mustn't leave the scan's still spool held back."""
        module = self.module()
        module.spool_turns(7, (150., 300.))
        self.reader.tag = Tag("classic", **QIDI_SPOOL)
        self.assertTrue(module._qidi_read(self.rfid, self.printer.slot7))

    def test_a_blank_tag_that_comes_past_in_a_slot_read_asks_for_the_spools_filament(self):
        """A spool whose tag is blank read as no tag, and the slot kept what it had. A blank tag that came past the
        reader during a read of a slot with filament asks which filament it is, by a hash of its UID, and the
        question is kept across restarts."""
        for tag in (Tag("ntag", BLANK_NTAG), Tag("classic")):
            module = self.ask(tag)
            (asked,) = self.blank_tags(module)
            self.assertEqual((asked["slot"], asked["label"]), (7, box_rfid.slot_label(7)))
            self.assertNotIn("filament", asked)
            self.assertNotIn(tag.uid.hex(), json.dumps(module.get_status(0)).lower())
            self.assertEqual(self.saved, [])
            saved = self.printer.save_variables.allVariables[box_rfid.BLANK_TAGS]
            self.assertEqual(saved, {"7": {"tag": asked["tag"]}})
            restarted = box_rfid.load_config(Config(self.printer, self.database))
            restarted._ready()
            self.assertEqual(self.blank_tags(restarted), [asked])

    def test_a_blank_tag_that_stays_at_the_reader_is_the_other_slots_and_asks_nothing(self):
        """A reader serves two slots, and only the slot being read turns its spool. A tag at the reader for the whole
        read is the other slot's; one at the reader at the start that leaves is this slot's. Without filament at the
        inlet, or with two blank tags moving, nothing is asked."""
        blank = Tag("ntag", BLANK_NTAG)
        module = self.module()
        self.printer.slot7.r_endstop_state = 0
        self.tag_passes(None, parked=blank)
        self.read_slot()
        self.assertEqual(self.blank_tags(module), [])
        self.tag_passes(blank, (0, 4))
        self.read_turning_slot()
        self.assertEqual(len(self.blank_tags(module)), 1)

        module = self.module()
        self.tag_passes(blank, (5, 6))
        self.read_slot()  # the inlet sensor sees no filament
        self.assertEqual(self.blank_tags(module), [])
        self.printer.slot7.r_endstop_state = 0
        other, start = Tag("ntag", BLANK_NTAG, uid=bytes(range(1, 8))), self.printer.reactor.now
        self.reader.at = lambda: next((tag for tag, since in ((blank, 5), (other, 3)) if since <= self.printer.reactor.now
                                       - start < since + .2), None)
        self.read_slot()
        self.assertEqual(self.blank_tags(module), [])

    def test_a_useless_tag_ends_a_turning_slots_read_only_when_it_is_the_slots_own(self):
        """QIDI's read ends at any tag it saw twice that says nothing, so a blank or unknown tag on the spool beside
        kept the slot's own from being read. The slot's own ends the read, as the rest of the turn finds nothing
        better."""
        for useless in (Tag("ntag", BLANK_NTAG), Tag("classic", block4=b"\xfe" * 16, uid=bytes(range(4)))):
            with self.subTest(useless=useless.kind):
                self.module()
                self.tag_passes(Tag("classic", **QIDI_SPOOL), (8, 9), parked=useless)
                self.read_turning_slot()
                self.assertTrue(self.rfid.took_tag)
                self.module()
                self.tag_passes(useless, (3, 3.5), (8, 8.5))
                console = len(self.said())
                self.rfid.start_rfid_read(self.printer.slot7)
                self.printer.module.spool_turns(7, (60., 300.))
                self.printer.reactor.advance(9)
                self.assertIsNone(self.rfid.read_rfid_timer)
                self.assertIn("Unrecognized label read in 2D", self.said()[console:])

    def test_a_slot_takes_more_colors_than_its_tag_holds(self):
        tag = Tag("ntag", BLANK_NTAG)
        self.ask(tag)
        colors = ["FF0000", "00FF00", "0000FF", "FFFF00", "FF00FF", "00FFFF"]
        self.printer.commands["VO_BOX_RFID_BLANK_TAG"](Gcmd(SLOT=7, FILAMENT="QFX00", COLORS=",".join(colors)))
        variables = self.printer.save_variables.allVariables
        self.assertEqual(variables["color_slot7"], colors)
        self.tag_passes(tag, (8, 10))
        variables["color_slot7"] = colors[:4]  # what QIDI's read of the written tag saves
        self.read_slot()
        self.assertEqual(self.printer.save_variables.allVariables["color_slot7"], colors)
        self.assertEqual(self.saved[1:], [self.holds(qidi_block("QFX00", colors[:4]))])

    def test_answering_sets_the_slot_and_writes_the_tag_as_it_next_comes_past(self):
        """The answer sets the slot's filament and colors at once, and starts QIDI's read of the slot, which feeds its
        filament and turns the spool. The blank tag is written as it comes past, read back, and QIDI's read takes
        the written block, so the slot reads as any tagged spool's does."""
        tag = Tag("ntag", BLANK_NTAG)
        module = self.ask(tag)
        self.tag_passes(tag, (8, 10))
        gcmd = Gcmd(SLOT=7, FILAMENT="QFX00", COLORS="ff0000")
        self.printer.commands["VO_BOX_RFID_BLANK_TAG"](gcmd)
        variables = self.printer.save_variables.allVariables
        self.assertEqual((variables["filament_slot7"], variables["color_slot7"]), ("QFX00", ["FF0000"]))
        self.assertEqual(len(self.printer.slot_reads), 1)
        block = qidi_block("QFX00", ["FF0000"])
        self.assertEqual(bytes(tag.memory[16:64]), block + name_field("Mine"))
        self.assertEqual(self.saved[1:], [self.holds(block)])
        self.assertEqual(self.printer.events[-1][3], tag.uid.hex().upper())
        self.assertEqual(self.blank_tags(module), [])
        self.assertEqual(variables[box_rfid.BLANK_TAGS], {})
        self.assertIn("Mine", gcmd.messages[0])

    def missed_read_back(self, module, tag, *later):
        """From now, slot 7's blank TAG comes past at 8 s, and the first write to it lands but the tag leaves before
        the read-back. It comes past again during LATER, (from, to) in seconds from now."""
        start, transceive, missed = self.printer.reactor.now, self.reader.transceive, []
        self.tag_passes(tag, (8, 9))

        def write_then_leave(args):
            answer = transceive(args)
            if not missed and bytes(args[1][2:4]) == b"\xa2\x0f":  # the last page of the block and the name
                missed.append(args)
                elapsed = self.printer.reactor.now - start
                self.tag_passes(tag, *[(a - elapsed, b - elapsed) for a, b in later])
            return answer
        self.reader.transceive = write_then_leave
        return missed

    def test_a_write_whose_read_back_missed_the_tag_is_read_as_it_next_comes_past_in_the_same_read(self):
        tag = Tag("ntag", BLANK_NTAG)
        module = self.ask(tag)
        missed = self.missed_read_back(module, tag, (14, 16))
        self.printer.commands["VO_BOX_RFID_BLANK_TAG"](Gcmd(SLOT=7, FILAMENT="QFX00", COLORS="ff0000"))
        self.assertEqual(len(missed), 1)
        self.assertEqual(len(self.printer.slot_reads), 1)
        self.assertEqual(self.saved[1:], [self.holds(qidi_block("QFX00", ["FF0000"]))])

    def test_a_read_that_ends_before_a_written_tag_comes_past_again_is_followed_by_one_more(self):
        """On the Plus 5 (2026-12-20) QIDI's read of 1B ended when its feed did, before the tag that was written as it
        swept past came around again, and a second read took it. That second read now starts by itself, once."""
        tag = Tag("ntag", BLANK_NTAG)
        module = self.ask(tag)
        missed = self.missed_read_back(module, tag, (40, 42))
        self.printer.commands["VO_BOX_RFID_BLANK_TAG"](Gcmd(SLOT=7, FILAMENT="QFX00", COLORS="ff0000"))
        self.printer.reactor.advance(1)
        self.assertEqual(len(missed), 1)
        self.assertEqual(len(self.printer.slot_reads), 2)
        self.assertEqual(self.saved[1:], [self.holds(qidi_block("QFX00", ["FF0000"]))])

    def test_reads_after_a_write_stop_once_one_more_has_run(self):
        tag = Tag("ntag", BLANK_NTAG)
        module = self.ask(tag)
        transceive = self.reader.transceive

        def leave_as_written(args):
            if args[1][2] == 0xA2:
                self.reader.tag = None
            return transceive(args)
        self.reader.transceive = leave_as_written
        self.tag_passes(tag, *[(5 + 10 * turn, 6 + 10 * turn) for turn in range(30)])
        self.printer.commands["VO_BOX_RFID_BLANK_TAG"](Gcmd(SLOT=7, FILAMENT="QFX00", COLORS="ff0000"))
        self.printer.reactor.advance(200)
        self.assertEqual(len(self.printer.slot_reads), 2)

    def test_no_read_follows_a_write_once_a_print_starts(self):
        tag = Tag("ntag", BLANK_NTAG)
        module = self.ask(tag)
        self.missed_read_back(module, tag, (40, 42))

        read = self.printer.slot7.cmd_SLOT_RFID_READ

        def print_starts(gcmd):
            self.printer.print_stats = PrintStats("printing")
            return read(gcmd)
        self.printer.slot7.cmd_SLOT_RFID_READ = print_starts
        self.printer.commands["VO_BOX_RFID_BLANK_TAG"](Gcmd(SLOT=7, FILAMENT="QFX00", COLORS="ff0000"))
        self.printer.reactor.advance(60)
        self.assertEqual(len(self.printer.slot_reads), 1)

    def test_an_answer_that_cant_read_now_writes_the_tag_in_the_slots_next_read(self):
        """While a print runs that doesn't use the slot, the slot is set and its read waits: the tag is written in
        the slot's next read, and only then. A read of another tag, or of another slot, writes nothing."""
        tag = Tag("ntag", BLANK_NTAG)
        module = self.ask(tag)
        self.printer.print_stats = PrintStats("printing")
        self.printer.spare_slots = types.SimpleNamespace(compute_print_slots=lambda eventtime: [0, 1])
        gcmd = Gcmd(SLOT=7, FILAMENT="QFA00", COLORS="0000FF")
        self.printer.commands["VO_BOX_RFID_BLANK_TAG"](gcmd)
        self.assertEqual(self.printer.slot_reads, [])
        self.assertIn("a print is running", gcmd.messages[0])
        self.assertEqual(self.blank_tags(module)[0]["filament"], "QFA00")
        other = Tag("ntag", BLANK_NTAG, uid=bytes.fromhex("04000000000001"))
        self.tag_passes(other, (5, 6))
        self.read_slot()
        self.assertEqual(bytes(other.memory), BLANK_NTAG.ljust(180, b"\0"))
        self.tag_passes(tag, (5, 7))
        self.read_slot()
        self.assertEqual(bytes(tag.memory[16:32]), qidi_block("QFA00", ["0000FF"]))
        self.assertEqual(self.saved[-1], self.holds(qidi_block("QFA00", ["0000FF"])))
        self.assertEqual(self.blank_tags(module), [])

    def test_an_answer_with_a_percent_sign_in_the_filaments_name_is_kept_through_a_restart(self):
        self.add_to_library(**{"Shop PLA 15% CF": entry("QFJ00", "Shop")})
        module = self.ask()
        self.printer.print_stats = PrintStats("printing")
        self.printer.spare_slots = types.SimpleNamespace(compute_print_slots=lambda eventtime: [0, 1])
        self.printer.commands["VO_BOX_RFID_BLANK_TAG"](Gcmd(SLOT=7, FILAMENT="QFJ00", COLORS="0000FF"))
        (answered,) = self.blank_tags(module)
        self.assertEqual(answered["name"], "Shop PLA 15% CF")
        restarted = box_rfid.load_config(Config(self.printer, self.database))
        restarted._ready()
        self.assertEqual(self.blank_tags(restarted), [answered])

    def test_a_blank_tag_question_ends_when_ignored_or_its_filament_leaves(self):
        """IGNORE=1 never asks about that tag again. Pulling the slot's filament out ends the question, and a slot
        without one refuses an answer."""
        tag = Tag("ntag", BLANK_NTAG)
        module = self.ask(tag)
        self.printer.commands["VO_BOX_RFID_BLANK_TAG"](Gcmd(SLOT=7, IGNORE=1))
        self.assertEqual(self.blank_tags(module), [])
        self.tag_passes(tag, (5, 6))
        self.read_slot()
        self.assertEqual(self.blank_tags(module), [])
        self.assertEqual(len(self.printer.save_variables.allVariables[box_rfid.IGNORED_BLANK_TAGS]), 1)

        module = self.ask()
        self.printer.slot7.r_endstop_state = 1
        self.printer.reactor.advance(2)
        self.assertEqual(self.blank_tags(module), [])
        with self.assertRaises(CommandError):
            self.printer.commands["VO_BOX_RFID_BLANK_TAG"](Gcmd(SLOT=7, FILAMENT="QFA00", COLORS="0000FF"))

    def test_a_print_that_may_use_the_slot_refuses_an_answer(self):
        """Setting a slot a running print uses, or may switch to, would change the filament it feeds or a runout
        backup's match, so the answer waits for the print to end, as the VO screen and VO UI wait to ask."""
        module = self.ask()
        self.printer.print_stats = PrintStats("printing")
        for spare in (None, types.SimpleNamespace(compute_print_slots=lambda eventtime: [7])):
            self.printer.spare_slots = spare
            with self.assertRaises(CommandError):
                self.printer.commands["VO_BOX_RFID_BLANK_TAG"](Gcmd(SLOT=7, FILAMENT="QFA00", COLORS="0000FF"))
        self.assertEqual(self.printer.save_variables.allVariables["filament_slot7"], "QFA90")
        self.assertNotIn("filament", self.blank_tags(module)[0])

    def test_an_answer_reads_the_slot_only_when_the_box_hub_is_clear_and_the_box_free(self):
        """QIDI's read refuses with QDE_004_011 while filament is at the Box hub, which another loaded slot's is
        (QIDI's box_stepper in the spare harness, 2026-12-20). The answer then sets the slot and leaves the write to
        its next read, as it does while the Box runs a task."""
        for name, block in (("another slot loaded", lambda p: p.save_variables.allVariables.update(
                                 last_load_slot="slot0", slot_sync="slot0")),
                            ("filament at the hub", lambda p: setattr(p.box_extras, "b_endstop_state", 0)),
                            ("the Box busy", lambda p: setattr(p, "box_busy", True))):
            with self.subTest(name):
                self.ask()
                block(self.printer)
                gcmd = Gcmd(SLOT=7, FILAMENT="QFA00", COLORS="0000FF")
                self.printer.commands["VO_BOX_RFID_BLANK_TAG"](gcmd)
                self.assertEqual(self.printer.slot_reads, [])
                self.assertIn("in the slot's next read", gcmd.messages[0])
                self.assertEqual(self.printer.save_variables.allVariables["filament_slot7"], "QFA00")

    def test_an_answered_tag_is_written_only_once_it_turns_with_the_spool(self):
        """The other slot's spool doesn't turn, so its tag stays at the reader, and a parked tag the reader misses
        for a few polls isn't this slot's. An answered tag is written only after it was away from the reader in the
        read, so a tag taken for this slot's by mistake is never written with its filament."""
        tag = Tag("ntag", BLANK_NTAG)
        module = self.ask(tag)
        self.printer.box_busy = True
        self.printer.commands["VO_BOX_RFID_BLANK_TAG"](Gcmd(SLOT=7, FILAMENT="QFA00", COLORS="0000FF"))
        self.printer.box_busy = False
        self.tag_passes(None, parked=tag)
        self.read_slot()
        self.assertEqual(bytes(tag.memory), BLANK_NTAG.ljust(180, b"\0"))
        self.assertEqual(self.blank_tags(module)[0]["filament"], "QFA00")
        self.tag_passes(tag, (5, 7))
        self.read_slot()
        self.assertEqual(bytes(tag.memory[16:32]), qidi_block("QFA00", ["0000FF"]))

    def test_a_tag_a_write_left_partly_written_is_written_again(self):
        """NTAG pages are written one at a time, and the first page already makes a block QIDI takes. A tag that
        left partway through is written again as it next comes past, rather than read with the colors it lacks."""
        tag = Tag("ntag", BLANK_NTAG)
        module = self.ask(tag)
        self.printer.box_busy = True
        colors = "0000FF,00FF00,FF0000,FFFFFF"
        self.printer.commands["VO_BOX_RFID_BLANK_TAG"](Gcmd(SLOT=7, FILAMENT="QFA00", COLORS=colors))
        self.printer.box_busy = False
        block = qidi_block("QFA00", ["0000FF", "00FF00", "FF0000", "FFFFFF"])
        tag.memory[16:64] = block[:8] + bytes(40)  # pages 4 and 5
        self.assertIsNotNone(klipper_rfid.filament(tag.memory[16:32]))
        self.tag_passes(tag, (5, 7))
        self.read_slot()
        self.assertEqual(bytes(tag.memory[16:32]), block)
        self.assertEqual(self.saved[-1], self.holds(block))
        self.assertEqual(self.blank_tags(module), [])

    def test_a_tag_that_refuses_the_write_ends_its_question(self):
        """A blank-looking tag with its lock bits set can't take the answer. The question ends, the tag isn't asked
        about again, and the console says so; the slot keeps the answer."""
        tag = Tag("ntag", BLANK_NTAG)
        tag.memory[10] = 0xF0
        module = self.ask(tag)
        self.tag_passes(tag, (8, 10))
        self.printer.commands["VO_BOX_RFID_BLANK_TAG"](Gcmd(SLOT=7, FILAMENT="QFA00", COLORS="0000FF"))
        self.assertEqual(bytes(tag.memory[16:24]), BLANK_NTAG[16:24])
        self.assertEqual(self.blank_tags(module), [])
        self.assertEqual(len(self.printer.save_variables.allVariables[box_rfid.IGNORED_BLANK_TAGS]), 1)
        self.assertIn("can't be written", "\n".join(self.said()))
        self.assertEqual(self.printer.save_variables.allVariables["filament_slot7"], "QFA00")

    def test_a_slot_read_from_its_spools_tag_is_marked_until_a_read_finds_none_or_its_filament_leaves(self):
        """The screens show a chip on a slot whose spool was read from its tag, with the tag's format. It's kept
        across restarts, and ends when a read of the slot accepts no tag or the slot's filament leaves."""
        module = self.module(Tag("classic", **QIDI_SPOOL))
        self.printer.slot7.r_endstop_state = 0
        self.read_slot()
        self.assertEqual(self.tags(module), {"slot7": "qidi"})
        self.assertEqual(self.printer.save_variables.allVariables[box_rfid.TAGGED_SLOTS],
                         {7: {"format": "qidi", "loaded": True}})
        self.reader.tag = Tag("ntag", ANYCUBIC)
        self.read_slot()
        self.assertEqual(self.tags(module), {"slot7": "anycubic"})
        self.reader.tag = None
        self.read_slot()
        self.assertEqual(self.tags(module), {})
        self.reader.tag = Tag("classic", **QIDI_SPOOL)
        self.read_slot()
        self.printer.slot7.r_endstop_state = 1
        self.printer.reactor.advance(2)
        self.assertEqual(self.tags(module), {})
        self.assertEqual(self.printer.save_variables.allVariables[box_rfid.TAGGED_SLOTS], {})

    def test_a_tag_read_from_a_spool_whose_filament_isnt_in_the_slot_keeps_its_chip_until_filament_leaves(self):
        """VO_BOX_RFID_SCAN reads the tag of a spool on an empty slot's rollers, so the slot's inlet reads empty
        from the start (Plus 5, 2026-12-20). Its chip stays until filament fed into the slot leaves it again."""
        module = self.module(Tag("classic", **QIDI_SPOOL))
        self.read_slot()
        self.printer.reactor.advance(3)
        self.assertEqual(self.tags(module), {"slot7": "qidi"})
        self.printer.slot7.r_endstop_state = 0
        self.printer.reactor.advance(2)
        self.assertEqual(self.tags(module), {"slot7": "qidi"})
        self.printer.slot7.r_endstop_state = 1
        self.printer.reactor.advance(2)
        self.assertEqual(self.tags(module), {})

    def test_a_restart_keeps_the_chip_of_a_spool_still_in_its_slot_or_still_on_empty_rollers(self):
        """After a restart the inlet reads filament until the Box reports it clear, which mustn't end the chip of a
        spool read on an empty slot's rollers. Filament fed and taken out after the restart still ends it."""
        self.module(Tag("classic", **QIDI_SPOOL))
        self.printer.slot7.r_endstop_state = 0
        self.read_slot()
        module = self.restarted()
        self.printer.reactor.advance(3)
        self.assertEqual(self.tags(module), {"slot7": "qidi"}, "the filament is still in")

        self.module(Tag("classic", **QIDI_SPOOL))
        self.read_slot()
        module = self.restarted()
        self.printer.reactor.advance(0.5)
        self.printer.slot7.r_endstop_state = 1  # the Box reports the inlet clear
        self.printer.reactor.advance(3)
        self.assertEqual(self.tags(module), {"slot7": "qidi"}, "the spool still sits on the empty slot's rollers")
        module = self.restarted()
        self.printer.slot7.r_endstop_state = 1
        self.printer.reactor.advance(2)
        self.printer.slot7.r_endstop_state = 0
        self.printer.reactor.advance(2)
        self.assertEqual(self.tags(module), {"slot7": "qidi"})
        self.assertIs(self.printer.save_variables.allVariables[box_rfid.TAGGED_SLOTS][7]["loaded"], True)
        module = self.restarted()
        self.printer.slot7.r_endstop_state = 1
        self.printer.reactor.advance(2)
        self.assertEqual(self.tags(module), {}, "the filament fed before the restart came out")

    def test_a_chip_whose_filament_was_taken_out_while_klipper_was_down_ends_after_the_restart(self):
        self.module(Tag("classic", **QIDI_SPOOL))
        self.printer.slot7.r_endstop_state = 0
        self.read_slot()
        module = self.restarted()
        self.printer.reactor.advance(0.5)
        self.printer.slot7.r_endstop_state = 1
        self.printer.reactor.advance(2)
        self.assertEqual(self.tags(module), {})
        self.assertEqual(self.printer.save_variables.allVariables[box_rfid.TAGGED_SLOTS], {})

    def test_a_failed_save_of_the_chips_never_stops_klipper(self):
        """The chips are saved from a timer and from klippy:ready, where an exception stops Klipper and any
        print. A save that fails is logged, and the watch keeps going."""
        def refuse(gcmd):
            raise CommandError("Unable to save variable")
        module = self.module(Tag("classic", **QIDI_SPOOL))
        self.printer.slot7.r_endstop_state = 0
        self.read_slot()
        self.printer.save_variables.cmd_SAVE_VARIABLE = refuse
        self.printer.slot7.r_endstop_state = 1
        with self.assertLogs(level="ERROR"):
            self.printer.reactor.advance(2)
        self.assertEqual(self.tags(module), {})
        del self.printer.save_variables.cmd_SAVE_VARIABLE
        self.printer.slot7.r_endstop_state = 0
        self.read_slot()
        self.printer.slot7.r_endstop_state = 1
        self.printer.reactor.advance(2)
        self.assertEqual(self.printer.save_variables.allVariables[box_rfid.TAGGED_SLOTS], {})

        # A mark kept for a slot whose reader Valve Oil doesn't follow (slot 3's, card_reader_2) is dropped at start,
        # and that save failing leaves Klipper starting.
        variables = {box_rfid.TAGGED_SLOTS: {3: {"format": "qidi", "loaded": True}, 7: {"format": "bambu", "loaded": True}}}
        with mock.patch.object(SaveVariables, "cmd_SAVE_VARIABLE", lambda self, gcmd: refuse(gcmd)), \
                self.assertLogs(level="ERROR"):
            module = self.module(variables=variables, inlet=0)
        self.assertEqual(self.tags(module), {"slot7": "bambu"})

    def test_startup_tag_read_is_left_out_only_while_an_install_runs_on_this_boot(self):
        """QIDI's start-up read held Klipper busy for 127 s after an install's restart, and the install's Box
        firmware step gave up waiting (issue #576). While the installer's marker holds this boot's ID the read is left
        out (gcode_flow/test_box_inserts.py). A marker an interrupted install left before a reboot must not skip
        it."""
        module = self.module()
        marker = self.root / box_rfid.SKIP_INIT_READ
        marker.write_text("this boot\n")
        self.assertTrue(module.start_up_read_skipped())
        marker.write_text("an earlier boot\n")
        self.assertFalse(module.start_up_read_skipped())
        marker.unlink()
        self.assertFalse(module.start_up_read_skipped())

    def start(self, tag=None, variables=None, inlet=0, firmware="02.03.01.21-valve-oil.1"):
        """A Klipper start with slot 7's filament at its inlet, carrying VARIABLES over, to the start-up read's end,
        in which TAG turns past the reader. Returns the slots it left out."""
        module = self.module(firmware=firmware, variables=dict(variables or {}, auto_init_detect=1), inlet=inlet)
        self.tag_passes(tag, (0, 1))
        left_out = module.start_up_left_out()
        self.printer.start_up.run(module)
        return left_out

    def tagless_reads(self):
        return self.printer.save_variables.allVariables.get(box_rfid.TAGLESS_READS) or {}

    def restart(self, **kwargs):
        return self.start(variables=self.printer.save_variables.allVariables, **kwargs)

    def test_a_slot_that_read_no_tag_twice_is_left_out_of_the_startup_read_until_its_filament_changes(self):
        """QIDI's start-up read fed every loaded slot to the hub and back at each Klipper start, for 130 s on a Plus 5
        whose four spools read no usable tag (2026-12-17 to 2026-12-19, the same result every start). A slot whose
        last two reads found no tag and whose filament hasn't left is left out, and a read from its menu still reads
        it."""
        self.assertEqual(self.start(), [])
        self.assertEqual(self.printer.slot_reads, ["slot7"])
        self.assertEqual(self.printer.events[-1], (box_rfid.SLOT_READ_EVENT, 7, None, None, None))
        self.assertEqual(self.tagless_reads(), {7: 1})

        # One tagless read could be a tag that didn't come past the reader, so the next start reads the slot again.
        self.assertEqual(self.restart(), [])
        self.assertEqual(self.printer.slot_reads, ["slot7"])
        self.assertEqual(self.tagless_reads(), {7: 2})

        self.assertEqual(self.restart(), [7])
        self.assertEqual(self.printer.slot_reads, [])
        self.printer.slot7.cmd_SLOT_RFID_READ("")  # READ_RFID from the slot's menu still reads it
        self.assertEqual(self.printer.slot_reads, ["slot7"])
        self.assertEqual(self.tagless_reads(), {7: 2})

        # The spool comes out: the next start reads the slot again.
        self.printer.slot7.r_endstop_state = 1
        self.printer.reactor.advance(2)
        self.assertEqual(self.tagless_reads(), {})
        self.restart()
        self.assertEqual(self.printer.slot_reads, ["slot7"])

    def test_a_new_spool_in_a_slot_that_read_no_tag_is_read_at_the_next_start(self):
        """Any change of the slot's inlet sensor while Klipper runs, a spool pulled and another pushed in seconds
        later, puts the slot back in the start-up read."""
        self.start(variables={box_rfid.TAGLESS_READS: {7: 1}})
        self.assertEqual(self.tagless_reads(), {7: 2})
        self.printer.reactor.advance(5)
        self.printer.slot7.r_endstop_state = 1
        self.printer.reactor.advance(10)
        self.printer.slot7.r_endstop_state = 0
        self.printer.reactor.advance(2)
        self.assertEqual(self.tagless_reads(), {})
        self.restart()
        self.assertEqual(self.printer.slot_reads, ["slot7"])

    def test_a_spool_changed_before_the_startup_read_is_read_at_the_next_start(self):
        """The start-up read runs 7 s after Klipper is ready. A spool swapped in that time is seen from
        klippy:ready on."""
        module = self.module()
        self.printer.save_variables.allVariables = {"auto_init_detect": 1, box_rfid.TAGLESS_READS: {7: 2}}
        self.printer.slot7.r_endstop_state = 0
        self.printer.reactor.advance(1)
        self.printer.slot7.r_endstop_state = 1
        self.printer.reactor.advance(1)
        self.printer.slot7.r_endstop_state = 0
        self.printer.reactor.advance(1)
        self.printer.start_up.run(module)
        self.assertEqual(self.printer.slot_reads, ["slot7"])

    def test_a_spool_change_is_kept_until_it_is_saved(self):
        """A change of the inlet that couldn't be saved is saved at the next check."""
        self.start(variables={box_rfid.TAGLESS_READS: {7: 2}})
        self.printer.reactor.advance(1)
        save = self.printer.save_variables.cmd_SAVE_VARIABLE

        def failing(gcmd):
            raise OSError("disk full")
        self.printer.save_variables.cmd_SAVE_VARIABLE = failing
        self.printer.slot7.r_endstop_state = 1
        with self.assertLogs(level="ERROR"):
            self.printer.reactor.advance(2)
        self.printer.save_variables.cmd_SAVE_VARIABLE = save
        self.printer.reactor.advance(2)
        self.assertEqual(self.tagless_reads(), {})

    def test_tagged_slots_read_at_every_start(self):
        """A slot whose read named a tag reads at every start, as QIDI's does, so a tagged spool swapped with the
        printer off is still found; a later read that names a tag puts a left-out slot back too."""
        self.start(Tag("classic", **QIDI_SPOOL), variables={box_rfid.TAGLESS_READS: {7: 1}})
        self.assertEqual(self.printer.slot_reads, ["slot7"])
        self.assertEqual(self.tagless_reads(), {})
        self.start(Tag("classic", **QIDI_SPOOL), variables=self.printer.save_variables.allVariables)
        self.assertEqual(self.printer.slot_reads, ["slot7"])

        self.start(variables={box_rfid.TAGLESS_READS: {7: 2}})
        self.assertEqual(self.printer.slot_reads, [])
        self.tag_passes(Tag("classic", **QIDI_SPOOL), (0, 1))
        self.printer.slot7.cmd_SLOT_RFID_READ("")
        self.assertEqual(self.tagless_reads(), {})

    def test_a_slot_whose_read_qidi_accepted_reads_at_every_start_though_two_tags_answered(self):
        """On a Plus 5 (2026-12-20) QIDI took 1A's, 1B's and 1D's tags, but the last two polls of each read named
        different tags, and the next start left the three slots out as untagged. A read QIDI accepts is a tagged
        slot's, whichever tag answered last."""
        self.start(variables={box_rfid.TAGLESS_READS: {7: 1}})
        first, second = Tag("classic", **QIDI_SPOOL), Tag("classic", uid=bytes.fromhex("0badcafe"), **QIDI_SPOOL)
        reactor = self.printer.reactor
        began = reactor.now
        # Both on the spool: each poll, 0.3 s apart, finds the other tag until they turn past
        self.reader.at = lambda: (first, second)[int((reactor.now - began + .05) / .3) % 2] \
            if reactor.now < began + 1.5 else None
        self.printer.slot7.cmd_SLOT_RFID_READ("")
        self.assertEqual(self.saved[-1], self.holds(QIDI_SPOOL["block4"]))
        self.assertEqual(self.tagless_reads(), {})

    def test_the_startup_read_leaves_out_nothing_without_filament_or_valve_oil_firmware(self):
        """A slot with no filament at its inlet isn't left out. On a Box back on QIDI's firmware Valve Oil doesn't
        follow the slot's reads, so it doesn't leave the slot out."""
        self.assertEqual(self.start(variables={box_rfid.TAGLESS_READS: {7: 2}}, inlet=1), [])
        self.assertEqual(self.printer.slot_reads, [])
        self.assertEqual(self.start(variables={box_rfid.TAGLESS_READS: {7: 2}}, firmware="02.03.01.21"), [])
        self.assertEqual(self.printer.slot_reads, ["slot7"])

    def test_report_command_saves_the_whole_tag_without_its_uid(self):
        self.module(Tag("ntag", ANYCUBIC))
        gcmd = Gcmd(SLOT=7)
        self.printer.commands["VO_BOX_RFID_REPORT"](gcmd)
        path, = self.reports()
        report = json.loads(path.read_text())
        self.assertIn("_2D_", path.name)
        self.assertEqual(report["read"]["decoded"], {"format": "anycubic", "brand": "Anycubic",
                                                     "material": "PLA High Speed", "colors": ["E10600"]})
        pages = bytes.fromhex(report["read"]["pages"])
        self.assertEqual(len(pages), 180)
        self.assertEqual(pages[:9], bytes(9))
        self.assertEqual(pages[9:], ANYCUBIC[9:])
        self.assertEqual(report["ident"], {"atqa": "4400", "uid_bytes": 7, "sak": "0400"})
        self.assertIn("Anycubic PLA High Speed", gcmd.messages[-1])
        self.module(Tag("classic", blocks=BAMBU_BLOCKS, bambu=True))
        self.printer.commands["VO_BOX_RFID_REPORT"](Gcmd(SLOT=7))
        bambu, = set(self.reports()) - {path}
        report = json.loads(bambu.read_text())
        self.assertEqual(report["read"]["decoded"], {"format": "bambu", "brand": "Bambu", "material": "PLA Silk",
                                                     "colors": ["EC008C", "FF4D0A"]})
        sectors = report["read"]["readable_sectors"]
        self.assertEqual(len(sectors), 16)
        self.assertEqual(sectors["1"]["blocks"][2], BAMBU_BLOCKS[6].hex())
        self.assertNotIn(BAMBU_BLOCKS[9].hex(), json.dumps(report))  # the spool's serial number
        self.assertNotIn("c0ffee42", json.dumps(report))
        self.module(Tag("classic", blocks=BAMBU_BLOCKS, block4=BAMBU_BLOCKS[4]))
        self.printer.commands["VO_BOX_RFID_REPORT"](Gcmd(SLOT=7))
        report = json.loads(max(self.reports(), key=lambda p: p.stat().st_mtime_ns).read_text())
        self.assertEqual(report["read"]["decoded"]["material"], "PLA Silk")
        self.assertNotIn(BAMBU_BLOCKS[9].hex(), json.dumps(report))
        self.module()
        with self.assertRaises(CommandError):
            self.printer.commands["VO_BOX_RFID_REPORT"](Gcmd(SLOT=7, SECONDS=1))

    def test_test_tool_writes_only_blank_and_qidi_tags_and_reads_them_back(self):
        test = lambda **params: self.printer.commands["VO_BOX_RFID_TEST"](Gcmd(SLOT=7, **params))
        # A new NTAG213: the QIDI block and the entry's name, read back, then read by QIDI's poll.
        ntag = Tag("ntag", BLANK_NTAG)
        module = self.module(ntag)
        test(ACTION="SCAN", SECONDS=1)
        seen, = module.get_status(0)["job"]["tags"]
        self.assertEqual((seen["type"], seen["layout"], seen["writable"]), ("ntag213", "blank", True))
        self.assertNotIn(ntag.uid.hex(), json.dumps(module.get_status(0)))
        test(ACTION="WRITE", FILAMENT="QFX00", COLORS="ff0000,00FF00", NAME=1, TAG=seen["tag"])
        result = module.get_status(0)["job"]["result"]
        self.assertTrue(result["verified"])
        self.assertEqual(bytes(ntag.memory[16:32]), qidi_block("QFX00", ["FF0000", "00FF00"]))
        self.assertEqual(self.qidi_read()[:2], b"X\x00")
        # Another printer with that name under another ID gives the slot its own ID.
        self.add_to_library(Mine=entry("QFX07", "Mine"))
        module = self.module(ntag)
        self.assertEqual(self.qidi_read()[:2], b"X\x07")
        # Rewriting without the name clears it, so the ID on the tag counts again.
        test(ACTION="WRITE", FILAMENT="QFA90", COLORS="FFFFFF")
        self.assertEqual(bytes(ntag.memory[16:64]), qidi_block("QFA90", ["FFFFFF"]) + bytes(32))
        self.add_to_library(Mine=entry("QFX00", "Mine"))
        # A blank MIFARE Classic 1K tag: blocks 4-6, which QIDI's own read takes.
        classic = Tag("classic")
        self.module(classic)
        test(ACTION="WRITE", FILAMENT="QFA00", COLORS="0000FF", NAME=1)
        self.assertEqual(bytes(classic.blocks[4]), qidi_block("QFA00", ["0000FF"]))
        self.assertEqual(self.qidi_read(), bytes(classic.blocks[4]))
        # A QIDI spool's own tag, in QIDI's original layout and with QIDI's key, is written over.
        spool = Tag("classic", **QIDI_SPOOL)
        self.module(spool)
        test(ACTION="WRITE", FILAMENT="QFA00", COLORS="0000FF", NAME=1)
        self.assertEqual(bytes(spool.blocks[4]), qidi_block("QFA00", ["0000FF"]))
        self.assertEqual(self.qidi_read(), bytes(spool.blocks[4]))
        spool = Tag("classic", block4=QIDI_SPOOL_FF)
        self.module(spool)
        test(ACTION="WRITE", FILAMENT="QFA00", COLORS="0000FF", NAME=1)
        self.assertEqual(bytes(spool.blocks[4]), qidi_block("QFA00", ["0000FF"]))
        # Another brand's tag, a Bambu Lab tag, a locked tag, and a QIDI block beside other data are never written.
        for tag in (Tag("ntag", ELEGOO), Tag("ntag", ANYCUBIC), Tag("classic", blocks=BAMBU_BLOCKS, bambu=True),
                    Tag("classic", blocks=BAMBU_BLOCKS, block4=BAMBU_BLOCKS[4]), Tag("classic", key=b"\x12" * 6),
                    Tag("classic", block4=QIDI_SPOOL["block4"], blocks={5: b"\x99" * 16})):
            before = (bytes(tag.memory), {b: bytes(v) for b, v in tag.blocks.items()})
            self.module(tag)
            with self.assertRaises(CommandError):
                test(ACTION="WRITE", FILAMENT="QFA00", COLORS="0000FF")
            self.assertEqual(before, (bytes(tag.memory), {b: bytes(v) for b, v in tag.blocks.items()}))
        # The operator command writes the slot's own filament with its name, turning an empty slot's
        # spool backward until the tag comes past, and only by hand once filament is fed.
        spool = Tag("ntag", BLANK_NTAG)
        self.module()
        self.printer.jog.on_turn = lambda: setattr(self.reader, "tag", spool)  # the tag comes past
        gcmd = Gcmd(SLOT=7)
        self.printer.commands["VO_BOX_RFID_WRITE"](gcmd)
        self.assertEqual(bytes(spool.memory[16:64]), qidi_block("QFA90", ["228332"])
                         + name_field("Generic PLA"))
        self.assertEqual(self.printer.jog.moves, [(7, -10.)])
        self.assertIn("Generic PLA", gcmd.messages[-1])
        self.printer.slot7.r_endstop_state = 0
        self.printer.commands["VO_BOX_RFID_WRITE"](Gcmd(SLOT=7, FILAMENT="QFX00", COLORS="000000"))
        self.assertEqual(self.printer.jog.moves, [(7, -10.)])
        self.assertEqual(bytes(spool.memory[16:22]), qidi_block("QFX00", ["000000"])[:6])
        # Limited to one tag, a write leaves every other tag alone.
        other = Tag("ntag", BLANK_NTAG)
        self.module(other)
        with self.assertRaises(CommandError):
            test(ACTION="WRITE", FILAMENT="QFA00", COLORS="0000FF", TAG="00000000", SECONDS=1)
        self.assertEqual(bytes(other.memory), BLANK_NTAG.ljust(180, b"\0"))

    def pass_tag_at(self, tag, *ranges):
        """TAG is at the reader while slot 7's spool has turned within any of RANGES (mm, inclusive)."""
        turned = [0.]

        def on_turn():
            turned[0] += box_rfid.TURN_PIECE
            self.reader.tag = tag if any(low <= turned[0] <= high for low, high in ranges) else None
        self.printer.jog.on_turn = on_turn

    def scan(self):
        gcmd = Gcmd(SLOT=7)
        self.printer.commands["VO_BOX_RFID_SCAN"](gcmd)
        return gcmd

    def test_a_scan_turns_an_empty_slots_spool_until_its_tag_comes_past_and_reads_it(self):
        """QIDI's read on insert turns the spool only as far as the filament feeds, and slots whose tag stayed out
        of that arc never read (a Plus 5's 1C and 1D, 2026-12-17 to 2026-12-19). A scan turns the spool on an empty
        slot backward until its tag comes past, stops there, and lets QIDI's own read set the slot."""
        spool = Tag("classic", **QIDI_SPOOL)
        self.module()
        self.pass_tag_at(spool, (300, 320))
        gcmd = self.scan()
        self.assertEqual(self.printer.jog.moves, [(7, -300.)])
        self.assertEqual(self.saved, [self.holds(QIDI_SPOOL["block4"])])
        self.assertEqual(self.printer.events[-1][:2], (box_rfid.SLOT_READ_EVENT, 7))
        self.assertTrue(self.printer.events[-1][2])
        self.assertIn("reads as", gcmd.messages[-1])

    def test_a_scan_that_finds_no_tag_in_a_full_turn_says_to_turn_the_spool_over(self):
        self.module()
        with self.assertRaises(CommandError) as raised:
            self.scan()
        self.assertEqual(self.printer.jog.moves, [(7, -box_rfid.SCAN_TURN)])
        self.assertIn("Turn the spool over", str(raised.exception))
        self.assertEqual(self.saved, [])

    def test_a_tag_already_at_the_reader_counts_only_once_it_moves(self):
        """A reader serves two slots, so a tag at it before the turn may be the other slot's spool, which doesn't
        turn: it never stops the scan. This spool's own tag, at the reader when the turn starts, leaves and comes
        back a turn later."""
        neighbor = Tag("classic", uid=bytes.fromhex("0badcafe"), **QIDI_SPOOL)
        self.module(neighbor)
        self.printer.jog.on_turn = None
        with self.assertRaises(CommandError):
            self.scan()
        self.assertEqual(self.printer.jog.moves, [(7, -box_rfid.SCAN_TURN)])
        self.assertEqual(self.saved, [])

        own = Tag("classic", **QIDI_SPOOL)
        self.module(own)
        self.pass_tag_at(own, (0, 10), (500, 520))
        self.scan()
        self.assertEqual(self.printer.jog.moves, [(7, -500.)])
        self.assertEqual(self.saved, [self.holds(QIDI_SPOOL["block4"])])

    def test_a_tag_at_the_edge_of_the_reader_never_stops_the_scan(self):
        """The other slot's tag at the edge of the reader's field can drop out for a few polls. It counts only once
        it has been gone longer than the spool's own tag takes to come round again, so the scan doesn't stop for it
        and sets nothing from it."""
        neighbor = Tag("classic", uid=bytes.fromhex("0badcafe"), **QIDI_SPOOL)
        self.module(neighbor)
        self.pass_tag_at(neighbor, (0, 100), (160, box_rfid.SCAN_TURN))
        with self.assertRaises(CommandError):
            self.scan()
        self.assertEqual(self.printer.jog.moves, [(7, -box_rfid.SCAN_TURN)])
        self.assertEqual(self.saved, [])

    def test_a_scan_stops_turning_for_a_read_qidi_starts_and_leaves_it_alone(self):
        """Filament put in the reader's other slot starts QIDI's read there while the spool turns. The turn stops,
        and the scan neither cancels that read nor starts its own."""
        self.module()
        turned = [0.]

        def on_turn():
            turned[0] += box_rfid.TURN_PIECE
            if turned[0] == 100:
                self.rfid.start_rfid_read(self.printer.slot6)
        self.printer.jog.on_turn = on_turn
        with self.assertRaises(CommandError) as raised:
            self.scan()
        self.assertEqual(self.printer.jog.moves, [(7, -100.)])
        self.assertIn("QIDI started reading slot 2C's tag, so slot 2D's spool stopped turning", str(raised.exception))
        self.assertIs(self.rfid.stepper, self.printer.slot6)
        self.assertIsNotNone(self.rfid.read_rfid_timer)

    def test_a_scan_of_a_blank_tag_points_to_writing_it(self):
        """A blank tag, as a Plus 5's reader 1 found (block 4 all zeros), stops the turn but reads no filament."""
        self.module()
        self.pass_tag_at(Tag("ntag", BLANK_NTAG), (200, 230))
        with self.assertRaises(CommandError) as raised:
            self.scan()
        self.assertEqual(self.printer.jog.moves, [(7, -200.)])
        self.assertIn("VO_BOX_RFID_WRITE SLOT=7", str(raised.exception))
        self.assertEqual(self.saved, [])

    def test_a_scan_never_turns_a_slot_with_filament(self):
        self.module(Tag("classic", **QIDI_SPOOL))
        self.printer.slot7.r_endstop_state = 0
        with self.assertRaises(CommandError) as raised:
            self.scan()
        self.assertIn("has filament in it", str(raised.exception))
        self.assertEqual((self.printer.jog.moves, self.saved), ([], []))

    def test_creality_tigertag_and_opentag3d_tags_set_their_filaments(self):
        # Creality: the key from the UID opens sector 1 (as key B here) and the record names Hyper PLA.
        blocks = {4 + i: CREALITY_BLOCKS[16 * i:16 * i + 16] for i in range(3)}
        creality = Tag("classic", key=CREALITY_KEY, block4=blocks[4], blocks=blocks)
        module = self.module(creality)
        hyper = self.library.data["Creality Hyper PLA"]["filament_id"]
        self.assertEqual(self.qidi_read()[:6], hyper[2].encode() + bytes([int(hyper[3:]), 0x11])
                         + bytes.fromhex("ff6600"))
        # A Creality tag is never written over.
        self.printer.commands["VO_BOX_RFID_TEST"](Gcmd(SLOT=7, ACTION="SCAN", SECONDS=1))
        self.assertEqual(module.get_status(0)["job"]["tags"][0]["layout"], "creality")
        # TigerTag: Rosa3D, which the database lacks, gives Generic PLA, with the tag's red.
        self.module(Tag("ntag", TIGERTAG))
        self.assertEqual(self.qidi_read()[:6], b"A" + bytes([90, 0x11]) + bytes.fromhex("ff0000"))
        # OpenTag3D: the brand's entry by name, with every color; Bambu Lab is QIDI's Bambu.
        self.add_to_library(**{"Bambu PLA Silk": entry("QFL33", "Bambu")})
        self.module(Tag("ntag", opentag3d("Bambu Lab", "PLA", "Silk", ["112233", "445566"])))
        self.assertEqual(self.qidi_read()[:9], b"L" + bytes([33, 0x12]) + bytes.fromhex("112233445566"))
        self.assertEqual(self.reports(), [])

    def read_pages(self):
        return [frame[1] for frame in self.reader.log if frame[:1] == b"\x30"]

    def test_openspool_tags_set_their_filaments(self):
        """Issue #717: OpenSpool records run past the 128 bytes a slot read took, so the read goes on to the end of a
        JSON NDEF message, and only then; every other tag reads the pages it did."""
        self.module(Tag("ntag", ntag215(OPENSPOOL_BASIC)))
        self.assertEqual(self.qidi_read()[:6], b"A" + bytes([90, 0x11]) + bytes.fromhex("ffaabb"))
        self.assertEqual(self.read_pages(), list(range(4, 44, 4)))  # 147 bytes from page 4 end on page 40
        for tag in (Tag("ntag", ANYCUBIC), Tag("ntag", opentag3d("Bambu Lab", "PLA", "Silk", ["112233"])),
                    Tag("ntag", BLANK_NTAG), Tag("ntag", ntag215(qidi_block("QFA00", ["FFFFFF"])))):
            self.module(tag)
            self.qidi_read()
            self.assertEqual(self.read_pages(), list(range(4, 36, 4)))
        for path in self.reports():  # the blank tag's
            path.unlink()
        # The Snapmaker U1 extension: a subtype, more colors, with or without "#", and numbers for strings.
        self.module(Tag("ntag", ntag215(openspool(
            protocol="openspool", version="1.0", brand="Bambu", type="PLA", subtype="Silk", color_hex="#EC008C",
            additional_color_hexes=["FF4D0A", "#112233", "445566", "778899"], alpha=255, min_temp=200,
            max_temp=220, bed_min_temp=55, bed_max_temp=60, diameter=1.75, weight=1000))))
        self.assertEqual(self.qidi_read()[:15],
                         b"Z" + bytes([27, 0x14]) + bytes.fromhex("ec008cff4d0a112233445566"))
        # A subtype naming a filament of the brand's, and a tag without a brand, which is Generic's.
        self.add_to_library(**{"QIDI WOOD Rapido": entry("QFA06")})
        self.module(Tag("ntag", ntag215(openspool(protocol="openspool", type="PLA", subtype="WOOD Rapido",
                                                  brand="QIDI", color_hex="8B5A2B"))))
        self.assertEqual(self.qidi_read()[:2], b"A" + bytes([6]))
        self.module(Tag("ntag", ntag215(openspool(protocol="openspool", type="PLA", color_hex="000000"))))
        self.assertEqual(self.qidi_read()[:2], b"A" + bytes([90]))
        self.read_slot()
        self.assertEqual(self.printer.events[-1][4], {"name": "PLA", "vendor": "Generic", "material": "PLA",
                                                     "colors": ["000000"], "format": "openspool"})
        self.assertEqual(self.reports(), [])
        # A tag that leaves mid-read reads as no tag; JSON of another protocol is unknown data.
        self.module(Tag("ntag", ntag215(OPENSPOOL_BASIC)))
        self.reader.lost_after = 9
        self.assertIsNone(self.qidi_read())
        self.module(Tag("ntag", ntag215(openspool(protocol="spoolease", type="PLA", color_hex="000000"))))
        self.assertEqual(self.qidi_read(), bytes(16))
        self.assertEqual([json.loads(path.read_text())["reason"] for path in self.reports()], ["unknown"])
        # A report reads the whole tag and decodes it.
        self.module(Tag("ntag", ntag215(OPENSPOOL_BASIC)))
        self.printer.commands["VO_BOX_RFID_REPORT"](Gcmd(SLOT=7))
        report = json.loads(max(self.reports(), key=lambda p: p.stat().st_mtime_ns).read_text())
        self.assertEqual(report["read"]["decoded"], {"format": "openspool", "brand": "Generic", "material": "PLA",
                                                     "colors": ["FFAABB"]})

    def test_openspool_tags_are_written_to_ntags_with_room_and_read_back(self):
        test = lambda **params: self.printer.commands["VO_BOX_RFID_TEST"](Gcmd(SLOT=7, **params))
        spool = Tag("ntag", ntag215())
        module = self.module(spool)
        gcmd = Gcmd(SLOT=7, FILAMENT="QFZ27", COLORS="ec008c,FF4D0A", FORMAT="OPENSPOOL")
        self.printer.commands["VO_BOX_RFID_WRITE"](gcmd)
        result = module.get_status(0)["job"]["result"]
        self.assertTrue(result["verified"])
        self.assertEqual((module.get_status(0)["job"]["format"], result["reads_as"]), ("openspool", "Bambu PLA Silk"))
        self.assertIn("as OpenSpool", gcmd.messages[-1])
        self.assertEqual(json_record(spool.memory[16:]), {
            "protocol": "openspool", "version": "1.0", "type": "PLA", "color_hex": "EC008C", "brand": "Bambu",
            "min_temp": "190", "max_temp": "240", "subtype": "Silk", "additional_color_hexes": ["FF4D0A"]})
        self.assertEqual(self.qidi_read()[:9], b"Z" + bytes([27, 0x12]) + bytes.fromhex("ec008cff4d0a"))
        # An OpenSpool tag is written over in either format.
        test(ACTION="SCAN", SECONDS=1)
        seen, = module.get_status(0)["job"]["tags"]
        self.assertEqual((seen["type"], seen["layout"], seen["writable"]), ("ntag215", "openspool", True))
        test(ACTION="WRITE", FILAMENT="QFA00", COLORS="0000FF", NAME=1)
        self.assertEqual(self.qidi_read(), qidi_block("QFA00", ["0000FF"]))
        # And a QIDI-layout tag in OpenSpool; a filament no entry matches says so.
        self.add_to_library(**{"Mine": {**entry("QFX00", "Mine"), "type": "PEEK"}})
        test(ACTION="WRITE", FILAMENT="QFX00", COLORS="0000FF", FORMAT="OPENSPOOL")
        self.assertIsNone(module.get_status(0)["job"]["result"]["reads_as"])
        self.assertEqual(json_record(spool.memory[16:])["brand"], "Mine")
        # A tag that leaves mid-write reads as blank until the write ends, so the next try writes it.
        self.reader.lost_after = len(self.reader.log) + 30
        with self.assertRaises(CommandError):
            test(ACTION="WRITE", FILAMENT="QFA90", COLORS="FFFFFF", FORMAT="OPENSPOOL", SECONDS=1)
        self.assertEqual(bytes(spool.memory[16:20]), b"\x03\x00\xfe\x00")
        self.reader.lost_after = None
        test(ACTION="SCAN", SECONDS=1)
        self.assertEqual(module.get_status(0)["job"]["tags"][0]["layout"], "blank")
        test(ACTION="WRITE", FILAMENT="QFA90", COLORS="FFFFFF", FORMAT="OPENSPOOL")
        self.assertEqual(self.qidi_read()[:2], b"A" + bytes([90]))
        # An NTAG213 has no room, a MIFARE Classic tag holds no NDEF, and lock bits past page 15 stop the write;
        # a QIDI-layout write still fits each of them.
        locked = ntag215()[:0x82 * 4] + b"\x01" + ntag215()[0x82 * 4 + 1:]
        for tag in (Tag("ntag", BLANK_NTAG), Tag("classic"), Tag("ntag", locked)):
            before = (bytes(tag.memory), {b: bytes(v) for b, v in tag.blocks.items()})
            module = self.module(tag)
            with self.assertRaises(CommandError):
                test(ACTION="WRITE", FILAMENT="QFA90", COLORS="FFFFFF", FORMAT="OPENSPOOL")
            self.assertEqual(before, (bytes(tag.memory), {b: bytes(v) for b, v in tag.blocks.items()}))
            refusal = module.get_status(0)["job"]["result"].get("refusal")
            self.assertEqual(refusal, None if tag.memory == bytearray(locked) else "openspool_tag")
            test(ACTION="WRITE", FILAMENT="QFA90", COLORS="FFFFFF")
            self.assertTrue(module.get_status(0)["job"]["result"]["verified"])

    def test_openspool_records_read_back_to_every_shipped_filament(self):
        """The writer puts the rest of a filament's name after its brand and type in subtype, and the reader looks
        for it there, so each filament Valve Oil ships reads back as itself, with room on an NTAG215."""
        library = json.loads((Path(__file__).parents[3] / "installer/filaments/library.json").read_text())
        entries = {f["name"]: f["entry"] for f in library["filaments"]}
        database = box_rfid.FilamentDatabase(types.SimpleNamespace(
            lookup_object=lambda name, default=None: Library(entries)), str(self.database))
        self.module()
        for name, value in entries.items():
            nozzle = [str(int(degrees)) for degrees in value["nozzle_temperature"][:2]]
            area = klipper_rfid.openspool_pages(name, value["filament_vendor"], value["type"], nozzle, ["FFFFFF"] * 4)
            self.assertLessEqual(len(area), 0x3E * 8, name)
            read = self.decoded(Tag("ntag", ntag215(area)))
            self.assertEqual(database.match(read)[1], value["filament_id"], name)

    def test_petg_cf_of_a_brand_the_library_lacks_sets_generic_petg_cf(self):
        """Issue #913: Creality's Generic PETG-CF code and unlisted brands set QIDI PETG-CF. A brand with a PETG-CF of
        its own still sets that one."""
        library = json.loads((Path(__file__).parents[3] / "installer/filaments/library.json").read_text())
        entries = {f["name"]: f["entry"] for f in library["filaments"]}
        database = box_rfid.FilamentDatabase(types.SimpleNamespace(
            lookup_object=lambda name, default=None: Library(entries)), str(self.database))
        generic = ("Generic PETG-CF", "QFH00")
        self.assertEqual(database.match(self.makers("creality", code="00014")), generic)
        self.assertEqual(database.match(self.brands("Fennec", "PETG-CF", "PETG-CF")), generic)
        for brand in ("QIDI", "Anycubic", "Elegoo", "Bambu", "Snapmaker"):
            name = "%s PETG-CF" % brand
            with self.subTest(brand):
                self.assertEqual(database.match(self.brands(brand, "PETG-CF", "PETG-CF")), (name, entries[name]["filament_id"]))
        self.assertEqual(database.match(self.brands("Creality", "Hyper PETG-CF", "PETG-CF"))[0], "Creality Hyper PETG-CF")

    def test_a_type_of_a_brand_the_library_lacks_sets_its_generic(self):
        library = json.loads((Path(__file__).parents[3] / "installer/filaments/library.json").read_text())
        entries = {f["name"]: f["entry"] for f in library["filaments"]}
        database = box_rfid.FilamentDatabase(types.SimpleNamespace(
            lookup_object=lambda name, default=None: Library(entries)), str(self.database))
        generic = {value["type"] for value in entries.values() if value["filament_vendor"] == "Generic"}
        by_id = {value["filament_id"]: value for value in entries.values()}
        self.assertGreater(len(generic), 30)
        for kind in sorted(generic):
            with self.subTest(kind):
                found = by_id[database.match(self.brands("Fennec", kind, kind))[1]]
                self.assertEqual((found["filament_vendor"], found["type"]), ("Generic", kind))
        # Creality's tags for other brands' filament name the type alone.
        for code, (brand, material, kind) in box_rfid.CATALOG["creality_materials"].items():
            if brand == "Generic" and kind in generic:
                with self.subTest(code):
                    self.assertEqual(by_id[database.match(self.makers("creality", code=code))[1]]["type"], kind)

    def test_every_snapmaker_type_and_subtype_sets_a_snapmaker_filament(self):
        """A Snapmaker tag names its filament by type and subtype, and a lookup that missed would fall back to
        another brand's, so each pair the protocol defines finds a Snapmaker filament Valve Oil ships: the one of
        that name, or the brand's plain one of the type."""
        library = json.loads((Path(__file__).parents[3] / "installer/filaments/library.json").read_text())
        entries = {f["name"]: f["entry"] for f in library["filaments"]}
        database = box_rfid.FilamentDatabase(types.SimpleNamespace(
            lookup_object=lambda name, default=None: Library(entries)), str(self.database))
        snapmaker = {name: value["filament_id"] for name, value in entries.items()
                     if value["filament_vendor"] == "Snapmaker"}
        self.module()
        for main, kind in enumerate(("PLA", "PETG", "ABS", "TPU", "PVA"), 1):
            for code, subtype in enumerate((None, "Basic", "Matte", "SnapSpeed", "Silk", "Support", "HF", "95A", "95A HF")):
                # Block 4: protocol version 1, the MAIN type, the subtype, tray 0, and one color.
                header = bytes.fromhex("0100%02x00%02x0000000100" % (main, code)).ljust(16, b"\0")
                decoded = self.decoded(Tag("classic", snapmaker=True, blocks={**SNAPMAKER_BLOCKS, 4: header}))
                name, filament_id = database.match(decoded)
                named = "Snapmaker %s" % decoded.material
                expected = named if named in snapmaker else "Snapmaker %s" % kind
                with self.subTest("%s %s" % (kind, subtype)):
                    self.assertEqual(decoded.kind, kind)
                    self.assertEqual((name, filament_id), (expected, snapmaker[expected]))


@needs_library
class IdentTest(unittest.TestCase):
    def test_another_readers_ident_is_what_a_box_reader_selects(self):
        """A tag's Spoolman spool is saved by a hash of its UID, so a tag read on the USB reader must be the same one in a
        Box slot, or its spool would not follow it between them. ident_for builds the Box's select answer."""
        for tag in (Tag("ntag"), Tag("classic"), Tag("classic", uid=bytes.fromhex("04a1b2c3d4e5f6"))):
            self.assertEqual(klipper_rfid.ident_for(tag.uid, tag.sak), Reader(tag).select()["data"])
        self.assertEqual(len(klipper_rfid.ident_for(bytes(range(1, 11)), 0x00)), 20)
        self.assertIsNone(klipper_rfid.ident_for(b"\x01\x02", 0x00))


if __name__ == "__main__":
    unittest.main()
