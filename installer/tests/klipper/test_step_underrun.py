"""Valve Oil's Klipper notices when it generates steps behind the boards' clocks.

QIDI's mainboards run steps that arrive late at once instead of shutting down, so a main-loop block longer than the
steps already sent ends in a burst that can slip the Max 4's X/Y motors (issue #454). motion_queuing hands each step
generation that starts behind the MCU to vo_klipper_health, which reports it as an underrun only if the toolhead or an
extruder had moves in that span."""
from __future__ import annotations

import contextlib
import math
import types
import unittest

from installer.tests.helpers import REPO_ROOT, load_source

chelper = types.ModuleType("chelper")
motion_queuing = load_source(
    "vo_test_motion_queuing", REPO_ROOT / "klipper" / "klippy" / "extras" / "motion_queuing.py",
    stand_ins={"chelper": chelper})
_extras = types.ModuleType("extras")
_extras.motion_queuing = motion_queuing
_kinematics = types.ModuleType("kinematics")
_kinematics.extruder = types.ModuleType("kinematics.extruder")
toolhead = load_source(
    "vo_test_toolhead", REPO_ROOT / "klipper" / "klippy" / "toolhead.py",
    stand_ins={"chelper": chelper, "mcu": types.ModuleType("mcu"), "kinematics": _kinematics,
               "kinematics.extruder": _kinematics.extruder, "extras": _extras,
               "extras.motion_queuing": motion_queuing})


class Reactor:
    NEVER = 9999999999999999.

    def __init__(self):
        self.now = 100.
        self.callbacks = []

    def monotonic(self):
        return self.now

    def register_callback(self, callback):
        self.callbacks.append(callback)

    def assert_no_pause(self):
        return contextlib.nullcontext()

    def run_callbacks(self):
        callbacks, self.callbacks = self.callbacks, []
        for callback in callbacks:
            callback(self.now)


class MCU:
    """Print time runs with the reactor's clock, offset by `lag`."""

    def __init__(self, reactor, lag=0.):
        self.reactor = reactor
        self.lag = lag

    def estimated_print_time(self, eventtime):
        return eventtime - self.lag


class Printer:
    def __init__(self):
        self.events = []

    def send_event(self, event, *params):
        self.events.append((event,) + params)


class LateStepGenerationTest(unittest.TestCase):
    def queuing(self, last_step_gen_time, can_pause=True):
        mq = object.__new__(motion_queuing.PrinterMotionQueuing)
        mq.printer = Printer()
        mq.reactor = Reactor()
        mq.mcu = MCU(mq.reactor)
        mq.can_pause = can_pause
        mq.flush_callbacks = []
        mq.trapqs = []
        mq.kin_flush_delay = motion_queuing.SDS_CHECK_TIME
        mq.clear_history_time = 0.
        mq.steppersyncmgr = None
        mq.steppersyncmgr_gen_steps = lambda *args: 0
        mq.trapq_finalize_moves = lambda *args: None
        mq.last_flush_time = last_step_gen_time
        mq.last_step_gen_time = last_step_gen_time
        return mq

    def test_steps_generated_behind_the_mcu_are_handed_on(self) -> None:
        # The steps sent ran out at print time 99.5, and the loop came back at 100.
        mq = self.queuing(99.5)
        mq._advance_flush_time(0., 102.2)
        self.assertEqual(mq.printer.events, [])
        mq.reactor.run_callbacks()
        self.assertEqual(mq.printer.events, [("vo_motion_queuing:late_step_gen", 99.5, 100.)])
        self.assertEqual(mq.last_step_gen_time, 102.2)

    def test_steps_generated_ahead_of_the_mcu_are_not(self) -> None:
        mq = self.queuing(101.)
        mq._advance_flush_time(0., 102.2)
        mq.reactor.run_callbacks()
        self.assertEqual(mq.printer.events, [])
        self.assertEqual(mq.reactor.callbacks, [])

    def test_a_flush_that_generates_nothing_new_is_not_checked(self) -> None:
        mq = self.queuing(99.5)
        mq._advance_flush_time(99.)
        mq.reactor.run_callbacks()
        self.assertEqual(mq.printer.events, [])

    def test_batch_mode_and_shutdown_are_not_checked(self) -> None:
        mq = self.queuing(99.5, can_pause=False)
        mq._advance_flush_time(0., 102.2)
        mq.reactor.run_callbacks()
        self.assertEqual(mq.printer.events, [])


class CatchUpTest(unittest.TestCase):
    """After a main-loop block the step lead is short. Step generation tops it back up in one go instead of a quarter
    second per turn, since other work can hold the loop longer than that between turns: on the Max 4 an accelerometer's
    backlog after a 1.5 s block during a resonance test held it for about 0.47 s at a time, and a 0.25 s batch per turn
    drained the lead from +0.65 s until the boards ran out."""

    def flush(self, lead, planned=3.6):
        mq = LateStepGenerationTest.queuing(None, 100. + lead)
        mq.need_step_gen_time = mq.need_flush_time = 100. + planned
        mq.do_kick_flush_timer = False
        mq._flush_handler(mq.reactor.now)
        return mq.last_step_gen_time - 100.

    def test_a_short_lead_is_topped_up_at_once(self) -> None:
        self.assertAlmostEqual(self.flush(0.65), motion_queuing.BGFLUSH_SG_HIGH_TIME)

    def test_a_lead_near_its_low_mark_is_batched_from_the_last(self) -> None:
        self.assertAlmostEqual(self.flush(1.8), 2.05)
        self.assertAlmostEqual(self.flush(1.95), 2.2)

    def test_no_more_than_the_planned_moves(self) -> None:
        self.assertAlmostEqual(self.flush(0.65, planned=1.), 1. - 2 * motion_queuing.SDS_CHECK_TIME)

    def generations(self, lead, planned=3.6):
        """The step generation calls one flush makes: (flush time, generated to, partial), print times from 100."""
        mq = LateStepGenerationTest.queuing(None, 100. + lead)
        mq.need_step_gen_time = mq.need_flush_time = 100. + planned
        mq.do_kick_flush_timer = False
        calls = []

        def gen_steps(ssm, flush_time, step_gen_time, clear_history_time, partial):
            calls.append((round(flush_time - 100., 6), round(step_gen_time - 100., 6), partial))
            return 0
        mq.steppersyncmgr_gen_steps = gen_steps
        mq._flush_handler(mq.reactor.now)
        return calls

    def test_the_first_part_is_sent_before_the_rest_is_generated(self) -> None:
        # A catch-up, at a motion start (the last steps generated are behind the boards) or after a block, first
        # generates the steps up to 0.7 s ahead. steppersyncmgr_gen_steps hands a call's steps to the serial queue
        # before it returns, so they go out before the second call generates the rest of the 2.2 s.
        first = motion_queuing.BGFLUSH_SG_FIRST_TIME
        high = motion_queuing.BGFLUSH_SG_HIGH_TIME
        flush_lag = motion_queuing.STEPCOMPRESS_FLUSH_TIME
        for lead in (-0.5, 0., 0.25, 0.65):
            self.assertEqual(self.generations(lead), [(round(first - flush_lag, 6), first, True),
                                                      (round(high - flush_lag, 6), high, False)], lead)

    def test_a_catch_up_that_starts_past_the_first_part_is_one_call(self) -> None:
        self.assertEqual(self.generations(1.), [(2.15, 2.2, False)])
        self.assertEqual(self.generations(0.5, planned=0.6), [(0.548, 0.598, False)])


class TimedReactor(Reactor):
    """A reactor whose clock moves only when the test moves it, running timers as it passes them."""
    NOW = 0.

    def __init__(self):
        super().__init__()
        self.timers = []

    def register_timer(self, callback, waketime=Reactor.NEVER):
        timer = types.SimpleNamespace(callback=callback, waketime=waketime)
        self.timers.append(timer)
        return timer

    def update_timer(self, timer, waketime):
        timer.waketime = waketime

    def unregister_timer(self, timer):
        self.timers.remove(timer)

    def pause(self, waketime):
        while True:
            due = [timer for timer in self.timers if timer.waketime <= waketime]
            if not due:
                break
            timer = min(due, key=lambda timer: timer.waketime)
            self.now = max(self.now, timer.waketime)
            waketime_next = timer.callback(self.now)
            if timer in self.timers:
                timer.waketime = waketime_next
        self.now = max(self.now, waketime)
        return self.now


class Extruder:
    def calc_junction(self, prev_move, move, e_index):
        return 999999999.9

    def check_move(self, move, e_index):
        pass

    def process_move(self, print_time, move, e_index):
        pass


class PrintFileTimingTest(unittest.TestCase):
    """Valve Oil's Klipper plans 2.5 s of moves and generates steps up to 2.2 s ahead, and when step generation reaches
    the end of the planned moves it ends them with a stop. The lookahead sends moves 0.15 s at a time, timed at their
    commanded speed. Issue #686: on a Max 4, infill of 0.4-0.6 mm lines at F27000 runs at about 50 mm/s, so 0.15 s at
    commanded speed was about 115 lines, which took the Max 4 (2.6 ms a line) as long to read as the 0.3 s between the
    two leads, or longer. The toolhead stopped for seconds in the middle of the infill, and on 26.12.03.2 X and Y
    slipped around two of those stops."""

    LINE_TIME = 0.003   # main loop per G-code line on the Max 4, with margin
    YIELD_TIME = 0.025  # the print file's reader lets timers run this often

    def printer(self):
        reactor = TimedReactor()
        mcu = MCU(reactor)
        mq = object.__new__(motion_queuing.PrinterMotionQueuing)
        mq.printer = Printer()
        mq.reactor = reactor
        mq.mcu = mcu
        mq.can_pause = True
        mq.trapqs = []
        mq.flush_callbacks = []
        mq.kin_flush_delay = 0.025
        mq.clear_history_time = 0.
        mq.steppersyncmgr = None
        mq.steppersyncmgr_gen_steps = lambda *args: 0
        mq.trapq_finalize_moves = lambda *args: None
        mq.do_kick_flush_timer = True
        mq.last_flush_time = mq.last_step_gen_time = reactor.now
        mq.need_flush_time = mq.need_step_gen_time = reactor.now
        mq.flush_timer = reactor.register_timer(mq._flush_handler)
        th = object.__new__(toolhead.ToolHead)
        th.printer = mq.printer
        th.reactor = reactor
        th.mcu = mcu
        th.all_mcus = [mcu]
        th.lookahead = toolhead.LookAheadQueue()
        th.lookahead.set_flush_time(toolhead.BUFFER_TIME_HIGH)
        th.commanded_pos = [0., 0., 0., 0.]
        th.max_velocity = 565.
        th.max_accel = 10000.
        th.min_cruise_ratio = 0.5
        th.square_corner_velocity = 9.
        th._calc_junction_deviation()
        th.check_stall_time = 0.
        th.print_stall = 0
        th.can_pause = True
        th.need_check_pause = -1.
        th.print_time = reactor.now
        th.special_queuing_state = "NeedPrime"
        th.priming_timer = None
        th.motion_queuing = mq
        mq.flush_callbacks.append(th._handle_step_flush)
        th.trapq = None
        th.planned = []
        th.end_speeds = []
        th.trapq_append = self.plan(th)
        th.extra_axes = [Extruder()]
        th.kin = types.SimpleNamespace(check_move=lambda move: None)
        th.e_enable = False
        return th

    @staticmethod
    def plan(th):
        def trapq_append(trapq, start, accel_t, cruise_t, decel_t, *rest):
            cruise_v, accel = rest[-2:]
            th.planned.append((start, start + accel_t + cruise_t + decel_t))
            th.end_speeds.append(cruise_v - accel * decel_t)
        return trapq_append

    def read(self, th, moves, speed, line_time=LINE_TIME):
        reactor = th.reactor
        since_yield = 0.
        for x, y in moves:
            reactor.now += line_time
            since_yield += line_time
            th.move([x, y, 0., 0.], speed)
            if since_yield >= self.YIELD_TIME:
                since_yield = 0.
                reactor.pause(reactor.now)

    def standstills(self, th):
        planned = sorted(th.planned)
        return [round(start - end, 2) for (_, end), (start, _) in zip(planned, planned[1:]) if start - end > 0.05]

    @staticmethod
    def infill(rows):
        """Rows of 0.4 mm lines along a 2 mm wave, as in the infill of issue #686."""
        moves = [(10., 10.)]
        for row in range(rows):
            xs = [10. + 0.4 * i for i in range(700)]
            if row % 2:
                xs.reverse()
            moves += [(x, 10. + 3. * row + 0.6 * math.sin(math.pi * x)) for x in xs]
        return moves

    def test_short_slow_lines_keep_the_toolhead_moving(self) -> None:
        th = self.printer()
        self.read(th, self.infill(12), 27000. / 60.)
        self.assertEqual(self.standstills(th), [])
        self.assertEqual(th.print_stall, 0)

    def walls(self, layers):
        """Each layer: infill of long lines, then a fuzzy skin wall of 0.05 mm lines that runs at about 50 mm/s."""
        e = 0.
        for layer in range(layers):
            for speed, points in (
                    (270., [(125. if i % 2 else 50., 60. + 0.4 * i) for i in range(20)]),
                    (50., [(50. + 0.05 * i, 50. + 0.3 * math.sin(0.05 * i)) for i in range(1100)])):
                for x, y in points:
                    e += .001
                    yield [x, y, 0., e], speed

    def print_walls(self, line_time, paced=True, layers=8, hold=None):
        """Prints the walls from a file, with the main loop held `hold` s now and then."""
        th = self.printer()
        reactor = th.reactor
        self.stopped = []
        th.printer.send_event = lambda event, *params: self.stopped.append(params[0]) \
            if event == "toolhead:print_stopped" else None
        sdcard = types.SimpleNamespace(cmd_from_sd=True, file_position=77)
        if paced:
            th.print_pace = toolhead.PrintFilePace(th, sdcard)
        self.queued = []
        since_yield = 0.
        for i, (position, speed) in enumerate(self.walls(layers)):
            wait = line_time + (hold if hold and i % 300 == 299 else 0.)
            reactor.now += wait
            since_yield += wait
            th.move(position, speed)
            if i > 1000:
                self.queued.append(th.print_time - reactor.now)
            if since_yield >= self.YIELD_TIME:
                since_yield = 0.
                reactor.pause(reactor.now)
                reactor.run_callbacks()
        return th

    def test_walls_read_slower_than_printed_never_stop_the_toolhead(self) -> None:
        # A Q2 printing fuzzy skin at 0.001 mm resolution took about 2.3 ms to read each move of its walls, longer than
        # they took to print, and with 2.5 s of moves planned it stood still for up to 3 s in seven of them.
        self.assertEqual(self.print_walls(0.0022, paced=False).print_stall, 8)
        for line_time, hold in ((0.0022, None), (0.0022, .25), (0.004, None), (0.004, .25), (0.008, None)):
            with self.subTest(line_time=line_time, hold=hold):
                th = self.print_walls(line_time, hold=hold)
                self.assertEqual((th.print_stall, self.standstills(th), th.print_pace.stops), (0, [], 0))
                self.assertGreater(min(self.queued), motion_queuing.BGFLUSH_SG_LOW_TIME)
                self.assertLess(max(self.queued), toolhead.BUFFER_TIME_PRINT + 0.5)

    def test_moves_read_in_time_keep_their_speed(self) -> None:
        for line_time in (0.0002, 0.0012):
            with self.subTest(line_time=line_time):
                self.assertEqual(self.print_walls(line_time).print_pace.slowed, 0)

    def test_a_slowdown_to_nothing_isnt_reported_as_a_stop(self) -> None:
        """Plus 5, 2027-01-02: a print whose toolhead never stood still had "stopped for 0.0 s" at its start and end."""
        reports = []
        th = types.SimpleNamespace(
            reactor=types.SimpleNamespace(register_callback=lambda callback: callback(0.)), commanded_pos=[0., 0., 1., 0.],
            printer=types.SimpleNamespace(send_event=lambda event, report: reports.append(report["still_time"])))
        pace = toolhead.PrintFilePace(th, types.SimpleNamespace(cmd_from_sd=True, file_position=0))
        for still_time in (0., .03, .4):
            pace.stop = [0., True]
            pace.note_restart(still_time)
        self.assertEqual((reports, pace.stops), ([.4], 1))

    def test_moves_that_arent_from_a_print_file_keep_the_short_queue(self) -> None:
        th = self.printer()
        th.print_pace = toolhead.PrintFilePace(th, types.SimpleNamespace(cmd_from_sd=False, file_position=0))
        self.read(th, self.infill(4), 200.)
        self.assertLess(th.print_time - th.reactor.now, toolhead.BUFFER_TIME_HIGH + 0.2)
        self.assertEqual(th.print_pace.moves, 0)

    def test_a_stop_while_the_file_is_read_is_reported_and_a_wait_is_not(self) -> None:
        for waited, stops in ((0., 1), (1., 0)):
            with self.subTest(waited=waited):
                th = self.print_walls(0.001, layers=2)
                reactor = th.reactor
                # The main loop is held until the moves run out, then the file goes on at once or after a wait
                reactor.now += 8.
                reactor.pause(reactor.now)
                reactor.pause(reactor.now + waited)
                x, y, z, e = th.commanded_pos
                for i in range(1, 3000):
                    reactor.now += .001
                    th.move([x + .05 * i, y, z, e + .001 * i], 50.)
                    reactor.pause(reactor.now)
                    reactor.run_callbacks()
                self.assertEqual((len(self.stopped), th.print_pace.stops), (stops, stops))
                if stops:
                    self.assertGreater(self.stopped[0]["still_time"], 1.)
                    self.assertEqual(self.stopped[0]["file_position"], 77)

    def moving(self):
        """A toolhead in the middle of the infill, with planned moves and moves still in the lookahead, read fast enough
        that the planned moves never ran out."""
        th = self.printer()
        self.read(th, self.infill(4), 27000. / 60., line_time=0.001)
        self.assertEqual(th.special_queuing_state, "")
        self.assertTrue(th.lookahead.queue)
        return th

    def end(self, th):
        return th.print_time - th.motion_queuing.get_kin_flush_delay()

    def test_moves_ready_in_the_lookahead_go_out_without_a_stop(self) -> None:
        th = self.moving()
        planned_end = th.print_time
        th._handle_step_flush(self.end(th), self.end(th))
        self.assertEqual(th.special_queuing_state, "")
        self.assertGreater(th.print_time, planned_end)
        self.assertGreater(th.end_speeds[-1], 1.)

    def test_moves_that_stop_coming_end_in_a_stop(self) -> None:
        # The reader stops feeding moves (the file ends, or the main loop is held). Each step generation that reaches
        # the planned moves sends what is ready, until nothing is, and then the rest goes out ending at a standstill.
        th = self.moving()
        for _ in range(100):
            if th.special_queuing_state:
                break
            th._handle_step_flush(self.end(th), self.end(th))
        self.assertEqual(th.special_queuing_state, "NeedPrime")
        self.assertFalse(th.lookahead.queue)
        self.assertAlmostEqual(th.end_speeds[-1], 0., places=6)

    def test_steps_past_what_is_ready_still_end_in_a_stop(self) -> None:
        # Step generation can be asked past the moves that are ready, as after a main-loop block. Sending them isn't
        # enough, so everything planned goes out ending at a standstill rather than leaving steps without an end.
        th = self.moving()
        th._handle_step_flush(self.end(th) + 10., self.end(th) + 10.)
        self.assertEqual(th.special_queuing_state, "NeedPrime")
        self.assertFalse(th.lookahead.queue)
        self.assertAlmostEqual(th.end_speeds[-1], 0., places=6)

if __name__ == "__main__":
    unittest.main()
