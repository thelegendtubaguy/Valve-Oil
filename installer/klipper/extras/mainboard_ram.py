# Reads the Smart 5 mainboard's memory for Valve Oil's modules, which shows
# what its own motor drive does: the X/Y motors' angle for vo_phase_correction,
# the step loss counters for vo_step_loss_monitor, and what cuc.py's stall
# detector measured.
#
# Klipper's debug_read reply names no request, so every module's reads go one
# at a time through one reader. Only cuc.py writes, and only the settings of
# Valve Oil's own stall detector, which takes no value that does harm.

OBJECT = "vo_mainboard_ram"


class MainboardRam:
    def __init__(self, printer, mcu):
        self.lock = printer.get_reactor().mutex()
        self.cmd = mcu.lookup_query_command("debug_read order=%c addr=%u",
                                            "debug_result val=%u")
        self.mcu = mcu

    def word(self, addr):
        with self.lock:
            return self.cmd.send([2, addr])["val"] & 0xffffffff

    def send(self, addr, value):
        """Writes a word, without a look at whether it took."""
        self.mcu.lookup_command("debug_write order=%c addr=%u val=%u").send(
            [2, addr, value])

    def write(self, addr, value):
        """Writes a word, and returns what is there then."""
        self.send(addr, value)
        return self.word(addr)


def reader(printer, mcu):
    """The printer's one reader, made on first use."""
    ram = printer.lookup_object(OBJECT, None)
    if ram is None:
        ram = MainboardRam(printer, mcu)
        printer.add_object(OBJECT, ram)
    return ram
