# Valve Oil: the QIDI Box's status as its clients read it, in place of QIDI's
# compiled multi_color_controller.so
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# vo_klippy.so (rust/crates/vo-klippy/src/box_status.rs) makes the status from
# the saved variables, the filament library and the Box's sensors, and gives
# only the values that changed. This module has what only Klipper's Python can
# do. It reads the sensors from Klipper's objects, keeps the status as the
# dicts Klipper's webhooks compare, registers the commands that QIDI's module
# had and Valve Oil's other modules don't take, and answers QIDI's box_extras.so,
# which looks each slot's filament up in this module.
#
# Nothing here ends a print. A status that can't be made stays as it was, and
# a saved value that isn't what its name says counts as unset.
import json, logging, os
import vo_klippy

# QIDI's own filament list, used while Valve Oil's library can't be read
FILAMENT_LIST = ("/home/qidi/QIDI_Client/resource/filament_config/"
                 "filament-0.4.json")
TOOLHEAD_SENSOR = "filament_switch_sensor filament_switch_sensor"
BOXES, SLOTS = 4, 16
EXTERNAL_SLOT = 16
DEFAULT_FILAMENT = "QFA00"
# The saved variables the status shows
SHOWN = ("auto_init_detect", "auto_read_rfid", "auto_reload_detect",
         "box_count", "enable_box", "last_load_slot", "load_retry_num") \
    + tuple("%s_slot%d" % (kind, slot) for slot in range(SLOTS + 1)
            for kind in ("filament", "color"))
SETTINGS = {"SET_ENABLE_RFID_READ": "auto_read_rfid",
            "SET_ENABLE_INIT_READ_RFID": "auto_init_detect",
            "SET_ENABLE_AUTO_RELOAD": "auto_reload_detect"}
# The status's names for what it has about each slot's filament
FILAMENT_FIELDS = ("filament_id", "filament_str", "filament_type",
                   "vendor_str", "color_rgb_str", "min_temp", "max_temp")
SPOOL_NAMES = [
    [(field, "box%d_filament_info_%d_%s" % (slot // 4, slot % 4, field))
     for field in FILAMENT_FIELDS] for slot in range(SLOTS)]
# A Box's temperature is shown again once it moved this far, so the sensor's
# last digit doesn't send the status to every client once a second
TEMP_STEP = .1
# A nozzle temperature that suits a filament the library doesn't know
UNKNOWN_TOP = 240
# QIDI's box_rfid.so imports these, and goes with them. An old spool tag has a
# number for its filament and one for its color.
DEFAULT_RFID_FILAMENT_ID, DEFAULT_RFID_COLOR = DEFAULT_FILAMENT, "#FAFAFA"
LEGACY_RFID_FILAMENT_ID_MAP = {
    1: "QFA02", 2: "QFA01", 3: "QFA04", 4: "QFA05", 5: "QFA50", 6: "QFA16",
    7: "QFA00", 8: "QFA03", 11: "QFB54", 12: "QFB50", 13: "QFB55",
    14: "QFB53", 15: "QFU02", 18: "QFB01", 19: "QFB02", 20: "QFB51",
    24: "QFN20", 25: "QFN05", 26: "QFN21", 27: "QFN12", 30: "QFN04",
    31: "QFN14", 32: "QFS03", 33: "QFS01", 34: "QFC02", 36: "QFU03",
    37: "QFT01", 38: "QFT02", 39: "QFG00", 40: "QFG03", 41: "QFG02",
    42: "QFG50", 43: "QFG51", 44: "QFP01", 45: "QFG04", 46: "QFP02",
    49: "QFU00", 50: "QFU01"}
LEGACY_RFID_COLOR_MAP = {
    number: "#" + color for number, color in enumerate(
        "FAFAFA 060606 D9E3ED 5CF30F 63E492 2850FF FE98FE DFD628 228332"
        " 99DEFF 1714B0 CEC0FE CADE4B 1353AB 5EA9FD A878FF FE717A FF362D"
        " E2DFCD 898F9B 6E3812 CAC59F F28636 B87F2B".split(), 1)}
# What the status holds before the first one is made, as QIDI's did
EMPTY = {
    "task": {}, "box": {}, "box_warning_info": [], "extra": {},
    "filament_dry_extra": {"dry_state": 0, "end_time": 0},
    "extruder_limit_state": False, "auto_init_detect": 0,
    "auto_read_rfid": 0, "auto_reload_detect": 0, "enable_box": 0,
    "load_retry_num": 0, "box_count": 0,
    "operation": {"box_button_state": 0, "operate_state": 0,
                  "active_slot": "slot16"}}

# The filament library in QIDI's shape, {display name: entry}, or QIDI's own
# list while the library can't be read. box_extras.so has it as fila_json.
class Filaments:
    def __init__(self, printer):
        self.printer = printer
        self.own = self.own_text = None
    def _library(self):
        library = self.printer.lookup_object("vo_filament_library", None)
        if library is None or library.entries() is None:
            return None
        return library
    def _read_own(self):
        if self.own is None:
            self.own, self.own_text = {}, "{}"
            try:
                with open(FILAMENT_LIST, encoding="utf-8") as f:
                    text = f.read()
                self.own, self.own_text = dict(json.loads(text)), text
            except (OSError, ValueError, TypeError):
                logging.exception("multi_color_controller: can't read %s",
                                  FILAMENT_LIST)
        return self.own
    def list_name(self):
        return ("QIDI's filament list" if self._library() is None
                else "the filament library")
    def entries(self):
        library = self._library()
        return self._read_own() if library is None else library.entries()
    # The entries as JSON, for vo_klippy.so
    def text(self):
        library = self._library()
        if library is not None:
            return library.text()
        self._read_own()
        return self.own_text
    def _find(self, filament_id):
        filament_id = str(filament_id).strip()
        library = self._library()
        if library is not None:
            found = library.by_id(filament_id)
            return (found["name"], found["entry"]) if found else (None, None)
        return next((item for item in self._read_own().items()
                     if item[1].get("filament_id") == filament_id),
                    (None, None))
    # Called by box_extras.so, which shows the name without the vendor
    def get_filament_name_by_id(self, filament_id):
        name, entry = self._find(filament_id)
        if name is None:
            return "Unknown"
        vendor = entry.get("filament_vendor")
        return (name[len(vendor) + 1:]
                if vendor and name.startswith("%s " % (vendor,)) else name)
    def get_filament_info_by_id(self, filament_id):
        return self._find(filament_id)[1]

# One status in vo_klippy.so
class NativeStatus:
    def __init__(self):
        loaded = vo_klippy.get_lib()
        if loaded is None:
            raise ValueError("Klipper's vo_klippy.so can't be used")
        self.ffi, self.lib = ffi, lib = loaded
        self.size = lib.vo_box_status_bytes()
        # uint64_t for 8-byte alignment
        self.state = ffi.new("uint64_t[]", (self.size + 7) // 8)
        self.input = ffi.new("struct vo_box_status_in *")
        self.out = ffi.new("uint8_t[]", 32768)
        self.saved = self.library = self.index = None
        self.start()
    # Makes the next update give everything
    def start(self):
        if self.lib.vo_box_status_init(self.state, self.size) != 0:
            raise ValueError("vo_box_status_init failed")
    def set_saved(self, text):
        self.saved = self.ffi.from_buffer("uint8_t[]", text)
        self.input.saved, self.input.saved_len = self.saved, len(text)
    def set_library(self, text, count):
        library = self.ffi.from_buffer("uint8_t[]", text)
        index = self.ffi.new("struct vo_box_filament[]", max(count, 1))
        found = self.lib.vo_box_library_read(library, len(text), index, count)
        if not 0 <= found <= count:
            raise ValueError("vo_box_library_read gave %d" % (found,))
        self.library, self.index = library, index
        self.input.library, self.input.library_len = library, len(text)
        self.input.index, self.input.filaments = index, found
    # What changed since the last update, or None
    def update(self):
        while 1:
            count = self.lib.vo_box_status_update(
                self.state, self.input, self.out, len(self.out))
            if count >= 0:
                break
            if count != -2 or len(self.out) > 1 << 20:
                raise ValueError("vo_box_status_update gave %d" % (count,))
            self.out = self.ffi.new("uint8_t[]", 2 * len(self.out))
            self.start()
        return json.loads(self.ffi.buffer(self.out, count)[:]) \
            if count else None

class MultiColorController:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object("gcode")
        self.fila_json = Filaments(self.printer)
        # box_extras.so calls get_save_vars_filament_id and
        # get_save_vars_color_str on its box_adapter
        self.box_adapter = self
        self.status = EMPTY
        self.native = None
        self.is_failing = False
        # The status spools() was made from, and what it gave
        self.spools_of, self.slot_spools = None, {}
        # What the last status was made from
        self.shown = self.shown_saved = self.shown_library = None
        self.box_extras = self.save_variables = self.toolhead = None
        self.boxes, self.temps = [], [0.] * BOXES
        self.printer.register_event_handler("klippy:ready", self._ready)
        for name, handler, desc in (
                ("UPDATE_FILAMENT_INFORMATION",
                 self.cmd_UPDATE_FILAMENT_INFORMATION,
                 "Save a slot's filament and color"),
                ("SET_BOX_TEMP_CONTROL", self.cmd_SET_BOX_TEMP_CONTROL,
                 "Set a QIDI Box's temperature"),
                ("BOX_TEMP_SET", self.cmd_BOX_TEMP_SET,
                 "Heat the QIDI Boxes of a print's tools"),
                ("DISABLE_BOX_HEATER", self.cmd_DISABLE_BOX_HEATER,
                 "Turn off the QIDI Boxes BOX_TEMP_SET heated")):
            self.gcode.register_command(name, handler, desc=desc)
        for name in SETTINGS:
            self.gcode.register_command(name, self.cmd_SET_ENABLE,
                                        desc="Save %s" % (SETTINGS[name],))
        # The Smart 5's config and older firmware's have it as a macro
        if not config.has_section("gcode_macro EXTRUSION_AND_FLUSH"):
            self.gcode.register_command(
                "EXTRUSION_AND_FLUSH", self.cmd_EXTRUSION_AND_FLUSH,
                desc="Flush the nozzle hot enough for the last filament")
    def _ready(self):
        lookup = self.printer.lookup_object
        heaters = lookup("heaters").heaters
        self.box_extras = lookup("box_extras", None)
        self.save_variables = lookup("save_variables", None)
        self.toolhead = getattr(lookup(TOOLHEAD_SENSOR, None),
                                "runout_helper", None)
        self.boxes = [(lookup("aht20_f heater_box%d" % (n + 1,), None),
                       heaters.get("heater_box%d" % (n + 1,)),
                       [lookup("box_stepper slot%d" % (slot,), None)
                        for slot in range(4 * n, 4 * n + 4)])
                      for n in range(BOXES)]
        try:
            self.native = NativeStatus()
        except Exception as e:
            logging.exception("multi_color_controller: no status")
            self.gcode.respond_info("The QIDI Box's status can't be shown: %s"
                                    % (e,))
    def _variables(self):
        return getattr(self.save_variables, "allVariables", None) or {}
    # The sensors as the status shows them, a tuple Python compares with the
    # last one
    def _readings(self):
        readings = [getattr(self.box_extras, "b_endstop_state", 0),
                    bool(getattr(self.toolhead, "filament_present", False))]
        for n, (sensor, heater, steppers) in enumerate(self.boxes):
            temp = getattr(sensor, "temp", 0.)
            if abs(temp - self.temps[n]) >= TEMP_STEP or not temp:
                self.temps[n] = temp
            readings.append((
                self.temps[n], getattr(sensor, "humidity", 0),
                getattr(heater, "target_temp", 0.),
                tuple([getattr(stepper, "r_endstop_state", 1)
                       for stepper in steppers])))
        return tuple(readings)
    def get_status(self, eventtime=None):
        if self.native is None:
            return self.status
        try:
            self._update()
            self.is_failing = False
        except Exception:
            # Every value again once it works
            self.shown = None
            if not self.is_failing:
                self.is_failing = True
                logging.exception("multi_color_controller: status not updated")
        return self.status
    # Each slot's filament as the status has it, by slot number, 16 the
    # external spool. Valve Oil's modules only read it.
    def spools(self, eventtime=None):
        status = self.get_status(eventtime)
        if status is not self.spools_of:
            box = status["box"]
            spools = {slot: {field: box.get(name) for field, name in names}
                      for slot, names in enumerate(SPOOL_NAMES)}
            spools[EXTERNAL_SLOT] = status["extra"].get("filament_info", {})
            self.spools_of, self.slot_spools = status, spools
        return self.slot_spools
    def _update(self):
        readings, variables = self._readings(), self._variables()
        library = self.fila_json.entries()
        if (readings == self.shown and variables is self.shown_saved
                and library is self.shown_library):
            return
        native = self.native
        if self.shown is None:
            native.start()
        if variables is not self.shown_saved or self.shown is None:
            native.set_saved(json.dumps(
                {name: variables[name] for name in SHOWN if name in variables},
                default=str).encode())
        if library is not self.shown_library or self.shown is None:
            native.set_library(self.fila_json.text().encode(), len(library))
        into = native.input
        into.hub, into.toolhead = readings[:2]
        for box, (temp, humidity, target, clear) in zip(into.boxes,
                                                        readings[2:]):
            box.temperature, box.target = round(temp*100.), round(target*100.)
            box.humidity = int(humidity)
            box.inserted = [not state for state in clear]
        changed = native.update()
        if changed is not None:
            # New dicts, since Klipper compares this status with the last
            box = dict(self.status["box"], **changed.pop("box", {}))
            self.status = dict(self.status, box=box, **changed)
        self.shown, self.shown_saved = readings, variables
        self.shown_library = library
    # Called by box_extras.so with a saved variable's name
    def get_save_vars_filament_id(self, name):
        value = self._variables().get(name)
        return value if value and isinstance(value, str) else DEFAULT_FILAMENT
    def get_save_vars_color_str(self, name):
        return self._variables().get(name)
    def _save(self, name, value):
        # As SAVE_VARIABLE's literal, which the G-code line has in quotes
        self.gcode.run_script_from_command(
            'SAVE_VARIABLE VARIABLE=%s VALUE="%s"' % (name, value))
    def cmd_UPDATE_FILAMENT_INFORMATION(self, gcmd):
        slot = gcmd.get_int("SLOT", minval=0, maxval=EXTERNAL_SLOT)
        color = gcmd.get("COLOR").lstrip("#")
        vendor, filament = gcmd.get("VENDOR"), gcmd.get("FILAMENT")
        name = ("%s %s" % (vendor, filament)).strip()
        filament_id = (self.fila_json.entries().get(name) or {}).get(
            "filament_id")
        if not filament_id:
            where = ("The external spool" if slot == EXTERNAL_SLOT
                     else "Slot %d%s" % (slot // 4 + 1, "ABCD"[slot % 4]))
            gcmd.respond_info("%s's filament wasn't changed because %s is not"
                              " in %s." % (where, name,
                                           self.fila_json.list_name()))
            return
        if color.strip("0123456789abcdefABCDEF"):
            raise gcmd.error("COLOR=%s isn't a color such as FF8800" % (color,))
        self._save("filament_slot%d" % (slot,), repr(filament_id))
        self._save("color_slot%d" % (slot,), [color])
    # The commands' whole numbers, or None after saying that one is missing.
    # Only saying so keeps the print whose file sent it, as with QIDI's.
    def _ints(self, gcmd, *names):
        values = [gcmd.get_int(name, None) for name in names]
        if None not in values:
            return values
        gcmd.respond_info("%s needs %s" % (
            gcmd.get_command(), " and ".join("%s=" % n for n in names)))
        return None
    def cmd_SET_ENABLE(self, gcmd):
        values = self._ints(gcmd, "ENABLE")
        if values:
            self._save(SETTINGS[gcmd.get_command()], values[0])
    def cmd_SET_BOX_TEMP_CONTROL(self, gcmd):
        values = self._ints(gcmd, "BOX", "TEMP")
        if values:
            self.gcode.run_script_from_command(
                "SET_HEATER_TEMPERATURE HEATER=heater_box%d TARGET=%d"
                % tuple(values))
    # QIDI's box_extras.so works out and keeps what a print heats
    def _is_used(self):
        return (self.box_extras is not None
                and self._variables().get("enable_box") == 1)
    def cmd_BOX_TEMP_SET(self, gcmd):
        if self._is_used():
            self.box_extras.set_printing_box_temp_box1(gcmd)
    def cmd_DISABLE_BOX_HEATER(self, gcmd):
        if self._is_used():
            self.box_extras.disable_printing_box_temp_box1(gcmd)
    def cmd_EXTRUSION_AND_FLUSH(self, gcmd):
        values = self._ints(gcmd, "HOTEND")
        if not values:
            return
        last = self.get_save_vars_filament_id("last_load_filament_id")
        entry = self.fila_json.get_filament_info_by_id(last) or {}
        try:
            top = int(entry["nozzle_temperature"][1])
        except (KeyError, IndexError, TypeError, ValueError):
            top = UNKNOWN_TOP
        self.gcode.run_script_from_command(
            "CHECK_HOTEND_AND_FLUSH HOTEND=%d"
            % (max(values[0], top),))

def load_config(config):
    return MultiColorController(config)
