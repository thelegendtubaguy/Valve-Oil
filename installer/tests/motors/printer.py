"""Klippy itself, in virtual time, on a printer's stock motion configuration.

`Tree` is a printer's Klipper as the installer lays it out. `Printer` starts Klippy from it, with every part of Klipper
real but three. Its reactor sleeps on the virtual clock (board.World), its serial port is a board.Link, and the trigger
dispatch, which the C helper runs on its serial thread, makes the same decisions on the virtual clock.

One process holds one tree, since Python imports a compiled module once. run.py is that process.
"""
from __future__ import annotations

import configparser
import contextlib
import gc
import logging
import os
import re
import shutil
import socket
import sys
import tempfile
import threading
from pathlib import Path

from installer.tests.gcode_flow import qidi_modules

from . import board, closed_loop_bus, cuc_motors

REPO_ROOT = board.REPO_ROOT
KLIPPER = REPO_ROOT / "klipper"
CHELPER = REPO_ROOT / "installer/system/klipper_tree/c_helper.so"
LIBRARY_ENV = "VO_KLIPPY_LIB"
STOCK = {"max4": "01.01.07.02", "smart5": "01.01.02.01"}
BOARDS = {"max4": closed_loop_bus.Max4Board, "smart5": cuc_motors.Smart5Board}
# The parts of the stock printer.cfg that X, Y and Z move and home with. Z homes with a pin here, since its load cell has
# its own tests.
SECTIONS = {"max4": ("printer", "cl_interface", "closed_loop x", "closed_loop y", "stepper_x", "stepper_y", "stepper_z"),
            "smart5": ("printer", "cuc x", "cuc y", "cuc z", "stepper_x", "stepper_y", "stepper_z")}
# QIDI's modules, which a `qidi` tree has in place of Valve Oil's
QIDIS = {"max4": ("cl_interface", "upgrade_motor"), "smart5": ("cuc",)}
# What cuc.so imports and has no use for
IMPORTED = {"max4": (), "smart5": ("air", "cs1237", "hx711")}
MACROS = {"smart5": "klipper-macros-qd/kinematics.cfg"}
MACRO = re.compile(r"^\[gcode_macro _(?:BEFORE|AFTER)_HOME_[XY]\]\n(?:.*\n)*?(?=^\[|\Z)", re.M)
START = (150., 150., 20.)   # Where the toolhead stands when the printer is switched on, mm


class Failed(Exception):
    pass


class Tree:
    """A printer's klippy folder, with QIDI's compiled motor modules in it or Valve Oil's own."""

    def __init__(self, printer, qidi):
        self.printer = printer
        self.root = Path(tempfile.mkdtemp(prefix=f"vo-motors-{printer}-"))
        klippy = self.root / "klippy"
        for source in (KLIPPER / "klippy", KLIPPER / "printers" / printer / "klippy"):
            if source.is_dir():  # The Max 4 has no files of its own
                shutil.copytree(source, klippy, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", "*.so"))
        shutil.copyfile(CHELPER, klippy / "chelper/c_helper.so")
        for name in ("exact_home", "homing_guard", "mainboard_ram", "printer_state"):
            shutil.copyfile(REPO_ROOT / f"installer/klipper/extras/{name}.py", klippy / f"extras/vo_{name}.py")
        for name in (*QIDIS[printer], *IMPORTED[printer]) if qidi else ():
            folder = qidi_modules.folder() / qidi_modules.FIRMWARE[printer] / "extras"
            shutil.copyfile(next(folder.glob(f"{name}.*so")), klippy / f"extras/{name}.so")
            (klippy / f"extras/{name}.py").unlink(missing_ok=True)
        if qidi and printer == "max4":
            shutil.copyfile(Path(__file__).with_name("closed_loop_on_qidis_bus.py"), klippy / "extras/closed_loop.py")
        sys.path.insert(0, str(klippy))

    def remove(self):
        shutil.rmtree(self.root)


def configuration(printer, changes=()) -> str:
    """The printer's stock printer.cfg, cut to SECTIONS. `changes` are (section, option, value), None to remove it, and
    an option of None takes the whole section out."""
    folder = REPO_ROOT / f"installer/stock/qidi-{printer}-defaults/firmwares/{STOCK[printer]}/config"
    stock = configparser.RawConfigParser(strict=False, inline_comment_prefixes=(";", "#"))
    stock.read_string((folder / "printer.cfg").read_text(encoding="utf-8"))
    parsed = configparser.RawConfigParser()
    for section in SECTIONS[printer]:
        parsed.add_section(section)
        for option, value in stock.items(section):
            if not option.endswith("_reverse"):
                parsed.set(section, option, value)
    parsed.add_section("mcu")
    parsed.set("mcu", "serial", "/dev/mainboard")
    parsed.set("mcu", "restart_method", "command")
    parsed.set("stepper_z", "endstop_pin", "Z_PIN")
    parsed.set("stepper_z", "position_endstop", "0")
    parsed.add_section("force_move")
    parsed.set("force_move", "enable_force_move", "True")
    parsed.add_section("respond")
    if printer == "max4":
        parsed.add_section("vo_homing_guard")
    for section, option, value in changes:
        if option is None:
            parsed.remove_section(section)
            continue
        if section not in parsed:
            parsed.add_section(section)
        if value is None:
            parsed.remove_option(section, option)
        else:
            parsed.set(section, option, value)
    lines = []
    for section in parsed.sections():
        lines.append(f"[{section}]")
        lines += [f"{option}: " + value.strip().replace("\n", "\n  ") for option, value in parsed.items(section)]
    text = "\n".join(lines) + "\n"
    if printer in MACROS:
        text += "".join(MACRO.findall((folder / MACROS[printer]).read_text(encoding="utf-8")))
    return text


def _virtual_reactor(world):
    import reactor

    # Klipper frees unused objects once it has made so many, which every change to its code moves, and what it sends around
    # that by 0.1 ms. It never frees any here.
    gc.get_count = lambda: (0, 0, 0)

    class VirtualReactor(reactor.PollReactor):
        """Klipper's reactor, whose clock is the world's and which runs the board while it sleeps."""

        def __init__(self):
            super().__init__()
            self.monotonic = lambda: world.now

        def _check_fd_activity(self, timeout):
            found = super()._check_fd_activity(0.)
            if found:
                return found
            # A real one always wakes a little late, and Klipper waits for what a float can't add to the clock
            world.advance(world.now + timeout + 1e-6)
            return super()._check_fd_activity(0.)

        def _sys_pause(self, waketime):
            while world.now < waketime:
                world.advance(waketime)
            return world.now
    return VirtualReactor()


def _virtual_serial(link):
    import serialhdl

    class VirtualSerial(serialhdl.SerialReader):
        """Klipper's serial port, with the C serialqueue and its threads replaced by a board.Link. A C serialqueue that
        writes to /dev/null takes the step commands, which the mainboard model reads from the step history."""

        def __init__(self, reactor, mcu_name=""):
            super().__init__(reactor, mcu_name)
            self.link = link

        def connect_uart(self, serialport, baud, rts=True):
            self._start_session(None)

        connect_pipe = connect_uart

        def _start_session(self, serial_dev, serial_fd_type=b"u", client_id=0):
            self.null = open(os.devnull, "wb")
            self.serialqueue = self.ffi_main.gc(
                self.ffi_lib.serialqueue_alloc(self.null.fileno(), b"f", 0, self.sq_name),
                self.ffi_lib.serialqueue_free)
            self.link.connect(self)
            completion = self.reactor.register_callback(self._get_identify_data)
            identify = completion.wait(self.reactor.monotonic() + 5.)
            if identify is None:
                self.disconnect()
                raise serialhdl.error("mcu '%s': Unable to connect" % (self.mcu_name,))
            self.msgparser = serialhdl.msgproto.MessageParser(warn_prefix=self.warn_prefix)
            self.msgparser.process_identify(identify)
            self.register_response(self.handle_unknown, "#unknown")
            return True

        def disconnect(self):
            if self.serialqueue is not None:
                self.ffi_lib.serialqueue_exit(self.serialqueue)
                self.serialqueue = None
                self.null.close()
                self.link.disconnect()
            self.abort_wait_acks()
            self.pending_notifications.clear()
            self.can_wait_acks = True

        def set_clock_est(self, freq, conv_time, conv_clock):
            self.link.set_clock(freq, conv_time, conv_clock)
            # The C serialqueue's thread has the computer's clock, which counts from its start. One that started less than
            # 1000 s ago is behind the virtual clock, and the thread then fills the memory. This puts it ahead. Not through
            # super(), which after a restart is this class again.
            self.ffi_lib.serialqueue_set_clock_est(self.serialqueue, freq, conv_time - 1e6, conv_clock)

        def stats(self, eventtime):
            return ""

        def dump_debug(self):
            return ""

        def raw_send(self, cmd, minclock, reqclock, cmd_queue):
            if self.serialqueue is None:
                self._error("The port is closed")
            self.link.send(cmd_queue, cmd, minclock, reqclock, None)

        def raw_send_wait_ack(self, cmd, minclock, reqclock, cmd_queue):
            if not self.can_wait_acks:
                self._error("No communication with MCU")
            if self.serialqueue is None:
                self._error("The port is closed")
            self.last_notify_id += 1
            completion = self.pending_notifications[self.last_notify_id] = self.reactor.completion()
            self.link.send(cmd_queue, cmd, minclock, reqclock, self.last_notify_id)
            params = completion.wait()
            if params is None:
                self._error("No communication with MCU")
            return params

        # What the link hears

        def acknowledged(self, notify, sent_time, receive_time):
            self.reactor.async_complete(self.pending_notifications.pop(notify),
                                        {"#sent_time": sent_time, "#receive_time": receive_time})

        def received(self, block, sent_time, receive_time):
            if any([reader(block) for reader in list(self.link.fast_readers)]):
                return  # A sink took it
            params = self.msgparser.parse(block)
            params["#sent_time"], params["#receive_time"] = sent_time, receive_time
            handler = self.handlers.get((params["#name"], params.get("oid")), self.handle_default)
            try:
                handler(params)
            except Exception:
                logging.exception("%sException in serial callback", self.warn_prefix)
    return VirtualSerial


class _SerialThread:
    """What the C helper does on its serial thread, on the virtual clock. It hands the board's messages to a sink
    (serialqueue.c), and it's the trigger dispatch (trdispatch.c), which renews the board's timeout while it reports."""

    def __init__(self, lib, ffi, link):
        self._lib, self._ffi, self._link = lib, ffi, link
        self._dispatches, self._boards = {}, {}

    def __getattr__(self, name):
        return getattr(self._lib, name)

    def serialqueue_add_fastsink(self, serialqueue, prefix, length, callback, context):
        link, prefix = self._link, bytes(self._ffi.buffer(prefix, length))

        def sink(block):
            if block[2:2 + length] != prefix:
                return False
            callback(context, link.world.now, self._ffi.new("uint8_t[]", block), len(block))
            return True
        link.fast_readers.append(sink)
        return sink

    def serialqueue_free_fastsink(self, serialqueue, sink):
        self._drop(sink)

    def _drop(self, reader):
        if reader in self._link.fast_readers:  # A closed port has dropped it
            self._link.fast_readers.remove(reader)

    def trdispatch_alloc(self):
        dispatch = self._lib.trdispatch_alloc()
        self._dispatches[dispatch] = {"boards": [], "can_trigger": False, "reader": None}
        return dispatch

    def trdispatch_mcu_alloc(self, dispatch, serialqueue, queue, oid, set_timeout_tag, trigger_tag, state_tag):
        entry = self._lib.trdispatch_mcu_alloc(dispatch, serialqueue, queue, oid, set_timeout_tag, trigger_tag, state_tag)
        self._boards[entry] = {"queue": queue, "oid": oid}
        self._dispatches[dispatch]["boards"].append(self._boards[entry])
        return entry

    def trdispatch_mcu_setup(self, entry, last_status_clock, expire_clock, expire_ticks, min_extend_ticks):
        self._boards[entry].update(status=last_status_clock, expire=expire_clock, ticks=expire_ticks,
                                   extend=min_extend_ticks)

    def trdispatch_start(self, dispatch, reason):
        state = self._dispatches[dispatch]

        def reader(block):
            self._heard(state, block)
            return False
        state.update(can_trigger=True, reason=reason, reader=reader)
        self._link.fast_readers.append(reader)

    def trdispatch_stop(self, dispatch):
        state = self._dispatches[dispatch]
        if state["reader"] is not None:
            self._drop(state["reader"])
            state["reader"] = None

    def _send(self, entry, name, **params):
        parser = self._link.host.msgparser
        reqclock = params["clock"] if name == "trsync_set_timeout" else 0
        params = {key: value & 0xFFFFFFFF for key, value in params.items()}
        self._link.send(entry["queue"], parser.messages_by_name[name].encode_by_name(**params), 0, reqclock, None)

    def _heard(self, state, block):
        params = self._link.host.msgparser.parse(block)
        for entry in state["boards"]:  # One, as these motors are all on the mainboard
            if params["#name"] != "trsync_state" or params["oid"] != entry["oid"] or not state["can_trigger"]:
                return
            if not params["can_trigger"]:
                state["can_trigger"] = False
                self._send(entry, "trsync_trigger", oid=entry["oid"], reason=state["reason"])
                return
            frequency, time, clock = self._link.clock
            near = int(clock + (self._link.world.now - time) * frequency)
            difference = (params["clock"] - near) & 0xFFFFFFFF
            expire = near + difference - ((difference & 0x80000000) << 1) + entry["ticks"]
            if expire >= entry["expire"] + entry["extend"]:
                entry["expire"] = expire
                self._send(entry, "trsync_set_timeout", oid=entry["oid"], clock=expire)


class Printer:
    """A printer that's switched on. `start` runs a Klippy on it, and another after a restart."""

    def __init__(self, tree, changes=(), max_virtual=600.):
        self.tree, self.max_virtual = tree, max_virtual
        self.world = board.World()
        self.config = tree.root / "printer.cfg"
        self.config.write_text(configuration(tree.printer, changes), encoding="utf-8")
        pins = sorted(set(re.findall(r"_pin: *[!^~]*([A-Za-z0-9_.]+)$", self.config.read_text(), re.M)))
        self.board = BOARDS[tree.printer](self.world, pins)
        self.link = board.Link(self.world, self.board)
        self.console, self.klippy, self.log = [], None, _Log()
        self.place = None
        logging.getLogger().addHandler(self.log)
        logging.getLogger().setLevel(logging.INFO)

    def _patch(self):
        """Put the virtual parts in Klipper's place, for this printer."""
        import chelper
        import serialhdl

        ffi, lib = chelper.get_ffi()
        serialhdl.SerialReader = _virtual_serial(self.link)
        chelper.FFI_lib = _SerialThread(getattr(lib, "_lib", lib), ffi, self.link)

    def start(self, script, reason="startup", attach=None):
        """Run a Klippy until `script(printer)` returns, on the reactor as a command does. Its result, and Klippy's
        reason to end."""
        self._patch()
        import klippy

        reactor = _virtual_reactor(self.world)
        console = socket.socketpair()
        # Somebody has to read what Klippy writes there, or it waits once the socket is full
        threading.Thread(target=_drain, args=(console[1],), daemon=True).start()
        arguments = {"config_file": str(self.config), "apiserver": None, "start_reason": reason,
                     "gcode_fd": console[0].fileno(), "software_version": "motor-tests", "cpu_info": "", "device": "",
                     "linux_version": ""}
        self.klippy = klippy.Printer(reactor, None, arguments)
        self.reactor = reactor
        self.gcode = self.klippy.lookup_object("gcode")
        self.gcode.register_output_handler(self.console.append)
        if attach is not None:
            attach(self)
        result = []
        deadline = self.world.now + self.max_virtual

        def run(eventtime):
            while self.klippy.get_state_message()[1] == "startup" and self.world.now < deadline:
                reactor.pause(reactor.monotonic() + .01)
            try:
                if self.state() == "ready":
                    self._attach()
                result.append(script(self))
            finally:
                self.klippy.request_exit("exit")
        reactor.register_callback(run)

        def overdue(eventtime):
            logging.error("The scenario ran past its %.0f s", self.max_virtual)
            self.klippy.request_exit("overdue")
            return reactor.NEVER
        reactor.register_timer(overdue, deadline)
        ended = self.klippy.run()
        if hasattr(self, "motors"):
            self.place = self._toolhead(self.world.now)
        self.board.toolhead = lambda when: self.place
        for stepper in self.board.steppers.values():
            stepper.detach(self.world.now)
        reactor.finalize()
        console[0].close()  # which ends the thread that has the other
        if ended == "overdue":
            raise Failed("The scenario never finished")
        return (result[0] if result else None), ended

    def _attach(self):
        """Give the mainboard's steppers Klippy's step history, and the board the toolhead's position."""
        import chelper

        _, lib = chelper.get_ffi()
        self.toolhead = self.klippy.lookup_object("toolhead")
        self.motors = []
        for stepper in self.toolhead.get_kinematics().get_steppers():
            model = self.board.steppers[stepper.get_oid()]
            queue = stepper._stepqueue
            model.planned = lambda when, queue=queue: lib.stepcompress_find_past_position(queue, self.board.clock(when))
            model.inverted = bool(stepper.get_dir_inverted()[0])
            self.motors.append((model, stepper))
        self.klippy.register_event_handler("stepper:sync_mcu_position", self._read_back)
        x, y, z = self.place or START
        self.origin = [0., 0., 0.]
        self.origin = [kept - now for kept, now in zip((x + y, x - y, z), self._belts(self.world.now))]
        self.board.toolhead = self._toolhead

    def _read_back(self, stepper):
        for model, each in self.motors:
            if each is stepper:
                model.release(self.world.now)

    def _belts(self, when):
        # A CoreXY's two belts move by the sum and the difference of X and Y
        return [(model.at(when) + model.base) * stepper.get_step_dist() + origin
                for (model, stepper), origin in zip(self.motors, self.origin)]

    def _toolhead(self, when):
        """Where the steps have put the toolhead, mm."""
        first, second, z = self._belts(when)
        return (first + second) / 2, (first - second) / 2, z

    # What a scenario does

    def state(self):
        return self.klippy.get_state_message()[1]

    def message(self):
        return self.klippy.get_state_message()[0]

    def command(self, script):
        """Run G-code as the console does. The error it ended with, or None."""
        try:
            self.gcode.run_script(script)
        except self.klippy.command_error as error:
            return str(error)
        return None

    def wait(self, seconds):
        self.reactor.pause(self.world.now + seconds)

    def close(self):
        logging.getLogger().removeHandler(self.log)


def _drain(end):
    with contextlib.suppress(OSError):
        while end.recv(65536):
            pass


class _Log(logging.Handler):
    """klippy.log's lines."""

    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        text = record.getMessage()
        if record.exc_info and record.exc_info[1] is not None:
            text += "\n" + "%s: %s" % (record.exc_info[0].__name__, record.exc_info[1])
        self.lines.append(text)
