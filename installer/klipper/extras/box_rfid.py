# QIDI Box RFID tags for Valve Oil: Anycubic, Elegoo, Bambu Lab, Creality,
# TigerTag, OpenTag3D, OpenSpool, and Snapmaker spools.
#
# Tags are decoded against Valve Oil's filament library
# (vo_filament_library), or QIDI's filament-0.4.json while the library can't
# be read. Nothing here writes either. A vendor tag never decodes to an
# entry whose nozzle maximum is above the [extruder] max_temp (315 C on the
# Smart 5), since QIDI's Box loads, and from Max 4 01.01.07.02 and Plus 5
# 01.01.02.02 its print-start flush, heat to int(nozzle_temperature[1]) with
# no limit of their own.
#
# Klipper's box_rfid reads the tags, with vo_klippy.so
# (rust/crates/vo-klippy/src/tag/), which has the keys, the layouts, and
# what makes a slot's read take a tag. This module is a reader's listener
# there. It says which filament a tag names here, keeps what the interfaces
# show, and has the commands. It listens only on a USB Box running the Valve
# Oil Box firmware (fm17550_select and fm17550_transceive). A Box on any
# other firmware reads only QIDI's blocks, by itself.
#
# A vendor's tag is turned into a QIDI block for the matching library entry,
# which vo_klippy.so finds (box_filament.rs): the brand's filament by name,
# then the brand's plain filament of that type, then Generic's. The tag
# layouts are in openspec/observations/qidi-box/material-metadata.md.
#
# What is known of the slots' tags, and what follows when one is read,
# written, or answered for, is vo_klippy.so's too (box_tags.rs): the blank tag
# questions, the slots read from a tag, and the reads the start-up read leaves
# out, all below. This module saves it, asks for the reads, and says what it is
# told to.
#
# VO_BOX_RFID_WRITE writes a filament (the slot's own unless given) to the
# spool tag in a slot: QIDI's v1 block, then the library entry's name (in
# MIFARE blocks 5-6 or NTAG pages 8-15). A read gives the slot the ID here
# of the filament that had the tag's ID and name, on this printer or a
# paired one, whatever it is called now (vo_filament_library's
# tag_filament). Else, when this printer's library has the name under
# another ID, the read gives that ID, so tags for entries an operator added
# read the same anywhere. With FORMAT=OPENSPOOL it writes an OpenSpool
# record instead, to an NTAG with room for it: the entry's brand, type, the
# rest of its name as the subtype, colors, and nozzle range. Only blank tags
# and tags already holding a QIDI block or OpenSpool data are written, and
# each write is read back. A spool on an empty slot's rollers is turned
# backward (the slot motor drives the roller, as for vo_box_spool_roll)
# through vo_box_slot_jog until its tag comes past, polling the reader after
# each TURN_PIECE; with filament in the slot the operator turns it by hand.
#
# A slot read that takes no tag, while a blank tag came past the reader,
# asks which filament the spool is: get_status's blank_tags lists the slot,
# and the Valve Oil UI and VO screen ask. A reader serves two slots, and the
# other slot's spool doesn't turn during this one's read, so a blank tag
# counts only when it was away from the reader for the read's first or last
# three polls and for at least half of them, and only when it is the one
# such tag.
#
# VO_BOX_RFID_BLANK_TAG SLOT= FILAMENT= COLORS= answers: the slot is set to
# that filament at once, and the tag is written when it next comes past the
# reader in a read of that slot, after it was away for three polls in a row,
# and the answer starts that read when the Box may read now. The read then
# takes the written block, and a tag left partly written is written again. A
# tag that refuses the write isn't asked about again. While a print runs,
# only a slot the print doesn't use is answered. IGNORE=1 never asks for
# that tag again. Questions and answers are kept in BLANK_TAGS and dropped
# when a read of the slot takes a tag, or its filament leaves.
#
# VO_BOX_RFID_SCAN finds and reads the tag of a spool on an empty slot's
# rollers: the spool turns backward up to SCAN_TURN, a little over one full
# turn, until a tag comes past, and the slot's own read then reads it where
# it stopped, so the slot is set as when filament is inserted. A tag already
# at the reader when the turn starts may be the other slot's, since a reader
# serves two, so it counts only once it has left the reader for
# SCAN_PARKED_POLLS polls in a row. A spool's own tag is gone for most of
# each turn, and the other slot's spool doesn't turn, so a long gap keeps a
# tag at the edge of the reader's field from counting. The turn stops if a
# slot's read starts on the reader, such as for filament put in the other
# slot, and the scan then leaves that read alone.
#
# A slot's read in a run to the hub (vo_box_motion's hub_run) takes only a
# tag that turns with the slot's spool, since the other slot's tag can sit
# at the reader and answer every poll (issue 933). It takes a tag that has
# been away from the reader once it was read twice, also when it has gone
# past again by then. A read that finds only a tag that stayed accepts none,
# so the slot keeps its filament and spool, and the console says so. A tag
# that turns with the spool and is no use ends the read.
#
# VO_BOX_RFID_TEST is the hardware test tool behind it: it scans a reader
# for every tag it selects, or writes with every option exposed. Both
# publish their progress and result in this object's status under "job".
#
# A slot whose read took a tag is listed in get_status's slot_tags with the
# tag's format (qidi, openspool, bambu, and so on), which the Valve Oil UI
# and VO screen show as a chip on the slot. It is kept in TAGGED_SLOTS until
# a read of the slot accepts no tag or its filament leaves.
#
# Each slot read (a spool inserted, or READ_RFID) ends with the
# SLOT_READ_EVENT Klipper event: the slot, a short hash of the UID of the
# tag it took, its UID as hex and the profile, or None when it took no tag
# or its two confirming reads came from different tags. vo_spool_library
# uses it to give the slot the spool that tag belongs to, and passes the UID
# only to where spools are kept, the printer's spool library or Spoolman.
# Logs and saved variables name tags by the hash.
#
# vo_box_motion's insert part runs the start-up read (_VO_BOX_START_UP),
# which keeps Klipper busy until it ends, about 30 s for each slot with
# filament whose tag can't be read. While it runs, get_status's init_read is
# true, so the installer can say what it waits for. While a Valve Oil
# install runs it holds the boot ID in SKIP_INIT_READ, and the read is left
# out until the next Klipper start (start_up_read_skipped).
#
# A slot whose last two reads found no tag and whose filament hasn't left
# its inlet since would read nothing again, so the start-up read leaves it
# out (start_up_left_out). TAGLESS_READS counts each slot's tagless reads in
# a row with filament at the inlet. A read that takes a tag clears the
# slot's count, and so does any change of its inlet sensor Valve Oil sees.
# Two reads, so a tagged spool whose read missed once is read again at the
# next start. Only slots on a reader with the Valve Oil Box firmware are
# left out. Tagged slots read at every start, so a tagged spool swapped with
# the printer off is still found.

import collections
import contextlib
import json
import logging
import math
import os
import time
import types

from . import box_rfid as klipper_rfid
from .vo_box_spool_roll import box_busy
from .vo_filament_catalog import CATALOG
from .vo_printer_state import (print_state, printing, saved_variables,
                               save_variable, slot_label)
from .vo_save_variables_fast import with_percent, without_percent

DATABASE_DIR = "/home/qidi/QIDI_Client/resource/filament_config"  # QIDI's list, while the library is unreadable
SKIP_INIT_READ = ".vo_skip_box_rfid_read"  # in printer_data; installer/runtime/startup_rfid_skip.py
BOOT_ID = "/proc/sys/kernel/random/boot_id"
MAX_AUTOMATIC_REPORTS = 20
NAME_LENGTH = 28  # bytes a tag has for a filament's name
TEST_INTERVAL = 0.2
TURN_PIECE, TURN_SPEED = 10., 20.
SCAN_TURN = 700.  # mm: one spool turn took 450 to 650 mm of backward slot motion (2026-11-16)
SCAN_PARKED_POLLS = 20  # polls (200 mm) a tag at the reader when a scan starts must be gone for before it counts;
# a tag passes in 10 to 30 mm of each 450 to 650 mm turn (2026-11-16)
QIDI_READ_WAIT, QIDI_READ_POLL = 32., 0.3  # s: a slot's read polls every 0.3 s for up to 30 s
WRITE_TURN = 800.  # a little over one turn of a full spool (450-650 mm on a Plus 5)
SLOT_READ_EVENT = "vo_box_rfid:slot_read"
BLANK_TAGS, IGNORED_BLANK_TAGS = "vo_box_blank_tags", "vo_box_ignored_blank_tags"
REREAD_DELAY = 1.
# saved variable: {slot: {"format": the format of the tag its spool was read from, "loaded": its filament has been in}}
TAGGED_SLOTS = "vo_box_tagged_slots"
TAGLESS_READS = "vo_box_tagless_reads"  # saved variable: {slot: tagless reads in a row with its filament in}
INLET_WATCH = 1.  # s between looks at the slots' inlets
SLOTS = 16

# What a vendor tag says: the brand, its name for the filament, colors, the
# base material type when the tag gives one, the tag format, and the library's
# own struct of it, which the filament is found by.
Decoded = collections.namedtuple("Decoded", "brand material colors kind layout raw")
# What VO_BOX_RFID_WRITE writes: the format, the bytes from MIFARE block 4 or
# NTAG page 4, and the library entry's name.
TagData = collections.namedtuple("TagData", "layout data name")


def is_filament_id(value):
    """True for IDs shaped like QFA00, the only shape a QIDI v1 block can carry."""
    return (isinstance(value, str) and len(value) == 5 and value.startswith("QF")
            and "A" <= value[2] <= "Z" and value[3:].isdigit())


class FilamentDatabase:
    """The filament library through vo_filament_library, or QIDI's
    filament-0.4.json while the library can't be read: name lookups and the
    entry a vendor tag decodes to (box_filament.rs)."""

    def __init__(self, printer, directory, limit=None):
        self.printer = printer
        self.path = os.path.join(directory, "filament-0.4.json")
        self.limit = math.inf if limit is None else limit  # the [extruder] max_temp
        self.cache = (None, {})
        self.encoded = (None, b"")
        self.matched = (None, (None, None))

    def _library(self):
        library = self.printer.lookup_object("vo_filament_library", None)
        return library.entries() if library is not None else None

    def id_for_tag(self, tag_id, tag_name):
        """The ID here of the filament a tag with this ID and name is for, or
        None when neither says."""
        library = self.printer.lookup_object("vo_filament_library", None)
        return (library.tag_filament(tag_id, tag_name) if library is not None else None) or self.id_for(tag_name)

    def list_name(self):
        return "the filament library" if self._library() is not None else "QIDI's filament list"

    def text(self):
        """The list as JSON, as vo_klippy.so reads it."""
        return json.dumps(self.entries()) if self._library() is None else \
            self.printer.lookup_object("vo_filament_library").text()

    def entries(self):
        library = self._library()
        if library is not None:
            return library
        try:
            mtime = os.stat(self.path).st_mtime
            if self.cache[0] != mtime:
                with open(self.path) as handle:
                    self.cache = (mtime, json.load(handle))
        except (OSError, ValueError):
            logging.exception("vo_box_rfid: cannot read %s", self.path)
        return self.cache[1]

    def match(self, decoded):
        """(name, ID) of the entry a decoded vendor tag sets, or (None,
        None). A tag at the reader is asked about at each poll."""
        entries = self.entries()
        if self.encoded[0] is not entries:
            self.encoded = (entries, self.text().encode())
        asked = (self.encoded, decoded.raw, decoded.layout)
        if self.matched[0] != asked:
            found = named_tag(decoded.raw, decoded.layout, self.encoded[1], self.limit) or {}
            self.matched = (asked, (found.get("name"), found.get("id")))
        return self.matched[1]

    def name_for(self, filament_id):
        return next((name for name, entry in self.entries().items()
                     if hasattr(entry, "get") and entry.get("filament_id") == filament_id), None)

    def id_for(self, name):
        entry = self.entries().get(name)
        filament_id = entry.get("filament_id") if hasattr(entry, "get") else None
        return filament_id if is_filament_id(filament_id) else None


# What a walk found. The select status; the tag by a short hash of its UID, and its UID as hex; the tag type
# ("mifare_classic", "type2", or "sak_xx") and layout (a decoded format, "qidi", "read_failed", "locked", "unknown", or
# "unsupported"); the decoded vendor tag, or a QIDI block with the name after it; the data a report keeps; the page whose
# read failed; whether the tag is blank; and the select's answer without the UID.
TagRead = collections.namedtuple("TagRead", "status id uid tag layout decoded block name data page blank ident",
                                 defaults=(None,) * 9 + (False, None))
BAMBU = "bambu"
VENDORS = ("creality", "elegoo", "tigertag", BAMBU, "anycubic", "opentag3d", "openspool", "snapmaker")
NAMES = json.dumps(CATALOG).encode()  # the names of the makers' numbers


def named_tag(raw, layout, library=b"{}", limit=math.inf):
    """What RAW, the bytes of a struct vo_tag_decoded of LAYOUT, calls its spool, and LIBRARY's filament for it
    (vo_klippy.tag_filament)."""
    return klipper_rfid.vo_klippy.tag_filament(raw, klipper_rfid.LAYOUTS.index(layout), library, NAMES, limit)


def decoded_tag(found, layout):
    """The library's struct vo_tag_decoded as Decoded, with the catalog's names for the makers' numbers, or None when it
    holds no vendor's data, or a code nobody knows."""
    if layout not in VENDORS:
        return None
    ffi = klipper_rfid.vo_klippy.get_lib()[0]
    raw = bytes(ffi.buffer(ffi.addressof(found)))
    named = named_tag(raw, layout)
    if named is None:
        return None
    return Decoded(named["brand"] or "", named["material"] or "",
                   klipper_rfid.colors_of(found.colors, found.color_count), named["kind"], layout, raw)


def text(field):
    return klipper_rfid.text(field)


def tag_type(tag):
    kind = klipper_rfid.TAGS[tag.kind]
    return "sak_%02x" % (tag.sak,) if kind == "sak" else kind


def tag_data(found):
    """What a report keeps of a tag, from the library's memory."""
    tag = found.tag
    held, data = klipper_rfid.HELD[tag.held], bytes(found.memory)[:tag.held_len]
    if held == "pages":
        return {"first_page": 4, "pages": data.hex()}
    if held in ("blocks_4_6", "block_4"):
        return {held: data.hex()}
    if held in klipper_rfid.HELD_BLOCKS:
        return {"blocks": {str(block): data[16 * i:16 * i + 16].hex()
                           for i, block in enumerate(klipper_rfid.HELD_BLOCKS[held])}}
    return {}


def tag_read(found):
    """The library's struct vo_tag_found as a TagRead."""
    tag = found.tag
    if tag.status != 1:
        return TagRead(tag.status)
    layout = klipper_rfid.LAYOUTS[tag.layout]
    decoded = decoded_tag(tag.decoded, layout)
    if decoded is None and layout in VENDORS:
        layout = "unknown"
    return TagRead(1, "%08x" % (tag.id,), bytes(tag.uid)[:tag.uid_len].hex().upper(), tag_type(tag), layout, decoded,
                   bytes(tag.block) if tag.has_block else None, text(tag.name) or None, tag_data(found),
                   tag.page if tag.page >= 0 else None, bool(tag.blank), redacted_ident(tag))


def redacted_ident(tag):
    """ATQA, UID length, and SAKs; never UID bytes."""
    ident, levels = bytes(tag.ident), {4: 1, 7: 2}.get(tag.uid_len, 3)
    return {"atqa": ident[0:2].hex(), "uid_bytes": tag.uid_len, "sak": ident[17:17 + levels].hex()}


class TagReader:
    """One Box reader. It listens to Klipper's box_rfid for the slots' reads, and runs the commands' own walks."""

    def __init__(self, owner, name, rfid):
        self.owner, self.name, self.rfid = owner, name, rfid
        self.last, self.last_tag = {}, {}  # latest look, and latest look that found a tag
        rfid.listener = self

    def slot(self):
        """The slot the reader's read is of."""
        return _stepper_slot(self.rfid.stepper)

    def walk(self, what, **options):
        """What one walk of a command's found, or None while a slot's read has the reader."""
        return self.rfid.run(what, **options)

    def report_info(self):
        mcu = self.rfid.mcu
        return {"reader": self.name, "box_mcu": mcu.get_name(), "box_firmware": mcu.get_status().get("mcu_version")}

    def _record(self, **info):
        self.last = dict(info, time=self.owner.reactor.monotonic())
        if info.get("tag"):
            self.last_tag = self.last

    # ------------------------------------------------- a slot's read, from box_rfid
    def read_begins(self):
        self._set_waiting_write()

    def _set_waiting_write(self):
        """The filament answered for the slot's blank tag, for the read to write when that tag comes past."""
        tag, area = self.owner.waiting_write(self.slot())
        self.rfid.write_next(tag, area.data if area is not None else None)

    def looked(self, found):
        """The QIDI block the tag at the reader is worth, UNUSABLE for one that is no use, or None for no tag."""
        self._set_waiting_write()
        read = tag_read(found)
        if read.status != 1:
            self._record(tag=None, status=read.status)
            return None
        if read.layout == "read_failed":
            # The tag left the field mid-read, so the read goes on.
            self._record(tag=read.tag, layout="read_failed", **({} if read.page is None else {"page": read.page}))
            return None
        if read.decoded is not None:
            return self._vendor_block(read)
        if read.block is not None:
            self._record(tag=read.tag, layout="qidi", name=read.name)
            return self.owner.named(read.block, read.name)
        self._record(tag=read.tag, layout=read.layout, **({"blank": True} if read.blank else {}))
        self.owner.capture(self, read, read.layout)
        return klipper_rfid.UNUSABLE

    def _vendor_block(self, read):
        """QIDI's block for a decoded vendor tag's database entry."""
        decoded = read.decoded
        name, filament_id = self.owner.database.match(decoded)
        self._record(tag=read.tag, layout=decoded.layout, brand=decoded.brand, material=decoded.material,
                     colors=decoded.colors, filament=name, filament_id=filament_id)
        if filament_id is None:
            self.owner.capture(self, read, "no_database_entry")
            return klipper_rfid.UNUSABLE
        return klipper_rfid.tag_area(filament_id, decoded.colors)[:16]

    def wrote(self, found):
        self.owner.tag_written(self.slot(), self.write_result(found))

    def read_ended(self, found):
        self.owner.read_ended(self, self.slot(), found)

    def spool_profile(self, read, block):
        """Use the block accepted for this read, never the slot's previous settings."""
        if not block[2] >> 4:
            return None  # original numeric QIDI codes have no profile ID
        filament_id, colors = klipper_rfid.filament(block)
        database = self.owner.database
        name = database.name_for(filament_id)
        if not name:
            return None
        entry = database.entries().get(name, {})
        decoded = read.decoded
        return {"vendor": decoded and decoded.brand or entry.get("filament_vendor"), "material": entry.get("type"),
                "colors": colors, "name": decoded and decoded.material or name, "format": read.layout}

    # ------------------------------------------------- what the commands show
    def inspected(self, found):
        """What the tag at the reader holds and whether it may be written, as "job" shows it."""
        tag, check = found.tag, found.check
        layout = klipper_rfid.LAYOUTS[tag.layout]
        decoded = decoded_tag(tag.decoded, layout)
        if decoded is None and layout in VENDORS and layout not in (BAMBU, "snapmaker"):
            layout = "unknown"
        info = {"type": "ntag%d" % (check.chip,) if check.chip else tag_type(tag), "layout": layout,
                "writable": bool(check.writable)}
        reason = text(check.reason) if check.reason else None
        if layout == "unknown":
            reason, data = "holds data this tool doesn't write over", bytes(found.memory)[:48].hex()
            info.update(writable=False, data=data)
        elif reason and "%d" in reason:
            reason = reason % (check.number,)
        elif reason and "%s" in reason:
            reason = reason % ({"opentag3d": "OpenTag3D", "tigertag": "TigerTag"}.get(layout, decoded.brand),)
        if reason is not None:
            info["reason"] = reason
        if check.no_room:
            info["refusal"] = "openspool_tag"
        if decoded is not None:
            name, filament_id = self.owner.database.match(decoded)
            info.update(colors=decoded.colors, sets_id=filament_id, sets_name=name)
            if layout == "openspool":
                info.update(brand=decoded.brand, material=decoded.material)
        elif layout == "qidi_legacy":
            info.update(material_code=tag.block[0], color_code=tag.block[1])
        elif layout in ("qidi", "qidi+name"):
            block, name = bytes(tag.block), text(tag.name) or None
            filament_id, colors = klipper_rfid.filament(block)
            sets_id = klipper_rfid.filament(self.owner.named(block, name))[0]
            info.update(filament_id=filament_id, name=name, colors=colors, sets_id=sets_id,
                        sets_name=self.owner.database.name_for(sets_id))
        return info

    def write_result(self, found):
        """How a write went, as "job" shows it."""
        check = found.check
        result = dict(self.inspected(found), tag="%08x" % (found.tag.id,), written=bool(check.written),
                      verified=bool(check.verified))
        if check.lost:
            result["lost"] = True
        if not check.written:
            return result
        acks = [found.acks[i] for i in range(found.ack_count)]
        result.update(frames=len(acks), acked=sum(1 for ack in acks if ack.bits == 4 and ack.data[0] & 0x0F == 0x0A),
                      acks=["error=%02x bits=%d data=%s" % (
                          ack.error, ack.bits, bytes(ack.data)[:(ack.bits + 7) // 8].hex() or "-")
                            if ack.answered else "no answer" for ack in acks])
        if not check.verified and found.tag.held:
            result["readback"] = bytes(found.memory)[:found.tag.held_len].hex()
        return result

    def reads_as(self, found):
        """The library's filament an OpenSpool tag just written reads back as, or None."""
        decoded = decoded_tag(found.now, "openspool")
        filament_id = decoded and self.owner.database.match(decoded)[1]
        return filament_id and self.owner.database.name_for(filament_id)

    def full_report(self, found):
        """Everything a report needs from the selected tag."""
        tag, held, memory = found.tag, found.report, bytes(found.memory)
        kind = tag_type(tag)
        report = {"tag": kind}
        if kind == "mifare_classic":
            report["readable_sectors"] = {
                sector: {"key_a": klipper_rfid.KEYS[key],
                         "blocks": [memory[16 * block:16 * block + 16].hex() if held.blocks >> block & 1 else None
                                    for block in range(4 * sector, 4 * sector + 4)]}
                for sector, key in enumerate(held.keys) if key}
        elif kind == "type2":
            report.update(get_version=bytes(held.version)[:held.version_len].hex() or None, first_page=0,
                          pages=memory[:tag.held_len].hex())
            if tag.page >= 0:
                report["unreadable_from_page"] = tag.page
        decoded = decoded_tag(tag.decoded, klipper_rfid.LAYOUTS[tag.layout])
        if decoded:
            report["decoded"] = {"format": decoded.layout, "brand": decoded.brand,
                                 "material": decoded.material, "colors": decoded.colors}
        return report


def _stepper_slot(stepper):
    """The slot number of QIDI's box_stepper object (stepper_name 'slotN'), or None."""
    name = getattr(stepper, "stepper_name", None)
    if isinstance(name, str) and name.startswith("slot") and name[4:].isdigit() and int(name[4:]) < 16:
        return int(name[4:])
    return None


class BoxRfid:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        start_args = self.printer.get_start_args()
        config_file = start_args.get("config_file")
        printer_data = os.path.dirname(os.path.dirname(config_file)) if config_file else None
        self.skip_marker = config.get("skip_marker", os.path.join(printer_data, SKIP_INIT_READ) if printer_data else None)
        self.boot_id_path = config.get("boot_id_path", BOOT_ID)
        self.init_read = False
        limit = config.getsection("extruder").getfloat("max_temp", None) if config.has_section("extruder") else None
        self.database = FilamentDatabase(self.printer, config.get("database_dir", DATABASE_DIR), limit)
        log_file = start_args.get("log_file")
        self.report_dir = config.get("report_dir", os.path.dirname(log_file) if log_file else "/tmp")
        self.readers = {}
        self.captured = set()
        self.last_report = None
        self.job = {"run": 0, "running": False}
        self.tags = {"slots": {}, "ignored": []}  # what is known of the slots' tags (box_tags.rs)
        self.unsaved = False
        # vo-actor: once at klippy:ready; listens to the tag readers and saves variables, and moves and heats nothing.
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.lookup_object("gcode").register_command(
            "VO_BOX_RFID_REPORT", self.cmd_VO_BOX_RFID_REPORT,
            desc="Read the spool tag in a QIDI Box slot into a shareable report")
        self.printer.lookup_object("gcode").register_command(
            "VO_BOX_RFID_WRITE", self.cmd_VO_BOX_RFID_WRITE,
            desc="Write a filament to the spool tag in a QIDI Box slot")
        self.printer.lookup_object("gcode").register_command(
            "VO_BOX_RFID_BLANK_TAG", self.cmd_VO_BOX_RFID_BLANK_TAG,
            desc="Set a QIDI Box slot whose spool has a blank tag, and write the tag as it next comes past")
        self.printer.lookup_object("gcode").register_command(
            "VO_BOX_RFID_SCAN", self.cmd_VO_BOX_RFID_SCAN,
            desc="Turn the spool on an empty QIDI Box slot until its tag comes past, and read it")
        self.printer.lookup_object("gcode").register_command(
            "VO_BOX_RFID_TEST", self.cmd_VO_BOX_RFID_TEST,
            desc="Test tool: scan a QIDI Box reader's tags, or write a filament to a tag")

    # ------------------------------------------------- what is known of the slots' tags
    def _ask(self, what, slot=None, **facts):
        """What follows from WHAT for the slots' tags, as vo_klippy.so says (box_tags.rs)."""
        answer = klipper_rfid.vo_klippy.box_tags(dict(
            facts, do=what, slot=slot, state=self.tags, inlets=[self._inlet(n) for n in range(SLOTS)]))
        for line in answer.get("log", ()):
            logging.info("vo_box_rfid: %s", line)
        return answer

    def _tell(self, what, slot=None, **facts):
        """_ask() for something that happened, which changes what is known."""
        answer = self._ask(what, slot, **facts)
        self._keep(answer["state"])
        if "say" in answer:
            self.printer.lookup_object("gcode").respond_info(answer["say"])
        return answer

    def _known(self, name):
        """{slot: NAME} of the slots it is known of."""
        slots = self.tags["slots"]
        return {int(slot): slots[slot][name] for slot in sorted(slots, key=int) if name in slots[slot]}

    def _keep(self, state):
        """Keep what is known, and save what changed. What can't be saved is tried again at the next look."""
        self.tags, self.unsaved = state, True
        try:
            self._save()
        except Exception:
            logging.exception("vo_box_rfid: what is known of the slots' tags couldn't be saved")

    def _save(self):
        state, saved = self.tags, saved_variables(self.printer)
        for name, value in (
                (TAGLESS_READS, self._known("tagless")), (TAGGED_SLOTS, self._known("mark")),
                # An answered one has its filament's name, which can have a "%".
                (BLANK_TAGS, without_percent({str(slot): blank for slot, blank in self._known("blank").items()})),
                (IGNORED_BLANK_TAGS, state["ignored"])):
            if value != saved.get(name, type(value)()):
                save_variable(self.printer, name, value)
        self.unsaved = False

    def _inlet(self, slot):
        """The slot's inlet sensor (QIDI's r_endstop_state: 0 with filament), or None without one."""
        state = getattr(self.printer.lookup_object("box_stepper slot%d" % (slot,), None), "r_endstop_state", None)
        return state if state in (0, 1) else None

    def _reader(self, slot):
        """SLOT's reader when its Box runs the Valve Oil Box firmware, or None."""
        return self.readers.get("card_reader_%d" % (slot // 2 + 1))

    def _followed_slots(self):
        """The slots whose reads are reported here."""
        return [slot for slot in range(SLOTS) if self._reader(slot) is not None]

    def start_up_left_out(self):
        """The followed slots the start-up read leaves out: their last reads found no tag, and their filament hasn't
        left the inlet since."""
        return self._ask("start", followed=self._followed_slots())["left_out"]

    def start_up_read_skipped(self):
        """True while a Valve Oil install runs, which leaves the start-up read out until the next Klipper start."""
        return self._install_running()

    def _watch_inlets(self, eventtime):
        if self.tags["slots"] or self.unsaved:
            try:
                self._tell("watch")
            except Exception:
                logging.exception("vo_box_rfid: watching the slots' inlets failed")
        return eventtime + INLET_WATCH

    def _install_running(self):
        """True while SKIP_INIT_READ holds this boot's ID; a marker from an earlier boot skips nothing."""
        if not self.skip_marker:
            return False
        try:
            with open(self.skip_marker) as marker, open(self.boot_id_path) as boot:
                held = marker.read().strip()
                return bool(held) and held == boot.read().strip()
        except OSError:
            return False

    def _ready(self):
        for name, rfid in self.printer.lookup_objects("box_rfid"):
            # QIDI's or an earlier Valve Oil Box firmware reads only QIDI's blocks, and doesn't say which tag it read.
            if rfid.reads_all():
                reader = TagReader(self, name.split()[-1], rfid)
                self.readers[reader.name] = reader
        logging.info("vo_box_rfid: tag reading on %s", sorted(self.readers) or "no reader (stock Box firmware)")
        saved = saved_variables(self.printer)
        ignored = saved.get(IGNORED_BLANK_TAGS)
        self.tags["ignored"] = ignored if isinstance(ignored, list) else []
        try:
            self._tell("load", followed=self._followed_slots(), tagless=saved.get(TAGLESS_READS),
                       marks=saved.get(TAGGED_SLOTS), blanks=with_percent(saved.get(BLANK_TAGS)))
        except Exception:
            logging.exception("vo_box_rfid: what was saved of the slots' tags couldn't be loaded")
        if self.readers or self.tags["slots"]:
            # vo-actor: from klippy:ready, watches every second the inlets of slots whose reads found no tag, of slots
            # read from a tag, and of slots with a blank tag question or answer; it only saves what is known of them.
            self.reactor.register_timer(self._watch_inlets, self.reactor.monotonic())

    def read_ended(self, reader, slot, found):
        """A read of SLOT ended, and Klipper's box_rfid has set the slot when it took a tag. Each part is its own, so
        one that fails keeps none of the others from running."""
        if slot is None:
            return
        result = found.slot
        accepted, label = result.end == klipper_rfid.ACCEPTED, slot_label(slot)
        read = tag_read(found) if accepted else TagRead(0)
        blank = "%08x" % (result.blank_id,) if result.blank else None
        uid = read.id if accepted and result.confirmed else None
        if accepted and uid is None:
            logging.info("vo_box_rfid: slot %s's read wasn't confirmed by one tag", label)
        try:
            answer = self._tell("read", slot, accepted=accepted, layout=read.layout, blank=blank,
                                stayed=bool(result.stayed),
                                color=saved_variables(self.printer).get("color_slot%d" % (slot,)))
            if "colors" in answer:
                # The tag has room for the first of them.
                save_variable(self.printer, "color_slot%d" % (slot,), answer["colors"])
            if answer.get("reread"):
                self._reread(slot)
        except Exception:
            logging.exception("vo_box_rfid: what slot %s's read found wasn't kept", label)
        try:
            profile = reader.spool_profile(read, bytes(result.block)) if uid else None
            self.printer.send_event(SLOT_READ_EVENT, slot, uid, read.uid if uid else None, profile)
        except Exception:
            logging.exception("vo_box_rfid: slot %s's read handlers failed", label)

    def tag_at_reader(self, slot):
        """The tag at SLOT's reader now, by the hash of its UID, or None without one or while a read runs."""
        reader = self._reader(slot)
        try:
            return self._select_tag(reader, twice=True) if reader is not None else None
        except Exception:
            logging.exception("vo_box_rfid: looking for a tag at slot %s's reader failed", slot_label(slot))
            return None

    def spool_turns(self, slot, *legs):
        """SLOT's read, just started, turns its spool in moves of LEGS, (speed, acceleration) each, until
        spool_stopped: it takes only a tag that turns with it."""
        reader = self._reader(slot)
        if reader is not None:
            reader.rfid.spool_turns(legs)

    def spool_stopped(self, slot):
        reader = self._reader(slot)
        if reader is not None:
            reader.rfid.spool_stopped()

    def _write_report(self, prefix, label, report):
        report = dict(report, created=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        stem = os.path.join(self.report_dir, "vo_rfid_%s_%s_%s" % (
            prefix, label, time.strftime("%Y%m%d-%H%M%S", time.gmtime())))
        for attempt in range(100):
            path = stem + ("-%d" % (attempt,) if attempt else "") + ".json"
            try:
                with open(path, "x") as handle:
                    json.dump(report, handle, indent=2, sort_keys=True)
                    handle.write("\n")
                break
            except FileExistsError:
                continue
            except OSError:
                logging.exception("vo_box_rfid: cannot write %s", path)
                return None
        else:
            return None
        self.last_report = path
        logging.info("vo_box_rfid: wrote spool tag report %s", path)
        return path

    def _base_report(self, reader, ident):
        return dict(reader.report_info(), ident=ident)

    def capture(self, reader, read, reason):
        """Save a report for a tag whose read (TagRead) gave no filament, once per tag contents."""
        ident, data = read.ident, read.data or {}
        key = (reason, json.dumps(ident, sort_keys=True), json.dumps(data, sort_keys=True))
        if key in self.captured or len(self.captured) >= MAX_AUTOMATIC_REPORTS:
            return
        self.captured.add(key)
        report = self._base_report(reader, ident)
        report.update(reason=reason, data=data)
        self._write_report(reason, reader.name, report)

    def named(self, block, name):
        """BLOCK with its ID replaced by the ID its filament has here, by the tag's ID and NAME."""
        known = klipper_rfid.filament(block) if name and block[2] >> 4 else None
        filament_id = self.database.id_for_tag(known[0], name) if known is not None else None
        if filament_id is None or filament_id == known[0]:
            return block
        return bytes([ord(filament_id[2]), int(filament_id[3:5])]) + bytes(block[2:])

    def _slot_reader(self, gcmd, slot, label):
        reader = self._reader(slot)
        if reader is None:
            raise gcmd.error("Slot %s's Box does not run the Valve Oil Box firmware, which reading tags needs. "
                             "See docs/firmware.md." % (label,))
        self._check_free(reader, label)
        return reader

    def _check_free(self, reader, label):
        """Raise while a slot's read has the reader."""
        if reader.rfid.read_rfid_timer is not None:
            raise self.printer.command_error("QIDI is reading slot %s's tag; try again when it finishes." % (label,))

    def cmd_VO_BOX_RFID_REPORT(self, gcmd):
        values = self._checked(gcmd)
        slot, label, seconds = values.slot, values.label, values.seconds
        reader = self._slot_reader(gcmd, slot, label)
        gcmd.respond_info("Reading slot %s's spool tag for up to %d s. Turn the spool slowly by hand, "
                          "with no filament fed." % (label, seconds))
        deadline = self.reactor.monotonic() + seconds
        while True:
            found = reader.walk(klipper_rfid.LOOK)
            self._check_free(reader, label)
            if found is not None and found.tag.status == 2:
                raise gcmd.error("Slot %s's RFID reader is not responding." % (label,))
            if found is not None and found.tag.status == 1:
                ident = redacted_ident(found.tag)
                found = reader.walk(klipper_rfid.REPORT, ident=found.tag.ident)
                if found is not None:
                    report = dict(self._base_report(reader, ident), slot=label, read=reader.full_report(found))
                    break
            if self.reactor.monotonic() >= deadline:
                raise gcmd.error("No tag came past slot %s's reader in %d s." % (label, seconds))
            self.reactor.pause(self.reactor.monotonic() + 0.2)
        path = self._write_report("report", label, report)
        if path is None:
            raise gcmd.error("Could not write the report; see klippy.log.")
        decoded = report["read"].get("decoded")
        gcmd.respond_info("Saved %s. Download it from Logs on Valve Oil UI's System screen. %s" % (
            os.path.basename(path),
            "The tag reads as %s %s." % (decoded["brand"], decoded["material"]) if decoded
            else "Attach it to a GitHub issue to get this spool supported."))

    def _job_update(self, **fields):
        self.job = dict(self.job, **fields)

    def _checked(self, gcmd):
        """The command's values, which vo_klippy.so checks (box_command.rs)."""
        saved = {name: value for name, value in saved_variables(self.printer).items()
                 if name.startswith(("filament_slot", "color_slot"))}
        answer = klipper_rfid.vo_klippy.box_command(gcmd, saved, self.database.text(), self.database.list_name())
        if "fail" in answer:
            raise gcmd.error(answer["fail"])
        return types.SimpleNamespace(**answer["values"])

    @staticmethod
    def _tag_area(gcmd, values):
        """What to write for a command's checked filament (TagData): its QIDI block and, with WITH_NAME, its database
        name, or its OpenSpool record."""
        if values.format == "openspool":
            return TagData("openspool", klipper_rfid.openspool_pages(
                values.name, values.vendor, values.type, values.nozzle, values.colors), values.name)
        area = klipper_rfid.tag_area(values.filament, values.colors, values.name if values.with_name else None)
        if area is None:
            raise gcmd.error("%s is longer than the %d bytes a tag holds for the name." % (values.name, NAME_LENGTH))
        return TagData("qidi", area, values.name)

    def _turner(self, gcmd, slot, label):
        """vo_box_slot_jog when SLOT's spool may be turned now, else raise."""
        jog = self.printer.lookup_object("vo_box_slot_jog", None)
        if jog is None:
            raise gcmd.error("Turning a spool needs vo_box_slot_jog.")
        blocker = jog.blocker()
        if blocker is not None:
            raise gcmd.error("Slot %s not turned: %s." % (label, blocker))
        if not self._slot_empty(slot):
            raise gcmd.error("Slot %s not turned: it has filament in it. Only a spool sitting on the "
                             "rollers with no filament fed is turned." % (label,))
        return jog

    def cmd_VO_BOX_RFID_WRITE(self, gcmd):
        values = self._checked(gcmd)
        slot, label = values.slot, values.label
        reader = self._slot_reader(gcmd, slot, label)
        area = self._tag_area(gcmd, values)
        jog = self._turner(gcmd, slot, label) if self._slot_empty(slot) else None
        self._job(gcmd, "write", slot, label, reader, seconds=values.seconds, area=area,
                  turn=-WRITE_TURN if jog else 0., jog=jog)

    def waiting_write(self, slot):
        """The blank tag a read of SLOT is to write, by the hash of its UID, and what to write as TagData, or
        (None, None)."""
        entry = self._known("blank").get(slot, {})
        if not entry.get("filament"):
            return None, None
        filament_id, colors = entry["filament"], entry.get("colors") or ["FFFFFF"]
        name = self.database.name_for(filament_id) or entry.get("name")
        area = klipper_rfid.tag_area(filament_id, colors, name) or klipper_rfid.tag_area(filament_id, colors)
        return entry["tag"], TagData("qidi", area, name)

    def tag_written(self, slot, result):
        """After a write of SLOT's blank tag."""
        self._tell("written", slot, **{name: result.get(name) for name in ("lost", "written", "verified", "reason")})

    def _reread(self, slot):
        """Start one more read of SLOT, whose tag was written but not read back, when it may be read now."""
        started = []

        def reread(eventtime):
            if started:
                return self.reactor.NEVER
            started.append(eventtime)
            gcode = self.printer.lookup_object("gcode")
            mutex = gcode.get_mutex() if callable(getattr(gcode, "get_mutex", None)) else contextlib.nullcontext()
            try:
                with mutex:
                    blocker = self._read_now_blocker(slot)
                    if blocker is not None or not self._known("blank").get(slot, {}).get("filament"):
                        logging.info("vo_box_rfid: slot %s's written tag isn't read again now: %s", slot_label(slot),
                                     blocker or "its answer is gone")
                        return self.reactor.NEVER
                    logging.info("vo_box_rfid: reading slot %s again for the tag just written", slot_label(slot))
                    self._slot_read(slot)
            except Exception:
                logging.exception("vo_box_rfid: slot %s's read for its written tag failed", slot_label(slot))
            return self.reactor.NEVER
        # vo-actor: once after a read that wrote a slot's blank tag without reading it back; refuses as
        # _read_now_blocker says, and takes the G-code lock.
        self.reactor.register_timer(reread, self.reactor.monotonic() + REREAD_DELAY)

    def _slot_read(self, slot):
        """Read SLOT's tag as a read from the slot does."""
        self.printer.lookup_object("vo_box_motion").inserts.read_tag(slot)

    def _read_now_blocker(self, slot):
        """Why SLOT's read can't start now, or None."""
        return self._ask("blocker", slot, **self._box_facts())["why"]

    def _box_facts(self):
        """What the Box does now, for whether a slot's read may start."""
        variables = saved_variables(self.printer)
        return {"prints": printing(self.printer), "printing": print_state(self.printer) == "printing",
                "slot_sync": variables.get("slot_sync"), "last_load_slot": variables.get("last_load_slot"),
                "hub": getattr(self.printer.lookup_object("box_extras", None), "b_endstop_state", None),
                "busy": bool(box_busy(self.printer, self.reactor.monotonic()))}

    def cmd_VO_BOX_RFID_BLANK_TAG(self, gcmd):
        values = self._checked(gcmd)
        slot, facts = values.slot, self._box_facts()
        if values.ignore:
            facts["ignore"] = True
        else:
            facts.update(filament=values.filament, colors=values.colors, name=self._tag_area(gcmd, values).name)
        if facts["printing"]:
            spare = self.printer.lookup_object("vo_box_spare_slots", None)
            used = spare.compute_print_slots(self.reactor.monotonic()) if spare is not None else None
            facts["used"] = None if used is None else sorted(used)
        answer = self._ask("answer", slot, **facts)
        if "fail" in answer:
            raise gcmd.error(answer["fail"])
        if not values.ignore:
            save_variable(self.printer, "filament_slot%d" % (slot,), values.filament)
            save_variable(self.printer, "color_slot%d" % (slot,), values.colors)
        self._keep(answer["state"])
        gcmd.respond_info(answer["say"])
        if answer.get("read"):
            self._slot_read(slot)

    def cmd_VO_BOX_RFID_SCAN(self, gcmd):
        values = self._checked(gcmd)
        slot, label = values.slot, values.label
        reader = self._slot_reader(gcmd, slot, label)
        stepper = self.printer.lookup_object("box_stepper slot%d" % (slot,), None)
        if stepper is None:
            raise gcmd.error("QIDI's slot read isn't there, so slot %s's tag can't be read." % (label,))
        jog = self._turner(gcmd, slot, label)
        gcmd.respond_info("Turning slot %s's spool backward, up to a little over one full turn, until its tag "
                          "comes past the reader." % (label,))
        found = self._turn_to_tag(jog, slot, reader)
        if reader.rfid.read_rfid_timer is not None:
            reading = reader.slot()
            raise gcmd.error("QIDI started reading slot %s's tag, so slot %s's spool stopped turning. Scan it again "
                             "when that read finishes." % (label if reading is None else slot_label(reading), label))
        if not found:
            raise gcmd.error("No tag came past slot %s's reader in a full turn of the spool. The reader sees only "
                             "the side of the spool facing it. Turn the spool over, or put a tag on that side."
                             % (label,))
        if not self._qidi_read(reader.rfid, stepper):
            raise gcmd.error("Slot %s's spool tag came past the reader, but the Box can't read a filament from it. "
                             "If it's a blank tag, VO_BOX_RFID_WRITE SLOT=%d FILAMENT=<ID> writes one to it." % (
                                 label, slot))
        variables = saved_variables(self.printer)
        filament = variables.get("filament_slot%d" % (slot,))
        gcmd.respond_info("Slot %s's spool tag reads as %s." % (
            label, self.database.name_for(filament) or filament if filament else "a filament"))

    def _select_tag(self, reader, twice=False):
        """The tag at READER now, or None. TWICE for one an exchange may have left active, which misses the first."""
        found = reader.walk(klipper_rfid.LOOK_TWICE if twice else klipper_rfid.LOOK)
        if found is None:
            return None
        if found.tag.status == 2:
            raise self.printer.command_error("Reader %s is not responding." % (reader.name,))
        return "%08x" % (found.tag.id,) if found.tag.status == 1 else None

    def _turn_to_tag(self, jog, slot, reader):
        """Turn SLOT's spool backward up to SCAN_TURN, polling READER after each TURN_PIECE, and stop once a tag
        comes past or a slot's read starts on READER. A tag at the reader before the turn counts only after
        SCAN_PARKED_POLLS polls without it. True when the turn stopped at a tag."""
        parked = {}
        first = self._select_tag(reader)
        if first is not None:
            parked[first] = 0
        found = []

        def tag_came_past():
            if reader.rfid.read_rfid_timer is not None:
                return True  # a read of a slot on this reader: stop turning and leave it alone
            tag = self._select_tag(reader)
            for other in list(parked):
                parked[other] = 0 if other == tag else parked[other] + 1
                if parked[other] >= SCAN_PARKED_POLLS:
                    del parked[other]
            if tag is not None and tag not in parked:
                found.append(tag)
            return bool(found)
        jog.move(slot, -SCAN_TURN, TURN_SPEED, until=tag_came_past, piece=TURN_PIECE)
        return bool(found)

    def _qidi_read(self, rfid, stepper):
        """A slot's read of the tag at the reader for STEPPER's slot, as on insert, to its end. True when it took a
        filament, which it saved for the slot. The spool stands still, and _turn_to_tag has already found the tag to
        turn with it."""
        rfid.start_rfid_read(stepper)
        deadline = self.reactor.monotonic() + QIDI_READ_WAIT
        while rfid.read_rfid_timer is not None and self.reactor.monotonic() < deadline:
            self.reactor.pause(self.reactor.monotonic() + QIDI_READ_POLL)
        return rfid.took_tag

    def cmd_VO_BOX_RFID_TEST(self, gcmd):
        values = self._checked(gcmd)
        slot, label, turn = values.slot, values.label, values.turn
        reader = self._slot_reader(gcmd, slot, label)
        jog = self._turner(gcmd, slot, label) if turn else None
        area = self._tag_area(gcmd, values) if values.action == "write" else None
        self._job(gcmd, values.action, slot, label, reader, seconds=values.seconds, area=area, turn=turn,
                  jog=jog, step=values.step, only=values.only or None, test=True)

    def _job(self, gcmd, action, slot, label, reader, seconds, area=None, turn=0., jog=None,
             step=TURN_PIECE, only=None, test=False):
        """Scan READER, or write AREA to the first tag (or tag ONLY) it
        selects, while SLOT's spool turns TURN mm or for SECONDS."""
        first = (slot // 2) * 2
        slots = [slot_label(first), slot_label(first + 1)]
        name = area.name if area else None
        self._job_update(run=self.job["run"] + 1, action=action, test=test, slot=label, reader=reader.name,
                         reader_slots=slots, running=True, seconds=seconds, elapsed=0., polls=0, empty=0,
                         tags=[], only=only, result=None, error=None, lost=0, turn=turn, turned=0.,
                         filament=name, format=area.layout if area else None)
        if action == "write" and not test:
            gcmd.respond_info("Writing %s to slot %s's spool tag%s. %s" % (
                name, label, " as OpenSpool" if area.layout == "openspool" else "",
                "The Box turns the spool until its tag comes past the reader." if turn else
                "Turn the spool slowly by hand for up to %d s." % (seconds,)))
        elif action == "write":
            gcmd.respond_info("Writing %s to the first %s past reader %s (slots %s)%s." % (
                name, "tag " + only if only else "tag", reader.name, " and ".join(slots),
                " while the spool turns %.0f mm" % (turn,) if turn else
                " for up to %d s. Turn the spool slowly by hand" % (seconds,)))
        elif turn:
            gcmd.respond_info("Scanning reader %s (slots %s) while slot %s's spool turns %.0f mm." % (
                reader.name, " and ".join(slots), label, turn))
        else:
            gcmd.respond_info("Scanning reader %s (slots %s) for %d s. Turn spools by hand to see which "
                              "tags it reads." % (reader.name, " and ".join(slots), seconds))
        try:
            if turn:
                self._job_turn(jog, slot, turn, step, reader, only, area)
            else:
                self._job_run(reader, seconds, only, area)
        except Exception as e:
            self._job_update(running=False, error=str(e))
            raise
        job = self.job
        if action == "scan":
            seen = ", ".join("%s (%s, %s, %d of %d polls%s)" % (
                t["tag"], t["type"], t["layout"], t["hits"], job["polls"],
                ", at %.0f to %.0f mm" % (t["first_mm"], t["last_mm"]) if "first_mm" in t else "")
                for t in job["tags"]) or "none"
            gcmd.respond_info("Reader %s saw: %s." % (reader.name, seen))
            return
        result = job["result"]
        if result is None:
            raise gcmd.error("No %s came past slot %s's reader %s%s. The tag is read on the side of the "
                             "spool facing the reader; if it's on the other side, turn the spool over." % (
                                 "tag " + only if only else "tag", label,
                                 "while the spool turned %.0f mm" % (abs(turn),) if turn else "in %d s" % (seconds,),
                                 " long enough to write" if job["lost"] else ""))
        if not result["written"]:
            raise gcmd.error("Slot %s's spool tag was not written: %s." % (label, result["reason"]))
        if not result["verified"]:
            raise gcmd.error("Slot %s's spool tag was written, but %s. Write it again." % (label, result["reason"]))
        if area.layout != "openspool":
            gcmd.respond_info("Slot %s's spool tag now holds %s, checked by reading it back." % (label, name))
            return
        reads_as = result.get("reads_as")
        gcmd.respond_info("Slot %s's spool tag now holds %s as OpenSpool, checked by reading it back.%s" % (
            label, name, "" if reads_as == name else " The Box reads it as %s." % (reads_as,) if reads_as else
            " No filament in %s matches it, so the Box doesn't set the slot from it." % (self.database.list_name(),)))

    def _slot_empty(self, slot):
        """QIDI counts the slot empty and its inlet sensor sees no filament,
        as vo_box_spool_roll requires before turning a spool."""
        variables = saved_variables(self.printer)
        name = "slot%d" % (slot,)
        if variables.get(name) != 0 or name in (variables.get("slot_sync"), variables.get("last_load_slot")):
            return False
        stepper = self.printer.lookup_object("box_stepper " + name, None)
        return getattr(stepper, "r_endstop_state", None) == 1

    def _job_turn(self, jog, slot, turn, step, reader, only, area):
        start = self.reactor.monotonic()
        seen = {}
        position = [0.]

        def poll():
            position[0] += step
            return self._job_poll(reader, only, area, seen, start, min(position[0], abs(turn)))
        self._job_poll(reader, only, area, seen, start, 0.)
        if self.job["result"] is None:
            jog.move(slot, turn, TURN_SPEED, until=poll, piece=step)
        self._job_update(running=False)

    def _job_run(self, reader, seconds, only, area):
        start = self.reactor.monotonic()
        seen = {}
        while True:
            if self._job_poll(reader, only, area, seen, start) or self.reactor.monotonic() - start >= seconds:
                break
            self.reactor.pause(self.reactor.monotonic() + TEST_INTERVAL)
        self._job_update(running=False)

    def _job_poll(self, reader, only, area, seen, start, turned=None):
        """One select of READER: inspect a new tag, or write the tag to write.
        Returns True once a write has a result."""
        now = self.reactor.monotonic()
        tag = self._select_tag(reader)
        self._check_free(reader, self.job["slot"])
        selected = reader.rfid.selected()
        if tag is not None and (only is None or tag == only) and area is not None:
            found = reader.walk(klipper_rfid.WRITE, ident=selected, data=area.data,
                                openspool=area.layout == "openspool")
            result = reader.write_result(found) if found is not None else {"lost": True}
            if result.get("lost"):
                self._job_update(lost=self.job["lost"] + 1)  # try again as it comes past
            else:
                if area.layout == "openspool" and result["verified"]:
                    result["reads_as"] = reader.reads_as(found)
                self._job_update(result=result)
        elif tag is not None and (tag not in seen or seen[tag]["layout"] == "read_failed"):
            # A tag that left the field mid-read is read again as it comes past.
            kept = seen.get(tag) or {"tag": tag, "hits": 0, "first": round(now - start, 1),
                                     **({} if turned is None else {"first_mm": turned})}
            found = reader.walk(klipper_rfid.INSPECT, ident=selected)
            if found is not None:
                seen[tag] = dict(reader.inspected(found), **{k: kept[k] for k in ("tag", "hits", "first", "first_mm")
                                                             if k in kept})
        if tag in seen:
            seen[tag] = dict(seen[tag], hits=seen[tag]["hits"] + 1, last=round(now - start, 1))
            if turned is not None:
                seen[tag]["last_mm"] = turned
        self._job_update(elapsed=round(now - start, 1), polls=self.job["polls"] + 1,
                         empty=self.job["empty"] + (tag is None), tags=list(seen.values()),
                         **({"turned": turned} if turned is not None else {}))
        return self.job["result"] is not None

    def get_status(self, eventtime):
        return {"readers": {name: reader.last for name, reader in self.readers.items()},
                "last_tag": {name: reader.last_tag for name, reader in self.readers.items()},
                "last_report": self.last_report, "init_read": self.init_read,
                "blank_tags": [dict(entry, slot=slot, label=slot_label(slot))
                               for slot, entry in self._known("blank").items()],
                "slot_tags": {"slot%d" % (slot,): mark["format"] for slot, mark in self._known("mark").items()},
                # _job_update replaces the job, and nothing changes a dict in
                # it once it is in the job, so it is reported as it is.
                "job": self.job}


def load_config(config):
    return BoxRfid(config)
