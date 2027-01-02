# What each QIDI Box flow did, for Valve Oil.
#
# A part of vo_box_motion, installed beside it as vo_box_flow_record.py. It
# imports nothing from vo_box_motion, which imports it. The flow engine, the
# slot rail, and the flows' parts call it as they run (openspec/specs/
# qidi-box-motion, "Every Box flow is recorded").
#
# One record is open at a time, the current flow's. FlowEngine.run opens it
# and the flow's end closes it, with its failed steps and retries in it.
# TOOL_CHANGE_START opens a print's filament change, which its flow joins and
# TOOL_CHANGE_END closes, so the slicer's purge is in it. A run to the hub
# and a stranded pull-back open their own. An eject that runs beside a print
# is recorded once it has ended (past()).
#
# A record is a JSON object:
# - v, id, kind (load, unload, eject, change, start, hub), slot, from_slot
#   (0-15, or 16 for the external spool), filaments by slot, print, start
#   (seconds since 1970), duration, result (done, recovered, failed, stopped,
#   klipper_stopped), error, lengths (the settings the flow used)
# - steps: name, t, d
# - moves: by (slot, extruder, both), slot, t, d, moved, and where it has
#   them asked, speed, sensor, and hit
# - sensors: name, t, on (filament there, or the buffer asking), slot for an
#   inlet; what each read at the start is at t 0
# - marks: name, t, and what goes with it: cut, purge, load_cell, recovery,
#   failed, retry, and measured (what, push or pull, and mm), which
#   vo_box_motion tunes the slot by
# Every t and d is in seconds, t from the flow's start, and moved is in mm,
# positive toward the toolhead.
#
# Nothing here may stop a flow. Every call from one is guarded: an error is
# logged, and the record it happened in is dropped. Klipper's API socket
# shuts Klipper down for a message it can't encode, so a record is encoded
# here first and sent as text.
#
# vo-services filaments follows vo_box_flows/follow and answers each record
# with vo_box_flows/stored. A record waits here until then, the newest
# WAITING of them.

import collections
import contextlib
import functools
import json
import logging
import os
import re
import time

VERSION = 1
FOLLOW, STORED = "vo_box_flows/follow", "vo_box_flows/stored"
WAITING = 50
# The most entries of a kind a record holds: a chattering sensor or a load
# that is retried all day stays small.
MOST = 300
EXTERNAL = 16
STRIKE_BEGIN, STRIKE_END = "vo_cold_cut:strike_begin", "vo_cold_cut:strike_end"
TOOLHEAD_SENSOR = "filament_switch_sensor filament_switch_sensor"
LENGTHS = ("fast_length", "park_length", "unload_extruder_length")


def _color(saved):
    """A saved color_slotN as #RRGGBB, the first of a spool with several. It
    is a list such as ['2F6BFF'], or a number of QIDI's own, which has none."""
    first = saved[0] if isinstance(saved, (list, tuple)) and saved else saved
    found = re.match(r"#?([0-9a-fA-F]{6})$", str(first).strip()) \
        if isinstance(first, str) else None
    return "#" + found.group(1).upper() if found else None


def _guarded(method):
    """METHOD, whose errors are logged and drop the open record instead of
    reaching the flow."""
    @functools.wraps(method)
    def guarded(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except Exception:
            logging.exception("vo_box_flow_record: %s failed; this flow "
                              "isn't recorded", method.__name__)
            self.current = None
            return None
    return guarded


class Record:
    def __init__(self, now, kind, wall=None):
        self.began = now
        self.data = {
            "v": VERSION, "id": os.urandom(8).hex(), "kind": kind,
            "slot": None, "from_slot": None, "filaments": {}, "print": None,
            "start": round(time.time() if wall is None else wall, 1),
            "duration": 0., "result": None, "error": None, "lengths": {},
            "steps": [], "moves": [], "sensors": [], "marks": []}
        # Whether a flow has joined it, runs in it, or failed in it for good.
        self.joined = self.running = self.broken = False
        # Whether its flow waits for the operator's filament.
        self.waiting = False
        self.seen = {}
        # The extruder's position once a change's filament has loaded.
        self.loaded_at = None

    def at(self, now):
        return round(max(0., now - self.began), 3)

    def add(self, kind, entry):
        entries = self.data[kind]
        if len(entries) < MOST:
            entries.append(entry)


class Recorder:
    def __init__(self, box):
        self.box = box
        self.printer = box.printer
        self.reactor = box.reactor
        self.current = None
        # Between TOOL_CHANGE_START and TOOL_CHANGE_END.
        self.change = False
        self.waiting = collections.deque(maxlen=WAITING)
        self.client = self.template = None
        self.struck_at = None
        webhooks = self.printer.lookup_object("webhooks", None)
        if webhooks is not None:
            webhooks.register_endpoint(FOLLOW, self._handle_follow)
            webhooks.register_endpoint(STORED, self._handle_stored)
        for sensor in ("inlet", "hub", "buffer"):
            box.motion.hardware.on(sensor, getattr(self, "_on_" + sensor))
        register = self.printer.register_event_handler
        register("klippy:ready", self._ready)
        register(STRIKE_BEGIN, self._strike_begin)
        register(STRIKE_END, self._strike_end)

    @_guarded
    def _ready(self):
        helper = getattr(self.printer.lookup_object(TOOLHEAD_SENSOR, None),
                         "runout_helper", None)
        noted = getattr(helper, "note_filament_present", None)
        if noted is None:
            return

        def note(eventtime, present, *args, **kwargs):
            self._sensor("toolhead", bool(present), eventtime)
            return noted(eventtime, present, *args, **kwargs)
        helper.note_filament_present = note

    def now(self):
        return self.reactor.monotonic()

    # ------------------------------------------------- opening and closing
    @_guarded
    def begin(self, kind, slot, from_slot=None):
        """A flow starts: in the open filament change that has none yet, or
        in a record of its own. An earlier flow still open was replaced."""
        record = self.current
        if record is not None and record.joined:
            self._close("stopped" if record.waiting else
                        "failed" if record.running or record.broken
                        else "done")
            record = None
        if record is None:
            record = self._open(kind)
        record.data["kind"] = kind
        record.joined = record.running = True
        data = record.data
        data["slot"], data["from_slot"] = slot, from_slot
        for number in (slot, from_slot):
            if number is not None:
                data["filaments"][str(number)] = self._filament(number)
        used = slot if slot is not None and slot != EXTERNAL else from_slot
        if used is not None and used in self.box.motion.hardware.slots:
            values = self.box.values(used)
            data["lengths"] = {key: values[key] for key in LENGTHS}

    def _open(self, kind):
        record = self.current = Record(self.now(), kind)
        stats = self.printer.lookup_object("print_stats", None)
        if self.box.engine.printing():
            record.data["print"] = getattr(stats, "filename", None) or None
        self._sample()
        return record

    @_guarded
    def prepare(self, kind):
        """Record what comes before a flow of KIND starts, unless the open
        change does."""
        if self.current is None:
            self._open(kind)

    @_guarded
    def begin_change(self):
        """TOOL_CHANGE_START."""
        self.end_change()
        self.change = True
        self._open("change")

    @_guarded
    def finished(self):
        """The flow's last step has run."""
        record = self.current
        if record is None:
            return
        self._end_step(record)
        record.running = False
        if self.change:
            record.loaded_at = (self.now(), self._extruded())
        else:
            self._close("done")

    @_guarded
    def end_change(self):
        """TOOL_CHANGE_END, or a print that starts or ends without one."""
        change, self.change = self.change, False
        record = self.current
        if not change or record is None:
            return
        if not record.joined:
            # Two tools on one slot, or the slot was loaded already.
            self.current = None
            return
        if record.running or record.broken:
            self._close("failed")
            return
        if record.loaded_at is not None:
            start, extruded = record.loaded_at
            purged = self._extruded() - extruded
            # The G-code runs ahead of the moves it queued.
            end = self._queued_until()
            if abs(purged) >= .1:
                self._move(record, "extruder", start, end, purged)
                record.add("marks", {"name": "purge", "t": record.at(start),
                                     "mm": round(purged, 1)})
            self._close("done", end)
            return
        self._close("done")

    @_guarded
    def end(self, result):
        """The flow was stopped, dropped, or, outside the engine, has run."""
        if self.current is not None:
            self._close(result)

    def _close(self, result, now=None):
        record, self.current = self.current, None
        now = self.now() if now is None else now
        self._end_step(record, now)
        failed = any(mark["name"] in ("failed", "recovery")
                     for mark in record.data["marks"])
        if result == "done" and failed:
            result = "recovered"
        elif result == "stopped" and record.data["error"]:
            # Given up after its error.
            result = "failed"
        self._finish(record, result, now)

    def _finish(self, record, result, now):
        data = record.data
        data["duration"], data["result"] = record.at(now), result
        if result in ("done", "recovered"):
            data["error"] = None
        # As text: an encoding error here only loses the record.
        text = json.dumps(data, separators=(",", ":"), allow_nan=False)
        self.waiting.append((data["id"], text))
        self._send(data["id"], text)

    # -------------------------------------------------------- in a flow
    @_guarded
    def step(self, name):
        record = self.current
        if record is None:
            return
        steps = record.data["steps"]
        if record.waiting and steps and steps[-1]["name"] == name:
            # The external spool's load asks for filament again every few
            # seconds, in one long step.
            steps[-1].pop("d", None)
        else:
            self._end_step(record)
            record.add("steps", {"name": name, "t": record.at(self.now())})
        record.running, record.waiting = True, False

    def _end_step(self, record, now=None):
        steps = record.data["steps"]
        if steps and "d" not in steps[-1]:
            now = self.now() if now is None else now
            steps[-1]["d"] = round(max(0., record.at(now) - steps[-1]["t"]),
                                   3)

    @_guarded
    def paused(self, step, error, waiting=False):
        """The flow paused at STEP, for ERROR or WAITING for filament."""
        record = self.current
        if record is None:
            return
        self._end_step(record)
        record.waiting = waiting
        if not waiting:
            self._error(record, error, step)

    @_guarded
    def failed(self, error):
        """Something outside a flow's steps failed: with none running, the
        open change can't end well."""
        record = self.current
        if record is not None and not record.running:
            record.joined = record.broken = True
            self._error(record, error)

    def _error(self, record, error, step=None):
        error = error or {}
        found = {"code": error.get("code"),
                 "message": str(error.get("message") or "")}
        record.data["error"] = dict(found, step=step)
        record.add("marks", dict(found, name="failed", step=step,
                                 t=record.at(self.now())))

    @_guarded
    def mark(self, name, **more):
        record = self.current
        if record is not None:
            record.add("marks", dict(more, name=name, t=record.at(self.now())))

    # ------------------------------------------------------------- moves
    @_guarded
    def moved(self, by, start, distance, slot=None, asked=None, speed=None,
              sensor=None, hit=None):
        """A move that began at START and has just ended."""
        record = self.current
        if record is None:
            return
        self._sample()
        self._move(record, by, start, self.now(), distance, slot, asked,
                   speed, sensor, hit)

    def _move(self, record, by, start, end, distance, slot=None, asked=None,
              speed=None, sensor=None, hit=None):
        entry = {"by": by, "slot": slot, "t": record.at(start),
                 "d": round(max(0., end - start), 3),
                 "moved": round(float(distance), 1)}
        for key, value in (("asked", asked), ("speed", speed)):
            if value is not None:
                entry[key] = round(float(value), 1)
        if sensor is not None:
            entry["sensor"], entry["hit"] = sensor, bool(hit)
        record.add("moves", entry)

    @contextlib.contextmanager
    def extruding(self, slot=None):
        """The extruder's moves in the block, with SLOT geared to it if
        given."""
        start, before = self.now(), self._position()
        try:
            yield
        finally:
            after = self._position()
            if None not in (before, after) and abs(after - before) >= .1:
                self.moved("extruder" if slot is None else "both", start,
                           after - before, slot=slot)

    @_guarded
    def _position(self):
        return self._extruded() if self.current is not None else None

    def _extruded(self):
        return float(self.printer.lookup_object("toolhead")
                     .get_position()[3])

    def _queued_until(self, print_time=None):
        """When the moves queued so far, or those up to PRINT_TIME, end."""
        now = self.now()
        if print_time is None:
            print_time = self.printer.lookup_object("toolhead").get_status(
                now).get("print_time")
        mcu = self.printer.lookup_object("mcu", None)
        if print_time is None or mcu is None:
            return now
        return now + max(0., print_time - mcu.estimated_print_time(now))

    @_guarded
    def _strike_begin(self):
        if self.current is not None:
            self.struck_at = (self.now(), self._extruded())

    @_guarded
    def _strike_end(self, print_time=None):
        struck, self.struck_at = self.struck_at, None
        record = self.current
        if record is None or struck is None:
            return
        start, extruded = struck
        end = self._queued_until(print_time)
        record.add("marks", {"name": "cut", "t": record.at(start),
                             "d": round(max(0., end - start), 3)})
        pulled = self._extruded() - extruded
        if abs(pulled) >= .1:
            self._move(record, "extruder", start, end, pulled)

    # ----------------------------------------------------------- sensors
    @_guarded
    def _on_inlet(self, slot, eventtime, state):
        self._sensor("inlet", not state, eventtime, slot)

    @_guarded
    def _on_hub(self, eventtime, state):
        self._sensor("hub", not state, eventtime)

    @_guarded
    def _on_buffer(self, eventtime, state):
        feed = self.box.feed
        self._sensor("buffer", int(state) == getattr(feed, "polarity", 1),
                     eventtime)

    @_guarded
    def _sensor(self, name, on, eventtime, slot=None):
        record = self.current
        if record is None or record.seen.get((name, slot)) == on:
            return
        record.seen[(name, slot)] = on
        entry = {"name": name, "t": record.at(eventtime), "on": on}
        if slot is not None:
            entry["slot"] = slot
        record.add("sensors", entry)

    def _sample(self):
        """What each sensor reads now, where that is known."""
        now, engine = self.now(), self.box.engine
        self._sensor("hub", engine.hub_filament(), now)
        self._sensor("toolhead", engine.toolhead_filament(), now)
        for slot, obj in self.box.motion.hardware.slots.items():
            state = getattr(obj, "r_endstop_state", None)
            if state is not None:
                self._sensor("inlet", not state, now, slot)

    # ---------------------------------------------------------- filament
    def _filament(self, slot):
        variables = self.box.engine.variables()
        found = str(variables.get("filament_slot%d" % (slot,), "")
                    or "").strip()
        library = self.printer.lookup_object("vo_filament_library", None)
        entry = library.by_id(found) if library is not None and found \
            else None
        return {"id": found or None, "name": (entry or {}).get("name"),
                "color": _color(variables.get("color_slot%d" % (slot,)))}

    # ------------------------------------------------- beside the engine
    @_guarded
    def past(self, kind, slot, start, moved, sensor, hit, error=None):
        """A flow that ran beside the print and has just ended: SLOT moved
        MOVED mm from START until SENSOR, if HIT, changed."""
        now = self.now()
        record = Record(start, kind, time.time() - max(0., now - start))
        data = record.data
        data["slot"] = slot
        data["filaments"][str(slot)] = self._filament(slot)
        data["print"] = getattr(self.printer.lookup_object(
            "print_stats", None), "filename", None) or None
        record.add("sensors", {"name": sensor, "t": 0., "on": True,
                               "slot": slot})
        self._move(record, "slot", start, now, moved, slot, sensor=sensor,
                   hit=hit)
        if hit:
            record.add("sensors", {"name": sensor, "t": record.at(now),
                                   "on": False, "slot": slot})
        if error is not None:
            self._error(record, {"message": error})
        self._finish(record, "done" if error is None else "failed", now)

    # ------------------------------------------------------- the service
    def _handle_follow(self, web_request):
        self.template = dict(web_request.get_dict("response_template", {}))
        self.client = web_request.get_client_connection()
        for number, text in list(self.waiting):
            self._send(number, text)
        web_request.send({"waiting": len(self.waiting)})

    def _handle_stored(self, web_request):
        number = web_request.get_str("id")
        self.waiting = collections.deque(
            (entry for entry in self.waiting if entry[0] != number),
            maxlen=WAITING)

    def _send(self, number, text):
        client = self.client
        if client is None:
            return
        if client.is_closed():
            self.client = None
            return
        client.send(dict(self.template,
                         params={"id": number, "record": text}))
