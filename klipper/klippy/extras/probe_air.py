# Valve Oil: QIDI's load-cell probe, [probe_air], which is also Z's endstop.
#
# A CS1237 on the toolhead board reads a load cell the nozzle presses on. The
# board zeroes it, watches it during a touch, and stops Z itself
# (firmware/thr-open/qidi_thr.c). Klippy's side is vo_klippy.so's vo_lc_
# functions (rust/crates/vo-klippy/src/load_cell.rs): what to send and when to
# ask again, whether a reply is whole, and what a touch came to. Here is what
# only Klipper's Python can do: the config section, the MCU's oid and trigger
# synchronisation, the waits, and the objects and commands others use.
#
# There is no other way to read the load cell here, so Klippy doesn't start
# without the library. Whatever a touch can't be sure of ends the move and
# raises an error.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging
import mcu, serialhdl, vo_klippy
from . import bulk_sensor, probe

# The commands' names are struct vo_lc_setup's
COMMANDS = {
    "begin": "query_cs1237_begin oid=%c config=%u",
    "read_config": "query_cs1237_config_r oid=%c",
    "zero": "query_cs1237_zero oid=%c",
    "kept_zero": "query_cs1237_zero_read_only oid=%c",
    "read": "query_cs1237_read oid=%c reg=%u read_len=%u",
    "rest": "query_cs1237 oid=%c rest_ticks=%u",
    "arm": "cs1237_setup_home oid=%c clock=%u threshold=%u trsync_oid=%c"
           " trigger_reason=%c error_reason=%c filter=%u",
    "home_state": "query_cs1237_home_state oid=%c"}
# In the order of load_cell.rs's Reply
REPLIES = (
    "query_cs1237_begin_read oid=%c config=%u",
    "query_cs1237_zero_config_read oid=%c config=%u",
    "query_cs1237_zero_read oid=%c data=%*s",
    "query_cs1237_zero_read_o oid=%c data=%*s",
    "query_cs1237_data oid=%c data=%*s",
    "cs1237_home_state oid=%c homing=%c trigger_clock=%u")
# load_cell.rs's Op
BEGIN, READ_CONFIG, ZERO, KEPT_ZERO, READ, ARM, DISARM, REST = range(1, 9)
# struct vo_lc_run's action
DONE, SEND, SEND_AND_WAIT, PAUSE = range(4)

# The readings as QIDI's Box modules (box_extras.so, box2base.so) take them
# from their own load cell module, by its names
class QidiReadings:
    def __init__(self, endstop):
        self._endstop = endstop
        self.oid = endstop.oid
        self.query_cs1237_end_cmd = self
    def send(self, data=(), minclock=0, reqclock=0):
        counts = self._endstop.read_counts()
        return {"oid": self.oid,
                "data": (counts & 0xffffff).to_bytes(4, "little")}

# The memory the serial thread writes replies to. A Klippy that ended badly
# may leave its serial thread running, so none of it is ever freed.
STATES = []

# The load cell as an endstop, which probe.py and homing.py probe with
class LoadCellEndstop:
    def __init__(self, config):
        self.printer = config.get_printer()
        loaded = vo_klippy.get_lib()
        if loaded is None:
            raise config.error(
                "The load-cell probe needs Valve Oil's vo_klippy.so, which"
                " can't be loaded. klippy.log says why. Run Valve Oil's"
                " installer again.")
        self.ffi, self.lib = loaded
        config.getchoice("sensor_type", ["c_sensor"])
        delta_v = config.getfloat("delta_v", 0.1)
        self.threshold = self.lib.vo_lc_threshold(delta_v)
        if self.threshold < 0:
            raise config.error("Option 'delta_v' in section '%s' %s" % (
                config.get_name(), self._message(self.threshold)))
        # QIDI's module takes these too. The first two change nothing there
        # either, and no config sets probe_accel, a touch's acceleration.
        for option in ("voltage", "fil", "probe_accel"):
            config.getfloat(option, None)
        ppins = self.printer.lookup_object("pins")
        self.dout, self.sclk = [ppins.lookup_pin(config.get(option))
                                for option in ("dout_pin", "sclk_pin")]
        self.mcu = self.dout["chip"]
        if self.sclk["chip"] is not self.mcu:
            raise config.error("[%s] dout_pin and sclk_pin have to be on one"
                               " board" % (config.get_name(),))
        self.oid = self.mcu.create_oid()
        self.mcu.register_config_callback(self._build_config)
        self._dispatch = mcu.TriggerDispatch(self.mcu)
        self._sensor_helper = QidiReadings(self)
        self.state = self.start_clock = None
        self.is_configured = False
        self.printer.register_event_handler("klippy:ready", self._ready)
        gcode = self.printer.lookup_object("gcode")
        for name in ("WEIGHTING_DEBUG_QUERY", "WEIGHTING_DEBUG_ZERO_DATA",
                     "WEIGHTING_TEST", "CS_WEIGHT_BEGIN",
                     "CS_WEIGHT_READ_CONFIG"):
            gcode.register_command(
                name, getattr(self, "cmd_" + name),
                desc=getattr(self, "cmd_%s_help" % (name,)))
    def _message(self, code):
        return self.ffi.string(self.lib.vo_lc_message(code)).decode()
    # What the board is configured with, and where its replies go
    def _build_config(self):
        self.mcu.add_config_cmd("config_cs1237 oid=%d dout_pin=%s sclk_pin=%s"
                                % (self.oid, self.dout["pin"],
                                   self.sclk["pin"]))
        parser = self.mcu._serial.get_msgparser()
        ffi, lib = self.ffi, self.lib
        found = [bulk_sensor.SerialSink.find(self.mcu, self.oid, reply)
                 for reply in REPLIES]
        if None in found:
            raise self.printer.config_error(
                "Klipper can't take the toolhead load cell's replies")
        setup = {name: parser.lookup_msgid(command)
                 for name, command in COMMANDS.items()}
        setup.update(frequency=self.mcu.seconds_to_clock(1.), oid=self.oid,
                     trsync_oid=self._dispatch.get_oid(),
                     threshold=self.threshold,
                     prefix_lens=[len(prefix) for _, prefix in found])
        nbytes = lib.vo_lc_bytes()
        # uint64_t for 8-byte alignment
        state = ffi.new("uint64_t[]", (nbytes + 7) // 8)
        code = lib.vo_lc_init(state, nbytes,
                              ffi.new("struct vo_lc_setup *", setup))
        if code:
            raise self.printer.config_error(self._message(code))
        STATES.append(state)
        self.state = state
        self.sinks = [
            bulk_sensor.SerialSink(self.mcu, sq, prefix, ffi, lib.vo_lc_sink,
                                   lib.vo_lc_mailbox(state, place))
            for place, (sq, prefix) in enumerate(found)]
    def _configure(self):
        self.is_configured = False
        config = self._run(BEGIN).value
        self.is_configured = True
        return config
    def _ready(self):
        if self.mcu.is_fileoutput():
            return
        try:
            self._configure()
        except self.printer.command_error as e:
            # The printer is of use without its probe, and each zero tries
            # again
            msg = ("The toolhead's load cell can't be set up, so Z can't home"
                   " or probe: %s" % (e,))
            self.printer.lookup_object("gcode").respond_info(msg)
    # Has the board do one of load_cell.rs's operations. A touch's go on its
    # trigger synchronisation's queue, so the board gets them in order.
    def _run(self, op, clock=0, cq=None):
        run = self.ffi.new("struct vo_lc_run *", {"op": op, "clock": clock})
        serial, reactor = self.mcu._serial, self.printer.get_reactor()
        if cq is None:
            cq = serial.get_default_command_queue()
        while 1:
            code = self.lib.vo_lc_next(self.state, run)
            if code:
                raise self.printer.command_error(self._message(code))
            if run.action == DONE:
                return run
            if run.action == PAUSE:
                reactor.pause(reactor.monotonic() + run.pause)
                continue
            data = list(run.data[0:run.len])
            try:
                if run.action == SEND_AND_WAIT:
                    serial.raw_send_wait_ack(data, 0, 0, cq)
                else:
                    serial.raw_send(data, 0, 0, cq)
            except serialhdl.error as e:
                raise self.printer.command_error(str(e))
    # What others read
    def read_counts(self):
        """The load cell's reading, a signed 24-bit count."""
        return self._run(READ).value
    def read_mv(self):
        return self.lib.vo_lc_millivolts(self.read_counts())
    # homing.py's and probe.py's endstop
    def get_mcu(self):
        return self.mcu
    def add_stepper(self, stepper):
        self._dispatch.add_stepper(stepper)
    def get_steppers(self):
        return self._dispatch.get_steppers()
    def get_position_endstop(self):
        return 0.
    def query_endstop(self, print_time):
        # The board watches for contact only during a touch
        return False
    def home_zero(self):
        """Zero the load cell where it is now. Touches measure from here."""
        if self.mcu.is_fileoutput():
            return
        if not self.is_configured:
            self._configure()
        zero = self._run(ZERO).value
        logging.info("WEIGHT:CS1237 ZERO:%.3f",
                     self.lib.vo_lc_millivolts(zero))
    def home_start(self, print_time, sample_time, sample_count, rest_time,
                   triggered=True):
        # Armed first, since the dispatch's start waits in the queue until just
        # before print_time
        self.start_clock = self.mcu.print_time_to_clock(print_time)
        self._run(ARM, self.start_clock & 0xffffffff,
                  self._dispatch.get_command_queue())
        return self._dispatch.start(print_time)
    def home_wait(self, home_end_time):
        self._dispatch.wait_end(home_end_time)
        if self.mcu.is_fileoutput():
            self._dispatch.stop()
            return home_end_time
        cq = self._dispatch.get_command_queue()
        # The steppers stay stopped until the dispatch has, whatever happens
        try:
            run = self._run(DISARM, cq=cq)
        finally:
            reason = self._dispatch.stop()
        # On the queue of the zero that comes next, so the board gets it first
        self._run(REST)
        reactor = self.printer.get_reactor()
        now = self.mcu.print_time_to_clock(
            self.mcu.estimated_print_time(reactor.monotonic()))
        trigger = self.ffi.new("uint64_t *")
        touch = self.lib.vo_lc_touch(self.state, run, reason,
                                     self.start_clock, now, trigger)
        if touch < 0:
            raise self.printer.command_error(self._message(touch))
        # Klipper takes 0 for a move that ended without a trigger
        return self.mcu.clock_to_print_time(trigger[0]) if touch else 0.
    def probing_move(self, pos, speed):
        homing = self.printer.lookup_object("homing")
        return homing.probing_move(self, pos, speed)
    def multi_probe_begin(self):
        pass
    def multi_probe_end(self):
        pass
    def probe_prepare(self, hmove):
        pass
    def probe_finish(self, hmove):
        pass
    # QIDI's diagnostic commands
    def _reading(self, counts):
        return "%d counts, %.6f mV" % (counts,
                                       self.lib.vo_lc_millivolts(counts))
    cmd_WEIGHTING_DEBUG_QUERY_help = "Read the toolhead's load cell"
    def cmd_WEIGHTING_DEBUG_QUERY(self, gcmd):
        gcmd.respond_info("Load cell: %s" % (
            self._reading(self.read_counts()),))
    cmd_WEIGHTING_DEBUG_ZERO_DATA_help = "Zero the toolhead's load cell"
    def cmd_WEIGHTING_DEBUG_ZERO_DATA(self, gcmd):
        self._run(ZERO)
        gcmd.respond_info("Load cell zero: %s" % (
            self._reading(self._run(KEPT_ZERO).value),))
    cmd_WEIGHTING_TEST_help = cmd_WEIGHTING_DEBUG_ZERO_DATA_help
    cmd_WEIGHTING_TEST = cmd_WEIGHTING_DEBUG_ZERO_DATA
    cmd_CS_WEIGHT_READ_CONFIG_help = "Read the load cell chip's configuration"
    def cmd_CS_WEIGHT_READ_CONFIG(self, gcmd):
        gcmd.respond_info("Load cell configuration: 0x%02x, and it should be"
                          " 0x3c" % (self._run(READ_CONFIG).value,))
    cmd_CS_WEIGHT_BEGIN_help = "Configure the load cell chip"
    def cmd_CS_WEIGHT_BEGIN(self, gcmd):
        gcmd.respond_info("Load cell configured: 0x%02x" % (
            self._configure(),))

# The [probe_air] section, Klipper's "probe" object
class PrinterAirProbe:
    def __init__(self, config):
        self.mcu_probe = LoadCellEndstop(config)
        self.cmd_helper = probe.ProbeCommandHelper(
            config, self, self.mcu_probe.query_endstop)
        self.probe_offsets = probe.ProbeOffsetsHelper(config)
        self.probe_session = probe.ProbeSessionHelper(config, self.mcu_probe)
    def get_probe_params(self, gcmd=None):
        return self.probe_session.get_probe_params(gcmd)
    def get_offsets(self, gcmd=None):
        return self.probe_offsets.get_offsets(gcmd)
    def get_status(self, eventtime):
        return self.cmd_helper.get_status(eventtime)
    def start_probe_session(self, gcmd):
        return self.probe_session.start_probe_session(gcmd)

def load_config(config):
    probe_air = PrinterAirProbe(config)
    config.get_printer().add_object("probe", probe_air)
    return probe_air
