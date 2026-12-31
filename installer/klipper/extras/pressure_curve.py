# Pressure advance curves measured per filament, for Valve Oil.
#
# Klipper's pressure advance is one number, but the filament a hot end stores
# under pressure grows more slowly than the flow. SET_PRESSURE_CURVE
# (klipper/klippy/kinematics/extruder.py) follows that curve. This module
# measures it, keeps one for each filament, and uses the loaded filament's.
#
#   VO_PRESSURE_CURVE_CALIBRATE TEMP=<nozzle temperature>
#   VO_MAX_FLOW_CALIBRATE TEMP=<nozzle temperature>
#   VO_PRESSURE_CURVE_REMOVE FILAMENT=<ID in the filament library>
#   VO_PRESSURE_CURVE_EDIT FILAMENT=<ID> [EXTRA=<mm>,<mm>,...] [MAX_FLOW=<mm3/s>]
#   VO_PRESSURE_CURVE_EDIT FILAMENT=<ID> RESET=1
#   VO_MAX_FLOW_LIMIT ENABLE=<0 or 1>
#   VO_HOTEND SET=<ID of a hotend>
#   VO_HOTEND NAME=<name> SIZE=<mm>
#   VO_HOTEND REMOVE=<ID of a hotend>
#
# The calibration extrudes the loaded filament at the waste chute. The
# extruder's speed steps an eighth up and down around each flow while the
# nozzle's load cell is recorded, and vo_pressure_curve_fit works the curve
# out in a process of its own. It homes only X and Y, never moves Z, and
# leaves the bed cold. Klipper joins moves, and so keeps a flow steady, only
# when X or Y moves, so X creeps a millimetre back and forth. While it runs it
# holds the G-code queue, so it is stopped through the webhook
# vo_pressure_curve/stop. It needs a THR image with record_cs1237
# (open-valve-oil.7 or later).
#
# The max flow is the highest flow the hot end melts for as long as asked. A
# steady flow's force levels off within a second or two. Once the hot end can't
# keep up, the filament arrives colder and the force goes on growing, so the
# flow goes up a step at a time until the force does. Printing moves over the
# loaded filament's max flow slow down to it (PrinterExtruder.set_max_flow), in
# any print file. A test that the force limit ended, with the hot end still
# keeping up, holds prints to nothing, as do tests of pressure advance or max
# flow. VO_MAX_FLOW_LIMIT ENABLE=0 lets the print that runs go faster, whatever
# filament it changes to, and the next print is held to the limit again.
#
# Curves are saved in vo_pressure_curves and max flows in vo_max_flows by
# filament ID, with the name the filament had, so one follows its filament to a
# new ID and never passes to another filament that takes the ID. An edit gives
# the curve another extra filament at each of its flows, or another max flow,
# and keeps what was measured beside it for RESET=1. It works during a print
# too, which goes on with the new values.
#
# Each hotend has results of its own. The operator says which one is fitted,
# since no printer can tell, and it's saved in vo_hotend. HOTENDS are the ones
# QIDI sells, and vo_hotends holds the ones the operator added. A result's key
# is "<filament ID>@<hotend>", or the ID alone for DEFAULT_HOTEND, as results
# were saved before there was a choice. REMOVE and EDIT take a HOTEND, and are
# for the fitted one without it. Changing it works during a print, which goes on
# with the other hotend's results.
#
# Which curve is used: the loaded slot's filament's, turned on or off within a
# second of the slot changing, between two G-code commands. A tool change is
# one command, so the curve is right before the print goes on. Turning a curve
# off, as Valve Oil UI's "Use the print file's" does, holds until the print is
# over. A pressure advance test prints with its own values, and a curve a
# print file turned on itself goes off when the print is over.
#
# With the saved variable vo_measure_new_filaments on, a print measures what is
# missing of each filament as it first loads it: the first one from print
# start's filament prep (_VO_MEASURE_NEW_FILAMENT), and the others from their
# first tool change (measure_new, called by vo_box_motion_print). Both run at
# the chute right after the load, so the flush and wipe that follow every load
# clean the nozzle. _VO_FIND_NEW_FILAMENTS, at the top of print start, marks
# the print as one that measures, so one with QIDI's start G-code, a
# power-loss resume, and a print after a Klipper restart never do. A print's
# measurement never raises. The operator's skip or pause, a cancel, and
# filament running out end it, and one that fails is saved in
# vo_unmeasured_filaments and isn't tried again until the operator measures
# the filament or removes its results.

import json
import logging
import math
import os
import re
import struct
import subprocess
import sys
import time

from kinematics import extruder

from . import bulk_sensor
from .vo_measure_z_offset import read_settings
from .vo_save_variables_fast import PERCENT

VARIABLE = "vo_pressure_curves"
FLOW_VARIABLE = "vo_max_flows"
FAILED_VARIABLE = "vo_unmeasured_filaments"
SETTING = "vo_measure_new_filaments"
HOTEND_VARIABLE = "vo_hotend"
HOTENDS_VARIABLE = "vo_hotends"
TRUE_WORDS = ("1", "true", "yes", "on")
# What is measured, in the order a print does it, and what each is called
KINDS = {"advance": "pressure advance", "flow": "max flow"}
LOWEST_TEMP, HIGHEST_TEMP = 170., 350.
TOOLHEAD_SENSOR = "filament_switch_sensor filament_switch_sensor"
EXTERNAL_SLOT = 16
RUNNING = ("printing", "paused", "extracting")
FOLLOW_TIME = 1.

RECORD_COMMAND = "record_cs1237 oid=%c enable=%c"
RECORD = struct.Struct("<IHB")
POLL_TIME = .25
# The moves are reported every half second, and up to half a second late
TAIL_TIME = 1.25
# About 3000 gf on the Max 4's hotend
FORCE_LIMIT = 550000

# The test. Flows are in mm3/s.
FLOWS = (1., 2., 4., 6., 8., 12., 16., 20.)
PASSES = 3
CYCLES = 10
# How long the nozzle holds its temperature before the filament moves
STEADY_TIME = 10.
STEP_SHARE = .125
SLOW_FLOW, SLOW_LEG, FAST_LEG = 3., .3, .2
LEAD_TIME = 2.5
MIN_FLOWS = 4
# The force grows by less than this power of the flow
FORCE_POWER = .8
# A gripped filament presses harder on nearly every faster leg. Those in PLA,
# PETG and ASA added 6 % of the force and more, and with nothing in the
# toolhead under 200 counts, on as many legs as not.
LEG_END, FOLLOW_LEGS = .06, .8
FOLLOW_SHARE, FOLLOW_FORCE = .02, 1000.
# Below this the nozzle feels no filament, nor a wipe
FELT_FORCE = 10000.
BLOCKED = "The nozzle may be partly blocked or colder than it reads."
# X travel for each mm of filament, and the extruder's acceleration (mm/s2)
CREEP = 1. / 31.4
CREEP_ROOM = 5.  # mm of X, more than a flow's longest move creeps
EXTRUDER_ACCEL = 300.
PRIME = 80.
# What a print purges of the filament before, at the hotter one's temperature
PURGE, PURGE_SPEED = 100., 300.
SETTLE_TIME, SETTLE_FLOW = 40., 1.5
# What a wipe may let hang below the nozzle, in mm of filament
WASTE = 85.
RETRACT = .8
ANALYSIS_TIMEOUT = 120.

# The max flow test: each flow for HOLD_TIME, or as long as a wipe allows
MAX_FLOWS = tuple(range(4, 42, 2))
HOLD_TIME = 8.
# When the force is compared with the end's, in seconds from the start. In PLA
# it had grown 1.21 times at most by the end of a flow that held, and 1.38 to
# 1.76 times past that.
EARLY = 1., 1.5
GROWTH_LIMIT = 1.3
# The most an edit may set
HIGHEST_FLOW = 100.

# The hotends QIDI sells, by the ID saved for them
HOTENDS = {"%s-%g" % (kind, size): {"type": kind, "name": name, "size": size}
           for kind, name, sizes in (
               ("bimetal", "Bimetal", (.2, .4, .6, .8)),
               ("tungsten", "Tungsten carbide", (.4, .6, .8)))
           for size in sizes}
DEFAULT_HOTEND = "bimetal-0.4"
SMALLEST_NOZZLE, LARGEST_NOZZLE = .1, 2.
LONGEST_NAME, MOST_OWN_HOTENDS = 32, 40

# Orca's pressure advance tests, by their objects' names and their files'
TEST_OBJECT = re.compile(r"pa-calibration|pressure_advance|tower_with_seam", re.I)
TEST_FILE = re.compile(r"(^|[^a-z])pa[ _-]?(pattern|tower|line|test|cal)"
                       r"|pressure[ _-]?advance", re.I)
# Its max flow test, which has to print faster than the filament's max flow
FLOW_TEST_OBJECT = re.compile(r"speedteststructure", re.I)
FLOW_TEST_FILE = re.compile(r"max[ _-]?(flow|vol)|volumetric"
                            r"|speedteststructure", re.I)
# How long a print still counts as slowed after a move that was
SLOWING_TIME = 5.


class NotMeasured(Exception):
    """Why there is no curve, as the console says it."""


class Stopped(Exception):
    """The operator stopped the calibration, or the print can't go on with
    it."""


def decode(data):
    """(clock, counts) of each reading in a sensor_bulk_data message."""
    return [(clock, ((low | high << 16) ^ 0x800000) - 0x800000)
            for clock, low, high in RECORD.iter_unpack(bytes(data))]


def block_moves(flow, area):
    """(filament mm, extruder mm/s) of a flow's block, and its leg time."""
    speed = flow / area
    leg = SLOW_LEG if flow < SLOW_FLOW else FAST_LEG
    low, high = speed * (1. - STEP_SHARE), speed * (1. + STEP_SHARE)
    # Each leg lasts LEG with its ramp in it
    ramp = (high - low) ** 2 / EXTRUDER_ACCEL / 2.
    return ([(speed * LEAD_TIME, speed), (low * leg, low)]
            + [(high * leg - ramp, high), (low * leg + ramp, low)] * CYCLES,
            speed, leg)


def _slot_number(value):
    if isinstance(value, str) and value.startswith("slot") \
            and value[4:].isdigit() and int(value[4:]) <= EXTERNAL_SLOT:
        return int(value[4:])
    return None


def is_flow(saved):
    """Whether a saved max flow holds one."""
    return isinstance(saved, dict) \
        and isinstance(saved.get("flow"), (int, float))


def is_failure(saved):
    """Whether a saved failure says what couldn't be measured."""
    return isinstance(saved, dict) and isinstance(saved.get("kinds"), list)


def usable(curve):
    """Whether a saved curve holds what SET_PRESSURE_CURVE takes."""
    if not isinstance(curve, dict):
        return False
    flow, extra = curve.get("flow"), curve.get("extra")
    return (isinstance(flow, list) and isinstance(extra, list)
            and len(flow) == len(extra) >= 2
            and all(isinstance(value, (int, float)) for value in flow + extra))


def result_key(filament, hotend):
    """What a filament's result for a hotend is saved under."""
    return filament if hotend == DEFAULT_HOTEND else "%s@%s" % (filament,
                                                                hotend)


def key_parts(key):
    """(filament ID, hotend) of a saved result's key."""
    filament, _, hotend = str(key).partition("@")
    return filament, hotend or DEFAULT_HOTEND


def is_hotend(saved):
    """Whether a saved hotend of the operator's holds one."""
    return isinstance(saved, dict) and bool(saved.get("name")) \
        and isinstance(saved.get("size"), (int, float))


class Recording:
    """The load cell and the extruder's moves, written to a file."""

    def __init__(self, owner, path):
        self.owner = owner
        self.printer, self.reactor = owner.printer, owner.reactor
        self.mcu, self.oid, self.command = owner.load_cell
        self.queue = bulk_sensor.BulkDataQueue(self.mcu, "sensor_bulk_data",
                                               self.oid)
        self.rest, self.start_values = None, []
        self.level, self.began, self.ended = [], None, None
        self.over = self.felt = False
        self.failed = None
        # Written in 1 MB pieces, so the disk rarely holds Klipper's main loop
        self.file = open(path, "w", buffering=1 << 20)
        self.queue.clear_queue()
        report = self.printer.lookup_object("motion_report")
        report.dtrapqs["extruder"].batch_bulk.add_client(self._moved)
        self.command.send([self.oid, 1])
        self.timer = self.reactor.register_timer(
            self._poll, self.reactor.monotonic() + POLL_TIME)

    def write(self, **record):
        if self.file is not None:
            self.file.write(json.dumps(record, separators=(",", ":")) + "\n")

    def _moved(self, message):
        if self.file is None:
            return False
        self.write(extruder=message)
        return True

    def mark(self, **values):
        self.printer.lookup_object("toolhead").register_lookahead_callback(
            lambda print_time: self.write(mark=values, time=print_time))

    def _poll(self, eventtime):
        try:
            self._take()
        except Exception as error:
            # An error in a timer would shut the printer down
            logging.exception("vo_pressure_curve: recording failed")
            self.failed = str(error)
            self.timer = None
            self.close()
            return self.reactor.NEVER
        return eventtime + POLL_TIME

    def _take(self):
        readings = []
        for message in self.queue.pull_queue():
            readings += decode(message["data"])
        if not readings:
            return
        mcu, base = self.mcu, readings[0][0]
        first = mcu.clock32_to_clock64(base)
        second = mcu.seconds_to_clock(1.)
        start = mcu.clock_to_print_time(first)
        rate = (mcu.clock_to_print_time(first + second) - start) / second
        values = [value for _, value in readings]
        self.write(force=[round(start, 6), rate,
                          [(clock - base) & 0xffffffff
                           for clock, _ in readings], values])
        if self.rest is None:
            self.start_values += values
            if len(self.start_values) >= 640:
                self.rest = sorted(self.start_values)[
                    len(self.start_values) // 2]
            return
        timed = [(start + ((clock - base) & 0xffffffff) * rate, value)
                 for clock, value in readings]
        self.level = (self.level + timed)[-15000:]
        if sum(abs(value - self.rest) > FELT_FORCE for _, value in timed) > 2:
            self.felt = True
        # Three of them, so that a stray reading doesn't stop a test. Only
        # while a block runs, since the wipe between two presses the nozzle
        # sideways, which isn't the filament's force.
        if self.began is not None and sum(
                abs(value - self.rest) > FORCE_LIMIT for when, value in timed
                if self.began < when
                and (self.ended is None or when < self.ended)) > 2:
            self.over = True

    def end_block(self):
        def end(print_time):
            self.ended = print_time
            self.write(mark={"PHASE": "between"}, time=print_time)
        self.printer.lookup_object("toolhead").register_lookahead_callback(end)

    def begin_block(self):
        def begin(print_time):
            self.began, self.ended = print_time, None
        self.printer.lookup_object("toolhead").register_lookahead_callback(
            begin)

    def _force(self, start, end):
        values = sorted(value for when, value in self.level
                        if start < when < end)
        if len(values) < 200:
            raise NotMeasured("the load cell's readings have gaps")
        return abs(values[len(values) // 2] - self.rest)

    def force(self):
        """The force over a block's last second, in counts from rest."""
        if self.ended is None:
            raise NotMeasured("the load cell's readings have gaps")
        return self._force(self.ended - 1., self.ended - .05)

    def follows(self, leg):
        """Whether the force followed the extruder's steps in the last block,
        whose legs last LEG. It doesn't when the extruder slips. With too few
        readings to tell, it's taken to."""
        if self.began is None or self.ended is None:
            raise NotMeasured("the load cell's readings have gaps")
        legs = 2 * CYCLES + 1
        # The moves take a little longer than asked
        stretch = (self.ended - self.began) / (LEAD_TIME + legs * leg)
        ends = [[] for _ in range(legs)]
        for when, value in self.level:
            left = (self.ended - when) / stretch
            index = legs - 1 - int(left // leg)
            if left > 0. and index >= 0 and left % leg < LEG_END:
                ends[index].append(value)
        ends = [sorted(values)[len(values) // 2] - self.rest
                if len(values) >= 20 else None for values in ends]
        read = sorted(value for value in ends if value is not None)
        if len(read) < legs - 2:
            return True
        level = read[len(read) // 2]
        side = 1. if level > 0. else -1.
        # Each faster leg against the slower ones beside it, which leaves out
        # a slow drift
        more = sorted(side * (ends[i] - (ends[i - 1] + ends[i + 1]) / 2.)
                      for i in range(1, legs, 2)
                      if None not in ends[i - 1:i + 2])
        return sum(each > 0. for each in more) >= FOLLOW_LEGS * len(more) \
            and more[len(more) // 2] > max(FOLLOW_FORCE,
                                           FOLLOW_SHARE * abs(level))

    def early_force(self):
        """The force soon after a block began."""
        if self.began is None:
            raise NotMeasured("the load cell's readings have gaps")
        return self._force(self.began + EARLY[0], self.began + EARLY[1])

    def close(self):
        if self.timer is not None:
            self.reactor.unregister_timer(self.timer)
            self.timer = None
        if self.file is None:
            return
        file, self.file = self.file, None
        try:
            if not self.printer.is_shutdown():
                self.command.send([self.oid, 0])
        except Exception:
            logging.exception("vo_pressure_curve: stopping the load cell"
                              " failed")
        file.close()


class PressureCurve:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.popen = subprocess.Popen
        self.fit = os.path.join(os.path.dirname(os.path.realpath(__file__)),
                                "vo_pressure_curve_fit.py")
        self.load_cell = None  # (mcu, oid, record command)
        self.recording = None
        self.running = self.stopping = False
        self.stage, self.progress, self.result = "", 0., None
        self.kind = ""  # "advance" or "flow", what is being measured
        self.steps = []  # [flow, early force, force], shares of the limit
        self.following = None  # what the curve in use was chosen for
        self.applied = None  # the curve this module turned on
        self.held = False  # turned off by the operator or the print file
        self.slowed_moves, self.slowed_at = 0, None
        self.unlimited = False  # this print isn't held to the max flow
        self.pending = False
        self.new_slots = []  # with something this print would measure
        self.temperatures = None  # the print file's, for each tool
        self.measures = False  # the print ran Valve Oil's print start
        self.tried = set()  # results this print has measured or tried to
        self.epoch = None  # the abort counter, in a print's measurement
        self.known = self.known_from = None  # _known()'s, and its source
        self.tested = None, None, None  # a file, its objects, its test
        self.gcode.register_command(
            "VO_PRESSURE_CURVE_CALIBRATE", self.cmd_CALIBRATE,
            desc="Measure the loaded filament's pressure curve at the waste"
                 " chute")
        self.gcode.register_command(
            "VO_MAX_FLOW_CALIBRATE", self.cmd_MAX_FLOW,
            desc="Measure the highest flow the loaded filament keeps up, at"
                 " the waste chute")
        self.gcode.register_command(
            "VO_PRESSURE_CURVE_REMOVE", self.cmd_REMOVE,
            desc="Remove a filament's pressure curve and max flow")
        self.gcode.register_command(
            "VO_PRESSURE_CURVE_EDIT", self.cmd_EDIT,
            desc="Change a filament's measured pressure curve or max flow")
        self.gcode.register_command(
            "VO_MAX_FLOW_LIMIT", self.cmd_LIMIT,
            desc="Hold this print to the loaded filament's max flow, or don't")
        self.gcode.register_command(
            "VO_HOTEND", self.cmd_HOTEND,
            desc="Choose, add, or remove a hotend, which measured pressure"
                 " curves and max flows belong to")
        self.gcode.register_command("_VO_PRESSURE_CURVE_FOLLOW",
                                    self.cmd_FOLLOW)
        self.gcode.register_command("_VO_FIND_NEW_FILAMENTS", self.cmd_FIND)
        self.gcode.register_command("_VO_MEASURE_NEW_FILAMENT", self.cmd_NEW)
        self.printer.lookup_object("webhooks").register_endpoint(
            "vo_pressure_curve/stop", self._handle_stop)
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.register_event_handler("klippy:disconnect", self._end)
        self.printer.register_event_handler("virtual_sdcard:reset_file",
                                            self._print_over)

    # ------------------------------------------------------------- printer
    def _status(self, name):
        found = self.printer.lookup_object(name, None)
        return found.get_status(self.reactor.monotonic()) if found else {}

    def _variables(self):
        saved = self.printer.lookup_object("save_variables", None)
        return getattr(saved, "allVariables", None) or {}

    def _save(self, variable, saved):
        # Klipper's saved variables can't hold a "%"
        saved = {key: dict(each, name=each["name"].replace("%", PERCENT))
                 for key, each in saved.items()}
        self.printer.lookup_object("save_variables").cmd_SAVE_VARIABLE(
            self.gcode.create_gcode_command(
                "SAVE_VARIABLE", "SAVE_VARIABLE",
                {"VARIABLE": variable, "VALUE": repr(saved)}))

    def _extruder(self):
        return self.printer.lookup_object("extruder")

    def _stepper(self):
        return self._extruder().extruder_stepper

    def _curve_in_use(self):
        return getattr(self._stepper(), "curve", None)

    def _ready(self):
        # QIDI's compiled module set the load cell up, so its ID comes from
        # the commands its board was configured with.
        for _, mcu in self.printer.lookup_objects("mcu"):
            helper = getattr(mcu, "_config_helper", None)
            for command in getattr(helper, "_config_cmds", ()):
                match = re.match(r"config_cs1237 oid=(\d+) ", command)
                record = match and mcu.try_lookup_command(RECORD_COMMAND)
                if record:
                    self.load_cell = (mcu, int(match.group(1)), record)
        self.reactor.register_timer(self._watch,
                                    self.reactor.monotonic() + FOLLOW_TIME)

    def get_status(self, eventtime):
        filament, limit = self.loaded(), self._limit()[0]
        if self._toolhead_empty():
            filament = None
        return {"supported": self.load_cell is not None,
                "running": self.running, "kind": self.kind,
                "stage": self.stage,
                "progress": round(self.progress, 3), "result": self.result,
                "steps": self.steps,
                # The slots whose filament the print that starts measures
                "new_slots": self.new_slots,
                # The flow prints are held to, whether this print isn't, and
                # whether it slows this print
                "limit": limit or None,
                "unlimited": self.unlimited,
                "slowing": (self.slowed_at is not None and
                            not self.unlimited and
                            eventtime < self.slowed_at + SLOWING_TIME),
                "filament": filament and {
                    "id": filament[0], "name": filament[1],
                    "temp": self._usual_temp(filament[0])},
                "hotend": self.hotend(), "hotends": self._known()["hotends"],
                "curves": self._known()["advance"],
                "flows": self._known()["flow"]}

    # ------------------------------------------------------------- hotends
    def _own_hotends(self):
        return self._saved(HOTENDS_VARIABLE, is_hotend)

    def hotend(self):
        """The ID of the hotend the operator says is fitted."""
        chosen = self._variables().get(HOTEND_VARIABLE)
        if isinstance(chosen, str) and (chosen in HOTENDS or
                                        chosen in self._own_hotends()):
            return chosen
        return DEFAULT_HOTEND

    def _hotends_listed(self):
        return ([dict(each, id=key, own=False)
                 for key, each in HOTENDS.items()]
                + [{"id": key, "type": "own", "name": each["name"],
                    "size": each["size"], "own": True}
                   for key, each in self._own_hotends().items()])

    def _known_hotend(self, gcmd, param, default=None):
        hotend = gcmd.get(param, default)
        if hotend not in HOTENDS and hotend not in self._own_hotends():
            raise gcmd.error("There is no hotend %s." % (hotend,))
        return hotend

    def cmd_HOTEND(self, gcmd):
        given = [name for name in ("SET", "NAME", "REMOVE")
                 if gcmd.get(name, None) is not None]
        if len(given) != 1:
            raise gcmd.error("Give SET, NAME with SIZE, or REMOVE.")
        if given == ["REMOVE"]:
            return self._remove_hotend(gcmd)
        self._choose_hotend(self._known_hotend(gcmd, "SET")
                            if given == ["SET"] else self._add_hotend(gcmd))

    def _choose_hotend(self, hotend):
        if hotend == self.hotend():
            return
        self.printer.lookup_object("save_variables").cmd_SAVE_VARIABLE(
            self.gcode.create_gcode_command(
                "SAVE_VARIABLE", "SAVE_VARIABLE",
                {"VARIABLE": HOTEND_VARIABLE, "VALUE": repr(hotend)}))
        # They were the other hotend's
        self.result, self.steps = None, []
        if self.measures:
            self._find_new()
        self._hold_to_limit()
        # The watch takes the curve over, unless the print uses its own values

    def _add_hotend(self, gcmd):
        """The ID of the hotend with NAME and SIZE, added unless it's
        listed."""
        name = " ".join(gcmd.get("NAME").split())
        size = round(gcmd.get_float("SIZE", minval=SMALLEST_NOZZLE,
                                    maxval=LARGEST_NOZZLE), 2)
        if PERCENT in name:
            raise gcmd.error("A hotend's name can't have a %s." % (PERCENT,))
        if not name or len(name) > LONGEST_NAME:
            raise gcmd.error("A hotend's name has 1 to %d characters."
                             % (LONGEST_NAME,))
        own = self._own_hotends()
        for key, each in list(HOTENDS.items()) + list(own.items()):
            if each["name"].lower() == name.lower():
                if abs(each["size"] - size) < .001:
                    return key
                # Its other sizes are listed with it
                name = each["name"]
        if len(own) >= MOST_OWN_HOTENDS:
            raise gcmd.error("No more than %d hotends can be added."
                             % (MOST_OWN_HOTENDS,))
        number = 1
        while "own%d" % number in own:
            number += 1
        key = "own%d" % number
        # Nothing an earlier hotend with this number left passes to it
        self._forget_hotend(key)
        own[key] = {"name": name, "size": size}
        self._save(HOTENDS_VARIABLE, own)
        return key

    def _remove_hotend(self, gcmd):
        hotend, own = gcmd.get("REMOVE"), self._own_hotends()
        if hotend not in own:
            raise gcmd.error("Only a hotend you added can be removed.")
        if hotend == self.hotend():
            raise gcmd.error("Choose another hotend before removing this one.")
        self._forget_hotend(hotend)
        del own[hotend]
        self._save(HOTENDS_VARIABLE, own)

    def _forget_hotend(self, hotend):
        for variable, saved in ((VARIABLE, self.curves()),
                                (FLOW_VARIABLE, self.flows()),
                                (FAILED_VARIABLE, self._failures())):
            kept = {key: each for key, each in saved.items()
                    if key_parts(key)[1] != hotend}
            if len(kept) != len(saved):
                self._save(variable, kept)

    # -------------------------------------------------------------- curves
    def _saved(self, variable, holds):
        saved = self._variables().get(variable)
        if not isinstance(saved, dict):
            return {}
        return {key: dict(each, name=str(each.get("name")).replace(
            PERCENT, "%")) for key, each in saved.items() if holds(each)}

    def curves(self):
        return self._saved(VARIABLE, usable)

    def flows(self):
        return self._saved(FLOW_VARIABLE, is_flow)

    def _failures(self):
        return self._saved(FAILED_VARIABLE, is_failure)

    def _filament_now(self, key, curve):
        """The ID now of the filament a saved curve is for, or None."""
        key = key_parts(key)[0]
        library = self.printer.lookup_object("vo_filament_library", None)
        if library is None or library.entries() is None:
            return key
        name = curve["name"]
        found = library.by_id(key)
        if found is not None and found["name"] == name:
            return key
        return library.tag_filament(key, name)

    def _of(self, filament, saved):
        """What is saved of a filament for the fitted hotend."""
        keys = self._keys_now(filament, saved, self.hotend())
        return saved[keys[0]] if keys else None

    def _keys_now(self, filament, saved, hotend):
        """What saved results of the filament with this ID now are under."""
        return [key for key, each in saved.items()
                if key_parts(key)[1] == hotend
                and self._filament_now(key, each) == filament]

    def _known(self):
        """What the status lists of KINDS and of the hotends. Klipper asks
        every second, so it's worked out again only when what it's made from
        was replaced, as a save does to the saved values and a changed library
        to its entries. The status shares it, so it's never changed in place,
        unlike what curves() and flows() give."""
        variables = self._variables()
        library = self.printer.lookup_object("vo_filament_library", None)
        source = [variables.get(name) for name in (
            VARIABLE, FLOW_VARIABLE, HOTENDS_VARIABLE)] + [
            library, None if library is None else library.entries(),
            getattr(library, "tag_names", None)]
        if self.known is None or any(
                new is not old for new, old in zip(source, self.known_from)):
            self.known = {"advance": self._listed(self.curves()),
                          "flow": self._listed(self.flows()),
                          "hotends": self._hotends_listed()}
            self.known_from = source
        return self.known

    def _result(self, kind, filament):
        """What was measured of a filament with the fitted hotend, to read,
        or None."""
        hotend = self.hotend()
        for each in self._known()[kind]:
            if each["hotend"] == hotend and each["id"] == filament:
                return each
        return None

    def _listed(self, saved):
        # KEY and HOTEND name the result to the commands
        return [dict(each, id=self._filament_now(key, each),
                     **dict(zip(("key", "hotend"), key_parts(key))))
                for key, each in saved.items()]

    def loaded(self):
        """(ID, name) of the filament in the nozzle, or None."""
        variables = self._variables()
        slot = _slot_number(variables.get("last_load_slot"))
        filament = variables.get("filament_slot%s" % (slot,))
        if slot is None or not isinstance(filament, str) or not filament:
            return None
        library = self.printer.lookup_object("vo_filament_library", None)
        found = library.by_id(filament) if library is not None else None
        return filament, found["name"] if found else filament

    def _toolhead_empty(self):
        """Whether there is nothing to measure. After a Box unload QIDI
        records the external spool's slot, so loaded() names its filament. A
        print or a measurement that runs keeps the filament it has."""
        return (not self.running and not self._in_print() and
                self._status(TOOLHEAD_SENSOR).get("filament_detected") is False)

    def _usual_temp(self, filament):
        """The nozzle temperature to offer: what the filament was measured
        at, with this hotend or another, or the middle of the library's range,
        or None."""
        known = self._known()
        for each in [self._result(kind, filament) for kind in KINDS] + [
                each for kind in KINDS for each in known[kind]
                if each["id"] == filament]:
            if each is not None and each.get("temp"):
                return each["temp"]
        library = self.printer.lookup_object("vo_filament_library", None)
        found = library.by_id(filament) if library is not None else None
        try:
            low, high = found["entry"]["nozzle_temperature"]
            return int(round((float(low) + float(high)) / 10.) * 5)
        except (KeyError, TypeError, ValueError):
            return None

    # ------------------------------------------------- the curve in use
    def _in_print(self):
        return self._status("print_stats").get("state") in ("printing",
                                                            "paused")

    def _testing(self):
        """What the print tests, "advance" or "flow", or None."""
        if not self._in_print():
            return None
        file = self._status("print_stats").get("filename") or ""
        objects = self._status("exclude_object").get("objects") or ()
        # Klipper makes a new list of the objects when it changes
        if self.tested[0] != file or self.tested[1] is not objects:
            self.tested = file, objects, self._test_in(file, objects)
        return self.tested[2]

    @staticmethod
    def _test_in(file, objects):
        name = os.path.basename(file)
        objects = [str(each.get("name")) for each in objects]
        for kind, in_file, in_object in (
                ("advance", TEST_FILE, TEST_OBJECT),
                ("flow", FLOW_TEST_FILE, FLOW_TEST_OBJECT)):
            if in_file.search(name) or any(map(in_object.search, objects)):
                return kind
        return None

    def _wanted(self):
        """What to follow: the filament and its curve, or None for no curve."""
        filament = self.loaded()
        if filament is None:
            return None
        curve = self._result("advance", filament[0])
        if curve is None:
            return None
        if self._testing() == "advance":
            return "test"
        return filament[0], filament[1], json.dumps(
            [curve["flow"], curve["extra"]])

    def _print_over(self):
        # Runs as a print starts and when it's over or cancelled. A curve this
        # module turned on goes on, so nothing changes as the print starts.
        self.unlimited = self.measures = False
        self.new_slots, self.temperatures, self.tried = [], None, set()
        if self.held or self._curve_in_use() is not self.applied:
            self.held, self.applied = False, None
            self.following = "print over"

    def _limit(self):
        """The (max flow, name) to hold prints to, or (0, None)."""
        filament = self.loaded()
        saved = filament and self._result("flow", filament[0])
        # Where the test ended at the force limit, the hotend still kept up
        if not saved or saved.get("least") is not False \
                or not saved["flow"] >= MAX_FLOWS[0] \
                or self.running or self._testing():
            return 0., None
        return float(saved["flow"]), filament[1]

    def _hold_to_limit(self):
        # Moves already planned keep their speed, and later ones take this
        extruder, (flow, name) = self._extruder(), self._limit()
        if self.unlimited and not self._in_print():
            self.unlimited = False
        if self.unlimited:
            flow = 0.
        if flow == extruder.max_flow:
            return
        extruder.set_max_flow(flow)
        if flow:
            self.gcode.respond_info(
                "Printing moves above %g mm3/s slow down to it, the max flow"
                " measured for %s." % (flow, name))

    def _watch(self, eventtime):
        try:
            self._hold_to_limit()
            slowed = self._extruder().max_flow_moves
            if slowed != self.slowed_moves:
                self.slowed_moves, self.slowed_at = slowed, eventtime
            if not self.running and not self.pending:
                in_use = self._curve_in_use()
                if self.applied is not None and in_use is not self.applied:
                    self.applied, self.held = None, True
                wanted = self._wanted()
                if wanted is None and in_use is None:
                    self.following = None
                elif wanted != self.following and not self.held:
                    self.pending = True
                    # vo-actor: the G-code command that runs, then changes only
                    # how the extruder follows the flow, before the print's
                    # next command; never while a calibration runs
                    self.reactor.register_callback(self._follow)
        except Exception:
            logging.exception("vo_pressure_curve: check failed")
        return eventtime + FOLLOW_TIME

    def _follow(self, eventtime):
        try:
            self.gcode.run_script("_VO_PRESSURE_CURVE_FOLLOW")
        except Exception as error:
            logging.exception("vo_pressure_curve: changing the curve failed")
            self.gcode.respond_info("The pressure curve wasn't changed: %s"
                                    % (error,))
        finally:
            self.pending = False

    def _set(self, **params):
        self._stepper().cmd_SET_PRESSURE_CURVE(
            self.gcode.create_gcode_command(
                "SET_PRESSURE_CURVE", "SET_PRESSURE_CURVE", params))

    def _off(self):
        self.applied = None
        if self._curve_in_use() is not None:
            self._set(ENABLE="0")

    def cmd_FOLLOW(self, gcmd):
        if self.running:
            return
        self._hold_to_limit()
        wanted = self._wanted()
        # Kept even when it fails, so it isn't tried again every second
        self.following = wanted
        if wanted is None or wanted == "test":
            self._off()
            if wanted == "test":
                gcmd.respond_info("This print tests pressure advance, so its"
                                  " own values are used.")
            return
        flow, extra = json.loads(wanted[2])
        self._set(FLOW=",".join("%g" % value for value in flow),
                  EXTRA=",".join("%g" % value for value in extra),
                  NAME=wanted[1])
        self.applied = self._curve_in_use()

    def cmd_LIMIT(self, gcmd):
        limited = gcmd.get_int("ENABLE", minval=0, maxval=1)
        if not limited:
            if not self._in_print():
                raise gcmd.error("The max flow limit can only be turned off"
                                 " during a print.")
            gcmd.respond_info("This print isn't held to a max flow.")
        self.unlimited = not limited
        self._hold_to_limit()

    def _keys(self, filament, saved, hotend):
        """What saved results of a filament for a hotend are under, from the
        ID they were saved with or the filament's ID now."""
        key = result_key(filament, hotend)
        return [key] if key in saved else self._keys_now(filament, saved,
                                                         hotend)

    def cmd_REMOVE(self, gcmd):
        filament = gcmd.get("FILAMENT")
        hotend = self._known_hotend(gcmd, "HOTEND", self.hotend())
        found = False
        for variable, saved in ((VARIABLE, self.curves()),
                                (FLOW_VARIABLE, self.flows()),
                                (FAILED_VARIABLE, self._failures())):
            gone = self._keys(filament, saved, hotend)
            if gone:
                found = True
                self._save(variable, {key: each for key, each in saved.items()
                                      if key not in gone})
        if not found:
            raise gcmd.error("Nothing was measured for %s." % (filament,))
        self.cmd_FOLLOW(gcmd)

    def cmd_EDIT(self, gcmd):
        filament = gcmd.get("FILAMENT")
        hotend = self._known_hotend(gcmd, "HOTEND", self.hotend())
        extra = gcmd.get("EXTRA", None)
        flow = gcmd.get_float("MAX_FLOW", None, minval=MAX_FLOWS[0],
                              maxval=HIGHEST_FLOW)
        reset = gcmd.get_int("RESET", 0, minval=0, maxval=1)
        if bool(reset) == (extra is not None or flow is not None):
            raise gcmd.error("Give EXTRA, MAX_FLOW, or both, or RESET=1.")
        changes = []
        for variable, saved, kind, values in (
                (VARIABLE, self.curves(), "advance",
                 extra is not None and {"extra": extra}),
                (FLOW_VARIABLE, self.flows(), "flow",
                 flow is not None and {"flow": flow, "least": False})):
            found = [key for key in self._keys(filament, saved, hotend)
                     if values or reset and "measured" in saved[key]]
            if values and not found:
                raise gcmd.error("The %s wasn't measured for %s."
                                 % (KINDS[kind], filament))
            for key in found:
                each = saved[key]
                if reset:
                    each.update(each.pop("measured"))
                    continue
                if kind == "advance":
                    values["extra"] = self._extra(gcmd, extra, each["flow"])
                each.setdefault("measured",
                                {name: each.get(name) for name in values})
                each.update(values)
            if found:
                changes.append((variable, saved))
        if not changes:
            raise gcmd.error("Nothing was edited for %s." % (filament,))
        # Saved once both are known to be right
        for variable, saved in changes:
            self._save(variable, saved)
        self._hold_to_limit()
        # The watch takes the curve over, unless the print uses its own values

    def _extra(self, gcmd, given, flows):
        """An edit's extra filament at each of a curve's flows."""
        try:
            extra = [round(float(value), 5) for value in given.split(",")]
        except ValueError:
            raise gcmd.error("EXTRA is a list of numbers.")
        if len(extra) != len(flows):
            raise gcmd.error("EXTRA needs %d values, one for each flow of the"
                             " curve." % (len(flows),))
        try:
            # What Klipper takes doesn't depend on the filament's area
            extruder.pressure_curve(list(zip(flows, extra)))
        except ValueError as error:
            raise gcmd.error("Pressure curve: %s." % (error,))
        return extra

    # --------------------------------------------------------- calibration
    def _handle_stop(self, web_request):
        self.stopping = self.running
        web_request.send({"stopping": self.stopping})

    def _refusal(self):
        if self.running:
            return "The filament is already being measured."
        sdcard = self.printer.lookup_object("virtual_sdcard", None)
        if self._status("print_stats").get("state") in RUNNING \
                or (sdcard is not None and sdcard.is_active()):
            return ("The filament can't be measured while a print is running"
                    " or paused.")
        dry = self.printer.lookup_object("vo_bed_dry", None)
        if dry is not None and dry.drying():
            return dry.REFUSAL
        if self.load_cell is None:
            return ("Measuring a filament needs Valve Oil's toolhead firmware"
                    " open-valve-oil.7 or later.")
        if self.loaded() is None:
            return ("Load the filament first, and choose which one it is.")
        if self._toolhead_empty():
            return ("Load the filament first. The toolhead's filament sensor"
                    " sees none.")
        return None

    def _check(self):
        if self.stopping:
            raise Stopped()
        if self.epoch is not None:
            self._check_print()
        if self.recording is not None and self.recording.failed:
            raise NotMeasured("the load cell stopped answering")

    def _cancelled(self):
        # Klipper ends the scripts that ran at a cancel, not ones sent after
        return self.epoch is not None and self.gcode.abort_epoch != self.epoch

    def _check_print(self):
        # The operator's pause waits for the G-code queue, which is held here
        alert = self.printer.lookup_object("vo_load_alert", None)
        if self._cancelled() or getattr(alert, "operator", 0):
            raise Stopped()
        if self._status(TOOLHEAD_SENSOR).get("filament_detected") is False:
            raise Stopped("the filament ran out")

    def _script(self, *lines):
        self._check()
        self.gcode.run_script_from_command("\n".join(lines))
        self._check()

    def _pause(self, seconds):
        end = self.reactor.monotonic() + seconds
        while self.reactor.monotonic() < end:
            self.reactor.pause(min(end, self.reactor.monotonic() + .25))
            self._check()

    def _heat(self, temperature):
        self.stage = "heating"
        self._script("M104 S%g" % temperature)
        heater = self.printer.lookup_object("extruder").get_heater()
        steady = 0.
        while steady < STEADY_TIME:
            self._pause(1.)
            now, target = heater.get_temp(self.reactor.monotonic())
            if target != temperature:
                raise NotMeasured("the nozzle's temperature was changed")
            steady = steady + 1. if abs(now - target) < 1.5 else 0.

    def _x(self):
        """Where X is for the next G1, past any G-code offset."""
        return self._status("gcode_move")["gcode_position"][0]

    def _creep(self, moves):
        """G1 lines for (filament mm, extruder mm/s) moves, X going back and
        forth on one side of the chute's position."""
        x, lines = self._x(), []
        for length, speed in moves:
            step = length * CREEP
            x += self.side * (step if (x - self.park) * self.side < step
                              else -step)
            lines.append("G1 X%.6f E%.6f F%.5f"
                         % (x, length, speed * CREEP * 60.))
        return lines

    def _wipe(self):
        self.waste = 0.
        self._script("M400", "G1 E-%g F2100" % RETRACT,
                     self.limits, "VO_WIPE_NOZZLE_DROP", "G90", "M83",
                     "G1 X%.3f F6000" % self.park, "G1 E%g F2100" % RETRACT,
                     "SET_VELOCITY_LIMIT ACCEL=%.4f MINIMUM_CRUISE_RATIO=0"
                     % (EXTRUDER_ACCEL * CREEP,))

    def _block(self, flow, area):
        moves, speed, leg = block_moves(flow, area)
        needed = sum(length for length, _ in moves)
        if self.waste + needed > WASTE:
            self._wipe()
        self.waste += needed
        self.recording.mark(PHASE="steps", V=speed, PER_MM=1, K=0, LEG=leg)
        self.recording.begin_block()
        self._script(*self._creep(moves))
        self.recording.end_block()
        self._script("M400")
        # The readings arrive up to POLL_TIME late
        self._pause(2 * POLL_TIME)
        return self.recording.force(), self.recording.follows(leg)

    def _nothing_felt(self):
        """Why the nozzle felt no filament. A wipe came before every flow."""
        if self.recording.felt:
            return NotMeasured("the nozzle felt the wipe but no filament."
                               " Check that it's loaded and that the extruder"
                               " pushes it.")
        return NotMeasured("the load cell felt neither the filament nor the"
                           " wipe. Check the filament, then the load cell.")

    def _hold(self, flow, area):
        """(force soon after the start, force at the end) of a steady flow."""
        speed = flow / area
        # Room for the wipe's own few millimetres
        seconds = min(HOLD_TIME, (WASTE - 3.) / speed)
        self._wipe()
        self.recording.mark(PHASE="flow", FLOW=flow)
        self.recording.begin_block()
        # In half seconds, so that too much force ends it part way
        pieces = int(seconds * 2.)
        for line in self._creep([(speed / 2., speed)] * pieces):
            self._script(line)
            if self.recording.over:
                break
        self.recording.end_block()
        self._script("M400")
        self._pause(2 * POLL_TIME)
        if self.recording.over:
            return 0., FORCE_LIMIT
        return self.recording.early_force(), self.recording.force()

    def _step(self, flow, early, force):
        """Show one flow's force, as a share of the force limit."""
        # A new list, since Klipper compares each status with the last one
        self.steps = [step for step in self.steps
                      if early is None or step[0] != flow] + [
            [flow, early and round(early / FORCE_LIMIT, 3),
             round(force / FORCE_LIMIT, 3)]]

    def _measure_flow(self, area):
        """The highest flow whose force levels off, in mm3/s, and whether the
        hotend may keep up with more than the force limit lets it try."""
        self.stage = "measuring"
        held, last, least = 0, 0., True
        for flow in MAX_FLOWS:
            if held and last * (flow / held) ** FORCE_POWER > FORCE_LIMIT:
                break
            for _ in range(2):
                early, force = self._hold(flow, area)
                logging.info("vo_pressure_curve: %d mm3/s, %.0f then %.0f"
                             " counts", flow, early, force)
                # A slipping extruder presses less at a higher flow
                keeps = last < force < early * GROWTH_LIMIT
                self._step(flow, early, force)
                if keeps or self.recording.over:
                    break
            if not held and not self.recording.over and force < FELT_FORCE:
                raise self._nothing_felt()
            if not keeps:
                least = self.recording.over
                break
            held, last = flow, force
            self.progress = min(.95, flow / 30.)
        self.recording.mark(PHASE="end")
        self._script("G1 E-%g F2100" % RETRACT, "M400")
        if not held:
            raise NotMeasured("the filament %s at %d mm3/s. %s" % (
                "presses too hard" if self.recording.over
                else "didn't flow steadily", MAX_FLOWS[0], BLOCKED))
        return held, least

    def _measure_curve(self, area):
        recording = self.recording
        self.stage = "settling"
        self._wipe()
        speed = SETTLE_FLOW / area
        for _ in range(int(SETTLE_TIME / 5.)):
            self._script(*(self._creep([(speed * 5., speed)]) + ["M400"]))
            self.waste += speed * 5.
        self.stage = "measuring"
        flows, last, slipped = [], None, False
        for turn in range(PASSES):
            for flow in (FLOWS if not turn else list(flows)):
                if not turn and last is not None and FORCE_LIMIT < \
                        last[1] * (flow * (1. + STEP_SHARE) / last[0]) \
                        ** FORCE_POWER:
                    break
                force, follows = self._block(flow, area)
                self._step(flow, None, force)
                # The force can also fall while the extruder grips, as it
                # settles slowly in a nozzle that is partly blocked
                lost = not turn and last is not None and not follows and (
                    force < last[1] or force < FELT_FORCE)
                if recording.over or lost:
                    logging.info("vo_pressure_curve: stopped at %.0f mm3/s,"
                                 " %.0f counts, %s", flow, force,
                                 "too much force" if recording.over
                                 else "not following the extruder")
                    if not recording.over:
                        if max(force, last[1]) < FELT_FORCE:
                            raise self._nothing_felt()
                        slipped = True
                    recording.over = False
                    flows = [each for each in flows if each < flow]
                    break
                if not turn:
                    flows.append(flow)
                    last = flow, force
                self.progress = (turn + (flow / FLOWS[-1]) ** .5) / PASSES
            if len(flows) < MIN_FLOWS:
                above = max(flows or [0.])
                if slipped:
                    raise NotMeasured(
                        "the extruder slips above %g mm3/s. The nozzle may be"
                        " partly blocked, or the extruder may not grip the"
                        " filament." % (above,))
                raise NotMeasured("the filament presses too hard above %g"
                                  " mm3/s. %s" % (above, BLOCKED))
        recording.mark(PHASE="end")
        self._script("G1 E-%g F2100" % RETRACT, "M400")
        self._pause(TAIL_TIME)

    def _analyze(self, path):
        self.stage = "analyzing"
        out = path + ".result"
        with open(out, "w") as answer:
            process = self.popen(
                ["nice", "-n", "10", sys.executable, self.fit, path],
                stdin=subprocess.DEVNULL, stdout=answer,
                stderr=subprocess.DEVNULL, close_fds=True)
        try:
            end = self.reactor.monotonic() + ANALYSIS_TIMEOUT
            while process.poll() is None:
                if self.reactor.monotonic() > end:
                    raise NotMeasured("working out the curve took too long")
                self._pause(.25)
            with open(out) as answer:
                result = json.loads(answer.read() or "{}")
        except ValueError:
            result = {}
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            os.remove(out)
        if "error" in result:
            raise NotMeasured(result["error"])
        if not usable(result):
            raise NotMeasured("the curve couldn't be worked out")
        return result

    def _end(self):
        recording, self.recording = self.recording, None
        if recording is not None:
            recording.close()

    def _path(self):
        config = self.printer.get_start_args()["config_file"]
        folder = os.path.join(os.path.dirname(os.path.dirname(config)),
                              "logs", "pressure-curve")
        os.makedirs(folder, exist_ok=True)
        # The last recording stays, to look into a curve that came out wrong
        return os.path.join(folder, "last.jsonl")

    def _purge(self, temperature):
        """Push the filament before out while the nozzle is hot enough for
        both."""
        self.stage = "heating"
        self._script("M104 S%g" % temperature)
        heater = self._extruder().get_heater()
        while heater.get_temp(self.reactor.monotonic())[0] < temperature - 3.:
            self._pause(1.)
        self._script("G1 E%g F%g" % (PURGE, PURGE_SPEED), "VO_WIPE_NOZZLE_DROP",
                     "G90", "M83", "G1 X%.3f F6000" % self.park, "M400")

    def _run(self, temperature, measure, purge):
        diameter = self._status("configfile")["settings"]["extruder"][
            "filament_diameter"]
        area = math.pi * (diameter / 2.) ** 2
        self.stage = "homing"
        self._off()
        self._hold_to_limit()
        self._script("SET_PRESSURE_ADVANCE ADVANCE=0", "M220 S100",
                     "M221 S100", "M106 S0", "OPTIMIZED_MOVE_TO_TRASH",
                     "_VO_KNOWN_FRAME", "M83", "M400")
        self.park = self._x()
        # Which way X creeps from there. The Smart 5's chute is at the right
        # end of its rear window, and the Q2's at the left end.
        right = self.printer.lookup_object("gcode_macro _vo_printer"
                                           ).variables["chute_window_max_x"]
        self.side = 1. if self.park + CREEP_ROOM < float(right) else -1.
        if purge:
            self._purge(purge)
        self._heat(temperature)
        self._script("G1 E%g F240" % PRIME, "VO_WIPE_NOZZLE_DROP", "G90",
                     "M83", "G1 X%.3f F6000" % self.park, "M400")
        path = self._path()
        # The force is counted from a nozzle at rest
        self._pause(1.5)
        self.recording = Recording(self, path)
        end = self.reactor.monotonic() + 3.
        while self.recording.rest is None:
            if self.reactor.monotonic() > end:
                raise NotMeasured("the load cell sent no readings")
            self._pause(.1)
        found = measure(area)
        self._end()
        return found or self._analyze(path)

    def cmd_CALIBRATE(self, gcmd):
        self._calibrate(gcmd, "advance")

    def cmd_MAX_FLOW(self, gcmd):
        self._calibrate(gcmd, "flow")

    def _calibrate(self, gcmd, kind):
        refusal = self._refusal()
        if refusal is not None:
            raise gcmd.error(refusal)
        temperature = gcmd.get_float("TEMP", minval=LOWEST_TEMP,
                                     maxval=HIGHEST_TEMP)
        problem, _ = self._measure(kind, temperature)
        if problem is not None:
            raise gcmd.error(problem)
        self.cmd_FOLLOW(gcmd)

    def _keep(self, kind, filament, found):
        """Save what was found, in place of what was known of the filament
        with this hotend."""
        variable, saved = ((FLOW_VARIABLE, self.flows()) if kind == "flow"
                           else (VARIABLE, self.curves()))
        for key in self._keys_now(filament, saved, self.hotend()):
            del saved[key]
        saved[result_key(filament, self.hotend())] = found
        self._save(variable, saved)
        self._note_failure(kind, filament, None)

    def _note_failure(self, kind, filament, name):
        """Save under NAME that KIND couldn't be measured, or without one
        that it was."""
        failures = self._failures()
        known = self._of(filament, failures)
        kinds = [each for each in (known["kinds"] if known else ())
                 if each != kind]
        if name is None and known is None:
            return
        for key in self._keys_now(filament, failures, self.hotend()):
            del failures[key]
        if name is not None:
            kinds.append(kind)
        if kinds:
            failures[result_key(filament, self.hotend())] = {
                "name": name or known["name"], "kinds": kinds}
        self._save(FAILED_VARIABLE, failures)

    def _measure(self, kind, temperature, purge=0.):
        """Measure KIND of the loaded filament and save it. (why it wasn't
        measured or None, whether it was stopped rather than failed)."""
        what, printing = KINDS[kind], self.epoch is not None
        filament, name = self.loaded()
        now = self.reactor.monotonic()
        limits = self.printer.lookup_object("toolhead").get_status(now)
        advance = self._status("extruder")["pressure_advance"]
        target = self._extruder().get_heater().get_temp(now)[1]
        self.limits = (
            "SET_VELOCITY_LIMIT ACCEL=%.3f MINIMUM_CRUISE_RATIO=%.3f"
            % (limits["max_accel"], limits["minimum_cruise_ratio"]))
        self.running, self.stopping, self.kind = True, False, kind
        self.progress, self.result, self.waste = 0., None, 0.
        self.steps = []
        problem, stopped = None, False
        self.gcode.run_script_from_command(
            "SAVE_GCODE_STATE NAME=vo_pressure_curve")
        try:
            found = self._run(temperature, self._measure_flow if kind == "flow"
                              else self._measure_curve, purge)
        except Stopped as reason:
            problem, stopped = "The measurement was stopped", True
            if str(reason):
                problem += ", because %s" % (reason,)
        except NotMeasured as error:
            problem = "The %s wasn't measured, because %s" % (what, error)
        except (self.printer.command_error, OSError) as error:
            problem = "The %s wasn't measured. %s" % (what, error)
        finally:
            self._end()
            self._finish(advance, target if printing else 0.)
            self.running, self.stage = False, ""
            self.following = "print over"
        self.result = {"filament": filament, "kind": kind, "problem": problem}
        if problem is not None:
            return problem, stopped
        saved = {"name": name, "temp": round(temperature),
                 "at": int(time.time())}
        if kind == "flow":
            flow, least = found
            saved.update(flow=flow, least=least, steps=self.steps)
            said = "Max flow for %s saved, %s%g mm3/s at %d C." % (
                name, "at least " if least else "", flow, saved["temp"])
        else:
            saved.update((key, found[key]) for key in (
                "highest", "flow", "extra", "points"))
            said = ("Pressure curve for %s saved, measured at %d C up to %g"
                    " mm3/s." % (name, saved["temp"], found["highest"]))
        self._keep(kind, filament, saved)
        self.progress = 1.
        self.gcode.respond_info(said)
        return None, False

    def _finish(self, advance, target):
        """Put back what the calibration changed, however it ended. A print's
        ends at the chute, where the load before it did."""
        if self.printer.is_shutdown():
            return
        self.stage = "finishing"
        wipe = ["VO_WIPE_NOZZLE_DROP"]
        if self.epoch is None:
            wipe.append("_VO_PARK_CLEAR_OF_CHUTE")
        elif self._cancelled():
            target = 0.
        for lines in (("M104 S%g" % target,), (self.limits,),
                      ("SET_PRESSURE_ADVANCE ADVANCE=%.6f" % advance,), wipe,
                      ("RESTORE_GCODE_STATE NAME=vo_pressure_curve",)):
            try:
                self.gcode.run_script_from_command("\n".join(lines))
            except self.printer.command_error:
                logging.exception("vo_pressure_curve: %s failed", lines[0])

    # ----------------------------------------------- a print's new filaments
    def _missing(self, filament):
        """What a print would measure of FILAMENT, an ID."""
        library = self.printer.lookup_object("vo_filament_library", None)
        found = library.by_id(filament) if library is not None else None
        # One Generic entry stands for spools of many brands
        if found is None \
                or result_key(filament, self.hotend()) in self.tried \
                or found["entry"].get("filament_vendor") == "Generic":
            return []
        failed = self._of(filament, self._failures())
        return [kind for kind in KINDS
                if self._result(kind, filament) is None
                and not (failed and kind in failed["kinds"])]

    def _measuring_on(self):
        return self.load_cell is not None and str(self._variables().get(
            SETTING)).strip().lower() in TRUE_WORDS

    def _find_new(self):
        variables, new = self._variables(), []
        if self._measuring_on() and self._testing() is None:
            for slot in range(EXTERNAL_SLOT + 1):
                filament = variables.get("filament_slot%d" % slot)
                if isinstance(filament, str) and self._missing(filament):
                    new.append(slot)
        self.new_slots = new

    def cmd_FIND(self, gcmd):
        self.measures = self._in_print()
        self._find_new()

    def _file_temperatures(self):
        """The print file's nozzle temperature and highest one, by tool."""
        if self.temperatures is None:
            names = "nozzle_temperature", "nozzle_temperature_range_high"
            handle = getattr(self.printer.lookup_object("virtual_sdcard", None),
                             "current_file", None)
            try:
                found = read_settings(handle.fileno(), names)
            except (AttributeError, OSError, ValueError):
                logging.exception("vo_pressure_curve: the print file's"
                                  " temperatures couldn't be read")
                found = {}
            self.temperatures = []
            for name in names:
                values = re.findall(r"[\d.]+", found.get(name, ""))
                try:
                    self.temperatures.append([float(each) for each in values])
                except ValueError:
                    self.temperatures.append([])
        return self.temperatures

    def cmd_NEW(self, gcmd):
        tool = gcmd.get_int("T", minval=0)
        filament = self.loaded()
        if self.measures and self._measuring_on() and filament is not None \
                and self._testing() is None and self._missing(filament[0]):
            self.gcode.run_script_from_command(
                "_VO_START_STAGE STAGE=measure_filament")
            self.measure_new(tool, usual=gcmd.get_float("TEMP", 0.))

    def measure_new(self, tool, previous=None, usual=0.):
        """Measure what is missing of the filament a print just loaded for
        TOOL, after PREVIOUS. Only a shutdown raises."""
        filament = self.loaded()
        if not self.measures or not self._measuring_on() or filament is None \
                or not self._in_print() or self._testing() is not None \
                or not self._status(TOOLHEAD_SENSOR).get("filament_detected"):
            return
        kinds = self._missing(filament[0])
        if not kinds:
            return

        def of(values, each):
            return values[each] if each is not None and each < len(values) \
                else 0.
        temps, highs = self._file_temperatures()
        temperature = of(temps, tool) or usual \
            or self._usual_temp(filament[0]) or 0.
        if not LOWEST_TEMP <= temperature <= HIGHEST_TEMP:
            logging.info("vo_pressure_curve: no temperature to measure %s at",
                         filament[1])
            return
        heater = self._extruder().get_heater()
        purge = min(heater.max_temp, max(
            temperature, of(highs, tool), of(highs, previous),
            heater.get_temp(self.reactor.monotonic())[1]))
        self.tried.add(result_key(filament[0], self.hotend()))
        self.gcode.respond_info(
            "Measuring the %s of %s before the print goes on, since this"
            " printer hasn't yet with this hotend." % (
                " and ".join(KINDS[kind] for kind in kinds), filament[1]))
        self.epoch = self.gcode.abort_epoch
        try:
            self._measure_each(kinds, filament, temperature, purge)
        except Exception:
            # What it left is put back by then, and the print goes on
            if self.printer.is_shutdown():
                raise
            logging.exception("vo_pressure_curve: measuring for the print"
                              " failed")
        finally:
            self.epoch = None
        try:
            self._find_new()
            if not self.held:
                self.cmd_FOLLOW(self.gcode.create_gcode_command(
                    "_VO_PRESSURE_CURVE_FOLLOW", "_VO_PRESSURE_CURVE_FOLLOW",
                    {}))
            self._hold_to_limit()
        except Exception:
            logging.exception("vo_pressure_curve: using what was measured"
                              " failed")

    def _measure_each(self, kinds, filament, temperature, purge):
        for kind in kinds:
            problem, stopped = self._measure(kind, temperature, purge)
            if self.printer.is_shutdown():
                raise self.printer.command_error(
                    problem or "Klipper shut down")
            if self._cancelled():
                return
            if problem is not None:
                self.gcode.respond_info(
                    "%s. The print goes on with the print file's values."
                    % (problem.rstrip("."),))
                if not stopped:
                    self._note_failure(kind, *filament)
            # Also a stop that came once this one was measured
            if stopped or self.stopping:
                return
            # The filament before is out of the nozzle now
            purge = 0.


def load_config(config):
    return PressureCurve(config)
