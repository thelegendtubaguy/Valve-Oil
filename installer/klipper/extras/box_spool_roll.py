# QIDI Box spool rolling for Valve Oil.
#
# Each Box slot's motor also drives the roller under that slot's spool. QIDI's
# drying turned every slot's motor back 50 mm every 300 s so the spools turn
# in the heat, but with G-code (RUN_STEPPER, then G4 P5000 per slot) that
# would pause a print. vo_box_heat runs QIDI's drying commands as timed Box
# heat instead, so that never runs.
#
# This module turns the spools of empty slots whenever their Box heater has a
# target, including during prints: every ROLL_INTERVAL seconds each empty slot
# of a heated Box is turned DISTANCE mm, one slot at a time. A slot counts as
# empty only when QIDI's saved state for it is 0 (empty) and its inlet sensor
# sees no filament; a slot with filament anywhere is never moved.
#
# The roll never touches the toolhead's queue. It is a timed slot move of
# vo_box_motion (SlotMover), starting after every step Klipper has already
# generated, so nothing the print does waits for it and nothing it does is
# reordered. It takes its slot's turn in vo_box_motion's slot-move queue,
# alone while a print is printing and alongside vo_box_spare_slots' grabs
# between prints. The motor is handed back once the roll has run; if QIDI's
# Box code takes it first, the module lets go without switching it off. A
# slot vo_box_spare_slots holds is never rolled.

import logging

from .vo_box_motion import SlotMover, slot_label, toolhead_timing

ROLL_INTERVAL = 300.
# Half QIDI's 50 mm drying roll, in the same direction, at a gentler speed.
DISTANCE = -25.
SPEED = 20.
ACCEL = 50.
CHECK_TIME = 1.0
EMPTY_STATE = 0
SENSOR_EMPTY = 1


def status(printer, name, eventtime):
    """An object's status, or {} when it has none."""
    obj = printer.lookup_object(name, None)
    if obj is None or not hasattr(obj, "get_status"):
        return {}
    result = obj.get_status(eventtime)
    return result if hasattr(result, "get") else {}


def box_busy(printer, eventtime, paused_print=True):
    """Whether a Box flow or the operator may be using the Box: a paused
    print (unless not PAUSED_PRINT), a Box flow of QIDI's or vo_box_motion's
    running or paused, or a tool change."""
    if paused_print and status(printer, "print_stats",
                               eventtime).get("state") == "paused":
        return True
    motion = printer.lookup_object("vo_box_motion", None)
    engine = getattr(motion, "engine", None)
    if engine is not None and (engine.flow is not None
                               or engine.tool_change):
        return True
    task = status(printer, "multi_color_controller", eventtime).get("task")
    if hasattr(task, "get") and (task.get("is_paused")
                                 or task.get("flow_id") not in (None, 0)
                                 or task.get("current_queue")
                                 or task.get("current_step")):
        return True
    return bool(status(printer, "box_extras", eventtime).get(
        "is_tool_change"))


class BoxSpoolRoll:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.mover = None
        self.slots = {}
        self.toolhead = None
        self.pending = []
        self.next_roll = {}
        self.timer = None
        self.printer.register_event_handler("klippy:ready", self._ready)

    @property
    def held(self):
        return None if self.mover is None else self.mover.held

    # ----------------------------------------------------------------- setup
    def _ready(self):
        slots = {}
        for name, obj in self.printer.lookup_objects("box_stepper"):
            slot = name.split()[-1]
            stepper = getattr(obj, "stepper", None)
            if not slot.startswith("slot") or not slot[4:].isdigit() \
                    or not hasattr(stepper, "set_stepper_kinematics"):
                continue
            slots[int(slot[4:])] = obj
        toolhead = self.printer.lookup_object("toolhead")
        motion = self.printer.lookup_object("vo_box_motion", None)
        if not slots or motion is None or not toolhead_timing(toolhead):
            logging.info("vo_box_spool_roll: inactive: QIDI Box slots, "
                         "vo_box_motion, or toolhead timing not found")
            return
        self.mover = SlotMover(motion.motion)
        self.slots = slots
        self.toolhead = toolhead
        # vo-actor: a heated Box; rolls only empty slots, one at a time, and
        # none while box_busy() (a paused print, a QIDI Box task, a tool
        # change) or vo_box_spare_slots moves a motor.
        self.timer = self.reactor.register_timer(self._tick, self.reactor.NOW)
        logging.info("vo_box_spool_roll: active, %d slots", len(slots))

    # ----------------------------------------------------------------- state
    def _heated_boxes(self, eventtime):
        """Box numbers (0-based) whose heater has a target."""
        return set(box for box in set(slot // 4 for slot in self.slots)
                   if status(self.printer, "heater_generic heater_box%d"
                             % (box + 1), eventtime).get("target"))

    def _slot_empty(self, slot):
        variables = getattr(self.printer.lookup_object("save_variables", None),
                            "allVariables", None) or {}
        name = "slot%d" % slot
        if variables.get(name) != EMPTY_STATE \
                or name in (variables.get("slot_sync"),
                            variables.get("last_load_slot")):
            return False
        # A slot vo_box_spare_slots is moving or about to move holds filament.
        spare = self.printer.lookup_object("vo_box_spare_slots", None)
        if spare is not None and spare.holds(slot):
            return False
        return getattr(self.slots[slot], "r_endstop_state", None) \
            == SENSOR_EMPTY

    # ----------------------------------------------------------------- timer
    def _tick(self, eventtime):
        if self.printer.is_shutdown():
            return self.reactor.NEVER
        try:
            if self.mover.held is not None:
                self.mover.release(eventtime,
                                   box_busy(self.printer, eventtime))
            if self.mover.held is None:
                self._roll_next(eventtime)
        except Exception:
            logging.exception("vo_box_spool_roll: roll failed")
            self.pending = []
        return eventtime + CHECK_TIME

    def _roll_next(self, eventtime):
        heated = self._heated_boxes(eventtime)
        for box in list(self.next_roll):
            if box not in heated:
                del self.next_roll[box]
        for box in sorted(heated):
            # The first roll comes one interval after the heater comes on.
            due = self.next_roll.setdefault(box, eventtime + ROLL_INTERVAL)
            if eventtime >= due:
                self.next_roll[box] = eventtime + ROLL_INTERVAL
                self.pending.extend(
                    slot for slot in sorted(self.slots) if slot // 4 == box
                    and slot not in self.pending)
        # vo_box_spare_slots' moves and the QIDI motions it holds back come
        # first, one slot motor at a time.
        spare = self.printer.lookup_object("vo_box_spare_slots", None)
        while self.pending:
            if box_busy(self.printer, eventtime) or (
                    spare is not None and spare.motors_busy()):
                return
            slot = self.pending.pop(0)
            if slot // 4 in heated and self._slot_empty(slot):
                self._start(slot, eventtime)
                return

    # ------------------------------------------------------------------ move
    def _start(self, slot, eventtime):
        obj = self.slots[slot]
        extruder = self.printer.lookup_object("extruder", None)
        if extruder is not None and hasattr(extruder, "get_trapq") \
                and obj.stepper.get_trapq() == extruder.get_trapq():
            return
        # Between prints the roll may run alongside vo_box_spare_slots'
        # grabs, as their own take turns together then.
        together = status(self.printer, "print_stats",
                          eventtime).get("state") != "printing"
        start = self.mover.take(slot, obj,
                                self.mover.earliest_start(obj, eventtime),
                                together)
        if start is None:
            # Another Valve Oil move has the Box. The slot rolls once it's
            # done.
            self.pending.insert(0, slot)
            return
        self.mover.queue_move(start, DISTANCE, SPEED, ACCEL)
        logging.info("vo_box_spool_roll: turning %s's spool %.0f mm",
                     slot_label(slot), abs(DISTANCE))

    def get_status(self, eventtime):
        held = self.held
        return {"rolling": None if held is None
                else slot_label(held["slot"])}


def load_config(config):
    return BoxSpoolRoll(config)
