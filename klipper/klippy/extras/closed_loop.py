# Valve Oil: the Max 4's closed-loop X and Y motor drivers
#
# It replaces QIDI's compiled closed_loop.so. cl_interface.py owns the bus to
# the drivers and raises each whole reply as the event "cl:x" or "cl:y".
#
# vo_klippy.so (rust/crates/vo-klippy/src/closed_loop.rs) decides everything:
# what a driver is asked and told and when, what its answers mean, when a home
# can't start, and what the operator reads. This module has what only
# Klipper's Python can do. It reads the config, registers the commands, waits
# for replies, keeps the poll's timer, and raises errors.
#
# Without the library Klipper starts, and refuses to home X and Y.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import functools, logging
import vo_klippy

# Jobs, and what one asks for (closed_loop.rs)
SET_UP, CHECK, FAULTS, POLL, COMMAND = range(5)
DONE, ASK, SEND, PAUSE, SAY, TELL, LOG, WARN, FAULT = range(9)

MAX_CURRENT = 3000     # mA, QIDI's limit for the options
NO_LIBRARY = ("The %s motor can't home because vo_klippy.so, a part of Valve"
              " Oil, can't be loaded. Reinstall Valve Oil.")
UPDATING = ("A motor driver's firmware is being written. Try again once that"
            " is done.")

class ClosedLoop:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.name = config.get_name().split(None, 1)[1].lower()
        # Klipper's batch mode, where nothing answers
        self.batch = (self.printer.get_start_args().get("debugoutput")
                      is not None)
        self.addr = config.getint("addr", minval=1, maxval=254)
        options = {
            "address": self.addr, "axis": ord(self.name[0]),
            "batch": self.batch,
            "query_cycle": config.getfloat("query_cycle", 5.)}
        for name, default, highest in (
                ("run_current", None, MAX_CURRENT),
                ("home_current", None, MAX_CURRENT),
                ("microstep", 0, 0xff), ("homing_trigger_sval", 0, 0xffff),
                ("homing_trigger_eval", 0, 0xff),
                # Hardware 1.3's
                ("trigger_current", 500, 0xffff),
                ("trigger_time", 0, 0xffff), ("trigger_speed", 10, 0xffff)):
            default = () if default is None else (default,)
            options[name] = config.getint(name, *default, minval=0,
                                          maxval=highest)
        # QIDI's other options, which Klipper won't start on unread
        config.getint("hold_current", maxval=MAX_CURRENT)
        config.getint("coder_comp_threshold", 1000)
        config.getboolean("debug_mode", False)
        loaded = vo_klippy.get_lib()
        self.lib = None
        if loaded is not None:
            self.ffi, self.lib = ffi, lib = loaded
            self.driver = self._memory(lib.vo_cld_bytes())
            self.options = ffi.new("struct vo_cld_config *", options)
            lib.vo_cld_init(self.driver, ffi.sizeof(self.driver),
                            self.options)
            self.heard = ffi.new("struct vo_cld_action *")
            self.said = ffi.new("struct vo_cld_status *")
        self.ready = False
        self.notes = []
        self.poll_timer = None
        self.cl = self.printer.load_object(config, "cl_interface")
        self.cl.register_driver(config, self.addr, self.name)
        self.printer.load_object(config, "heaters").register_monitor(config)
        self.status = {
            "stepper_name": self.name, "stepper_addr": self.addr,
            "stepper_state": "not ready", "stepper_version": None,
            "stepper_hd_version": None, "version_ok": False,
            "valve_oil_firmware": False,
            "temperature": None, "stored_faults": None,
            "upgrade_status": self.cl.update.status(self.addr)}
        if self.lib is None:
            return
        self._register_commands()
        self.printer.register_event_handler("klippy:connect", self._connect)
        self.printer.register_event_handler("klippy:ready", self._ready)
        # vo-actor: a fault the driver reports, print or not. It stops Klipper
        # as QIDI's module does. While the driver is first set up it doesn't.
        self.printer.register_event_handler("cl:" + self.name,
                                            self._handle_reply)
    def _memory(self, size):
        # uint64_t for 8-byte alignment
        return self.ffi.new("uint64_t[]", (size + 7) // 8)
    def _string(self, text):
        return self.ffi.string(text).decode()

    # Status
    def _publish(self):
        said = self.said
        if not self.lib.vo_cld_status(self.driver, said):
            return
        # Klipper skips an object it has already sent, so a change makes a new
        # dict and never changes the one it has.
        faults = self._string(said.faults)
        self.status = dict(
            self.status, stepper_state=self._string(said.state),
            stepper_version=self._string(said.version) or None,
            stepper_hd_version=self._string(said.hardware) or None,
            version_ok=bool(said.answers),
            valve_oil_firmware=bool(said.ours),
            temperature=said.temperature if said.has_temperature else None,
            stored_faults=((faults.split(",") if faults else [])
                           if said.has_faults else None))
    def get_status(self, eventtime=None):
        update = self.cl.update.status(self.addr)
        if update is not self.status["upgrade_status"]:
            self.status = dict(self.status, upgrade_status=update)
        return self.status
    def is_set_up(self):
        """Whether the driver has its settings, or said it won't take them."""
        return self.lib is not None and bool(
            self.lib.vo_cld_is_set_up(self.driver))

    # Jobs
    def _run(self, job, tell=None, command=0, values=()):
        """Do a job to its end. The error it ended with, if any, and when the
        next poll is due."""
        ffi, lib = self.ffi, self.lib
        state = self._memory(lib.vo_cld_job_bytes())
        action = ffi.new("struct vo_cld_action *")
        first, second = (tuple(values) + (0., 0.))[:2]
        lib.vo_cld_begin(self.driver, state, ffi.sizeof(state), job, command,
                         first, second)
        reply = None
        while 1:
            code = lib.vo_cld_step(
                state, self.reactor.monotonic(), self.printer.is_shutdown(),
                ffi.NULL if reply is None else reply,
                0 if reply is None else len(reply), action)
            if code:
                raise RuntimeError("closed_loop %s: job %d lost its way"
                                   % (self.name, job))
            self._publish()
            kind, until, reply = action.kind, action.until, None
            if kind == ASK:
                reply = self._ask(bytes(action.data[0:action.len]), until)
            elif kind == SEND:
                self.cl.send_command(self.addr,
                                     bytes(action.data[0:action.len]))
            elif kind == PAUSE:
                self.reactor.pause(until)
            elif kind == DONE:
                return self._string(action.text), until
            else:
                self._tell(kind, self._string(action.text), tell)
    def _ask(self, frame, until):
        try:
            return self.cl.request(frame).wait(
                until if until >= 0. else self.reactor.NEVER)
        except Exception:
            logging.exception("closed_loop %s: request failed", self.name)
            return None
    def _tell(self, kind, text, tell=None):
        if kind == TELL:
            tell(text)
        elif kind == WARN:
            logging.warning("%s", text)
        else:
            logging.info("%s", text)
        if kind != SAY:
            return
        if self.ready:
            self.gcode.respond_raw(text)
        else:
            # Nobody listens until Klipper is ready
            self.notes.append(text)

    # Replies
    def _handle_reply(self, data):
        # An error that gets out of here shuts Klipper down
        try:
            self._reply(bytes(data))
        except Exception:
            logging.exception("closed_loop %s: reply failed", self.name)
    def _reply(self, data):
        heard = self.heard
        code = self.lib.vo_cld_hear(self.driver, self.printer.is_shutdown(),
                                    data, len(data), heard)
        if code:
            logging.info("$0x%x", code)
        before = self.status
        self._publish()
        for name, value in (("version", "stepper_version"),
                            ("version_ok", "version_ok")):
            if self.status[value] != before[value]:
                self.cl.register_device_property(self.addr, name,
                                                 self.status[value])
        if heard.kind == FAULT:
            text = self._string(heard.text)
            self.gcode.respond_raw("!! " + text.replace("\n", " "))
            self.printer.invoke_shutdown(text)
        elif heard.kind != DONE:
            self._tell(heard.kind, self._string(heard.text))

    # Klipper's start
    def _connect(self):
        # An error that gets out stops Klipper starting. RESTART ends this
        # with GreenletExit, which isn't an Exception and has to get out.
        try:
            # Turning the motor off hides an overcurrent
            enable = self.printer.lookup_object("stepper_enable")
            enable.lookup_enable("stepper_" + self.name
                                 ).register_state_callback(self._motor_enable)
            self._run(SET_UP)
        except Exception:
            logging.exception("closed_loop %s: setup failed", self.name)
    def _motor_enable(self, print_time, is_enable):
        if not is_enable:
            self.lib.vo_cld_motor_off(self.driver)
    def _ready(self):
        self.ready = True
        for message in self.notes:
            self.gcode.respond_raw(message)
        self.notes = []
        first = self.lib.vo_cld_ready(self.driver, self.reactor.monotonic())
        if self.batch:
            return
        # vo-actor: nothing, since it only asks. It skips its turn during an X
        # or Y home and ends at a shutdown.
        self.poll_timer = self.reactor.register_timer(self._poll, first)
    def _poll(self, eventtime):
        if self.cl.is_updating():
            return eventtime + 1.
        try:
            until = self._run(POLL)[1]
        except Exception:
            logging.exception("closed_loop %s: poll failed", self.name)
            until = eventtime + 5.
        return until if until >= 0. else self.reactor.NEVER

    # X and Y homes, called by homing.py
    @property
    def homes(self):
        """How many X and Y homes run."""
        return 0 if self.lib is None else self.lib.vo_cld_homes(self.driver)
    @homes.setter
    def homes(self, count):
        if self.lib is not None:
            self.lib.vo_cld_set_homes(self.driver, count)
    def check_before_home(self):
        """Give the driver what it should hold if it holds anything else.
        Raises the printer's command error, before X or Y moves, when it can't
        home."""
        if self.batch:
            return
        if self.lib is None:
            raise self.printer.command_error(NO_LIBRARY % self.name.upper())
        if self.cl.is_updating():
            raise self.printer.command_error(UPDATING)
        self.printer.lookup_object("toolhead").wait_moves()
        error, _ = self._run(CHECK)
        if error:
            raise self.printer.command_error(error)
    def read_faults(self):
        """After a touch that failed, before the motors move on or are turned
        off, which clears most faults. A fault stops Klipper."""
        if self.lib is not None:
            self._run(FAULTS)

    # Commands
    def _register_commands(self):
        ffi, lib = self.ffi, self.lib
        command, highest = 0, ffi.new("uint32_t *")
        while lib.vo_cld_command_name(command):
            values = []
            while 1:
                name = lib.vo_cld_command_value(command, len(values), highest)
                if not name:
                    break
                values.append((self._string(name), highest[0]))
            self.gcode.register_mux_command(
                self._string(lib.vo_cld_command_name(command)), "STEPPER",
                self.name, functools.partial(self._command, command, values),
                desc=self._string(lib.vo_cld_command_help(command)))
            command += 1
        self.gcode.register_mux_command(
            "UPGRADE_MOTOR", "STEPPER", self.name, self.cmd_UPGRADE_MOTOR,
            desc="Write the firmware in FILE to the driver")
    def _command(self, command, names, gcmd):
        if self.cl.is_updating():
            raise gcmd.error(UPDATING)
        values = [gcmd.get_int(name, minval=0, maxval=highest) if highest
                  else gcmd.get_float(name) for name, highest in names]
        error, _ = self._run(COMMAND, gcmd.respond_info, command, values)
        if error:
            raise gcmd.error(error)

    # Its firmware, which motor_update.py writes
    def cmd_UPGRADE_MOTOR(self, gcmd):
        path = gcmd.get("FILE")
        # Not an error, so that an installer that sends it sees it refused and
        # not a transfer that failed
        why = self.cl.update.prepare(self.addr, path)
        if why is None and self.status["stepper_hd_version"] == "1.3":
            why = "Its hardware takes other firmware."
        if why is not None:
            gcmd.respond_info("The %s motor's driver was sent nothing. %s"
                              % (self.name.upper(), why))
            return
        # The driver drops the motor, and comes back with it anywhere within a
        # cycle
        toolhead = self.printer.lookup_object("toolhead")
        toolhead.wait_moves()
        self.printer.lookup_object("stepper_enable").set_motors_enable(
            ["stepper_x", "stepper_y"], False)
        toolhead.wait_moves()
        toolhead.get_kinematics().clear_homing_state("xy")
        # Its encoder will count from elsewhere, for vo_exact_home
        self.printer.send_event("closed_loop:driver_restart", self.name)
        gcmd.respond_info("Writing the %s motor driver's firmware from %s."
                          " Don't turn the printer off." % (
                              self.name.upper(), path))
        self.status = dict(self.status, stepper_state="upgrading")
        self.cl.update.run(self.addr, self._updated)
    def _updated(self, message):
        # Whatever it was told and said before is gone
        self.lib.vo_cld_init(self.driver, self.ffi.sizeof(self.driver),
                             self.options)
        self.status = dict(self.status, stepper_state="not ready",
                           stepper_version=None, stepper_hd_version=None,
                           version_ok=False, valve_oil_firmware=False,
                           temperature=None, stored_faults=None)
        self.reactor.update_timer(self.poll_timer, self.reactor.NEVER)
        self._tell(SAY, "The %s %s." % (self.name.upper(), message))
        self.reactor.register_callback(self._set_up_again)
    def _set_up_again(self, eventtime):
        try:
            self._run(SET_UP)
        except Exception:
            logging.exception("closed_loop %s: setup failed", self.name)
        self.reactor.update_timer(self.poll_timer, self.lib.vo_cld_ready(
            self.driver, self.reactor.monotonic()))


def load_config_prefix(config):
    return ClosedLoop(config)
