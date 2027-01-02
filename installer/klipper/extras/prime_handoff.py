# Prime line placement and hand-off for Valve Oil.
#
# The slicer start G-code draws a front prime line 10 mm in front of the first
# layer. The slicer knows only the first layer's bounds there, not which part
# the print starts on, so the line used to end at the first layer's left edge
# and the nozzle then crossed the bed to a first part on the right (issue
# #719). _VO_PRIME_LINE_START reads ahead in the print file to where the print
# first extrudes after the start G-code, and travels to a line that ends in
# front of it. The slicer keeps the line's Y, in front of everything on the
# first layer (skirt, brim and wipe tower included), so only X moves. The line
# runs toward -X as before, or toward +X when it wouldn't fit, and stays
# between MIN_X and MAX_X. When the file can't be read, isn't a print, or the
# first extrusion isn't found, the line ends at X= as before.
# _VO_PRIME_LINE_DRAW then draws LENGTH= mm of the line with E= mm of
# filament, at the speed the slicer set last.
#
# After the prime line, the slicer travels to the first part. The nozzle oozed
# on that travel and the print's first line started a few millimetres late.
# OrcaSlicer retracts only its own retraction length before that travel, and
# puts back only that; a retract in the start G-code alone left the first line
# that much shorter, because neither slicer knows to put it back.
#
# _VO_PRIME_RETRACT, at the end of the prime line, pulls the filament back
# (0.8 mm unless LENGTH= says otherwise) and puts it back right before the
# first move after it that extrudes, which is after the travel: in
# OrcaSlicer, its own unretract at the first part. Until then this module
# sees G0, G1, G2 and G3 first; after it, they're Klipper's again. A hand-off
# armed during a print that ends before anything extrudes is dropped.

import logging
import os

from .vo_printer_state import printing

MOVES = ("G0", "G1", "G2", "G3")
STATE = "_vo_prime_handoff"
SPEED = 1800
DEFAULT_LENGTH = 0.8
MAX_LENGTH = 5.
# The read-ahead stops after this much of the file. The first extrusion is a
# few kilobytes after the start G-code's retract in OrcaSlicer and QIDI Studio
# files.
SCAN_LIMIT = 256 * 1024
SCAN_CHUNK = 16 * 1024
RETRACT = b"_VO_PRIME_RETRACT"


def _params(words):
    params = {}
    for word in words:
        try:
            params[word[:1].upper().decode("latin-1")] = float(word[1:])
        except ValueError:
            pass
    return params


def first_extrusion(fd, pos, pause, limit=SCAN_LIMIT):
    """Read the print file FD from byte POS for the first move that extrudes
    after the next _VO_PRIME_RETRACT line. Returns the X and Y the nozzle is
    at when it starts extruding, or None when the file doesn't say within
    LIMIT bytes."""
    end = pos + limit
    carry = b""
    retracted = False
    # The start G-code leaves absolute moves and relative extrusion at the
    # retract.
    absolute, absolute_e = True, False
    x = y = None
    e = 0.
    while pos < end:
        data = os.pread(fd, min(SCAN_CHUNK, end - pos), pos)
        if not data:
            lines = [carry]
        else:
            pos += len(data)
            lines = (carry + data).split(b"\n")
            carry = lines.pop()
        for line in lines:
            words = line.split(b";", 1)[0].split()
            if not words:
                continue
            command = words[0].upper()
            if not retracted:
                retracted = command == RETRACT
                continue
            if command == b"G90":
                absolute = True
            elif command == b"G91":
                absolute = False
            elif command == b"M82":
                absolute_e = True
            elif command == b"M83":
                absolute_e = False
            elif command == b"G92":
                params = _params(words[1:])
                x = params.get("X", x)
                y = params.get("Y", y)
                e = params.get("E", e)
            elif command in (b"G0", b"G1", b"G2", b"G3"):
                params = _params(words[1:])
                if "E" in params:
                    if absolute and absolute_e:
                        extruded, e = params["E"] - e, params["E"]
                    else:
                        extruded = params["E"]
                    if extruded > 0.:
                        return (x, y) if None not in (x, y) else None
                if absolute:
                    x = params.get("X", x)
                    y = params.get("Y", y)
                else:
                    if x is not None:
                        x += params.get("X", 0.)
                    if y is not None:
                        y += params.get("Y", 0.)
        if not data:
            break
        pause()
    return None


class PrimeHandoff:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.gcode_move = None
        self.sdcard = None
        self.pending = 0.
        self.in_print = False
        self.originals = {}
        # The prime line being drawn: [X the nozzle is at, X direction].
        self.line = None
        self.printer.register_event_handler("klippy:connect", self._connect)
        self.gcode.register_command(
            "_VO_PRIME_LINE_START", self.cmd_VO_PRIME_LINE_START,
            desc="Travel to the start of the prime line, which ends in front "
                 "of where the print first extrudes")
        self.gcode.register_command(
            "_VO_PRIME_LINE_DRAW", self.cmd_VO_PRIME_LINE_DRAW,
            desc="Draw the next part of the prime line")
        self.gcode.register_command(
            "_VO_PRIME_RETRACT", self.cmd_VO_PRIME_RETRACT,
            desc="Retract at the end of the prime line and put it back on "
                 "the next move that extrudes")

    def _connect(self):
        self.gcode_move = self.printer.lookup_object("gcode_move")
        self.sdcard = self.printer.lookup_object("virtual_sdcard", None)

    def get_status(self, eventtime):
        return {"pending": self.pending}

    def _move_extruder(self, distance):
        # SAVE/RESTORE_GCODE_STATE keep the G-code E position, so a print in
        # absolute extrusion carries on where the slicer expects.
        self.gcode.run_script_from_command(
            "SAVE_GCODE_STATE NAME=%s\nM83\nG1 E%.4f F%d\n"
            "RESTORE_GCODE_STATE NAME=%s" % (STATE, distance, SPEED, STATE))

    def _extrudes(self, gcmd):
        e = gcmd.get_float("E", None)
        if e is None:
            return False
        status = self.gcode_move.get_status()
        if not status["absolute_extrude"]:
            return e > 0.
        return e > status["gcode_position"][3]

    def _first_part(self):
        """Where the print file being printed first extrudes after the prime
        line, or None."""
        handle = getattr(self.sdcard, "current_file", None)
        if handle is None or not printing(self.printer):
            return None
        try:
            return first_extrusion(
                handle.fileno(), self.sdcard.file_position,
                lambda: self.reactor.pause(self.reactor.monotonic()))
        except Exception:
            # The line goes where the slicer put it rather than fail the
            # print.
            logging.exception("vo_prime_handoff: reading ahead for the"
                              " first part failed")
            return None

    def cmd_VO_PRIME_LINE_START(self, gcmd):
        edge = gcmd.get_float("X")
        y = gcmd.get_float("Y")
        low = gcmd.get_float("MIN_X")
        length = gcmd.get_float("LENGTH", above=0.)
        high = gcmd.get_float("MAX_X", minval=low + length)
        speed = gcmd.get_float("F", above=0.)
        part = self._first_part()
        end = min(max(part[0] if part else edge, low), high)
        if end + length <= high:
            start, direction = end + length, -1.
        elif end - length >= low:
            start, direction = end - length, 1.
        else:
            start, direction = high, -1.
        self.line = [start, direction]
        logging.info("vo_prime_handoff: prime line from X%.1f to X%.1f at"
                     " Y%.1f, %s", start, start + direction * length, y,
                     "for the first part at X%.1f Y%.1f" % part if part
                     else "at the first layer's edge")
        self.gcode.run_script_from_command(
            "G1 X%.3f Y%.3f F%.0f" % (start, y, speed))

    def cmd_VO_PRIME_LINE_DRAW(self, gcmd):
        length = gcmd.get_float("LENGTH", above=0.)
        e = gcmd.get_float("E", minval=0.)
        if self.line is None:
            logging.warning("vo_prime_handoff: _VO_PRIME_LINE_DRAW without"
                            " _VO_PRIME_LINE_START draws nothing")
            return
        self.line[0] += self.line[1] * length
        self.gcode.run_script_from_command(
            "G1 X%.3f E%.4f" % (self.line[0], e))

    def cmd_VO_PRIME_RETRACT(self, gcmd):
        alert = self.printer.lookup_object("vo_load_alert", None)
        if alert is not None:
            alert.print_ready()
        length = gcmd.get_float("LENGTH", DEFAULT_LENGTH, minval=0.,
                                maxval=MAX_LENGTH)
        self.line = None
        # The prime line is done, and with it the print start
        # (vo_start_stages).
        self.printer.send_event("vo_prime_handoff:retract")
        if self.pending or not length:
            return
        self._move_extruder(-length)
        self.pending = length
        self.in_print = printing(self.printer)
        for name in MOVES:
            original = self.gcode.register_command(name, None)
            if original is None:
                continue
            self.originals[name] = original
            self.gcode.register_command(name, self._wrap(original),
                                        desc=self._help(name))

    def _help(self, name):
        return getattr(self.gcode, "gcode_help", {}).get(name)

    def _wrap(self, original):
        def move(gcmd):
            if self.in_print and not printing(self.printer):
                self._release()
            elif self._extrudes(gcmd):
                length = self.pending
                self._release()
                position = self.gcode_move.get_status()["gcode_position"]
                logging.info("vo_prime_handoff: put back %.2f mm at X%.1f"
                             " Y%.1f", length, position[0], position[1])
                self._move_extruder(length)
            original(gcmd)
        return move

    def _release(self):
        self.pending = 0.
        originals, self.originals = self.originals, {}
        for name, original in originals.items():
            self.gcode.register_command(name, None)
            self.gcode.register_command(name, original, desc=self._help(name))


def load_config(config):
    return PrimeHandoff(config)
