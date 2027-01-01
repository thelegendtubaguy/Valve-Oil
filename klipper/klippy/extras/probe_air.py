# Valve Oil: QIDI's load-cell probe, [probe_air], which is also Z's endstop.
#
# A CS1237 on the toolhead board reads a load cell the nozzle presses on. The
# board zeroes it, watches it during a touch, and stops Z itself
# (firmware/thr-open/qidi_thr.c). Klippy's side is vo_klippy.so's vo_lc_
# functions (rust/crates/vo-klippy/src/load_cell.rs): the commands and
# replies, when to ask again, the config's checks, what a touch came to, and
# every text. Here are the calls into Klipper they need: the config section,
# the MCU's oid, ids and serial port, its trigger synchronisation, the waits,
# and the objects and commands others use.
#
# There is no other way to read the load cell here, so Klippy doesn't start
# without the library. Whatever a touch can't be sure of ends the move and
# raises an error.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import functools, logging
import mcu, serialhdl, vo_klippy
from . import bulk_sensor, probe

# load_cell.rs's Op, but for the console's own
BEGIN, HOME_ZERO, READ, ARM, DISARM, REST = range(1, 7)
# struct vo_lc_run's action
DONE, SEND, SEND_AND_WAIT, PAUSE = range(4)
# VO_LC_NOT_READY, what goes before the error of a failed start
NOT_READY = -9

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
        # QIDI's module takes these too. The first two change nothing there
        # either, and no config sets probe_accel, a touch's acceleration.
        for option in ("voltage", "fil", "probe_accel"):
            config.getfloat(option, None)
        ppins = self.printer.lookup_object("pins")
        self.dout, self.sclk = [ppins.lookup_pin(config.get(option))
                                for option in ("dout_pin", "sclk_pin")]
        self.mcu = self.dout["chip"]
        self.threshold = self.lib.vo_lc_config(
            config.getfloat("delta_v", 0.1), self.sclk["chip"] is self.mcu)
        if self.threshold < 0:
            raise config.error(self._message(self.threshold))
        self.oid = self.mcu.create_oid()
        self.mcu.register_config_callback(self._build_config)
        self._dispatch = mcu.TriggerDispatch(self.mcu)
        self._sensor_helper = QidiReadings(self)
        self.state = None
        self.printer.register_event_handler("klippy:ready", self._ready)
        gcode = self.printer.lookup_object("gcode")
        command, place = self.ffi.new("struct vo_lc_console *"), 0
        while self.lib.vo_lc_console(place, command):
            gcode.register_command(
                self._text(command.name),
                functools.partial(self._console, command.op),
                desc=self._text(command.help))
            place += 1
    def _text(self, text):
        return self.ffi.string(text).decode()
    def _message(self, code):
        return self._text(self.lib.vo_lc_message(code))
    # What the board is configured with, and where its replies go
    def _build_config(self):
        self.mcu.add_config_cmd("config_cs1237 oid=%d dout_pin=%s sclk_pin=%s"
                                % (self.oid, self.dout["pin"],
                                   self.sclk["pin"]))
        parser = self.mcu._serial.get_msgparser()
        ffi, lib = self.ffi, self.lib
        setup = ffi.new("struct vo_lc_setup *", dict(
            frequency=self.mcu.seconds_to_clock(1.), oid=self.oid,
            trsync_oid=self._dispatch.get_oid(), threshold=self.threshold))
        for place in range(len(setup.commands)):
            setup.commands[place] = parser.lookup_msgid(
                self._text(lib.vo_lc_command(place)))
        found = [bulk_sensor.SerialSink.find(
                     self.mcu, self.oid, self._text(lib.vo_lc_reply(place)))
                 for place in range(len(setup.prefix_lens))]
        setup.prefix_lens = [len(sink[1]) if sink else 0 for sink in found]
        nbytes = lib.vo_lc_bytes()
        # uint64_t for 8-byte alignment
        state = ffi.new("uint64_t[]", (nbytes + 7) // 8)
        code = lib.vo_lc_init(state, nbytes, setup)
        if code:
            raise self.printer.config_error(self._message(code))
        STATES.append(state)
        self.state = state
        self.sinks = [
            bulk_sensor.SerialSink(self.mcu, sq, prefix, ffi, lib.vo_lc_sink,
                                   lib.vo_lc_mailbox(state, place))
            for place, (sq, prefix) in enumerate(found)]
    def _ready(self):
        if self.mcu.is_fileoutput():
            return
        try:
            self._run(BEGIN)
        except self.printer.command_error as e:
            # The printer is of use without its probe, and each zero tries
            # again
            self.printer.lookup_object("gcode").respond_info(
                self._message(NOT_READY) + str(e))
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
    def _console(self, op, gcmd):
        gcmd.respond_info(self._text(self._run(op).text))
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
        if not self.mcu.is_fileoutput():
            logging.info(self._text(self._run(HOME_ZERO).text))
    def home_start(self, print_time, sample_time, sample_count, rest_time,
                   triggered=True):
        # Armed first, since the dispatch's start waits in the queue until just
        # before print_time
        self._run(ARM, self.mcu.print_time_to_clock(print_time),
                  self._dispatch.get_command_queue())
        return self._dispatch.start(print_time)
    def home_wait(self, home_end_time):
        self._dispatch.wait_end(home_end_time)
        if self.mcu.is_fileoutput():
            self._dispatch.stop()
            return home_end_time
        # The steppers stay stopped until the dispatch has, whatever happens
        try:
            run = self._run(DISARM, cq=self._dispatch.get_command_queue())
        finally:
            reason = self._dispatch.stop()
        # On the queue of the zero that comes next, so the board gets it first
        self._run(REST)
        now = self.mcu.print_time_to_clock(self.mcu.estimated_print_time(
            self.printer.get_reactor().monotonic()))
        trigger = self.ffi.new("uint64_t *")
        touch = self.lib.vo_lc_touch(self.state, run, reason, now, trigger)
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
