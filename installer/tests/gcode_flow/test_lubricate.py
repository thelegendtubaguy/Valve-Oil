"""Oiling the rods and greasing the screws (lubricate, installed as vo_lubricate) on every printer: where the toolhead
and the bed go, how a move stops, what refuses one, and when a job is due (issue #1030).

An operator has their hands in the printer during these jobs. The toolhead fits behind the bed only between narrow
limits and meets the cutter's lever on its side, the bed must not rise with the toolhead over it, and nothing may move
that the operator didn't just ask for."""
from __future__ import annotations

import time
import unittest
from unittest import mock

from installer.runtime.locking import acquire
from installer.tests.gcode_flow import checks, slicer
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup
from installer.tests.printer_geometry import REAR_LIMITS, TRAVEL

PRINTERS = (*FIRMWARE, "q2")
MINUTE = 60.
DAY = 24 * 3600.
Z_MAX = {"max4": 342., "plus5": 310., "smart5": 182., "q2": 265.}
BED_TOP = 5.
SAVED = "vo_lubrication"


class LubricateTests(checks.FlowTestCase):
    def printer(self, printer_id="max4", *, homed="xyz", at=(150., 150., 20.), variables=None):
        printer = FlowPrinter(printer_id, box=BoxSetup(), variables=variables)
        printer.idle(at=at)
        printer.toolhead.homed.intersection_update(homed)
        printer.responses.lines.clear()
        return printer

    def status(self, printer):
        return printer.status("vo_lubricate")

    def position(self, printer):
        return tuple(round(v, 3) for v in printer.toolhead.get_position()[:3])

    def stop_after(self, printer, seconds):
        """Press Stop that long from now, as a client does while the move's command runs. The time it was pressed."""
        pressed = []

        def press(eventtime):
            pressed.append(eventtime)
            printer.lookup_object("webhooks").call("vo_lubricate/stop")
            return printer.reactor.NEVER
        printer.reactor.register_timer(press, printer.reactor.monotonic() + seconds)
        return pressed

    def own(self, move):
        """Whether the module sent the move itself, rather than a home or a macro it ran."""
        return move.stack[-1].split()[0] == "VO_LUBRICATE"

    def ready(self, printer, job):
        printer.responses.lines.clear()
        printer.operator(f"VO_LUBRICATE JOB={job}")
        checks.assert_no_errors(self, printer)

    # --------------------------------------------------------- getting ready
    def test_the_toolhead_is_at_the_chute_before_the_bed_moves(self):
        """The bed rises to just below the nozzle for the screws, so the toolhead leaves first, and only what isn't
        homed is homed."""
        for printer_id in PRINTERS:
            for job in ("rods", "screws"):
                for homed, at, homes in (("", "bed", ["G28 X Y", "G28 Z"]), ("xy", "bed", ["G28 Z"]),
                                         ("xyz", "bed", []), ("z", "chute", ["G28 X Y"]), ("xyz", "low", [])):
                    with self.subTest(printer=printer_id, job=job, homed=homed, at=at):
                        printer = self.printer(printer_id, homed=homed)
                        if at == "chute":
                            printer.toolhead.set_position([*checks.chute(printer), 20., 0.])
                        if at == "low":
                            printer.toolhead.set_position([90., 90., .2, 0.])
                        since = len(printer.toolhead.moves)
                        self.ready(printer, job)
                        self.assertEqual([c.line for c in printer.trace if c.name == "G28"], homes)
                        checks.assert_rear_moves_around_the_chute(self, printer)
                        x, y, z = self.position(printer)
                        self.assertEqual((x, y), checks.park(printer))
                        self.assertEqual(z, BED_TOP if job == "screws" else (Z_MAX[printer_id] - 10.) / 2.)
                        moves = printer.toolhead.moves[since:]
                        crossing = [i for i, m in enumerate(moves) if m.start[:2] != m.end[:2]]
                        bed = [i for i, m in enumerate(moves) if self.own(m) and max(m.start[2], m.end[2]) > BED_TOP]
                        self.assertTrue(crossing)
                        self.assertGreater(min(bed, default=len(moves)), max(crossing),
                                           "the bed moved before the toolhead was at the chute")
                        if at == "low":
                            self.assertEqual({moves[i].start[2] for i in crossing}, {BED_TOP})
                        self.assertEqual(self.status(printer)["next"], "spread" if job == "rods" else "down")

    def test_a_lower_bed_stays_for_the_rods(self):
        printer = self.printer(at=(150., 150., 300.))
        self.ready(printer, "rods")
        self.assertEqual(self.position(printer)[2], 300.)

    def test_the_motors_stay_on_while_the_operator_works_and_no_longer_than_30_minutes(self):
        """The motors turn off after 5 idle minutes, less than greasing takes. Z would be unknown, and the next press
        would send the bed up against the nozzle."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                self.ready(printer, "screws")
                printer.trace.clear()
                printer.reactor.advance(printer.reactor.monotonic() + 25 * MINUTE)
                self.assertEqual(printer.status("toolhead")["homed_axes"], "xyz")
                printer.operator("VO_LUBRICATE JOB=screws MOVE=down")
                self.assertEqual([c.line for c in printer.trace if c.name == "G28"], [])
                printer.reactor.advance(printer.reactor.monotonic() + 25 * MINUTE)
                self.assertEqual(self.status(printer)["next"], "up")
                printer.reactor.advance(printer.reactor.monotonic() + 10 * MINUTE)
                self.assertEqual(printer.status("toolhead")["homed_axes"], "")
                self.assertEqual((self.status(printer)["next"], self.status(printer)["screws"]["done"]), (None, None))

    # ------------------------------------------------------------- the rods
    def test_the_sweeps_reach_along_both_axes_and_stay_off_the_rear_and_the_cutter(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                self.ready(printer, "rods")
                since = len(printer.toolhead.moves)
                started = printer.reactor.monotonic()
                printer.operator("VO_LUBRICATE JOB=rods MOVE=spread")
                checks.assert_no_errors(self, printer)
                checks.assert_rear_moves_around_the_chute(self, printer)
                moves = printer.toolhead.moves[since:]
                pieces = [m for m in moves if self.own(m)]
                self.assertTrue(pieces)
                profile = printer.lookup_object("gcode_macro _vo_printer").variables
                guard, side = profile["cutter_guard_x"], profile["cutter_side"]
                rear = REAR_LIMITS[printer_id][0][0]
                for m in pieces:
                    self.assertLessEqual(m.speed, 50.)
                    self.assertEqual(sum(a != b for a, b in zip(m.start[:3], m.end[:3])), 1)
                    self.assertGreater((m.end[0] - guard) * side, 0.)
                    self.assertLess(m.end[1], rear)
                for axis, index in (("X", 0), ("Y", 1)):
                    low, high = TRAVEL[printer_id][axis]
                    ends = [m.end[index] for m in pieces if m.start[index] != m.end[index]]
                    self.assertGreater((max(ends) - min(ends)) / (high - low), .8)
                    turns = sum(1 for m in pieces if m.end[index] in (min(ends), max(ends))
                                and m.start[index] != m.end[index])
                    self.assertGreaterEqual(turns, 8)
                self.assertEqual(self.position(printer)[:2], checks.park(printer))
                self.assertLess(printer.reactor.monotonic() - started, 180.)
                status = self.status(printer)
                self.assertAlmostEqual(status["rods"]["done"], time.time(), delta=60)
                self.assertEqual((status["moving"], status["next"], status["screws"]["done"]), (None, None, None))

    def test_a_second_press_doesnt_sweep_again(self):
        """Two screens can both send the move. Klipper runs the second once the first has ended, with the operator's
        hands perhaps back in the printer."""
        printer = self.printer()
        self.ready(printer, "rods")
        printer.operator("VO_LUBRICATE JOB=rods MOVE=spread")
        moves = len(printer.toolhead.moves)
        with self.assertRaisesRegex(printer.command_error, "isn't ready"):
            printer.run("VO_LUBRICATE JOB=rods MOVE=spread")
        self.ready(printer, "screws")
        printer.operator("VO_LUBRICATE JOB=screws MOVE=down")
        low = len(printer.toolhead.moves)
        with self.assertRaisesRegex(printer.command_error, "isn't ready"):
            printer.run("VO_LUBRICATE JOB=screws MOVE=down")
        self.assertGreater(low, moves)
        self.assertEqual(len(printer.toolhead.moves), low)

    # ----------------------------------------------------------- the screws
    def test_the_bed_goes_down_and_up_and_only_then_are_the_screws_done(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                self.ready(printer, "screws")
                parked = self.position(printer)[:2]
                printer.operator("VO_LUBRICATE JOB=screws MOVE=down")
                self.assertEqual(self.position(printer), (*parked, Z_MAX[printer_id] - 10.))
                self.assertIsNone(self.status(printer)["screws"]["done"])
                self.assertEqual(self.status(printer)["covered"]["z"], [BED_TOP, Z_MAX[printer_id] - 10.])
                printer.operator("VO_LUBRICATE JOB=screws MOVE=up")
                checks.assert_no_errors(self, printer)
                self.assertEqual(self.position(printer), (*parked, BED_TOP))
                self.assertIsNotNone(self.status(printer)["screws"]["done"])
                self.assertIsNone(self.status(printer)["rods"]["done"])

    # ------------------------------------------------------------- stopping
    def test_stop_ends_a_move_within_a_second_and_records_nothing(self):
        for printer_id in PRINTERS:
            for job, move in (("rods", "spread"), ("screws", "down")):
                with self.subTest(printer=printer_id, job=job):
                    printer = self.printer(printer_id)
                    self.ready(printer, job)
                    since = len(printer.toolhead.moves)
                    pressed = self.stop_after(printer, 12.)
                    printer.operator(f"VO_LUBRICATE JOB={job} MOVE={move}")
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(len(pressed), 1)
                    self.assertGreater(len(printer.toolhead.moves), since)
                    self.assertLessEqual(printer.toolhead.moves[-1].print_time - pressed[0], 1.)
                    status = self.status(printer)
                    self.assertEqual((status["moving"], status["stopping"], status["next"], status[job]["done"]),
                                     (None, False, move, None))
                    # The same move goes on from there, without a home.
                    printer.trace.clear()
                    printer.operator(f"VO_LUBRICATE JOB={job} MOVE={move}")
                    checks.assert_no_errors(self, printer)
                    checks.assert_rear_moves_around_the_chute(self, printer)
                    self.assertEqual([c.line for c in printer.trace if c.name == "G28"], [])

    def test_stop_during_the_home_ends_the_job_once_it_has_homed(self):
        printer = self.printer(homed="")
        home = printer.gcode.register_command("G28", None)

        def stopped_while_homing(gcmd):
            printer.lookup_object("webhooks").call("vo_lubricate/stop")
            home(gcmd)
        printer.gcode.register_command("G28", stopped_while_homing)
        printer.operator("VO_LUBRICATE JOB=screws")
        checks.assert_no_errors(self, printer)
        self.assertEqual([c.line for c in printer.trace if c.name == "G28"], ["G28 X Y"])
        self.assertEqual((self.status(printer)["next"], self.status(printer)["moving"]), (None, None))

    def test_a_stop_with_nothing_moving_doesnt_stop_the_next_move(self):
        printer = self.printer()
        printer.lookup_object("webhooks").call("vo_lubricate/stop")
        self.ready(printer, "screws")
        self.assertEqual(self.status(printer)["next"], "down")

    # ------------------------------------------------------------- refusals
    def assert_refused(self, printer, message, line="VO_LUBRICATE JOB=rods"):
        moves = len(printer.toolhead.moves)
        with self.assertRaisesRegex(printer.command_error, message):
            printer.run(line)
        self.assertEqual(len(printer.toolhead.moves), moves)
        self.assertIsNone(self.status(printer)["moving"])

    def test_a_print_a_dry_a_box_flow_or_the_installer_refuses_a_move(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id, during="pause"):
                printer = self.printer(printer_id)
                printer.start_print(slicer.print_with_pause("orca", printer_id).text, nozzle=220.)
                self.assertEqual(printer.status("print_stats")["state"], "paused")
                self.assert_refused(printer, "a print is printing or paused")
                printer.operator("RESUME")
                self.assertEqual(printer.status("print_stats")["state"], "complete")
            with self.subTest(printer=printer_id, during="dry"):
                printer = self.printer(printer_id)
                printer.command("VO_BED_DRY TEMP=50 HOURS=2")
                self.assert_refused(printer, "filament dries on the bed")
            with self.subTest(printer=printer_id, during="installer"):
                printer = self.printer(printer_id, homed="")
                with acquire(printer.root / ".vo_installer.lock"):
                    self.assert_refused(printer, "installer is running")
        printer = FlowPrinter("max4", box=BoxSetup(boxes=1, enable_box=1, loaded_slot="slot16", current_tool=-1,
                                                   hub=None, inlets=frozenset()), filament_detected=False)
        printer.idle()
        printer.command("LOAD_FILAMENT_CONTROL SLOT=0")
        self.assertTrue(printer.status("vo_box_motion")["task"]["is_paused"])
        self.assert_refused(printer, "a QIDI Box flow runs or waits")

    def test_wrong_words_are_refused(self):
        printer = self.printer()
        for line, message in (("VO_LUBRICATE", "JOB must be"), ("VO_LUBRICATE JOB=fans", "JOB must be"),
                              ("VO_LUBRICATE JOB=rods MOVE=down", "MOVE must be"),
                              ("VO_LUBRICATE JOB=screws MOVE=up", "isn't ready")):
            with self.subTest(line=line):
                self.assert_refused(printer, message, line)

    def test_a_print_start_ends_the_job(self):
        printer = self.printer()
        self.ready(printer, "screws")
        printer.operator("VO_LUBRICATE JOB=screws MOVE=down")
        printer.start_print("G1 X160 Y150 E0.5 F3000\n")
        self.assert_refused(printer, "isn't ready", "VO_LUBRICATE JOB=screws MOVE=up")

    # ------------------------------------------------------------ what's due
    def test_a_job_is_due_after_its_days_and_a_print(self):
        now = 1.80e9
        with mock.patch("time.time", side_effect=lambda: clock[0]):
            clock = [now]
            printer = self.printer()
            due = lambda job="rods": self.status(printer)[job]["due"]
            clock[0] = now + 400 * DAY
            self.assertFalse(due(), "nothing has printed")
            printer.start_print("G1 X160 Y150 E0.5 F3000\n")
            self.assertTrue(due() and due("screws"))
            clock[0] = now + 27 * DAY
            self.assertFalse(due(), "due before 4 weeks from the first start")
            clock[0] = now + 29 * DAY
            self.assertTrue(due() and not due("screws"))
            printer.command("VO_LUBRICATE_RECORD JOB=rods SKIP=1")
            clock[0] = now + 56 * DAY
            self.assertFalse(due(), "a skipped job is due again after its whole time")
            clock[0] = now + 58 * DAY
            self.assertTrue(due())
            printer.command("VO_LUBRICATE_RECORD JOB=rods")
            self.assertEqual(self.status(printer)["rods"]["done"], now + 58 * DAY)
            clock[0] = now + 98 * DAY
            self.assertFalse(due(), "nothing has printed since")
            printer.start_print("G1 X160 Y150 E0.5 F3000\n")
            self.assertTrue(due())
            clock[0] = now
            self.assertFalse(due(), "the clock reads earlier than the last date")
            clock[0] = now + 98 * DAY
            printer.command("VO_LUBRICATE_RECORD JOB=rods EVERY=0")
            self.assertFalse(due())
            printer.command("VO_LUBRICATE_RECORD JOB=rods EVERY=14")
            self.assertTrue(due())
            with self.assertRaisesRegex(printer.command_error, "EVERY must be"):
                printer.run("VO_LUBRICATE_RECORD JOB=rods EVERY=5")
            # Recorded by mistake.
            printer.command("VO_LUBRICATE_RECORD JOB=rods")
            self.assertTrue(not due() and self.status(printer)["rods"]["undo"])
            printer.command("VO_LUBRICATE_RECORD JOB=rods UNDO=1")
            self.assertTrue(due() and not self.status(printer)["rods"]["undo"])
            self.assertEqual(self.status(printer)["rods"]["done"], now + 58 * DAY)
            with self.assertRaisesRegex(printer.command_error, "nothing to undo"):
                printer.run("VO_LUBRICATE_RECORD JOB=rods UNDO=1")
            # A restart reads back the same.
            before, saved = self.status(printer), printer.variables()[SAVED]
            printer = self.printer(variables={SAVED: saved})
            self.assertEqual(self.status(printer), before)

    def test_unreadable_saved_values_start_over(self):
        for saved in ("nonsense", {"rods": 4, "screws": {"done": "yesterday", "days": 12, "before": 3}}, [1]):
            with self.subTest(saved=saved):
                status = self.status(self.printer(variables={SAVED: saved}))
                self.assertEqual([(status[job]["done"], status[job]["days"], status[job]["due"], status[job]["undo"])
                                  for job in ("rods", "screws")], [(None, 28, False, False), (None, 90, False, False)])

    def test_counting_waits_for_a_clock_that_is_set(self):
        """A board without a battery clock starts in the past. Counted from there, both jobs would be due at once."""
        with mock.patch("time.time", side_effect=lambda: clock[0]):
            clock = [1.0e9]
            printer = self.printer()
            clock[0] = 1.80e9
            printer.start_print("G1 X160 Y150 E0.5 F3000\n")
            self.assertFalse(self.status(printer)["rods"]["due"])
            clock[0] += 29 * DAY
            self.assertTrue(self.status(printer)["rods"]["due"])


if __name__ == "__main__":
    unittest.main()
