# Valve Oil: writes a Max 4 X or Y motor driver's firmware, in place of
# QIDI's compiled upgrade_motor.so
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# vo_klippy.so (rust/crates/vo-klippy/src/motor_update.rs) decides what goes
# out and when. This module reads the file, turns the motors off, keeps every
# other request off the bus, and sends. cl_interface.py owns it, and
# closed_loop.py has the command and sets the driver up again afterwards.
#
# A transfer cut short may leave a driver without firmware, so a restart of
# Klipper waits for it to end. A shutdown stops the mainboard, and with it the
# transfer.
import logging, os, stat

WAIT, SEND, BAUD, PASS, OVER = range(5)
PREPARING, SENDING, STARTING, DONE, NO_LOADER, STOPPED, NOT_BACK = range(7)
# upgrade_status's words are QIDI's, which the installer waits for
WORDS = {PREPARING: "idle", SENDING: "in_progress",
         STARTING: "await_motor_status", DONE: "success"}
IDLE = {"is_upgrading": False, "percentage": 0., "status": "idle"}
HEARD = "clu c=%u"
QUIET_TIME = 10.       # For what the bus has before it, s
MAX_NAME = 100

class MotorUpdate:
    def __init__(self, cl):
        self.cl = cl
        self.printer = cl.printer
        self.reactor = cl.reactor
        # The driver that is being written, or None
        self.addr = None
        self.statuses = {}
        self.set_baud = self.set_pass = None
        self.timer = self.reactor.register_timer(self._pump)
        self.printer.register_event_handler("gcode:request_restart",
                                            self._hold_restart)
    def build_config(self, mcu):
        self.set_baud = mcu.try_lookup_command(
            "cl_set_baudrate oid=%c baud=%u")
        # A mainboard that says it another way can't stop Klipper starting
        if mcu.check_valid_response(HEARD):
            self.set_pass = mcu.try_lookup_command(
                "cl_set_upgrade oid=%c enable=%c")
            mcu.register_serial_response(self._heard, HEARD)
    def status(self, addr):
        """closed_loop's upgrade_status, a new dict for each change."""
        return self.statuses.get(addr, IDLE)
    def prepare(self, addr, path):
        """Read the file for run(). Why the driver can't be written, or
        None."""
        ffi, lib = self.cl.ffi, self.cl.lib
        if not self.set_baud or not self.set_pass:
            return "The mainboard's firmware can't pass it on."
        if self.addr is not None:
            return "A driver's firmware is being written already."
        printing = self.printer.lookup_object("print_stats", None)
        if printing is not None and printing.get_status(
                self.reactor.monotonic())["state"] in ("printing", "paused"):
            return "A print is running."
        try:
            # A device or a pipe would never end
            if not stat.S_ISREG(os.stat(path).st_mode):
                raise OSError("not a file")
            with open(path, "rb") as f:
                self.image = f.read(1 << 20)
        except (OSError, ValueError) as e:
            return "%s can't be read: %s" % (path, e)
        self.step = ffi.new("struct vo_mup_step *")
        # uint64_t for 8-byte alignment
        self.state = ffi.new("uint64_t[]", (lib.vo_mup_bytes() + 7) // 8)
        name = os.path.basename(path).encode()[:MAX_NAME]
        if lib.vo_mup_init(self.state, ffi.sizeof(self.state), addr, name,
                           len(name), len(self.image)):
            return "%s isn't a motor driver's firmware." % (path,)
        return None
    def run(self, addr, ended):
        """Start to write the driver prepare() was for, and return once the
        transfer runs or has failed. Calls ended(message) when it's over and
        the bus is free."""
        self.addr = self.written = addr
        self.ended = ended
        self._set(PREPARING, 0.)
        # From here the bus takes no other request. What it has goes out.
        until = self.reactor.monotonic() + QUIET_TIME
        while not self.cl.is_quiet() and self.reactor.monotonic() < until:
            self.reactor.pause(self.reactor.monotonic() + .05)
        if self.printer.is_shutdown():
            return
        self.reactor.update_timer(self.timer, self.reactor.NOW)
        while self.addr is not None and self.step.status == PREPARING:
            self.reactor.pause(self.reactor.monotonic() + .05)
    def _set(self, status, percent):
        now = {"is_upgrading": self.addr is not None,
               "percentage": float(int(percent)),
               "status": WORDS.get(status, "timeout")}
        if now != self.statuses.get(self.written):
            self.statuses[self.written] = now
    def _pump(self, eventtime):
        if self.addr is None:
            return self.reactor.NEVER
        step, oid = self.step, self.cl.oid
        while 1:
            now = self.reactor.monotonic()
            self.cl.lib.vo_mup_next(self.state, now, self.image,
                                    len(self.image), step)
            if step.kind == OVER:
                self._end(step.status)
                return self.reactor.NEVER
            # How it ended counts once the bus is free
            if step.status <= STARTING:
                self._set(step.status, step.percent)
            if step.kind == WAIT:
                return now + step.wait
            if step.kind == SEND:
                self.cl.send_cmd.send([oid, list(step.data[0:step.len])])
            elif step.kind == BAUD:
                logging.info("motor_update: the bus runs at %d baud",
                             step.value)
                self.set_baud.send([oid, step.value])
            elif step.kind == PASS:
                logging.info("motor_update: the mainboard %s", "passes on "
                             "bytes" if step.value else "reads replies again")
                self.set_pass.send([oid, step.value])
    def _end(self, status):
        self.addr, ended, self.ended = None, self.ended, None
        self._set(status, self.step.percent)
        self.image = b""
        ended(self.cl.ffi.string(self.cl.lib.vo_mup_message(status)).decode())
    def _heard(self, params):
        # On the serial thread
        byte = params["c"]
        self.reactor.register_async_callback(lambda e: self._hear(byte))
    def _hear(self, byte):
        if self.addr is None:
            return
        self.cl.lib.vo_mup_hear(self.state, self.reactor.monotonic(), byte,
                                self.image, len(self.image))
        self.reactor.update_timer(self.timer, self.reactor.NOW)
    def reply(self, data):
        """A frame from the bus while a driver is written."""
        self.cl.lib.vo_mup_reply(self.state, self.reactor.monotonic(), data,
                                 len(data))
        self.reactor.update_timer(self.timer, self.reactor.NOW)
    def stop(self):
        """Klipper has shut down, and the mainboard passes nothing on."""
        if self.addr is None:
            return
        logging.error("motor_update: Klipper shut down while driver %d was"
                      " written", self.addr)
        self.addr = None
        self._set(STOPPED, self.step.percent)
    def _hold_restart(self, print_time):
        while self.addr is not None and not self.printer.is_shutdown():
            self.reactor.pause(self.reactor.monotonic() + .1)
