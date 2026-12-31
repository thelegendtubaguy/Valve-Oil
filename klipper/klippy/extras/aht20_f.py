# Valve Oil: the temperature and humidity sensor in each QIDI Box, in place
# of QIDI's compiled aht20_f.so
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# vo_klippy.so (rust/crates/vo-klippy/src/aht20.rs) decides what to send the
# sensor and when, takes its replies on the serial thread, and checks and
# converts them. This module has what only Klipper's Python can do. It reads
# the config, sends the commands, runs the timer, and hands the result to the
# heater and the status.
#
# Nothing here waits for the board, so a Box that stops answering holds
# nothing up. A failed measurement gives the heater a NaN, which turns it off
# until the next reading. The fourth in a row ends the heat, as QIDI's module
# did. Without the library the sensor never reads and the Box never heats.
import logging, math
import vo_klippy
from . import bulk_sensor, bus

I2C_ADDR = 0x38
READ_CMD = "i2c_read oid=%c reg=%*s read_len=%u"
READ_RESPONSE = "i2c_read_response oid=%c response=%*s"
# The library's events (aht20.rs)
READING, FAILED, LOST = 1, 2, 3
# How often a sensor that can't be read at all says so to its heater
UNREADABLE_TIME = 1.

# One sensor's state in vo_klippy.so
class NativeSensor(bulk_sensor.SerialSink):
    def __init__(self, mcu, oid):
        loaded = vo_klippy.get_lib()
        source = loaded and self.find(mcu, oid, READ_RESPONSE)
        if not source:
            raise ValueError("Klipper's vo_klippy.so can't be used")
        self.ffi, self.lib = ffi, lib = loaded
        sq, prefix = source
        size = lib.vo_aht20_bytes()
        # uint64_t for 8-byte alignment
        self.state = ffi.new("uint64_t[]", (size + 7) // 8)
        self.out = ffi.new("struct vo_aht20_out *")
        if lib.vo_aht20_init(self.state, size, len(prefix)) != 0:
            raise ValueError("vo_aht20_init failed")
        bulk_sensor.SerialSink.__init__(self, mcu, sq, prefix, ffi,
                                        lib.vo_aht20_sink, self.state)
    def step(self, now, report_time, is_off):
        if self.lib.vo_aht20_step(self.state, now, report_time, is_off,
                                  self.out) != 0:
            raise ValueError("vo_aht20_step failed")
        return self.out

class AHT20_F:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.name = config.get_name().split()[-1]
        self.reactor = self.printer.get_reactor()
        self.i2c = bus.MCU_I2C_from_config(
            config, default_addr=I2C_ADDR, default_speed=100000)
        self.report_time = config.getfloat('aht20_f_report_time', .1,
                                           minval=.1)
        self.native = self.read_cmd = self.heater = self.callback = None
        # Why the sensor can't be read since Klipper started, or None
        self.unreadable = None
        # QIDI's box_extras.so reads these two as they are
        self.temp = self.humidity = 0.
        self.is_failing = False
        # The heater whose sensor may be read less often while it's off
        # (vo_box_heater_refresh), and whether the next measurement waits
        # for that
        self.off_heater = None
        self.is_slow = False
        self.sample_timer = self.reactor.register_timer(self._sample)
        self.printer.add_object("aht20_f " + self.name, self)
        self.printer.register_event_handler("klippy:connect", self._connect)
    def _connect(self):
        pheaters = self.printer.lookup_object("heaters")
        self.heater = pheaters.heaters.get(self.name)
        mcu = self.i2c.get_mcu()
        try:
            self.read_cmd = mcu.lookup_command(
                READ_CMD, cq=self.i2c.get_command_queue())
            self.native = NativeSensor(mcu, self.i2c.get_oid())
        except Exception as e:
            self.unreadable = str(e)
            logging.exception("aht20_f %s: can't be read, so %s stays off",
                              self.name, self.name)
        self.reactor.update_timer(self.sample_timer, self.reactor.NOW)
    # Klipper's sensor interface
    def setup_minmax(self, min_temp, max_temp):
        # QIDI's module only logged a reading outside these. The heating
        # plate's own sensors are what stops a Box that gets too hot.
        pass
    def setup_callback(self, cb):
        self.callback = cb
    def get_report_time_delta(self):
        return self.report_time
    def get_status(self, eventtime):
        return {'temperature': round(self.temp, 2), 'humidity': self.humidity}
    # Ends a wait of an off heater's sensor
    def read_now(self):
        if self.is_slow:
            self.is_slow = False
            self.reactor.update_timer(self.sample_timer, self.reactor.NOW)
    def _sample(self, eventtime):
        if self.printer.is_shutdown():
            # The boards refuse commands, and the heaters are off
            return self.reactor.NEVER
        if self.native is None:
            self._failed(LOST, self.unreadable)
            return eventtime + UNREADABLE_TIME
        heater = self.off_heater
        is_off = (heater is not None and heater.target_temp <= 0.
                  and not heater.last_pwm_value)
        out = self.native.step(self.reactor.monotonic(), self.report_time,
                               is_off)
        self.is_slow = bool(out.off)
        if out.event == READING:
            self.temp, self.humidity = out.temperature, out.humidity
            self._report(self.temp)
            if self.is_failing:
                self.is_failing = False
                logging.info("aht20_f %s: reads again", self.name)
        elif out.event:
            self._failed(out.event, self.native.ffi.string(
                out.fault).decode())
        if out.write_len:
            self.i2c.i2c_write_noack(list(out.write[0:out.write_len]))
        if out.read_len:
            self.read_cmd.send([self.i2c.get_oid(), [], out.read_len])
        return self.reactor.monotonic() + out.wait
    def _report(self, temp):
        print_time = self.i2c.get_mcu().estimated_print_time(
            self.reactor.monotonic())
        self.callback(print_time, temp)
    def _failed(self, event, why):
        heater = self.heater
        # A heater takes a NaN for no reading and is off until the next one
        self._report(0. if heater is None else math.nan)
        if not self.is_failing:
            self.is_failing = True
            logging.info("aht20_f %s: %s", self.name, why)
        if event != LOST:
            return
        # What the status shows for no sensor, as with QIDI's module
        self.temp = self.humidity = 0.
        if heater is not None and heater.target_temp > 0.:
            heater.set_temp(0.)
            msg = ("Heater %s turned off, because its temperature sensor"
                   " can't be read: %s" % (self.name, why))
            logging.error(msg)
            self.printer.lookup_object('gcode').respond_info(
                "Code:QDE_005_001; Message:" + msg)

def load_config(config):
    pheaters = config.get_printer().lookup_object("heaters")
    pheaters.add_sensor_factory("AHT20_F", AHT20_F)
