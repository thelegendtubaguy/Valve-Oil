"""On the Plus 5, Q2 and Q2C the first of both X/Y motors to stall ends an X or Y touch: how the tree's corexy.py, tmc.py,
mcu.py and homing.py set that up. Both motors push on the frame for either axis, and a Plus 5's `stepper_x` motor slipped
there while only `stepper_y`'s driver was watched (5 of 37 homes). scripts/check_xy_homing_firmware.py runs the same
endstop code on QIDI's mainboard firmware."""
from __future__ import annotations

import types
import unittest
from unittest import mock

from installer.tests.gcode_flow import printer as _printer  # noqa: F401  (puts klipper/klippy on the path)
from installer.tests.klipper.test_mcu_endstop import ENDSTOP_COMMANDS, SYNC_RESET, Board, mcu

from extras import homing, tmc, tmc2240  # noqa: E402  (Valve Oil's Klipper's)
from kinematics import corexy  # noqa: E402

DIAG = {"stepper_x": "PC0", "stepper_y": "PB8"}
# What a touch sets in a driver, and what the driver goes back to
TOUCH = {"diag0_stall": 1, "en_pwm_mode": 0, "tcoolthrs": 0xFFFFF}
REST = {"diag0_stall": 0, "en_pwm_mode": 1, "tcoolthrs": 0}


class Dispatch:
    """The touch's trsync, which ends it for `reason`."""

    def __init__(self, board):
        self.steppers, self.reason = [], mcu.MCU_trsync.REASON_ENDSTOP_HIT
        self.oid = board.create_oid()

    def get_command_queue(self):
        return self

    def get_oid(self):
        return self.oid

    def add_stepper(self, stepper):
        self.steppers.append(stepper)

    def get_steppers(self):
        return self.steppers

    def start(self, print_time):
        return "completion"

    def wait_end(self, end_time):
        pass

    def stop(self):
        return self.reason


class Mainboard(Board):
    """Keeps what each endstop's queue sends, and answers endstop_query_state with the clock each pin triggered at."""

    def __init__(self, commands, version):
        super().__init__("mcu", commands)
        self.version, self.sent, self.triggered = version, [], {}

    def get_status(self, eventtime=None):
        return {"mcu_version": self.version}

    def lookup_command(self, message, cq=None):
        name = message.split()[0]
        if name not in [command.split()[0] for command in self._serial.msgparser.messages_by_name]:
            raise self._serial.msgparser.error("Unknown command: %s" % (name,))
        return types.SimpleNamespace(send=lambda args, minclock=0, reqclock=0: self.sent.append((cq, name, args)))

    def try_lookup_command(self, message):
        try:
            return self.lookup_command(message)
        except self._serial.msgparser.error:
            return None

    def lookup_query_command(self, message, response, oid=None, cq=None, is_async=False):
        return types.SimpleNamespace(send=lambda args: {"next_clock": self.triggered[args[0]]})

    def print_time_to_clock(self, print_time):
        return int(print_time * 1000)

    def seconds_to_clock(self, seconds):
        return int(seconds * 1000)

    def clock32_to_clock64(self, clock):
        return clock

    def clock_to_print_time(self, clock):
        return clock / 1000


class Driver:
    """A TMC2240's registers, as tmc.py's virtual endstop writes them."""

    def __init__(self):
        self.fields = tmc.FieldHelper(tmc2240.Fields, tmc2240.SignedFields, tmc2240.FieldFormatters)
        for field, value in REST.items():
            self.fields.set_field(field, value)
        self.registers = dict(self.fields.registers)

    def get_fields(self):
        return self.fields

    def set_register(self, name, value, print_time=None):
        self.registers[name] = value

    def read(self):
        return {field: self.fields.get_field(field, self.registers.get(self.fields.lookup_register(field), 0))
                for field in TOUCH}


class Printer:
    """The X and Y rails of a printer whose `virtual` motors home on their drivers' stall."""

    def __init__(self, commands=(), version="02.01.01.12", virtual=("stepper_x", "stepper_y")):
        self.board = Mainboard({**ENDSTOP_COMMANDS, **dict(commands)}, version)
        self.handlers, self.chips, self.drivers = [], {}, {}
        rails = {}
        for name in DIAG:
            if name in virtual:
                self.drivers[name] = Driver()
                section = types.SimpleNamespace(get_printer=lambda: self, get_name=lambda name=name: "tmc2240 " + name,
                                                get=lambda key, default=None, name=name: DIAG[name] if key == "diag0_pin"
                                                else default)
                tmc.TMCVirtualPinHelper(section, self.drivers[name])
                endstop = self.chips["tmc2240_" + name].setup_pin(
                    "endstop", {"pin": "virtual_endstop", "invert": 0, "pullup": 0})
            else:
                endstop = self.setup_pin("endstop", DIAG[name])
            stepper = types.SimpleNamespace(get_name=lambda name=name: name, get_mcu=lambda: self.board,
                                            set_trapq=lambda trapq: None)
            endstop.add_stepper(stepper)
            rails[name] = types.SimpleNamespace(
                get_endstops=lambda endstop=endstop, name=name: [(endstop, name)], get_steppers=lambda s=stepper: [s],
                setup_itersolve=lambda *args: None, get_range=lambda: (0., 300.))
        rails["stepper_z"] = types.SimpleNamespace(get_steppers=lambda: [], setup_itersolve=lambda *args: None,
                                                   get_range=lambda: (0., 300.))
        config = types.SimpleNamespace(getsection=lambda name: name, get_printer=lambda: self,
                                       getfloat=lambda name, default, **limits: default)
        toolhead = types.SimpleNamespace(get_trapq=lambda: None, get_max_velocity=lambda: (600., 20000.),
                                         Coord=lambda values: values)
        with mock.patch.object(corexy.stepper, "LookupMultiRail", rails.__getitem__):
            corexy.CoreXYKinematics(toolhead, config)
        self.endstops = {name: rails[name].get_endstops()[0][0] for name in DIAG}
        self.board.connect()

    def lookup_object(self, name, default=None):
        return self

    def register_chip(self, name, chip):
        self.chips[name] = chip

    def setup_pin(self, kind, pin):
        with mock.patch.object(mcu, "TriggerDispatch", Dispatch):
            return mcu.MCU_endstop(self.board, {"pin": pin, "pullup": 0, "invert": 1})

    def register_event_handler(self, event, handler):
        self.handlers.append((event, handler))

    def send_event(self, event, *args):
        for name, handler in self.handlers:
            if name == event:
                handler(*args)

    def touch(self, name, reason=mcu.MCU_trsync.REASON_ENDSTOP_HIT, triggered=True):
        """A homing move of the axis `name` homes, which ends for `reason`. Returns what home_wait does, each driver's
        registers during it and after it, and the commands the mainboard got."""
        endstop = self.endstops[name]
        move = homing.HomingMove(self, [(endstop, name)], toolhead=object())
        endstop._dispatch.reason = reason
        self.board.sent.clear()
        self.send_event("homing:homing_move_begin", move)
        during = {name: driver.read() for name, driver in self.drivers.items()}
        endstop.home_start(1., .004, 4, .01, triggered)
        ended = endstop.home_wait(9.)
        self.send_event("homing:homing_move_end", move)
        return ended, during, {name: driver.read() for name, driver in self.drivers.items()}, list(self.board.sent)


COUNTS = {SYNC_RESET: 43}


class EitherMotorTests(unittest.TestCase):
    def test_both_drivers_watch_a_touch_and_go_back_after_it(self) -> None:
        printer = Printer(COUNTS)
        printer.board.triggered = {endstop._oid: 5000 for endstop in printer.endstops.values()}
        for name in DIAG:
            _, during, after, _ = printer.touch(name)
            self.assertEqual(during, {"stepper_x": TOUCH, "stepper_y": TOUCH})
            self.assertEqual(after, {"stepper_x": REST, "stepper_y": REST})

    def test_both_endstops_are_armed_on_the_homing_axis_trsync_and_the_count_reset_behind_them(self) -> None:
        printer = Printer(COUNTS)
        printer.board.triggered = {endstop._oid: 5000 for endstop in printer.endstops.values()}
        for name, other in (("stepper_x", "stepper_y"), ("stepper_y", "stepper_x")):
            ours, theirs = printer.endstops[name], printer.endstops[other]
            *_, sent = printer.touch(name)
            trsync = ours._dispatch.get_oid()
            self.assertEqual([(command, args) for _, command, args in sent], [
                ("endstop_home", [ours._oid, 1000, 4, 4, 10, 0, trsync, 1]),
                ("endstop_home", [theirs._oid, 1000, 4, 4, 10, 0, trsync, 0]),
                ("endstop_sync_reset", [ours._oid]),
                ("endstop_home", [ours._oid, 0, 0, 0, 0, 0, 0, 0]),
                ("endstop_home", [theirs._oid, 0, 0, 0, 0, 0, 0, 0])])
            # One queue keeps them in this order on their way.
            self.assertEqual({id(queue) for queue, _, _ in sent}, {id(ours._dispatch)})

    def test_the_touch_ends_when_the_motor_that_ended_it_stalled(self) -> None:
        printer = Printer(COUNTS)
        x, y = printer.endstops["stepper_x"], printer.endstops["stepper_y"]
        printer.board.triggered = {x._oid: 5010, y._oid: 3010}
        reasons = mcu.MCU_trsync
        self.assertEqual(printer.touch("stepper_x")[0], 5.)
        self.assertEqual(printer.touch("stepper_x", reasons.REASON_OTHER_ENDSTOP)[0], 3.)
        self.assertEqual(printer.touch("stepper_y", reasons.REASON_OTHER_ENDSTOP)[0], 5.)
        # Nothing ended it
        for reason in (reasons.REASON_HOST_REQUEST, reasons.REASON_PAST_END_TIME):
            self.assertEqual(printer.touch("stepper_x", reason)[0], 0.)
        with self.assertRaisesRegex(Exception, "Communication timeout"):
            printer.touch("stepper_x", reasons.REASON_COMMS_TIMEOUT)

    def test_the_q2_firmware_needs_no_reset(self) -> None:
        for version in ("02.01.01.09", "02.01.01.09-valve-oil.1"):
            with self.subTest(version=version):
                printer = Printer(version=version)
                printer.board.triggered = {endstop._oid: 5000 for endstop in printer.endstops.values()}
                _, during, _, sent = printer.touch("stepper_x")
                self.assertEqual(during["stepper_y"], TOUCH)
                self.assertEqual([command for _, command, _ in sent], ["endstop_home"] * 4)

    def assert_alone(self, printer) -> None:
        printer.board.triggered = {endstop._oid: 5000 for endstop in printer.endstops.values()}
        for name, other in (("stepper_x", "stepper_y"), ("stepper_y", "stepper_x")):
            ended, during, _, sent = printer.touch(name)
            self.assertEqual(ended, 4.99)
            self.assertEqual(during.get(other, REST), REST)
            self.assertEqual([args[0] for _, _, args in sent], [printer.endstops[name]._oid] * 2)
            self.assertEqual({command for _, command, _ in sent}, {"endstop_home"})

    def test_unknown_firmware_without_the_reset_homes_on_one_motor(self) -> None:
        """It could count them, and a touch would then push until both stall."""
        self.assert_alone(Printer(version="02.01.01.13"))

    def test_an_axis_with_an_endstop_of_its_own_homes_on_it(self) -> None:
        self.assert_alone(Printer(COUNTS, virtual=("stepper_x",)))
        self.assert_alone(Printer(COUNTS, virtual=()))


if __name__ == "__main__":
    unittest.main()
