"""Klippy itself, in virtual time, on a printer's stock motion and probe configuration.

`Tree` is a printer's Klipper as the installer lays it out. `Printer` starts Klippy from it, with every part of
Klipper real but three. Its reactor sleeps on the virtual clock (boards.World), its serial port is a boards.Link, and
the trigger dispatch, which the C helper runs on its serial thread, is the same decisions on the virtual clock.

One process holds one tree, since Python imports a compiled module once. run.py is that process.
"""
from __future__ import annotations

import configparser
import logging
import os
import re
import shutil
import socket
import sys
import tempfile
from pathlib import Path

from . import boards, qidi

REPO_ROOT = boards.REPO_ROOT
KLIPPER = REPO_ROOT / "klipper"
CHELPER = REPO_ROOT / "installer/system/klipper_tree/c_helper.so"
LIBRARY_ENV = "VO_KLIPPY_LIB"
# The newest firmware of each supported printer. The Q2 and Q2C share a Klipper overlay.
STOCK = {"max4": "01.01.07.02", "plus5": "01.01.02.02", "smart5": "01.01.02.01", "q2": "01.01.03.04", "q2c": "01.01.03.04"}
OVERLAY = {"q2c": "q2"}
# The parts of the stock printer.cfg the load cell and Z use. What X and Y home with isn't here.
SECTIONS = ("mcu", "mcu THR", "printer", "stepper_x", "stepper_y", "stepper_z", "stepper_z1", "probe_air", "z_tilt",
            "bed_mesh")
DROPPED_OPTIONS = re.compile(r"_reverse$|^(before|after)_homing_gcode$|^restart_method$|^serial$|^baud$")
STIFFNESS = 1_000_000       # Counts for each mm the nozzle is pushed into the bed
REST = -939_000             # What an unloaded load cell reads on a Max 4
START_HEIGHT = 6.           # The nozzle above the bed when the printer is switched on, mm


class Failed(Exception):
    pass


class Tree:
    """A printer's klippy folder. `qidi_modules` puts QIDI's compiled load cell modules in it, as on a printer."""

    def __init__(self, printer, qidi_modules):
        self.printer = printer
        self.root = Path(tempfile.mkdtemp(prefix=f"vo-load-cell-{printer}-"))
        klippy = self.root / "klippy"
        for source in (KLIPPER / "klippy", KLIPPER / "printers" / OVERLAY.get(printer, printer) / "klippy"):
            if source.is_dir():  # The Max 4 has no files of its own
                shutil.copytree(source, klippy, dirs_exist_ok=True,
                                ignore=shutil.ignore_patterns("__pycache__", "*.so"))
        shutil.copyfile(CHELPER, klippy / "chelper/c_helper.so")
        if qidi_modules:
            for name, path in qidi.modules(printer).items():
                shutil.copyfile(path, klippy / "extras" / path.name)
            # The wrapper Valve Oil's Klipper had around them
            shutil.copyfile(qidi.WRAPPER, klippy / "extras/probe_air.py")
        sys.path.insert(0, str(klippy))

    def remove(self):
        shutil.rmtree(self.root)


def configuration(printer, changes=()) -> str:
    """The printer's stock printer.cfg, cut to SECTIONS. `changes` are (section, option, value), None to remove."""
    source = (REPO_ROOT / f"installer/stock/qidi-{printer}-defaults/firmwares/{STOCK[printer]}/config/printer.cfg")
    stock = configparser.RawConfigParser(strict=False, inline_comment_prefixes=(";", "#"))
    stock.read_string(source.read_text(encoding="utf-8"))
    parsed = configparser.RawConfigParser()
    for section in SECTIONS:
        if section not in stock and section != "mcu":
            continue
        parsed.add_section(section)
        for option, value in stock.items(section) if section in stock else ():
            if not DROPPED_OPTIONS.search(option):
                parsed.set(section, option, value)
    parsed.set("mcu", "serial", "/dev/mainboard")
    parsed.set("mcu", "restart_method", "command")
    parsed.set("mcu THR", "serial", "/dev/toolhead")
    parsed.set("mcu THR", "restart_method", "command")
    for axis in "xy":
        # What X and Y home with has its own modules, and these tests never home them
        parsed.set(f"stepper_{axis}", "endstop_pin", "PLAIN_" + axis.upper())
        for option in ("homing_tolerance", "homing_retries"):
            parsed.remove_option(f"stepper_{axis}", option)
    parsed.add_section("force_move")
    parsed.set("force_move", "enable_force_move", "True")
    parsed.add_section("respond")
    for section, option, value in changes:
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
    return "\n".join(lines) + "\n"


def screws(printer):
    """Valve Oil's own [screws_tilt_adjust] of a printer, as configuration()'s changes."""
    source = (REPO_ROOT / f"installer/klipper/printers/{printer}/printer_profile.cfg").read_text(encoding="utf-8")
    section = source.split("[screws_tilt_adjust]\n", 1)[1].split("\n[", 1)[0]
    parsed = configparser.RawConfigParser(inline_comment_prefixes=("#",))
    parsed.read_string("[screws_tilt_adjust]\n" + section)
    return [("screws_tilt_adjust", option, value) for option, value in parsed.items("screws_tilt_adjust")]


class Bed:
    """The bed and the load cell under the nozzle: what the chip reads, from where the steps put the nozzle."""

    def __init__(self, noise, start_height):
        self.noise = noise
        self.height = lambda x, y: 0.       # The bed's surface, mm
        self.drift = lambda when: 0         # Counts added to every reading
        self.reading = None                 # Takes a reading's place: reading(when, counts)
        self.nozzle = lambda when: (0., 0., start_height)
        self.deepest = 0.                   # How far the nozzle ever went into the bed, mm

    def counts(self, when):
        x, y, z = self.nozzle(when)
        depth = self.height(x, y) - z
        self.deepest = max(self.deepest, depth)
        tick = int(when * 1280)
        # The same noise for the same reading in every run
        noise = ((tick * 2654435761) >> 7) % (2 * self.noise + 1) - self.noise if self.noise else 0
        counts = REST + noise + self.drift(when) + STIFFNESS * max(0., depth)
        counts = int(max(-0x800000, min(0x7FFFFF, counts)))
        return counts if self.reading is None else self.reading(when, counts)


def _virtual_reactor(world):
    import reactor

    class VirtualReactor(reactor.PollReactor):
        """Klipper's reactor, whose clock is the world's and which runs the boards while it sleeps."""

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


def _virtual_serial(links):
    import msgproto
    import serialhdl

    class VirtualSerial(serialhdl.SerialReader):
        """Klipper's serial port, with the C serialqueue and its threads replaced by a boards.Link. A C serialqueue
        that writes to /dev/null takes the step commands, which the mainboard model reads from the step history."""

        def __init__(self, reactor, mcu_name=""):
            super().__init__(reactor, mcu_name)
            self.link = links[mcu_name]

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

        def name_of(self, block):
            return self.msgparser.parse(block)["#name"]

        def rewritten(self, block, change):
            params = self.msgparser.parse(block)
            message = self.msgparser.messages_by_name[params.pop("#name")]
            payload = message.encode_by_name(**{**params, **change(params)})
            changed = [msgproto.MESSAGE_MIN + len(payload), block[1], *payload]
            return bytes([*changed, *msgproto.crc16_ccitt(changed), msgproto.MESSAGE_SYNC])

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
    """What the C helper does on its serial thread, on the virtual clock. It hands a board's messages to a sink
    (serialqueue.c), and it's the trigger dispatch (trdispatch.c), which renews each board's timeout while the others
    report and passes a trigger on to all of them."""

    def __init__(self, lib, ffi, link_of):
        self._lib, self._ffi, self._link_of = lib, ffi, link_of
        self._dispatches, self._boards = {}, {}

    def __getattr__(self, name):
        return getattr(self._lib, name)

    def serialqueue_add_fastsink(self, serialqueue, prefix, length, callback, context):
        link, prefix = self._link_of(serialqueue), bytes(self._ffi.buffer(prefix, length))

        def sink(block):
            if block[2:2 + length] != prefix:
                return False
            callback(context, link.world.now, self._ffi.new("uint8_t[]", block), len(block))
            return True
        link.fast_readers.append(sink)
        return link, sink

    def serialqueue_free_fastsink(self, serialqueue, fastsink):
        link, sink = fastsink
        link.fast_readers.remove(sink)

    def trdispatch_alloc(self):
        dispatch = self._lib.trdispatch_alloc()
        self._dispatches[dispatch] = {"boards": [], "can_trigger": False, "active": False}
        return dispatch

    def trdispatch_mcu_alloc(self, dispatch, serialqueue, queue, oid, set_timeout_tag, trigger_tag, state_tag):
        board = self._lib.trdispatch_mcu_alloc(dispatch, serialqueue, queue, oid, set_timeout_tag, trigger_tag, state_tag)
        entry = {"link": self._link_of(serialqueue), "queue": queue, "oid": oid}
        self._boards[board] = entry
        self._dispatches[dispatch]["boards"].append(entry)
        return board

    def trdispatch_mcu_setup(self, board, last_status_clock, expire_clock, expire_ticks, min_extend_ticks):
        self._boards[board].update(status=last_status_clock, expire=expire_clock, ticks=expire_ticks,
                                   extend=min_extend_ticks, clock=self._boards[board]["link"].clock)

    def trdispatch_start(self, dispatch, reason):
        state = self._dispatches[dispatch]
        state.update(active=True, can_trigger=True, reason=reason, readers=[])
        for board in state["boards"]:
            def reader(block, board=board):
                self._heard(state, board, block)
            state["readers"].append((board["link"], reader))
            board["link"].fast_readers.append(reader)

    def trdispatch_stop(self, dispatch):
        state = self._dispatches[dispatch]
        if state["active"]:
            state["active"] = False
            for link, reader in state["readers"]:
                link.fast_readers.remove(reader)

    @staticmethod
    def _send(board, name, **params):
        parser = board["link"].host.msgparser
        reqclock = params["clock"] if name == "trsync_set_timeout" else 0
        params = {key: value & 0xFFFFFFFF for key, value in params.items()}
        board["link"].send(board["queue"], parser.messages_by_name[name].encode_by_name(**params), 0, reqclock, None)

    def _heard(self, state, board, block):
        host = board["link"].host
        params = host.msgparser.parse(block)
        if params["#name"] != "trsync_state" or params["oid"] != board["oid"] or not state["can_trigger"]:
            return
        if not params["can_trigger"]:
            state["can_trigger"] = False
            for each in state["boards"]:
                self._send(each, "trsync_trigger", oid=each["oid"], reason=state["reason"])
            return

        def to_time(each):
            frequency, time, clock = each["clock"]
            return time + (each["status"] - clock) / frequency
        board["clock"] = board["link"].clock
        frequency, time, clock = board["clock"]
        near = int(clock + (board["link"].world.now - time) * frequency)
        difference = (params["clock"] - near) & 0xFFFFFFFF
        board["status"] = near + difference - ((difference & 0x80000000) << 1)
        times = sorted((to_time(each), index) for index, each in enumerate(state["boards"]))
        for index, each in enumerate(state["boards"]):
            others = [when for when, other in times if other != index] or [times[0][0]]
            frequency, time, clock = each["clock"]
            expire = int(clock + (min(others) - time) * frequency) + each["ticks"]
            if expire >= each["expire"] + each["extend"]:
                each["expire"] = expire
                self._send(each, "trsync_set_timeout", oid=each["oid"], clock=expire)


class Printer:
    """A printer that's switched on. `start` runs a Klippy on it, and another after a restart."""

    def __init__(self, tree, changes=(), noise=100, max_virtual=600., start_height=START_HEIGHT):
        self.tree, self.max_virtual, self.start_height = tree, max_virtual, start_height
        self.world = boards.World()
        self.bed = Bed(noise, start_height)
        self.config = tree.root / "printer.cfg"
        self.config.write_text(configuration(tree.printer, changes), encoding="utf-8")
        pins = sorted(set(re.findall(r"_pin: *[!^~]*([A-Za-z0-9_.]+)$", self.config.read_text(), re.M)))
        toolhead = boards.ToolheadBoard(self.world, self.bed.counts)
        self.thr = boards.Link(self.world, toolhead)
        self.main = boards.Link(self.world, boards.MainBoard(self.world, toolhead, pins))
        self.links = {"mcu": self.main, "THR": self.thr}
        for link in self.links.values():
            link.fast_readers = []
        self.console, self.klippy, self.log = [], None, _Log()
        logging.getLogger().addHandler(self.log)
        logging.getLogger().setLevel(logging.INFO)
        self.main.board.on_trigger = lambda when, reason: self.triggers.append((when, reason))
        self.triggers = []

    def _patch(self):
        """Put the virtual parts in Klipper's place, for this printer."""
        import chelper
        import serialhdl

        ffi, lib = chelper.get_ffi()
        serialhdl.SerialReader = _virtual_serial(self.links)

        def link_of(serialqueue):
            for link in self.links.values():
                if link.host is not None and link.host.serialqueue == serialqueue:
                    return link
            raise AssertionError("A trigger dispatch on a serial queue no board has")
        chelper.FFI_lib = _SerialThread(getattr(lib, "_lib", lib), ffi, link_of)

    def start(self, script, reason="startup"):
        """Run a Klippy until `script(printer)` returns, on the reactor as a command does. Its result, and Klippy's
        reason to end."""
        self._patch()
        import klippy

        reactor = _virtual_reactor(self.world)
        console = socket.socketpair()
        arguments = {"config_file": str(self.config), "apiserver": None, "start_reason": reason, "gcode_fd": console[0].fileno(),
                     "software_version": "load-cell-tests", "cpu_info": "", "device": "", "linux_version": ""}
        self.klippy = klippy.Printer(reactor, None, arguments)
        self.reactor = reactor
        self.gcode = self.klippy.lookup_object("gcode")
        self.gcode.register_output_handler(self.console.append)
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
        for stepper in self.main.board.steppers.values():
            stepper.detach(self.world.now)
        reactor.finalize()
        for end in console:
            end.close()
        if ended == "overdue":
            raise Failed("The scenario never finished")
        return (result[0] if result else None), ended

    def _attach(self):
        """Give the mainboard's steppers Klippy's step history, and the bed the nozzle's position."""
        import chelper

        _, lib = chelper.get_ffi()
        main = self.main.board
        kinematics = self.klippy.lookup_object("toolhead").get_kinematics()
        self.kinematics = kinematics
        self.rails = [stepper for stepper in kinematics.get_steppers() if stepper.get_name().startswith("stepper_z")]
        self.toolhead = self.klippy.lookup_object("toolhead")
        toolhead_mcus = {}
        for stepper in kinematics.get_steppers():
            model = main.steppers[stepper.get_oid()]
            queue = stepper._stepqueue
            model.planned = lambda when, queue=queue: lib.stepcompress_find_past_position(queue, main.clock(when))
            model.inverted = bool(stepper.get_dir_inverted()[0])
            toolhead_mcus[stepper.get_name()] = model
        self.z_models = [(toolhead_mcus[stepper.get_name()], stepper) for stepper in self.rails]
        if not hasattr(self, "z_origin"):
            start = self.start_height
            self.z_origin = [(model.at(self.world.now) + model.base) * stepper.get_step_dist() - start
                             for model, stepper in self.z_models]
            self.belts = [0.] * len(self.rails)
        self.xy = [0., 0.]
        self.klippy.register_event_handler("stepper:sync_mcu_position", self._read_back)
        # Where the two Z motors hold the bed, for a bed that's tilted
        z_tilt = self.klippy.lookup_object("z_tilt", None)
        self.z_places = [place[0] for place in z_tilt.z_positions] if z_tilt is not None else [0.]
        self.bed.nozzle = self._nozzle

    def _read_back(self, stepper):
        for model, each in self.z_models:
            if each is stepper:
                model.release(self.world.now)
        for each in self.kinematics.get_steppers():
            if each is stepper:
                self.main.board.steppers[each.get_oid()].release(self.world.now)

    def motor_heights(self, when):
        return [(model.at(when) + model.base) * stepper.get_step_dist() - origin
                for (model, stepper), origin in zip(self.z_models, self.z_origin)]

    def _nozzle(self, when):
        x, y = self.toolhead.get_position()[:2]
        heights = self.motor_heights(when)
        if len(heights) == 2 and len(self.z_places) == 2:
            left, right = self.z_places
            share = (x - left) / (right - left)
            return x, y, heights[0] + (heights[1] - heights[0]) * share
        return x, y, heights[0]

    # What a scenario does

    def state(self):
        return self.klippy.get_state_message()[1]

    def message(self):
        return self.klippy.get_state_message()[0].split("\n")[0]

    def command(self, script):
        """Run G-code as the console does. The error it ended with, or None."""
        try:
            self.gcode.run_script(script)
        except self.klippy.command_error as error:
            return str(error)
        return None

    def nozzle_height(self):
        """How high the nozzle really is above the bed's plane."""
        return self._nozzle(self.world.now)[2]

    def wait(self, seconds):
        self.reactor.pause(self.world.now + seconds)

    def close(self):
        logging.getLogger().removeHandler(self.log)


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

