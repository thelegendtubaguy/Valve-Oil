# Valve Oil: the Smart 5's X, Y and Z motors, in place of QIDI's compiled
# cuc.so
#
# The mainboard drives the coils itself, and homes an axis by its motor's
# stall. vo_klippy.so (rust/crates/vo-klippy/src/stall.rs) checks everything
# the mainboard is told, and what it says of a touch. This module has what
# only Klipper's Python can do. It reads the config, sends the commands, and
# is the endstop that homing.py homes X and Y with.
#
# QIDI's stall detector in the mainboard sees a stall once the motor has been
# thrown back a cycle. Valve Oil's mainboard firmware has one that sees the
# motor fall behind before that (firmware/smart5-mcu/stall.c), and this module
# switches it on. Without it, QIDI's ends every touch.
#
# Without the library Klipper starts, and the motors get no current and don't
# home.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import functools, logging, struct
import mcu, pins, vo_klippy

GAINS = (("m_kp", 20.), ("m_ki", 2.), ("m_kd", 0.),
         ("s_kp", 20.), ("s_ki", 2.), ("s_kd", 0.))
NO_LIBRARY = ("vo_klippy.so, a part of Valve Oil, can't be loaded, so the %s"
              " motor has no current and can't home. Reinstall Valve Oil.")
# Given back for a trigger the mainboard can't be asked about
NOT_A_TRIGGER = 5
# The rest is for touches that Valve Oil's own stall detector ends.
#
# A motor this many steps behind has stalled. 128 are an electrical cycle,
# 0.78 mm of belt. A motor pulls hardest at 32, and not far past that the belt
# throws it back a cycle once the steps stop. In 200 homes on the test
# printer at 50 mm/s, on 0.5 and 0.45 A the checked touch kept both motors'
# cycles in 1 of 30 at 36, 6 at 32, 15 at 28 and all 30 at 24, and in none
# with QIDI's detector. Even at 24 one motor slipped after the stop in 3 of 21
# homes, and none did in 40 on 0.6 A. On the way a motor was up to 29 steps
# behind on 0.35 A, 25 on 0.4, 22 on 0.5 and 0.45, and 16.2 on 0.6.
# The mainboard takes 16 to 90.
STALL_LIMIT = 22
# mA, for X's motor and Y's, since both turn for either axis
HOMING_CURRENT = 600
# The least QIDI's detector gets beside ours, in thousandths of V^2. On 0.6 A
# what it looks at reaches 13.3 to 15 on the way, and 13 is its usual.
HOMING_THRESHOLD = 18000

class StallDetector:
    """One motor's stall detector in Valve Oil's mainboard firmware."""
    FIRMWARE = "02.01.01.110-valve-oil."
    STATE, MAGIC, VERSION = 0x3af0, 0x4c545356, 1
    MOTORS = {0: STATE + 16, 1: STATE + 80}     # mt: its words
    # Of a motor's words, the first to read after a touch, and what follows
    RESULTS, FORMAT = 8, "<ffIfiI"
    ENDED_BY = ("nothing", "QIDI's detector", "Valve Oil's detector")
    def __init__(self, printer, motor_mcu, motor):
        """Raises unless the mainboard has it, and has taken the limit."""
        version = str(motor_mcu.get_status().get("mcu_version"))
        if not version.startswith(self.FIRMWARE):
            raise ValueError("mainboard firmware %s has no other" % version)
        from . import vo_mainboard_ram
        self.ram = vo_mainboard_ram.reader(printer, motor_mcu)
        self.words = self.MOTORS[motor]
        found = None
        try:
            if (self.ram.word(self.STATE), self.ram.word(self.STATE + 4)) == (
                    self.MAGIC, self.VERSION):
                found = self.ram.write(self.words, STALL_LIMIT)
        except Exception:
            # It may have a limit all the same, also from before a restart of
            # Klipper, which is too close for the current QIDI's homes on. Our
            # earlier builds have nothing there.
            self.ram.send(self.words, 0)
            raise
        if found is None:
            raise ValueError("mainboard firmware %s has no other" % version)
        if found != STALL_LIMIT:
            self.ram.send(self.words, 0)
            raise ValueError("the mainboard has a limit of %d steps, not %d"
                             % (found, STALL_LIMIT))
    def last_touch(self):
        """What the last touch was like, for the log."""
        first = self.words + self.RESULTS
        words = [self.ram.word(first + 4 * n)
                 for n in range(struct.calcsize(self.FORMAT) // 4)]
        furthest, before, ended, behind, count, ticks = struct.unpack(
            self.FORMAT, struct.pack("<%dI" % len(words), *words))
        return ("%s ended the touch %.3f s after it was armed, %.1f steps"
                " behind at count %d. Furthest behind: %.1f steps, and %.1f"
                " until 20 ms before the end"
                % (self.ENDED_BY[ended], ticks * 20e-6, behind, count,
                   furthest, before))

class Motor:
    """[cuc x]. It is also the pin cuc_x:virtual_endstop."""
    def __init__(self, config):
        self.printer = config.get_printer()
        self.name = config.get_name().split()[-1]
        self.motor = self.name.upper()
        self.mcu = mcu.get_printer_mcu(self.printer, config.get("mcu"))
        options = {
            "motor": config.getint("mt"),
            "microsteps": config.getint("microestep", 32),
            "current": config.getfloat("current", .8),
            "threshold": config.getfloat("ec"),
            "gains": [config.getfloat(name, value) for name, value in GAINS]}
        # QIDI's other options, which change nothing in its module either.
        # Klipper won't start on unread ones.
        config.getint("theshold", 0)
        config.getint("homing_delay_us", 0)
        loaded = vo_klippy.get_lib()
        self.lib = None
        if loaded is None:
            logging.error("cuc %s: %s", self.name, NO_LIBRARY % self.motor)
        else:
            self.ffi, self.lib = ffi, lib = loaded
            self.numbers = ffi.new("struct vo_cuc_numbers *")
            code = lib.vo_cuc_numbers(
                ffi.new("struct vo_cuc_options *", options), self.numbers)
            if code:
                raise config.error("[%s]: %s" % (config.get_name(),
                                                 self._message(code)))
            if abs(self.numbers.threshold / 1000. - options["threshold"]) > .01:
                logging.info("cuc %s: ec %s would stall at the wrong time, so"
                             " the mainboard gets %.1f", self.name,
                             options["threshold"],
                             self.numbers.threshold / 1000.)
            self.touches = ffi.new("struct vo_cuc_touches *")
            self.touch = ffi.new("struct vo_cuc_touch *")
            self.number = ffi.new("uint32_t *")
            self.clock = ffi.new("uint64_t *")
            # The current it has now, mA
            self.current = self.numbers.after_restart
            self.oid = self.mcu.create_oid()
            self.mcu.register_config_callback(self._build_config)
            self.printer.register_event_handler("stepper_enable:motor_off",
                                                self._motors_off)
            self.detector = None
            self.log_touches = True
            # X's and Y's motors and what they had before a touch, mA
            self.currents = []
            if self.numbers.motor in StallDetector.MOTORS:
                self.printer.register_event_handler("klippy:connect",
                                                    self._find_detector)
        self.dispatch = mcu.CUCTriggerDispatch(self.mcu)
        self.printer.lookup_object("pins").register_chip("cuc_" + self.name,
                                                         self)
        self._register_commands()
    def _message(self, code):
        return self.ffi.string(self.lib.vo_cuc_message(code)).decode()
    def _build_config(self):
        numbers, mcu = self.numbers, self.mcu
        mcu.add_config_cmd(
            "config_cuc oid=%d mt=%u ec=%u cu=%u ms=%u m_kp=%u m_ki=%u"
            " m_kd=%u s_kp=%u s_ki=%u s_kd=%u" % (
                self.oid, numbers.motor, numbers.threshold, numbers.current,
                numbers.microsteps, *numbers.gains))
        if numbers.after_restart:
            mcu.add_config_cmd(
                "config_cuc_set_current_ref oid=%d mt=%u current=%u"
                % (self.oid, numbers.motor, numbers.after_restart),
                on_restart=True)
        self.setup_home_cmd = mcu.lookup_command(
            "cuc_setup_home oid=%c clock=%u threshold=%u mt=%u trsync_oid=%c"
            " trigger_reason=%c error_reason=%c")
        self.query_cuc_cmd = mcu.lookup_command(
            "query_cuc oid=%c rest_ticks=%u")
        self.home_state_cmd = mcu.lookup_query_command(
            "query_cuc_home_state oid=%c",
            "cuc_home_state oid=%c homing=%c trigger_clock=%u",
            oid=self.oid)
        self.read_cmd = mcu.lookup_query_command(
            "config_cuc_read oid=%c mt=%u",
            "config_cuc_read_back oid=%c data=%u", oid=self.oid)
        self.current_cmd = mcu.lookup_command(
            "config_cuc_set_current_ref oid=%c mt=%u current=%u")

    def _find_detector(self):
        # Also after a restart of Klipper alone, which the mainboard keeps its
        # limit through. Nothing in here may keep Klipper from starting.
        self.detector = None
        if self.mcu.is_fileoutput():
            return
        try:
            self.detector = StallDetector(self.printer, self.mcu,
                                          self.numbers.motor)
        except Exception as e:
            logging.info("cuc %s: homes with QIDI's stall detector: %s",
                         self.name, e)
            return
        logging.info("cuc %s: homes with Valve Oil's stall detector, at %d"
                     " steps behind", self.name, STALL_LIMIT)
    def _log_touch(self):
        # Only for the log, so nothing in here fails a home
        if self.detector is None or not self.log_touches:
            return
        try:
            logging.info("cuc %s: %s", self.name, self.detector.last_touch())
        except Exception:
            logging.exception("cuc %s: the touch can't be read", self.name)
            self.log_touches = False
    def _take_homing_current(self):
        # In place of what the macros before a touch set for QIDI's detector
        motors = [motor for _, motor in self.printer.lookup_objects("cuc")
                  if motor.lib is not None
                  and motor.numbers.motor in StallDetector.MOTORS]
        self.currents = [(motor, motor.current) for motor in motors]
        for motor in motors:
            motor._set_current(HOMING_CURRENT)
    def _give_current_back(self):
        # The macros after a touch set the run current. A home without them
        # began on it. A lower current stays away until then, since it could
        # let go of a motor that still pushes on the frame.
        for motor, current in self.currents:
            if motor.current == HOMING_CURRENT < current:
                motor._set_current(current)
        self.currents = []
    def _motors_off(self, *args):
        # A failed home ends here, before the macro that gives the run current
        # back. Where a touch begins says nothing of the last one any more,
        # since the axis can be pushed now.
        self.touches.short_ones = 0
        usual = self.numbers.after_restart
        if usual and self.current != usual:
            self._set_current(usual)
    def _set_current(self, current):
        self.current_cmd.send([self.oid, self.numbers.motor, current])
        self.current = current

    # The endstop
    def setup_pin(self, pin_type, pin_params):
        if pin_type != "endstop" or pin_params["pin"] != "virtual_endstop":
            raise pins.error("cuc virtual endstop only useful as endstop")
        if pin_params["invert"] or pin_params["pullup"]:
            raise pins.error("Can not pull/invert cuc virtual pin")
        return self
    def get_mcu(self):
        return self.mcu
    def add_stepper(self, stepper):
        self.dispatch.add_stepper(stepper)
    def get_steppers(self):
        return self.dispatch.get_steppers()
    def query_endstop(self, print_time):
        return 0
    def home_zero(self):
        pass
    def home_start(self, print_time, sample_time, sample_count, rest_time,
                   triggered=True):
        if self.lib is None:
            raise self.printer.command_error(NO_LIBRARY % self.motor)
        numbers, trsync = self.numbers, mcu.MCU_trsync
        threshold = numbers.threshold
        if self.detector is not None:
            self._take_homing_current()
            threshold = max(threshold, HOMING_THRESHOLD)
        self.began = self.mcu.print_time_to_clock(print_time)
        self.query_cuc_cmd.send([self.oid, self.lib.vo_cuc_look(
            self.began, self.mcu.print_time_to_clock(print_time + rest_time))])
        self.setup_home_cmd.send([
            self.oid, self.began & 0xffffffff, threshold,
            numbers.motor, self.dispatch.get_oid(), trsync.REASON_ENDSTOP_HIT,
            NOT_A_TRIGGER])
        return self.dispatch.start(print_time)
    def home_wait(self, home_end_time):
        # Whatever fails in here, the motors follow the next move only once
        # the dispatch has stopped
        try:
            self.dispatch.wait_end(home_end_time)
            self.setup_home_cmd.send([self.oid, 0, 0, self.numbers.motor,
                                      0, 0, 0])
            state = self.home_state_cmd.send([self.oid])
        finally:
            self.query_cuc_cmd.send([self.oid, 0])
            reason = self.dispatch.stop()
            self._give_current_back()
        touch = self.touch
        touch.reason = reason
        touch.watching, touch.clock = state["homing"], state["trigger_clock"]
        touch.began = self.began
        touch.now = self.mcu.print_time_to_clock(
            self.mcu.estimated_print_time(
                self.printer.get_reactor().monotonic()))
        touch.frequency = self.mcu.seconds_to_clock(1.)
        ended = self.lib.vo_cuc_ended(self.touches, touch, self.clock)
        # Only now, since the clock above is the 32 bits nearest to this time,
        # and a mainboard that doesn't answer takes a while
        self._log_touch()
        if ended < 0:
            raise self.printer.command_error(self._message(ended))
        return self.mcu.clock_to_print_time(self.clock[0]) if ended else 0.

    # Commands
    def _register_commands(self):
        gcode = self.printer.lookup_object("gcode")
        for command, handler, desc in (
                ("SET_CUC_CURRENT", self.cmd_SET_CUC_CURRENT,
                 "Set a motor's current in A"),
                ("CUC_READ", self.cmd_CUC_READ,
                 "Measure the current in one coil of a motor")):
            gcode.register_mux_command(command, "STEPPER", self.name,
                                       self._needs_library(handler),
                                       desc=desc)
    def _needs_library(self, handler):
        def run(gcmd):
            if self.lib is None:
                raise gcmd.error(NO_LIBRARY % self.motor)
            handler(gcmd)
        return functools.wraps(handler)(run)
    def cmd_SET_CUC_CURRENT(self, gcmd):
        code = self.lib.vo_cuc_current(gcmd.get_float("CURRENT"), self.number)
        if code:
            raise gcmd.error("SET_CUC_CURRENT: %s" % self._message(code))
        current = self.number[0]
        self._set_current(current)
        gcmd.respond_info("%s motor: %.3f A" % (self.motor, current / 1000.))
    def cmd_CUC_READ(self, gcmd):
        found = self.read_cmd.send([self.oid, self.numbers.motor])
        gcmd.respond_info("%s motor: %.3f A in one coil"
                          % (self.motor, found["data"] / 1000.))

def load_config_prefix(config):
    return Motor(config)
