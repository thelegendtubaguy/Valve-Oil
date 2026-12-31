from __future__ import annotations

import logging
import types
import unittest

from installer.tests.klipper import closed_loop_drivers
from installer.tests.klipper_fakes import CommandError, Reactor, load_extra


step_loss_monitor = load_extra("step_loss_monitor")
printer_warnings = load_extra("printer_warnings")

NEVER = 9999999999999999.
ADDRS = {"x": 1, "y": 3}


def reply(addr, value):
    frame = [0xfb, addr, 0x39] + list(value.to_bytes(4, "big", signed=True))
    return bytes(frame + [sum(frame) & 0xff])


class ClInterface:
    """QIDI's cl_interface queue: one request on the bus at a time."""

    def __init__(self):
        self.name2addr = dict(ADDRS)
        self.sent = []

    def send_command(self, addr, msg, expects_response=True, timeout=0.5):
        self.sent.append(bytes(msg))

    def is_any_upgrading(self):
        return False


class Status:
    def __init__(self, **status):
        self.status = status

    def get_status(self, eventtime=None):
        return self.status


class PrintStats(Status):
    """print_stats, whose state the monitor reads rather than its status."""

    @property
    def state(self):
        return self.status["state"]

    @property
    def filename(self):
        return self.status.get("filename", "")


class SaveVariables(Status):
    """save_variables, whose status holds allVariables itself."""

    @property
    def allVariables(self):
        return self.status["variables"]


class Stepper:
    def __init__(self, name, mcu=None):
        self.name = name
        self.mcu = mcu

    def get_mcu(self):
        return self.mcu

    def get_dir_inverted(self):
        return True, True  # as on the Smart 5

    def get_name(self):
        return self.name

    def get_rotation_distance(self):
        return 39., 200


class CoreXYKinematics:
    def __init__(self, toolhead):
        self.toolhead = toolhead

    def get_status(self, eventtime=None):
        return {"homed_axes": self.toolhead.status["homed_axes"]}

    def get_steppers(self):
        return [Stepper(name, self.toolhead.mcu) for name in ("stepper_x", "stepper_y", "stepper_z")]


class Toolhead(Status):
    def __init__(self, **status):
        super().__init__(**status)
        self.position = [100., 100., 5., 0.]
        self.mcu = None

    def get_kinematics(self):
        return CoreXYKinematics(self)

    def wait_moves(self):
        pass

    def get_position(self):
        return list(self.position)

    def set_position(self, newpos, homing_axes=()):
        self.position = list(newpos)


class TrapQ:
    def __init__(self):
        self.velocity = 0.

    def get_trapq_position(self, print_time):
        return (0., 0., 0.), self.velocity


class GCmd:
    error = CommandError

    def __init__(self, gcode):
        self.gcode = gcode

    def respond_info(self, message):
        self.gcode.console.append(message)


class Gcode:
    def __init__(self):
        self.commands = {"RESET_MOTOR_POSITION_ERROR": self._reset}
        self.gcode_help = {}
        self.console = []
        self.scripts = []
        self.resets = 0
        # The macros a test runs, by name; the rest are only recorded.
        self.macros = {}

    def _reset(self, gcmd):
        self.resets += 1

    def register_command(self, name, handler, desc=None):
        old = self.commands.pop(name, None)
        if handler is not None:
            self.commands[name] = handler
        return old

    def respond_raw(self, message):
        self.console.append(message)

    def run_script(self, script):
        self.scripts.append(script)
        if script in self.macros:
            self.macros[script]()

    def run(self, command):
        self.commands[command](GCmd(self))


class Mainboard:
    """The Smart 5's mainboard with Valve Oil's firmware: the step loss detector's counts, as debug_read answers them."""
    MOTORS = {"y": 0x3650 + 8, "x": 0x3650 + 80}

    def __init__(self, printer, version="02.01.01.110-valve-oil.1", magic=0x504c5356):
        self.printer, self.version = printer, version
        self.memory = {0x3650: magic, 0x3654: 1}
        self.on_read = None
        for name in self.MOTORS:
            self.count(name)

    def count(self, name, cycles=0, stopped=0):
        """cycles: how far the rotor is ahead of the mainboard's steps, which run against Klipper's."""
        self.memory[self.MOTORS[name] + 56] = cycles & 0xffffffff
        self.memory[self.MOTORS[name] + 64] = stopped

    def estimated_print_time(self, eventtime):
        return eventtime

    def get_status(self, eventtime=None):
        return {"mcu_version": self.version}

    def lookup_query_command(self, command, response):
        assert (command, response) == ("debug_read order=%c addr=%u", "debug_result val=%u")
        return self

    def send(self, args):
        order, address = args
        assert order == 2
        if self.on_read:
            self.on_read()
        return {"val": self.memory[address]}


class HomingState:
    def __init__(self, axes):
        self.axes = axes

    def get_axes(self):
        return self.axes


class SdCard:
    """QIDI's virtual_sdcard: do_cancel ends the print as cancelled and
    leaves the file loaded."""

    def __init__(self, printer):
        self.printer = printer
        self.cancelled = False
        self.active = True

    def is_active(self):
        return self.active and not self.cancelled

    def do_cancel(self):
        self.cancelled = True
        self.printer.set_state("cancelled")


class Printer:
    def __init__(self, closed_loop=True, enabled=True, recovery=False, health=None, resonance=None, mainboard=None):
        self.reactor = Reactor()
        self.reactor.on_pause = self._advance
        self.errors = None
        self.answering = True
        self.gcode = Gcode()
        self.cl = ClInterface()
        self.trapq = TrapQ()
        self.toolhead = Toolhead(homed_axes="xyz")
        self.print_stats = PrintStats(state="printing")
        self.status_manager = Status(main_status="printing")
        self.sdcard = SdCard(self)
        self.handlers = {}
        self.objects = {
            "gcode": self.gcode,
            "toolhead": self.toolhead,
            "motion_report": Status(dtrapqs={"toolhead": self.trapq}),
            "mcu": Status(estimated_print_time=lambda t: t),
            "print_stats": self.print_stats,
            "print_stats_manager": self.status_manager,
            "virtual_sdcard": self.sdcard,
            "vo_print_guard": types.SimpleNamespace(
                run_in_print=self.run_in_print),
            "save_variables": SaveVariables(variables={
                "vo_step_loss_recovery": 1 if recovery else 0}),
        }
        # enabled=None leaves the monitor's variable unset, as on a printer
        # where nobody has saved it.
        if enabled is not None:
            self.objects["save_variables"].status["variables"][
                "vo_step_loss_monitor"] = 1 if enabled else 0
        self.mainboard = None
        if mainboard is not None:
            closed_loop = False
            self.mainboard = self.toolhead.mcu = Mainboard(self, **mainboard)
            self.objects["cuc x"] = object()
        if closed_loop:
            self.objects["cl_interface"] = self.cl
        if health is not None:
            self.objects["vo_klipper_health"] = health
        if resonance is not None:
            self.objects["vo_resonance_sweep"] = types.SimpleNamespace(progress=resonance)
        for obj in self.objects["motion_report"], self.objects["mcu"]:
            obj.__dict__.update(obj.status)
        if self.mainboard is not None:
            self.objects["mcu"] = self.mainboard
        self.monitor = step_loss_monitor.load_config(self)
        self.objects["vo_step_loss_monitor"] = self.monitor
        self.warnings = printer_warnings.PrinterWarnings(self)
        self.send_event("klippy:ready")

    def run_in_print(self, script):
        """vo_print_guard's, with the G-code lock free."""
        pauses = self.objects.get("vo_pause_timeout")
        if self.print_stats.status["state"] != "printing" and not (pauses and pauses.print_goes_on()):
            return False
        self.gcode.run_script(script)
        return True

    # Config and printer interface used by the modules.
    def get_printer(self):
        return self

    def get_reactor(self):
        return self.reactor

    def get_start_args(self):
        return {}

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def add_object(self, name, obj):
        assert name not in self.objects
        self.objects[name] = obj

    def register_event_handler(self, event, handler):
        self.handlers.setdefault(event, []).append(handler)

    def send_event(self, event, *args):
        for handler in self.handlers.get(event, []):
            handler(*args)

    def is_shutdown(self):
        return False

    def set_state(self, state):
        """print_stats changing state, with its event."""
        old = self.print_stats.status["state"]
        self.print_stats.status["state"] = state
        self.send_event("print_stats:printer_stats_changed", old, state)

    def cancellation(self):
        return self.monitor.get_status()["cancellation"]

    # Test drivers.
    def read(self, errors):
        """Run the poll timer once and answer its query with errors[motor]."""
        self.errors = errors
        timer, = self.reactor.timers
        self.reactor.now = max(self.reactor.now, timer.waketime)
        before = len(self.cl.sent)
        timer.waketime = timer.callback(self.reactor.now)
        while self.mainboard and self.reactor.callbacks:
            self.reactor.callbacks.pop(0)(self.reactor.now)
        if len(self.cl.sent) == before or not self.answering:
            return None
        addr = self.cl.sent[-1][1]
        name = "x" if addr == ADDRS["x"] else "y"
        self.reactor.now += 0.06
        self.send_event("cl:" + name, reply(addr, errors[name]))
        while self.reactor.callbacks:
            self.reactor.callbacks.pop(0)(self.reactor.now)
        return name

    def reads(self, errors, count):
        for _ in range(count):
            self.read(errors)

    def _advance(self, waketime):
        """A command waiting: the motors keep answering with the last errors."""
        timer, = self.reactor.timers
        self.reactor.now = max(self.reactor.now, waketime)
        if timer.waketime <= self.reactor.now:
            self.read(self.errors)

    def home(self, axes=(0, 1)):
        state = HomingState(list(axes))
        self.send_event("homing:home_rails_begin", state, [])
        self.send_event("homing:home_rails_end", state, [])

    def banner(self):
        return [w["id"] for w in self.warnings.get_status(1.)["warnings"]]


class StepLossMonitorTest(unittest.TestCase):
    def assert_only_position_error_queries(self, printer):
        self.assertTrue(printer.cl.sent)
        for frame in printer.cl.sent:
            self.assertIn(frame, (bytes([0xfa, 1, 0x39, 0x34]),
                                  bytes([0xfa, 3, 0x39, 0x36])))

    def test_slip_during_print_pauses_and_warns_until_rehomed(self) -> None:
        printer = Printer()
        rest = {"x": 1024, "y": 3074}
        printer.reads(rest, 4)
        # Motion swings well under a cycle, as at 300 mm/s on the test printer.
        printer.trapq.velocity = 300.
        printer.reads({"x": 1024 + 150, "y": 3074 - 140}, 6)
        self.assertEqual((printer.gcode.scripts, printer.banner()), ([], []))

        # The X motor loses 14 cycles against an obstacle.
        printer.reads({"x": 1024 + 14 * 1024 + 9, "y": 3074}, 4)
        self.assertEqual(printer.gcode.scripts, ["PAUSE"])
        message, = printer.gcode.console
        self.assertIn("stepper_x", message)
        self.assertIn("10.9 mm", message)
        self.assertIn("paused", message)
        self.assertEqual(printer.banner(), ["xy_step_loss"])

        # Further slips each print a line; the banner shows the net slip.
        printer.reads({"x": 1024 + 16 * 1024, "y": 3074}, 4)
        self.assertEqual(len(printer.gcode.console), 2)
        self.assertIn("2 step cycles", printer.gcode.console[1])
        self.assertIn("stepper_x 16 step cycles (12.5 mm of belt)",
                      printer.warnings.get_status(1.)["warnings"][0]["message"])

        # Homing Y alone leaves the warning; homing X and Y clears it.
        printer.home(axes=(1,))
        self.assertEqual(printer.banner(), ["xy_step_loss"])
        printer.home(axes=(0,))
        self.assertEqual(printer.banner(), [])
        self.assert_only_position_error_queries(printer)

    def test_a_box_slot_home_is_no_home(self) -> None:
        # A QIDI Box slot homes during a print as a Klipper homing move on
        # its own, which sends no home_rails events.
        printer = Printer()
        printer.reads({"x": 1024, "y": 3074}, 4)
        printer.reads({"x": 1024 + 14 * 1024 + 9, "y": 3074}, 4)
        self.assertEqual(printer.banner(), ["xy_step_loss"])
        hmove = types.SimpleNamespace(get_mcu_endstops=lambda: [])
        printer.send_event("homing:homing_move_begin", hmove)
        self.assertFalse(printer.monitor.homing)
        printer.send_event("homing:homing_move_end", hmove)
        self.assertEqual(printer.banner(), ["xy_step_loss"])
        self.assertEqual(printer.gcode.scripts, ["PAUSE"])

    def test_single_spike_and_homing_offsets_are_not_slips(self) -> None:
        printer = Printer()
        printer.reads({"x": 7, "y": 2078}, 4)
        printer.reads({"x": 7 + 900, "y": 2078}, 1)
        printer.reads({"x": 7, "y": 2078}, 4)
        # Each home leaves a new whole-cycle offset; so does QIDI's reset.
        printer.home()
        printer.reads({"x": 2047, "y": 4095}, 6)
        printer.gcode.commands["RESET_MOTOR_POSITION_ERROR"](None)
        self.assertEqual(printer.gcode.resets, 1)
        printer.reads({"x": -2, "y": 11}, 6)
        self.assertEqual((printer.gcode.scripts, printer.gcode.console), ([], []))

    def test_a_position_error_reset_tells_phase_correction(self) -> None:
        # QIDI's reset turns the drivers' current off briefly, which moves
        # their coil angle; vo_phase_correction reads it again on this event.
        printer = Printer()
        resets = []
        printer.register_event_handler(
            "vo_step_loss_monitor:position_error_reset",
            lambda: resets.append(printer.gcode.resets))
        printer.gcode.commands["RESET_MOTOR_POSITION_ERROR"](None)
        self.assertEqual(resets, [1])

        def failing(gcmd):
            raise CommandError("no reply")
        printer.gcode.commands = {"RESET_MOTOR_POSITION_ERROR": failing}
        printer.send_event("klippy:ready")
        with self.assertRaises(CommandError):
            printer.gcode.commands["RESET_MOTOR_POSITION_ERROR"](None)
        self.assertEqual(len(resets), 2)

    def test_cutter_strike_offset_is_not_a_slip(self) -> None:
        # Issue #450: every strike left stepper_x 2 cycles off, with the
        # toolhead where Klipper had it.
        printer = Printer()
        printer.reads({"x": 3, "y": 1030}, 4)
        printer.send_event("vo_cold_cut:strike_begin")
        sent = len(printer.cl.sent)
        # The strike's moves are queued to end 2 s from now.
        end = printer.reactor.now + 2.
        printer.send_event("vo_cold_cut:strike_end", end)
        # Before they end, and just after, nothing is read; reads at rest
        # afterwards take the new offset as the baseline.
        printer.reads({"x": 3 - 2048, "y": 1030}, 4)
        self.assertEqual(len(printer.cl.sent), sent)
        printer.reactor.now = end + 0.3
        printer.reads({"x": 3 - 2048, "y": 1030}, 8)
        self.assertGreater(len(printer.cl.sent), sent)
        self.assertEqual((printer.gcode.scripts, printer.gcode.console), ([], []))

        # A slip after the strike is still reported against the new baseline.
        printer.reads({"x": 3 - 2048 + 3 * 1024, "y": 1030}, 4)
        self.assertEqual(printer.gcode.scripts, ["PAUSE"])
        self.assertIn("3 step cycles", printer.gcode.console[0])

    def test_strike_with_an_unknown_end_rebaselines_at_rest(self) -> None:
        printer = Printer()
        printer.reads({"x": 0, "y": 0}, 4)
        printer.send_event("vo_cold_cut:strike_begin")
        printer.send_event("vo_cold_cut:strike_end", None)
        printer.reads({"x": -2048, "y": 0}, 8)
        self.assertEqual((printer.gcode.scripts, printer.gcode.console), ([], []))

    def test_slip_while_paused_for_a_timelapses_picture_pauses_the_print(self) -> None:
        for timelapse, scripts in ((True, ["PAUSE"]), (False, [])):
            printer = Printer()
            printer.print_stats.status["state"] = "paused"
            printer.objects["vo_pause_timeout"] = types.SimpleNamespace(print_goes_on=lambda: timelapse)
            printer.reads({"x": 0, "y": 0}, 4)
            printer.reads({"x": 14 * 1024, "y": 0}, 4)
            self.assertEqual(printer.gcode.scripts, scripts)

    def test_slip_outside_a_print_warns_without_pausing(self) -> None:
        printer = Printer()
        printer.print_stats.status["state"] = "standby"
        printer.reads({"x": 0, "y": 0}, 4)
        printer.reads({"x": 0, "y": -2 * 1024}, 4)
        self.assertEqual(printer.gcode.scripts, [])
        self.assertIn("stepper_y", printer.gcode.console[0])
        self.assertEqual(printer.banner(), ["xy_step_loss"])

    def test_recovery_corrects_the_position_once_per_print(self) -> None:
        printer = Printer(recovery=True)
        printer.gcode.macros["_VO_STEP_LOSS_RECOVER"] = \
            lambda: printer.gcode.run("VO_STEP_LOSS_CORRECT")
        printer.reads({"x": 1024, "y": 3074}, 4)
        # stepper_x loses 14 cycles, 10.92 mm of belt: on a CoreXY the
        # toolhead is 5.46 mm short in both X and Y.
        printer.reads({"x": 15 * 1024 + 9, "y": 3074}, 4)
        self.assertEqual(printer.gcode.scripts, ["_VO_STEP_LOSS_RECOVER"])
        self.assertIn("Correcting", printer.gcode.console[0])
        x, y, z, e = printer.toolhead.position
        self.assertAlmostEqual(x, 100. - 5.46)
        self.assertAlmostEqual(y, 100. - 5.46)
        self.assertEqual((z, e), (5., 0.))
        self.assertEqual(printer.banner(), [])

        # A second slip in the same print pauses it and keeps the warning.
        printer.reads({"x": 15 * 1024 + 9, "y": 3074 - 2 * 1024}, 4)
        self.assertEqual(printer.gcode.scripts[1:], ["PAUSE"])
        self.assertIn("paused", printer.gcode.console[-1])
        self.assertEqual(printer.banner(), ["xy_step_loss"])

        # The next print gets its own recovery.
        printer.print_stats.status["state"] = "complete"
        printer.reads({"x": 0, "y": 0}, 1)
        printer.home()
        printer.print_stats.status["state"] = "printing"
        printer.reads({"x": 0, "y": 0}, 4)
        printer.reads({"x": 0, "y": 3 * 1024}, 4)
        self.assertEqual(printer.gcode.scripts[2:], ["_VO_STEP_LOSS_RECOVER"])

    def test_correction_without_fresh_reads_leaves_position_and_pauses(
            self) -> None:
        printer = Printer(recovery=True)

        def recover():
            # The motors stop answering once the toolhead stops.
            printer.answering = False
            printer.gcode.run("VO_STEP_LOSS_CORRECT")
        printer.gcode.macros["_VO_STEP_LOSS_RECOVER"] = recover
        printer.reads({"x": 0, "y": 0}, 4)
        printer.reads({"x": 7 * 1024, "y": 0}, 4)
        self.assertEqual(printer.gcode.scripts, [
            "_VO_STEP_LOSS_RECOVER",
            "RESTORE_GCODE_STATE NAME=_vo_step_loss_recover", "PAUSE"])
        self.assertEqual(printer.toolhead.position, [100., 100., 5., 0.])
        self.assertEqual(printer.banner(), ["xy_step_loss"])

    def test_a_print_that_stopped_first_is_neither_corrected_nor_paused(
            self) -> None:
        for recovery in (False, True):
            printer = Printer(recovery=recovery)
            printer.objects["vo_print_guard"].run_in_print = lambda script: False
            printer.reads({"x": 0, "y": 0}, 4)
            printer.reads({"x": 7 * 1024, "y": 0}, 4)
            self.assertEqual(printer.gcode.scripts, [])
            # The slip's own warning, and no claim that the print paused.
            self.assertEqual(len(printer.gcode.console), 1)

    def test_slip_during_print_start_cancels_at_once(self) -> None:
        for recovery in (False, True):
            printer = Printer(recovery=recovery)
            printer.status_manager.status["main_status"] = "print_start"
            printer.reads({"x": 0, "y": 0}, 4)
            printer.reads({"x": 7 * 1024, "y": 0}, 4)
            self.assertTrue(printer.sdcard.cancelled)
            self.assertEqual(printer.gcode.scripts[-1], "CANCEL_PRINT")
            self.assertNotIn("_VO_STEP_LOSS_RECOVER", printer.gcode.scripts)
            self.assertIn("cancelled", printer.gcode.console[0])

    def slip_at_start(self, printer):
        printer.print_stats.status["filename"] = "part.gcode"
        printer.status_manager.status["main_status"] = "print_start"
        printer.reads({"x": 0, "y": 0}, 4)
        printer.reads({"x": 9 * 1024, "y": 0}, 4)

    def test_a_cancel_at_start_is_reported_until_the_next_print(self) -> None:
        printer = Printer()
        # CANCEL_PRINT's SD reset clears the file and goes to standby.
        printer.gcode.macros["CANCEL_PRINT"] = \
            lambda: printer.set_state("standby")
        self.slip_at_start(printer)
        report = printer.cancellation()
        self.assertEqual((report["filename"], report["motor"],
                          report["cycles"]), ("part.gcode", "x", 9))
        self.assertAlmostEqual(report["belt_mm"], 7.0, places=1)
        self.assertGreaterEqual(report["cancelled"], report["slipped"])
        # The same file printed again starts a new run.
        printer.set_state("printing")
        self.assertIsNone(printer.cancellation())

    def test_a_cancel_without_qidis_cancelled_state_is_reported(self) -> None:
        # With no file loaded, do_cancel isn't run, and print_stats goes
        # from printing to standby.
        printer = Printer()
        printer.sdcard.active = False
        printer.gcode.macros["CANCEL_PRINT"] = \
            lambda: printer.set_state("standby")
        self.slip_at_start(printer)
        self.assertFalse(printer.sdcard.cancelled)
        self.assertIn("cancelled", printer.cancellation())

        # A print state that changes without an event still counts.
        printer = Printer()
        printer.sdcard.active = False
        printer.gcode.macros["CANCEL_PRINT"] = \
            lambda: printer.print_stats.status.update(state="standby")
        self.slip_at_start(printer)
        self.assertIn("cancelled", printer.cancellation())

    def test_a_cancel_that_leaves_the_print_running_reports_nothing(
            self) -> None:
        printer = Printer()
        printer.sdcard.active = False
        self.slip_at_start(printer)
        self.assertEqual(printer.gcode.scripts[-1], "CANCEL_PRINT")
        self.assertIsNone(printer.cancellation())

    def test_other_outcomes_report_no_cancellation(self) -> None:
        # A slip mid-print pauses it.
        printer = Printer()
        printer.reads({"x": 0, "y": 0}, 4)
        printer.reads({"x": 9 * 1024, "y": 0}, 4)
        self.assertEqual(printer.gcode.scripts, ["PAUSE"])
        self.assertIsNone(printer.cancellation())
        # The operator cancels, and a print finishes.
        for end in ("cancelled", "standby", "complete"):
            printer = Printer()
            printer.set_state(end)
            self.assertIsNone(printer.cancellation())

    def test_on_when_its_saved_variable_is_unset(self) -> None:
        printer = Printer(enabled=None)
        printer.reads({"x": 0, "y": 0}, 4)
        self.assert_only_position_error_queries(printer)
        printer.reads({"x": 14 * 1024, "y": 0}, 4)
        self.assertEqual(printer.gcode.scripts, ["PAUSE"])

    def test_inert_when_disabled_unhomed_or_without_closed_loop(self) -> None:
        disabled = Printer(enabled=False)
        disabled.reads({"x": 0, "y": 0}, 4)
        unhomed = Printer()
        unhomed.toolhead.status["homed_axes"] = "z"
        unhomed.reads({"x": 0, "y": 0}, 4)
        self.assertEqual((disabled.cl.sent, unhomed.cl.sent), ([], []))
        open_loop = Printer(closed_loop=False)
        self.assertEqual(open_loop.reactor.timers, [])

    def test_recovery_keeps_the_monitor_on(self) -> None:
        printer = Printer(enabled=False, recovery=True)
        printer.reads({"x": 0, "y": 0}, 4)
        self.assertNotEqual(printer.cl.sent, [])


class MainboardDetectorTest(unittest.TestCase):
    """The Smart 5, whose mainboard counts the cycles its motors lose."""

    def printer(self, *, enabled=None, version="02.01.01.110-valve-oil.1", **kwargs):
        printer = Printer(mainboard={"version": version}, enabled=enabled, **kwargs)
        # Homing against the frame slips, so the counts aren't zero.
        printer.mainboard.count("x", -6, 2)
        printer.mainboard.count("y", 1)
        return printer

    def test_every_build_of_the_mainboards_firmware_is_read(self) -> None:
        for build in (1, 2):
            with self.subTest(build=build):
                printer = self.printer(version="02.01.01.110-valve-oil.%d" % build, enabled=True)
                printer.reads(None, 2)
                printer.mainboard.count("x", -9, 2)
                printer.read(None)
                self.assertEqual(printer.gcode.scripts, ["PAUSE"])

    def test_a_slip_is_only_logged_until_the_monitor_is_turned_on(self) -> None:
        printer = self.printer()
        printer.reads(None, 4)
        with self.assertLogs(level=logging.INFO) as logs:
            printer.mainboard.count("x", -7, 2)
            printer.reads(None, 5)
            printer.mainboard.count("y", 1, 1)
            printer.reads(None, 5)
        slips = [record.getMessage() for record in logs.records]
        self.assertEqual(len(slips), 2, slips)
        self.assertIn("stepper_x motor slipped 1 step cycle (0.8 mm of belt)", slips[0])
        self.assertIn("stepper_y motor didn't turn for a move", slips[1])
        self.assertIn("nothing else was done", slips[0])
        self.assertEqual((printer.gcode.scripts, printer.gcode.console, printer.banner()), ([], [], []))
        status = printer.monitor.get_status()
        self.assertEqual((status["available"], status["enabled"], status["slipped_cycles"], status["message"]),
                         (True, False, {}, None))

    def test_off_the_mainboard_is_asked_once_a_second_and_on_at_every_poll(self) -> None:
        """Each read holds Klipper's main loop. Off, a home's new counts are still the baseline at once, and turned on
        between two of the reads, the next poll reads, so it notices no slip later than one that was always on."""
        printer = self.printer()
        asked = []
        printer.mainboard.on_read = lambda: asked.append(printer.reactor.now)
        printer.reads(None, 1)
        start = printer.reactor.now
        while printer.reactor.now < start + 10.:
            printer.read(None)
        self.assertEqual(sorted(set(asked)), [start + second for second in range(11)])
        printer.home()
        printer.mainboard.count("x", -12, 5)
        printer.read(None)
        self.assertEqual(asked[-1], printer.reactor.now)
        with self.assertNoLogs(level=logging.INFO):
            printer.reads(None, 5)
        printer.objects["save_variables"].allVariables["vo_step_loss_monitor"] = 1
        printer.mainboard.count("x", -13, 5)
        printer.read(None)
        self.assertEqual(printer.gcode.scripts, ["PAUSE"])
        self.assertIn("slipped 1 step cycle", printer.gcode.console[0])
        asked.clear()
        start = printer.reactor.now
        while printer.reactor.now < start + 2.:
            printer.read(None)
        self.assertEqual(sorted(set(asked)), [start + quarter / 4. for quarter in range(1, 9)])

    def test_turned_on_a_slip_pauses_the_print_and_warns_until_rehomed(self) -> None:
        printer = self.printer(enabled=True)
        printer.trapq.velocity = 300.  # counts are read while the toolhead moves too
        printer.reads(None, 2)
        self.assertEqual(printer.gcode.scripts, [])
        printer.mainboard.count("x", -9, 2)
        printer.read(None)
        self.assertEqual(printer.gcode.scripts, ["PAUSE"])
        self.assertIn("slipped 3 step cycles (2.3 mm of belt)", printer.gcode.console[0])
        self.assertEqual(printer.banner(), ["xy_step_loss"])
        printer.home()
        self.assertEqual(printer.banner(), [])
        self.assertTrue(printer.monitor.get_status()["enabled"])

    def test_a_home_changes_the_counts_without_a_slip(self) -> None:
        printer = self.printer(enabled=True)
        printer.reads(None, 3)
        printer.send_event("homing:home_rails_begin", HomingState([0]), [])
        printer.mainboard.count("x", -12, 5)
        printer.reads(None, 2)
        printer.send_event("homing:home_rails_end", HomingState([0]), [])
        printer.reads(None, 3)
        # A home that begins while the mainboard answers is ignored too.
        def home():
            printer.mainboard.on_read = None
            printer.send_event("homing:home_rails_begin", HomingState([0]), [])
            printer.mainboard.count("x", -18, 6)
        printer.mainboard.on_read = home
        printer.read(None)
        printer.send_event("homing:home_rails_end", HomingState([0]), [])
        printer.reads(None, 3)
        self.assertEqual((printer.gcode.scripts, printer.gcode.console), ([], []))

    def test_an_unanswered_read_never_stops_klipper(self) -> None:
        printer = self.printer(enabled=True)
        printer.reads(None, 2)
        def silent():
            raise CommandError("Unable to obtain 'debug_result' response")
        printer.mainboard.on_read = silent
        with self.assertLogs(level=logging.WARNING) as logs:
            printer.read(None)
            printer.mainboard.count("x", -7, 2)
            printer.read(None)
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(printer.gcode.scripts, [])
        printer.mainboard.on_read = None
        printer.reads(None, 2)
        self.assertEqual(printer.gcode.scripts, ["PAUSE"])

    def test_what_a_cutter_strike_leaves_is_a_slip(self) -> None:
        for left, scripts in ((-6, []), (-7, ["PAUSE"])):
            with self.subTest(left=left):
                printer = self.printer(enabled=True)
                printer.reads(None, 2)
                printer.send_event("vo_cold_cut:strike_begin")
                printer.mainboard.count("x", -8, 2)  # pushed back by the lever
                printer.reads(None, 2)
                self.assertEqual(printer.gcode.scripts, [])
                printer.mainboard.count("x", left, 2)
                printer.send_event("vo_cold_cut:strike_end", printer.reactor.now)
                printer.reads(None, 4)
                self.assertEqual(printer.gcode.scripts, scripts)

    def test_recovery_moves_klippers_position_to_where_the_motors_are(self) -> None:
        printer = self.printer(recovery=True)
        printer.gcode.macros["_VO_STEP_LOSS_RECOVER"] = lambda: printer.gcode.commands["VO_STEP_LOSS_CORRECT"](
            GCmd(printer.gcode))
        printer.reads(None, 2)
        # The mainboard counts against Klipper's steps, so a rotor 4 cycles ahead of them there is 3.12 mm of belt behind.
        printer.mainboard.count("x", -2, 2)
        printer.read(None)
        self.assertEqual(printer.gcode.scripts, ["_VO_STEP_LOSS_RECOVER"])
        self.assertEqual([round(value, 2) for value in printer.toolhead.position[:2]], [98.44, 98.44])
        self.assertEqual(printer.banner(), [])

    def test_a_motor_that_didnt_turn_is_never_corrected(self) -> None:
        printer = self.printer(recovery=True)
        printer.reads(None, 2)
        printer.mainboard.count("x", -6, 3)
        printer.read(None)
        self.assertEqual(printer.gcode.scripts, ["PAUSE"])
        with self.assertRaisesRegex(CommandError, "didn't turn"):
            printer.gcode.commands["VO_STEP_LOSS_CORRECT"](GCmd(printer.gcode))
        self.assertEqual(printer.toolhead.position[:2], [100., 100.])
        self.assertEqual(printer.monitor.get_status()["slipped_cycles"], {"x": 1})

    def test_during_print_start_a_slip_cancels(self) -> None:
        printer = self.printer(enabled=True)
        printer.status_manager.status["main_status"] = "print_start"
        printer.reads(None, 2)
        printer.mainboard.count("y", 1, 1)
        printer.read(None)
        self.assertIn("CANCEL_PRINT", printer.gcode.scripts)

    def test_qidis_mainboard_firmware_has_no_counts_and_is_not_asked(self) -> None:
        printer = self.printer(version="02.01.01.110")
        self.assertEqual(printer.reactor.timers, [])
        self.assertFalse(printer.monitor.get_status()["available"])

    def test_a_mainboard_without_the_counts_turns_the_monitor_off(self) -> None:
        printer = self.printer()
        printer.mainboard.memory[0x3650] = 0
        with self.assertLogs(level=logging.WARNING):
            printer.read(None)
        self.assertFalse(printer.monitor.get_status()["available"])
        self.assertEqual(printer.reactor.timers[0].waketime, NEVER)


class ClosedLoopLogTest(unittest.TestCase):
    """The replies the monitor reads several times a second stay out of klippy.log."""

    def test_position_error_and_temperature_replies_are_not_logged_and_still_reach_the_monitor(self) -> None:
        printer = closed_loop_drivers.Printer()
        printer.drivers["x"].error, printer.drivers["y"].error = 14 * 1024, -40
        printer.objects.update((name, obj) for name, obj in Printer().objects.items()
                               if name not in ("gcode", "cl_interface", "vo_step_loss_monitor"))
        replies = {}
        for axis in "xy":
            printer.register_event_handler("cl:" + axis, lambda data: replies.setdefault(data[2], []).append(data))
        with self.assertLogs(level="INFO") as logs:
            printer.load_drivers()
            monitor = printer.load(step_loss_monitor, "vo_step_loss_monitor")
            printer.start()
            printer.gcode("SET_STEPPER_ENABLE STEPPER=stepper_x\nSET_STEPPER_ENABLE STEPPER=stepper_y")
            printer.gcode("SET_HOMING_STATE STEPPER=x VALUE=2\nSET_HOMING_MODE STEPPER=y VALUE=2")
            printer.run(30.)
        self.assertEqual(monitor.baseline, {"x": 14 * 1024, "y": -40})
        lines = [record.getMessage() for record in logs.records if record.getMessage().startswith("$0x")]
        self.assertGreater(len(replies[0x39]), 20)
        self.assertGreater(len(replies[0x3b]), 2)
        self.assertEqual(sorted(lines), sorted("$0x%02x" % func for func, seen in replies.items()
                                               if func not in (0x39, 0x3b) for _ in seen))
        self.assertLessEqual({"$0x37", "$0x40", "$0x55", "$0x56"}, set(lines))


class Health:
    """vo_klipper_health's recent main-loop blocks and step underruns; blocks None as on QIDI's Klipper."""

    def __init__(self, blocks=(), underruns=()):
        self.blocks = None if blocks is None else list(blocks)
        self.underruns = list(underruns)
        self.asked = []

    def recent_events(self, since, until):
        self.asked.append((since, until))
        blocks = None if self.blocks is None else [b for b in self.blocks if since <= b[0] <= until]
        return blocks, [u for u in self.underruns if since <= u[0] <= until]


class SlipContextTest(unittest.TestCase):
    """Slips after a main-loop block looked mechanical in klippy.log (issues #454, #469). A slip report says what held
    Klipper in the 5 s before the slip was first read."""

    def slip(self, health, blocks=(), underruns=()):
        """Blocks and underruns are (seconds before the slip's first read, ...)."""
        printer = Printer(health=health)
        printer.reads({"x": 0, "y": 0}, 4)
        first_over = printer.reactor.now
        if health is not None:
            if health.blocks is not None:
                health.blocks = [(first_over - ago, duration) for ago, duration in blocks]
            health.underruns = [(first_over - ago, late, axes) for ago, late, axes in underruns]
        printer.reads({"x": 3 * 1024, "y": 0}, 4)
        self.assertEqual(printer.gcode.scripts, ["PAUSE"])
        return printer, first_over

    def test_a_block_and_an_underrun_before_the_slip_are_named(self) -> None:
        health = Health()
        with self.assertLogs(level="WARNING") as logs:
            printer, first_over = self.slip(health, blocks=[(11., 3.), (2.5, 0.31), (1.5, 2.41)],
                                            underruns=[(1.49, 0.46, ("X", "Y"))])
        message, = printer.gcode.console
        self.assertIn("The print is paused. In the 5 s before it, Klipper's main loop was held for 2.41 s and the"
                      " boards ran out of steps, the next ones 460 ms late", message)
        self.assertIn("held for 2.41 s", logs.output[0])
        since, until = health.asked[0]
        self.assertAlmostEqual(since, first_over - 5., delta=0.25)
        self.assertGreater(until, first_over)

    def test_an_underrun_recorded_after_the_first_read_is_named(self) -> None:
        # The underrun is recorded when Klipper gets to check it, which can be after the slip's first read. On the
        # Max 4 one motor's report named it and the other's, from the same moment, said there was none.
        health = Health(blocks=[])
        printer = Printer(health=health)
        printer.reads({"x": 0, "y": 0}, 4)
        printer.reads({"x": 3 * 1024, "y": 0}, 1)
        health.blocks = [(printer.reactor.now - 0.1, 2.51)]
        health.underruns = [(printer.reactor.now + 0.01, 0.581, ("X",))]
        printer.reads({"x": 3 * 1024, "y": 0}, 1)
        self.assertIn("held for 2.51 s and the boards ran out of steps, the next ones 581 ms late",
                      printer.gcode.console[0])

    def test_an_underrun_without_a_sampled_block(self) -> None:
        printer, _ = self.slip(Health(), underruns=[(1., 0.12, ("X",))])
        self.assertIn("In the 5 s before it, the boards ran out of steps, the next ones 120 ms late",
                      printer.gcode.console[0])

    def test_a_block_without_an_underrun(self) -> None:
        printer, _ = self.slip(Health(), blocks=[(1., 0.62), (6., 1.8)])
        self.assertIn("held for at most 0.62 s and the boards didn't run out of steps.", printer.gcode.console[0])

    def test_neither(self) -> None:
        printer, _ = self.slip(Health())
        self.assertIn("wasn't held for 0.1 s or more and the boards didn't run out of steps.",
                      printer.gcode.console[0])

    def test_nothing_is_added_on_qidis_klipper_or_without_vo_klipper_health(self) -> None:
        for health in (Health(blocks=None), None):
            printer, _ = self.slip(health)
            self.assertTrue(printer.gcode.console[0].endswith("The print is paused."))


class UnderrunReadsTest(unittest.TestCase):
    """After a step underrun during X/Y motion, both motors are read without waiting for their turns, and a print stops
    only for a slip those reads confirm."""

    def underrun(self, printer, axes=("X", "Y")):
        printer.send_event("vo_klipper_health:underrun", printer.reactor.now, 0.4, axes)

    def addr_names(self, printer, frames):
        return ["x" if frame[1] == ADDRS["x"] else "y" for frame in frames]

    def test_both_motors_are_read_soon_after_an_underrun(self) -> None:
        printer = Printer()
        printer.reads({"x": 0, "y": 0}, 4)
        # The next turn would be X 0.25 s after the last read; an underrun comes 0.02 s after that read's reply.
        printer.reactor.now += 0.02
        start = printer.reactor.now
        self.underrun(printer)
        sent = len(printer.cl.sent)
        timer, = printer.reactor.timers
        self.assertAlmostEqual(timer.waketime, start + step_loss_monitor.UNDERRUN_READ_DELAY)
        # X is read first, then Y as soon as X answers, though Y's turn was 0.5 s away.
        printer.reads({"x": 0, "y": 0}, 2)
        self.assertEqual(self.addr_names(printer, printer.cl.sent[sent:]), ["x", "y"])
        self.assertLess(printer.reactor.now - start, 0.25)
        self.assertEqual((printer.gcode.scripts, printer.gcode.console), ([], []))

    def test_a_slip_needs_both_reads_of_a_motor(self) -> None:
        printer = Printer()
        printer.reads({"x": 0, "y": 0}, 4)
        self.underrun(printer)
        # The jolt shows on the first read of X only.
        printer.reads({"x": 2 * 1024, "y": 0}, 1)
        printer.reads({"x": 0, "y": 0}, 4)
        self.assertEqual((printer.gcode.scripts, printer.gcode.console), ([], []))
        self.underrun(printer)
        printer.reads({"x": 2 * 1024, "y": 0}, 4)
        self.assertEqual(printer.gcode.scripts, ["PAUSE"])

    def test_a_read_in_flight_finishes_first(self) -> None:
        printer = Printer()
        printer.reads({"x": 0, "y": 0}, 4)
        timer, = printer.reactor.timers
        printer.reactor.now = timer.waketime
        timer.waketime = timer.callback(printer.reactor.now)
        in_flight = printer.cl.sent[-1]
        self.underrun(printer)
        self.assertGreaterEqual(timer.waketime, printer.reactor.now + step_loss_monitor.REPLY_TIMEOUT - 1e-9)
        name = self.addr_names(printer, [in_flight])[0]
        printer.reactor.now += 0.03
        printer.send_event("cl:" + name, reply(ADDRS[name], 0))
        self.assertAlmostEqual(timer.waketime, printer.reactor.now - 0.03 + step_loss_monitor.UNDERRUN_READ_DELAY)

    def test_no_extra_reads_without_xy_motion_or_while_not_watching(self) -> None:
        printer = Printer()
        printer.reads({"x": 0, "y": 0}, 4)
        timer, = printer.reactor.timers
        waketime = timer.waketime
        self.underrun(printer, axes=("the extruder",))
        self.assertEqual(timer.waketime, waketime)
        off = Printer(enabled=False)
        self.underrun(off)
        off.reads({"x": 0, "y": 0}, 4)
        self.assertEqual(off.cl.sent, [])
        # During a cutter strike nothing is read, underrun or not.
        striking = Printer()
        striking.reads({"x": 0, "y": 0}, 4)
        striking.send_event("vo_cold_cut:strike_begin")
        sent = len(striking.cl.sent)
        self.underrun(striking)
        striking.reads({"x": 0, "y": 0}, 4)
        self.assertEqual(len(striking.cl.sent), sent)
        self.assertEqual(striking.monitor.underrun_reads, [])



class ConfirmationTest(unittest.TestCase):
    """A read over the threshold is checked by reading the same motor again CONFIRM_GAP after its reply, instead of
    the other motor's turn first, and two reads in a row over it are still needed."""

    def test_the_same_motor_is_read_again_soon(self) -> None:
        printer = Printer()
        printer.reads({"x": 0, "y": 0}, 4)
        self.assertEqual(printer.read({"x": 900, "y": 0}), "x")
        reply = printer.reactor.now
        timer, = printer.reactor.timers
        self.assertAlmostEqual(timer.waketime, reply + step_loss_monitor.CONFIRM_GAP)
        self.assertEqual(printer.read({"x": 900, "y": 0}), "x")
        self.assertEqual(printer.gcode.scripts, ["PAUSE"])
        self.assertIn("stepper_x", printer.gcode.console[0])

    def test_one_read_over_then_a_good_one_is_no_slip(self) -> None:
        printer = Printer()
        printer.reads({"x": 0, "y": 0}, 4)
        printer.read({"x": 900, "y": 0})
        self.assertEqual(printer.read({"x": 120, "y": 0}), "x")
        # Then the motors take turns again on the usual interval.
        sent = printer.reactor.now - 0.06
        timer, = printer.reactor.timers
        self.assertAlmostEqual(timer.waketime, sent + step_loss_monitor.POLL_INTERVAL)
        self.assertEqual([printer.read({"x": 0, "y": 0}) for _ in range(2)], ["y", "x"])
        self.assertEqual((printer.gcode.scripts, printer.gcode.console), ([], []))

    def test_a_home_drops_the_pending_check(self) -> None:
        printer = Printer()
        printer.reads({"x": 0, "y": 0}, 4)
        printer.read({"x": 900, "y": 0})
        printer.home()
        self.assertIsNone(printer.monitor.confirm)


class Progress:
    """vo_resonance_sweep's test progress: answers during() with a fixed test, or None."""

    def __init__(self, test):
        self.test = test
        self.asked = []

    def during(self, start, end):
        self.asked.append((start, end))
        return self.test


class ResonanceSlipTest(unittest.TestCase):
    """In issue #454 a slip mid-sweep left the toolhead off position for the rest of SHAPER_CALIBRATE, and the data after
    it included the jolt. The slip report says which test and frequencies it came in."""

    def slip(self, progress):
        printer = Printer(resonance=progress)
        printer.print_stats.status["state"] = "standby"
        printer.reads({"x": 0, "y": 0}, 4)
        printer.reads({"x": 3 * 1024, "y": 0}, 4)
        return printer.gcode.console[0]

    def test_a_slip_in_a_sweep_names_the_frequencies(self) -> None:
        progress = Progress(("x", 98.4, 104.9))
        message = self.slip(progress)
        self.assertIn("It happened during the resonance test on X, between 98 and 104 Hz, so the test's results above"
                      " 98 Hz may be wrong.", message)
        # From the last read within the threshold to the first over it, as print times.
        start, end = progress.asked[0]
        self.assertLess(start, end)
        self.assertLessEqual(end - start, 0.6)

    def test_one_frequency(self) -> None:
        self.assertIn("during the resonance test on Y, at 57 Hz, so the test's results above 57 Hz",
                      self.slip(Progress(("y", 57.2, 57.9))))

    def test_qidis_own_test_has_no_frequencies(self) -> None:
        self.assertIn("It happened during the resonance test on X, so the test's results may be wrong.",
                      self.slip(Progress(("x", None, None))))

    def test_no_test_running(self) -> None:
        message = self.slip(Progress(None))
        self.assertNotIn("resonance", message)
        self.assertTrue(message.endswith("Home X and Y before moving it again."))


if __name__ == "__main__":
    unittest.main()
