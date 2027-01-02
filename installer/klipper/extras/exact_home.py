# Puts X and Y right after a home by where their motors stand.
#
# X and Y home by pushing against the frame until the motor's stall is
# noticed, which is up to 0.1 mm early or late. But a motor can only stand
# where its electrical cycle lets it, every 0.78 mm of belt, so Klipper's
# position less the motor's place in its cycle is the same after every home
# that was right. The Max 4's motors slip against the frame, which left Y up
# to 1.1 mm off, and its encoders know a motor's place in the whole turn,
# 39 mm of belt. They count from where the driver was switched on, so a power
# cut moves that place by some whole cycles, and the homes after it find by how
# many. vo_klippy.so (rust/crates/vo-klippy/src/exact_home.rs)
# learns what it is on this printer from the first homes and then says how far
# off a home was. Klipper's position is corrected by that. Nothing moves.
#
# `_VO_EXACT_HOME` runs at the end of every X/Y home, with the toolhead
# standing still. The angles are phase correction's: the microstep counter of
# the Plus 5's and Q2's drivers, the encoder of the Max 4's, and the step
# count of the Smart 5's mainboard. A home whose motors can't be read, or that
# is too far off to tell which way, stays as it is, as before.

import logging

from .vo_printer_state import print_active, save_variable, saved_variables

VARIABLE = "vo_exact_home"
MOTORS = ("stepper_x", "stepper_y")
BOOT_ID = "/proc/sys/kernel/random/boot_id"
# struct vo_exact_home's action
LEARNING, RIGHT, UNCLEAR = range(3)


class ExactHome:
    """`shift` is vo_homing_guard's HomeShift, which knows the homed axes and
    logs each home."""

    def __init__(self, printer, shift):
        self.printer = printer
        self.shift = shift
        # Why the motors can't be read, once it's logged
        self.reason = None
        try:
            with open(BOOT_ID) as f:
                self.boot = f.read().strip()
        except OSError:
            self.boot = ""
        printer.register_event_handler("closed_loop:driver_restart",
                                       self._driver_restart)

    def _driver_restart(self, name):
        """A driver starts again without a power cut, so the next home finds
        where its encoder counts from, also after Klipper has restarted."""
        saved = saved_variables(self.printer).get(VARIABLE)
        if isinstance(saved, dict):
            save_variable(self.printer, VARIABLE, dict(saved, boot=""))

    def cmd_EXACT_HOME(self, gcmd):
        if not {"x", "y"} <= self.shift.homed:
            return
        try:
            self._correct()
        except Exception:
            # The home is as good as it was without this.
            logging.exception("vo_exact_home: the home stays as it is")

    def _sources(self):
        """What reads each motor's angle, or None."""
        phase = self.printer.lookup_object("vo_phase_correction", None)
        motors = {motor.name: motor.source
                  for motor in getattr(phase, "motors", None) or ()}
        reason = None
        if phase is None or not phase.available:
            reason = getattr(phase, "reason", None) or "no phase correction"
        elif not set(MOTORS) <= set(motors):
            reason = "phase correction has other motors"
        if reason != self.reason:
            self.reason = reason
            if reason is not None:
                logging.info("vo_exact_home: the motors can't be read (%s)",
                             reason)
        return None if reason else [motors[name] for name in MOTORS]

    def _correct(self):
        # Not in a Klipper of QIDI's
        import vo_klippy
        loaded, sources = vo_klippy.get_lib(), self._sources()
        if loaded is None or sources is None:
            return
        ffi, lib = loaded
        toolhead = self.printer.lookup_object("toolhead")
        toolhead.wait_moves()
        kin = toolhead.get_kinematics()
        home = ffi.new("struct vo_exact_home *")
        printer = []
        for place, source in enumerate(sources):
            steps, counter = (source.read_place() if source.cycles > 1
                              else source.read())
            stepper = source.stepper
            home.cycle[place] = source.phases() * stepper.get_step_dist()
            home.turn[place] = source.cycles * home.cycle[place]
            home.at[place] = (stepper.mcu_to_commanded_position(steps)
                              - source.dir_sign() * counter
                              / (1024. * source.cycles)
                              * home.turn[place])
            # What was learned holds only for these
            printer += [round(home.turn[place], 6), source.dir_sign(),
                        kin.rails[place].get_homing_info().position_endstop]
        # Homes that end at the first motor to stall end up to a full step
        # sooner than those it was learned from before.
        if all(getattr(end, "get_other", lambda: None)() is not None
               for rail in kin.rails[:2] for end, _ in rail.get_endstops()):
            printer.append("first to stall")
        # The Max 4's drivers end a touch sooner with Valve Oil's firmware, which
        # leaves a home 0.3 mm from what it was learned from with QIDI's.
        drivers = [(axis, self.printer.lookup_object("closed_loop " + axis,
                                                     None)) for axis in "xy"]
        drivers = {axis: driver.get_status(None) for axis, driver in drivers
                   if driver is not None}
        if any(s.get("stepper_version") is None for s in drivers.values()):
            return
        ours = [a for a, s in drivers.items() if s.get("valve_oil_firmware")]
        if ours:
            printer.append("valve oil drivers " + "".join(ours))
        self._recall(home, printer)
        home.held = print_active(self.printer)
        if lib.vo_exact_home(home):
            logging.info("vo_exact_home: no home has these numbers: %s",
                         list(home.at))
            return
        learned = [round(v, 4) for v in home.learned] if home.known else []
        save_variable(self.printer, VARIABLE, {
            "printer": printer, "learned": learned, "boot": self.boot,
            "whole": list(home.whole), "since": home.since,
            "seen": [[round(v, 4) for v in home.seen[i]]
                     for i in range(home.count)]})
        # The toolhead's X and Y for what each motor is off
        off = kin.calc_position({
            stepper.get_name(): 0. for stepper in kin.get_steppers()
            } | dict(zip(MOTORS, home.off)))[:2]
        if home.action == RIGHT:
            position = toolhead.get_position()
            for axis, value in enumerate(off):
                position[axis] -= value
            toolhead.set_position(position)
            self.shift.corrected(off)
            self.shift.log.write("X and Y put right by %+.3f and %+.3f mm, by"
                                 " where their motors stand"
                                 % (-off[0], -off[1]))
        elif home.action == UNCLEAR:
            self.shift.log.write("X and Y stay as they homed, since their"
                                 " motors stand %+.3f and %+.3f mm from where"
                                 " they should, too far to tell which way"
                                 % tuple(home.off))
        else:
            self.shift.log.write("X and Y stay as they homed, since where"
                                 " their motors stand isn't learned yet (%d"
                                 " homes)" % (home.count,))

    def _recall(self, home, printer):
        """Put what earlier homes taught into `home`, unless it isn't of this
        printer as it's set up now."""
        saved = saved_variables(self.printer).get(VARIABLE)
        try:
            if list(saved["printer"]) != printer:
                return
            seen = [[float(v) for v in values] for values in saved["seen"]]
            learned = [float(v) for v in saved["learned"]]
            whole = [int(v) for v in saved.get("whole", (0, 0))]
            since = max(0, min(int(saved.get("since", 0)), 1000))
            if (any(len(v) != 2 for v in seen) or len(learned) not in (0, 2)
                    or len(whole) != 2):
                return
        except (TypeError, KeyError, ValueError):
            return
        home.whole = whole
        if self.boot and saved.get("boot") == self.boot:
            home.since = since
        seen = seen[-len(home.seen):]
        home.count = len(seen)
        for place, values in enumerate(seen):
            home.seen[place] = values
        if learned:
            home.known = 1
            home.learned = learned
