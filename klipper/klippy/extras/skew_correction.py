# Printer Skew Correction
#
# This implementation is a port of Marlin's skew correction as
# implemented in planner.h, Copyright (C) Marlin Firmware
#
# https://github.com/MarlinFirmware/Marlin/tree/1.1.x/Marlin
#
# Copyright (C) 2019  Eric Callahan <arksine.code@gmail.com>
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import math

# Valve Oil: how far apart two positions may be and still be the same place,
# mm. The bed mesh's and Klipper's own rounding stay far below it.
SAME_PLACE = .001

def calc_skew_factor(ac, bd, ad):
    side = math.sqrt(2*ac*ac + 2*bd*bd - 4*ad*ad) / 2.
    return math.tan(math.pi/2 - math.acos(
        (ac*ac - side*side - ad*ad) / (2*side*ad)))

class PrinterSkew:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.name = config.get_name()
        self.current_profile_name = ""
        self.toolhead = None
        self.xy_factor = 0.
        self.xz_factor = 0.
        self.yz_factor = 0.
        self.skew_profiles = {}
        self._load_storage(config)
        self.next_transform = None
        # Valve Oil: whether moves go to the printer's own positions now, as
        # vo_skew sets it for filament changes and pauses.
        self.held = lambda: False
        # Valve Oil: the last position asked for, where it went, and whether
        # that was corrected. When correcting starts or stops, the toolhead
        # stays, and moves along Z or E leave it there: the next move along X
        # or Y goes to its own place. One that prints starts from its own
        # corrected start, so the line lies on the layer below. Until then a
        # travel along X or Y alone stays uncorrected, since it may be the
        # way straight out of the chute.
        self.last = self.out = None
        self.corrected = False
        self.limits = []
        gcode = self.printer.lookup_object('gcode')
        gcode.register_command('GET_CURRENT_SKEW', self.cmd_GET_CURRENT_SKEW,
                               desc=self.cmd_GET_CURRENT_SKEW_help)
        gcode.register_command('CALC_MEASURED_SKEW',
                               self.cmd_CALC_MEASURED_SKEW,
                               desc=self.cmd_CALC_MEASURED_SKEW_help)
        gcode.register_command('SET_SKEW', self.cmd_SET_SKEW,
                               desc=self.cmd_SET_SKEW_help)
        gcode.register_command('SKEW_PROFILE', self.cmd_SKEW_PROFILE,
                               desc=self.cmd_SKEW_PROFILE_help)
    # Valve Oil: the transform is in the chain only while a factor isn't zero,
    # so a print without correction doesn't pass every move through it.
    def _above(self):
        """The transform right above this one and the name of its link, (None,
        None) at the top of the chain, or None when this isn't in it."""
        above = name = None
        current = self.printer.lookup_object('gcode_move').move_transform
        while current is not None:
            if current is self:
                return above, name
            above = current
            # The tuning tower names its link differently.
            name = ('next_transform' if hasattr(current, 'next_transform')
                    else 'normal_transform')
            current = getattr(current, name, None)
        return None
    def _join(self):
        eventtime = self.printer.get_reactor().monotonic()
        status = self.printer.lookup_object('toolhead').get_status(eventtime)
        self.limits = [(status['axis_minimum'][axis],
                        status['axis_maximum'][axis]) for axis in (0, 1)]
        if self._above() is None:
            gcode_move = self.printer.lookup_object('gcode_move')
            self.next_transform = gcode_move.set_move_transform(
                self, force=True)
    def _leave(self):
        found = self._above()
        if found is None:
            return
        above, name = found
        if above is None:
            gcode_move = self.printer.lookup_object('gcode_move')
            gcode_move.set_move_transform(self.next_transform, force=True)
        else:
            setattr(above, name, self.next_transform)
        self.next_transform = None
    def _load_storage(self, config):
        stored_profs = config.get_prefix_sections(self.name)
        # Remove primary skew_correction section, as it is not a stored profile
        stored_profs = [s for s in stored_profs
                        if s.get_name() != self.name]
        for profile in stored_profs:
            name = profile.get_name().split(' ', 1)[1]
            self.skew_profiles[name] = {
                'xy_skew': profile.getfloat("xy_skew"),
                'xz_skew': profile.getfloat("xz_skew"),
                'yz_skew': profile.getfloat("yz_skew"),
            }
    def calc_skew(self, pos):
        skewed_x = pos[0] - pos[1] * self.xy_factor \
            - pos[2] * (self.xz_factor - (self.xy_factor * self.yz_factor))
        skewed_y = pos[1] - pos[2] * self.yz_factor
        return [skewed_x, skewed_y] + pos[2:]
    def calc_unskew(self, pos):
        skewed_x = pos[0] + pos[1] * self.xy_factor \
            + pos[2] * self.xz_factor
        skewed_y = pos[1] + pos[2] * self.yz_factor
        return [skewed_x, skewed_y] + pos[2:]
    def _is_at(self, position, corrected):
        self.out = list(position)
        self.last = self.calc_unskew(self.out) if corrected else self.out[:]
        self.corrected = corrected
    def get_position(self):
        position = self.next_transform.get_position()
        if self.out is None or any(
                abs(position[axis] - self.out[axis]) > SAME_PLACE
                for axis in (0, 1, 2)):
            # Homing or a move of the toolhead alone put it here.
            self._is_at(position, not self.held())
        return self.last[:3] + position[3:]
    def _place(self, position):
        """Where a corrected position is, no further than the X and Y travel
        when the position itself is inside it."""
        place = self.calc_skew(position)
        for axis, (low, high) in enumerate(self.limits):
            if low <= position[axis] <= high:
                place[axis] = min(max(place[axis], low), high)
            else:
                # Klipper refuses it as without correction.
                place[axis] = position[axis]
        return place
    def move(self, newpos, speed):
        if self.last is None:
            self.get_position()
        last = self.last
        corrected = not self.held()
        if corrected != self.corrected:
            stays = newpos[0] == last[0], newpos[1] == last[1]
            if all(stays):
                out = self.out[:2] + newpos[2:]
                self.next_transform.move(out, speed)
                self.last, self.out = list(newpos), out
                return
            if corrected and newpos[3] > last[3]:
                self.next_transform.move(self._place(last), speed)
            elif corrected and any(stays):
                corrected = False
        out = self._place(newpos) if corrected else list(newpos)
        self.next_transform.move(out, speed)
        self.last, self.out, self.corrected = list(newpos), out, corrected
    def set_factors(self, xy_factor, xz_factor, yz_factor,
                    uncorrected_here=False):
        """UNCORRECTED_HERE: the toolhead is where the print would be without
        correction, as after a power-loss resume, so the print's position
        stays and its next line goes to its own place."""
        corrects = xy_factor or xz_factor or yz_factor
        if corrects:
            self._join()
        self.xy_factor = xy_factor
        self.xz_factor = xz_factor
        self.yz_factor = yz_factor
        self.last = self.out = None
        if not corrects:
            self._leave()
        elif uncorrected_here:
            self._is_at(self.next_transform.get_position(), False)
        self.printer.lookup_object('gcode_move').reset_last_position()
    cmd_GET_CURRENT_SKEW_help = "Report current printer skew"
    def cmd_GET_CURRENT_SKEW(self, gcmd):
        out = "Current Printer Skew:"
        planes = ["XY", "XZ", "YZ"]
        factors = [self.xy_factor, self.xz_factor, self.yz_factor]
        for plane, fac in zip(planes, factors):
            out += '\n' + plane
            out += " Skew: %.6f radians, %.2f degrees" % (
                fac, math.degrees(fac))
        gcmd.respond_info(out)
    cmd_CALC_MEASURED_SKEW_help = "Calculate skew from measured print"
    def cmd_CALC_MEASURED_SKEW(self, gcmd):
        ac = gcmd.get_float("AC", above=0.)
        bd = gcmd.get_float("BD", above=0.)
        ad = gcmd.get_float("AD", above=0.)
        factor = calc_skew_factor(ac, bd, ad)
        gcmd.respond_info("Calculated Skew: %.6f radians, %.2f degrees"
                          % (factor, math.degrees(factor)))
    cmd_SET_SKEW_help = "Set skew based on lengths of measured object"
    def cmd_SET_SKEW(self, gcmd):
        if gcmd.get_int("CLEAR", 0):
            self.set_factors(0., 0., 0.)
            return
        planes = ["XY", "XZ", "YZ"]
        factors = [self.xy_factor, self.xz_factor, self.yz_factor]
        for i, plane in enumerate(planes):
            lengths = gcmd.get(plane, None)
            if lengths is not None:
                try:
                    lengths = lengths.strip().split(",", 2)
                    lengths = [float(l.strip()) for l in lengths]
                    if len(lengths) != 3:
                        raise Exception
                except Exception:
                    raise gcmd.error(
                        "skew_correction: improperly formatted entry for "
                        "plane [%s]\n%s" % (plane, gcmd.get_commandline()))
                factors[i] = calc_skew_factor(*lengths)
        self.set_factors(*factors)
    cmd_SKEW_PROFILE_help = "Profile management for skew_correction"
    def cmd_SKEW_PROFILE(self, gcmd):
        if gcmd.get('LOAD', None) is not None:
            name = gcmd.get('LOAD')
            self.current_profile_name = name
            prof = self.skew_profiles.get(name)
            if prof is None:
                gcmd.respond_info(
                    "skew_correction:  Load failed, unknown profile [%s]"
                    % (name))
                return
            self.set_factors(prof['xy_skew'], prof['xz_skew'], prof['yz_skew'])
        elif gcmd.get('SAVE', None) is not None:
            name = gcmd.get('SAVE')
            configfile = self.printer.lookup_object('configfile')
            cfg_name = self.name + " " + name
            configfile.set(cfg_name, 'xy_skew', self.xy_factor)
            configfile.set(cfg_name, 'xz_skew', self.xz_factor)
            configfile.set(cfg_name, 'yz_skew', self.yz_factor)
            # Copy to local storage
            self.skew_profiles[name] = {
                'xy_skew': self.xy_factor,
                'xz_skew': self.xz_factor,
                'yz_skew': self.yz_factor
            }
            gcmd.respond_info(
                "Skew Correction state has been saved to profile [%s]\n"
                "for the current session.  The SAVE_CONFIG command will\n"
                "update the printer config file and restart the printer."
                % (name))
        elif gcmd.get('REMOVE', None) is not None:
            name = gcmd.get('REMOVE')
            if name in self.skew_profiles:
                configfile = self.printer.lookup_object('configfile')
                configfile.remove_section('skew_correction ' + name)
                del self.skew_profiles[name]
                gcmd.respond_info(
                    "Profile [%s] removed from storage for this session.\n"
                    "The SAVE_CONFIG command will update the printer\n"
                    "configuration and restart the printer" % (name))
            else:
                gcmd.respond_info(
                    "skew_correction: No profile named [%s] to remove"
                    % (name))
    def get_status(self, eventtime):
        return {
            'current_profile_name': self.current_profile_name
        }

def load_config(config):
    return PrinterSkew(config)
