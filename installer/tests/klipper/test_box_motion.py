"""vo_box_motion: Valve Oil's Box slot moves and its one table of motion settings.

The homes run Klipper's own HomingMove (klipper/klippy/extras/homing.py) against a fake Box MCU endstop that stops the
slot's motor where its filament reaches or leaves the sensor, so a stop, a miss, and the slot's position afterwards are
what Klipper's homing code makes of them. A slot's motor moves its filament only through Valve Oil's own trapq here,
whose moves the fake MCU steps as Klipper would."""
from __future__ import annotations

import ast
import math
import types
import unittest

from installer.tests.helpers import load_source
from installer.tests.klipper_fakes import KLIPPY, NEVER, CommandError, load_extra

STEP_DIST = .01
# Where each sensor sits along the filament path, in mm from the slot's inlet sensor.
HUB_AT, TOOLHEAD_AT = 300., 1100.
PROFILES = {"max4": (950, 240), "plus5": (820, 280), "smart5": (610, 250), "q2": (660, 350)}


# ------------------------------------------------------------------ Klipper's C helpers
class Move:
    def __init__(self, start, accel_t, cruise_t, decel_t, start_pos, axis_r, start_v, cruise_v, accel):
        self.start, self.accel_t, self.cruise_t, self.decel_t = start, accel_t, cruise_t, decel_t
        self.start_pos, self.axis_r, self.start_v, self.cruise_v, self.accel = start_pos, axis_r, start_v, cruise_v, accel

    def end(self):
        return self.start + self.accel_t + self.cruise_t + self.decel_t

    def position(self, t):
        t = min(max(t - self.start, 0.), self.accel_t + self.cruise_t + self.decel_t)
        a = min(t, self.accel_t)
        d = self.start_v * a + .5 * self.accel * a * a
        c = min(max(t - self.accel_t, 0.), self.cruise_t)
        d += self.cruise_v * c
        e = max(t - self.accel_t - self.cruise_t, 0.)
        d += self.cruise_v * e - .5 * self.accel * e * e
        return self.start_pos + self.axis_r * d


def position_in(moves, hold, t):
    pos = hold
    for move in moves:
        if t < move.start:
            break
        pos = move.position(t)
    return pos


class Trapq:
    def __init__(self):
        self.moves, self.hold = [], None

    def position(self, t):
        return position_in(self.moves, self.hold, t)


class Ffi:
    NULL = None

    def gc(self, obj, free):
        return obj

    def cartesian_stepper_alloc(self, axis):
        return "valve-oil-sk"

    def free(self, obj):
        pass

    def trapq_append(self, trapq, start, accel_t, cruise_t, decel_t, x, y, z, ax, ay, az, start_v, cruise_v, accel):
        trapq.moves.append(Move(start, accel_t, cruise_t, decel_t, x, ax, start_v, cruise_v, accel))


# ------------------------------------------------------------------ the printer
class Completion:
    def __init__(self, reactor):
        self.reactor, self.done, self.result = reactor, False, None

    def test(self):
        return self.done

    def complete(self, result):
        self.done, self.result = True, result

    def wait(self, waketime=NEVER, waketime_result=None):
        # Another move's turn runs here, as the reactor would run it.
        while not self.done and self.reactor.others:
            self.reactor.others.pop(0)()
        return self.result if self.done else waketime_result


class Reactor:
    NOW, NEVER = 0., NEVER

    def __init__(self):
        self.now = 100.
        self.others = []

    def monotonic(self):
        return self.now

    def pause(self, waketime):
        self.now = max(self.now, waketime)
        return self.now

    def completion(self):
        return Completion(self)

    def register_timer(self, callback, waketime=NEVER):
        """The loaded slot's feed check (test_box_motion_feed) and the nozzle's after a failed flow
        (test_box_nozzle_off), which these tests don't run."""
        return types.SimpleNamespace(running=False, started=0)

    def update_timer(self, timer, waketime):
        timer.running = waketime < NEVER
        timer.started += timer.running


class Machine:
    """The Box's motors and sensors, and Klipper's motion queuing as the slot moves see it: steps are generated as the
    toolhead flushes, and a drip stops where an armed endstop fires."""

    def __init__(self, printer):
        self.printer = printer
        self.steppers, self.armed, self.activity = [], [], []
        self.min_time = 0.

    # motion_queuing
    def allocate_trapq(self):
        return Trapq()

    def lookup_trapq_append(self):
        return Ffi().trapq_append

    def note_mcu_movequeue_activity(self, mq_time, is_step_gen=True):
        self.activity.append(mq_time)

    def calc_step_gen_restart(self, est_print_time):
        return self.min_time

    def wipe_trapq(self, trapq):
        if trapq.moves:
            last = max(s.gen_time for s in self.steppers if s.trapq is trapq) if any(
                s.trapq is trapq for s in self.steppers) else trapq.moves[-1].end()
            trapq.hold = trapq.position(last)
        trapq.moves = []

    def drip_update_time(self, start, end, completion):
        stepper = next(s for s in self.steppers if s.trapq is not None and isinstance(s.trapq, Trapq)
                       and s.trapq.moves)
        stepper.generate(start)
        stop = end
        for endstop in list(self.armed):
            fires = lambda t, e=endstop: e.pin(stepper, stepper.trapq.position(t)) == e.want
            if fires(start):
                found = start
            elif not fires(end):
                continue
            else:
                low, high = start, end
                for _ in range(60):
                    mid = (low + high) / 2.
                    low, high = (low, mid) if fires(mid) else (mid, high)
                found = high
            if found <= stop:
                stop = found
                endstop.trigger_time = found
                endstop.completion.complete(True)
        stepper.generate(stop)
        self.min_time = max(self.min_time, stop)

    # the toolhead's step generation
    def generate(self, upto):
        for stepper in self.steppers:
            if isinstance(stepper.trapq, Trapq):
                stepper.generate(upto)


class Filament:
    """A slot's filament: its tip, in mm from the slot's inlet sensor, follows the slot motor while the drive holds it."""

    def __init__(self, tip, grip=True):
        self.tip, self.grip = tip, grip


class Stepper:
    """A Box slot's Klipper MCU_stepper, stepping by STEP_DIST."""

    def __init__(self, machine, name, mcu, filament):
        self.machine, self.name, self.mcu, self.filament = machine, name, mcu, filament
        self.trapq, self.sk = "qidi-tq-" + name, "qidi-sk"
        self.coord, self.mm, self.offset, self.gen_time = 0., 0., 0., 0.
        self.history, self.homing_ends = [], []
        machine.steppers.append(self)

    def get_name(self):
        return self.name

    def get_mcu(self):
        return self.mcu

    def get_trapq(self):
        return self.trapq

    def set_trapq(self, trapq):
        old, self.trapq = self.trapq, trapq
        return old

    def get_stepper_kinematics(self):
        return self.sk

    def set_stepper_kinematics(self, sk):
        old, self.sk = self.sk, sk
        return old

    def set_position(self, coord):
        self.coord = coord[0]
        self.offset = self.mm - self.coord

    def get_commanded_position(self):
        return self.coord

    def get_step_dist(self):
        return STEP_DIST

    def calc_position_from_coord(self, coord):
        return coord[0]

    def get_mcu_position(self, cmd_pos=None):
        return int(round(((self.coord if cmd_pos is None else cmd_pos) + self.offset) / STEP_DIST))

    def get_past_mcu_position(self, print_time):
        coord = self.coord
        for start, end, moves, hold in reversed(self.history):
            if print_time >= start:
                coord = position_in(moves, hold, min(print_time, end))
                break
        return int(round((coord + self.offset) / STEP_DIST))

    def mcu_to_commanded_position(self, mcu_pos):
        return mcu_pos * STEP_DIST - self.offset

    def note_homing_end(self):
        self.homing_ends.append(self.machine.printer.reactor.now)

    def generate(self, upto):
        trapq = self.trapq
        if upto <= self.gen_time or not trapq.moves:
            self.gen_time = max(self.gen_time, upto)
            return
        coord = trapq.position(upto)
        if coord is None:
            return
        self.history.append((self.gen_time, upto, list(trapq.moves), trapq.hold))
        delta = coord - self.coord
        self.coord, self.mm, self.gen_time = coord, self.mm + delta, upto
        if self.filament is not None and self.filament.grip:
            self.filament.tip += delta


class BoxMcu:
    """A Box MCU on the Valve Oil Box firmware: its feed commands go to LOG."""

    def __init__(self, reactor, name, log):
        self.reactor, self.name, self.log = reactor, name, log

    def get_name(self):
        return self.name

    def estimated_print_time(self, eventtime):
        return eventtime

    def get_status(self, eventtime=None):
        return {"mcu_version": "02.03.01.21-valve-oil.5"}

    def try_lookup_command(self, msgformat):
        return Command(self.log, msgformat.split()[0])

    def register_response(self, callback, name, oid=None):
        pass


class McuEndstop:
    """The Box MCU's MCU_endstop for one sensor: it reads 0 with filament at the sensor. The hub's and the toolhead's read
    a pin, 0 from Klipper's start, which follows the sensor only while box_extras' timer for it, `relay`, runs."""

    def __init__(self, machine, name, detects, relayed=False):
        self.machine, self.name, self.detects = machine, name, detects
        self.relay = types.SimpleNamespace(running=False, started=0) if relayed else None
        self.steppers, self.starts, self.timeout = [], [], False
        self.trigger_time = 0.

    def add_stepper(self, stepper):
        self.steppers.append(stepper)

    def get_steppers(self):
        return list(self.steppers)

    def endstop_sync_reset(self):
        pass

    def pin(self, moving, coord):
        tips = {s.name: s.filament.tip for s in self.machine.steppers if s.filament is not None}
        if moving.filament is not None and moving.filament.grip:
            tips[moving.name] = moving.filament.tip + coord - moving.coord
        if self.relay is not None and not self.relay.running:
            return 0
        return 0 if self.detects(tips) else 1

    def home_start(self, print_time, sample_time, sample_count, rest_time, triggered=True):
        self.starts.append((print_time, triggered))
        self.want, self.trigger_time = int(triggered), 0.
        self.completion = Completion(self.machine.printer.reactor)
        self.machine.armed.append(self)
        return self.completion

    def home_wait(self, home_end_time):
        self.machine.armed.remove(self)
        for stepper in self.steppers:
            stepper.note_homing_end()
        if self.timeout:
            raise CommandError("Communication timeout during homing")
        return self.trigger_time


class BoxEndstop:
    """QIDI's box_extras.BoxEndstop: get_endstops() gives Klipper's (MCU_endstop, name) pairs."""

    def __init__(self, mcu_endstop):
        self.mcu_endstop = mcu_endstop

    def get_endstops(self):
        return [(self.mcu_endstop, self.mcu_endstop.name)]


class Command:
    def __init__(self, log, name):
        self.log, self.name = log, name

    def send(self, data=(), minclock=0, reqclock=0):
        self.log.append((self.name, list(data)))


class ExtruderStepper:
    def __init__(self, stepper):
        self.stepper, self.calls = stepper, []

    def sync_to_extruder(self, name):
        self.calls.append(name)
        self.stepper.set_trapq("extruder-tq" if name else None)


class BoxStepper:
    def __init__(self, stepper):
        self.stepper = stepper
        self.extruder_stepper = ExtruderStepper(stepper)


class Enable:
    def __init__(self):
        self.enabled, self.events = False, []

    def is_motor_enabled(self):
        return self.enabled

    def motor_enable(self, print_time):
        self.enabled = True
        self.events.append(("on", print_time))

    def motor_disable(self, print_time):
        self.enabled = False
        self.events.append(("off", print_time))


class StepperEnable:
    def __init__(self):
        self.lines = {}

    def lookup_enable(self, name):
        return self.lines.setdefault(name, Enable())


class Toolhead:
    def __init__(self, printer):
        self.printer, self.print_time = printer, 0.
        self.last_flush_time = self.min_restart_time = 0.

    def get_last_move_time(self):
        self.print_time = max(self.print_time, self.printer.machine.min_time, self.printer.reactor.now + .1)
        return self.print_time

    def dwell(self, delay):
        self.print_time = self.get_last_move_time() + max(0., delay)

    def flush_step_generation(self):
        self.printer.machine.generate(self.print_time)

    def wait_moves(self):
        self.flush_step_generation()
        self.printer.reactor.now = max(self.printer.reactor.now, self.print_time)


class GCodeCommand:
    def __init__(self, params, responses):
        self.params, self.responses = params, responses

    def get_command_parameters(self):
        return self.params

    def error(self, message):
        return CommandError(message)

    def get(self, name, default=None):
        return self.params.get(name, default)

    def get_int(self, name, default=None, minval=None, maxval=None):
        if name not in self.params:
            return default
        try:
            value = int(self.params[name])
        except ValueError:
            raise CommandError("Unable to parse '%s' as a int" % self.params[name])
        if (minval is not None and value < minval) or (maxval is not None and value > maxval):
            raise CommandError("%s out of range" % name)
        return value

    def respond_info(self, message):
        self.responses.append(message)


class GCode:
    def __init__(self):
        self.commands, self.responses = {}, []

    def register_command(self, name, handler, desc=None):
        self.commands[name] = handler

    def create_gcode_command(self, command, line, params):
        return GCodeCommand(params, self.responses)

    def respond_info(self, message):
        self.responses.append(message)

    def run(self, command, **params):
        self.commands[command](GCodeCommand({k: str(v) for k, v in params.items()}, self.responses))


class SaveVariables:
    def __init__(self, variables=None):
        self.allVariables = dict(variables or {})

    def cmd_SAVE_VARIABLE(self, gcmd):
        variables = dict(self.allVariables)
        variables[gcmd.get("VARIABLE")] = ast.literal_eval(gcmd.get("VALUE"))
        self.allVariables = variables


class Section:
    def __init__(self, options):
        self.options = options

    def getint(self, option, default=None, minval=None):
        return int(self.options.get(option, default))


class Config:
    def __init__(self, printer, profile):
        self.printer, self.profile = printer, profile

    def get_printer(self):
        return self.printer

    def has_section(self, name):
        return name == "gcode_macro _vo_printer" and self.profile is not None

    def getsection(self, name):
        return Section(self.profile)


class Printer:
    """A Box of eight slots on two Box MCUs, with the hub and toolhead endstops on the second, as config/box.cfg has it.
    FILAMENT maps each slot to where its filament tip is, in mm past its inlet sensor."""

    command_error = CommandError

    def __init__(self, filament, profile="plus5", variables=None):
        self.reactor = Reactor()
        self.machine = Machine(self)
        self.gcode = GCode()
        self.handlers, self.events = {}, []
        self.feed_log = []
        mcus = [BoxMcu(self.reactor, "mcu_box1", self.feed_log), BoxMcu(self.reactor, "mcu_box2", self.feed_log)]
        self.filament = {slot: Filament(tip) for slot, tip in filament.items()}
        self.box = {}
        hub = McuEndstop(self.machine, "b_endstop", lambda tips: any(tip >= HUB_AT for tip in tips.values()),
                         relayed=True)
        toolhead = McuEndstop(self.machine, "e_endstop",
                              lambda tips: any(tip >= TOOLHEAD_AT for tip in tips.values()), relayed=True)
        self.endstops = {"hub": hub, "toolhead": toolhead}
        for slot in range(8):
            stepper = Stepper(self.machine, "slot%d" % slot, mcus[slot // 4], self.filament.get(slot))
            inlet = McuEndstop(self.machine, "slot%d_runout" % slot,
                               lambda tips, name=stepper.name: tips.get(name, -1.) > 0.)
            for endstop in (hub, toolhead, inlet):
                endstop.add_stepper(stepper)
            box = BoxStepper(stepper)
            box.b_endstop, box.e_endstop, box.r_endstop = BoxEndstop(hub), BoxEndstop(toolhead), BoxEndstop(inlet)
            self.endstops["inlet%d" % slot] = inlet
            self.box[slot] = box
        self.autofeed = types.SimpleNamespace(bind_stepper="slot-1", active_slot=None, _dev_by_mcu={
            mcu: {"oid": 22 + n, "cmd_mcb_abort": Command(self.feed_log, "mcb_auto_abort"),
                  "cmd_set_limit_a": Command(self.feed_log, "set_limit_a")} for n, mcu in enumerate(mcus)})
        self.sensor = types.SimpleNamespace(runout_helper=types.SimpleNamespace(sensor_enabled=True))
        self.endpoints = {}
        self.objects = {
            "webhooks": types.SimpleNamespace(register_endpoint=self.endpoints.__setitem__),
            "gcode": self.gcode, "toolhead": Toolhead(self), "stepper_enable": StepperEnable(),
            "save_variables": SaveVariables(variables), "motion_queuing": self.machine,
            "box_extras": types.SimpleNamespace(b_endstop_timer=hub.relay, e_endstop_timer=toolhead.relay),
            "box_autofeed": self.autofeed, "extruder": types.SimpleNamespace(
                get_trapq=lambda: "extruder-tq", get_status=lambda eventtime: {"target": 0.},
                get_heater=lambda nozzle=types.SimpleNamespace(set_temp=lambda temp: None): nozzle),
            "filament_switch_sensor filament_switch_sensor": self.sensor,
            **{"box_stepper slot%d" % slot: box for slot, box in self.box.items()},
        }
        self.config = Config(self, None if profile is None else {
            "variable_box_fast_length": str(PROFILES[profile][0]),
            "variable_box_approach_length": str(PROFILES[profile][1])})

    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def lookup_objects(self, module):
        return [(name, obj) for name, obj in self.objects.items() if name.split()[0] == module]

    def load_object(self, config, name):
        return self.objects[name]

    def register_event_handler(self, event, handler):
        self.handlers.setdefault(event, []).append(handler)

    def send_event(self, event, *params):
        self.events.append(event)
        return [handler(*params) for handler in self.handlers.get(event, [])]

    def stepper(self, slot):
        return self.box[slot].stepper

    def variables(self):
        return self.objects["save_variables"].allVariables


HOMING = load_source("vo_test_klippy_homing_box_motion", KLIPPY / "extras/homing.py")
FORCE_MOVE = load_source("vo_test_klippy_force_move_box_motion", KLIPPY / "extras/force_move.py",
                         stand_ins={"chelper": types.ModuleType("chelper")})


def load_module():
    extras = types.ModuleType("extras")
    extras.__path__ = []
    chelper = types.ModuleType("chelper")
    chelper.get_ffi = lambda: (Ffi(), Ffi())
    # Its parts, which it imports from beside it as Klipper installs them.
    parts = {f"extras.vo_{name}": load_extra(name, f"extras.vo_{name}")
             for name in ("box_flow_record", "box_motion_feed", "box_motion_insert", "box_motion_load",
                          "box_motion_print")}
    return load_extra("box_motion", "extras.vo_box_motion", stand_ins={
        "extras": extras, "extras.force_move": FORCE_MOVE, "extras.homing": HOMING, "chelper": chelper, **parts})


MODULE = load_module()


def start(filament=None, **kwargs):
    printer = Printer({1: 50.} if filament is None else filament, **kwargs)
    motion = MODULE.BoxMotion(printer.config)
    printer.objects["vo_box_motion"] = motion
    printer.send_event("klippy:ready")
    return printer, motion


# ------------------------------------------------------------------ primitives
class SlotHomeTests(unittest.TestCase):
    """A home stops the slot on the Box MCU within a step of its sensor changing (design D3), so a park or approach
    measured from the sensor is exact; box_slot_jog's polling overshot by up to a 40 mm piece."""

    def assert_handed_back(self, printer, slot):
        stepper = printer.stepper(slot)
        self.assertEqual((stepper.get_trapq(), stepper.get_stepper_kinematics()), ("qidi-tq-slot%d" % slot, "qidi-sk"))
        self.assertFalse(printer.objects["stepper_enable"].lookup_enable(stepper.name).enabled)
        self.assertTrue(printer.sensor.runout_helper.sensor_enabled)

    def test_a_home_stops_on_each_sensor(self):
        # (filament tip, sensor, distance, where the tip stops): forward to the hub and to the toolhead feed sensor,
        # and back until the hub and the inlet clear.
        cases = ((50., "hub", 3000., HUB_AT), (HUB_AT + 10., "toolhead", 1000., TOOLHEAD_AT),
                 (TOOLHEAD_AT + 20., "hub", -1500., HUB_AT), (HUB_AT - 40., "inlet", -3000., 0.))
        for tip, sensor, distance, stop in cases:
            with self.subTest(sensor=sensor, distance=distance):
                printer, motion = start({1: tip})
                result = motion.motion.home(1, sensor, distance, 85., 50.)
                self.assertTrue(result.triggered)
                self.assertAlmostEqual(printer.filament[1].tip, stop, delta=2 * STEP_DIST)
                self.assertAlmostEqual(result.moved, stop - tip, delta=2 * STEP_DIST)
                endstop = printer.endstops[sensor if sensor != "inlet" else "inlet1"]
                # Klipper's triggered state is the sensor clear: a home toward filament waits for the untriggered pin.
                self.assertEqual([triggered for _time, triggered in endstop.starts], [distance < 0])
                self.assertEqual(printer.events, ["klippy:ready", "homing:homing_move_begin",
                                                  "homing:homing_move_end"])
                # Klipper's homing end resets the step clock of every slot motor on the endstop, as QIDI's homes do.
                self.assertTrue(all(stepper.homing_ends for stepper in endstop.steppers))
                self.assert_handed_back(printer, 1)
                relays = {name: (e.relay.started, e.relay.running) for name, e in printer.endstops.items() if e.relay}
                self.assertEqual(relays, {name: (int(name == sensor), False) for name in ("hub", "toolhead")})

    def test_a_home_whose_sensor_cant_be_relayed_moves_nothing(self):
        # A home on a pin nothing copies the sensor to ran its full length on a Plus 5, 1500 mm of an unload.
        printer, motion = start({1: 50.})
        del printer.objects["box_extras"].b_endstop_timer
        with self.assertRaisesRegex(CommandError, "can't stop at the hub sensor"):
            motion.motion.home(1, "hub", 3000., 85., 50.)
        self.assertEqual(printer.filament[1].tip, 50.)
        self.assert_handed_back(printer, 1)

    def test_a_home_that_never_reaches_its_sensor_runs_its_full_length(self):
        printer, motion = start({2: 50.})
        result = motion.motion.home(2, "hub", 200., 85., 50.)
        self.assertFalse(result.triggered)
        self.assertAlmostEqual(result.moved, 200., delta=STEP_DIST)
        self.assertAlmostEqual(printer.filament[2].tip, 250., delta=STEP_DIST)
        self.assert_handed_back(printer, 2)

    def test_slipping_filament_misses_and_the_slot_still_moved(self):
        printer, motion = start({0: 50.})
        printer.filament[0].grip = False
        result = motion.motion.home(0, "hub", 500., 85., 50.)
        self.assertEqual((result.triggered, round(result.moved)), (False, 500))
        self.assertEqual(printer.filament[0].tip, 50.)

    def test_a_communication_timeout_raises_and_hands_the_motor_back(self):
        # A Box that drops off USB mid-home: the step fails as Klipper's homing reports it, so the flow pauses on it.
        printer, motion = start({1: 50.})
        printer.endstops["hub"].timeout = True
        with self.assertRaisesRegex(CommandError, "Communication timeout during homing"):
            motion.motion.home(1, "hub", 3000., 85., 50.)
        self.assert_handed_back(printer, 1)
        self.assertFalse(motion.motion.queue.busy())
        self.assertFalse(printer.endstops["hub"].relay.running)

    def test_a_sensor_that_does_not_stop_the_slot_is_refused(self):
        printer, motion = start()
        printer.endstops["hub"].steppers.remove(printer.stepper(1))
        with self.assertRaisesRegex(CommandError, "no hub sensor"):
            motion.motion.home(1, "hub", 3000., 85., 50.)
        self.assertEqual(printer.stepper(1).get_trapq(), "qidi-tq-slot1")

    def test_a_missing_slot_is_refused(self):
        _printer, motion = start()
        with self.assertRaisesRegex(CommandError, "No QIDI Box slot 3A"):
            motion.motion.move(8, 50., 80., 50.)


class SlotMoveTests(unittest.TestCase):
    def test_a_fixed_move_runs_on_valve_oils_trapq_and_hands_the_motor_back(self):
        printer, motion = start({1: HUB_AT - 10.})
        moved = motion.motion.move(1, -260., 80., 50.)
        self.assertAlmostEqual(moved, -260.)
        self.assertAlmostEqual(printer.filament[1].tip, HUB_AT - 270.)
        enable = printer.objects["stepper_enable"].lookup_enable("slot1")
        self.assertEqual([event for event, _time in enable.events], ["on", "off"])
        self.assertEqual(printer.stepper(1).get_trapq(), "qidi-tq-slot1")
        # The motor is switched on ahead of the move, as QIDI's stepper_enable needs.
        first_move = printer.stepper(1).history[0][2][0]
        self.assertGreaterEqual(first_move.start - enable.events[0][1], MODULE.ENABLE_SETTLE - 1e-9)

    def test_moves_in_one_borrow_keep_the_motor_on_between_them(self):
        printer, motion = start({1: 50.})
        with motion.motion.borrow(1) as rail:
            self.assertTrue(rail.home("hub", 3000., 85., 50.).triggered)
            rail.move(-30., 80., 50.)
            self.assertTrue(rail.home("hub", 100., 10., 50.).triggered)
            rail.move(-260., 80., 50.)
        enable = printer.objects["stepper_enable"].lookup_enable("slot1")
        self.assertEqual([event for event, _time in enable.events], ["on", "off"])
        self.assertAlmostEqual(printer.filament[1].tip, HUB_AT - 260., delta=2 * STEP_DIST)

    def test_qidis_box_code_taking_the_motor_fails_the_move(self):
        printer, motion = start({1: 50.})
        with self.assertRaisesRegex(CommandError, "FIRMWARE_RESTART"), self.assertLogs(level="WARNING"):
            with motion.motion.borrow(1) as rail:
                printer.stepper(1).set_trapq("qidi-tq-slot1")
                rail.move(10., 80., 50.)
        self.assertEqual(printer.stepper(1).get_stepper_kinematics(), "valve-oil-sk")

    def test_a_move_of_the_fed_slot_stops_the_feed_and_resets_its_step_clock_first(self):
        # The Box's feed saves and restores the slot's step clock; a move it overlapped ran late or all at once.
        printer, motion = start({1: 50., 2: 50.})
        printer.autofeed.bind_stepper = "slot1"
        # Klipper's start stopped every Box's feed.
        printer.feed_log.clear()
        motion.motion.move(2, 10., 80., 50.)
        self.assertEqual(printer.feed_log, [])
        self.assertEqual(printer.stepper(2).homing_ends, [])
        motion.motion.move(1, 10., 80., 50.)
        self.assertEqual(printer.feed_log, [("set_limit_a", [22, 0]), ("mcb_auto_abort", [22]),
                                            ("mcb_auto_abort", [22])])
        self.assertEqual(len(printer.stepper(1).homing_ends), 1)

    def test_a_move_of_another_slot_on_the_fed_slots_box_stops_the_feed_first(self):
        # The Box saves one step clock for all its slots.
        printer, motion = start({1: 50., 2: 50., 5: 50.})
        motion.feed.armed = (motion.feed._device(1), 1)
        printer.feed_log.clear()
        motion.motion.move(5, 10., 80., 50.)
        self.assertEqual(printer.feed_log, [])
        motion.motion.move(2, 10., 80., 50.)
        self.assertEqual(printer.feed_log, [("set_limit_a", [22, 0]), ("mcb_auto_abort", [22]),
                                            ("mcb_auto_abort", [22])])
        self.assertIsNone(motion.feed.armed)

    def test_gearing_resets_the_step_clock_then_ties_the_slot_to_the_extruder(self):
        printer, motion = start({5: 50.})
        printer.feed_log.clear()
        motion.motion.gear(5)
        self.assertEqual(printer.box[5].extruder_stepper.calls, ["extruder"])
        self.assertEqual(len(printer.stepper(5).homing_ends), 1)
        self.assertEqual(printer.feed_log[0], ("set_limit_a", [23, 0]))
        with self.assertRaisesRegex(CommandError, "geared to the extruder"):
            motion.motion.move(5, 10., 80., 50.)
        motion.motion.ungear(5)
        self.assertEqual(printer.box[5].extruder_stepper.calls, ["extruder", ""])
        self.assertAlmostEqual(motion.motion.move(5, 10., 80., 50.), 10.)


class SlotQueueTests(unittest.TestCase):
    """Only one Valve Oil move drives a Box slot at a time; the rest take their turn in the order they asked, and
    between prints grabs share the Box (spec: QIDI Box slot moves take turns)."""

    def test_moves_take_turns_in_order(self):
        printer, motion = start()
        queue = motion.motion.queue
        order = []
        queue.take(0)
        self.assertFalse(queue.try_take(3))

        def first_finishes():
            order.append(("done", queue.slots()))
            queue.release(0)
        printer.reactor.others.append(first_finishes)
        queue.take(1)
        order.append(("moving", queue.slots()))
        self.assertEqual(order, [("done", [0]), ("moving", [1])])
        queue.release(1)
        self.assertFalse(queue.busy())
        self.assertTrue(queue.try_take(3))
        queue.release(3)

    def test_moves_that_ask_together_share_the_box_and_a_waiting_move_comes_first(self):
        printer, motion = start()
        queue = motion.motion.queue
        self.assertTrue(queue.try_take(0, together=True))
        self.assertTrue(queue.try_take(1, together=True))
        # The same slot twice, or a move that runs alone, waits.
        self.assertFalse(queue.try_take(1, together=True))
        self.assertFalse(queue.try_take(2))
        self.assertEqual(queue.slots(), [0, 1])

        def grabs_finish():
            # A move waiting for its turn goes before any timed move that asks after it.
            self.assertFalse(queue.try_take(3, together=True))
            queue.release(0)
            queue.release(1)
        printer.reactor.others.append(grabs_finish)
        queue.take(2)
        self.assertEqual(queue.slots(), [2])
        self.assertFalse(queue.try_take(3, together=True))
        queue.release(2)
        self.assertTrue(queue.try_take(3))
        self.assertFalse(queue.try_take(0, together=True))

    def test_a_shutdown_drops_moves_waiting_their_turn(self):
        printer, motion = start()
        motion.motion.queue.take(0)
        printer.reactor.others.append(lambda: printer.send_event("klippy:shutdown"))
        with self.assertRaisesRegex(CommandError, "Klipper shut down"):
            motion.motion.queue.take(1)

    def test_the_status_is_busy_while_a_move_outside_a_flow_holds_a_turn(self):
        printer, motion = start()
        status = motion.get_status()
        self.assertEqual((status["busy"], status["tool_change"]), (False, False))
        motion.motion.queue.try_take(2, together=True)
        self.assertTrue(motion.get_status()["busy"])
        # A running flow's own moves are the flow's, not busy, but a move while a flow is paused is.
        flow = motion.engine.flow = MODULE.Flow(1, 0)
        self.assertFalse(motion.get_status()["busy"])
        flow.paused = True
        self.assertTrue(motion.get_status()["busy"])
        motion.engine.flow = None
        motion.motion.queue.release(2)
        self.assertFalse(motion.get_status()["busy"])
        # A run to the hub waiting its turn counts too.
        motion.inserts.hub_runs = [1]
        self.assertTrue(motion.get_status()["busy"])


class SlotMoverTests(unittest.TestCase):
    """A timed slot move holds its slot's turn from take() until its motor is handed back."""

    def test_a_timed_move_holds_its_turn_until_the_motor_is_handed_back(self):
        printer, motion = start()
        mover = MODULE.SlotMover(motion.motion)
        obj = printer.objects["box_stepper slot1"]
        now = printer.reactor.now
        begin = mover.take(1, obj, mover.earliest_start(obj, now))
        self.assertIsNotNone(begin)
        end = mover.queue_move(begin, -25., 20., 50.)
        self.assertEqual(motion.motion.queue.slots(), [1])
        self.assertTrue(mover.owns())
        # Another move of the Box waits; a second timed move gets no turn and borrows nothing.
        other = MODULE.SlotMover(motion.motion)
        self.assertIsNone(other.take(2, printer.objects["box_stepper slot2"], begin))
        self.assertIsNone(other.held)
        self.assertFalse(mover.release(now))
        self.assertTrue(mover.release(end + 1.))
        self.assertFalse(motion.motion.queue.busy())
        self.assertEqual((obj.stepper.get_trapq(), obj.stepper.get_stepper_kinematics()),
                         ("qidi-tq-slot1", "qidi-sk"))


# ------------------------------------------------------------------ settings
def saved_name(key):
    return {key: name for key, name, *_rest in MODULE.SETTINGS}[key]


class MotionSettingsTests(unittest.TestCase):
    def test_status_publishes_the_same_settings_on_every_printer(self):
        for profile, (fast, approach) in PROFILES.items():
            with self.subTest(printer=profile):
                printer, motion = start(profile=profile)
                status = motion.get_status()
                self.assertEqual(status["fields"], [
                    "hub_speed", "hub_accel", "fast_length", "fast_speed", "approach_speed", "load_accel",
                    "unload_extruder_length", "unload_speed", "unload_accel", "park_length", "park_speed",
                    "park_accel", "feed_speed", "feed_accel", "feed_length"])
                self.assertEqual(status["defaults"], dict(MODULE.DEFAULTS, fast_length=fast))
                self.assertEqual(status["effective"], status["defaults"])
                self.assertEqual(set(status["settings"].values()), {None})
                self.assertEqual(sorted(status["slots"]), ["slot%d" % slot for slot in range(8)])
                self.assertEqual(status["limits"]["park_length"], {"min": 260, "max": 1000, "unit": "mm"})
                self.assertEqual(status["problems"], [])
                self.assertEqual(status["task"], {
                    "flow_id": None, "current_queue": [], "current_step": None, "is_paused": False,
                    "active_slot": None, "unloading_slot": None, "wipe_started": False, "error": None,
                    "pause_error": None})
                self.assertEqual(motion.approach_limit(), approach)

    def test_each_setting_saves_for_all_slots_within_its_bounds(self):
        printer, motion = start()
        for key, name, low, high, _unit in MODULE.SETTINGS:
            with self.subTest(setting=key):
                value = (low + high) // 2
                printer.gcode.run("VO_BOX_MOTION", **{key.upper(): value})
                self.assertEqual(printer.variables()[name], value)
                status = motion.get_status()
                self.assertEqual((status["settings"][key], status["effective"][key]), (value, value))
                self.assertEqual(status["slots"]["slot3"]["effective"][key], value)
                self.assertEqual(motion.values(3)[key], value)
                for bad in (low - 1, high + 1, "fast"):
                    with self.assertRaises(CommandError):
                        printer.gcode.run("VO_BOX_MOTION", **{key.upper(): bad})
                self.assertEqual(printer.variables()[name], value)

    def test_a_slot_value_overrides_for_that_slot_and_global_returns_it(self):
        printer, motion = start()
        printer.gcode.run("VO_BOX_MOTION", FAST_SPEED=120)
        printer.gcode.run("VO_BOX_MOTION", SLOT=1, FAST_SPEED=60, PARK_LENGTH=400)
        self.assertEqual((printer.variables()["vo_box_load_fast_speed_slot1"],
                          printer.variables()["vo_box_park_length_slot1"]), (60, 400))
        status = motion.get_status()
        self.assertEqual(status["slots"]["slot1"]["settings"]["fast_speed"], 60)
        self.assertEqual(status["slots"]["slot1"]["effective"]["fast_speed"], 60)
        self.assertEqual(status["slots"]["slot0"]["effective"]["fast_speed"], 120)
        self.assertEqual(status["effective"]["fast_speed"], 120)
        self.assertIn("FAST_SPEED=60 mm/s (this slot)", printer.gcode.responses[-1])

        printer.gcode.run("VO_BOX_MOTION", SLOT="slot1", FAST_SPEED="global")
        self.assertIsNone(printer.variables()["vo_box_load_fast_speed_slot1"])
        self.assertEqual(motion.values(1)["fast_speed"], 120)
        self.assertEqual(motion.values(1)["park_length"], 400)
        with self.assertRaises(CommandError):
            printer.gcode.run("VO_BOX_MOTION", FAST_SPEED="global")
        with self.assertRaises(CommandError):
            printer.gcode.run("VO_BOX_MOTION", SLOT=9, FAST_SPEED=60)

    def test_default_unsets_the_value_for_all_slots(self):
        printer, motion = start()
        printer.gcode.run("VO_BOX_MOTION", PARK_LENGTH=500)
        printer.gcode.run("VO_BOX_MOTION", PARK_LENGTH="default")
        self.assertIsNone(printer.variables()["vo_box_park_length"])
        self.assertEqual(motion.get_status()["effective"]["park_length"], 260)
        with self.assertRaises(CommandError):
            printer.gcode.run("VO_BOX_MOTION", SLOT=1, PARK_LENGTH="default")

    def test_reset_unsets_every_value(self):
        printer, motion = start()
        printer.gcode.run("VO_BOX_MOTION", HUB_SPEED=100)
        printer.gcode.run("VO_BOX_MOTION", SLOT=2, HUB_SPEED=50, FEED_LENGTH=30)
        printer.gcode.run("VO_BOX_MOTION", SLOT=2, RESET=1)
        self.assertEqual(motion.values(2)["hub_speed"], 100)
        printer.gcode.run("VO_BOX_MOTION", RESET=1)
        self.assertEqual(motion.values(2), motion.get_status()["defaults"])

    def test_a_changed_feed_length_warns_about_the_buffer(self):
        printer, _motion = start()
        for params, warns in (({"FEED_LENGTH": 30}, "FEED_LENGTH=default puts it back."),
                              ({"FEED_LENGTH": 10, "SLOT": 2}, "FEED_LENGTH=global puts it back."),
                              ({"FEED_LENGTH": 18}, None), ({"FEED_LENGTH": "default"}, None),
                              ({"FEED_SPEED": 15, "FEED_ACCEL": 30}, None)):
            with self.subTest(params=params):
                printer.gcode.run("VO_BOX_MOTION", **params)
                last = printer.gcode.responses[-1].splitlines()[-1]
                self.assertEqual("Warning: FEED_LENGTH" in last, warns is not None)
                self.assertTrue(warns is None or last.endswith(warns), last)

    def test_a_feed_speed_saved_above_what_the_box_can_feed_uses_the_default(self):
        _printer, motion = start(variables={"vo_box_feed_speed": 40})
        self.assertEqual(motion.values(0)["feed_speed"], 26)
        self.assertEqual(motion.get_status()["problems"],
                         ["FEED_SPEED: saved 40 is not a whole number from 10 to 26 mm/s; using 26"])

    def test_an_invalid_saved_value_uses_the_default_and_says_why(self):
        printer, motion = start(variables={"vo_box_park_length": 5000, "vo_box_hub_speed": 85.5,
                                           "vo_box_load_fast_speed": 90, "vo_box_load_fast_speed_slot1": "fast"})
        status = motion.get_status()
        self.assertEqual(status["effective"]["park_length"], 260)
        self.assertEqual(status["effective"]["hub_speed"], 125)
        # A slot's invalid value falls back to the value for all slots.
        self.assertEqual(status["slots"]["slot1"]["effective"]["fast_speed"], 90)
        self.assertEqual(status["settings"]["park_length"], 5000)
        self.assertIsNone(status["slots"]["slot1"]["settings"]["fast_speed"])
        self.assertEqual(sorted(status["problems"]), [
            "FAST_SPEED (slot 1): saved 'fast' is not a whole number from 10 to 150 mm/s; using 90",
            "HUB_SPEED: saved 85.5 is not a whole number from 10 to 150 mm/s; using 125",
            "PARK_LENGTH: saved 5000 is not a whole number from 260 to 1000 mm; using 260"])
        # The console says so when Klipper starts, once.
        reported = [line for line in printer.gcode.responses if line.startswith("Box motion: ")]
        self.assertEqual(len(reported), 3)
        motion.values(1)
        self.assertEqual(len([line for line in printer.gcode.responses if line.startswith("Box motion: ")]), 3)

    def test_unknown_and_retired_settings_are_refused(self):
        printer, _motion = start()
        for param in ("FAST_SPEED_1", "UNLOAD_SPEED_2", "HUB_SPED"):
            with self.subTest(param=param), self.assertRaisesRegex(CommandError, "Unknown Box motion setting"):
                printer.gcode.run("VO_BOX_MOTION", **{param: 50})
        self.assertNotIn("vo_box_load_fast_speed_1", printer.variables())

    def test_a_shorter_fast_push_lengthens_the_approach_so_the_load_reaches_as_far(self):
        printer, motion = start(profile="max4")
        printer.gcode.run("VO_BOX_MOTION", SLOT=4, FAST_LENGTH=800)
        printer.gcode.run("VO_BOX_MOTION", FAST_LENGTH=1000)
        self.assertEqual(motion.approach_limit(4), 240 + 150)
        self.assertEqual(motion.approach_limit(0), 240)

    def test_a_printer_without_the_profile_values_uses_qidis_plus5_lengths(self):
        _printer, motion = start(profile=None)
        self.assertEqual(motion.get_status()["defaults"]["fast_length"], 720)
        self.assertEqual(motion.approach_limit(), 250)


if __name__ == "__main__":
    unittest.main()
