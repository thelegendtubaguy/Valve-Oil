"""A pause takes back the moves of a print file Klipper holds past its short queue, and loses none of them.

Klipper plans a print file 5 s ahead so that dense files don't empty its queue (test_step_underrun.py), and holds back
what is past the 2.5 s other moves get (toolhead.py's PrintFileHold). A pause drops the held moves, stops at the end of
one the toolhead can stop at, and moves the file back to the line after it. Here the real reader (virtual_sdcard.py),
G-code dispatch, G-code state, toolhead and step timing print a file on a simulated clock, with pauses at random times.
Every move has to print once, in order, at the speed, acceleration, fan and pressure advance it has without a pause."""
from __future__ import annotations

import io
import itertools
import json
import math
import random
import types
import unittest

import greenlet

from installer.tests.helpers import REPO_ROOT, load_source
from installer.tests.klipper.test_step_underrun import Extruder, PrintFileTimingTest, motion_queuing, toolhead

KLIPPY = REPO_ROOT / "klipper/klippy"
gcode = load_source("vo_test_pause_gcode", KLIPPY / "gcode.py")
gcode_move = load_source("vo_test_pause_gcode_move", KLIPPY / "extras/gcode_move.py")
pause_resume = load_source("vo_test_pause_resume", KLIPPY / "extras/pause_resume.py")
virtual_sdcard = load_source("vo_test_pause_sdcard", KLIPPY / "extras/virtual_sdcard.py")
_display = types.ModuleType("vo_test_pause_extras.display")
_display.display = None
_extras = types.ModuleType("vo_test_pause_extras")
_extras.__path__ = []
output_pin = load_source("vo_test_pause_extras.output_pin", KLIPPY / "extras/output_pin.py", stand_ins={
    "vo_test_pause_extras": _extras, "vo_test_pause_extras.display": _display})
gcode_arcs = load_source("vo_test_pause_arcs", KLIPPY / "extras/gcode_arcs.py")


class Mutex:
    """Klipper's ReactorMutex: whoever waits gets it in turn, before anyone who asks later."""

    def __init__(self, reactor):
        self.reactor, self.locked, self.queue = reactor, False, []

    def test(self):
        return self.locked

    def __enter__(self):
        if not self.locked:
            self.locked = True
            return
        turn = object()
        self.queue.append(turn)
        while self.queue[0] is not turn or not self.handed:
            self.reactor.pause(self.reactor.now + .001)
        self.queue.pop(0)
        self.handed = False

    handed = False

    def __exit__(self, *exc):
        self.locked = self.handed = bool(self.queue)


class Reactor:
    """Klipper's reactor on a clock that the work itself moves: each timer runs in a greenlet and can pause."""
    NOW, NEVER = 0., 9999999999999999.

    def __init__(self):
        self.now, self.timers, self.order, self.errors = 100., [], 0, []
        self.hub = greenlet.getcurrent()
        self.guard = False

    def monotonic(self):
        return self.now

    def mutex(self):
        return Mutex(self)

    def register_timer(self, callback, waketime=NEVER):
        self.order += 1
        timer = types.SimpleNamespace(callback=callback, waketime=waketime, order=self.order, running=False, task=None)
        self.timers.append(timer)
        return timer

    def update_timer(self, timer, waketime):
        timer.waketime = waketime

    def unregister_timer(self, timer):
        if timer in self.timers:
            self.timers.remove(timer)

    def register_callback(self, callback, waketime=NOW):
        def once(eventtime):
            self.unregister_timer(timer)
            callback(eventtime)
            return self.NEVER
        timer = self.register_timer(once, waketime)

    def assert_no_pause(self):
        reactor = self

        class Guard:
            def __enter__(self):
                self.before, reactor.guard = reactor.guard, True

            def __exit__(self, *exc):
                reactor.guard = self.before
        return Guard()

    def pause(self, waketime):
        if self.guard:
            raise AssertionError("paused where Klipper mustn't")
        task = greenlet.getcurrent()
        self.order += 1
        self.timers.append(types.SimpleNamespace(callback=None, waketime=waketime, order=self.order, task=task))
        self.hub.switch()
        return self.now

    def run(self, until):
        while self.timers and not self.errors:
            timer = min(self.timers, key=lambda t: (max(t.waketime, self.now), t.order))
            if timer.waketime > until:
                self.now = max(self.now, until)
                break
            self.now = max(self.now, timer.waketime)
            self.order += 1
            timer.order = self.order
            if timer.task is not None:
                self.timers.remove(timer)
                timer.task.switch()
                continue

            def call(timer=timer):
                try:
                    timer.waketime = self.NEVER
                    waketime = timer.callback(self.now)
                    timer.waketime = min(timer.waketime, waketime) if waketime else timer.waketime
                except BaseException as e:
                    self.errors.append(e)
            greenlet.greenlet(call, self.hub).switch()
        if self.errors:
            raise self.errors[0]


class Gantry(Extruder):
    def __init__(self):
        self.moved = []

    def process_move(self, print_time, move, e_index):
        self.moved.append(move)


class Bed:
    """A bed mesh and a skew correction: Z follows a bowl, in moves of at most 5 mm, and X leans with Y."""

    def __init__(self, toolhead):
        self.toolhead = toolhead
        self.last = toolhead.get_position()

    @staticmethod
    def height(x, y):
        return ((x - 100.) ** 2 + (y - 90.) ** 2) * 1e-5

    def get_position(self):
        x, y, z, e = self.toolhead.get_position()
        self.last = [x - .0005 * y, y, z - self.height(x, y), e]
        return list(self.last)

    def move(self, newpos, speed):
        start, newpos = self.last, list(newpos)
        parts = max(1, math.ceil(math.dist(start[:3], newpos[:3]) / 5.))
        for i in range(1, parts + 1):
            x, y, z, e = (s + (n - s) * i / parts for s, n in zip(start, newpos))
            self.toolhead.move([x + .0005 * y, y, z + self.height(x + .0005 * y, y), e], speed)
        self.last = newpos


class Bench:
    """A printer that prints TEXT. LINE_TIME is the main loop's time for each of its lines. BED puts a mesh and a skew
    correction under it."""

    def __init__(self, text, line_time, before=False, bed=False):
        self.reactor = reactor = Reactor()
        self.events = {}
        self.printer = printer = types.SimpleNamespace(
            get_reactor=lambda: reactor, get_start_args=lambda: {}, command_error=gcode.CommandError,
            register_event_handler=lambda event, callback: self.events.setdefault(event, []).append(callback),
            send_event=lambda event, *params: [callback(*params) for callback in self.events.get(event, [])],
            invoke_shutdown=lambda message, details=None: reactor.errors.append(AssertionError(message)),
            lookup_object=lambda name, *default: self.objects[name] if not default else self.objects.get(name, *default),
            load_object=lambda config, name: self.objects[name],
            config_error=ValueError, set_rollover_info=lambda *args, **kwargs: None)
        self.gcode = gcode.GCodeDispatch(printer)
        self.objects = {"gcode": self.gcode, "webhooks": types.SimpleNamespace(register_endpoint=lambda *args: None),
                        "gcode_macro": None}
        timing = PrintFileTimingTest("printer")
        th = self.toolhead = timing.printer()
        mq = th.motion_queuing
        th.printer = mq.printer = printer
        th.reactor = mq.reactor = reactor
        th.mcu.reactor = reactor
        th.special_queuing_state = "NeedPrime"
        mq.flush_timer = reactor.register_timer(mq._flush_handler)
        mq.do_kick_flush_timer = True
        th.max_accel_cap = 20000.
        self.queued = []           # (start, end, move, whether the pause made it)
        self.values = {}           # command: [(print time, value)]
        self.ran = []              # the macros that ran
        self.macro = False
        self.gantry = Gantry()
        th.extra_axes = [self.gantry]
        queue_moves = th._queue_moves

        def record(moves):
            queue_moves(moves)
            end = th.print_time
            timed = []
            for move in reversed(moves):
                start = end - move.accel_t - move.cruise_t - move.decel_t
                # A part of a line that was split isn't the move that was read
                aside = move in self.aside or (th.print_hold is not None and move.resume is None)
                timed.append((start, end, move, aside))
                end = start
            self.queued += reversed(timed)
        th._queue_moves = record
        th.trapq_append = lambda *args: None
        add_move = th.lookahead.add_move
        self.aside = set()

        def watch(move):
            if self.macro:
                self.aside.add(move)
            return add_move(move)
        th.lookahead.add_move = watch
        self.objects["toolhead"] = th
        config = types.SimpleNamespace(get_printer=lambda: printer, getfloat=lambda name, default, **kwargs: default)
        self.gm = self.objects["gcode_move"] = gcode_move.GCodeMove(config)
        th.get_position = lambda: list(th.commanded_pos)
        sd = self.sd = self.objects["virtual_sdcard"] = object.__new__(virtual_sdcard.VirtualSD)
        sd.printer, sd.reactor, sd.gcode = printer, reactor, self.gcode
        sd.current_file, sd.file_position, sd.file_size = io.StringIO(text), 0, len(text)
        sd.must_pause_work = sd.cmd_from_sd = sd.gcode_adap = sd.rewound = False
        sd.next_file_position = sd.lines = 0
        sd.work_timer = sd.print_hold = sd._printer_off_power_resume = sd.failure = None
        sd.has_run_m4050 = True
        self.states = []
        sd.print_stats = types.SimpleNamespace(**{
            "note_" + name: lambda *args, name=name: self.states.append((name, *args))
            for name in ("start", "pause", "complete", "cancel", "error")})
        self.pr = self.objects["pause_resume"] = pause_resume.PauseResume(config)
        self.pr.handle_connect()
        sd.on_error_gcode = types.SimpleNamespace(render=lambda: "")
        for name in ("SET_PRESSURE_ADVANCE", "M106"):
            self.gcode.register_command(name, self.at_move(name))
        self.gcode.register_command("SET_VELOCITY_LIMIT", lambda gcmd: th.set_max_velocities(
            None, gcmd.get_float("ACCEL"), None, None))
        self.gcode.register_command("LAYER", lambda gcmd: self.ran.append(gcmd.get_commandline()))
        self.gcode.register_command("SLOWER", self.cmd_SLOWER)
        for name in ("SET_PRESSURE_ADVANCE", "SET_VELOCITY_LIMIT", "M106"):
            self.assert_registered(name)
        self.gcode.register_command("WAIT", lambda gcmd: th.wait_moves())
        self.gcode.is_printer_ready = True
        self.gcode.gcode_handlers = self.gcode.ready_gcode_handlers
        printer.add_object = self.objects.__setitem__
        self.objects["motion_report"] = types.SimpleNamespace(dtrapqs={"toolhead": types.SimpleNamespace(
            get_trapq_position=self.trapq_position)})
        gcode_arcs.ArcSupport(types.SimpleNamespace(get_printer=lambda: printer,
                                                    getfloat=lambda name, default, **kwargs: default))
        th.kin.get_status = lambda eventtime: {"axis_minimum": (0., 0., -5.), "axis_maximum": (400., 400., 400.)}
        if not before:
            th._handle_connect()
        if bed:
            self.gm.set_move_transform(Bed(th))
        self.gm._handle_ready()
        process = self.gcode._process_commands

        def charge(commands, need_ack=True):
            if sd.cmd_from_sd:
                reactor.now += line_time
            return process(commands, need_ack)
        self.gcode._process_commands = charge

    def trapq_position(self, print_time):
        """Klipper's trapq forgets a move 30 s after it ended, and then has no position until the next one starts."""
        if not any(start <= print_time < end + 30. for start, end, _, _ in self.queued):
            return None, None
        return position_at(self.queued, print_time), 0.

    def assert_registered(self, name):
        assert name in self.gcode.ready_gcode_handlers, name

    def at_move(self, name):
        def command(gcmd):
            value = gcmd.get_commandline()
            self.toolhead.register_lookahead_callback(
                lambda print_time: self.values.setdefault(name, []).append((print_time, value)))
        return command

    def cmd_SLOWER(self, gcmd):
        """A macro that changes what the next moves do."""
        self.ran.append(gcmd.get_commandline())
        self.gm.speed_factor *= .9

    def add_fan(self):
        """A fan as SET_PIN and SET_FAN_SPEED set one. Returns its changes, each (when it was sent, print time, value)."""
        changes = []
        mcu = types.SimpleNamespace(min_schedule_time=lambda: .1,
                                    estimated_print_time=self.toolhead.mcu.estimated_print_time)
        queue = object.__new__(output_pin.GCodeRequestQueue)
        queue.printer, queue.mcu, queue.toolhead = self.printer, mcu, self.toolhead
        queue.rqueue, queue.next_min_flush_time = [], 0.
        queue.motion_queuing = self.toolhead.motion_queuing

        def apply(print_time, value):
            if changes and changes[-1][2] == value:
                return "discard", 0.
            changes.append((self.reactor.now, print_time, value))
        queue.callback = apply
        queue.motion_queuing.register_flush_callback(queue._flush_notification)
        self.gcode.register_command("FAN", lambda gcmd: queue.queue_gcode_request(gcmd.get_float("S")))
        return changes

    # The operator
    def script(self, script, at=0.):
        self.reactor.register_callback(lambda eventtime: self.gcode.run_script(script), self.reactor.now + at)

    def park(self):
        """What the PAUSE macro does after pausing, and RESUME before going on."""
        self.macro = True
        self.gcode.run_script("SAVE_GCODE_STATE NAME=PARK\nG91\nG1 Z5 F600\nG90\nG1 X5 Y5 F9000\nM400")

    def unpark(self):
        self.gcode.run_script("RESTORE_GCODE_STATE NAME=PARK MOVE=1 MOVE_SPEED=100")
        self.macro = False
        self.gcode.run_script("RESUME")

    def start(self):
        self.sd.do_resume()

    def finish(self):
        self.reactor.run(self.reactor.now + 3600.)

    def print_moves(self):
        return [(start, end, move) for start, end, move, aside in self.queued if not aside]

    def value_at(self, name, when):
        value = None
        for print_time, each in self.values.get(name, []):
            if print_time <= when + 1e-9:
                value = each
        return value

    def printed(self):
        """Each printed move: where from and to, how much filament, the limits it was planned with, and the fan and
        pressure advance at its start."""
        out, line = [], []
        for start, end, move in self.print_moves():
            line.append((start, move))
            if move.resume is toolhead.LINE_PART:
                # Klipper split a line, where its queue ended or a pause stopped
                continue
            start, first = line[0]
            out.append((tuple(round(v, 6) for v in first.start_pos[:3]), tuple(round(v, 6) for v in move.end_pos[:3]),
                        round(sum(part.axes_d[3] for _, part in line), 5), first.accel,
                        self.value_at("M106", start + 1e-6), self.value_at("SET_PRESSURE_ADVANCE", start + 1e-6)))
            line = []
        return out


def position_at(queued, when):
    """Where the toolhead is at print time WHEN."""
    pos = (0., 0., 0., 0.)
    for start, end, move, _ in queued:
        if start > when:
            break
        t = min(when, end) - start
        accel_t = min(t, move.accel_t)
        cruise_t = min(t - accel_t, move.cruise_t)
        decel_t = t - accel_t - cruise_t
        dist = ((move.start_v + .5 * move.accel * accel_t) * accel_t + move.cruise_v * cruise_t
                + (move.cruise_v - .5 * move.accel * decel_t) * decel_t)
        pos = tuple(s + r * dist for s, r in zip(move.start_pos, move.axes_r))
        if when >= end:
            pos = move.end_pos
    return pos


def last_extrusion(queued, when):
    """The print time of the last moment up to WHEN at which the print file extruded, or None."""
    last = None
    for start, end, move, aside in queued:
        if start > when:
            break
        if move.axes_d[3] > 0. and not aside:
            last = min(when, end)
    return last


def print_file(rng, lines=5000, barriers=False, absolute_e=False, travel=False):
    """Dense walls, long infill, speeds, accelerations, fans, pressure advance, layers and G92, as slicers write."""
    out, x, y, z, e = ["G90", "M82" if absolute_e else "M83", "G1 X50 Y50 Z0.2 F6000"], 50., 50., .2, 0.
    angle = 0.
    while len(out) < lines:
        kind = rng.random()
        if kind < .55:
            for _ in range(rng.randint(40, 400)):
                angle += rng.uniform(-.25, .25)
                x = min(200., max(20., x + .05 * math.cos(angle)))
                y = min(200., max(20., y + .05 * math.sin(angle)))
                e += .0015
                out.append("G1 X%.3f Y%.3f E%.5f" % (x, y, e if absolute_e else .0015))
                if rng.random() < .2:
                    out.append("SET_PRESSURE_ADVANCE ADVANCE=%.4f ; adaptive" % (rng.uniform(.01, .05),))
                if rng.random() < .1:
                    out.append("G1 F%d" % (rng.randint(20, 120) * 60,))
        elif travel and kind < .7:
            # A retract, a Z hop, a travel, and some arcs
            x, y = rng.uniform(60., 160.), rng.uniform(60., 160.)
            e += 0. if absolute_e else .8
            out += ["G1 E%.5f F1800" % (e - .8 if absolute_e else -.8,), "G1 Z%.2f F1200" % (z + .4,),
                    "G1 X%.3f Y%.3f F18000" % (x, y), "G1 Z%.2f F1200" % (z,),
                    "G1 E%.5f F1800" % (e if absolute_e else .8,), "G1 F6000"]
            for _ in range(rng.randint(1, 4)):
                x += 40.
                e += 3.
                out.append("G%d X%.3f Y%.3f I20 J0 E%.5f" % (rng.choice((2, 3)), x, y, e if absolute_e else 3.))
        elif kind < .8:
            for _ in range(rng.randint(2, 12)):
                x, y = rng.uniform(20., 200.), rng.uniform(20., 200.)
                e += 2.
                out.append("G1 X%.3f Y%.3f E%.5f" % (x, y, e if absolute_e else 2.))
        elif kind < .86:
            out.append("SET_VELOCITY_LIMIT ACCEL=%d" % (rng.choice((1500, 3000, 5000, 10000)),))
        elif kind < .9:
            out.append("M106 S%d" % (rng.randint(0, 255),))
        elif kind < .94:
            out += [";LAYER_CHANGE", "G1 Z%.2f F1200" % (z + .2,), "LAYER Z=%.2f N=%d" % (z + .2, len(out))]
            z += .2
        elif kind < .97:
            out.append("G92 E0")
            e = 0.
        elif barriers:
            out.append("SLOWER N=%d" % (len(out),))
    return "\n".join(out) + "\n"


class PauseTest(unittest.TestCase):
    LINE_TIME = .0008

    def whole(self, text):
        bench = Bench(text, self.LINE_TIME)
        bench.start()
        bench.finish()
        self.assertEqual(bench.states[-1], ("complete",))
        return bench

    def paused(self, text, pauses, line_time=None):
        """Prints TEXT with a pause each of PAUSES seconds into the printing. Returns the bench and, for each pause,
        whether moves were taken back."""
        bench = Bench(text, line_time or self.LINE_TIME)
        hold = bench.toolhead.print_hold
        bench.start()
        stops = []
        for delay in pauses:
            bench.reactor.run(bench.reactor.now + delay)
            if bench.sd.work_timer is None:
                break
            cuts = hold.cuts
            bench.script("PAUSE")
            self.wait_for_pause(bench)
            stops.append(hold.cuts > cuts)
            bench.reactor.register_callback(lambda eventtime: bench.park())
            bench.reactor.run(bench.reactor.now + 30.)
            if stops[-1]:
                self.assertAlmostEqual(bench.print_moves()[-1][2].end_v, 0., places=5)
            bench.reactor.register_callback(lambda eventtime: bench.unpark())
            bench.reactor.run(bench.reactor.now + 3.)
        bench.finish()
        self.assertEqual(bench.states[-1], ("complete",))
        return bench, stops

    def wait_for_pause(self, bench):
        # The pause waits for the line being read, as on the printer
        for _ in range(600):
            if bench.sd.work_timer is None and bench.pr.is_paused:
                return
            bench.reactor.run(bench.reactor.now + .05)
        self.fail("the print didn't pause")

    def time_to_stop(self, text, delay, before):
        """How long the toolhead moves on after a pause DELAY seconds into the print, in this Klipper or, with BEFORE,
        in the one that plans every print 2.5 s ahead and runs all it has read."""
        bench = Bench(text, self.LINE_TIME, before)
        bench.start()
        bench.reactor.run(bench.reactor.now + delay)
        asked = bench.reactor.now
        bench.script("PAUSE")
        self.wait_for_pause(bench)
        bench.script("M400")
        bench.reactor.run(bench.reactor.now + 20.)
        return bench.print_moves()[-1][1] - asked

    def assert_printed_alike(self, bench, plain):
        whole, got = plain.printed(), bench.printed()
        self.assertEqual(len(got), len(whole))
        for i, (each, other) in enumerate(zip(got, whole)):
            self.assertEqual(each[:2] + each[3:], other[:2] + other[3:], i)
            self.assertAlmostEqual(each[2], other[2], places=4)

    def check_smooth(self, bench):
        """The toolhead never changes speed between two moves that follow each other."""
        for (_, end, move, _), (start, _, after, _) in zip(bench.queued, bench.queued[1:]):
            self.assertGreaterEqual(start, end - 1e-9)
            if move.is_kinematic_move and after.is_kinematic_move:
                self.assertAlmostEqual(move.end_v, after.start_v, places=4)
            self.assertLessEqual(after.start_v, math.sqrt(after.max_cruise_v2) + 1e-6)
            self.assertGreaterEqual(min(after.accel_t, after.cruise_t, after.decel_t), -1e-9)

    def test_random_pauses_print_every_move_once_and_stop_in_time(self) -> None:
        took_back = 0
        for seed in range(12):
            rng = random.Random(seed)
            text = print_file(rng, absolute_e=seed % 2 == 1)
            with self.subTest(seed=seed):
                plain = self.whole(text)
                bench, stops = self.paused(text, [rng.uniform(1., 9.) for _ in range(6)])
                self.assert_printed_alike(bench, plain)
                self.assertEqual(bench.ran, plain.ran)
                self.check_smooth(bench)
                took_back += sum(stops)
        self.assertGreater(took_back, 50)

    def test_a_pause_takes_no_longer_than_with_the_short_queue(self) -> None:
        times = []
        for seed in range(40, 60):
            rng = random.Random(seed)
            text = print_file(rng, lines=3000)
            for delay in (rng.uniform(2., 12.), rng.uniform(2., 12.)):
                with self.subTest(seed=seed, delay=delay):
                    now, before = (self.time_to_stop(text, delay, each) for each in (False, True))
                    times.append((now, before))
                    self.assertLess(now, before + .2)
        self.assertLess(sum(now for now, _ in times), sum(before for _, before in times) + .05 * len(times))

    def test_macros_that_change_the_moves_arent_taken_back(self) -> None:
        for seed in range(20, 26):
            rng = random.Random(seed)
            text = print_file(rng, barriers=True)
            with self.subTest(seed=seed):
                plain = self.whole(text)
                bench, _ = self.paused(text, [rng.uniform(1., 9.) for _ in range(6)])
                self.assert_printed_alike(bench, plain)
                self.assertEqual(bench.ran, plain.ran)
                self.check_smooth(bench)

    def test_pauses_right_after_a_resume_run_no_macro_twice(self) -> None:
        for seed in (1, 1234, 1235, 1236):
            rng = random.Random(seed)
            text = print_file(rng)
            with self.subTest(seed=seed):
                plain = self.whole(text)
                bench, _ = self.paused(text, [5.] + [rng.uniform(.05, .6) for _ in range(12)])
                self.assert_printed_alike(bench, plain)
                self.assertEqual(bench.ran, plain.ran)

    def test_a_pause_as_the_file_ends_loses_none_of_it(self) -> None:
        # The reader closes the file seconds before its last moves, which nothing can read again.
        text = print_file(random.Random(1), lines=600)
        plain = self.whole(text)
        ends = plain.print_moves()[-1][1] - Bench(text, self.LINE_TIME).reactor.now
        taken_back = closed = 0
        for tenths in range(70):
            bench = Bench(text, self.LINE_TIME)
            bench.start()
            bench.script("PAUSE", at=ends - tenths / 10.)
            bench.reactor.run(bench.reactor.now + 40.)
            closed += bench.sd.current_file is None
            taken_back += bench.toolhead.print_hold.cuts
            if bench.sd.current_file is not None:
                bench.script("RESUME")
                bench.finish()
            with self.subTest(before_the_end=tenths / 10.):
                self.assertEqual(bench.states[-1], ("complete",))
                self.assert_printed_alike(bench, plain)
        self.assertGreater(taken_back, 5)
        self.assertGreater(closed, 5)

    def test_what_the_operator_changes_is_kept(self) -> None:
        # M220 while the file prints isn't undone by a pause right after it.
        text = print_file(random.Random(3))
        bench = Bench(text, self.LINE_TIME)
        bench.start()
        bench.reactor.run(bench.reactor.now + 6.)
        bench.script("M220 S50")
        bench.script("PAUSE", at=.2)
        self.wait_for_pause(bench)
        self.assertAlmostEqual(bench.gm.speed_factor * 60., .5)
        bench.script("RESUME")
        bench.finish()
        self.assert_printed_alike(bench, self.whole(text))

    def test_a_cancel_takes_no_longer_than_with_the_short_queue(self) -> None:
        def time_to_stop(before):
            bench = Bench(text, self.LINE_TIME, before)
            bench.objects["heaters"] = None
            bench.start()
            bench.reactor.run(bench.reactor.now + 8.)
            asked = bench.reactor.now
            bench.reactor.register_callback(lambda eventtime: bench.sd.do_cancel())
            bench.finish()
            self.assertIn(("cancel",), bench.states)
            return bench.print_moves()[-1][1] - asked
        for seed in range(8):
            text = print_file(random.Random(seed))
            with self.subTest(seed=seed):
                self.assertLess(time_to_stop(False), time_to_stop(True) + .2)

    def test_the_held_moves_go_out_while_the_main_loop_is_busy_elsewhere(self) -> None:
        # Step generation takes the held moves itself, so a reader that's held up doesn't stop the toolhead.
        bench = Bench(print_file(random.Random(5)), self.LINE_TIME)
        bench.start()
        bench.reactor.run(bench.reactor.now + 10.)
        th = bench.toolhead
        self.assertGreater(th.print_hold.held_time, 1.5)
        self.assertLess(th.print_time - bench.reactor.now, toolhead.BUFFER_TIME_HIGH + 1.)
        bench.gcode.mutex.locked = True
        bench.reactor.run(bench.reactor.now + 1.5)
        bench.gcode.mutex.locked = False
        self.assertEqual(th.special_queuing_state, "")
        self.assertGreater(th.print_time - bench.reactor.now, motion_queuing.BGFLUSH_SG_LOW_TIME)
        bench.finish()
        self.assertEqual(th.print_stall, 0)

    def test_an_operators_fan_change_doesnt_wait_for_what_was_read(self) -> None:
        for seed in range(6):
            with self.subTest(seed=seed):
                bench = Bench(print_file(random.Random(seed)), self.LINE_TIME)
                changes = bench.add_fan()
                bench.start()
                bench.reactor.run(bench.reactor.now + 6.)
                sent = bench.reactor.now
                bench.script("FAN S=0.4")
                bench.reactor.run(bench.reactor.now + 15.)
                self.assertEqual([value for _, _, value in changes], [.4])
                self.assertLess(changes[0][1], sent + .3)
                # One that follows a move of its own waits for that move
                sent = bench.reactor.now
                bench.script("G91\nG1 Z0.1 F600\nG90\nFAN S=0.7")
                bench.reactor.run(bench.reactor.now + 15.)
                self.assertGreater(changes[-1][1], sent + 2.)

    def test_the_files_own_fan_changes_stay_at_their_moves(self) -> None:
        """With an operator's change among them, each still comes with the move it's before, and the operator's is there
        again after the ones that were read."""
        text = "\n".join(line.replace("M106 S", "FAN S=") for line in print_file(random.Random(4), lines=12000).split("\n"))
        plain, bench = (Bench(text, self.LINE_TIME) for _ in range(2))
        before, changes = plain.add_fan(), bench.add_fan()
        plain.start()
        plain.finish()
        bench.start()
        bench.reactor.run(bench.reactor.now + 8.)
        sent = bench.reactor.now
        bench.script("FAN S=0.5")
        bench.finish()
        files = [(round(print_time, 3), value) for _, print_time, value in changes if value != .5]
        self.assertGreater(len(before), 3)
        for _, print_time, value in before:
            if not sent - 1. < print_time < sent + 6.:
                self.assertIn((round(print_time, 3), value), files)
        self.assertLess(min(print_time for _, print_time, value in changes if value == .5), sent + .3)

    def change_z_offset(self, seed, changes, bed=False, pause=None):
        """Prints a file with CHANGES to the Z offset, each (s after the last, mm). Returns the bench, the print without
        them, and when each was sent."""
        text = print_file(random.Random(seed), lines=3000)
        bench, sent = Bench(text, self.LINE_TIME, bed=bed), []
        plain = Bench(text, self.LINE_TIME, bed=bed)
        plain.start()
        plain.finish()
        bench.start()
        for delay, delta in changes:
            bench.reactor.run(bench.reactor.now + delay)
            if bench.sd.work_timer is None:
                break
            sent.append((bench.reactor.now, delta))
            bench.script("SET_GCODE_OFFSET Z_ADJUST=%.3f MOVE=1" % (delta,))
            if pause is not None:
                bench.script("PAUSE", at=pause)
                self.wait_for_pause(bench)
                bench.reactor.register_callback(lambda eventtime: bench.park())
                bench.reactor.run(bench.reactor.now + 20.)
                bench.reactor.register_callback(lambda eventtime: bench.unpark())
                bench.reactor.run(bench.reactor.now + .1)
        bench.finish()
        self.assertEqual(bench.states[-1], ("complete",))
        return bench, plain, sent

    def test_a_z_offset_change_reaches_the_nozzle_within_the_short_queue(self) -> None:
        for seed, bed in itertools.product(range(6), (False, True)):
            with self.subTest(seed=seed, bed=bed):
                changes = [(random.Random(seed).uniform(3., 9.), .05), (4., -.02), (.3, .01), (5., -.05)]
                bench, plain, sent = self.change_z_offset(seed, changes, bed)
                # The same motion at the same times, but for the height
                self.assertAlmostEqual(bench.print_moves()[-1][1], plain.print_moves()[-1][1], delta=.05)
                offset_at = {}
                for step in range(int(100 * bench.print_moves()[0][0]), int(100 * bench.print_moves()[-1][1]), 7):
                    here, other = (position_at(each.queued, step / 100.) for each in (bench, plain))
                    self.assertLess(math.dist(here[:2], other[:2]), .02)
                    self.assertAlmostEqual(here[3], other[3], delta=.01)
                    offset_at[step / 100.] = here[2] - other[2]
                self.check_smooth(bench)
                for i, (when, _) in enumerate(sent):
                    total = sum(delta for _, delta in sent[:i + 1])
                    until = sent[i + 1][0] if i + 1 < len(sent) else 1e9
                    there = [at for at, offset in offset_at.items() if abs(offset - total) < 1e-4 and at > when]
                    if until - when > 3.:
                        self.assertLess(min(there), when + 2.7)
                self.assertAlmostEqual(list(offset_at.values())[-1], sum(delta for _, delta in sent), places=4)

    def test_a_pause_after_a_z_offset_change_keeps_it(self) -> None:
        for seed, pause in itertools.product(range(6), (.01, .5, 1.5, 3.)):
            with self.subTest(seed=seed, pause=pause):
                bench, plain, sent = self.change_z_offset(seed, [(5., .05), (6., -.02)], pause=pause)
                total = sum(delta for _, delta in sent)
                self.assertAlmostEqual(bench.print_moves()[-1][2].end_pos[2] - plain.print_moves()[-1][2].end_pos[2],
                                       total, places=6)
                self.assertAlmostEqual(sum(move.axes_d[3] for _, _, move in bench.print_moves()),
                                       sum(move.axes_d[3] for _, _, move in plain.print_moves()), places=3)
                self.assertGreater(bench.toolhead.print_hold.cuts, 0)

    def resumed(self, text, status, bed):
        """The print that a power-loss resume from the record in STATUS goes on with."""
        bench = Bench(text, self.LINE_TIME, bed=bed)
        gm, th = bench.gm, bench.toolhead
        gm.homing_position[:] = status["homing_position"]
        gm.base_position[:3] = status["homing_position"][:3]
        gm.speed_factor, gm.extrude_factor = status["speed_factor"], status["extrude_factor"]
        gm.absolute_coord, gm.allow_absolute_extrude = status["absolute_coordinates"], status["absolute_extrude"]
        gm.last_position[:3] = [p + b for p, b in zip(status["gcode_position"][:3], gm.base_position)]
        bench.reactor.register_callback(lambda eventtime: (gm.move_with_transform(gm.last_position, 100.),
                                                           th.wait_moves()))
        bench.reactor.run(bench.reactor.now + 60.)
        if status["absolute_extrude"]:
            gm.base_position[3] = gm.last_position[3] - status["gcode_position"][3] * gm.extrude_factor
        gm.speed = status["speed"]
        bench.sd.file_position = status["file_position"]
        th.print_hold.set_points_left(status["file_position"], json.loads(json.dumps(status["line_left"])))
        bench.start()
        bench.finish()
        self.assertEqual(bench.states[-1], ("complete",))
        return bench

    def filament_until(self, bench, when):
        return sum(position_at([each], when)[3] - each[2].start_pos[3] for each in bench.queued
                   if each[0] < when and each[2].axes_d[3] and not each[3])

    def assert_goes_on_where_it_stopped(self, bench, plain, text, bed):
        """Cuts the power now. What the resume prints is what the nozzle hadn't printed, from where it was."""
        when = bench.reactor.now
        status = json.loads(json.dumps(bench.toolhead.print_place.get_status(when)))
        last = last_extrusion(bench.queued, when)
        if last is None:
            self.assertEqual(status["file_position"], 0)
            return False
        nozzle = position_at(bench.queued, last)
        after = self.resumed(text, status, bed)
        first = next((move for _, _, move in after.print_moves() if move.axes_d[3] > 0.), None)
        if first is None:
            # All printed
            return True
        # Where the toolhead is sent before the file goes on
        start = after.print_moves()[0][2].start_pos
        for value, other in zip(start[:3], nozzle[:3]):
            self.assertAlmostEqual(value, other, delta=.015)
        # The toolhead's own height, but for a Z hop while the file prints
        height = position_at(bench.queued, when)[2]
        if bench.sd.work_timer is not None and abs(height - nozzle[2]) < toolhead.PLACE_HOP:
            height = nozzle[2]
        self.assertAlmostEqual(status["toolhead_position"][2], height, delta=.001)
        done = self.filament_until(bench, last)
        rest = sum(move.axes_d[3] for _, _, move in after.print_moves())
        whole = sum(move.axes_d[3] for _, _, move in plain.print_moves())
        self.assertAlmostEqual(done + rest, whole, delta=.002)
        self.assertLess(math.dist(first.start_pos[:3], nozzle[:3]), .2 if status["line_left"] else 400.)
        # The end of the file, move for move
        tail, rest = ([[round(v, 2) for v in line[1]] for line in each.printed()[-20:]] for each in (plain, after))
        self.assertEqual(rest, tail[-len(rest):])
        return True

    def test_a_power_loss_leaves_out_nothing_and_repeats_nothing(self) -> None:
        for seed, bed in itertools.product(range(6), (False, True)):
            rng = random.Random(seed)
            text = print_file(rng, lines=3000, absolute_e=seed % 2 == 1, barriers=seed > 3, travel=True)
            plain = Bench(text, self.LINE_TIME, bed=bed)
            plain.start()
            plain.finish()
            bench = Bench(text, self.LINE_TIME, bed=bed)
            bench.start()
            cuts = 0
            while bench.sd.work_timer is not None:
                bench.reactor.run(bench.reactor.now + rng.uniform(.5, 6.))
                with self.subTest(seed=seed, bed=bed, now=bench.reactor.now):
                    cuts += self.assert_goes_on_where_it_stopped(bench, plain, text, bed)
            self.assertGreater(cuts, 1)

    def test_a_power_loss_during_a_pause_goes_on_from_where_it_stopped(self) -> None:
        for seed, bed in itertools.product(range(4), (False, True)):
            rng = random.Random(seed)
            text = print_file(rng, lines=3000, travel=True)
            plain = Bench(text, self.LINE_TIME, bed=bed)
            plain.start()
            plain.finish()
            bench = Bench(text, self.LINE_TIME, bed=bed)
            bench.start()
            for _ in range(2):
                bench.reactor.run(bench.reactor.now + rng.uniform(2., 6.))
                if bench.sd.work_timer is None:
                    break
                bench.script("PAUSE")
                self.wait_for_pause(bench)
                bench.reactor.register_callback(lambda eventtime: bench.park())
                bench.reactor.run(bench.reactor.now + 20.)
                with self.subTest(seed=seed, bed=bed, now=bench.reactor.now):
                    when = bench.reactor.now
                    status = bench.toolhead.print_place.get_status(when)
                    nozzle = position_at(bench.queued, last_extrusion(bench.queued, when))
                    self.assertAlmostEqual(status["toolhead_position"][2], position_at(bench.queued, when)[2], places=4)
                    after = self.resumed(text, status, bed)
                    for value, other in zip(after.print_moves()[0][2].start_pos[:3], nozzle[:3]):
                        self.assertAlmostEqual(value, other, delta=.015)
                    printed = self.filament_until(bench, last_extrusion(bench.queued, when))
                    rest = sum(move.axes_d[3] for _, _, move in after.print_moves())
                    whole = sum(move.axes_d[3] for _, _, move in plain.print_moves())
                    self.assertAlmostEqual(printed + rest, whole, delta=.002)
                bench.reactor.register_callback(lambda eventtime: bench.unpark())
                bench.reactor.run(bench.reactor.now + 1.)

    def test_the_toolheads_height_is_its_own_as_a_long_pause_ends(self) -> None:
        """Plus 5, 2027-01-02: for 1.5 s as a print resumed, the record had the print's height with the nozzle still
        raised 5 mm over it. Klipper had forgotten the last move, and planned the way back down already."""
        bench = Bench(print_file(random.Random(8)), self.LINE_TIME)
        place = bench.toolhead.print_place
        bench.start()
        bench.reactor.run(bench.reactor.now + 6.)
        bench.script("PAUSE")
        self.wait_for_pause(bench)
        bench.reactor.register_callback(lambda eventtime: bench.park())
        seen = set()
        for step in range(1000):
            if step == 700:
                bench.reactor.register_callback(lambda eventtime: bench.unpark())
            bench.reactor.run(bench.reactor.now + .1)
            now = bench.reactor.now
            height, real = place.get_status(now)["toolhead_position"][2], position_at(bench.queued, now)[2]
            if bench.sd.work_timer is None or abs(height - real) >= toolhead.PLACE_HOP:
                self.assertAlmostEqual(height, real, places=4, msg=step)
            seen.add(bench.trapq_position(now)[0] is None)
        self.assertEqual(seen, {True, False})

    def test_the_place_stays_before_a_filament_change(self) -> None:
        bench = Bench(print_file(random.Random(8), lines=20000), self.LINE_TIME)
        place = bench.toolhead.print_place
        bench.start()
        bench.reactor.run(bench.reactor.now + 6.)
        bench.toolhead.print_hold.in_print = False
        bench.reactor.run(bench.reactor.now + 20.)
        before = place.get_status(bench.reactor.now)["file_position"]
        bench.reactor.run(bench.reactor.now + 4.)
        self.assertEqual(place.get_status(bench.reactor.now)["file_position"], before)
        bench.toolhead.print_hold.in_print = True
        bench.reactor.run(bench.reactor.now + 20.)
        self.assertGreater(place.get_status(bench.reactor.now)["file_position"], before)


if __name__ == "__main__":
    unittest.main()
