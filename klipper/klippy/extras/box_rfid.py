# Valve Oil: the spool tag readers in a QIDI Box, in place of QIDI's
# compiled box_rfid.so
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# vo_klippy.so (rust/crates/vo-klippy/src/tag/) has everything between the
# reader and what a tag says. It selects a tag, opens it, reads or writes
# it, tells its layout, and decides when a slot's read has found its tag. It
# does that on the serial thread, which takes a reply and sends the next
# command. This module has what only Klipper's Python can do. It reads the
# config, sets the reader up, keeps the timer, and gives QIDI's box_stepper
# and box_extras the read they start and the filament it finds.
#
# vo_box_rfid adds the filament library, as a reader's listener, for the
# tags that name a filament by its maker's name for it. Without it a slot
# takes only QIDI's own blocks, as with QIDI's module.
#
# Nothing here waits for the Box. A reader that doesn't answer is no tag, and
# a slot's read always ends by itself, with the slot as it was when no tag
# was found. Without the library no tag is read, and the slot's read ends at
# once.
import logging
import chelper, vo_klippy
from . import bulk_sensor, bus

SPI_MODE, SPI_SPEED = 0, 5000000
SELECT_CMD = "fm17550_select oid=%c"
TRANSCEIVE_CMD = "fm17550_transceive oid=%c data=%*s"
READ_CARD_CMD = "fm17550_read_card_cb oid=%c"
# Each command and its reply, in the library's order. The first two are the
# Valve Oil Box firmware's.
COMMANDS = (
    (SELECT_CMD, "fm17550_select_return oid=%c status=%c data=%*s"),
    (TRANSCEIVE_CMD, "fm17550_transceive_return oid=%c status=%c data=%*s"),
    (READ_CARD_CMD, "fm17550_read_card_return oid=%c status=%c data=%*s"),
)
TRANSCEIVE = 1
# What the library is asked to do (link.rs, vo_tag_start)
LOOK, LOOK_TWICE, READ, INSPECT, WRITE, REPORT, SLOT, QIDI_SLOT = range(1, 9)
# What it asks for (vo_tag_step)
DONE, WAITING, EXCHANGE, QUESTION = range(4)
LOOKED, WROTE = 1, 2
# How a slot's read ends (slot.rs)
ACCEPTED, NO_TAG, UNRECOGNIZED = 1, 2, 3
# A block that is no use, for a tag that is there
UNUSABLE = bytes(16)
# The library's numbers for what it found (layout.rs and card.rs)
LAYOUTS = (None, "qidi", "qidi+name", "qidi_legacy", "anycubic", "elegoo",
           "bambu", "creality", "tigertag", "opentag3d", "openspool",
           "snapmaker", "blank", "unknown", "locked", "read_failed",
           "unsupported")
TAGS = (None, "mifare_classic", "type2", "sak")
HELD = (None, "blocks_4_6", "block_4", "pages", "bambu", "snapmaker",
        "sectors")
HELD_BLOCKS = {"bambu": (1, 2, 4, 5, 16), "snapmaker": (1, 4, 5)}
KEYS = (None, "default", "mad", "ndef", "bambu", "snapmaker", "creality",
        "creality_b")
# How soon a read tries again while the reader is doing something else
BUSY_TIME = .02

# A reader's walk in vo_klippy.so, for a Box's reader on its link or, with no
# link, one whose exchanges the caller makes
class Walker:
    def __init__(self, link=None):
        loaded = vo_klippy.get_lib()
        if loaded is None:
            raise ValueError("Klipper's vo_klippy.so can't be used")
        self.ffi, self.lib = ffi, lib = loaded
        if lib.vo_tag_found_bytes() != ffi.sizeof("struct vo_tag_found"):
            raise ValueError("vo_klippy.so is another release's")
        size = lib.vo_tag_bytes()
        # uint64_t for 8-byte alignment
        self.state = ffi.new("uint64_t[]", (size + 7) // 8)
        self.link = link
        if lib.vo_tag_init(self.state, size,
                           ffi.NULL if link is None else link) != 0:
            raise ValueError("vo_tag_init failed")
        self.out = ffi.new("struct vo_tag_out *")
        self.found = lib.vo_tag_found(self.state)
    def start(self, what, ident=None, data=b"", openspool=False):
        NULL = self.ffi.NULL
        return self.lib.vo_tag_start(
            self.state, what, NULL if ident is None else bytes(ident),
            openspool, data or NULL, len(data)) == 0
    def step(self, now):
        if self.lib.vo_tag_step(self.state, now, self.out) != 0:
            raise ValueError("vo_tag_step failed")
        return self.out
    # Answers a question or an exchange. data None is no tag, or a failed
    # exchange
    def answer(self, now, data=b"", logged_in=False):
        if self.lib.vo_tag_answer(
                self.state, now, data is not None, logged_in,
                data or self.ffi.NULL, len(data or b"")) != 0:
            raise ValueError("vo_tag_answer failed")
    def stop(self):
        self.lib.vo_tag_stop(self.state)
    # Reads the tag at a reader whose card makes the exchanges. Its select
    # gives the tag's select answer (ident_for) or None, its login whether it
    # opened the block, and its read 16 bytes or None
    def read_with(self, card):
        self.start(READ)
        while True:
            out = self.step(0.)
            if out.doing == DONE:
                return self.found
            if out.what == 1:
                self.answer(0., card.select())
            elif out.what == 2:
                opened = card.login(out.block, bytes(out.key), out.second)
                self.answer(0., b"" if opened else None, opened)
            else:
                self.answer(0., card.read(out.block))

# The walker of a Box's reader, on the Box's serial queue. Klipper's own
# command queue for the reader's SPI bus keeps the order.
class BoxWalker(Walker):
    def __init__(self, mcu, oid, cmd_queue):
        loaded = vo_klippy.get_lib()
        if loaded is None:
            raise ValueError("Klipper's vo_klippy.so can't be used")
        ffi = loaded[0]
        ffi_main, ffi_lib = chelper.get_ffi()
        address = lambda value: int(ffi_main.cast("uintptr_t", value))
        parser = mcu._serial.get_msgparser()
        link = ffi.new("struct vo_tag_link *")
        sinks = []
        for i, (command, reply) in enumerate(COMMANDS):
            try:
                source = bulk_sensor.SerialSink.find(mcu, oid, reply)
                encoded = bytes(parser.lookup_command(command).encode(
                    [oid, b""] if i == TRANSCEIVE else [oid]))
            except parser.error:
                continue
            if source is None:
                raise ValueError("c_helper.so can't hand its replies over")
            sq, prefix = source
            if i == TRANSCEIVE:
                # Up to the data's length
                encoded = encoded[:-1]
            for into, data in ((link.commands[i], encoded),
                               (link.replies[i], bytes(prefix))):
                into.len = len(data)
                into.bytes = data.ljust(8, b"\0")
            sinks.append((i, sq, prefix))
        if not sinks:
            raise ValueError("the Box's firmware reads no tags")
        # Whether the Box can read any tag, and not only as QIDI's module
        self.reads_all = len([i for i, _, _ in sinks if i < 2]) == 2
        self.cmd_queue = cmd_queue
        link.serialqueue = ffi.cast("void *", address(sinks[0][1]))
        link.command_queue = ffi.cast("void *", address(cmd_queue))
        link.send = ffi.cast("vo_tag_send_fn",
                             address(ffi_lib.serialqueue_send))
        Walker.__init__(self, link)
        self.sinks = [bulk_sensor.SerialSink(
            mcu, sq, prefix, ffi, self.lib.vo_tag_sink,
            self.lib.vo_tag_sink_of(self.state, i))
            for i, sq, prefix in sinks]

class BoxRFID:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.name = config.get_name().split()[-1]
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.spi = bus.MCU_SPI_from_config(config, SPI_MODE,
                                           default_speed=SPI_SPEED)
        self.mcu = self.spi.get_mcu()
        self.oid = self.mcu.create_oid()
        self.mcu.add_config_cmd("query_fm17550 oid=%d rest_ticks=0"
                                % (self.oid,), on_restart=True)
        self.mcu.add_config_cmd("config_fm17550 oid=%d spi_oid=%d"
                                % (self.oid, self.spi.get_oid()))
        self.printer.register_event_handler("klippy:connect", self._connect)
        self.printer.register_event_handler("klippy:disconnect",
                                            self._disconnect)
        self.walker = None
        # Why no tag can be read since Klipper started, or None
        self.unreadable = None
        # vo_box_rfid's, for a Box that reads every tag. Its looked, wrote,
        # and read_ended take what the library found, and looked gives the
        # block a tag is worth, UNUSABLE, or None for no tag
        self.listener = None
        # The slot's read, which vo_box_motion looks at too. The slot's
        # box_stepper, the timer while the read runs, and whether it began.
        self.stepper = None
        self.read_rfid_timer = None
        self.is_reading = False
        # Whether the last slot's read took a tag
        self.took_tag = False
        # Whether a command has the reader
        self.is_taken = False
    def _connect(self):
        try:
            self.walker = BoxWalker(self.mcu, self.oid,
                                    self.spi.get_command_queue())
        except Exception as e:
            self.unreadable = str(e)
            logging.exception("box_rfid %s: no tag can be read", self.name)
    # Ends any walk, which would send on the link the sinks then let go of
    def _disconnect(self):
        self._stop()
        if self.walker is not None:
            self.walker.stop()
        self.walker, self.unreadable = None, "Klipper is restarting"
    # Whether this Box reads the tags of every maker (vo_box_rfid)
    def reads_all(self):
        return self.walker is not None and self.walker.reads_all
    # The select answer of the tag the last look selected
    def selected(self):
        return bytes(self.walker.found.tag.ident)
    # The moves the slot's spool turns in while its read runs, as (speed,
    # acceleration) each. The read then takes only a tag that turns with it
    def spool_turns(self, legs):
        if self.walker is not None:
            flat = [float(value) for leg in legs for value in leg]
            self.walker.lib.vo_tag_spool_turns(
                self.walker.state, self.walker.ffi.new("double[]", flat),
                len(legs))
    def spool_stopped(self):
        if self.walker is not None:
            self.walker.lib.vo_tag_spool_stopped(self.walker.state)
    # What the slot's read writes to the blank tag of this ID, once it comes
    # past. None for nothing
    def write_next(self, tag, area):
        self.walker.lib.vo_tag_write_next(
            self.walker.state, int(tag or "0", 16),
            area or self.walker.ffi.NULL)
    # QIDI's box_stepper and box_extras start and stop a slot's read
    def start_rfid_read(self, stepper):
        self.stop_read()
        self.stepper = stepper
        self.took_tag = False
        self.spool_turns(())
        if self.walker is None:
            self.gcode.respond_info("Slot %s's spool tag can't be read: %s" % (
                stepper.stepper_label, self.unreadable))
            return
        self.is_reading = False
        self.read_rfid_timer = self.reactor.register_timer(
            self._read, self.reactor.NOW)
    def stop_read(self):
        if self.read_rfid_timer is not None:
            self._say_no_tag()
            self._stop()
    def _stop(self):
        timer, self.read_rfid_timer = self.read_rfid_timer, None
        if timer is not None:
            self.reactor.unregister_timer(timer)
        if self.is_reading:
            self.is_reading = False
            self.walker.stop()
    def _say_no_tag(self):
        self.gcode.respond_info("%s did not recognize the filament"
                                % (self.stepper.stepper_label,))
    def _read(self, eventtime):
        try:
            waketime = self._step()
        except Exception:
            # A read that fails leaves the slot as it was
            logging.exception("box_rfid %s: a read failed", self.name)
            waketime = None
        if waketime is not None:
            return waketime
        self._stop()
        return self.reactor.NEVER
    # The read's next step. When it is due again, or None once it ended
    def _step(self):
        if self.printer.is_shutdown():
            return None
        walker = self.walker
        now = self.reactor.monotonic()
        if not self.is_reading:
            if self.is_taken or not walker.start(
                    QIDI_SLOT if self.listener is None else SLOT):
                return now + BUSY_TIME
            self.is_reading = True
            if self.listener is not None:
                self.listener.read_begins()
        out = walker.step(now)
        while out.doing == QUESTION:
            if out.what == LOOKED:
                walker.answer(now, self._block())
            else:
                if self.listener is not None:
                    self.listener.wrote(walker.found)
                walker.answer(now)
            now = self.reactor.monotonic()
            out = walker.step(now)
        if out.doing == DONE:
            self.is_reading = False
            self._ended(walker.found)
            return None
        return now + out.wait
    # The block a tag is worth for its slot
    def _block(self):
        tag = self.walker.found.tag
        if self.listener is not None:
            try:
                return self.listener.looked(self.walker.found)
            except Exception:
                logging.exception("box_rfid %s: a tag's filament wasn't found",
                                  self.name)
                return None
        return bytes(tag.block) if tag.has_block else None
    def _ended(self, found):
        stepper, slot = self.stepper, found.slot
        self.read_rfid_timer = None
        self.took_tag = slot.end == ACCEPTED
        if self.took_tag:
            self._save(stepper, bytes(slot.block))
        elif slot.end == UNRECOGNIZED:
            self.gcode.respond_info("Unrecognized label read in %s"
                                    % (stepper.stepper_label,))
        else:
            self._say_no_tag()
        if self.listener is not None:
            self.listener.read_ended(found)
    # Gives the slot the filament and colors a block names
    def _save(self, stepper, block):
        filament_id, colors = filament(block)
        say = self.gcode.respond_info if block[2] >> 4 else logging.info
        say("rfid_respond:filament_id=%s version=%d color_array=%s slot=%s" % (
            filament_id, block[2] >> 4, colors, stepper.stepper_name))
        number = stepper.stepper_name[4:]
        save = stepper.box_extras.save_variable
        save("filament_slot" + number, filament_id)
        save("color_slot" + number, colors)
    # Runs one walk for a command and gives what it found. None while a slot's
    # read has the reader
    def run(self, what, **options):
        if self.read_rfid_timer is not None or self.is_taken:
            return None
        walker = self.walker
        if not walker.start(what, **options):
            return None
        self.is_taken = True
        try:
            while True:
                now = self.reactor.monotonic()
                out = walker.step(now)
                if out.doing == DONE:
                    return walker.found
                if self.printer.is_shutdown():
                    walker.stop()
                    return None
                self.reactor.pause(now + out.wait)
        finally:
            self.is_taken = False

# A C string of the library's as text
def text(field):
    return vo_klippy.get_lib()[0].string(field).decode()

def colors_of(colors, count):
    return ["%02X%02X%02X" % tuple(colors[3 * i:3 * i + 3])
            for i in range(count)]

def _rgb(colors):
    return bytes.fromhex("".join(colors)), len(colors)

# The filament ID and colors a QIDI block names, or None
def filament(block):
    ffi, lib = vo_klippy.get_lib()
    out = ffi.new("struct vo_tag_filament *")
    if lib.vo_tag_filament(bytes(block), out) != 0:
        return None
    return text(out.id), colors_of(out.colors, out.color_count)

# The 48 bytes a tag holds for a filament, its QIDI block and then its name.
# None when the name is too long for one
def tag_area(filament_id, colors, name=None):
    ffi, lib = vo_klippy.get_lib()
    out = ffi.new("uint8_t[48]")
    rgb, count = _rgb(colors)
    if lib.vo_tag_area(filament_id.encode(),
                       ffi.NULL if name is None else name.encode(),
                       rgb, count, out) != 0:
        return None
    return bytes(out)

# The pages from page 4 on that hold an OpenSpool record of a filament.
# nozzle has its lowest and highest temperature as text, or is None
def openspool_pages(name, vendor, kind, nozzle, colors):
    ffi, lib = vo_klippy.get_lib()
    low, high = [t.encode() for t in nozzle] if nozzle else [ffi.NULL] * 2
    rgb, count = _rgb(colors)
    args = (name.encode(), vendor.encode(), kind.encode(), low, high, rgb,
            count)
    size = lib.vo_tag_openspool(*args, ffi.NULL, 0)
    out = ffi.new("uint8_t[]", size)
    lib.vo_tag_openspool(*args, out, size)
    return bytes(out)

# The select answer a Box's reader gives for a tag of this UID and SAK, for
# another reader's card, or None for a UID no tag has
def ident_for(uid, sak):
    ffi, lib = vo_klippy.get_lib()
    out = ffi.new("uint8_t[20]")
    if lib.vo_tag_ident(bytes(uid), len(uid), sak, out) != 0:
        return None
    return bytes(out)

def load_config_prefix(config):
    return BoxRFID(config)
