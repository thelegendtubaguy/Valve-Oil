"""Klipper's multi_color_controller, Valve Oil's own, gives clients the Box status that QIDI's compiled module gives and
runs the commands it ran.

QIDI's runs on an uninstalled printer that is shown the same Box, saved variables, and sensors at the same time. Every
difference is listed here with why it is there, and any other fails."""
from __future__ import annotations

import contextlib
import json
import re
import unittest
from unittest.mock import Mock, patch

from installer.tests.gcode_flow import slicer
from installer.tests.gcode_flow.checks import FlowTestCase
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup
from installer.tests.gcode_flow.qidi_status import PrinterWithQidiStatus

# What changes each time the Box's air does, which Valve Oil's shows again once it moved this far, so that the sensor's
# last digit doesn't send the status to every client each second.
TEMP_STEP = .1
# Without a USB Box QIDI's looks for RS-485 Boxes, which Valve Oil doesn't support, and its status says so. Valve Oil's
# has the same fields with a Box and without.
RS485_BOX_FIELDS = ("box", "box_mcu_id", "version", "aht20_valid", "box_heater_status", "ntc0", "ntc1", "auto_feed_enable",
                    "wrapping_detect", "belong_with", "error_status", "flow_state")
RS485_FIELDS = ("buffer_mcu_id", "box_warning_info")
USB_FIELDS = {"identity": "box_v1", "is_tool_change": 0, "b_endstop_state": 0}
# Commands and endpoints QIDI's module has and Klipper no longer does.
DROPPED_COMMANDS = {
    "EX_START_DRYING": "only QIDI's own screen sent it, and its timer shuts Klipper down with the bed hot",
    "EX_STOP_DRYING": "it ends what EX_START_DRYING started",
    "SET_BOX_BELONG_WITH_ATTR": "it is for RS-485 Boxes",
}
DROPPED_ENDPOINTS = {
    "multi_color_controller/set_filament_info": "nothing calls it, and it saves a Box slot's color as its filament",
}
NO_COLOR = ["#FAFAFA"]
# What Fluidd reads of each slot's filament in box_extras.
FLUIDD_FIELDS = ("index", "filament_id", "filament_str", "filament_type", "vendor_str", "color_rgb_str", "min_temp",
                 "max_temp", "box_max_temp")


class Printer(PrinterWithQidiStatus):
    def _add_boards(self, config):
        super()._add_boards(config)
        self.sensors = [Sensor() for _ in range(self.box_setup.boxes)]
        for number, sensor in enumerate(self.sensors, 1):
            self.objects["aht20_f heater_box%d" % number] = sensor

    def save(self, **values):
        for name, value in values.items():
            self.vendor.save_direct(name, value)

    @contextlib.contextmanager
    def saved(self, **values):
        """The printer with other saved values, which the file couldn't all hold."""
        store = self.lookup_object("save_variables")
        before = store.allVariables
        store.allVariables = {**before, **values}
        try:
            yield
        finally:
            store.allVariables = before

    def statuses(self):
        """(QIDI's status, Valve Oil's) as clients get them, or the error that QIDI's raised."""
        now = self.get_reactor().monotonic()
        self.qidi.see()
        try:
            theirs = as_sent(self.qidi.controller.get_status(now))
        except Exception as e:
            theirs = e
        return theirs, as_sent(self.vendor.controller.get_status(now))


class Sensor:
    """A Box's temperature and humidity (Klipper's aht20_f.py)."""

    temp, humidity = 24.5, 31

    def get_status(self, eventtime):
        return {"temperature": round(self.temp, 2), "humidity": self.humidity}


def as_sent(status):
    return json.loads(json.dumps(status))


def flat(status):
    """The status's fields with the Box's among them, each with its object's name."""
    return {f"{name}.{field}": value for name, values in status.items()
            for field, value in (values if isinstance(values, dict) else {"": values}).items()}


def usb_shape(box):
    """QIDI's status for no Box with the fields Valve Oil's has."""
    buffer = {"buffer_hall0_adc": 0, "buffer_hall1_adc": 0, "buffer_photo0": False, "buffer_photo1": False,
              "buffer_version": ""}
    dropped = {"box%d_%s" % (number, name) for number in range(4) for name in RS485_BOX_FIELDS} | set(RS485_FIELDS)
    usb = {**{name: value for name, value in box.items() if name not in dropped}, **USB_FIELDS, **buffer}
    # The Smart 5's loaded_slot is None, and the other printers' is the external spool.
    return {**usb, "loaded_slot": usb["loaded_slot"] or "slot16"}


def slot(number, spool):
    """The Box status's fields for one slot's spool."""
    return {"box%d_filament_info_%d_%s" % (number // 4, number % 4, name): value for name, value in spool.items()}


PLA = {"filament_id": "QFA00", "vendor_str": "QIDI", "filament_str": "PLA Basic", "filament_type": "PLA",
       "min_temp": 190, "max_temp": 240, "box_min_temp": 0, "box_max_temp": 0}


class BoxStatusTests(FlowTestCase):
    maxDiff = None

    def assertSameStatus(self, printer, step):
        step = f"{printer.printer_id}, {printer.box_setup.boxes} Boxes, {step}"
        theirs, ours = printer.statuses()
        if isinstance(theirs, Exception):
            raise AssertionError(f"{step}: QIDI's status failed") from theirs
        if not printer.box_setup.boxes:
            theirs["box"] = usb_shape(theirs["box"])
        for number in range(4):
            name = "box%d_aht20_temp" % number
            if abs(theirs["box"][name] - ours["box"][name]) < TEMP_STEP:
                theirs["box"][name] = ours["box"][name]
        with self.subTest(step):
            self.assertEqual(*({name: value for name, value in flat(status).items() if value != flat(other).get(name, "missing")}
                               for status, other in ((theirs, ours), (ours, theirs))), step)

    def printers(self, boxes=(0, 1, 2, 4)):
        for printer_id in FIRMWARE:
            for count in boxes:
                yield Printer(printer_id, box=BoxSetup(
                    boxes=count, enable_box=int(count > 0), tools={n: "slot%d" % n for n in range(4)} if count else {},
                    inlets=frozenset(("slot0", "slot1") if count else ())), filament_detected=False)

    def test_status_is_qidis_while_the_box_is_used(self):
        for printer in self.printers():
            printer.idle()
            self.assertSameStatus(printer, "start")
            for name, value in (("enable_box", 0), ("auto_read_rfid", 1), ("auto_init_detect", 1), ("auto_reload_detect", 1),
                                ("load_retry_num", 3), ("last_load_slot", "slot1"), ("last_load_slot", "slot16"),
                                ("filament_slot0", "QFG00"), ("color_slot0", ["FF0000"]), ("filament_slot1", "QFG00"),
                                ("color_slot1", ["#FF0000"]), ("color_slot0", ["ff0000", "00FF00"]),
                                ("color_slot1", ["ff0000", "00FF00"]), ("filament_slot16", "QFG00"),
                                ("color_slot16", "0A2CA5"), ("enable_box", 1)):
                printer.save(**{name: value})
                self.assertSameStatus(printer, f"{name} saved as {value!r}")
            printer.set_filament_detected(True)
            self.assertSameStatus(printer, "filament at the toolhead")
            printer.set_filament_detected(False)
            if not printer.box_setup.boxes:
                continue
            for temp, humidity in ((24.56, 31), (31.237, 55), (-3.456, 1), (0., 0), (46., 100)):
                printer.sensors[0].temp, printer.sensors[0].humidity = temp, humidity
                self.assertSameStatus(printer, f"{temp} °C and {humidity} %")
            printer.vendor.insert("slot2")
            self.assertSameStatus(printer, "filament inserted")
            printer.vendor.pull("slot2")
            for line in ("SET_HEATER_TEMPERATURE HEATER=heater_box1 TARGET=45.5", "READ_RFID SLOT=0",
                         "LOAD_FILAMENT_CONTROL SLOT=0", "UNLOAD_FILAMENT_CONTROL SLOT=0", "EJECT_FILAMENT_CONTROL SLOT=0",
                         "BOX_START_DRYING BOX=1 TEMP=45 TIME=1"):
                printer.command(line)
                self.assertSameStatus(printer, line)
            printer.invoke_shutdown("the Box was unplugged")
            self.assertSameStatus(printer, "shutdown")

    def test_status_is_qidis_through_a_print_with_a_tool_change(self):
        for printer in self.printers(boxes=(2,)):
            steps = []
            printer.gcode.register_command(
                "LOOK", lambda gcmd: (self.assertSameStatus(printer, gcmd.get("AT")), steps.append(gcmd.get("AT"))))
            printer.vendor.insert("slot1")
            job = slicer.print_from_start("orca", printer.printer_id, filaments=[slicer.Filament()] * 2, tool=0)
            printer.print_file("LOOK AT=before\n%s\nLOOK AT=start\nT1\nLOOK AT=change\n" % job.text)
            self.assertEqual(steps, ["before", "start", "change"])
            self.assertFalse(printer.is_shutdown(), printer.shutdown_message)
            self.assertSameStatus(printer, "after")

    def test_every_saved_filament_and_color_shows_as_qidis_or_as_listed(self):
        """A value QIDI's module can't read shuts Klipper down or shows as text. Valve Oil's takes it as unset."""
        same = {"filament": ("QFG00", "QFL99", "qfa00", " QFA00 ", "7", "None", 7, -1, True),
                "color": (1, 1.5, True, None, "", "FF0000", "#ff0000", "ff0000", "x", ["FF0000"], ["ff0000", "#00FF00"],
                          ["FF0000", "00FF00", "0000FF", "ABCDEF", "123456"], [], [1], ["", "FF0000"],
                          ["", ""], ["FF0000", 1], [None, "FF0000"], {"a": 1})}
        # What QIDI's has for each in a Box slot, whose other fields are then an unknown filament's.
        text = {1.5: "1.5", ("QFA00",): "('QFA00',)", ("QFA00", 1): "('QFA00', 1)"}
        default = {"extra": {"filament_info": {**PLA, "color_rgb_str": NO_COLOR, "filament_per": 100},
                             "identity": "external"}}
        for printer in self.printers(boxes=(1,)):
            printer.idle()
            for kind, values in same.items():
                for value in values:
                    for number in (0, 1, 16):
                        with printer.saved(**{"%s_slot%d" % (kind, number): value}):
                            self.assertSameStatus(printer, f"{kind}_slot{number} {value!r}")
            # An external spool's empty ID is shown as it is by QIDI's.
            with printer.saved(filament_slot16=""):
                theirs, ours = printer.statuses()
                self.assertEqual((theirs["extra"]["filament_info"]["filament_str"], ours["extra"]), ("Unknown", default["extra"]))
            for value, shown in text.items():
                with self.subTest(value=value), printer.saved(filament_slot0=value):
                    theirs, ours = printer.statuses()
                    self.assertEqual(theirs["box"]["box0_filament_info_0_filament_id"], shown)
                    self.assertEqual(ours["box"], {**ours["box"], **slot(0, PLA)})
                with self.subTest(value=value), printer.saved(filament_slot16=value):
                    theirs, ours = printer.statuses()
                    self.assertIsInstance(theirs, TypeError)
                    self.assertEqual(ours["extra"], default["extra"])
            for value in ("slot1", [1]):
                with self.subTest(box_count=value), printer.saved(box_count=value):
                    theirs, ours = printer.statuses()
                    self.assertIsInstance(theirs, (TypeError, ValueError))
                    self.assertEqual((ours["box_count"], ours["box"]["box0_is_online"]), (0, 0))
            for name, unset in (("enable_box", 0), ("auto_read_rfid", 0), ("last_load_slot", "slot16")):
                with self.subTest(name), printer.saved(**{name: None}):
                    theirs, ours = printer.statuses()
                    place = "box" if name == "last_load_slot" else None
                    self.assertEqual([(status[place] if place else status)[name] for status in (theirs, ours)],
                                     [None, unset])

    def test_box_extras_gives_fluidd_the_filaments_qidis_gives(self):
        for printer in self.printers(boxes=(1, 2)):
            printer.idle()
            for value in ("QFG00", "QFL99", " QFA00 ", "", "7", 7, None, True):
                for color in (["ff0000", "#00FF00"], "FF0000", "", None, 7):
                    with self.subTest(filament=value, color=color), printer.saved(filament_slot1=value, color_slot1=color):
                        printer.qidi.see()
                        theirs = printer.qidi.printer.status("box_extras")["boxes"]
                        ours = printer.status("box_extras")["boxes"]
                        self.assertEqual([[{name: info[name] for name in FLUIDD_FIELDS} for info in box["filament_info"]]
                                          for box in theirs], [box["filament_info"] for box in ours])

    def test_every_command_and_endpoint_is_valve_oils_or_listed(self):
        for printer in self.printers(boxes=(1,)):
            printer.idle()
            missing = set(printer.qidi.commands) - set(printer.gcode.ready_gcode_handlers)
            self.assertEqual(missing, set(DROPPED_COMMANDS) & set(printer.qidi.commands))
            self.assertEqual(set(printer.qidi.endpoints) - set(printer.lookup_object("webhooks")._endpoints),
                             set(DROPPED_ENDPOINTS))

    def run_both(self, printer, line):
        """What a command did in QIDI's module and in Valve Oil's: the G-code it sent, the saved variables it changed,
        how it failed, and whether it said something. The G-code isn't run, apart from what saves a variable."""
        name = line.split()[0]
        params = {key: value.strip("'") for key, value in re.findall(r"(\w+)=('[^']*'|\S*)", line)}
        seen = []
        printer.qidi.see()
        for theirs in (True, False):
            runs = printer.qidi.printer if theirs else printer
            gcode, store = runs.gcode, runs.lookup_object("save_variables")
            before, lines, sent, error = store.allVariables, len(runs.responses.lines), [], None
            run = gcode.run_script_from_command

            def send(script):
                if not script.startswith("SAVE_VARIABLE"):
                    sent.extend(script.splitlines())
                    return
                with patch.object(gcode, "run_script_from_command", run):
                    run(script)
            with patch.object(gcode, "run_script_from_command", send):
                try:
                    if theirs:
                        printer.qidi.commands[name](gcode.create_gcode_command(name, line, params))
                    else:
                        gcode.ready_gcode_handlers[name](gcode.create_gcode_command(name, line, {}))
                except printer.command_error:
                    error = "failed"
                except Exception as e:
                    error = type(e).__name__
            changed = {key: value for key, value in store.allVariables.items() if before.get(key) != value}
            store.allVariables = before
            seen.append({"sent": sent, "saved": changed, "error": error, "said": len(runs.responses.lines) > lines})
        return seen

    def test_commands_do_what_qidis_do(self):
        lines = ["SET_ENABLE_RFID_READ ENABLE=1", "SET_ENABLE_INIT_READ_RFID ENABLE=1", "SET_ENABLE_AUTO_RELOAD ENABLE=1",
                 "SET_ENABLE_RFID_READ ENABLE=0", "SET_ENABLE_RFID_READ", "SET_ENABLE_RFID_READ ENABLE=x",
                 "SET_BOX_TEMP_CONTROL BOX=1 TEMP=45", "SET_BOX_TEMP_CONTROL BOX=1 TEMP=0", "SET_BOX_TEMP_CONTROL BOX=1",
                 "SET_BOX_TEMP_CONTROL BOX=x TEMP=1", "BOX_TEMP_SET VT0=40 VT1=45", "BOX_TEMP_SET",
                 "DISABLE_BOX_HEATER", "EXTRUSION_AND_FLUSH HOTEND=230", "EXTRUSION_AND_FLUSH HOTEND=300",
                 "EXTRUSION_AND_FLUSH", "EXTRUSION_AND_FLUSH HOTEND=x"]
        update = "UPDATE_FILAMENT_INFORMATION SLOT=%s COLOR='%s' VENDOR='%s' FILAMENT='%s'"
        lines += [update % values for values in (
            (0, "FF0000", "QIDI", "PETG Basic"), (3, "#00ff00", "Generic", "PLA"), (5, "0A2CA5", "QIDI", "PLA Basic"),
            (16, "00FF00", "Generic", "PLA"), (0, "", "QIDI", "PLA Basic"), (0, "FF0000", "", "QIDI PLA Basic"),
            (0, "FF0000", "QIDI", "Nope"), (0, "FF0000", "qidi", "PLA Basic"),
            ("x", "FF0000", "QIDI", "PLA Basic"))]
        for printer in self.printers(boxes=(1,)):
            printer.idle()
            for last in ("QFA00", "QFG00", "QFT01", "ZZ", ""):
                printer.save(filament_slot0="QFG00", filament_slot1="QFG00", last_load_filament_id=last)
                for line in lines if last == "QFA00" else [x for x in lines if x.startswith("EXTRUSION_AND_FLUSH")]:
                    if line.split()[0] not in printer.qidi.commands:
                        self.assertEqual((line.split()[0], printer.printer_id), ("EXTRUSION_AND_FLUSH", "smart5"))
                        continue
                    with self.subTest(line=line, last=last):
                        theirs, ours = self.run_both(printer, line)
                        self.assertEqual(theirs, ours)

    def test_a_prints_boxes_heat_as_with_qidis(self):
        """The lowest temperature of a Box's tools, and no more than the filament in the Box that stands the least."""
        lines = ["DISABLE_BOX_HEATER", "BOX_TEMP_SET VT0=40", "BOX_TEMP_SET VT0=90", "BOX_TEMP_SET VT1=60",
                 "BOX_TEMP_SET VT0=43 VT1=40", "BOX_TEMP_SET VT0=40 VT4=43", "BOX_TEMP_SET VT4=90", "BOX_TEMP_SET VT0=0",
                 "BOX_TEMP_SET VT0=40 VT1=0", "BOX_TEMP_SET VT0=-5", "BOX_TEMP_SET VT3=40", "BOX_TEMP_SET VT16=40",
                 "BOX_TEMP_SET T0=40", "BOX_TEMP_SET", "DISABLE_BOX_HEATER", "DISABLE_BOX_HEATER"]
        # 65, 45 and 0 °C, a filament the library doesn't have, and none saved.
        filaments = ("QFN04", "QFL12", "QFA00", "QFL99", "")
        odd = ["BOX_TEMP_SET VT0=abc", "BOX_TEMP_SET VT0=40 VT1=44.6", "BOX_TEMP_SET VT0=40 VT9=40"]
        for printer in self.printers(boxes=(2,)):
            printer.idle()
            # Tool 9 is on no slot.
            printer.save(**{"value_t%d" % tool: "slot%d" % {0: 0, 1: 1, 3: 4, 4: 4}.get(tool, tool) for tool in range(8)})
            printer.vendor.pull("slot1")
            printer.vendor.pull("slot0")
            printer.vendor.pull("slot4")
            for first in filaments:
                for second, inlets in (("QFN04", ("slot0",)), ("QFN04", ("slot0", "slot1", "slot4")),
                                       ("QFL12", ("slot0", "slot1")), ("QFN04", ())):
                    for slot in ("slot0", "slot1", "slot4"):
                        printer.vendor.steppers[slot].r_endstop_state = int(slot not in inlets)
                    with printer.saved(filament_slot0=first, filament_slot1=second, filament_slot4=first):
                        # The Smart 5's raises an error that shuts Klipper down for what can't be used.
                        for line in lines + (odd if printer.printer_id != "smart5" else []):
                            with self.subTest(line=line, filaments=(first, second), inlets=inlets):
                                theirs, ours = self.run_both(printer, line)
                                self.assertEqual(theirs, ours)
            for line in odd:
                with self.subTest(line=line):
                    _, ours = self.run_both(printer, line)
                    self.assertEqual((ours["sent"], ours["error"], ours["said"]), ([], None, True))

    def test_commands_that_differ_from_qidis_are_listed(self):
        slot0 = "UPDATE_FILAMENT_INFORMATION SLOT=0 VENDOR=QIDI FILAMENT='PLA Basic'"
        cases = {
            # QIDI's raises an error that shuts Klipper down.
            slot0: ("TypeError", "failed"),
            "UPDATE_FILAMENT_INFORMATION SLOT=0": ("TypeError", "failed"),
            # QIDI's saves the filament of a slot no Box has.
            slot0.replace("=0", "=99") + " COLOR=FF0000": (None, "failed"),
            slot0.replace("=0", "=-1") + " COLOR=FF0000": (None, "failed"),
            # QIDI's saves text that isn't a color.
            slot0 + " COLOR=red": (None, "failed"),
            # QIDI's saves no filament for the external spool, and then its status shuts Klipper down.
            "UPDATE_FILAMENT_INFORMATION SLOT=16 COLOR=FF0000 VENDOR=QIDI FILAMENT=Nope": ("TypeError", None),
        }
        for printer in self.printers(boxes=(1,)):
            printer.idle()
            for line, errors in cases.items():
                with self.subTest(line=line):
                    theirs, ours = self.run_both(printer, line)
                    self.assertEqual((theirs["error"], ours["error"]), errors)
                    self.assertEqual(ours["saved"], {})
            # QIDI's keeps the # of an external spool's color. Both show it with one.
            theirs, ours = self.run_both(
                printer, "UPDATE_FILAMENT_INFORMATION SLOT=16 VENDOR=QIDI FILAMENT='PLA Basic' COLOR='#00FF00'")
            self.assertEqual([seen["saved"]["color_slot16"] for seen in (theirs, ours)], [["#00FF00"], ["00FF00"]])

    def test_an_unchanged_status_is_the_same_object(self):
        """Klipper's status pass skips an object whose status is the one it had, instead of comparing 450 values."""
        for printer in self.printers(boxes=(2,)):
            printer.idle()
            status = printer.vendor.controller.get_status()
            printer.sensors[0].temp += TEMP_STEP / 2
            self.assertIs(printer.vendor.controller.get_status(), status)
            printer.save(vo_unrelated=1)
            self.assertIs(printer.vendor.controller.get_status(), status)
            box = dict(status["box"])
            printer.sensors[0].temp += TEMP_STEP
            self.assertIsNot(printer.vendor.controller.get_status(), status)
            self.assertEqual(status["box"], box, "a status clients have doesn't change")

    def test_a_status_that_cannot_be_made_stays_as_it_was(self):
        printer = Printer("max4", box=BoxSetup(boxes=1, enable_box=1), filament_detected=False)
        printer.idle()
        controller = printer.vendor.controller
        status = controller.get_status()
        with patch.object(controller.native, "update", side_effect=ValueError("broken")), self.assertLogs(level="ERROR"):
            printer.save(filament_slot0="QFG00")
            self.assertIs(controller.get_status(), status)
            self.assertIs(controller.get_status(), status)
        self.assertEqual(controller.get_status()["box"]["box0_filament_info_0_filament_id"], "QFG00")
        self.assertSameStatus(printer, "once it works")

    def test_without_the_library_clients_get_an_empty_status(self):
        from extras import multi_color_controller
        # The simulated boards need the library too, so only this module finds none.
        with patch.object(multi_color_controller, "vo_klippy", Mock(get_lib=lambda: None)), \
                self.assertLogs(level="ERROR"):
            printer = FlowPrinter("max4", box=BoxSetup(boxes=1, enable_box=1), filament_detected=False)
            printer.idle()
        self.assertEqual(printer.vendor.controller.get_status()["box"], {})
        self.assertTrue([line for line in printer.responses.lines if "can't be shown" in line])
        self.assertFalse(printer.is_shutdown(), printer.shutdown_message)


if __name__ == "__main__":
    unittest.main()
