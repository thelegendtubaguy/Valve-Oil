# Reads the Smart 5 mainboard's memory for Valve Oil's modules, which shows
# what its own motor drive does: the X/Y motors' angle for vo_phase_correction
# and the step loss counters for vo_step_loss_monitor.
#
# Klipper's debug_read reply names no request, so every module's reads go one
# at a time through one reader. It never writes.

OBJECT = "vo_mainboard_ram"


class MainboardRam:
    def __init__(self, printer, mcu):
        self.lock = printer.get_reactor().mutex()
        self.cmd = mcu.lookup_query_command("debug_read order=%c addr=%u",
                                            "debug_result val=%u")

    def word(self, addr):
        with self.lock:
            return self.cmd.send([2, addr])["val"] & 0xffffffff


def reader(printer, mcu):
    """The printer's one reader, made on first use."""
    ram = printer.lookup_object(OBJECT, None)
    if ram is None:
        ram = MainboardRam(printer, mcu)
        printer.add_object(OBJECT, ram)
    return ram
