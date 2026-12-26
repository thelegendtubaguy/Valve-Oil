"""Stand-ins for QIDI's compiled modules (multi_color_controller.so, box_extras.so, box_stepper.so, box2base.so,
box485, ai_func_manager).

Each behaviour carries its evidence: what was run or captured, on which firmware, and when. Where that evidence
still lives in openspec/observations/, the stand-in cites it there; a stand-in that is the only record says so in
full. Harness runs mean QIDI's compiled module run against fake Klipper objects; runtime means captured on a printer.

With Valve Oil installed, vo_box_motion runs the Box flows and takes QIDI's Box commands and triggers, so these hold
what it still uses of QIDI's modules (the slots, sensors, card readers, saved state, and status), the parts QIDI's own
code runs on after an uninstall, and the triggers a test shows are cut. A QIDI command or step no test needs fails the
flow with "has no stand-in", so a flow never passes by reaching vendor code Valve Oil should have replaced. What was
recorded of those is in openspec/observations/qidi-box/state-and-commands.md.

Builds: Max 4 01.01.07.01 box_extras.so sha256 0878b5b9..., multi_color_controller.so b7e3bc21... (also the Plus 5
01.01.02.01's), box2base.so d1cd52e4...; the Smart 5's multi_color_controller.so caee552f....

The Max 4's flows run firmware 01.01.07.02 (box_extras.so e0559288..., multi_color_controller.so f87e3141...,
box_stepper.so aedb3ea8..., box485_multicolor.so e5c297a6...). Its differences from 01.01.07.01 are
static-recovered (2026-11-24): the modules' string tables, symbols, and disassembly were compared, without running
them in the harness or tracing them on a printer. Each stand-in gates them on the module build that has them, as
installer/package.yaml pins it for the printer's firmware (Vendor.controller_0702, box485_0702),
and labels them; builds without them, the Plus 5's and Smart 5's 01.01.02.01, keep the recorded behaviour.
box_stepper.so's load and unload are unchanged. The Q2 01.01.03.04 multi_color_controller.so and box485_multicolor.so
are the Max 4 01.01.07.02 builds; its box_extras.so and box_stepper.so are builds of their own. What Klipper needs to
start with them is modelled (BoxExtrasQ2, box_modules), and the rest runs on the recorded earlier behaviour, with the load's recovery (BoxStepper.extruder_load_single_func) added.
That build of box_stepper.so has no sync_unbind_extruder (static, from its function names), which the stand-in still
has.
"""
from __future__ import annotations

import configparser
import importlib
import json
import sys
import types
from dataclasses import dataclass, field
from pathlib import Path

from installer.runtime import box_config
from installer.tests.gcode_flow import box_hardware, hardware
from installer.tests.gcode_flow.hardware import HarnessGap
from installer.tests.helpers import REPO_ROOT
from installer.tests.klipper_fakes import BoxAutoFeed

EMPTY_SLOT = "slot16"
# Box flows QIDI's TaskQueueManager.FLOW_MAP holds on 01.01.07.01 (harness, 2026-10-28, read from the module).
FLOW_MAP = {
    0: [],
    1: ["BOX_HEAT", "BOX_LOAD", "BOX_WIPE"],
    2: ["BOX_HEAT", "BOX_CUT", "BOX_UNLOAD", "BOX_LOAD", "BOX_WIPE"],
    3: ["BOX_HEAT", "BOX_CUT", "BOX_UNLOAD"],
    4: ["BOX_EJECT"],
    5: ["BOX_HEAT", "BOX_CUT", "BOX_UNLOAD", "BOX_EJECT"],
    6: ["EXT_HEAT", "EXT_BITE", "EXT_LOAD", "EXT_WIPE"],
    7: ["EXT_HEAT", "EXT_CUT", "EXT_UNLOAD"],
    8: ["EXT_HEAT", "EXT_CUT", "EXT_UNLOAD", "BOX_HEAT", "BOX_LOAD", "BOX_WIPE"],
    9: ["BOX_HEAT", "BOX_CUT", "BOX_UNLOAD", "EXT_HEAT", "EXT_BITE", "EXT_LOAD", "EXT_WIPE"],
    10: ["BOX_HEAT", "BOX_UNLOAD", "BOX_LOAD", "BOX_WIPE"],
    11: ["BOX_HEAT", "BOX_UNLOAD", "BOX_EJECT"],
    12: ["BOX_HEAT", "BOX_UNLOAD", "EXT_HEAT", "EXT_BITE", "EXT_LOAD", "EXT_WIPE"],
    13: ["BOX_CUT", "BOX_UNLOAD", "BOX_LOAD"],
}
# The Smart 5's multi_color_controller.so caee552f... has the same flows without EXT_BITE: its EXT_LOAD waits for
# the filament instead (harness, 2026-12-09, read from the module).
SMART5_FLOW_MAP = {flow: [step for step in steps if step != "EXT_BITE"] for flow, steps in FLOW_MAP.items()}
# On 01.01.07.01 QIDI's compiled Box modules register, by gcode.commands on a two-Box Max 4 (runtime, 2026-10-19):
# T_MANAGER, EXTRUDER_LOAD, EXTRUDER_UNLOAD, SLOT_UNLOAD, UNLOAD_FILAMENT, UNLOAD_FILAMENT_CONTROL,
# LOAD_FILAMENT_CONTROL, EJECT_FILAMENT_CONTROL, TRY_RESUME_PRINT, INIT_RFID_READ, CLEAR_FLUSH, CLEAR_OOZE,
# BOX_PRINT_START, TOOL_CHANGE_START, TOOL_CHANGE_END, AUTO_RELOAD_FILAMENT, DISABLE_BOX_HEATER, FLOW_RETRY,
# FLOW_STOP, INTERNAL_BOX_UNLOAD, and QUERY_CURRENT_BOX_CHANNEL_FILAMENT, and not CUT_FILAMENT or UNLOAD_T<n>,
# which the slicer packs still send and Klipper drops. 01.01.07.02 adds, static-recovered from the constructors'
# register_command calls: EXTRUSION_AND_FLUSH and SET_BOX_BELONG_WITH_ATTR (MultiColorController), and BOX_DIAG and
# BOX_DIAG_RESET (box485's Box485Manager, loaded by [box485] whatever is attached); stock 01.01.07.02 filament.cfg
# renames its EXTRUSION_AND_FLUSH macro to CHECK_HOTEND_AND_FLUSH to make room. A macro of one of these names stops
# Klipper at start with "already registered", as on the printer. Those with no stand-in, because Valve Oil runs them
# itself or their behaviour isn't recorded:
UNMODELLED_COMMANDS = (
    "EXTRUDER_LOAD", "EXTRUDER_UNLOAD", "SLOT_UNLOAD", "UNLOAD_FILAMENT", "CLEAR_FLUSH",
    "CLEAR_OOZE", "AUTO_RELOAD_FILAMENT", "INTERNAL_BOX_UNLOAD", "QUERY_CURRENT_BOX_CHANNEL_FILAMENT", "READ_RFID",
    "UPDATE_FILAMENT_INFORMATION", "T_MANAGER", "TRY_RESUME_PRINT", "FLOW_RETRY", "FLOW_STOP", "BOX_PRINT_START",
    "TOOL_CHANGE_START", "TOOL_CHANGE_END", "CLEAR_TOOLCHANGE_STATE",
)
UNMODELLED_COMMANDS_0702 = ("SET_BOX_BELONG_WITH_ATTR",)
BOX485_COMMANDS_0702 = ("BOX_DIAG", "BOX_DIAG_RESET")
# The Q2 01.01.03.04's box_extras.so registers them too.
BOX_EXTRAS_COMMANDS_Q2 = ("BUFFER_MONITORING", "INIT_SYNC_BUFFER_STATE")
# What QIDI's print_sensor_state_to_log says for a code a stand-in reports; it sends `!! <message>` (harness,
# 2026-10-31). openspec/observations/qidi-box/state-and-commands.md, Error surface, lists every code.
CODES = {
    "QDE_004_005": "",
    "QDE_004_006": "Extruder loading failure.",
    "QDE_004_008": "Extruder unloading failure.",
    # 01.01.07.02 sends it where 01.01.07.01 responded `can not recognize the loaded filament` (static-recovered).
    "QDE_004_021": "Unable to recognize loaded filament.",
    # The load-cell check's failure (harness, 2026-12-21).
    "QDE_004_024": "The filament failed to enter the extruder.",
}
# The module builds whose stand-in behaviour differs from the recorded one (the Max 4 01.01.07.02's), by path under
# klippy/; Vendor reads which the printer has from its firmware's pins in installer/package.yaml.
CONTROLLER_0702 = "f87e3141e1d4a6cc393b3fd6bc09f185490dd2cc641ac385eac74d91426d40a0"
BOX485_0702 = "e5c297a63300a181898daad85934ee1f9bd25c7909b871f1674aaa88b326e78c"
# The Q2 01.01.03.04's box_extras.so, which registers BOX_EXTRAS_COMMANDS_Q2.
BOX_EXTRAS_Q2 = "9246a7cd4508660bd1f137afa46835102bbb8116af4eb9f72735ffa1530883ab"
# The Smart 5 01.01.02.01's multi_color_controller.so, whose flows have no EXT_BITE.
CONTROLLER_SMART5 = "caee552ffb7734e7ef3fd3b861ef5bad6f22e2bdacdf34a586de21fdaf316370"
UNKNOWN_FILAMENT_TOP = 240.
# The hub sensor, a button box_extras registers; Vendor.hub_slot presses it when the hub fills or clears.
HUB_PIN = "mcu_box1:hub"
# Seconds between the turns of QIDI's drying (harness, 2026-11-16).
DRYING_INTERVAL = 300.


@dataclass
class BoxSetup:
    """The Box side of a printer: how many USB Boxes box.cfg lists, Use QIDI Box, which slot each tool maps to, which
    slot QIDI has as loaded, the tool the last change went to, and where filament physically is."""

    boxes: int = 0
    enable_box: int = 0
    tools: dict = field(default_factory=dict)
    loaded_slot: str = EMPTY_SLOT
    current_tool: int = -1
    # The slot whose filament is at the Box hub; by default the loaded slot's.
    hub: str | None = "loaded"
    # Slots with filament at their inlet; by default every slot a tool maps to and the loaded slot.
    inlets: frozenset | None = None
    # Filament held at the toolhead, so pulling back never clears the toolhead sensor (issue #348).
    caught: bool = False
    # An error a Box motor raises during an unload, such as a homing timeout.
    unload_error: str | None = None
    # A load's stall: QDE_004_006, the toolhead sensor never tripping, or QDE_004_024, the load cell never
    # responding. With load_recovers_at the stall clears at that step of QIDI's recovery instead: "first_retry",
    # "second_retry", or "last_push" for QDE_004_006, and "second_check" for QDE_004_024.
    load_failure: str | None = None
    load_recovers_at: str | None = None
    auto_reload_detect: int = 0
    # How far back each slot's filament moves on its own motor before its tip passes the inlet sensor, in mm: 20 for a
    # slot not listed, and never with None.
    inlet_ends: dict = field(default_factory=dict)
    # The firmware version each Box MCU reports.
    box_firmware: str = box_hardware.VALVE_OIL_FIRMWARE

    def write_config(self, config_root: Path, *, qidi_q2: bool = False):
        """The box.cfg Valve Oil's Box monitor writes on every printer, or the one QIDI's Q2 app writes."""
        monitor = box_config.monitor()
        serials = [f"/dev/serial/by-id/usb-Klipper_QIDI_BOX_V2_1.2.1_B0X{i + 1}-if00" for i in range(self.boxes)]
        (config_root / "box.cfg").write_text(monitor.generate(
            serials, monitor.Q2_EXTRAS_TEMPLATE if qidi_q2 else monitor.EXTRAS_TEMPLATE), encoding="utf-8")

    def hub_slot(self):
        if self.hub == "loaded":
            return None if self.loaded_slot == EMPTY_SLOT else self.loaded_slot
        return self.hub

    def inlet_slots(self):
        if self.inlets is not None:
            return set(self.inlets)
        slots = set(self.tools.values())
        if self.loaded_slot != EMPTY_SLOT:
            slots.add(self.loaded_slot)
        return slots


def write_saved_variables(path: Path, box: BoxSetup, extra: dict):
    parser = configparser.ConfigParser()
    parser.read(path)
    if not parser.has_section("Variables"):
        parser.add_section("Variables")
    values = {"box_count": box.boxes, "enable_box": box.enable_box, "last_load_slot": box.loaded_slot,
              "extrude_state": box.current_tool,
              # A load leaves slot_sync on the slot; without one it's slot-1.
              "slot_sync": box.loaded_slot if box.loaded_slot not in (EMPTY_SLOT, None)
              and box.hub_slot() == box.loaded_slot else "slot-1",
              "auto_reload_detect": box.auto_reload_detect}
    for tool in range(16):
        values[f"value_t{tool}"] = box.tools.get(tool, "")
    values.update(extra)
    for name, value in values.items():
        parser.set("Variables", name, repr(value))
    with open(path, "w", encoding="utf-8") as handle:
        parser.write(handle)


def box_modules(q2: bool) -> dict:
    """box_extras.so and box_stepper.so as Valve Oil's modules import them, with classes of this printer's own, since
    Valve Oil adds to them. The Q2 01.01.03.04's box_stepper.so (a4605558...) has no get_stepper_enable_pin (harness,
    2026-12-23); the other builds return the slot's enable_pin."""
    extras = type("BoxExtras", (BoxExtrasQ2 if q2 else BoxExtras,), {})
    methods = {} if q2 else {"get_stepper_enable_pin": lambda self: self.enable_pin}
    stepper = type("BoxExtruderStepper", (BoxStepper,), methods)
    return {"box_extras": types.SimpleNamespace(BoxExtras=extras),
            "box_stepper": types.SimpleNamespace(BoxExtruderStepper=stepper)}


def _slot_number(slot):
    return int(slot[4:]) if isinstance(slot, str) and slot.startswith("slot") and slot[4:].isdigit() else None


class Task:
    """multi_color_controller's FlowTask: the flow, its steps left, the step running or failed, and whether it's
    paused on that step."""

    def __init__(self, flow_id, steps):
        self.flow_id = flow_id
        self.queue = list(steps)
        self.index = 0
        self.current_step = ""
        self.is_paused = False
        self.is_cancelled = False

    @property
    def current_queue(self):
        return self.queue[self.index:]

    def status(self):
        return {"flow_id": self.flow_id, "current_queue": list(self.current_queue),
                "current_step": self.current_step, "is_paused": self.is_paused}


class TaskQueueManager:
    """multi_color_controller's TaskQueueManager (harness, 2026-10-28 to 2026-11-06).

    - start_flow runs the flow's steps in order through method_map, the adapter's bound step methods, which take no
      arguments; a truthy result goes on to the next step.
    - A step that returns False responds `Step <step> failed. Pausing flow.` and leaves the task paused on that
      step; the command that started the flow returns then. Starting another flow while one is paused replaces it.
    - A step that raises propagates out of start_flow and retry, leaving the task on that step with is_paused false.
    - After the last step it runs the completion callback, then clears current_flow_temp and the task.

    Its retry and stop, which FLOW_RETRY and FLOW_STOP run, have no stand-in; Valve Oil takes both commands."""

    def __init__(self, gcode, flow_map=FLOW_MAP):
        self.gcode = gcode
        self.FLOW_MAP = flow_map
        self.current_task = None
        self.current_flow_temp = None
        self.method_map = {}
        self.on_complete = None

    def clear_flow_parameters(self):
        self.current_flow_temp = None

    def start_flow(self, flow_id, on_complete=None):
        self.current_task = Task(flow_id, self.FLOW_MAP[flow_id])
        self.on_complete = on_complete
        return self._run()

    def _run(self):
        task = self.current_task
        while task.index < len(task.queue):
            step = task.queue[task.index]
            task.current_step = step
            if not self.method_map[step]():
                task.is_paused = True
                self.gcode.respond_info("Step %s failed. Pausing flow." % (step,))
                return False
            task.index += 1
        if self.on_complete is not None:
            self.on_complete(task)
        self.clear_flow_parameters()
        self.current_task = None
        return True


class BoxExtras:
    """box_extras.so's BoxExtras: its status, and the hub sensor with the runout watch it starts."""

    def __init__(self, vendor):
        self.vendor = vendor
        # Off while QIDI's RELOAD_ALL runs slots to the hub (static-recovered, 2026-12-12, box_extras.so
        # e0559288...); the inlet callback reads it.
        self.can_load_slot = True
        # The runout watch b_button_callback arms: the slot, and the extruder position to send AUTO_RELOAD_FUNC at.
        self.auto_reload_loaded_slot = EMPTY_SLOT
        self.auto_reload_execution_e_pos = None
        self.auto_reload_e_pos_timer = None

    @property
    def b_endstop_state(self):
        # The hub sensor: 0 with filament, 1 clear (harness, 2026-10-30).
        return 1 if self.vendor.hub_slot is None else 0

    @b_endstop_state.setter
    def b_endstop_state(self, state):
        # QIDI's b_button_callback keeps the sensor's state here, and so does Valve Oil's hub cut. The stand-in reads
        # it from the filament at the hub instead, which the same sensor reports.
        pass

    def get_status(self, eventtime=None):
        variables = self.vendor.variables()
        # Each Box's dry_state is 1 only while QIDI's own timed drying runs on it (runtime, 2026-11-16 and
        # 2026-11-23), which vo_box_heat never lets start.
        boxes = [{"dry_state": int(number + 1 in self.vendor.drying)} for number in range(self.vendor.setup.boxes)]
        return {"last_load_slot": variables.get("last_load_slot", EMPTY_SLOT),
                "loaded_slot": variables.get("last_load_slot", EMPTY_SLOT),
                "is_tool_change": False, "boxes": boxes, "buffer": {}, "auto_refill": 0}

    def b_button_callback(self, eventtime, state):
        """The hub sensor's button callback; state 1 is clear. Only the runout watch it arms is modelled (harness,
        2026-12-14, box_extras.so on the Max 4 01.01.07.02, the real module polling a simulated print). When the hub
        clears while printing with auto_reload_detect 1 and the toolhead sensor detecting filament, it keeps
        last_load_slot as auto_reload_loaded_slot, the extruder's position plus 650 mm (550 mm on the Plus 5 and Smart
        5) as auto_reload_execution_e_pos, and starts auto_reload_e_pos_timer at once."""
        vendor = self.vendor
        variables = vendor.variables()
        printing = vendor.printer.lookup_object("print_stats").get_status(eventtime)["state"] == "printing"
        loaded = variables.get("last_load_slot", EMPTY_SLOT)
        if not (state and printing and variables.get("auto_reload_detect", 0) == 1 and vendor.toolhead_detects()
                and loaded in vendor.steppers) or self.auto_reload_e_pos_timer is not None:
            return
        distance = 550. if vendor.printer.printer_id in ("plus5", "smart5") else 650.
        self.auto_reload_loaded_slot = loaded
        self.auto_reload_execution_e_pos = self._e_position(eventtime) + distance
        reactor = vendor.printer.get_reactor()
        self.auto_reload_e_pos_timer = reactor.register_timer(self._auto_reload_e_pos_timer, reactor.NOW)

    def _e_position(self, eventtime):
        # QIDI reads the extruder's find_past_position at the print time of now.
        return self.vendor.printer.lookup_object("extruder").find_past_position(eventtime)

    def _auto_reload_e_pos_timer(self, eventtime):
        """Checks the extruder every second; at or past auto_reload_execution_e_pos it stops and
        _execute_auto_reload sends `AUTO_RELOAD_FUNC SLOT=<slot>` with run_script(), so it waits for the G-code lock
        (harness, 2026-12-14). Where else the watch stops isn't recorded; here it also stops when the print ends."""
        vendor = self.vendor
        reactor = vendor.printer.get_reactor()
        state = vendor.printer.lookup_object("print_stats").get_status(eventtime)["state"]
        reached = self._e_position(eventtime) >= self.auto_reload_execution_e_pos
        if not reached and state in ("printing", "paused"):
            return eventtime + 1.
        reactor.unregister_timer(self.auto_reload_e_pos_timer)
        self.auto_reload_e_pos_timer = None
        if reached:
            vendor.gcode.run_script("AUTO_RELOAD_FUNC SLOT=%s" % (self.auto_reload_loaded_slot,))
        return reactor.NEVER


# QIDI's load recovery (BoxStepper.extruder_load_single_func), as each printer's box_stepper.so sends it (harness,
# 2026-12-21: Max 4 01.01.07.02 aedb3ea8..., Plus 5 01.01.02.02 c622d664..., Smart 5 01.01.02.01 6adf93a0..., Q2
# 01.01.03.04 a4605558...). The toolhead's move to each retry position; the Q2's build has one.
LOAD_RETRY_MOVES = {
    "max4": ("G1 Y380 F9000\nG1 X30 F9000\nG1 X30 Y30 F15000\nM400",
             "G1 Y30 F9000\nG1 X390 F9000\nG1 X390 Y30 F15000\nM400"),
    "plus5": ("G1 Y315 F9000\nG1 X30 F9000\nG1 X30 Y30 F15000\nM400",
              "G1 Y30 F9000\nG1 X315 F9000\nG1 X315 Y30 F15000\nM400"),
    "smart5": ("G1 Y180 F9000\nG1 X3 F9000\nG1 X3 Y3 F15000\nM400",
               "G1 Y3 F9000\nG1 X150 F9000\nG1 X150 Y3 F15000\nM400"),
    "q2": ("G1 Y270 F9000\nG1 X0 F9000\nG1 X0 Y17 F15000\nM400",),
}
# The shake after the retries, with the slot geared to the extruder: 6.5 mm on each fast stroke and 1 mm slowly
# after it, along Y and then along X.
LOAD_STALL_SHAKES = {
    "max4": "M204 S10000\nG1 X30 Y30 F15000\nG1 X30 Y190 F15000\nM204 S10000\nM83\nG1 X30 Y255 F21000\nG1 P1000\n"
            "G1 X30 Y125 E6.5 F30000\nG1 E1 F60\nG1 X30 Y255 E6.5 F30000\nG1 E1 F60\nG1 X30 Y380 F21000\n"
            "G1 X255 F30000\nG1 X125 E6.5 F30000\nG1 E1 F60\nG1 X255 E6.5 F30000\nG1 E1 F60\nG1 X30 Y380 F21000\n"
            "G1 X30 Y190 F21000\nM400\n",
    "plus5": "M204 S10000\nG1 X30 Y30 F15000\nG1 X30 Y120 F15000\nM204 S10000\nM83\nG1 X30 Y225 F21000\nG1 P1000\n"
             "G1 X30 Y95 E6.5 F30000\nG1 E1 F60\nG1 X30 Y225 E6.5 F30000\nG1 E1 F60\nG1 X30 Y315 F21000\n"
             "G1 X225 F30000\nG1 X95 E6.5 F30000\nG1 E1 F60\nG1 X225 E6.5 F30000\nG1 E1 F60\nG1 X30 Y315 F21000\n"
             "G1 X30 Y160 F21000\nM400\n",
    "smart5": "M204 S10000\nG1 X3 Y3 F15000\nG1 X3 Y25 F15000\nM204 S10000\nM83\nG1 X3 Y155 F21000\nG1 P1000\n"
              "G1 X3 Y25 E6.5 F30000\nG1 E1 F60\nG1 X3 Y155 E6.5 F30000\nG1 E1 F60\nG1 X3 Y180 F21000\n"
              "G1 X155 F30000\nG1 X25 E6.5 F30000\nG1 E1 F60\nG1 X155 E6.5 F30000\nG1 E1 F60\nG1 X3 Y180 F21000\n"
              "G1 X3 Y90 F21000\nM400\n",
    "q2": "M204 S10000\nG1 X0 Y135 F15000\nM83\nM204 S10000\nM83\nG1 X0 Y200 F21000\nG1 P1000\n"
          "G1 X0 Y70 E6.5 F30000\nG1 E1 F60\nG1 X0 Y200 E6.5 F30000\nG1 E1 F60\nG1 X0 Y270 F21000\n"
          "G1 X200 F30000\nG1 X70 E6.5 F30000\nG1 E1 F60\nG1 X200 E6.5 F30000\nG1 E1 F60\nG1 X0 Y270 F21000\n"
          "G1 X0 Y135 F21000\nM400",
}
# The shake after a failed load-cell check, still geared: 3 mm on each stroke, ending at the chute. The missing
# newline in "M400M204" is QIDI's: Klipper runs M400 and drops the M204. The Q2's build has no load-cell check.
LOAD_CELL_SHAKES = {
    "max4": "G1 Y380 F9000\nG1 X30 F9000\nG1 X30 Y190 F15000\nM400M204 S10000\nM83\nG1 X30 Y255 F21000\nG1 P1000\n"
            "G1 X30 Y125 E3 F30000\nG1 X30 Y255 E3 F30000\nG1 X30 Y380 F21000\nG1 X255 F30000\n"
            "G1 X125 E3 F30000\nG1 X255 E3 F30000\nG1 X30 Y380 F21000\nG1 X30 Y190 F21000\nM400\nMOVE_TO_TRASH\n",
    "plus5": "G1 Y315 F9000\nG1 X30 F9000\nG1 X30 Y120 F15000\nM400M204 S10000\nM83\nG1 X30 Y225 F21000\n"
             "G1 P1000\nG1 X30 Y95 E3 F30000\nG1 X30 Y225 E3 F30000\nG1 X30 Y315 F21000\nG1 X225 F30000\n"
             "G1 X95 E3 F30000\nG1 X225 E3 F30000\nG1 X30 Y315 F21000\nG1 X30 Y160 F21000\nM400\nMOVE_TO_TRASH\n",
    "smart5": "G1 Y180 F9000\nG1 X3 F9000\nG1 X3 Y25 F15000\nM400M204 S10000\nM83\nG1 X3 Y155 F15000\nG1 P1000\n"
              "G1 X3 Y25 E3 F15000\nG1 X3 Y155 E3 F15000\nG1 X3 Y180 F15000\nG1 X155 F15000\nG1 X25 E3 F15000\n"
              "G1 X155 E3 F15000\nG1 X3 Y180 F15000\nG1 X3 Y90 F15000\nM400\nMOVE_TO_TRASH\n",
}
# One load-cell check's extrusions, sent one at a time until the load cell responds: 140 mm at most.
LOAD_CELL_CHECK = ("G1 E25 F300\nM400", "G1 E5 F300\nM400", "G1 E10 F600\nM400") + (
    "G1 E5 F300\nM400", "G1 E20 F900\nM400") * 4
# The load-cell threshold, mV: QIDI's default, how much a failed check lowers it, and the lowest it goes.
DIFF_MV, DIFF_MV_STEP, DIFF_MV_FLOOR = .1, .01, .07


class BoxExtrasQ2(BoxExtras):
    """The Q2 01.01.03.04's build, which reads the buffer switch itself, through Klipper's buttons, with a required
    buffer_pin (harness, 2026-12-23, box_extras.so 9246a7cd...; a Q2's klippy.log, issue #919)."""

    def buffer_button_callback(self, eventtime, state):
        raise HarnessGap("QIDI's buffer_button_callback has no stand-in")


class BoxStepper:
    """box_stepper.so's BoxExtruderStepper for one slot: its motor and sensors, which Valve Oil uses, and
    QIDI's own load, unload, and slot_sync, which run after an uninstall."""

    def __init__(self, vendor, slot, mcu):
        self.vendor = vendor
        self.slot = self.stepper_name = slot
        self.number = _slot_number(slot)
        self.gcode = vendor.gcode
        self.extruder_stepper = _ExtruderStepper(vendor.printer, vendor.hardware.add_slot(slot, mcu))
        self.stepper = self.extruder_stepper.stepper
        # The slot's inlet endstop (box_hardware.Endstop); box_stepper.so's name for it.
        self.r_endstop = vendor.hardware.inlets[slot]
        self.enabled = False
        # Plain attributes on the instance (runtime, 2026-10-26: slot_not_unload; the rest static-recovered,
        # 2026-12-12, box_stepper.so aedb3ea8..., from the inlet callback's attribute reads). QIDI's own drying, the
        # only thing that sets is_drying, never starts with Valve Oil's box_heat.
        self.slot_not_unload = True
        self.is_drying = False
        self.next_cmd_time = 0.

    @property
    def b_endstop(self):
        """The hub endstop every slot shares (box_hardware.Endstop, also QIDI's BoxEndstop); box_stepper.so's name."""
        return self.vendor.hardware.hub

    @property
    def e_endstop(self):
        """The toolhead feed sensor's endstop every slot shares; box_stepper.so's name."""
        return self.vendor.hardware.toolhead

    @property
    def r_endstop_state(self):
        """The inlet sensor as QIDI keeps it: 0 with filament at the inlet, 1 clear (harness,
        openspec/observations/qidi-box/state-and-commands.md)."""
        return 0 if self.slot in self.vendor.inlets else 1

    @r_endstop_state.setter
    def r_endstop_state(self, state):
        if state:
            self.vendor.inlets.discard(self.slot)
        else:
            self.vendor.inlets.add(self.slot)

    def get_status(self, eventtime=None):
        # The slot's inlet sensor, r_endstop_state, published as runout_button: 0 with filament at the inlet
        # (harness, openspec/observations/qidi-box/state-and-commands.md). rfid_state isn't modelled.
        return {"runout_button": self.r_endstop_state}

    def runout_button_callback(self, eventtime, state):
        """The inlet sensor's callback, registered with Klipper's buttons (static-recovered, 2026-12-12, box_stepper.so
        aedb3ea8..., Max 4 01.01.07.02; the Plus 5's, Smart 5's, and Q2's builds read the same names): with is_drying
        set it returns at once. Otherwise it sets r_endstop_state to the state, and while printing with the inlet
        clear adds 1 to runout_<n>; it saves slot<n> 0 when clear and 3 with filament through box_extras' own save,
        not G-code. Then, only while box_extras.can_load_slot and slot_not_unload are both set, it sends
        `RELOAD_ALL RFID=1 FIRST=<n>` and `M400` with run_script(), in any print state. The Q2's build also resets
        the slot's rotation distance and the Box buffer's state in the printing branch, which isn't modelled."""
        vendor = self.vendor
        if self.is_drying:
            return
        self.r_endstop_state = state
        printing = vendor.printer.lookup_object("print_stats").get_status(eventtime)["state"] == "printing"
        if printing and state:
            name = "runout_%d" % (self.number,)
            vendor.save_direct(name, vendor.variables().get(name, 0) + 1)
        vendor.save_direct(self.slot, 0 if state else 3)
        if vendor.box_extras.can_load_slot and self.slot_not_unload:
            self.gcode.run_script("RELOAD_ALL RFID=1 FIRST=%d\nM400\n" % (self.number,))

    def cmd_detect_auto_reload_func(self, gcmd):
        """AUTO_RELOAD_FUNC SLOT=slot<n>, a mux command each slot registers (harness, 2026-12-14, box_stepper.so and
        box_extras.so on all four printers). box_extras starts watching the loaded slot when the hub sensor clears
        mid-print with auto_reload_detect 1 and the toolhead sensor detecting filament, and sends it after another
        650 mm of extrusion (550 mm on the Plus 5 and Smart 5), as BoxExtras.b_button_callback does here. Valve Oil
        cuts the hub sensor and takes the command, so the toolhead sensor takes the runout.

        It returns at once unless the toolhead sensor detects filament, the slot's inlet is clear, the print is
        printing, and last_load_slot is the slot. Then it sends PAUSE. Here it ends there, with the print paused in
        the background, which is what a missing cut would do to a print. The purge, the pick of the next slot
        (switch_next_slot), and the resume that follow are in openspec/observations/qidi-box/state-and-commands.md,
        Tool change after a slot runs out."""
        vendor = self.vendor
        now = vendor.printer.get_reactor().monotonic()
        printing = vendor.printer.lookup_object("print_stats").get_status(now)["state"] == "printing"
        if not (vendor.toolhead_detects() and self.slot not in vendor.inlets and printing
                and vendor.variables().get("last_load_slot") == self.slot):
            return
        vendor.auto_reloads.append(self.slot)
        vendor.script("PAUSE")

    def do_home(self, *args):
        """A slot home toward a sensor; here a second of Box time."""
        reactor = self.vendor.printer.get_reactor()
        reactor.pause(reactor.monotonic() + 1.)

    def cmd_RUN_STEPPER(self, gcmd):
        """RUN_STEPPER STEPPER=<slot>, which QIDI's drying sends, runs do_move(-50, 80, 50), dwell(0.5), and
        disable_stepper() (harness, 2026-11-16)."""
        self.do_move(-50, 80, 50)
        self.dwell(.5)
        self.disable_stepper()

    def dwell(self, delay):
        reactor = self.vendor.printer.get_reactor()
        reactor.pause(reactor.monotonic() + delay)

    def do_move(self, distance, speed, accel, *args):
        """A slot move of DISTANCE mm, as QIDI's grab do_move(50, 80, 50), starting at the toolhead's
        get_last_move_time(), which flushes its lookahead (harness, 2026-11-16); here when it starts and how far, and
        the 2 s a 50 mm grab takes."""
        reactor = self.vendor.printer.get_reactor()
        self.vendor.printer.lookup_object("toolhead").get_last_move_time()
        self.vendor.qidi_moves.append((self.slot, reactor.monotonic(), distance))
        reactor.pause(reactor.monotonic() + 2.)

    def slot_load(self):
        """The run to the hub QIDI's RELOAD_ALL makes between prints (static-recovered, 2026-12-12, box_stepper.so
        aedb3ea8...): it refuses while printing. With filament at the hub it reports QDE_004_002 and saves the slot
        -1. Otherwise it homes on the hub (up to 3000 mm at 80 mm/s, 50 mm/s^2), backs off and feeds
        onto the hub up to 5 times, parks 260 mm back at 80 mm/s and 50 mm/s^2 (box_extras.get_value_by_key
        slot_load_length_3, _speed, and _accel; harness 2026-12-21 on the Max 4,
        Plus 5, Smart 5, and Q2 builds, where no other box_stepper method reads them), saves the slot 1 and
        last_load_slot slot16, disables the motor, and waits for moves. A hub that never triggers reports QDE_004_001 and saves -1. Here the hub
        triggers and the filament parks behind it, leaving the hub clear."""
        vendor = self.vendor
        now = vendor.printer.get_reactor().monotonic()
        if vendor.printer.lookup_object("print_stats").get_status(now)["state"] == "printing":
            return False
        if vendor.hub_slot is not None:
            vendor.report("QDE_004_002")
            vendor.save_direct(self.slot, -1)
            return False
        vendor.slot_loads.append((self.slot, vendor.box_extras.can_load_slot))
        self.do_home()
        vendor.hardware.park(self.slot)
        vendor.save_direct(self.slot, 1)
        vendor.save_direct("last_load_slot", EMPTY_SLOT)
        self.disable_stepper()
        return True

    def sync_unbind_extruder(self):
        if self.extruder_stepper.synced:
            self.extruder_stepper.sync_to_extruder("")

    def disable_stepper(self):
        self.enabled = False

    def slot_sync(self, value, sync_to_extruder=False):
        """box_stepper.so's slot_sync (harness, 2026-11-23, box_stepper.so sha256 58ee8c61..., box_autofeed.so
        03a38b45..., Max 4 01.01.07.01). With True: unbind every slot from the extruder, then box_autofeed.auto_start
        (40, 40, 18, 1, slot), 40 mm/s, 40 mm/s^2, 18 mm feeds (hub_load_v, hub_load_a, and hub_load_length, absent
        from stock saved variables), with no abort first, and save slot_sync as the slot. No slot motor is geared to
        the extruder: the Box feeds the slot whenever the buffer asks. With sync_to_extruder too, it aborts the
        auto-feed first and gears the slot to the extruder. With False: unbind every slot and abort the auto-feed. The Q2's build has no auto-feed: True
        gears the slot to the extruder (harness, 2026-12-23, box_stepper.so a4605558... on the Q2's own box.cfg)."""
        vendor = self.vendor
        autofeed = vendor.printer.lookup_object("box_autofeed", None)
        sync_to_extruder = sync_to_extruder or autofeed is None
        if autofeed is not None and (not value or sync_to_extruder):
            autofeed.auto_abort()
        for stepper in vendor.steppers.values():
            stepper.sync_unbind_extruder()
        if not value:
            return
        if sync_to_extruder:
            self.extruder_stepper.sync_to_extruder("extruder")
        else:
            autofeed.auto_start(40, 40, 18, 1, self)
        vendor.save("slot_sync", self.slot)

    def extruder_unload_single_func(self):
        """Unload from the toolhead to the Box (box_stepper.so, harness 2026-10-31 and 2026-11-20, all three
        printers' builds). The slot is geared to the extruder for the pull-back, and every extruder move is G-code
        through its own gcode attribute, never forward: G1 E-30 F300, then G1 E-120 F600 (E-100 F800 on the Plus 5's
        first attempt), then while the toolhead sensor still detects filament up to seven G1 E-10 F300. The two
        lengths come from box_extras.get_value_by_key (exl_1, exl_2). An exception from the slot's gcode during the 10 mm pulls leaves
        the function at once. With filament still at the toolhead QIDI tries twice more with toolhead moves recorded
        only for the Max 4, then reports QDE_004_008 (Extruder unloading failure); those attempts have no stand-in.
        These moves pass Klipper's extruder check, which refuses them below min_extrude_temp. With the toolhead empty
        and filament at the hub it skips the extruder and leaves slot_sync alone; otherwise it saves slot_sync slot-1
        once the slot is ungeared (harness 2026-12-23, all four printers' builds). Once the hub clears it saves last_load_slot slot16, retracts
        the slot 260 mm more at 80 mm/s and 50 mm/s^2 (extruder_unload_length_2, _speed, and _accel, harness
        2026-12-21 on all four printers' builds), disables the slot motor, and sends MOVE_TO_TRASH."""
        vendor = self.vendor
        if vendor.toolhead_detects():
            self.enabled = True
            self.extruder_stepper.sync_to_extruder("extruder")
            self.gcode.run_script_from_command("M83\nG1 E-30 F300\nM400")
            if not vendor.caught:
                vendor.printer.set_filament_detected(False)
            second = "G1 E-100 F800" if vendor.printer.printer_id == "plus5" else "G1 E-120 F600"
            self.gcode.run_script_from_command(second + "\nM400")
            for _pull in range(7):
                if not vendor.toolhead_detects():
                    break
                self.gcode.run_script_from_command("G1 E-10 F300\nM400")
            if vendor.toolhead_detects():
                raise HarnessGap("QIDI's second and third unload attempts, with filament still at the toolhead "
                                 "after seven 10 mm pulls, have no stand-in")
            self.sync_unbind_extruder()
            vendor.save("slot_sync", "slot-1")
        if vendor.unload_error:
            raise vendor.printer.command_error(vendor.unload_error)
        vendor.hub_slot = None
        vendor.save("last_load_slot", EMPTY_SLOT)
        self.enabled = False
        self.gcode.run_script_from_command("MOVE_TO_TRASH")
        return True

    def extruder_load_single_func(self):
        """Load to the toolhead (box_stepper.so, harness 2026-10-31 and 2026-11-23; the recovery and the load-cell
        check harness 2026-12-21 on the Max 4, Plus 5, Smart 5, and Q2 builds LOAD_RETRY_MOVES names, with QIDI's
        load-cell reading and its check timer driven). After waiting for moves, an empty slot inlet ends it with
        QDE_004_005 and False. Otherwise it saves the slot state 3, homes the slot to the hub (3000 mm at 85 mm/s),
        saves last_load_slot as the slot, homes to the toolhead sensor in three stages (550, 380, and 240 mm at 85,
        65, and 10 mm/s), saves the slot state 2, aborts the auto-feed, gears the slot to the extruder and saves
        slot_sync, then detect_filament_loaded turns the part fan off and extrudes M83, G1 E25 F300, E5 F300, E10
        F600, E5 F300, E20 F900, and up to three more E5/E20 pairs (LOAD_CELL_CHECK, 140 mm at most) where the toolhead
        is, stopping once the load cell responds. Then it saves last_load_filament_id, unbinds the slot, arms its
        auto-feed (auto_start(40, 40, 18, 1, slot)), and saves slot_sync as the slot. A hub that never triggers, or
        another slot's filament at it, saves the slot state -2, disables the slot motor, and reports QDE_004_006.

        The load-cell check (box_extras' detect_filament_loaded and its _read_wei_timer): a baseline, the median of
        about 20 readings, taken by init_probe_data before the check with 19 G4 P100 between them, or during the
        slot's run to the toolhead when that run needed the retries below. While the extruder turns, the timer reads the load cell every
        0.2 s and diff_mv through get_value_by_key, 0.1 when none is saved, and the check passes once five readings
        in a row each differ from the baseline by more than diff_mv, up or down. A step of 0.11 mV either way passes
        at 0.1 and one of 0.09 doesn't; four readings off fail and five pass; readings alternating 0.2 mV above and
        below the baseline pass. So a lower diff_mv passes on a smaller force. The Q2's build has no load-cell check
        and no diff_mv: its load extrudes G1 E25 F600 and carries on whatever the extruder does.

        When the toolhead sensor doesn't trip, the recovery adds 1 to load_retry_num, then for each retry position
        (LOAD_RETRY_MOVES: X30 Y30 and X390 Y30 on the Max 4, X30 Y30 and X315 Y30 on the Plus 5, X3 Y3 and X150 Y3
        on the Smart 5, X0 Y17 alone on the Q2) moves there and pushes the slot up to 150 mm at 10 mm/s, 100 mm/s^2,
        until the sensor trips. Then it gears the slot to the extruder, shakes (LOAD_STALL_SHAKES, 30 mm of
        filament), ungears, saving slot_sync slot-1, and pushes once more where the shake ended. Each push that
        trips the sensor sends MOVE_TO_TRASH and carries on with the load-cell check against the baseline from the
        run. If none does it sends MOVE_TO_TRASH, saves the slot -2 (and retry_step EXTRUDER_LOAD2_1 on the Plus 5
        and Smart 5), and reports QDE_004_006.

        When the first check fails, it saves diff_mv 0.01 lower but not below 0.07 (0.1 to 0.09, 0.08, 0.075, and
        0.05 all to 0.07) and adds 10000 to load_retry_num, then shakes, still geared (LOAD_CELL_SHAKES, 12 mm),
        ending at the chute, and runs a second check, with a fresh baseline and the lowered diff_mv. If that fails
        too it ungears the slot, saving slot_sync slot-1, extrudes MOVE_TO_TRASH, G1 E30 F300 and MOVE_TO_TRASH,
        G1 E50 F300 with no load-cell check, saves the slot -2, and reports QDE_004_024. diff_mv is lowered once a
        load, before the shake. A load that passes leaves it as it is, only the floor raises a value saved below 0.07,
        and no stock config sets it. Of the USB Box modules only box_stepper.so and box_extras.so name it (static,
        decoded string tables; box2base.so, the RS-485 Box's, has its own check, not recorded). load_retry_num
        changes nothing here, a load with 1 or 10000 saved runs the same, and the stock print start's
        _print_start_box_prepar saves it 0.

        Here the filament reaches the hub and the toolhead, and the load cell responds after the first 40 mm, sent
        as one script with no baseline taken, unless vendor.load_failure is QDE_004_006, the toolhead sensor never
        tripping, or QDE_004_024, the load cell never responding; vendor.load_recovers_at names the step that clears
        it. Each recovery push is recorded in vendor.load_pushes with where the toolhead was."""
        vendor = self.vendor
        self.gcode.run_script_from_command("M400")
        if self.slot not in vendor.inlets:
            vendor.report("QDE_004_005")
            return False
        vendor.save(self.slot, 3)
        if vendor.hub_slot not in (None, self.slot):
            vendor.save(self.slot, -2)
            vendor.report("QDE_004_006")
            return False
        vendor.hub_slot = self.slot
        vendor.save("last_load_slot", self.slot)
        if vendor.load_failure == "QDE_004_006" and not self._stall_recovery():
            return False
        vendor.printer.set_filament_detected(True)
        vendor.save(self.slot, 2)
        autofeed = vendor.printer.lookup_object("box_autofeed", None)
        if autofeed is not None:
            autofeed.auto_abort()
        self.extruder_stepper.sync_to_extruder("extruder")
        vendor.save("slot_sync", self.slot)
        if vendor.load_failure == "QDE_004_024" and vendor.printer.printer_id in LOAD_CELL_SHAKES:
            if not self._load_cell_recovery():
                return False
        else:
            self.gcode.run_script_from_command("M106 S0\nM83\nG1 E25 F300\nG1 E5 F300\nG1 E10 F600\nM400")
        self.slot_sync(False)
        if autofeed is not None:
            autofeed.auto_start(40, 40, 18, 1, self)
        else:
            self.extruder_stepper.sync_to_extruder("extruder")
        vendor.save("slot_sync", self.slot)
        return True

    def _push(self, trips):
        """A recovery push of the slot toward the toolhead sensor, do_home(150 mm, 10 mm/s, 100 mm/s^2)."""
        position = self.vendor.printer.lookup_object("toolhead").get_position()
        self.vendor.load_pushes.append((self.slot, tuple(position[:2]), trips))
        self.do_home()
        return trips

    def _stall_recovery(self):
        """extruder_load_single_func's recovery when the toolhead sensor doesn't trip; True once a push trips it."""
        vendor = self.vendor
        printer_id = vendor.printer.printer_id
        clears = vendor.load_recovers_at
        vendor.save("load_retry_num", vendor.variables().get("load_retry_num", 0) + 1)
        for step, script in zip(("first_retry", "second_retry"), LOAD_RETRY_MOVES[printer_id]):
            self.gcode.run_script_from_command(script)
            if self._push(clears == step):
                self.gcode.run_script_from_command("MOVE_TO_TRASH\n")
                return True
        self.sync_unbind_extruder()
        self.extruder_stepper.sync_to_extruder("extruder")
        vendor.save("slot_sync", self.slot)
        self.gcode.run_script_from_command(LOAD_STALL_SHAKES[printer_id])
        self.extruder_stepper.sync_to_extruder("")
        vendor.save("slot_sync", "slot-1")
        tripped = self._push(clears == "last_push")
        self.gcode.run_script_from_command("MOVE_TO_TRASH\n")
        if tripped:
            return True
        vendor.save(self.slot, -2)
        if printer_id in ("plus5", "smart5"):
            vendor.save("retry_step", "EXTRUDER_LOAD2_1")
        vendor.report("QDE_004_006")
        return False

    def _load_cell_check(self, passes, baseline=True):
        """detect_filament_loaded with its baseline: the whole 140 mm when the load cell never responds, the first
        25 mm when it does."""
        if baseline:
            for _reading in range(19):
                self.gcode.run_script_from_command("G4 P100")
        self.gcode.run_script_from_command("M83")
        for script in LOAD_CELL_CHECK[:1] if passes else LOAD_CELL_CHECK:
            self.gcode.run_script_from_command(script)
        return passes

    def _load_cell_recovery(self):
        """extruder_load_single_func's recovery when the load cell doesn't respond, from the first check on; True
        once a check passes."""
        vendor = self.vendor
        self._load_cell_check(False)
        variables = vendor.variables()
        vendor.save("diff_mv", max(variables.get("diff_mv", DIFF_MV) - DIFF_MV_STEP, DIFF_MV_FLOOR))
        vendor.save("load_retry_num", variables.get("load_retry_num", 0) + 10000)
        self.gcode.run_script_from_command(LOAD_CELL_SHAKES[vendor.printer.printer_id])
        if self._load_cell_check(vendor.load_recovers_at == "second_check"):
            return True
        self.extruder_stepper.sync_to_extruder("")
        vendor.save("slot_sync", "slot-1")
        self.gcode.run_script_from_command("MOVE_TO_TRASH\nG1 E30 F300\nM400")
        self.gcode.run_script_from_command("MOVE_TO_TRASH\nG1 E50 F300\nM400")
        vendor.save(self.slot, -2)
        vendor.report("QDE_004_024")
        return False

    def slot_unload_single_func(self):
        """The eject step's pull-back of the slot until its inlet clears (harness 2026-10-31; the rest
        static-recovered, 2026-12-12, box_stepper.so aedb3ea8...): it waits for moves, and while printing reports
        QDE_004_004 and returns False. Otherwise it sets slot_not_unload False, saves the slot 3, and homes back on
        the inlet sensor (up to 3000 mm at 100 mm/s, 50 mm/s^2), reporting QDE_004_003 and saving -1 if it never
        clears, which isn't modelled. Then it disables the motor and sets slot_not_unload True; the inlet callback
        saves the slot 0 as the sensor clears. Box motion only."""
        vendor = self.vendor
        vendor.printer.lookup_object("toolhead").wait_moves()
        now = vendor.printer.get_reactor().monotonic()
        if vendor.printer.lookup_object("print_stats").get_status(now)["state"] == "printing":
            vendor.report("QDE_004_004")
            return False
        self.slot_not_unload = False
        vendor.save_direct(self.slot, 3)
        self.do_home()
        vendor.pull(self.slot)
        self.disable_stepper()
        self.slot_not_unload = True
        return True


class _ExtruderStepper:
    """QIDI's slot extruder_stepper: gears the slot motor to the extruder, on its motion queue, or with '' to nothing, on
    no queue (klipper/klippy/kinematics/extruder.py)."""

    def __init__(self, printer, stepper):
        self.printer, self.stepper = printer, stepper
        self.synced = None

    def sync_to_extruder(self, name):
        self.synced = name or None
        self.stepper.set_trapq(self.printer.lookup_object(name).get_trapq() if name else None)


class _CardReader:
    """box_rfid.so's BoxRFID for two slots: start_rfid_read(stepper) takes the slot's box_stepper and polls the
    reader while the slot turns (harness, openspec/observations/qidi-box/material-metadata.md). It sets read_rfid_timer
    and had_get_value False, and polls every 0.3 s for up to 30 s, then clears read_rfid_timer. Here the read is
    recorded and finds no tag, so it runs the whole 30 s."""

    READ_TIME = 30.

    def __init__(self, vendor):
        self.vendor = vendor
        self.read_rfid_timer = None
        self.had_get_value = False

    def start_rfid_read(self, stepper):
        self.vendor.rfid_reads.append(stepper.slot)
        reactor = self.vendor.printer.get_reactor()
        if self.read_rfid_timer is not None:
            reactor.unregister_timer(self.read_rfid_timer)
        self.had_get_value = False
        self.read_rfid_timer = reactor.register_timer(self._read_ran_out, reactor.monotonic() + self.READ_TIME)

    def _read_ran_out(self, eventtime):
        self.vendor.printer.get_reactor().unregister_timer(self.read_rfid_timer)
        self.read_rfid_timer = None
        return self.vendor.printer.get_reactor().NEVER


class BoxAdapterV1:
    """multi_color_controller.so's adapter for USB Boxes: the flow decisions and step methods (harness,
    2026-10-28 to 2026-11-06)."""

    def __init__(self, vendor, box1base):
        self.vendor = vendor
        self.box1base = box1base
        self.target_slot = None
        self.targer_eject_slot = None
        self.unload_slot = None

    def init_steps_method(self, manager):
        manager.method_map.update({"BOX_HEAT": self.extruder_heating, "BOX_CUT": self.cut,
                                   "BOX_UNLOAD": self.unload_filament, "BOX_LOAD": self.load_filament,
                                   "BOX_EJECT": self.eject})
        manager.method_map["BOX_WIPE"] = self.wipe
        for step in ("EXT_HEAT", "EXT_CUT", "EXT_UNLOAD", "EXT_BITE", "EXT_LOAD", "EXT_WIPE"):
            manager.method_map[step] = _no_stand_in(step)

    def flow_decision_func(self, action, slot):
        """Which flow a Load, Unload, or Eject of `slot` runs, from the toolhead sensor, the hub sensor, and
        last_load_slot (harness, 2026-10-30 and 2026-10-28). It also sets current_flow_temp: for UNLOAD the top of
        the slot filament's nozzle range (240 for an ID QIDI doesn't list), for EJECT the higher of the slot's
        filament and the last loaded filament; flows 0 and 4 leave it None. On 01.01.07.02 an EJECT with filament at
        the hub and last_load_slot slot16 still gets flow 0, after `!! Code:QDE_004_021; Message:Unable to recognize
        loaded filament.` through box1base.print_sensor_state_to_log (static-recovered, multi_color_controller.so
        f87e3141...: the one new call in the function, on that branch).

        BOX_UNLOAD unloads the slot an UNLOAD names, and last_load_slot in a load or an eject (harness, 2026-12-11,
        multi_color_controller.so f87e3141..., b7e3bc21... and caee552f..., on the Max 4, Smart 5 and Q2 trees:
        UNLOAD SLOT=1 with slot3 loaded pulled slot1 back, and SLOT=16 raised "Unknown config object 'box_stepper
        slot16'" at BoxAdapterV1.unload_filament; a Q2 tester's klippy.log shows that shutdown, 2026-12-11)."""
        vendor = self.vendor
        manager = vendor.controller.task_queue_manager
        manager.clear_flow_parameters()
        toolhead = vendor.toolhead_detects()
        hub = vendor.hub_slot is not None
        loaded = vendor.variables().get("last_load_slot", EMPTY_SLOT) or EMPTY_SLOT
        if action == "UNLOAD":
            if not toolhead:
                flow = 0
            elif loaded == EMPTY_SLOT:
                flow = 7
            else:
                flow = 3 if hub else -1
            self.target_slot = None
            self.unload_slot = slot
        elif action == "EJECT":
            if not hub:
                flow = 4
            elif loaded == EMPTY_SLOT:
                if vendor.controller_0702:
                    vendor.report("QDE_004_021")
                flow = 0
            elif loaded == slot:
                flow = 5 if toolhead else 11
            else:
                flow = 4 if toolhead else 11
            self.targer_eject_slot = slot
            self.unload_slot = loaded
        elif slot == EMPTY_SLOT:
            # The external spool's load (harness, 2026-12-09, f87e3141..., b7e3bc21..., and caee552f...): an empty
            # toolhead always gets the external load, whatever the hub and last_load_slot; filament at the toolhead
            # with last_load_slot a Box slot gets that slot's unload first with filament at the hub, and nothing
            # with the hub clear.
            if not toolhead or loaded == EMPTY_SLOT:
                flow = 6
            else:
                flow = 9 if hub else -1
            self.target_slot = EMPTY_SLOT
            self.unload_slot = loaded
        else:
            if not toolhead:
                flow = 10 if hub else 1
            elif loaded == EMPTY_SLOT:
                flow = 8
            else:
                flow = 2 if hub else -1
            self.target_slot = slot
            self.unload_slot = loaded
        if flow not in (0, 4, -1):
            manager.current_flow_temp = UNKNOWN_FILAMENT_TOP
        return flow

    def extruder_heating(self):
        # BOX_HEAT sends MOVE_TO_TRASH and M109 S<current_flow_temp>; with None it sends `M109 SNone`, which sets
        # the target to 0 without waiting.
        temperature = self.vendor.controller.task_queue_manager.current_flow_temp
        self.vendor.script("MOVE_TO_TRASH\nM109 S%s" % (temperature,))
        return True

    def cut(self):
        # BOX_CUT sends only CUT_FILAMENT_1 and waits for moves.
        self.vendor.script("CUT_FILAMENT_1\nM400")
        return True

    def unload_filament(self):
        """BOX_UNLOAD: MOVE_TO_TRASH; with the hub clear, True with nothing else; with filament at the hub and
        last_load_slot slot16 or missing, `无法识别到已进料耗材` and False; otherwise M109 to current_flow_temp (or
        RESUME_PRINT's saved temperature without one) and the unload of the slot flow_decision_func chose: the
        UNLOAD's own slot, or last_load_slot in a load or an eject."""
        vendor = self.vendor
        vendor.script("MOVE_TO_TRASH")
        if vendor.hub_slot is None:
            return True
        loaded = vendor.variables().get("last_load_slot", EMPTY_SLOT) or EMPTY_SLOT
        if loaded == EMPTY_SLOT:
            vendor.gcode.respond_info("无法识别到已进料耗材")
            return False
        temperature = vendor.controller.task_queue_manager.current_flow_temp
        if temperature is None:
            temperature = vendor.printer.lookup_object("gcode_macro RESUME_PRINT").variables["saved_extruder_temp"]
        vendor.script("M109 S%s" % (temperature,))
        return vendor.stepper(self.unload_slot or loaded).extruder_unload_single_func()

    def load_filament(self):
        """BOX_LOAD (harness, 2026-11-23): MOVE_TO_TRASH, then with the hub clear, M109 to current_flow_temp and the
        target's load. With filament at the hub, which no flow here reaches and so has no stand-in: last_load_slot
        slot16 or missing, `检测到有耗材通过HUB...` and False; beyond box_count * 4, `无法识别到已进料耗材` and False;
        any other slot: M109, CUT_FILAMENT_1 only with filament at the toolhead, unload last_load_slot
        (`退料失败，请手动退料` and False if it fails), then the load."""
        vendor = self.vendor
        vendor.script("MOVE_TO_TRASH")
        if vendor.hub_slot is not None:
            raise HarnessGap("QIDI's BOX_LOAD with filament at the hub has no stand-in")
        vendor.script("M109 S%s" % (vendor.controller.task_queue_manager.current_flow_temp,))
        return vendor.stepper(self.target_slot).extruder_load_single_func()

    def wipe(self):
        # BOX_WIPE (harness, 2026-11-23), whatever the hub reads: one script, then a wait for moves.
        self.vendor.script("MOVE_TO_TRASH\nG1 E100 F600\nG1 E-0.8 F1800\nM400\nM104 S0\nDROP_TRASH\nMOVE_TO_TRASH\nM400")
        return True

    def eject(self):
        # BOX_EJECT sends MOVE_TO_TRASH through its own gcode attribute, then pulls the slot back to its inlet.
        self.vendor.script("MOVE_TO_TRASH")
        return self.vendor.stepper(self.targer_eject_slot).slot_unload_single_func()


class ExternalAdapter:
    """multi_color_controller.so's external spool, the controller's extre. Its status equals the controller's extra
    whatever the external spool's filament, with the Box on or off (harness, 2026-12-16, the Max 4's 01.01.07.01 and
    01.01.07.02, the Plus 5's 01.01.02.01 and 01.01.02.02, the Smart 5's, and the Q2's builds). The Max 4's
    01.01.06.04 and 01.01.06.05 builds have no ExternalAdapter (static, from their symbols). The resolved filament in
    it isn't modelled."""

    def get_status(self, eventtime=None):
        return {}


class MaterialDatabaseJosn:
    """multi_color_controller.so's filament database, the controller's fila_json, which its Box adapter and external
    spool adapter share (harness, 2026-12-14, each printer's real modules: Max 4 01.01.07.02, Plus 5 01.01.02.02,
    Smart 5 01.01.02.01, Q2 01.01.03.04).

    It reads /home/qidi/QIDI_Client/resource/filament_config/filament-0.4.json once, before klippy:ready, into
    material_data (display name to entry) and _id_to_name_map (ID to display name), and never reads it again. Every
    lookup goes through those two dicts, so replacing both, as vo_filament_library does, made every lookup and the
    Box slot status follow the replacement; an entry left out stopped resolving. Lookups, as run:
    - get_filament_info_by_id: the entry itself, or None.
    - get_filament_name_by_id: the display name without its `<vendor> ` prefix when it has one; vendor and type
      (the entry's `type`) likewise. An unknown ID gives 'Unknown' for all three.
    - get_max_temp_by_single_id: int(nozzle_temperature[1]), also from strings, and 240 for an unknown ID or an
      entry without nozzle_temperature.
    - get_max_temp_id(first, second): the higher of the two, each as above, and AttributeError ('NoneType' object
      has no attribute 'get') when either ID is unknown.
    - get_fila_id(filament, vendor): the ID whose vendor is VENDOR and whose name without that vendor's prefix is
      FILAMENT, else None. get_filament_id_by_name takes the display name.
    - The Box status's box<B>_filament_info_<I>_* fields for a slot holding a known ID: filament_id, filament_str
      (the name without the vendor), vendor_str, filament_type, and min_temp and max_temp from nozzle_temperature
      (slot_filament_info here)."""

    UNKNOWN = "Unknown"
    DEFAULT_TOP = 240

    def __init__(self, path: Path | None = None):
        data = json.loads(path.read_text(encoding="utf-8")) if path is not None and path.exists() else {}
        self.material_data = data
        self._id_to_name_map = {entry["filament_id"]: name for name, entry in data.items()}

    def get_filament_info_by_id(self, filament_id):
        name = self._id_to_name_map.get(filament_id)
        return self.material_data.get(name) if name is not None else None

    def get_filament_info_by_name(self, name):
        return self.material_data.get(name)

    def get_filament_vendor_by_id(self, filament_id):
        entry = self.get_filament_info_by_id(filament_id)
        return entry.get("filament_vendor") if entry is not None else self.UNKNOWN

    def get_filament_type_by_id(self, filament_id):
        entry = self.get_filament_info_by_id(filament_id)
        return entry.get("type") if entry is not None else self.UNKNOWN

    def get_filament_name_by_id(self, filament_id):
        entry = self.get_filament_info_by_id(filament_id)
        if entry is None:
            return self.UNKNOWN
        name, prefix = self._id_to_name_map[filament_id], "%s " % (entry.get("filament_vendor"),)
        return name[len(prefix):] if name.startswith(prefix) else name

    def _top(self, entry):
        temperatures = entry.get("nozzle_temperature")
        return int(temperatures[1]) if temperatures else self.DEFAULT_TOP

    def get_max_temp_by_single_id(self, filament_id):
        entry = self.get_filament_info_by_id(filament_id)
        return self._top(entry) if entry is not None else self.DEFAULT_TOP

    def get_max_temp_id(self, first, second):
        tops = []
        for filament_id in (first, second):
            entry = self.get_filament_info_by_id(filament_id)
            if entry is None:
                raise AttributeError("'NoneType' object has no attribute 'get'")
            tops.append(self._top(entry))
        return max(tops)

    def get_fila_id(self, filament, vendor):
        for filament_id in self._id_to_name_map:
            if self.get_filament_vendor_by_id(filament_id) == vendor \
                    and self.get_filament_name_by_id(filament_id) == filament:
                return filament_id
        return None

    def get_filament_id_by_name(self, name):
        entry = self.material_data.get(name)
        return entry.get("filament_id") if entry is not None else None

    def slot_filament_info(self, filament_id):
        entry = self.get_filament_info_by_id(filament_id)
        if entry is None:
            raise HarnessGap("the Box slot status for an ID QIDI's database lacks isn't recorded")
        low, high = entry["nozzle_temperature"]
        return {"filament_id": filament_id, "filament_str": self.get_filament_name_by_id(filament_id),
                "vendor_str": self.get_filament_vendor_by_id(filament_id),
                "filament_type": self.get_filament_type_by_id(filament_id), "min_temp": int(low),
                "max_temp": int(high)}


class BoxAdapterV2:
    """multi_color_controller.so's RS-485 adapter, which it uses with no USB Box (runtime, project Plus 5, no Box,
    2026-11-10; harness, the 01.01.02.01 build with no Box objects). Its decisions and steps aren't recorded."""

    def __init__(self, vendor):
        self.vendor = vendor
        self.box1base = None

    def init_steps_method(self, manager):
        for step in set(step for steps in FLOW_MAP.values() for step in steps):
            manager.method_map[step] = _no_stand_in(step)

    def flow_decision_func(self, action, slot):
        raise HarnessGap("QIDI's RS-485 adapter's flow decisions have no stand-in")


class MultiColorController:
    """multi_color_controller.so's MultiColorController: its status, task queue, adapters, and the commands that
    run after an uninstall.

    It registers INIT_RFID_READ in its constructor and sets save_vars and box_adapter, both None until then, in its
    klippy:ready handler, one of the last; INIT_RFID_READ before that raises AttributeError ('NoneType' object has
    no attribute 'allVariables'), or with only save_vars set, 'NoneType' object has no attribute 'box_count'; either
    is an internal error that shuts Klipper down (harness, 2026-11-11). Stock
    INIT_GLOBALS runs it 5 s into the ready callbacks, so a callback before the controller's that waits 5 s let it
    run first; a Max 4 start shut down that way (issue 265).

    Its status (runtime, two USB Boxes, 2026-10-26 and 2026-10-31) has box_count, enable_box, auto_reload_detect,
    load_retry_num, task (flow_id, current_queue, current_step, is_paused; flow_id None, [] and '' when idle), box
    (identity box_v1 for USB Boxes, box_count, loaded_slot, last_load_slot, is_tool_change, the hub sensor
    b_endstop_state, buffer and per-Box fields), extra (the external spool), operation.active_slot, and
    box_warning_info. With no USB Box it uses its RS-485 adapter and reports box_v2 (runtime, project Plus 5,
    2026-11-10). box_extras' own status has buffer, last_load_slot, loaded_slot, is_tool_change, and per-Box boxes,
    but no hub sensor; box485's has box_count and boxes; box2base publishes none.
    """

    def __init__(self, vendor):
        self.vendor = vendor
        self.task_queue_manager = TaskQueueManager(
            vendor.gcode, SMART5_FLOW_MAP if vendor.controller_smart5 else FLOW_MAP)
        self.box_adapter = None
        self.save_vars = None
        self.extre = ExternalAdapter()
        self._initialized = False
        self.rfid_reads = 0
        printer = vendor.printer
        self.fila_json = MaterialDatabaseJosn(
            REPO_ROOT / "installer/stock" / f"qidi-{printer.printer_id}-defaults" / "firmwares"
            / printer.firmware.rsplit("-", 1)[-1] / "filament_config" / "filament-0.4.json")

    def ready(self):
        self.save_vars = self.vendor.printer.lookup_object("save_variables")
        if self.vendor.setup.boxes:
            self.box_adapter = BoxAdapterV1(self.vendor, self.vendor.box_extras)
        else:
            self.box_adapter = BoxAdapterV2(self.vendor)
        self.box_adapter.init_steps_method(self.task_queue_manager)
        self._initialized = True

    def get_status(self, eventtime=None):
        variables = self.vendor.variables()
        identity = "box_v1" if self.vendor.setup.boxes else "box_v2"
        task = self.task_queue_manager.current_task
        idle = {"flow_id": None, "current_queue": [], "current_step": "", "is_paused": False}
        return {"box_count": variables.get("box_count", 0), "enable_box": variables.get("enable_box", 0),
                "auto_reload_detect": variables.get("auto_reload_detect", 0),
                "load_retry_num": variables.get("load_retry_num", 0),
                "task": task.status() if task is not None else idle,
                "box": {"identity": identity, "box_count": variables.get("box_count", 0),
                        "loaded_slot": variables.get("last_load_slot", EMPTY_SLOT),
                        "last_load_slot": variables.get("last_load_slot", EMPTY_SLOT),
                        "is_tool_change": False,
                        "b_endstop_state": 1 if self.vendor.hub_slot is None else 0},
                # QIDI keeps operation.active_slot on a paused flow's target slot (harness, 2026-10-31); nothing
                # Valve Oil reads it, so it isn't modelled.
                "extra": self.extre.get_status(eventtime), "operation": {"active_slot": ""}, "box_warning_info": []}

    def normal_complete_script(self, task):
        """The completion script of a Load, Unload, or Eject (harness, 2026-10-28): MOVE_TO_TRASH, M104 S0, and the
        extruder disabled, with G4 P5000 and WIPE_NOZZLE_DROP when current_flow_temp is set, including 0, then a
        wait for moves; `Flow completed successfully.` 01.01.07.02 drops the G4 P5000 (static-recovered,
        multi_color_controller.so f87e3141...: its script is `WIPE_NOZZLE_DROP\n`). Its stock WIPE_NOZZLE_DROP no
        longer starts with MOVE_TO_TRASH, and ends with MOVE_TO_TRASH instead of G4 P2000 and G1 Y403 F3000
        (config-confirmed, stock filament.cfg); the MOVE_TO_TRASH before it here puts the nozzle at the chute."""
        script = "MOVE_TO_TRASH\nM104 S0\nSET_STEPPER_ENABLE STEPPER=extruder enable=0"
        if self.task_queue_manager.current_flow_temp is not None:
            script += "\nWIPE_NOZZLE_DROP" if self.vendor.controller_0702 else "\nG4 P5000\nWIPE_NOZZLE_DROP"
        self.vendor.script(script + "\nM400")
        self.vendor.gcode.respond_info("Flow completed successfully.")

    def cmd_INIT_RFID_READ(self, gcmd):
        if self.save_vars is None:
            raise AttributeError("'NoneType' object has no attribute 'allVariables'")
        self.rfid_reads += 1
        # The tag reads themselves, with a Box and auto_read_rfid on, take seconds per slot (issue 331); they move
        # nothing and change no state these flows read.

    def _flow_command(self, action, gcmd):
        slot = "slot%d" % (gcmd.get_int("SLOT"),)
        flow = self.box_adapter.flow_decision_func(action, slot)
        if flow == -1:
            raise HarnessGap(f"what QIDI does with flow -1 for {action} isn't recorded")
        self.task_queue_manager.start_flow(flow, self.normal_complete_script)

    def cmd_UNLOAD_FILAMENT_CONTROL(self, gcmd):
        self._flow_command("UNLOAD", gcmd)

    def cmd_EJECT_FILAMENT_CONTROL(self, gcmd):
        self._flow_command("EJECT", gcmd)

    def cmd_LOAD_FILAMENT_CONTROL(self, gcmd):
        self._flow_command("LOAD", gcmd)

    def cmd_EXTRUSION_AND_FLUSH(self, gcmd):
        """EXTRUSION_AND_FLUSH HOTEND=<temperature>, compiled on 01.01.07.02, which stock print_start sends after
        BOX_PRINT_START (config-confirmed, start_end.cfg); before it, a stock macro of that name did the flush. Its
        help reads 起始打印的冲刷，根据热端中耗材设置冲刷温度 (the print-start flush, at a temperature set from the filament
        in the hotend).

        Static-recovered (2026-11-24, multi_color_controller.so f87e3141...; not run in the harness or traced): it
        returns without a word when saved enable_box (default 0) is 0 or box_adapter.box_count is below 1. Without
        HOTEND (default -1) it responds `Error: Missing parameters.`. Otherwise it reads last_load_filament_id
        through the adapter, looks up that filament's top nozzle temperature (fila_json.get_max_temp_by_single_id),
        and sends `CHECK_HOTEND_AND_FLUSH HOTEND=<the higher of the two>`, the stock macro that heats at the chute,
        flushes, and wipes. Filament IDs aren't modelled here: as the flow decisions do for an ID QIDI doesn't list,
        the top temperature is taken as 240, which for get_max_temp_by_single_id is assumed, not recorded."""
        vendor = self.vendor
        variables = vendor.variables()
        # box_adapter.box_count: the saved box_count for USB Boxes, and 0 for the RS-485 adapter with no RS-485 device
        # (harness, 2026-11-23).
        box_count = variables.get("box_count", 0) if isinstance(self.box_adapter, BoxAdapterV1) else 0
        if variables.get("enable_box", 0) == 0 or box_count < 1:
            return
        hotend = gcmd.get_int("HOTEND", -1)
        if hotend == -1:
            vendor.gcode.respond_info("Error: Missing parameters.")
            return
        top = int(UNKNOWN_FILAMENT_TOP)
        vendor.script("CHECK_HOTEND_AND_FLUSH HOTEND=%s" % (top if top > hotend else hotend,))


class Vendor:
    """QIDI's compiled modules on one printer, with where the filament physically is."""

    def __init__(self, printer, config):
        self.printer = printer
        self.gcode = printer.lookup_object("gcode")
        self.setup = printer.box_setup
        self.codes: list[str] = []
        # Each QIDI drying command QIDI's own handler ran.
        self.qidi_drying: list[str] = []
        # Each slot QIDI's own AUTO_RELOAD_FUNC handler paused the print for.
        self.auto_reloads: list[str] = []
        # Each slot QIDI's RFID read started on, and each slot_load with can_load_slot as it was.
        self.rfid_reads: list[str] = []
        self.slot_loads: list[tuple] = []
        # Each do_move of QIDI's: (slot, when it started, mm).
        self.qidi_moves: list[tuple] = []
        self.box_extras = None
        self.controller = None
        self.steppers: dict[str, BoxStepper] = {}
        self.autofeed = None
        # QIDI's drying timer for each Box that dries, by Box number.
        self.drying: dict[int, hardware.Timer] = {}
        # The Box hardware these modules drive: slot motors, endstops, Box MCUs, the buffer switch, the load cell, and
        # where the filament is, which inlets, hub_slot, and the toolhead sensor read and move.
        self.hardware = box_hardware.BoxHardware(printer, self)
        # The hub of a slot on no configured Box, and whether the hub button last read filament.
        self._hub_slot = self.setup.hub_slot()
        self._hub_pressed = self._hub_slot is not None
        self.inlets = box_hardware.Inlets(self.hardware, self.setup.inlet_slots())
        self.caught = self.setup.caught
        self.unload_error = self.setup.unload_error
        self.load_failure = self.setup.load_failure
        self.load_recovers_at = self.setup.load_recovers_at
        # Each push of QIDI's load recovery: (slot, the toolhead's X and Y, whether it tripped the toolhead sensor).
        self.load_pushes: list[tuple] = []
        # Which of QIDI's modules are the builds with the 01.01.07.02 changes (see the module docstring).
        builds = printer.qidi_builds
        self.controller_0702 = builds.get("extras/multi_color_controller.so") == CONTROLLER_0702
        self.controller_smart5 = builds.get("extras/multi_color_controller.so") == CONTROLLER_SMART5
        self.box_extras_q2 = builds.get("extras/box_extras.so") == BOX_EXTRAS_Q2
        self.box485_0702 = builds.get("extras/box485_multicolor.so") == BOX485_0702
        self.modules = box_modules(self.box_extras_q2)
        package = importlib.import_module("extras")
        for name, module in self.modules.items():
            sys.modules["extras." + name] = module
            setattr(package, name, module)

    @property
    def hub_slot(self):
        """The slot whose filament is at the hub, or None (box_hardware's model)."""
        at_hub = self.hardware.occupant("hub")
        if at_hub is not None or self._hub_slot in self.hardware.steppers:
            return at_hub
        return self._hub_slot

    @hub_slot.setter
    def hub_slot(self, slot):
        """Filament put at the hub, or taken from it, presses its button."""
        if slot is None or slot in self.hardware.steppers:
            self.hardware.want_hub(slot)
            self._hub_slot = None
        else:
            self._hub_slot = slot
        self.press_hub()

    def press_hub(self):
        """The hub button reads what the hub sensor sees, its callback run by Klipper from the reactor."""
        detected = self.hub_slot is not None
        if detected == self._hub_pressed:
            return
        self._hub_pressed = detected
        if self.box_extras is not None:
            buttons = self.printer.lookup_object("buttons")
            self.printer.get_reactor().register_callback(
                lambda eventtime: buttons.press(HUB_PIN, int(not detected), eventtime))

    def variables(self):
        save_variables = self.printer.lookup_object("save_variables", None)
        return dict(getattr(save_variables, "allVariables", {}) or {})

    def toolhead_detects(self):
        sensor = self.printer.lookup_object("filament_switch_sensor filament_switch_sensor")
        return sensor.get_status(None)["filament_detected"]

    def stepper(self, slot):
        if slot not in self.steppers:
            # box_extras looks the slot's stepper up with no default: a slot on no configured Box raises
            # "Unknown config object" (harness, 2026-11-17), an internal error that shuts Klipper down.
            self.printer.lookup_object("box_stepper %s" % (slot,))
        return self.steppers[slot]

    def save(self, name, value):
        text = '\'"%s"\'' % (value,) if isinstance(value, str) else repr(value)
        self.gcode.run_script_from_command("SAVE_VARIABLE VARIABLE=%s VALUE=%s" % (name, text))

    def script(self, script):
        self.gcode.run_script_from_command(script)

    def save_direct(self, name, value):
        """box_extras' own save_variable, which sends no G-code."""
        save_variables = self.printer.lookup_object("save_variables")
        text = '"%s"' % (value,) if isinstance(value, str) else repr(value)
        save_variables.cmd_SAVE_VARIABLE(self.gcode.create_gcode_command(
            "SAVE_VARIABLE", "SAVE_VARIABLE", {"VARIABLE": name, "VALUE": text}))

    def cmd_RELOAD_ALL(self, gcmd):
        """BoxExtras.cmd_RELOAD_ALL (static-recovered, 2026-12-12, box_extras.so e0559288...): it reads only FIRST,
        and does nothing while printing, checking for printing only. Otherwise, with the hub clear, it runs every slot
        saved 3 or -1 to the hub in turn, starting its tag read first with auto_read_rfid 1, with can_load_slot off.
        With filament at the hub it grabs the FIRST slot, do_move(50, 80, 50) then disable_stepper, and saves it 3.
        Valve Oil's vo_box_spare_slots hands it the command only while a print is paused."""
        now = self.printer.get_reactor().monotonic()
        if self.printer.lookup_object("print_stats").get_status(now)["state"] == "printing":
            return
        variables = self.variables()
        if self.hub_slot is None:
            self.box_extras.can_load_slot = False
            try:
                for slot, stepper in sorted(self.steppers.items(), key=lambda item: item[1].number):
                    if variables.get(slot) in (3, -1):
                        if variables.get("auto_read_rfid") == 1:
                            self.printer.lookup_object("box_rfid card_reader_%d" % (stepper.number // 2 + 1,)
                                                       ).start_rfid_read(stepper)
                        stepper.slot_load()
            finally:
                self.box_extras.can_load_slot = True
            return
        stepper = self.steppers.get("slot%s" % (gcmd.get("FIRST", ""),))
        if stepper is not None:
            stepper.do_move(50, 80, 50)
            stepper.disable_stepper()
            self.save_direct(stepper.slot, 3)

    def _press(self, slot, state):
        mcu = self.steppers[slot].stepper.get_mcu().get_name()
        self.printer.lookup_object("buttons").press("%s:inlet_%s" % (mcu, slot), state,
                                                    self.printer.get_reactor().monotonic())

    def insert(self, slot):
        """Filament pushed into the slot's inlet."""
        self.inlets.add(slot)
        self._press(slot, 0)

    def pull(self, slot):
        """The slot's filament leaves its inlet sensor."""
        if slot in self.inlets:
            self.inlets.discard(slot)
            self._press(slot, 1)

    def press_inlet(self, slot, detected):
        """The inlet sensor's button reads what the model's filament reached or left."""
        self._press(slot, 0 if detected else 1)

    def report(self, code):
        self.codes.append(code)
        message = CODES.get(code, "")
        self.gcode.respond_raw("!! Code:%s; Message:%s" % (code, message) if message else "!! Code:%s" % (code,))

    def load(self, config, section) -> bool:
        module = section.split()[0]
        printer = self.printer
        gcode = self.gcode
        if module == "multi_color_controller":
            self.controller = controller = MultiColorController(self)
            printer.add_object(section, controller)
            for command in UNMODELLED_COMMANDS + (UNMODELLED_COMMANDS_0702 if self.controller_0702 else ()):
                gcode.register_command(command, _unmodelled(command))
            for command in ("UNLOAD_FILAMENT_CONTROL", "EJECT_FILAMENT_CONTROL", "LOAD_FILAMENT_CONTROL",
                            "INIT_RFID_READ") + (("EXTRUSION_AND_FLUSH",) if self.controller_0702 else ()):
                gcode.register_command(command, getattr(controller, "cmd_" + command))
            # Zeroes only the Boxes a print's BOX_TEMP_SET flagged in box_print_heat_state (harness, 2026-12-08, all
            # three printers' firmware), which no flow here sets.
            gcode.register_command("DISABLE_BOX_HEATER", lambda gcmd: None)
            # On 01.01.07 and the Plus 5's and Smart 5's 01.01.02 (harness, 2026-12-08). SET_BOX_TEMP_CONTROL, the
            # touchscreen's plain Box heat, only runs SET_HEATER_TEMPERATURE.
            gcode.register_command("SET_BOX_TEMP_CONTROL", self.cmd_SET_BOX_TEMP_CONTROL)
            gcode.register_command("BOX_START_DRYING", self.cmd_BOX_START_DRYING)
            gcode.register_command("BOX_STOP_DRYING", self.cmd_BOX_STOP_DRYING)
            if printer.slow_ready:
                reactor = printer.get_reactor()
                printer.register_event_handler(
                    "klippy:ready", lambda: reactor.pause(reactor.monotonic() + printer.slow_ready))
            printer.register_event_handler("klippy:ready", controller.ready)
        elif module == "box_extras":
            self.box_extras = self.modules["box_extras"].BoxExtras(self)
            printer.add_object(section, self.box_extras)
            if "buttons" not in printer.objects:
                printer.objects["buttons"] = hardware.Buttons(config)
            printer.lookup_object("buttons").register_buttons([HUB_PIN], self.box_extras.b_button_callback)
            # The hub and toolhead endstops (box_hardware.Endstop), by box_extras.so's names for them.
            self.box_extras.b_endstop, self.box_extras.e_endstop = self.hardware.add_shared_endstops()
            self.box_extras.b_endstop_timer = self.box_extras.b_endstop.relay
            self.box_extras.e_endstop_timer = self.box_extras.e_endstop.relay
            gcode.register_command("INIT_BOX_STATE", self.cmd_INIT_BOX_STATE)
            gcode.register_command("RELOAD_ALL", self.cmd_RELOAD_ALL)
            if self.box_extras_q2:
                for command in BOX_EXTRAS_COMMANDS_Q2:
                    gcode.register_command(command, _unmodelled(command))
                printer.lookup_object("buttons").register_buttons(
                    [config.getsection(section).get("buffer_pin").lstrip("^!")],
                    self.box_extras.buffer_button_callback)
        elif module == "box_config":
            index = int(section.split()[-1][3:])
            mcu = self.hardware.add_box(index, self.setup.box_firmware)
            if "buttons" not in printer.objects:
                printer.objects["buttons"] = hardware.Buttons(config)
            buttons = printer.lookup_object("buttons")
            for number in range(index * 4, index * 4 + 4):
                slot = "slot%d" % (number,)
                self.steppers[slot] = self.modules["box_stepper"].BoxExtruderStepper(self, slot, mcu)
                self.steppers[slot].enable_pin = config.getsection(section).get("enable_pin_%d" % (number % 4,))
                printer.add_object("box_stepper %s" % (slot,), self.steppers[slot])
                printer.lookup_object("stepper_enable").add_slot(slot, lambda slot=slot: self.hardware.geared(slot))
                # Each slot's inlet sensor is a button on its Box's MCU (static-recovered, 2026-12-12: box_stepper.so
                # registers runout_button_callback through Klipper's buttons.register_buttons).
                buttons.register_buttons(["%s:inlet_%s" % (mcu.get_name(), slot)],
                                         self.steppers[slot].runout_button_callback)
                gcode.register_mux_command("AUTO_RELOAD_FUNC", "SLOT", slot,
                                           self.steppers[slot].cmd_detect_auto_reload_func)
                gcode.register_mux_command("RUN_STEPPER", "STEPPER", slot, self.steppers[slot].cmd_RUN_STEPPER)
            # box_config generates two RFID readers per Box, each serving two slots (topology-and-control.md).
            for reader in (index * 2 + 1, index * 2 + 2):
                printer.add_object("box_rfid card_reader_%d" % (reader,), _CardReader(self))
            printer.add_object(section, _Status({}))
            # box_config builds each Box's heater from box.cfg as heater_generic heater_box<n> (runtime, 2026-10-19).
            heater = "heater_box%d" % (index + 1,)
            printer.add_object("heater_generic " + heater, printer.lookup_object("heaters").add_heater(
                _HeaterConfig("heater_generic " + heater), heater, "box"))
        elif module == "box2base":
            printer.add_object(section, object())
        elif module == "box485":
            printer.add_object(section, _Status({"box_count": 0, "boxes": {}}))
            if self.box485_0702:
                for command in BOX485_COMMANDS_0702:
                    gcode.register_command(command, _unmodelled(command))
        elif module == "box_autofeed":
            # QIDI's box_autofeed with each Box's auto-feed as Box firmware 02.03.01.21 runs it (klipper_fakes).
            # It makes a feed device only for a Box whose slots have get_stepper_enable_pin (harness, 2026-12-23).
            self.autofeed = BoxAutoFeed(printer.get_reactor(), {
                slot: stepper for slot, stepper in self.steppers.items() if hasattr(stepper, "get_stepper_enable_pin")})
            printer.add_object(section, self.autofeed)
            gcode.register_command("SET_LIMIT_A", _unmodelled("SET_LIMIT_A"))
            if "buttons" not in printer.objects:
                printer.objects["buttons"] = hardware.Buttons(config)
            self.hardware.attach_autofeed(self.autofeed, printer.lookup_object("buttons"))
        elif module == "ai_func_manager":
            printer.add_object(section, _AiFuncManager())
        else:
            return False
        return True

    def cmd_SET_BOX_TEMP_CONTROL(self, gcmd):
        self.gcode.run_script_from_command("SET_HEATER_TEMPERATURE HEATER=heater_box%d TARGET=%d"
                                           % (gcmd.get_int("BOX"), gcmd.get_int("TEMP")))

    def cmd_BOX_START_DRYING(self, gcmd):
        """QIDI's timed drying (harness, 2026-12-08 and 2026-11-16; openspec/observations/qidi-box/
        state-and-commands.md). BOX, TIME (hours), and TEMP are whole numbers with no default. It sets the heater,
        sets each of the Box's slots is_drying, and starts a timer every 300 s, replacing one already running. Which
        tick comes first isn't recorded; here it is 300 s after the start. vo_box_heat takes the command at
        klippy:ready, so on an installed printer this never runs."""
        self.qidi_drying.append(gcmd.get_commandline())
        box, hours, temp = (gcmd.get_int(name, None) for name in ("BOX", "TIME", "TEMP"))
        if None in (box, hours, temp):
            self.gcode.respond_info("Error: Missing parameters.")
            return
        if not 1 <= box <= self.setup.boxes:
            self.gcode.respond_info("!!Invalid BOX number. Available: 1-%d" % (self.setup.boxes,))
            return
        if hours <= 0 or temp <= 0:
            self.report("QDE_004_014")
            return
        self.cmd_SET_BOX_TEMP_CONTROL(gcmd)
        reactor = self.printer.get_reactor()
        start = reactor.monotonic()
        self._stop_drying(box)
        for slot in self._box_slots(box):
            self.steppers[slot].is_drying = True
        self.drying[box] = reactor.register_timer(
            lambda eventtime: self.heating_handler(eventtime, box, start, start + hours * 3600.),
            start + DRYING_INTERVAL)

    def heating_handler(self, eventtime, box, start_time, end_time):
        """box_extras' drying timer (harness, 2026-11-16). At or after the end it sets the Box heater's target to 0
        and stops. Otherwise, while box_drying_roll_enable (default 1) is truthy, it sends `RUN_STEPPER
        STEPPER=<slot>` and `G4 P5000` for each of the Box's four slots with run_script_from_command, without the
        G-code lock, then comes back 300 s later."""
        if eventtime >= end_time:
            self._stop_drying(box)
            self.gcode.run_script_from_command("SET_HEATER_TEMPERATURE HEATER=heater_box%d TARGET=0" % (box,))
            return hardware.NEVER
        if self.variables().get("box_drying_roll_enable", 1):
            for slot in self._box_slots(box):
                self.gcode.run_script_from_command("RUN_STEPPER STEPPER=%s" % (slot,))
                self.gcode.run_script_from_command("G4 P5000")
        return eventtime + DRYING_INTERVAL

    def cmd_BOX_STOP_DRYING(self, gcmd):
        """Stops QIDI's drying and sets the target to 0; with none running it responds and leaves the heater alone
        (harness, 2026-12-08)."""
        self.qidi_drying.append(gcmd.get_commandline())
        box = gcmd.get_int("BOX", -1)
        if not self._stop_drying(box):
            self.gcode.respond_info("No active heating for BOX %d" % (box,))
            return
        self.gcode.respond_info("DISABLE_BOX_DRY for BOX %d" % (box,))
        self.gcode.run_script_from_command("SET_HEATER_TEMPERATURE HEATER=heater_box%d TARGET=0" % (box,))

    def _stop_drying(self, box):
        """Stops BOX's drying timer, if one runs. Where QIDI clears is_drying isn't recorded; here it's cleared
        with the timer, so the inlet sensors work again."""
        timer = self.drying.pop(box, None)
        if timer is None:
            return False
        self.printer.get_reactor().unregister_timer(timer)
        for slot in self._box_slots(box):
            self.steppers[slot].is_drying = False
        return True

    def _box_slots(self, box):
        return ["slot%d" % (number,) for number in range((box - 1) * 4, box * 4)]

    def cmd_INIT_BOX_STATE(self, gcmd):
        """INIT_BOX_STATE, from stock INIT_GLOBALS 5 s after Klipper is ready with a Box (harness, 2026-11-23,
        box_extras.so 0878b5b9...). It reads saved slot_sync: 'slot-1' or missing, it returns; None, a number, or a
        list raises AttributeError, which shuts Klipper down 5 s after each start (harness, 2026-11-22). With the
        hub clear, or the hub occupied and the toolhead empty, it saves 'slot-1'. With both occupied: last_load_slot
        a configured slot runs slot_sync(True) on the slot slot_sync names, even when it differs from last_load_slot;
        last_load_slot slot16 saves nothing; beyond box_count * 4 saves 'slot-1'. It never changes last_load_slot."""
        variables = self.variables()
        synced = variables.get("slot_sync", "slot-1")
        if synced == "slot-1":
            return
        if not isinstance(synced, str):
            raise AttributeError("'%s' object has no attribute 'replace'" % (type(synced).__name__,))
        if self.hub_slot is None or not self.toolhead_detects():
            self.save("slot_sync", "slot-1")
            return
        loaded = variables.get("last_load_slot", EMPTY_SLOT) or EMPTY_SLOT
        if loaded == EMPTY_SLOT:
            return
        number = _slot_number(loaded)
        if number is None or number >= variables.get("box_count", 0) * 4:
            self.save("slot_sync", "slot-1")
            return
        self.stepper(synced).slot_sync(True)


class _Status:
    def __init__(self, status):
        self.status = status

    def get_status(self, eventtime=None):
        return dict(self.status)


class _HeaterConfig:
    """What the stand-in heater reads of a Box heater's config: QIDI's box.cfg limits for it (runtime, 2026-11), with
    the target_max_temp Valve Oil's box_config caps at 65 °C (klipper/klippy/extras/box_config.py)."""

    def __init__(self, name):
        self.name = name

    def get_name(self):
        return self.name

    def getfloat(self, option, default=None):
        return {"min_temp": -100., "max_temp": 100., "target_max_temp": 65.}.get(option, default)


class _AiFuncManager:
    def m4050(self):
        pass


def _no_stand_in(step):
    def run():
        raise HarnessGap(f"QIDI's {step} step has no stand-in")
    return run


def _unmodelled(command):
    def cmd(gcmd):
        raise HarnessGap(f"QIDI's {command} has no stand-in yet ({gcmd.get_commandline()})")
    return cmd
