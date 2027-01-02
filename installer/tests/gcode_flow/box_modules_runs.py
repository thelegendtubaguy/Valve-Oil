"""What QIDI's box_extras, box_stepper and box_autofeed do with a Box, as an uninstalled printer runs them: what they set
up on each Box, what they send it, which pins they drive, how the slot motors move, and how each failure ends.

test_box_modules_recording.py keeps it in box_modules_recording.json, with the modules' hashes."""
from __future__ import annotations

import contextlib
import json
from unittest.mock import patch

from installer.tests.gcode_flow import box_hardware
from installer.tests.gcode_flow.hardware import HarnessGap
from installer.tests.gcode_flow.printer import FlowPrinter
from installer.tests.gcode_flow.qidi import EMPTY_SLOT, BoxSetup, Vendor, write_saved_variables
from installer.tests.gcode_flow.test_box_inserts import uninstalled_printer
from installer.tests.helpers import temp_path

# Where each printer's toolhead waits for a load, its chute.
CHUTES = {"max4": (135., 403.), "plus5": (77., 338.), "smart5": (100., 199.), "q2": (85., 287.5)}
MODULES = ("box_extras", "box_stepper", "box_autofeed")
PAUSES = "pause_resume"


class Watch:
    """What the modules do with the Boxes of one printer, from its start."""

    def __init__(self):
        self.pins, self.changes, self.printer = {}, [], None
        # Which config section's module registered each command.
        self.commands = {}

    @contextlib.contextmanager
    def watching(self):
        watch, setup_pin, load = self, box_hardware.BoxMcu.setup_pin, Vendor.load

        def setup(mcu, pin_type, params):
            made = setup_pin(mcu, pin_type, params)
            name = "%s:%s" % (mcu.name, params["pin"])
            watch.pins[name] = "%s%s%s" % (pin_type, " pullup" * (params["pullup"] > 0), " inverted" * params["invert"])
            if isinstance(made, box_hardware.Pin):
                for method in ("set_digital", "set_pwm"):
                    def noted(print_time, value, *rest, _set=getattr(made, method)):
                        watch.changes.append((mcu.reactor.monotonic(), name, round(float(value), 3)))
                        return _set(print_time, value, *rest)
                    setattr(made, method, noted)
            return made

        def loading(vendor, config, section):
            before = len(vendor.registered)
            found = load(vendor, config, section)
            for name in vendor.registered[before:]:
                watch.commands.setdefault(name, section.split()[0])
            return found
        with patch.object(box_hardware.BoxMcu, "setup_pin", setup), patch.object(Vendor, "load", loading):
            yield self


def stock_printer(printer_id, setup, variables=None, **options):
    """An uninstalled printer, on which QIDI's modules do everything."""
    saved = temp_path("vo-box-modules-") / "saved_variables.cfg"
    write_saved_variables(saved, setup, variables or {})
    return uninstalled_printer(printer_id, setup, saved, **options)


def started(printer_id, variables=None, boxes=1, filament_detected=False, installed=False, **setup):
    """A printer with BOXES Boxes, whose tools are on the slots of their number, and what is done with its Boxes. It is
    an uninstalled one, or with INSTALLED one with Valve Oil."""
    setup = BoxSetup(**{**dict(boxes=boxes, enable_box=1, tools={n: "slot%d" % n for n in range(4 * boxes)},
                               inlets=frozenset(), hub=None), **setup})
    watch = Watch()
    with watch.watching():
        if installed:
            watch.printer = FlowPrinter(printer_id, box=setup, variables=variables, filament_detected=filament_detected)
        else:
            watch.printer = stock_printer(printer_id, setup, variables, filament_detected=filament_detected)
    # The recording of QIDI's modules has a buffer that never asks. Valve Oil pauses a print for one.
    watch.printer.vendor.hardware.buffer_by_hand = not installed
    watch.printer.idle(at=(*CHUTES[printer_id], 20.))
    return watch


def plain(value):
    """A status value as JSON keeps it."""
    return json.loads(json.dumps(value, default=str))


def statuses(printer):
    return {name: plain(obj.get_status(printer.reactor.monotonic())) for name, obj in printer.objects.items()
            if name.split()[0] in MODULES and hasattr(obj, "get_status")}


def differences(before, after, path=""):
    """Each value of a status that changed, by its path."""
    if isinstance(before, dict) and isinstance(after, dict):
        found = {}
        for key in [*before, *(key for key in after if key not in before)]:
            found.update(differences(before.get(key), after.get(key), "%s.%s" % (path, key) if path else key))
        return found
    if isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        found = {}
        for number, pair in enumerate(zip(before, after)):
            found.update(differences(*pair, "%s[%d]" % (path, number)))
        return found
    return {} if before == after else {path: after}


def boot(watch):
    """What the modules set up, and what they have done ten seconds after Klipper's start."""
    printer = watch.printer
    gcode = printer.gcode
    commands = {}
    for name, section in watch.commands.items():
        if section in ("box_extras", "box_autofeed", "box_config"):
            key, values = gcode.mux_commands.get(name, (None, ()))
            commands[name] = "%s, for each %s" % (section, key) if values else section
    return {
        "config": {mcu.name: [cmd for cmd in mcu.config_cmds if "fm17550" not in cmd and "spi" not in cmd]
                   for mcu in printer.vendor.hardware.mcus},
        "pins": dict(sorted(watch.pins.items())),
        "responses": {mcu.name: sorted("%s oid=%s" % key for key in mcu._responses)
                      for mcu in printer.vendor.hardware.mcus},
        "commands": dict(sorted(commands.items())),
        "steppers_on": {"hub": [s.name for s in printer.vendor.hardware.hub.steppers],
                        "toolhead": [s.name for s in printer.vendor.hardware.toolhead.steppers],
                        **{slot: [s.name for s in endstop.steppers]
                           for slot, endstop in printer.vendor.hardware.inlets.items()}},
        "sent": [[round(c.time, 2), c.mcu, c.name, plain(c.params)] for mcu in printer.vendor.hardware.mcus
                 for c in mcu.sent],
        "driven": levels(watch.changes, watch.changes[0][0] if watch.changes else 0.),
        "status": statuses(printer),
    }


class Steps(list):
    """The printer's trace, with how deep each command ran."""

    def __init__(self, printer):
        super().__init__()
        self.printer, self.seen = printer, []

    def append(self, command):
        super().append(command)
        stack = self.printer.stack
        if len(stack) < 2 or "gcode_macro " + stack[-2].split()[0].upper() not in self.printer.objects:
            self.seen.append(command.line)


def condensed(lines):
    """Runs of one line counted, so a wait's readings take one entry."""
    found = []
    for line in lines:
        if found and found[-1][0] == line:
            found[-1][1] += 1
        else:
            found.append([line, 1])
    return [line if count == 1 else "%s (%d times)" % (line, count) for line, count in found]


def levels(changes, start):
    """Each pin's changes, as [seconds, value], with a fading LED as how often it was set."""
    pins = {}
    for at, pin, value in changes:
        pins.setdefault(pin, []).append([round(at - start, 2), value])
    return {pin: seen if len(seen) <= 12 else {"first": seen[:6], "last": seen[-3:], "times": len(seen)}
            for pin, seen in sorted(pins.items())}


def run(watch, do, seconds=0.):
    """Everything that follows from DO, and SECONDS more."""
    printer = watch.printer
    hardware, reactor = printer.vendor.hardware, printer.reactor
    steps = printer.trace = Steps(printer)
    start, saved, before = reactor.monotonic(), printer.variables(), statuses(printer)
    responses, changes = len(printer.responses.lines), len(watch.changes)
    sent = {mcu.name: len(mcu.sent) for mcu in hardware.mcus}
    homes = {id(e): len(e.homes) for e in endstops(hardware)}
    moves = {slot: len(stepper.moves) for slot, stepper in hardware.steppers.items()}
    raised = None
    try:
        do(printer)
        if seconds:
            reactor.advance(reactor.monotonic() + seconds)
    except printer.command_error as e:
        raised = str(e)
    except HarnessGap:
        raise
    except Exception as e:
        raised = "%s: %s" % (type(e).__name__, e)
    now = reactor.monotonic()
    return {
        "raises": raised,
        "says": printer.responses.lines[responses:],
        "gcode": condensed(steps.seen),
        "sent": [[round(c.time - start, 2), c.mcu, c.name, plain(c.params)] for mcu in hardware.mcus
                 for c in mcu.sent[sent[mcu.name]:]],
        "driven": levels(watch.changes[changes:], start),
        "moves": [[slot, round(m.start - start, 2), round(m.distance, 2), m.speed, m.accel, round(m.moved, 1)]
                  for slot, stepper in hardware.steppers.items() for m in stepper.moves[moves[slot]:]],
        "homes": [[e.name + (" " + e.slot if e.slot else ""), round(at - start, 2), until,
                   None if hit is None else round(hit - start, 2)]
                  for e in endstops(hardware) for at, until, hit in e.homes[homes[id(e)]:]],
        "saved": differences(saved, printer.variables()),
        "status": differences(before, statuses(printer)),
        "ends": ends(printer, now),
    }


def ends(printer, now):
    """How it leaves the printer, which is what safety is about."""
    hardware = printer.vendor.hardware
    heaters = printer.lookup_object("heaters").heaters
    return {
        "motors on": sorted(slot for slot in hardware.steppers if printer.vendor.powered(slot)),
        "geared": sorted(slot for slot in hardware.steppers if hardware.geared(slot)),
        "heating": {name: heater.target_temp for name, heater in heaters.items() if heater.target_temp},
        "feeds": {mcu.name: mcu.feed.state for mcu in hardware.mcus if mcu.feed is not None},
        "tips": {slot: round(f.tip) for slot, f in sorted(hardware.filaments.items())},
        "paused": printer.lookup_object(PAUSES).is_paused,
        "print": printer.lookup_object("print_stats").get_status(now)["state"],
        "shutdown": printer.shutdown_message,
    }


def endstops(hardware):
    return [e for e in (hardware.hub, hardware.toolhead, *hardware.inlets.values()) if e is not None]


def lost(printer, mcu="mcu_box1"):
    """A Box's link dies, and Klipper shuts down as its timeout does."""
    printer.invoke_shutdown("Lost communication with MCU '%s'" % (mcu,))


def after(seconds, what):
    """WHAT happens SECONDS into what runs next."""
    def prepare(printer):
        printer.reactor.register_callback(lambda eventtime: what(printer), printer.reactor.monotonic() + seconds)
    return prepare


def command(line):
    return lambda printer: printer.command(line)


def place(slot, tip, **stuck):
    """SLOT's filament with its tip at TIP, where its sensors' buttons see it come. A stuck tip's place is a point of its
    path, and mm from it."""
    def prepare(printer):
        path = printer.vendor.hardware.path(slot)
        at = {name: path.at(point) + off for name, (point, off) in stuck.items()}
        printer.vendor.hardware.place(slot, tip, **at)
    return prepare


def both(*steps):
    def prepare(printer):
        for step in steps:
            step(printer)
    return prepare


def nothing(printer):
    pass


def line_of(count, change=None):
    """A print of COUNT 20 mm lines, each with 1 mm of filament, with CHANGE halfway."""
    lines = ["G1 X%d E1 F1200" % (170 if n % 2 else 150) for n in range(count)]
    if change:
        lines.insert(count // 2, change)
    return "\n".join(["G90", "M83", *lines]) + "\n"


def printing(count=60, change=None, name="extruder"):
    return lambda printer: printer.start_print(line_of(count, change))


def drop_reply(name):
    """The Box's reply NAME never comes."""
    def prepare(printer):
        for mcu in printer.vendor.hardware.mcus:
            respond = mcu._respond
            mcu._respond = lambda reply, params, when, _respond=respond: None if reply == name \
                else _respond(reply, params, when)
    return prepare


def asks(asking, *at):
    """The buffer asks for filament, or stops, at each time."""
    def prepare(printer):
        now = printer.reactor.monotonic()
        for n, seconds in enumerate(at):
            printer.reactor.register_callback(
                lambda eventtime, state=asking if n % 2 == 0 else not asking:
                printer.vendor.hardware.set_buffer(asking=state), now + seconds)
    return prepare


LOADED = dict(loaded_slot="slot0", current_tool=0, hub="loaded", filament_detected=True,
              inlets=frozenset({"slot0", "slot1"}), variables={"slot0": 2, "slot1": 1})
PARKED = dict(inlets=frozenset({"slot0", "slot1"}), variables={"slot0": 1, "slot1": 1})
LOAD, UNLOAD, EJECT = ("%s_FILAMENT_CONTROL SLOT=0" % (what,) for what in ("LOAD", "UNLOAD", "EJECT"))
# What each run starts from, what is set up before it, what happens, and how many seconds after it count.
RUNS = {
    "insert": ({}, nothing, lambda p: p.vendor.insert("slot1"), 90.),
    "insert that never reaches the hub": (
        {}, lambda p: p.vendor.hardware.paths.update(slot1=box_hardware.Path(hub=4000.)),
        lambda p: p.vendor.insert("slot1"), 120.),
    "insert with another slot at the hub": (LOADED, lambda p: p.vendor.pull("slot1"), lambda p: p.vendor.insert("slot1"),
                                            60.),
    "filament pulled out": (PARKED, nothing, lambda p: p.vendor.pull("slot1"), 20.),
    "hub pressed and left by hand": (PARKED, nothing, lambda p: (
        setattr(p.vendor, "hub_slot", "slot0"), p.reactor.advance(p.reactor.monotonic() + 2.),
        setattr(p.vendor, "hub_slot", None)), 2.),
    "idle with a slot loaded": (LOADED, nothing, nothing, 6.),
    "load": (PARKED, nothing, command(LOAD), 5.),
    "load from an empty slot": ({}, nothing, command(LOAD), 5.),
    "load whose motor doesn't turn": (PARKED, place("slot0", 740., jam=("hub", -260.)), command(LOAD), 5.),
    "load with another slot at the hub": (dict(PARKED, hub="slot1"), nothing, command(LOAD), 5.),
    "load that never reaches the toolhead": (PARKED, place("slot0", 740., jam=("toolhead", -1.)), command(LOAD), 5.),
    "unload": (LOADED, nothing, command(UNLOAD), 5.),
    "unload caught at the toolhead": (dict(LOADED, caught=True), nothing, command(UNLOAD), 5.),
    "unload whose hub never clears": (LOADED, lambda p: setattr(
        p.vendor.hardware.filaments["slot0"], "held", p.vendor.hardware.path("slot0").hub + 1.), command(UNLOAD), 5.),
    "eject": (PARKED, nothing, command(EJECT), 5.),
    "eject whose inlet never clears": (PARKED, place("slot0", 740., held=("inlet", 1.)), command(EJECT), 5.),
    "a home's trigger reply missing": (dict(
        PARKED, unload_error="Error during homing e_endstop: Communication timeout during homing"), nothing,
        command(LOAD), 5.),
    "the Box lost during a load": (PARKED, after(57., lost), command(LOAD), 60.),
    "the Box lost during an insert": ({}, after(6., lost), lambda p: p.vendor.insert("slot1"), 60.),
    "print": (LOADED, nothing, printing(), 10.),
    "print with the buffer asking": (LOADED, asks(True, 3., 8., 13., 18.), printing(), 10.),
    "print whose feed never reports its end": (LOADED, both(drop_reply("MCB_DONE"), asks(True, 3., 8., 13., 18.)),
                                               printing(), 10.),
    "print whose buffer asks on and on": (LOADED, asks(True, 3.), printing(400), 200.),
    "the Box lost during a print": (LOADED, both(asks(True, 3.), after(5., lost)), printing(), 30.),
    "print whose slot runs out": (LOADED, after(5., lambda p: p.vendor.pull("slot0")), printing(200), 200.),
    "tool change": (LOADED, nothing, printing(20, "T1"), 20.),
    "tool change to an empty slot": (LOADED, nothing, printing(20, "T2"), 20.),
    "tool change that never reaches the toolhead": (
        LOADED, place("slot1", 740., jam=("toolhead", -1.)), printing(20, "T1"), 20.),
}


def record(printer_id, name, installed=False):
    setup, prepare, do, seconds = RUNS[name]
    watch = started(printer_id, installed=installed, **setup)
    prepare(watch.printer)
    try:
        return run(watch, do, seconds)
    except HarnessGap as e:
        return {"gap": str(e)}


def sent_by_hand(printer_id):
    """Each console command of the three modules, sent to a printer with a slot loaded, without parameters and with a
    slot."""
    sent = {}
    names = boot(started(printer_id))["commands"]
    for name in sorted(names):
        if "for each LED" in names[name] or name in ("M119", "QUERY_ENDSTOPS"):
            continue  # Klipper's led.py's and query_endstops.py's
        for line in (name, name + " SLOT=slot0"):
            facts = run(started(printer_id, **LOADED), command(line), 30.)
            del facts["driven"]
            sent[line] = {what: value for what, value in facts.items() if value or what == "ends"}
    return sent


def restarted(printer_id, installed=False):
    """Klipper restarts during a load, and what the modules do with the filament left at the hub."""
    watch = started(printer_id, installed=installed, **PARKED)
    printer = watch.printer
    left = {}

    def stop(eventtime):
        left["tips"] = {slot: f.tip for slot, f in printer.vendor.hardware.filaments.items()}
        left["ends"] = ends(printer, eventtime)
        left["saved"] = printer.variables()
    printer.reactor.register_callback(stop, printer.reactor.monotonic() + 62.)
    with contextlib.suppress(printer.command_error):
        printer.command(LOAD)
    again = started(printer_id, installed=installed, **dict(
        PARKED, variables=left["saved"], loaded_slot=left["saved"].get("last_load_slot", EMPTY_SLOT),
        hub="slot0" if left["tips"]["slot0"] >= 1000. else None))
    return {"left": left["ends"],
            "sent": boot(again)["sent"],
            "ends": ends(again.printer, again.printer.reactor.monotonic()),
            "load": run(again, command(LOAD), 5.)}


def every(printer_id):
    """Each run's name and what QIDI's modules did in it."""
    one = boot(started(printer_id))
    yield "Klipper's start with 1 Box", one
    for boxes in (2, 3, 4):
        facts = boot(started(printer_id, boxes=boxes))
        yield "Klipper's start with %d Boxes" % boxes, dict(
            facts, status=differences(one["status"], facts["status"]), commands=facts["commands"] == one["commands"])
    for name in RUNS:
        yield name, record(printer_id, name)
    yield "Klipper restarts during a load", restarted(printer_id)
    yield "each command by hand", sent_by_hand(printer_id)


def without(facts, same):
    """What FACTS of a printer's runs have that SAME, the Max 4's, don't, by run and by fact."""
    found = {}
    for name, seen in facts.items():
        known = same.get(name, {})
        other = {what: value for what, value in seen.items() if what not in known or known[what] != value}
        gone = [what for what in known if what not in seen]
        if other or gone:
            found[name] = {**other, **({"without": gone} if gone else {})}
    return found


def whole(own, same):
    """without() undone."""
    found = {}
    for name in {**same, **own}:
        facts = {**same.get(name, {}), **own.get(name, {})}
        for what in facts.pop("without", ()):
            facts.pop(what)
        found[name] = facts
    return found


def as_text(recorded):
    """The recording's file, from {printer: {run: facts}}, with a fact on a line."""
    def lines(value, depth):
        if isinstance(value, dict) and value and depth < 3:
            return "{\n" + ",\n".join(json.dumps(k) + ": " + lines(v, depth + 1) for k, v in value.items()) + "\n}"
        return json.dumps(value, ensure_ascii=False)
    return lines(recorded, 0) + "\n"
