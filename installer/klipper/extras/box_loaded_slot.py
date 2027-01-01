# The QIDI Box slot whose filament is at the Box hub, for Valve Oil.
#
# QIDI saves a slot as last_load_slot as soon as a Box load brings its
# filament to the Box hub sensor, before the filament reaches the toolhead,
# so a load that stops short of the toolhead still names that slot. Filament
# can also reach the hub without any load, as when an inserted slot runs to
# the hub, and a Box that disconnects partway leaves it there with
# last_load_slot still slot16.
#
# Each Valve Oil slot move that brings filament to the hub sensor records its
# slot as vo_box_hub_slot, and one that leaves the hub clear clears it.
# vo_box_motion's insert and load parts and vo_box_slot_jog record their
# moves. The external spool's filament can go through the hub too, and its load
# then records slot16 (vo_box_motion_load). An unload with no slot recorded as
# loaded pulls back the recorded slot, or the only slot with filament, and
# otherwise says how to name the slot (vo_box_motion_load).

import logging

HUB_SLOT_VARIABLE = "vo_box_hub_slot"


def _slot_number(slot):
    if isinstance(slot, str) and slot.startswith("slot") \
            and slot[4:].isdigit():
        return int(slot[4:])
    return None


def slot_label(slot):
    """Name a slot the way the QIDI Box card does: slot5 is 2B."""
    number = _slot_number(slot)
    if number is None:
        return str(slot)
    return "%d%s" % (number // 4 + 1, "ABCD"[number % 4])


class BoxLoadedSlot:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object("gcode")

    def variables(self):
        save_vars = self.printer.lookup_object("save_variables", None)
        return getattr(save_vars, "allVariables", None) or {}

    def save(self, name, value):
        save_vars = self.printer.lookup_object("save_variables")
        gcmd = self.gcode.create_gcode_command(
            "SAVE_VARIABLE", "SAVE_VARIABLE",
            {"VARIABLE": name, "VALUE": repr(value)})
        save_vars.cmd_SAVE_VARIABLE(gcmd)

    def hub_occupied(self):
        # QIDI's Box adapter reads the hub filament sensor from box_extras;
        # 0 means filament is at the hub.
        extras = self.printer.lookup_object("box_extras", None)
        state = getattr(extras, "b_endstop_state", None)
        if state is None:
            return None
        return not state

    def record_motion(self, slot, before):
        """A move of SLOT ended; BEFORE is hub_occupied() from before it."""
        if self.printer.is_shutdown():
            return
        after = self.hub_occupied()
        if after is None:
            return
        if after and before is False:
            value = slot
        elif not after:
            value = ""
        else:
            return
        if self.variables().get(HUB_SLOT_VARIABLE, "") == value:
            return
        self.save(HUB_SLOT_VARIABLE, value)
        if value:
            logging.info("vo_box_loaded_slot: %s (%s) fed filament to the "
                         "Box hub", slot, slot_label(slot))
        else:
            logging.info("vo_box_loaded_slot: Box hub is clear")


def load_config(config):
    return BoxLoadedSlot(config)
