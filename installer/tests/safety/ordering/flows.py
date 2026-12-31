"""The flows the ordering check runs, and the start states operators begin them in.

A flow is a list of steps, each something an operator or a print does: send a command, print a file, change a
sensor, wait. Each flow names the start states it begins from and the printers it runs on. A start state builds the
FlowPrinter: the Box as it is, the filament at the toolhead or not, where the toolhead is, and what ran before.

QIDI's own compiled Box modules run on simulated hardware (installer/tests/gcode_flow/qidi.py and box_hardware.py), so
a flow runs only what that hardware models; a step that needs more raises HarnessGap and is reported as a gap.
"""
from __future__ import annotations

import base64
import contextlib
import json
from dataclasses import dataclass, field
from typing import Callable

from installer.tests.gcode_flow import slicer
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import EMPTY_SLOT, BoxSetup
from installer.tests.safety.ordering import observe

PRINTERS = (*FIRMWARE, "q2")
NOZZLE = 220.
TOOLS = {0: "slot0", 1: "slot2"}
# Slots 0 and 1 hold the same filament, so a runout on slot 0 can continue from slot 1.
SLOT_FILAMENTS = {"filament_slot0": 7, "color_slot0": 1, "vendor_slot0": 1,
                  "filament_slot1": 7, "color_slot1": 1, "vendor_slot1": 1,
                  "filament_slot2": 4, "color_slot2": 2, "vendor_slot2": 1}
# Seconds the clock runs on after a flow's last step, for cooldowns, motors off, and timed heat to act.
SETTLE = 400.


@dataclass
class StartState:
    name: str
    box: Callable[[], BoxSetup]
    filament: bool = True
    variables: dict = field(default_factory=dict)
    # Run on the built printer before the flow: placing the toolhead, or a print that ran before.
    prepare: Callable | None = None
    part_on_bed: bool = False


def _box(**overrides):
    setup = dict(boxes=1, enable_box=1, loaded_slot="slot0", current_tool=0, tools=dict(TOOLS),
                 inlets=frozenset({"slot0", "slot1", "slot2"}))
    setup.update(overrides)
    return BoxSetup(**setup)


def _idle(at=None, homed=True):
    def prepare(printer):
        position = at(printer) if callable(at) else (at or (150., 150., 20.))
        printer.idle(at=position, homed=homed)
    return prepare


def _at_chute(printer):
    km = printer.lookup_object("gcode_macro _km_globals").variables
    return (float(km["park_x"]), float(km["park_y"]), 20.)


def _after_error_cancel(printer):
    """A print that stopped on a Klipper error, as test_cancel's: the error's cancel has run."""
    printer.gcode.register_command("_ORDERING_FAIL", _fail)
    printer.start_print("G1 X155 Y150 E0.5 F3000\n_ORDERING_FAIL\nG1 X160 Y150 E0.5 F3000", nozzle=NOZZLE)
    printer.reactor.advance(printer.reactor.monotonic() + 30.)


def _fail(gcmd):
    raise gcmd.error("ordering check: an error the start state needs")


def _slot_2_jams(printer):
    """Slot 2's filament snags in the tube to the toolhead, so its load never reaches the toolhead sensor."""
    printer.idle(at=(150., 150., 20.))
    printer.vendor.hardware.filaments["slot2"].jam = printer.vendor.hardware.path("slot2").hub + 100.


def _motors_off_part(printer):
    """After a print's end: a part on the bed, motors off, the head high."""
    printer.idle(at=(150., 150., 120.), homed=False)


START_STATES = {state.name: state for state in (
    StartState("no_box", BoxSetup, prepare=_idle()),
    StartState("box", lambda: _box(), variables=SLOT_FILAMENTS, prepare=_idle()),
    StartState("box_off", lambda: _box(enable_box=0), variables=SLOT_FILAMENTS, prepare=_idle()),
    StartState("enable_box_no_box", lambda: BoxSetup(enable_box=1), prepare=_idle()),
    StartState("external_with_box", lambda: _box(enable_box=0, loaded_slot="slot16", tools={0: "slot0"}, hub=None),
               variables=SLOT_FILAMENTS, prepare=_idle()),
    StartState("no_filament", BoxSetup, filament=False, prepare=_idle()),
    StartState("box_no_filament", lambda: _box(loaded_slot=EMPTY_SLOT, hub=None), filament=False,
               variables=SLOT_FILAMENTS, prepare=_idle()),
    StartState("at_chute", BoxSetup, prepare=_idle(at=_at_chute)),
    StartState("after_error_cancel", BoxSetup, prepare=_after_error_cancel),
    StartState("motors_off_part", BoxSetup, prepare=_motors_off_part, part_on_bed=True),
    StartState("box_motors_off_part", lambda: _box(), variables=SLOT_FILAMENTS, prepare=_motors_off_part,
               part_on_bed=True),
    # The power went off mid-print, with the head where the power-loss resume's record has it.
    StartState("power_lost", BoxSetup, prepare=_idle(at=(45., 80., 2.), homed=False), part_on_bed=True),
    # Filament the toolhead holds, so an unload stops paused (issue #348).
    StartState("box_caught", lambda: _box(caught=True), variables=SLOT_FILAMENTS, prepare=_idle()),
    StartState("box_load_jams", lambda: _box(), variables=SLOT_FILAMENTS, prepare=_slot_2_jams),
    StartState("box_auto_reload", lambda: _box(auto_reload_detect=1), variables=SLOT_FILAMENTS, prepare=_idle()),
    # Two tools on one slot, which QIDI's TOOL_CHANGE_START and TOOL_CHANGE_END drop the change's moves for.
    StartState("box_same_slot", lambda: _box(tools={0: "slot0", 1: "slot0"}), variables=SLOT_FILAMENTS,
               prepare=_idle()),
    # A runout continues by itself from slot 1, which holds the same filament as slot 0.
    StartState("box_auto_continue", lambda: _box(), variables={**SLOT_FILAMENTS, "vo_box_runout": "type"},
               prepare=_idle()),
    # Slot 0 ran out with its tail still at the toolhead, and slot 1 is its backup.
    StartState("box_ran_out", lambda: _box(auto_reload_detect=1, inlets=frozenset({"slot1", "slot2"})),
               variables={**SLOT_FILAMENTS, "vo_box_backups": {"0": [1]}}, prepare=_idle()),
    StartState("external_motors_off_part", lambda: _box(enable_box=0, loaded_slot="slot16", tools={0: "slot0"},
                                                       hub=None),
               variables=SLOT_FILAMENTS, prepare=_motors_off_part, part_on_bed=True),
)}


@dataclass
class Flow:
    name: str
    steps: Callable  # (run) -> [(label, step(run)), ...]
    starts: tuple
    printers: tuple = PRINTERS
    # Deep-only flows run with --deep.
    deep_only: bool = False


def command(text):
    return ("command %s" % (text.split("\n")[0],), lambda run: run.printer.command(text))


def wait(seconds):
    return ("wait %g s" % (seconds,), lambda run: run.printer.reactor.advance(run.printer.reactor.monotonic()
                                                                                 + seconds))


def print_text(name, text):
    def step(run):
        printer = run.printer
        _print_start_frame(printer)
        # Each print its own file, as the lines S2.7 reads are the file's.
        printer.print_file(text, name="job%d.gcode" % (run.step_index,))
    return ("print %s" % (name,), step)


def _print_start_frame(printer):
    """Every pack's start G-code sets G90 and homes X, Y, and Z, which puts G92's offsets back to the homing origin.
    A file here that starts after it gets the same frame, whatever the operator sent between prints."""
    gcode_move = printer.lookup_object("gcode_move")
    gcode_move.absolute_coord = True
    gcode_move.base_position[:3] = gcode_move.homing_position[:3]


def _end(printer_id):
    # The QIDI Studio pack's, as test_box_heat expands it; slicer.py doesn't expand OrcaSlicer's inline {if}.
    return slicer.expand(slicer.pack_file("qidistudio", printer_id, "end.gcode"),
                         {"max_print_height": 200, "max_layer_z": 2, "current_extruder": 0}).split("\n")


def whole_print(printer_id, *, middle=(), tool=0, filaments=2):
    """A whole print from the QIDI Studio pack: its start G-code, the layer-change G-code the slicer writes before the
    first layer (here without a timelapse frame), one part's moves, and its end G-code."""
    start = slicer.print_from_start("qidistudio", printer_id, filaments=[slicer.Filament()] * filaments, tool=tool)
    lines = start.text.split("\n")
    lines[start.change_lines:start.change_lines] = slicer.layer_change("qidistudio", printer_id, 0, timelapse_type=-1)
    lines += [
        "EXCLUDE_OBJECT_START NAME=part_1", "G1 X150 Y150 F12000", "G1 X155 Y150 E0.5 F3000", *middle,
        "G1 X160 Y150 E0.5 F3000", "EXCLUDE_OBJECT_END NAME=part_1"]
    return "\n".join(lines + _end(printer_id)) + "\n"


def _print_steps(run):
    return [print_text("whole print", whole_print(run.printer_id))]


def _ended(printer_id, text):
    """A print file's moves followed by the pack's end G-code, as a print ends."""
    return text.rstrip("\n") + "\n" + "\n".join(_end(printer_id)) + "\n"


def _queued_print_steps(run):
    """A queued print the operator cleared the plate for while the last print's timelapse was still being saved. It
    starts from a timer, minutes after the answer, so anything can have happened since."""
    def request(path, **params):
        return run.printer.lookup_object("webhooks").call("vo_print_queue/" + path, **params)

    def queued(r):
        printer = r.printer
        gcodes = printer.root / "gcodes"
        gcodes.mkdir(exist_ok=True)
        (gcodes / "queued.gcode").write_text(whole_print(r.printer_id), encoding="utf-8")
        printer.lookup_object("virtual_sdcard").sdcard_dirname = str(gcodes)
        _print_start_frame(printer)
        r.queued_id = request("change", action="add", file="queued.gcode", slots={"0": 0})["id"]
        request("timelapse", progress=50)

    def confirmed(r):
        # An event before it may have started another print, taken the slot's filament, or restarted Klipper, and
        # then the start is refused.
        with contextlib.suppress(r.printer.command_error):
            request("start", id=r.queued_id)
        r.printer.reactor.advance(r.printer.reactor.monotonic() + 5.)

    def saved(r):
        request("timelapse", progress=None)
        r.printer.reactor.advance(r.printer.reactor.monotonic() + 5.)
    return [("a print is queued", queued), ("the plate is clear", confirmed), ("the timelapse is saved", saved)]


def _tool_change_steps(run):
    return [("start position", _ready_to_print),
            print_text("print with a filament change", _ended(run.printer_id, _change_job(run).text))]


def _change_job(run):
    filaments = [slicer.Filament(temperature=220), slicer.Filament(temperature=230, range_high=250)]
    return slicer.print_with_change("orca", run.printer_id, filaments=filaments, current=0, following=1)


def _failed_tool_change_steps(run):
    """A filament change whose unload or load fails and pauses the print, then the operator frees the filament and
    resumes, which runs the change again."""
    def free(r):
        r.printer.vendor.caught = False
        for filament in r.printer.vendor.hardware.filaments.values():
            filament.jam = None
    return [("start position", _ready_to_print),
            print_text("print whose filament change fails", _ended(run.printer_id, _change_job(run).text)), wait(30.),
            ("the filament comes free", free), command("RESUME")]


def _same_slot_change_steps(run):
    """Two prints that never send the TOOL_CHANGE_END of a change between two tools on one slot, so the moves it drops
    are still dropped: one the operator cancels there, one that goes on to its end G-code. Then a whole print."""
    def stop(gcmd):
        run.printer.gcode.run_script_from_command("CANCEL_PRINT")
    run.printer.gcode.register_command("_ORDERING_CANCEL", stop)
    lines = _change_job(run).text.split("\n")
    unfinished = "\n".join(lines[:lines.index("TOOL_CHANGE_END")])
    return [("start position", _ready_to_print),
            print_text("print cancelled in a change", _ended(run.printer_id, unfinished + "\n_ORDERING_CANCEL")),
            ("start position", _ready_to_print),
            print_text("print that ends in a change", _ended(run.printer_id, unfinished)),
            print_text("whole print", whole_print(run.printer_id))]


def _purge_steps(run):
    """A change away from a slot that ran out, whose tail never leaves the toolhead, so the purge at the chute stops at
    its cap and pauses. The operator pulls the tail out and resumes."""
    def pull_out(r):
        r.printer.set_filament_detected(False)
        r.printer.vendor.hub_slot = None
    return [("start position", _ready_to_print),
            print_text("print whose old filament never clears", _ended(run.printer_id, _change_job(run).text)), wait(30.),
            ("the tail pulled out", pull_out), command("RESUME")]


def _buffer_command(run):
    """_ORDERING_BUFFER ASK=<0|1>: the buffer asks for filament, so the armed Box feed runs, or stops asking. With
    FILLS=1 a few feeds fill it each time before it asks again, as they do unless the spool is stuck."""
    timer = []

    def buffer(gcmd):
        printer = run.printer
        for old in timer:
            printer.reactor.unregister_timer(old)
        timer.clear()
        asking = bool(gcmd.get_int("ASK"))
        printer.vendor.hardware.set_buffer(asking=asking)
        if not (asking and gcmd.get_int("FILLS", 0)):
            return
        state = [True]

        def switch(eventtime):
            state[0] = not state[0]
            printer.vendor.hardware.set_buffer(asking=state[0])
            return eventtime + (2. if state[0] else .6)
        switch.ordering_actor = observe.SENSOR + "buffer"
        timer.append(printer.reactor.register_timer(switch, printer.reactor.monotonic() + 2.))
    run.printer.gcode.register_command("_ORDERING_BUFFER", buffer)


def _tangle_steps(run):
    """The spool in use won't turn, so eight feeds in a row leave the buffer asking and the feed pauses the print. The
    operator frees it and resumes, unless Valve Oil has continued from another slot."""
    _buffer_command(run)
    text = "\n".join(["G1 X140 Y150 F12000", "G1 Z2 F600", "G1 X150 Y150 E0.5 F3000", "_ORDERING_BUFFER ASK=1",
                      "G4 P12000", "_ORDERING_BUFFER ASK=0", "G1 X155 Y150 E0.25 F3000", "G1 X150 Y150 E0.25 F3000"])
    return [("start position", _ready_to_print), print_text("print whose spool is tangled", _ended(run.printer_id, text)),
            wait(30.), command("RESUME")]


def _fed_print_steps(run):
    """A print with the Box feeding as it pauses, resumes, changes tools, and unloads as QIDI's stock end G-code does,
    then an eject of the slot it fed."""
    _buffer_command(run)
    asks, full = ["_ORDERING_BUFFER ASK=1 FILLS=1", "G4 P700"], "_ORDERING_BUFFER ASK=0"
    lines = _change_job(run).text.split("\n")
    change = lines.index("T1")
    text = "\n".join(["G1 X140 Y150 F12000", "G1 X150 Y150 E0.5 F3000", *asks, "PAUSE", *asks, full, *lines[:change],
                      *asks, lines[change], full, *lines[change + 1:], *asks, "DISABLE_ALL_SENSOR",
                      "UNLOAD_FILAMENT T=1", full])
    return [("start position", _ready_to_print), print_text("print the Box feeds", _ended(run.printer_id, text)),
            wait(5.), command("RESUME"), command("EJECT_FILAMENT_CONTROL SLOT=2")]


def _tool_without_slot_steps(run):
    """Issue #903: the print file changes to T4 with one Box. The operator resumes, then gives it slot 1."""
    filaments = [slicer.Filament(temperature=220)] * 5
    job = slicer.print_with_change("orca", run.printer_id, filaments=filaments, current=0, following=4)
    return [("start position", _ready_to_print),
            print_text("print that changes to a tool with no slot", _ended(run.printer_id, job.text)),
            wait(5.), command("RESUME"), command("VO_RUNOUT_CONTINUE SLOT=1")]


def _ready_to_print(run, at=(150., 150., 2.)):
    """The printer as print start leaves it, as FlowPrinter.start_print sets it, for a print file with no start."""
    printer = run.printer
    printer.toolhead.set_position([*at, 0.], homing_axes=(0, 1, 2))
    heaters = printer.lookup_object("heaters")
    for name, temperature in (("extruder", NOZZLE), ("heater_bed", 60.)):
        heater = heaters.lookup_heater(name)
        heater.set_temp(temperature)
        heater.set_smoothed_temp(temperature)
    printer.run("G90\nM83\nG92 E0")


def _pause_resume_steps(run):
    job = slicer.print_with_pause("orca", run.printer_id)
    return [("start position", _ready_to_print), print_text("print with a pause", _ended(run.printer_id, job.text)), wait(30.),
            command("RESUME")]


def _external_load_resume_steps(run):
    """A paused print whose external spool the operator loads, resuming once before the load is done, which is refused,
    and again after."""
    job = slicer.print_with_pause("orca", run.printer_id)
    return [("start position", _ready_to_print), print_text("print with a pause", _ended(run.printer_id, job.text)),
            ("the spool runs out", lambda r: r.printer.set_filament_detected(False)), command("M604"), wait(3.),
            ("filament pushed in", lambda r: r.printer.set_filament_detected(True)), command("RESUME"), wait(60.),
            command("RESUME")]


def _pause_cancel_steps(run):
    job = slicer.print_with_pause("orca", run.printer_id)
    return [("start position", _ready_to_print), print_text("print with a pause", _ended(run.printer_id, job.text)), wait(30.),
            command("CANCEL_PRINT")]


def _cancel_printing_steps(run):
    def stop(gcmd):
        run.printer.gcode.run_script_from_command("CANCEL_PRINT")
    run.printer.gcode.register_command("_ORDERING_CANCEL", stop)
    text = "G1 X155 Y150 E0.5 F3000\nG1 X160 Y150 E0.5 F3000\n_ORDERING_CANCEL\nG1 X150 Y150 E0.5 F3000\n"
    # The file ends as a sliced one does, so a print the power-loss resume carries on past the stop ends as prints do.
    return [("start position", _ready_to_print), print_text("print the operator stops", _ended(run.printer_id, text))]


def _runout_steps(run):
    """A print on T0 whose Box slot runs out partway, continued from slot 1, as test_runout_continue's."""
    return _auto_continue_steps(run) + [command("VO_RUNOUT_CONTINUE SLOT=1")]


def _auto_continue_steps(run):
    """A print on T0 whose Box slot runs out partway, which Valve Oil continues by itself where it is set to."""
    printer = run.printer
    sensor = printer.lookup_object("filament_switch_sensor filament_switch_sensor").runout_helper

    def trip(gcmd):
        printer.vendor.inlets.discard("slot0")
        printer.vendor.hub_slot = None
        printer.vendor.hardware.want_toolhead(False)
        sensor.filament_present = False
    printer.gcode.register_command("_ORDERING_SLOT_RUNS_OUT", trip)
    text = "\n".join(["G1 X140 Y150 F12000", "G1 Z2 F600", "G1 X150 Y150 E0.5 F3000", "_ORDERING_SLOT_RUNS_OUT",
                      "VO_FILAMENT_SENSOR_RUNOUT", "G1 X155 Y150 E0.25 F3000", "G1 X150 Y150 E0.25 F3000"])
    return [("start position", _ready_to_print), print_text("print that runs out", _ended(run.printer_id, text)),
            wait(5.)]


def _hub_runout_steps(run):
    """Issue #722: the running slot's filament clears its inlet and the hub mid-print with QIDI's auto reload on, and the print
    goes on for more than the 650 mm QIDI's watch waits for before it sends AUTO_RELOAD_FUNC. The watch reads how far
    the extruder has turned, once a second, not how far the queued moves go, so the print waits for them and moves on."""
    def clear(gcmd):
        # The spool's end passes the slot's inlet, then the hub.
        run.printer.vendor.inlets.discard("slot0")
        run.printer.vendor.hub_slot = None
    run.printer.gcode.register_command("_ORDERING_HUB_CLEARS", clear)
    text = "\n".join(["G1 X140 Y150 F12000", "G1 Z2 F600", "M83", "G1 X150 Y150 E0.5 F3000", "_ORDERING_HUB_CLEARS"]
                     + ["G1 E40 F3000"] * 18 + ["M400", "G4 P2000", "G1 X155 Y150 E0.5 F3000"])
    return [("start position", _ready_to_print), print_text("print whose slot clears the hub",
                                                            _ended(run.printer_id, text))]


def _external_runout_steps(run):
    printer = run.printer
    sensor = printer.lookup_object("filament_switch_sensor filament_switch_sensor").runout_helper

    def trip(gcmd):
        sensor.filament_present = False
    printer.gcode.register_command("_ORDERING_EXTERNAL_RUNS_OUT", trip)
    text = "\n".join(["G1 X140 Y150 F12000", "G1 Z2 F600", "G1 X150 Y150 E0.5 F3000", "_ORDERING_EXTERNAL_RUNS_OUT",
                      "VO_FILAMENT_SENSOR_RUNOUT", "G1 X155 Y150 E0.25 F3000", "G1 X150 Y150 E0.25 F3000"])

    def refill(r):
        r.printer.set_filament_detected(True)
    return [("start position", _ready_to_print), print_text("print that runs out", _ended(run.printer_id, text)),
            wait(5.), ("new filament at the toolhead", refill), command("RESUME")]


WALL_LINES = 120


def two_parts():
    lines = ["EXCLUDE_OBJECT_DEFINE NAME=part_1 CENTER=45,80 POLYGON=[[40,70],[50,70],[50,90],[40,90]]",
             "EXCLUDE_OBJECT_DEFINE NAME=part_2 CENTER=125,80 POLYGON=[[120,70],[130,70],[130,90],[120,90]]",
             "G90", "M83", "EXCLUDE_OBJECT_START NAME=part_1"]
    lines += ["G1 X%.1f Y%.1f E0.05 F3000 ; outer wall of part one, long enough to restart inside" % (
        40 + i % 10, 70 + i % 20) for i in range(WALL_LINES)]
    lines += ["EXCLUDE_OBJECT_END NAME=part_1", "EXCLUDE_OBJECT_START NAME=part_2"]
    lines += ["G1 X%.1f Y%.1f E0.05 F3000" % (120 + i % 10, 70 + i % 20) for i in range(10)]
    lines += ["EXCLUDE_OBJECT_END NAME=part_2"]
    return lines


def _power_loss_lines(printer_id):
    return two_parts() + _end(printer_id)


def power_loss_state(*, file_position, cancelled, gcode_position, toolhead=None, nozzle=NOZZLE, bed=60.,
                     objects=({"name": "PART_1"}, {"name": "PART_2"})):
    """What QIDI's Moonraker saves for a power-loss resume (test_power_loss_resume.saved_state), with Valve Oil's
    print-state recorder's toolhead position beside it. `objects` are the parts exclude_object lists."""
    params = {"gcode_position": list(gcode_position), "base_position": [0, 0, 0, 0],
              "homing_position": [0, 0, 0, 0], "all_objects": [dict(item) for item in objects],
              "exclude_objects": list(cancelled), "extruder_target": nozzle, "heater_bed_target": bed,
              "file_position": file_position, "absolute_coord": True, "absolute_extrude": False,
              "speed_factor": 1 / 60., "extrude_factor": 1.}
    if toolhead is not None:
        params["vo_toolhead_position"] = json.dumps(list(toolhead))
    return base64.b64encode(json.dumps({"params": params}).encode()).decode()


def _power_loss_steps(run):
    lines = _power_loss_lines(run.printer_id)
    lost_at = sum(len(line) + 1 for line in lines[:5 + WALL_LINES - 20])

    def resume(r):
        printer = r.printer
        (printer.root / ".cache/job.gcode").write_text("\n".join(lines), encoding="utf-8")
        printer.job_lines = lines
        state = power_loss_state(file_position=lost_at, cancelled=["PART_1"], gcode_position=(45, 80, 2.0, 0),
                                 toolhead=(45, 80, 2.0, 0))
        printer.command("SDCARD_POWER_OFF_CONTINUES_PINT_FILE STATE=%s" % (state,))
    return [("power-loss resume of a print with a cancelled part", resume)]


def _paused_restart_steps(run):
    """Issue #655: the operator pauses a print, which raises and parks the head, Klipper restarts, and the power-loss
    resume carries the print on. The pause comes from the operator, not the file, so the resume, which restarts the
    file up to 4 KiB back, doesn't pause again."""
    lines = _power_loss_lines(run.printer_id)
    lines.insert(5 + WALL_LINES - 20, "_ORDERING_OPERATOR_PAUSE")
    paused = []

    def operator_pause(gcmd):
        if paused:
            return
        paused.append(True)

        def pause(eventtime):
            # As the console's PAUSE from Moonraker: an error goes back to the operator.
            try:
                run.printer.gcode.run_script("PAUSE")
            except run.printer.command_error:
                pass
        pause.ordering_actor = "flow"
        run.printer.reactor.register_callback(pause)

    def restart_and_resume(r):
        # The restarted printer doesn't know the test's pause command and passes over it as Klipper does.
        r.restart_with_power_loss_resume()
    run.printer.gcode.register_command("_ORDERING_OPERATOR_PAUSE", operator_pause)
    return [("start position", _ready_to_print), print_text("print the operator pauses", "\n".join(lines)),
            wait(10.), ("Klipper restart and the power-loss resume", restart_and_resume)]


def _box_command_steps(text):
    def steps(run):
        return [command(text)]
    return steps


def _box_heat_steps(run):
    return [command("BOX_START_DRYING BOX=1 TEMP=50 TIME=1"), ("start position", _ready_to_print),
            print_text("whole print", whole_print(run.printer_id)), wait(1200.)]


def _motors_off_steps(run):
    return [command("SET_IDLE_TIMEOUT TIMEOUT=900"), ("start position", _ready_to_print),
            print_text("short print", "G1 X160 Y150 E0.5 F3000\nG1 X150 Y150 E0.5 F3000\n"), wait(1000.)]


BOX_STARTS = ("box", "box_no_filament", "box_motors_off_part")
FLOWS = {flow.name: flow for flow in (
    Flow("print", _print_steps, ("no_box", "box", "box_off", "enable_box_no_box", "external_with_box", "at_chute",
                                 "after_error_cancel", "motors_off_part", "no_filament")),
    Flow("queued_print", _queued_print_steps, ("box",)),
    Flow("tool_change", _tool_change_steps, ("box", "no_box")),
    Flow("tool_change_failed", _failed_tool_change_steps, ("box_caught", "box_load_jams")),
    Flow("same_slot_change_unfinished", _same_slot_change_steps, ("box_same_slot",)),
    Flow("fed_print", _fed_print_steps, ("box",)),
    Flow("tangle", _tangle_steps, ("box", "box_auto_continue")),
    Flow("tool_without_slot", _tool_without_slot_steps, ("box",)),
    Flow("runout", _runout_steps, ("box",)),
    Flow("runout_auto_continue", _auto_continue_steps, ("box_auto_continue",)),
    Flow("runout_purge", _purge_steps, ("box_ran_out",)),
    Flow("external_runout", _external_runout_steps, ("external_with_box",)),
    Flow("hub_runout", _hub_runout_steps, ("box_auto_reload",)),
    Flow("pause_resume", _pause_resume_steps, ("no_box", "box")),
    Flow("external_load_resume", _external_load_resume_steps, ("no_box",)),
    Flow("pause_cancel", _pause_cancel_steps, ("no_box", "box")),
    Flow("cancel", _cancel_printing_steps, ("no_box", "box")),
    Flow("power_loss_resume", _power_loss_steps, ("power_lost",)),
    Flow("paused_restart", _paused_restart_steps, ("no_box",)),
    Flow("box_load", _box_command_steps("LOAD_FILAMENT_CONTROL SLOT=1"), ("box", "box_no_filament")),
    Flow("box_unload", _box_command_steps("UNLOAD_FILAMENT_CONTROL SLOT=0"), BOX_STARTS),
    # The unload stops paused, and FLOW_STOP or FLOW_RETRY ends it (issues #348 and #174).
    Flow("box_unload_caught", _box_command_steps("UNLOAD_FILAMENT_CONTROL SLOT=0 COLD=0"), ("box_caught",)),
    Flow("box_cut", _box_command_steps("OPTIMIZED_CUT_FILAMENT"), ("box",)),
    Flow("box_eject", _box_command_steps("EJECT_FILAMENT_CONTROL SLOT=0"), ("box", "box_motors_off_part")),
    Flow("external_unload", _box_command_steps("UNLOAD_FILAMENT_CONTROL SLOT=16"),
         ("external_with_box", "box_motors_off_part")),
    # Heated, as QIDI's own unload is and as COLD=0 asks: its heat step homes (issue #563).
    Flow("external_unload_hot", _box_command_steps("UNLOAD_FILAMENT_CONTROL SLOT=16 COLD=0"),
         ("external_motors_off_part",)),
    Flow("box_heat_across_print_end", _box_heat_steps, ("box",)),
    Flow("motors_off", _motors_off_steps, ("no_box",)),
    # The load-cell check on an idle, cold printer, through QIDI's WEIGHTING_DEBUG_QUERY.
    Flow("probe_test", _box_command_steps("VO_TEST_PROBE CONFIRM=1"), ("no_box",)),
    # The bed soak test, which homes, wipes, levels, and meshes until the bed settles, about 18 minutes here.
    Flow("bed_soak", lambda run: [command("VO_BED_SOAK BED=60"), wait(1200.)], ("no_box",)),
    # The external spool's load after a print, as QIDI's three M604 commands. QIDI's own homed Z onto the part.
    Flow("external_load", _box_command_steps("M604 T0 S220\nM604 T1 S220\nM604 T2 S220"),
         ("external_motors_off_part",)),
    # The Q2's cold cut, as test_q2_cut_and_unload's.
    Flow("q2_cut", _box_command_steps("VO_CUT_FILAMENT"), ("no_box", "motors_off_part"), printers=("q2",)),
)}
# Flows design.md lists that the stand-ins can't run, with why.
NOT_RUN = {
    "resonance sweep": "vo_resonance_sweep reads the accelerometer through Klipper's MCU, which the harness has no "
                       "stand-in for",
    "Shake&Tune": "vo_shaketune measures through the accelerometer and writes its graphs from MCU data the harness "
                  "doesn't model",
    "phase correction": "vo_phase_correction calibrates from the closed-loop drivers' encoder replies, which the "
                        "harness doesn't model",
    "chopper tuning": "vo_chopper_tuning measures through the accelerometer and writes the X/Y drivers' chopper registers, "
                      "which the harness has no stand-ins for",
}


def applies(flow: Flow, start: StartState, printer_id: str) -> bool:
    return printer_id in flow.printers and start.name in flow.starts


def build(printer_id: str, start: StartState, *, slow_ready=0.) -> FlowPrinter:
    printer = FlowPrinter(printer_id, box=start.box(), variables=dict(start.variables),
                          filament_detected=start.filament, slow_ready=slow_ready)
    if start.prepare is not None:
        start.prepare(printer)
    return printer
