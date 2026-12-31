# QIDI Box heater refresh for Valve Oil.
#
# A heater's MCU turns it off and shuts down when it gets no new output within
# the heater's limit: 3 s (upstream's MAX_HEAT_TIME; 5 s in QIDI's), with an unchanged output resent every three quarters of it.
# A QIDI Box heater reads its AHT20 sensor from Klipper's main loop, so while
# that loop is busy (at print start and end it stalls for over two seconds) the
# heater gets no updates at all. A Box heater holding a steady output, such as
# full power while heating, can then run out its limit and shut the Box down.
#
# This module gives each Box heater QIDI's 5 s limit and makes it
# resend an unchanged output every second, so it survives stalls of about
# three seconds. Other heaters, and every other heater limit and safety check,
# are unchanged.
#
# While a Box heater is off, with a target of 0 and an output of 0, its AHT20
# is read every 10 s instead of about every 0.7 s (klippy/extras/aht20_f.py).
# Once the target drops to 0 the reads keep their rate until one has sent the
# heater its 0, since the MCU's limit runs only while the output isn't 0.
# Setting a target above 0 reads the sensor at once. Klipper reads a heater as
# 0 C once its last reading is STALE_TIME old, and the Box fans run on that
# temperature, so while the heater is off its last reading stands for
# IDLE_READ_TIME longer.
#
# It also keeps each Box's heating plate below the point where Klipper shuts
# the printer down. The heater runs on the AHT20's air temperature, while its
# plate carries two NTC sensors that Klipper shuts down for at 130 C. At full
# power the plate runs about 50 C above the air, so heating to 65 C takes it
# near that limit, and a Box whose fan stalls or whose air sensor lags goes
# past it, which stops any print. Once the hotter NTC passes NTC_SOFT, the
# heater's output is held to a share that falls to nothing at NTC_HARD, and
# rises again as the plate cools; heating then takes longer instead of
# stopping the printer. A Box heater held back so long that it stops gaining
# temperature ends its heat with QIDI's QDE_005_001, as QIDI's verify_heater
# does for a Box heater, which never shuts the printer down. While it holds a
# heater back, and for HELD_WARNING_TIME after, a printer warning says so.
#
# The saved variable vo_box_heater_pwm_cycle_time sets how often each Box
# heater switches on and off, as pwm_cycle_time does for the bed and chamber
# heaters. QIDI's box_config builds the Box heaters from a fixed list of
# box.cfg options that leaves pwm_cycle_time out, so they keep Klipper's
# 0.1 s; the Box MCU receives the cycle time when Klippy configures it, so it
# is set here before that. A change applies at Klippy's next start, where the
# changed Box MCU configuration makes Klippy restart the Box MCUs.

import logging
import re

from .vo_printer_state import saved_variables

REFRESH_TIME = 1.0
# QIDI's MAX_HEAT_TIME, the limit the Box heaters ship with.
BOX_HEAT_TIME = 5.0
BOX_HEATER_NAME = re.compile(r"^heater_box(\d+)$")
# The heating plate's NTC sensors for a Box, by Box number.
NTC_SENSORS = ("temperature_sensor heater_temp_a_box%d",
               "temperature_sensor heater_temp_b_box%d")
# Above NTC_SOFT the hotter NTC holds the heater's output back, to nothing at
# NTC_HARD; Klipper shuts the printer down at the NTCs' 130 C limit.
NTC_SOFT = 110.
NTC_HARD = 120.
# How long the printer warning stays after the last held-back output.
HELD_WARNING_TIME = 60.
CYCLE_TIME_VARIABLE = "vo_box_heater_pwm_cycle_time"
# Faster switching only adds work for the Box MCU, which also runs the Box's
# motors and link, so it is held to 100 cycles a second. QIDI's 0.1 s,
# Klipper's default, is the longest allowed.
MIN_CYCLE_TIME = 0.01
STOCK_CYCLE_TIME = 0.1
# How often an off Box heater's sensor is read (OFF_WAIT in aht20.rs).
IDLE_READ_TIME = 10.
# How old a heater's last reading is when Klipper reads the heater as 0 C.
STALE_TIME = 7.


class BoxHeaterRefresh:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.printer.register_event_handler("klippy:mcu_identify",
                                            self._set_heat_time)
        self.printer.register_event_handler("klippy:mcu_identify",
                                            self._set_cycle_time)
        self.printer.register_event_handler("klippy:connect", self._connect)
        # Per Box number: (hottest NTC, time) of the last held-back output.
        self.held = {}

    def _set_heat_time(self):
        # Runs before Klippy sends the MCUs their configuration, which carries
        # each heater's limit.
        pheaters = self.printer.lookup_object("heaters", None)
        for name, heater in sorted(getattr(pheaters, "heaters", {}).items()):
            if not BOX_HEATER_NAME.match(name):
                continue
            mcu_pwm = getattr(heater, "mcu_pwm", None)
            if not callable(getattr(mcu_pwm, "setup_max_duration", None)):
                logging.warning("vo_box_heater_refresh: %s has an unexpected"
                                " heater layout; heater limit left unchanged",
                                name)
                continue
            mcu_pwm.setup_max_duration(BOX_HEAT_TIME)
            logging.info("vo_box_heater_refresh: %s has a %g s heater limit",
                         name, BOX_HEAT_TIME)

    def _cycle_time(self):
        variables = saved_variables(self.printer)
        if CYCLE_TIME_VARIABLE not in variables:
            return None
        value = variables[CYCLE_TIME_VARIABLE]
        try:
            cycle_time = float(value)
        except (TypeError, ValueError):
            cycle_time = 0.
        if isinstance(value, bool) or \
                not MIN_CYCLE_TIME <= cycle_time <= STOCK_CYCLE_TIME:
            logging.warning("vo_box_heater_refresh: %s=%r is not between"
                            " %g and %g s; Box heaters keep %g s",
                            CYCLE_TIME_VARIABLE, value, MIN_CYCLE_TIME,
                            STOCK_CYCLE_TIME, STOCK_CYCLE_TIME)
            return None
        return cycle_time

    def _set_cycle_time(self):
        # Runs before Klippy sends the MCUs their configuration, which carries
        # each heater's cycle time.
        cycle_time = self._cycle_time()
        if cycle_time is None:
            return
        pheaters = self.printer.lookup_object("heaters", None)
        for name, heater in sorted(getattr(pheaters, "heaters", {}).items()):
            if not BOX_HEATER_NAME.match(name):
                continue
            mcu_pwm = getattr(heater, "mcu_pwm", None)
            pwm_delay = getattr(heater, "pwm_delay", None)
            if not callable(getattr(mcu_pwm, "setup_cycle_time", None)) \
                    or not isinstance(pwm_delay, (int, float)):
                logging.warning("vo_box_heater_refresh: %s has an unexpected"
                                " heater layout; cycle time left unchanged",
                                name)
                continue
            if cycle_time > pwm_delay:
                # Klipper's own limit for pwm_cycle_time.
                logging.warning("vo_box_heater_refresh: %s cycle time %g s"
                                " is above its sensor's %g s report time; left"
                                " unchanged", name, cycle_time, pwm_delay)
                continue
            mcu_pwm.setup_cycle_time(cycle_time)
            logging.info("vo_box_heater_refresh: %s switches every %g s",
                         name, cycle_time)

    def _connect(self):
        pheaters = self.printer.lookup_object("heaters")
        for name, heater in sorted(getattr(pheaters, "heaters", {}).items()):
            if not BOX_HEATER_NAME.match(name):
                continue
            if not all(hasattr(heater, attr) for attr in
                       ("set_pwm", "next_pwm_time", "pwm_delay")):
                logging.warning("vo_box_heater_refresh: %s has an unexpected"
                                " heater layout; refresh left unchanged", name)
                continue
            box = int(BOX_HEATER_NAME.match(name).group(1))
            heater.set_pwm = self._wrap(heater, heater.set_pwm, box)
            logging.info("vo_box_heater_refresh: %s resends every %.1f s",
                         name, REFRESH_TIME)
            if hasattr(getattr(heater, "sensor", None), "off_heater"):
                IdleReads(heater)

    def _hottest_ntc(self, box):
        """The hotter of a Box's two plate NTCs, or None without them."""
        temperatures = []
        for name in NTC_SENSORS:
            sensor = self.printer.lookup_object(name % (box,), None)
            if sensor is None:
                continue
            try:
                temperatures.append(
                    float(sensor.get_status(None)["temperature"]))
            except Exception:
                continue
        return max(temperatures) if temperatures else None

    def _plate_limit(self, box):
        """The most output the Box's heating plate allows now, from 0 to 1."""
        hottest = self._hottest_ntc(box)
        if hottest is None or hottest <= NTC_SOFT:
            return 1.
        limit = max(0., min(1., (NTC_HARD - hottest) / (NTC_HARD - NTC_SOFT)))
        if box not in self.held:
            logging.info("vo_box_heater_refresh: heater_box%d held back: its"
                         " plate reads %.1f C", box, hottest)
        self.held[box] = (hottest, self.printer.get_reactor().monotonic())
        return limit

    def printer_warnings(self):
        """A printer warning for each Box whose heater was held back for its
        plate's temperature within HELD_WARNING_TIME, and for each whose
        sensor Klipper can't read at all."""
        now = self.printer.get_reactor().monotonic()
        warnings = [{
            "id": "box_sensor_unreadable_box%d" % box,
            "level": "warning",
            "title": "Box %d can't heat, because its temperature can't be"
                     " read." % box,
            "message": "%s. Install Valve Oil again to put it back." % why,
        } for box, why in self._unreadable()]
        for box, (hottest, when) in sorted(self.held.items()):
            if now - when > HELD_WARNING_TIME:
                del self.held[box]
                logging.info("vo_box_heater_refresh: heater_box%d no longer"
                             " held back", box)
                continue
            warnings.append({
                "id": "box_heater_held_box%d" % box,
                "level": "warning",
                "title": "Box %d heats at reduced power to keep its heating"
                         " plate cool." % box,
                "message": "Its heating plate reached %d °C, and the printer"
                           " stops at 130 °C, so the Box takes longer to heat."
                           " This can happen heating to 65 °C. If it happens"
                           " at a lower temperature, check that the Box fan"
                           " runs and nothing covers its vents."
                           % (round(hottest),),
            })
        return warnings

    def _unreadable(self):
        pheaters = self.printer.lookup_object("heaters", None)
        for name, heater in sorted(getattr(pheaters, "heaters", {}).items()):
            why = getattr(getattr(heater, "sensor", None), "unreadable", None)
            if BOX_HEATER_NAME.match(name) and why:
                yield int(BOX_HEATER_NAME.match(name).group(1)), why

    def _wrap(self, heater, set_pwm, box):
        def refreshing_set_pwm(read_time, value):
            if value > 0.:
                value = min(value, self._plate_limit(box))
            previous = heater.next_pwm_time
            set_pwm(read_time, value)
            if heater.next_pwm_time != previous:
                # The value was just sent; resend it sooner if unchanged.
                heater.next_pwm_time = min(
                    heater.next_pwm_time,
                    read_time + heater.pwm_delay + REFRESH_TIME)
        return refreshing_set_pwm


class IdleReads:
    """Lets an off Box heater's AHT20 be read every IDLE_READ_TIME."""

    def __init__(self, heater):
        self.heater, self.sensor = heater, heater.sensor
        self.set_temp, self.get_temp = heater.set_temp, heater.get_temp
        heater.set_temp = self._set_temp
        heater.get_temp = self._get_temp
        self.sensor.off_heater = heater

    def _set_temp(self, degrees):
        self.set_temp(degrees)
        if degrees > 0.:
            # The PID's first step then spans up to IDLE_READ_TIME. Its output
            # is full unless the air is within a few degrees of the target,
            # and Klipper keeps no integral from a full step.
            self.sensor.read_now()

    def _get_temp(self, eventtime):
        temp, target = self.get_temp(eventtime)
        if self.sensor.is_slow and not temp and not target:
            heater = self.heater
            mcu = heater.mcu_pwm.get_mcu()
            oldest = (mcu.estimated_print_time(eventtime)
                      - IDLE_READ_TIME - STALE_TIME)
            with heater.lock:
                if heater.last_temp_time >= oldest:
                    return heater.smoothed_temp, heater.target_temp
        return temp, target


def load_config(config):
    return BoxHeaterRefresh(config)
