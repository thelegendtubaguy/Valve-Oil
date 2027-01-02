# Code for coordinating events on the printer toolhead
#
# Copyright (C) 2016-2025  Kevin O'Connor <kevin@koconnor.net>
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import math, logging, importlib, collections, itertools
import mcu, chelper, kinematics.extruder
from extras import motion_queuing

# Common suffixes: _d is distance (in mm), _v is velocity (in
#   mm/second), _v2 is velocity squared (mm^2/s^2), _t is time (in
#   seconds), _r is ratio (scalar between 0.0 and 1.0)

# Class to track each move request
class Move:
    # Valve Oil: slots for the attributes every move gets, which are read for
    # each move in the lookahead and as it's queued. __dict__ keeps other
    # attributes working.
    __slots__ = (
        'toolhead', 'start_pos', 'end_pos', 'accel', 'junction_deviation',
        'timing_callbacks', 'is_kinematic_move', 'move_d', 'axes_d',
        'axes_r', 'min_move_t', 'max_start_v2', 'max_cruise_v2', 'delta_v2',
        'next_junction_v2', 'max_mcr_start_v2', 'mcr_delta_v2', 'start_v',
        'cruise_v', 'end_v', 'accel_t', 'cruise_t', 'decel_t', 'resume',
        '__dict__', '__weakref__')
    def __init__(self, toolhead, start_pos, end_pos, speed):
        self.toolhead = toolhead
        self.start_pos = start_pos = tuple(start_pos)
        self.end_pos = end_pos = tuple(end_pos)
        self.accel = toolhead.max_accel
        self.junction_deviation = toolhead.junction_deviation
        self.timing_callbacks = []
        # Valve Oil: where a print file goes on after this move
        self.resume = None
        velocity = min(speed, toolhead.max_velocity)
        self.is_kinematic_move = True
        if len(start_pos) == 4 and len(end_pos) == 4:
            # Valve Oil: the usual case, X, Y, Z and one extruder, written out
            sx, sy, sz, se = start_pos
            ex, ey, ez, ee = end_pos
            dx = ex - sx
            dy = ey - sy
            dz = ez - sz
            de = ee - se
            self.move_d = move_d = math.sqrt(dx*dx + dy*dy + dz*dz)
            if not move_d >= .000000001:
                # Extrude only move
                # Valve Oil: or a NaN, which no limit check would refuse
                if move_d != move_d or de != de:
                    raise self.move_error("Move to an invalid position")
                self.end_pos = (sx, sy, sz, ee)
                self.axes_d = [0., 0., 0., de]
                self.move_d = move_d = abs(de)
                inv_move_d = 0.
                if move_d:
                    inv_move_d = 1. / move_d
                self.accel = 99999999.9
                velocity = speed
                self.is_kinematic_move = False
                self.axes_r = [0. * inv_move_d, 0. * inv_move_d,
                               0. * inv_move_d, de * inv_move_d]
            else:
                inv_move_d = 1. / move_d
                self.axes_d = [dx, dy, dz, de]
                self.axes_r = [dx * inv_move_d, dy * inv_move_d,
                               dz * inv_move_d, de * inv_move_d]
        else:
            self.axes_d = axes_d = [ep - sp
                                    for sp, ep in zip(start_pos, end_pos)]
            self.move_d = move_d = math.sqrt(sum([d*d for d in axes_d[:3]]))
            if not move_d >= .000000001:
                # Extrude only move
                if math.isnan(sum(axes_d)):
                    raise self.move_error("Move to an invalid position")
                self.end_pos = ((start_pos[0], start_pos[1], start_pos[2])
                                + self.end_pos[3:])
                axes_d[0] = axes_d[1] = axes_d[2] = 0.
                self.move_d = move_d = max([abs(ad) for ad in axes_d[3:]])
                inv_move_d = 0.
                if move_d:
                    inv_move_d = 1. / move_d
                self.accel = 99999999.9
                velocity = speed
                self.is_kinematic_move = False
            else:
                inv_move_d = 1. / move_d
            self.axes_r = [d * inv_move_d for d in axes_d]
        self.min_move_t = move_d / velocity
        # Junction speeds are tracked in velocity squared.  The
        # delta_v2 is the maximum amount of this squared-velocity that
        # can change in this move.
        self.max_start_v2 = 0.
        self.max_cruise_v2 = velocity**2
        self.delta_v2 = 2.0 * move_d * self.accel
        self.next_junction_v2 = 999999999.9
        # Setup for minimum_cruise_ratio checks
        self.max_mcr_start_v2 = 0.
        self.mcr_delta_v2 = 2.0 * move_d * toolhead.mcr_pseudo_accel
    def limit_speed(self, speed, accel):
        speed2 = speed**2
        if speed2 < self.max_cruise_v2:
            self.max_cruise_v2 = speed2
            self.min_move_t = self.move_d / speed
        self.accel = min(self.accel, accel)
        self.delta_v2 = 2.0 * self.move_d * self.accel
        self.mcr_delta_v2 = min(self.mcr_delta_v2, self.delta_v2)
    def limit_next_junction_speed(self, speed):
        self.next_junction_v2 = min(self.next_junction_v2, speed**2)
    def move_error(self, msg="Move out of range"):
        ep = self.end_pos
        m = "%s: %.3f %.3f %.3f [%.3f]" % (msg, ep[0], ep[1], ep[2], ep[3])
        return self.toolhead.printer.command_error(m)
    def calc_junction(self, prev_move):
        if not self.is_kinematic_move or not prev_move.is_kinematic_move:
            return
        max_start_v2 = min(self.max_cruise_v2,
                           prev_move.max_cruise_v2, prev_move.next_junction_v2,
                           prev_move.max_start_v2 + prev_move.delta_v2)
        # Allow extra axes to calculate maximum junction
        e_index = 3
        for ea in self.toolhead.extra_axes:
            ea_v2 = ea.calc_junction(prev_move, self, e_index)
            if ea_v2 < max_start_v2:
                max_start_v2 = ea_v2
            e_index += 1
        # Find max velocity using "approximated centripetal velocity"
        axes_r = self.axes_r
        prev_axes_r = prev_move.axes_r
        junction_cos_theta = -(axes_r[0] * prev_axes_r[0]
                               + axes_r[1] * prev_axes_r[1]
                               + axes_r[2] * prev_axes_r[2])
        sin_theta_d2 = math.sqrt(max(0.5*(1.0-junction_cos_theta), 0.))
        cos_theta_d2 = math.sqrt(max(0.5*(1.0+junction_cos_theta), 0.))
        one_minus_sin_theta_d2 = 1. - sin_theta_d2
        if one_minus_sin_theta_d2 > 0. and cos_theta_d2 > 0.:
            R_jd = sin_theta_d2 / one_minus_sin_theta_d2
            move_jd_v2 = R_jd * self.junction_deviation * self.accel
            pmove_jd_v2 = R_jd * prev_move.junction_deviation * prev_move.accel
            # Approximated circle must contact moves no further than mid-move
            #   centripetal_v2 = .5 * self.move_d * self.accel * tan_theta_d2
            quarter_tan_theta_d2 = .25 * sin_theta_d2 / cos_theta_d2
            move_centripetal_v2 = self.delta_v2 * quarter_tan_theta_d2
            pmove_centripetal_v2 = prev_move.delta_v2 * quarter_tan_theta_d2
            max_start_v2 = min(max_start_v2, move_jd_v2, pmove_jd_v2,
                               move_centripetal_v2, pmove_centripetal_v2)
        # Apply limits
        self.max_start_v2 = max_start_v2
        self.max_mcr_start_v2 = min(
            max_start_v2, prev_move.max_mcr_start_v2 + prev_move.mcr_delta_v2)
    def set_junction(self, start_v2, cruise_v2, end_v2):
        # Determine accel, cruise, and decel portions of the move distance
        half_inv_accel = .5 / self.accel
        accel_d = (cruise_v2 - start_v2) * half_inv_accel
        decel_d = (cruise_v2 - end_v2) * half_inv_accel
        cruise_d = self.move_d - accel_d - decel_d
        # Determine move velocities
        self.start_v = start_v = math.sqrt(start_v2)
        self.cruise_v = cruise_v = math.sqrt(cruise_v2)
        self.end_v = end_v = math.sqrt(end_v2)
        # Determine time spent in each portion of move (time is the
        # distance divided by average velocity)
        self.accel_t = accel_d / ((start_v + cruise_v) * 0.5)
        self.cruise_t = cruise_d / cruise_v
        self.decel_t = decel_d / ((end_v + cruise_v) * 0.5)

LOOKAHEAD_FLUSH_TIME = 0.150

# Class to track a list of pending move requests and to facilitate
# "look-ahead" across moves to reduce acceleration between moves.
class LookAheadQueue:
    def __init__(self):
        self.queue = []
        self.junction_flush = LOOKAHEAD_FLUSH_TIME
    def reset(self):
        del self.queue[:]
        self.junction_flush = LOOKAHEAD_FLUSH_TIME
    def set_flush_time(self, flush_time):
        self.junction_flush = flush_time
    def is_empty(self):
        return not self.queue
    def get_last(self):
        if self.queue:
            return self.queue[-1]
        return None
    def flush(self, lazy=False):
        self.junction_flush = LOOKAHEAD_FLUSH_TIME
        update_flush_count = lazy
        queue = self.queue
        flush_count = len(queue)
        # Traverse queue from last to first move and determine maximum
        # junction speed assuming the robot comes to a complete stop
        # after the last move.
        junction_info = [None] * flush_count
        next_start_v2 = next_mcr_start_v2 = peak_cruise_v2 = 0.
        pending_cv2_assign = 0
        for i in range(flush_count-1, -1, -1):
            move = queue[i]
            reachable_start_v2 = next_start_v2 + move.delta_v2
            start_v2 = min(move.max_start_v2, reachable_start_v2)
            cruise_v2 = None
            pending_cv2_assign += 1
            reach_mcr_start_v2 = next_mcr_start_v2 + move.mcr_delta_v2
            mcr_start_v2 = min(move.max_mcr_start_v2, reach_mcr_start_v2)
            if mcr_start_v2 < reach_mcr_start_v2:
                # It's possible for this move to accelerate
                if (mcr_start_v2 + move.mcr_delta_v2 > next_mcr_start_v2
                    or pending_cv2_assign > 1):
                    # This move can both accel and decel, or this is a
                    # full accel move followed by a full decel move
                    if update_flush_count and peak_cruise_v2:
                        flush_count = i + pending_cv2_assign
                        update_flush_count = False
                    peak_cruise_v2 = (mcr_start_v2 + reach_mcr_start_v2) * .5
                cruise_v2 = min((start_v2 + reachable_start_v2) * .5
                                , move.max_cruise_v2, peak_cruise_v2)
                pending_cv2_assign = 0
            junction_info[i] = (move, start_v2, cruise_v2, next_start_v2)
            next_start_v2 = start_v2
            next_mcr_start_v2 = mcr_start_v2
        if update_flush_count or not flush_count:
            return []
        # Traverse queue in forward direction to propagate cruise_v2
        prev_cruise_v2 = 0.
        for i in range(flush_count):
            move, start_v2, cruise_v2, next_start_v2 = junction_info[i]
            if cruise_v2 is None:
                # This move can't accelerate - propagate cruise_v2 from previous
                cruise_v2 = min(prev_cruise_v2, start_v2)
            move.set_junction(min(start_v2, cruise_v2), cruise_v2
                              , min(next_start_v2, cruise_v2))
            prev_cruise_v2 = cruise_v2
        # Remove processed moves from the queue
        res = queue[:flush_count]
        del queue[:flush_count]
        return res
    def add_move(self, move):
        self.queue.append(move)
        if len(self.queue) == 1:
            return
        move.calc_junction(self.queue[-2])
        self.junction_flush -= move.min_move_t
        # Check if enough moves have been queued to reach the target flush time.
        return self.junction_flush <= 0.

# Valve Oil: 2.5 s of planned moves (upstream 1.0 s), so motion_queuing's
# step generation lead (BGFLUSH_SG_*) has moves to generate steps from.
BUFFER_TIME_HIGH = 2.5
# Valve Oil: moves read from a print file are planned further ahead, so lines
# that take longer to read than to print don't empty the queue. Steps are
# generated no further ahead than for other moves.
BUFFER_TIME_PRINT = 5.0
BUFFER_TIME_START = 0.250
PRIMING_CMD_TIME = 0.100

# Valve Oil: keeps the toolhead moving where a print file's moves take longer
# to read than to print. The longer queue (BUFFER_TIME_PRINT) covers a stretch
# of them. As it empties, a printing move is given at least the time Klipper
# takes to read one, so the toolhead slows down rather than stops. Only moves
# of a few hundredths of a millimeter are that short.
READ_SAMPLE_MOVES = 16
READ_TIME_MAX = 0.020   # s a move, so one long hold isn't taken for reading
PACE_QUEUE_HIGH = 4.0   # s planned, below which moves are slowed
PACE_QUEUE_LOW = 2.8    # s planned, at which they're slowed the most
PACE_MAX = 1.4          # times the read time, so the queue fills again
PACE_START = 1.1        # the same while the queue first fills
STOP_READ_TIME = 0.500  # s after a stop, in which a move read means it was late
class PrintFilePace:
    def __init__(self, toolhead, sdcard):
        self.toolhead = toolhead
        self.sdcard = sdcard
        self.read_time = self.min_move_time = 0.
        self.sample_moves = 0
        self.sample_start = None
        self.stop = None
        self.reset_totals()
    def reset_totals(self):
        self.moves = self.slowed = self.stops = 0
        self.still_time = self.slowed_time = 0.
        self.lowest_queue = None
    def limit_move(self, move):
        self.moves += 1
        if (move.min_move_t < self.min_move_time and move.is_kinematic_move
            and move.axes_d[3] > 0.):
            move.limit_speed(move.move_d / self.min_move_time, move.accel)
            self.slowed += 1
            self.slowed_time += self.min_move_time
    def note_move(self, move):
        # Returns whether to plan the lookahead's moves now: after as much
        # time reading them as they'd otherwise be held for
        toolhead = self.toolhead
        want_flush = False
        if not toolhead.special_queuing_state:
            late = self.read_time - move.min_move_t
            if late > 0.:
                lookahead = toolhead.lookahead
                lookahead.junction_flush -= late
                want_flush = lookahead.junction_flush <= 0.
        self.sample_moves += 1
        if self.sample_moves >= READ_SAMPLE_MOVES:
            self._sample()
        return want_flush
    def note_wait(self):
        # The reader waited, so the moves since the last sample don't time it
        self.sample_start = None
    def _sample(self):
        toolhead = self.toolhead
        eventtime = toolhead.reactor.monotonic()
        if self.sample_start is not None:
            read_time = min(READ_TIME_MAX, (eventtime - self.sample_start)
                            / self.sample_moves)
            self.read_time += .25 * (read_time - self.read_time)
        self.sample_start = eventtime
        self.sample_moves = 0
        if toolhead.special_queuing_state:
            self.min_move_time = self.read_time * PACE_START
            return
        queued = (toolhead._get_planned_time()
                  - toolhead._estimated_print_time(eventtime))
        if self.lowest_queue is None or queued < self.lowest_queue:
            self.lowest_queue = queued
        share = ((PACE_QUEUE_HIGH - queued)
                 / (PACE_QUEUE_HIGH - PACE_QUEUE_LOW))
        self.min_move_time = self.read_time * PACE_MAX * min(1., max(0., share))
    # A stop is reported when the file was still being read: the next move
    # comes at once. After a wait, a pause or the file's end it doesn't.
    def note_runout(self):
        self.note_wait()
        self.stop = [self.toolhead.reactor.monotonic(), False]
    def note_priming(self, eventtime):
        if self.stop is not None and not self.stop[1]:
            self.stop[1] = (self.sdcard.cmd_from_sd
                            and eventtime - self.stop[0] < STOP_READ_TIME)
            if not self.stop[1]:
                self.stop = None
    def note_restart(self, still_time):
        stop, self.stop = self.stop, None
        if stop is None or not stop[1]:
            return
        self.stops += 1
        self.still_time += still_time
        toolhead = self.toolhead
        report = {'still_time': still_time, 'since': stop[0],
                  'file_position': self.sdcard.file_position,
                  'z': toolhead.commanded_pos[2],
                  'read_time': self.read_time}
        # vo-actor: nothing; reports outside the lookahead, which mustn't pause
        toolhead.reactor.register_callback(
            lambda eventtime: toolhead.printer.send_event(
                "toolhead:print_stopped", report))

# Valve Oil: holds back the part of BUFFER_TIME_PRINT past BUFFER_TIME_HIGH.
# Its moves are planned but not queued for step generation, so a pause or a
# cancel drops them and takes no longer than with the short queue. A line's
# last move keeps the file position after it and the G-code state there. A
# pause slows down as soon as the queued moves end, and the file goes on with
# the rest of that line's moves and then from that position.
#
# Commands in the file run as they're read, ahead of the held moves. REDO_CMDS
# only set what the kept state has, or act at the time of a move, so they run
# again after such a pause. Any other command that leaves the moves and that
# state alone isn't run a second time. One that changes them can't be taken
# back: no pause drops the moves before it, and once a command is known to do
# that, the held moves run before it does.
REDO_CMDS = frozenset((
    'G90', 'G91', 'M82', 'M83', 'G92', 'M73', 'M106', 'M107', 'M204',
    'SET_VELOCITY_LIMIT', 'SET_PRESSURE_ADVANCE', 'EXCLUDE_OBJECT_START',
    'EXCLUDE_OBJECT_END'))
PAUSE_CMDS = ('PAUSE', 'CANCEL_PRINT', 'M25')
# s ahead that moves are queued: what step generation may ask for, and a margin
COMMIT_TIME = motion_queuing.BGFLUSH_SG_HIGH_TIME + 0.100
LINE_PART = ()          # Move.resume of a line's moves before its last
# The position the file goes on from, the moves before it, and their resume
NOTHING_LEFT = (0, (), None)
NO_EPOCH = -1           # of a line whose moves no pause takes back
# A live Z offset change goes into the held moves this fast, mm/s, and no
# steeper than this share of a move
SHIFT_Z_SPEED = 1.
SHIFT_Z_SLOPE = .1
SHIFT_Z_MAX = 1.        # mm; a larger one is a move of its own
STOP_INSIDE_TIME = 0.050    # s a move takes, from which a pause may split it
COMMIT_PART_TIME = 0.250    # s of a longer move that stay held, at least
class PrintFileHold:
    def __init__(self, toolhead, sdcard, gcode_move, exclude_object=None):
        self.toolhead = toolhead
        self.sdcard = sdcard
        self.gcode_move = gcode_move
        self.exclude_object = exclude_object
        self.moves = collections.deque()
        self.held_time = 0.
        # The last move queued for step generation
        self.last_move = None
        self.epoch = 0
        self.state = self._get_state()
        self.line_kind = self.line_move = self.line_key = None
        self.line_position = 0
        self.other_key = None
        self.is_full = False
        self.run_once = collections.deque(maxlen=1000)
        self.skip = set()
        self.left = NOTHING_LEFT
        self.barrier_cmds = set()
        self.cuts = 0
        # Box flow recovery clears this for a filament change, which a
        # power-loss resume starts over
        self.in_print = True
        self.line_start = None
        self.points = ()
    # Moves
    def add(self, moves):
        self.moves.extend(moves)
        self.held_time += sum([m.accel_t + m.cruise_t + m.decel_t
                               for m in moves])
    def take_all(self, moves):
        moves = list(self.moves) + moves
        self.moves.clear()
        self.held_time = 0.
        return moves
    def commit(self, until):
        # Queue held moves for step generation up to print time 'until'
        toolhead = self.toolhead
        time = toolhead.print_time
        special = toolhead.special_queuing_state
        if special:
            time = max(time, until - COMMIT_TIME + BUFFER_TIME_START)
        moves = []
        while self.moves and (time < until or (special and not moves)):
            move = self.moves.popleft()
            move_time = move.accel_t + move.cruise_t + move.decel_t
            part_time = max(STOP_INSIDE_TIME, until - time)
            if move_time > part_time + COMMIT_PART_TIME:
                # The rest of a long line can still be taken back
                move, rest = self._split_planned(move, part_time)
                self.moves.appendleft(rest)
                move_time = part_time
            time += move_time
            self.held_time -= move_time
            moves.append(move)
        if not self.moves:
            self.held_time = 0.
        if moves:
            toolhead._queue_moves(moves)
    def _get_last(self):
        # The last move read; a line's may be queued before the line has ended
        move = self.toolhead.lookahead.get_last()
        if move is None:
            move = self.moves[-1] if self.moves else self.last_move
        return move
    # G-code state
    def _get_state(self):
        gm, th = self.gcode_move, self.toolhead
        return (gm.absolute_coord, gm.allow_absolute_extrude,
                tuple(gm.base_position), tuple(gm.homing_position),
                gm.speed_factor, gm.extrude_factor, th.max_velocity,
                th.max_accel, th.square_corner_velocity, th.min_cruise_ratio)
    def _get_key(self):
        # What a command changes if it can't be left out of a second run
        gm, th = self.gcode_move, self.toolhead
        last = th.lookahead.get_last()
        return (self._get_state(), gm.speed, tuple(gm.last_position),
                last, last is not None and len(last.timing_callbacks),
                self.last_move, th.special_queuing_state)
    def _set_barrier(self):
        self.epoch += 1
        self.state = self._get_state()
    # Lines of the print file, from virtual_sdcard's reader
    def start_line(self, line, position):
        # Returns whether to run the line
        self.line_position = position
        if line.startswith(('G1 ', 'G0 ', 'G2 ', 'G3 ')):
            self.line_kind = 'move'
            self.line_move = self._get_last()
            self.line_start = None
            if self.in_print:
                self.line_start = (tuple(self.gcode_move.last_position),
                                   line[1] in '23')
            return True
        words = line.split(None, 1)
        if not words or words[0][0] == ';':
            self.line_kind = None
            return True
        cmd = words[0].upper()
        if cmd in REDO_CMDS:
            self.line_kind = 'redo'
            return True
        if position in self.skip:
            self.skip.discard(position)
            self.run_once.append(position)
            self.line_kind = None
            return False
        if cmd in self.barrier_cmds and not self._drain():
            self.line_kind = None
            return False
        self.line_kind = cmd
        self.line_key = self._get_key()
        return True
    def end_line(self, next_position):
        kind = self.line_kind
        if kind is None:
            return
        if kind == 'move':
            move = self._get_last()
            if move is None or move is self.line_move:
                return
            epoch = self.epoch
            if (self.toolhead.e_enable or self.sdcard.gcode_adap
                or (self.exclude_object is not None
                    and self.exclude_object.next_transform is not None)):
                # The extrusion held over, or a cancelled part's moves left
                # out, aren't in the kept state
                epoch = NO_EPOCH
            gm = self.gcode_move
            move.resume = (epoch, next_position, gm.speed,
                           tuple(gm.last_position), self.state,
                           self.line_start)
        elif kind == 'redo':
            self.state = self._get_state()
        elif self._get_key() == self.line_key:
            self.run_once.append(self.line_position)
        else:
            self.barrier_cmds.add(kind)
            self._set_barrier()
        self.line_key = self.line_move = None
    # A move of the file doesn't wait for the queue inside its line, which
    # would keep a pause waiting with it. The reader waits between lines.
    def note_full(self):
        if self.line_kind != 'move' or not self.sdcard.cmd_from_sd:
            return False
        self.is_full = True
        return True
    def wait_for_room(self):
        # Returns whether it waited, and a pause may have come meanwhile
        if not self.is_full:
            return False
        toolhead = self.toolhead
        eventtime = toolhead.reactor.monotonic()
        est_print_time = toolhead._estimated_print_time(eventtime)
        pause_time = (toolhead._get_planned_time() - est_print_time
                      - BUFFER_TIME_PRINT)
        if pause_time <= 0.:
            self.is_full = False
            return False
        self.commit(est_print_time + COMMIT_TIME)
        if toolhead.print_pace is not None:
            toolhead.print_pace.note_wait()
        toolhead.reactor.pause(eventtime + max(.005, min(1., pause_time)))
        return True
    def _drain(self):
        # Returns whether the file's reader may go on with its line
        toolhead = self.toolhead
        sdcard = self.sdcard
        eventtime = toolhead.reactor.monotonic()
        while self.moves:
            est_print_time = toolhead._estimated_print_time(eventtime)
            self.commit(est_print_time + COMMIT_TIME)
            if not self.moves:
                break
            eventtime = toolhead.reactor.pause(
                eventtime + max(.005, min(.1, self.held_time)))
            if sdcard.must_pause_work or sdcard.rewound:
                return False
        return True
    # Scripts from anywhere but the print file
    def start_script(self):
        if self.sdcard.cmd_from_sd or self.other_key is not None:
            return False
        self.other_key = self._get_key()
        return True
    def end_script(self):
        if self._get_key() != self.other_key:
            self._set_barrier()
        self.other_key = None
    # Pausing
    def _find_stop(self):
        # Slow down all the way from the speed the queued moves end at:
        # (moves to run until then, moves left of the last line, its last)
        moves = list(self.moves) + self.toolhead.lookahead.queue
        last = self.last_move
        speed2 = last.end_v**2 if last is not None else 0.
        if not moves:
            return None
        if not speed2 and self._can_resume(last):
            return [], [], last
        run = 0
        speeds = []
        part = rest = None
        if speed2:
            for move in moves:
                if speed2 <= move.delta_v2:
                    break
                end_v2 = speed2 - move.delta_v2
                speeds.append((speed2, speed2, end_v2))
                speed2 = end_v2
                run += 1
            else:
                return None
            # It stops in this one
            move = moves[run]
            stop_d = 1.01 * move.move_d * speed2 / move.delta_v2
            if (move.move_d / math.sqrt(move.max_cruise_v2) > STOP_INSIDE_TIME
                and stop_d < .9 * move.move_d):
                part, rest = self._split(move, max(stop_d, .001))
            else:
                run += 1
        for end in range(max(run - 1, 0) if part is None else run,
                         len(moves)):
            if self._can_resume(moves[end]):
                break
            if moves[end].resume is not LINE_PART:
                # Another command's, or from before one that can't be undone
                return None
        else:
            return None
        left = moves[run:end+1]
        run_moves = moves[:run]
        if part is not None:
            run_moves.append(part)
            left[0] = rest
        if len(run_moves) >= len(moves):
            # Nothing to take back
            return None
        if run_moves:
            # The last one may have room to speed up before it slows down
            delta_v2 = run_moves[-1].delta_v2
            speeds.append((speed2, min(run_moves[-1].max_cruise_v2,
                                       .5 * (speed2 + delta_v2)), 0.))
        for move, (start_v2, cruise_v2, end_v2) in zip(run_moves, speeds):
            move.set_junction(start_v2, max(start_v2, cruise_v2), end_v2)
        return run_moves, left, moves[end]
    def _split(self, move, distance):
        share = distance / move.move_d
        middle = [s + share * (e - s)
                  for s, e in zip(move.start_pos, move.end_pos)]
        speed = math.sqrt(move.max_cruise_v2)
        parts = []
        for start, end in ((move.start_pos, middle), (middle, move.end_pos)):
            part = Move(self.toolhead, start, end, speed)
            part.accel = move.accel
            part.max_cruise_v2 = move.max_cruise_v2
            part.delta_v2 = 2. * part.move_d * part.accel
            part.max_start_v2 = move.max_start_v2
            part.resume = LINE_PART
            parts.append(part)
        return parts
    def _split_planned(self, move, time):
        # A planned move as two with the same motion, the first for 'time'
        accel_t = min(time, move.accel_t)
        cruise_t = min(time - accel_t, move.cruise_t)
        decel_t = time - accel_t - cruise_t
        speed = move.cruise_v - move.accel * decel_t
        if accel_t < move.accel_t:
            speed = move.start_v + move.accel * accel_t
        dist = (.5 * (move.start_v + (speed if accel_t < move.accel_t
                                      else move.cruise_v)) * accel_t
                + move.cruise_v * cruise_t
                + .5 * (move.cruise_v + speed) * decel_t)
        part, rest = self._split(move, min(dist, move.move_d))
        part.accel_t, part.cruise_t, part.decel_t = accel_t, cruise_t, decel_t
        rest.accel_t = move.accel_t - accel_t
        rest.cruise_t = move.cruise_t - cruise_t
        rest.decel_t = move.decel_t - decel_t
        part.start_v, part.end_v = move.start_v, speed
        rest.start_v, rest.end_v = speed, move.end_v
        part.cruise_v = speed if accel_t < move.accel_t else move.cruise_v
        rest.cruise_v = speed if decel_t else move.cruise_v
        for each in (part, rest):
            # As the move has them: the axes' shares don't change, and the
            # extruder's own limits are in them
            each.axes_r = list(move.axes_r)
            each.is_kinematic_move = move.is_kinematic_move
        part.resume = LINE_PART if move.resume is not None else None
        rest.resume = move.resume
        rest.timing_callbacks = move.timing_callbacks
        return part, rest
    def _can_resume(self, move):
        return (move is not None and move.resume is not None
                and move.resume is not LINE_PART
                and move.resume[0] == self.epoch)
    def cut(self):
        # Stop the print as soon as the moves already queued allow. Returns
        # whether moves were dropped.
        toolhead = self.toolhead
        if (self.sdcard.cmd_from_sd or toolhead.special_queuing_state
            or self.sdcard.current_file is None
            or (self.other_key is not None
                and self._get_key() != self.other_key)):
            return False
        try:
            stop = self._find_stop()
        except Exception:
            # The pause then runs the moves that were read, as without this
            logging.exception("Finding where a pause stops")
            return False
        if stop is None:
            return False
        moves, left, last = stop
        dropped = (len(self.moves) + len(toolhead.lookahead.queue)
                   - len(moves))
        self.moves.clear()
        self.held_time = 0.
        toolhead.lookahead.reset()
        if moves:
            toolhead._queue_moves(moves)
        toolhead._flush_lookahead()
        if self.last_move is not None:
            toolhead.commanded_pos[:] = self.last_move.end_pos
        epoch, position, speed, last_position, state, line_start = last.resume
        gm = self.gcode_move
        (gm.absolute_coord, gm.allow_absolute_extrude, base, homing,
         gm.speed_factor, gm.extrude_factor, max_velocity, max_accel,
         square_corner_velocity, min_cruise_ratio) = state
        gm.base_position[:] = base
        gm.homing_position[:] = homing
        gm.speed = speed
        # The transforms take the toolhead's new position from this
        gm.reset_last_position()
        if not left:
            gm.last_position = list(last_position)
        toolhead.set_max_velocities(max_velocity, max_accel,
                                    square_corner_velocity, min_cruise_ratio)
        # The commands read since the move the file goes on after
        self.skip = set([p for p in self.run_once if p >= position]
                        + [p for p in self.skip if p >= position])
        self.run_once.clear()
        self.left = (position, [
            (move.axes_d, math.sqrt(move.max_cruise_v2)) for move in left],
                     last.resume)
        self._set_barrier()
        if self.other_key is not None:
            self.other_key = self._get_key()
        self.sdcard.rewind(position)
        self.cuts += 1
        logging.info("Print file goes on from byte %d: %d planned moves"
                     " dropped for the pause, %d left of the line before",
                     position, dropped, len(left))
        return True
    def shift_z(self, delta):
        # Put an operator's Z offset change into the moves that aren't queued
        # yet, rather than after all that was read. Returns how much of it
        # they took.
        toolhead = self.toolhead
        gm = self.gcode_move
        exclude_object = self.exclude_object
        moves = list(self.moves) + toolhead.lookahead.queue
        if (self.sdcard.cmd_from_sd or toolhead.special_queuing_state
            or not self.moves
            or abs(delta) > SHIFT_Z_MAX or self.other_key is None
            or self.other_key[3] is not toolhead.lookahead.get_last()
            or (exclude_object is not None
                and exclude_object.next_transform is not None
                and exclude_object.in_excluded_region)):
            return 0.
        kin_status = toolhead.kin.get_status(toolhead.reactor.monotonic())
        heights = [move.end_pos[2] + delta for move in moves]
        if (min(heights) < kin_status['axis_minimum'][2]
            or max(heights) > kin_status['axis_maximum'][2]):
            return 0.
        # The first long move takes it at its start, not over its length
        for i, move in enumerate(self.moves):
            move_time = move.accel_t + move.cruise_t + move.decel_t
            part_time = abs(delta) / SHIFT_Z_SPEED
            if move_time < part_time and move.move_d < 1.:
                continue
            if move_time > part_time + COMMIT_PART_TIME:
                part, rest = self._split_planned(move, part_time)
                if (part.is_kinematic_move
                    and part.move_d * SHIFT_Z_SLOPE >= abs(delta)):
                    self.moves[i] = rest
                    self.moves.insert(i, part)
                    moves[i:i+1] = [part, rest]
            break
        state = self._get_state()
        states = {}
        done = 0.
        planned = len(self.moves)
        for i, move in enumerate(moves):
            start_pos, end_pos = move.start_pos, move.end_pos
            move.start_pos = start_pos[:2] + (start_pos[2] + done,
                                              ) + start_pos[3:]
            axes_d = move.axes_d
            xy_d = math.sqrt(axes_d[0]**2 + axes_d[1]**2)
            left = delta - done
            if left and xy_d > .5 * move.move_d and move.is_kinematic_move:
                # The move keeps its speed and time
                move_time = move.min_move_t
                if i < planned:
                    move_time = move.accel_t + move.cruise_t + move.decel_t
                most = min(SHIFT_Z_SPEED * move_time,
                           SHIFT_Z_SLOPE * move.move_d)
                step = math.copysign(min(most, abs(left)), delta)
                left -= step
                done = delta - left
                axes_d[2] += step
                move.axes_r[2] += step / move.move_d
            move.end_pos = end_pos[:2] + (end_pos[2] + done,) + end_pos[3:]
            if move.resume:
                epoch, position, speed, last, before, start = move.resume
                after = states.get(before)
                if after is None:
                    base, homing = (each[:2] + (each[2] + delta,) + each[3:]
                                    for each in before[2:4])
                    after = before[:2] + (base, homing) + before[4:]
                    states[before] = after
                if left:
                    # A pause here would leave the rest of it out
                    epoch = NO_EPOCH
                if start is not None:
                    start = (start[0][:2] + (start[0][2] + delta,)
                             + start[0][3:], start[1])
                move.resume = (epoch, position, speed,
                               last[:2] + (last[2] + delta,) + last[3:],
                               after, start)
        if self.last_move is not None and self.last_move.resume:
            self.last_move.resume = (NO_EPOCH,) + self.last_move.resume[1:]
        toolhead.commanded_pos[2] += done
        gm.reset_last_position()
        if done == delta:
            # The held moves have the new offset, so a pause can still take
            # them back
            self.state = state
            self.other_key = self._get_key()
        return done
    def finish_line(self):
        # The moves a pause left of the line before the file's position
        position, left, resume = self.left
        self.left = NOTHING_LEFT
        points, self.points = self.points, ()
        if position != self.sdcard.file_position or not (left or points):
            return
        toolhead = self.toolhead
        gm = self.gcode_move
        self.line_kind = 'move'
        self.line_move = self._get_last()
        if points:
            self.line_start = (tuple(gm.last_position), len(points) > 1)
            for point in points:
                gm.last_position[:3] = [
                    p + b for p, b in zip(point, gm.base_position[:3])]
                gm.last_position[3] += point[3]
                gm.move_with_transform(gm.last_position, gm.speed)
            self.end_line(position)
            return
        self.line_start = resume[5]
        for axes_d, speed in left:
            toolhead.move([p + d for p, d in zip(toolhead.commanded_pos,
                                                 axes_d)], speed)
        self.gcode_move.reset_last_position()
        self.end_line(position)
    def set_points_left(self, position, points):
        # After a power loss: what the record has left of the line before the
        # file's position, each point as G-code's X, Y and Z and the filament
        # on the way there (PrintFilePlace)
        self.left = (position, (), None)
        self.points = points
    def forget(self):
        # Another file, or none
        self.points = ()
        self.run_once.clear()
        self.skip.clear()
        self.left = NOTHING_LEFT
        self.in_print = True
        self._set_barrier()
        if self.toolhead.print_place is not None:
            self.toolhead.print_place.forget()

# Valve Oil: where in the print file the nozzle is, for the power-loss record
# (vo-services' print_state.rs). Klipper reads the file up to
# BUFFER_TIME_PRINT ahead of it, and the reader's position, G-code's position,
# and the commanded height are all ahead by as much, so a print resumed from
# those would leave out what was read and not printed. This goes by the moves'
# times instead. It stays at the last extrusion through travel and its Z hop,
# commands that move the toolhead themselves, filament changes and pauses.
# Inside a line it has the rest of that line as well.
PLACE_QUEUE = 5000      # moves kept while nothing reads the status
PLACE_LINE_MOVES = 400  # moves looked through for a line's end
PLACE_HOP = 1.          # mm the toolhead may be off the print's height while
                        # it prints, and still be reported at it
class PrintFilePlace:
    def __init__(self, toolhead, hold, motion_report=None):
        self.toolhead = toolhead
        self.hold = hold
        self.motion_report = motion_report
        self.forget()
    def forget(self):
        self.queued = collections.deque()   # (print time it starts at, move)
        self.move = None                    # the last that started
        self.start_time = self.line_d = 0.
        self.line_pos = None                # where its line started
        self.printed = None                 # Move.resume of a whole line
        self.print_z = None                 # the toolhead's Z there
        self.status = {'file_position': 0, 'line_left': []}
    def note_queued(self):
        if len(self.queued) > PLACE_QUEUE:
            toolhead = self.toolhead
            self._advance(toolhead._estimated_print_time(
                toolhead.reactor.monotonic()))
    def _advance(self, print_time):
        queued = self.queued
        while queued and queued[0][0] <= print_time:
            last = self.move
            self.start_time, self.move = queued.popleft()
            if last is not None and last.resume is LINE_PART:
                self.line_d += last.move_d
                continue
            self._note_printed(last)
            self.line_d = 0.
            self.line_pos = self.move.start_pos
    def _note_printed(self, move):
        if (move is not None and move.axes_d[3] > 0. and move.resume
            and move.resume[5] is not None):
            self.printed = move.resume
            self.print_z = move.end_pos[2]
    def _rest_of_line(self):
        # The moves of the line after this one, and the line's resume
        move = self.move
        if move.resume is not LINE_PART:
            return [], move.resume
        rest = []
        hold = self.hold
        for each in itertools.islice(
                itertools.chain((m for _, m in self.queued), hold.moves,
                                self.toolhead.lookahead.queue),
                PLACE_LINE_MOVES):
            if each.resume is None:
                continue
            rest.append((each.move_d, each.axes_d))
            if each.resume is not LINE_PART:
                return rest, each.resume
        if hold.left[1] and not rest:
            # A pause stopped inside the line
            return [(math.sqrt(sum([d*d for d in axes_d[:3]])), axes_d)
                    for axes_d, speed in hold.left[1]], hold.left[2]
        return [], None
    def _find_place(self, print_time):
        # (resume, G-code position now, what is left of the line)
        move = self.move
        if move is not None and move.axes_d[3] > 0.:
            move_time = move.accel_t + move.cruise_t + move.decel_t
            time = print_time - self.start_time
            if time < move_time or move.resume is LINE_PART:
                place = self._find_place_in_line(time)
                if place is not None:
                    return place
            else:
                self._note_printed(move)
        if self.printed is None:
            return None
        return self.printed, list(self.printed[3]), []
    def _find_place_in_line(self, time):
        rest, resume = self._rest_of_line()
        if resume is None or resume[5] is None:
            return None
        move = self.move
        accel_t = min(time, move.accel_t)
        cruise_t = min(time - accel_t, move.cruise_t)
        decel_t = min(time - accel_t - cruise_t, move.decel_t)
        dist = min(move.move_d,
                   (move.start_v + .5 * move.accel * accel_t) * accel_t
                   + move.cruise_v * cruise_t
                   + (move.cruise_v - .5 * move.accel * decel_t) * decel_t)
        pos = [p + r * dist for p, r in zip(move.start_pos, move.axes_r)]
        left_d = move.move_d - dist
        rest.insert(0, (left_d, [r * left_d for r in move.axes_r]))
        ends = [(self.line_d + dist, pos)]
        for move_d, axes_d in rest:
            ends.append((ends[-1][0] + move_d,
                         [p + d for p, d in zip(ends[-1][1], axes_d)]))
        line_d, line_end = ends[-1]
        # From the toolhead's position to G-code's, which the bed mesh and
        # the skew correction set apart: along the line, by what does at its
        # two ends. Its height is G-code's own.
        (before, curved), after = resume[5], resume[3]
        self.print_z = pos[2]
        points = []
        for done_d, pos in ends:
            share = min(1., done_d / line_d) if line_d else 1.
            point = [p - (1. - share) * (s - b) - share * (e - a)
                     for p, s, b, e, a in zip(pos, self.line_pos, before,
                                              line_end, after)]
            point[2] = before[2] + share * (after[2] - before[2])
            point[3] = after[3] - (line_end[3] - pos[3])
            points.append(point)
        now = points.pop(0)
        if line_d - ends[0][0] < .001:
            return resume, list(after), []
        if not curved:
            points = points[-1:]
        base = resume[4][2]
        return resume, now, [
            [round(p - b, 5) for p, b in zip(point[:3], base)]
            + [round(point[3] - last[3], 6)]
            for last, point in zip([now] + points, points)]
    def _get_toolhead_position(self, print_time):
        pos = None
        if self.motion_report is not None:
            dtrapq = self.motion_report.dtrapqs.get('toolhead')
            if dtrapq is not None:
                pos, velocity = dtrapq.get_trapq_position(print_time)
        pos = [round(p, 5) for p in (pos or self.toolhead.commanded_pos)[:3]]
        if (self.print_z is not None
            and self.hold.sdcard.work_timer is not None
            and abs(pos[2] - self.print_z) < PLACE_HOP):
            # A Z hop is over sooner than the record is written again. A power
            # loss would then leave the toolhead below where the record has
            # it, and the resume would go that much too low.
            pos[2] = round(self.print_z, 5)
        return pos
    def get_status(self, eventtime):
        print_time = self.toolhead._estimated_print_time(eventtime)
        self._advance(print_time)
        status = self.status
        place = self._find_place(print_time)
        if place is not None:
            (epoch, file_position, speed, last, state, start), pos, left = place
            (absolute, absolute_extrude, base, homing, speed_factor,
             extrude_factor) = state[:6]
            gcode_pos = [p - b for p, b in zip(pos, base)]
            gcode_pos[3] /= extrude_factor
            status = {
                'file_position': file_position, 'line_left': left,
                'gcode_position': [round(p, 5) for p in gcode_pos],
                'base_position': list(base), 'homing_position': list(homing),
                'speed': speed, 'speed_factor': speed_factor,
                'extrude_factor': extrude_factor,
                'absolute_coordinates': absolute,
                'absolute_extrude': absolute_extrude}
        self.status = dict(status, toolhead_position=
                           self._get_toolhead_position(print_time))
        return self.status

# QIDI: Box feed and unload results
def _query_unload_box_empty(printer):
    box485 = printer.lookup_object('box485', None)
    if box485 is None or not hasattr(box485, 'query_current_box_channel_filament_once'):
        logging.warning("box485 object unavailable during unload status query")
        return False
    try:
        channel_status = box485.query_current_box_channel_filament_once()
    except Exception as e:
        logging.warning("Unload status query failed: %s", e)
        return False
    is_empty = not any(channel_status)
    logging.info(
        "Unload final channel status=%s is_empty=%s",
        channel_status, is_empty
    )
    return is_empty


QDE_004_042_ERROR_CODE = 19
QDE_004_055_ERROR_CODE = 20
QDE_004_056_ERROR_CODE = 21
QDE_004_043_ERROR_CODE = 22
QDE_004_057_ERROR_CODE = 23


class ActivityMoveResult:
    def __init__(self, success, error_code=0):
        self.success = bool(success)
        self.error_code = int(error_code or 0)

    def __bool__(self):
        return self.success

    def __iter__(self):
        yield self.success
        yield self.error_code

    def __len__(self):
        return 2

    def __getitem__(self, index):
        return (self.success, self.error_code)[index]

    def __repr__(self):
        return f"({self.success}, {self.error_code})"

    __str__ = __repr__

    def __eq__(self, other):
        if isinstance(other, bool):
            return self.success == other
        if isinstance(other, (tuple, list)):
            return (self.success, self.error_code) == tuple(other)
        return NotImplemented


def _activity_move_result(success, error_code=0):
    return ActivityMoveResult(success, error_code)

# Main code to track events (and their timing) on the printer toolhead
class ToolHead:
    # Valve Oil: no planned motion (begin_planned_motion), also for a
    # toolhead made without __init__
    planned_stop_cb = None
    planned_primed_time = 0.
    # Valve Oil: PrintFilePace once connected, and when the priming timer is
    # due
    print_pace = None
    print_hold = None
    print_place = None
    priming_wake_time = 0.
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.mcu = self.printer.lookup_object('mcu')
        # QIDI: estimated print time is the latest of every MCU's
        self.all_mcus = [
            m for n, m in self.printer.lookup_objects(module='mcu')]
        self.lookahead = LookAheadQueue()
        self.lookahead.set_flush_time(BUFFER_TIME_HIGH)
        self.commanded_pos = [0., 0., 0., 0.]
        # Velocity and acceleration control
        self.max_velocity = config.getfloat('max_velocity', above=0.)
        self.max_accel = config.getfloat('max_accel', above=0.)
        # QIDI: SET_VELOCITY_LIMIT ACCEL and M204 can't exceed max_accel
        self.max_accel_cap = self.max_accel
        self.min_cruise_ratio = config.getfloat('minimum_cruise_ratio',
                                                0.5, below=1., minval=0.)
        self.square_corner_velocity = config.getfloat(
            'square_corner_velocity', 5., minval=0.)
        self.junction_deviation = self.mcr_pseudo_accel = 0.
        self._calc_junction_deviation()
        # Input stall detection
        self.check_stall_time = 0.
        self.print_stall = 0
        # Input pause tracking
        self.can_pause = True
        if self.mcu.is_fileoutput():
            self.can_pause = False
        self.need_check_pause = -1.
        # Print time tracking
        self.print_time = 0.
        self.special_queuing_state = "NeedPrime"
        self.priming_timer = None
        # QIDI: Box feed and unload activity
        self.feed_completion = None
        self.unload_completion = None
        # Setup for generating moves
        self.motion_queuing = self.printer.load_object(config, 'motion_queuing')
        self.motion_queuing.register_flush_callback(self._handle_step_flush,
                                                    can_add_trapq=True)
        self.trapq = self.motion_queuing.allocate_trapq()
        self.trapq_append = self.motion_queuing.lookup_trapq_append()
        # Create kinematics class
        gcode = self.printer.lookup_object('gcode')
        self.Coord = gcode.Coord
        extruder = kinematics.extruder.DummyExtruder(self.printer)
        self.extra_axes = [extruder]
        self.extra_axes_status = {}
        self._build_extra_axes_status()
        kin_name = config.get('kinematics')
        try:
            mod = importlib.import_module('kinematics.' + kin_name)
            self.kin = mod.load_kinematics(self, config)
        except config.error as e:
            raise
        except self.printer.lookup_object('pins').error as e:
            raise
        except:
            msg = "Error loading kinematics '%s'" % (kin_name,)
            logging.exception(msg)
            raise config.error(msg)
        # Register handlers
        self.printer.register_event_handler("klippy:shutdown",
                                            self._handle_shutdown)
        self.printer.register_event_handler("klippy:connect",
                                            self._handle_connect)
        # QIDI: small extrusions accumulated until they reach e_d
        self.e_accumulator = 0.0
        self.e_enable = False
        self.e_d = 0.01
        gcode.register_command('SET_EXTRUDER_ENABLE',
                               self.cmd_SET_EXTRUDER_ENABLE)
        gcode.register_command('SET_EXTRUDER_E_ACCUMULATOR',
                               self.cmd_SET_EXTRUDER_E_ACCUMULATOR)
    def cmd_SET_EXTRUDER_E_ACCUMULATOR(self, gcmd):
        self.e_d = gcmd.get_float("D", self.e_d)
        gcmd.respond_info(f"Extruder distance set to: {self.e_d}")
    def cmd_SET_EXTRUDER_ENABLE(self, gcmd):
        enable = gcmd.get_int('ENABLE', 0)
        self.e_enable = bool(enable)
        gcmd.respond_info(f"Extruder enable set to: {self.e_enable}")
    def _handle_connect(self):
        sdcard = self.printer.lookup_object('virtual_sdcard', None)
        if self.can_pause and hasattr(sdcard, 'cmd_from_sd'):
            self.print_pace = PrintFilePace(self, sdcard)
        if self.can_pause and hasattr(sdcard, 'rewind'):
            gcode = self.printer.lookup_object('gcode')
            self.print_hold = PrintFileHold(
                self, sdcard, self.printer.lookup_object('gcode_move'),
                self.printer.lookup_object('exclude_object', None))
            gcode.set_print_hold(self.print_hold, PAUSE_CMDS)
            sdcard.print_hold = self.print_hold
            self.print_place = PrintFilePlace(
                self, self.print_hold,
                self.printer.lookup_object('motion_report', None))
            self.printer.add_object('vo_print_place', self.print_place)
            self.printer.register_event_handler("virtual_sdcard:reset_file",
                                                self.print_hold.forget)
    def _estimated_print_time(self, curtime):
        return max(m.estimated_print_time(curtime) for m in self.all_mcus)
    # Print time tracking
    def _advance_move_time(self, next_print_time):
        self.print_time = max(self.print_time, next_print_time)
    def _calc_print_time(self):
        curtime = self.reactor.monotonic()
        est_print_time = self._estimated_print_time(curtime)
        kin_time = self.motion_queuing.calc_step_gen_restart(est_print_time)
        min_print_time = max(est_print_time + BUFFER_TIME_START, kin_time)
        if min_print_time > self.print_time:
            self.print_time = min_print_time
            self.printer.send_event("toolhead:sync_print_time",
                                    curtime, est_print_time, self.print_time)
    def _get_planned_time(self):
        # The end of the planned moves, held ones included
        hold = self.print_hold
        if hold is None:
            return self.print_time
        return self.print_time + hold.held_time
    def _process_lookahead(self, lazy=False):
        moves = self.lookahead.flush(lazy=lazy)
        hold = self.print_hold
        if hold is not None:
            if lazy:
                if moves:
                    hold.add(moves)
                    est_print_time = self._estimated_print_time(
                        self.reactor.monotonic())
                    hold.commit(est_print_time + COMMIT_TIME)
                return
            moves = hold.take_all(moves)
        if moves:
            self._queue_moves(moves)
    def _queue_moves(self, moves):
        # Resync print_time if necessary
        if self.special_queuing_state:
            end_time = self.print_time
            # Transition from "NeedPrime"/"Priming" state to main state
            self.special_queuing_state = ""
            self.need_check_pause = -1.
            self._calc_print_time()
            if self.print_pace is not None:
                self.print_pace.note_restart(self.print_time - end_time)
        # Queue moves into trapezoid motion queue (trapq)
        next_move_time = self.print_time
        timing_callbacks = []
        trapq_append = self.trapq_append
        trapq = self.trapq
        extra_axes = self.extra_axes
        place = self.print_place
        with self.reactor.assert_no_pause():
            for move in moves:
                if place is not None and move.resume is not None:
                    place.queued.append((next_move_time, move))
                accel_t = move.accel_t
                cruise_t = move.cruise_t
                decel_t = move.decel_t
                if move.is_kinematic_move:
                    start_pos = move.start_pos
                    axes_r = move.axes_r
                    trapq_append(
                        trapq, next_move_time, accel_t, cruise_t, decel_t,
                        start_pos[0], start_pos[1], start_pos[2],
                        axes_r[0], axes_r[1], axes_r[2],
                        move.start_v, move.cruise_v, move.accel)
                axes_d = move.axes_d
                e_index = 3
                for ea in extra_axes:
                    if axes_d[e_index]:
                        ea.process_move(next_move_time, move, e_index)
                    e_index += 1
                next_move_time = (next_move_time + accel_t
                                  + cruise_t + decel_t)
                if move.timing_callbacks:
                    for cb in move.timing_callbacks:
                        timing_callbacks.append((cb, next_move_time))
        # QIDI: run the moves' timing callbacks after queuing them, outside
        # the pause guard, as pre-0.14 Klipper did.
        for cb, move_end_time in timing_callbacks:
            cb(move_end_time)
        if self.print_hold is not None:
            self.print_hold.last_move = moves[-1]
        if place is not None:
            place.note_queued()
        # Generate steps for moves
        self._advance_move_time(next_move_time)
        self.motion_queuing.note_mcu_movequeue_activity(next_move_time)
    def _flush_lookahead(self, is_runout=False):
        # Transit from "NeedPrime"/"Priming"/main state to "NeedPrime"
        prev_print_time = self.print_time
        # Valve Oil: planned motion is stopped before the toolhead leaves the
        # main state, so its trapq never ends at speed. That covers a
        # runout, a dwell or wait, and a flush of the step generation.
        if self.planned_stop_cb is not None:
            self._stop_planned_motion()
        self._process_lookahead()
        self.special_queuing_state = "NeedPrime"
        self.need_check_pause = -1.
        self.lookahead.set_flush_time(BUFFER_TIME_HIGH)
        self.check_stall_time = 0.
        if is_runout and prev_print_time != self.print_time:
            self.check_stall_time = self.print_time
        if self.print_pace is not None:
            if is_runout:
                self.print_pace.note_runout()
            else:
                self.print_pace.note_wait()
    def _get_commit_time(self, step_gen_time):
        est_print_time = self._estimated_print_time(self.reactor.monotonic())
        return max(est_print_time + COMMIT_TIME, step_gen_time + .050
                   + self.motion_queuing.get_kin_flush_delay())
    def _handle_step_flush(self, flush_time, step_gen_time):
        if self.special_queuing_state:
            return
        # In "main" state - flush lookahead if buffer runs low
        kin_flush_delay = self.motion_queuing.get_kin_flush_delay()
        if self.print_hold is not None:
            self.print_hold.commit(self._get_commit_time(step_gen_time))
        if step_gen_time >= self.print_time - kin_flush_delay - 0.001:
            # Valve Oil: first plan the lookahead's moves whose speeds are
            # settled, and run out only if that isn't enough. Moves are
            # otherwise planned once 0.15 s of them, timed at their commanded
            # speed, are queued. Short lines the acceleration keeps slow can
            # take the Max 4 as long to read as the 0.3 s between
            # BUFFER_TIME_HIGH and the step lead, and a runout stops the
            # toolhead in the middle of them (issue #686).
            self._process_lookahead(lazy=True)
            if self.print_hold is not None:
                self.print_hold.commit(self._get_commit_time(step_gen_time))
            if step_gen_time >= self.print_time - kin_flush_delay - 0.001:
                # Valve Oil: during planned motion the lookahead is empty,
                # and this appends the planner's stop before the steps that
                # follow are generated (_flush_lookahead)
                self._flush_lookahead(is_runout=True)
    def flush_step_generation(self):
        self._flush_lookahead()
        self.motion_queuing.flush_all_steps()
    def get_last_move_time(self):
        if self.special_queuing_state:
            self._flush_lookahead()
            self._calc_print_time()
        else:
            self._process_lookahead()
        return self.print_time
    def _priming_handler(self, eventtime):
        if eventtime > self.priming_wake_time + .5 * PRIMING_CMD_TIME:
            # Valve Oil: the main loop was held, and the reader with it. Let
            # it go on before taking its silence for the end of the moves.
            self.priming_wake_time = eventtime + PRIMING_CMD_TIME
            return self.priming_wake_time
        self.reactor.unregister_timer(self.priming_timer)
        self.priming_timer = None
        try:
            if self.special_queuing_state == "Priming":
                self._flush_lookahead(is_runout=True)
        except:
            logging.exception("Exception in priming_handler")
            self.printer.invoke_shutdown("Exception in priming_handler")
        return self.reactor.NEVER
    def _check_priming_state(self, eventtime):
        if self.lookahead.is_empty():
            # In "NeedPrime" state and can remain there
            return None
        est_print_time = self._estimated_print_time(eventtime)
        if self.check_stall_time:
            # Was in "NeedPrime" state and got there from idle input
            if est_print_time < self.check_stall_time:
                self.print_stall += 1
            self.check_stall_time = 0.
        # Transition from "NeedPrime"/"Priming" state to "Priming" state
        self.special_queuing_state = "Priming"
        self.need_check_pause = -1.
        if self.priming_timer is None:
            self.priming_timer = self.reactor.register_timer(
                self._priming_handler)
        will_pause_time = self.print_time - est_print_time - BUFFER_TIME_HIGH
        wtime = eventtime + max(0., will_pause_time) + PRIMING_CMD_TIME
        self.priming_wake_time = wtime
        self.reactor.update_timer(self.priming_timer, wtime)
        if self.print_pace is not None:
            self.print_pace.note_priming(eventtime)
        return est_print_time
    def _check_pause(self):
        eventtime = self.reactor.monotonic()
        est_print_time = None
        if self.special_queuing_state:
            # In "NeedPrime"/"Priming" state - update priming expiration timer
            est_print_time = self._check_priming_state(eventtime)
        pace = self.print_pace
        buffer_time_high = BUFFER_TIME_HIGH
        if pace is not None and pace.sdcard.cmd_from_sd:
            buffer_time_high = BUFFER_TIME_PRINT
        # Check if there are lots of queued moves and pause if so
        did_pause = False
        while 1:
            # Valve Oil: the priming check's estimate is for the same
            # eventtime, so the first pass uses it rather than asking every
            # MCU again.
            if est_print_time is None:
                est_print_time = self._estimated_print_time(eventtime)
            if self.print_hold is not None:
                self.print_hold.commit(est_print_time + COMMIT_TIME)
            pause_time = (self._get_planned_time() - est_print_time
                          - buffer_time_high)
            if pause_time <= 0.:
                break
            if self.print_hold is not None and self.print_hold.note_full():
                # Valve Oil: the file's reader waits after this line
                break
            if not self.can_pause:
                self.need_check_pause = self.reactor.NEVER
                return
            pause_time = max(.005, min(1., pause_time))
            eventtime = self.reactor.pause(eventtime + pause_time)
            est_print_time = None
            did_pause = True
        if not self.special_queuing_state:
            # In main state - defer pause checking
            self.need_check_pause = self._get_planned_time()
            if did_pause and pace is not None:
                pace.note_wait()
            if not did_pause:
                # May be falling behind - yield to avoid starving other tasks
                self.reactor.pause(self.reactor.NOW)
    # Movement commands
    def get_position(self):
        return list(self.commanded_pos)
    def set_position(self, newpos, homing_axes=""):
        if not isinstance(homing_axes, str):
            # Pre-0.14 callers (QIDI's compiled modules) pass axis indexes
            homing_axes = "".join("xyz"[a] for a in homing_axes)
        self.flush_step_generation()
        ffi_main, ffi_lib = chelper.get_ffi()
        ffi_lib.trapq_set_position(self.trapq, self.print_time,
                                   newpos[0], newpos[1], newpos[2])
        self.commanded_pos[:3] = newpos[:3]
        self.kin.set_position(newpos, homing_axes)
        self.printer.send_event("toolhead:set_position")
    def limit_next_junction_speed(self, speed):
        last_move = self.lookahead.get_last()
        if last_move is not None:
            last_move.limit_next_junction_speed(speed)
    def move(self, newpos, speed):
        if not self.e_enable:
            self._do_actual_move(newpos, speed)
            return
        de = newpos[3] - self.commanded_pos[3]
        # Large or no extrusion: move now and drop what was accumulated
        if de == 0 or abs(de) >= 1.0:
            self.e_accumulator = 0.0
            self._do_actual_move(newpos, speed)
            return
        # Tiny extrusion: accumulate only
        if abs(de) < self.e_d:
            self.e_accumulator += de
            if abs(self.e_accumulator) < self.e_d:
                return
        # Normal move: add what was accumulated
        target_pos = list(newpos)
        target_pos[3] += self.e_accumulator
        self.e_accumulator = 0.0
        self._do_actual_move(target_pos, speed)
    def _do_actual_move(self, newpos, speed):
        # Valve Oil: a move made during planned motion starts where that
        # motion stops, rather than at a position the planner has passed
        if self.planned_stop_cb is not None:
            self._flush_lookahead()
        move = Move(self, self.commanded_pos, newpos, speed)
        if not move.move_d:
            return
        if move.is_kinematic_move:
            self.kin.check_move(move)
        axes_d = move.axes_d
        e_index = 3
        for ea in self.extra_axes:
            if axes_d[e_index]:
                ea.check_move(move, e_index)
            e_index += 1
        pace = self.print_pace
        if pace is not None and not pace.sdcard.cmd_from_sd:
            pace = None
        if pace is not None:
            pace.limit_move(move)
            hold = self.print_hold
            if hold is not None and hold.line_kind == 'move':
                move.resume = LINE_PART
        self.commanded_pos[:] = move.end_pos
        want_flush = self.lookahead.add_move(move)
        if pace is not None and pace.note_move(move):
            want_flush = True
        if want_flush:
            self._process_lookahead(lazy=True)
        if self._get_planned_time() > self.need_check_pause:
            self._check_pause()
    def manual_move(self, coord, speed):
        curpos = list(self.commanded_pos)
        for i in range(len(coord)):
            if coord[i] is not None:
                curpos[i] = coord[i]
        self.move(curpos, speed)
        self.printer.send_event("toolhead:manual_move")
    def dwell(self, delay):
        self._flush_lookahead()
        next_print_time = self.get_last_move_time() + max(0., delay)
        self._advance_move_time(next_print_time)
        self._check_pause()
    def wait_moves(self):
        self._flush_lookahead()
        eventtime = self.reactor.monotonic()
        while 1:
            # Valve Oil: wake as the queued moves end. Checking every 100 ms,
            # as upstream does, ended a wait up to 100 ms after them.
            remaining = self.print_time - self._estimated_print_time(eventtime)
            if self.special_queuing_state and remaining < 0.:
                break
            if not self.can_pause:
                break
            wait = .100
            if remaining >= 0.:
                wait = min(wait, remaining + .001)
            eventtime = self.reactor.pause(eventtime + wait)
    # Valve Oil: motion planned outside the lookahead, whose planner appends
    # it to the trapq itself (the resonance test, planned by vo_klippy.so,
    # where Python's lookahead held Klippy's one core). Unlike the
    # lookahead's moves, its trapq can end at speed. Before step generation,
    # or anything that leaves the main state, reaches that end, the toolhead
    # calls stop_cb(), which appends a stop and returns its (end_time,
    # end_pos), or None when the motion already ends at rest. Returns the
    # print time the motion starts at.
    def begin_planned_motion(self, stop_cb):
        self._flush_lookahead()
        # Leave "NeedPrime" as _process_lookahead does for the first moves
        self.special_queuing_state = ""
        self.need_check_pause = -1.
        self._calc_print_time()
        self.planned_stop_cb = stop_cb
        # The lookahead queues BUFFER_TIME_HIGH of moves before its first
        # pause, and so does planned motion. A pause with less queued lets
        # step generation reach the end of the queue and stop the motion.
        self.planned_primed_time = self.print_time + BUFFER_TIME_HIGH
        return self.print_time
    # The planner appended motion up to end_time, ending at end_pos. Pauses
    # as a move does while the queue is full. Returns whether the caller
    # may pause, which it mustn't until the queue is primed.
    def note_planned_motion(self, end_time, end_pos):
        self._note_planned_end(end_time, end_pos)
        if self.print_time < self.planned_primed_time:
            return False
        if self.print_time > self.need_check_pause:
            self._check_pause()
        return self.planned_stop_cb is not None
    # False once the toolhead has stopped the planned motion, or it ended
    def planned_motion_active(self):
        return self.planned_stop_cb is not None
    # Back to "NeedPrime", stopping the motion first if it doesn't end at
    # rest. After a stop the toolhead made, the state is already that.
    def end_planned_motion(self):
        if self.planned_stop_cb is not None:
            self._flush_lookahead()
    def _note_planned_end(self, end_time, end_pos):
        self._advance_move_time(end_time)
        self.commanded_pos[:3] = end_pos[:3]
        self.motion_queuing.note_mcu_movequeue_activity(end_time)
    def _stop_planned_motion(self):
        stop_cb = self.planned_stop_cb
        self.planned_stop_cb = None
        try:
            stop = stop_cb()
        except:
            # Steps past the queued end would stop the toolhead at once
            logging.exception("Exception stopping planned motion")
            self.printer.invoke_async_shutdown(
                "Exception stopping planned motion")
            raise
        if stop is not None:
            end_time, end_pos = stop
            self._note_planned_end(end_time, end_pos)
    def _build_extra_axes_status(self):
        enames = [ea.get_name() for ea in self.extra_axes]
        self.extra_axes_status = {n: e_index + 3
                                  for e_index, n in enumerate(enames) if n}
    def set_extruder(self, extruder, extrude_pos):
        # XXX - should use add_extra_axis
        self.extra_axes[0] = extruder
        self.commanded_pos[3] = extrude_pos
        self._build_extra_axes_status()
    def get_extruder(self):
        return self.extra_axes[0]
    def add_extra_axis(self, ea, axis_pos):
        self._flush_lookahead()
        self.extra_axes.append(ea)
        self.commanded_pos.append(axis_pos)
        self._build_extra_axes_status()
        self.printer.send_event("toolhead:update_extra_axes")
    def remove_extra_axis(self, ea):
        self._flush_lookahead()
        if ea not in self.extra_axes:
            return
        ea_index = self.extra_axes.index(ea) + 3
        self.commanded_pos.pop(ea_index)
        self.extra_axes.pop(ea_index - 3)
        self._build_extra_axes_status()
        self.printer.send_event("toolhead:update_extra_axes")
    def get_extra_axes(self):
        return [None, None, None] + self.extra_axes
    # Homing "drip move" handling
    def _drip_load_trapq(self, submit_move):
        # Queue move into trapezoid motion queue (trapq)
        if submit_move.move_d:
            self.commanded_pos[:] = submit_move.end_pos
            self.lookahead.add_move(submit_move)
        moves = self.lookahead.flush()
        self._calc_print_time()
        start_time = end_time = self.print_time
        for move in moves:
            self.trapq_append(
                self.trapq, end_time,
                move.accel_t, move.cruise_t, move.decel_t,
                move.start_pos[0], move.start_pos[1], move.start_pos[2],
                move.axes_r[0], move.axes_r[1], move.axes_r[2],
                move.start_v, move.cruise_v, move.accel)
            end_time = end_time + move.accel_t + move.cruise_t + move.decel_t
        self.lookahead.reset()
        return start_time, end_time
    def drip_move(self, newpos, speed, drip_completion):
        # Create and verify move is valid
        newpos = newpos[:3] + self.commanded_pos[3:]
        move = Move(self, self.commanded_pos, newpos, speed)
        if move.move_d:
            self.kin.check_move(move)
        # Make sure stepper movement doesn't start before nominal start time
        kin_flush_delay = self.motion_queuing.get_kin_flush_delay()
        self.dwell(kin_flush_delay)
        # Transmit move in "drip" mode
        self._process_lookahead()
        start_time, end_time = self._drip_load_trapq(move)
        self.motion_queuing.drip_update_time(start_time, end_time,
                                             drip_completion)
        # Move finished; cleanup any remnants on trapq
        self.motion_queuing.wipe_trapq(self.trapq)
    # QIDI: Box feed and unload, run by the Box's own MCU
    def _wait_remote_activity(self, completion, timeout, activity_owner):
        """Wait for a BOX operation without extending the toolhead timeline."""
        box2base = self.printer.lookup_object('box2base')
        deadline = self.reactor.monotonic() + max(0., float(timeout))
        while True:
            if completion.test():
                return "complete", 0
            if not box2base.is_activity_box_online(activity_owner):
                logging.info("remote activity aborted because target BOX went offline")
                return "offline", 0
            error_status = int(getattr(activity_owner, 'error_status', 0) or 0)
            if error_status:
                logging.info("remote activity reported BOX error %s", error_status)
                return "error", error_status
            curtime = self.reactor.monotonic()
            if curtime >= deadline:
                logging.info("remote activity timed out after %.3f seconds",
                             max(0., float(timeout)))
                return "timeout", 0
            # Wake periodically so BOX offline/error status is observed promptly.
            completion.wait(min(deadline, curtime + 0.5))
    def _stop_remote_activity(self, stop_activity, activity_name):
        try:
            stop_activity()
        except Exception:
            logging.exception("failed to stop BOX %s activity", activity_name)
    def _begin_remote_activity(self, activity_state, completion):
        # Finish any preceding local motion before starting the remote motor.
        self.wait_moves()
        self.special_queuing_state = activity_state
        self.need_check_pause = self.reactor.NEVER
        mq = self.motion_queuing
        self.reactor.update_timer(mq.flush_timer, self.reactor.NEVER)
        mq.do_kick_flush_timer = False
        if activity_state == "Feed":
            self.feed_completion = completion
        else:
            self.unload_completion = completion
    def _finish_remote_activity(self, activity_state, activity_owner=None):
        timer_name = {
            "Feed": "_filament_in_timer",
            "Unload": "_filament_out_timer",
        }.get(activity_state)
        if (activity_owner is not None and timer_name is not None and
                hasattr(activity_owner, timer_name) and
                hasattr(activity_owner, "reactor")):
            activity_owner.reactor.update_timer(
                getattr(activity_owner, timer_name), activity_owner.reactor.NEVER)
        if self.special_queuing_state != activity_state:
            return
        if activity_state == "Feed":
            self.feed_completion = None
        else:
            self.unload_completion = None
        # Return to the normal pre-move state without changing print_time.
        self.special_queuing_state = "NeedPrime"
        self.need_check_pause = -1.
        mq = self.motion_queuing
        self.reactor.update_timer(mq.flush_timer, self.reactor.NOW)
        mq.do_kick_flush_timer = True
        self.flush_step_generation()
    def _wait_target_box_flow_state_idle(self, timeout=5.0):
        mq = self.motion_queuing
        end_time = self.reactor.monotonic() + timeout
        self._flush_lookahead()
        next_print_time = self.print_time + timeout
        while self.print_time < next_print_time:
            target_device = self.printer.lookup_object('box2base').target_device
            if target_device is None:
                return
            if getattr(target_device, 'flow_state', 0) == 0:
                return
            curtime = self.reactor.monotonic()
            if curtime >= end_time:
                logging.info("wait flow_state idle timeout, current flow_state=%s",
                             getattr(target_device, 'flow_state', None))
                return
            est_time = self._estimated_print_time(curtime)
            wait_time = (self.print_time - est_time - motion_queuing.DRIP_TIME
                         - mq.get_kin_flush_delay())
            if wait_time > 0. and self.can_pause:
                self.reactor.pause(curtime + min(wait_time, end_time - curtime))
                continue
            npt = min(self.print_time + motion_queuing.DRIP_SEGMENT_TIME,
                      next_print_time)
            self._advance_move_time(npt)
            mq.note_mcu_movequeue_activity(npt)
    def feed_move(self, start_feed_activity, stop_feed_activity, timeout,
                  feed_completion):
        self._begin_remote_activity("Feed", feed_completion)
        box2base = self.printer.lookup_object('box2base')
        start_feed_owner = getattr(start_feed_activity, "__self__", None)
        if (start_feed_owner is not None and
                hasattr(start_feed_owner, "_filament_in_timer") and
                hasattr(start_feed_owner, "reactor")):
            start_feed_owner.reactor.update_timer(
                start_feed_owner._filament_in_timer, start_feed_owner.reactor.NEVER)
        try:
            if not box2base.is_activity_box_online(start_feed_owner):
                return _activity_move_result(False)
            if not start_feed_activity():
                self._stop_remote_activity(stop_feed_activity, "feed")
                return _activity_move_result(False, QDE_004_042_ERROR_CODE)
            if (start_feed_owner is not None and
                    hasattr(start_feed_owner, "_filament_in_timer") and
                    hasattr(start_feed_owner, "reactor")):
                start_feed_owner.reactor.update_timer(
                    start_feed_owner._filament_in_timer, start_feed_owner.reactor.NOW)
            wait_status, error_code = self._wait_remote_activity(
                feed_completion, timeout, start_feed_owner)
            if wait_status == "offline":
                self._stop_remote_activity(stop_feed_activity, "feed")
                return _activity_move_result(False)
            if wait_status == "error":
                self._stop_remote_activity(stop_feed_activity, "feed")
                return _activity_move_result(False, error_code)
            if wait_status == "timeout":
                self._stop_remote_activity(stop_feed_activity, "feed")
                if start_feed_owner is not None and hasattr(
                        start_feed_owner, "slot_red_double_blink"):
                    start_feed_owner.slot_red_double_blink()
                return _activity_move_result(False, QDE_004_056_ERROR_CODE)
            if not box2base.is_activity_box_online(start_feed_owner):
                self._stop_remote_activity(stop_feed_activity, "feed")
                return _activity_move_result(False)
            target_device = start_feed_owner
            error_code = int(getattr(target_device, 'error_status', 0) or 0)
            if error_code:
                return _activity_move_result(False, error_code)
            if int(getattr(target_device, 'flow_state', 0) or 0) != 0:
                self._stop_remote_activity(stop_feed_activity, "feed")
                return _activity_move_result(False, QDE_004_056_ERROR_CODE)
            if self.printer.lookup_object(
                    'filament_switch_sensor filament_switch_sensor'
                    ).runout_helper.filament_present:
                return _activity_move_result(True)
            if start_feed_owner is not None and hasattr(
                    start_feed_owner, "slot_red_double_blink"):
                start_feed_owner.slot_red_double_blink()
            return _activity_move_result(False, QDE_004_055_ERROR_CODE)
        finally:
            self._finish_remote_activity("Feed", start_feed_owner)
    def unload_move(self, start_unload_activity, stop_unload_activity,
                    timeout, unload_completion):
        self._begin_remote_activity("Unload", unload_completion)
        box2base = self.printer.lookup_object('box2base')
        start_unload_owner = getattr(start_unload_activity, "__self__", None)
        if (start_unload_owner is not None and
                hasattr(start_unload_owner, "_filament_out_timer") and
                hasattr(start_unload_owner, "reactor")):
            start_unload_owner.reactor.update_timer(
                start_unload_owner._filament_out_timer, start_unload_owner.reactor.NEVER)
        try:
            if not box2base.is_activity_box_online(start_unload_owner):
                return _activity_move_result(False)
            self.printer.lookup_object('gcode').respond_info(
                "start_unload_activity")
            if not start_unload_activity():
                self._stop_remote_activity(stop_unload_activity, "unload")
                return _activity_move_result(False, QDE_004_043_ERROR_CODE)
            if (start_unload_owner is not None and
                    hasattr(start_unload_owner, "_filament_out_timer") and
                    hasattr(start_unload_owner, "reactor")):
                start_unload_owner.reactor.update_timer(
                    start_unload_owner._filament_out_timer, start_unload_owner.reactor.NOW)
            wait_status, error_code = self._wait_remote_activity(
                unload_completion, timeout, start_unload_owner)
            if wait_status == "offline":
                self._stop_remote_activity(stop_unload_activity, "unload")
                return _activity_move_result(False)
            if wait_status == "error":
                self._stop_remote_activity(stop_unload_activity, "unload")
                return _activity_move_result(False, error_code)
            if wait_status == "timeout":
                self._stop_remote_activity(stop_unload_activity, "unload")
                if start_unload_owner is not None and hasattr(
                        start_unload_owner, "slot_red_double_blink"):
                    start_unload_owner.slot_red_double_blink()
                if _query_unload_box_empty(self.printer):
                    return _activity_move_result(True)
                return _activity_move_result(False, QDE_004_057_ERROR_CODE)
            if not box2base.is_activity_box_online(start_unload_owner):
                self._stop_remote_activity(stop_unload_activity, "unload")
                return _activity_move_result(False)
            error_code = int(getattr(start_unload_owner, 'error_status', 0) or 0)
            if error_code:
                return _activity_move_result(False, error_code)
            return _activity_move_result(True)
        finally:
            self._finish_remote_activity("Unload", start_unload_owner)
    # Misc commands
    def stats(self, eventtime):
        est_print_time = self._estimated_print_time(eventtime)
        buffer_time = self.print_time - est_print_time
        is_active = buffer_time > -60. or not self.special_queuing_state
        return is_active, "print_time=%.3f buffer_time=%.3f print_stall=%d" % (
            self.print_time, max(buffer_time, 0.), self.print_stall)
    def check_busy(self, eventtime):
        est_print_time = self._estimated_print_time(eventtime)
        return self.print_time, est_print_time, self.lookahead.is_empty()
    def get_status(self, eventtime):
        print_time = self.print_time
        estimated_print_time = self._estimated_print_time(eventtime)
        extruder = self.extra_axes[0]
        res = dict(self.kin.get_status(eventtime))
        res.update({ 'print_time': print_time,
                     'stalls': self.print_stall,
                     'estimated_print_time': estimated_print_time,
                     'extruder': extruder.get_name(),
                     'position': self.Coord(self.commanded_pos),
                     'max_velocity': self.max_velocity,
                     'max_accel': self.max_accel,
                     'minimum_cruise_ratio': self.min_cruise_ratio,
                     'square_corner_velocity': self.square_corner_velocity,
                     'extra_axes': self.extra_axes_status})
        return res
    def _handle_shutdown(self):
        self.can_pause = False
        self.lookahead.reset()
    def get_kinematics(self):
        return self.kin
    def get_trapq(self):
        return self.trapq
    def register_lookahead_callback(self, callback):
        last_move = self.lookahead.get_last()
        if (last_move is None and self.print_hold is not None
            and self.print_hold.moves):
            last_move = self.print_hold.moves[-1]
        if last_move is None:
            callback(self.get_last_move_time())
            return
        last_move.timing_callbacks.append(callback)
    def get_max_velocity(self):
        return self.max_velocity, self.max_accel
    # Compatibility with pre-0.14 callers (QIDI's compiled modules and
    # Valve Oil's Box motion modules), forwarded to motion_queuing.
    # box_stepper.so passes only the planned end of its move. Keep that out
    # of the step generation target: a Box homing move that triggers early
    # would otherwise hold every later flush until its planned end. Its
    # steps are generated by the flush timer, and by MCU_stepper before
    # the stepper's position, trapq or enable line changes.
    def note_mcu_movequeue_activity(self, mq_time, set_step_gen_time=False):
        self.motion_queuing.note_mcu_movequeue_activity(
            mq_time, is_step_gen=set_step_gen_time)
    @property
    def kin_flush_delay(self):
        return self.motion_queuing.get_kin_flush_delay()
    @property
    def last_flush_time(self):
        return self.motion_queuing.last_flush_time
    @property
    def min_restart_time(self):
        return self.motion_queuing.last_step_gen_time
    def _calc_junction_deviation(self):
        scv2 = self.square_corner_velocity**2
        self.junction_deviation = scv2 * (math.sqrt(2.) - 1.) / self.max_accel
        self.mcr_pseudo_accel = self.max_accel * (1. - self.min_cruise_ratio)
    def set_max_velocities(self, max_velocity, max_accel,
                           square_corner_velocity, min_cruise_ratio):
        if max_velocity is not None:
            self.max_velocity = max_velocity
        if max_accel is not None:
            self.max_accel = min(max_accel, self.max_accel_cap)
        if square_corner_velocity is not None:
            self.square_corner_velocity = square_corner_velocity
        if min_cruise_ratio is not None:
            self.min_cruise_ratio = min_cruise_ratio
        self._calc_junction_deviation()
        return (self.max_velocity, self.max_accel,
                self.square_corner_velocity, self.min_cruise_ratio)

# Support common G-Code commands relative to the toolhead
class ToolHeadCommandHelper:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.toolhead = self.printer.lookup_object("toolhead")
        # Valve Oil: the limits SET_VELOCITY_LIMIT last put in the log
        # rollover text
        self.last_limits = None
        # Register commands
        gcode = self.printer.lookup_object('gcode')
        gcode.register_command('G4', self.cmd_G4)
        gcode.register_command('M400', self.cmd_M400)
        gcode.register_command('SET_VELOCITY_LIMIT',
                               self.cmd_SET_VELOCITY_LIMIT,
                               desc=self.cmd_SET_VELOCITY_LIMIT_help)
        gcode.register_command('M204', self.cmd_M204)
    def cmd_G4(self, gcmd):
        # Dwell
        delay = gcmd.get_float('P', 0., minval=0.) / 1000.
        self.toolhead.dwell(delay)
    def cmd_M400(self, gcmd):
        # Wait for current moves to finish
        self.toolhead.wait_moves()
    cmd_SET_VELOCITY_LIMIT_help = "Set printer velocity limits"
    def cmd_SET_VELOCITY_LIMIT(self, gcmd):
        max_velocity = gcmd.get_float('VELOCITY', None, above=0.)
        max_accel = gcmd.get_float('ACCEL', None, above=0.)
        square_corner_velocity = gcmd.get_float(
            'SQUARE_CORNER_VELOCITY', None, minval=0.)
        min_cruise_ratio = gcmd.get_float(
            'MINIMUM_CRUISE_RATIO', None, minval=0., below=1.)
        limits = self.toolhead.set_max_velocities(
            max_velocity, max_accel, square_corner_velocity, min_cruise_ratio)
        query = (max_velocity is None and max_accel is None
                 and square_corner_velocity is None
                 and min_cruise_ratio is None)
        if limits == self.last_limits and not query:
            # Valve Oil: slicers send the same limits again for each
            # feature, and the log rollover text already says them.
            return
        self.last_limits = limits
        mv, ma, scv, mcr = limits
        msg = ("max_velocity: %.6f\n"
               "max_accel: %.6f\n"
               "minimum_cruise_ratio: %.6f\n"
               "square_corner_velocity: %.6f" % (mv, ma, mcr, scv))
        self.printer.set_rollover_info("toolhead", "toolhead: %s" % (msg,),
                                       False)
        if query:
            gcmd.respond_info(msg, log=False)
    def cmd_M204(self, gcmd):
        # Use S for accel
        accel = gcmd.get_float('S', None, above=0.)
        if accel is None:
            # Use minimum of P and T for accel
            p = gcmd.get_float('P', None, above=0.)
            t = gcmd.get_float('T', None, above=0.)
            if p is None or t is None:
                gcmd.respond_info('Invalid M204 command "%s"'
                                  % (gcmd.get_commandline(),))
                return
            accel = min(p, t)
        self.toolhead.set_max_velocities(None, accel, None, None)

def add_printer_objects(config):
    printer = config.get_printer()
    printer.add_object('toolhead', ToolHead(config))
    ToolHeadCommandHelper(config)
    # Load default extruder objects
    kinematics.extruder.add_printer_objects(config)
    # Load some default modules
    modules = ["gcode_move", "homing", "idle_timeout", "statistics",
               "manual_probe", "tuning_tower", "garbage_collection"]
    for module_name in modules:
        printer.load_object(config, module_name)
