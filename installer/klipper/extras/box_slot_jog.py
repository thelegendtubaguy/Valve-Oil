# QIDI Box slot jog for Valve Oil.
#
# VO_BOX_SLOT_JOG SLOT=<n> DISTANCE=<mm> [SPEED=<mm/s>] moves one Box
# slot's filament toward the toolhead (positive DISTANCE) or back toward the
# spool (negative), whatever the slot, hub, and toolhead sensors read and
# whatever the saved slot state says. It refuses only while a print is
# printing or a Box flow is running, because those own the slot motors, and
# while vo_box_spare_slots moves a slot. A paused print, or a Box flow paused
# on a failed step, moves nothing, so a jog can work stuck filament free
# before Resume or FLOW_RETRY.
#
# The move is vo_box_motion's (SlotMotion.borrow). It waits for its slot's
# turn in the slot-move queue, so it runs once any spool roll or other Valve
# Oil slot move is done, and it resets the slot's step clock first when the
# Box fed the slot, which would otherwise run the move late. The saved slot
# state is left alone, and vo_box_loaded_slot's hub record is updated.

import logging

from .vo_box_motion import slot_label

ACCEL = 100.
DEFAULT_SPEED = 20.
MAX_SPEED = 100.
MAX_DISTANCE = 1500.
HUB_SETTLE = 0.100


class BoxSlotJog:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.printer.lookup_object("gcode").register_command(
            "VO_BOX_SLOT_JOG", self.cmd_VO_BOX_SLOT_JOG,
            desc="Move a QIDI Box slot's filament toward the toolhead (+) or "
                 "back toward the spool (-) by DISTANCE mm")

    def _status(self, name):
        obj = self.printer.lookup_object(name, None)
        if obj is None or not hasattr(obj, "get_status"):
            return {}
        try:
            status = obj.get_status(self.reactor.monotonic())
        except Exception:
            logging.exception("vo_box_slot_jog: %s get_status failed", name)
            return {}
        return status if hasattr(status, "get") else {}

    def blocker(self):
        """Why a slot can't move now, or None."""
        state = self._status("print_stats").get("state")
        if state == "printing":
            return "a print is printing"
        if self._status("vo_box_spare_slots").get("moving"):
            return "a Box slot is moving"
        # A flow paused on a failed step moves nothing.
        task = self._status("vo_box_motion").get("task") or {}
        if task.get("flow_id") is not None and not task.get("is_paused"):
            return "a Box flow is running"
        return None

    def move(self, slot, distance, speed=DEFAULT_SPEED, until=None,
             piece=None):
        """Move slot number SLOT as VO_BOX_SLOT_JOG does, in PIECE mm moves
        when given, stopping after the first that leaves UNTIL() true, and
        update the hub record. Return (mm moved, whether UNTIL() ended it).
        Raises a command error if the slot is missing or QIDI's Box code takes
        the motor."""
        motion = self.printer.lookup_object("vo_box_motion").motion
        tracker = self.printer.lookup_object("vo_box_loaded_slot", None)
        before = None
        if tracker is not None:
            try:
                before = tracker.hub_occupied()
            except Exception:
                logging.exception("vo_box_slot_jog: hub check failed")
        moved, stopped = 0., False
        with motion.borrow(slot) as rail:
            step = abs(piece or distance)
            while abs(distance - moved) >= 0.01 and not stopped:
                length = min(step, abs(distance - moved))
                moved += rail.move(length if distance > 0 else -length,
                                   speed, ACCEL)
                if until is not None:
                    self.reactor.pause(self.reactor.monotonic() + HUB_SETTLE)
                    stopped = bool(until())
        if tracker is not None:
            if until is None:
                self.reactor.pause(self.reactor.monotonic() + HUB_SETTLE)
            try:
                tracker.record_motion("slot%d" % slot, before)
            except Exception:
                logging.exception("vo_box_slot_jog: hub record failed")
        return moved, stopped

    def cmd_VO_BOX_SLOT_JOG(self, gcmd):
        slot = gcmd.get_int("SLOT", minval=0, maxval=15)
        distance = gcmd.get_float("DISTANCE", minval=-MAX_DISTANCE,
                                  maxval=MAX_DISTANCE)
        speed = gcmd.get_float("SPEED", DEFAULT_SPEED, above=0.,
                               maxval=MAX_SPEED)
        if abs(distance) < 0.01:
            raise gcmd.error("DISTANCE must not be 0")
        motion = self.printer.lookup_object("vo_box_motion").motion
        if slot not in motion.hardware.slots:
            raise gcmd.error("No QIDI Box slot %s" % slot_label(slot))
        blocker = self.blocker()
        if blocker is not None:
            raise gcmd.error("Box slot not moved: %s" % blocker)
        self.move(slot, distance, speed)
        gcmd.respond_info("Box slot %s moved %.1f mm %s"
                          % (slot_label(slot), abs(distance),
                             "toward the toolhead" if distance > 0
                             else "back toward the spool"))


def load_config(config):
    return BoxSlotJog(config)
