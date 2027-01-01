# Valve Oil's filament library for Klipper.
#
# The library is the SQLite database the installer creates and vo-services
# filaments writes (installer/filaments/schema.sql). This module opens it read
# only and reads its merged view into QIDI's shape, {display name: entry}, as
# QIDI's filament-0.4.json holds it.
#
# QIDI's Box code reads filament-0.4.json once, when Klipper starts, into the
# MaterialDatabaseJosn that multi_color_controller keeps as fila_json and its
# Box and external spool adapters share: material_data (display name to
# entry) and _id_to_name_map (ID to display name). Every lookup it makes goes
# through those two dicts, and it never reads the file again (harness with
# each printer's real Box modules, 2026-12-14). At klippy:ready, and whenever
# the library changes, both are replaced with the library's, so slot status,
# temperature comparisons, and loads use the library. QIDI's file is never
# written.
#
# Every CHECK_TIME seconds a timer asks SQLite for PRAGMA data_version, which
# changes when another connection commits, and reads the views again only then.
# The entries are parsed only when a row differs from the last ones, as
# parsing them all holds up a print and the file also has what paired printers
# share. A replaced database file is opened again.
#
# When the database is missing, can't be read, or holds no filaments, QIDI's
# Box code keeps its own list and the console says so once. When QIDI's
# database object isn't shaped as expected, or doesn't follow the swap, QIDI's
# own data is put back and the console says so once. The library still serves
# Valve Oil's own modules through entries() and by_id().
#
# A tag Valve Oil writes holds the ID its filament had on the printer that
# wrote it, and its name then. The tag_names view has every such pair the
# library's filaments have had on any printer they are shared with, and
# tag_filament() gives the ID a filament has here now. The pairs are read with
# the library, so a tag read looks only in memory.

import json
import logging
import os
import sqlite3
from urllib.parse import quote

DATABASE = "/home/qidi/printer_data/valve_oil/filaments.db"
CHECK_TIME = 2.
SELECT = "SELECT id, name, entry FROM merged"
SELECT_TAG_NAMES = "SELECT tag_id, tag_name, id, own FROM tag_names"
CHECK_ID = "vo_filament_library check"


class LibraryError(Exception):
    pass


def printer_data_path(printer):
    """DATABASE under the printer_data folder Klipper's config is in."""
    start_args = printer.get_start_args() if hasattr(printer, "get_start_args") else {}
    config_file = start_args.get("config_file")
    if not config_file:
        return DATABASE
    return os.path.join(os.path.dirname(os.path.dirname(config_file)), "valve_oil",
                        os.path.basename(DATABASE))


def qidi_shape(rows):
    """{name: entry} and {id: name} from the merged view's (id, name, entry)
    rows. Rows that aren't a QIDI entry for their ID, and later rows with a
    name already taken, are left out."""
    entries, names = {}, {}
    for filament_id, name, text in rows:
        try:
            entry = json.loads(text)
        except (TypeError, ValueError):
            entry = None
        if not isinstance(entry, dict) or entry.get("filament_id") != filament_id \
                or not isinstance(name, str) or name in entries or filament_id in names:
            logging.info("vo_filament_library: %r (%r) left out", name, filament_id)
            continue
        entries[name] = entry
        names[filament_id] = name
    return entries, names


def tag_filaments(rows, names):
    """{(tag ID, tag name): ID} from tag_names' (tag_id, tag_name, id, own)
    rows for the filaments in NAMES. A pair that several had is that of the one
    that had it on this printer, and is left out when that doesn't settle it."""
    found = {}
    for tag_id, tag_name, filament_id, own in rows:
        if filament_id in names:
            found.setdefault((tag_id, tag_name), ({}, {}))[0 if own else 1][filament_id] = True
    pairs = {}
    for pair, (own, others) in found.items():
        had = own or others
        if len(had) == 1:
            pairs[pair] = next(iter(had))
    return pairs


def qidi_database_shaped(database):
    """Whether QIDI's MaterialDatabaseJosn holds its list as Valve Oil knows it."""
    data = getattr(database, "material_data", None)
    ids = getattr(database, "_id_to_name_map", None)
    if not isinstance(data, dict) or not isinstance(ids, dict) or not data:
        return False
    if not all(callable(getattr(database, method, None))
               for method in ("get_filament_info_by_id", "get_max_temp_id")):
        return False
    if not all(isinstance(entry, dict) and isinstance(entry.get("filament_id"), str)
               for entry in data.values()):
        return False
    return all(isinstance(data.get(name), dict) and data[name].get("filament_id") == filament_id
               for filament_id, name in ids.items())


class FilamentLibrary:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.path = printer_data_path(self.printer)
        self.connection = None
        self.file = None  # (device, inode) of the open database
        self.version = None
        self.rows = None  # the views' rows that what follows was made from
        self.library = None  # {name: entry}, QIDI's shape
        self.names = {}  # {id: name}
        self.tag_names = {}  # {(a tag's ID, its name): the filament's ID here}
        self.database = None  # QIDI's MaterialDatabaseJosn
        self.qidi = None  # its own (material_data, _id_to_name_map)
        self.given = None  # the material_data it was given
        # Whether QIDI's Box code holds the library, which the filament
        # guard's messages name.
        self.serving_qidi = False
        self.reported = set()
        self.last_error = None
        self.timer = None
        self.printer.register_event_handler("klippy:ready", self._ready)

    # Valve Oil's modules.
    def entries(self):
        """The library as {display name: QIDI entry}, or None while it can't
        be read. Callers must not change it."""
        return self.library

    def by_id(self, filament_id):
        """{"id", "name", "entry"} of the library's filament, or None."""
        name = self.names.get(filament_id) if self.library is not None else None
        if name is None:
            return None
        return {"id": filament_id, "name": name, "entry": self.library[name]}

    def tag_filament(self, tag_id, tag_name):
        """The ID here of the filament that a tag with this ID and name was
        written for, or None when no filament or more than one had both."""
        return self.tag_names.get((tag_id, tag_name)) if self.library is not None else None

    def get_status(self, eventtime):
        return {"available": self.library is not None}

    def _report(self, key, message):
        if key not in self.reported:
            self.reported.add(key)
            logging.info("vo_filament_library: %s", message)
            self.gcode.respond_info(message)

    # Reading the database.
    def _close(self):
        if self.connection is not None:
            try:
                self.connection.close()
            except sqlite3.Error:
                pass
        self.connection = self.file = self.version = None

    def _read(self):
        """Read the library again when the database changed. True when a
        filament or a tag's name is another than before, False when none is,
        and LibraryError when it can't be read."""
        try:
            info = os.stat(self.path)
            found = (info.st_dev, info.st_ino)
        except OSError:
            found = None
        if self.connection is not None and found is not None and found != self.file:
            self._close()
        if self.connection is None:
            if found is None:
                if self.library is not None:
                    return False  # keep what was read
                raise LibraryError("%s is missing" % (self.path,))
            try:
                # Never wait on a lock in Klipper's main loop. A busy
                # database is read at the next check.
                self.connection = sqlite3.connect("file:%s?mode=ro" % (quote(self.path),), uri=True,
                                                  timeout=0, isolation_level=None,
                                                  check_same_thread=False)
            except sqlite3.Error as error:
                raise LibraryError(str(error))
            self.file = found
        try:
            version = self.connection.execute("PRAGMA data_version").fetchone()[0]
            if version == self.version:
                return False
            rows = (self.connection.execute(SELECT).fetchall(), self._read_tag_names())
        except sqlite3.Error as error:
            if "locked" in str(error) or "busy" in str(error):
                return False
            self._close()
            raise LibraryError(str(error))
        if rows == self.rows:
            self.version = version
            return False
        entries, names = qidi_shape(rows[0])
        if not entries:
            self._close()
            raise LibraryError("it holds no filaments")
        self.version, self.rows = version, rows
        self.library, self.names = entries, names
        self.tag_names = tag_filaments(rows[1], names)
        logging.info("vo_filament_library: %d filaments read", len(entries))
        return True

    def _read_tag_names(self):
        """The view's rows, or none from a database made by a release before it."""
        try:
            return self.connection.execute(SELECT_TAG_NAMES).fetchall()
        except sqlite3.OperationalError as error:
            if "locked" in str(error) or "busy" in str(error):
                raise
            return []

    # QIDI's Box code.
    def _qidi_database(self):
        controller = self.printer.lookup_object("multi_color_controller", None)
        return getattr(controller, "fila_json", None)

    def _give_qidi(self):
        """Put the library into QIDI's database, and QIDI's own list back when
        QIDI's lookups don't follow it."""
        database = self.database
        if database is None or self.library is None:
            return
        data, ids = dict(self.library), dict(self.names)
        # A filament nothing else can name, there only while QIDI's lookup
        # is asked for it, shows whether QIDI's lookups follow the swap.
        check = {"filament_id": CHECK_ID}
        data[CHECK_ID], ids[CHECK_ID] = check, CHECK_ID
        database.material_data, database._id_to_name_map = data, ids
        try:
            follows = database.get_filament_info_by_id(CHECK_ID) == check
        except Exception:
            logging.exception("vo_filament_library: QIDI's lookup failed")
            follows = False
        del data[CHECK_ID], ids[CHECK_ID]
        if not follows:
            self._restore_qidi()
            self.database = None
            self._report("shape", "QIDI's Box code doesn't take Valve Oil's filament library on this firmware, "
                                  "so the Box uses QIDI's filament list.")
            return
        self.given = data
        self.serving_qidi = True
        self._show_slots_again()

    def _restore_qidi(self):
        self.database.material_data, self.database._id_to_name_map = self.qidi
        self.given = None
        self.serving_qidi = False
        self._show_slots_again()

    def _show_slots_again(self):
        """QIDI's Box status keeps each slot's filament as it looked it up
        until the slot's saved values change, so a slot holding an edited
        filament would keep showing the old one."""
        shown = getattr(self.printer.lookup_object("box_extras", None),
                        "_filament_info_cache", None)
        if isinstance(shown, dict):
            shown.clear()

    # Events.
    def _ready(self):
        database = self._qidi_database()
        if database is None:
            logging.info("vo_filament_library: QIDI's filament database not found")
        elif not qidi_database_shaped(database):
            self._report("shape", "QIDI's Box code doesn't take Valve Oil's filament library on this firmware, "
                                  "so the Box uses QIDI's filament list.")
        else:
            self.database = database
            self.qidi = (database.material_data, database._id_to_name_map)
        self._update()
        self.timer = self.reactor.register_timer(self._check, self.reactor.monotonic() + CHECK_TIME)

    def _update(self):
        try:
            changed = self._read()
        except LibraryError as error:
            if str(error) != self.last_error:
                self.last_error = str(error)
                logging.info("vo_filament_library: cannot read %s: %s", self.path, error)
            if self.library is None:
                self._report("unreadable", "Valve Oil's filament library can't be read, so the Box uses "
                                           "QIDI's filament list.")
            return
        self.last_error = None
        if self.library is not None and "unreadable" in self.reported:
            self.reported.discard("unreadable")
            self.gcode.respond_info("Valve Oil's filament library can be read again.")
        database = self.database
        if changed or (database is not None and self.library is not None
                       and database.material_data is not self.given):
            self._give_qidi()

    def _check(self, eventtime):
        try:
            self._update()
        except Exception:
            logging.exception("vo_filament_library: check failed")
        return eventtime + CHECK_TIME


def load_config(config):
    return FilamentLibrary(config)
