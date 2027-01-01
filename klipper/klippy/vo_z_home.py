# Valve Oil: the last touches of a Z home, for both homing.py files (the
# common one and the Smart 5's). vo_klippy.so says when to lift, zero the load
# cell, touch, and stop, and which touch sets Z 0
# (rust/crates/vo-klippy/src/z_home.rs). This makes the moves it asks for.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging
import vo_klippy

# struct vo_zh_check's action
LAST, DONE, FAILED = range(2, 5)

def home_z(printer, toolhead, hmove, homepos, speed):
    loaded = vo_klippy.get_lib()
    if loaded is None:
        raise printer.command_error(
            "Z can't home without Valve Oil's vo_klippy.so, which can't be"
            " loaded. klippy.log says why. Run Valve Oil's installer again.")
    ffi, lib = loaded
    check = ffi.new("struct vo_zh_check *")
    xy = toolhead.get_position()[:2]
    last, height = False, 0.
    while 1:
        if lib.vo_zh_next(check, height):
            raise printer.command_error("Internal error in Z homing")
        text = ffi.string(check.text).decode()
        if check.action == DONE:
            logging.info(text)
            return
        if last:
            # That touch didn't count, so back to the frame of the others
            pos = toolhead.get_position()
            pos[2] += height - homepos[2]
            toolhead.set_position(pos)
        if check.lifts:
            toolhead.manual_move(xy + [check.lift], speed)
        if check.action == FAILED:
            toolhead.wait_moves()
            raise printer.command_error(text)
        if text:
            logging.info(text)
        if check.zero:
            # Once the nozzle is up and still
            toolhead.dwell(.1)
            toolhead.wait_moves()
            for endstop, name in hmove.endstops:
                endstop.home_zero()
        last = check.action == LAST
        start_z = toolhead.get_position()[2]
        height = hmove.homing_move(homepos, speed, probe_pos=not last)[2]
        if last:
            # Klipper's Z is 0 there now
            sp = hmove.stepper_positions[0]
            height = start_z + ((sp.trig_pos - sp.start_pos)
                                * sp.stepper.get_step_dist())
