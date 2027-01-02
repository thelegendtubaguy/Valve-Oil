# Valve Oil: the Max 4's bus to its X and Y motor drivers, in place of
# QIDI's compiled cl_interface.so
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# vo_klippy.so (rust/crates/vo-klippy/src/motor_bus.rs) decides what goes out
# and when, how long a driver has to answer, and what each frame from the bus
# is. This module has what only Klipper's Python can do. It reads the config,
# sends the mainboard's commands, keeps the timer, and raises each reply as
# the event "cl:x" or "cl:y".
#
# A lost or damaged reply is a request nobody answered. It never stops
# Klipper. Without the library nothing is sent, so closed_loop.py finds both
# drivers silent and refuses to home.
import logging
import mcu, motor_update, vo_klippy

SEND = "cl_send oid=%c write=%*s"
RECEIVE = "cl_idx_rx rx_data=%*s"
# What came (motor_bus.rs)
REPLY, DAMAGED = 1, 3
# Every driver at once, and what makes it take the motor's place for where it
# should be. Its motor has no current for a moment.
ALL, RESET_POSITION_ERROR = 0, 0x57

class ClosedLoopInterface:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.mcu = mcu.get_printer_mcu(self.printer, config.get("mcu", "mcu"))
        # The mainboard's own, which nothing uses
        self.addr = config.getint("addr", 0)
        # Each driver's address, which the modules that ask them read
        self.name2addr = {}
        self.device_properties = {}
        self.events = {}
        self.completions = {}
        self.send_cmd = None
        loaded = vo_klippy.get_lib()
        if loaded is None:
            self.lib = None
            logging.error("cl_interface: vo_klippy.so can't be loaded, so the"
                          " X and Y motor drivers can't be asked anything")
        else:
            self.ffi, self.lib = ffi, lib = loaded
            size = lib.vo_mbus_bytes()
            # uint64_t for 8-byte alignment
            self.state = ffi.new("uint64_t[]", (size + 7) // 8)
            lib.vo_mbus_init(self.state, size)
            self.step = ffi.new("struct vo_mbus_step *")
            self.heard = ffi.new("struct vo_mbus_heard *")
            self.frame_out = ffi.new("uint8_t[]", 48)
        self.quiet = True
        self.update = motor_update.MotorUpdate(self)
        self.status = {"upgrading_addrs": []}
        self.oid = self.mcu.create_oid()
        self.mcu.register_config_callback(self._build_config)
        self.timer = self.reactor.register_timer(self._pump)
        self.printer.register_event_handler("klippy:shutdown", self._stop)
        self.printer.lookup_object("gcode").register_command(
            "RESET_MOTOR_POSITION_ERROR", self.cmd_RESET_MOTOR_POSITION_ERROR,
            desc="Set both motors' position error to 0")
    def _build_config(self):
        self.mcu.add_config_cmd("config_clmotor oid=%d addr=%d"
                                % (self.oid, self.addr))
        self.send_cmd = self.mcu.lookup_command(SEND)
        self.mcu.register_serial_response(self._receive, RECEIVE)
        self.update.build_config(self.mcu)
    def _message(self, code):
        return self.ffi.string(self.lib.vo_mbus_message(code)).decode()
    def register_driver(self, config, addr, name):
        """A driver, whose replies become the event "cl:<name>"."""
        if self.lib is not None:
            code = self.lib.vo_mbus_register(self.state, addr)
            if code:
                raise config.error("[%s] addr %d can't be used: %s" % (
                    config.get_name(), addr, self._message(code)))
        self.name2addr[name] = addr
        self.events[addr] = "cl:" + name
        self.device_properties[addr] = {}
    def register_device_property(self, addr, name, value):
        self.device_properties[addr][name] = value
    def get_device_property(self, addr, name):
        return self.device_properties[addr].get(name)
    def frame(self, addr, function, data=b""):
        """A whole request."""
        size = self.lib.vo_mbus_frame(addr, function, data, len(data),
                                      self.frame_out)
        if size < 0:
            raise ValueError(self._message(size))
        return bytes(self.ffi.buffer(self.frame_out, size))
    def send_command(self, addr, msg, expects_response=True):
        """Send a request in its turn. Its reply is the driver's event."""
        return self._add(bytes(msg), expects_response)
    def request(self, msg):
        """Send a request in its turn. A completion that gets its reply, or
        None once nothing can answer it any more."""
        completion = self.reactor.completion()
        number = self._add(bytes(msg), True)
        if number > 0:
            self.completions[number] = completion
        else:
            completion.complete(None)
        return completion
    def _add(self, msg, expects_response):
        if self.lib is None or self.send_cmd is None or self.is_updating():
            return 0
        number = self.lib.vo_mbus_add(self.state, msg, len(msg),
                                      expects_response)
        if number < 0:
            logging.warning("cl_interface: %s wasn't sent, because %s",
                            msg.hex(" "), self._message(number))
            return 0
        self.reactor.update_timer(self.timer, self._pump(None))
        return number
    def is_updating(self):
        """Whether a driver's firmware is being written, which has the bus to
        itself."""
        return self.update.addr is not None
    def is_quiet(self):
        """Whether nothing waits to go out or for a reply."""
        return self.quiet
    def _pump(self, eventtime):
        step = self.step
        while 1:
            now = self.reactor.monotonic()
            self.lib.vo_mbus_next(self.state, now, step)
            if step.unanswered:
                self._end(step.unanswered, None)
            if not step.len:
                break
            self.send_cmd.send([self.oid, list(step.data[0:step.len])])
        self.quiet = step.wait < 0.
        return self.reactor.NEVER if self.quiet else now + step.wait
    def _end(self, number, reply):
        completion = self.completions.pop(number, None)
        if completion is not None:
            completion.complete(reply)
    def _receive(self, params):
        # On the serial thread
        data = bytes(params["rx_data"])
        self.reactor.register_async_callback(
            lambda eventtime: self._hear(data))
    def _hear(self, data):
        if self.is_updating() and self.quiet:
            self.update.reply(data)
            return
        heard = self.heard
        self.lib.vo_mbus_hear(self.state, self.reactor.monotonic(), data,
                              len(data), heard)
        ends, kind, addr = heard.ends, heard.kind, heard.address
        if kind == DAMAGED:
            logging.info("cl_interface: a damaged reply: %s", data.hex(" "))
        if ends:
            self._end(ends, data)
        try:
            if kind == REPLY:
                self.printer.send_event(self.events[addr], data)
        except Exception:
            # A listener's error would stop Klipper from here
            logging.exception("cl_interface: taking a reply failed")
        self.reactor.update_timer(self.timer, self._pump(None))
    def _stop(self):
        if self.lib is None:
            return
        self.update.stop()
        self.lib.vo_mbus_stop(self.state)
        completions, self.completions = self.completions, {}
        for completion in completions.values():
            completion.complete(None)
    def cmd_RESET_MOTOR_POSITION_ERROR(self, gcmd):
        # A motor without current would lose its place in a move, so none runs
        # until the drivers have it. They don't answer what goes to all.
        self.printer.lookup_object("toolhead").wait_moves()
        if self.lib is not None:
            self.request(self.frame(ALL, RESET_POSITION_ERROR,
                                    b"\x01")).wait()
    def get_status(self, eventtime=None):
        addrs = [self.update.addr] if self.is_updating() else []
        if addrs != self.status["upgrading_addrs"]:
            self.status = {"upgrading_addrs": addrs}
        return self.status

def load_config(config):
    return ClosedLoopInterface(config)
