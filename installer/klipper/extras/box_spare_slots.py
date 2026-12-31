# QIDI Box spare slots for Valve Oil: the grabs of inserted filament, and
# eject of the slots a print doesn't use, during prints too.
#
# vo_box_motion's insert part (vo_box_motion_insert) takes each slot's inlet
# sensor from QIDI's Box code, saves the slot, and asks this module to grab
# filament put in a slot (queue_grab). It hands each inlet change here first
# (inlet_changed), so an eject's inlet clearing is this module's.
#
# - Queued slots grab: 50 mm forward with QIDI's do_move(50, 80, 50) profile,
#   the motor off afterwards, saved state 3. Between prints every queued slot
#   grabs at once, starts STAGGER apart. While printing only one of this
#   module's slot moves, grab or eject, runs at a time, in the order they were
#   queued, and none while vo_box_spool_roll turns a spool: QIDI never runs
#   two slot motors together, and the Box's supply and CPU with several on
#   are unmeasured, while a Box that resets mid-print fails the print.
#   Measurements of two to four motors at once would let this be raised.
#   Nothing starts while a Box flow runs or is paused or a tool change is
#   under way, and no eject starts while a print is paused. Grabs run while a
#   print is paused, as QIDI's did. Queued slots wait for those to clear, and
#   a slot whose inlet clears is dropped.
# - Once a grab has run, vo_box_motion's insert part is told (grabbed), and
#   runs a slot inserted between prints on to the hub.
#
# VO_BOX_SLOT_EJECT SLOT=<n> ejects a slot the running print doesn't use,
# while printing. It queues and returns at once. From the operator
# (Klipper's gcode/script endpoint) it skips the G-code queue, which
# PRINT_START holds until the print's first line. The slot moves back in one
# run at QIDI's eject speed, with EJECT_AHEAD s of it queued, until the inlet
# sensor clears. It has by then queued more than the EJECT_FREE that frees
# the filament, and it stops at the end of that, about 300 mm past the
# sensor. When the inlet still reads filament once EJECT_LIMIT mm have run,
# as QIDI's eject limit, the slot is saved -1. It saves the slot and
# slot_not_unload as QIDI's eject does. The inlet clearing is recorded here,
# and isn't a runout of that slot.
#
# No eject runs while the toolhead homes or probes, or for HOMING_REST s
# after. Klipper would wait for the slot's queued steps with the nozzle still
# on the bed, and what a slot motor does to a probe's reading is unmeasured.
# One that is running stops first.
#
# Slots never moved: the slot the Box feeds, slot_sync,
# last_load_slot, the slot at the hub, a slot with filament past its slot
# (saved 1, 2, or -2), a slot geared to the extruder, and a slot another Valve
# Oil module has the motor of. A grab goes by slot_sync and last_load_slot only
# while the toolhead or hub sensor sees filament, since both still name a slot
# that ran out. Eject stops for a Box flow or tool change and
# carries on once it's done, so a flow waits about 3 s at most for this
# module's moves.
#
# Moves are vo_box_motion's timed slot moves (SlotMover), run from this
# module's timer, and never touch the toolhead's queue. Each takes its slot's
# turn in vo_box_motion's slot-move queue, alone while printing and together
# with the other grabs between prints. vo_box_motion's run to the hub takes
# its slot's turn too.
#
# print_slots names every slot the running print uses or may switch to: the
# tools the file names, read once per print from its first and last MiB in
# READ_CHUNK pieces (`; used_extruders =` from QIDI Studio, `;
# referenced_tools =`, or the filaments `; filament used [mm] =` gives a
# length; for a 3MF, from the plate's G-code the virtual SD card extracted,
# since its file_path() names the 3MF), each mapped through value_t<tool> (an unmapped tool is slot<tool>
# with QIDI's Box controller), then the slots at the hub and toolhead and the
# one the Box feeds, then every slot QIDI's automatic reload or Valve Oil's
# automatic runout continue could switch to. Until the file is read, or when it names
# no tools, every tool T0 to T15 counts. Outside a print it's None. Eject
# refuses those slots.
#
# print_tools is the tools the file names, or None. Print start needs them
# before it heats and loads, to ask about a tool with no Box slot, so it sends
# _VO_READ_PRINT_TOOLS, which reads what is left of the file's first and last
# MiB before it returns. tool_filament() gives the type and color the file has
# for a tool.

import logging
import re

from .vo_box_motion import SlotMover, slot_label, toolhead_timing
from .vo_box_spool_roll import box_busy, status

GRAB_DISTANCE = 50.
GRAB_SPEED = 80.
GRAB_ACCEL = 50.
# Seconds between grab starts, so motors don't all start at one instant. The
# Box supply's inrush with several motors on is unmeasured.
STAGGER = 0.3
EJECT_SPEED = 100.
EJECT_ACCEL = 50.
# The distance to reach EJECT_SPEED, and to stop from it at 300 mm/s^2, as an
# unload does.
EJECT_RAMP = EJECT_SPEED**2 / (2. * EJECT_ACCEL)
EJECT_STOP = EJECT_SPEED**2 / (2. * 300.)
EJECT_PIECE = 20.
# Seconds of an eject kept queued. More than the 2.2 s of steps Klipper
# generates ahead (motion_queuing's BGFLUSH_SG_HIGH_TIME), or the slot would
# stop at the end of each piece, and little more, since a flush of step
# generation waits for it and the slot runs it on after the inlet clears.
EJECT_AHEAD = 2.7
# What QIDI's grab pulls in past the inlet sensor, pushed back out.
EJECT_FREE = 50.
EJECT_LIMIT = 3000.
# Seconds after a homing or probing move before an eject may run, so it stays
# out of a mesh's next point, and the longest one such move is waited for.
HOMING_REST = 5.
HOMING_MAX = 60.
OPERATOR_EJECT = re.compile(r"^\s*VO_BOX_SLOT_EJECT\s+SLOT=(\d+)\s*$",
                            re.IGNORECASE)
ACTIVE_TIME = 0.1
IDLE_TIME = 1.0
PRINT_SLOTS_REFRESH = 5.
READ_CHUNK = 65536
READ_SPAN = 1 << 20
READ_PAUSE = 0.001
MAX_LINE = 4096
PRINT_STATES = ("printing", "paused")
EMPTY, PARKED, LOADED, AT_INLET, SLOT_FAILED, LOAD_FAILED = 0, 1, 2, 3, -1, -2
FILAMENT, CLEAR = 0, 1
TOOL_LINES = (
    ("used_extruders", re.compile(rb"^;\s*used_extruders\s*=\s*(.*)$")),
    ("referenced_tools", re.compile(rb"^;\s*referenced_tools\s*=\s*(.*)$")),
    ("filament_used", re.compile(rb"^;\s*filament used \[mm\]\s*=\s*(.*)$")),
    ("filament_type", re.compile(rb"^;\s*filament_type\s*=\s*(.*)$")),
    ("filament_colour", re.compile(rb"^;\s*filament_colour\s*=\s*(.*)$")),
)


def _slot_number(value):
    value = str(value if value is not None else "").strip().strip("'\"")
    if value.startswith("slot") and value[4:].isdigit():
        return int(value[4:])
    return None


def _text(value):
    return str(value if value is not None else "").strip().strip("'\"") \
        .strip()


def _same(a, b):
    a = re.sub(r"\s+", " ", _text(a)).upper()
    return bool(a) and a == re.sub(r"\s+", " ", _text(b)).upper()


def parse_tools(found):
    """The tools a file's lines name, or None: used_extruders, then
    referenced_tools, then the filaments with a length used."""
    for key in ("used_extruders", "referenced_tools"):
        if key in found:
            tools = set(int(part) for part in re.split(rb"[;,\s]+",
                                                       found[key])
                        if part.isdigit())
            if tools:
                return tools
    if "filament_used" in found:
        tools = set()
        for index, part in enumerate(found["filament_used"].split(b",")):
            try:
                if float(part) > 0.:
                    tools.add(index)
            except ValueError:
                pass
        if tools:
            return tools
    return None


def parse_filament(found, tool):
    """(type, color as #RRGGBB) the file has for TOOL, each "" if unknown."""
    values = []
    for key in ("filament_type", "filament_colour"):
        parts = found.get(key, b"").decode("utf-8", "replace").split(";")
        values.append(_text(parts[tool]) if tool < len(parts) else "")
    kind, color = values
    match = re.match(r"^(#[0-9A-Fa-f]{6})(?:[0-9A-Fa-f]{2})?$", color)
    return kind, match.group(1).upper() if match else ""


def tools_file(sdcard, path):
    """The file to read a print's tools from: PATH, or for a 3MF the plate's
    G-code the virtual SD card extracted, which its file object lists among
    the files it removes on close."""
    current = getattr(sdcard, "current_file", None)
    for extracted in getattr(current, "physical_paths", None) or ():
        if isinstance(extracted, str) and extracted.endswith(".gcode"):
            return extracted
    return path


class FileTools:
    """Reads the tools a print file names from its first and last READ_SPAN
    bytes, READ_CHUNK at a time."""

    def __init__(self, path):
        self.path = path
        self.found = {}
        self.ranges = []
        self.carry = b""
        self.done = False
        try:
            with open(path, "rb") as handle:
                handle.seek(0, 2)
                size = handle.tell()
        except (OSError, TypeError):
            self.done = True
            return
        head = min(size, READ_SPAN)
        self.ranges = [[0, head]]
        if size > head:
            self.ranges.append([max(head, size - READ_SPAN), size])

    def step(self):
        """Read one chunk; True once the file is read."""
        if self.done:
            return True
        start, end = self.ranges[0]
        length = min(READ_CHUNK, end - start)
        try:
            with open(self.path, "rb") as handle:
                handle.seek(start)
                data = handle.read(length)
        except OSError:
            self.done = True
            return True
        self.ranges[0][0] = start + length
        lines = (self.carry + data).split(b"\n")
        self.carry = lines.pop()[-MAX_LINE:]
        if self.ranges[0][0] >= end or not data:
            lines.append(self.carry)
            self.carry = b""
            self.ranges.pop(0)
        for line in lines:
            if not line.startswith(b";"):
                continue
            line = line.rstrip(b"\r")
            for key, pattern in TOOL_LINES:
                match = pattern.match(line)
                if match:
                    self.found[key] = match.group(1)
        if not self.ranges:
            self.done = True
        return self.done

    def tools(self):
        return parse_tools(self.found)


class BoxSpareSlots:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.motion = None
        self.slots = {}
        self.movers = {}
        self.extras = None
        self.timer = None
        # Slots waiting to grab, in queue order.
        self.grabs = []
        # Slot -> what this module is doing with its motor: "grab" or
        # "eject".
        self.active = {}
        # Slot -> eject progress: mm queued, inlet cleared, the filament freed
        # by what's queued, stopped at EJECT_LIMIT, still running at speed.
        self.ejects = {}
        # Slots with a grab or eject waiting or running, in queue order.
        self.order = []
        self.last_start = 0.
        # No eject runs before this, for homing and probing.
        self.homing_until = 0.
        self.print_state = None
        self.print_file = None
        self.file_tools = None
        # What the file's lines say (FileTools.found), once it is read.
        self.file_lines = {}
        self.reader = None
        self.print_slots = None
        self.slots_key = None
        self.slots_time = 0.
        self.gcode.register_command(
            "VO_BOX_SLOT_EJECT", self.cmd_VO_BOX_SLOT_EJECT,
            desc="Eject a QIDI Box slot the running print doesn't use")
        self.gcode.register_command(
            "_VO_READ_PRINT_TOOLS", self.cmd_READ_PRINT_TOOLS,
            desc="Read which tools the print's file uses")
        self.printer.register_event_handler("klippy:connect", self._connect)
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.register_event_handler("klippy:shutdown",
                                            self._shutdown)
        self.printer.register_event_handler("homing:homing_move_begin",
                                            self._homing_begin)
        self.printer.register_event_handler("homing:homing_move_end",
                                            self._homing_end)

    # ----------------------------------------------------------------- setup
    def _connect(self):
        slots = {}
        for name, obj in self.printer.lookup_objects("box_stepper"):
            number = _slot_number(name.split()[-1])
            if number is None or number > 15 or not hasattr(
                    getattr(obj, "stepper", None), "set_stepper_kinematics"):
                continue
            slots[number] = obj
        extras = self.printer.lookup_object("box_extras", None)
        motion = self.printer.lookup_object("vo_box_motion", None)
        if not slots or extras is None or motion is None \
                or not toolhead_timing(self.printer.lookup_object("toolhead")):
            logging.info("vo_box_spare_slots: inactive: QIDI Box slots, "
                         "vo_box_motion, or toolhead timing not found")
            return
        self.motion = motion.motion
        self.slots = slots
        self.extras = extras
        self._take_operator_ejects()
        logging.info("vo_box_spare_slots: active, %d slots", len(slots))

    def _ready(self):
        if self.slots:
            # vo-actor: queued grabs and ejects; none while box_busy(); while
            # printing one slot at a time and none while a spool rolls; no
            # eject while the toolhead homes or probes.
            self.timer = self.reactor.register_timer(self._tick,
                                                     self.reactor.NOW)

    def _shutdown(self):
        self.grabs, self.ejects, self.order = [], {}, []

    def _homing_begin(self, hmove):
        """Sent before Klipper waits for the steps queued, so an eject's stop
        is part of what it waits for. A Box slot's own homes aren't the
        toolhead's."""
        if hmove.toolhead is not self.printer.lookup_object("toolhead"):
            return
        eventtime = self.reactor.monotonic()
        self.homing_until = eventtime + HOMING_MAX
        for slot, eject in self.ejects.items():
            if slot in self.active and eject["more"]:
                self._stop_eject(eject, self.movers[slot], eventtime)

    def _homing_end(self, hmove):
        if hmove.toolhead is not self.printer.lookup_object("toolhead"):
            return
        self.homing_until = self.reactor.monotonic() + HOMING_REST

    def _take_operator_ejects(self):
        """Run the operator's VO_BOX_SLOT_EJECT without the G-code lock. It
        only queues the eject, which runs from this module's timer."""
        endpoints = getattr(self.printer.lookup_object("webhooks", None),
                            "_endpoints", {})
        script_endpoint = endpoints.get("gcode/script")
        if script_endpoint is None:
            return

        def handle(web_request):
            match = OPERATOR_EJECT.match(web_request.get_str("script"))
            if match is None or self.printer.is_shutdown():
                return script_endpoint(web_request)
            gcmd = self.gcode.create_gcode_command(
                "VO_BOX_SLOT_EJECT", match.group(0).strip(),
                {"SLOT": match.group(1)})
            try:
                self.cmd_VO_BOX_SLOT_EJECT(gcmd)
            except self.printer.command_error as e:
                # As Klipper reports a failed script's error.
                self.gcode.respond_raw("!! %s" % (e,))
                raise
        endpoints["gcode/script"] = handle

    # --------------------------------------------- vo_box_motion's inserts
    def inlet_changed(self, slot, state):
        """vo_box_motion's insert part saw SLOT's inlet change: True when an
        eject here takes it, so it isn't an insert or a runout."""
        if slot not in self.slots:
            return False
        if self._eject_clear(slot, self.slots[slot], state):
            return True
        if state != FILAMENT:
            self._drop_grab(slot)
        return False

    def queue_grab(self, slot):
        """Grab SLOT's filament once a move may start; True if queued or
        already moving."""
        if slot not in self.slots:
            return False
        if not self.holds(slot):
            self.grabs.append(slot)
            self.order.append(slot)
            logging.info("vo_box_spare_slots: %s queued to grab",
                         slot_label(slot))
            self._wake()
        return slot in self.grabs or self.active.get(slot) == "grab"

    def grabbing(self):
        """Whether a grab is waiting or running."""
        return bool(self.grabs) or "grab" in self.active.values()

    def _eject_clear(self, slot, obj, state):
        """Record an ejected slot's inlet clearing; True when it's recorded
        here instead of by QIDI's callback."""
        eject = self.ejects.get(slot)
        if eject is None or state != CLEAR:
            return False
        obj.r_endstop_state = state
        eject["clear"] = True
        self._save("slot%d" % slot, EMPTY)
        logging.info("vo_box_spare_slots: %s's inlet cleared",
                     slot_label(slot))
        self._wake()
        return True

    # ----------------------------------------------------------------- state
    def _variables(self):
        return getattr(self.printer.lookup_object("save_variables", None),
                       "allVariables", None) or {}

    def _save(self, name, value):
        save_vars = self.printer.lookup_object("save_variables")
        gcmd = self.gcode.create_gcode_command(
            "SAVE_VARIABLE", "SAVE_VARIABLE",
            {"VARIABLE": name, "VALUE": repr(value)})
        save_vars.cmd_SAVE_VARIABLE(gcmd)

    def _wake(self):
        if self.timer is not None:
            self.reactor.update_timer(self.timer, self.reactor.NOW)

    def _state(self, eventtime):
        return status(self.printer, "print_stats", eventtime).get("state")

    def _inlet(self, slot):
        """The slot's inlet sensor: True with filament, None if unknown."""
        state = getattr(self.slots[slot], "r_endstop_state", None)
        return None if state is None else state == FILAMENT

    def _hub_clear(self):
        return bool(getattr(self.extras, "b_endstop_state", 0))

    def _held_slots(self):
        """Slots whose filament is loaded or at the hub: slot_sync,
        last_load_slot, the hub's, and the one the Box feeds."""
        variables = self._variables()
        held = set()
        for name in ("slot_sync", "last_load_slot"):
            held.add(_slot_number(variables.get(name)))
        if not self._hub_clear():
            held.add(_slot_number(variables.get("vo_box_hub_slot")))
        held.add(self._fed_slot())
        held.discard(None)
        return held

    def _fed_slot(self):
        """The slot vo_box_motion's feed is armed on, or None."""
        armed = self.printer.lookup_object("vo_box_motion").feed.armed
        return None if armed is None else armed[1]

    def _motor_free(self, slot):
        """Whether nothing else drives the slot's motor: not the extruder,
        and no Valve Oil move holding its turn in the slot-move queue."""
        extruder = self.printer.lookup_object("extruder", None)
        if hasattr(extruder, "get_trapq") and \
                self.slots[slot].stepper.get_trapq() == extruder.get_trapq():
            return False
        return slot not in self.motion.queue.slots()

    def _blocked(self, eventtime, grab=False):
        """Whether no slot move, or with GRAB no grab, may start now. A grab
        runs while a print is paused, as QIDI's did, unless a Box flow or tool
        change runs."""
        return box_busy(self.printer, eventtime, paused_print=not grab)

    def _eject_waits(self, eventtime):
        """Whether no eject may run now."""
        return self._blocked(eventtime) or eventtime < self.homing_until

    def holds(self, slot):
        """Whether this module is moving SLOT or about to."""
        return slot in self.active or slot in self.grabs \
            or slot in self.ejects

    def motors_busy(self):
        """Whether a slot motor is moving for this module."""
        return bool(self.active)

    # ---------------------------------------------------------- print slots
    def _tool_slot(self, tool, variables):
        number = _slot_number(variables.get("value_t%d" % tool))
        if number is None and not _text(variables.get("value_t%d" % tool)) \
                and self.printer.lookup_object("multi_color_controller",
                                               None) is not None:
            number = tool
        return number

    def _filaments(self, eventtime):
        """(type, filament, vendor, color) for each slot, as
        vo_box_runout_continue compares them."""
        runout = self.printer.lookup_object("vo_box_runout_continue", None)
        variables = self._variables()
        result = {}
        resolved = None
        if runout is not None and hasattr(runout, "filament"):
            # Read once here, as QIDI's Box status takes milliseconds and
            # each filament() without it reads it again.
            try:
                resolved = runout.resolved(eventtime)
            except Exception:
                logging.exception("vo_box_spare_slots: the Boxes' filaments")
        for slot in self.slots:
            info = None
            if resolved is not None:
                try:
                    info = runout.filament(slot, eventtime, resolved)
                except Exception:
                    logging.exception("vo_box_spare_slots: filament of %s",
                                      slot_label(slot))
            if info is None:
                color = variables.get("color_slot%d" % slot)
                if isinstance(color, list):
                    color = color[0] if color else ""
                info = ("", _text(variables.get("filament_slot%d" % slot)),
                        _text(variables.get("vendor_slot%d" % slot)),
                        _text(color).upper())
            result[slot] = info
        return result

    def compute_print_slots(self, eventtime):
        if self._state(eventtime) not in PRINT_STATES:
            return None
        variables = self._variables()
        # Until the file's tools are known, any tool may be used.
        tools = self.file_tools if self.file_tools is not None \
            else range(16)
        used = set(self._tool_slot(tool, variables) for tool in tools)
        used |= self._held_slots()
        extruder = self.printer.lookup_object("extruder", None)
        if hasattr(extruder, "get_trapq"):
            used |= set(slot for slot, obj in self.slots.items()
                        if obj.stepper.get_trapq() == extruder.get_trapq())
        used = set(slot for slot in used if slot in self.slots)
        runout = self.printer.lookup_object("vo_box_runout_continue", None)
        # A runout continues from a loaded slot of the same type, or of the
        # same type and color, as vo_box_runout_continue's setting says.
        mode = runout.mode() if hasattr(runout, "mode") else "pause"
        if used and mode != "pause":
            filaments = self._filaments(eventtime)
            loaded = [slot for slot in self.slots if self._inlet(slot)]
            for slot in list(used):
                mine = filaments[slot]
                for other in loaded:
                    theirs = filaments[other]
                    if _same(mine[0], theirs[0]) and (
                            mode == "type" or (mine[3] and mine[3] == theirs[3])):
                        used.add(other)
        if runout is not None:
            orders = runout.orders()
            for tool in tools:
                slot = self._tool_slot(tool, variables)
                for backup in runout.order_for(tool, slot, orders) or ():
                    if backup in self.slots:
                        used.add(backup)
        return sorted(used)

    def _print_slots_key(self):
        variables = self._variables()
        names = [name for name in variables if name.startswith((
            "value_t", "filament_slot", "color_slot", "vendor_slot"))]
        runout = self.printer.lookup_object("vo_box_runout_continue", None)
        remaining = getattr(runout, "remaining", None) or {}
        return (self.print_state, self.file_tools is None,
                tuple(sorted((tool, slot, tuple(rest))
                             for tool, (slot, rest) in remaining.items())),
                tuple(sorted(self.file_tools or ())),
                tuple((name, repr(variables[name])) for name in sorted(names)),
                tuple(repr(variables.get(name)) for name in (
                    "slot_sync", "last_load_slot", "vo_box_hub_slot",
                    "auto_reload_detect", "vo_box_runout_auto_continue",
                    "vo_box_runout",
                    "box_count", "vo_box_backups")),
                tuple(self._inlet(slot) for slot in sorted(self.slots)),
                self._hub_clear(), self._fed_slot())

    def _update_print(self, eventtime):
        state = self._state(eventtime)
        sdcard = self.printer.lookup_object("virtual_sdcard", None)
        path = None
        if state in PRINT_STATES:
            file_path = getattr(sdcard, "file_path", None)
            path = file_path() if callable(file_path) else getattr(
                getattr(sdcard, "current_file", None), "name", None)
        if state in PRINT_STATES and (self.print_state not in PRINT_STATES
                                      or path != self.print_file):
            # A new print: its tools are read again.
            self.print_file = path
            self.file_tools = None
            self.file_lines = {}
            self.reader = FileTools(tools_file(sdcard, path)) if path \
                else None
        elif state not in PRINT_STATES:
            self.print_file = self.file_tools = self.reader = None
            self.file_lines = {}
        self.print_state = state
        if self.reader is not None and self.reader.step():
            self.file_tools = self.reader.tools()
            self.file_lines = self.reader.found
            logging.info("vo_box_spare_slots: the print names tools %s",
                         sorted(self.file_tools) if self.file_tools
                         else "none")
            self.reader = None
        key = self._print_slots_key()
        if key != self.slots_key or (state in PRINT_STATES and eventtime
                                     >= self.slots_time + PRINT_SLOTS_REFRESH):
            self.slots_key = key
            self.slots_time = eventtime
            self.print_slots = self.compute_print_slots(eventtime)

    def cmd_READ_PRINT_TOOLS(self, gcmd):
        if not self.slots:
            return
        try:
            self._update_print(self.reactor.monotonic())
            while self.reader is not None:
                # Klipper's other timers run between chunks.
                self.reactor.pause(self.reactor.monotonic() + READ_PAUSE)
                self._update_print(self.reactor.monotonic())
        except Exception:
            # Print start goes on, and a tool with no Box slot pauses the
            # print when the file gets to it.
            logging.exception("vo_box_spare_slots: reading the print's tools"
                              " failed")

    def tool_filament(self, tool):
        """(type, color) the print's file has for TOOL, each "" if unknown."""
        return parse_filament(self.file_lines, tool)

    # ----------------------------------------------------------------- timer
    def _tick(self, eventtime):
        if self.printer.is_shutdown():
            return self.reactor.NEVER
        try:
            self._release_done(eventtime)
            self._update_print(eventtime)
            self._run_ejects(eventtime)
            self._start_moves(eventtime)
        except Exception:
            logging.exception("vo_box_spare_slots: slot moves failed")
            self.grabs = []
        busy = self.active or self.grabs or self.ejects \
            or self.reader is not None
        return eventtime + (ACTIVE_TIME if busy else IDLE_TIME)

    def _release_done(self, eventtime):
        """Hand back the motors whose moves have run."""
        for slot in sorted(self.active):
            mover = self.movers[slot]
            entry = self.active[slot]
            if entry == "eject" and self.ejects.get(slot, {}).get("more"):
                continue
            if not mover.release(eventtime, switch_off=True):
                continue
            del self.active[slot]
            if entry == "grab":
                logging.info("vo_box_spare_slots: %s grabbed",
                             slot_label(slot))
                inserts = getattr(self.printer.lookup_object(
                    "vo_box_motion", None), "inserts", None)
                if inserts is not None:
                    inserts.grabbed(slot)
            else:
                self._eject_released(slot)

    def _start_moves(self, eventtime):
        """Start the queued grabs and ejects that may start: between prints
        all of them, while printing one at a time in queue order."""
        for slot in list(self.grabs):
            reason = self._grab_refusal(slot)
            if reason is not None:
                self._drop_grab(slot)
                logging.info("vo_box_spare_slots: %s not grabbed: %s",
                             slot_label(slot), reason)
        self.order = [slot for slot in self.order
                      if slot in self.grabs or slot in self.ejects]
        if not self.order or self._blocked(eventtime, grab=True):
            return
        ejects = not self._eject_waits(eventtime)
        # While printing each move takes its turn alone, so none starts
        # while another, a spool roll included, holds one.
        together = self._state(eventtime) != "printing"
        for slot in list(self.order):
            if slot in self.active:
                continue
            if not together and self.active:
                return
            if slot in self.ejects:
                if ejects:
                    self._start_eject(slot, self.ejects[slot], eventtime,
                                      together)
            elif self._motor_free(slot):
                self._start_grab(slot, eventtime, together)

    # ----------------------------------------------------------------- grabs
    def _drop_grab(self, slot):
        if slot in self.grabs:
            self.grabs.remove(slot)

    def _grab_refusal(self, slot):
        if not self._inlet(slot):
            return "its inlet is clear"
        # The saved slot outlives a spool that ran out, so it counts only while
        # the toolhead or the hub sensor sees filament.
        engine = self.printer.lookup_object("vo_box_motion").engine
        if slot == self._fed_slot() or slot in self._held_slots() and (
                engine.toolhead_filament() or engine.hub_filament()):
            return "its filament is loaded or at the hub"
        state = self._variables().get("slot%d" % slot)
        if state in (PARKED, LOADED, LOAD_FAILED):
            return "its filament is past the slot"
        return None

    def _start_grab(self, slot, eventtime, together):
        obj = self.slots[slot]
        mover = self._mover(slot)
        start = max(mover.earliest_start(obj, eventtime),
                    self.last_start + STAGGER)
        begin = mover.take(slot, obj, start, together)
        if begin is None:
            return
        self.grabs.remove(slot)
        self.last_start = start
        mover.queue_move(begin, GRAB_DISTANCE, GRAB_SPEED, GRAB_ACCEL)
        self.active[slot] = "grab"
        if self._variables().get("slot%d" % slot) != AT_INLET:
            self._save("slot%d" % slot, AT_INLET)
        logging.info("vo_box_spare_slots: grabbing %s", slot_label(slot))

    def _mover(self, slot):
        if slot not in self.movers:
            self.movers[slot] = SlotMover(self.motion)
        return self.movers[slot]

    # ---------------------------------------------------------------- ejects
    def cmd_VO_BOX_SLOT_EJECT(self, gcmd):
        slot = gcmd.get_int("SLOT", minval=0, maxval=15)
        label = slot_label(slot)
        if slot not in self.slots:
            raise gcmd.error("VO_BOX_SLOT_EJECT: no QIDI Box slot %s."
                             % (label,))
        eventtime = self.reactor.monotonic()
        if self._state(eventtime) != "printing":
            raise gcmd.error(
                "VO_BOX_SLOT_EJECT runs only while a print is printing. "
                "Otherwise eject with EJECT_FILAMENT_CONTROL SLOT=%d."
                % (slot,))
        if self.holds(slot):
            raise gcmd.error("VO_BOX_SLOT_EJECT: slot %s is moving."
                             % (label,))
        if not self._inlet(slot):
            raise gcmd.error("VO_BOX_SLOT_EJECT: slot %s has no filament at "
                             "its inlet." % (label,))
        if getattr(self.slots[slot], "is_drying", False):
            raise gcmd.error("VO_BOX_SLOT_EJECT: QIDI's drying is running, "
                             "so slot %s's inlet sensor isn't read."
                             % (label,))
        used = self.compute_print_slots(eventtime) or []
        if slot in used or not self._motor_free(slot):
            raise gcmd.error("VO_BOX_SLOT_EJECT: the print uses slot %s or "
                             "may switch to it." % (label,))
        self.ejects[slot] = {"moved": 0., "clear": False, "free": False,
                             "failed": False, "more": False, "began": None}
        self.order.append(slot)
        self._wake()
        if self._eject_waits(eventtime):
            gcmd.respond_info("Box slot %s ejects once the printer is done "
                              "homing, probing, or using the Box." % (label,))
        else:
            gcmd.respond_info("Ejecting Box slot %s." % (label,))

    def _run_ejects(self, eventtime):
        """Keep each running eject EJECT_AHEAD queued, or stop it."""
        for slot in sorted(self.ejects):
            eject = self.ejects[slot]
            if slot not in self.active or not eject["more"]:
                continue
            mover = self.movers[slot]
            if not mover.owns() or not mover.continues(eventtime):
                # Klipper was held up for longer than what was queued. The
                # motor is handed back, and the eject carries on from a stop.
                eject["more"] = False
                continue
            if getattr(self.slots[slot], "r_endstop_state", None) == CLEAR:
                eject["clear"] = eject["free"] = True
            if eject["clear"] or self._eject_waits(eventtime):
                self._stop_eject(eject, mover, eventtime)
                continue
            est = mover.held["stepper"].get_mcu().estimated_print_time(
                eventtime)
            while mover.held["end"] < est + EJECT_AHEAD:
                length = min(EJECT_PIECE,
                             EJECT_LIMIT - EJECT_STOP - eject["moved"])
                if length < .001:
                    self._stop_eject(eject, mover, eventtime)
                    break
                mover.queue_leg(mover.held["end"], -length, EJECT_SPEED,
                                EJECT_SPEED)
                eject["moved"] += length

    def _stop_eject(self, eject, mover, eventtime):
        """Slow the slot to a stop after what's queued."""
        if mover.owns() and mover.continues(eventtime):
            mover.queue_leg(mover.held["end"], -EJECT_STOP, EJECT_SPEED, 0.)
            eject["moved"] += EJECT_STOP
        eject["more"] = False

    def _start_eject(self, slot, eject, eventtime, together=False):
        """Take the slot's motor for its eject's first piece, or to carry on
        after a pause or a Box flow."""
        obj = self.slots[slot]
        if not eject["clear"] and not self._inlet(slot):
            # Cleared while it waited, by hand or before an interruption.
            self._finish_eject(slot, eject)
            return
        if not eject["clear"] and eject["moved"] >= EJECT_LIMIT - .001:
            eject["failed"] = True
            self._finish_eject(slot, eject)
            return
        if self._eject_waits(eventtime) or not self._motor_free(slot):
            return
        if slot in self._held_slots():
            del self.ejects[slot]
            logging.info("vo_box_spare_slots: %s eject dropped: its filament "
                         "was loaded", slot_label(slot))
            return
        mover = self._mover(slot)
        start = max(mover.earliest_start(obj, eventtime),
                    self.last_start + STAGGER)
        begin = mover.take(slot, obj, start, together)
        if begin is None:
            return
        start = self.last_start = begin
        obj.slot_not_unload = False
        if not eject["clear"]:
            self._save("slot%d" % slot, AT_INLET)
        left = EJECT_LIMIT - eject["moved"]
        if eject["clear"]:
            eject["free"] = True
            mover.queue_move(start, -EJECT_FREE, EJECT_SPEED, EJECT_ACCEL)
        elif left <= EJECT_RAMP + EJECT_STOP:
            mover.queue_move(start, -left, EJECT_SPEED, EJECT_ACCEL)
            eject["moved"] = EJECT_LIMIT
        else:
            mover.queue_leg(start, -EJECT_RAMP, 0., EJECT_SPEED)
            eject["moved"] += EJECT_RAMP
            eject["more"] = True
        self.active[slot] = "eject"
        if eject["began"] is None:
            eject["began"] = eventtime
        logging.info("vo_box_spare_slots: ejecting %s", slot_label(slot))

    def _eject_released(self, slot):
        """The eject's motor is handed back, its queued moves run: finish it,
        or leave it to carry on."""
        eject = self.ejects.get(slot)
        obj = self.slots[slot]
        obj.slot_not_unload = True
        if eject is None:
            return
        if not eject["clear"] and getattr(obj, "r_endstop_state",
                                          None) == CLEAR:
            eject["clear"] = True
        if eject["clear"] and eject["free"]:
            self._finish_eject(slot, eject)
            return
        if not eject["clear"] and eject["moved"] >= EJECT_LIMIT - .001:
            # Every piece up to the limit has run with the inlet still
            # reading filament.
            eject["failed"] = True
            self._finish_eject(slot, eject)
            return
        logging.info("vo_box_spare_slots: %s eject waits after %.0f mm",
                     slot_label(slot), eject["moved"])

    def _finish_eject(self, slot, eject):
        del self.ejects[slot]
        self.slots[slot].slot_not_unload = True
        label = slot_label(slot)
        if eject["failed"]:
            self._save("slot%d" % slot, SLOT_FAILED)
            message = ("Box slot %s eject stopped after %.0f mm with "
                       "filament still at its inlet sensor."
                       % (label, EJECT_LIMIT))
            logging.warning("vo_box_spare_slots: %s", message)
            self.gcode.respond_raw("!! " + message)
            self._record_eject(slot, eject, message)
            return
        self._record_eject(slot, eject)
        if self._variables().get("slot%d" % slot) != EMPTY:
            self._save("slot%d" % slot, EMPTY)
        logging.info("vo_box_spare_slots: %s ejected", label)
        self.gcode.respond_info("Box slot %s ejected." % (label,))

    def _record_eject(self, slot, eject, error=None):
        recorder = getattr(self.printer.lookup_object("vo_box_motion", None),
                           "recorder", None)
        if recorder is not None and eject["began"] is not None:
            recorder.past("eject", slot, eject["began"], -eject["moved"],
                          "inlet", error is None, error)

    def get_status(self, eventtime):
        moving = set(self.active)
        queued = (set(self.grabs) | set(self.ejects)) - moving
        return {"print_slots": self.print_slots,
                "print_tools": None if self.file_tools is None
                else sorted(self.file_tools),
                "moving": sorted(moving), "queued": sorted(queued)}


def load_config(config):
    return BoxSpareSlots(config)
