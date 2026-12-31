# Prints waiting for the build plate, added from Valve Oil UI or the VO screen
# before or during a print.
#
# An entry holds what the print dialog chooses for one print: the file, the
# number of copies, each tool's Box slot (16 is the external spool) with the
# filament that slot held, the bed mesh, and the polar cooler. The queue is
# saved (vo_print_queue), so it survives a Klipper restart and a power cut.
#
# Nothing here starts a print by itself. A print leaves its part on the bed,
# and nothing on the printer can tell that it was taken off. Only the
# vo_print_queue/start request does, which both UIs send when the operator
# answers that the plate is clear. It names the entry the operator saw. It
# starts the print as a schedule does (vo_print_starter), so vo_print_guard
# holds it to the rules every print start follows, and a refused start leaves
# the entry queued.
#
# moonraker-timelapse deletes the last print's frames when the next file is
# selected, also while ffmpeg makes the video from them, and the video takes
# memory a print may need. So a start waits while Moonraker says it is saving
# one (vo_moonraker_fixes.py, vo_print_queue/timelapse), and starts by itself
# once that ends, since the operator already said the plate is clear. With no
# word from Moonraker for SAVING_HEARD it no longer waits. vo_print_queue/wait
# with action=skip gives up the video and starts, and action=cancel stops
# waiting. The wait is kept in memory only, and any other print that starts
# ends it, since the plate isn't clear any more.
#
# Before a start each slot must still hold the filament it held when the print
# was queued: the filament, vendor, and color IDs QIDI saved for it, with
# filament at its inlet. Otherwise another slot with the same three takes its
# place, unless another of the print's filaments uses it. Without one the
# print doesn't start. What a runout does to a running print (vo_box_runout)
# doesn't matter here, so a print is never started in another color by itself.
#
# The UIs change the queue through vo_print_queue/change, not a G-code command,
# since a print start holds the G-code lock for minutes:
#
#   action=add     file, [slots, mesh_profile, polar_cooler, copies]
#   action=edit    id, any of slots, mesh_profile, polar_cooler, copies
#   action=move    id, to=<place, 0 first>
#   action=remove  id
#   action=more    copies, of the print that is running, first in the queue
#
#   action=set_aside  id, take, printer, name: one copy, for a paired printer
#   action=commit     take
#   action=give_back  take
#   action=drop       take
#
# slots is {"<tool>": <slot>, or null for one still to be chosen}. A start
# takes id, or a file with add's choices, which prints one copy and queues the
# rest first, or id=last for the print that started last, which takes nothing
# from the queue.
#
# Each entry prints one plate. A 3MF with several plates, as a slicer sends for
# all of them, is one print a plate: adding it adds them all, and when a print
# of one starts, from a slicer, Moonraker, or a start with its file, the other
# plates go first in the queue with the slots of their own filaments. An entry
# names its plate in `plateindex`, None for a file with one. A start or add
# with plateindex takes that plate alone, and so do id=last and action=more.
# The plates of a file that was sent again take the place of those it left in
# the queue, and one that is queued already isn't queued twice.
#
# A paired printer of the same model can take a copy (vo-services peers). It
# has the copy set aside here first, under a take ID it made up, and copies the
# file. It starts nothing before a commit was answered with ok, so until then
# the operator here can take the copy back (give_back) and be sure that it
# isn't printed there. It then has the copy dropped, or given back when its
# start failed. A copy set aside is saved with the queue, never starts here,
# and never comes back by itself. The four actions can be repeated, as an
# answer may be lost on the way.
#
# On the printer that takes one, vo_print_queue/start gets the file with `take`
# and `plate`, the word in the status when the operator said that the plate is
# clear. The word changes with every print that starts, so a start that comes
# after another print is refused. vo_print_queue/take tells what became of a
# take: "starting", "started", or "none". With end=true it also stops one that
# waits for the timelapse, and one that hasn't started never will, also when
# its start request is still on the way. So a copy that is given back is never
# printed here as well. The last take that started is saved before its start
# (vo_print_queue_take), so a restart doesn't lose it.
#
# Every print that starts is recorded with its choices, a slicer's included
# (vo_print_queue_last), for id=last and action=more. The record has the slots
# and filaments it started with, not one a runout went on to, so a print that
# began in red and ended in blue asks for red. When print start asks for a
# tool's slot, the answer is recorded.
#
# A file uploaded again since it was queued may use other filaments, so its
# slots have to be chosen again (edit), and one that was deleted can't start.
# Use QIDI Box turned on or off since then also changes where a print's
# filament comes from, so that asks too.
#
# The status reports the entries in order. Each has the slots it would start
# from now, `filaments`, what each held when it was queued, `missing`, the
# tools without their filament, `ran_out`, those of them whose spool ran out
# while a print printed from it, and `problem`:
# "file_missing", "file_changed", "box_on" or "box_off" (Use QIDI Box is now),
# or "". `next` is the first that can start. `last` is the recorded print in
# the same form, or None. `saving` is how far the timelapse is in percent, or
# None, `waiting` the id and file of the print that waits for it, or None, and
# `error` why that print then didn't start. `takes_over` has, for each slot
# with filament, the slots a print goes on to by itself when it runs out, in
# order, for the UIs to work out whether the filament is enough. `away` has the
# copies set aside, each with the printer that has it and its place among the
# entries.
#
# `ran_out` is for vo-services notify, which tells the operator about a spool
# that ran out and not about one they took out. Once the print goes on from
# another spool, nothing else says which it was. It is kept in memory until
# the filament is back or the entry is edited, so a Klipper restart, after
# which nothing is new, reports none.

import importlib.util
import logging
import os

VARIABLE = "vo_print_queue"
LAST_VARIABLE = "vo_print_queue_last"
TAKE_VARIABLE = "vo_print_queue_take"
LAST = "last"
EXTERNAL_SLOT = 16
MAX_ENTRIES = 50
MAX_COPIES = 100
MAX_TOOLS = 16
MAX_PLATE = 9999
# The takes that were ended without a start, of which a start may still come.
MAX_ENDED = 32
# Between looks at the queued files, seconds.
FILE_CHECK = 5.
RUNNING = ("printing", "paused", "extracting")
# Between looks for the tools a print's file names, which are read while the
# print starts. Longer than vo_box_spare_slots takes to see a new print.
RECORD_WAIT = 3.
# How long Moonraker's last word that it saves a timelapse holds, and how long
# it gets to end a video the operator gave up, seconds.
SAVING_HEARD = 60.
SKIP_WAIT = 15.
WAIT_CHECK = .5
PROBLEMS = {
    "file_missing": "%s was deleted.",
    "file_changed": "%s was uploaded again. Choose its slots.",
    "box_on": "Use QIDI Box is on now. Choose the slots for %s.",
    "box_off": "Use QIDI Box is off now. Turn it on, or choose the external"
               " spool for %s.",
}
# What QIDI saves for each slot's filament.
FILAMENT_KEYS = ("filament", "vendor", "color")
# A slot's filament for showing: its type, name, vendor, and color.
NO_FILAMENT = ("", "", "", "")


def _load(name):
    """A module that is vo_<name> on the printer and <name>.py here."""
    if __package__:
        return importlib.import_module("%s.vo_%s" % (__package__, name))
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        name + ".py")
    spec = importlib.util.spec_from_file_location("vo_" + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_starter = _load("print_starter")
_saves = _load("save_variables_fast")


def _is_int(value, low, high):
    return type(value) is int and low <= value <= high


def _saved_entry(value):
    """A saved entry, or None when it isn't one."""
    try:
        tools = {tool: {"slot": held["slot"],
                        "held": tuple(str(part) for part in held["held"]),
                        "filament": tuple(
                            str(part) for part in held["filament"])}
                 for tool, held in value["tools"].items()}
        entry = {"id": value["id"], "file": value["file"],
                 "size": value["size"], "mtime": value["mtime"],
                 "copies": value["copies"], "tools": tools,
                 "mesh_profile": value["mesh_profile"],
                 "polar_cooler": value["polar_cooler"],
                 # One saved by an earlier release has none.
                 "plateindex": value.get("plateindex")}
    except (KeyError, TypeError, AttributeError):
        return None
    if not isinstance(entry["id"], str) or not entry["id"] \
            or not isinstance(entry["file"], str) or not entry["file"] \
            or not _is_int(entry["copies"], 1, MAX_COPIES) \
            or not (entry["mesh_profile"] is None
                    or isinstance(entry["mesh_profile"], str)) \
            or entry["polar_cooler"] not in (None, 0, 1) \
            or not (entry["plateindex"] is None
                    or _is_int(entry["plateindex"], 1, MAX_PLATE)) \
            or not all(_is_int(tool, 0, MAX_TOOLS - 1)
                       and (held["slot"] is None
                            or _is_int(held["slot"], 0, EXTERNAL_SLOT))
                       and len(held["held"]) == len(FILAMENT_KEYS)
                       and len(held["filament"]) == len(NO_FILAMENT)
                       for tool, held in tools.items()):
        return None
    return entry


def _saved_away(value):
    """A copy set aside for another printer, or None when it isn't one."""
    entry = _saved_entry(value)
    away = value.get("away") if entry is not None else None
    if not isinstance(away, dict) \
            or not all(isinstance(away.get(key), str) and away[key]
                       for key in ("take", "printer")) \
            or not isinstance(away.get("name"), str) \
            or not (away.get("before") is None
                    or isinstance(away["before"], str)) \
            or not _is_int(away.get("place"), 0, 2 * MAX_ENTRIES):
        return None
    return dict(entry, copies=1, away={key: away.get(key) for key in (
        "take", "printer", "name", "before", "place")})


class PrintQueue:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.starter = _starter.PrintStarter(self.printer)
        self.entries = []
        # The copies set aside for paired printers, entries with `away`.
        self.away = []
        # Changes with every print that starts, for a start that is confirmed
        # a while before.
        self.plate = os.urandom(4).hex()
        # The take whose start is being handled, and those that were ended.
        self.taking = None
        self.ended = []
        # The print that started last, as an entry, and while a print runs
        # what it started with, for the tools its file turns out to use.
        self.last = None
        self.started = None
        # The file this module asked Klipper to print, until it does: what else
        # it has is queued already. And the entries of the other plates of the
        # print that runs.
        self.asked = None
        self.siblings = ()
        # vo-actor: a print that starts; only saves what it started with, once
        # its file's tools are read, and stops when the print ends.
        self.timer = self.reactor.register_timer(self._record)
        # The timelapse being saved: percent, and when that was last heard.
        self.saving = None
        # The confirmed print that waits for it: its id, its entries, one for
        # each plate, when it isn't in the queue, and when a video that was given up is no longer
        # waited for.
        self.waiting = None
        self.error = ""
        # While this module's own start runs.
        self.starting = False
        # File -> (size, time), or None without the file, and when it was read.
        self.files = {}
        self.files_read = None
        # The last status, and what it was worked out from.
        self.status_key = None
        self.status = {"entries": [], "away": [], "next": None, "last": None,
                       "takes_over": {}}
        # Entry ID -> its tools whose spool ran out during a print, as text.
        self.ran_out = {}
        webhooks = self.printer.lookup_object("webhooks")
        webhooks.register_endpoint("vo_print_queue/change",
                                   self._handle_change)
        webhooks.register_endpoint("vo_print_queue/start", self._handle_start)
        webhooks.register_endpoint("vo_print_queue/wait", self._handle_wait)
        webhooks.register_endpoint("vo_print_queue/take", self._handle_take)
        webhooks.register_endpoint("vo_print_queue/timelapse",
                                   self._handle_timelapse)
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.register_event_handler(
            "print_stats:printer_stats_changed", self._print_state)
        self.printer.register_event_handler(
            "vo_box_runout_continue:start_slot", self._start_slot)

    def _ready(self):
        self.last = _saved_entry(self._saved(LAST_VARIABLE))
        saved = self._saved(VARIABLE)
        saved = saved if isinstance(saved, list) else []
        # One that is set aside and can't be read doesn't become a queued one,
        # since another printer may print it.
        aside = [isinstance(value, dict) and "away" in value
                 for value in saved]
        self.entries = [entry for entry in (
            _saved_entry(value) for value, away in zip(saved, aside)
            if not away) if entry is not None]
        self.away = [entry for entry in (
            _saved_away(value) for value, away in zip(saved, aside)
            if away) if entry is not None]
        if len(self.entries) + len(self.away) != len(saved):
            logging.info("vo_print_queue: left out unreadable entries of %r",
                         saved)

    # ------------------------------------------------------------- state
    def _variables(self):
        return getattr(self.printer.lookup_object("save_variables", None),
                       "allVariables", None) or {}

    def _saved(self, name):
        return _saves.with_percent(self._variables().get(name))

    def _save(self, name, value):
        save_vars = self.printer.lookup_object("save_variables", None)
        if save_vars is not None:
            save_vars.cmd_SAVE_VARIABLE(self.gcode.create_gcode_command(
                "SAVE_VARIABLE", "SAVE_VARIABLE",
                {"VARIABLE": name,
                 "VALUE": repr(_saves.without_percent(value))}))

    def _replace(self, entries, away=None):
        """Save the queue as `entries`, which it then is, and what is set aside
        as `away`. Both are one variable, so a power cut never leaves a copy
        in both or in neither. Nothing changes when saving fails, so what the
        UIs show is what a restart brings back."""
        away = self.away if away is None else away
        self._save(VARIABLE, entries + away)
        self.entries = entries
        self.away = away
        self.files_read = None

    def _state(self):
        print_stats = self.printer.lookup_object("print_stats", None)
        return None if print_stats is None else print_stats.get_status(
            self.reactor.monotonic()).get("state")

    def _index(self, entry_id):
        for index, entry in enumerate(self.entries):
            if entry["id"] == entry_id:
                return index
        raise self.printer.command_error(
            "That print is no longer in the queue.")

    def _stamp(self, filename):
        """The file's size and time, or None without the file."""
        try:
            path = self.starter.source(filename)
            info = os.stat(path)
        except OSError:
            return None
        return (info.st_size, info.st_mtime_ns) if os.path.isfile(path) \
            else None

    def _problem(self, entry, stamp):
        if stamp is None:
            return "file_missing"
        if stamp != (entry["size"], entry["mtime"]):
            return "file_changed"
        box_on = self._box_on()
        if not entry["tools"]:
            return "box_on" if box_on else ""
        return "" if box_on or all(
            held["slot"] == EXTERNAL_SLOT
            for held in entry["tools"].values()) else "box_off"

    # --------------------------------------------------------- filaments
    def _box_on(self):
        """Whether a print started now can use the Box: Use QIDI Box as the
        operator left it, not as the last print's external spool or runout
        did, which print start puts back."""
        box = self.printer.lookup_object("vo_box_runout_continue", None)
        if box is None or not box.box_count():
            return False
        variables = self._variables()

        def on(name):
            return str(variables.get(name, 0)).strip() in ("1", "True")
        if on("enable_box"):
            return not on("vo_box_on_for_runout")
        return on("vo_box_off_for_external_tool")

    def _held(self, slot):
        """The IDs QIDI saved for the slot's filament, vendor, and color."""
        variables = self._variables()
        return tuple(str(variables.get("%s_slot%d" % (key, slot), ""))
                     for key in FILAMENT_KEYS)

    def _tool(self, slot, resolved=None):
        """What an entry keeps for a tool that prints from `slot`, None for
        one still to be chosen. `resolved` is vo_box_runout_continue's, read
        once for several tools."""
        if slot is None:
            return {"slot": None, "held": ("",) * len(FILAMENT_KEYS),
                    "filament": NO_FILAMENT}
        box = self.printer.lookup_object("vo_box_runout_continue", None)
        return {"slot": slot, "held": self._held(slot),
                "filament": NO_FILAMENT if box is None else tuple(
                    box.filament(slot, self.reactor.monotonic(), resolved))}

    def _loaded(self):
        """{slot: its filament's IDs} for the Box slots with filament."""
        box = self.printer.lookup_object("vo_box_runout_continue", None)
        if box is None:
            return {}
        tangled = box.tangled()
        return {slot: self._held(slot) for slot in range(box.box_count() * 4)
                if slot not in tangled and box.loadable(slot)
                and box.inlet_filament(slot)}

    def _slots(self, entry, loaded):
        """({tool: the slot it prints from now}, the tools without one)."""
        tools = entry["tools"]
        now, missing = {}, []
        for tool, saved in tools.items():
            slot = saved["slot"]
            if slot is None:
                missing.append(tool)
            elif (self._held(slot) if slot == EXTERNAL_SLOT
                  else loaded.get(slot)) == saved["held"]:
                now[tool] = slot
        # Slots its filaments are still in, then those given out here. Tools
        # that shared a slot go on sharing one.
        used = set(now.values())
        moved = {}
        for tool, saved in sorted(tools.items()):
            slot = saved["slot"]
            if slot is None or tool in now:
                continue
            if slot not in moved:
                same = [other for other, held in sorted(loaded.items())
                        if held == saved["held"] and other not in used]
                known = slot != EXTERNAL_SLOT and all(
                    part not in ("", "0", "None") for part in (saved["held"][0],
                                                       saved["held"][2]))
                moved[slot] = same[0] if same and known else None
                used.add(moved[slot])
            if moved[slot] is None:
                missing.append(tool)
            else:
                now[tool] = moved[slot]
        return now, sorted(missing)

    # ------------------------------------------------------------ status
    def get_status(self, eventtime):
        shown = self.entries + ([self.last] if self.last else [])
        if self.files_read is None or eventtime >= self.files_read + FILE_CHECK:
            self.files = {name: self._stamp(name) for name in
                          {entry["file"] for entry in shown}}
            self.files_read = eventtime
        loaded = self._loaded()
        # Klipper asks several times a second, so the entries are worked out
        # again only when the queue, a file, or a slot's filament changed. The
        # list and the last print are replaced on each change, so `is` tells a
        # new one.
        box = self.printer.lookup_object("vo_box_runout_continue", None)
        key = (loaded, self._held(EXTERNAL_SLOT), self.files, self._box_on(),
               None if box is None else (
                   box.mode(), box.orders(), box.moving(eventtime)))
        if self.status_key is None or self.status_key[0] is not self.entries \
                or self.status_key[1] is not self.last \
                or self.status_key[3] is not self.away \
                or self.status_key[2] != key:
            if self.status_key is not None:
                self._note_runout(self.status_key[2][0], loaded)
            self.status_key = (self.entries, self.last, key, self.away)
            entries = [self._entry_status(entry, loaded)
                       for entry in self.entries]
            self.ran_out = {entry["id"]: set(entry["ran_out"])
                            for entry in entries if entry["ran_out"]}
            ready = [entry["id"] for entry in entries
                     if not entry["problem"] and not entry["missing"]]
            self.status = {"entries": entries,
                           "away": [self._away_status(entry)
                                    for entry in self.away],
                           "next": ready[0] if ready else None,
                           "last": self._entry_status(self.last, loaded)
                           if self.last else None}
            # Last, since a runout looks at the queue's slots above.
            self.status["takes_over"] = {} if box is None or not loaded else {
                str(slot): slots for slot, slots in box.takes_over(
                    sorted(loaded), eventtime,
                    self._used_slots(entries)).items()}
        waiting = self.waiting
        return dict(self.status, error=self.error, plate=self.plate,
                    saving=(self.saving[0] if self._saving(eventtime)
                            else None),
            waiting=None if waiting is None else {
                "id": waiting["id"], "file": waiting["file"],
                "plateindex": waiting["plateindex"]})

    def _note_runout(self, before, loaded):
        """Mark the queued prints that lost a filament because the spool that
        prints ran out. A slot that prints can't be ejected, so its inlet
        clears only at the end of its spool, a while before the print goes on
        to another slot."""
        slot = next((slot for slot in before if slot not in loaded
                     and str(self._variables().get("last_load_slot"))
                     == "slot%d" % (slot,)), None)
        if slot is None or self._state() != "printing" \
                or self.printer.lookup_object(
                    "vo_box_runout_continue").inlet_filament(slot) \
                is not False:
            return
        for entry in self.entries:
            was = self._slots(entry, before)[0]
            ran = {str(tool) for tool in self._slots(entry, loaded)[1]
                   if was.get(tool) == slot}
            if ran:
                self.ran_out.setdefault(entry["id"], set()).update(ran)

    def _entry_status(self, entry, loaded):
        now, missing = self._slots(entry, loaded)
        ran_out = self.ran_out.get(entry["id"], ())
        return {"id": entry["id"], "file": entry["file"],
                "copies": entry["copies"],
                "slots": {str(tool): now.get(tool, saved["slot"])
                          for tool, saved in entry["tools"].items()},
                "missing": [str(tool) for tool in missing],
                "ran_out": [str(tool) for tool in missing
                            if str(tool) in ran_out],
                "filaments": self._filaments(entry),
                "problem": self._problem(entry, self.files.get(entry["file"])),
                "mesh_profile": entry["mesh_profile"],
                "polar_cooler": entry["polar_cooler"],
                "plateindex": entry["plateindex"]}

    def _filaments(self, entry):
        return {str(tool): dict(zip(
            ("type", "name", "vendor", "color"), saved["filament"]))
                for tool, saved in entry["tools"].items()}

    def _away_status(self, entry):
        away = entry["away"]
        return {"take": away["take"], "id": entry["id"], "file": entry["file"],
                "printer": away["printer"], "name": away["name"],
                "place": self._place(entry),
                "plateindex": entry["plateindex"],
                "filaments": self._filaments(entry)}

    def _place(self, entry):
        """Where a copy set aside belongs among the entries: after its other
        copies, else before the print it was before."""
        ids = [other["id"] for other in self.entries]
        if entry["id"] in ids:
            return ids.index(entry["id"]) + 1
        if entry["away"]["before"] in ids:
            return ids.index(entry["away"]["before"])
        return min(entry["away"]["place"], len(ids))

    # -------------------------------------------------- the running print
    def _print_state(self, old, new):
        if new in ("printing", "extracting") and old not in RUNNING:
            self.error = ""
            self.plate = os.urandom(4).hex()
            if not self.starting:
                self.waiting = None
        if new == "printing" and old not in ("printing", "paused"):
            try:
                self._note_start()
            except Exception:
                # Print start goes on, and this print isn't offered again.
                logging.exception("vo_print_queue: noting the print's start")
        elif new not in RUNNING:
            self.started = None
            self.reactor.update_timer(self.timer, self.reactor.NEVER)

    def _note_start(self):
        self.started = None
        self.siblings = ()
        now = self.reactor.monotonic()
        print_stats = self.printer.lookup_object("print_stats").get_status(now)
        filename = (print_stats.get("filename") or "").lstrip("/")
        own, self.asked = self.asked == filename, None
        stamp = self._stamp(filename) if filename else None
        if stamp is None:
            # QIDI's power-loss resume prints its copy outside the G-code
            # folder. It is the same print, so what that started with stays.
            if self.last is None or os.path.basename(filename) \
                    != os.path.basename(self.last["file"]):
                self._set_last(None)
            return
        choice = self.printer.lookup_object("vo_print_choice", None)
        choice = {} if choice is None else choice.get_status(now)
        tools = {}
        box = self.printer.lookup_object("vo_box_runout_continue", None)
        if self._box_on():
            for tool in range(MAX_TOOLS):
                slot = box.tool_slot(tool)
                # Print start prints a tool on no connected Box from the
                # external spool, or asks for its slot.
                if slot >= box.box_count() * 4:
                    slot = EXTERNAL_SLOT
                tools[tool] = self._tool(slot)
        self.started = {
            "id": LAST, "file": filename, "size": stamp[0],
            "mtime": stamp[1], "copies": 1, "tools": tools,
            "mesh_profile": choice.get("mesh_profile"),
            "polar_cooler": choice.get("polar_cooler"), "plateindex": None}
        plates = _starter.plates(self.starter.source(filename))
        index = str(print_stats.get("plateindex"))
        if index in [str(other) for other, _ in plates]:
            self.started["plateindex"] = int(index)
            if not own:
                self._queue_others(plates)
        self._set_last(None if tools else self.started)
        if tools:
            self.reactor.update_timer(self.timer, now + RECORD_WAIT)

    # ------------------------------------------- a file's other plates
    def _on_plate(self, entry, index, tools):
        """`entry` for one plate, with the slots of the tools it uses."""
        slots = entry["tools"]
        if slots and tools:
            slots = {tool: slots.get(tool) or self._tool(None)
                     for tool in tools}
        return dict(entry, plateindex=index, tools=slots)

    def _split(self, entry):
        """An entry for each plate of the entry's file, the first in its
        place, or the entry alone when it names its plate or has just one."""
        if entry["plateindex"] is not None:
            return [entry]
        plates = _starter.plates(self.starter.source(entry["file"]))
        return [dict(self._on_plate(entry, index, tools),
                     id="%s-%d" % (entry["id"], index) if place
                     else entry["id"])
                for place, (index, tools) in enumerate(plates)] or [entry]

    def _with_plates(self, plates):
        """The queue with these prints of one file's plates first. Past
        MAX_ENTRIES too, since nobody may be there to make room."""
        entries, new = [], []
        for entry in self.entries:
            if entry["file"] != plates[0]["file"] \
                    or entry["plateindex"] is None \
                    or (entry["size"], entry["mtime"]) \
                    == (plates[0]["size"], plates[0]["mtime"]):
                entries.append(entry)
        for plate in plates:
            at = next((at for at, entry in enumerate(entries)
                       if entry["file"] == plate["file"]
                       and entry["plateindex"] == plate["plateindex"]), None)
            if at is None:
                new.append(plate)
            else:
                entries[at] = dict(entries[at], copies=max(
                    entries[at]["copies"], plate["copies"]))
        return new + entries

    def _queue_others(self, plates):
        """Queue the other plates of the print that started."""
        try:
            entry_id = os.urandom(4).hex()
            others = [dict(self._on_plate(self.started, index, tools),
                           id="%s-%d" % (entry_id, index))
                      for index, tools in plates
                      if index != self.started["plateindex"]]
            self._replace(self._with_plates(others))
            self.siblings = tuple(entry["id"] for entry in others)
            logging.info("vo_print_queue: queued the other plates of %s",
                         self.started["file"])
        except Exception:
            # The print goes on.
            logging.exception("vo_print_queue: queueing the other plates")

    def _set_last(self, entry):
        if entry != self.last:
            self._save(LAST_VARIABLE, entry)
            self.last = entry
            self.files_read = None

    def _record(self, eventtime):
        """Record the running print once its file's tools are known. A file
        that names none isn't offered again, since nothing says which slots
        would have to be checked."""
        spare = self.printer.lookup_object("vo_box_spare_slots", None)
        if self.started is None or spare is None:
            return self.reactor.NEVER
        used = spare.get_status(eventtime).get("print_tools")
        if used is None:
            return eventtime + RECORD_WAIT
        tools = {tool: held for tool, held in self.started["tools"].items()
                 if tool in used}
        try:
            self._set_last(dict(self.started, tools=tools) if tools else None)
        except Exception:
            logging.exception("vo_print_queue: saving the running print")
        return self.reactor.NEVER

    def _start_slot(self, tool, slot):
        """Print start asked for the tool's slot, and got this one."""
        try:
            self._note_slot(tool, slot)
        except Exception:
            # Print start goes on with the slot all the same.
            logging.exception("vo_print_queue: noting T%d's slot", tool)

    def _note_slot(self, tool, slot):
        if self.started is None or tool not in self.started["tools"]:
            return
        held = self._tool(slot)
        self.started["tools"][tool] = held
        if any(entry["id"] in self.siblings and tool in entry["tools"]
               for entry in self.entries):
            # The file's other plates wait for the same filament.
            self._replace([
                dict(entry, tools={**entry["tools"], tool: held})
                if entry["id"] in self.siblings and tool in entry["tools"]
                else entry for entry in self.entries])
        if self.last is not None and tool in self.last["tools"]:
            tools = dict(self.last["tools"])
            tools[tool] = held
            self._set_last(dict(self.last, tools=tools))

    # ------------------------------------------------- for other modules
    def slots_in_use(self, eventtime):
        """The Box slots queued prints would start from now. A runout leaves
        them for those prints when another slot is as good."""
        return self._used_slots(self.get_status(eventtime)["entries"])

    @staticmethod
    def _used_slots(entries):
        return {slot for entry in entries
                for tool, slot in entry["slots"].items()
                if tool not in entry["missing"]}

    def entry(self, filename, slots, mesh, polar):
        """An entry for the file with {tool: slot}, holding what the file and
        the slots are now."""
        size, mtime = self._stamp(filename) or (0, 0)
        box = self.printer.lookup_object("vo_box_runout_continue", None)
        resolved = box.resolved(self.reactor.monotonic()) \
            if box is not None and slots else None
        return {"id": os.urandom(4).hex(), "file": filename, "size": size,
                "mtime": mtime, "copies": 1,
                "tools": {tool: self._tool(slot, resolved)
                          for tool, slot in slots.items()},
                "mesh_profile": mesh, "polar_cooler": polar,
                "plateindex": None}

    def put_first(self, value):
        """Put a saved entry first, for each plate of its file, past
        MAX_ENTRIES too, since nobody may be there to make room."""
        entry = _saved_entry(value)
        if entry is None:
            raise ValueError("not a queued print: %r" % (value,))
        new = self._split(entry)
        ids = [plate["id"] for plate in new]
        self._replace(new + [other for other in self.entries
                             if other["id"] not in ids])

    # ----------------------------------------------------------- changes
    def _choices(self, web_request, entry):
        """`entry` with the request's choices in place of its own."""
        error = web_request.error
        entry = dict(entry)
        copies = web_request.get("copies", entry["copies"])
        if not _is_int(copies, 1, MAX_COPIES):
            raise error("Copies go from 1 to %d." % (MAX_COPIES,))
        entry["copies"] = copies
        entry["mesh_profile"] = mesh = web_request.get(
            "mesh_profile", entry["mesh_profile"])
        entry["polar_cooler"] = polar = web_request.get(
            "polar_cooler", entry["polar_cooler"])
        if not (mesh is None or isinstance(mesh, str)) \
                or not (polar is None or _is_int(polar, 0, 1)):
            raise error("mesh_profile is a name and polar_cooler 0 or 1.")
        choice = self.printer.lookup_object("vo_print_choice", None)
        if choice is not None:
            choice.check(self.reactor.monotonic(), mesh, polar, error)
        slots = web_request.get("slots", None)
        if slots is None and entry["size"] is not None:
            return entry
        tools = {}
        if not isinstance(slots or {}, dict):
            raise error("slots names a slot for each tool.")
        for tool, slot in (slots or {}).items():
            if not str(tool).isdigit() or int(tool) >= MAX_TOOLS \
                    or not (slot is None or _is_int(slot, 0, EXTERNAL_SLOT)):
                raise error("slots names a slot for each tool.")
            tools[int(tool)] = self._tool(slot)
        # Chosen for the file as it is now.
        stamp = self._stamp(entry["file"])
        if stamp is None:
            raise error("No file named %s." % (entry["file"],))
        entry["size"], entry["mtime"] = stamp
        entry["tools"] = tools
        return entry

    def _new(self, web_request):
        filename = web_request.get("file")
        if not isinstance(filename, str):
            raise web_request.error("file is a G-code file's path.")
        filename = os.path.normpath(filename.lstrip("/"))
        if filename.split("/")[0] in ("", ".", ".."):
            raise web_request.error("file is a G-code file's path.")
        plate = web_request.get("plateindex", None)
        if not (plate is None or _is_int(plate, 1, MAX_PLATE)):
            raise web_request.error("plateindex is a plate's number.")
        return self._choices(web_request, {
            "id": os.urandom(4).hex(), "file": filename, "size": None,
            "mtime": None, "copies": 1, "tools": {}, "mesh_profile": None,
            "polar_cooler": None, "plateindex": plate})

    def _handle_change(self, web_request):
        action = web_request.get("action")
        if action in ("set_aside", "commit", "give_back", "drop"):
            self._change_away(web_request, action)
            return
        entries = list(self.entries)
        if action == "add":
            new = self._split(self._new(web_request))
            if len(entries) + len(new) > MAX_ENTRIES:
                raise web_request.error(
                    "The queue holds %d prints." % (MAX_ENTRIES,))
            entry = new[0]
            entries.extend(new)
        elif action in ("edit", "move", "remove"):
            index = self._index(web_request.get("id"))
            entry = entries.pop(index)
            if action == "edit":
                stamp = entry["size"], entry["mtime"]
                entry = self._choices(web_request, entry)
                if stamp != (entry["size"], entry["mtime"]):
                    # The file sent since may not have its plate.
                    plates = [plate for plate, _ in _starter.plates(
                        self.starter.source(entry["file"]))]
                    if entry["plateindex"] not in plates:
                        entry["plateindex"] = plates[0] if plates else None
                entries.insert(index, entry)
            elif action == "move":
                to = web_request.get("to")
                if not _is_int(to, 0, MAX_ENTRIES):
                    raise web_request.error("to is a place in the queue.")
                entries.insert(to, entry)
        elif action == "more":
            entry = self._more(web_request, entries)
        else:
            raise web_request.error(
                "action is add, edit, move, remove, or more.")
        self._replace(entries)
        if action == "edit":
            self.ran_out.pop(entry["id"], None)
        logging.info("vo_print_queue: %s %s", action, entry["file"])
        web_request.send({"id": entry["id"]})

    def _more(self, web_request, entries):
        """Copies of the running print put first in `entries`, with those of
        it that already are."""
        if self._state() not in RUNNING or self.last is None:
            raise web_request.error("No print is running to print more of.")
        copies = web_request.get("copies")
        first = entries[0] if entries else None
        same = first is not None and all(
            first[key] == self.last[key] for key in (
                "file", "size", "mtime", "tools", "mesh_profile",
                "polar_cooler", "plateindex"))
        most = MAX_COPIES - (first["copies"] if same else 0)
        if not _is_int(copies, 1, most):
            raise web_request.error("The queue holds up to %d copies of a"
                                    " print." % (MAX_COPIES,))
        if same:
            entries[0] = dict(first, copies=first["copies"] + copies)
            return entries[0]
        if len(entries) >= MAX_ENTRIES:
            raise web_request.error(
                "The queue holds %d prints." % (MAX_ENTRIES,))
        entries.insert(0, dict(self.last, id=os.urandom(4).hex(),
                               copies=copies))
        return entries[0]

    # --------------------------------------------------- paired printers
    def _take_id(self, web_request):
        take = web_request.get("take")
        if not isinstance(take, str) or not take:
            raise web_request.error("take is an ID.")
        return take

    def _change_away(self, web_request, action):
        """Answers ok, or why not: "taken" for a copy that isn't there to be
        set aside, "changed" for one without its file, and "taken_back"."""
        take = self._take_id(web_request)
        found = next((entry for entry in self.away
                      if entry["away"]["take"] == take), None)
        if action == "set_aside" and found is None:
            found = self._set_aside(web_request, take)
            if isinstance(found, str):
                web_request.send({"ok": False, "reason": found})
                return
        elif action == "commit" and found is None:
            web_request.send({"ok": False, "reason": "taken_back"})
            return
        elif action in ("give_back", "drop") and found is not None:
            entries = list(self.entries)
            if action == "give_back":
                self._put_back(entries, found)
            self._replace(entries, [entry for entry in self.away
                                    if entry is not found])
        if action != "commit" and found is not None:
            logging.info("vo_print_queue: %s %s, take %s", action,
                         found["file"], take)
        web_request.send({"ok": True} if action != "set_aside" else {
            "ok": True, "file": found["file"], "size": found["size"],
            "mtime": found["mtime"], "plateindex": found["plateindex"]})

    def _set_aside(self, web_request, take):
        printer, name = web_request.get("printer"), web_request.get("name")
        if not isinstance(printer, str) or not printer \
                or not isinstance(name, str):
            raise web_request.error("printer and name are the other printer's.")
        entry_id = web_request.get("id")
        index = next((index for index, entry in enumerate(self.entries)
                      if entry["id"] == entry_id), None)
        if index is None:
            return "taken"
        entry = self.entries[index]
        # The operator here cleared the plate for it, and it waits for the
        # timelapse.
        if self.waiting is not None and self.waiting["id"] == entry_id \
                and entry["copies"] == 1:
            return "taken"
        if self._stamp(entry["file"]) != (entry["size"], entry["mtime"]):
            return "changed"
        if len(self.away) >= MAX_ENTRIES:
            return "taken"
        entries = list(self.entries)
        if entry["copies"] > 1:
            entries[index] = dict(entry, copies=entry["copies"] - 1)
        else:
            del entries[index]
        before = self.entries[index + 1]["id"] \
            if index + 1 < len(self.entries) else None
        aside = dict(entry, copies=1, away={
            "take": take, "printer": printer, "name": name, "before": before,
            "place": index})
        self._replace(entries, self.away + [aside])
        return aside

    def _put_back(self, entries, entry):
        index = self._place(entry)
        back = {key: value for key, value in entry.items() if key != "away"}
        same = next((at for at, other in enumerate(entries)
                     if other["id"] == entry["id"]), None)
        if same is None:
            entries.insert(index, back)
            return
        # Edited since, or full: a copy of its own.
        other = entries[same]
        if other["copies"] < MAX_COPIES and dict(other, copies=1) == back:
            entries[same] = dict(other, copies=other["copies"] + 1)
        else:
            entries.insert(index, dict(back, id=os.urandom(4).hex()))

    def _handle_take(self, web_request):
        take = self._take_id(web_request)
        waiting = self.waiting
        waits = waiting is not None and waiting["take"] == take
        end = web_request.get("end", False)
        if end and waits:
            self.waiting = None
            waits = False
        if waits or self.taking == take:
            state = "starting"
        elif self._saved(TAKE_VARIABLE) == take:
            state = "started"
        else:
            state = "none"
            if end and take not in self.ended:
                self.ended = (self.ended + [take])[-MAX_ENDED:]
        web_request.send({"state": state, "error": self.error})

    # --------------------------------------------------------- timelapse
    def _saving(self, eventtime):
        return self.saving is not None \
            and eventtime < self.saving[1] + SAVING_HEARD

    def _handle_timelapse(self, web_request):
        """Moonraker's word on the timelapse: its percent, or None when it
        has ended."""
        progress = web_request.get("progress")
        if progress is not None and not _is_int(progress, 0, 100):
            raise web_request.error("progress is a percentage or null.")
        self.saving = None if progress is None else (
            progress, self.reactor.monotonic())
        web_request.send({})

    def _handle_wait(self, web_request):
        action = web_request.get("action")
        if action not in ("skip", "cancel"):
            raise web_request.error("action is skip or cancel.")
        if self.waiting is None:
            raise web_request.error("No print is waiting for a timelapse.")
        if action == "cancel":
            self.waiting = None
        elif self.waiting["until"] is None:
            self.waiting["until"] = self.reactor.monotonic() + SKIP_WAIT
            try:
                self.printer.lookup_object("webhooks").call_remote_method(
                    "vo_timelapse_stop")
            except self.printer.command_error as e:
                # Moonraker is gone, and its video with it.
                logging.info("vo_print_queue: %s", e)
                self.saving = None
        web_request.send({})

    def _wait(self, eventtime, waiting):
        if self.waiting is waiting and self._saving(eventtime) \
                and (waiting["until"] is None or eventtime < waiting["until"]):
            return eventtime + WAIT_CHECK
        self.reactor.unregister_timer(waiting["timer"])
        if self.waiting is not waiting:
            return self.reactor.NEVER
        self.taking = waiting["take"]
        try:
            self._confirmed(waiting["id"], waiting["entry"], waiting,
                            waiting["take"])
        except Exception as e:
            logging.info("vo_print_queue: %s didn't start after the"
                         " timelapse: %s", waiting["file"], e)
            if self.waiting is waiting:
                self.waiting = None
                self.error = str(e)
        finally:
            self.taking = None
        return self.reactor.NEVER

    # ------------------------------------------------------------- start
    def _handle_start(self, web_request):
        take = web_request.get("take", None)
        if take is None:
            self._answer_start(web_request, None)
            return
        take = self._take_id(web_request)
        if self.taking is not None:
            raise web_request.error("Another print is starting.")
        if take in self.ended or self._saved(TAKE_VARIABLE) == take:
            raise web_request.error("This print was already given back.")
        # Said from here on, as the start may wait for the G-code lock.
        self.taking = take
        try:
            self._answer_start(web_request, take)
        finally:
            self.taking = None

    def _answer_start(self, web_request, take):
        entry_id = web_request.get("id", None)
        # Each plate of the file, the one that starts first. A take is of one.
        new = None
        if entry_id is None:
            new = self._new(web_request)
            new = self._split(new) if take is None else [new]
        if self.waiting is not None:
            raise web_request.error(
                "%s already waits for the timelapse." % (
                    self.waiting["file"],))
        self._check_plate(web_request.get("plate", None))
        self.error = ""
        if not self._saving(self.reactor.monotonic()):
            self._confirmed(entry_id, new, None, take,
                            web_request.get("plate", None))
            web_request.send({"waiting": False})
            return
        # What would keep it from starting is said now, not after the wait.
        entry = self._startable(entry_id, new)
        self.waiting = {"id": entry_id, "entry": new, "file": entry["file"],
                        "plateindex": entry["plateindex"], "until": None,
                        "take": take}
        # vo-actor: the operator's answer that the plate is clear, given while a
        # timelapse was being saved. It is registered by that answer and never
        # without one, starts once the timelapse has ended, does nothing once
        # any other print has started, and is refused as any start by
        # vo_print_guard.
        self.waiting["timer"] = self.reactor.register_timer(
            lambda eventtime, waiting=self.waiting: self._wait(
                eventtime, waiting), self.reactor.NOW)
        web_request.send({"waiting": True})

    def _check_plate(self, plate):
        if plate is not None and plate != self.plate:
            raise self.printer.command_error(
                "Another print started since the build plate was cleared.")

    def _startable(self, entry_id, new):
        """The entry to start, or raises why it can't be."""
        error = self.printer.command_error
        if self._state() in RUNNING:
            raise error("A print is already running.")
        if entry_id == LAST and self.last is None:
            raise error("There is no print to run again.")
        entry = new[0] if new else (
            self.last if entry_id == LAST
            else self.entries[self._index(entry_id)])
        problem = self._problem(entry, self._stamp(entry["file"]))
        if problem:
            raise error(PROBLEMS[problem] % (entry["file"],))
        missing = self._slots(entry, self._loaded())[1]
        if missing:
            raise error("Choose a slot for %s." % (
                ", ".join("T%d" % tool for tool in missing),))
        return entry

    def _confirmed(self, entry_id, new, waiting=None, take=None, plate=None):
        """Start one copy of an entry the operator cleared the plate for, or
        raise why it can't."""
        with self.gcode.get_mutex():
            # A second answer waits here while the first starts its print, and
            # one that waited for a timelapse may have been cancelled.
            if self.waiting is not waiting:
                if waiting is None:
                    raise self.printer.command_error(
                        "%s already waits for the timelapse." % (
                            self.waiting["file"],))
                return
            self._check_plate(plate)
            entry = self._startable(entry_id, new)
            # Before the start, so a power cut right after it can't lose that
            # this printer has the print.
            if take is not None:
                self._save(TAKE_VARIABLE, take)
            self.waiting = None
            self.starting = True
            self.asked = entry["file"]
            try:
                self._start(entry)
            except Exception:
                self.asked = None
                if take is not None:
                    self._save(TAKE_VARIABLE, "")
                raise
            finally:
                self.starting = False
            if entry_id == LAST:
                return
            rest = dict(entry, copies=entry["copies"] - 1)
            entries = [other for other in self.entries
                       if other["id"] != entry["id"]]
            if new and len(new) > 1:
                entries = self._with_plates(
                    ([rest] if rest["copies"] else []) + new[1:])
            elif rest["copies"]:
                # A queued print keeps its place, one skipped to included.
                entries.insert(0 if new else self._index(entry_id), rest)
            if new is None or rest["copies"] or len(new) > 1:
                try:
                    self._replace(entries)
                except Exception:
                    # The print runs. A copy too many is the operator's to
                    # remove, and an error here would read as a failed start.
                    logging.exception("vo_print_queue: saving the queue")
                    self.entries = entries

    def _start(self, entry):
        slots = self._slots(entry, self._loaded())[0]
        logging.info("vo_print_queue: starting %s from %r", entry["file"],
                     slots)
        try:
            self.starter.start({
                "file": entry["file"], "slots": slots,
                "mesh_profile": entry["mesh_profile"],
                "polar_cooler": entry["polar_cooler"],
                "plateindex": entry["plateindex"]})
        except Exception as e:
            # A 3MF reads as extracting before it's opened, so only a print
            # that still runs counts as started.
            if self._state() in RUNNING:
                logging.exception("vo_print_queue: after the start")
                return
            if entry["mesh_profile"] is not None \
                    or entry["polar_cooler"] is not None:
                try:
                    self.gcode.run_script_from_command(
                        "VO_PRINT_CHOICE CLEAR=1")
                except Exception:
                    logging.exception("vo_print_queue: clearing the choice")
            raise self.printer.command_error(str(e))


def load_config(config):
    return PrintQueue(config)
