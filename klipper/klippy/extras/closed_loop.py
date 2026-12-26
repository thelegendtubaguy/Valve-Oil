# Valve Oil: the Max 4's closed-loop X and Y motor drivers
#
# It replaces QIDI's compiled closed_loop.so. QIDI's cl_interface.so still
# owns the bus to the drivers. It sends one request at a time, frees the bus
# 0.5 s after a request nothing answered, and raises each reply as the event
# "cl:x" or "cl:y". QIDI's upgrade_motor.so still sends driver firmware.
#
# A driver can boot on settings other than printer.cfg's, so each driver is
# set up and read back in klippy:connect, before Klipper is ready, and checked
# again at the start of every X and Y home (homing.py). The poll only asks. A
# driver writes some changed settings with its motor off for a moment, and one
# written while the driver is on homing current saves that as its run current.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import functools, logging, math

READ_STATUS = 0x37
READ_TEMPERATURE = 0x3b
READ_VERSION = 0x40
REBOOT = 0x41
READ_SETTINGS = 0x47
READ_STORED_FAULTS = 0x4a
SILENCE = 0x50
HOMING_TRIGGER = 0x51
HOMING_STATE = 0x55
HOMING_MODE = 0x56
HOMING_MODE_1_3 = 0xa5
READ_DETECTOR = 0xf2
WORKING = b"\x02"      # leaves homing state and homing mode
HARDWARE_1_3 = 0x13
# Their replies come often, so klippy.log gets no line for them. The first is
# the position error, which the homing guard and step-loss monitor ask for.
UNLOGGED = (0x39, READ_TEMPERATURE)

REPLY_TIME = .5        # cl_interface's, whatever timeout it's given
REPLY_MARGIN = .1
MAX_UNANSWERED = 3     # requests in a row that end an attempt
ATTEMPT_TIME = 2.      # for one driver, so that ready isn't held up for long
SETTING_TRIES = 3
REBOOT_TRIES = 3
REBOOT_TIME = 5.
FIRST_POLL = 5.        # after ready
MIN_QUERY_CYCLE = 2.
MISSED_LIMIT = 4       # status requests in a row until "not connect"
FAULT_READS = 3        # one a poll, for a driver that may not have them
AFTER_UPDATE = 3.      # until a driver with new firmware is asked again

# On this firmware a driver keeps its motor off after an overcurrent until it
# reboots, though it reads idle once the motor is disabled. Its main loop has
# stopped, so it's told apart by a detector that never starts.
HOLDS_OFF_FIRMWARE = "03.01.10.15"
# On these a run current sent without QIDI's zero after it is stored.
STORING_FIRMWARE = ("03.01.10.13", "03.01.10.15")
DETECTOR_TIME = .6
DETECTOR_PAUSE = .05

# What a driver's status code means: the name in stepper_state, and Klipper's
# message, whose first line is the motor and the fault and second what to do.
CHECK_MOTOR = ("Turn the printer off, check that motor's cable and that the"
               " toolhead moves freely, then turn the printer on again.")
CHECK_POWER = ("Turn the printer off and on again. If it comes back, have the"
               " printer's power supply checked.")
OVERCURRENT = ("overcurrent", "The %s motor's driver reported an overcurrent"
               " and turned the motor off.", CHECK_MOTOR)
FAULTS = {
    2: OVERCURRENT,
    3: ("phase_loss", "The %s motor's driver reported a phase loss, so a wire"
        " to the motor isn't connected, and turned the motor off.",
        "Turn the printer off, check that motor's cable, then turn the printer"
        " on again."),
    4: ("overvoltage", "The %s motor's driver reported an overvoltage. Its"
        " supply voltage is too high.", CHECK_POWER),
    5: ("undervoltage", "The %s motor's driver reported an undervoltage. Its"
        " supply voltage is too low.", CHECK_POWER),
    6: ("out_of_tolerance", "The %s motor's driver reported a position error"
        " out of tolerance and turned the motor off.", CHECK_MOTOR),
    7: ("encoder_alarm", "The %s motor's driver reported an encoder fault and"
        " turned the motor off.", CHECK_MOTOR),
    8: ("high_temp_alarm", "The %s motor's driver reported overheating and"
        " turned the motor off.",
        "Turn the printer off, let that motor cool down, and check that the"
        " toolhead moves freely before you turn the printer on again."),
    # 03.01.10.15's code for an overcurrent.
    9: OVERCURRENT,
}
STATES = {0: "running", 1: "idle"}
STATES.update((code, fault[0]) for code, fault in FAULTS.items())

# Why a home stops before X or Y moves.
HOME_SILENT = ("The %s motor's driver isn't answering, so homing stopped"
               " before moving. Check that motor's cable, then home again.")
HOME_UPDATING = ("The %s motor's driver is getting new firmware, so homing"
                 " stopped before moving. Home again once the update has"
                 " finished.")
HOME_HELD_OFF = ("The %s motor's driver keeps its motor off, as it does after"
                 " an overcurrent, so homing stopped before moving. Turn the"
                 " printer off, check that motor's cable, then turn the"
                 " printer on again.")

# The settings, in the order QIDI's module sends them.
SETTINGS = (("trigger", HOMING_TRIGGER), ("home_current", 0x93),
            ("tlr_error", 0x88), ("run_current", 0x83), ("microstep", 0x84))
SETTINGS_1_3 = (("trigger_current", 0xa1), ("trigger_time", 0xa2),
                ("trigger_speed", 0xa3), ("run_current", 0xa4),
                ("microstep", 0xa0))
# Where the reply to READ_SETTINGS has them.
SETTINGS_LENGTH = 38
HELD_AT = {"run_current": slice(5, 7), "microstep": slice(7, 8),
           "tlr_error": slice(11, 12), "home_current": slice(33, 35)}
LABELS = {"trigger": "homing thresholds", "home_current": "homing current",
          "tlr_error": "position error check", "run_current": "run current",
          "microstep": "microsteps", "trigger_current": "homing current limit",
          "trigger_time": "homing time", "trigger_speed": "homing speed"}
# What `wrong` is when a driver answers but too few requests to set it up.
UNCONFIRMED = {"unconfirmed": None}

MAX_CURRENT = 3000     # mA, QIDI's limit for the options
# Commands that send one frame: function code, hardware 1.3's when it takes
# another, parameters as (name, bytes, highest), what follows them, and the
# setting it changes.
VALUE = (("VALUE", 1, 0xff),)
CURRENT = (("VALUE", 2, MAX_CURRENT),)
COMMANDS = {
    "SET_HOMING_STATE": (HOMING_STATE, None, VALUE, b"", None,
                         "Homing state, 1 to enter and 2 to leave"),
    "SET_HOMING_MODE": (HOMING_MODE, HOMING_MODE_1_3, VALUE, b"", None,
                        "End-of-axis detector, 1 to arm and 2 to disarm"),
    # With this zero after it, the driver keeps a run current until it reboots
    "SET_OPERATING_CURRENT": (0x83, 0xa4, CURRENT, b"\x00", "run_current",
                              "Run current in mA"),
    "SET_HOMING_CURRENT": (0x93, None, CURRENT, b"", "home_current",
                           "Homing current in mA"),
    "SET_HOMING_TRIGGER_CURRENT": (
        HOMING_TRIGGER, None, (("SV", 2, 0xffff), ("EV", 1, 0xff)), b"",
        "trigger", "Homing thresholds"),
    "SET_MICROSTEPPING": (0x84, 0xa0, VALUE, b"", "microstep", "Microsteps"),
    "SET_MOTOR_TEMP_PROTECT": (0x4b, None, VALUE, b"", None,
                               "Overheating limit in tens of degrees"),
    "SET_STALL_TOLERANCE": (0x89, None, (("VALUE", 2, 0xffff),), b"", None,
                            "Position error limit"),
    "ENTER_ENFORCE_MODE": (0x82, None, (), b"\x03", None,
                           "Enter enforce mode"),
    "EXIT_ENFORCE_MODE": (0x82, None, (), b"\x01", None, "Leave enforce mode"),
    "CLOSE_TLR_ERROR": (0x88, None, (), b"\x00", "tlr_error",
                        "Turn the position error check off"),
    "OPEN_TLR_ERROR": (0x88, None, (), b"\x01", "tlr_error",
                       "Turn the position error check on"),
    "READ_MOTOR_STATUS": (READ_STATUS, None, (), b"", None,
                          "Ask for the status"),
    "READ_MOTOR_VERSION": (READ_VERSION, None, (), b"", None,
                           "Ask for the firmware version"),
    "READ_MOTOR_TEMP": (READ_TEMPERATURE, None, (), b"", None,
                        "Ask for the temperature"),
    "READ_MOTOR_CURRENT": (0x00, None, (), b"\x83", None,
                           "Ask for the run current"),
    "READ_CODER_ERROR": (0x39, None, (), b"", None,
                         "Ask for the position error"),
}
PULSE_DUTY = 0x87
PULSE_DUTIES = {0: 0, 4: 1, 20: 2, 40: 3}
# What a driver stores in its flash, its live run current along with it.
SETTERS = frozenset((0x4b, HOMING_TRIGGER, 0x82, 0x83, 0x84, PULSE_DUTY, 0x88,
                     0x89, 0x93, 0xa0, 0xa4))


class Unfinished(Exception):
    """The driver left too many requests of an attempt unanswered."""


def celsius(reading):
    """The temperature for a reading of the driver's 12-bit ADC, None without
    one. A driver reads 0 for its first 10 s or so."""
    if not 0 < reading < 4096:
        return None
    # A thermistor above a fixed resistor, fitted to the readings QIDI's
    # module and the driver have for 60 to 120 degrees.
    ratio = (4096. / reading - 1.) / 1.52
    return int(round(1. / (1. / 298.15 + math.log(ratio) / 4400.) - 273.15))


class ClosedLoop:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.name = config.get_name().split(None, 1)[1].lower()
        self.motor = self.name.upper()
        # Klipper's batch mode, where nothing answers
        self.batch = (self.printer.get_start_args().get("debugoutput")
                      is not None)
        self.addr = config.getint("addr", minval=1, maxval=254)
        run_current = config.getint("run_current", minval=0,
                                    maxval=MAX_CURRENT)
        home_current = config.getint("home_current", minval=0,
                                     maxval=MAX_CURRENT)
        microstep = config.getint("microstep", 0, minval=0, maxval=0xff)
        start = config.getint("homing_trigger_sval", 0, minval=0,
                              maxval=0xffff)
        end = config.getint("homing_trigger_eval", 0, minval=0, maxval=0xff)
        # Hardware 1.3's
        trigger_current = config.getint("trigger_current", 500, minval=0,
                                        maxval=0xffff)
        trigger_time = config.getint("trigger_time", 0, minval=0,
                                     maxval=0xffff)
        trigger_speed = config.getint("trigger_speed", 10, minval=0,
                                      maxval=0xffff)
        self.query_cycle = max(MIN_QUERY_CYCLE,
                               config.getfloat("query_cycle", 5.))
        # QIDI's other options, which Klipper won't start on unread
        config.getint("hold_current", maxval=MAX_CURRENT)
        config.getint("coder_comp_threshold", 1000)
        config.getboolean("debug_mode", False)
        # What the driver should hold, as the data of the frame that sets it.
        # As in QIDI's module, most aren't sent at 0.
        def two_bytes(value):
            return value.to_bytes(2, "big")
        self.wanted = {
            "trigger": two_bytes(start) + bytes([end]) if start else None,
            "home_current": two_bytes(home_current) if home_current else None,
            "tlr_error": b"\x00",
            "run_current": (two_bytes(run_current) + b"\x00" if run_current
                            else None),
            "microstep": bytes([microstep]) if microstep else None,
            "trigger_current": two_bytes(trigger_current),
            "trigger_time": two_bytes(trigger_time) if trigger_time else None,
            "trigger_speed": two_bytes(trigger_speed),
        }
        self.config_run_current = self.wanted["run_current"]
        # What the driver last said
        self.code = self.version = self.hardware = None
        self.temperature = self.stored_faults = None
        self.missed = 0
        self.ask_version, self.fault_reads = True, FAULT_READS
        # Setup. `wrong` has the settings the driver didn't take at the last
        # one, as (wanted, held).
        self.set_up = False
        # None until the driver has answered READ_SETTINGS once
        self.has_settings_reply = None
        self.wrong = {}
        self.quiet_until = 0.
        self.motor_tested = False
        # Whether the driver has left homing state for certain, and what that
        # hangs on when a command sends 0x55 and doesn't wait
        self.working = False
        self.leaving = self.state_unanswered = False
        # Firmware updates
        self.upgrading = self.updated = False
        # X and Y homes running, which homing.py counts. A reply from the
        # homing driver can end its touch early.
        self.homes = 0
        # Requests
        self.lock = self.reactor.mutex()
        self.waiting = None
        self.unanswered = 0
        self.deadline = 0.
        self.starting = True
        self.ready = False
        self.notes = []
        self.poll_timer = None
        self.cl = self.printer.load_object(config, "cl_interface")
        self.cl.register_closedloop_addr(self.addr, self.name)
        self.cl.register_closedloop_name(self.addr, self.name)
        self.cl.upgrade_helper.register_gcode(self.gcode, self.name)
        self.printer.load_object(config, "heaters").register_monitor(config)
        self.status = None
        self._publish()
        self._register_commands()
        self.printer.register_event_handler("klippy:connect", self._connect)
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.register_event_handler("klippy:shutdown", self._wake)
        # vo-actor: a fault the driver reports, print or not. It stops Klipper
        # as QIDI's module does. While the driver is first set up it doesn't.
        self.printer.register_event_handler("cl:" + self.name,
                                            self._handle_reply)

    # Status
    def _state(self):
        if self.upgrading:
            return "upgrading"
        if self.missed >= MISSED_LIMIT:
            return "not connect"
        if self.version is None and self.code not in FAULTS:
            return "not ready"
        return STATES.get(self.code, "not ready")
    def _publish(self):
        # Klipper skips an object it has already sent, so a change makes a new
        # dict and never changes the one it has.
        hardware = self.hardware
        status = {
            "stepper_name": self.name,
            "stepper_addr": self.addr,
            "stepper_state": self._state(),
            "stepper_version": self.version,
            "stepper_hd_version": (None if hardware is None else "%d.%d"
                                   % (hardware >> 4, hardware & 0x0f)),
            "version_ok": (self.version is not None
                           and self.missed < MISSED_LIMIT),
            "upgrade_status": dict(
                self.cl.upgrade_helper.get_upgrade_status(self.addr)),
            "temperature": self.temperature,
            "stored_faults": self.stored_faults,
        }
        if status != self.status:
            self.status = status
    def _note_update(self):
        """Follow a firmware update, which nothing tells the module about."""
        upgrading = self.cl.is_upgrading(self.addr)
        if not upgrading and not self.upgrading:
            return
        if upgrading and not self.upgrading:
            self.missed = 0
            self._forget()
        self.upgrading = upgrading
        self._publish()
    def _forget(self):
        # The driver may come back with anything, apart from its version,
        # which stays shown until it's asked again.
        self.set_up = self.working = False
        self.code = self.temperature = self.stored_faults = None
        self.ask_version, self.fault_reads = True, FAULT_READS
    def get_status(self, eventtime=None):
        self._note_update()
        return self.status
    def is_set_up(self):
        """Whether the driver has its settings, or said it won't take them."""
        return self.set_up and not self.cl.is_upgrading(self.addr)

    # Requests
    def _send(self, code, data=b""):
        if code == HOMING_STATE:
            # An acknowledgement doesn't say what it's for, so one that's
            # still out counts only if it's for leaving as well.
            self.leaving = data == WORKING and (self.leaving
                                                or not self.state_unanswered)
            self.state_unanswered = True
            self.working = False
        frame = bytes((0xfa, self.addr, code)) + data
        self.cl.send_command(self.addr,
                             frame + bytes((sum(frame) & 0xff,)))
    def _ask(self, code, data=b"", length=5, deadline=None, polling=False):
        """Send a request and wait for its reply. None without one, or when
        nothing may be sent. A length of None takes a reply of any."""
        with self.lock:
            now = self.reactor.monotonic()
            if self._blocked(now) or polling and self.homes:
                return None
            # cl_interface doesn't say when a request goes unanswered, and
            # each one ahead can hold this one up as long.
            ahead = len(self.cl.send_queue) + bool(self.cl.awaiting_response)
            until = now + REPLY_TIME * (ahead + 1) + REPLY_MARGIN
            if deadline is not None:
                if now >= deadline:
                    return None
                until = min(until, deadline)
            completion = self.reactor.completion()
            self.waiting = (code, length, completion)
            try:
                self._send(code, data)
                return completion.wait(until)
            except Exception:
                logging.exception("closed_loop %s: request failed", self.name)
                return None
            finally:
                # Runs as RESTART ends a wait too, so it mustn't send
                self.waiting = None
    def _blocked(self, now):
        return (self.batch or self.printer.is_shutdown()
                or now < self.quiet_until or self.cl.is_any_upgrading())
    def _wake(self, reply=None):
        waiting, self.waiting = self.waiting, None
        if waiting is not None:
            waiting[2].complete(reply)
    def _begin(self):
        self.unanswered = 0
        self.deadline = self.reactor.monotonic() + ATTEMPT_TIME
    def _try(self, code, data=b"", length=5):
        """One request of the attempt _begin() started."""
        reply = self._ask(code, data, length, self.deadline)
        self.unanswered = 0 if reply is not None else self.unanswered + 1
        return reply
    def _get(self, code, data=b"", length=5):
        """The reply to a request, which is sent again while the attempt
        lasts. Raises Unfinished after that."""
        while (self.unanswered < MAX_UNANSWERED
               and self.reactor.monotonic() < self.deadline
               and not self.printer.is_shutdown()):
            reply = self._try(code, data, length)
            if reply is not None:
                return reply
        raise Unfinished()
    def _must(self, code, data):
        if not self._get(code, data)[3]:
            raise Unfinished()

    # Replies
    def _handle_reply(self, data):
        # An error that gets out of here shuts Klipper down
        try:
            self._reply(bytes(data))
        except Exception:
            logging.exception("closed_loop %s: reply failed", self.name)
    def _reply(self, data):
        length = len(data)
        if (length < 4 or data[0] != 0xfb or data[1] != self.addr
            or sum(data[:-1]) & 0xff != data[-1]):
            return
        code = data[2]
        if code not in UNLOGGED:
            logging.info("$0x%x", code)
        if code == READ_STATUS and length == 5:
            self._status_reply(data[3])
        elif code == READ_VERSION and length == 8:
            self._version_reply(data[3:7])
        elif code == READ_TEMPERATURE and length == 6:
            self.temperature = celsius(data[3] << 8 | data[4])
            self._publish()
        elif code == READ_STORED_FAULTS and length == 9:
            self._stored_faults_reply(data[3:8])
        elif code == HOMING_STATE and length == 5:
            self.state_unanswered = False
            self.working = self.leaving and data[3] != 0
        waiting = self.waiting
        if (waiting is not None and waiting[0] == code
            and waiting[1] in (None, length)):
            self._wake(data)
    def _status_reply(self, code):
        helper = self.cl.upgrade_helper
        if (self.cl.is_upgrading(self.addr)
            and helper.get_upgrade_status(self.addr)["status"]
            == "await_motor_status"):
            # The update ends only when the module says the driver is back
            logging.info("closed_loop %s: answers after its firmware update",
                         self.name)
            helper.complete_upgrade(self.addr)
            self._note_update()
            self._forget()
            self.version = self.hardware = self.has_settings_reply = None
            self.updated = True
            self._publish()
            self.reactor.update_timer(
                self.poll_timer, self.reactor.monotonic() + AFTER_UPDATE)
            return
        self.code = code
        self._publish()
        if (code in FAULTS and not self.starting
            and not self.printer.is_shutdown()):
            _, fault, action = FAULTS[code]
            fault = fault % (self.motor,)
            self.gcode.respond_raw("!! %s %s" % (fault, action))
            self.printer.invoke_shutdown("%s\n%s" % (fault, action))
    def _version_reply(self, data):
        # As QIDI's module reads it. The third byte isn't part of the version.
        hardware = data[0] or 0x10
        version = "03.01.%02d.%02d" % (data[1], data[3])
        if (version, hardware) != (self.version, self.hardware):
            self._say("Stepper %s software version: %s, hardware version:"
                      " %d.%d" % (self.name, version, hardware >> 4,
                                  hardware & 0x0f))
        self.version, self.hardware = version, hardware
        self.ask_version = self.updated = False
        self._publish()
        for name, value in (("version", version), ("hd_version", hardware),
                            ("version_ok", True)):
            self.cl.register_device_property(self.addr, name, value)
    def _stored_faults_reply(self, codes):
        names = [FAULTS[code][0] if code in FAULTS else "unknown_%d" % code
                 for code in codes if code != 0xff]
        self.stored_faults = list(dict.fromkeys(names))
        self.fault_reads = 0
        logging.info("closed_loop %s: stored faults: %s", self.name,
                     ", ".join(self.stored_faults) or "none")
        self._publish()
    def _say(self, message):
        """A line for klippy.log and the console, which nobody listens to
        until Klipper is ready."""
        logging.info(message)
        if self.ready:
            self.gcode.respond_raw(message)
        else:
            self.notes.append(message)

    # Setup. Klipper's start and commands never overlap, so it needs no lock.
    def _open(self):
        """Raises Unfinished unless the driver answers."""
        if self._try(READ_STATUS) is None:
            # Ends the silence that an update cut short can leave it in
            self._try(SILENCE, b"\x03")
            self._get(READ_STATUS)
    def _leave_homing(self):
        """It also brings back the run current from before the last home."""
        self.working = False
        while not self.working:
            self._must(HOMING_STATE, WORKING)
    def _homing_mode(self, data):
        self._must(HOMING_MODE_1_3 if self.hardware == HARDWARE_1_3
                   else HOMING_MODE, data)
    def _settings(self):
        """(name, function code, data) for each setting the driver takes."""
        table = (SETTINGS_1_3 if self.hardware == HARDWARE_1_3 else SETTINGS)
        return [(name, code, self.wanted[name]) for name, code in table
                if self.wanted[name] is not None]
    def _run_current(self):
        """QIDI's frame for the run current the driver should be on."""
        return [(code, data) for name, code, data in self._settings()
                if name == "run_current"]
    def _read_settings(self):
        """The driver's 38-byte settings reply. None if it doesn't have it, or
        has never given it and leaves the request unanswered."""
        if self.has_settings_reply is False:
            return None
        if self.has_settings_reply:
            return self._get(READ_SETTINGS, length=SETTINGS_LENGTH)
        reply = (self._try(READ_SETTINGS, length=None)
                 or self._try(READ_SETTINGS, length=None))
        if reply is None:
            # Unfinished here if the driver has gone
            self._get(READ_STATUS)
            return None
        self.has_settings_reply = len(reply) == SETTINGS_LENGTH
        return reply if self.has_settings_reply else None
    def _differences(self, held, refused=()):
        wrong = {}
        for name, code, wanted in self._settings():
            if held is not None and name in HELD_AT:
                value = held[HELD_AT[name]]
                if value != wanted[:len(value)]:
                    wrong[name] = (wanted, value)
            elif name in refused:
                wrong[name] = (wanted, None)
        return wrong
    def _stores_run_current(self):
        """Whether setup's first try may store the run current. One from
        SET_OPERATING_CURRENT lasts only until Klipper restarts."""
        return (self.version in STORING_FIRMWARE
                and self.hardware != HARDWARE_1_3
                and self.wanted["run_current"] == self.config_run_current)
    def _write_setting(self, name, code, data, store):
        """Whether the driver took a setting. Homing state was left first."""
        if store and name == "run_current":
            # A driver that doesn't take it this way gets QIDI's frame
            reply = self._try(code, data[:-1])
            if reply is not None and reply[3]:
                return True
        return self._get(code, data)[3] != 0
    def _set_up(self):
        self.set_up = False
        self._begin()
        self._open()
        if self.code in FAULTS:
            return
        self._get(READ_VERSION, length=8)
        self._leave_homing()
        self._homing_mode(WORKING)
        store = self._stores_run_current()
        for _ in range(SETTING_TRIES):
            refused = [name for name, code, data in self._settings()
                       if not self._write_setting(name, code, data, store)]
            store = False
            wrong = self._differences(self._read_settings(), refused)
            if not wrong:
                break
        self.set_up = True
        logging.info("closed_loop %s: set up", self.name)
        self._report(wrong)
    def _report(self, wrong):
        # Once for each difference, or every home would repeat it
        if wrong and wrong != self.wrong:
            if wrong is UNCONFIRMED:
                text = "It answered too few requests to tell."
            else:
                text = " ".join(self._describe(name, *values)
                                for name, values in wrong.items())
            self._say("!! The %s motor's driver didn't take all its settings."
                      " %s The printer can still home." % (self.motor, text))
        self.wrong = wrong
    def _describe(self, name, wanted, held):
        def value(data):
            if name == "trigger":
                return "%d and %d" % (int.from_bytes(data[:2], "big"), data[2])
            return "%d%s" % (int.from_bytes(data[:2], "big"),
                             " mA" if name.endswith("current") else "")
        return "It was sent %s %s and %s." % (
            LABELS[name], value(wanted),
            "refused" if held is None else "holds " + value(held))
    def _reboot(self):
        """Within an attempt. A driver can miss the request, and one whose
        acknowledgement was lost is gone when it's asked."""
        for _ in range(REBOOT_TRIES):
            reply = self._try(REBOOT)
            if reply is None and self._try(READ_STATUS) is None:
                break
            if reply is not None and reply[3]:
                break
        self.set_up = self.working = False
        # It answers with its old state for up to 100 ms and is then gone for
        # up to about 3 s.
        self.quiet_until = self.reactor.monotonic() + REBOOT_TIME
    def _wait_reboot(self):
        if (self.reactor.monotonic() < self.quiet_until
            and not self.printer.is_shutdown()):
            self.reactor.pause(self.quiet_until)

    # Klipper's start
    def _connect(self):
        if self.batch:
            return
        # An error that gets out stops Klipper starting. RESTART ends this
        # with GreenletExit, which isn't an Exception and has to get out.
        try:
            # Turning the motor off hides an overcurrent
            enable = self.printer.lookup_object("stepper_enable")
            enable.lookup_enable("stepper_" + self.name
                                 ).register_state_callback(self._motor_enable)
            self._set_up()
            if self.code in FAULTS:
                self._say("!! The %s motor's driver reported a fault (%s) as"
                          " Klipper started, so it was restarted."
                          % (self.motor, STATES[self.code].replace("_", " ")))
                self._reboot()
        except Unfinished:
            logging.warning("closed_loop %s: not set up, it left requests"
                            " unanswered", self.name)
        except Exception:
            logging.exception("closed_loop %s: setup failed", self.name)
        self.starting = False
    def _ready(self):
        self.ready = True
        for message in self.notes:
            self.gcode.respond_raw(message)
        self.notes = []
        if self.batch:
            return
        # vo-actor: nothing, since it only asks. It skips its turn during an X
        # or Y home and a driver firmware update, and ends at a shutdown.
        self.poll_timer = self.reactor.register_timer(
            self._poll, self.reactor.monotonic() + FIRST_POLL)

    # The poll
    def _poll(self, eventtime):
        try:
            self._ask_regular()
        except Exception:
            logging.exception("closed_loop %s: poll failed", self.name)
        if self.printer.is_shutdown():
            return self.reactor.NEVER
        return eventtime + (1. if self.updated else self.query_cycle)
    def _skips_poll(self):
        return self.homes or self._blocked(self.reactor.monotonic())
    def _ask_regular(self):
        self._note_update()
        if self._skips_poll():
            return
        if self._ask(READ_STATUS, polling=True) is None:
            if not self._skips_poll():
                self._note_missed()
            return
        if self.missed:
            logging.info("closed_loop %s: answers again after %d unanswered"
                         " status requests", self.name, self.missed)
            self.missed = 0
            self._publish()
        if self.ask_version:
            self._ask(READ_VERSION, length=8, polling=True)
        if (self._ask(READ_TEMPERATURE, length=6, polling=True) is None
            and not self._skips_poll()):
            self.temperature = None
            self._publish()
        if self.fault_reads and not self._skips_poll():
            self.fault_reads -= 1
            self._ask(READ_STORED_FAULTS, length=9, polling=True)
    def _note_missed(self):
        self.missed += 1
        self.temperature = None
        if self.missed <= MISSED_LIMIT:
            logging.info("closed_loop %s: no answer to %d status requests in a"
                         " row", self.name, self.missed)
        if self.missed == MISSED_LIMIT:
            self.updated = False
            self._forget()
        self._publish()

    # X and Y homes, called by homing.py
    def check_before_home(self):
        """Give the driver what it should hold if it holds anything else.
        Raises the printer's command error, before X or Y moves, when it can't
        home."""
        if self.batch:
            return
        for _, driver in self.printer.lookup_objects("closed_loop"):
            if self.cl.is_upgrading(driver.addr):
                raise self.printer.command_error(
                    HOME_UPDATING % (driver.motor,))
        self.printer.lookup_object("toolhead").wait_moves()
        self._wait_reboot()
        self._check_settings()
        if not self.motor_tested and self.version == HOLDS_OFF_FIRMWARE:
            self._test_motor()
    def read_faults(self):
        """After a touch that failed, before the motors move on or are turned
        off, which clears most faults. A fault stops Klipper."""
        self._begin()
        try:
            self._get(READ_STATUS)
        except Unfinished:
            pass
    def _home_error(self, message):
        if self.printer.is_shutdown():
            message = "The %s motor can't home because Klipper has stopped."
        return self.printer.command_error(message % (self.motor,))
    def _require_answer(self):
        self._begin()
        try:
            self._open()
        except Unfinished:
            raise self._home_error(HOME_SILENT)
    def _check_settings(self):
        self._require_answer()
        try:
            if self.set_up and self._holds_settings():
                return
        except Unfinished:
            pass
        try:
            self._set_up()
        except Unfinished:
            self._require_answer()
            self._report(UNCONFIRMED)
    def _holds_settings(self):
        """Whether the driver is as setup left it. Its settings reply doesn't
        have the homing thresholds, so those are sent again."""
        on_run_current = False
        held = self._read_settings()
        if held is not None:
            wrong = self._differences(held)
            if wrong != {name: values for name, values in self.wrong.items()
                         if values[1] is not None}:
                return False
            on_run_current = (self.wanted["run_current"] is not None
                              and "run_current" not in wrong)
        for name, code, data in self._settings():
            if code != HOMING_TRIGGER:
                continue
            if not on_run_current:
                # A changed one would save the homing current
                self._leave_homing()
            taken = self._get(code, data)[3]
            if not on_run_current:
                for frame in self._run_current():
                    self._get(*frame)
            if not taken:
                return self.wrong.get(name) == (data, None)
        return True
    def _motor_enable(self, print_time, is_enable):
        if not is_enable:
            self.motor_tested = False
    def _test_motor(self):
        started = self._starts_detector()
        if started is False:
            logging.warning("closed_loop %s: keeps its motor off, rebooting"
                            " it", self.name)
            self._begin()
            self._reboot()
            self._wait_reboot()
            self._check_settings()
            started = self._starts_detector()
            if started is False:
                raise self._home_error(HOME_HELD_OFF)
        self.motor_tested = bool(started)
    def _starts_detector(self):
        """Whether the driver starts its end-of-axis detector, None if it
        didn't say."""
        started = None
        self._begin()
        try:
            self._homing_mode(WORKING)
            starts = self._get(READ_DETECTOR, length=12)[4]
            self._homing_mode(b"\x01")
            until = self.reactor.monotonic() + DETECTOR_TIME
            while not started and self.reactor.monotonic() < until:
                self.reactor.pause(self.reactor.monotonic() + DETECTOR_PAUSE)
                started = (self._get(READ_DETECTOR, length=12)[4]
                           == (starts + 1) & 0xff)
        except Unfinished:
            started = None
            logging.warning("closed_loop %s: detector not tested, it left"
                            " requests unanswered", self.name)
        self._begin()
        try:
            self._homing_mode(WORKING)
        except Unfinished:
            raise self._home_error(HOME_SILENT)
        return started

    # Commands
    def _register_commands(self):
        def register(command, handler, desc):
            self.gcode.register_mux_command(command, "STEPPER", self.name,
                                            handler, desc=desc)
        for command, spec in COMMANDS.items():
            register(command, functools.partial(self._cmd_frame, spec),
                     spec[-1])
        register("SET_MINIMUM_PULSE_DUTY", self.cmd_SET_MINIMUM_PULSE_DUTY,
                 "Step pulse filter, 0, 4, 20 or 40")
        register("SET_RESET_MOTOR", self.cmd_SET_RESET_MOTOR,
                 "Reboot the driver")
        register("SET_QUERY_CYCLE", self.cmd_SET_QUERY_CYCLE,
                 "Seconds between status requests")
    def _may_send(self, gcmd):
        if self.cl.is_any_upgrading():
            gcmd.respond_info("%s wasn't sent, since a motor driver is getting"
                              " new firmware." % (gcmd.get_command(),))
            return False
        self._wait_reboot()
        return True
    def _command_frame(self, gcmd, code, data, setting=None):
        if not self._may_send(gcmd):
            return False
        restore = False
        if code in SETTERS and not self.working and not self.batch:
            restore = setting != "run_current"
            self._begin()
            try:
                self._leave_homing()
            except Unfinished:
                gcmd.respond_info(
                    "%s wasn't sent, since the %s motor's driver isn't"
                    " answering." % (gcmd.get_command(), self.motor))
                return False
        if setting is not None:
            self.wanted[setting] = data
        elif code == HOMING_STATE and data == WORKING:
            # A driver already on its homing current remembers no other as it
            # enters homing state, and goes back to an older one.
            restore = (self.wanted["home_current"] is not None
                       and self.wanted["run_current"]
                       == self.wanted["home_current"] + b"\x00")
        self._send(code, data)
        if restore:
            for frame in self._run_current():
                self._send(*frame)
        return True
    def _cmd_frame(self, spec, gcmd):
        code, code_1_3, params, tail, setting, _ = spec
        data = b"".join(gcmd.get_int(name, minval=0, maxval=highest)
                        .to_bytes(size, "big")
                        for name, size, highest in params) + tail
        if self.hardware == HARDWARE_1_3 and code_1_3 is not None:
            code = code_1_3
        self._command_frame(gcmd, code, data, setting)
    def cmd_SET_MINIMUM_PULSE_DUTY(self, gcmd):
        value = gcmd.get_int("VALUE")
        if value not in PULSE_DUTIES:
            raise gcmd.error("SET_MINIMUM_PULSE_DUTY takes a VALUE of 0, 4, 20"
                             " or 40")
        if self._command_frame(gcmd, PULSE_DUTY,
                               bytes([PULSE_DUTIES[value]])):
            gcmd.respond_info("SET_MINIMUM_PULSE_DUTY %s to %d"
                              % (self.name, value))
    def cmd_SET_RESET_MOTOR(self, gcmd):
        if self._may_send(gcmd):
            self._begin()
            self._reboot()
    def cmd_SET_QUERY_CYCLE(self, gcmd):
        value = gcmd.get_float("VALUE")
        if value < MIN_QUERY_CYCLE:
            gcmd.respond_info("Query cycle min value is %.1f seconds"
                              % (MIN_QUERY_CYCLE,))
        self.query_cycle = max(MIN_QUERY_CYCLE, value)
        logging.info("SET_QUERY_CYCLE %s to %.1f seconds", self.name,
                     self.query_cycle)


def load_config_prefix(config):
    return ClosedLoop(config)
