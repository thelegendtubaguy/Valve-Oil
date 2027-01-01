# QIDI Box motion for Valve Oil.
#
# Valve Oil's own Box slot motion. It holds the motion primitives every Box
# flow is built from, and the one table of motion settings.
#
# Primitives (design D3):
# - A slot move of a fixed length runs on Valve Oil's own trapq, with the
#   slot motor borrowed from QIDI's Box code and handed back afterwards, as
#   vo_box_slot_jog does.
# - A move that ends on a sensor (the hub, the toolhead feed sensor, or the
#   slot's inlet) is a Klipper homing move (homing.HomingMove) on the same
#   trapq, with the Box MCU's own MCU_endstop. QIDI's box_stepper keeps each
#   slot's endstops as BoxEndstop objects, b_endstop (hub), e_endstop
#   (toolhead), and r_endstop (inlet), whose get_endstops() gives Klipper's
#   (MCU_endstop, name) pairs; every slot motor of the Box is on the hub and
#   toolhead endstops, and each on its own inlet (harness, 2026-12-21, Max 4
#   and Q2 builds). Every Box sensor reads 0 with filament, so a home toward a sensor
#   detecting filament waits for Klipper's untriggered state and a home until
#   it clears waits for the triggered state, as QIDI's own homes do.
# - The hub and toolhead endstops aren't wired to their sensors. The host
#   drives their pins (PA9 and PA10 on the last Box): two box_extras timers,
#   which QIDI's flows start before a home and stop after it, read the sensor
#   every 10 ms and write a change to its pin. A home without its timer runs
#   its full length, or stops at once, on whatever the pin was left at. Each
#   inlet endstop reads its own sensor (harness and a Plus 5, 2026-12-22).
# - An unload's pull out of the toolhead (SlotRail.pull) borrows the
#   extruder's own motor too, on the same trapq, so both motors pull at one
#   rate. The host stops sending steps once the toolhead sensor clears; no
#   endstop is armed, so the steps already sent, about 0.1 s, still run.
# - Gearing ties the slot motor to the extruder through QIDI's
#   extruder_stepper, after the slot's step clock is reset. The Box's feed is
#   stopped and the slot's step clock put back to Klipper's, as a homing
#   move's end does (openspec/specs/qidi-box-filament).
# - With one slot-move queue, only one Valve Oil move drives a Box slot at a
#   time, and moves that ask while one runs take their turn in the order they
#   asked.
#
# Settings (design D8). Every setting is saved as vo_box_<setting> for all
# slots and vo_box_<setting>_slotN for one slot. An unset setting uses the
# length the printer measured, if it's one of the two it measures, or else its
# default; an invalid one is as good as unset and says why on the console
# and in the status. Only the fast push and the approach limit after it
# differ by printer, from the printer profile (_vo_printer's box_fast_length
# and box_approach_length); every other default is the value QIDI's Box code
# uses for that move.

import contextlib
import logging
import math
import re

import chelper
from . import force_move, homing
from .vo_box_flow_record import Recorder
from .vo_box_motion_feed import BoxFeed
from .vo_box_motion_insert import InsertMotion
from .vo_box_motion_load import LoadFlows
from .vo_box_motion_print import PrintFlows
from .vo_printer_state import (print_active, print_state, paused,
                               saved_variables, slot_label, slot_number)

PROFILE_SECTION = "gcode_macro _vo_printer"
ACCEL_UNIT = "mm/s²"
# (key, saved variable, minimum, maximum, unit), in display order. The
# command parameter is the key upper-cased; a slot's own value appends
# "_slotN" to the saved variable, N being QIDI's 0-based slot number.
SETTINGS = (
    ("hub_speed", "vo_box_hub_speed", 10, 150, "mm/s"),
    ("hub_accel", "vo_box_hub_accel", 20, 400, ACCEL_UNIT),
    ("fast_length", "vo_box_load_fast_length", 100, 2000, "mm"),
    ("fast_speed", "vo_box_load_fast_speed", 10, 150, "mm/s"),
    ("approach_speed", "vo_box_load_approach_speed", 2, 40, "mm/s"),
    ("load_accel", "vo_box_load_accel", 20, 400, ACCEL_UNIT),
    ("unload_extruder_length", "vo_box_unload_extruder_length", 20, 300,
     "mm"),
    ("unload_speed", "vo_box_unload_speed", 10, 150, "mm/s"),
    ("unload_accel", "vo_box_unload_accel", 20, 400, ACCEL_UNIT),
    ("park_length", "vo_box_park_length", 260, 1000, "mm"),
    ("park_speed", "vo_box_park_speed", 10, 150, "mm/s"),
    ("park_accel", "vo_box_park_accel", 20, 400, ACCEL_UNIT),
    # Ranges the Box firmware can feed at every length (vo_box_motion_feed).
    ("feed_speed", "vo_box_feed_speed", 10, 26, "mm/s"),
    ("feed_accel", "vo_box_feed_accel", 20, 100, ACCEL_UNIT),
    ("feed_length", "vo_box_feed_length", 5, 120, "mm"),
)
FIELDS = tuple(key for key, *_rest in SETTINGS)
# The value QIDI's Box code uses for each move, the same on every printer
# (harness, 2026-12-21, all four builds, unless noted): the run to the hub at
# 85 mm/s and 50 mm/s² (the Q2 runs it at 10 mm/s), the fast push at 100 mm/s
# and 100 mm/s² (the Max 4's first stage 85 mm/s, the Q2's 300 mm/s²), the
# approach at 10 mm/s (the Plus 5's 25 mm/s), the extruder's second retract
# of 120 mm (the Plus 5's 100 mm), the pull back to the hub at 100 mm/s and
# 50 mm/s² (the Max 4 at 65 then 85 mm/s and 100 mm/s², the Smart 5 at
# 65 mm/s), the park 260 mm behind the hub at 80 mm/s and 50 mm/s², and the
# feed of 18 mm a push at 40 mm/s and 40 mm/s² (slot_sync's auto_start), which
# peaks at 26.8 mm/s. fast_length comes from the printer profile. Valve Oil's
# defaults, the same on every printer, differ for every move but the feed,
# whose 26 mm/s is that peak, and for the extruder's retract, which only limits
# how far an unload's pull may go (vo_box_motion_load's PULL_PAST). One slot
# of a Max 4 slipped on an unload at 150 mm/s and again at 125 mm/s
# (2026-12-28), so speed alone doesn't prevent it (SLOW_LIMIT there).
DEFAULTS = {
    "hub_speed": 125, "hub_accel": 300, "fast_speed": 125,
    "approach_speed": 25, "load_accel": 300, "unload_extruder_length": 55,
    "unload_speed": 125, "unload_accel": 300, "park_length": 260,
    "park_speed": 125, "park_accel": 300, "feed_speed": 26, "feed_accel": 40,
    "feed_length": 18,
}
FEED_LENGTH_WARNING = (
    "Warning: FEED_LENGTH is %d mm instead of %d. A longer push can overfill "
    "the Box's buffer and a shorter one can leave it empty, and either can "
    "stop a print. FEED_LENGTH=%s puts it back.")
# The Plus 5's QIDI fast push and approach limit, for a profile without them.
PROFILE_FALLBACK = {"box_fast_length": 720, "box_approach_length": 250}
# What the printer measured, saved in one variable as {"push": {"slotN":
# [mm, ...]}, "pull": {...}}, each slot's last MEASURED_KEPT.
# - push: how far past the hub the toolhead sensor detected filament, on loads
#   that ran from the hub to it without recovery. The fast push ends
#   PUSH_MARGIN short of the shortest, once there are PUSH_LOADS of them, the
#   slot's own or else its Box's. A slot that slips only reads long, so the
#   shortest is the safe one, and a push that is too long still stops at the
#   sensor.
# - pull: how far the extruder pulled until the toolhead sensor cleared, with
#   the pulls of a retried unload together. The longest is the extruder's
#   retract length where it's over the default, up to PULL_MOST, since a
#   shorter limit could only stop an unload that would have worked.
# - run: how far filament grabbed at the inlet ran until the hub sensor
#   detected it. The grab put it 50 mm into the slot, so pulled back that far
#   from the hub it's still held. The shortest counts, since a slot that slips
#   only reads long. A slot without its own goes by its Box's shortest less
#   RUN_SPREAD: a Plus 5's slots differed by 150 mm (2026-12-30).
MEASURED = "vo_box_measured"
MEASURED_KEPT = 10
PUSH, PULL, RUN = "push", "pull", "run"
MEASURES = {"fast_length": PUSH, "unload_extruder_length": PULL}
PUSH_LOADS, PUSH_MARGIN = 3, 25
RUN_SPREAD = 200
PULL_MOST = 120
USE_GLOBAL = "global"
USE_DEFAULT = "default"

# Box sensors a home can end on, and QIDI's box_stepper attribute for each.
HUB, TOOLHEAD, INLET = "hub", "toolhead", "inlet"
SENSOR_ENDSTOPS = {HUB: "b_endstop", TOOLHEAD: "e_endstop", INLET: "r_endstop"}
# The box_extras timer that copies each sensor to the pin its homes stop on.
SENSOR_RELAYS = {HUB: "b_endstop_timer", TOOLHEAD: "e_endstop_timer"}
# How long a relay runs before a home on it starts, for its first write, s.
RELAY_LEAD = 0.05
# Klipper's `triggered` for a home toward a sensor detecting filament, and for
# one back until it clears. Every Box sensor reads 0 with filament.
TOWARD_FILAMENT, UNTIL_CLEAR = False, True
MISSED = "No trigger on "
TOOLHEAD_SENSOR = "filament_switch_sensor filament_switch_sensor"
# QIDI's stepper_enable switches a motor on this long before the time it is
# given, so a borrowed motor's first move leaves that much room ahead of it,
# then waits for the motor to settle.
ENABLE_LEAD = 0.300
ENABLE_SETTLE = 0.100
# A SlotMover's room ahead of the Box MCU's clock for the motor enable, which
# QIDI's stepper_enable sends 0.3 s before the time it's given, and for host
# delays; its margin after the steps Klipper has generated; and how long after
# its last move it hands the motor back.
TIMED_LEAD = 0.8
TIMED_MARGIN = 0.1
STEPCOMPRESS_FLUSH_TIME = 0.050
RELEASE_MARGIN = 0.25
# How often a pull with the extruder asks whether the filament is out, and how
# long after its full length the sensor may still say so, s.
PULL_POLL = 0.010
PULL_SETTLE = 0.100


def _whole(value):
    """VALUE as an int if it is a finite whole number, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and (not math.isfinite(value)
                                     or value != int(value)):
        return None
    return int(value)


def _published(value):
    """A saved setting as status: a number as saved, None otherwise."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or not math.isfinite(value):
        return None
    whole = _whole(value)
    return value if whole is None else whole


# ---------------------------------------------------------------- settings
class MotionSettings:
    """The one table of Box motion settings: what is saved for all slots and
    for each slot, the defaults, and what each slot's moves use."""

    def __init__(self, fast_length, approach_length):
        self.defaults = dict(DEFAULTS, fast_length=fast_length)
        self.approach_length = approach_length
        self.limits = {key: {"min": low, "max": high, "unit": unit}
                       for key, _name, low, high, unit in SETTINGS}
        self.names = {key: name for key, name, *_rest in SETTINGS}

    @staticmethod
    def slot_name(name, slot):
        return "%s_slot%d" % (name, slot)

    def check(self, key, raw):
        """Why a saved value of KEY can't be used, or None."""
        low, high = self.limits[key]["min"], self.limits[key]["max"]
        value = _whole(raw)
        if value is None or not low <= value <= high:
            return "saved %r is not a whole number from %d to %d %s" % (
                raw, low, high, self.limits[key]["unit"])
        return None

    @staticmethod
    def distances(variables, kind, slot):
        """SLOT's saved PUSH, PULL, or RUN distances, oldest first."""
        saved = variables.get(MEASURED)
        kinds = saved.get(kind) if isinstance(saved, dict) else None
        found = kinds.get("slot%d" % (slot,)) if isinstance(kinds, dict) \
            else None
        return [number for number in map(_whole, found)
                if number is not None and number > 0][-MEASURED_KEPT:] \
            if isinstance(found, (list, tuple)) else []

    def behind_hub(self, variables, slot):
        """How far behind the hub SLOT's filament may go and still be held, or
        None before a run to the hub was measured."""
        runs = self.distances(variables, RUN, slot)
        if runs:
            return min(runs)
        first = slot // 4 * 4
        runs = [number for other in range(first, first + 4)
                for number in self.distances(variables, RUN, other)]
        return max(0, min(runs) - RUN_SPREAD) if runs else None

    def measured(self, variables, slot):
        """{key: {value, flows, shortest, longest}} of the lengths measured
        for SLOT. VALUE is None while the default stands."""
        found = {}
        pushes = self.distances(variables, PUSH, slot)
        if len(pushes) < PUSH_LOADS:
            first = slot // 4 * 4
            pushes = [number for other in range(first, first + 4)
                      for number in self.distances(variables, PUSH, other)]
        if pushes:
            limits = self.limits["fast_length"]
            found["fast_length"] = self._measure(
                pushes, max(limits["min"], min(
                    limits["max"], min(pushes) - PUSH_MARGIN))
                if len(pushes) >= PUSH_LOADS else None)
        pulls = self.distances(variables, PULL, slot)
        if pulls:
            pull = min(PULL_MOST, max(pulls))
            found["unload_extruder_length"] = self._measure(
                pulls, pull if pull > self.defaults["unload_extruder_length"]
                else None)
        return found

    @staticmethod
    def _measure(distances, value):
        return {"value": value, "flows": len(distances),
                "shortest": min(distances), "longest": max(distances)}

    def with_distance(self, variables, kind, slot, distance):
        """What MEASURED becomes with one more DISTANCE of KIND, or None for a
        distance that can't be one."""
        distance = int(round(distance))
        if kind == PUSH and not self.limits["fast_length"]["min"] \
                <= distance <= self.limits["fast_length"]["max"] \
                or distance <= 0:
            return None
        saved = variables.get(MEASURED)
        saved = saved if isinstance(saved, dict) else {}
        kinds = {name: dict(saved[name]) for name in (PUSH, PULL, RUN)
                 if isinstance(saved.get(name), dict)}
        kinds.setdefault(kind, {})["slot%d" % (slot,)] = (
            self.distances(variables, kind, slot)
            + [distance])[-MEASURED_KEPT:]
        return kinds

    @staticmethod
    def without_slot(variables, slot=None):
        """What MEASURED becomes without SLOT's distances, or any slot's."""
        saved = variables.get(MEASURED)
        if slot is None or not isinstance(saved, dict):
            return None
        return {kind: {name: found for name, found in slots.items()
                       if name != "slot%d" % (slot,)}
                for kind, slots in saved.items() if isinstance(slots, dict)}

    def resolve(self, variables, slot=None):
        """(values, problems) for all slots, or for SLOT: each setting's
        effective value, and why any saved value falls back."""
        values, problems = {}, []
        measured = {} if slot is None else self.measured(variables, slot)
        for key, name, *_rest in SETTINGS:
            found = measured.get(key, {}).get("value")
            value = found or self.defaults[key]
            # Without its number, which changes as the printer measures and
            # would make each a new problem to report.
            instead = "the measured length" if found else value
            raw = variables.get(name)
            if raw is not None:
                why = self.check(key, raw)
                if why is None:
                    value = instead = int(raw)
                else:
                    problems.append("%s: %s; using %s"
                                    % (key.upper(), why, instead))
            if slot is not None:
                raw = variables.get(self.slot_name(name, slot))
                if raw is not None:
                    why = self.check(key, raw)
                    if why is None:
                        value = int(raw)
                    else:
                        problems.append("%s (slot %d): %s; using %s"
                                        % (key.upper(), slot, why, instead))
            values[key] = value
        return values, problems

    def saved(self, variables, slot=None):
        """{key: saved value or None} for all slots, or SLOT's own."""
        return {key: _published(variables.get(
                    name if slot is None else self.slot_name(name, slot)))
                for key, name, *_rest in SETTINGS}

    def approach_limit(self, fast_length):
        """How far a load's approach after a FAST_LENGTH fast push may go:
        the printer's approach limit, plus whatever a shorter fast push than
        the default leaves, so the load reaches as far as QIDI's."""
        return self.approach_length + max(
            0, self.defaults["fast_length"] - fast_length)

    def status(self, variables, slots):
        values, problems = self.resolve(variables)
        status = {
            "fields": list(FIELDS),
            "limits": self.limits,
            "defaults": dict(self.defaults),
            "settings": self.saved(variables),
            "effective": values,
            "slots": {},
            "problems": problems,
        }
        for slot in slots:
            slot_values, slot_problems = self.resolve(variables, slot)
            status["slots"]["slot%d" % slot] = {
                "settings": self.saved(variables, slot),
                "effective": slot_values,
                "measured": self.measured(variables, slot)}
            status["problems"].extend(problem for problem in slot_problems
                                      if problem not in status["problems"])
        return status


# ------------------------------------------------------------ QIDI's builds
def prepare_qidi_code(config):
    """Ready the Q2's and Q2C's builds of QIDI's Box modules for the box.cfg
    every printer has, which Klipper loads after vo-macros/. The other
    printers' builds need none of this and are left alone.

    - box_extras requires buffer_pin, and registers the buffer switch with
      Klipper's buttons. It gets box_autofeed's limit_pin, the same switch,
      and its button isn't registered: a pin can be set up only once, and
      box_autofeed reads it, as on the other printers.
    - box_stepper has no get_stepper_enable_pin, without which box_autofeed
      sets up no feed device for its Box (harness, 2026-12-23, the Q2
      01.01.03.04's builds)."""
    if not config.has_section("box_extras") \
            or not config.has_section("box_autofeed"):
        return
    from . import box_extras, box_stepper
    fileconfig = config.getsection("box_extras").fileconfig
    if hasattr(box_extras.BoxExtras, "buffer_button_callback"):
        # Someone may have added the pin by hand.
        if not fileconfig.has_option("box_extras", "buffer_pin"):
            fileconfig.set("box_extras", "buffer_pin",
                           fileconfig.get("box_autofeed", "limit_pin"))
        buttons = config.get_printer().load_object(config, "buttons")
        register_buttons = buttons.register_buttons

        def register(pins, callback):
            if getattr(callback, "__name__", "") != "buffer_button_callback":
                register_buttons(pins, callback)
        buttons.register_buttons = register
    stepper_class = box_stepper.BoxExtruderStepper
    if not hasattr(stepper_class, "get_stepper_enable_pin"):
        def get_stepper_enable_pin(stepper):
            slot = int(stepper.stepper_name[len("slot"):])
            return fileconfig.get("box_config box%d" % (slot // 4,),
                                  "enable_pin_%d" % (slot % 4,))
        stepper_class.get_stepper_enable_pin = get_stepper_enable_pin


# ---------------------------------------------------------------- hardware
class BoxHardware:
    """QIDI's Box objects as hardware: each slot's box_stepper, with its
    Klipper MCU_stepper, extruder_stepper, and endstops."""

    def __init__(self, printer):
        self.printer = printer
        self.slots = {}

    def find(self):
        slots = {}
        for name, obj in self.printer.lookup_objects("box_stepper"):
            slot = name.split()[-1]
            stepper = getattr(obj, "stepper", None)
            if slot.startswith("slot") and slot[4:].isdigit() \
                    and hasattr(stepper, "set_stepper_kinematics"):
                slots[int(slot[4:])] = obj
        self.slots = slots
        return slots

    def box_stepper(self, slot):
        obj = self.slots.get(slot)
        if obj is None:
            raise self.printer.command_error(
                "No QIDI Box slot %s" % (slot_label(slot),))
        return obj

    def stepper(self, slot):
        return self.box_stepper(slot).stepper

    def endstops(self, slot, sensor):
        """Klipper's [(MCU_endstop, name)] for SENSOR of SLOT, which stops
        that slot's motor."""
        box_endstop = getattr(self.box_stepper(slot),
                              SENSOR_ENDSTOPS[sensor], None)
        get = getattr(box_endstop, "get_endstops", None)
        endstops = list(get()) if callable(get) else []
        stepper = self.stepper(slot)
        if not endstops or not all(
                stepper in mcu_endstop.get_steppers()
                for mcu_endstop, _name in endstops):
            raise self.printer.command_error(
                "QIDI Box slot %s has no %s sensor that stops its motor"
                % (slot_label(slot), sensor))
        return endstops

    @contextlib.contextmanager
    def relayed(self, slot, sensor):
        """Copy SENSOR's reading to the pin its homes stop on, meanwhile."""
        if sensor not in SENSOR_RELAYS:
            yield
            return
        timer = getattr(self.printer.lookup_object("box_extras", None),
                        SENSOR_RELAYS[sensor], None)
        if timer is None:
            raise self.printer.command_error(
                "QIDI Box slot %s can't stop at the %s sensor: QIDI's Box "
                "code has no %s" % (slot_label(slot), sensor,
                                    SENSOR_RELAYS[sensor]))
        reactor = self.printer.get_reactor()
        reactor.update_timer(timer, reactor.NOW)
        try:
            reactor.pause(reactor.monotonic() + RELAY_LEAD)
            yield
        finally:
            reactor.update_timer(timer, reactor.NEVER)

    def feed_slot(self, slot):
        """Whether QIDI's Box auto-feed is set up on SLOT."""
        autofeed = self.printer.lookup_object("box_autofeed", None)
        name = "slot%d" % (slot,)
        return name in (getattr(autofeed, "bind_stepper", None),
                        getattr(autofeed, "active_slot", None))


# ------------------------------------------------------------------- queue
class SlotQueue:
    """Valve Oil's one Box slot-move queue. A move holds its slot's turn
    while it drives the slot, and no two moves hold one slot. A move that
    waits for its turn (take) runs alone, once every other move has let go,
    in the order the waiting moves asked. A timed move that can't wait asks
    with try_take(), after any move that waits. Timed moves that ask
    TOGETHER, as grabs between prints do, may hold their turns at once."""

    def __init__(self, printer):
        self.printer = printer
        self.reactor = printer.get_reactor()
        # Slot -> whether its move may run alongside other TOGETHER moves.
        self.holders = {}
        self.waiting = []
        printer.register_event_handler("klippy:shutdown", self._drop_waiting)

    def busy(self):
        return bool(self.holders) or bool(self.waiting)

    def slots(self):
        """The slots whose moves hold a turn now."""
        return sorted(self.holders)

    def try_take(self, slot, together=False):
        """Take SLOT's turn now if no move waits and none would share the
        Box with it, except other TOGETHER moves when TOGETHER; True if
        taken."""
        if self.waiting or slot in self.holders:
            return False
        if self.holders and not (together and all(self.holders.values())):
            return False
        self.holders[slot] = together
        return True

    def take(self, slot):
        """Wait until no other move holds a turn, then take SLOT's."""
        if not self.busy():
            self.holders[slot] = False
            return
        completion = self.reactor.completion()
        self.waiting.append((slot, completion))
        if not completion.wait():
            raise self.printer.command_error(
                "Box slot %s not moved because Klipper shut down"
                % (slot_label(slot),))

    def release(self, slot):
        self.holders.pop(slot, None)
        if not self.holders and self.waiting:
            # The turn passes straight to the next move waiting.
            slot, completion = self.waiting.pop(0)
            self.holders[slot] = False
            completion.complete(True)

    @contextlib.contextmanager
    def turn(self, slot):
        self.take(slot)
        try:
            yield
        finally:
            self.release(slot)

    def _drop_waiting(self):
        waiting, self.waiting = self.waiting, []
        for _slot, completion in waiting:
            completion.complete(False)


# ------------------------------------------------------------------ motion
class HomeResult:
    """A home's outcome: whether the sensor changed, and how far the slot
    moved, in mm, positive toward the toolhead."""

    def __init__(self, triggered, moved):
        self.triggered = triggered
        self.moved = moved

    def __repr__(self):
        return "HomeResult(triggered=%r, moved=%.2f)" % (self.triggered,
                                                         self.moved)


class PullResult:
    """A pull with the extruder's outcome, in mm: whether the filament
    cleared, how far the extruder pulled and where in that it cleared, and how
    far the slot moved, positive toward the toolhead."""

    def __init__(self, cleared, pulled, cleared_at, slot_moved):
        self.cleared = cleared
        self.pulled = pulled
        self.cleared_at = cleared_at
        self.slot_moved = slot_moved


class SlotRail:
    """One slot motor borrowed from QIDI's Box code onto Valve Oil's trapq:
    fixed moves, homes, and a pull with the extruder's motor. It is also the
    toolhead Klipper's HomingMove drives for a home, as Klipper's
    manual_stepper is."""

    def __init__(self, motion, slot):
        self.motion = motion
        self.printer = motion.printer
        self.slot = slot
        self.stepper = motion.hardware.stepper(slot)
        self.toolhead = self.printer.lookup_object("toolhead")
        self.pos = 0.
        self.next_time = 0.
        self.accel = 0.
        self.held = None

    # ------------------------------------------------- borrowing the motor
    def take(self):
        toolhead, stepper, motion = self.toolhead, self.stepper, self.motion
        toolhead.flush_step_generation()
        enable = self.printer.lookup_object("stepper_enable").lookup_enable(
            stepper.get_name())
        sensor = getattr(self.printer.lookup_object(TOOLHEAD_SENSOR, None),
                         "runout_helper", None)
        held = {"enable": enable, "was_enabled": enable.is_motor_enabled(),
                "sensor": sensor,
                "sensor_enabled": getattr(sensor, "sensor_enabled", None)}
        held["old_tq"] = stepper.set_trapq(None)
        held["old_sk"] = stepper.set_stepper_kinematics(motion.sk)
        stepper.set_trapq(motion.trapq)
        stepper.set_position([0., 0., 0.])
        self.held = held
        # A slot move counts as printing to Klipper's idle timeout, so
        # filament leaving the toolhead sensor would otherwise run a runout
        # pause.
        if sensor is not None:
            sensor.sensor_enabled = False
        self._switch_on(enable)

    def _switch_on(self, enable):
        self.toolhead.dwell(ENABLE_LEAD)
        start = self.toolhead.get_last_move_time()
        enable.motor_enable(start)
        self.next_time = start + ENABLE_SETTLE

    def switch_off(self):
        """Have the motor switched off when it's handed back, even if it was
        on before."""
        self.held["was_enabled"] = False

    def owns(self):
        return self.stepper.get_stepper_kinematics() == self.motion.sk \
            and self.stepper.get_trapq() == self.motion.trapq

    def release(self, keep_on=False):
        """Hand the motor back to QIDI's Box code, switched off again if it
        was off and not KEEP_ON. False if QIDI's code took it first, which
        leaves it with QIDI's code."""
        held, self.held = self.held, None
        if held is None:
            return True
        stepper = self.stepper
        try:
            self.toolhead.flush_step_generation()
            owned = self.owns()
            if owned:
                stepper.set_trapq(None)
                stepper.set_stepper_kinematics(held["old_sk"])
                stepper.set_trapq(held["old_tq"])
                if not held["was_enabled"] and not keep_on:
                    held["enable"].motor_disable(
                        self.toolhead.get_last_move_time())
            self.motion.motion_queuing.wipe_trapq(self.motion.trapq)
        finally:
            if held["sensor"] is not None:
                held["sensor"].sensor_enabled = held["sensor_enabled"]
        return owned

    # ------------------------------------------------------------- moves
    def _check_owned(self):
        if not self.owns():
            raise self.printer.command_error(
                "QIDI's Box code took slot %s's motor during the move. Run "
                "FIRMWARE_RESTART before using the Box."
                % (slot_label(self.slot),))

    def _sync_print_time(self):
        print_time = self.toolhead.get_last_move_time()
        if self.next_time > print_time:
            self.toolhead.dwell(self.next_time - print_time)
        else:
            self.next_time = print_time

    def _append(self, start, newpos, speed, accel):
        distance = newpos - self.pos
        axis_r, accel_t, cruise_t, cruise_v = force_move.calc_move_time(
            distance, speed, accel)
        self.motion.trapq_append(self.motion.trapq, start, accel_t, cruise_t,
                                 accel_t, self.pos, 0., 0., axis_r, 0., 0.,
                                 0., cruise_v, accel)
        self.pos = newpos
        return start + accel_t + cruise_t + accel_t

    def move(self, distance, speed, accel):
        """Move DISTANCE mm, positive toward the toolhead, and wait for it.
        Returns how far it moved."""
        self._check_owned()
        if abs(distance) < 0.001:
            return 0.
        began = self.motion.reactor.monotonic()
        self._sync_print_time()
        start = self.pos
        self.next_time = self._append(self.next_time, start + distance,
                                      speed, accel)
        self.motion.motion_queuing.note_mcu_movequeue_activity(
            self.next_time)
        self._sync_print_time()
        self.toolhead.wait_moves()
        self._check_owned()
        self._record("slot", began, self.pos - start, distance, speed)
        return self.pos - start

    def _record(self, by, began, moved, asked, speed, sensor=None, hit=None):
        recorder = self.motion.recorder
        if recorder is not None:
            recorder.moved(by, began, moved, self.slot, asked, speed, sensor,
                           hit)

    def home(self, sensor, distance, speed, accel):
        """Home on SENSOR (HUB, TOOLHEAD, or INLET) within DISTANCE mm:
        forward until it detects filament, or back (DISTANCE negative) until
        it clears. Returns a HomeResult. Klipper's homing raises on a
        communication timeout or a shutdown."""
        self._check_owned()
        began = self.motion.reactor.monotonic()
        endstops = self.motion.hardware.endstops(self.slot, sensor)
        start = self.pos
        self.accel = accel
        hmove = homing.HomingMove(self.printer, endstops, self)
        triggered = True
        try:
            # As a probe, so the slot's position afterwards is where its motor
            # stopped, counted in steps from where it started.
            with self.motion.hardware.relayed(self.slot, sensor):
                hmove.homing_move(
                    [start + distance, 0., 0., 0.], speed, probe_pos=True,
                    triggered=UNTIL_CLEAR if distance < 0
                    else TOWARD_FILAMENT)
        except self.printer.command_error as e:
            if not str(e).startswith(MISSED):
                raise
            triggered = False
        self.toolhead.wait_moves()
        self._check_owned()
        result = HomeResult(triggered, self.pos - start)
        self._record("slot", began, result.moved, distance, speed, sensor,
                     triggered)
        logging.info("vo_box_motion: %s home %s %s %.0f mm at %s mm/s: %s",
                     slot_label(self.slot), sensor,
                     "back until clear" if distance < 0 else "forward",
                     abs(distance), speed, result)
        return result

    @contextlib.contextmanager
    def _borrow_extruder(self):
        """The extruder's own motor on the rail's trapq, meanwhile: yields its
        stepper. Klipper has it back afterwards at the position its G-code
        left it, as ExtruderStepper.sync_to_extruder does."""
        motion = self.motion
        extruder = self.printer.lookup_object("extruder")
        stepper = extruder.extruder_stepper.stepper
        enable = self.printer.lookup_object("stepper_enable").lookup_enable(
            stepper.get_name())
        if not enable.is_motor_enabled():
            self._switch_on(enable)
        self.toolhead.flush_step_generation()
        old_tq = stepper.get_trapq()
        old_sk = stepper.get_stepper_kinematics()
        try:
            stepper.set_trapq(None)
            stepper.set_stepper_kinematics(motion.extruder_sk)
            stepper.set_position([self.pos, 0., 0.])
            stepper.set_trapq(motion.trapq)
            yield stepper
        finally:
            stepper.set_trapq(None)
            stepper.set_stepper_kinematics(old_sk)
            stepper.set_position([extruder.last_position, 0., 0.])
            stepper.set_trapq(old_tq)

    @contextlib.contextmanager
    def _until(self, done):
        """Polls DONE() in the block: yields the completion for a drip_move,
        which ends once DONE() is true."""
        reactor = self.printer.get_reactor()
        ended = reactor.completion()

        def poll(eventtime):
            if done():
                ended.complete(eventtime)
                return reactor.NEVER
            return eventtime + PULL_POLL

        timer = reactor.register_timer(poll, reactor.NOW)
        try:
            yield ended
        finally:
            reactor.unregister_timer(timer)
            self.motion.motion_queuing.wipe_trapq(self.motion.trapq)

    def back(self, distance, speed, accel, done, sensor):
        """Pull back up to DISTANCE mm in one move, until DONE() says SENSOR
        reads what the caller waits for or the pull has to stop. Returns how
        far it moved back."""
        self._check_owned()
        began = self.motion.reactor.monotonic()
        start = self.stepper.get_mcu_position()
        self.accel = accel
        with self._until(done) as ended:
            self.drip_move([self.pos - distance], speed, ended)
        self.toolhead.flush_step_generation()
        # The steps already sent still run.
        self.toolhead.wait_moves()
        if self.printer.is_shutdown():
            raise self.printer.command_error("Klipper shut down")
        moved = (self.stepper.get_mcu_position() - start) \
            * self.stepper.get_step_dist()
        self.pos = self.stepper.get_commanded_position()
        self._check_owned()
        self._record("slot", began, moved, -distance, speed, sensor, done())
        return -moved

    def pull(self, distance, speed, accel, clear):
        """Pull back up to DISTANCE mm with the slot's and the extruder's
        motors together, until CLEAR() says the filament is out. Returns a
        PullResult, with the steps already sent when it cleared still running;
        a move after it waits for them."""
        self._check_owned()
        reactor = self.printer.get_reactor()
        began = reactor.monotonic()
        with self._borrow_extruder() as extruder:
            mcu = extruder.get_mcu()
            motors = (extruder, self.stepper)
            starts = [stepper.get_mcu_position() for stepper in motors]
            self.accel = accel
            with self._until(clear) as cleared:
                end = self.drip_move([self.pos - distance], speed, cleared)
                if not cleared.test():
                    # The last steps still run, and the sensor may clear then.
                    now = reactor.monotonic()
                    cleared.wait(now + PULL_SETTLE + max(
                        0., end - mcu.estimated_print_time(now)))
            self.toolhead.flush_step_generation()
            if self.printer.is_shutdown():
                raise self.printer.command_error("Klipper shut down")
            moved = [(stepper.get_mcu_position() - start)
                     * stepper.get_step_dist()
                     for stepper, start in zip(motors, starts)]
            cleared_at = None
            if cleared.test():
                position = extruder.get_past_mcu_position(
                    mcu.estimated_print_time(cleared.wait()))
                cleared_at = (starts[0] - position) * extruder.get_step_dist()
        # The next move starts from the last step sent.
        self.pos = self.stepper.get_commanded_position()
        self._check_owned()
        result = PullResult(cleared.test(), -moved[0], cleared_at, moved[1])
        self._record("both", began, -result.pulled, -distance, speed,
                     TOOLHEAD, result.cleared)
        logging.info("vo_box_motion: %s pulled back with the extruder %.1f of "
                     "%.0f mm at %s mm/s: %s", slot_label(self.slot),
                     result.pulled, distance, speed,
                     "still detected" if cleared_at is None
                     else "clear after %.1f mm" % (cleared_at,))
        return result

    # ------------------------------------- the toolhead HomingMove drives
    def flush_step_generation(self):
        self.toolhead.flush_step_generation()

    def get_position(self):
        return [self.pos, 0., 0., 0.]

    def set_position(self, newpos, homing_axes=""):
        self.toolhead.flush_step_generation()
        self.pos = newpos[0]
        self.stepper.set_position([self.pos, 0., 0.])

    def get_last_move_time(self):
        self._sync_print_time()
        return self.next_time

    def dwell(self, delay):
        self.next_time += max(0., delay)

    def drip_move(self, newpos, speed, drip_completion):
        self._sync_print_time()
        start = self.next_time
        end = self._append(start, newpos[0], speed, self.accel)
        self.motion.motion_queuing.drip_update_time(start, end,
                                                    drip_completion)
        # Whatever the trigger left of the move is dropped. Klipper's step
        # generation has stopped where the drip did, so the next move starts
        # after that, not after the whole move.
        self.motion.motion_queuing.wipe_trapq(self.motion.trapq)
        return end

    def get_kinematics(self):
        return self

    def get_steppers(self):
        return [self.stepper]

    def calc_position(self, stepper_positions):
        return [stepper_positions[self.stepper.get_name()], 0., 0.]


class SlotMotion:
    """The Box motion primitives: borrowed slot moves and homes, one at a
    time through the slot-move queue, the step-clock reset, and gearing a
    slot to the extruder."""

    def __init__(self, printer, motion_queuing):
        self.printer = printer
        self.reactor = printer.get_reactor()
        self.motion_queuing = motion_queuing
        self.hardware = BoxHardware(printer)
        self.queue = SlotQueue(printer)
        ffi_main, ffi_lib = chelper.get_ffi()
        self.trapq = motion_queuing.allocate_trapq()
        self.trapq_append = motion_queuing.lookup_trapq_append()
        self.sk = ffi_main.gc(ffi_lib.cartesian_stepper_alloc(b"x"),
                              ffi_lib.free)
        # The extruder's motor in a pull; one kinematics steps one motor.
        self.extruder_sk = ffi_main.gc(ffi_lib.cartesian_stepper_alloc(b"x"),
                                       ffi_lib.free)
        # vo_box_motion's BoxFeed (vo_box_motion_feed), which owns stopping
        # the Box's feed; set by BoxMotion.
        self.feed = None
        # vo_box_motion's Recorder (vo_box_flow_record), set by BoxMotion.
        self.recorder = None

    @contextlib.contextmanager
    def borrow(self, slot, keep_on=False):
        """Take SLOT's motor for a run of moves, waiting for the queue:
        yields its SlotRail. A feed set up on the slot is stopped and its
        step clock reset first. The motor goes back to QIDI's Box code
        afterwards, switched off again if it was off and not KEEP_ON."""
        self.hardware.box_stepper(slot)
        with self.queue.turn(slot):
            if self.geared(slot):
                raise self.printer.command_error(
                    "Box slot %s not moved because it is geared to the "
                    "extruder"
                    % (slot_label(slot),))
            if self.feed is not None and self.feed.fed(slot):
                self.reset_step_clock(slot)
            elif self.feed is not None and self.feed.on_box(slot):
                # The Box's slots share one saved step clock.
                self.feed.stop(slot)
            rail = SlotRail(self, slot)
            rail.take()
            try:
                yield rail
            except Exception:
                if not rail.release(keep_on):
                    logging.warning("vo_box_motion: QIDI's Box code took %s's"
                                    " motor during the move",
                                    slot_label(slot))
                raise
            if not rail.release(keep_on):
                raise self.printer.command_error(
                    "QIDI's Box code took slot %s's motor during the move. "
                    "Run FIRMWARE_RESTART before using the Box."
                    % (slot_label(slot),))

    def move(self, slot, distance, speed, accel, keep_on=False):
        """One fixed move of SLOT; returns how far it moved, in mm."""
        with self.borrow(slot, keep_on) as rail:
            return rail.move(distance, speed, accel)

    def home(self, slot, sensor, distance, speed, accel, keep_on=False):
        """One home of SLOT on SENSOR within DISTANCE mm (see SlotRail.home);
        returns a HomeResult."""
        with self.borrow(slot, keep_on) as rail:
            return rail.home(sensor, distance, speed, accel)

    def moving(self):
        """The slots Valve Oil's moves drive now."""
        return self.queue.slots()

    def reset_step_clock(self, slot):
        """Once Klipper's moves are done and the feed on the slot's Box is
        stopped, reset the slot's step clock as a homing move's end does, so
        the slot's next steps run when Klipper scheduled them."""
        stepper = self.hardware.stepper(slot)
        toolhead = self.printer.lookup_object("toolhead")
        toolhead.wait_moves()
        if self.feed is not None:
            self.feed.stop(slot)
        toolhead.flush_step_generation()
        stepper.note_homing_end()
        logging.info("vo_box_motion: %s step clock reset", slot_label(slot))

    def geared(self, slot):
        """Whether SLOT's motor follows the extruder."""
        extruder = self.printer.lookup_object("extruder", None)
        trapq = getattr(extruder, "get_trapq", lambda: None)()
        return trapq is not None \
            and self.hardware.stepper(slot).get_trapq() == trapq

    def gear(self, slot):
        """Tie SLOT's motor to the extruder from Klipper's step clock, once
        no Valve Oil move drives a slot."""
        with self.queue.turn(slot):
            self.reset_step_clock(slot)
            self.hardware.box_stepper(slot).extruder_stepper \
                .sync_to_extruder("extruder")
        logging.info("vo_box_motion: %s geared to the extruder",
                     slot_label(slot))

    def ungear(self, slot):
        """Untie SLOT's motor from the extruder."""
        self.hardware.box_stepper(slot).extruder_stepper.sync_to_extruder("")
        logging.info("vo_box_motion: %s ungeared from the extruder",
                     slot_label(slot))

    def switch_off(self, slot):
        """Switch off SLOT's motor, which the extruder's moves switched on
        while it was geared. A Valve Oil move leaves it as it found it."""
        enable = self.printer.lookup_object("stepper_enable").lookup_enable(
            self.hardware.stepper(slot).get_name())
        if enable.is_motor_enabled():
            enable.motor_disable(self.printer.lookup_object(
                "toolhead").get_last_move_time())


class SlotMover:
    """A timed slot move, on Valve Oil's own motion queue run from a timer,
    that borrows one Box slot motor at a time without holding back the
    print. Moves start after every step Klipper has already generated, so
    nothing the print does is reordered or waits for them, and the motor
    goes back once they have run. It holds the slot's turn in the
    slot-move queue from take() until release() hands the motor back.
    Klipper's flush of step generation (a tool change's extruder sync, a new
    pressure advance smooth time, homing) waits until near the end of the
    last move queued, so callers keep little queued."""

    def __init__(self, motion):
        self.motion = motion
        self.printer = motion.printer
        self.motion_queuing = motion.motion_queuing
        ffi_main, ffi_lib = chelper.get_ffi()
        self.trapq = self.motion_queuing.allocate_trapq()
        self.trapq_append = self.motion_queuing.lookup_trapq_append()
        self.sk = ffi_main.gc(ffi_lib.cartesian_stepper_alloc(b"x"),
                              ffi_lib.free)
        self.held = None

    def earliest_start(self, obj, eventtime):
        """The soonest a move of OBJ's motor may start."""
        toolhead = self.printer.lookup_object("toolhead")
        est = obj.stepper.get_mcu().estimated_print_time(eventtime)
        vendor_time = getattr(obj, "next_cmd_time", 0.)
        if not isinstance(vendor_time, (int, float)):
            vendor_time = 0.
        # No step of any motor has been generated past these times, so a move
        # that starts after them can't land among steps already sent.
        start = max(toolhead.print_time, toolhead.min_restart_time,
                    toolhead.last_flush_time + STEPCOMPRESS_FLUSH_TIME,
                    vendor_time) + TIMED_MARGIN
        start = max(start, est + TIMED_LEAD)
        return max(start, self.motion_queuing.calc_step_gen_restart(est))

    def take(self, slot, obj, start, together=False):
        """Take SLOT's turn and borrow OBJ's motor, switched on at START.
        Returns when its first move may start, or None, moving nothing,
        when the slot-move queue has no turn for it now."""
        if not self.motion.queue.try_take(slot, together):
            return None
        stepper = obj.stepper
        enable = self.printer.lookup_object("stepper_enable").lookup_enable(
            stepper.get_name())
        was_enabled = enable.is_motor_enabled()
        old_tq = stepper.set_trapq(None)
        old_sk = stepper.set_stepper_kinematics(self.sk)
        stepper.set_trapq(self.trapq)
        stepper.set_position([0., 0., 0.])
        enable.motor_enable(start)
        start += ENABLE_SETTLE
        self.held = {"slot": slot, "obj": obj, "stepper": stepper,
                     "old_tq": old_tq, "old_sk": old_sk, "end": start,
                     "pos": 0., "enable": enable,
                     "was_enabled": was_enabled}
        return start

    def queue_move(self, start, distance, speed, accel):
        """Queue a move of DISTANCE mm at START; return when it ends."""
        held = self.held
        axis_r, accel_t, cruise_t, cruise_v = force_move.calc_move_time(
            distance, speed, accel)
        self.trapq_append(self.trapq, start, accel_t, cruise_t, accel_t,
                          held["pos"], 0., 0., axis_r, 0., 0., 0., cruise_v,
                          accel)
        end = start + accel_t + cruise_t + accel_t
        held["pos"] += distance
        held["end"] = end
        # Keeps Klipper generating steps through the end of the move when
        # nothing else moves.
        self.motion_queuing.note_mcu_movequeue_activity(end)
        return end

    def queue_leg(self, start, distance, from_speed, to_speed):
        """Queue DISTANCE mm at START that goes evenly from FROM_SPEED to
        TO_SPEED; return when it ends. Legs that each start where the last
        ends run as one move, and the last must end at 0."""
        held = self.held
        length, axis_r = abs(distance), 1. if distance >= 0. else -1.
        seconds = 2. * length / (from_speed + to_speed)
        accel = abs(to_speed - from_speed) / seconds
        accel_t = seconds if to_speed > from_speed else 0.
        decel_t = seconds if to_speed < from_speed else 0.
        cruise_t = 0. if accel else seconds
        self.trapq_append(self.trapq, start, accel_t, cruise_t, decel_t,
                          held["pos"], 0., 0., axis_r, 0., 0., from_speed,
                          max(from_speed, to_speed), accel)
        held["pos"] += distance
        held["end"] = start + seconds
        self.motion_queuing.note_mcu_movequeue_activity(held["end"])
        return held["end"]

    def continues(self, eventtime):
        """Whether a leg may still start where the last one ends: Klipper
        hasn't generated steps past it."""
        est = self.held["stepper"].get_mcu().estimated_print_time(eventtime)
        return self.held["end"] >= \
            self.motion_queuing.calc_step_gen_restart(est)

    def owns(self):
        held = self.held
        return held is not None \
            and held["stepper"].get_trapq() == self.trapq \
            and held["stepper"].get_stepper_kinematics() == self.sk

    def release(self, eventtime, switch_off=False):
        """Hand the motor back once its moves have run, switching it off if
        it was off before or SWITCH_OFF, and give up the slot's turn; True
        once it's handed back."""
        held = self.held
        stepper = held["stepper"]
        est = stepper.get_mcu().estimated_print_time(eventtime)
        if est < held["end"] + RELEASE_MARGIN:
            return False
        owns_tq = stepper.get_trapq() == self.trapq
        owns_sk = stepper.get_stepper_kinematics() == self.sk
        if owns_sk and not owns_tq:
            # QIDI's Box code took the motor on its own queue, which it drives
            # through whatever kinematics the motor has. Give its own back once
            # its moves have run.
            vendor_time = getattr(held["obj"], "next_cmd_time", 0.)
            if isinstance(vendor_time, (int, float)) \
                    and est < vendor_time + RELEASE_MARGIN:
                return False
            logging.info("vo_box: QIDI's Box code moved %s while Valve Oil "
                         "had its motor", slot_label(held["slot"]))
        if owns_tq:
            stepper.set_trapq(None)
        if owns_sk:
            stepper.set_stepper_kinematics(held["old_sk"])
        if owns_tq:
            stepper.set_trapq(held["old_tq"])
            if switch_off or not held["was_enabled"]:
                held["enable"].motor_disable(est + RELEASE_MARGIN)
        self.motion_queuing.wipe_trapq(self.trapq)
        self.held = None
        self.motion.queue.release(held["slot"])
        return True


def toolhead_timing(toolhead):
    """Whether the toolhead has the timing a SlotMover places moves after."""
    return all(hasattr(toolhead, attr) for attr in (
        "print_time", "last_flush_time", "min_restart_time"))


# ------------------------------------------------------------------- flows
# Design D4. A Box flow is a list of QIDI's step names, each run by a Valve
# Oil method, with QIDI's flow ids: TaskQueueManager.FLOW_MAP on 01.01.07.01
# (installer/tests/klipper/test_box_motion_engine.py checks them against
# each printer's QIDI module). Every printer runs these same flows, the
# Smart 5 included, whose QIDI flows lack EXT_BITE.
FLOW_MAP = {
    0: (),
    1: ("BOX_HEAT", "BOX_LOAD", "BOX_WIPE"),
    2: ("BOX_HEAT", "BOX_CUT", "BOX_UNLOAD", "BOX_LOAD", "BOX_WIPE"),
    3: ("BOX_HEAT", "BOX_CUT", "BOX_UNLOAD"),
    4: ("BOX_EJECT",),
    5: ("BOX_HEAT", "BOX_CUT", "BOX_UNLOAD", "BOX_EJECT"),
    6: ("EXT_HEAT", "EXT_BITE", "EXT_LOAD", "EXT_WIPE"),
    7: ("EXT_HEAT", "EXT_CUT", "EXT_UNLOAD"),
    8: ("EXT_HEAT", "EXT_CUT", "EXT_UNLOAD", "BOX_HEAT", "BOX_LOAD",
        "BOX_WIPE"),
    9: ("BOX_HEAT", "BOX_CUT", "BOX_UNLOAD", "EXT_HEAT", "EXT_BITE",
        "EXT_LOAD", "EXT_WIPE"),
    10: ("BOX_HEAT", "BOX_UNLOAD", "BOX_LOAD", "BOX_WIPE"),
    11: ("BOX_HEAT", "BOX_UNLOAD", "BOX_EJECT"),
    12: ("BOX_HEAT", "BOX_UNLOAD", "EXT_HEAT", "EXT_BITE", "EXT_LOAD",
         "EXT_WIPE"),
    13: ("BOX_CUT", "BOX_UNLOAD", "BOX_LOAD"),
    # Valve Oil's own, with the rest of a slot that ran out at the toolhead.
    14: ("BOX_HEAT", "BOX_PURGE"),
    15: ("BOX_HEAT", "BOX_PURGE", "BOX_LOAD", "BOX_WIPE"),
    16: ("BOX_HEAT", "BOX_PURGE", "EXT_HEAT", "EXT_BITE", "EXT_LOAD",
         "EXT_WIPE"),
}
STEPS = ("BOX_HEAT", "BOX_CUT", "BOX_UNLOAD", "BOX_LOAD", "BOX_WIPE",
         "BOX_EJECT", "BOX_PURGE", "EXT_HEAT", "EXT_CUT", "EXT_UNLOAD",
         "EXT_BITE", "EXT_LOAD", "EXT_WIPE")
# QIDI's slot16, the external spool, as a slot number.
EXTERNAL_SLOT = 16
# The saved variable naming whose filament is at the hub (vo_box_loaded_slot).
HUB_RECORD = "vo_box_hub_slot"
# Why no Box slot loads with the external spool's filament in the hub.
EXTERNAL_AT_HUB = ("the external spool's filament is in the Box hub. Unload "
                   "it and pull it out of the hub")
LOAD, UNLOAD, EJECT = "LOAD", "UNLOAD", "EJECT"
# Flow 0 runs no step. QIDI's flow -1 is filament at the toolhead with the hub
# clear and a Box slot loaded, where Valve Oil pulls back first.
NO_STEPS, STRANDED = 0, -1
# A print's tool change.
TOOL_CHANGE_FLOW = 13
# Purging the rest of a slot that ran out, alone, before a Box slot's load, and
# before the external spool's.
PURGE_FLOW, PURGE_LOAD_FLOW, PURGE_EXTERNAL_FLOW = 14, 15, 16
PRINTING = ("printing", "paused")
# How long a failed load or unload may leave the nozzle hot with no print, and
# how soon to look again when a command runs at the end of that, s.
HEAT_LEFT, HEAT_LEFT_AGAIN = 300., 10.


def flow_for(action, slot, toolhead, hub, loaded):
    """QIDI's flow for ACTION (LOAD, UNLOAD, or EJECT) of SLOT, EXTERNAL_SLOT
    being the external spool: from whether the toolhead and hub sensors
    detect filament, and LOADED, the slot last_load_slot names, EXTERNAL_SLOT
    for slot16 or none. QIDI's BoxAdapterV1.flow_decision_func (harness,
    2026-10-28 to 2026-12-11)."""
    external = loaded == EXTERNAL_SLOT
    if action == UNLOAD:
        if not toolhead:
            return NO_STEPS
        if external:
            return 7
        return 3 if hub else STRANDED
    if action == EJECT:
        if not hub:
            return 4
        if external:
            return NO_STEPS
        if loaded == slot:
            return 5 if toolhead else 11
        return 4 if toolhead else 11
    if action != LOAD:
        raise ValueError("unknown Box flow action %r" % (action,))
    if slot == EXTERNAL_SLOT:
        if not toolhead or external:
            return 6
        return 9 if hub else STRANDED
    if not toolhead:
        return 10 if hub else 1
    if external:
        return 8
    return 2 if hub else STRANDED


class Flow:
    """One Box flow: QIDI's flow id, its steps, the slot it acts on (0-15,
    or EXTERNAL_SLOT), and the slot its BOX_UNLOAD pulls back. COLD runs it
    without heating, at TEMPERATURE otherwise; METHODS replaces the engine's
    method for a step in this flow only; ON_COMPLETE(flow) runs after its
    last step. SCOPE(flow), a context manager, holds each run of its steps,
    the first and each retry, with ON_COMPLETE. Its steps keep what they
    share in DATA."""

    def __init__(self, flow_id, slot, unloading_slot=None, cold=False,
                 temperature=None, methods=None, on_complete=None,
                 scope=None):
        self.flow_id = flow_id
        self.queue = list(FLOW_MAP[flow_id])
        self.index = 0
        self.slot = slot
        self.unloading_slot = unloading_slot
        self.cold = cold
        self.temperature = temperature
        self.methods = dict(methods or {})
        self.on_complete = on_complete
        self.scope = scope
        self.current_step = None
        self.paused = False
        # Paused until the external spool's filament comes, not on a failure.
        self.waiting = False
        self.wipe_started = False
        self.data = {}

    def method(self, engine, step):
        return self.methods.get(step) or engine.methods.get(step)


STOP_ENDPOINT = "multi_color_controller/flow_stop"
# The slot whose load started and hasn't finished, saved, or None.
UNFINISHED_LOAD = "vo_box_unfinished_load"
STILL_LOADING = ("The external spool is still loading. Push its filament into "
                 "the toolhead and let the load finish, or stop the load with "
                 "FLOW_STOP or Stop on the QIDI Box card.")


class FlowEngine:
    """Design D4: runs Box flows step by step and publishes them as
    vo_box_motion's task. A step is a method taking the Flow, returning True
    to go on. A step that returns False, or raises, pauses the flow on that
    step with the hotend target as it is; FLOW_RETRY runs the step again and
    FLOW_STOP ends the flow. With no print, heat the flow left on goes off
    after HEAT_LEFT. A flow runs inside the G-code command that
    started it, so its steps run G-code with run_script_from_command; a timer
    that needs one sends its command with gcode.run_script. Klipper shutting
    down or restarting drops the flow, so it never resumes after a restart,
    and the saved slot state is what its last finished step saved."""

    # For the parts, which import nothing from this module.
    EXTERNAL_SLOT, LOAD, UNLOAD, EJECT = EXTERNAL_SLOT, LOAD, UNLOAD, EJECT
    HUB_RECORD, EXTERNAL_AT_HUB = HUB_RECORD, EXTERNAL_AT_HUB
    PURGE_FLOW, PURGE_LOAD_FLOW, PURGE_EXTERNAL_FLOW = (
        PURGE_FLOW, PURGE_LOAD_FLOW, PURGE_EXTERNAL_FLOW)
    NO_STEPS, STRANDED, TOOL_CHANGE_FLOW = NO_STEPS, STRANDED, TOOL_CHANGE_FLOW
    slot_label = staticmethod(slot_label)
    slot_number = staticmethod(slot_number)

    def __init__(self, box):
        self.box = box
        self.printer = box.printer
        self.reactor = box.reactor
        self.gcode = box.gcode
        # Step name -> method, given by vo_box_motion's parts.
        self.methods = {}
        self.flow = None
        # The last error, kept until the next flow starts.
        self.error = None
        # {code, message} of why the Box paused the print, or keeps it
        # paused, with no paused flow to retry, until the print goes on or
        # ends or a flow starts.
        self.pause_error = None
        self.task = dict(IDLE_TASK)
        # Between TOOL_CHANGE_START and TOOL_CHANGE_END of a print.
        self.tool_change = False
        # How many times the nozzle's target was set, by anything, and what
        # that was when a flow last set it. Any set since makes the heat
        # someone else's.
        self.nozzle_sets, self.flow_sets = 0, None
        # vo-actor: HEAT_LEFT seconds after a failed load or unload; turns the
        # nozzle off if the heat is still the flow's, with no print, flow, or
        # command running.
        self.heat_timer = self.reactor.register_timer(self._check_heat_left)
        self.printer.register_event_handler("klippy:shutdown", self._shutdown)
        self.printer.register_event_handler(
            "print_stats:printer_stats_changed", self._clear_pause_error)
        box.takeover.command("FLOW_RETRY", self.cmd_FLOW_RETRY,
                             self.cmd_FLOW_RETRY_help)
        box.takeover.command("FLOW_STOP", self.cmd_FLOW_STOP,
                             self.cmd_FLOW_STOP_help)

    # ----------------------------------------------------- for the parts
    def step(self, name, method):
        """Run METHOD(flow) for step NAME."""
        if name not in STEPS:
            raise ValueError("unknown Box flow step %r" % (name,))
        self.methods[name] = method

    def run(self, flow_id, slot, unloading_slot=None, cold=False,
            temperature=None, methods=None, on_complete=None, scope=None,
            kind="load"):
        """Start flow FLOW_ID (see Flow) and run it, recorded as KIND
        (vo_box_flow_record); True once every step has
        run, False when it paused on a failed step or was stopped. A step that
        raises pauses the flow too, and the error goes on to the caller as a
        command error. A paused flow is replaced, as QIDI's is."""
        current = self.flow
        if current is not None and not current.paused:
            raise self.printer.command_error(
                "A Box flow is running at %s. Wait for it to finish."
                % (current.current_step,))
        flow = Flow(flow_id, slot, unloading_slot, cold, temperature,
                    methods, on_complete, scope)
        self.flow, self.error, self.pause_error = flow, None, None
        # UNLOADING_SLOT is the last slot loaded, which a flow without an
        # unload takes nothing out of.
        takes_out = "BOX_UNLOAD" in flow.queue or "EXT_UNLOAD" in flow.queue
        self.box.recorder.begin(kind, slot,
                                unloading_slot if takes_out else None)
        logging.info("vo_box_motion: flow %d for %s started%s: %s",
                     flow_id, self._slot_name(slot),
                     " cold" if cold else "", ", ".join(flow.queue) or
                     "no steps")
        return self._run(flow)

    def select_flow(self, action, slot):
        """QIDI's flow for ACTION (LOAD, UNLOAD, or EJECT) of SLOT from the
        sensors and last_load_slot now (flow_for). Where QIDI's is STRANDED,
        Valve Oil's stranded pull-back runs first, and the flow is chosen
        again after it; STRANDED again means the pull-back left it so."""
        flow_id = flow_for(action, slot, *self.sensors())
        if flow_id == STRANDED:
            self.box.loads.pull_back_stranded(action, slot)
            flow_id = flow_for(action, slot, *self.sensors())
        return flow_id

    def sensors(self):
        """(toolhead sensor detects filament, hub sensor detects a Box slot's
        filament, loaded_slot()). The external spool's can go through the hub
        too, and its flows are then the ones it has with the hub clear."""
        return (self.toolhead_filament(),
                self.hub_filament() and not self.external_at_hub(),
                self.loaded_slot())

    def toolhead_filament(self):
        sensor = self.printer.lookup_object(TOOLHEAD_SENSOR, None)
        return bool(getattr(getattr(sensor, "runout_helper", None),
                            "filament_present", False))

    def hub_filament(self):
        # box_extras' hub state, 0 with filament, which the hub's cut keeps.
        state = getattr(self.printer.lookup_object("box_extras", None),
                        "b_endstop_state", None)
        return state is not None and not state

    def external_at_hub(self):
        """Whether the filament at the hub is the external spool's, as its
        load recorded (vo_box_loaded_slot)."""
        return self.hub_filament() and slot_number(
            self.variables().get(HUB_RECORD)) == EXTERNAL_SLOT

    def fail(self, message, code=None):
        """Record why the running step failed, say it on the console, and
        return False for the step to return. CODE is QIDI's QDE_004_* code
        for the failure, when it has one."""
        self.error = {"code": code, "message": message}
        if self.flow is None:
            self.box.recorder.failed(self.error)
        # klippy.log gets QIDI's `Code:...; Message:...`, which Diagnostics
        # (installer/runtime/diagnostics.py) lists.
        line = "Code:%s; Message:%s" % (code, message) if code else message
        logging.info("vo_box_motion: %s", line)
        self.gcode.respond_raw("!! " + line)
        self._publish()
        return False

    def hold_print(self, error=None):
        """The print pauses, or stays paused, for ERROR, or else the last
        failure. With a flow paused on it, the flow's error says so."""
        if not self.printing() or self.flow is not None:
            return
        self.pause_error = self.error if error is None else {
            "code": None, "message": str(error)}
        self._publish()

    def _clear_pause_error(self, old, new):
        if new != "paused" and self.pause_error is not None:
            self.pause_error = None
            self._publish()

    def start_wipe(self):
        """The running flow's chute wipe has started: the purge is done."""
        flow = self.flow
        if flow is not None and not flow.wipe_started:
            flow.wipe_started = True
            self._publish()

    def set_tool_change(self, value):
        value = bool(value)
        if value != self.tool_change:
            self.tool_change = value
            logging.info("vo_box_motion: tool change %s",
                         "started" if value else "ended")

    def print_state(self):
        return print_state(self.printer)

    def printing(self):
        """Whether a print is running or paused."""
        return self.print_state() in PRINTING

    def print_paused(self):
        return paused(self.printer)

    def print_running(self):
        return self.print_state() == "printing" and not self.print_paused()

    def from_print_file(self):
        """Whether the print file sent the running command."""
        from_file = getattr(self.printer.lookup_object("virtual_sdcard", None),
                            "is_cmd_from_sd", None)
        return bool(callable(from_file) and from_file())

    def refuse_in_running_print(self, gcmd):
        """Fail GCMD, a load the print file didn't send, while a print
        runs."""
        if self.print_running() and not self.from_print_file():
            logging.info("vo_box_motion: %s refused: a print is running",
                         gcmd.get_command())
            raise gcmd.error("Filament can't be loaded while a print is "
                             "running. Pause the print first.")

    def refuse_while_loading(self, gcmd):
        """Fail GCMD, which would resume a paused print, while the external
        spool's load waits for filament."""
        flow = self.flow
        if self.print_paused() and flow is not None and flow.paused \
                and flow.waiting:
            logging.info("vo_box_motion: %s refused: the external spool is "
                         "still loading", gcmd.get_command())
            raise gcmd.error(STILL_LOADING)

    def run_gcode(self, script):
        """Run SCRIPT from inside the flow's command."""
        self.gcode.run_script_from_command(script)

    def wait(self, seconds):
        """Let SECONDS pass, with Klipper running everything else."""
        self.reactor.pause(self.reactor.monotonic() + seconds)
        if self.printer.is_shutdown():
            raise self.printer.command_error("Klipper shut down")

    def wait_moves(self):
        """Wait until every move queued so far has run."""
        self.printer.lookup_object("toolhead").wait_moves()

    def variables(self):
        return saved_variables(self.printer)

    def save(self, name, value):
        """Save NAME as Klipper's SAVE_VARIABLE does (design D9: slotN,
        last_load_slot, slot_sync, value_tN, extrude_state, and
        last_load_filament_id keep QIDI's meaning)."""
        if self.variables().get(name, MISSING) != value:
            self.box._save(name, value)

    def save_none_loaded(self):
        """Save that no Box slot is loaded, as QIDI's unload does. A
        slot_sync left on a slot shows it loaded and keeps filament put in it
        from being grabbed."""
        self.save("last_load_slot", "slot%d" % (EXTERNAL_SLOT,))
        self.save("slot_sync", "slot-1")
        self.save_load_finished()

    def save_load_started(self, slot):
        """Save that SLOT's load isn't finished until save_load_finished().
        The slot is recorded as loaded, and its filament can be at the
        toolhead sensor, before the extruder takes it."""
        self.save(UNFINISHED_LOAD, "slot%d" % (slot,))

    def save_load_finished(self):
        if self.variables().get(UNFINISHED_LOAD) is not None:
            self.save(UNFINISHED_LOAD, None)

    def at_toolhead(self, slot):
        """Whether SLOT is loaded, with its filament at the toolhead and its
        load finished."""
        return self.loaded_slot() == slot and self.toolhead_filament() \
            and not self.load_unfinished(slot)

    def load_unfinished(self, slot):
        """Whether SLOT's last load stopped before its end."""
        return slot_number(self.variables().get(UNFINISHED_LOAD)) == slot

    def loaded_slot(self):
        """The slot last_load_slot names, or EXTERNAL_SLOT for slot16 or
        none."""
        number = slot_number(self.variables().get("last_load_slot"))
        return EXTERNAL_SLOT if number is None else number

    # ------------------------------------------------------ the commands
    def retry(self):
        """Run the paused flow's failed step again, and the rest after it;
        False with no paused flow."""
        flow = self.flow
        if flow is None or not flow.paused:
            return False
        if not flow.waiting:
            self.box.recorder.mark("retry", step=flow.current_step)
        flow.paused = flow.waiting = False
        logging.info("vo_box_motion: flow %d retries %s", flow.flow_id,
                     flow.current_step)
        self._run(flow)
        return True

    def stop(self):
        """End the flow, running or paused, and turn the hotend off unless a
        print is running or paused; False with no flow. It sends no G-code,
        so it never waits for the G-code lock (#174)."""
        flow = self.flow
        if flow is None:
            return False
        self.flow = None
        self.box.recorder.end("stopped")
        self._publish()
        state = self.print_state()
        if state in PRINTING:
            message = "Box flow stopped."
            if self.hotend_target() > 0.:
                message += (" The nozzle stays hot because a print is %s."
                            % (state,))
        else:
            self._heater_off()
            message = "Box flow stopped. Nozzle heater off."
        logging.info("vo_box_motion: flow %d stopped at %s. %s",
                     flow.flow_id, flow.current_step, message)
        self.gcode.respond_info(message)
        return True

    def hotend_target(self):
        extruder = self.printer.lookup_object("extruder", None)
        return 0. if extruder is None else extruder.get_status(
            self.reactor.monotonic()).get("target", 0.)

    def _heater_off(self):
        extruder = self.printer.lookup_object("extruder", None)
        heaters = self.printer.lookup_object("heaters", None)
        if extruder is not None and heaters is not None:
            heaters.set_temperature(extruder.get_heater(), 0.)

    cmd_FLOW_RETRY_help = "Run the paused QIDI Box flow's failed step again"

    def cmd_FLOW_RETRY(self, gcmd):
        if self.flow is not None and self.flow.paused:
            # Such as a load that failed before the print was resumed.
            self.refuse_in_running_print(gcmd)
        if not self.retry():
            gcmd.respond_info("No failed step to retry.")

    cmd_FLOW_STOP_help = "End the running or paused QIDI Box flow"

    def cmd_FLOW_STOP(self, gcmd):
        if not self.stop():
            gcmd.respond_info("No Box flow is running or paused, so there's "
                              "nothing to stop.")

    def take_stop_endpoint(self):
        """QIDI's flow-stop endpoint ends Valve Oil's flow as FLOW_STOP
        does."""
        endpoints = getattr(self.printer.lookup_object("webhooks", None),
                            "_endpoints", {})
        if STOP_ENDPOINT in endpoints:
            endpoints[STOP_ENDPOINT] = lambda web_request: self.stop()

    # ------------------------------------------- a failed flow's heat
    def count_nozzle_sets(self):
        """At klippy:ready, count each time the nozzle's target is set."""
        extruder = self.printer.lookup_object("extruder", None)
        if extruder is None:
            return
        heater = extruder.get_heater()
        original = heater.set_temp

        def set_temp(degrees):
            self.nozzle_sets += 1
            return original(degrees)
        heater.set_temp = set_temp

    def flow_heated(self):
        """A command heated the nozzle for the flow it runs next."""
        self.flow_sets = self.nozzle_sets

    def load_failed(self):
        """A load or unload failed. Heat a flow left on goes off HEAT_LEFT
        from now."""
        if self._is_heat_left():
            self.reactor.update_timer(
                self.heat_timer, self.reactor.monotonic() + HEAT_LEFT)

    def _is_heat_left(self):
        """Whether the nozzle heats only because a flow left it on, with no
        print and no flow that runs or waits for filament."""
        flow = self.flow
        return self.flow_sets == self.nozzle_sets \
            and self.hotend_target() > 0. \
            and (flow is None or flow.paused and not flow.waiting) \
            and not print_active(self.printer) and not self.print_paused()

    def _check_heat_left(self, eventtime):
        if self.printer.is_shutdown() or not self._is_heat_left():
            return self.reactor.NEVER
        if self.gcode.get_mutex().test():
            # A command runs, which may be using the heat or about to set it.
            return eventtime + HEAT_LEFT_AGAIN
        # Not set_temperature(), which reaches into the toolhead's queue.
        self.printer.lookup_object("extruder").get_heater().set_temp(0.)
        logging.info("vo_box_motion: nozzle off %.0f s after a failed flow",
                     HEAT_LEFT)
        self.gcode.respond_info(
            "The nozzle turned off, %d minutes after a filament load or "
            "unload failed. Retry heats it again when it needs to."
            % (HEAT_LEFT // 60,))
        return self.reactor.NEVER

    # ------------------------------------------------------------ running
    def _run(self, flow):
        before = self.nozzle_sets
        self.reactor.update_timer(self.heat_timer, self.reactor.NEVER)
        try:
            return self._run_scoped(flow)
        finally:
            if self.nozzle_sets != before:
                self.flow_heated()
            if self.flow is flow and flow.paused:
                self.load_failed()

    def _run_scoped(self, flow):
        if flow.scope is None:
            return self._steps(flow)
        try:
            with flow.scope(flow):
                return self._steps(flow)
        except Exception as e:
            if self.flow is not flow or flow.paused:
                raise
            # The scope raised before the step ran, as when a retry's reheat
            # fails. The flow pauses on the step as if it had raised.
            step = flow.current_step or flow.queue[flow.index]
            flow.current_step = step
            raise self._raised(flow, step, e)

    def _steps(self, flow):
        while flow.index < len(flow.queue):
            step = flow.current_step = flow.queue[flow.index]
            self.box.recorder.step(step)
            self._publish()
            error = self.error
            method = flow.method(self, step)
            try:
                if method is None:
                    raise self.printer.command_error(
                        "Valve Oil has no %s step" % (step,))
                feed = self.box.feed
                if step == "BOX_CUT" and feed is not None \
                        and feed.armed is not None:
                    # Nothing pushes the filament being cut.
                    feed.stop(feed.armed[1])
                done = method(flow)
            except Exception as e:
                self.cool_stopped()
                raise self._raised(flow, step, e)
            if self.flow is not flow:
                # Stopped, replaced, or dropped while the step ran.
                self.cool_stopped()
                return False
            if not done:
                if self.error is error:
                    self.error = {"code": None,
                                  "message": "Step %s failed." % (step,)}
                self._pause(flow, step)
                return False
            flow.index += 1
        try:
            if flow.on_complete is not None and self.flow is flow:
                flow.on_complete(flow)
        finally:
            if self.flow is flow:
                self.flow = None
                self.box.recorder.finished()
                self._publish()
        logging.info("vo_box_motion: flow %d finished", flow.flow_id)
        return True

    def cool_stopped(self):
        """Outside a print, turn the hotend off for a flow that ended early: a
        step a flow was stopped in may set its target after the stop."""
        if self.flow is None and not self.printing() \
                and not self.printer.is_shutdown():
            self._heater_off()

    def _raised(self, flow, step, error):
        """The command error a step's ERROR becomes, once the flow is paused
        on the step, or dropped if Klipper shut down."""
        command_error = self.printer.command_error
        if not isinstance(error, command_error):
            logging.exception("vo_box_motion: step %s raised", step)
        message = str(error) or type(error).__name__
        if self.flow is flow:
            if self.printer.is_shutdown():
                self._drop("Klipper shut down at %s" % (step,))
            else:
                self.error = {"code": None, "message": message}
                self._pause(flow, step)
        if isinstance(error, command_error):
            return error
        return command_error("Step %s failed: %s" % (step, message))

    def _pause(self, flow, step):
        flow.paused = True
        self.box.recorder.paused(step, self.error, flow.waiting)
        self._publish()
        logging.info("vo_box_motion: flow %d paused at %s: %s", flow.flow_id,
                     step, (self.error or {}).get("message"))
        # QIDI's words for a failed step.
        self.gcode.respond_info("Step %s failed. Pausing flow." % (step,))

    def _drop(self, why):
        flow, self.flow = self.flow, None
        if flow is not None:
            logging.info("vo_box_motion: flow %d dropped: %s", flow.flow_id,
                         why)
            self.box.recorder.end(
                "klipper_stopped" if self.printer.is_shutdown() else "failed")
            self._publish()

    def _shutdown(self):
        self._drop("Klipper shut down")

    @staticmethod
    def _slot_name(slot):
        if slot == EXTERNAL_SLOT:
            return "the external spool"
        return "nothing" if slot is None else slot_label(slot)

    def _publish(self):
        # A new dict each time, so Klipper's status updates see the change.
        flow = self.flow
        if flow is None:
            self.task = dict(IDLE_TASK, error=self.error,
                             pause_error=self.pause_error)
            return
        self.task = {
            "flow_id": flow.flow_id,
            "current_queue": flow.queue[flow.index:],
            "current_step": flow.current_step,
            "is_paused": flow.paused,
            "active_slot": flow.slot,
            "unloading_slot": flow.unloading_slot,
            "wipe_started": flow.wipe_started,
            "error": self.error,
            "pause_error": self.pause_error,
            "purged": flow.data.get("purged"),
        }


# --------------------------------------------------------------- takeover
# Design D1: QIDI's Box commands Valve Oil runs instead of QIDI's, under the
# names clients and slicer G-code send.
QIDI_COMMANDS = (
    "LOAD_FILAMENT_CONTROL", "UNLOAD_FILAMENT_CONTROL",
    "EJECT_FILAMENT_CONTROL", "T_MANAGER", "BOX_PRINT_START",
    "TRY_RESUME_PRINT", "RESUME_PRINT_1", "BOX_SAVE", "AUTO_RELOAD_FUNC",
    "AUTO_RELOAD_FILAMENT", "FLOW_RETRY", "FLOW_STOP", "RELOAD_ALL",
    "UNLOAD_FILAMENT", "E_LOAD", "E_UNLOAD", "EXTRUDER_LOAD",
    "EXTRUDER_UNLOAD", "SLOT_UNLOAD", "TIGHTEN_FILAMENT", "READ_RFID",
    "INIT_RFID_READ", "INIT_BOX_STATE", "BUFFER_MONITORING",
    "INIT_SYNC_BUFFER_STATE", "TOOL_CHANGE_START", "TOOL_CHANGE_END",
    "CLEAR_TOOLCHANGE_STATE",
)
# QIDI's own command that slicer G-code still sends during a print.
GUARDED_QIDI_COMMANDS = ("EXTRUSION_AND_FLUSH",)
# QIDI's own console commands that raise an unexpected error without a value
# they need, or on USB Boxes. Each fails instead of shutting Klipper down, with
# a print or without. test_qidi_commands.py sends every command QIDI registers.
FAILING_QIDI_COMMANDS = (
    "GET_BUFFER_HALL", "MCB_AUTO_START", "MCB_CONFIG", "START_HALL_LOG",
    "TEST_0810", "TEST_HALL", "UPDATE_FILAMENT_INFORMATION",
)
# The print file's commands whose unexpected error pauses the print, since any
# other failed command of the file ends it.
PAUSE_ON_ERROR = ("BOX_PRINT_START", "T_MANAGER")
# Design D2: QIDI's own triggers, cut at the source.
# - INLET: each slot's inlet sensor (box_stepper's runout_button_callback);
#   handlers take (slot, eventtime, state).
# - HUB: the hub sensor (box_extras' b_button_callback); handlers take
#   (eventtime, state).
# - BUFFER: the buffer switch (box_autofeed's limit_a_event); handlers take
#   (eventtime, state).
# - AUTO_FEED: box_autofeed's auto_start and auto_abort, which only log once
#   cut.
# - SLOT_SYNC: each box_stepper's slot_sync, which only logs once cut.
# A sensor's state is Klipper's button state, 0 with filament.
INLET, HUB_SENSOR, BUFFER, AUTO_FEED, SLOT_SYNC = (
    "inlet", "hub", "buffer", "auto_feed", "slot_sync")
TRIGGERS = (INLET, HUB_SENSOR, BUFFER, AUTO_FEED, SLOT_SYNC)
MISSING = object()


class Takeover:
    """Designs D1 and D2 at klippy:ready: Valve Oil's handlers take QIDI's
    Box commands and triggers. A part of vo_box_motion gives a command's
    handler with command() and a trigger's with cut(), once its own works,
    and only those are taken, so QIDI's code runs the rest until then.

    Klipper shuts down, and the print is lost, on any error but its own
    command error. During a print, and for any resume, the commands end such
    an error as a failed command instead. A paused print stays paused with the
    nozzle off, so the operator can try again or cancel, and a running print's
    load pauses it (issue #903)."""

    def __init__(self, box):
        self.box = box
        self.printer = box.printer
        self.gcode = box.gcode
        self.commands = {}
        self.cuts = {}
        # Each trigger cut -> where: slots, or the object's name.
        self.cut_at = {}

    def command(self, name, handler, desc=None):
        """Run HANDLER(gcmd) for QIDI's command NAME."""
        if name not in QIDI_COMMANDS:
            raise ValueError("%s is not a QIDI Box command" % (name,))
        self.commands[name] = (handler, desc)

    def cut(self, trigger, handler=None):
        """Cut QIDI's TRIGGER and run HANDLER for it instead, after any
        handler given before; AUTO_FEED and SLOT_SYNC take none."""
        if trigger not in TRIGGERS:
            raise ValueError("unknown QIDI Box trigger %r" % (trigger,))
        handlers = self.cuts.setdefault(trigger, [])
        if handler is not None:
            handlers.append(handler)

    def take_over(self):
        for name, (handler, desc) in sorted(self.commands.items()):
            self.gcode.register_command(name, None)
            self.gcode.register_command(name, self._guarded(name, handler),
                                        desc=desc)
        for names, guard in ((GUARDED_QIDI_COMMANDS, self._guarded),
                             (FAILING_QIDI_COMMANDS, self._failing)):
            for name in names:
                original = self.gcode.register_command(name, None)
                if original is not None:
                    self.gcode.register_command(
                        name, guard(name, original),
                        desc=self.gcode.gcode_help.get(name))
        for trigger in TRIGGERS:
            if trigger in self.cuts:
                self.cut_at[trigger] = getattr(self, "_cut_" + trigger)(
                    self.cuts[trigger])
        logging.info("vo_box_motion: took %s from QIDI; cut %s",
                     ", ".join(sorted(self.commands)) or "no commands",
                     ", ".join("%s (%s)" % (trigger, where)
                               for trigger, where in sorted(
                                   self.cut_at.items())) or "no triggers")

    # ------------------------------------------------------------- triggers
    def _failing(self, name, handler):
        """HANDLER of command NAME, whose unexpected errors end as a failed
        command."""
        def failing(gcmd):
            try:
                return handler(gcmd)
            except self.printer.command_error:
                raise
            except Exception as e:
                if self.printer.is_shutdown():
                    raise
                logging.exception("vo_box_motion: QIDI's %s raised an error",
                                  name)
                raise gcmd.error("%s failed on an error in QIDI's Box code: "
                                 "%s." % (name, str(e).rstrip(".")))
        return failing

    def _guarded(self, name, handler):
        """HANDLER of command NAME, whose unexpected errors during a print end
        as a failed command."""
        def guarded(gcmd):
            try:
                return handler(gcmd)
            except self.printer.command_error:
                raise
            except Exception as e:
                # A resume sent just as the print ends runs after it.
                if self.printer.is_shutdown() or (
                        name not in ("TRY_RESUME_PRINT", "RESUME_PRINT_1")
                        and not self.box.engine.printing()):
                    raise
                self._after_internal_error(gcmd, name, e)
        return guarded

    def _after_internal_error(self, gcmd, name, error):
        engine = self.box.engine
        logging.exception("vo_box_motion: %s raised an error", name)
        cause = "%s failed on an error in the Box code: %s." % (
            name, str(error).rstrip("."))
        if engine.print_paused():
            engine._heater_off()
            raise gcmd.error(cause + " The print is still paused. Resume to "
                             "try again, or cancel the print.")
        if name in PAUSE_ON_ERROR and engine.printing() \
                and not self.box.prints.position_lost():
            self.gcode.respond_raw("!! " + cause)
            engine.run_gcode("PAUSE")
            return
        if engine.print_state() != "printing":
            # A resume with no print may have heated the nozzle for its load.
            engine._heater_off()
        raise gcmd.error(cause)

    def _swap_button(self, original, callback, holders=()):
        """Put CALLBACK where Klipper's buttons, or HOLDERS that keep their
        callbacks as Klipper's buttons do, call ORIGINAL; how many found."""
        found = 0
        buttons = self.printer.lookup_object("buttons", None)
        for mcu_buttons in list(getattr(buttons, "mcu_buttons", {}).values()) \
                + list(holders):
            callbacks = getattr(mcu_buttons, "callbacks", None)
            if not isinstance(callbacks, list):
                continue
            for index, entry in enumerate(callbacks):
                if len(entry) == 3 and entry[2] == original:
                    callbacks[index] = (entry[0], entry[1], callback)
                    found += 1
        return found

    def _cut_inlet(self, handlers):
        cut = []
        for name, obj in sorted(self.printer.lookup_objects("box_stepper")):
            slot = slot_number(name.split()[-1])
            original = getattr(obj, "runout_button_callback", None)
            if slot is None or original is None:
                continue

            def inlet(eventtime, state, slot=slot, obj=obj):
                # What QIDI's callback kept: the inlet's state, which its
                # status publishes as runout_button.
                _keep(obj, "r_endstop_state", state)
                for handler in handlers:
                    handler(slot, eventtime, state)
            if self._swap_button(original, inlet):
                cut.append(slot_label(slot))
        return ", ".join(cut) or "none found"

    def _cut_hub(self, handlers):
        extras = self.printer.lookup_object("box_extras", None)
        original = getattr(extras, "b_button_callback", None)
        if original is None:
            return "none found"

        def hub(eventtime, state):
            _keep(extras, "b_endstop_state", state)
            for handler in handlers:
                handler(eventtime, state)
        return "box_extras" if self._swap_button(original, hub) \
            else "none found"

    def _cut_buffer(self, handlers):
        found = []
        autofeed = self.printer.lookup_object("box_autofeed", None)
        original = getattr(autofeed, "limit_a_event", None)
        if original is not None:
            def buffer(eventtime, state):
                _keep(autofeed, "limit_a_state", state)
                for handler in handlers:
                    handler(eventtime, state)
            # box_autofeed reads the switch through its own button on the Box
            # MCU, irq_btn, whose callbacks it keeps as Klipper's buttons do
            # (harness, 2026-12-21, the Max 4, Plus 5, and Smart 5 builds).
            if self._swap_button(original, buffer,
                                 (getattr(autofeed, "irq_btn", None),)):
                found.append("box_autofeed")
        # A Q2 box.cfg in QIDI's layout, until the Box monitor writes it
        # again, has box_extras read the switch instead, with buffer_pin
        # (harness, 2026-12-21, the Q2's build).
        extras = self.printer.lookup_object("box_extras", None)
        original = getattr(extras, "buffer_button_callback", None)

        def extras_buffer(eventtime, state):
            for handler in handlers:
                handler(eventtime, state)
        if original is not None and self._swap_button(original,
                                                      extras_buffer):
            found.append("box_extras")
        return ", ".join(found) or "none found"

    def _cut_auto_feed(self, handlers):
        autofeed = self.printer.lookup_object("box_autofeed", None)
        if autofeed is None:
            return "none found"
        for name in ("auto_start", "auto_abort"):
            setattr(autofeed, name, _logged("box_autofeed." + name))
        return "box_autofeed"

    def _cut_slot_sync(self, handlers):
        cut = []
        for name, obj in sorted(self.printer.lookup_objects("box_stepper")):
            if callable(getattr(obj, "slot_sync", None)):
                obj.slot_sync = _logged("%s.slot_sync" % (name,))
                cut.append(name.split()[-1])
        return ", ".join(cut) or "none found"


def _keep(obj, name, state):
    try:
        setattr(obj, name, state)
    except (AttributeError, TypeError):
        logging.exception("vo_box_motion: keeping %s failed", name)


def _logged(name):
    def cut(*args, **kwargs):
        logging.info("vo_box_motion: QIDI's %s not run (args %r %r)", name,
                     args, kwargs)
    return cut


# ------------------------------------------------------------------ module
IDLE_TASK = {
    "flow_id": None, "current_queue": [], "current_step": None,
    "is_paused": False, "active_slot": None, "unloading_slot": None,
    "wipe_started": False, "error": None, "pause_error": None,
}


def profile_lengths(config):
    """This printer's default fast push and approach limit, in mm."""
    values = dict(PROFILE_FALLBACK)
    if config.has_section(PROFILE_SECTION):
        profile = config.getsection(PROFILE_SECTION)
        for name, fallback in PROFILE_FALLBACK.items():
            values[name] = profile.getint("variable_" + name, fallback,
                                          minval=1)
    else:
        logging.info("vo_box_motion: no printer profile; using QIDI's Plus 5 "
                     "fast push and approach limit")
    return values["box_fast_length"], values["box_approach_length"]


class BoxMotion:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        prepare_qidi_code(config)
        self.settings = MotionSettings(*profile_lengths(config))
        motion_queuing = self.printer.load_object(config, "motion_queuing")
        self.motion = SlotMotion(self.printer, motion_queuing)
        # The flows (designs D1, D2, and D4), and the parts that run their
        # steps and commands.
        self.takeover = Takeover(self)
        self.engine = FlowEngine(self)
        # The loaded slot's feed, below; the recorder asks for it.
        self.feed = None
        self.recorder = self.motion.recorder = Recorder(self)
        self.inserts = InsertMotion(self)
        self.loads = LoadFlows(self)
        self.prints = PrintFlows(self)
        self._reported = set()
        self._status_cache = None
        # vo-actor: Klipper start; takes QIDI's commands, triggers, and
        # flow-stop endpoint, and moves nothing. The endpoint then ends a
        # flow for the operator, with the hotend off only outside a print.
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.gcode.register_command("VO_BOX_MOTION", self.cmd_VO_BOX_MOTION,
                                    desc=self.cmd_VO_BOX_MOTION_help)
        # The loaded slot's feed (vo_box_motion_feed), which starts up once
        # _ready has found the Box slots.
        self.feed = self.motion.feed = BoxFeed(self)

    def _ready(self):
        slots = self.motion.hardware.find()
        self.takeover.take_over()
        self.engine.take_stop_endpoint()
        self.engine.count_nozzle_sets()
        self.resume = self.gcode.register_command("RESUME", None)
        if self.resume is not None:
            self.gcode.register_command(
                "RESUME", self.cmd_RESUME,
                desc=self.gcode.gcode_help.get("RESUME"))
        self._status_cache = None
        logging.info("vo_box_motion: %d QIDI Box slots", len(slots))
        if slots:
            self._report(self.settings.status(saved_variables(self.printer),
                                              sorted(slots))["problems"])

    def cmd_RESUME(self, gcmd):
        # The resume would run beside the load (vo_box_motion_load).
        self.engine.refuse_while_loading(gcmd)
        return self.resume(gcmd)

    # ------------------------------------------------------------- settings
    def _slots(self):
        return sorted(self.motion.hardware.slots)

    def _report(self, problems):
        for problem in problems:
            logging.info("vo_box_motion: %s", problem)
            if problem not in self._reported:
                self._reported.add(problem)
                self.gcode.respond_info("Box motion: %s" % (problem,))

    def values(self, slot=None):
        """{key: value} SLOT's next moves use, or all slots' without SLOT.
        An invalid saved value is reported on the console once."""
        values, problems = self.settings.resolve(
            saved_variables(self.printer), slot)
        self._report(problems)
        return values

    def approach_limit(self, slot=None):
        """How far SLOT's load approach after its fast push may go, in mm."""
        return self.settings.approach_limit(self.values(slot)["fast_length"])

    def behind_hub(self, slot):
        """How far behind the hub SLOT's filament may go, or None if nothing
        measured it."""
        return self.settings.behind_hub(saved_variables(self.printer), slot)

    def measure(self, kind, slot, distance):
        """Save a PUSH, PULL, or RUN distance of SLOT's. An error is only
        logged, since the flow that measured it goes on either way."""
        try:
            measured = self.settings.with_distance(
                saved_variables(self.printer), kind, slot, distance)
            if measured is None:
                return
            self.recorder.mark("measured", what=kind, mm=round(distance, 1))
            before = self.values(slot)
            self._save(MEASURED, measured)
            after = self.values(slot)
            for key, measure in MEASURES.items():
                if measure == kind and before[key] != after[key]:
                    logging.info("vo_box_motion: %s's %s is now %d mm, from "
                                 "what it measured", slot_label(slot),
                                 key.upper(), after[key])
        except Exception:
            logging.exception("vo_box_motion: saving a measured distance "
                              "failed")

    # --------------------------------------------------------------- status
    def get_status(self, eventtime=None):
        # SAVE_VARIABLE replaces allVariables on every save, so an unchanged
        # dict object means unchanged settings.
        raw = saved_variables(self.printer)
        cache = self._status_cache
        if cache is None or cache[0] is not raw:
            status = self.settings.status(raw, self._slots())
            cache = self._status_cache = (raw, status)
        # Busy while a Valve Oil slot move runs outside a flow's steps, such
        # as a jog, a spool turn, an insert's grab or run to the hub, a tag
        # read, or a spare slot's eject, a paused flow's time included.
        flow = self.engine.flow
        busy = (flow is None or flow.paused) and (
            self.motion.queue.busy() or self.inserts.busy())
        return dict(cache[1], task=self.task, busy=busy,
                    tool_change=self.engine.tool_change,
                    run_out=self.prints.run_out_status(),
                    feed_stopped=self.feed.stuck)

    @property
    def task(self):
        return self.engine.task

    # -------------------------------------------------------------- command
    cmd_VO_BOX_MOTION_help = ("Show or set QIDI Box motion settings, for all "
                              "slots or with SLOT= for one slot")

    def cmd_VO_BOX_MOTION(self, gcmd):
        params = gcmd.get_command_parameters()
        known = set(key.upper() for key in FIELDS) | {"SLOT", "RESET"}
        unknown = sorted(param for param in params
                         if param.upper() not in known)
        if unknown:
            raise gcmd.error("Unknown Box motion setting %s; the settings "
                             "are %s" % (", ".join(unknown), ", ".join(
                                 key.upper() for key in FIELDS)))
        slot = self._slot_param(gcmd) if "SLOT" in params else None
        variables = saved_variables(self.printer)
        changes = {}
        if gcmd.get_int("RESET", 0, minval=0, maxval=1):
            if variables.get(MEASURED) is not None:
                changes[MEASURED] = self.settings.without_slot(variables,
                                                               slot)
            for key, name, *_rest in SETTINGS:
                if slot is not None:
                    changes[self.settings.slot_name(name, slot)] = None
                    continue
                changes[name] = None
                pattern = re.compile(re.escape(name) + r"_slot\d+$")
                changes.update((other, None) for other in variables
                               if pattern.match(other))
        for key, name, low, high, _unit in SETTINGS:
            param = key.upper()
            if param not in params:
                continue
            raw = gcmd.get(param).strip().lower()
            if slot is None and raw == USE_DEFAULT:
                changes[name] = None
            elif slot is not None and raw == USE_GLOBAL:
                changes[self.settings.slot_name(name, slot)] = None
            elif raw in (USE_DEFAULT, USE_GLOBAL):
                raise gcmd.error(
                    "%s=%s is for %s; use %s=%s %s" % (
                        param, raw, "one slot" if raw == USE_GLOBAL
                        else "all slots", param,
                        USE_DEFAULT if slot is None else USE_GLOBAL,
                        "for all slots" if slot is None
                        else "to follow the value for all slots"))
            else:
                value = gcmd.get_int(param, minval=low, maxval=high)
                changes[name if slot is None
                        else self.settings.slot_name(name, slot)] = value
        for name, value in sorted(changes.items()):
            if variables.get(name) != value:
                self._save(name, value)
        if changes:
            self._reported.clear()
        message = self._describe(slot)
        length = changes.get(self._saved_name("feed_length", slot))
        if length not in (None, DEFAULTS["feed_length"]):
            message += "\n" + FEED_LENGTH_WARNING % (
                length, DEFAULTS["feed_length"],
                USE_DEFAULT if slot is None else USE_GLOBAL)
        gcmd.respond_info(message)

    def _saved_name(self, key, slot):
        name = self.settings.names[key]
        return name if slot is None else self.settings.slot_name(name, slot)

    def _slot_param(self, gcmd):
        raw = gcmd.get("SLOT").strip().lower()
        number = raw[4:] if raw.startswith("slot") else raw
        if not number.isdigit() \
                or int(number) not in self.motion.hardware.slots:
            raise gcmd.error("Unknown QIDI Box slot '%s'" % (raw,))
        return int(number)

    def _save(self, name, value):
        save_vars = self.printer.lookup_object("save_variables", None)
        if save_vars is None:
            raise self.printer.command_error(
                "[save_variables] is not configured")
        save_vars.cmd_SAVE_VARIABLE(self.gcode.create_gcode_command(
            "SAVE_VARIABLE", "SAVE_VARIABLE",
            {"VARIABLE": name, "VALUE": repr(value)}))

    def _describe(self, slot):
        variables = saved_variables(self.printer)
        settings = self.settings
        values, problems = settings.resolve(variables, slot)
        measured = {} if slot is None else settings.measured(variables, slot)
        lines = ["Box motion%s:" % ("" if slot is None
                                    else " for slot %s" % slot_label(slot))]
        for key, name, *_rest in SETTINGS:
            own = None if slot is None \
                else variables.get(settings.slot_name(name, slot))
            if own is not None and settings.check(key, own) is None:
                source = "this slot"
            elif variables.get(name) is not None \
                    and settings.check(key, variables[name]) is None:
                source = "all slots"
            elif measured.get(key, {}).get("value") is not None:
                source = "measured"
            else:
                source = "default"
            lines.append("%s=%s %s (%s)" % (key.upper(), values[key],
                                            settings.limits[key]["unit"],
                                            source))
        if slot is None:
            own_slots = [number for number in self._slots() if any(
                value is not None
                for value in settings.saved(variables, number).values())]
            if own_slots:
                lines.append("Slots with their own values: %s; show one "
                             "with VO_BOX_MOTION SLOT=<n>" % ", ".join(
                                 slot_label(number) for number in own_slots))
            tuned = ["%s %s=%d" % (slot_label(number), key.upper(),
                                   found["value"])
                     for number in self._slots()
                     for key, found in settings.measured(variables,
                                                         number).items()
                     if found["value"] is not None
                     and settings.saved(variables, number)[key] is None
                     and settings.saved(variables)[key] is None]
            if tuned:
                lines.append("Measured by the printer: %s"
                             % ", ".join(tuned))
        lines.extend(problems)
        return "\n".join(lines)


def load_config(config):
    return BoxMotion(config)
