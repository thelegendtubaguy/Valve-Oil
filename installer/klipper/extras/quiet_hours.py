# Quiet hours for Valve Oil.
#
# Between two hours of the printer's clock, every night, the printer runs
# quieter (issue #782):
#
# - A running print moves at a share of its speed and acceleration. Moves
#   that go along X or Y run at that share of the speed they ask for, through
#   a move transform installed when Klipper connects. A move along Z or E
#   alone, such as a retract, a purge, or a Box load, keeps its speed. The
#   toolhead's acceleration is that share of the acceleration the print last
#   asked for, and a print's M204 or SET_VELOCITY_LIMIT ACCEL keeps it there.
#   M220's speed factor is the operator's own and isn't changed. Outside a
#   running print, as while paused, nothing is slowed, so calibrations and
#   jogs move as they always do.
# - The exhaust fan (M106 P3) runs no faster than a limit.
#   vo_chamber_exhaust_guard's _VO_EXHAUST_FAN asks exhaust_speed() for each
#   speed, and a faster one set some other way is brought down within a
#   second.
# - The chamber light and the RGB light go off, except during a print with
#   timelapse on, whose frames need them. vo_load_alert doesn't light the RGB
#   light meanwhile. The operator can still turn a light on.
# - The beeper stays silent: vo_beeper asks beeper_muted() for every note.
#
# When quiet hours end, or a print stops running, each is put back as it was,
# unless something changed it meanwhile: the acceleration the print asked
# for, the exhaust fan's last asked speed, and each light that was on.
#
# Saved variables:
#   vo_quiet_hours          1 turns quiet hours on, 0 (default) off
#   vo_quiet_hours_start    the hour they start, 0-23 (default 22)
#   vo_quiet_hours_end      the hour they end, 0-23 (default 8); the same as
#                           the start is no window
#   vo_quiet_hours_speed    a print's speed and acceleration, 50-100%
#                           (default 75)
#   vo_quiet_hours_exhaust  the exhaust fan's limit, 0-100% (default 50)
#   vo_quiet_hours_lights   1 (default) keeps the lights off, 0 doesn't
#   vo_quiet_hours_beeper   1 (default) silences the beeper, 0 doesn't

import logging
import time

CHECK = 1.0
# How often the printer's time zone is read again, as the update window or
# the operator can change it while Klipper runs.
ZONE_EVERY = 60.0
TRUE_WORDS = ("1", "true", "yes", "on", "enable", "enabled")
SETTINGS = {
    # name: (default, low, high)
    "vo_quiet_hours": (0, 0, 1),
    "vo_quiet_hours_start": (22, 0, 23),
    "vo_quiet_hours_end": (8, 0, 23),
    "vo_quiet_hours_speed": (75, 50, 100),
    "vo_quiet_hours_exhaust": (50, 0, 100),
    "vo_quiet_hours_lights": (1, 0, 1),
    "vo_quiet_hours_beeper": (1, 0, 1),
}
SWITCHES = ("vo_quiet_hours", "vo_quiet_hours_lights",
            "vo_quiet_hours_beeper")
HOURS = ("vo_quiet_hours_start", "vo_quiet_hours_end")
FAN = "chamber_circulation_fan"
CASELIGHT = "caselight"
RGB = "neopixel RGB"
RGB_MACRO = "gcode_macro VO_LIGHT_EFFECT"
TIMELAPSE = "gcode_macro TIMELAPSE_TAKE_FRAME"
# Speeds this close count as the same; a fan's speed is a PWM share.
SAME = 0.005


def read_setting(variables, name):
    """A saved setting as an int, read as Valve Oil UI reads it: a switch
    from its words or number, an hour only as a whole number in range, a
    percent clamped to its range; anything else is the default."""
    default, low, high = SETTINGS[name]
    raw = variables.get(name)
    if raw is None:
        return default
    if name in SWITCHES:
        if isinstance(raw, str):
            return 1 if raw.strip().lower() in TRUE_WORDS else 0
        try:
            return 1 if float(raw) != 0 else 0
        except (TypeError, ValueError):
            return default
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    if value != value:
        return default
    if name in HOURS:
        if value != int(value) or not low <= value <= high:
            return default
        return int(value)
    return int(round(min(max(value, low), high)))


def local_hour():
    """The hour on the printer's clock, in its time zone."""
    return time.localtime().tm_hour


def in_window(hour, start, end):
    """Whether hour is inside the window from start to end, across midnight
    when end is earlier. The same start and end is no window."""
    if start == end:
        return False
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


class QuietHours:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.toolhead = self.print_stats = None
        self.next_transform = None
        # The share of its speed a move along X or Y runs at; 1 outside.
        self.scale = 1.
        self.zone_at = 0.
        self.local_hour = local_hour
        self.active = False
        self.slowing = False
        self.dark = None
        self.muted = False
        self.speed = SETTINGS["vo_quiet_hours_speed"][0]
        self.status = self._status()
        # While slowing: the acceleration the print asked for, and the one
        # set in its place.
        self.accel_asked = self.accel_set = None
        # While the exhaust is limited: the speed it was last asked for, and
        # the limit set in its place, or None while it ran under the limit.
        self.exhaust_asked = self.exhaust_set = None
        self.originals = {}
        self.printer.register_event_handler("klippy:connect", self._connect)
        self.printer.register_event_handler("klippy:ready", self._ready)

    # ------------------------------------------------------------- set up
    def _connect(self):
        self.toolhead = self.printer.lookup_object("toolhead")
        gcode_move = self.printer.lookup_object("gcode_move", None)
        if gcode_move is not None:
            # Every move transform registers before Klipper connects, or
            # forces its way in later above this one, as exclude_object
            # does, so this one stays in the chain.
            self.next_transform = gcode_move.set_move_transform(
                self, force=True)
        for name in ("SET_VELOCITY_LIMIT", "M204"):
            original = self.gcode.register_command(name, None)
            if original is None:
                logging.info("vo_quiet_hours: %s not found", name)
                continue
            self.originals[name] = original
            handler = (self.cmd_SET_VELOCITY_LIMIT
                       if name == "SET_VELOCITY_LIMIT" else self.cmd_M204)
            self.gcode.register_command(
                name, handler, desc=self.gcode.gcode_help.get(name))

    def _ready(self):
        self.print_stats = self.printer.lookup_object("print_stats", None)
        # vo-actor: the clock entering or leaving quiet hours, a print
        # starting or stopping inside them, or their settings changing;
        # changes only the toolhead's acceleration, the share of speed
        # moves run at, the exhaust fan, the chamber and RGB lights, and
        # whether the beeper sounds. It moves nothing itself.
        self.reactor.register_timer(self._tick, self.reactor.NOW)

    # ---------------------------------------------------------- transform
    def get_position(self):
        return self.next_transform.get_position()

    def move(self, newpos, speed):
        scale = self.scale
        if scale != 1.:
            pos = self.toolhead.commanded_pos
            if newpos[0] != pos[0] or newpos[1] != pos[1]:
                speed *= scale
        self.next_transform.move(newpos, speed)

    # ------------------------------------------------------- acceleration
    def cmd_SET_VELOCITY_LIMIT(self, gcmd):
        self.originals["SET_VELOCITY_LIMIT"](gcmd)
        self._asked_accel(gcmd.get_float("ACCEL", None, above=0.))

    def cmd_M204(self, gcmd):
        self.originals["M204"](gcmd)
        asked = gcmd.get_float("S", None, above=0.)
        if asked is None:
            p = gcmd.get_float("P", None, above=0.)
            t = gcmd.get_float("T", None, above=0.)
            asked = None if p is None or t is None else min(p, t)
        self._asked_accel(asked)

    def _asked_accel(self, asked):
        """Takes the acceleration a command asked for while slowing, as the
        toolhead's own limit left it, and sets the share of it."""
        if self.accel_asked is None or asked is None:
            return
        accel = self.toolhead.max_accel
        # Unchanged: the command asked for the share already set.
        self.accel_asked = accel if accel != self.accel_set else asked
        self._set_accel(self.accel_asked * self.speed / 100.)

    def _set_accel(self, accel):
        toolhead = self.toolhead
        toolhead.set_max_velocities(None, accel, None, None)
        self.accel_set = toolhead.max_accel

    def _slow(self, slowing):
        if slowing:
            if self.accel_asked is None:
                self.accel_asked = self.toolhead.max_accel
            self._set_accel(self.accel_asked * self.speed / 100.)
            self.scale = self.speed / 100.
            return
        self.scale = 1.
        asked, self.accel_asked = self.accel_asked, None
        if asked is not None and self.toolhead.max_accel == self.accel_set:
            self._set_accel(asked)
        self.accel_set = None

    # -------------------------------------------------------- exhaust fan
    def _limit(self):
        variables = self._variables()
        return read_setting(variables, "vo_quiet_hours_exhaust") / 100.

    def exhaust_speed(self, speed):
        """The speed the exhaust fan runs at for one asked of M106 P3."""
        if not self.active:
            return speed
        self.exhaust_asked = speed
        limit = self._limit()
        if speed > limit + SAME:
            self.exhaust_set = limit
            return limit
        self.exhaust_set = None
        return speed

    def _fan_speed(self, eventtime):
        fan = self.printer.lookup_object("fan_generic " + FAN, None)
        if fan is None:
            return None
        return fan.get_status(eventtime).get("speed", 0.)

    def _hold_exhaust(self, eventtime):
        speed = self._fan_speed(eventtime)
        if speed is None:
            return
        limit = self._limit()
        if speed > limit + SAME:
            self.exhaust_asked = max(speed, self.exhaust_asked or 0.)
            self.exhaust_set = limit
            self._run("SET_FAN_SPEED FAN=%s SPEED=%.3f" % (FAN, limit))

    def _free_exhaust(self, eventtime):
        asked, limit = self.exhaust_asked, self.exhaust_set
        self.exhaust_asked = self.exhaust_set = None
        speed = self._fan_speed(eventtime)
        if speed is None or asked is None or limit is None:
            return
        if abs(speed - limit) <= SAME and asked > limit + SAME:
            self._run("SET_FAN_SPEED FAN=%s SPEED=%.3f" % (FAN, asked))

    # ------------------------------------------------------------- lights
    def _caselight(self):
        return self.printer.lookup_object("output_pin " + CASELIGHT, None)

    def _rgb_effect(self):
        """VO_LIGHT_EFFECT's effect, or None without the RGB light (the Q2)."""
        macro = self.printer.lookup_object(RGB_MACRO, None)
        if macro is None or self.printer.lookup_object(RGB, None) is None:
            return None
        return (getattr(macro, "variables", None) or {}).get("effect")

    def _timelapse(self):
        macro = self.printer.lookup_object(TIMELAPSE, None)
        variables = getattr(macro, "variables", None) or {}
        return variables.get("enable") is True

    def _lights_off(self, eventtime):
        pin = self._caselight()
        value = pin.get_status(eventtime).get("value", 0.) if pin else 0.
        effect = self._rgb_effect()
        self.dark = {"caselight": value, "rgb": effect}
        if value > 0.:
            self._run("SET_PIN PIN=%s VALUE=0" % CASELIGHT)
        if effect not in (None, "off"):
            self._run("VO_LIGHT_EFFECT EFFECT=off")
        logging.info("vo_quiet_hours: lights off")

    def _lights_back(self, eventtime):
        dark, self.dark = self.dark, None
        pin = self._caselight()
        if pin is not None and dark["caselight"] > 0. \
                and pin.get_status(eventtime).get("value", 0.) == 0.:
            self._run("SET_PIN PIN=%s VALUE=%.3f" % (
                CASELIGHT, dark["caselight"] * getattr(pin, "scale", 1.)))
        if dark["rgb"] not in (None, "off") and self._rgb_effect() == "off":
            self._run("VO_LIGHT_EFFECT EFFECT=on")
        logging.info("vo_quiet_hours: lights back")

    def lights_dark(self):
        """Whether the lights are kept off now."""
        return self.dark is not None

    # ------------------------------------------------------------- beeper
    def beeper_muted(self):
        return self.muted

    # -------------------------------------------------------------- timer
    def _variables(self):
        return getattr(self.printer.lookup_object("save_variables", None),
                       "allVariables", None) or {}

    def _hour(self, eventtime):
        if eventtime >= self.zone_at:
            self.zone_at = eventtime + ZONE_EVERY
            try:
                time.tzset()
            except AttributeError:
                pass
        return self.local_hour()

    def _print_state(self, eventtime):
        if self.print_stats is None:
            return None
        return self.print_stats.get_status(eventtime).get("state")

    def _tick(self, eventtime):
        if self.printer.is_shutdown():
            return self.reactor.NEVER
        try:
            self._update(eventtime)
        except Exception:
            logging.exception("vo_quiet_hours: update failed")
        return eventtime + CHECK

    def _update(self, eventtime):
        variables = self._variables()
        setting = lambda name: read_setting(variables, name)
        active = bool(setting("vo_quiet_hours")) and in_window(
            self._hour(eventtime), setting("vo_quiet_hours_start"),
            setting("vo_quiet_hours_end"))
        state = self._print_state(eventtime)
        speed = setting("vo_quiet_hours_speed")
        slowing = active and state == "printing" and speed < 100
        if slowing != self.slowing or (slowing and speed != self.speed):
            self.speed = speed
            self._slow(slowing)
            logging.info("vo_quiet_hours: print %s", "at %d%%" % speed
                         if slowing else "back to full speed")
        self.speed = speed
        self.slowing = slowing
        if active != self.active:
            logging.info("vo_quiet_hours: %s", "started" if active
                         else "ended")
        if active:
            self.active = True
            self._hold_exhaust(eventtime)
        elif self.active:
            self.active = False
            self._free_exhaust(eventtime)
        dark = active and bool(setting("vo_quiet_hours_lights")) and not (
            state in ("printing", "paused") and self._timelapse())
        if dark and self.dark is None:
            self._lights_off(eventtime)
        elif not dark and self.dark is not None:
            self._lights_back(eventtime)
        self.muted = active and bool(setting("vo_quiet_hours_beeper"))
        status = self._status()
        if status != self.status:
            self.status = status

    def _run(self, script):
        try:
            self.gcode.run_script(script)
        except Exception:
            logging.exception("vo_quiet_hours: %s failed", script)

    def _status(self):
        return {"active": self.active, "slowing": self.slowing,
                "speed": self.speed}

    def get_status(self, eventtime=None):
        return self.status


def load_config(config):
    return QuietHours(config)
