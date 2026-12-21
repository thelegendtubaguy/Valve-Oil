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
#   trapq, with the Box MCU's own MCU_endstop. The Box stops the slot within
#   a step of the sensor changing. QIDI's box_stepper keeps each slot's
#   endstops as BoxEndstop objects, b_endstop (hub), e_endstop (toolhead), and
#   r_endstop (inlet), whose get_endstops() gives Klipper's (MCU_endstop,
#   name) pairs; every slot motor of the Box is on the hub and toolhead
#   endstops, and each on its own inlet (harness, 2026-12-21, Max 4 and Q2
#   builds). Every Box sensor reads 0 with filament, so a home toward a sensor
#   detecting filament waits for Klipper's untriggered state and a home until
#   it clears waits for the triggered state, as QIDI's own homes do.
# - Gearing ties the slot motor to the extruder through QIDI's
#   extruder_stepper, after the slot's step clock is reset. The Box's feed is
#   stopped and the slot's step clock put back to Klipper's, as a homing
#   move's end does (openspec/specs/qidi-box-filament, the step clock before
#   an unload's pull-back).
# - With one slot-move queue, only one Valve Oil move drives a Box slot at a
#   time, and moves that ask while one runs take their turn in the order they
#   asked.
#
# Settings (design D8). Every setting is saved as vo_box_<setting> for all
# slots and vo_box_<setting>_slotN for one slot. An unset setting uses its
# default; an invalid one uses its default too and says why on the console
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
    ("feed_speed", "vo_box_feed_speed", 10, 150, "mm/s"),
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
# feed during a print of 18 mm at 40 mm/s (slot_sync's auto_start). fast_length
# comes from the printer profile.
QIDI_DEFAULTS = {
    "hub_speed": 85, "hub_accel": 50, "fast_speed": 100,
    "approach_speed": 10, "load_accel": 100, "unload_extruder_length": 120,
    "unload_speed": 100, "unload_accel": 50, "park_length": 260,
    "park_speed": 80, "park_accel": 50, "feed_speed": 40, "feed_length": 18,
}
# The Plus 5's QIDI fast push and approach limit, for a profile without them.
PROFILE_FALLBACK = {"box_fast_length": 720, "box_approach_length": 250}
USE_GLOBAL = "global"
USE_DEFAULT = "default"

# Box sensors a home can end on, and QIDI's box_stepper attribute for each.
HUB, TOOLHEAD, INLET = "hub", "toolhead", "inlet"
SENSOR_ENDSTOPS = {HUB: "b_endstop", TOOLHEAD: "e_endstop", INLET: "r_endstop"}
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
# The Box puts a stopped feed's saved step clock back 10 ms after an abort;
# the slot's step clock is reset only once that is done, in seconds.
FEED_ABORT_SETTLE = .1


def slot_label(slot):
    """Name a slot the way the QIDI Box card does, so slot 5 is 2B."""
    return "%d%s" % (slot // 4 + 1, "ABCD"[slot % 4])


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
        self.defaults = dict(QIDI_DEFAULTS, fast_length=fast_length)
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

    def resolve(self, variables, slot=None):
        """(values, problems) for all slots, or for SLOT: each setting's
        effective value, and why any saved value falls back."""
        values, problems = {}, []
        for key, name, *_rest in SETTINGS:
            value = self.defaults[key]
            raw = variables.get(name)
            if raw is not None:
                why = self.check(key, raw)
                if why is None:
                    value = int(raw)
                else:
                    problems.append("%s: %s; using %s"
                                    % (key.upper(), why, value))
            if slot is not None:
                raw = variables.get(self.slot_name(name, slot))
                if raw is not None:
                    why = self.check(key, raw)
                    if why is None:
                        value = int(raw)
                    else:
                        problems.append("%s (slot %d): %s; using %s"
                                        % (key.upper(), slot, why, value))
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
                "effective": slot_values}
            status["problems"].extend(problem for problem in slot_problems
                                      if problem not in problems)
        return status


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

    def feed_device(self, stepper):
        """The Box feed device on the Box that drives STEPPER, as QIDI's
        box_autofeed keeps one per Box MCU: its oid and the mcb_auto_abort
        and set_limit_a commands. None without one, as on the Q2."""
        autofeed = self.printer.lookup_object("box_autofeed", None)
        devices = getattr(autofeed, "_dev_by_mcu", None)
        if not isinstance(devices, dict):
            return None
        device = devices.get(stepper.get_mcu())
        if not isinstance(device, dict) \
                or not isinstance(device.get("oid"), int) \
                or not all(callable(getattr(device.get(name), "send", None))
                           for name in ("cmd_mcb_abort", "cmd_set_limit_a")):
            return None
        return device

    def feed_slot(self, slot):
        """Whether QIDI's Box auto-feed is set up on SLOT."""
        autofeed = self.printer.lookup_object("box_autofeed", None)
        name = "slot%d" % (slot,)
        return name in (getattr(autofeed, "bind_stepper", None),
                        getattr(autofeed, "active_slot", None))


# ------------------------------------------------------------------- queue
class SlotQueue:
    """Valve Oil's one Box slot-move queue. One move drives a Box slot at a
    time, and the others wait their turn in the order they asked. A move
    that can't wait, such as one from a timer, asks with try_take()."""

    def __init__(self, printer):
        self.printer = printer
        self.reactor = printer.get_reactor()
        self.slot = None
        self.taken = False
        self.waiting = []
        printer.register_event_handler("klippy:shutdown", self._drop_waiting)

    def busy(self):
        return self.taken or bool(self.waiting)

    def try_take(self, slot):
        """Take the turn for SLOT if nobody has it or waits; True if taken."""
        if self.busy():
            return False
        self.taken, self.slot = True, slot
        return True

    def take(self, slot):
        """Wait for the turn, then take it for SLOT."""
        if self.busy():
            completion = self.reactor.completion()
            self.waiting.append(completion)
            if not completion.wait():
                raise self.printer.command_error(
                    "Box slot %s not moved: Klipper shut down"
                    % (slot_label(slot),))
        self.taken, self.slot = True, slot

    def release(self):
        self.slot = None
        if self.waiting:
            # The turn passes straight to the next in line.
            self.waiting.pop(0).complete(True)
        else:
            self.taken = False

    @contextlib.contextmanager
    def turn(self, slot):
        self.take(slot)
        try:
            yield
        finally:
            self.release()

    def _drop_waiting(self):
        waiting, self.waiting = self.waiting, []
        for completion in waiting:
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


class SlotRail:
    """One slot motor borrowed from QIDI's Box code onto Valve Oil's trapq:
    fixed moves, and homes. It is also the toolhead Klipper's HomingMove
    drives for a home, as Klipper's manual_stepper is."""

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
        toolhead.dwell(ENABLE_LEAD)
        start = toolhead.get_last_move_time()
        enable.motor_enable(start)
        self.next_time = start + ENABLE_SETTLE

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
        self._sync_print_time()
        start = self.pos
        self.next_time = self._append(self.next_time, start + distance,
                                      speed, accel)
        self.motion.motion_queuing.note_mcu_movequeue_activity(
            self.next_time)
        self._sync_print_time()
        self.toolhead.wait_moves()
        self._check_owned()
        return self.pos - start

    def home(self, sensor, distance, speed, accel):
        """Home on SENSOR (HUB, TOOLHEAD, or INLET) within DISTANCE mm:
        forward until it detects filament, or back (DISTANCE negative) until
        it clears. Returns a HomeResult. Klipper's homing raises on a
        communication timeout or a shutdown."""
        self._check_owned()
        endstops = self.motion.hardware.endstops(self.slot, sensor)
        start = self.pos
        self.accel = accel
        hmove = homing.HomingMove(self.printer, endstops, self)
        triggered = True
        try:
            # As a probe, so the slot's position afterwards is where its motor
            # stopped, counted in steps from where it started.
            hmove.homing_move(
                [start + distance, 0., 0., 0.], speed, probe_pos=True,
                triggered=UNTIL_CLEAR if distance < 0 else TOWARD_FILAMENT)
        except self.printer.command_error as e:
            if not str(e).startswith(MISSED):
                raise
            triggered = False
        self.toolhead.wait_moves()
        self._check_owned()
        result = HomeResult(triggered, self.pos - start)
        logging.info("vo_box_motion: %s home %s %s %.0f mm at %s mm/s: %s",
                     slot_label(self.slot), sensor,
                     "back until clear" if distance < 0 else "forward",
                     abs(distance), speed, result)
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
            if self.hardware.feed_slot(slot):
                self.reset_step_clock(slot)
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
        """The slot a Valve Oil move drives now, or None."""
        return self.queue.slot

    def _stop_feed(self, stepper):
        """Stop the feed on the Box that drives STEPPER and wait until a
        stopped feed has put its slot's step clock back. The Box is told the
        buffer wants no feed, then aborted twice, as an abort in the 10 ms
        after a feed's last step only switches the motor off."""
        device = self.hardware.feed_device(stepper)
        if device is None:
            return
        oid = device["oid"]
        device["cmd_set_limit_a"].send([oid, 0])
        for _ in range(2):
            device["cmd_mcb_abort"].send([oid])
            self.reactor.pause(self.reactor.monotonic() + FEED_ABORT_SETTLE)

    def reset_step_clock(self, slot):
        """Once Klipper's moves are done and the feed on the slot's Box is
        stopped, reset the slot's step clock as a homing move's end does, so
        the slot's next steps run when Klipper scheduled them."""
        stepper = self.hardware.stepper(slot)
        toolhead = self.printer.lookup_object("toolhead")
        toolhead.wait_moves()
        self._stop_feed(stepper)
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


# ------------------------------------------------------------------ module
IDLE_TASK = {
    "flow_id": None, "current_queue": [], "current_step": None,
    "is_paused": False, "active_slot": None, "unloading_slot": None,
    "wipe_started": False, "error": None,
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
        self.settings = MotionSettings(*profile_lengths(config))
        motion_queuing = self.printer.load_object(config, "motion_queuing")
        self.motion = SlotMotion(self.printer, motion_queuing)
        self.task = dict(IDLE_TASK)
        self._reported = set()
        self._status_cache = None
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.gcode.register_command("VO_BOX_MOTION", self.cmd_VO_BOX_MOTION,
                                    desc=self.cmd_VO_BOX_MOTION_help)

    def _ready(self):
        slots = self.motion.hardware.find()
        self._status_cache = None
        logging.info("vo_box_motion: %d QIDI Box slots", len(slots))
        if slots:
            self._report(self.settings.status(self._variables(),
                                              sorted(slots))["problems"])

    # ------------------------------------------------------------- settings
    def _raw_variables(self):
        return getattr(self.printer.lookup_object("save_variables", None),
                       "allVariables", None)

    def _variables(self):
        return self._raw_variables() or {}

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
        values, problems = self.settings.resolve(self._variables(), slot)
        self._report(problems)
        return values

    def approach_limit(self, slot=None):
        """How far SLOT's load approach after its fast push may go, in mm."""
        return self.settings.approach_limit(self.values(slot)["fast_length"])

    # --------------------------------------------------------------- status
    def get_status(self, eventtime=None):
        # SAVE_VARIABLE replaces allVariables on every save, so an unchanged
        # dict object means unchanged settings.
        raw = self._raw_variables()
        cache = self._status_cache
        if cache is None or cache[0] is not raw:
            status = self.settings.status(raw or {}, self._slots())
            status["task"] = self.task
            cache = self._status_cache = (raw, status)
        return cache[1]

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
        variables = self._variables()
        changes = {}
        if gcmd.get_int("RESET", 0, minval=0, maxval=1):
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
        gcmd.respond_info(self._describe(slot))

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
        variables = self._variables()
        settings = self.settings
        values, problems = settings.resolve(variables, slot)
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
        lines.extend(problems)
        return "\n".join(lines)


def load_config(config):
    return BoxMotion(config)
