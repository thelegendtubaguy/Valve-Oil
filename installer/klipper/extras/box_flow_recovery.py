# QIDI Box flow rules for Valve Oil.
#
# vo_box_motion runs the Box flows, and calls these rules from them.
#
# Filament at the Box hub with no slot recorded as loaded, or stopped between
# the hub and the toolhead: hub_slot() says whose it is. That's the slot
# vo_box_loaded_slot recorded at the hub or last_load_slot, or the only slot
# with filament at its inlet. Anything else is no slot, with the reason.
#
# Relative positioning left over from an earlier command, such as G91 from a
# script that stopped with an error before its G90, sent a flow's absolute
# moves off the bed: MOVE_TO_TRASH, which sets no G90, failed with "Move out
# of range" until Klipper restarted. A flow started or retried while no print
# is running or paused switches to absolute positioning first, as G90 does; a
# print keeps its own.
#
# Cold unload and eject: UNLOAD_FILAMENT_CONTROL and EJECT_FILAMENT_CONTROL
# of a Box slot or the external spool, outside a print, run without heating
# the nozzle. That is the default, so QIDI's touchscreen, which never sends
# COLD, unloads cold too; COLD=0 heats, and COLD=1 asks for cold and says why
# when it can't be. Anything run during a print heats, and so does every
# unload without vo_cold_cut. The Max 4's cutter cuts cold filament and the
# extruder sits above it, so the cut and the extruder's pull-back move only
# filament that never enters the hotend.
#
# Homing in a flow: PRINT_END turns the motors off, so the first flow after a
# print that homed every axis would home Z too, probing the middle of the bed
# and landing on a part still on the plate. No flow moves Z, so a G28 inside
# a flow homes only X and Y.
#
# An unload between prints keeps the nozzle 10 mm off the bed. A failed print
# start can leave the nozzle on the part or the bed, and the unload homes X
# and Y and goes to the cutter and the chute at that height, dragging the
# nozzle across them (#565). Before a flow with a cut or unload step starts,
# with no print running or paused, a homed Z below 10 mm goes to 10 mm (or the
# end of its travel). With Z not homed, nothing knows where the bed is, so it
# moves 10 mm down from wherever it is and Z stays not homed; the bed is very
# unlikely to be within 10 mm of the bottom then. A paused print's PAUSE has
# already lifted the nozzle, and a print's own tool changes don't drop it.
#
# Filament caught at the toolhead: an unload pulls the cut filament back with
# the extruder, the slot's motor turning with it, and only starts the Box's
# pull once the toolhead sensor is clear. The first two pulls are its
# pull-back. Once pulls after them add up to EXTRA_PULL_MM with the sensor
# still detecting filament, the next pull is refused and the unload stops with
# an error that says what's wrong: either something holds the filament, at the
# toolhead or in the Box, or Klipper didn't move the extruder for the pulls,
# as inside a cancelled part. Every unload from the toolhead logs both sensors
# before and after, how far the extruder was asked to pull and how far it
# moved, and where the toolhead sensor cleared.
#
# Cancelled parts: Klipper's exclude_object drops every move while the print
# is inside a cancelled part, extruder-only moves included. OrcaSlicer closes
# a part's EXCLUDE_OBJECT_START/END block only when the next part starts, so
# a filament change after a part's last line runs inside that part's block,
# and when that part was cancelled, the cut, the extruder's pull-backs and
# loads, and the purge and wipe were all dropped while the Box motors still
# ran. The print then paused inside the cancelled part, where every move the
# operator made was dropped too. Moves now go through a cancelled part from
# TOOL_CHANGE_START to TOOL_CHANGE_END, during a tool change, and while the
# print is paused; the part's own lines are still dropped. A filament change
# that starts inside a cancelled part first raises the nozzle straight up to
# the height the G-code expects, since the slicer's lift before
# TOOL_CHANGE_START was dropped. The next EXCLUDE_OBJECT_START or
# EXCLUDE_OBJECT_END, or a new print, ends a filament change that never sent
# TOOL_CHANGE_END.
#
# Power-loss resume: QIDI's resume (SDCARD_POWER_OFF_CONTINUES_PINT_FILE)
# cancels the saved cancelled parts again and restarts the file 4 KiB before
# where power was lost, without the EXCLUDE_OBJECT_START of the part it
# restarts inside. Klipper then counted the print as outside every part, and
# a cancelled part printed again, in the air, until its EXCLUDE_OBJECT_END.
# When parts were cancelled, the resume now finds the last part label and
# filament change marker before its restart point, once QIDI has put the
# toolhead back, and starts that part again, so a cancelled one stays
# skipped; a restart inside a filament change lets its moves through as
# above.
#
# QIDI's resume also starts with SET_KINEMATIC_POSITION at the recorded G-code
# position and never homes Z. Its record is written only while printing, so
# after a pause, whose raise and park nothing records, Klipper took the raised
# head to be at the print's height and the print carried on 5 mm up, in the
# air. Valve Oil's print-state recorder also records where the toolhead is,
# while printing and as it moves during a pause (vo_toolhead_position). The
# resume now sets that Z, and lifts to at least it before homing X and Y, so
# the head never moves toward the print unhomed; QIDI's last move then puts
# it at the print's height. A record without the position resumes as QIDI's.
#
# QIDI's resume ran its restore without the G-code lock, so a command sent
# meanwhile ran in the middle of it: G28 failed the restore with "Macro G28
# called recursively", and a park or cancel moved the toolhead while the
# restore set where Klipper takes it to be. The restore now holds the lock,
# and commands wait for it, as they wait between a print's lines. A command
# that already holds the lock and waits for the print to stop, as PAUSE and
# CANCEL_PRINT do, gets the restore without the lock, as before, rather
# than waiting on it for ever.
#
# A restore that fails left the print stopped with its heaters on, since
# QIDI's error path there skips on_error_gcode. It now runs on_error_gcode
# first, as an error in a print line does.
#
# The 4 KiB restart also reran the start G-code, homing and probing over the
# part, when the record was early in the first layer. The record is ahead of
# the nozzle by the moves Klipper had queued, so the restart has to go back
# from it, but not past the first layer's start: once the record is past the
# file's first SET_PRINT_STATS_INFO CURRENT_LAYER line, which the slicer's
# layer-change G-code writes before each layer and without which nothing
# offers the resume, the restart is no earlier than that line. A record
# before it, or a file without one, restarts as QIDI's.
#
# Chute wipes: a Box flow turns the nozzle heater off and then wipes the
# nozzle at the waste chute, with DROP_TRASH after a load's purge and with
# WIPE_NOZZLE_DROP when it ends, with the part fan as it was, off outside a
# print, so the hot nozzle oozed. The part fan now goes to full speed at the
# first wipe, so the ooze sets and breaks off on the wiper, and stays there
# until the flow ends, through its dwells, chute moves, and later wipes. Then
# it goes back to its speed from when the flow started, since a load turns the
# fan off before its wipes. A wipe run on its own puts the fan back to its
# speed from when the wipe started. Between prints, with the nozzle heater off
# and the nozzle still at FAN_OFF_BELOW or hotter, the fan stays at full until
# the nozzle cools below it, as after a cancelled print. A timer checks once a
# second and holds nothing, so print starts, Box flows, and other commands run
# meanwhile. Heating the nozzle or starting a print puts the fan back at once;
# a fan speed set by anything else stays; a Box flow started meanwhile takes
# the cooldown over and puts the fan back when it ends.
#
# QIDI's WIPE_NOZZLE_DROP wipes from where the toolhead is. On the Max 4
# 01.01.07.02 and Plus 5 01.01.02.02 it no longer starts with MOVE_TO_TRASH,
# and the Max 4's first move is G1 Y403 at the toolhead's X, which from the
# cutter at X15 drove into the left motor mount behind the bed. Sent from
# anywhere but the chute with X and Y homed, the toolhead now moves to the
# chute first, the way Valve Oil's moves to the chute go. At the chute it runs
# as QIDI's.

import contextlib
import hashlib
import inspect
import json
import logging
import os
import re

EXTERNAL_SLOT = "slot16"
HUB_SLOT_VARIABLE = "vo_box_hub_slot"
# Steps that take filament out of the toolhead; a flow with one drops the bed
# first between prints.
UNLOAD_STEPS = ("BOX_CUT", "BOX_UNLOAD", "EXT_CUT", "EXT_UNLOAD")
# Before such a flow: the least Z with Z homed, and how far the bed drops with
# Z not homed, mm; and how fast it moves, mm/s.
UNLOAD_MIN_Z = 10.
UNLOAD_BED_DROP = 10.
BED_DROP_SPEED = 8.
# The chute wipes in Box flows, run with the part fan at full speed.
CHUTE_WIPES = ("DROP_TRASH", "WIPE_NOZZLE_DROP")
# The wipe that starts with a move to the chute when the toolhead isn't
# there, how far from _km_globals' park position still counts as there, mm,
# and the move.
WIPE_FROM_CHUTE = "WIPE_NOZZLE_DROP"
CHUTE_TOLERANCE = .5
CHUTE_APPROACH = "_VO_CHUTE_APPROACH"
PART_FAN = "cooling_fan"
# The part fan stays at full after a Box flow between prints until the nozzle
# is below this, °C; the cancel cooldown's fan_off_below in cancel.cfg.
FAN_OFF_BELOW = 170.
COOLDOWN_CHECK = 1.
# The pull-back of an unload from the toolhead is its first two extruder
# pulls. Pulls after them may add up to EXTRA_PULL_MM while the toolhead sensor
# detects filament.
PULLBACK_MOVES = 2
EXTRA_PULL_MM = 20.
TOOLHEAD_SENSOR = "filament_switch_sensor filament_switch_sensor"
RETRACT_LINE = re.compile(r"G1 E-(\d+(?:\.\d+)?) F\d+(?:\.\d+)?$")
# Below this share of the pulls asked for, the extruder counts as not moved.
MOVED_SHARE = .5
# Raising the nozzle out of a cancelled part: a relative move just above the
# G-code's height, which exclude_object makes straight up, then back down.
LIFT_STATE = "_vo_cancelled_part_lift"
LIFT_SCRIPT = ("SAVE_GCODE_STATE NAME=%s\nG91\nG1 Z0.01 F1200\nG1 Z-0.01\n"
               "RESTORE_GCODE_STATE NAME=%s" % (LIFT_STATE, LIFT_STATE))
# Up off the print, then into the chute, keeping the G-code state.
CHUTE_SCRIPT = ("SAVE_GCODE_STATE NAME=vo_resume_chute\n"
                "G91\nG1 Z3 F1200\nG90\n_VO_MOVE_TO_TRASH_MOTION\n"
                "RESTORE_GCODE_STATE NAME=vo_resume_chute")
# SHA-256 of the source, line endings removed, of QIDI's power-loss resume
# methods this was written for: Max 4 01.01.06.05 and 01.01.07.01, Plus 5
# and Smart 5 01.01.02.01.
POWER_LOSS_RESUME = {
    "_set_printer_state_internal":
        "29ac1b6742add751d9afe4ec25ac93487ae9b58d0bc3ebce0f91ef5c0c9bd6ff",
    "cmd_SDCARD_POWER_OFF_CONTINUES_PINT_FILE":
        "b3485fd88961ac598812c08f673d938594739751ff8dc155aab6a125d00fde7f",
}
# The resume record's toolhead position, which Valve Oil's print-state
# recorder writes beside QIDI's fields.
TOOLHEAD_KEY = "vo_toolhead_position"
KINEMATIC_LINE = "SET_KINEMATIC_POSITION "
# Part labels and filament change markers in a print file, and how much of
# the file is read at a time looking back for them.
MARK_LINE = re.compile(
    rb"^[ \t]*(EXCLUDE_OBJECT_START|EXCLUDE_OBJECT_END|TOOL_CHANGE_START|"
    rb"TOOL_CHANGE_END)\b[^\n]*", re.M | re.I)
SCAN_CHUNK = 64 * 1024
# The layer-change line that opens each layer, the first one ending the start
# G-code.
LAYER_LINE = re.compile(
    rb"^[ \t]*SET_PRINT_STATS_INFO\b[^\n;]*\bCURRENT_LAYER=", re.M | re.I)
# While a command holding the G-code lock runs, how often the resume looks
# again, in seconds; the print loop's own wait is 0.05 to 0.1 s.
LOCK_POLL = .05


def _slot_number(slot):
    if isinstance(slot, str) and slot.startswith("slot") \
            and slot[4:].isdigit():
        return int(slot[4:])
    return None


def source_hash(func):
    try:
        source = inspect.getsource(func)
    except (OSError, TypeError):
        return None
    return hashlib.sha256(source.replace("\r", "").encode()).hexdigest()


def marks_before(fd, pos, pause):
    """Read back from byte POS of the print file FD for the last part label
    before it. Returns that label's EXCLUDE_OBJECT_START line, or None when
    it is an EXCLUDE_OBJECT_END or there is none, and whether a filament
    change is open there. A line POS cuts counts as before it: the print
    restarts at its rest, which can't run as a command."""
    if pos <= 0:
        return None, False
    tail = os.pread(fd, SCAN_CHUNK, pos - 1)
    newline = tail.find(b"\n")
    hi = pos - 1 + (newline if newline >= 0 else len(tail))
    carry = b""
    filament_change = None
    while hi > 0:
        lo = max(0, hi - SCAN_CHUNK)
        data = os.pread(fd, hi - lo, lo) + carry
        if lo:
            # The chunk's first line may start in the one before it.
            cut = data.find(b"\n")
            if cut < 0:
                carry, hi = data, lo
                continue
            carry, data = data[:cut], data[cut + 1:]
        for match in reversed(list(MARK_LINE.finditer(data))):
            mark = match.group(1).upper()
            if filament_change is None:
                filament_change = mark == b"TOOL_CHANGE_START"
            if mark == b"EXCLUDE_OBJECT_START":
                return match.group(0).strip().decode("utf-8", "replace"), \
                    filament_change
            if mark == b"EXCLUDE_OBJECT_END":
                return None, filament_change
        hi = lo
        pause()
    return None, bool(filament_change)


def _recorded_file_position(params):
    """The file position the resume record holds, as QIDI's resume reads it,
    or None."""
    try:
        return int(float(params.get("file_position")))
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def first_layer_after(fd, restart, recorded, pause):
    """The byte where the print file FD's first layer-change line starts,
    when that is after RESTART and at or before RECORDED, or None. Only the
    bytes from RESTART are read unless a layer-change line starts there, and
    then only up to the file's first one."""
    if recorded <= restart:
        return None
    window = os.pread(fd, recorded - restart + 1024, restart)
    # A line that starts by RECORDED, not one RESTART cuts.
    if not any(match.start() > 0 and match.start() <= recorded - restart
               and window[match.start() - 1:match.start()] == b"\n"
               for match in LAYER_LINE.finditer(window)):
        return None
    lo, carry = 0, b""
    while lo <= recorded:
        chunk = os.pread(fd, SCAN_CHUNK, lo)
        data = carry + chunk
        base = lo - len(carry)
        # Whole lines only; the last, cut one waits for the next chunk.
        end = data.rfind(b"\n") + 1 if chunk else len(data)
        match = LAYER_LINE.search(data, 0, end)
        if match is not None:
            start = base + match.start()
            return start if restart < start <= recorded else None
        if not chunk:
            return None
        carry, lo = data[end:], lo + len(chunk)
        pause()
    return None


def slot_label(slot):
    """Name a slot the way the QIDI Box card does: slot5 is 2B."""
    number = _slot_number(slot)
    if number is None or number >= 16:
        return "the external spool" if slot == EXTERNAL_SLOT else str(slot)
    return "%d%s" % (number // 4 + 1, "ABCD"[number % 4])


def _mm(value):
    return "%d" % value if value == int(value) else "%.1f" % value


def _add(total, start, end):
    """TOTAL plus START - END, or None once any of them is unknown."""
    if total is None or start is None or end is None:
        return None
    return total + start - end


class _UnloadWatch:
    """What one unload's extruder pulls from the toolhead run through: it adds
    up the pulls, notes where the toolhead sensor cleared, and raises
    stop(watch) instead of a pull once the pulls after the pull-back reach
    EXTRA_PULL_MM with the sensor still detecting filament."""

    def __init__(self, gcode, toolhead_filament, extruder_position,
                 slot_position, stop):
        self._gcode = gcode
        self._toolhead_filament = toolhead_filament
        self._extruder_position = extruder_position
        self._slot_position = slot_position
        self._stop = stop
        self.moves = 0
        self.pullback = 0.
        self.extra = 0.
        # How far the extruder moved back for the pulls; None if unknown.
        self.moved = 0.
        # Where Klipper had the slot's motor at the first pull and after the
        # last script before the toolhead sensor cleared.
        self._slot_start = None
        self._slot_end = None
        self.cleared_at = None

    @property
    def pulled(self):
        return self.pullback + self.extra

    @staticmethod
    def _lines(script):
        return [line.strip() for line in script.split("\n")]

    def _before(self, script):
        if self.moves < PULLBACK_MOVES or self.extra < EXTRA_PULL_MM:
            return
        if any(RETRACT_LINE.match(line) for line in self._lines(script)) \
                and self._toolhead_filament() is True:
            raise self._stop(self)

    def run_script_from_command(self, script):
        self._before(script)
        retract = any(RETRACT_LINE.match(line)
                      for line in self._lines(script))
        start = self._extruder_position()
        if retract and self.moves == 0:
            self._slot_start = self._slot_position()
        self._gcode.run_script_from_command(script)
        if retract:
            self.moved = _add(self.moved, start, self._extruder_position())
        if (retract or self.moves) and self.cleared_at is None:
            self._slot_end = self._slot_position()
        self._after(script)

    @property
    def slot_moved(self):
        """How far Klipper moved the slot's motor during the pulls, in mm
        as the slot counts them; None if unknown."""
        return _add(0., self._slot_end, self._slot_start)

    @property
    def skipped(self):
        """Whether Klipper didn't move the extruder for the pulls."""
        return self.moved is not None and self.pulled > 0. \
            and self.moved < self.pulled * MOVED_SHARE

    def _after(self, script):
        for line in self._lines(script):
            retract = RETRACT_LINE.match(line)
            if retract:
                if self.moves < PULLBACK_MOVES:
                    self.pullback += float(retract.group(1))
                else:
                    self.extra += float(retract.group(1))
                self.moves += 1
            elif line == "M400" and self.cleared_at is None \
                    and self._toolhead_filament() is False:
                self.cleared_at = self.pulled


class _ChuteExit:
    """A move transform from Klipper's ready, so below exclude_object and
    vo_box_motion's tool-change transform: a travel from behind the bed to the bed
    goes straight forward to the bed's rear edge first, as each printer's
    move to the chute arrives, then on. Behind the bed the Plus 5's and
    Smart 5's toolheads fit only around the chute, and toward the right the
    Max 4's cable meets the cable chain's mount; the slicer's straight exit
    from the chute is dropped with the rest of a change between two tools on
    one Box slot, and a travel after a pause or a cancelled part comes from
    wherever the toolhead was. Moves a cancelled part drops never get here.

    Asking the next transform for its position costs Klipper's bed mesh a Z
    lookup, so when only the bed mesh, which changes Z alone, is below, the
    toolhead's Y is checked first and most moves never ask."""

    def __init__(self, gcode_move, rear_y, toolhead=None):
        self.rear_y = rear_y
        self.next_transform = gcode_move.set_move_transform(self, force=True)
        # The toolhead, when its Y is the next transform's.
        self.toolhead = None
        if toolhead is not None and (
                self.next_transform is toolhead
                or type(self.next_transform).__name__ == "BedMesh"):
            self.toolhead = toolhead

    @classmethod
    def install(cls, printer):
        gcode_move = printer.lookup_object("gcode_move", None)
        km = printer.lookup_object("gcode_macro _km_globals", None)
        try:
            rear_y = float(km.variables["print_max"][1])
        except (AttributeError, KeyError, IndexError, TypeError, ValueError):
            logging.info("vo_box_flow_recovery: chute exit not watched: "
                         "_km_globals has no print_max")
            return None
        if gcode_move is None:
            return None
        return cls(gcode_move, rear_y,
                   printer.lookup_object("toolhead", None))

    def get_position(self):
        return self.next_transform.get_position()

    def move(self, newpos, speed):
        toolhead = self.toolhead
        if toolhead is not None \
                and not toolhead.commanded_pos[1] > self.rear_y >= newpos[1]:
            self.next_transform.move(newpos, speed)
            return
        pos = self.next_transform.get_position()
        if pos[1] > self.rear_y >= newpos[1] and newpos[0] != pos[0]:
            # The exit pushes no filament; the move keeps all of its own,
            # such as exclude_object's catch-up after a cancelled part.
            self.next_transform.move(
                [pos[0], self.rear_y] + list(pos[2:]), speed)
        self.next_transform.move(newpos, speed)


class BoxFlowRecovery:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.originals = {}
        # A print's tool change runs.
        self._tool_change = False
        # Box flows running, the part fan speed when the first of them
        # started, and the speed to put back when the last ends, once a wipe
        # has turned the fan up.
        self._fan_scopes = 0
        self._fan_before = None
        self._fan_restore = None
        # After a flow between prints, the fan speed to put back once the
        # nozzle has cooled, and the timer that checks.
        self._cooldown_restore = None
        self._cooldown_timer = None
        # Box flows running, whose G28 homes only X and Y.
        self._flows = 0
        # Klipper's exclude_object.
        self._exclude = None
        # Between TOOL_CHANGE_START and TOOL_CHANGE_END of a print.
        self._filament_change = False
        # The Boxes' feeds counted at the last unload from the toolhead.
        self._feeds_at_unload = 0
        self.printer.register_event_handler("klippy:ready", self._handle_ready)
        # A print starting or a cancel ends a filament change that never got
        # its TOOL_CHANGE_END.
        self.printer.register_event_handler("virtual_sdcard:reset_file",
                                            self.end_filament_change)

    # ----------------------------------------------------------------- setup
    def _handle_ready(self):
        try:
            _ChuteExit.install(self.printer)
        except Exception:
            logging.exception("vo_box_flow_recovery: watching the chute exit "
                              "failed")
        self._feeds_at_unload = self._feeds() or 0
        try:
            self._watch_cancelled_parts()
        except Exception:
            logging.exception("vo_box_flow_recovery: watching cancelled "
                              "parts failed")
        self._wrap_command("G28", self.cmd_G28)
        for name in CHUTE_WIPES:
            self._wrap_command(name, self._chute_wipe(name))
        # vo-actor: a chute wipe's part fan cooldown; puts the fan back only
        # while it is still at full speed, once the nozzle is cool or has a
        # target or a print is printing or paused.
        self._cooldown_timer = self.reactor.register_timer(self._check_cooldown)
        self.gcode.register_command("_VO_CHUTE_FAN_COOLDOWN_END",
                                    self.cmd_CHUTE_FAN_COOLDOWN_END)
        logging.info("vo_box_flow_recovery: active")

    def _wrap_command(self, name, handler):
        original = self.gcode.register_command(name, None)
        if original is None:
            logging.info("vo_box_flow_recovery: %s not found", name)
            return False
        self.originals[name] = original
        self.gcode.register_command(name, handler,
                                    desc=self.gcode.gcode_help.get(name))
        return True

    # ------------------------------------------------------------------ state
    def _print_state(self):
        print_stats = self.printer.lookup_object("print_stats", None)
        if print_stats is None:
            return None
        # The state get_status reports, without building the rest of the
        # status. This runs for each move dropped in a cancelled part.
        state = getattr(print_stats, "state", None)
        if isinstance(state, str):
            return state
        return print_stats.get_status(self.reactor.monotonic()).get("state")

    # ------------------------------------------------- bed drop on unload
    def drop_bed_before(self, steps):
        """Drops the bed before a flow of STEPS when it cuts or unloads and
        no print is running or paused."""
        if not steps or not any(step in UNLOAD_STEPS for step in steps):
            return
        if self._print_state() in ("printing", "paused"):
            return
        self._drop_bed(UNLOAD_MIN_Z, UNLOAD_BED_DROP)

    def _drop_bed(self, min_z, distance):
        """With Z homed, moves the bed down to MIN_Z, or the end of Z's
        travel, when it is higher. With Z not homed, moves it DISTANCE mm
        down from wherever it is, leaving Z not homed."""
        toolhead = self.printer.lookup_object("toolhead")
        kin = toolhead.get_kinematics()
        status = toolhead.get_status(self.reactor.monotonic())
        pos = toolhead.get_position()
        if "z" in status["homed_axes"]:
            target = min(min_z, status["axis_maximum"][2])
            if pos[2] < target:
                toolhead.manual_move([None, None, target], BED_DROP_SPEED)
                logging.info("vo_box_flow_recovery: bed dropped from Z%.2f "
                             "to Z%.2f before the unload", pos[2], target)
            return
        # Z counts as homed for the move only, where Klipper last had it when
        # that leaves room for the move inside the range Klipper checks.
        if callable(getattr(kin, "clear_homing_state", None)):
            clear = lambda: kin.clear_homing_state("z")
        elif callable(getattr(kin, "note_z_not_homed", None)):
            clear = kin.note_z_not_homed
        else:
            raise self.printer.command_error(
                "Unload not run: Z isn't homed and this Klipper can't move "
                "the bed down without homing it. Home Z first.")
        low, high = status["axis_minimum"][2], status["axis_maximum"][2]
        start = max(low, min(pos[2], high - distance))
        toolhead.set_position(pos[:2] + [start] + pos[3:], homing_axes=(2,))
        try:
            toolhead.manual_move([None, None, start + distance],
                                 BED_DROP_SPEED)
        finally:
            clear()
        logging.info("vo_box_flow_recovery: bed dropped %.1f mm before the "
                     "unload, Z not homed", distance)

    def cmd_G28(self, gcmd):
        """G28, which homes only X and Y while a Box flow runs."""
        original = self.originals["G28"]
        params = gcmd.get_command_parameters()
        if not self._flows or "Z" not in params and any(
                axis in params for axis in "XY"):
            return original(gcmd)
        params = dict((key, value) for key, value in params.items()
                      if key != "Z")
        if not any(axis in params for axis in "XY"):
            params.update(X="", Y="")
        line = " ".join(["G28"] + ["%s%s" % (key, value)
                                   for key, value in params.items()])
        logging.info("vo_box_flow_recovery: %s in a Box flow runs as %s",
                     gcmd.get_commandline(), line)
        return original(self.gcode.create_gcode_command("G28", line, params))

    # ------------------------------------------- unload from the toolhead
    def _extruder_position(self):
        """The toolhead's extruder position, which moves only with the
        extruder; None if unknown."""
        toolhead = self.printer.lookup_object("toolhead", None)
        get_position = getattr(toolhead, "get_position", None)
        if not callable(get_position):
            return None
        position = get_position()
        return position[3] if len(position) > 3 else None

    def _slot_position(self, box_stepper):
        """Where Klipper has moved the slot's motor to, in mm; None if
        unknown."""
        stepper = getattr(box_stepper, "stepper", None)
        try:
            return stepper.get_mcu_position() * stepper.get_step_dist()
        except Exception:
            return None

    def _feeds(self):
        """How many feeds the Boxes have started, as vo_box_watch counts
        their `MCB_STATE` 2; None without it."""
        watch = self.printer.lookup_object("vo_box_watch", None)
        boxes = getattr(watch, "boxes", None)
        if not isinstance(boxes, dict):
            return None
        try:
            return sum(box.feeds for box in boxes.values())
        except Exception:
            return None

    def _buffer_switch(self):
        """What the Box buffer switch last told vo_box_motion's feed."""
        feed = getattr(self.printer.lookup_object("vo_box_motion", None),
                       "feed", None)
        return {1: "asking for filament", 0: "full"}.get(
            getattr(feed, "wants", None), "unknown")

    def _toolhead_filament(self):
        """The toolhead sensor: True with filament, None if unknown."""
        sensor = self.printer.lookup_object(TOOLHEAD_SENSOR, None)
        # QIDI's runout helper starts at False but stores the sensor's 0 or 1
        # once it changes.
        present = getattr(getattr(sensor, "runout_helper", None),
                          "filament_present", None)
        return None if present is None else bool(present)

    def _hub_filament(self):
        """The Box hub sensor: True with filament, None if unknown."""
        extras = self.printer.lookup_object("box_extras", None)
        state = getattr(extras, "b_endstop_state", None)
        return None if state is None else not state

    def _log_unload(self, slot, before, watch, outcome):
        def state(value):
            return {True: "filament", False: "clear"}.get(value, "unknown")
        after = (self._toolhead_filament(), self._hub_filament())
        cleared = "" if watch.cleared_at is None else \
            ", cleared after %s mm" % (_mm(watch.cleared_at),)
        def mm(value):
            return "unknown" if value is None \
                else "%s mm" % (_mm(round(value, 1)),)
        feeds = self._feeds()
        if feeds is None or before[2] is None:
            buffer = "unknown"
        else:
            buffer = ("%d feeds before it since the last unload from the "
                      "toolhead, %d during it"
                      % (before[2] - self._feeds_at_unload,
                         feeds - before[2]))
            self._feeds_at_unload = feeds
        logging.info(
            "vo_box_flow_recovery: %s unload from the toolhead: toolhead "
            "sensor %s -> %s%s; hub sensor %s -> %s; extruder pulled back %s "
            "mm, %s of them after its pull-back, and moved %s; slot motor "
            "moved %s during the pulls; Box auto-feed %s, buffer switch %s; %s",
            slot_label(slot), state(before[0]), state(after[0]), cleared,
            state(before[1]), state(after[1]), _mm(watch.pulled), _mm(watch.extra),
            mm(watch.moved), mm(watch.slot_moved), buffer,
            self._buffer_switch(), outcome)

    def _toolhead_stuck(self, slot, watch):
        if watch.skipped:
            part = self._cancelled_part()
            message = (
                "Box unload of %s stopped: Klipper didn't move the extruder "
                "for the %s mm of pull-back the unload asked for%s, so the "
                "toolhead filament sensor still detects filament and the Box "
                "hasn't pulled it. Check that the extruder turns"
                % (slot_label(slot), _mm(watch.pulled),
                   "" if part is None else
                   " because the print is inside %s, a cancelled part, where "
                   "Klipper drops every move" % (part,)))
        else:
            message = (
                "Box unload of %s stopped: the toolhead filament sensor still "
                "detects filament after the extruder pulled it back %s mm, %s "
                "mm more than its %s mm pull-back. Something is holding the "
                "filament, at the toolhead, such as a cutter blade that hasn't "
                "sprung back or a swollen cut end, or in the Box, such as a "
                "slot feeder that won't turn, so the Box hasn't pulled it, and "
                "further pulls would only grind it. Free the filament"
                % (slot_label(slot), _mm(watch.pulled), _mm(watch.extra),
                   _mm(watch.pullback)))
        # A print's tool change says how to resume after the message.
        engine = getattr(self.printer.lookup_object("vo_box_motion", None),
                         "engine", None)
        if not self._tool_change and not getattr(engine, "tool_change",
                                                 False):
            if getattr(engine, "flow", None) is not None:
                message += (", then FLOW_RETRY tries the unload again, or "
                            "FLOW_STOP ends it.")
            else:
                message += ", then unload again."
        logging.warning("vo_box_flow_recovery: %s", message)
        return self.printer.command_error(message)

    # ------------------------------------------------------ cancelled parts
    def _watch_cancelled_parts(self):
        exclude = self.printer.lookup_object("exclude_object", None)
        in_cancelled_part = getattr(exclude, "_test_in_excluded_region", None)
        if not callable(in_cancelled_part):
            logging.info("vo_box_flow_recovery: cancelled parts not "
                         "watched: Klipper's exclude_object not found")
            return
        self._exclude = exclude

        def drops_moves():
            return in_cancelled_part() \
                and not self._moves_through_cancelled_parts()
        exclude._test_in_excluded_region = drops_moves
        for name, handler in (
                ("EXCLUDE_OBJECT_START", self.cmd_EXCLUDE_OBJECT_START),
                ("EXCLUDE_OBJECT_END", self.cmd_EXCLUDE_OBJECT_END)):
            self._wrap_command(name, handler)
        logging.info("vo_box_flow_recovery: moves go through cancelled "
                     "parts during filament changes and pauses")
        self._watch_power_loss_resume()

    def _watch_power_loss_resume(self):
        sdcard = self.printer.lookup_object("virtual_sdcard", None)
        set_state = getattr(sdcard, "_set_printer_state_internal", None)
        if not callable(set_state):
            return
        for name, expected in POWER_LOSS_RESUME.items():
            if source_hash(getattr(type(sdcard), name, None)) != expected:
                logging.info("vo_box_flow_recovery: power-loss resume left "
                             "as QIDI's: its %s differs from the version "
                             "this was written for", name)
                return

        def set_printer_state(*args, **kwargs):
            set_state(*args, **kwargs)
            restore = getattr(sdcard, "_printer_off_power_resume", None)
            if callable(restore) and args:
                self._resume_from_toolhead(restore, args[0])
            if callable(restore):
                recorded = _recorded_file_position(args[0] if args else None)
                sdcard._printer_off_power_resume = \
                    lambda: self._resume_after_power_loss(sdcard, restore,
                                                          recorded)
        set_printer_state.__wrapped__ = set_state
        sdcard._set_printer_state_internal = set_printer_state
        logging.info("vo_box_flow_recovery: power-loss resume keeps "
                     "cancelled parts skipped, holds the G-code lock, ends a "
                     "failed restore with on_error_gcode, and doesn't run "
                     "the start G-code again after the first layer starts")

    def _recorded_toolhead_z(self, params):
        """The toolhead Z the resume record holds, or None without a usable
        one."""
        raw = params.get(TOOLHEAD_KEY) if isinstance(params, dict) else None
        try:
            if isinstance(raw, str):
                raw = json.loads(raw)
            z = float(raw[2])
        except (TypeError, ValueError, IndexError, KeyError):
            return None
        toolhead = self.printer.lookup_object("toolhead")
        status = toolhead.get_status(self.reactor.monotonic())
        low, high = status["axis_minimum"][2], status["axis_maximum"][2]
        if not low <= z <= high:
            logging.info("vo_box_flow_recovery: power-loss resume left as "
                         "QIDI's: the recorded toolhead Z %.3f is outside "
                         "%.3f to %.3f", z, low, high)
            return None
        return z

    def _resume_from_toolhead(self, restore, params):
        """Make QIDI's resume script take the toolhead to be where the record
        says it is, and lift to at least there before homing X and Y."""
        z = self._recorded_toolhead_z(params)
        if z is None:
            return
        lines = next((cell.cell_contents
                      for cell in getattr(restore, "__closure__", None) or ()
                      if isinstance(cell.cell_contents, list)
                      and any(isinstance(line, str)
                              and line.startswith(KINEMATIC_LINE)
                              for line in cell.cell_contents)), None)
        if lines is None:
            return
        at = next(i for i, line in enumerate(lines)
                  if isinstance(line, str) and line.startswith(KINEMATIC_LINE))
        homing = next((i for i, line in enumerate(lines)
                       if line == "G28 X Y"), None)
        lift = next((i for i in range(at + 1, homing or at + 1)
                     if lines[i].startswith("G1 Z")), None)
        words = lines[at].split()
        z_word = next((i for i, word in enumerate(words)
                       if word.startswith("Z=")), None)
        if homing is None or lift is None or z_word is None:
            return
        try:
            lifted = float(lines[lift].split()[1][1:])
        except (IndexError, ValueError):
            return
        words[z_word] = "Z=%.3f" % (z,)
        lines[at] = " ".join(words)
        lines[lift] = "G1 Z%.3f F300" % (max(lifted, z),)
        logging.info("vo_box_flow_recovery: power-loss resume starts from "
                     "the recorded toolhead Z %.3f: %s; %s", z, lines[at],
                     lines[lift])

    def _resume_after_power_loss(self, sdcard, restore, recorded=None):
        """Run QIDI's restore under the G-code lock, from the first layer's
        start at the earliest once the record is past it, then put the print
        back inside the part and filament change its file restarts in. A
        restore that fails runs on_error_gcode before QIDI's error path."""
        mutex = self.gcode.get_mutex()
        # As the print loop does between lines: wait while a command holds
        # the lock, unless that command waits for the print to stop.
        while mutex.test() and not sdcard.must_pause_work:
            self.reactor.pause(self.reactor.monotonic() + LOCK_POLL)
        lock = mutex if not mutex.test() else contextlib.nullcontext()
        if lock is not mutex:
            logging.info("vo_box_flow_recovery: power-loss resume runs "
                         "without the G-code lock: the command holding it "
                         "waits for the print to stop")
        with lock:
            try:
                self._restart_after_start_gcode(sdcard, recorded)
                restore()
                self._restore_cancelled_part(sdcard)
            except Exception:
                self._end_failed_resume(sdcard)
                raise

    def _end_failed_resume(self, sdcard):
        """Run on_error_gcode, as QIDI's print loop does for a line that
        fails, which QIDI's restore error path skips."""
        logging.exception("vo_box_flow_recovery: power-loss resume failed; "
                          "running on_error_gcode")
        template = getattr(sdcard, "on_error_gcode", None)
        if not hasattr(template, "render"):
            return
        # As for a print line, so a cancel in it doesn't wait for this
        # handler to stop.
        from_sd, sdcard.cmd_from_sd = sdcard.cmd_from_sd, True
        try:
            self.gcode.run_script_from_command(template.render())
        except Exception:
            logging.exception("vo_box_flow_recovery: on_error_gcode after a "
                              "failed power-loss resume")
        finally:
            sdcard.cmd_from_sd = from_sd

    def _restart_after_start_gcode(self, sdcard, recorded):
        """Move QIDI's restart point up to the first layer's start when it is
        inside the start G-code and the record is past it."""
        restart = sdcard.file_position
        if recorded is None or recorded <= restart:
            return
        try:
            start = first_layer_after(
                sdcard.current_file.fileno(), restart, recorded,
                lambda: self.reactor.pause(self.reactor.monotonic()))
        except (AttributeError, OSError, ValueError):
            logging.exception("vo_box_flow_recovery: finding where a "
                              "power-loss resume's first layer starts failed")
            return
        if start is None:
            return
        logging.info("vo_box_flow_recovery: power-loss resume restarts at "
                     "byte %d, where the first layer starts, not at byte %d "
                     "in the start G-code; recorded at byte %d", start,
                     restart, recorded)
        sdcard.current_file.seek(start)
        sdcard.file_position = start

    def _restore_cancelled_part(self, sdcard):
        """Put the print back inside the part and filament change its file
        restarts in, when parts were cancelled."""
        cancelled = self._exclude.get_status().get("excluded_objects")
        if not cancelled:
            return
        pos = sdcard.file_position
        try:
            part, filament_change = marks_before(
                sdcard.current_file.fileno(), pos,
                lambda: self.reactor.pause(self.reactor.monotonic()))
        except (AttributeError, OSError, ValueError):
            logging.exception("vo_box_flow_recovery: finding the part a "
                              "power-loss resume restarts in failed")
            return
        logging.info("vo_box_flow_recovery: power-loss resume restarts at "
                     "byte %d %s%s; cancelled: %s", pos,
                     "after %s" % (part,) if part else "outside every part",
                     ", inside a filament change" if filament_change else "",
                     ", ".join(cancelled))
        if part is not None:
            self.learn_extruder_position()
            self.gcode.run_script_from_command(part)
        if filament_change:
            self._filament_change = True
            # The change's lines before the restart, its lift and move to
            # the chute among them, don't run again, and a change longer than
            # QIDI's 4 KiB restarts after them: go to the chute before the
            # rest of the change pushes filament out where QIDI put the
            # toolhead back.
            logging.info("vo_box_flow_recovery: power-loss resume restarts "
                         "inside a filament change; to the chute first")
            self.gcode.run_script_from_command(CHUTE_SCRIPT)

    def learn_extruder_position(self):
        """exclude_object lets the first 5 extrusions through once it starts
        watching, to learn where the extruder is, and QIDI's resume starts it
        again. The resume has put the extruder back, so take it as learned
        before a cancelled part's moves would print."""
        exclude = self._exclude
        if getattr(exclude, "initial_extrusion_moves", 0) > 0 \
                and getattr(exclude, "next_transform", None) is not None:
            exclude.max_position_extruded = max(
                exclude.max_position_extruded,
                exclude.last_position_extruded[3])
            exclude.initial_extrusion_moves = 0

    def _moves_through_cancelled_parts(self):
        # pause_resume is paused from the start of PAUSE, so the pause's own
        # retract, lift, and park go through; print_stats says paused only
        # once the PAUSE line has finished.
        pause_resume = self.printer.lookup_object("pause_resume", None)
        return self._filament_change or self._tool_change \
            or bool(getattr(pause_resume, "is_paused", False)) \
            or self._print_state() == "paused"

    def _drops_moves(self):
        """Whether a move now would be dropped in a cancelled part."""
        return self._exclude is not None \
            and bool(self._exclude._test_in_excluded_region())

    def _cancelled_part(self):
        """The cancelled part the print is inside, or None."""
        status = getattr(self._exclude, "get_status", None)
        if not callable(status):
            return None
        status = status()
        current = status.get("current_object")
        return current if current is not None \
            and current in (status.get("excluded_objects") or ()) else None

    def _leave_cancelled_part(self):
        """Raise the nozzle straight up to the G-code's height, from where
        the moves dropped in a cancelled part left it."""
        try:
            self.gcode.run_script_from_command(LIFT_SCRIPT)
        except Exception:
            logging.exception("vo_box_flow_recovery: raising the nozzle "
                              "out of a cancelled part failed")
            try:
                self.gcode.run_script_from_command(
                    "RESTORE_GCODE_STATE NAME=%s" % (LIFT_STATE,))
            except Exception:
                logging.exception("vo_box_flow_recovery: restoring the "
                                  "G-code state failed")

    def _start_moving(self, flag):
        """Set FLAG so moves go through cancelled parts, raising the nozzle
        first if moves were being dropped."""
        part = self._cancelled_part() if self._drops_moves() else None
        setattr(self, flag, True)
        if part is not None:
            logging.info("vo_box_flow_recovery: filament change inside "
                         "cancelled part %s; its moves go through until it "
                         "ends", part)
            self._leave_cancelled_part()

    def start_filament_change(self):
        """A print's TOOL_CHANGE_START: moves go through a cancelled part
        until end_filament_change()."""
        self._start_moving("_filament_change")

    def end_filament_change(self):
        self._filament_change = False

    @contextlib.contextmanager
    def tool_change(self):
        """A print's tool change, whose moves go through a cancelled part."""
        self._start_moving("_tool_change")
        try:
            yield
        finally:
            self._tool_change = False

    def cmd_EXCLUDE_OBJECT_START(self, gcmd):
        self.end_filament_change()
        return self.originals["EXCLUDE_OBJECT_START"](gcmd)

    def cmd_EXCLUDE_OBJECT_END(self, gcmd):
        self.end_filament_change()
        return self.originals["EXCLUDE_OBJECT_END"](gcmd)

    # ------------------------------------------------------------- Box flows
    def cold_request(self, action, gcmd):
        """The cold request of an unload or eject: "asked" for COLD=1,
        "default" for no COLD outside a print, None to heat."""
        asked = gcmd.get_int("COLD", None, minval=0, maxval=1)
        if asked == 0:
            return None
        state = self._print_state()
        printing = state in ("printing", "paused")
        cold_cut = self.printer.lookup_object("vo_cold_cut", None) is not None
        if asked is None:
            return None if printing or not cold_cut else "default"
        if printing:
            raise gcmd.error("Box %s not run: COLD=1 runs only while no "
                             "print is running or paused, and a print is "
                             "%s." % (action.lower(), state))
        if not cold_cut:
            raise gcmd.error("Box %s not run: COLD=1 needs "
                             "vo_cold_cut." % (action.lower(),))
        return "asked"

    def _absolute_positioning(self):
        if self._print_state() in ("printing", "paused"):
            return
        gcode_move = self.printer.lookup_object("gcode_move", None)
        if gcode_move is None or getattr(gcode_move, "absolute_coord", True):
            return
        gcode_move.absolute_coord = True
        logging.info("vo_box_flow_recovery: relative positioning was on; "
                     "switched to absolute for the Box flow")

    @contextlib.contextmanager
    def flow_scope(self):
        """A Box flow outside a print's tool change: absolute moves, G28
        homing only X and Y, and the part fan put back after its wipes."""
        self._absolute_positioning()
        self._flows += 1
        try:
            with self._fan_scope():
                yield
        finally:
            self._flows -= 1

    @contextlib.contextmanager
    def unload_watch(self, slot, box_stepper):
        """The unload of SLOT ("slotN") from the toolhead: yields what its
        extruder pulls run through, which stops them once filament is caught
        at the toolhead, and logs the unload however it ends."""
        watch = _UnloadWatch(
            self.gcode, self._toolhead_filament, self._extruder_position,
            lambda: self._slot_position(box_stepper),
            lambda watch: self._toolhead_stuck(slot, watch))
        before = (self._toolhead_filament(), self._hub_filament(),
                  self._feeds())
        outcome = "raised"
        try:
            yield watch
            outcome = "finished"
        except Exception as e:
            outcome = "raised %s: %s" % (type(e).__name__, e)
            raise
        finally:
            try:
                self._log_unload(slot, before, watch, outcome)
            except Exception:
                logging.exception("vo_box_flow_recovery: logging the unload "
                                  "failed")

    # ------------------------------------------------------------ chute wipes
    @contextlib.contextmanager
    def _fan_scope(self):
        """A Box flow, after which the part fan goes back to its speed from
        when the flow started, once a wipe in it has turned the fan up."""
        self._take_over_cooldown()
        if not self._fan_scopes and self._fan_restore is None:
            self._fan_before = self._part_fan_speed()
        self._fan_scopes += 1
        try:
            yield
        finally:
            self._fan_scopes -= 1
            if not self._fan_scopes:
                self._fan_before = None
                self._restore_fan()

    def _set_part_fan(self, speed):
        # A cancel's nozzle cooldown, which any other part fan command ends
        # (vo_part_fan), goes on through a wipe and the fan put back after.
        part_fan = self.printer.lookup_object("vo_part_fan", None)
        keep = getattr(part_fan, "keep_cooldown", contextlib.nullcontext)
        with keep():
            self.gcode.run_script_from_command(
                "SET_FAN_SPEED FAN=%s SPEED=%.3f" % (PART_FAN, speed))

    def _part_fan_speed(self):
        fan = self.printer.lookup_object("fan_generic " + PART_FAN, None)
        if fan is None:
            return None
        return fan.get_status(self.reactor.monotonic()).get("speed", 0.) or 0.

    def _nozzle(self):
        """The nozzle's temperature and target, or None."""
        extruder = self.printer.lookup_object("extruder", None)
        if extruder is None:
            return None
        status = extruder.get_status(self.reactor.monotonic())
        return status.get("temperature", 0.), status.get("target", 0.)

    def _restore_fan(self):
        before, self._fan_restore = self._fan_restore, None
        if before is None or self.printer.is_shutdown():
            return
        nozzle = self._nozzle()
        if self._cooldown_timer is not None and nozzle is not None \
                and nozzle[0] >= FAN_OFF_BELOW and not nozzle[1] \
                and self._print_state() not in ("printing", "paused"):
            # Full until the nozzle has cooled, also where the flow's own
            # steps turned it off.
            if abs((self._part_fan_speed() or 0.) - 1.) > .005:
                self._set_part_fan(1.)
            self._cooldown_restore = before
            self.reactor.update_timer(
                self._cooldown_timer,
                self.reactor.monotonic() + COOLDOWN_CHECK)
            return
        self._set_part_fan(before)

    def _take_over_cooldown(self):
        """A Box flow starting during a cooldown puts the fan back itself."""
        if self._cooldown_restore is None:
            return
        if self._fan_restore is None:
            self._fan_restore = self._cooldown_restore
        self._cooldown_restore = None
        self.reactor.update_timer(self._cooldown_timer, self.reactor.NEVER)

    def _cooldown_over(self):
        """None while the cooldown goes on, else whether to put the fan
        back."""
        if self._cooldown_restore is None or self.printer.is_shutdown():
            return False
        speed = self._part_fan_speed()
        if speed is None or abs(speed - 1.) > .005:
            # Something else set the fan; its speed stays.
            return False
        nozzle = self._nozzle()
        if nozzle is None or nozzle[0] < FAN_OFF_BELOW or nozzle[1] \
                or self._print_state() in ("printing", "paused"):
            return True
        return None

    def _check_cooldown(self, eventtime):
        over = self._cooldown_over()
        if over is None:
            return eventtime + COOLDOWN_CHECK
        if not over:
            self._cooldown_restore = None
            return self.reactor.NEVER
        # Set the fan in G-code order, checking again once it's this turn.
        try:
            self.gcode.run_script("_VO_CHUTE_FAN_COOLDOWN_END")
        except Exception:
            logging.exception("vo_box_flow_recovery: ending the part fan "
                              "cooldown failed")
            self._cooldown_restore = None
        return self.reactor.NEVER

    def cmd_CHUTE_FAN_COOLDOWN_END(self, gcmd):
        over = self._cooldown_over()
        if over is None:
            # Heating stopped again while this waited; keep checking.
            self.reactor.update_timer(
                self._cooldown_timer,
                self.reactor.monotonic() + COOLDOWN_CHECK)
            return
        before, self._cooldown_restore = self._cooldown_restore, None
        if over:
            self._set_part_fan(before)

    def _chute_wipe(self, name):
        def wipe(gcmd):
            fan = self.printer.lookup_object("fan_generic " + PART_FAN, None)
            if fan is None:
                if name == WIPE_FROM_CHUTE:
                    self._to_chute_first()
                return self.originals[name](gcmd)
            self._take_over_cooldown()
            if self._fan_restore is None:
                if self._fan_scopes and self._fan_before is not None:
                    self._fan_restore = self._fan_before
                else:
                    status = fan.get_status(self.reactor.monotonic())
                    self._fan_restore = status.get("speed", 0.) or 0.
            self._set_part_fan(1.)
            try:
                if name == WIPE_FROM_CHUTE:
                    self._to_chute_first()
                return self.originals[name](gcmd)
            finally:
                if not self._fan_scopes:
                    self._restore_fan()
        return wipe

    def _to_chute_first(self):
        """Moves a homed toolhead that isn't at the chute there before
        QIDI's WIPE_NOZZLE_DROP, which wipes from where the toolhead is."""
        toolhead = self.printer.lookup_object("toolhead")
        homed = toolhead.get_status(self.reactor.monotonic())["homed_axes"]
        km = self.printer.lookup_object("gcode_macro _km_globals", None)
        if "x" not in homed or "y" not in homed or km is None:
            return
        try:
            park = (float(km.variables["park_x"]),
                    float(km.variables["park_y"]))
        except (KeyError, TypeError, ValueError):
            return
        x, y = toolhead.get_position()[:2]
        if abs(x - park[0]) <= CHUTE_TOLERANCE \
                and abs(y - park[1]) <= CHUTE_TOLERANCE:
            return
        logging.info("vo_box_flow_recovery: WIPE_NOZZLE_DROP from X%.1f "
                     "Y%.1f, moving to the chute first", x, y)
        self.gcode.run_script_from_command(CHUTE_APPROACH)

    # --------------------------------------------------------- the hub's slot
    @staticmethod
    def hub_slot(variables, inlets):
        """The slot whose filament is at the hub, and why; or None and why
        it can't be told. INLETS is each connected slot's inlet sensor, True
        with filament and None if unknown."""
        with_filament = sorted((s for s, present in inlets.items()
                                if present), key=_slot_number)
        recorded = variables.get(HUB_SLOT_VARIABLE, "")
        last = variables.get("last_load_slot", EXTERNAL_SLOT)
        named = []
        for slot, why in ((recorded, "the last slot to feed filament to "
                                     "the hub"),
                          (last, "the slot last loaded")):
            if inlets.get(slot) and slot not in [s for s, _ in named]:
                named.append((slot, why))
        if len(named) == 1:
            return named[0]
        listed = ", ".join(slot_label(s) for s in with_filament) or "none"
        if len(named) > 1:
            return (None, "the filament at the Box hub could be %s's or "
                          "%s's. Pull the wrong one back with "
                          "VO_BOX_SLOT_JOG, or remove the filament by hand"
                    % (slot_label(named[0][0]), slot_label(named[1][0])))
        if len(with_filament) == 1 and None not in inlets.values():
            return with_filament[0], "the only slot with filament"
        return (None, "no slot is recorded as feeding the filament at the "
                      "Box hub. Slots with filament: %s. Follow the "
                      "filament back to its slot and pull it back with "
                      "VO_BOX_SLOT_JOG SLOT=<n> DISTANCE=-100" % listed)


def load_config(config):
    return BoxFlowRecovery(config)
