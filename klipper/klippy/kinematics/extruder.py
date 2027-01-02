# Code for handling printer nozzle extruders
#
# Copyright (C) 2016-2025  Kevin O'Connor <kevin@koconnor.net>
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import math, logging
import stepper, chelper

# Valve Oil: points a pressure advance curve is given to the step generation as
CURVE_PIECES = 24
# No measured filament needs more extra filament than this (mm)
MAX_CURVE_EXTRA = 5.

# Valve Oil: a pressure advance curve through measured points, as the two lists
# extruder_set_pressure_curve() takes. "points" are (extruder speed in mm/s,
# extra filament in mm). The extra filament grows roughly as a power of the
# speed, so the curve is a monotone cubic in log-log scale, which carries that
# power on below the slowest point. Raises ValueError for unusable points.
def pressure_curve(points):
    if len(points) < 2:
        raise ValueError("needs at least two points")
    for v, extra in points:
        if not (0. < v < 1000. and 0. < extra <= MAX_CURVE_EXTRA):
            raise ValueError("a point is out of range")
    for (v0, e0), (v1, e1) in zip(points, points[1:]):
        if not (v1 > v0 and e1 > e0):
            raise ValueError("speed and extra filament must both rise")
    x = [math.log(v) for v, extra in points]
    y = [math.log(extra) for v, extra in points]
    widths = [b - a for a, b in zip(x, x[1:])]
    rises = [(b - a) / w for a, b, w in zip(y, y[1:], widths)]
    # Fritsch-Butland slopes keep the curve rising between the points
    slopes = [rises[0]]
    for i in range(1, len(rises)):
        w0 = 2. * widths[i] + widths[i - 1]
        w1 = widths[i] + 2. * widths[i - 1]
        slopes.append((w0 + w1) / (w0 / rises[i - 1] + w1 / rises[i]))
    slopes.append(rises[-1])
    # Below the slowest point, never steeper than proportional nor flatter
    # than the 0.3 power, which would jump at a standstill
    low_power = min(max(slopes[0], .3), 1.)
    speeds, extras = [0.], [0.]
    first, last = x[0] - math.log(16.), x[-1]
    for n in range(CURVE_PIECES):
        at = first + (last - first) * n / (CURVE_PIECES - 1)
        if at <= x[0]:
            value = y[0] + low_power * (at - x[0])
        else:
            i = 0
            while i < len(widths) - 1 and at > x[i + 1]:
                i += 1
            w = widths[i]
            t = (at - x[i]) / w
            value = ((1. + 2. * t) * (1. - t)**2 * y[i]
                     + t * (1. - t)**2 * w * slopes[i]
                     + t * t * (3. - 2. * t) * y[i + 1]
                     + t * t * (t - 1.) * w * slopes[i + 1])
        speeds.append(math.exp(at))
        extras.append(math.exp(value))
    return speeds, extras

class ExtruderStepper:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.name = config.get_name().split()[-1]
        self.pressure_advance = self.pressure_advance_smooth_time = 0.
        self.config_pa = config.getfloat('pressure_advance', 0., minval=0.)
        self.config_smooth_time = config.getfloat(
                'pressure_advance_smooth_time', 0.040, above=0., maxval=.200)
        # Setup stepper
        self.stepper = stepper.PrinterStepper(config)
        ffi_main, ffi_lib = chelper.get_ffi()
        self.sk_extruder = ffi_main.gc(ffi_lib.extruder_stepper_alloc(),
                                       ffi_lib.extruder_stepper_free)
        self.stepper.set_stepper_kinematics(self.sk_extruder)
        self.motion_queue = None
        # Valve Oil: the pressure advance curve in use, which replaces
        # pressure_advance, and the name of the filament it was measured with
        self.curve = None
        self.curve_name = ""
        self.curve_told = False
        # Whether this print file's first change of the values was said
        self.file_advance_told = False
        self.printer.register_event_handler("virtual_sdcard:reset_file",
                                            self._handle_reset_file)
        # Register commands
        self.printer.register_event_handler("klippy:connect",
                                            self._handle_connect)
        gcode = self.printer.lookup_object('gcode')
        if self.name == 'extruder':
            gcode.register_mux_command("SET_PRESSURE_ADVANCE", "EXTRUDER", None,
                                       self.cmd_default_SET_PRESSURE_ADVANCE,
                                       desc=self.cmd_SET_PRESSURE_ADVANCE_help)
        gcode.register_mux_command("SET_PRESSURE_ADVANCE", "EXTRUDER",
                                   self.name, self.cmd_SET_PRESSURE_ADVANCE,
                                   desc=self.cmd_SET_PRESSURE_ADVANCE_help)
        if self.name == 'extruder':
            gcode.register_command("SET_PRESSURE_CURVE",
                                   self.cmd_SET_PRESSURE_CURVE,
                                   desc=self.cmd_SET_PRESSURE_CURVE_help)
        gcode.register_mux_command("SET_EXTRUDER_ROTATION_DISTANCE", "EXTRUDER",
                                   self.name, self.cmd_SET_E_ROTATION_DISTANCE,
                                   desc=self.cmd_SET_E_ROTATION_DISTANCE_help)
        gcode.register_mux_command("SYNC_EXTRUDER_MOTION", "EXTRUDER",
                                   self.name, self.cmd_SYNC_EXTRUDER_MOTION,
                                   desc=self.cmd_SYNC_EXTRUDER_MOTION_help)
    def _handle_connect(self):
        self._set_pressure_advance(self.config_pa, self.config_smooth_time)
    def get_status(self, eventtime):
        # While a curve is in use, pressure_advance is the ignored value
        return {'pressure_advance': self.pressure_advance,
                'smooth_time': self.pressure_advance_smooth_time,
                'pressure_curve': self.curve is not None,
                'pressure_curve_name': self.curve_name,
                'motion_queue': self.motion_queue}
    def find_past_position(self, print_time):
        mcu_pos = self.stepper.get_past_mcu_position(print_time)
        return self.stepper.mcu_to_commanded_position(mcu_pos)
    def sync_to_extruder(self, extruder_name):
        toolhead = self.printer.lookup_object('toolhead')
        toolhead.flush_step_generation()
        motion_queuing = self.printer.lookup_object('motion_queuing')
        if not extruder_name:
            self.stepper.set_trapq(None)
            self.motion_queue = None
            motion_queuing.check_step_generation_scan_windows()
            return
        extruder = self.printer.lookup_object(extruder_name, None)
        if extruder is None or not isinstance(extruder, PrinterExtruder):
            raise self.printer.command_error("'%s' is not a valid extruder."
                                             % (extruder_name,))
        self.stepper.set_position([extruder.last_position, 0., 0.])
        self.stepper.set_trapq(extruder.get_trapq())
        self.motion_queue = extruder_name
        motion_queuing.check_step_generation_scan_windows()
    def _handle_reset_file(self):
        self.curve_told = self.file_advance_told = False
    # Valve Oil: "curve" is pressure_curve()'s, or None to use the value
    def _set_pressure_advance(self, pressure_advance, smooth_time,
                              curve=False):
        if curve is False:
            curve = self.curve
        def active(pa, smooth, curve):
            return smooth if pa or curve is not None else 0.
        old_smooth_time = active(self.pressure_advance,
                                 self.pressure_advance_smooth_time, self.curve)
        new_smooth_time = active(pressure_advance, smooth_time, curve)
        if curve is not None and not new_smooth_time:
            raise self.printer.command_error(
                "A pressure curve needs a smooth time above 0")
        toolhead = self.printer.lookup_object("toolhead")
        ffi_main, ffi_lib = chelper.get_ffi()
        def apply(print_time):
            if curve is None:
                ffi_lib.extruder_set_pressure_advance(
                    self.sk_extruder, print_time, pressure_advance,
                    new_smooth_time)
                return
            speeds, extras = curve
            if ffi_lib.extruder_set_pressure_curve(
                    self.sk_extruder, print_time, speeds, extras, len(speeds),
                    new_smooth_time):
                logging.error("%s: pressure curve refused", self.name)
        if new_smooth_time != old_smooth_time:
            # Need full kinematic flush to change the smooth time
            toolhead.flush_step_generation()
            apply(0.)
            motion_queuing = self.printer.lookup_object('motion_queuing')
            motion_queuing.check_step_generation_scan_windows()
        elif curve is None or curve is not self.curve:
            toolhead.register_lookahead_callback(apply)
        self.curve = curve
        self.pressure_advance = pressure_advance
        self.pressure_advance_smooth_time = smooth_time
    def _curve_label(self):
        if self.curve_name:
            return "the pressure curve for %s" % (self.curve_name,)
        return "a pressure curve"
    cmd_SET_PRESSURE_CURVE_help = ("Use a pressure advance curve in place of"
                                   " the print file's pressure advance")
    def cmd_SET_PRESSURE_CURVE(self, gcmd):
        if not gcmd.get_int('ENABLE', 1, minval=0, maxval=1):
            was_on = self.curve is not None
            self._set_pressure_advance(self.pressure_advance,
                                       self.pressure_advance_smooth_time, None)
            self.curve_name = ""
            if was_on:
                gcmd.respond_info(
                    "Pressure curve off. Pressure advance is %.4f, and values"
                    " in the print file are used." % (self.pressure_advance,))
            return
        # FLOW is in mm^3/s and EXTRA the extra filament at each, in mm
        try:
            flows, extras = [[float(value) for value in
                              gcmd.get(name).split(',')]
                             for name in ('FLOW', 'EXTRA')]
        except ValueError:
            raise gcmd.error("FLOW and EXTRA are lists of numbers")
        if len(flows) != len(extras):
            raise gcmd.error("FLOW and EXTRA need the same number of values")
        extruder = self.printer.lookup_object('toolhead').get_extruder()
        area = extruder.filament_area
        try:
            curve = pressure_curve([(flow / area, extra)
                                    for flow, extra in zip(flows, extras)])
        except ValueError as e:
            raise gcmd.error("Pressure curve: %s" % (e,))
        self._set_pressure_advance(self.pressure_advance,
                                   self.pressure_advance_smooth_time, curve)
        self.curve_name = gcmd.get('NAME', "")
        self.curve_told = False
        gcmd.respond_info("Using %s. Pressure advance values in the print file"
                          " are ignored." % (self._curve_label(),))
    cmd_SET_PRESSURE_ADVANCE_help = "Set pressure advance parameters"
    def cmd_default_SET_PRESSURE_ADVANCE(self, gcmd):
        extruder = self.printer.lookup_object('toolhead').get_extruder()
        if extruder.extruder_stepper is None:
            raise gcmd.error("Active extruder does not have a stepper")
        strapq = extruder.extruder_stepper.stepper.get_trapq()
        if strapq is not extruder.get_trapq():
            raise gcmd.error("Unable to infer active extruder stepper")
        extruder.extruder_stepper.cmd_SET_PRESSURE_ADVANCE(gcmd)
    def cmd_SET_PRESSURE_ADVANCE(self, gcmd):
        before = (self.pressure_advance, self.pressure_advance_smooth_time)
        pressure_advance = gcmd.get_float('ADVANCE', self.pressure_advance,
                                          minval=0.)
        smooth_time = gcmd.get_float('SMOOTH_TIME',
                                     self.pressure_advance_smooth_time,
                                     minval=0., maxval=.200)
        self._set_pressure_advance(pressure_advance, smooth_time)
        msg = ("pressure_advance: %.6f\n"
               "pressure_advance_smooth_time: %.6f"
               % (pressure_advance, smooth_time))
        params = gcmd.get_command_parameters()
        if self.curve is not None:
            # Valve Oil: kept for when the curve is turned off, but not used.
            # Said once a print, as slicers can send hundreds.
            if 'ADVANCE' not in params:
                gcmd.respond_info(
                    "Using %s.\npressure_advance: %.6f (ignored)\n"
                    "pressure_advance_smooth_time: %.6f" % (
                        self._curve_label(), pressure_advance, smooth_time))
            elif not self.curve_told:
                self.curve_told = True
                gcmd.respond_info(
                    "Pressure advance %.4f ignored, using %s."
                    % (pressure_advance, self._curve_label()))
            return
        quiet = (pressure_advance, smooth_time) == before
        if not quiet:
            sdcard = self.printer.lookup_object('virtual_sdcard', None)
            if sdcard is not None and sdcard.is_cmd_from_sd():
                quiet = self.file_advance_told
                self.file_advance_told = True
        if quiet and ('ADVANCE' in params or 'SMOOTH_TIME' in params):
            # Valve Oil: slicers send the same values at every layer, and
            # adaptive pressure advance sends over 100,000 changes in a
            # print. Only a print file's first change, any other change, or
            # a request for the values is logged and shown. A new log file
            # still starts with them.
            self.printer.set_rollover_info(
                self.name, "%s: %s" % (self.name, msg), log=False)
            return
        self.printer.set_rollover_info(self.name, "%s: %s" % (self.name, msg))
        gcmd.respond_info(msg, log=False)
    cmd_SET_E_ROTATION_DISTANCE_help = "Set extruder rotation distance"
    def cmd_SET_E_ROTATION_DISTANCE(self, gcmd):
        rotation_dist = gcmd.get_float('DISTANCE', None)
        if rotation_dist is not None:
            if not rotation_dist:
                raise gcmd.error("Rotation distance can not be zero")
            invert_dir, orig_invert_dir = self.stepper.get_dir_inverted()
            next_invert_dir = orig_invert_dir
            if rotation_dist < 0.:
                next_invert_dir = not orig_invert_dir
                rotation_dist = -rotation_dist
            toolhead = self.printer.lookup_object('toolhead')
            toolhead.flush_step_generation()
            self.stepper.set_rotation_distance(rotation_dist)
            self.stepper.set_dir_inverted(next_invert_dir)
        else:
            rotation_dist, spr = self.stepper.get_rotation_distance()
        invert_dir, orig_invert_dir = self.stepper.get_dir_inverted()
        if invert_dir != orig_invert_dir:
            rotation_dist = -rotation_dist
        gcmd.respond_info("Extruder '%s' rotation distance set to %0.6f"
                          % (self.name, rotation_dist))
    cmd_SYNC_EXTRUDER_MOTION_help = "Set extruder stepper motion queue"
    def cmd_SYNC_EXTRUDER_MOTION(self, gcmd):
        ename = gcmd.get('MOTION_QUEUE')
        self.sync_to_extruder(ename)
        gcmd.respond_info("Extruder '%s' now syncing with '%s'"
                          % (self.name, ename))

# Tracking for hotend heater, extrusion motion queue, and extruder stepper
class PrinterExtruder:
    def __init__(self, config, extruder_num):
        self.printer = config.get_printer()
        self.name = config.get_name()
        self.last_position = 0.
        # Setup hotend heater
        pheaters = self.printer.load_object(config, 'heaters')
        gcode_id = 'T%d' % (extruder_num,)
        self.heater = pheaters.setup_heater(config, gcode_id)
        # Setup kinematic checks
        self.nozzle_diameter = config.getfloat('nozzle_diameter', above=0.)
        filament_diameter = config.getfloat(
            'filament_diameter', minval=self.nozzle_diameter)
        self.filament_area = math.pi * (filament_diameter * .5)**2
        def_max_cross_section = 4. * self.nozzle_diameter**2
        def_max_extrude_ratio = def_max_cross_section / self.filament_area
        max_cross_section = config.getfloat(
            'max_extrude_cross_section', def_max_cross_section, above=0.)
        self.max_extrude_ratio = max_cross_section / self.filament_area
        logging.info("Extruder max_extrude_ratio=%.6f", self.max_extrude_ratio)
        toolhead = self.printer.lookup_object('toolhead')
        max_velocity, max_accel = toolhead.get_max_velocity()
        self.max_e_velocity = config.getfloat(
            'max_extrude_only_velocity', max_velocity * def_max_extrude_ratio
            , above=0.)
        self.max_e_accel = config.getfloat(
            'max_extrude_only_accel', max_accel * def_max_extrude_ratio
            , above=0.)
        self.max_e_dist = config.getfloat(
            'max_extrude_only_distance', 50., minval=0.)
        # Valve Oil: the flow (mm^3/s) printing moves are held to, 0 for any,
        # the extruder speed it takes, and how many moves it slowed
        self.max_flow = self.max_flow_velocity = 0.
        self.max_flow_moves = 0
        self.instant_corner_v = config.getfloat(
            'instantaneous_corner_velocity', 1., minval=0.)
        # Setup extruder trapq (trapezoidal motion queue)
        self.motion_queuing = self.printer.load_object(config, 'motion_queuing')
        self.trapq = self.motion_queuing.allocate_trapq()
        self.trapq_append = self.motion_queuing.lookup_trapq_append()
        # Setup extruder stepper
        self.extruder_stepper = None
        if (config.get('step_pin', None) is not None
            or config.get('dir_pin', None) is not None
            or config.get('rotation_distance', None) is not None):
            self.extruder_stepper = ExtruderStepper(config)
            self.extruder_stepper.stepper.set_trapq(self.trapq)
        # Register commands
        gcode = self.printer.lookup_object('gcode')
        if self.name == 'extruder':
            toolhead.set_extruder(self, 0.)
            gcode.register_command("M104", self.cmd_M104)
            gcode.register_command("M109", self.cmd_M109)
        gcode.register_mux_command("ACTIVATE_EXTRUDER", "EXTRUDER",
                                   self.name, self.cmd_ACTIVATE_EXTRUDER,
                                   desc=self.cmd_ACTIVATE_EXTRUDER_help)
    def get_status(self, eventtime):
        sts = self.heater.get_status(eventtime)
        sts['can_extrude'] = self.heater.can_extrude
        if self.extruder_stepper is not None:
            sts.update(self.extruder_stepper.get_status(eventtime))
        return sts
    def get_name(self):
        return self.name
    def get_heater(self):
        return self.heater
    def get_trapq(self):
        return self.trapq
    def get_axis_gcode_id(self):
        return 'E'
    def stats(self, eventtime):
        return self.heater.stats(eventtime)
    def set_max_flow(self, flow):
        self.max_flow = flow
        self.max_flow_velocity = flow / self.filament_area
    def check_move(self, move, ea_index):
        if not self.heater.can_extrude:
            raise self.printer.command_error(
                "Extrude below minimum temp\n"
                "See the 'min_extrude_temp' config option for details")
        axis_r = move.axes_r[ea_index]
        axis_d = move.axes_d[ea_index]
        if (not move.axes_d[0] and not move.axes_d[1]) or axis_r < 0.:
            # Extrude only move (or retraction move) - limit accel and velocity
            # Valve Oil: "not within" for each limit, so a NaN fails them too
            if not abs(axis_d) <= self.max_e_dist:
                raise self.printer.command_error(
                    "Extrude only move too long (%.3fmm vs %.3fmm)\n"
                    "See the 'max_extrude_only_distance' config"
                    " option for details" % (axis_d, self.max_e_dist))
            inv_extrude_r = 1. / abs(axis_r)
            move.limit_speed(self.max_e_velocity * inv_extrude_r,
                             self.max_e_accel * inv_extrude_r)
        elif not axis_r <= self.max_extrude_ratio:
            if axis_d <= self.nozzle_diameter * self.max_extrude_ratio:
                # Permit extrusion if amount extruded is tiny
                return
            area = axis_r * self.filament_area
            logging.debug("Overextrude: %s vs %s (area=%.3f dist=%.3f)",
                          axis_r, self.max_extrude_ratio, area, move.move_d)
            raise self.printer.command_error(
                "Move exceeds maximum extrusion (%.3fmm^2 vs %.3fmm^2)\n"
                "See the 'max_extrude_cross_section' config option for details"
                % (area, self.max_extrude_ratio * self.filament_area))
        elif self.max_flow_velocity:
            # Valve Oil: slow the move to the flow the hotend keeps up with
            speed = self.max_flow_velocity / axis_r
            speed2 = speed * speed
            if speed2 < move.max_cruise_v2:
                # Less than 2% slower is a slicer's rounding
                if speed2 < .96 * move.max_cruise_v2:
                    self.max_flow_moves += 1
                move.limit_speed(speed, move.accel)
    def calc_junction(self, prev_move, move, ea_index):
        diff_r = move.axes_r[ea_index] - prev_move.axes_r[ea_index]
        if diff_r:
            return (self.instant_corner_v / abs(diff_r))**2
        return move.max_cruise_v2
    def process_move(self, print_time, move, ea_index):
        axis_r = move.axes_r[ea_index]
        accel = move.accel * axis_r
        start_v = move.start_v * axis_r
        cruise_v = move.cruise_v * axis_r
        can_pressure_advance = False
        if axis_r > 0. and (move.axes_d[0] or move.axes_d[1]):
            can_pressure_advance = True
        # Queue movement (x is extruder movement, y is pressure advance flag)
        self.trapq_append(self.trapq, print_time,
                          move.accel_t, move.cruise_t, move.decel_t,
                          move.start_pos[ea_index], 0., 0.,
                          1., can_pressure_advance, 0.,
                          start_v, cruise_v, accel)
        self.last_position = move.end_pos[ea_index]
    def find_past_position(self, print_time):
        if self.extruder_stepper is None:
            return 0.
        return self.extruder_stepper.find_past_position(print_time)
    def cmd_M104(self, gcmd, wait=False):
        # Set Extruder Temperature
        temp = gcmd.get_float('S', 0.)
        index = gcmd.get_int('T', None, minval=0)
        if index is not None:
            section = 'extruder'
            if index:
                section = 'extruder%d' % (index,)
            extruder = self.printer.lookup_object(section, None)
            if extruder is None:
                if temp <= 0.:
                    return
                raise gcmd.error("Extruder not configured")
        else:
            extruder = self.printer.lookup_object('toolhead').get_extruder()
        pheaters = self.printer.lookup_object('heaters')
        pheaters.set_temperature(extruder.get_heater(), temp, wait)
    def cmd_M109(self, gcmd):
        # Set Extruder Temperature and Wait
        self.cmd_M104(gcmd, wait=True)
    cmd_ACTIVATE_EXTRUDER_help = "Change the active extruder"
    def cmd_ACTIVATE_EXTRUDER(self, gcmd):
        toolhead = self.printer.lookup_object('toolhead')
        if toolhead.get_extruder() is self:
            gcmd.respond_info("Extruder %s already active" % (self.name,))
            return
        gcmd.respond_info("Activating extruder %s" % (self.name,))
        toolhead.flush_step_generation()
        toolhead.set_extruder(self, self.last_position)
        self.printer.send_event("extruder:activate_extruder")

# Dummy extruder class used when a printer has no extruder at all
class DummyExtruder:
    def __init__(self, printer):
        self.printer = printer
    def check_move(self, move, ea_index):
        raise move.move_error("Extrude when no extruder present")
    def find_past_position(self, print_time):
        return 0.
    def calc_junction(self, prev_move, move, ea_index):
        return move.max_cruise_v2
    def get_name(self):
        return ""
    def get_heater(self):
        raise self.printer.command_error("Extruder not configured")
    def get_trapq(self):
        return None
    def get_axis_gcode_id(self):
        return 'E'

def add_printer_objects(config):
    printer = config.get_printer()
    for i in range(99):
        section = 'extruder'
        if i:
            section = 'extruder%d' % (i,)
        if not config.has_section(section):
            break
        pe = PrinterExtruder(config.getsection(section), i)
        printer.add_object(section, pe)
