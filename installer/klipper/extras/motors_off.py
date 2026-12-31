# Motors off between prints for Valve Oil.
#
# QIDI turns the motors off at the end of a print and when Klipper's idle
# timeout runs out, which QIDI sets to 12 hours. After a home, a manual move,
# or a calibration the motors stay powered until then. The mainboard fan is a
# controller_fan that runs while the Z motors are on (60% on the Max 4), so it
# runs for those 12 hours too.
#
# This module runs M84 once nothing has run for the minutes in the
# vo_motors_off_minutes saved variable (0, 5, 10, 30, or 60; 5 by default; 0
# never), unless a print is running or paused. Heaters and fans are left as they are,
# and so is QIDI's idle timeout, which still turns the heaters off after 12
# hours. M84 turns the motors off where they are: the bed isn't moved first,
# as at the end of a print.
#
# Klipper's idle_timeout reports Ready half a second after the last move or
# command and Printing again at the next one, which restarts the count. When
# the time runs out it also waits while a G-code command runs, a manual Z
# calibration (TESTZ) is open, a Box flow or a tool change runs, or a Box slot
# motor is still moving, including vo_box_spool_roll's turns and
# vo_box_spare_slots' grabs and ejects, which don't go through the toolhead.
# It also waits while vo_lubricate holds the toolhead and bed for an operator
# who is oiling the rods or greasing the screws.

import logging

from .vo_printer_state import status_of, paused, print_active, saved_variables

MINUTES_VARIABLE = "vo_motors_off_minutes"
DEFAULT_MINUTES = 5.
# What Valve Oil UI and the VO screen offer; 0 never turns the motors off.
MINUTE_CHOICES = (0., 5., 10., 30., 60.)
RETRY_TIME = 2.


class MotorsOff:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.minutes = DEFAULT_MINUTES
        self.timer = None
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.register_event_handler("idle_timeout:ready",
                                            self._idle_ready)
        self.printer.register_event_handler("idle_timeout:printing",
                                            self._printing)

    def _ready(self):
        # vo-actor: idle only; skips unless idle_timeout is Ready with no print
        # printing, paused, or active, and waits while the G-code lock, a
        # manual probe, a Box flow, a tool change, or a slot motor is
        # busy.
        self.timer = self.reactor.register_timer(self._check)

    def _saved_minutes(self):
        variables = saved_variables(self.printer)
        value = variables.get(MINUTES_VARIABLE, DEFAULT_MINUTES)
        try:
            minutes = float(value)
        except (TypeError, ValueError):
            minutes = -1.
        if minutes not in MINUTE_CHOICES:
            logging.info("vo_motors_off: %s=%r is not 0, 5, 10, 30, or 60;"
                         " using %g", MINUTES_VARIABLE, value,
                         DEFAULT_MINUTES)
            return DEFAULT_MINUTES
        return minutes

    def _idle_ready(self, print_time):
        if self.timer is None:
            return
        self.minutes = self._saved_minutes()
        if not self.minutes:
            self.reactor.update_timer(self.timer, self.reactor.NEVER)
            return
        self.reactor.update_timer(
            self.timer, self.reactor.monotonic() + self.minutes * 60.)

    def _printing(self, print_time):
        if self.timer is not None:
            self.reactor.update_timer(self.timer, self.reactor.NEVER)

    def _busy(self, eventtime):
        """Whether something may still need the motors on shortly."""
        if self.gcode.get_mutex().test():
            return True
        if status_of(self.printer, "manual_probe", eventtime).get("is_active"):
            return True
        motion = status_of(self.printer, "vo_box_motion", eventtime)
        task = motion.get("task")
        if motion.get("busy") or motion.get("tool_change") \
                or hasattr(task, "get") and task.get("flow_id") is not None:
            return True
        if status_of(self.printer, "vo_box_spool_roll",
                     eventtime).get("rolling"):
            return True
        if status_of(self.printer, "vo_box_spare_slots",
                     eventtime).get("moving"):
            return True
        lubricate = self.printer.lookup_object("vo_lubricate", None)
        if lubricate is not None and lubricate.holding(eventtime):
            return True
        for _, obj in self.printer.lookup_objects("box_stepper"):
            stepper = getattr(obj, "stepper", None)
            end = getattr(obj, "next_cmd_time", 0.)
            if stepper is None or not isinstance(end, (int, float)):
                continue
            if stepper.get_mcu().estimated_print_time(eventtime) < end:
                return True
        return False

    def _check(self, eventtime):
        if self.printer.is_shutdown():
            return self.reactor.NEVER
        # Printing means something ran since; Idle means QIDI's idle timeout
        # has run, and its M84 with it. Both wait for the next Ready.
        idle = status_of(self.printer, "idle_timeout", eventtime)
        if idle.get("state") != "Ready" \
                or print_active(self.printer) or paused(self.printer):
            return self.reactor.NEVER
        steppers = status_of(self.printer, "stepper_enable",
                             eventtime).get("steppers")
        if not hasattr(steppers, "values") or not any(steppers.values()):
            return self.reactor.NEVER
        if self._busy(eventtime):
            return eventtime + RETRY_TIME
        minutes = self.minutes
        logging.info("vo_motors_off: idle for %g minutes, motors off",
                     minutes)
        try:
            # M84 through G-code, so QIDI's homed flag on the Plus 5 and
            # Smart 5 is cleared as with any other motors off.
            self.gcode.run_script("M84")
        except Exception:
            logging.exception("vo_motors_off: M84 failed")
            return eventtime + RETRY_TIME
        self.gcode.respond_info(
            "Motors off after %g minutes with nothing running." % (minutes,))
        return self.reactor.NEVER

    def get_status(self, eventtime):
        # Klipper lists only objects with a status, and Valve Oil UI and the
        # VO screen show the setting only when this module is listed.
        return {}


def load_config(config):
    return MotorsOff(config)
