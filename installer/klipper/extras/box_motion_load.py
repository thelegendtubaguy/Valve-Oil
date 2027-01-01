# QIDI Box loads, unloads, and ejects for Valve Oil.
#
# A part of vo_box_motion (design D5, the load, unload, eject, and load
# recovery; tasks 3.6 to 3.8), installed beside it as vo_box_motion_load.py.
# It imports nothing from vo_box_motion, which imports it, and reaches
# everything through the BoxMotion object it is given:
# - box.engine, the flow engine (FlowEngine): select_flow(), run(), fail(),
#   start_wipe(), save(), wait(), run_gcode(), printing(), and the slot and
#   flow constants;
# - box.motion, the slot primitives (SlotMotion: borrow, move, home, gear,
#   ungear, reset_step_clock);
# - box.values(slot) and box.approach_limit(slot), the motion settings;
# - box.feed, the loaded slot's feed (vo_box_motion_feed), or None;
# - box.takeover, which takes QIDI's commands at klippy:ready.
# The rules that stay with vo_box_flow_recovery (design D10) are called
# there: the bed drop and X/Y-only homing, the part fan after chute wipes,
# the cold-flow request, caught filament at the toolhead and the unload's log
# line, and which slot's filament is at the hub.
#
# The commands (design D1) keep QIDI's names: LOAD_, UNLOAD_, and
# EJECT_FILAMENT_CONTROL SLOT=<n> (16 is the external spool), with COLD=0 or 1
# for an unload or eject, and QIDI's older UNLOAD_FILAMENT, E_LOAD, E_UNLOAD,
# EXTRUDER_LOAD, EXTRUDER_UNLOAD, SLOT_UNLOAD, and TIGHTEN_FILAMENT. M603
# and M604 (vo-macros) run UNLOAD_ and LOAD_FILAMENT_CONTROL SLOT=16. Each
# runs QIDI's flow for the sensors and last_load_slot (FlowEngine.select_flow)
# with these steps:
# - BOX_HEAT moves to the chute and heats. A cold flow heats nothing, and
#   before a cut it skips the move, so the toolhead goes straight to the
#   cutter.
# - BOX_CUT cuts at the cutter.
# - BOX_UNLOAD moves to the chute and pulls back with the extruder's and the
#   slot's motors together until the toolhead sensor clears, at most 50 mm
#   past the extruder retract length. Then it pulls the slot back until the
#   hub clears, within 1500 mm, and parks it the park length behind the hub.
# - BOX_LOAD runs the slot to the hub, pushes it the fast length and then
#   approaches the toolhead sensor, gears it to the extruder, and extrudes
#   until the load cell responds, within 140 mm (LOAD_CELL_CHECK), with QIDI's
#   recovery (design D5 and the printer profile's box_retry_* and box_shake_*
#   positions). It arms the slot's feed, which then feeds the purge.
# - BOX_WIPE purges 100 mm at the chute and wipes.
# - BOX_EJECT pulls the slot back until its inlet clears, within 3000 mm,
#   leaving the toolhead where it is.
# - The EXT_* steps are the external spool's, as QIDI's ExternalAdapter has
#   them.
# A flow that ends moves to the chute, turns the heater and extruder off
# outside a print, wipes if it heated, and comes clear of the chute where the
# printer's profile says to.

import contextlib
import logging
import statistics

STEP_METHODS = {
    "BOX_HEAT": "box_heat", "BOX_CUT": "box_cut",
    "BOX_UNLOAD": "box_unload", "BOX_LOAD": "box_load",
    "BOX_WIPE": "box_wipe", "BOX_EJECT": "box_eject",
    "EXT_HEAT": "ext_heat", "EXT_CUT": "ext_cut",
    "EXT_UNLOAD": "ext_unload", "EXT_BITE": "ext_bite",
    "EXT_LOAD": "ext_load", "EXT_WIPE": "ext_wipe",
}
# vo_box_motion's sensors (box_motion's HUB, TOOLHEAD, and INLET).
HUB, TOOLHEAD, INLET = "hub", "toolhead", "inlet"
EXTERNAL = "slot16"
PRINTING = ("printing", "paused")
PROFILE = "gcode_macro _vo_printer"
# QIDI's error codes (openspec/observations/qidi-box/state-and-commands.md).
EJECT_STUCK = "QDE_004_003"
EJECT_PRINTING = "QDE_004_004"
EMPTY_INLET = "QDE_004_005"
LOAD_FAILED = "QDE_004_006"
HUB_STUCK = "QDE_004_009"
UNRECOGNIZED = "QDE_004_021"
NOT_GRIPPED = "QDE_004_024"
# The run to the hub, and the eject's pull back to the inlet, at QIDI's eject
# speed and acceleration, mm, mm/s, and mm/s^2.
HUB_LIMIT = 3000.
EJECT_LIMIT = 3000.
EJECT_SPEED, EJECT_ACCEL = 100., 50.
# The unload's pull back until the hub clears, mm, and the stranded
# pull-back's pieces, between which it checks the slot's inlet.
HUB_CLEAR_LIMIT = 1500.
STRANDED_PIECE = 40.
# An unload whose pull-back ran out slipped on its filament, or a piece broke
# off in the hub. One more pull, slow enough to grip, brings slipped filament
# the rest of the way: 160 mm on a Max 4 (2026-12-28).
SLOW_LIMIT, SLOW_SPEED, SLOW_ACCEL = 500., 20., 100.
# The unload's pull out of the toolhead: how far past the extruder retract
# length it may go, mm, its speed, which QIDI's own retracts use, mm/s, and
# its acceleration, mm/s^2, unless the unload's is lower.
PULL_PAST = 50.
PULL_SPEED, PULL_ACCEL = 30., 300.
# The load recovery's push of the slot toward the toolhead sensor from each
# retry position and after the shake, mm, mm/s, and mm/s^2.
PUSH_LENGTH, PUSH_SPEED, PUSH_ACCEL = 150., 10., 100.
# The shakes (design D5, decision 2): 10,000 mm/s^2, 350 mm/s between strokes
# and 500 mm/s on them, capped at the printer's limits; and QIDI's moves to a
# retry position, 150 mm/s and 250 mm/s.
SHAKE_ACCEL = 10000.
SHAKE_TRAVEL, SHAKE_STROKE = 350., 500.
RETRY_TRAVEL, RETRY_APPROACH = 150., 250.
# Extruded on each shake stroke: on a stall 6.5 mm fast and 1 mm slowly after,
# and 3 mm when the load cell didn't respond.
STALL_STROKE, STALL_SLOW = 6.5, 1.
CELL_STROKE = 3.
# One load-cell check's extrusions, sent one at a time until the load cell
# responds: 140 mm at most. After the shake and the second check, the slot
# ungeared, 30 mm and 50 mm more at the chute.
LOAD_CELL_CHECK = ("G1 E25 F300", "G1 E5 F300", "G1 E10 F600") + (
    "G1 E5 F300", "G1 E20 F900") * 4
CHUTE_CHECK = ("G1 E30 F300", "G1 E50 F300")
# The load-cell threshold, mV: QIDI's default, how much a failed load lowers
# it, and the lowest it goes.
DIFF_MV, DIFF_MV_STEP, DIFF_MV_FLOOR = .1, .01, .07
# The check's baseline is the median of BASELINE_READINGS readings
# BASELINE_PERIOD s apart, and it passes once READINGS_TO_PASS readings in a
# row, READING_PERIOD s apart, each differ from it by more than diff_mv.
BASELINE_READINGS, BASELINE_PERIOD = 20, .1
READINGS_TO_PASS, READING_PERIOD = 5, .2
# QIDI's conversion of the CS1237's signed 24-bit count to mV (box_extras'
# get_probe_mv, harness 2026-12-21).
MV_PER_COUNT = 2.5 / 128 / ((1 << 23) - 1) * 1000
# QIDI PLA Basic's ID, and QIDI's top of an unknown ID's nozzle range, °C.
PLA_BASIC = "QFA00"
UNKNOWN_TOP = 240
BOX_ON_IN_PRINT = ("The external spool can't be loaded during a print while "
                   "Use QIDI Box is on, because resuming would load a Box slot "
                   "too. After a Box slot runs out, continue the print from the "
                   "external spool instead.")
# Steps a retry needs no heat for, or that heat the nozzle themselves.
SELF_HEATED = ("BOX_HEAT", "EXT_HEAT", "EXT_BITE", "BOX_EJECT")
# A nozzle this far below a flow's temperature has to heat again, °C.
HEATED_WITHIN = 5.
# The external spool's load asks again this often for filament, s.
EXTERNAL_RETRY = 5.
# Saved slot states (design D9).
SLOT_EMPTY, SLOT_PARKED, SLOT_LOADED, SLOT_LOADING = 0, 1, 2, 3
SLOT_FAILED, SLOT_LOAD_FAILED = -1, -2
STATE = "vo_box_load"
# What a command's flow is recorded as (vo_box_flow_record).
KINDS = {"LOAD": "load", "UNLOAD": "unload", "EJECT": "eject"}
# vo_box_motion's kinds of measured distance.
PUSH, PULL, RUN = "push", "pull", "run"


def _number(value):
    """A slot given as N or slotN, or None."""
    text = str(value).strip()
    if text.startswith("slot"):
        text = text[4:]
    return int(text) if text.isdigit() else None


class LoadFlows:
    # QIDI's commands this part runs instead of QIDI's (design D1), taken at
    # klippy:ready.
    COMMANDS = ("LOAD_FILAMENT_CONTROL", "UNLOAD_FILAMENT_CONTROL",
                "EJECT_FILAMENT_CONTROL", "UNLOAD_FILAMENT", "E_LOAD",
                "E_UNLOAD", "EXTRUDER_LOAD", "EXTRUDER_UNLOAD", "SLOT_UNLOAD",
                "TIGHTEN_FILAMENT")

    def __init__(self, box):
        self.box = box
        self.engine = box.engine
        self.printer = box.printer
        self.gcode = box.gcode
        self.reactor = box.reactor
        # The slot a load has geared to the extruder, for the record.
        self.geared_slot = None
        # Saved filament IDs already reported as not in the library.
        self.unknown_ids = set()
        for step, method in STEP_METHODS.items():
            box.engine.step(step, getattr(self, method))
        for name in self.COMMANDS:
            box.takeover.command(name, getattr(self, "cmd_" + name))

    # ------------------------------------------------------------- helpers
    def _label(self, slot):
        if slot == self.engine.EXTERNAL_SLOT:
            return "the external spool"
        return self.engine.slot_label(slot)

    @staticmethod
    def _name(slot):
        return "slot%d" % (slot,)

    def _slots(self):
        return self.box.motion.hardware.slots

    def _recovery(self):
        return self.printer.lookup_object("vo_box_flow_recovery", None)

    def variables(self):
        return self.engine.variables()

    def inlets(self):
        """Each slot's inlet sensor by QIDI's name: True with filament, None
        if unknown."""
        return dict((self._name(slot), self._inlet(slot))
                    for slot in self._slots())

    def _inlet(self, slot):
        state = getattr(self._slots().get(slot), "r_endstop_state", None)
        return None if state is None else not state

    def _refusal(self, slot):
        """Why SLOT's Box can't load it, or None."""
        return self.box.feed.refusal(slot)

    def _respond(self, message):
        logging.info("vo_box_motion: %s", message)
        self.gcode.respond_info(message)

    def record_hub(self, slot, before):
        """vo_box_loaded_slot's record of the slot that fed the hub."""
        tracker = self.printer.lookup_object("vo_box_loaded_slot", None)
        record = getattr(tracker, "record_motion", None)
        if callable(record):
            record(self._name(slot), before)

    def _toolhead(self):
        toolhead = self.printer.lookup_object("toolhead")
        return toolhead, toolhead.get_status(self.reactor.monotonic())

    def _extrude(self, script):
        """Extruder moves in relative extrusion, keeping the G-code state."""
        with self.box.recorder.extruding(self.geared_slot):
            self.engine.run_gcode(
                "SAVE_GCODE_STATE NAME=%s\nM83\n%s\nM400\n"
                "RESTORE_GCODE_STATE NAME=%s" % (STATE, script, STATE))

    def _top(self, slot):
        """The top of SLOT's filament's nozzle range, °C. A saved filament ID
        the filament library lacks counts as QIDI PLA Basic, as QIDI's flows
        took one that wasn't a string, and the console says so once."""
        if slot is None:
            return UNKNOWN_TOP
        filament_id = str(self.variables().get(
            "filament_slot%d" % (slot,), "") or "").strip()
        top = self._nozzle_top(filament_id)
        if top is not None:
            return top
        if filament_id and filament_id not in self.unknown_ids:
            self.unknown_ids.add(filament_id)
            self._respond("Box: %s's saved filament ID %r is not in the "
                          "filament library, so QIDI PLA Basic temperatures "
                          "are used. Set its filament to fix this."
                          % (self._label(slot), filament_id))
        return self._nozzle_top(PLA_BASIC) or UNKNOWN_TOP

    def _nozzle_top(self, filament_id):
        """The top of FILAMENT_ID's nozzle range, °C, from the filament
        library, or from QIDI's list while the library can't be read; None
        for an ID it lacks."""
        library = self.printer.lookup_object("vo_filament_library", None)
        try:
            if library is not None and library.entries() is not None:
                entry = (library.by_id(filament_id) or {}).get("entry")
            else:
                database = getattr(self.printer.lookup_object(
                    "multi_color_controller", None), "fila_json", None)
                entry = database.get_filament_info_by_id(filament_id) \
                    if database is not None else None
            return int(float(entry["nozzle_temperature"][1])) \
                if entry else None
        except Exception:
            logging.exception("vo_box_motion: reading %r's nozzle range "
                              "failed", filament_id)
        return None

    def _cold_retracts(self):
        cold_cut = self.printer.lookup_object("vo_cold_cut", None)
        if cold_cut is None:
            return contextlib.nullcontext()
        return cold_cut.cold_retracts()

    def _profile(self, *names):
        macro = self.printer.lookup_object(PROFILE, None)
        variables = getattr(macro, "variables", None) or {}
        try:
            return [float(variables["box_" + name]) for name in names]
        except (KeyError, TypeError, ValueError):
            raise self.printer.command_error(
                "The printer profile has no Box load recovery positions "
                "(box_%s)" % (", box_".join(names),))

    # --------------------------------------------------------- flow scope
    @contextlib.contextmanager
    def _scope(self, flow):
        """Each run of a flow a command started, the first and each retry:
        vo_box_flow_recovery's flow rules, the bed dropped before anything
        moves the first time, and cold retracts for a cold flow."""
        recovery = self._recovery()
        first = not flow.data.get("ran")
        flow.data["ran"] = True
        with contextlib.ExitStack() as stack:
            if recovery is not None:
                stack.enter_context(recovery.flow_scope())
                if first:
                    recovery.drop_bed_before(flow.queue)
            if flow.cold:
                stack.enter_context(self._cold_retracts())
            elif not first:
                self._reheat(flow)
            yield

    def _reheat(self, flow):
        """Heat again before a heated flow's failed step runs again, as
        QIDI's retry did, when the nozzle cooled or its target fell since.
        This part turns it off when it can't tell the hub's slot, and so do
        the engine's HEAT_LEFT, Klipper's idle timeout, and the operator."""
        if flow.current_step not in SELF_HEATED:
            self._heat_again(flow)

    def _heat_again(self, flow):
        temperature = flow.temperature or UNKNOWN_TOP
        status = self.printer.lookup_object("extruder").get_status(
            self.reactor.monotonic())
        target = status.get("target", 0.)
        # A target set just before the retry may still be far off.
        if target < temperature or status.get(
                "temperature", target) < temperature - HEATED_WITHIN:
            self.engine.run_gcode("MOVE_TO_TRASH\nM109 S%g"
                                  % (max(target, temperature),))

    def _complete(self, flow):
        """QIDI's end of a flow: to the chute, the heater and extruder off,
        and a wipe after heating. An eject that only moved the slot leaves
        the toolhead and the heater alone. The pause of a paused print turned
        the nozzle off, and the resume heats it again."""
        printing = self.engine.printing()
        if any(step != "BOX_EJECT" for step in flow.queue):
            script = ["MOVE_TO_TRASH"]
            if not self.engine.print_running():
                script.append("M104 S0")
            if not printing:
                script.append("SET_STEPPER_ENABLE STEPPER=extruder ENABLE=0")
            if flow.temperature and not flow.cold:
                script.append("WIPE_NOZZLE_DROP")
            script.append("M400")
            self.engine.run_gcode("\n".join(script))
            if not printing:
                self.engine.run_gcode("_VO_PARK_CLEAR_OF_CHUTE")
        self.gcode.respond_info("Flow completed successfully.")

    # ---------------------------------------------------------------- steps
    def box_heat(self, flow):
        if flow.cold:
            following = flow.queue[flow.index + 1:flow.index + 2]
            if following != ["BOX_CUT"]:
                self.engine.run_gcode("MOVE_TO_TRASH")
            return True
        self.engine.run_gcode("MOVE_TO_TRASH\nM109 S%d"
                              % (flow.temperature or UNKNOWN_TOP,))
        return True

    def box_cut(self, flow):
        self.engine.run_gcode("CUT_FILAMENT_1\nM400")
        return True

    def box_unload(self, flow):
        self.engine.run_gcode("MOVE_TO_TRASH")
        slot = flow.unloading_slot
        if slot is None or slot == self.engine.EXTERNAL_SLOT:
            slot = self._hub_record_slot()
            if slot is None:
                return False
            flow.unloading_slot = slot
        return self.unload(slot)

    def box_load(self, flow):
        self.engine.run_gcode("MOVE_TO_TRASH")
        return self.load(flow.slot)

    def box_wipe(self, flow):
        self.engine.run_gcode("MOVE_TO_TRASH")
        self._extrude("G1 E100 F600\nG1 E-0.8 F1800")
        if not self.engine.print_running():
            self.engine.run_gcode("M104 S0")
        self.engine.start_wipe()
        self.engine.run_gcode("DROP_TRASH\nMOVE_TO_TRASH\nM400")
        return True

    def box_eject(self, flow):
        return self.eject(flow.slot)

    def ext_heat(self, flow):
        # Before the wait, so filament pushed in while it heats counts.
        flow.data.setdefault("hub_clear", not self.engine.hub_filament())
        if not self.engine.printing():
            self.engine.run_gcode("DISABLE_ALL_SENSOR")
        if flow.cold:
            following = flow.queue[flow.index + 1:flow.index + 2]
            if following != ["EXT_CUT"]:
                self.engine.run_gcode("MOVE_TO_TRASH")
            return True
        self.engine.run_gcode("MOVE_TO_TRASH\nM109 S%d\nM118 Heat up complete"
                              % (flow.temperature or UNKNOWN_TOP,))
        return True

    def ext_cut(self, flow):
        self.engine.run_gcode("CUT_FILAMENT_1\nMOVE_TO_TRASH")
        self._extrude("G1 E-60 F300")
        return True

    def ext_unload(self, flow):
        script = [] if self.engine.printing() else ["M104 S0"]
        if not flow.cold:
            self.engine.start_wipe()
            script.append("WIPE_NOZZLE_DROP")
        script += ["M400", "_KM_BEEP_IF_AVAILABLE BEEPS=8",
                   "M118 Unload finish"]
        self.engine.run_gcode("\n".join(script))
        if self.engine.external_at_hub():
            self._respond("Box: pull the external spool's filament out of the "
                          "Box hub by hand. No Box slot loads until it's out.")
        return True

    def ext_bite(self, flow):
        """Records the external spool as loaded and waits for its filament at
        the toolhead, asking again every EXTERNAL_RETRY s, as QIDI's does.
        A hotend Klipper's idle timeout or the operator turned off during the
        wait stays off until the filament is there."""
        engine = self.engine
        engine.save_none_loaded()
        self._record_external_at_hub(flow)
        if engine.toolhead_filament():
            self._heat_again(flow)
            return True

        def retry(eventtime):
            current = engine.flow
            if current is flow and flow.paused \
                    and flow.current_step == "EXT_BITE":
                if engine.print_running():
                    engine.stop()
                    return
                try:
                    self.gcode.run_script("FLOW_RETRY")
                except self.printer.command_error as e:
                    # The flow is paused on the step that raised and the
                    # console has the error. Raised from here, it would shut
                    # Klipper down.
                    logging.info("vo_box_motion: the external spool's load "
                                 "stopped: %s", e)
        # vo-actor: checks again for the external spool's filament, only while
        # the same load still waits at EXT_BITE.
        self.reactor.register_callback(
            retry, self.reactor.monotonic() + EXTERNAL_RETRY)
        self.gcode.respond_info("No filament detected. Please insert filament "
                                "and try again.")
        flow.waiting = True
        return False

    def _record_external_at_hub(self, flow):
        """Record the external spool as the hub's when its filament came in
        through the Box hub: the hub was clear as its load started, and no
        Box slot's move has brought filament there since."""
        engine = self.engine
        if flow.data.get("hub_clear") and engine.hub_filament() \
                and not self.variables().get(engine.HUB_RECORD):
            engine.save(engine.HUB_RECORD, EXTERNAL)
            logging.info("vo_box_motion: the external spool's filament goes "
                         "through the Box hub")

    def _forget_external_at_hub(self):
        """Clear that record once the hub reads clear. Nothing of the Box's
        moves when the operator pulls the external spool's filament out."""
        engine = self.engine
        if self.variables().get(engine.HUB_RECORD) == EXTERNAL \
                and not engine.hub_filament():
            engine.save(engine.HUB_RECORD, "")

    def ext_load(self, flow):
        # The toolhead can have been moved while the load waited.
        self.engine.run_gcode("MOVE_TO_TRASH")
        self._extrude("G1 E80 F400")
        return True

    def ext_wipe(self, flow):
        temperature = flow.temperature or UNKNOWN_TOP
        self.engine.run_gcode("MOVE_TO_TRASH\nM109 S%d" % (temperature,))
        self._extrude("G1 E120 F300")
        self.engine.run_gcode("M106 S255")
        self._extrude("G1 E-4 F1000")
        self.engine.start_wipe()
        script = ["M104 S140",
                  "TEMPERATURE_WAIT SENSOR=extruder MAXIMUM=%d"
                  % (temperature - 30,),
                  "WIPE_NOZZLE_DROP", "M400"]
        if not self.engine.print_running():
            script.append("M104 S0")
        script.append("M118 cleaning complete")
        self.engine.run_gcode("\n".join(script))
        return True

    # ----------------------------------------------------------------- load
    def load(self, slot):
        """BOX_LOAD's load of SLOT, with the toolhead at the chute: to the
        hub, to the toolhead sensor, and into the extruder until the load
        cell responds, with QIDI's recovery. True once loaded, with the feed
        armed; else False after engine.fail()."""
        engine, label = self.engine, self.engine.slot_label(slot)
        if slot not in self._slots():
            return engine.fail("%s is on no connected QIDI Box." % (label,),
                               LOAD_FAILED)
        refusal = self._refusal(slot)
        if refusal is not None:
            return engine.fail(
                "%s can't load, since %s. %s"
                % (label, refusal, self.box.feed.remedy(slot)), LOAD_FAILED)
        engine.wait_moves()
        if not self._inlet(slot):
            return engine.fail(
                "%s has no filament at its inlet. Insert filament, then "
                "retry." % (label,), EMPTY_INLET)
        hub = engine.hub_filament()
        if hub and self._hub_slot_now() != slot:
            engine.save(self._name(slot), SLOT_LOAD_FAILED)
            return engine.fail(
                "Another slot's filament is at the Box hub, so %s can't "
                "load. Unload it first." % (label,), LOAD_FAILED)
        # Saved 3 before the load is filament grabbed at the inlet.
        grabbed = engine.variables().get(self._name(slot)) == SLOT_LOADING
        engine.save(self._name(slot), SLOT_LOADING)
        engine.save_load_started(slot)
        values = self.box.values(slot)
        empty = not engine.toolhead_filament()
        with self.box.motion.borrow(slot) as rail:
            if not hub:
                run = rail.home(HUB, HUB_LIMIT, values["hub_speed"],
                                values["hub_accel"])
                self.record_hub(slot, False)
                if run.triggered and grabbed \
                        and run.moved > values["park_length"]:
                    self.box.measure(RUN, slot, run.moved)
                if not run.triggered:
                    engine.save(self._name(slot), SLOT_LOAD_FAILED)
                    return engine.fail(
                        "%s's filament didn't reach the Box hub within "
                        "%.0f mm." % (label, HUB_LIMIT), LOAD_FAILED)
            engine.save("last_load_slot", self._name(slot))
            home = rail.home(TOOLHEAD, values["fast_length"],
                             values["fast_speed"], values["load_accel"])
            pushed, tripped = home.moved, home.triggered
            if not tripped:
                home = rail.home(TOOLHEAD, self.box.approach_limit(slot),
                                 values["approach_speed"],
                                 values["load_accel"])
                pushed, tripped = pushed + home.moved, home.triggered
        if tripped and empty and not hub:
            # From the hub's sensor to the toolhead's, in one go.
            self.box.measure(PUSH, slot, pushed)
        if not tripped and not self._stall_recovery(slot):
            engine.run_gcode("MOVE_TO_TRASH")
            engine.save(self._name(slot), SLOT_LOAD_FAILED)
            return engine.fail(
                "%s's filament didn't reach the toolhead filament sensor, "
                "after its retries and shake." % (label,), LOAD_FAILED)
        return self._into_extruder(slot)

    def _stall_recovery(self, slot):
        """QIDI's recovery when the toolhead sensor doesn't trip: a push from
        each retry position, then a shake with the slot geared to the
        extruder and a last push. True once a push trips the sensor."""
        engine, label = self.engine, self.engine.slot_label(slot)
        first = self._profile("retry_first_x", "retry_first_y")
        second = self._profile("retry_second_x", "retry_second_y")
        logging.info("vo_box_motion: %s load: the toolhead sensor didn't "
                     "trip; recovering", label)
        shake_y, = self._profile("shake_y")
        for name, (x, y), via_y in (
                ("first retry position", first, shake_y),
                ("second retry position", second, second[1])):
            self._move(self._retry_moves(x, y, via_y))
            if self._push(slot, name):
                engine.run_gcode("MOVE_TO_TRASH")
                return True
        self.box.motion.gear(slot)
        self.geared_slot = slot
        try:
            self._move(self._stall_shake(first[1]))
        finally:
            self.geared_slot = None
            self.box.motion.ungear(slot)
            self.box.motion.switch_off(slot)
        tripped = self._push(slot, "push after the shake")
        engine.run_gcode("MOVE_TO_TRASH")
        if not tripped:
            logging.info("vo_box_motion: %s load: nothing cleared the "
                         "stall", label)
        return tripped

    def _push(self, slot, name):
        position = self.printer.lookup_object("toolhead").get_position()
        tripped = self.box.motion.home(slot, TOOLHEAD, PUSH_LENGTH,
                                       PUSH_SPEED, PUSH_ACCEL).triggered
        logging.info("vo_box_motion: %s load recovery: push at the %s, X%.1f "
                     "Y%.1f: %s", self.engine.slot_label(slot), name,
                     position[0], position[1],
                     "the toolhead sensor tripped" if tripped
                     else "no trip")
        self.box.recorder.mark("recovery", how=name, worked=tripped)
        if tripped:
            self._respond("Box load of %s recovered at the %s."
                          % (self.engine.slot_label(slot), name))
        return tripped

    def _limits(self):
        _toolhead, status = self._toolhead()
        speed = float(status.get("max_velocity", SHAKE_STROKE))
        accel = float(status.get("max_accel", SHAKE_ACCEL))
        return speed, accel

    def _feed(self, speed):
        return "F%d" % (min(speed, self._limits()[0]) * 60.,)

    def _move(self, moves):
        """Toolhead moves in the printer's frame, keeping the G-code state
        and acceleration."""
        _speed, accel = self._limits()
        with self.box.recorder.extruding(self.geared_slot):
            self.engine.run_gcode(
                "SAVE_GCODE_STATE NAME=%s\n_VO_KNOWN_FRAME\nM83\nM204 S%d\n"
                "%s\nM400\nM204 S%d\nRESTORE_GCODE_STATE NAME=%s"
                % (STATE, min(SHAKE_ACCEL, accel), "\n".join(moves), accel,
                   STATE))

    def _retry_moves(self, x, y, via_y):
        """QIDI's way to a retry position: along Y to VIA_Y, along X, then
        straight there. From the chute VIA_Y is the shake's rear stroke, so
        the toolhead comes straight forward out of the chute."""
        travel, approach = self._feed(RETRY_TRAVEL), self._feed(
            RETRY_APPROACH)
        return ["G1 Y%g %s" % (via_y, travel),
                "G1 X%g %s" % (x, travel),
                "G1 X%g Y%g %s" % (x, y, approach)]

    def _strokes(self, along_y, extrude):
        """One shake's two strokes, each extruding EXTRUDE, along Y at
        box_shake_x or along X at box_shake_y, with QIDI's slow 1 mm after a
        stall's."""
        shake_x, front, back, shake_y, left, right = self._profile(
            "shake_x", "shake_front_y", "shake_back_y", "shake_y",
            "shake_left_x", "shake_right_x")
        stroke = self._feed(SHAKE_STROKE)
        ends = (("X%g Y%g" % (shake_x, front), "X%g Y%g" % (shake_x, back))
                if along_y else ("X%g" % (left,), "X%g" % (right,)))
        moves = []
        for end in ends:
            moves.append("G1 %s E%g %s" % (end, extrude, stroke))
            if extrude == STALL_STROKE:
                moves.append("G1 E%g F60" % (STALL_SLOW,))
        return moves

    def _shake(self, extrude, start):
        """QIDI's shake from START: along Y at box_shake_x from its rear end,
        then along X at box_shake_y from its right end, ending midway along
        the Y stroke."""
        shake_x, front, back, shake_y, right = self._profile(
            "shake_x", "shake_front_y", "shake_back_y", "shake_y",
            "shake_right_x")
        middle = (front + back) / 2.
        travel, stroke = self._feed(SHAKE_TRAVEL), self._feed(SHAKE_STROKE)
        return (start
                + ["G1 X%g Y%g %s" % (shake_x, middle, travel),
                   "G1 X%g Y%g %s" % (shake_x, back, travel)]
                + self._strokes(True, extrude)
                + ["G1 X%g Y%g %s" % (shake_x, shake_y, travel),
                   "G1 X%g %s" % (right, stroke)]
                + self._strokes(False, extrude)
                + ["G1 X%g Y%g %s" % (shake_x, shake_y, travel),
                   "G1 X%g Y%g %s" % (shake_x, middle, travel)])

    def _stall_shake(self, retry_y):
        shake_x, = self._profile("shake_x")
        return self._shake(STALL_STROKE, ["G1 X%g Y%g %s" % (
            shake_x, retry_y, self._feed(RETRY_APPROACH))])

    def _cell_shake(self):
        shake_x, shake_y = self._profile("shake_x", "shake_y")
        return self._shake(CELL_STROKE,
                           self._retry_moves(shake_x, 0., shake_y)[:2])

    def _into_extruder(self, slot):
        """Gear SLOT to the extruder and extrude until the load cell
        responds, with QIDI's recovery when it doesn't (design D5)."""
        engine, label = self.engine, self.engine.slot_label(slot)
        motion = self.box.motion
        motion.gear(slot)
        self.geared_slot = slot
        try:
            engine.save("slot_sync", self._name(slot))
            engine.run_gcode("M106 S0")
            diff_mv = self._diff_mv()
            passed = self._check(LOAD_CELL_CHECK, diff_mv, "first check")
            if not passed:
                diff_mv = max(diff_mv - DIFF_MV_STEP, DIFF_MV_FLOOR)
                engine.save("diff_mv", round(diff_mv, 3))
                self.box.recorder.mark("recovery", how="shake at the "
                                       "load-cell check", worked=None)
                self._move(self._cell_shake())
                engine.run_gcode("MOVE_TO_TRASH")
                passed = self._check(LOAD_CELL_CHECK, diff_mv,
                                     "second check after the shake")
            if not passed:
                self.geared_slot = None
                motion.ungear(slot)
                engine.save("slot_sync", "slot-1")
                engine.run_gcode("MOVE_TO_TRASH")
                passed = self._check(CHUTE_CHECK, diff_mv,
                                     "extrusion at the chute")
        except Exception:
            if motion.geared(slot):
                motion.ungear(slot)
            motion.switch_off(slot)
            raise
        finally:
            self.geared_slot = None
        if motion.geared(slot):
            motion.ungear(slot)
        if not passed:
            motion.switch_off(slot)
            engine.save(self._name(slot), SLOT_LOAD_FAILED)
            # The operator checks that the extruder took it, then resumes.
            engine.save_load_finished()
            return engine.fail(
                "%s's filament reached the toolhead, but the load cell never "
                "felt the extruder take it." % (label,),
                NOT_GRIPPED)
        variables = self.variables()
        engine.save(self._name(slot), SLOT_LOADED)
        engine.save_load_finished()
        engine.save("slot_sync", self._name(slot))
        engine.save("last_load_filament_id",
                    variables.get("filament_slot%d" % (slot,), ""))
        if self.box.feed is not None:
            self.box.feed.arm(slot)
        logging.info("vo_box_motion: %s loaded", label)
        return True

    # ------------------------------------------------------------ load cell
    def _diff_mv(self):
        try:
            saved = float(self.variables().get("diff_mv", DIFF_MV))
        except (TypeError, ValueError):
            saved = DIFF_MV
        return max(saved, DIFF_MV_FLOOR)

    def _read_mv(self):
        """The load cell's reading, mV, as QIDI's get_probe_mv reads it from
        [probe_air]'s CS1237; None for a reading with no data."""
        probe = self.printer.lookup_object("probe", None)
        helper = getattr(getattr(probe, "mcu_probe", None), "_sensor_helper",
                         None)
        query = getattr(helper, "query_cs1237_end_cmd", None)
        if query is None:
            raise self.printer.command_error(
                "The toolhead load cell can't be read, so the load can't "
                "tell whether the extruder took the filament")
        # query_cs1237_read oid reg read_len, with QIDI's 0 for the last two.
        data = (query.send([helper.oid, 0, 0]) or {}).get("data")
        if not isinstance(data, (bytes, bytearray)) or len(data) < 3:
            return None
        return int.from_bytes(bytes(data[:3]), "little", signed=True) \
            * MV_PER_COUNT

    def _baseline(self):
        readings = []
        for index in range(BASELINE_READINGS):
            if index:
                self.engine.wait(BASELINE_PERIOD)
            reading = self._read_mv()
            if reading is not None:
                readings.append(reading)
        if not readings:
            raise self.printer.command_error(
                "The toolhead load cell gave no readings")
        return statistics.median(readings)

    def _check(self, extrusions, diff_mv, name):
        """Extrude EXTRUSIONS one at a time until the load cell responds:
        five readings in a row differ from its baseline by more than
        DIFF_MV, either way. True once it has."""
        self.engine.wait_moves()
        baseline = self._baseline()
        state = {"run": 0, "passed": False}

        def sample(eventtime):
            try:
                reading = self._read_mv()
            except Exception:
                logging.exception("vo_box_motion: reading the load cell "
                                  "failed")
                reading = None
            if reading is not None and abs(reading - baseline) > diff_mv:
                state["run"] += 1
            else:
                state["run"] = 0
            if state["run"] >= READINGS_TO_PASS:
                state["passed"] = True
                return self.reactor.NEVER
            return eventtime + READING_PERIOD

        timer = self.reactor.register_timer(
            sample, self.reactor.monotonic() + READING_PERIOD)
        extruded = 0.
        try:
            for extrusion in extrusions:
                self._extrude(extrusion)
                extruded += float(extrusion.split()[1][1:])
                if state["passed"]:
                    break
        finally:
            self.reactor.unregister_timer(timer)
        logging.info("vo_box_motion: load-cell %s at %.2f mV: %s after "
                     "%.0f mm", name, diff_mv,
                     "responded" if state["passed"] else "no response",
                     extruded)
        self.box.recorder.mark("load_cell", mm=extruded,
                               passed=state["passed"])
        return state["passed"]

    # --------------------------------------------------------------- unload
    def unload(self, slot):
        """BOX_UNLOAD's unload of SLOT: out of the toolhead with the
        extruder, back until the hub clears, and parked behind it. True once
        parked; else False after engine.fail(), or it raises with filament
        caught at the toolhead."""
        engine, label = self.engine, self.engine.slot_label(slot)
        motion = self.box.motion
        if slot not in self._slots():
            return engine.fail(
                "QIDI records %s as loaded, which is on no connected Box. "
                "Unload it by hand." % (label,), UNRECOGNIZED)
        values = self.box.values(slot)
        recovery = self._recovery()
        watching = recovery.unload_watch(self._name(slot)) \
            if recovery is not None else contextlib.nullcontext()
        if not engine.toolhead_filament() and not engine.hub_filament():
            logging.info("vo_box_motion: %s unload: no filament at the "
                         "toolhead or the hub", label)
            engine.save_none_loaded()
            return True
        with watching as pulled, motion.borrow(slot) as rail:
            if engine.toolhead_filament():
                self._pull_out(rail, pulled, values)
            engine.save("slot_sync", "slot-1")
            if not engine.hub_filament():
                # The rest of a slot that ran out. Nothing of it is left
                # between the hub and the toolhead to pull back.
                logging.info("vo_box_motion: %s unload: the hub is clear "
                             "after the extruder's pull", label)
                engine.save_none_loaded()
                return True
            cleared = rail.home(HUB, -HUB_CLEAR_LIMIT, values["unload_speed"],
                                values["unload_accel"]).triggered
            slowly = 0.
            if not cleared:
                cleared, slowly = self._pull_slowly(rail, slot, label)
            self.record_hub(slot, True)
            if not cleared:
                return engine.fail(
                    "%s's motor ran back %.0f mm to unload, but the "
                    "Box hub's sensor still detects filament. The motor "
                    "may be slipping, or a piece broke off in the hub. "
                    "Check that %s's filament moved back, and clear the "
                    "hub.%s" % (
                        label, HUB_CLEAR_LIMIT + slowly, label,
                        "" if self._inlet(slot) else
                        " It's out of its feeder; push it back into the "
                        "inlet to load it again."),
                    HUB_STUCK)
            engine.save_none_loaded()
            rail.move(-values["park_length"], values["park_speed"],
                      values["park_accel"])
        engine.save(self._name(slot), SLOT_PARKED)
        logging.info("vo_box_motion: %s unloaded and parked %s mm behind "
                     "the hub", label, values["park_length"])
        return True

    def _pull_slowly(self, rail, slot, label):
        """RAIL's one slow pull after a pull-back that ran out, until the hub
        clears. It also ends when SLOT's inlet does, as the filament has left
        its feeder. Returns whether the hub cleared, and how far it pulled."""
        engine = self.engine
        moved = rail.back(
            SLOW_LIMIT, SLOW_SPEED, SLOW_ACCEL,
            lambda: not engine.hub_filament() or not self._inlet(slot), HUB)
        cleared = not engine.hub_filament()
        logging.info("vo_box_motion: %s pulled back slowly %.0f mm: hub %s, "
                     "inlet %s", label, moved, "clear" if cleared
                     else "still detected",
                     "filament" if self._inlet(slot) else "clear")
        self.box.recorder.mark("recovery", how="slow pull", worked=cleared)
        if cleared:
            self._respond("Box: %s's motor slipped as it unloaded. A slower "
                          "pull brought its filament back." % (label,))
        return cleared, moved

    def _pull_out(self, rail, pulled, values):
        """RAIL's pull with the extruder until the toolhead sensor clears.
        PULLED(result) raises when it doesn't; the slot's motor is switched
        off after any error, so the filament can be freed."""
        try:
            result = rail.pull(
                values["unload_extruder_length"] + PULL_PAST, PULL_SPEED,
                min(PULL_ACCEL, values["unload_accel"]),
                lambda: not self.engine.toolhead_filament())
            self._measure_pull(rail.slot, result)
            if pulled is not None:
                pulled(result)
            if not result.cleared:
                raise self.printer.command_error(
                    "Box unload stopped: the toolhead filament sensor still "
                    "detects filament after the extruder's pull")
        except Exception:
            rail.switch_off()
            raise

    def _measure_pull(self, slot, result):
        """How far SLOT's filament was pulled until it cleared the toolhead
        sensor, with the pulls of this flow that stopped before it did."""
        flow = self.engine.flow
        data = {} if flow is None else flow.data
        before = data.get("pulled", 0.)
        if not result.cleared:
            data["pulled"] = before + result.pulled
            return
        data["pulled"] = 0.
        self.box.measure(PULL, slot, before + result.cleared_at)

    def _named_hub_slot(self):
        """(the slot whose filament is at the hub, by vo_box_flow_recovery's
        rules, or None; and why)."""
        recovery = self._recovery()
        if recovery is None:
            return None, "vo_box_flow_recovery is missing"
        named, reason = recovery.hub_slot(self.variables(), self.inlets())
        return (_number(named) if named else None), reason

    def _hub_slot_now(self):
        return self._named_hub_slot()[0]

    def _hub_record_slot(self):
        """BOX_UNLOAD's slot with no Box slot recorded as loaded: the hub's
        slot by vo_box_flow_recovery's rules, saved as last_load_slot; or
        None after engine.fail() saying how to name it."""
        engine = self.engine
        if not engine.hub_filament():
            return engine.fail("No Box slot is recorded as loaded, so there's "
                               "no slot to unload.", UNRECOGNIZED)
        slot, reason = self._named_hub_slot()
        if slot is not None:
            engine.save("last_load_slot", self._name(slot))
            self._respond("Box: no slot was recorded as loaded, but filament "
                          "is at the Box hub. Unloading %s, %s."
                          % (engine.slot_label(slot), reason))
            return slot
        loaded = sorted(number for number in self._slots()
                        if self._inlet(number))
        example = self._name(loaded[0] if loaded else min(self._slots()))
        lines = [
            "Find the slot whose filament runs into the hub, save it, then "
            "run FLOW_RETRY. For example, if it's %s:"
            % (engine.slot_label(_number(example)),),
            "SAVE_VARIABLE VARIABLE=last_load_slot VALUE='\"%s\"'"
            % (example,),
            "slot0 is 1A, slot1 is 1B, and so on."]
        if loaded:
            lines.append("Slots with filament: %s." % ", ".join(
                engine.slot_label(number) for number in loaded))
        if not engine.printing():
            engine.run_gcode("M104 S0")
            if not engine.flow.cold:
                lines.append("The nozzle is off until then; FLOW_RETRY heats "
                             "it again.")
        self._respond("\n".join(lines))
        engine.fail("Filament is at the Box hub, but no slot is recorded as "
                    "loaded.", UNRECOGNIZED)
        return None

    # ---------------------------------------------------------------- eject
    def eject(self, slot):
        """BOX_EJECT's pull back of SLOT until its inlet clears, leaving the
        toolhead alone. True once out; else False after engine.fail()."""
        engine, label = self.engine, self.engine.slot_label(slot)
        if engine.print_state() == "printing":
            return engine.fail("%s isn't ejected while a print is printing."
                               % (label,), EJECT_PRINTING)
        engine.save(self._name(slot), SLOT_LOADING)
        with self.box.motion.borrow(slot) as rail:
            hub = engine.hub_filament()
            cleared = rail.home(INLET, -EJECT_LIMIT, EJECT_SPEED,
                                EJECT_ACCEL).triggered
            self.record_hub(slot, hub)
        if not cleared:
            engine.save(self._name(slot), SLOT_FAILED)
            return engine.fail(
                "%s's inlet still detects filament after pulling it back "
                "%.0f mm. Pull it out by hand." % (label, EJECT_LIMIT),
                EJECT_STUCK)
        engine.save(self._name(slot), SLOT_EMPTY)
        if engine.loaded_slot() == slot:
            engine.save_none_loaded()
        logging.info("vo_box_motion: %s ejected", label)
        return True

    # ------------------------------------------------------------- stranded
    def pull_back_stranded(self, action, slot):
        """FlowEngine.select_flow's QIDI flow -1: filament at the toolhead,
        the hub clear, and a Box slot recorded as loaded. The filament can't
        be the Box's, so outside a print it's recorded as the external
        spool's (spec, the external spool with a QIDI Box attached)."""
        engine = self.engine
        if engine.printing():
            return
        loaded = engine.loaded_slot()
        engine.save_none_loaded()
        self._respond(
            "Box: filament is at the toolhead and the Box hub is clear, so "
            "it's the external spool's, not %s's. Unloading the external "
            "spool%s." % (self._label(loaded),
                          "" if action == engine.UNLOAD else " first"))

    def _stranded(self, action, slot):
        """An unload or eject of SLOT with filament at the hub and none at
        the toolhead: pull the hub's slot back clear of the hub, by
        vo_box_flow_recovery's rules, then park it for an unload. True when
        that is all the command does."""
        engine, label = self.engine, self.engine.slot_label(slot)
        state = engine.print_state()
        if state in PRINTING:
            if action == engine.EJECT:
                return False
            self._refuse(action, slot,
                         "filament is stopped between the Box hub and the "
                         "toolhead, but a print is %s. RESUME tries the load "
                         "again, or cancel the print and then unload."
                         % (state,))
            return True
        named, reason = self._named_hub_slot()
        if named != slot:
            if named is not None:
                reason = ("the filament stopped between the Box hub and the "
                          "toolhead is %s's (%s). %s %s first." % (
                              engine.slot_label(named), reason,
                              "Unload" if action == engine.UNLOAD
                              else "Unload or eject",
                              engine.slot_label(named)))
            self._refuse(action, slot, reason)
            if engine.flow is not None and engine.flow.paused:
                engine.stop()
            return True
        if engine.flow is not None and engine.flow.paused:
            engine.stop()
        self._respond("Box: %s's filament is stopped between the Box hub and "
                      "the toolhead (%s). Pulling it back out of the hub."
                      % (label, reason))
        self.box.recorder.begin("unload", slot, slot)
        try:
            return self._pull_stranded(action, slot, label)
        except Exception as e:
            self.box.recorder.paused(None, {"message": str(e)})
            self.box.recorder.end("failed")
            raise
        finally:
            self.box.recorder.finished()

    def _pull_stranded(self, action, slot, label):
        engine = self.engine
        values = self.box.values(slot)
        moved, cleared = 0., False
        with self.box.motion.borrow(slot) as rail:
            while not cleared and moved < HUB_CLEAR_LIMIT \
                    and self._inlet(slot):
                result = rail.home(HUB, -min(STRANDED_PIECE,
                                             HUB_CLEAR_LIMIT - moved),
                                   values["unload_speed"],
                                   values["unload_accel"])
                moved, cleared = moved - result.moved, result.triggered
            self.record_hub(slot, True)
            if not cleared:
                if not self._inlet(slot):
                    raise self.printer.command_error(
                        "%s's filament left its inlet sensor after %.0f mm "
                        "while the Box hub still detects filament, so the "
                        "filament at the hub isn't %s's, or it broke. Remove "
                        "it by hand. %s's filament is out of its feeder; push "
                        "it back into the inlet to load it again."
                        % (label, moved, label, label))
                raise self.printer.command_error(
                    "Pulled %s back %.0f mm, but the Box hub still detects "
                    "filament. Check the tube between the hub and the "
                    "toolhead and remove the filament by hand."
                    % (label, moved))
            if engine.loaded_slot() == slot:
                engine.save_none_loaded()
            if action == engine.EJECT:
                self._respond("Box: %s's filament is clear of the hub. "
                              "Ejecting it." % (label,))
                return False
            rail.move(-values["park_length"], values["park_speed"],
                      values["park_accel"])
        if not self._inlet(slot):
            raise self.printer.command_error(
                "%s's filament left its inlet sensor after the Box hub "
                "cleared, so it's out of the feeder. Push it back into the "
                "inlet to load it again." % (label,))
        engine.save(self._name(slot), SLOT_PARKED)
        self._respond("Box: unloaded %s. Its filament is parked in the Box."
                      % (label,))
        return True

    def _refuse(self, action, slot, reason):
        verb = {self.engine.LOAD: "load", self.engine.UNLOAD: "unload",
                self.engine.EJECT: "eject"}[action]
        message = "Box %s of %s not run: %s" % (verb, self._label(slot),
                                                reason)
        if not message.endswith("."):
            message += "."
        self._respond(message)

    # ------------------------------------------------------------- commands
    def _box_enabled(self):
        try:
            return int(str(self.variables().get("enable_box", 0)).strip()) \
                == 1
        except ValueError:
            return False

    def _flow_command(self, action, slot, gcmd):
        """Run QIDI's flow for ACTION of SLOT (EXTERNAL_SLOT for the external
        spool) from the sensors and last_load_slot."""
        engine = self.engine
        external = engine.EXTERNAL_SLOT
        current = engine.flow
        if current is not None and not current.paused:
            raise gcmd.error("A Box flow is running at %s. Wait for it to "
                             "finish." % (current.current_step,))
        self._forget_external_at_hub()
        if action == engine.LOAD:
            engine.refuse_in_running_print(gcmd)
            if slot == external and engine.print_paused() \
                    and self._box_enabled() and self._slots():
                logging.info("vo_box_motion: %s", BOX_ON_IN_PRINT)
                raise gcmd.error(BOX_ON_IN_PRINT)
        recovery = self._recovery()
        cold = recovery.cold_request(action, gcmd) \
            if recovery is not None and action != engine.LOAD else None
        if action == engine.LOAD and slot != external \
                and not self._box_enabled():
            message = ("Box load of %s not run: Use QIDI Box is off, so the "
                       "Box loads nothing. Turn Use QIDI Box on to load from "
                       "the Box. Unload and eject still work."
                       % (self._label(slot),))
            logging.info("vo_box_motion: %s", message)
            raise gcmd.error(message)
        if action == engine.EJECT and slot == external:
            self._refuse(action, slot, "the external spool isn't in a Box "
                         "slot. Unload it instead")
            return
        toolhead, hub, loaded = engine.sensors()
        if action == engine.UNLOAD and toolhead and hub \
                and loaded not in (external, slot):
            if loaded not in self._slots():
                self._refuse(action, slot,
                             "QIDI records %s as loaded, which is on no "
                             "connected Box. Unload it by hand"
                             % (self._label(loaded),))
                return
            self._respond("Box: unloading %s, whose filament is at the "
                          "toolhead." % (self._label(loaded),))
            slot = loaded
        if slot != external:
            if slot not in self._slots():
                raise gcmd.error("Box %s of %s not run: it's on no connected "
                                 "QIDI Box." % (action.lower(),
                                                self._label(slot)))
            # Its filament can still come out, so unloads and ejects run.
            refusal = self._refusal(slot) if action == engine.LOAD else None
            if refusal is not None:
                raise gcmd.error(
                    "Box load of %s not run: %s. %s"
                    % (self._label(slot), refusal,
                       self.box.feed.remedy(slot)))
            if action == engine.LOAD and engine.external_at_hub():
                message = "Box load of %s not run: %s, then try again." % (
                    self._label(slot), engine.EXTERNAL_AT_HUB)
                logging.info("vo_box_motion: %s", message)
                raise gcmd.error(message)
        rest = self.box.prints.run_out()
        if rest is not None and self._rest_of_run_out(action, slot, rest):
            return
        if action == engine.EJECT and engine.print_state() == "printing":
            engine.fail("%s isn't ejected while a print is printing."
                        % (self._label(slot),), EJECT_PRINTING)
            return
        if action != engine.LOAD and slot != external and hub \
                and not toolhead and self._stranded(action, slot):
            return
        toolhead, hub, loaded = engine.sensors()
        unknown = toolhead and hub and loaded == external
        if unknown:
            flow_id = {engine.UNLOAD: 3, engine.EJECT: engine.NO_STEPS}.get(
                action, 9 if slot == external else 2)
        else:
            flow_id = engine.select_flow(action, slot)
            loaded = engine.loaded_slot()
        if flow_id == engine.STRANDED:
            self._refuse(action, slot,
                         "filament is at the toolhead with the Box hub clear "
                         "while %s is recorded as loaded, but a print is %s. "
                         "Resume or cancel the print first"
                         % (self._label(loaded), engine.print_state()))
            return
        if flow_id == engine.NO_STEPS:
            self._refuse(action, slot, self._why_nothing(action, slot,
                                                         unknown))
            return
        if action == engine.LOAD and gcmd.get_int("COLD", 0):
            self._respond("Box load of %s heats the nozzle: COLD=1 covers "
                          "only unloads and ejects." % (self._label(slot),))
        if flow_id == 4 and engine.flow is not None:
            # An eject that only moves the slot replaces a paused flow, whose
            # heat nothing else would turn off.
            engine.stop()
        unloading = None if loaded == external else loaded
        if action == engine.UNLOAD and slot != external and not unknown:
            unloading = slot
        if cold:
            temperature = None
        elif action == engine.LOAD:
            temperature = max(self._top(slot), self._top(
                loaded if toolhead or hub else slot))
        elif action == engine.EJECT:
            temperature = max(self._top(slot), self._top(loaded))
        else:
            temperature = self._top(unloading if unloading is not None
                                    else slot)
        engine.run(flow_id, slot, unloading_slot=unloading, cold=bool(cold),
                   temperature=temperature, on_complete=self._complete,
                   scope=self._scope, kind=KINDS[action])

    def purge_run_out(self, slot):
        """Purge the rest of SLOT, which ran out, from the toolhead."""
        self.engine.run(self.engine.PURGE_FLOW, slot,
                        temperature=self._top(slot),
                        on_complete=self._complete, scope=self._scope,
                        kind="unload")

    def _rest_of_run_out(self, action, slot, rest):
        """ACTION of SLOT with the rest of REST, a slot that ran out, at the
        toolhead: a load purges it first, and nothing pulls it back, since
        it's out of REST's feeder. False for an eject of another slot, which
        moves only that slot."""
        engine = self.engine
        if action == engine.EJECT and slot != rest:
            return False
        if action != engine.LOAD:
            self._refuse(action, slot,
                         "%s ran out, and the Box can't pull the rest of its "
                         "filament back. Purge it with VO_BOX_PURGE_REST"
                         % (self._label(rest),))
            return True
        external = slot == engine.EXTERNAL_SLOT
        if not external and not self._inlet(slot):
            self._refuse(action, slot, "it has no filament at its inlet")
            return True
        engine.run(engine.PURGE_EXTERNAL_FLOW if external
                   else engine.PURGE_LOAD_FLOW, slot,
                   temperature=max(self._top(slot), self._top(rest)),
                   on_complete=self._complete, scope=self._scope, kind="load")
        return True

    def _why_nothing(self, action, slot, unknown):
        engine = self.engine
        if action == engine.EJECT:
            return ("filament is at the toolhead and the Box hub, but no slot "
                    "is recorded as loaded. Unload it first")
        if slot == engine.EXTERNAL_SLOT:
            return "no filament is at the toolhead" + (
                ". Pull the external spool's filament out of the Box hub by "
                "hand" if engine.external_at_hub() else "")
        return ("%s's filament isn't fed past the Box hub, so there's "
                "nothing to unload. It's already in the Box; Eject removes "
                "it" % (self._label(slot),))

    def _slot_param(self, gcmd, default=None):
        raw = gcmd.get("SLOT", None)
        if raw is None:
            if default is None:
                raise gcmd.error("SLOT is required")
            return default
        slot = _number(raw)
        if slot is None or slot > self.engine.EXTERNAL_SLOT:
            raise gcmd.error("SLOT=%s isn't a Box slot (0-15) or the external "
                             "spool (16)" % (raw,))
        return slot

    def cmd_LOAD_FILAMENT_CONTROL(self, gcmd):
        self._flow_command(self.engine.LOAD, self._slot_param(gcmd), gcmd)

    def cmd_UNLOAD_FILAMENT_CONTROL(self, gcmd):
        self._flow_command(self.engine.UNLOAD, self._slot_param(gcmd), gcmd)

    def cmd_EJECT_FILAMENT_CONTROL(self, gcmd):
        self._flow_command(self.engine.EJECT, self._slot_param(gcmd), gcmd)

    # QIDI's older commands, each the flow it stands for.
    def cmd_UNLOAD_FILAMENT(self, gcmd):
        # Stock end G-code's UNLOAD_FILAMENT T=<tool>: whatever is loaded.
        self._flow_command(self.engine.UNLOAD, self.engine.EXTERNAL_SLOT,
                           gcmd)

    def cmd_E_LOAD(self, gcmd):
        self._flow_command(self.engine.LOAD, self._slot_param(gcmd), gcmd)

    def cmd_E_UNLOAD(self, gcmd):
        self._flow_command(self.engine.UNLOAD, self._slot_param(gcmd), gcmd)

    def cmd_EXTRUDER_LOAD(self, gcmd):
        self._flow_command(self.engine.LOAD, self._slot_param(gcmd), gcmd)

    def cmd_EXTRUDER_UNLOAD(self, gcmd):
        self._flow_command(self.engine.UNLOAD, self._slot_param(gcmd), gcmd)

    def cmd_SLOT_UNLOAD(self, gcmd):
        self._flow_command(self.engine.EJECT, self._slot_param(gcmd), gcmd)

    def cmd_TIGHTEN_FILAMENT(self, gcmd):
        # QIDI's took up slack and armed its auto-feed. The feed takes up
        # slack whenever the buffer asks, so this arms it on the loaded slot.
        slot = self.engine.loaded_slot()
        if slot in self._slots() and self.engine.toolhead_filament() \
                and self.box.feed is not None:
            self.box.feed.arm(slot)
