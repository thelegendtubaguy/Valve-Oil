# Oiling the X and Y rods and greasing the Z screws for Valve Oil.
#
#   VO_LUBRICATE JOB=<rods|screws>             gets the printer ready
#   VO_LUBRICATE JOB=rods MOVE=spread          spreads the oil
#   VO_LUBRICATE JOB=screws MOVE=<down|up>     moves the bed to that end
#   VO_LUBRICATE_RECORD JOB=<rods|screws>      records it as done now
#                       [UNDO=1] [SKIP=1] [EVERY=<days, 0 for never>]
#
# Getting ready homes what isn't homed (X and Y together, then Z), moves the
# toolhead to the waste chute and leaves it where a finished load does, and
# only then moves the bed: up to BED_TOP for the screws, down to the middle of
# its travel for the rods unless it's lower. The operator then reaches the
# rods or screws, and each further move takes its own command. Those are
# refused unless the printer is ready for that job and the move comes next,
# so one sent twice, as from two screens, doesn't run again after the first
# with someone's hands in the printer.
#
# The sweeps stay in front of the area behind the bed, where the toolhead
# fits only between narrow limits, and off the cutter's side of the bed,
# where a toolhead that moves along Y meets the cutter's lever. Both come from
# the printer's profile, as does the bed's centre they cross.
#
# A sweep or a bed move is sent in pieces that each end at rest, about half
# a second ahead of the printer, so vo_lubricate/stop ends it within a second.
# A home or a move to the chute runs to its end first. The endpoint doesn't
# take the G-code lock, which the running command holds.
#
# While the printer is ready the motors stay on, for READY_TIME after the last
# move (vo_motors_off asks holding()). Otherwise they'd turn off after 5
# minutes, less than greasing takes, and the next move would have to home Z
# again, with the nozzle against the plate.
#
# The rods are done once the sweeps finish, and the screws once the bed has
# gone down and come back up. The dates are saved in vo_lubrication and kept
# through restarts and updates. A job is due once its days have passed since
# it was last done or skipped, and a print has started since it was last
# done, so an idle printer has nothing due. One never recorded counts from
# when this module first ran with the clock set.

import logging
import time

VARIABLE = "vo_lubrication"
JOBS = ("rods", "screws")
# What Valve Oil UI and the VO screen offer, days; 0 never reminds.
CHOICES = {"rods": (0, 14, 28, 60), "screws": (0, 30, 60, 90)}
# The long end of the intervals QIDI's maintenance pages give.
DEFAULT_DAYS = {"rods": 28, "screws": 90}
DAY = 24 * 3600.
# A clock that reads earlier hasn't been set since the printer started.
CLOCK_SET = 1.78e9
READY_TIME = 30 * 60.
# X and Y home at this speed on every printer, mm/s.
SWEEP_SPEED = 50.
SWEEPS = 4
# The bed's highest, and how far above the end of its travel its lowest is.
BED_TOP = 5.
BED_BOTTOM_MARGIN = 10.
# How far clear_area stays from the cutter's side, an end of an axis, and the
# area behind the bed, mm.
CUTTER_MARGIN = 5.
END_MARGIN = 10.
REAR_MARGIN = 5.
# How long one piece of a move takes, and how far ahead pieces are queued.
PIECE_TIME = .4
AHEAD = .5
# print_stats states a print leaves when it starts.
IDLE = ("standby", "complete", "cancelled", "error")
STARTED = ("printing", "extracting")


class Stopped(Exception):
    pass


def clear_area(profile, low, high):
    """((lowest X, highest X), (lowest Y, highest Y)) where the toolhead meets
    nothing, from _vo_printer's variables and the ends of the axes. Timelapse
    pictures park in it too (vo_pause_timeout)."""
    guard = float(profile["cutter_guard_x"])
    x = [low[0] + END_MARGIN, high[0] - END_MARGIN]
    if float(profile["cutter_side"]) > 0:
        x[0] = guard + CUTTER_MARGIN
    else:
        x[1] = guard - CUTTER_MARGIN
    return tuple(x), (low[1] + END_MARGIN,
                      float(profile["rear_window_y"]) - REAR_MARGIN)


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _dates(value):
    """A job's saved dates, with anything unreadable left out."""
    value = value if isinstance(value, dict) else {}
    dates = {name: value[name] if _number(value.get(name)) else None
             for name in ("done", "skipped")}
    dates["printed"] = value.get("printed") is True
    return dates


def _job(name, value):
    job = _dates(value)
    value = value if isinstance(value, dict) else {}
    days = value.get("days")
    job["days"] = days if days in CHOICES[name] and _number(days) \
        else DEFAULT_DAYS[name]
    before = value.get("before")
    job["before"] = _dates(before) if isinstance(before, dict) else None
    return job


class Lubricate:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.since = None
        self.jobs = {name: _job(name, None) for name in JOBS}
        # The job the printer is ready for, until when, and its next move.
        self.ready = self.next = None
        self.ready_until = 0.
        # The job and move that run, and whether the operator stopped them.
        self.job = self.moving = None
        self.stopping = False
        # The stretch of each axis the running job has covered.
        self.covered = {}
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.register_event_handler("klippy:shutdown", self._unready)
        self.printer.register_event_handler("stepper_enable:motor_off",
                                            self._unready)
        self.printer.register_event_handler(
            "print_stats:printer_stats_changed", self._print_state)
        self.printer.lookup_object("webhooks").register_endpoint(
            "vo_lubricate/stop", self._handle_stop)
        self.gcode.register_command("VO_LUBRICATE", self.cmd_VO_LUBRICATE,
                                    desc=self.cmd_VO_LUBRICATE_help)
        self.gcode.register_command("VO_LUBRICATE_RECORD",
                                    self.cmd_VO_LUBRICATE_RECORD,
                                    desc=self.cmd_VO_LUBRICATE_RECORD_help)

    # ------------------------------------------------------------ the dates
    def _ready(self):
        save_vars = self.printer.lookup_object("save_variables", None)
        saved = (getattr(save_vars, "allVariables", None) or {}).get(VARIABLE)
        saved = saved if isinstance(saved, dict) else {}
        self.since = saved["since"] if _number(saved.get("since")) else None
        self.jobs = {name: _job(name, saved.get(name)) for name in JOBS}
        self._start_counting()

    def _start_counting(self):
        if self.since is None and time.time() > CLOCK_SET:
            self.since = round(time.time())
            self._save()

    def _save(self):
        save_vars = self.printer.lookup_object("save_variables", None)
        if save_vars is None:
            return
        value = dict(self.jobs, since=self.since)
        save_vars.cmd_SAVE_VARIABLE(self.gcode.create_gcode_command(
            "SAVE_VARIABLE", "SAVE_VARIABLE",
            {"VARIABLE": VARIABLE, "VALUE": repr(value)}))

    def _print_state(self, old, new):
        if new not in STARTED or old not in IDLE:
            return
        self._unready()
        try:
            self._start_counting()
            if not all(job["printed"] for job in self.jobs.values()):
                for job in self.jobs.values():
                    job["printed"] = True
                self._save()
        except Exception:
            # Only a reminder is lost, and never a print.
            logging.exception("vo_lubricate: noting a print start")

    def _due(self, job, now):
        start = max(job["done"] or self.since or now, job["skipped"] or 0.)
        return bool(job["days"] and job["printed"]
                    and now >= start + job["days"] * DAY)

    def _record(self, name):
        job = self.jobs[name]
        before = {key: job[key] for key in ("done", "skipped", "printed")}
        job.update(done=round(time.time()), skipped=None, printed=False,
                   before=before)
        self._save()
        logging.info("vo_lubricate: %s recorded", name)

    # ------------------------------------------------------------ the state
    def _unready(self, *args):
        self.ready = self.next = None

    def _set_ready(self, job, move):
        self.ready, self.next = job, move
        self.ready_until = self.reactor.monotonic() + READY_TIME

    def _is_ready(self, eventtime):
        return self.ready is not None and eventtime < self.ready_until

    def holding(self, eventtime):
        """Whether the motors have to stay on for the operator's next move."""
        return self._is_ready(eventtime)

    def get_status(self, eventtime):
        now = time.time()
        ready = self._is_ready(eventtime)
        status = {
            "job": self.job or (self.ready if ready else None),
            "moving": self.moving,
            "stopping": self.stopping,
            "next": self.next if ready else None,
            "covered": {axis: list(self.covered[axis])
                        if axis in self.covered else None for axis in "xyz"},
        }
        for name, job in self.jobs.items():
            status[name] = {
                "done": job["done"], "days": job["days"],
                "due": self._due(job, now),
                "undo": job["before"] is not None and job["done"] is not None
                and 0. <= now - job["done"] < DAY}
        return status

    def _handle_stop(self, web_request):
        running = self.moving is not None
        if running:
            self.stopping = True
        web_request.send({"stopping": running})

    # ---------------------------------------------------------- the commands
    def _job_name(self, gcmd):
        name = gcmd.get("JOB", "").strip().lower()
        if name not in JOBS:
            raise gcmd.error("JOB must be rods or screws.")
        return name

    cmd_VO_LUBRICATE_RECORD_help = (
        "Record the rods as oiled or the screws as greased: JOB=<rods|screws>"
        " [UNDO=1] [SKIP=1] [EVERY=<days>]")

    def cmd_VO_LUBRICATE_RECORD(self, gcmd):
        name = self._job_name(gcmd)
        job = self.jobs[name]
        days = gcmd.get_int("EVERY", None)
        if days is not None:
            if days not in CHOICES[name]:
                raise gcmd.error("EVERY must be %s." % (", ".join(
                    str(choice) for choice in CHOICES[name]),))
            job["days"] = days
            self._save()
        elif gcmd.get_int("UNDO", 0):
            if job["before"] is None:
                raise gcmd.error("There is nothing to undo.")
            before = job["before"]
            # A print that started since still counts.
            before["printed"] = before["printed"] or job["printed"]
            job.update(before, before=None)
            self._save()
        elif gcmd.get_int("SKIP", 0):
            job["skipped"] = round(time.time())
            self._save()
        else:
            self._record(name)
            self._unready()

    cmd_VO_LUBRICATE_help = (
        "Get ready to oil the rods or grease the screws, or make the job's "
        "next move: JOB=<rods|screws> [MOVE=<spread|down|up>]")

    def cmd_VO_LUBRICATE(self, gcmd):
        job = self._job_name(gcmd)
        move = gcmd.get("MOVE", "").strip().lower()
        if move not in (("", "spread") if job == "rods"
                        else ("", "down", "up")):
            raise gcmd.error("MOVE must be spread for the rods, and down or "
                             "up for the screws.")
        blocker = self._blocker()
        if blocker:
            raise gcmd.error("The printer can't move for this while %s."
                             % (blocker,))
        now = self.reactor.monotonic()
        ready = self._is_ready(now) and self.ready == job and self._homed()
        if move and not (ready and self.next == move):
            raise gcmd.error(
                "The printer isn't ready for that. Send VO_LUBRICATE JOB=%s "
                "first%s." % (job, " and MOVE=down before MOVE=up"
                              if move == "up" else ""))
        if not move and ready:
            return
        self.job, self.moving, self.stopping = job, move or "ready", False
        try:
            if not move:
                self._get_ready(job)
            elif move == "spread":
                self._spread()
            else:
                self._move_bed(move)
        except Stopped:
            gcmd.respond_info("Stopped.")
        except Exception:
            self._unready()
            raise
        finally:
            self.job = self.moving = None
            self.stopping = False
            if self.ready is not None:
                self.ready_until = self.reactor.monotonic() + READY_TIME

    def _status(self, name):
        obj = self.printer.lookup_object(name, None)
        if obj is None or not hasattr(obj, "get_status"):
            return {}
        status = obj.get_status(self.reactor.monotonic())
        return status if hasattr(status, "get") else {}

    def _blocker(self):
        """Why nothing may move now, or None."""
        sdcard = self.printer.lookup_object("virtual_sdcard", None)
        if self._status("print_stats").get("state") in ("printing", "paused") \
                or getattr(self.printer.lookup_object("pause_resume", None),
                           "is_paused", False) \
                or (sdcard is not None and sdcard.is_active()):
            return "a print is printing or paused"
        dry = self.printer.lookup_object("vo_bed_dry", None)
        if dry is not None and dry.drying():
            return "filament dries on the bed"
        motion = self._status("vo_box_motion")
        task = motion.get("task")
        if motion.get("busy") or motion.get("tool_change") \
                or hasattr(task, "get") and task.get("flow_id") is not None:
            return "a QIDI Box flow runs or waits"
        return None

    # ------------------------------------------------------------- the moves
    def _profile(self):
        return self.printer.lookup_object("gcode_macro _vo_printer").variables

    def _homed(self):
        """Whether every axis is where Klipper says. A stopped home can leave
        made-up positions that Klipper still counts as homed."""
        return set("xyz") <= set(self._status("toolhead")["homed_axes"]) \
            and not self._profile().get("homing_positions_unknown")

    def _check_stop(self):
        if self.printer.is_shutdown():
            raise self.printer.command_error("Klipper has stopped.")
        if self.stopping:
            raise Stopped()

    def _script(self, *lines):
        self._check_stop()
        self.gcode.run_script_from_command("\n".join(lines))
        self._check_stop()

    def _go(self, toolhead, axis, end, speed):
        """Moves one axis to END in pieces, each ending at rest, waiting so
        no more than AHEAD of them is queued."""
        index = "xyz".index(axis)
        start = position = toolhead.get_position()[index]
        covered = self.covered.setdefault(axis, [start, start])
        step = PIECE_TIME * speed
        while position != end:
            self._check_stop()
            now = self.reactor.monotonic()
            print_time, estimated, _ = toolhead.check_busy(now)
            ahead = print_time - estimated
            if ahead > AHEAD:
                self.reactor.pause(now + ahead - AHEAD)
                continue
            left = end - position
            position = end if abs(left) <= step \
                else position + (step if left > 0. else -step)
            target = [None, None, None]
            target[index] = position
            toolhead.manual_move(target, speed)
            # Plans the piece to its end now rather than with the next one.
            toolhead.get_last_move_time()
            covered[0] = min(covered[0], position)
            covered[1] = max(covered[1], position)

    def _bed_speed(self):
        km = self.printer.lookup_object("gcode_macro _km_globals", None)
        return float(getattr(km, "variables", {}).get(
            "travel_speed_z", 480.)) / 60.

    def _get_ready(self, job):
        toolhead = self.printer.lookup_object("toolhead")
        self._unready()
        self.covered = {}
        homed = self._status("toolhead")["homed_axes"]
        if self._profile().get("homing_positions_unknown"):
            homed = ""
        if "x" not in homed or "y" not in homed:
            self._script("G28 X Y")
        if "z" not in homed:
            self._script("G28 Z")
        speed = self._bed_speed()
        z = toolhead.get_position()[2]
        if z < BED_TOP:
            self._go(toolhead, "z", BED_TOP, speed)
        self._script("_VO_CHUTE_APPROACH", "_VO_PARK_CLEAR_OF_CHUTE", "M400")
        lowest = self._bed_bottom()
        if job == "screws":
            self._go(toolhead, "z", BED_TOP, speed)
        else:
            middle = lowest / 2.
            if toolhead.get_position()[2] < middle:
                self._go(toolhead, "z", middle, speed)
        toolhead.wait_moves()
        self.covered = {}
        self._set_ready(job, "spread" if job == "rods" else "down")

    def _bed_bottom(self):
        return self._status("toolhead")["axis_maximum"][2] - BED_BOTTOM_MARGIN

    def _move_bed(self, move):
        toolhead = self.printer.lookup_object("toolhead")
        self._go(toolhead, "z",
                 self._bed_bottom() if move == "down" else BED_TOP,
                 self._bed_speed())
        toolhead.wait_moves()
        self._check_stop()
        if move == "down":
            self._set_ready("screws", "up")
        else:
            self._record("screws")
            self._unready()

    def _sweeps(self):
        status = self._status("toolhead")
        return clear_area(self._profile(), status["axis_minimum"],
                          status["axis_maximum"])

    def _spread(self):
        toolhead = self.printer.lookup_object("toolhead")
        profile = self._profile()
        x, y = self._sweeps()
        self.covered = {}
        self._script("SAVE_GCODE_STATE NAME=vo_lubricate", "G90",
                     "_VO_LEAVE_CHUTE",
                     "RESTORE_GCODE_STATE NAME=vo_lubricate")
        # Along Y first, at the chute's X, to the row X sweeps.
        self._go(toolhead, "y", float(profile["bed_center_y"]), SWEEP_SPEED)
        self.covered = {}
        for _ in range(SWEEPS):
            self._go(toolhead, "x", x[0], SWEEP_SPEED)
            self._go(toolhead, "x", x[1], SWEEP_SPEED)
        self._go(toolhead, "x", float(profile["bed_center_x"]), SWEEP_SPEED)
        for _ in range(SWEEPS):
            self._go(toolhead, "y", y[0], SWEEP_SPEED)
            self._go(toolhead, "y", y[1], SWEEP_SPEED)
        self._script("_VO_CHUTE_APPROACH", "_VO_PARK_CLEAR_OF_CHUTE", "M400")
        self._record("rods")
        self._unready()


def load_config(config):
    return Lubricate(config)
