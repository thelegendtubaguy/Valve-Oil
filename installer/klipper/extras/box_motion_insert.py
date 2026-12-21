# QIDI Box inserts, hub runs, and tag reads for Valve Oil.
#
# A part of vo_box_motion (design D5, the insert and the tag read; task 3.3),
# installed beside it as vo_box_motion_insert.py. It imports nothing from
# vo_box_motion, which imports it, and reaches everything through the
# BoxMotion object it is given:
# - box.engine, the flow engine (FlowEngine), with its save(), wait(),
#   run_gcode(), printing(), and the slot constants;
# - box.motion, the slot primitives (SlotMotion: borrow, move, home);
# - box.values(slot), the motion settings a slot's moves use;
# - box.takeover, which takes QIDI's commands and cuts its triggers at
#   klippy:ready.
#
# What it must provide:
# - on_inlet(slot, eventtime, state), for the cut of QIDI's inlet callback
#   (design D2): the insert grab between prints, and saving slot<N> 3 with
#   filament at the inlet and 0 clear, as QIDI's callback did (design D9);
# - grab(slot), hub_run(slot), and read_tag(slot): the 50 mm grab, the run to
#   the hub with its back-offs, the park, and the tag read on the way;
# - the commands RELOAD_ALL, READ_RFID, INIT_RFID_READ, and INIT_BOX_STATE.


class InsertMotion:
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

    # ------------------------------------------------------------- triggers
    def on_inlet(self, slot, eventtime, state):
        self._todo("the inlet sensor's handler")

    # --------------------------------------------------------------- motion
    def grab(self, slot):
        self._todo("the insert grab")

    def hub_run(self, slot):
        self._todo("the run to the hub and park")

    def read_tag(self, slot):
        self._todo("the slot tag read")

    # ------------------------------------------------------------- commands
    def cmd_RELOAD_ALL(self, gcmd):
        self._todo("RELOAD_ALL")

    def cmd_READ_RFID(self, gcmd):
        self._todo("READ_RFID")

    def cmd_INIT_RFID_READ(self, gcmd):
        self._todo("INIT_RFID_READ")

    def cmd_INIT_BOX_STATE(self, gcmd):
        self._todo("INIT_BOX_STATE")
