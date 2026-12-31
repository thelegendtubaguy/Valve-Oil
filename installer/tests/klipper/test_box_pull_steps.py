"""An unload's pull out of the toolhead (vo_box_motion's SlotRail.pull) on Klipper's real motion code.

The pull steps two motors on two boards, the slot's and the extruder's own, from Valve Oil's one trapq, and ends when
the toolhead sensor clears with no endstop to stop them: the host only stops sending steps. These tests run Klipper's
toolhead, motion_queuing, stepper, homing, itersolve, stepcompress, and steppersync on a simulated clock, and decode
what they send each board into steps. The risks they guard:
- a step count that differs from Klipper's after the early end, which would put the next move or home off, or a
  step that reaches a board late
- a motor left on the rail's queue, or an extruder that jumps on its next G-code move
- a pull that runs on past the sensor by more than what was already sent

The eject of a slot a print doesn't use (vo_box_spare_slots) steps the slot from a timer beside the print on the same
code, so its steps are checked here too."""
from __future__ import annotations

import bisect
import contextlib
import math
import shutil
import subprocess
import types
import unittest
from unittest import mock

from installer.tests.helpers import FIXTURES_ROOT, load_source, temp_path
from installer.tests.klipper_fakes import KLIPPY, NEVER, CommandError, load_extra

try:
    import cffi
except ImportError:
    cffi = None
CC = shutil.which("cc") or shutil.which("gcc")
CHELPER = KLIPPY / "chelper"
SOURCES = ("stepcompress.c", "steppersync.c", "itersolve.c", "trapq.c", "msgblock.c", "phase_shift.c",
           "kin_cartesian.c", "kin_extruder.c")
QUEUE_STEP, SET_DIR, RESET_CLOCK = 10, 11, 12
BOARDS = ("mcu", "mcu THR", "mcu mcu_box1")
FREQ = (520e6, 64e6, 84e6)
SLOT_ROTATION, EXTRUDER_ROTATION = 13.6, 4.7
# QIDI's retract speed and the unload's default acceleration, mm/s and mm/s^2, and a 55 mm retract length's limit, mm.
SPEED, ACCEL, LIMIT = 30., 50., 105.
# How far the pull runs on: the drip's 0.1 s and one 50 ms segment, 20 ms of the extruder's pressure advance window,
# which Klipper's last flush of a drip adds, and the poll's 10 ms.
TAIL = SPEED * .182


def build():
    """Klipper's modules over a host build of its step generation."""
    out = temp_path("vo-box-pull-") / "c_helper.so"
    subprocess.run([CC, "-O2", "-shared", "-fPIC", "-w", "-I", str(CHELPER), "-o", str(out),
                    str(FIXTURES_ROOT / "box_pull/host.c"), *(str(CHELPER / name) for name in SOURCES),
                    "-lm", "-lpthread"], check=True, capture_output=True, text=True)
    source = load_source("vo_test_pull_chelper", CHELPER / "__init__.py")
    ffi = cffi.FFI()
    for definitions in source.defs_all:
        ffi.cdef(definitions)
    ffi.cdef("int host_take(int board, uint8_t *out, int max);")
    lib = ffi.dlopen(str(out))
    chelper = types.ModuleType("chelper")
    chelper.get_ffi = lambda: (ffi, lib)
    k = types.SimpleNamespace(ffi=ffi, lib=lib)
    k.motion_queuing = load_source("vo_test_pull_motion_queuing", KLIPPY / "extras/motion_queuing.py",
                                   stand_ins={"chelper": chelper})
    k.stepper = load_source("vo_test_pull_stepper", KLIPPY / "stepper.py", stand_ins={"chelper": chelper})
    k.extruder = load_source("vo_test_pull_extruder", KLIPPY / "kinematics/extruder.py",
                             stand_ins={"chelper": chelper, "stepper": k.stepper})
    kinematics = types.ModuleType("kinematics")
    kinematics.__path__ = [str(KLIPPY / "kinematics")]
    kinematics.extruder = k.extruder
    extras = types.ModuleType("extras")
    extras.__path__ = []
    k.modules = {"chelper": chelper, "kinematics": kinematics, "kinematics.extruder": k.extruder,
                 "kinematics.none": load_source("vo_test_pull_none", KLIPPY / "kinematics/none.py"),
                 "extras": extras, "extras.motion_queuing": k.motion_queuing, "mcu": types.ModuleType("mcu")}
    extras.motion_queuing = k.motion_queuing
    k.toolhead = load_source("vo_test_pull_toolhead", KLIPPY / "toolhead.py", stand_ins=k.modules)
    homing = load_source("vo_test_pull_homing", KLIPPY / "extras/homing.py")
    force_move = load_source("vo_test_pull_force_move", KLIPPY / "extras/force_move.py",
                             stand_ins={"chelper": chelper})
    parts = {f"extras.vo_{name}": load_extra(name, f"extras.vo_{name}")
             for name in ("box_flow_record", "box_motion_feed", "box_motion_insert", "box_motion_load",
                          "box_motion_print")}
    k.box_motion = load_extra("box_motion", "extras.vo_box_motion", stand_ins={
        "extras": extras, "extras.force_move": force_move, "extras.homing": homing, "chelper": chelper, **parts})
    slots = {"extras": extras, "extras.vo_box_motion": k.box_motion,
             "extras.vo_box_runout_continue": load_extra("box_runout_continue", "extras.vo_box_runout_continue")}
    slots["extras.vo_box_spool_roll"] = load_extra("box_spool_roll", "extras.vo_box_spool_roll", stand_ins=slots)
    k.box_spare_slots = load_extra("box_spare_slots", "extras.vo_box_spare_slots", stand_ins=slots)
    return k


class Completion:
    def __init__(self, reactor):
        self.reactor, self.done, self.result = reactor, False, None

    def test(self):
        return self.done

    def complete(self, result):
        self.done, self.result = True, result

    def wait(self, waketime=NEVER, waketime_result=None):
        self.reactor.run(waketime, lambda: self.done)
        return self.result if self.done else waketime_result


class Reactor:
    """Klipper's reactor on a clock that moves only while something waits."""
    NOW, NEVER = 0., NEVER

    def __init__(self):
        self.now, self.timers = 1000., []

    def monotonic(self):
        return self.now

    def completion(self):
        return Completion(self)

    def register_timer(self, callback, waketime=NEVER):
        timer = types.SimpleNamespace(callback=callback, waketime=waketime)
        self.timers.append(timer)
        return timer

    def update_timer(self, timer, waketime):
        timer.waketime = waketime

    def unregister_timer(self, timer):
        self.timers.remove(timer)

    def register_callback(self, callback, waketime=0.):
        completion = Completion(self)

        def run(eventtime):
            self.timers.remove(timer)
            completion.complete(callback(eventtime))
            return NEVER
        timer = self.register_timer(run, waketime)
        return completion

    def assert_no_pause(self):
        return contextlib.nullcontext()

    def run(self, waketime, done):
        # Time goes on, however short the wait.
        waketime = max(waketime, self.now + 1e-6)
        while not done():
            due = min(self.timers, key=lambda timer: timer.waketime, default=None)
            if due is None or due.waketime > waketime:
                assert waketime < NEVER, "waits on nothing"
                self.now = waketime
                break
            self.now = max(self.now, due.waketime)
            due.waketime = NEVER
            due.waketime = due.callback(self.now)

    def pause(self, waketime):
        self.run(waketime, lambda: False)
        return self.now


class Board:
    """A board: Klipper's MCU, and the steps of each motor on it, decoded from what Klipper sent."""

    def __init__(self, k, printer, index):
        self.k, self.printer, self.index, self.freq = k, printer, index, FREQ[index]
        self.oids, self.configs = 0, []
        self.dir, self.clock, self.late, self.stopped = {}, {}, [], set()
        # Each motor's step clocks, in order, and its position in steps after each.
        self.clocks, self.positions = {}, {}

    def get_name(self):
        return BOARDS[self.index]

    def get_printer(self):
        return self.printer

    def create_oid(self):
        self.oids += 1
        return self.oids - 1

    def register_config_callback(self, callback):
        self.configs.append(callback)

    def get_constants(self):
        return {"STEPPER_STEP_BOTH_EDGE": "1"}

    def add_config_cmd(self, cmd, is_init=False, on_restart=False):
        pass

    def lookup_command(self, msgformat, cq=None):
        tag = {"queue_step": QUEUE_STEP, "set_next_step_dir": SET_DIR,
               "reset_step_clock": RESET_CLOCK}[msgformat.split()[0]]
        return types.SimpleNamespace(get_command_tag=lambda: tag)

    def lookup_query_command(self, msgformat, respformat, oid=None, cq=None, is_async=False):
        # stepper_get_position, answered with where the motor is now.
        reactor = self.printer.reactor
        return types.SimpleNamespace(send=lambda data: {
            "pos": self.position(data[0], self.clock_now()), "#receive_time": reactor.now})

    def is_fileoutput(self):
        return False

    def estimated_print_time(self, eventtime):
        return eventtime - 990.

    def print_time_to_clock(self, print_time):
        return int(print_time * self.freq)

    def clock_to_print_time(self, clock):
        return clock / self.freq

    def seconds_to_clock(self, seconds):
        return int(seconds * self.freq)

    # What the board runs
    def receive(self):
        out = self.k.ffi.new("uint8_t[]", 1 << 16)
        data = b""
        while True:
            count = self.k.lib.host_take(self.index, out, 1 << 16)
            if not count:
                break
            data += bytes(out[0:count])
        values, value, first = [], 0, True
        for byte in data:
            # msgblock.c's variable length integers
            if first:
                value = byte & 0x7f
                if byte & 0x60 == 0x60:
                    value -= 0x80
            else:
                value = value << 7 | byte & 0x7f
            first = not byte & 0x80
            if first:
                values.append(value)
        now = self.clock_now()
        values = iter(values)
        for tag in values:
            oid = next(values)
            if tag == SET_DIR:
                self.dir[oid] = 1 if next(values) else -1
            elif tag == RESET_CLOCK:
                self.clock[oid] = next(values)
                self.stopped.discard(oid)
            else:
                interval, count, add = next(values) & 0xffffffff, next(values), next(values)
                if oid in self.stopped:
                    continue
                clock = self.clock.get(oid, 0)
                clocks, positions = self.clocks.setdefault(oid, []), self.positions.setdefault(oid, [0])
                for _ in range(count):
                    clock += interval
                    interval += add
                    if clock <= now:
                        self.late.append((oid, clock - now))
                    clocks.append(clock)
                    positions.append(positions[-1] + self.dir[oid])
                self.clock[oid] = clock

    def position(self, oid, clock=math.inf):
        """The motor's position in steps at CLOCK, or once everything sent has run."""
        return self.positions.get(oid, [0])[bisect.bisect_right(self.clocks.get(oid, []), clock)]

    def clock_now(self):
        return self.print_time_to_clock(self.estimated_print_time(self.printer.reactor.now))

    def stop(self, oid):
        """An endstop stops the motor now. The steps still queued never run, nor do any before its clock is reset."""
        self.stopped.add(oid)
        ran = bisect.bisect_right(self.clocks[oid], self.clock_now())
        del self.clocks[oid][ran:], self.positions[oid][ran + 1:]


class Endstop:
    """The Box MCU's endstop, which reads the filament where the slot's motor has it."""

    def __init__(self, printer, stepper, position):
        self.printer, self.stepper, self.at = printer, stepper, position

    def get_steppers(self):
        return [self.stepper]

    def endstop_sync_reset(self):
        pass

    def get_endstops(self):
        return [(self, "b_endstop")]

    def home_start(self, print_time, sample_time, sample_count, rest_time, triggered=True):
        reactor, board = self.printer.reactor, self.stepper.get_mcu()
        self.trigger, self.completion = 0., reactor.completion()

        def poll(eventtime):
            now = board.estimated_print_time(eventtime)
            if now >= print_time and self.printer.turned(self.stepper) <= self.at:
                self.trigger = now
                board.stop(self.stepper.get_oid())
                self.completion.complete(True)
                return NEVER
            return eventtime + .001
        self.timer = reactor.register_timer(poll, reactor.now)
        return self.completion

    def home_wait(self, home_end_time):
        self.completion.wait(home_end_time + 990.)
        self.printer.reactor.unregister_timer(self.timer)
        self.stepper.note_homing_end()
        return self.trigger


class Config:
    def __init__(self, printer, name, values=()):
        self.printer, self.name, self.values = printer, name, dict(values)

    def get_printer(self):
        return self.printer

    def get_name(self):
        return self.name

    def get(self, key, default=None, **limits):
        return self.values.get(key, default)

    getfloat = get


class Enable:
    def __init__(self, on):
        self.on, self.events = on, []

    def is_motor_enabled(self):
        return self.on

    def motor_enable(self, print_time):
        self.on = True
        self.events.append(("on", print_time))

    def motor_disable(self, print_time):
        self.on = False
        self.events.append(("off", print_time))


class Printer:
    command_error = CommandError

    def __init__(self, k, extruder_on=True):
        self.k, self.reactor, self.shutdown = k, Reactor(), False
        self.boards = [Board(k, self, index) for index in range(len(BOARDS))]
        self.enables = {"extruder": Enable(extruder_on), "slot1": Enable(True)}
        self.objects = {
            **{board.get_name(): board for board in self.boards},
            "gcode": types.SimpleNamespace(Coord=lambda *args: args, register_command=lambda *args, **kwargs: None),
            "stepper_enable": types.SimpleNamespace(lookup_enable=self.enables.get),
            k.box_motion.TOOLHEAD_SENSOR: types.SimpleNamespace(
                runout_helper=types.SimpleNamespace(sensor_enabled=True)),
            "box_extras": types.SimpleNamespace(b_endstop_timer=self.reactor.register_timer(lambda e: NEVER)),
        }
        self.queuing = self.load_object(Config(self, "printer"), "motion_queuing")
        generate = self.queuing.steppersyncmgr_gen_steps

        def generated(*args):
            result = generate(*args)
            for board in self.boards:
                board.receive()
            return result
        self.queuing.steppersyncmgr_gen_steps = generated
        with mock.patch.dict("sys.modules", k.modules):
            self.toolhead = self.objects["toolhead"] = k.toolhead.ToolHead(Config(self, "printer", {
                "max_velocity": 600., "max_accel": 20000., "minimum_cruise_ratio": .5, "square_corner_velocity": 5.,
                "kinematics": "none"}))
        self.slot = self.motor("slot1", 2, SLOT_ROTATION, k.lib.cartesian_stepper_alloc(b"x"))
        self.slot.set_trapq(k.lib.trapq_alloc())
        # Klipper's own extruder, with pressure advance, without its heater
        extruder = self.extruder = self.objects["extruder"] = object.__new__(k.extruder.PrinterExtruder)
        extruder.name, extruder.trapq = "extruder", self.queuing.allocate_trapq()
        extruder.trapq_append, extruder.last_position = self.queuing.lookup_trapq_append(), 0.
        extruder.heater = types.SimpleNamespace(can_extrude=True)
        extruder.max_e_dist, extruder.max_e_velocity, extruder.max_e_accel = 400., 60., 5000.
        extruder.instant_corner_v = 1.
        sk = k.lib.extruder_stepper_alloc()
        k.lib.extruder_set_pressure_advance(sk, 0., .04, .04)
        extruder.extruder_stepper = types.SimpleNamespace(stepper=self.motor("extruder", 1, EXTRUDER_ROTATION, sk))
        self.drive = extruder.extruder_stepper.stepper
        self.drive.set_trapq(extruder.trapq)
        self.toolhead.set_extruder(extruder, 0.)
        self.queuing.check_step_generation_scan_windows()
        for index, board in enumerate(self.boards):
            self.queuing.setup_mcu_movequeue(board, k.ffi.cast("struct serialqueue *", index), 1000)
            for config in board.configs:
                config()
        self.motion = k.box_motion.SlotMotion(self, self.queuing)
        self.box = types.SimpleNamespace(stepper=self.slot, extruder_stepper=None)
        self.objects["box_stepper slot1"] = self.box
        self.motion.hardware.find()

    def motor(self, name, board, rotation, sk):
        pin = {"chip": self.boards[board], "pin": "PA1", "invert": 0}
        stepper = self.k.stepper.MCU_stepper(Config(self, name), pin, pin, rotation, 200 * 16)
        stepper.set_stepper_kinematics(sk)
        return stepper

    def get_reactor(self):
        return self.reactor

    def is_shutdown(self):
        return self.shutdown

    def invoke_shutdown(self, msg, details=None):
        raise AssertionError((msg, details))

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def lookup_objects(self, module=None):
        return [(name, obj) for name, obj in self.objects.items() if name.split()[0] == module]

    def load_object(self, config, name):
        if name not in self.objects:
            self.objects[name] = self.k.motion_queuing.load_config(config)
        return self.objects[name]

    def register_event_handler(self, event, handler):
        pass

    def send_event(self, event, *params):
        pass

    # What the motors did
    def travel(self, stepper):
        """mm STEPPER has turned once everything sent has run."""
        return stepper.get_mcu().position(stepper.get_oid()) * stepper.get_step_dist()

    def turned(self, stepper):
        """mm STEPPER has turned now."""
        board = stepper.get_mcu()
        return board.position(stepper.get_oid(), board.clock_now()) * stepper.get_step_dist()

    def extrude(self, distance, speed):
        position = self.toolhead.get_position()
        position[3] += distance
        self.toolhead.move(position, speed)
        self.toolhead.wait_moves()


@unittest.skipUnless(CC and cffi, "needs a C compiler and cffi")
class BoxPullTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.k = build()

    def printer(self, **kwargs):
        printer = Printer(self.k, **kwargs)
        # The cutter's pull-back, before every unload's pull.
        printer.extrude(20., 5.)
        printer.extrude(-4., 30.)
        self.before = printer.travel(printer.drive), printer.travel(printer.slot)
        self.assertAlmostEqual(self.before[0], 16., delta=.01)
        return printer

    def pulled(self, printer):
        """mm each motor has pulled back, once everything sent has run."""
        return self.before[0] - printer.travel(printer.drive), self.before[1] - printer.travel(printer.slot)

    def clears_after(self, printer, distance):
        return lambda: self.before[0] - printer.turned(printer.drive) >= distance

    def assert_steps_agree(self, printer):
        """The boards ran the steps Klipper counts, each sent before it was due."""
        for stepper in (printer.drive, printer.slot):
            self.assertEqual(stepper.get_mcu_position(), stepper.get_mcu().position(stepper.get_oid()),
                             stepper.get_name())
            self.assertEqual(stepper.get_mcu().late, [])

    def assert_extruder_back(self, printer, handed):
        self.assertEqual((printer.drive.get_trapq(), printer.drive.get_stepper_kinematics()), handed)
        self.assertEqual(printer.toolhead.get_position()[3], 16.)
        self.assertEqual(printer.extruder.last_position, 16.)
        self.assertEqual(printer.drive.get_commanded_position(), 16.)

    def handed(self, stepper):
        return stepper.get_trapq(), stepper.get_stepper_kinematics()

    def test_the_pull_ends_as_the_sensor_clears_and_the_hub_home_and_park_are_exact(self) -> None:
        for clears, extruder_on in ((36., True), (62., False), (62.37, True), (2., True)):
            with self.subTest(clears=clears, extruder_on=extruder_on):
                printer = self.printer(extruder_on=extruder_on)
                extruder, slot = self.handed(printer.drive), self.handed(printer.slot)
                with printer.motion.borrow(1) as rail:
                    result = rail.pull(LIMIT, SPEED, ACCEL, self.clears_after(printer, clears))
                    sent = printer.slot.get_mcu().clocks[printer.slot.get_oid()][-1]
                    self.assert_extruder_back(printer, extruder)
                    drive, turned = self.pulled(printer)
                    self.assertTrue(result.cleared)
                    self.assertAlmostEqual(result.cleared_at, clears, delta=SPEED * .011)
                    self.assertTrue(clears <= drive <= clears + TAIL, drive)
                    self.assertAlmostEqual(result.pulled, drive, delta=1e-6)
                    self.assertAlmostEqual(result.slot_moved, -turned, delta=1e-6)
                    self.assertAlmostEqual(turned, drive, delta=.01)
                    self.assertAlmostEqual(rail.pos, -turned, delta=1e-6)
                    self.assert_steps_agree(printer)

                    # Back to the hub, whose sensor clears 200 mm on: the home counts from where the pull ended.
                    printer.box.b_endstop = Endstop(printer, printer.slot, -200.)
                    home = rail.home("hub", -1500., 100., 50.)
                    clocks = printer.slot.get_mcu().clocks[printer.slot.get_oid()]
                    first = clocks[bisect.bisect_right(clocks, sent)]
                    self.assertLess((first - sent) / FREQ[2], .5)
                    self.assertTrue(home.triggered)
                    self.assertAlmostEqual(home.moved, turned - 200., delta=.11)
                    rail.move(-260., 150., 100.)
                self.assertAlmostEqual(printer.travel(printer.slot), home.moved - turned - 260., delta=.02)
                self.assertEqual(self.pulled(printer)[0], drive)
                self.assert_steps_agree(printer)
                self.assertEqual(self.handed(printer.slot), slot)

                # The next extruder move is Klipper's, from its own position.
                printer.extrude(10., 5.)
                self.assertAlmostEqual(self.pulled(printer)[0], drive - 10., delta=.01)
                self.assert_steps_agree(printer)

    def test_filament_that_never_clears_stops_at_the_limit(self) -> None:
        printer = self.printer()
        extruder, slot = self.handed(printer.drive), self.handed(printer.slot)
        with printer.motion.borrow(1) as rail:
            result = rail.pull(LIMIT, SPEED, ACCEL, lambda: False)
            # Over before it's reported, so the sensor's last word counts.
            self.assertAlmostEqual(self.before[0] - printer.turned(printer.drive), LIMIT, delta=.01)
            rail.switch_off()
        self.assertFalse(result.cleared)
        self.assertIsNone(result.cleared_at)
        for pulled in self.pulled(printer):
            self.assertAlmostEqual(pulled, LIMIT, delta=.01)
        self.assertAlmostEqual(result.pulled, LIMIT, delta=.01)
        self.assert_steps_agree(printer)
        self.assert_extruder_back(printer, extruder)
        self.assertEqual(self.handed(printer.slot), slot)
        self.assertEqual([event for event, _time in printer.enables["slot1"].events], ["on", "off"])

    def test_filament_that_clears_in_the_last_steps_counts(self) -> None:
        printer = self.printer()
        with printer.motion.borrow(1) as rail:
            result = rail.pull(LIMIT, SPEED, ACCEL, self.clears_after(printer, LIMIT - .2))
        self.assertTrue(result.cleared)
        self.assertAlmostEqual(result.pulled, LIMIT, delta=.01)

    def test_a_shutdown_partway_gives_both_motors_back(self) -> None:
        printer = self.printer()
        extruder, slot = self.handed(printer.drive), self.handed(printer.slot)

        def shut_down(eventtime):
            printer.shutdown = True
            printer.queuing._handle_shutdown()
            return NEVER
        with self.assertRaisesRegex(CommandError, "Klipper shut down"):
            with printer.motion.borrow(1) as rail:
                printer.reactor.register_timer(shut_down, printer.reactor.now + 1.5)
                rail.pull(LIMIT, SPEED, ACCEL, lambda: False)
        self.assert_extruder_back(printer, extruder)
        self.assertEqual(self.handed(printer.slot), slot)
        self.assertTrue(printer.objects[self.k.box_motion.TOOLHEAD_SENSOR].runout_helper.sensor_enabled)
        self.assertFalse(printer.motion.queue.busy())

    # ------------------------------------------------- ejects during a print
    def ejecting(self):
        """A printing print whose filament is in another slot, with slot 1's eject asked for."""
        printer = self.printer()
        variables = {"slot1": 1, "value_t0": "slot0", "slot_sync": "slot0", "last_load_slot": "slot0"}

        def save(gcmd):
            variables[gcmd["VARIABLE"]] = gcmd["VALUE"]
        gcode = printer.objects["gcode"]
        gcode.create_gcode_command = lambda command, line, params: params
        gcode.respond_info = lambda message: None
        printer.box.r_endstop_state = 0
        printer.objects.update({
            "save_variables": types.SimpleNamespace(allVariables=variables, cmd_SAVE_VARIABLE=save),
            "print_stats": types.SimpleNamespace(get_status=lambda eventtime: {"state": "printing"}),
            "box_extras": types.SimpleNamespace(b_endstop_state=0),
            "vo_box_motion": types.SimpleNamespace(
                motion=printer.motion, inserts=None, feed=types.SimpleNamespace(armed=("mcu_box1", 0)),
                engine=types.SimpleNamespace(flow=None, tool_change=False))})
        spare = self.k.box_spare_slots.load_config(Config(printer, "vo_box_spare_slots"))
        spare._connect()
        spare._ready()
        spare.file_tools = {0}
        spare.cmd_VO_BOX_SLOT_EJECT(types.SimpleNamespace(
            get_int=lambda name, **limits: 1, error=CommandError, respond_info=lambda message: None))
        return printer, spare

    def print_for(self, printer, seconds):
        """Extrude in short moves without waiting for them, as a print does."""
        end = printer.reactor.now + seconds
        while printer.reactor.now < end:
            position = printer.toolhead.get_position()
            position[3] += .5
            printer.toolhead.move(position, 5.)

    def longest_gap(self, printer, first, last):
        """The longest time between two of the slot's steps from FIRST to LAST mm into its eject, s."""
        board, oid = printer.slot.get_mcu(), printer.slot.get_oid()
        steps = [round(mm / printer.slot.get_step_dist()) for mm in (first, last)]
        clocks = board.clocks[oid][steps[0]:steps[1]]
        return max(after - before for before, after in zip(clocks, clocks[1:])) / FREQ[2]

    def test_an_eject_during_a_print_pulls_in_one_run_until_the_inlet_clears(self) -> None:
        printer, spare = self.ejecting()
        while printer.turned(printer.slot) > -800.:
            self.print_for(printer, .1)
        printer.box.r_endstop_state = 1
        self.print_for(printer, 8.)
        self.assertEqual((spare.active, spare.ejects), ({}, {}))
        pulled = -printer.travel(printer.slot)
        self.assertTrue(850. < pulled < 1130., pulled)
        # At 100 mm/s throughout, but for the start and the stop.
        self.assertLess(self.longest_gap(printer, 100., pulled - 20.), 1.2 * printer.slot.get_step_dist() / 100.)
        printer.toolhead.wait_moves()
        self.assert_steps_agree(printer)

    def test_a_probe_waits_only_for_what_an_eject_has_queued(self) -> None:
        printer, spare = self.ejecting()
        printer.reactor.pause(printer.reactor.now + 5.)
        self.assertLess(printer.turned(printer.slot), -100.)
        asked = printer.reactor.now
        # Klipper's homing move sends this event, then flushes, and flushes again with the nozzle on the bed.
        spare._homing_begin(types.SimpleNamespace(toolhead=printer.toolhead))
        printer.toolhead.flush_step_generation()
        self.assertLess(printer.reactor.now - asked, 3.2)
        printer.reactor.pause(printer.reactor.now + .5)
        stopped = printer.turned(printer.slot)
        self.assertAlmostEqual(stopped, printer.travel(printer.slot))
        touched = printer.reactor.now
        printer.toolhead.flush_step_generation()
        self.assertLess(printer.reactor.now - touched, .01)
        spare._homing_end(types.SimpleNamespace(toolhead=printer.toolhead))
        printer.reactor.pause(printer.reactor.now + 4.)
        self.assertAlmostEqual(printer.turned(printer.slot), stopped)
        printer.reactor.pause(printer.reactor.now + 6.)
        self.assertLess(printer.turned(printer.slot), stopped - 100.)
        self.assertEqual(printer.slot.get_mcu().late, [])


if __name__ == "__main__":
    unittest.main()
