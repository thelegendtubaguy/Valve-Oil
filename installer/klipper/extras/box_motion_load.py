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
# - box.feed, the feed during a print (vo_box_motion_feed), or None;
# - box.takeover, which takes QIDI's commands at klippy:ready.
#
# What it must provide:
# - a method for each step of the load, unload, and eject flows, BOX_HEAT to
#   EXT_WIPE, each taking the Flow and returning True to go on;
# - pull_back_stranded(action, slot), which select_flow() runs where QIDI's
#   flow is STRANDED, and the stranded and caught-filament rules;
# - the commands LOAD_, UNLOAD_, and EJECT_FILAMENT_CONTROL (cold ones too),
#   UNLOAD_FILAMENT, E_LOAD, E_UNLOAD, EXTRUDER_LOAD, EXTRUDER_UNLOAD,
#   SLOT_UNLOAD, and TIGHTEN_FILAMENT, and what M603 (vo-macros) runs.

STEP_METHODS = {
    "BOX_HEAT": "box_heat", "BOX_CUT": "box_cut",
    "BOX_UNLOAD": "box_unload", "BOX_LOAD": "box_load",
    "BOX_WIPE": "box_wipe", "BOX_EJECT": "box_eject",
    "EXT_HEAT": "ext_heat", "EXT_CUT": "ext_cut",
    "EXT_UNLOAD": "ext_unload", "EXT_BITE": "ext_bite",
    "EXT_LOAD": "ext_load", "EXT_WIPE": "ext_wipe",
}


class LoadFlows:
    # QIDI's commands this part runs instead of QIDI's (design D1), taken at
    # klippy:ready. List one only once its handler works; until then QIDI's
    # runs.
    COMMANDS = ()

    def __init__(self, box):
        self.box = box
        self.engine = box.engine
        for step, method in STEP_METHODS.items():
            box.engine.step(step, getattr(self, method))
        for name in self.COMMANDS:
            box.takeover.command(name, getattr(self, "cmd_" + name))

    @staticmethod
    def _todo(what):
        raise NotImplementedError(
            "vo_box_motion: %s is not implemented yet" % (what,))

    # ---------------------------------------------------------------- steps
    def box_heat(self, flow):
        self._todo("BOX_HEAT")

    def box_cut(self, flow):
        self._todo("BOX_CUT")

    def box_unload(self, flow):
        self._todo("BOX_UNLOAD")

    def box_load(self, flow):
        self._todo("BOX_LOAD")

    def box_wipe(self, flow):
        self._todo("BOX_WIPE")

    def box_eject(self, flow):
        self._todo("BOX_EJECT")

    def ext_heat(self, flow):
        self._todo("EXT_HEAT")

    def ext_cut(self, flow):
        self._todo("EXT_CUT")

    def ext_unload(self, flow):
        self._todo("EXT_UNLOAD")

    def ext_bite(self, flow):
        self._todo("EXT_BITE")

    def ext_load(self, flow):
        self._todo("EXT_LOAD")

    def ext_wipe(self, flow):
        self._todo("EXT_WIPE")

    # ------------------------------------------------------------- stranded
    def pull_back_stranded(self, action, slot):
        self._todo("the stranded filament pull-back")

    # ------------------------------------------------------------- commands
    def cmd_LOAD_FILAMENT_CONTROL(self, gcmd):
        self._todo("LOAD_FILAMENT_CONTROL")

    def cmd_UNLOAD_FILAMENT_CONTROL(self, gcmd):
        self._todo("UNLOAD_FILAMENT_CONTROL")

    def cmd_EJECT_FILAMENT_CONTROL(self, gcmd):
        self._todo("EJECT_FILAMENT_CONTROL")

    def cmd_UNLOAD_FILAMENT(self, gcmd):
        self._todo("UNLOAD_FILAMENT")

    def cmd_E_LOAD(self, gcmd):
        self._todo("E_LOAD")

    def cmd_E_UNLOAD(self, gcmd):
        self._todo("E_UNLOAD")

    def cmd_EXTRUDER_LOAD(self, gcmd):
        self._todo("EXTRUDER_LOAD")

    def cmd_EXTRUDER_UNLOAD(self, gcmd):
        self._todo("EXTRUDER_UNLOAD")

    def cmd_SLOT_UNLOAD(self, gcmd):
        self._todo("SLOT_UNLOAD")

    def cmd_TIGHTEN_FILAMENT(self, gcmd):
        self._todo("TIGHTEN_FILAMENT")
