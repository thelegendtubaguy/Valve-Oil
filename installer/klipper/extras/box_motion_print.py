# QIDI Box tool changes, print start, resume, and runout reload for Valve Oil.
#
# A part of vo_box_motion (task 3.9), installed beside it as
# vo_box_motion_print.py. It imports nothing from vo_box_motion, which imports
# it, and reaches everything through the BoxMotion object it is given:
# - box.engine, the flow engine (FlowEngine): run() with TOOL_CHANGE_FLOW and
#   this part's own step methods (methods=), fail(), set_tool_change(),
#   save(), run_gcode(), printing(), and the slot constants;
# - box.motion.hardware, the Box slots;
# - box.feed, the loaded slot's feed (vo_box_motion_feed), or None;
# - box.takeover, which takes QIDI's commands at klippy:ready.
#
# The commands take QIDI's names (design D1), so slicer G-code, the T0-T15
# macros, and Valve Oil's macros send what they always sent.
#
# A tool change (T_MANAGER T=<n>, which T0-T15 run) runs only while a print
# is running or paused. Outside a print it moves nothing and says how to load
# a slot. During a print, with Use QIDI Box on, it follows QIDI's tool change
# (openspec/observations/qidi-box/state-and-commands.md, `.07.01` tool
# change):
# - Inside a change between two tools on one slot (TOOL_CHANGE_START), or
#   to a tool on the slot the last tool used, it saves the tool and moves
#   nothing, and the feed stays on the loaded slot.
# - A tool on no connected Box, such as T4 with one Box, or on the external
#   spool, moves to the chute, pauses the print, and vo_box_runout_continue
#   asks which slot to print it from (issue #903). A resume before that asks
#   again and leaves the print paused.
# - A tool on a Box left out until it has the Valve Oil Box firmware, or a
#   change with no Box slot recorded as loaded, pauses the print with
#   QDE_004_027.
# - Sent by the operator, rather than the print file, a tool that can't load is
#   refused before the tool is saved.
# - The loaded slot's own tool with filament at the toolhead moves nothing.
# - Anything else runs flow 13: BOX_CUT (the cut, only with filament at the
#   toolhead, then the move to the chute), BOX_UNLOAD of the loaded slot, and
#   BOX_LOAD of the new one, with no heat step or wipe. The unload and load
#   are vo_box_motion_load's steps, run with no temperature, so the nozzle
#   stays at the print's. A step that fails or raises pauses the print with
#   the flow paused on that step, unless Klipper has shut down, and RESUME
#   runs the change again from the sensors. With vo_measure_new_filaments on,
#   vo_pressure_curve then measures a filament the print loads for the first
#   time.
#   Once the motors have gone off during the print, as after the operator's
#   PRINT_END, a change that would move filament raises instead, which ends the
#   print's leftover G-code, since a pause's park would home Z onto the part
#   (vo_print_guard's position_lost). A step that turned the motors off, as a
#   failed home does, raises too. BOX_PRINT_START does the same.
# The toolhead sensor is off for the change, as QIDI's tool change turns it
# off, so an unload's filament leaving it isn't a runout.
#
# The rest of a slot that ran out. When the loaded slot's inlet is clear and
# the toolhead sensor still sees filament, its tail is in the tube and the
# Box can't pull it back. With QIDI's auto_reload_detect on, a change to
# another slot, and a resume or print start that loads one, first purges the
# rest at the chute until the toolhead sensor clears, as QIDI's tool change
# does, then loads. It purges 100 mm at a time with the part fan at full, and
# after each the nozzle is wiped and the waste dropped, so it doesn't build
# up. After 4 m the print pauses with QDE_004_017 if the sensor hasn't
# cleared; QIDI's stopped at 5 m. The tail can be the whole tube from the
# Box, 2 to 3 m. The operator then pulls it out and resumes. The slot's tools
# move to the slot its backup order or the runout setting picks
# (vo_box_runout_continue's move_tools), for when the print next needs them,
# also on that resume.
#
# A print that ends with the rest still at the toolhead leaves it there. The
# slot is kept in RUN_OUT until the toolhead sensor clears, and run_out in
# vo_box_motion's status names it between prints, with whether to ask the
# operator about it. VO_BOX_PURGE_REST purges it (step BOX_PURGE), a load
# purges it first, and an unload, or an eject of that slot, is refused, since
# its slot motor has nothing to pull. LEAVE=1 stops the question.
#
# TOOL_CHANGE_START F=<from> T=<to> and TOOL_CHANGE_END wrap a print's
# filament change. Between them vo_box_motion's tool_change is on, and Valve
# Oil UI and the VO screen hide spare-slot ejects. For a change between two
# tools on one slot, TOOL_CHANGE_START moves to the chute and every move is
# dropped until TOOL_CHANGE_END, as QIDI's does. A change left without its
# end is ended at the next print start or cancel.
#
# BOX_PRINT_START EXTRUDER=<tool> HOTENDTEMP=<temperature> is the Box part
# of print start: with Use QIDI Box on, it moves to the chute, heats, and
# loads the tool's slot as a tool change does, unloading another slot first,
# and arms the feed. A failure pauses the print, which print start's load
# retry then shows.
#
# TRY_RESUME_PRINT is the Box part of RESUME. It loads the running tool's
# slot as a tool change does, heating first to the temperature the pause
# saved, and calls RESUME_PRINT only once filament is at the toolhead.
# vo_box_runout_continue continues a runout this way, by saving the slot for
# the tool and running RESUME. With Use QIDI Box off, or no Box, it resumes
# only with filament at the toolhead, as QIDI's does.
#
# RESUME_PRINT_1, which QIDI's stock Q2 RESUME_1 sends, loads the running
# tool's slot the same way for a paused print and leaves it paused with the
# nozzle off, as any load during a pause does. QIDI's shut Klipper down for a
# tool on no connected Box, and with no print paused it could extrude away
# from the chute, so then it fails.
#
# BOX_SAVE does nothing. QIDI's saves what its RS485 Boxes were assigned with
# a function its save_variables doesn't have, which shut Klipper down.
#
# QIDI's distance-based runout (AUTO_RELOAD_FUNC SLOT=<slot>) does nothing,
# so the toolhead sensor takes the runout (openspec pause-cancel-and-resume).
# AUTO_RELOAD_FILAMENT, from stock runout G-code, marks a Box runout for
# vo_box_runout_continue. BUFFER_MONITORING and INIT_SYNC_BUFFER_STATE, which
# QIDI's Q2 change G-code sends, do nothing, since the Box feed replaces the
# Q2's buffer monitoring (design D6).
#
# vo_box_flow_recovery lets moves through a cancelled part during a filament
# change and a tool change, and vo_box_humidity checks the Box of the slot a
# print start or tool change takes. This part calls them.

import contextlib
import logging

TOOLHEAD_SENSOR = "filament_switch_sensor filament_switch_sensor"
SENSOR_SCRIPT = "SET_FILAMENT_SENSOR SENSOR=filament_switch_sensor ENABLE=%d"
PART_FAN = "fan_generic cooling_fan"
# QIDI's codes: a tool with no Box slot, filament at the hub with no slot
# recorded, and a purge that never cleared the toolhead sensor.
CODE_NO_SLOT = "QDE_004_027"
CODE_UNRECOGNIZED = "QDE_004_021"
CODE_PURGE = "QDE_004_017"
# One purge of a slot's rest at the chute: QIDI's flush_all_filament cycle,
# with Valve Oil's own wipe and waste drop, which end at the chute. And what
# QIDI pushes once the sensor clears, wiped and dropped too, since the change
# that follows neither cuts nor wipes.
PURGE_LENGTH = 100.
# Saved variable: {"slot": the loaded slot that ran out, "leave": 1 once the
# operator leaves its rest in}, until the toolhead sensor clears.
RUN_OUT = "vo_box_run_out"
PURGES = 40
PURGE_WIPE = ("M106 S255\nM400\nG4 P5000\nVO_WIPE_NOZZLE_DROP\n"
              "RESTORE_GCODE_STATE NAME=vo_runout_purge")
PURGE_SCRIPT = ("SAVE_GCODE_STATE NAME=vo_runout_purge\nM83\n"
                "G1 E%g F300\nG1 E-2 F1800\n%s" % (PURGE_LENGTH, PURGE_WIPE))
PURGE_END = ("SAVE_GCODE_STATE NAME=vo_runout_purge\nM83\nG1 E25 F300\n%s"
             % (PURGE_WIPE,))
# QIDI's resume heats to this without a temperature saved at the pause.
RESUME_TEMPERATURE = 250.
DESCS = {
    "T_MANAGER": "Change a print's tool to the QIDI Box slot of T=<tool>",
    "TOOL_CHANGE_START": "Start a print's filament change from tool F to T",
    "TOOL_CHANGE_END": "End a print's filament change",
    "CLEAR_TOOLCHANGE_STATE": "End a print's filament change",
    "BOX_PRINT_START": "Load the QIDI Box slot of EXTRUDER=<tool> for print "
                       "start",
    "TRY_RESUME_PRINT": "Load the running tool's QIDI Box slot, then resume "
                        "the print",
    "RESUME_PRINT_1": "Load the running tool's QIDI Box slot and leave the "
                      "print paused",
    "BOX_SAVE": "Does nothing; USB Boxes have nothing to save",
    "AUTO_RELOAD_FUNC": "Does nothing; the toolhead sensor takes a Box "
                        "runout",
    "AUTO_RELOAD_FILAMENT": "Mark a Box runout for vo_box_runout_continue",
    "BUFFER_MONITORING": "Does nothing; the Box feeds the print itself",
    "INIT_SYNC_BUFFER_STATE": "Does nothing; the Box feeds the print itself",
}


class DropMoves:
    """QIDI's ToolChange as the G-code move transform: every move is dropped
    until remove()."""

    def __init__(self, gcode_move):
        self.gcode_move = gcode_move
        self.next_transform = gcode_move.set_move_transform(self, force=True)

    def move(self, newpos, speed):
        pass

    def get_position(self):
        return self.next_transform.get_position()

    def remove(self):
        """Take this out of the transform chain, wherever another transform
        has put itself since, then take Klipper's position as the G-code's."""
        gcode_move = self.gcode_move
        current = gcode_move.move_transform
        if current is self:
            gcode_move.set_move_transform(self.next_transform, force=True)
        else:
            while current is not None \
                    and getattr(current, "next_transform", None) is not self:
                current = getattr(current, "next_transform", None)
            if current is not None:
                current.next_transform = self.next_transform
        gcode_move.reset_last_position()


class PrintFlows:
    # QIDI's commands this part runs instead of QIDI's (design D1), taken at
    # klippy:ready.
    COMMANDS = tuple(DESCS)
    # QIDI's triggers this part handles (design D2), as (trigger, method).
    # vo_box_motion_insert dispatches the inlet and hub sensors here.
    CUTS = ()

    def __init__(self, box):
        self.box = box
        self.engine = box.engine
        self.printer = box.printer
        self.gcode = box.gcode
        # While a change between two tools on one slot drops moves.
        self.same_slot = None
        # The slot that ran out whose rest the purge didn't clear, until a
        # later change moves its tools or the print ends.
        self.unpurged = None
        for name in self.COMMANDS:
            box.takeover.command(name, getattr(self, "cmd_" + name),
                                 DESCS[name])
        for trigger, method in self.CUTS:
            box.takeover.cut(trigger, getattr(self, method))
        # Klipper resets the print file at every print start and cancel.
        # vo-actor: a print starting or ended; drops only a flow that waits,
        # paused, and turns the hotend off only with no print running or
        # paused.
        self.printer.register_event_handler("virtual_sdcard:reset_file",
                                            self._reset_file)

        self.engine.step("BOX_PURGE", self.box_purge)
        self.gcode.register_command("VO_BOX_PURGE_REST", self.cmd_PURGE_REST,
                                    desc=self.cmd_PURGE_REST_help)
        # vo-actor: Klipper start; follows the toolhead sensor, to forget the
        # slot that ran out once its rest is gone. It only saves a variable.
        self.printer.register_event_handler("klippy:ready", self._ready)

    def _ready(self):
        helper = getattr(self.printer.lookup_object(TOOLHEAD_SENSOR, None),
                         "runout_helper", None)
        noted = getattr(helper, "note_filament_present", None)
        if noted is not None:
            def note(eventtime, present, *args, **kwargs):
                if not present:
                    self._forget_run_out()
                return noted(eventtime, present, *args, **kwargs)
            helper.note_filament_present = note

    # ------------------------------------------------------------- state
    def _variables(self):
        return self.engine.variables()

    def _box_on(self):
        return str(self._variables().get("enable_box", 0)).strip() == "1"

    def _slots(self):
        return self.box.motion.hardware.slots

    def _tool(self):
        """The tool QIDI's extrude_state names, or None."""
        try:
            tool = int(self._variables().get("extrude_state", -1))
        except (TypeError, ValueError):
            return None
        return tool if 0 <= tool < 16 else None

    def _tool_slot(self, tool):
        number = self.engine.slot_number(
            self._variables().get("value_t%d" % (tool,)))
        return tool if number is None else number

    def _label(self, slot):
        if slot == self.engine.EXTERNAL_SLOT:
            return "the external spool"
        return self.engine.slot_label(slot)

    def _unusable(self, slot):
        """Why SLOT can't be loaded by a tool change, or None."""
        if slot == self.engine.EXTERNAL_SLOT:
            return "the external spool, which a Box tool change can't load"
        if slot not in self._slots():
            return "%s, which is on no connected QIDI Box" % (
                self._label(slot),)
        feed = self.box.feed
        refusal = feed.refusal(slot) if feed is not None else None
        if refusal is not None:
            return "%s, which can't load since %s" % (self._label(slot),
                                                      refusal)
        return None

    def _inlet_filament(self, slot):
        """SLOT's inlet sensor: True with filament, None if unknown."""
        obj = self._slots().get(slot)
        state = getattr(obj, "r_endstop_state", None)
        if state is None and callable(getattr(obj, "get_status", None)):
            state = obj.get_status(None).get("runout_button")
        return None if state is None else not state

    def tool_off_box(self, tool):
        """The slot TOOL is mapped to when Use QIDI Box is on and the slot is
        on no connected Box, such as T4's with one Box, or the external spool;
        else None."""
        if not self._box_on() or not self._slots():
            return None
        slot = self._tool_slot(tool)
        return None if slot in self._slots() else slot

    def _ran_out(self, loaded, target):
        """Whether LOADED, a Box slot other than TARGET, ran out with its tail
        still at the toolhead, or pulled out there after a purge that didn't
        clear it, and QIDI's auto_reload_detect is on."""
        return loaded != target and loaded in self._slots() \
            and str(self._variables().get("auto_reload_detect", 0)).strip() \
            == "1" \
            and self._inlet_filament(loaded) is False \
            and (self.engine.toolhead_filament() or self.unpurged == loaded)

    # ------------------------------------------- the rest of a slot that ran out
    def _run_out_record(self):
        saved = self._variables().get(RUN_OUT)
        return saved if isinstance(saved, dict) else {}

    def note_run_out(self, slot):
        """Remember that SLOT, the loaded slot, ran out: its inlet cleared with
        its filament at the toolhead. Once the tail is past the hub, or new
        filament is in the slot, no sensor tells its rest from another's."""
        if self.engine.loaded_slot() == slot \
                and self.engine.toolhead_filament():
            self.engine.save(RUN_OUT, {"slot": slot})

    def _forget_run_out(self):
        if self._variables().get(RUN_OUT) is None:
            return
        try:
            self.engine.save(RUN_OUT, None)
        except Exception:
            logging.exception("vo_box_motion: forgetting the slot that ran "
                              "out failed")

    def run_out(self):
        """The slot that ran out whose rest is at the toolhead, where the Box
        can't pull it back; or None."""
        engine = self.engine
        loaded = engine.loaded_slot()
        if loaded not in self._slots() or not engine.toolhead_filament():
            return None
        if self._run_out_record().get("slot") == loaded or (
                engine.hub_filament()
                and self._inlet_filament(loaded) is False):
            return loaded
        return None

    def run_out_status(self):
        """Between prints, the slot whose rest can be purged, and whether to
        ask about it: until the operator leaves it, and unless a queued print
        that can start purges it first."""
        slot = None if self.engine.printing() else self.run_out()
        if slot is None:
            return None
        queue = self.printer.lookup_object("vo_print_queue", None)
        waits = (getattr(queue, "status", None) or {}).get("next") is not None
        return {"slot": slot, "ask": self.engine.flow is None and not waits
                and not self._run_out_record().get("leave")}

    def box_purge(self, flow):
        """BOX_PURGE: the rest of the slot that ran out, purged at the chute,
        and the slot no longer loaded. New filament in the slot is then
        grabbed."""
        slot = flow.data.setdefault("rest", self.run_out())
        if slot is None:
            return True
        feed = self.box.feed
        if feed is not None and feed.armed is not None:
            feed.stop(feed.armed[1])
        if not self._purge_rest(slot, flow):
            return False
        self.engine.save_none_loaded()
        self.box.loads.record_hub(slot, True)
        loads_it = flow.flow_id == self.engine.PURGE_LOAD_FLOW \
            and flow.slot == slot
        if self._inlet_filament(slot) and not loads_it:
            self.box.inserts.grab(slot, idle=not self.engine.printing())
        return True

    cmd_PURGE_REST_help = ("Purge the rest of a QIDI Box slot that ran out at "
                           "the chute, or LEAVE=1 to stop being asked")

    def cmd_PURGE_REST(self, gcmd):
        engine = self.engine
        if engine.printing():
            raise gcmd.error("VO_BOX_PURGE_REST not run: a print is %s. The "
                             "print purges the rest itself before it uses "
                             "another slot." % (engine.print_state(),))
        slot = self.run_out()
        if slot is None:
            raise gcmd.error("VO_BOX_PURGE_REST not run: no filament of a Box "
                             "slot that ran out is in the toolhead.")
        if gcmd.get_int("LEAVE", 0, minval=0, maxval=1):
            engine.save(RUN_OUT, {"slot": slot, "leave": 1})
            return
        self.box.loads.purge_run_out(slot)

    def _arm(self, slot):
        if self.box.feed is not None:
            self.box.feed.arm(slot)

    def _pause_print(self):
        if self.engine.print_state() == "printing":
            self.engine.run_gcode("PAUSE")

    def position_lost(self):
        """Why the print can't go on or pause, or None."""
        guard = self.printer.lookup_object("vo_print_guard", None)
        if guard is None or not guard.position_lost():
            return None
        return guard.POSITION_LOST

    def _hook(self, name, method, *args):
        """Run another Valve Oil module's hook, if it's there."""
        call = getattr(self.printer.lookup_object(name, None), method, None)
        if not callable(call):
            return
        try:
            call(*args)
        except Exception:
            logging.exception("vo_box_motion: %s's %s failed", name, method)

    @contextlib.contextmanager
    def _part_fan_kept(self):
        """The part fan back at its speed from before, after a purge at full
        or a load that turned it off."""
        fan = self.printer.lookup_object(PART_FAN, None)
        speed = None if fan is None else fan.get_status(
            self.printer.get_reactor().monotonic()).get("speed", 0.) or 0.
        try:
            yield
        finally:
            if speed is not None and not self.printer.is_shutdown() and abs(
                    (fan.get_status(self.printer.get_reactor().monotonic())
                     .get("speed", 0.) or 0.) - speed) > .005:
                self.engine.run_gcode(
                    "SET_FAN_SPEED FAN=cooling_fan SPEED=%.3f" % (speed,))

    @contextlib.contextmanager
    def _sensor_off(self):
        """The toolhead sensor off while a Box change moves filament, and back
        on after if it was on, as QIDI's tool change does."""
        helper = getattr(self.printer.lookup_object(TOOLHEAD_SENSOR, None),
                         "runout_helper", None)
        enabled = bool(getattr(helper, "sensor_enabled", False))
        if enabled:
            self.engine.run_gcode(SENSOR_SCRIPT % (0,))
        try:
            yield
        finally:
            if enabled and not self.printer.is_shutdown():
                self.engine.run_gcode(SENSOR_SCRIPT % (1,))

    @contextlib.contextmanager
    def _change_scope(self, flow):
        """Each run of flow 13. The pause after a failed step turned the
        nozzle off, so FLOW_RETRY heats it first, as RESUME does, and turns
        it off again after, since the print stays paused until RESUME."""
        if not flow.data.get("ran"):
            flow.data["ran"] = True
            yield
            return
        try:
            with self._sensor_off():
                self.engine.run_gcode("MOVE_TO_TRASH\nM109 S%g" % (max(
                    flow.temperature or self._resume_temperature(),
                    self.engine.hotend_target()),))
                yield
        finally:
            if not self.engine.print_running():
                self.engine._heater_off()

    # ----------------------------------------------------- tool change steps
    def _goes_on(self, flow):
        """Whether flow 13 goes on with a load of its slot that stopped with
        the filament at the toolhead, so nothing is cut or unloaded."""
        return flow.unloading_slot == flow.slot \
            and self.engine.toolhead_filament() \
            and self.engine.load_unfinished(flow.slot)

    def tool_change_cut(self, flow):
        """BOX_CUT of flow 13: the cut, with filament at the toolhead, then
        the move to the chute, as QIDI's tool change does."""
        if self.engine.toolhead_filament() and not self._goes_on(flow):
            self.engine.run_gcode("CUT_FILAMENT_1\nM400")
        self.engine.run_gcode("MOVE_TO_TRASH")
        return True

    def tool_change_unload(self, flow):
        """BOX_UNLOAD of flow 13: vo_box_motion_load's unload of the loaded
        slot, when it has filament at the hub or the toolhead."""
        if self._goes_on(flow):
            return True
        slot = flow.unloading_slot
        toolhead = self.engine.toolhead_filament()
        if slot is None or slot == self.engine.EXTERNAL_SLOT:
            if toolhead:
                return self.engine.fail(
                    "The toolhead has filament that isn't from a Box slot. "
                    "Unload it, then try again.")
            return True
        if not toolhead and not self.engine.hub_filament():
            return True
        return self._step("BOX_UNLOAD", flow)

    def tool_change_load(self, flow):
        """BOX_LOAD of flow 13: vo_box_motion_load's load of the new slot."""
        return self._step("BOX_LOAD", flow)

    def _step(self, name, flow):
        method = self.engine.methods.get(name)
        if method is None:
            raise self.printer.command_error(
                "Valve Oil has no %s step" % (name,))
        return method(flow)

    # ---------------------------------------------------------- the change
    def _change(self, target, temperature=None, kind="change"):
        """Bring TARGET's filament to the toolhead: purge the rest of a slot
        that ran out, then flow 13 unless TARGET is already loaded. True once
        its filament is at the toolhead, with the feed armed on it. A failed
        step leaves flow 13 paused on it; a step that raises raises."""
        engine = self.engine
        loaded = engine.loaded_slot()
        if engine.at_toolhead(target):
            self._arm(target)
            return True
        if engine.external_at_hub():
            return engine.fail("%s can't load: %s, then try again." % (
                self._label(target), engine.EXTERNAL_AT_HUB),
                CODE_UNRECOGNIZED)
        if engine.hub_filament() and loaded == engine.EXTERNAL_SLOT:
            return engine.fail(
                "Filament is at the Box hub, but no Box slot is recorded as "
                "loaded, so %s can't load. Unload the filament at the hub, "
                "then try again." % (self._label(target),), CODE_UNRECOGNIZED)
        if self._ran_out(loaded, target):
            self.unpurged = loaded
            if engine.toolhead_filament():
                self.box.recorder.prepare(kind)
                if not self._purge_rest(loaded):
                    self.box.recorder.end("failed")
                    return False
            moved = getattr(self.printer.lookup_object(
                "vo_box_runout_continue", None), "move_tools", None)
            if callable(moved):
                picked, _why = moved(loaded)
                if picked is not None:
                    self.gcode.respond_info(
                        "%s's tools now use %s." % (self._label(loaded),
                                                    self._label(picked)))
        self.unpurged = None
        unloading = None if loaded == engine.EXTERNAL_SLOT else loaded
        done = engine.run(engine.TOOL_CHANGE_FLOW, target,
                          unloading_slot=unloading, temperature=temperature,
                          kind=kind, scope=self._change_scope,
                          methods={"BOX_CUT": self.tool_change_cut,
                                   "BOX_UNLOAD": self.tool_change_unload,
                                   "BOX_LOAD": self.tool_change_load})
        if not done:
            return False
        if not engine.toolhead_filament():
            return engine.fail("%s loaded, but the toolhead sensor sees no "
                               "filament." % (self._label(target),))
        self._arm(target)
        return True

    def _purge_rest(self, slot, flow=None):
        """Purge the rest of SLOT's filament at the chute until the toolhead
        sensor clears; False, with QDE_004_017, if it never does, or once
        FLOW, the flow it's a step of, was stopped."""
        label = self._label(slot)
        limit = PURGES * PURGE_LENGTH
        logging.info("vo_box_motion: %s ran out with its tail at the "
                     "toolhead; purging it, up to %.0f mm", label, limit)
        self.gcode.respond_info(
            "%s ran out. Purging the rest of its filament at the chute%s."
            % (label, "" if flow is not None and flow.flow_id
               == self.engine.PURGE_FLOW else " before the next slot loads"))
        purged = 0.
        with self._part_fan_kept(), self.box.recorder.extruding():
            self.engine.run_gcode("MOVE_TO_TRASH")
            while self.engine.toolhead_filament():
                if flow is not None:
                    if self.engine.flow is not flow:
                        return False
                    flow.data["purged"] = purged
                    self.engine._publish()
                if purged >= limit:
                    return self.engine.fail(
                        "The rest of %s's filament didn't clear the toolhead "
                        "sensor after %.0f mm of purging. Pull it out of the "
                        "toolhead, then %s." % (
                            label, purged, "resume" if flow is None
                            else "retry"), CODE_PURGE)
                self.engine.run_gcode(PURGE_SCRIPT)
                purged += PURGE_LENGTH
            self.engine.run_gcode(PURGE_END)
        logging.info("vo_box_motion: %s's rest purged, %.0f mm", label,
                     purged)
        return True

    def _resume_temperature(self):
        """The nozzle temperature the pause saved, as QIDI's resume reads it,
        or QIDI's 250 °C without one."""
        resume = self.printer.lookup_object("gcode_macro RESUME_PRINT", None)
        variables = getattr(resume, "variables", None) or {}
        for name in ("saved_extruder_temp", "etemp"):
            try:
                value = float(variables.get(name, 0.))
            except (TypeError, ValueError):
                continue
            if value > 0.:
                return value
        return RESUME_TEMPERATURE

    def _failed(self, what, error, then):
        """Say on the console why WHAT stopped: the step and ERROR, or the
        paused flow's error, then THEN. A step that raised is an error line;
        one that failed said so itself with engine.fail, so this is info. The
        status carries it too, for the screens."""
        self.engine.hold_print(error)
        flow = self.engine.flow
        step = flow.current_step if flow is not None else None
        reason = error
        if reason is None:
            reason = (self.engine.error or {}).get("message")
        message = "%s stopped%s" % (what, " at %s" % (step,) if step else "")
        if reason:
            message += ": %s" % (str(reason).rstrip("."),)
        message += then
        if error is not None:
            self.gcode.respond_raw("!! " + message)
        else:
            self.gcode.respond_info(message)

    # ------------------------------------------------------------- triggers
    def on_hub(self, eventtime, state):
        """The hub sensor changed while printing (0 with filament). QIDI's
        callback started its distance-based runout watch here; the toolhead
        sensor takes the runout instead."""
        if state:
            logging.info("vo_box_motion: the hub cleared while printing; the "
                         "toolhead sensor takes any runout")

    def on_inlet_runout(self, slot):
        """The inlet of the slot printing cleared: its tail goes on through
        the tube until the toolhead sensor runs out."""
        logging.info("vo_box_motion: %s's inlet cleared while printing from "
                     "it; the print uses the rest in the tube",
                     self._label(slot))

    # ------------------------------------------------------------- commands
    def cmd_T_MANAGER(self, gcmd):
        tool = gcmd.get_int("T", minval=0, maxval=15)
        engine = self.engine
        if not engine.printing():
            gcmd.respond_info(
                "T%d not run: a Box tool change runs only during a print. To "
                "load a slot, use Load on the QIDI Box card or "
                "LOAD_FILAMENT_CONTROL SLOT=<n>." % (tool,))
            return
        if not self._box_on() or not self._slots():
            return
        self._hook("vo_box_humidity", "slot_taken", self._tool_slot(tool),
                   False)
        if self.same_slot is not None:
            # Between two tools on one slot, as QIDI's exclude_tool.
            return
        target = self._tool_slot(tool)
        why = self._unusable(target)
        if self.tool_off_box(tool) is not None and engine.from_print_file():
            self._pause_for_a_slot(gcmd, tool)
            return
        if why is not None and not engine.from_print_file():
            raise gcmd.error("T%d not run: it uses %s." % (tool, why))
        previous = self._tool()
        loaded = engine.loaded_slot()
        at_toolhead = engine.at_toolhead(target)
        if at_toolhead or (previous is not None
                           and self._tool_slot(previous) == target):
            engine.save("extrude_state", tool)
            if at_toolhead:
                self._arm(target)
            return
        lost = self.position_lost()
        if lost is not None:
            raise gcmd.error("T%d not run: %s" % (tool, lost))
        engine.save("extrude_state", tool)
        if why is not None or loaded == engine.EXTERNAL_SLOT:
            engine.fail("T%d can't load: %s." % (
                tool, why or "no Box slot is recorded as loaded"),
                CODE_NO_SLOT)
            engine.hold_print()
            self._pause_print()
            return
        logging.info("vo_box_motion: T%d: tool change to %s", tool,
                     self._label(target))
        recovery = self.printer.lookup_object("vo_box_flow_recovery", None)
        through_parts = contextlib.nullcontext() if recovery is None \
            else recovery.tool_change()
        try:
            with through_parts, self._sensor_off(), self._part_fan_kept():
                done = self._change(target)
                if done:
                    self._measure_new(tool, previous)
        except self.printer.command_error as e:
            if self.printer.is_shutdown() or self.position_lost():
                raise
            done, error = False, e
        else:
            error = None
        if done:
            return
        if not engine.printing():
            # Cancelled while the change ran.
            self._drop_change()
            return
        self._failed("T%d" % (tool,), error, ". The print is paused, and "
                     "RESUME tries the tool change again.")
        self._pause_print()

    def _measure_new(self, tool, previous):
        """Measure a filament the print loads for the first time, at the
        chute before the slicer's flush, with vo_measure_new_filaments on."""
        curve = self.printer.lookup_object("vo_pressure_curve", None)
        if curve is not None and self.engine.from_print_file():
            curve.measure_new(tool, previous)

    def _pause_for_a_slot(self, gcmd, tool):
        """The print file's change to a tool with no Box slot: go to the
        chute, save the tool for the resume, ask which slot to print it from,
        and pause. The resume goes back to where the pause was, and the file
        purges from there."""
        lost = self.position_lost()
        if lost is not None:
            raise gcmd.error("T%d not run: %s" % (tool, lost))
        recovery = self.printer.lookup_object("vo_box_flow_recovery", None)
        with contextlib.nullcontext() if recovery is None \
                else recovery.tool_change():
            self.engine.run_gcode("_VO_MOVE_TO_TRASH_MOTION")
        self.engine.save("extrude_state", tool)
        self.engine.run_gcode("_VO_ASK_TOOL_SLOT")
        self._pause_print()

    def cmd_TOOL_CHANGE_START(self, gcmd):
        if not self.engine.printing():
            logging.info("vo_box_motion: TOOL_CHANGE_START with no print "
                         "running; ignored")
            return
        self._hook("vo_box_flow_recovery", "start_filament_change")
        if not self._box_on():
            return
        self.engine.set_tool_change(True)
        self.box.recorder.begin_change()
        start = gcmd.get_int("F", -1)
        end = gcmd.get_int("T", -1)
        if 0 <= start < 16 and 0 <= end < 16 and self.same_slot is None \
                and self._tool_slot(start) == self._tool_slot(end):
            logging.info("vo_box_motion: T%d and T%d use %s; the change's "
                         "moves are dropped until TOOL_CHANGE_END", start, end,
                         self._label(self._tool_slot(end)))
            self.engine.run_gcode("MOVE_TO_TRASH")
            self.same_slot = DropMoves(
                self.printer.lookup_object("gcode_move"))

    def cmd_TOOL_CHANGE_END(self, gcmd):
        self._end_change()
        self._hook("vo_box_flow_recovery", "end_filament_change")

    def _reset_file(self):
        self.unpurged = None
        self._end_change()
        # A flow still waiting on a failed step, or for the external spool's
        # filament, would go on over the print that starts, and a failed tool
        # change ends with its print.
        flow = self.engine.flow
        if flow is not None and flow.paused:
            self.engine._drop("a print started or ended")
            # Nothing else would turn its heat off when only a file is
            # chosen. A print that starts sets its own.
            self.engine.cool_stopped()

    def _drop_change(self):
        """A failed tool change ends with its print, with nothing left to
        retry."""
        flow = self.engine.flow
        if flow is not None and flow.paused \
                and flow.flow_id == self.engine.TOOL_CHANGE_FLOW:
            self.engine._drop("the print ended")

    def cmd_CLEAR_TOOLCHANGE_STATE(self, gcmd):
        self.engine.set_tool_change(False)
        self.box.recorder.end_change()

    def _end_change(self):
        """End a filament change: its moves go through again."""
        self.engine.set_tool_change(False)
        self.box.recorder.end_change()
        same_slot, self.same_slot = self.same_slot, None
        if same_slot is not None:
            same_slot.remove()
            logging.info("vo_box_motion: moves go through again")

    def cmd_BOX_PRINT_START(self, gcmd):
        tool = gcmd.get_int("EXTRUDER", 0, minval=0, maxval=15)
        temperature = max(0., gcmd.get_float("HOTENDTEMP", 0.))
        if not self._slots():
            return
        self._end_change()
        engine = self.engine
        engine.save("extrude_state", tool)
        if not self._box_on():
            return
        lost = self.position_lost()
        if lost is not None:
            raise gcmd.error("BOX_PRINT_START not run: %s" % (lost,))
        target = self._tool_slot(tool)
        self._hook("vo_box_humidity", "slot_taken", target, True)
        why = self._unusable(target)
        if why is not None:
            engine.fail("T%d can't load: it uses %s." % (tool, why),
                        CODE_NO_SLOT)
            engine.hold_print()
            self._pause_print()
            return
        logging.info("vo_box_motion: print start loads %s for T%d",
                     self._label(target), tool)
        engine.run_gcode("MOVE_TO_TRASH\nM109 S%g" % (temperature,))
        engine.flow_heated()
        try:
            with self._sensor_off():
                done = self._change(target, temperature, "start")
        except self.printer.command_error as e:
            if self.printer.is_shutdown() or self.position_lost():
                raise
            done, error = False, e
        else:
            error = None
        if not done:
            self._failed("Print start's load of %s" % (self._label(target),),
                         error, ".")
            self._pause_print()
            engine.load_failed()

    def cmd_TRY_RESUME_PRINT(self, gcmd):
        self._load_paused(gcmd, self._resume_print)

    def cmd_RESUME_PRINT_1(self, gcmd):
        if not self.engine.print_paused():
            raise gcmd.error("RESUME_PRINT_1 loads a paused print's filament, "
                             "and no print is paused.")
        # RESUME heats again.
        self._load_paused(gcmd, self.engine._heater_off)

    def cmd_BOX_SAVE(self, gcmd):
        logging.info("vo_box_motion: BOX_SAVE does nothing; USB Boxes have "
                     "nothing to save")

    def _load_paused(self, gcmd, loaded):
        """Load the running tool's slot unless it's loaded, then call
        LOADED() once its filament is at the toolhead."""
        engine = self.engine
        engine.refuse_while_loading(gcmd)
        runout = self.printer.lookup_object("vo_box_runout_continue", None)
        if runout is not None and runout.tool_without_slot() is not None:
            engine.run_gcode("_VO_ASK_TOOL_SLOT")
            return
        if not self._box_on() or not self._slots():
            # QIDI's resume without a Box: only with filament at the toolhead.
            if engine.toolhead_filament():
                loaded()
            else:
                engine.run_gcode("M118 Please load filament")
            return
        tool = self._tool()
        if tool is None:
            engine.run_gcode("M118 Printer resume failed")
            return
        target = self._tool_slot(tool)
        why = self._unusable(target)
        if why is not None:
            # A resume sent just as the print ends finds no print to pause.
            engine.cool_stopped()
            raise gcmd.error("The print stays paused: T%d uses %s. Map T%d to "
                             "a connected slot, then resume." % (tool, why,
                                                                 tool))
        printing = engine.printing()

        def ended():
            if not printing or engine.printing():
                return False
            logging.info("vo_box_motion: the print ended during its resume")
            self._drop_change()
            return True
        engine.run_gcode("MOVE_TO_TRASH")
        if ended():
            return
        if engine.at_toolhead(target):
            flow = engine.flow
            if flow is not None and flow.paused:
                # A failed tool change the operator finished by hand. A flow
                # of no print's also turns its heat off.
                if engine.printing():
                    engine._drop("the print resumed")
                else:
                    engine.stop()
            loaded()
            return
        temperature = self._resume_temperature()
        engine.run_gcode("M109 S%g" % (temperature,))
        if ended():
            return
        error = None
        try:
            with self._sensor_off():
                done = self._change(target, temperature)
        except self.printer.command_error as e:
            if self.printer.is_shutdown():
                raise
            done, error = False, e
        if ended():
            return
        if done and engine.toolhead_filament():
            loaded()
            return
        # Nobody may be there for hours, and the next resume heats again.
        engine._heater_off()
        self._failed("The load of %s" % (self._label(target),), error,
                     ", so the print stays paused.")

    def _resume_print(self):
        # exclude_object lets its first 5 extrusions through to learn where
        # the extruder is, also in a part cancelled during the pause, and a
        # resume of the loaded slot extrudes nothing before the part.
        self._hook("vo_box_flow_recovery", "learn_extruder_position")
        self.engine.run_gcode("RESUME_PRINT")

    def cmd_AUTO_RELOAD_FUNC(self, gcmd):
        # QIDI's distance-based runout. The toolhead sensor takes it instead.
        logging.info("vo_box_motion: ignored QIDI's AUTO_RELOAD_FUNC %s; the "
                     "toolhead sensor takes the runout",
                     gcmd.get_command_parameters())

    def cmd_AUTO_RELOAD_FILAMENT(self, gcmd):
        # Stock runout G-code's, with auto_reload_detect on: a Box runout,
        # which vo_box_runout_continue continues or leaves to the operator.
        if self.engine.printing():
            self.engine.run_gcode(
                "SET_PRINT_SUB_STATUS SUB_STATUS=box_filament_exhausted")

    def cmd_BUFFER_MONITORING(self, gcmd):
        logging.info("vo_box_motion: BUFFER_MONITORING does nothing; the Box "
                     "feeds the print")

    def cmd_INIT_SYNC_BUFFER_STATE(self, gcmd):
        logging.info("vo_box_motion: INIT_SYNC_BUFFER_STATE does nothing; the "
                     "Box feeds the print")
