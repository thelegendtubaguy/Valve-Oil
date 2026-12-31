# What the printer is doing, its saved variables, and its slots' names, as
# Valve Oil's modules ask for them. Installed as vo_printer_state.py.
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import logging
import sys

# The external spool, as a slot number.
EXTERNAL_SLOT = 16


def status_of(printer, name, eventtime=None):
    """The status of the object NAME, only to be read, or {} without the
    object or when it can't give one. In Klipper's subscription pass it's the
    status the pass read once for every reader, as QIDI's Box controller
    takes milliseconds."""
    obj = printer.lookup_object(name, None)
    if obj is None or not hasattr(obj, "get_status"):
        return {}
    if eventtime is None:
        eventtime = printer.get_reactor().monotonic()
    current = getattr(sys.modules.get("webhooks"), "status_pass", None)
    try:
        status = current[1](name) \
            if current is not None and current[0] == eventtime \
            else obj.get_status(eventtime)
    except Exception:
        logging.exception("vo_printer_state: %s's status failed", name)
        return {}
    return status if hasattr(status, "get") else {}


def print_state(printer):
    """print_stats' state, or None without it. Its status also works out the
    filament used."""
    return getattr(printer.lookup_object("print_stats", None), "state", None)


def printing(printer):
    """Whether a print is running or paused."""
    return print_state(printer) in ("printing", "paused")


def paused(printer):
    """Whether PAUSE has begun. print_stats says "printing" until a pause's
    last move ends."""
    return bool(getattr(printer.lookup_object("pause_resume", None),
                        "is_paused", False))


def print_active(printer):
    """Whether a print is running, paused, or being unpacked, or the print
    file is still being read."""
    if print_state(printer) in ("printing", "paused", "extracting"):
        return True
    sdcard = printer.lookup_object("virtual_sdcard", None)
    return sdcard is not None and bool(sdcard.is_active())


def saved_variables(printer):
    """Klipper's saved variables by name, only to be read. save_variables'
    status copies about 100 defaults each time."""
    return getattr(printer.lookup_object("save_variables", None),
                   "allVariables", None) or {}


def save_variable(printer, name, value):
    """Save NAME as Klipper's SAVE_VARIABLE does."""
    save_variables = printer.lookup_object("save_variables", None)
    if save_variables is not None:
        gcode = printer.lookup_object("gcode")
        save_variables.cmd_SAVE_VARIABLE(gcode.create_gcode_command(
            "SAVE_VARIABLE", "SAVE_VARIABLE",
            {"VARIABLE": name, "VALUE": repr(value)}))


def slot_number(value):
    """5 for QIDI's "slot5", or None for anything else."""
    value = str(value).strip(" '\"")
    if value.startswith("slot") and value[4:].isdigit() \
            and int(value[4:]) <= EXTERNAL_SLOT:
        return int(value[4:])
    return None


def slot_label(slot):
    """Name a slot, 5 or "slot5", the way the QIDI Box card does: 2B."""
    number = slot if isinstance(slot, int) else slot_number(slot)
    if number is None:
        return str(slot)
    if number == EXTERNAL_SLOT:
        return "the external spool"
    return "%d%s" % (number // 4 + 1, "ABCD"[number % 4])
