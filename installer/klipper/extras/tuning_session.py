# The measuring session vo_phase_correction and vo_chopper_tuning share.
# Installed as vo_tuning_session.py.
#
# Klipper measures and the analysis decides. vo-services PROGRAM, a separate
# low-priority process waited for with reactor pauses, answers each capture
# with the next run, and Klipper checks the run against the calibration area
# before anything moves, makes it, and records it batch by batch to a capture
# file (vo_accel_capture). However a session ends, the limits and input
# shaping it found go back, and so does what the tool itself changed
# (_put_back).
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import contextlib
import json
import logging
import math
import os
import shutil
import subprocess
import time

from . import vo_accel_capture as accel_capture

ANALYZER = "/usr/local/lib/valve-oil/vo-services"
# Outside the config folder, which Moonraker serves.
SESSION_FOLDER = "~/.cache/valve-oil/"
VERSION = 1
TRAVEL_SPEED = 150.
Z_SPEED = 10.
# A standstill recording that measures the accelerometer's sample rate.
RATE_SECONDS = 1.
RATE_MIN_SAMPLES = 50


class SessionError(Exception):
    pass


def finite(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) \
        and math.isfinite(x)


def read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def write_atomic(path, data):
    tmp = os.path.join(os.path.dirname(path),
                       "." + os.path.basename(path) + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


class RateCounter:
    """Counts an accelerometer's samples in place of a capture file."""
    n, first, last = 0, None, None

    def samples(self, name, values):
        count = len(values) // 4
        if count:
            if self.first is None:
                self.first = values[0]
            self.last = values[4 * (count - 1)]
            self.n += count


class TuningSession:
    # The config section, results folder, log and endpoint name, vo-services'
    # command, and what the operator reads.
    NAME = PROGRAM = TOOL = None
    NOT_RUNNING = STOPPED = None

    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.reactor = printer.get_reactor()
        self.gcode = printer.lookup_object('gcode')
        self.analyzer = config.get('analyzer', ANALYZER)
        self.timeout = config.getfloat('timeout', 300., above=0.)
        self.session_root = os.path.expanduser(
            config.get('session_folder', SESSION_FOLDER + self.PROGRAM))
        config_file = printer.get_start_args().get('config_file', '')
        self.config_dir = os.path.dirname(os.path.abspath(config_file))
        self.results_dir = os.path.join(self.config_dir, self.NAME)
        self.popen = subprocess.Popen
        self.toolhead = None
        self.motors = []
        self.chip_name = self.chip = None
        self.session = None
        self.stop_requested = False
        self.run_state = {"phase": None, "stage": None, "motor": None,
                          "progress": None, "message": ""}
        self.last_report = None
        self.last_error = None
        printer.lookup_object('webhooks').register_endpoint(
            self.NAME + "/stop", self._handle_stop)

    # ------------------------------------------------ what each tool does
    def _update_status(self):
        """Publish a changed run_state, where the status is kept."""

    def _begin(self):
        """Before a session's first file or move."""

    def _put_back(self, session):
        """Put back what the session changed on the motors, once the moves
        ended."""
        raise NotImplementedError

    def _ended(self):
        """After everything is back and the session is over."""

    def _run(self, gcmd, action):
        """Make one run. Returns the capture's path."""
        raise NotImplementedError

    def _done(self, gcmd, action):
        """Take the analysis's results."""
        raise NotImplementedError

    # -------------------------------------------------------------- shared
    def _respond(self, text):
        try:
            self.gcode.respond_info(text)
        except Exception:
            logging.exception("%s: respond failed", self.NAME)

    def _find_chip(self):
        tester = self.printer.lookup_object('resonance_tester', None)
        for axis, name in getattr(tester, 'accel_chip_names', ()) or ():
            if name and axis in ('xy', 'x'):
                chip = self.printer.lookup_object(name, None)
                if chip is not None and hasattr(chip,
                                                'start_internal_client'):
                    return name, chip
        return None, None

    def _printing(self):
        stats = self.printer.lookup_object('print_stats', None)
        # print_stats' state, not its status, which also works out the
        # filament used.
        if stats is not None and stats.state in ('printing', 'paused'):
            return True
        pause = self.printer.lookup_object('pause_resume', None)
        return bool(getattr(pause, 'is_paused', False))

    def _motors_param(self, gcmd):
        name = gcmd.get('STEPPER', None)
        if name is None or not name.strip():
            return list(self.motors)
        for motor in self.motors:
            if motor.name == name.strip().lower():
                return [motor]
        raise gcmd.error("STEPPER must be one of %s."
                         % ", ".join(m.name for m in self.motors))

    def cmd_STOP(self, gcmd):
        if self.session is None:
            gcmd.respond_info(self.NOT_RUNNING)
            return
        self.stop_requested = True
        gcmd.respond_info("%s stops after the current run." % (self.TOOL,))

    def _handle_stop(self, web_request):
        running = self.session is not None
        if running:
            self.stop_requested = True
        web_request.send({"stopping": running})

    # --------------------------------------------------------- the session
    @contextlib.contextmanager
    def _record(self, gcmd, capture, name):
        stream = accel_capture.Stream(self.printer, self.chip, capture)
        stream.start()
        try:
            stream.begin(name)
            yield
            stream.end()
            stream.finish(gcmd)
        except BaseException:
            stream.stop()
            raise

    def _accel_rate(self, gcmd):
        """The accelerometer's sample rate, recorded at standstill."""
        counter = RateCounter()
        with self._record(gcmd, counter, "rate"):
            self.toolhead.dwell(RATE_SECONDS)
        if counter.n < RATE_MIN_SAMPLES or counter.last <= counter.first:
            raise gcmd.error("The accelerometer '%s' delivered too few"
                             " samples." % (self.chip_name,))
        return (counter.n - 1) / (counter.last - counter.first)

    def _setup(self, gcmd, mode, status, center, area, margin, motors, **own):
        """The session's setup.json, which says to the analysis what it
        measures on."""
        configfile = self.printer.lookup_object('configfile')
        raw = getattr(configfile, 'status_raw_config', None) or {}
        return dict({
            "format": self.NAME.replace("_", "-") + "-setup",
            "version": VERSION, "mode": mode,
            "session": time.strftime("%Y%m%d-%H%M%S"),
            "results_dir": self.results_dir, "motors": motors,
            "max_velocity": status['max_velocity'],
            "max_accel": status['max_accel'],
            "accel_chip": self.chip_name,
            "accel_rate": self._accel_rate(gcmd), "center": center,
            "axis_minimum": list(status['axis_minimum'][:2]),
            "axis_maximum": list(status['axis_maximum'][:2]),
            "area": None if area is None else {
                "min": area[:2], "max": area[2:]},
            "margin": margin,
            "meta": {"software": self.printer.get_start_args().get(
                         'software_version'),
                     "kinematics": str(raw.get('printer', {}).get(
                         'kinematics', ''))},
        }, **own)

    def _run_session(self, gcmd, setup, motors, place, **own):
        box, center, z = place
        folder = os.path.join(self.session_root, setup["session"])
        self.stop_requested = False
        self.last_error = None
        self.session = dict({
            "mode": setup["mode"], "folder": folder, "box": box,
            "center": center, "z": z, "run": 0,
            "motors": {m.name: m for m in motors},
            "max_velocity": setup["max_velocity"],
            "max_accel": setup["max_accel"], "placed": False,
            "limits": None}, **own)
        self._show(phase="analyzing", message="Starting")
        try:
            self._begin()
            os.makedirs(self.results_dir, exist_ok=True)
            shutil.rmtree(folder, ignore_errors=True)
            os.makedirs(folder)
            write_atomic(os.path.join(folder, "setup.json"),
                         json.dumps(setup).encode())
            action = self._invoke(gcmd, ["start", folder])
            while True:
                self._take_progress(gcmd, action)
                if action["action"] == "fail":
                    raise gcmd.error("%s failed. %s" % (
                        self.TOOL, action.get("message")
                        or "The analysis gave no reason."))
                if action["action"] == "done":
                    self._done(gcmd, action)
                    return
                if self.stop_requested:
                    break
                capture = self._run(gcmd, action)
                if self.stop_requested:
                    break
                action = self._invoke(gcmd, ["next", folder, capture])
            gcmd.respond_info(self.STOPPED)
        except Exception as e:
            self.last_error = str(e)
            if isinstance(e, OSError):
                raise gcmd.error("%s couldn't write its files (%s)."
                                 % (self.TOOL, e))
            raise
        finally:
            self._end_session()

    def _end_session(self):
        session = self.session
        try:
            self.toolhead.wait_moves()
        except Exception:
            logging.exception("%s: waiting for the moves", self.NAME)
        self.session = None
        try:
            self._put_back(session)
        except Exception as e:
            logging.exception("%s: putting back the motors", self.NAME)
            self.last_error = self.last_error or str(e)
        if session["limits"] is not None:
            session["limits"].restore()
        shutil.rmtree(session["folder"], ignore_errors=True)
        self.stop_requested = False
        self.run_state.update(phase=None, stage=None, motor=None,
                              progress=None, message="")
        self._ended()
        self._update_status()

    def _show(self, **state):
        self.run_state.update(state)
        self._update_status()

    def _take_progress(self, gcmd, action):
        if action.get("action") not in ("run", "done", "fail"):
            raise gcmd.error("The analysis answered with no action.")
        messages = [str(m) for m in action.get("messages") or ()]
        if messages:
            gcmd.respond_info("\n".join(messages))
        progress = action.get("progress")
        if isinstance(progress, dict) and all(
                isinstance(progress.get(k), int) for k in ("done", "total")):
            eta = progress.get("eta_s")
            self.run_state["progress"] = {
                "done": progress["done"], "total": progress["total"],
                "eta_s": eta if finite(eta) else None}
        if isinstance(action.get("stage"), str):
            self.run_state["stage"] = action["stage"]
        if action["action"] == "run" and isinstance(action.get("motor"), str):
            self.run_state["motor"] = action["motor"]
        self._update_status()

    def _report_path(self, action):
        """The done action's report, or None, published as the last one."""
        report = action.get("report")
        if report:
            self.last_report = os.path.relpath(
                report, self.config_dir).replace(os.sep, "/")
        return report

    def _invoke(self, gcmd, args):
        """Run vo-services PROGRAM ARGS and return its action."""
        self._show(phase="analyzing", message="Analyzing")
        printed = accel_capture.run_program(
            self.printer, [self.analyzer, self.PROGRAM] + args,
            os.path.join(self.session["folder"], "analysis"), self.timeout,
            self.popen)
        try:
            action = json.loads(printed.strip().splitlines()[-1])
        except (IndexError, ValueError):
            action = None
        if not isinstance(action, dict):
            raise gcmd.error("The analysis answered with no action.")
        return action

    # ------------------------------------------------- checking a run
    @staticmethod
    def _inside(box, point):
        lo, hi = box
        return all(lo[i] - 1e-9 <= point[i] <= hi[i] + 1e-9 for i in (0, 1))

    def _bad(self, gcmd, name):
        return gcmd.error("The analysis asked for a run with a bad %s."
                          % (name,))

    def _number(self, gcmd, action, name, high=None):
        value = action.get(name)
        if not finite(value) or value <= 0. or (
                high is not None and value > high):
            raise self._bad(gcmd, name)
        return float(value)

    def _next_run(self, gcmd, action):
        run = action.get("run")
        if not isinstance(run, int) or isinstance(run, bool) \
                or run <= self.session["run"]:
            raise gcmd.error("The analysis asked for a run out of order.")

    def _ends(self, gcmd, action):
        """A run's start and end, inside the calibration area."""
        ends = []
        lo, hi = self.session["box"]
        for name in ("start", "end"):
            value = action.get(name)
            if not (isinstance(value, list) and len(value) == 2
                    and all(finite(v) for v in value)):
                raise self._bad(gcmd, name)
            if not self._inside((lo, hi), value):
                raise gcmd.error(
                    "The analysis asked for a move to X%.2f Y%.2f, outside"
                    " the calibration area X%.1f-%.1f Y%.1f-%.1f." % (
                        value[0], value[1], lo[0], hi[0], lo[1], hi[1]))
            ends.append([float(v) for v in value])
        return ends

    def _settle_times(self, gcmd, settle):
        if not (isinstance(settle, list) and len(settle) == 3
                and all(finite(s) and 0. <= s <= 5. for s in settle)):
            raise self._bad(gcmd, "settle")
        return settle

    def _stroke(self, gcmd, action, motor, start, end):
        """A stroke's motor speed and toolhead speed, which move only MOTOR
        and move it the way the run says."""
        if action.get("dir") not in (1, -1):
            raise self._bad(gcmd, "dir")
        speed = self._number(gcmd, action, "speed")
        head_speed = self._number(gcmd, action, "toolhead_speed",
                                  high=self.session["max_velocity"])
        z = self.session["z"]
        moved = (motor.stepper.calc_position_from_coord(end + [z])
                 - motor.stepper.calc_position_from_coord(start + [z]))
        length = math.hypot(end[0] - start[0], end[1] - start[1])
        if not length or (moved > 0.) != (action["dir"] > 0) or abs(
                head_speed * abs(moved) / length - speed) > 1e-3 * speed:
            raise gcmd.error("The analysis asked for a stroke that doesn't"
                             " move %s at %g mm/s." % (motor.name, speed))
        return speed, head_speed

    # -------------------------------------------------------- making a run
    def _limits(self):
        """The session's Limits, taken before its first run changes them."""
        session = self.session
        if session["limits"] is None:
            session["limits"] = accel_capture.Limits(self.printer, True,
                                                     self.NAME)
        return session["limits"]

    def _travel(self, start, settle):
        """Go to a run's start and stand still there."""
        session, toolhead = self.session, self.toolhead
        speed = min(TRAVEL_SPEED, session["max_velocity"])
        if not session["placed"]:
            # To the calibration height, then to the centre, which is inside
            # the area, before any run. From behind the area the toolhead
            # first moves straight forward into it, so a printer whose rear
            # windows narrow X keeps it inside the window it is in.
            toolhead.manual_move([None, None, session["z"]], Z_SPEED)
            rear = session["box"][1][1]
            if toolhead.get_position()[1] > rear:
                toolhead.manual_move([None, rear, None], speed)
            toolhead.manual_move(session["center"] + [None], speed)
            session["placed"] = True
        position = toolhead.get_position()
        if math.hypot(position[0] - start[0],
                      position[1] - start[1]) > 1e-6:
            toolhead.manual_move(start + [None], speed)
        toolhead.dwell(settle)
        toolhead.wait_moves()

    @contextlib.contextmanager
    def _capture(self, gcmd, run, suffix):
        """The run's capture file, recorded while the body moves and dropped
        when it fails. The caller finishes it."""
        capture = accel_capture.Capture(
            os.path.join(self.session["folder"], "run-%d.%s" % (run, suffix)),
            self.PROGRAM.replace("-", "_"), {},
            self.NAME.replace("_", "-") + "-capture", VERSION)
        try:
            with self._record(gcmd, capture, "run"):
                yield capture
        except BaseException:
            capture.discard()
            raise
