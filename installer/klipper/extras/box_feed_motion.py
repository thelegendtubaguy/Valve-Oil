# QIDI Box feed motion for Valve Oil.
#
# QIDI's Box code moves filament in one of two layouts, chosen by the
# box_stepper.so build:
#
# - staged (Max 4): a three-stage load home and a two-stage unload home on
#   each `box_stepper slotN`, with the profile passed as call arguments. Those
#   calls are wrapped so the fast push, approach speed, and acceleration can be
#   set through saved variables, globally or per slot. Plain do_home/do_move
#   are not wrapped: they also run the load pre-stage, slot auto-load, and
#   recovery.
# - single (Plus 5, Smart 5, Q2, Q2C): the load and unload are single do_home
#   moves whose lengths, speeds, and accelerations QIDI reads at the time of
#   the move. The Q2's load first pushes 200 mm (`load_hub_length_1`) before
#   its run to the hub.
#
# Both read some values through box_extras.get_value_by_key(name, default):
# the push from the spool to the hub, the park behind the hub after an unload
# (`extruder_unload_length_2*`) and after a slot load at insertion
# (`slot_load_length_3*`), the unload's second extruder retract (`exl_2`), and
# on the single layout every load and unload move. That lookup is wrapped to
# answer with the configured value; those settings are global only. QIDI
# passes the park distance as a negative length, and the answer keeps its
# sign.
#
# Settings that are absent keep QIDI's values; the installer saves each
# printer's package defaults. The effective motion is published as printer
# object status for Moonraker and Fluidd. vo_box_motion owns the settings and
# VO_BOX_MOTION; this module only answers QIDI's calls with them until Valve
# Oil runs every Box flow itself.

import hashlib
import logging
import math
import os

# box_stepper.so builds this module knows, with their layout. On staged builds
# each wrapped call must still match the traced argument shape and look
# plausible before it is changed. Other builds are left alone. The Plus 5's
# build keeps the multi-step methods but never calls them.
KNOWN_BUILDS = {
    "aedb3ea85c40d51d888acf148beb904c7b3175b20591c33606c0ccf774c38d75":
        ("01.01.07.02", "staged"),
    "58ee8c61bffc3d4e18edc9e56a326495b6a218348bbfb13f7a012a946039b0a5":
        ("01.01.07.01", "staged"),
    "1d726c7b341f7acca85d0770c8966da236d02ca4a635e8a0b72bd40c3ea7df01":
        ("01.01.06.05", "staged"),
    "dcb6feb05a7254a2d96140ebb545d824b4633de92c0acf02793b96a882c2dfe1":
        ("01.01.06.01-01.01.06.04", "staged"),
    "fc20d82a58b740c0d5e23a4043c23f3d2b9dcb386e72cda4e4619292331f6589":
        ("Plus 5 01.01.02.01", "single"),
    "c622d664d8e2cdecf01d4347b7fbf5c96ba3ba25ff83adabb4c1b3c760f65401":
        ("Plus 5 01.01.02.02", "single"),
    "6adf93a01d6a8969e4bffa85d01d9130f503676aca65d77f130bb8e7e902df56":
        ("Smart 5 01.01.02.01", "single"),
    "a4605558372251f45408cffb9816ef1d597467cd7c2ec15c2e901d8ec16e2aed":
        ("Q2 and Q2C 01.01.03.04", "single"),
}
# Vendor arguments traced live on 01.01.07.01 (01.01.07.02 passes the same
# ones: its load and unload methods are 01.01.07.01's). They stand in for the vendor
# baseline in status and validation until a load or unload supplies the real
# arguments; the wrappers always start from the arguments they receive.
VENDOR_BASELINE = {
    "load": (550, 380, 240, 85, 65, 10, 100),
    "unload": (-350, -1150, 65, 85, 100),
}
# QIDI's defaults for the values read through get_value_by_key, by layout, as
# traced on the Max 4 01.01.07.01 and the Plus 5 01.01.02.01. Lookups replace
# them with the default QIDI actually passes.
LOOKUP_BASELINE = {
    "staged": {"hub_speed": 85, "park_length": 260, "park_speed": 80,
               "park_accel": 50, "unload_extruder_length": 120},
    "single": {"hub_speed": 85, "fast_length": 720, "fast_speed": 100,
               "load_accel": 100, "approach_speed": 25,
               "unload_extruder_length": 100, "unload_speed": 100,
               "unload_accel": 50, "park_length": 260, "park_speed": 80,
               "park_accel": 50},
}
# Where a build's QIDI values differ from its layout's, traced with QIDI's
# modules in the harness (2026-12-21).
BUILD_BASELINE = {
    "6adf93a01d6a8969e4bffa85d01d9130f503676aca65d77f130bb8e7e902df56":
        {"fast_length": 610, "approach_speed": 10, "unload_speed": 65,
         "unload_extruder_length": 120},
    "a4605558372251f45408cffb9816ef1d597467cd7c2ec15c2e901d8ec16e2aed":
        {"hub_speed": 10, "fast_length": 660, "load_accel": 300,
         "approach_speed": 10, "unload_extruder_length": 120},
}

# (key, saved variable, direction, minimum, maximum, unit). The command
# parameter is the upper-case key; a slot override appends "_slotN" to the
# saved variable.
SETTINGS = (
    ("hub_speed", "vo_box_hub_speed", "lookup", 10, 150, "mm/s"),
    ("fast_length", "vo_box_load_fast_length", "load", 100, 2000, "mm"),
    ("fast_speed", "vo_box_load_fast_speed", "lookup", 10, 150, "mm/s"),
    ("fast_speed_1", "vo_box_load_fast_speed_1", "load", 10, 150, "mm/s"),
    ("fast_speed_2", "vo_box_load_fast_speed_2", "load", 10, 150, "mm/s"),
    ("approach_speed", "vo_box_load_approach_speed", "load", 2, 40,
     "mm/s"),
    ("load_accel", "vo_box_load_accel", "load", 20, 400, "mm/s\u00b2"),
    ("unload_speed_1", "vo_box_unload_speed_1", "unload", 10, 150, "mm/s"),
    ("unload_speed_2", "vo_box_unload_speed_2", "unload", 10, 150, "mm/s"),
    ("unload_accel", "vo_box_unload_accel", "unload", 20, 400,
     "mm/s\u00b2"),
    ("unload_speed", "vo_box_unload_speed", "lookup", 10, 150, "mm/s"),
    ("park_length", "vo_box_park_length", "lookup", 260, 1000, "mm"),
    ("park_speed", "vo_box_park_speed", "lookup", 10, 150, "mm/s"),
    ("park_accel", "vo_box_park_accel", "lookup", 20, 400, "mm/s\u00b2"),
    ("unload_extruder_length", "vo_box_unload_extruder_length", "retract",
     20, 300, "mm"),
)
# The settings each layout offers, in display order.
FIELDS = {
    "staged": ("hub_speed", "fast_length", "fast_speed_1", "fast_speed_2",
               "approach_speed", "load_accel", "unload_extruder_length",
               "unload_speed_1", "unload_speed_2", "unload_accel",
               "park_length", "park_speed", "park_accel"),
    "single": ("hub_speed", "fast_length", "fast_speed", "approach_speed",
               "load_accel", "unload_extruder_length", "unload_speed",
               "unload_accel", "park_length", "park_speed", "park_accel"),
}
# Settings that apply to every slot and take no SLOT= override.
GLOBAL_ONLY = {
    "staged": ("unload_extruder_length", "hub_speed", "park_length",
               "park_speed", "park_accel"),
    "single": FIELDS["single"],
}
# get_value_by_key names for the park behind the hub: after an unload, and
# after the slot load QIDI runs at insertion and for RELOAD_ALL.
PARK_LOOKUPS = {"extruder_unload_length_2": "park_length",
                "extruder_unload_length_2_speed": "park_speed",
                "extruder_unload_length_2_accel": "park_accel",
                "slot_load_length_3": "park_length",
                "slot_load_length_3_speed": "park_speed",
                "slot_load_length_3_accel": "park_accel"}
# get_value_by_key names answered with a setting, by layout.
LOOKUPS = {
    "staged": dict(PARK_LOOKUPS, **{
        "extruder_load_length_1_speed": "hub_speed",
        "exl_2": "unload_extruder_length"}),
    "single": dict(PARK_LOOKUPS, **{
        "load_hub_length_1_speed": "hub_speed",
        "extruder_load_length_1_speed": "hub_speed",
        "extruder_load_length_2": "fast_length",
        "extruder_load_length_2_speed": "fast_speed",
        "extruder_load_length_2_accel": "load_accel",
        "extruder_load_length_3_speed": "approach_speed",
        "extruder_unload_length_1_speed": "unload_speed",
        "extruder_unload_length_1_accel": "unload_accel",
        "exl_2": "unload_extruder_length"}),
}
EXTRUDER_RETRACT_KEY = "exl_2"
VENDOR_KEY_PREFIXES = ("multi_extruder_load_", "multi_extruder_unload_",
                       "extruder_load_length_", "extruder_unload_length_",
                       "slot_load_length_3", "load_hub_length_1",
                       EXTRUDER_RETRACT_KEY)


class ProfileError(Exception):
    pass


# Hashes by path, with the file's inode, size, and modification time:
# box_stepper.so is about 4 MB, about 40 ms to hash on the printer, and a
# RESTART, FIRMWARE_RESTART, or SAVE_CONFIG keeps this module loaded.
_HASHES = {}


def _hash_file(path):
    info = os.stat(path)
    key = (info.st_ino, info.st_size, info.st_mtime_ns)
    cached = _HASHES.get(path)
    if cached is not None and cached[0] == key:
        return cached[1]
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    _HASHES[path] = (key, digest.hexdigest())
    return digest.hexdigest()


def _change_distance(speed_a, speed_b, accel):
    return abs(speed_a * speed_a - speed_b * speed_b) / (2. * accel)


def _number(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) \
        and math.isfinite(value)


def plausible_load(vendor):
    """True if the vendor's (l1, l2, l3, v1, v2, v3, accel) look as traced."""
    if len(vendor) != 7 or not all(_number(v) for v in vendor):
        return False
    l1, l2, l3, v1, v2, v3, accel = vendor
    return (50 <= l1 <= 3000 and 50 <= l2 <= 3000 and 10 <= l3 <= 3000
            and 0 < v3 < min(v1, v2) and max(v1, v2) <= 300
            and 10 <= accel <= 2000)


def plausible_unload(vendor):
    """True if the vendor's (l1, l2, v1, v2, accel) look as traced."""
    if len(vendor) != 5 or not all(_number(v) for v in vendor):
        return False
    l1, l2, v1, v2, accel = vendor
    return (-5000 <= l1 <= -50 and -5000 <= l2 <= -50 and 0 < v1 <= 300
            and 0 < v2 <= 300 and 10 <= accel <= 2000)


def _whole(value):
    """Return value as an int if it is a finite whole number, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and (not math.isfinite(value)
                                     or value != int(value)):
        return None
    return int(value)


def _published(value):
    """Return a saved setting as JSON-safe status: int, None, or its repr."""
    if value is None:
        return None
    whole = _whole(value)
    return repr(value) if whole is None else whole


def override_name(name, slot):
    return "%s_%s" % (name, slot)


def slot_overrides(variables, slot):
    """Return {key: saved value} for the slot's overrides (staged only)."""
    return {key: _published(variables.get(override_name(name, slot)))
            for key, name, _kind, _low, _high, _unit in SETTINGS
            if key in FIELDS["staged"] and key not in GLOBAL_ONLY["staged"]
            and variables.get(override_name(name, slot)) is not None}


def parse_fields(variables, keys):
    """Return {key: int} for the global settings among keys that are set.

    Raises ProfileError naming the invalid variable.
    """
    values = {}
    for key, name, _kind, low, high, _unit in SETTINGS:
        if key not in keys:
            continue
        raw = variables.get(name)
        if raw is None:
            continue
        value = _whole(raw)
        if value is None or not low <= value <= high:
            raise ProfileError("%s must be a whole number from %d to %d"
                               % (name, low, high))
        values[key] = value
    return values


def lookup_value(variables, key, vendor):
    """Return (value, error) for a setting answered through a lookup.

    An unset or invalid setting uses QIDI's value.
    """
    try:
        values = parse_fields(variables, (key,))
    except ProfileError as e:
        return vendor, str(e)
    return values.get(key, vendor), None


def parse_settings(variables, direction, slot=None):
    """Return {key: int} for the settings a slot uses in one direction.

    A slot override wins over the global setting; unset settings are left
    out so the vendor argument applies. With slot None, only the global
    settings are read. Raises ProfileError naming the invalid variable.
    """
    values = {}
    for key, name, kind, low, high, _unit in SETTINGS:
        if kind != direction:
            continue
        if slot is not None and key not in GLOBAL_ONLY["staged"] \
                and variables.get(override_name(name, slot)) is not None:
            name = override_name(name, slot)
        raw = variables.get(name)
        if raw is None:
            continue
        value = _whole(raw)
        if value is None or not low <= value <= high:
            raise ProfileError("%s must be a whole number from %d to %d"
                               % (name, low, high))
        values[key] = value
    return values


def load_profile(vendor, settings):
    """Map settings onto the vendor's (l1, l2, l3, v1, v2, v3, accel).

    Raises ProfileError if the combined profile cannot run on the vendor
    planner.
    """
    vl1, vl2, vl3, vv1, vv2, vv3, va = vendor
    if not settings:
        return tuple(vendor)
    v1 = settings.get("fast_speed_1", vv1)
    v2 = settings.get("fast_speed_2", vv2)
    v3 = settings.get("approach_speed", vv3)
    accel = settings.get("load_accel", va)
    vendor_fast = vl1 + vl2
    fast = settings.get("fast_length", vendor_fast)
    if v3 >= min(v1, v2):
        raise ProfileError("approach speed %d mm/s must be below both fast "
                           "stage speeds" % (v3,))
    reach_v1 = v1 * v1 / (2. * accel)
    l2_needed = (_change_distance(v1, v2, accel)
                 + _change_distance(v2, v3, accel))
    l2 = min(vl2, int(math.floor(fast - reach_v1)))
    if l2 < math.ceil(l2_needed):
        raise ProfileError(
            "fast push %d mm is too short for %d then %d mm/s, slowing to "
            "%d mm/s, at acceleration %d" % (fast, v1, v2, v3, accel))
    l1 = fast - l2
    l3 = vl3 + max(0, vendor_fast - fast)
    return (l1, l2, l3, v1, v2, v3, accel)


def unload_profile(vendor, settings):
    """Map settings onto the vendor's (l1, l2, v1, v2, accel)."""
    vl1, vl2, vv1, vv2, va = vendor
    if not settings:
        return tuple(vendor)
    v1 = settings.get("unload_speed_1", vv1)
    v2 = settings.get("unload_speed_2", vv2)
    accel = settings.get("unload_accel", va)
    if v1 == v2:
        raise ProfileError("unload speeds must differ (both %d mm/s)" % (v1,))
    if abs(vl1) < v1 * v1 / (2. * accel):
        raise ProfileError("unload stage 1 (%d mm) is too short to reach %d "
                           "mm/s at acceleration %d" % (abs(vl1), v1, accel))
    if abs(vl2) < (_change_distance(v1, v2, accel)
                   + v2 * v2 / (2. * accel)):
        raise ProfileError("unload stage 2 (%d mm) is too short for %d -> %d "
                           "mm/s at acceleration %d"
                           % (abs(vl2), v1, v2, accel))
    return (vl1, vl2, v1, v2, accel)


def plan_load(variables, slot, vendor):
    """Return (profile, state, error) for the slot's next load.

    State is vendor, custom, or error; on error the profile is the vendor's.
    With slot None this is the global profile.
    """
    vendor = tuple(vendor)
    try:
        settings = parse_settings(variables, "load", slot)
        profile = load_profile(vendor, settings)
    except ProfileError as e:
        return vendor, "error", str(e)
    return profile, "vendor" if profile == vendor else "custom", None


def plan_unload(variables, slot, vendor):
    """Return (profile, state, error) for the slot's next unload."""
    vendor = tuple(vendor)
    try:
        settings = parse_settings(variables, "unload", slot)
        profile = unload_profile(vendor, settings)
    except ProfileError as e:
        return vendor, "error", str(e)
    return profile, "vendor" if profile == vendor else "custom", None


def vendor_values(vendor, layout):
    values = dict(vendor["lookup"])
    if layout != "staged":
        return values
    l1, l2, l3, v1, v2, v3, accel = vendor["load"]
    u1, u2, uv1, uv2, uaccel = vendor["unload"]
    values.update({"fast_length": l1 + l2, "fast_speed_1": v1,
                   "fast_speed_2": v2, "approach_speed": v3,
                   "approach_length": l3, "load_accel": accel,
                   "unload_speed_1": uv1, "unload_speed_2": uv2,
                   "unload_accel": uaccel, "unload_length_1": abs(u1),
                   "unload_length_2": abs(u2)})
    return values


class BoxFeedMotion:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object("gcode")
        self.build = None
        self.layout = None
        self.vendor = None
        self.status = None
        self.slots = {}
        self._reported = set()
        self._status_cache = None
        self._set_status("waiting for Klipper to become ready")
        self.printer.register_event_handler("klippy:ready", self._handle_ready)

    # ------------------------------------------------------------- variables
    def _raw_variables(self):
        save_vars = self.printer.lookup_object("save_variables", None)
        if save_vars is None:
            return None
        return getattr(save_vars, "allVariables", None)

    def _variables(self):
        return self._raw_variables() or {}

    def _report(self, message):
        logging.info("vo_box_feed_motion: %s", message)
        if message in self._reported:
            return
        self._reported.add(message)
        self.gcode.respond_info("Box feed motion: %s" % (message,))

    def _slot_names(self):
        return sorted(self.slots, key=_slot_key)

    def _fields(self):
        """Settings this printer's Box code offers; all of them until known."""
        if self.layout is None:
            return tuple(key for key, *_rest in SETTINGS)
        return FIELDS[self.layout]

    def _global_only(self):
        return GLOBAL_ONLY[self.layout or "staged"]

    # ----------------------------------------------------------------- setup
    def _set_status(self, status):
        self.status = status
        self._status_cache = None
        logging.info("vo_box_feed_motion: %s", status)

    def _handle_ready(self):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "box_stepper.so")
        try:
            digest = _hash_file(path)
        except OSError:
            self._set_status("inactive: QIDI's box_stepper.so not found")
            return
        known = KNOWN_BUILDS.get(digest)
        if known is None:
            self._set_status("inactive: box_stepper.so %s is not a QIDI Box "
                             "build this module knows" % (digest[:12],))
            return
        build, layout = known
        staged = layout == "staged"
        slots = {}
        for name, obj in self.printer.lookup_objects("box_stepper"):
            methods = [getattr(obj, attr, None) for attr in
                       ("do_home_three_steps", "do_home_double_steps")]
            if staged and not all(callable(m) for m in methods):
                continue
            slots[name.split()[-1]] = (obj, methods)
        if not slots:
            self._set_status("inactive: no QIDI Box slots found")
            return
        extras = self.printer.lookup_object("box_extras", None)
        lookup = getattr(extras, "get_value_by_key", None)
        if not staged and not callable(lookup):
            self._set_status("inactive: QIDI's box_extras lookup not found")
            return
        if staged:
            for slot, (obj, (load, unload)) in slots.items():
                obj.do_home_three_steps = self._wrap_load(slot, load)
                obj.do_home_double_steps = self._wrap_unload(slot, unload)
        self.build = build
        self.layout = layout
        self.vendor = {"lookup": dict(LOOKUP_BASELINE[layout],
                                      **BUILD_BASELINE.get(digest, {}))}
        if staged:
            self.vendor.update(VENDOR_BASELINE)
        if callable(lookup):
            extras.get_value_by_key = self._wrap_lookup(lookup)
        else:
            logging.info("vo_box_feed_motion: box_extras lookup not found; "
                         "hub, park, and extruder retract use QIDI's values")
        self.slots = slots
        self._set_status("active on %s, %d slots" % (build, len(slots)))
        vendor_keys = _vendor_keys(self._variables())
        if vendor_keys:
            logging.info("vo_box_feed_motion: vendor motion keys saved: %s",
                         vendor_keys)

    # -------------------------------------------------------------- wrappers
    def _wrap_load(self, slot, original):
        def do_home_three_steps(*args, **kwargs):
            call_args = args
            try:
                if not kwargs and len(args) == 9 \
                        and _endstop_names(args[0]) == ["e_endstop"]:
                    vendor = tuple(args[1:8])
                    if plausible_load(vendor):
                        self._observe("load", vendor)
                        profile = self._load_for(slot, vendor)
                        call_args = (args[0],) + tuple(profile) + tuple(args[8:])
                    else:
                        self._report("load arguments %r are not as traced; "
                                     "vendor motion is unchanged" % (vendor,))
            except Exception:
                logging.exception("vo_box_feed_motion: load profile failed")
            return original(*call_args, **kwargs)
        return do_home_three_steps

    def _wrap_lookup(self, original):
        lookups = LOOKUPS[self.layout]

        def get_value_by_key(*args, **kwargs):
            value = original(*args, **kwargs)
            try:
                key = lookups.get(args[0]) if not kwargs and len(args) == 2 \
                    and isinstance(args[0], str) \
                    else None
                size = abs(value) if _number(value) else 0
                if key is not None and 0 < size <= 5000:
                    self._observe_lookup(key, size)
                    answer, error = lookup_value(self._variables(), key,
                                                 size)
                    if error is not None:
                        self._report("%s uses QIDI's value: %s"
                                     % (key, error))
                    if answer != size:
                        answer = answer if value > 0 else -answer
                        logging.info("vo_box_feed_motion: %s %s (vendor %s)",
                                     args[0], answer, value)
                        return answer
            except Exception:
                logging.exception("vo_box_feed_motion: %s lookup failed",
                                  args[0] if args else "?")
            return value
        return get_value_by_key

    def _wrap_unload(self, slot, original):
        def do_home_double_steps(*args, **kwargs):
            call_args = args
            try:
                if not kwargs and len(args) == 7 \
                        and _endstop_names(args[0]) == ["b_endstop"]:
                    vendor = tuple(args[1:6])
                    if not plausible_unload(vendor):
                        self._report("unload arguments %r are not as traced; "
                                     "vendor motion is unchanged" % (vendor,))
                        return original(*args, **kwargs)
                    self._observe("unload", vendor)
                    profile, _state, error = plan_unload(self._variables(),
                                                         slot, vendor)
                    if error is not None:
                        self._report("%s unload uses vendor motion: %s"
                                     % (slot, error))
                    call_args = (args[0],) + tuple(profile) + tuple(args[6:])
                    if call_args != args:
                        logging.info("vo_box_feed_motion: %s unload %s "
                                     "(vendor %s)", slot, profile, vendor)
            except Exception:
                logging.exception("vo_box_feed_motion: unload profile failed")
            return original(*call_args, **kwargs)
        return do_home_double_steps

    def _observe(self, kind, value):
        """Use the vendor's actual arguments as the published baseline."""
        if self.vendor.get(kind) != value:
            self.vendor[kind] = value
            self._status_cache = None

    def _observe_lookup(self, key, value):
        value = _whole(value) if _whole(value) is not None else value
        if self.vendor["lookup"].get(key) != value:
            self.vendor["lookup"][key] = value
            self._status_cache = None

    def _load_for(self, slot, vendor):
        vendor = tuple(vendor)
        profile, _state, error = plan_load(self._variables(), slot, vendor)
        if error is not None:
            self._report("%s load uses vendor motion: %s" % (slot, error))
        if profile != vendor:
            logging.info("vo_box_feed_motion: %s load %s (vendor %s)",
                         slot, profile, vendor)
        return profile

    # ---------------------------------------------------------------- motion
    def _lookups(self, variables):
        """Return {key: (value, error)} for the settings answered by lookup."""
        layout = self.layout or "staged"
        vendor = self.vendor["lookup"] if self.vendor else \
            LOOKUP_BASELINE[layout]
        keys = set(LOOKUPS[layout].values())
        return {key: lookup_value(variables, key, vendor.get(key))
                for key in FIELDS[layout] if key in keys}

    def _motion(self, variables, slot):
        """Return the published staged load and unload for a slot.

        With slot None this is the global profile, which slots without
        overrides use. Requires an active staged integration.
        """
        profile, state, error = plan_load(variables, slot,
                                          self.vendor["load"])
        l1, l2, l3, v1, v2, v3, accel = [int(v) for v in profile]
        unload, unload_state, unload_error = plan_unload(
            variables, slot, self.vendor["unload"])
        u1, u2, uv1, uv2, uaccel = [int(v) for v in unload]
        return {
            "overrides": slot_overrides(variables, slot) if slot else {},
            "load": {"state": state, "error": error, "fast_length": l1 + l2,
                     "fast_speed_1": v1, "fast_speed_2": v2,
                     "approach_speed": v3, "approach_length": l3,
                     "accel": accel},
            "unload": {"state": unload_state, "error": unload_error,
                       "speed_1": uv1, "speed_2": uv2, "accel": uaccel,
                       "length_1": abs(u1), "length_2": abs(u2)},
        }

    def _effective(self, variables):
        """Return {key: value} each setting runs with on this printer."""
        values = {key: value for key, (value, _error)
                  in self._lookups(variables).items()}
        if self.layout == "staged" and self.vendor:
            motion = self._motion(variables, None)
            load, unload = motion["load"], motion["unload"]
            values.update({
                "fast_length": load["fast_length"],
                "fast_speed_1": load["fast_speed_1"],
                "fast_speed_2": load["fast_speed_2"],
                "approach_speed": load["approach_speed"],
                "load_accel": load["accel"],
                "unload_speed_1": unload["speed_1"],
                "unload_speed_2": unload["speed_2"],
                "unload_accel": unload["accel"]})
        return values

    def _problems(self, variables):
        problems = []
        if self.layout == "staged" and self.vendor:
            motion = self._motion(variables, None)
            for direction in ("load", "unload"):
                if motion[direction]["error"] is not None:
                    problems.append("%s uses vendor motion: %s" % (
                        direction, motion[direction]["error"]))
        elif self.layout is None:
            for direction in ("load", "unload"):
                try:
                    parse_settings(variables, direction)
                except ProfileError as e:
                    problems.append("%s uses vendor motion: %s"
                                    % (direction, e))
        for key, (_value, error) in sorted(self._lookups(variables).items()):
            if error is not None:
                problems.append("%s uses QIDI's value: %s" % (key, error))
        return problems

    # ---------------------------------------------------------------- status
    def get_status(self, eventtime=None):
        # QIDI's SAVE_VARIABLE replaces allVariables on every save, so an
        # unchanged dict object means unchanged settings.
        raw = self._raw_variables()
        cache = self._status_cache
        if cache is None or cache[0] is not raw:
            try:
                status = self._build_status(raw or {})
            except Exception:
                logging.exception("vo_box_feed_motion: status failed")
                status = self._build_status({}, "status failed; see klippy.log")
            cache = self._status_cache = (raw, status)
        return cache[1]

    def _build_status(self, variables, problem=None):
        vendor = self.vendor
        fields = self._fields()
        status = {
            "active": vendor is not None,
            "status": self.status,
            "firmware": self.build,
            "layout": self.layout,
            "fields": list(fields),
            "global_only": [key for key in fields
                            if key in self._global_only()],
            "limits": {key: {"min": low, "max": high, "unit": unit,
                             "direction": kind}
                       for key, _name, kind, low, high, unit in SETTINGS
                       if key in fields},
            "vendor": vendor_values(vendor, self.layout) if vendor else None,
            "effective": self._effective(variables) if vendor else None,
            "settings": {key: _published(variables.get(name))
                         for key, name, _kind, _low, _high, _unit in SETTINGS
                         if key in fields},
            "problems": [problem] if problem else self._problems(variables),
            "vendor_keys": _vendor_keys(variables),
            "slots": {},
        }
        if vendor and self.layout == "staged":
            status["slots"] = {slot: self._motion(variables, slot)
                               for slot in self._slot_names()}
        return status


def _vendor_keys(variables):
    return sorted("%s=%r" % (name, value) for name, value in variables.items()
                  if name.startswith(VENDOR_KEY_PREFIXES))


def _slot_key(slot):
    number = slot[len("slot"):]
    return (0, int(number), "") if number.isdigit() else (1, 0, slot)


def _endstop_names(endstops):
    try:
        return [name for _endstop, name in endstops]
    except Exception:
        return None


def load_config(config):
    return BoxFeedMotion(config)
