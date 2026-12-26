"""What a flow did on a FlowPrinter, recorded with who did it, for the rank-2 property checks.

Each act is recorded with its actor, the code that did it:
- "flow": the flow's own steps, sent from the console as an operator sends them;
- "print": the print loop running the print file;
- "operator:<command>": an operator command the ordering check sent;
- "sensor:<sensor>": a sensor the ordering check changed, and the runout sensor's own G-code;
- otherwise the module whose timer, callback, or event handler ran: "vo_<module>" for Valve Oil's, "qidi:<class.method>"
  for QIDI's stand-ins, "klipper:<module>" for Klipper's, and "delayed_gcode <name>" for a [delayed_gcode].

A callback or timer registered by the flow, the print, an operator command, or a sensor while it runs carries on that
work and keeps its actor, so a command's own follow-up isn't a background actor. One QIDI's stand-ins register is
QIDI's own background work and keeps QIDI's name.

The observer also keeps where the toolhead physically is across a Klipper restart: setting the toolhead's position
without homing (SET_KINEMATIC_POSITION, as QIDI's power-loss resume does) relabels where it is, and only a home puts
the commanded and physical positions back together.
"""
from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import greenlet

from installer.tests.gcode_flow import hardware, qidi

FLOW, PRINT = "flow", "print"
OPERATOR, SENSOR = "operator:", "sensor:"
# The runout sensor's own callbacks run its runout and insert G-code, which is the sensor's job, not a background
# actor's.
RUNOUT_SENSOR = "sensor:runout"
HOME_COMMANDS = ("G28",)
PROBE_COMMANDS = ("PROBE", "PROBE_ACCURACY", "PROBE_CALIBRATE", "BED_MESH_CALIBRATE", "Z_TILT_ADJUST",
                  "QUAD_GANTRY_LEVEL", "SCREWS_TILT_CALCULATE")
MOVE_COMMANDS = ("G0", "G1", "G2", "G3")
# Commands an operator sends to home, probe, or level: QIDI's mesh (G29) and leveling calibrations (M4029 to M4032),
# and Valve Oil's probe tests, besides Klipper's own. A Z home or probe inside one is the operator's own (S2.9).
OPERATOR_PROBING = ("G29", "M4029", "M4030", "M4031", "M4032", "VO_PROBE_ACCURACY_CENTER", "VO_TEST_PROBE")


def is_background(actor: str) -> bool:
    """Whether an actor is background work: neither the flow, the print, an operator command, nor a sensor."""
    return actor not in (FLOW, PRINT) and not actor.startswith((OPERATOR, SENSOR))


def box_flow(printer):
    """vo_box_motion's running or paused Box flow, or None."""
    return getattr(getattr(printer.objects.get("vo_box_motion"), "engine", None), "flow", None)


def fed_slots(printer) -> set:
    """The slots whose motor a Box's own feed is stepping now, or whose step clock it hasn't put back yet."""
    return {mcu.feed.slot for mcu in printer.vendor.hardware.mcus
            if mcu.feed is not None and mcu.feed.state in (2, 3, 5)}


def callback_actor(callback) -> str:
    """The actor a timer or event handler callback belongs to."""
    tagged = getattr(callback, "ordering_actor", None)
    if tagged is not None:
        return tagged
    function = getattr(callback, "__func__", callback)
    module = getattr(function, "__module__", "") or ""
    qualname = getattr(function, "__qualname__", None) or repr(callback)
    owner = getattr(callback, "__self__", None)
    if module == "extras.virtual_sdcard" and qualname.endswith("work_handler"):
        return PRINT
    if module == "extras.delayed_gcode":
        return "delayed_gcode %s" % (getattr(owner, "name", "?"),)
    if module == "extras.filament_switch_sensor":
        return RUNOUT_SENSOR
    if module.startswith("extras.vo_"):
        return module[len("extras."):]
    if module == qidi.__name__:
        return "qidi:" + qualname.split(".<locals>")[0]
    if module.startswith("extras."):
        return "klipper:" + module[len("extras."):]
    return "%s:%s" % (module, qualname)


def callback_source(callback) -> str:
    """Where a callback is defined, as path:line, for a failure report."""
    function = getattr(callback, "__func__", callback)
    function = getattr(function, "ordering_wraps", function)
    try:
        path = inspect.getsourcefile(function) or "?"
        line = inspect.getsourcelines(function)[1]
    except (OSError, TypeError):
        return "?"
    marker = "/printer_data/klipper/klippy/extras/vo_"
    if marker in path:
        # The installed copy of a Valve Oil module; name the repository's.
        path = "installer/klipper/extras/" + path.split(marker, 1)[1]
    else:
        for root in ("/installer/", "/klipper/klippy/"):
            if root in path:
                path = root.lstrip("/") + path.split(root, 1)[1]
                break
    return "%s:%d" % (path, line)


@dataclass
class Act:
    """One thing a flow did: kind, actor, clock time, the commands running in the actor's greenlet, and details."""

    kind: str
    actor: str
    time: float
    stack: tuple
    detail: dict = field(default_factory=dict)
    # The actor holding the G-code lock then, when it isn't this act's actor.
    lock_owner: str | None = None
    # Homing or probing running in another greenlet then: (actor, command).
    homing: tuple | None = None
    printing: bool = False
    # The flow step and the boundary count when it happened.
    step: int = 0


class _Stack(tuple):
    """The commands running when a move was queued, as hardware.Move keeps them, with who queued it."""

    actor = FLOW


class _Moves(list):
    """The toolhead's move list: a test clears it, the observer keeps every move."""

    def __init__(self, observer, moves):
        super().__init__(moves)
        self.observer = observer

    def append(self, move):
        super().append(move)
        self.observer._moved(move)


@lru_cache(maxsize=16)
def _file_bytes(path: str, size: int) -> bytes:
    return Path(path).read_bytes()


def _file_line(path, size, position) -> str:
    data = _file_bytes(path, size)
    end = data.find(b"\n", position)
    return data[position:end if end >= 0 else len(data)].decode("utf-8", "replace").strip()


class _Lines(list):
    """The print loop's line record: a test clears it, the observer keeps every line."""

    def __init__(self, observer, sdcard, lines):
        super().__init__(lines)
        self.observer, self.sdcard = observer, sdcard

    def append(self, entry):
        super().append(entry)
        self.observer._line(self.sdcard, entry[0])


class Observer:
    def __init__(self, printer, *, physical=None, part_on_bed=False):
        self.printer = printer
        self.reactor = printer.reactor
        self.acts: list[Act] = []
        self.moves: list = []
        self.step = 0
        # Greenlets running injected work, by greenlet, to their actor.
        self.tags: dict = {}
        # Homing or probing commands running, by greenlet: (actor, command).
        self.homing: dict = {}
        # Until when, on the toolhead's print time, the last home or probe's moves run.
        self.probe_until = 0.
        self.part_on_bed = part_on_bed
        # Whether the print running last has ended: its PRINT_END has started, or print_stats has left printing and
        # paused, until the next print starts.
        self.print_ended = False
        # The physical position minus the commanded one, for X, Y, Z.
        toolhead = printer.toolhead
        self.offset = [0., 0., 0.]
        if physical is not None:
            self.offset = [physical[i] - toolhead.commanded_pos[i] for i in range(3)]
        # The physical Z of the last print move from the file, and whether a resume waits for its first move.
        self.print_z = None
        # Where the print's last move from the file ended, as QIDI's power-loss record keeps it while printing.
        self.last_print_position = None
        self.resume_pending = None
        self.sessions = 0
        # Whether each print session started as a power-loss resume.
        self.resumed_sessions: set = set()
        # Axes a home found, or the start state placed; SET_KINEMATIC_POSITION only says where they are.
        self.real_homed = set(toolhead.homed) if physical is None else set()
        self._attach()

    # Who is acting
    def actor_of(self, current=None) -> str:
        current = current or greenlet.getcurrent()
        tag = self.tags.get(current)
        if tag is not None:
            return tag
        timer = getattr(current, "timer", None)
        if timer is None:
            return FLOW
        actor = callback_actor(getattr(timer, "underlying_callback", None) or timer.callback)
        if actor == PRINT:
            # The print loop's timer, which SDCARD_PRINT_FILE registers, is the print's own.
            return PRINT
        return getattr(timer, "ordering_origin", None) or actor

    def lock_owner(self):
        owner = self.printer.gcode.get_mutex().owner
        return None if owner is None else self.actor_of(owner)

    def physical(self, position):
        return [position[i] + self.offset[i] for i in range(3)]

    def record(self, kind, **detail) -> Act:
        current = greenlet.getcurrent()
        actor = self.actor_of(current)
        owner = self.printer.gcode.get_mutex().owner
        lock_owner = None if owner is None or owner is current else self.actor_of(owner)
        homing = next(((who, command) for g, (who, command) in self.homing.items() if g is not current), None)
        state = self.printer.lookup_object("print_stats").state
        act = Act(kind, actor, self.reactor.monotonic(), tuple(self.printer.stack), detail, lock_owner, homing,
                  state == "printing", self.step)
        self.acts.append(act)
        return act

    # Hooks
    def _attach(self):
        printer = self.printer
        toolhead = printer.toolhead
        observer = self
        toolhead.moves = _Moves(self, toolhead.moves)
        stack_source = toolhead.stack_source

        def tagged_stack():
            stack = _Stack(stack_source())
            stack.actor = observer.actor_of()
            return stack
        toolhead.stack_source = tagged_stack
        set_position = toolhead.set_position

        def traced_set_position(newpos, homing_axes=()):
            before = observer.physical(toolhead.commanded_pos)
            stack = printer.stack
            # The harness setting up a start state, outside any command, puts the toolhead where it says.
            placed = not stack
            homes = bool(stack) and stack[-1].split()[0].upper().startswith("G28")
            homed = [("xyz".index(a.lower()) if isinstance(a, str) else a) for a in homing_axes]
            # Motors turned off since lose what a home found.
            observer.real_homed &= set(toolhead.homed)
            set_position(newpos, homing_axes)
            for i in range(3):
                if placed or (homes and i in homed):
                    observer.offset[i] = 0.
                    if i in homed:
                        observer.real_homed.add("xyz"[i])
                else:
                    observer.offset[i] = before[i] - toolhead.commanded_pos[i]
        toolhead.set_position = traced_set_position
        self._scripts: list = []
        sdcard = printer.lookup_object("virtual_sdcard")
        sdcard.recorder.lines = _Lines(self, sdcard, sdcard.recorder.lines)
        # The script the print loop sends: QIDI's loop also sends its on_error G-code, which isn't a file line, with
        # the line's position.
        recorder, scripts = sdcard.recorder, self._scripts
        send = type(recorder).run_script.__get__(recorder)

        def traced_run_script(script):
            scripts.append(script)
            try:
                return send(script)
            finally:
                scripts.pop()
        recorder.run_script = traced_run_script
        self._wrap_reactor()
        self._wrap_box_motors()
        self._wrap_homing()
        self._wrap_print_control()

    def _wrap_reactor(self):
        reactor = self.reactor
        observer = self
        register_timer = reactor.register_timer

        def origin(timer, callback):
            tagged = getattr(callback, "ordering_actor", None)
            module = getattr(getattr(callback, "__func__", callback), "__module__", "")
            if tagged is not None:
                timer.ordering_origin = tagged
            elif callback is not None and module != qidi.__name__:
                actor = observer.actor_of()
                if not is_background(actor):
                    timer.ordering_origin = actor

        def traced_register_timer(callback, waketime=hardware.NEVER):
            timer = register_timer(callback, waketime)
            origin(timer, callback)
            return timer
        register_callback = hardware.Reactor.register_callback

        def traced_register_callback(callback, waketime=hardware.Reactor.NOW):
            # The reactor's own register_callback registers its timer through register_timer, untraced.
            reactor.register_timer = register_timer
            try:
                completion = register_callback(reactor, callback, waketime)
            finally:
                reactor.register_timer = traced_register_timer
            origin(reactor.timers[-1], callback)
            return completion
        reactor.register_timer = traced_register_timer
        reactor.register_callback = traced_register_callback
        reactor.register_async_callback = traced_register_callback

    def slot_in_use(self, slot) -> bool:
        """Whether a flow or the print uses the slot's motor: it's the loaded slot or the one at the hub, or a Box
        task is running, which drives the slot it works on and the hub."""
        vendor = self.printer.vendor
        return box_flow(self.printer) is not None \
            or slot in (vendor.variables().get("last_load_slot"), vendor.hub_slot)

    def _wrap_box_motors(self):
        vendor = self.printer.vendor
        observer = self
        for slot, stepper in vendor.steppers.items():
            do_move = stepper.do_move

            def traced_do_move(distance, speed, accel, *args, _slot=slot, _do_move=do_move):
                observer.record("box_move", slot=_slot, distance=distance, who="qidi",
                                in_probe=observer.reactor.monotonic() < observer.probe_until,
                                in_use=observer.slot_in_use(_slot), fed=_slot in fed_slots(observer.printer))
                return _do_move(distance, speed, accel, *args)
            stepper.do_move = traced_do_move
        generation = self.printer.step_generation
        trapq_append = generation.trapq_append
        slots = {}

        def traced_trapq_append(trapq, start, accel_t, cruise_t, decel_t, *args):
            slot = slots.get(id(trapq), getattr(trapq, "name", "?"))
            observer.record("box_move", slot=slot, distance=None, who="vo", start=start,
                            end=start + accel_t + cruise_t + decel_t, in_probe=start < observer.probe_until,
                            in_use=observer.slot_in_use(slot), fed=slot in fed_slots(observer.printer))
            return trapq_append(trapq, start, accel_t, cruise_t, decel_t, *args)
        generation.trapq_append = traced_trapq_append
        for slot, stepper in vendor.steppers.items():
            motor = stepper.stepper
            set_trapq = motor.set_trapq

            def traced_set_trapq(trapq, _slot=slot, _set=set_trapq):
                if trapq is not None:
                    slots[id(trapq)] = _slot
                return _set(trapq)
            motor.set_trapq = traced_set_trapq
        extruder = vendor.hardware.extruder
        if extruder is None:
            return
        extruder_trapq, extruder_set = extruder.get_trapq(), extruder.set_trapq
        pulled = extruder.travel(hardware.NEVER)
        empty = False

        def traced_extruder(trapq):
            """What the extruder's own motor moved on a Valve Oil queue, as an unload's pull, once Klipper has it
            back."""
            nonlocal pulled, empty
            old = extruder_set(trapq)
            now_empty = vendor.hardware.toolhead_empty(observer.reactor.monotonic())
            if trapq is not extruder_trapq:
                empty = now_empty
            else:
                moved, pulled = extruder.travel(hardware.NEVER) - pulled, extruder.travel(hardware.NEVER)
                if abs(moved) > 1e-6:
                    observer.record("extruder_move", extrude=moved, toolhead_empty=empty and now_empty,
                                    end_physical=observer.physical(observer.printer.toolhead.commanded_pos))
            return old
        extruder.set_trapq = traced_extruder

    def _wrap_homing(self):
        printer = self.printer
        gcode = printer.gcode
        homing = printer.lookup_object("homing")
        observer = self
        names = [name for name, handler in list(gcode.ready_gcode_handlers.items())
                 if getattr(handler, "__func__", None) is hardware.Homing.cmd_G28
                 or name in PROBE_COMMANDS]
        for name in names:
            handler = gcode.register_command(name, None)
            if handler is None:
                continue

            def traced(gcmd, _handler=handler, _name=name):
                current = greenlet.getcurrent()
                if _name in PROBE_COMMANDS:
                    observer.record("probe", command=gcmd.get_commandline(), axes="Z",
                                    part_on_bed=observer.part_on_bed, after_print_end=observer.after_print_end())
                observer.homing[current] = (observer.actor_of(current), _name)
                try:
                    return _handler(gcmd)
                finally:
                    observer.homing.pop(current, None)
                    observer.probe_until = max(observer.probe_until, printer.toolhead.print_time)
            gcode.register_command(name, traced)
        # A home is noted as the axes reach their endstops, which a G28 reached through another module's wrapper,
        # such as Valve Oil's Box flow recovery's, does too.
        def homed(homing_state):
            axes = "".join("XYZ"[i] for i in homing_state.get_axes())
            command = printer.stack[-1] if printer.stack else "G28"
            observer.record("home", command=command, axes=axes, part_on_bed=observer.part_on_bed,
                            after_print_end=observer.after_print_end())
        printer.register_event_handler("homing:home_axes", homed)
        on_probing_move = homing.on_probing_move

        def probed(count):
            observer.record("probe", command="probing move", axes="Z", part_on_bed=observer.part_on_bed,
                            after_print_end=observer.after_print_end())
            if on_probing_move is not None:
                on_probing_move(count)
        homing.on_probing_move = probed

    def _wrap_print_control(self):
        printer = self.printer
        sdcard = printer.lookup_object("virtual_sdcard")
        stats = printer.lookup_object("print_stats")
        observer = self
        for name in ("do_pause", "do_resume", "do_cancel"):
            method = getattr(sdcard, name)

            def traced(*args, _method=method, _name=name, **kwargs):
                state = stats.state
                if _name == "do_resume" and state == "paused":
                    observer._resumed()
                observer.record(_name[3:], state=state)
                return _method(*args, **kwargs)
            setattr(sdcard, name, traced)
        note_start = stats.note_start

        def traced_note_start(*args, **kwargs):
            if stats.state not in ("paused", "printing"):
                observer.sessions += 1
                observer.print_ended = False
                resume = getattr(sdcard, "_printer_off_power_resume", None) is not None
                observer.record("start", state=stats.state, power_loss_resume=resume)
                if resume:
                    observer.resumed_sessions.add(observer.sessions)
                    observer._resumed()
                else:
                    observer.part_on_bed = False
                    observer.print_z = None
            return note_start(*args, **kwargs)
        stats.note_start = traced_note_start
        for name in ("note_complete", "note_error", "note_cancel"):
            method = getattr(stats, name)

            def traced_finish(*args, _method=method, _name=name, **kwargs):
                observer.record("finish", how=_name[5:], state=stats.state)
                return _method(*args, **kwargs)
            setattr(stats, name, traced_finish)
        print_end = printer.gcode.register_command("PRINT_END", None)
        if print_end is not None:
            def traced_print_end(gcmd):
                observer.print_ended = True
                return print_end(gcmd)
            printer.gcode.register_command("PRINT_END", traced_print_end)
        heaters = printer.lookup_object("heaters")
        for heater in heaters.heaters.values():
            set_temp = heater.set_temp

            def traced_set_temp(degrees, _set=set_temp, _heater=heater):
                if degrees != _heater.target_temp:
                    observer.record("heat", heater=_heater.name, target=degrees)
                return _set(degrees)
            heater.set_temp = traced_set_temp

    def after_print_end(self) -> bool:
        """Whether the last print has ended: no print is printing or paused, or the running one's PRINT_END has
        started."""
        return self.print_ended or self.printer.lookup_object("print_stats").state not in ("printing", "paused")

    def _resumed(self):
        sensor = self.printer.lookup_object("filament_switch_sensor filament_switch_sensor", None)
        detected = None
        if sensor is not None:
            status = sensor.get_status(None)
            detected = status["filament_detected"] if status.get("enabled", True) else None
        # The print has a height to come back to once it has laid plastic. A cut in the start G-code runs it again.
        z = self.print_z if self.part_on_bed else None
        self.resume_pending = {"z": z, "filament": detected, "time": self.reactor.monotonic()}

    def print_file(self, sdcard):
        """(path, size) of the file the print loop reads, or (None, 0)."""
        current = getattr(sdcard, "current_file", None)
        path = getattr(current, "name", None)
        if not isinstance(path, str):
            return None, 0
        return path, getattr(sdcard, "file_size", 0)

    def _line(self, sdcard, position):
        path, size = self.print_file(sdcard)
        if path is None:
            return
        if self._scripts and self._scripts[-1].strip() != _file_line(path, size, position):
            return
        act = self.record("line", session=self.sessions, position=position, path=path, size=size,
                          power_loss_resume=self.sessions in self.resumed_sessions)
        act.actor = PRINT

    def _moved(self, move):
        self.moves.append(move)
        actor = getattr(move.stack, "actor", FLOW)
        sdcard = self.printer.lookup_object("virtual_sdcard")
        line = None
        if actor == PRINT and sdcard.cmd_from_sd:
            line = sdcard.file_position
        detail = {"move": move, "line": line, "real_homed": "".join(sorted(self.real_homed & self.printer.toolhead.homed)),
                  "start_physical": self.physical(move.start), "end_physical": self.physical(move.end)}
        if move.extrude:
            detail["toolhead_empty"] = self.printer.vendor.hardware.toolhead_empty(move.print_time)
        if line is not None:
            detail["path"], detail["size"] = self.print_file(sdcard)
        exclude = self.printer.lookup_object("exclude_object", None)
        if exclude is not None:
            detail["excluded"] = tuple(exclude.excluded_objects)
            detail["current_object"] = exclude.current_object
        act = self.record("move", **detail)
        act.actor = actor
        # A move from a line of the file, not from a script the print loop runs, such as QIDI's power-loss restore.
        if line is not None and len(move.stack) == 1 and move.stack[0].split()[0].upper() in MOVE_COMMANDS:
            if move.extrude > 0 and move.xy_moved:
                self.part_on_bed = True
            if self.resume_pending is not None:
                act.detail["first_after_resume"] = dict(self.resume_pending)
                self.resume_pending = None
            self.print_z = detail["end_physical"][2]
            self.last_print_position = list(move.end[:3])
