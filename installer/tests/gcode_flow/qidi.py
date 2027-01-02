"""QIDI's compiled modules on a flow test's printer (qidi_modules.py): each loads from its config section as Klipper
loads it, and runs on the Box hardware in box_hardware.py.

Vendor holds that hardware with where the filament is, and reads back what QIDI's modules did. It has no behaviour of
QIDI's of its own. Tests set the filament and the hardware (inlets, hub_slot, insert, pull, caught, hardware), and
read QIDI's objects (box_extras, steppers) and the Box's status (controller), Valve Oil's in Klipper.
"""
from __future__ import annotations

import configparser
import functools
import importlib
import re
import sys
import types
from dataclasses import dataclass, field
from pathlib import Path

from installer.runtime import box_config
from installer.tests.gcode_flow import box_hardware, hardware, qidi_modules
from installer.tests.helpers import REPO_ROOT

if str(REPO_ROOT / "klipper/klippy") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "klipper/klippy"))
import stepper as klipper_stepper  # noqa: E402  (Klipper's)

EMPTY_SLOT = "slot16"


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
    # responding.
    load_failure: str | None = None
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


def filament_database(printer_id):
    """The class QIDI's own Box status has of a printer's filament list, which runs again after an uninstall. Made with
    file_path=, the list's JSON file."""
    module = qidi_modules.Modules(qidi_modules.FIRMWARE[printer_id]).load_replaced(STATUS)
    return getattr(module.MaterialDatabaseJosn, "func", module.MaterialDatabaseJosn)


def filament_list(printer) -> Path:
    """QIDI's filament list for a printer's firmware, which QIDI Client's folder holds on the printer."""
    return (REPO_ROOT / "installer/stock" / f"qidi-{printer.printer_id}-defaults" / "firmwares"
            / printer.firmware.rsplit("-", 1)[-1] / "filament_config" / "filament-0.4.json")


def _slot_number(slot):
    return int(slot[4:]) if isinstance(slot, str) and slot.startswith("slot") and slot[4:].isdigit() else None


_printer_stepper = klipper_stepper.PrinterStepper


def _slot_motor(config, units_in_radians=False):
    """Klipper's PrinterStepper, giving a Box slot's motor from the Box hardware (box_hardware.SlotStepper)."""
    printer = config.get_printer()
    slot = config.get_name().split()[-1]
    if getattr(printer, "vendor", None) is None or _slot_number(slot) is None:
        return _printer_stepper(config, units_in_radians)
    pins = printer.lookup_object("pins")
    mcu = pins.lookup_pin(config.get("step_pin"), can_invert=True)["chip"]
    pins.lookup_pin(config.get("dir_pin"), can_invert=True)
    stepper = printer.vendor.hardware.add_slot(slot, mcu)
    printer.lookup_object("stepper_enable").add_slot(slot, lambda: printer.vendor.hardware.geared(slot))
    return stepper


klipper_stepper.PrinterStepper = _slot_motor

# The config sections whose modules QIDI compiled, and Klipper's own that work with them: box_config, which builds each
# Box's slots, and multi_color_controller, the Box's status.
SECTIONS = ("box_extras", "box_config", "box_autofeed")
STATUS = "multi_color_controller"
# QIDI's RS-485 Box, for which Klipper has small modules of its own.
RS485 = ("box2base", "box485")


class Vendor:
    """QIDI's compiled modules on one printer, with the Box hardware they drive and where its filament is."""

    def __init__(self, printer, config):
        self.printer = printer
        self.gcode = printer.lookup_object("gcode")
        self.setup = printer.box_setup
        self.modules = qidi_modules.Modules(printer.firmware)
        # Without Valve Oil a printer runs QIDI's own Klipper, with QIDI's module for everything.
        self.stock = not config.has_section("vo_box_motion")
        self.box_extras = None
        self.controller = None
        self.steppers: dict = {}
        # The Box hardware these modules drive: slot motors, endstops, Box MCUs, the buffer switch, the load cell, and
        # where the filament is, which inlets, hub_slot, and the toolhead sensor read and move.
        self.hardware = box_hardware.BoxHardware(printer, self, config)
        # The hub of a slot on no configured Box, and whether the hub button last read filament.
        self._hub_slot = self.setup.hub_slot()
        self._hub_pressed = self._hub_slot is not None
        self.inlets = box_hardware.Inlets(self.hardware, self.setup.inlet_slots())
        self.caught = self.setup.caught
        self.unload_error = self.setup.unload_error
        self.load_failure = self.setup.load_failure
        # Each command QIDI's modules registered, whoever runs it now.
        self.registered: list[str] = []
        # Each command one of QIDI's own handlers ran.
        self.qidi_commands: list[str] = []
        # What QIDI's own slot code did: each tag read it started, each slot_load with can_load_slot as it was, and each
        # do_move as (slot, when it started, mm).
        self.rfid_reads: list[str] = []
        self.slot_loads: list[tuple] = []
        self.qidi_moves: list[tuple] = []

    def load(self, config, section) -> bool:
        module = section.split()[0]
        if module == "ai_func_manager":
            self.printer.add_object(section, _AiFuncManager())
            return True
        printer = self.printer
        if module == STATUS:
            if self.stock:
                loaded = self.modules.load_replaced(STATUS)
                loaded.MaterialDatabaseJosn = functools.partial(filament_database(printer.printer_id),
                                                                file_path=str(filament_list(printer)))
            else:
                loaded = importlib.import_module("extras." + STATUS)
                loaded.FILAMENT_LIST = str(filament_list(printer))
            self.controller = printer.objects[section] = loaded.load_config(config.getsection(section))
            if printer.slow_ready:
                reactor = printer.get_reactor()
                printer.register_event_handler(
                    "klippy:ready", lambda: reactor.pause(reactor.monotonic() + printer.slow_ready))
            return True
        if module in RS485 and not self.stock:
            loaded = importlib.import_module("extras." + module)
        elif module in RS485:
            loaded = self.qidis_rs485(module)
        elif module in SECTIONS:
            loaded = self.modules.load_replaced(module) if self.stock else importlib.import_module("extras." + module)
        else:
            return False
        handlers = dict(self.gcode.ready_gcode_handlers)
        init = getattr(loaded, "load_config_prefix" if len(section.split()) > 1 else "load_config")
        loading = init(config.getsection(section))
        printer.objects[section] = loading
        for command, handler in list(self.gcode.ready_gcode_handlers.items()):
            if handlers.get(command) is not handler and self.stock:
                self._watch_command(command, handler)
        if module == "box_extras":
            self.box_extras = loading
        elif module == "box_config":
            self._added_box()
        return True

    def qidis_rs485(self, name):
        if name == "box485":
            # QIDI's box485.py is one line that makes the manager.
            return types.SimpleNamespace(load_config=self.modules.load_replaced("box485_multicolor").Box485Manager)
        return self.modules.load_replaced(name)

    def _added_box(self):
        for name, stepper in self.printer.lookup_objects("box_stepper"):
            slot = name.split()[-1]
            if slot in self.steppers:
                continue
            self.steppers[slot] = stepper
            if self.stock:
                self._watch(stepper, "do_move", lambda distance, *_a, slot=slot, **_k: self.qidi_moves.append(
                    (slot, self.printer.get_reactor().monotonic(), distance)))
                self._watch(stepper, "slot_load", lambda slot=slot: self.slot_loads.append(
                    (slot, self.box_extras.can_load_slot)))
        for _name, reader in self.printer.lookup_objects("box_rfid"):
            if "start_rfid_read" not in vars(reader):
                self._watch(reader, "start_rfid_read", lambda stepper: self.rfid_reads.append(stepper.stepper_name))

    def _watch_command(self, command, handler):
        self.registered.append(command)

        @functools.wraps(handler)
        def noted(gcmd):
            self.qidi_commands.append(gcmd.get_commandline())
            return handler(gcmd)
        self.gcode.ready_gcode_handlers[command] = noted

    @staticmethod
    def _watch(obj, name, note):
        """Note each call of one of QIDI's methods, which then runs."""
        method = getattr(obj, name)

        @functools.wraps(method)
        def noted(*args, **kwargs):
            note(*args, **kwargs)
            return method(*args, **kwargs)
        setattr(obj, name, noted)

    # Where the filament is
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
        self.hardware.settle()

    def press_hub(self):
        """The hub button reads what the hub sensor sees, its callback run by Klipper from the reactor."""
        detected = self.hub_slot is not None or self.hardware.external_in_hub
        if detected == self._hub_pressed:
            return
        self._hub_pressed = detected
        if self.box_extras is not None:
            self.printer.get_reactor().register_callback(lambda eventtime: hardware.press_button(
                self.printer, self.hardware.hub_button, int(not detected), eventtime))

    def press_inlet(self, slot, detected):
        """The inlet sensor's button reads what the model's filament reached or left."""
        hardware.press_button(self.printer, self.hardware.inlet_pins[slot], int(not detected),
                              self.printer.get_reactor().monotonic())

    def insert(self, slot):
        """Filament pushed into the slot's inlet."""
        self.hardware.insert(slot)

    def pull(self, slot):
        """The slot's filament leaves its inlet sensor."""
        self.inlets.discard(slot)

    def found(self, slot):
        """QIDI's modules have what the sensors read of filament that was there before a test looked."""
        self._hub_pressed = self.hardware.detects("hub")
        if self.box_extras is not None:
            self.box_extras.b_endstop_state = int(not self._hub_pressed)
        if slot in self.steppers:
            self.steppers[slot].r_endstop_state = int(not self.hardware.detects("inlet", slot))

    # What a test reads
    def variables(self):
        save_variables = self.printer.lookup_object("save_variables", None)
        return dict(getattr(save_variables, "allVariables", {}) or {})

    def save_direct(self, name, value):
        """Save a variable as QIDI's modules do, with no G-code."""
        text = '"%s"' % (value,) if isinstance(value, str) else repr(value)
        self.printer.lookup_object("save_variables").cmd_SAVE_VARIABLE(self.gcode.create_gcode_command(
            "SAVE_VARIABLE", "SAVE_VARIABLE", {"VARIABLE": name, "VALUE": text}))

    def toolhead_detects(self):
        sensor = self.printer.lookup_object("filament_switch_sensor filament_switch_sensor")
        return sensor.get_status(None)["filament_detected"]

    def powered(self, slot):
        """Whether Klipper has SLOT's motor switched on."""
        return self.printer.lookup_object("stepper_enable").slot_lines[slot].enabled

    def ran(self, *commands):
        """Each line of these commands that QIDI's own handlers ran."""
        return [line for line in self.qidi_commands if line.split()[0].upper() in commands]

    @property
    def codes(self):
        """Each error code QIDI's modules sent to the console, in order."""
        return [code for line in self.printer.responses.lines for code in re.findall(r"Code:(QDE_[0-9_]+)", line)]


class _AiFuncManager:
    """The Q2's camera detection, QIDI's Python module, which no flow here reaches."""

    def m4050(self):
        pass
