# QIDI Box filament ID guard for Valve Oil.
#
# Setting the external spool's filament to a name and vendor missing from
# QIDI's filament database saved filament_slot16 = 'None', then raised, which
# shuts Klipper down. QIDI refuses the same request for a Box slot and saves
# nothing, and the external spool now does too. vo_box_motion_load heats for
# a saved ID the library lacks.
#
# The database is QIDI's in-memory one, which vo_filament_library fills with
# Valve Oil's filament library, or QIDI's own list when the library can't be
# read. The console names whichever it holds.

import logging


class BoxFilamentGuard:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object("gcode")
        self.printer.register_event_handler("klippy:ready", self._handle_ready)

    def _handle_ready(self):
        controller = self.printer.lookup_object("multi_color_controller", None)
        external = getattr(controller, "extre", None)
        set_info = getattr(external, "set_filament_information", None)
        find_id = getattr(getattr(external, "material_db", None),
                          "get_fila_id", None)
        if callable(set_info) and callable(find_id):
            external.set_filament_information = self._wrap_set_info(set_info,
                                                                    find_id)
            logging.info("vo_box_filament_guard: active")
        else:
            logging.info("vo_box_filament_guard: inactive: external spool "
                         "filament updates not found")

    def _list_name(self):
        library = self.printer.lookup_object("vo_filament_library", None)
        if getattr(library, "serving_qidi", False):
            return "the filament library"
        return "QIDI's filament list"

    def _wrap_set_info(self, original, find_id):
        # Called as (slot, color, filament, vendor) by UPDATE_FILAMENT_
        # INFORMATION and the set_filament_info web request.
        def set_filament_information(*args, **kwargs):
            try:
                if not kwargs and len(args) == 4:
                    _slot, _color, filament, vendor = args
                    if not find_id(filament, vendor):
                        message = ("The external spool's filament wasn't "
                                   "changed because %s %s is not in %s."
                                   % (vendor, filament, self._list_name()))
                        logging.info("vo_box_filament_guard: %s", message)
                        self.gcode.respond_info(message)
                        return None
            except Exception:
                logging.exception("vo_box_filament_guard: external spool "
                                  "filament check failed")
            return original(*args, **kwargs)
        return set_filament_information


def load_config(config):
    return BoxFilamentGuard(config)
