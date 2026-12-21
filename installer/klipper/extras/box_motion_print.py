# QIDI Box tool changes, print start, resume, and runout reload for Valve Oil.
#
# A part of vo_box_motion (task 3.9), installed beside it as
# vo_box_motion_print.py. It imports nothing from vo_box_motion, which imports
# it, and reaches everything through the BoxMotion object it is given:
# - box.engine, the flow engine (FlowEngine): run() with TOOL_CHANGE_FLOW and
#   this part's own step methods (methods=), fail(), set_tool_change(),
#   save(), wait(), run_gcode(), printing(), and the slot constants;
# - box.loads, the load, unload, and eject part (vo_box_motion_load);
# - box.motion, the slot primitives;
# - box.feed, the feed during a print (vo_box_motion_feed), or None;
# - box.takeover, which takes QIDI's commands and cuts its triggers at
#   klippy:ready.
#
# What it must provide:
# - the tool change's steps, BOX_CUT, BOX_UNLOAD, and BOX_LOAD of flow 13,
#   with no heat step or wipe, and the print paused on a failed one;
# - on_hub(eventtime, state), for the cut of QIDI's hub callback (design D2):
#   the runout watch while printing;
# - reload_after_runout(slot), which vo_box_runout_continue calls, with the
#   chute purge;
# - the commands T_MANAGER, TOOL_CHANGE_START, TOOL_CHANGE_END,
#   CLEAR_TOOLCHANGE_STATE, BOX_PRINT_START, TRY_RESUME_PRINT,
#   AUTO_RELOAD_FUNC, and AUTO_RELOAD_FILAMENT.


class PrintFlows:
    # QIDI's commands this part runs instead of QIDI's (design D1), taken at
    # klippy:ready. List one only once its handler works; until then QIDI's
    # runs.
    COMMANDS = ()
    # QIDI's triggers this part handles (design D2), as (trigger, method).
    # List one only once its handler works; until then QIDI's runs.
    CUTS = ()

    def __init__(self, box):
        self.box = box
        self.engine = box.engine
        for name in self.COMMANDS:
            box.takeover.command(name, getattr(self, "cmd_" + name))
        for trigger, method in self.CUTS:
            box.takeover.cut(trigger, getattr(self, method))

    @staticmethod
    def _todo(what):
        raise NotImplementedError(
            "vo_box_motion: %s is not implemented yet" % (what,))

    # ----------------------------------------------------- tool change steps
    def tool_change_cut(self, flow):
        self._todo("the tool change's BOX_CUT")

    def tool_change_unload(self, flow):
        self._todo("the tool change's BOX_UNLOAD")

    def tool_change_load(self, flow):
        self._todo("the tool change's BOX_LOAD")

    # ------------------------------------------------------------- triggers
    def on_hub(self, eventtime, state):
        self._todo("the hub sensor's handler")

    def reload_after_runout(self, slot):
        self._todo("the runout reload")

    # ------------------------------------------------------------- commands
    def cmd_T_MANAGER(self, gcmd):
        self._todo("T_MANAGER")

    def cmd_TOOL_CHANGE_START(self, gcmd):
        self._todo("TOOL_CHANGE_START")

    def cmd_TOOL_CHANGE_END(self, gcmd):
        self._todo("TOOL_CHANGE_END")

    def cmd_CLEAR_TOOLCHANGE_STATE(self, gcmd):
        self._todo("CLEAR_TOOLCHANGE_STATE")

    def cmd_BOX_PRINT_START(self, gcmd):
        self._todo("BOX_PRINT_START")

    def cmd_TRY_RESUME_PRINT(self, gcmd):
        self._todo("TRY_RESUME_PRINT")

    def cmd_AUTO_RELOAD_FUNC(self, gcmd):
        self._todo("AUTO_RELOAD_FUNC")

    def cmd_AUTO_RELOAD_FILAMENT(self, gcmd):
        self._todo("AUTO_RELOAD_FILAMENT")
