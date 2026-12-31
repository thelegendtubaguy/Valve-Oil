# Reads the toolhead board's 3.3 V supply for Valve Oil.
#
# The toolhead chip (THR) measures its own temperature against its supply, so
# a supply that is off makes Toolhead_MCU read wrong. On the Q2 of issue
# #1023 it read 60 C too high with the supply at about 4.1 V. The chip also
# has a 1.2 V reference, and what the ADC reads for it gives the supply.
#
# Once per Klipper start, with no print and every heater off, this reads the
# reference and writes one vo_toolhead_supply line to klippy.log, which
# Diagnostics looks for (installer/runtime/diagnostics.py). The support bundle
# also has the voltage, from this module's status. It stops nothing and warns
# nowhere else.
#
# It needs no firmware of its own. Klipper's debug_read and debug_write run
# the ADC's injected conversion, which Klipper's firmware doesn't use, so
# Klipper's own channels, their order and their sample times stay as they are.

import logging

BOARD = "THR"
CHIP = "stm32f103"
FIRST_CHECK = 15.
RETRY = 30.
SAMPLES = 9
REFERENCE = 1.2
ADC_MAX = 4095.
# The most the chip is rated for.
LIMIT = 3.6

ADC1 = 0x40012400
SR, CR2, SMPR1, JSQR, JDR1 = (ADC1 + o for o in (0x00, 0x08, 0x0c, 0x38, 0x3c))
JEOC, JSTRT = 1 << 2, 1 << 3
SWSTART, JSWSTART, JEXTTRIG, JEXTSEL = 1 << 22, 1 << 21, 1 << 15, 7 << 12
REFERENCE_CHANNEL = 17
# 239.5 cycles, over the 17.1 us the chip's datasheet asks for.
REFERENCE_SAMPLE_TIME = 7 << 21


class ToolheadSupply:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.volts = None
        self.printer.register_event_handler("klippy:ready", self._ready)

    def _ready(self):
        self.mcu = self.printer.lookup_object("mcu " + BOARD, None)
        if self.mcu is None or not str(
                self.mcu.get_constants().get("MCU")).startswith(CHIP):
            return
        self.reactor.register_timer(self._tick,
                                    self.reactor.monotonic() + FIRST_CHECK)

    def _tick(self, eventtime):
        if self.printer.is_shutdown():
            return self.reactor.NEVER
        try:
            if not self._idle(eventtime):
                return eventtime + RETRY
            self._measure(eventtime)
        except Exception:
            logging.exception("vo_toolhead_supply: check failed")
        return self.reactor.NEVER

    def _idle(self, eventtime):
        heaters = self.printer.lookup_object("heaters").heaters.values()
        state = self.printer.lookup_object("print_stats").get_status(
            eventtime)["state"]
        return (state not in ("printing", "paused")
                and not any(h.get_temp(eventtime)[1] for h in heaters))

    def _measure(self, eventtime):
        counts = self._reference()
        volts = REFERENCE * ADC_MAX / counts
        self.volts = round(volts, 2)
        text = ("vo_toolhead_supply: the toolhead board's 3.3 V supply reads"
                " %s%.2f V (1.2 V reference %d of %d, %s)" % (
                    "high, " if volts > LIMIT else "", volts, counts, ADC_MAX,
                    ", ".join("%s %.1f C" % (name, self._temperature(
                        name, eventtime)) for name in (
                            "temperature_sensor Toolhead_MCU", "extruder"))))
        (logging.warning if volts > LIMIT else logging.info)(text)

    def _temperature(self, name, eventtime):
        return self.printer.lookup_object(name).get_status(
            eventtime)["temperature"]

    def _reference(self):
        """The middle of SAMPLES readings of the 1.2 V reference."""
        query = self.mcu.lookup_query_command("debug_read order=%c addr=%u",
                                              "debug_result val=%u")
        write = self.mcu.lookup_command("debug_write order=%c addr=%u val=%u")

        def rd(addr):
            return query.send([2, addr])["val"] & 0xffffffff

        def wr(addr, val):
            write.send([2, addr, val & 0xffffffff])

        # Only the reference's sample time and the injected sequence, which
        # Klipper's firmware never uses.
        wr(SMPR1, rd(SMPR1) | REFERENCE_SAMPLE_TIME)
        wr(JSQR, REFERENCE_CHANNEL << 15)
        # Klipper's firmware writes CR2 whole at each of its own conversions,
        # so nothing is put back. Writing it unchanged would start one.
        start = (rd(CR2) & ~SWSTART) | JEXTSEL | JEXTTRIG | JSWSTART
        values = []
        for _ in range(SAMPLES):
            # Leaves the flags of Klipper's conversions alone.
            wr(SR, ~(JEOC | JSTRT))
            wr(CR2, start)
            for _ in range(20):
                if rd(SR) & JEOC:
                    break
            else:
                raise self.printer.command_error(
                    "The 1.2 V reference wasn't converted")
            values.append(rd(JDR1))
        counts = sorted(values)[SAMPLES // 2]
        if not counts:
            raise self.printer.command_error("The 1.2 V reference reads 0")
        return counts

    def get_status(self, eventtime=None):
        return {"volts": self.volts}


def load_config(config):
    return ToolheadSupply(config)
