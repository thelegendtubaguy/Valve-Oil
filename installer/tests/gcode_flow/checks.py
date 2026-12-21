"""What every flow must hold on the printer, checked on a FlowPrinter after it ran."""
from __future__ import annotations

import logging
import math
import unittest

from installer.tests.gcode_flow import hardware
from installer.tests.printer_geometry import REAR_LIMITS

# Commands the packs or QIDI's macros send that no Klipper on the printer registers, as far as is recorded, so Klipper
# answers "Unknown command" and goes on, as it does on the printer.
UNKNOWN_ON_THE_PRINTER = {
    # Both packs send UNLOAD_T[current_extruder]; 01.01.07.01 has no such command (qidi.py's command list).
    "UNLOAD_T": "the packs' UNLOAD_T[n]",
    # QIDI's homing calls it on the Plus 5, which has no closed-loop drivers.
    "SET_MOTOR_TEMP_PROTECT": "closed-loop driver setting on a printer without them",
    # Stock PAUSE and RESUME_PRINT send it with the Box enabled; it isn't in the recorded 01.01.07.01 command list.
    # The Q2's box_extras.so registers it (qidi.Vendor.cmd_BUFFER_MONITORING).
    "BUFFER_MONITORING": "stock pause and resume with the Box",
    # QIDI's power-loss resume (virtual_sdcard.py) sends it; the Smart 5's 01.01.02.01 macros don't define it.
    "CLEAR_NOZZLE_PLR": "QIDI's power-loss resume on the Smart 5",
    # The Q2's stock [idle_timeout] gcode ends with it, and the Q2's 01.01.03.04 config defines no such macro.
    "_KM_IDLE_TIMEOUT": "the Q2's stock idle timeout",
    # QIDI's PRINT_END sends both; no stock config defines them (config/klipper-macros-qd/start_end.cfg).
    "RESET_FAN_SCALING": "QIDI's PRINT_END",
    "_RESET_LAYER_GCODE": "QIDI's PRINT_END",
}
# How far from the chute (QIDI's park position in _km_globals) filament may leave the nozzle outside the print, mm.
CHUTE_REACH = 5.


class _Exceptions(logging.Handler):
    """Every exception logged inside a timer callback or event handler while a flow runs, such as one a Valve Oil
    module's timer catches and logs. One logged by a command the test sent is the command's error."""

    def __init__(self):
        super().__init__(logging.ERROR)
        self.found: list[str] = []

    def emit(self, record):
        if record.exc_info and record.exc_info[1] is not None and hardware.in_background():
            error = record.exc_info[1]
            self.found.append("%s: %s: %s" % (record.getMessage(), type(error).__name__, error))


class FlowTestCase(unittest.TestCase):
    """Klipper's modules log freely while a flow runs; a flow test keeps that out of its output.

    An exception out of a timer callback (hardware.ERRORS), or one a module's timer or event handler caught and
    logged, fails the test unless the test expects it with expect_errors()."""

    def setUp(self):
        from installer.tests.gcode_flow import printer

        hardware.ERRORS.clear()
        self.expected_errors: list[tuple[str, str]] = []
        self.addCleanup(self._check_errors)
        self.addCleanup(printer.close_printers)
        logging.disable(logging.WARNING)
        self.addCleanup(logging.disable, logging.NOTSET)
        root = logging.getLogger()
        self.exceptions = _Exceptions()
        handlers, root.handlers = root.handlers, [self.exceptions]
        self.addCleanup(setattr, root, "handlers", handlers)

    def expect_errors(self, pattern: str, why: str):
        """Let exceptions whose text contains `pattern` through; `why` names the known.yaml entry or the reason."""
        self.expected_errors.append((pattern, why))

    def _check_errors(self):
        found = [text for text, _error in hardware.ERRORS] + self.exceptions.found
        unexpected = [text for text in found if not any(pattern in text for pattern, _ in self.expected_errors)]
        self.assertEqual(unexpected, [], "a timer or event handler raised")


def chute(printer):
    km = printer.lookup_object("gcode_macro _km_globals").variables
    return km["park_x"], km["park_y"]


def at_chute(printer, xy) -> bool:
    x, y = chute(printer)
    return math.hypot(xy[0] - x, xy[1] - y) <= CHUTE_REACH


def assert_no_errors(test, printer, codes=()):
    """No errors, shutdown, unknown commands, or harness gaps, even caught ones; `codes` are QIDI error codes the flow
    is expected to report."""
    test.assertEqual(hardware.GAPS, [])
    errors = [line for line in printer.responses.errors
              if not any(line.startswith("!! Code:%s" % (code,)) for code in codes)]
    test.assertEqual(errors, [])
    # QIDI's stand-ins record the codes they report, and vo_box_motion reports QIDI's codes on the console.
    reported = set(printer.vendor.codes) | {line[len("!! Code:"):].split(";")[0] for line in printer.responses.errors
                                            if line.startswith("!! Code:")}
    test.assertEqual(sorted(reported), sorted(set(codes)))
    test.assertFalse(printer.is_shutdown(), printer.shutdown_message)
    stats = printer.status("print_stats")
    test.assertNotEqual(stats["state"], "error", stats["message"])
    unknown = [line for line in printer.unknown_commands
               if not any(line.split()[0].startswith(name) for name in UNKNOWN_ON_THE_PRINTER)]
    test.assertEqual(unknown, [])


def pushed_out(moves):
    """Each move with the filament it pushes out of the nozzle, mm. A forward move first takes back what earlier
    retracts pulled in; only what it pushes past that leaves the nozzle."""
    debt = 0.
    for move in moves:
        yield move, max(0., move.extrude - debt)
        debt = max(0., debt - move.extrude)


# The most a Box load recovery's shake extrudes in one move, mm: 6.5 mm on a stroke after a stall (design D5).
SHAKE_STROKE_MAX = 6.5


def load_recovery_shake(printer, move) -> bool:
    """Whether MOVE is one of a Box load recovery's shake strokes, or the slow extrusion after one, the only Box-flow
    extrusion away from the chute (design D5): at most 6.5 mm, ending on the printer profile's stroke along Y at
    box_shake_x or along X at box_shake_y."""
    if not 0. < move.extrude <= SHAKE_STROKE_MAX + .001:
        return False
    profile = printer.lookup_object("gcode_macro _vo_printer").variables
    try:
        shake_x, front, back, shake_y, left, right = (float(profile["box_" + name]) for name in (
            "shake_x", "shake_front_y", "shake_back_y", "shake_y", "shake_left_x", "shake_right_x"))
    except KeyError:
        return False
    x, y = move.end[:2]
    return (math.isclose(x, shake_x, abs_tol=.01) and front - .01 <= y <= back + .01) \
        or (math.isclose(y, shake_y, abs_tol=.01) and left - .01 <= x <= right + .01)


def assert_purges_only_at_the_chute(test, printer, first, last):
    """Filament that leaves the nozzle in moves[first:last] leaves it at the chute, or in a Box load recovery's shake
    (load_recovery_shake)."""
    for index, (move, out) in enumerate(pushed_out(printer.toolhead.moves)):
        if first <= index < last and out > .01 and not at_chute(printer, move.end[:2]) \
                and not load_recovery_shake(printer, move):
            x, y = chute(printer)
            test.fail(f"{out:.1f} mm left the nozzle at X{move.end[0]:g} Y{move.end[1]:g}, away from the chute at "
                      f"X{x:g} Y{y:g} ({' > '.join(move.stack)})")


def assert_rear_moves_around_the_chute(test, printer):
    """Toward the back, each printer's toolhead fits only between narrowing X limits (printer_geometry.REAR_LIMITS):
    motor mounts and the cable chain's mount on the Max 4, the chute's surround on the Plus 5 and Smart 5."""
    for move in printer.toolhead.moves:
        (x0, y0), (x1, y1) = move.start[:2], move.end[:2]
        for rear_y, x_low, x_high in REAR_LIMITS[printer.printer_id]:
            # X changes linearly along the part of the move behind rear_y, so its ends are its extremes.
            points = [(x, y) for x, y in ((x0, y0), (x1, y1)) if y > rear_y]
            if (y0 > rear_y) != (y1 > rear_y):
                points.append((x0 + (x1 - x0) * (rear_y - y0) / (y1 - y0), rear_y))
            for x, y in points:
                test.assertTrue(x_low <= x <= x_high, f"X{x:g} Y{y:g} behind Y{rear_y:g} outside X{x_low}-{x_high} "
                                                      f"({' > '.join(move.stack)})")


def cuts(printer) -> int:
    return sum(1 for command in printer.trace if command.name == "_VO_CUTTER_STRIKE")




def park(printer):
    """Where a load, unload, eject, cancel, or print end that finished at the chute leaves the toolhead: at the chute,
    or straight forward of it at the printer's chute_clear_y where it has one (the Smart 5, clear of its rear
    window)."""
    x, y = chute(printer)
    clear_y = printer.lookup_object("gcode_macro _vo_printer").variables.get("chute_clear_y")
    return (x, y) if clear_y is None else (x, float(clear_y))


def at_park(printer, xy) -> bool:
    x, y = park(printer)
    return math.hypot(xy[0] - x, xy[1] - y) <= CHUTE_REACH


def trace_homes(printer):
    """Each G28.6245197 from now on, as (axes, XY it starts from, moves before it). The harness's home queues no
    moves, so a touch is where it starts. The first is the one the homing override runs for, the rest its touches."""
    homes = []
    home = printer.gcode.register_command("G28.6245197", None)

    def traced(gcmd):
        homes.append(("".join(a for a in "XYZ" if gcmd.get(a, None) is not None),
                      tuple(printer.toolhead.get_position()[:2]), len(printer.toolhead.moves)))
        home(gcmd)
    printer.gcode.register_command("G28.6245197", traced)
    return homes


def assert_x_homes_clear_of_the_rear(test, printer, homes, since):
    """X never moves behind the printer's rear limit while it homes: nothing moves X before the first touch, which
    from behind the bed is Y's, straight forward, or a straight move forward first, and every X touch starts in
    front of the rear limit. Moves from `since` on stay inside the rear limits too."""
    rear_y = min(limit[0] for limit in REAR_LIMITS[printer.printer_id])
    touches = homes[1:]
    first = touches[0][2] if touches else len(printer.toolhead.moves)
    for move in printer.toolhead.moves[since:first]:
        test.assertEqual(move.start[0], move.end[0], f"X moved before homing ({' > '.join(move.stack)})")
    for axes, (_, y), _ in touches:
        if "X" in axes:
            test.assertLessEqual(y, rear_y, f"X homed from Y{y:g}, behind Y{rear_y:g}: {touches}")
    assert_rear_moves_around_the_chute(test, printer)
