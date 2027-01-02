"""What the motor tests do to a printer. Each scenario runs the same on QIDI's modules and Valve Oil's.

A scenario is a function of a run.Run inside a running Klippy, and `@on` says which printer it runs on and how that
printer is set up: `changes` to its config, `before` Klipper starts, and `then` what follows a restart of Klipper. It
says what it did with `run.step`, which records each command's error, how long it took, where the motors ended up, and
what the console said.
"""
from __future__ import annotations

import os
import tempfile
import threading
from pathlib import Path

SCENARIOS = {}
# What only Valve Oil's modules do, which test_stall_detector.py checks
OWN = {}


def on(printer, name=None, scenarios=SCENARIOS, **setup):
    def register(function):
        scenarios[name or function.__name__] = {"printer": printer, "run": function, **setup}
        return function
    return register


def max4(function=None, **setup):
    return on("max4", **setup) if function is None else on("max4")(function)


def smart5(function=None, **setup):
    return on("smart5", **setup) if function is None else on("smart5")(function)


def rest(run):
    """Does nothing but be there, for what Klipper says and sends as it starts."""
    run.wait(1.)


# The Max 4's bus and the drivers behind it

def frame(addr, *body, start=0xFB):
    data = bytes((start, addr, *body))
    return data + bytes((sum(data) & 0xFF,))


STATUSES = "cl_interface", "closed_loop x", "closed_loop y"
MAX4_COMMANDS = ("RESET_MOTOR_POSITION_ERROR", "READ_MOTOR_STATUS", "READ_MOTOR_VERSION", "READ_MOTOR_TEMP",
                 "READ_MOTOR_CURRENT", "READ_CODER_ERROR")


@max4
def bus_start(run):
    """Klipper starts, and the first polls."""
    run.status(*STATUSES)
    run.wait(8.)
    run.status(*STATUSES)
    bus = run.lookup("cl_interface")
    run.note(addresses=bus.name2addr, properties=bus.device_properties,
             events=sorted(name for name in run.printer.klippy.event_handlers if name.startswith("cl:")))
    run.wait(25.)


@max4
def bus_home(run):
    """Cold homes, and the same again. The last one's ends are this printer's homing repeatability."""
    run.step("G28 X")
    run.step("G28 Y")
    for _ in range(4):
        run.step("G1 X200 Y200 F12000\nM400")
        run.step("G28 X Y")
    run.wait(12.)


@max4
def bus_commands(run):
    """What the modules' own commands send, with the drivers' answers to them."""
    run.wait(6.)
    for command in MAX4_COMMANDS:
        for which in ("", " STEPPER=x", " STEPPER=y"):
            run.step(command + which)
            run.wait(1.)
    for odd in (" STEPPER=z", " STEPPER=", " STEPPER=X", " STEPPER=x Y=1"):
        run.step("RESET_MOTOR_POSITION_ERROR" + odd)
        run.wait(1.)


@max4
def bus_position_error_reset(run):
    """RESET_MOTOR_POSITION_ERROR with a position error, at rest and while the motors turn."""
    run.step("G28 X Y")
    run.step("RESET_MOTOR_POSITION_ERROR STEPPER=x")
    run.wait(1.)
    run.at(.5, lambda: run.printer.klippy.get_reactor().register_async_callback(
        lambda when: run.step("RESET_MOTOR_POSITION_ERROR STEPPER=y")))
    run.step("G1 X250 Y150 F3000\nM400")
    run.wait(1.)
    run.step("G28 X Y")


def _poll_answered(name, answer, **setup):
    """X's status requests answered with something else from 2 s after Klipper is ready, for three polls."""
    def scenario(run):
        run.wait(2.)
        usual = run.board.answer
        run.board.answer = lambda request, reply: answer(request, reply) if request[1:3] == b"\x01\x37" else reply
        run.wait(28.)
        run.status(*STATUSES)
        run.board.answer = usual
        run.wait(12.)
        run.status(*STATUSES)
        run.step("G28 X Y")
    on("max4", "bus_answer_" + name, **setup)(scenario)


def _bad(reply):
    return reply[:-1] + bytes((reply[-1] ^ 0xFF,))


# Each of these is what noise, a dead driver or a slow one leaves of an answer
_poll_answered("with_wrong_checksum", lambda request, reply: _bad(reply))
_poll_answered("with_flipped_status", lambda request, reply: reply[:3] + b"\x02" + reply[4:])
_poll_answered("cut_short", lambda request, reply: reply[:3])
_poll_answered("of_one_byte", lambda request, reply: reply[:1])
_poll_answered("of_no_bytes", lambda request, reply: b"")
_poll_answered("too_long", lambda request, reply: reply + b"\x00\x00")
_poll_answered("twice", lambda request, reply: [reply, reply])
_poll_answered("from_the_other_driver", lambda request, reply: frame(3, *reply[2:-1]))
_poll_answered("from_a_stranger", lambda request, reply: frame(9, *reply[2:-1]))
_poll_answered("of_another_function", lambda request, reply: frame(1, 0x55, 1))
_poll_answered("with_another_start", lambda request, reply: b"\xfa" + reply[1:])
_poll_answered("never", lambda request, reply: None)
_poll_answered("with_noise_first", lambda request, reply: [b"\x00\xff\x80", reply])


@max4
def bus_answer_late(run):
    """X answers its status requests after 0.7 s, when the bus has moved on."""
    run.wait(2.)
    run.board.drivers["x"].delays[0x37] = .7
    run.wait(28.)
    run.status(*STATUSES)
    run.step("G28 X Y")


@max4
def bus_noise_at_rest(run):
    """Frames nobody asked for."""
    run.wait(7.)
    for data in (b"", b"\xfb", b"\xfb\x01", b"\xfb\x01\x37", b"\xfb\x09\x37\x01\x3c", frame(1, 0x37, 1), bytes(40),
                 frame(1, 0x40, 9, 1, 2, 3), frame(3, 0x57, 1)):
        run.board.say(data)
        run.wait(.2)
        run.note(said=data, klipper=run.printer.state())
    run.step("G28 X Y")


def _at_start(**attributes):
    def before(run):
        for axis, values in attributes.items():
            for name, value in values.items():
                setattr(run.board.drivers[axis], name, value)
    return before


@max4(before=_at_start(x={"silent": True}))
def bus_x_silent_from_the_start(run):
    run.wait(3.)
    run.status(*STATUSES)
    run.step("G28 X")
    run.step("G28 Y")
    run.wait(60.)
    run.status(*STATUSES)
    run.board.drivers["x"].silent = False
    run.wait(12.)
    run.status(*STATUSES)
    run.step("G28 X Y")


@max4(before=_at_start(x={"silent": True}, y={"silent": True}))
def bus_both_silent_from_the_start(run):
    run.wait(3.)
    run.status(*STATUSES)
    run.step("G28 X Y")


@max4
def bus_cut_while_moving(run):
    """The drivers' bus goes dead in a print. Their motors keep following the steps."""
    run.step("G28 X Y")
    for driver in run.board.drivers.values():
        driver.silent = True
    for place in (100, 300, 100, 300):
        run.step(f"G1 X{place} Y{place - 20} F6000\nM400")
    run.wait(50.)
    run.status(*STATUSES)
    run.step("G28 X Y")
    for driver in run.board.drivers.values():
        driver.silent = False
    run.step("G28 X Y")


def _fault(run, axis, code):
    """What a driver that trips says of itself from then on."""
    usual = run.board.answer
    addr = run.board.drivers[axis].addr
    run.board.answer = lambda request, reply: (
        frame(addr, 0x37, code) if request[1:3] == bytes((addr, 0x37)) else usual(request, reply))


for _code in range(2, 10):
    def _idle_fault(run, code=_code):
        run.step("G28 X Y")
        _fault(run, "x", code)
        run.step("G1 X200 Y200 F6000\nM400")
        run.wait(12.)
        run.step("G28 X Y")
    on("max4", f"bus_fault_{_code}")(_idle_fault)


@max4
def bus_fault_in_a_touch(run):
    """Y's driver trips as X homes, which takes both motors. The model's toolhead goes on, as if Y's motor still turned."""
    run.on_command("endstop_home", lambda: run.board.drivers["y"].trip(6), delay=.5)
    run.step("G28 X")
    run.wait(12.)
    run.step("G28 Y")


@max4
def bus_silent_in_a_touch(run):
    """The bus goes dead as X homes, and its driver never says it met the end."""
    def cut():
        for driver in run.board.drivers.values():
            driver.silent = True
    run.on_command("endstop_home", cut, delay=.5)
    run.step("G28 X")
    run.step("G28 Y")


@max4
def bus_a_touch_that_never_ends(run):
    """X's driver doesn't notice the end of the axis."""
    run.board.drivers["x"].blind = True
    run.step("G28 X")


@max4
def bus_short_answer_in_a_touch(run):
    """One byte arrives as X homes."""
    run.on_command("endstop_home", lambda: run.board.say(b"\xfb"), delay=.5)
    run.step("G28 X")
    run.step("G28 Y")


@max4
def bus_emergency_stop_in_a_touch(run):
    run.on_command("endstop_home", run.emergency_stop, delay=.5)
    run.step("G28 X")
    run.wait(3.)


@max4(then=lambda run: (run.wait(6.), run.status(*STATUSES), run.step("G28 X Y")))
def bus_restart_in_a_touch(run):
    """RESTART as X homes, and a home after it."""
    run.on_command("endstop_home", run.restart, delay=.5)
    run.step("G28 X")
    run.wait(3.)


@max4(then=lambda run: (run.wait(6.), run.status(*STATUSES), run.step("G28 X Y")))
def bus_firmware_restart(run):
    run.step("G28 X Y")
    run.restart("firmware_restart")
    run.wait(3.)


@max4(then=lambda run: (run.wait(6.), run.status(*STATUSES), run.step("G28 X Y")))
def bus_restart_between_a_request_and_its_answer(run):
    run.wait(3.)
    run.on_command("cl_send", run.restart, delay=.002)
    run.wait(20.)


@max4
def bus_listener_that_fails(run):
    """Another module's handler for a driver's reply raises."""
    def fail(data):
        raise ValueError("a listener's own error")
    run.printer.klippy.register_event_handler("cl:x", fail)
    run.wait(8.)
    run.step("G28 X Y")


@max4
def bus_a_long_queue(run):
    """Twenty requests at once, which a driver answers one by one."""
    run.wait(2.)
    run.step("\n".join(["READ_CODER_ERROR STEPPER=x"] * 20))
    run.wait(6.)
    run.step("G28 X Y")


for _name, _changes in {
    "no_addr": [("cl_interface", "addr", None)], "no_mcu": [("cl_interface", "mcu", None)],
    "another_addr": [("cl_interface", "addr", "7")], "an_unknown_option": [("cl_interface", "bogus", "1")],
    "no_section": [("cl_interface", None, None)], "two_drivers_at_one_address": [("closed_loop y", "addr", "1")],
    "an_address_of_0": [("closed_loop x", "addr", "0")], "an_address_of_300": [("closed_loop x", "addr", "300")],
}.items():
    on("max4", "bus_config_" + _name, changes=_changes)(rest)


@max4
def bus_upgrade_commands(run):
    """UPGRADE_MOTOR on a computer without QIDI's driver images. No test has an image."""
    for command in ("UPGRADE_MOTOR STEPPER=x", "UPGRADE_MOTOR STEPPER=y", "UPGRADE_MOTOR", "UPGRADE_MOTOR_V13 STEPPER=x"):
        run.step(command)
        run.wait(2.)
    run.status(*STATUSES)


# The firmware of the Max 4's motor drivers

def driver_image():
    """A file of an image's size. What is in it is the driver's own business. run_all makes it before the printer's
    process starts, since making it there moves when Klipper frees objects, and the commands around that by 0.1 ms."""
    path = Path(tempfile.gettempdir()) / "vo_motor_driver.bin"
    if not path.exists():
        part = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}")
        part.write_bytes(bytes(at * 7 + at // 1024 & 255 for at in range(116736)))
        part.replace(path)
    return path


def _update(run, axis="x", seconds=75., **loader):
    for name, value in loader.items():
        setattr(run.board.loader, name, value)
    run.wait(6.)
    run.step("G28 X Y")
    run.step(f"UPGRADE_MOTOR STEPPER={axis} FILE={driver_image()}")
    run.status(*STATUSES)
    run.wait(20.)
    run.status(*STATUSES)
    run.wait(seconds)
    _updated(run)


def _updated(run):
    loader = run.board.loader
    run.note(packets=loader.packets, damaged=loader.damaged, whole=bytes(loader.image) == driver_image().read_bytes(),
             baud=run.board.baud, passing=run.board.upgrade_mode,
             silenced=[driver.silenced for driver in run.board.drivers.values()])
    run.status(*STATUSES)


def _some_lost(packet, tries):
    return None if packet % 40 == 3 and tries < 4 else 6


for _name, _setup in {
    "x": {}, "y": {"axis": "y"}, "loader_that_doesnt_ask": {"asks": False},
    "silent_loader": {"asks": False, "answers": lambda packet, tries: None},
    "loader_that_stops": {"answers": lambda packet, tries: 6 if packet < 50 else None},
    "lost_answers": {"answers": _some_lost, "seconds": 120.},
    "refused_packets": {"answers": lambda packet, tries: 0x15 if packet == 60 and tries < 3 else 6, "seconds": 90.},
    "driver_that_stays_away": {"comes_back": False, "seconds": 110.},
}.items():
    on("max4", "update_" + _name)(lambda run, setup=_setup: _update(run, **setup))


@max4
def update_refused(run):
    """What can't be a driver's image."""
    small = driver_image().with_name("vo_motor_driver_small.bin")
    small.write_bytes(bytes(1500))
    for path in ("/nothing/here.bin", small):
        run.step(f"UPGRADE_MOTOR STEPPER=x FILE={path}")
        run.wait(1.)
    run.wait(40.)
    _updated(run)


@max4
def update_interrupted(run):
    """Commands, a home and another update while one runs."""
    run.wait(6.)
    path = driver_image()
    run.step(f"UPGRADE_MOTOR STEPPER=x FILE={path}")
    for command in (f"UPGRADE_MOTOR STEPPER=y FILE={path}", "G28 X", "SET_HOMING_STATE STEPPER=y VALUE=1",
                    "READ_MOTOR_STATUS STEPPER=x"):
        run.step(command)
        run.wait(1.)
    run.wait(70.)
    _updated(run)
    run.step("G28 X Y")


# The Smart 5's motors

CUCS = "cuc x", "cuc y", "cuc z"


@smart5
def stall_start(run):
    """Klipper starts."""
    run.wait(5.)
    for name in CUCS:
        thing = run.lookup(name)
        if hasattr(thing, "get_status"):
            run.status(name)
    run.note(currents=run.board.currents, thresholds=run.board.thresholds)
    run.step("QUERY_ENDSTOPS")
    run.step("M119")


@smart5
def stall_home(run):
    run.step("G28 X")
    run.step("G28 Y")
    for _ in range(4):
        run.step("G1 X100 Y100 F12000\nM400")
        run.step("G28 X Y")
    run.note(currents=run.board.currents, highest=run.board.highest)


@smart5(changes=[("stepper_z", "endstop_pin", "cuc_z:virtual_endstop"), ("stepper_z", "position_min", "-5")])
def stall_home_z(run):
    """Z homed by its stall, which no stock config does."""
    run.step("G28 X Y")
    run.step("G28 Z")


SMART5_COMMANDS = (
    "SET_CUC_CURRENT STEPPER=x CURRENT=0.5", "SET_CUC_CURRENT STEPPER=y CURRENT=1.6", "SET_CUC_CURRENT STEPPER=z CURRENT=0.8",
    "SET_CUC_CURRENT STEPPER=x", "SET_CUC_CURRENT CURRENT=1", "SET_CUC_CURRENT STEPPER=q CURRENT=1",
    "SET_CUC_CURRENT STEPPER=x CURRENT=two", "CUC_READ STEPPER=x", "CUC_READ STEPPER=y", "CUC_READ STEPPER=z", "CUC_READ",
    "CUC_SET_THRESH STEPPER=x", "CUC_SET_THRESH STEPPER=x TH=40",
    "CUC_SET_THRESH STEPPER=x MT=1 TH=40", "CUC_SET_THRESH STEPPER=x MT=0 TH=40",
    "CUC_SET_THRESH STEPPER=y MT=0 TH=41.7", "CUC_SET_THRESH STEPPER=x MT=9 TH=40", "CUC_SET_THRESH MT=1 TH=40",
    "CUC_TEST_EN STEPPER=x", "CUC_TEST_CLOSE STEPPER=x", "CUC_TEST_EN", "CUC_TEST_CLOSE", "CUC_TEST_ON STEPPER=x",
    "CUC_TEST_OFF STEPPER=x", "CUC_SET_HOME_STATE STEPPER=x", "CUC_SET_HOME STEPPER=x")


@smart5
def stall_commands(run):
    run.note(commands=sorted(name for name in run.printer.gcode.ready_gcode_handlers if "CUC" in name),
             help={name: text for name, text in run.printer.gcode.gcode_help.items() if "CUC" in name})
    for command in SMART5_COMMANDS:
        run.step(command)
        run.wait(.5)
        run.note(currents=run.board.currents, thresholds=run.board.thresholds)
    run.step("G28 X Y")


for _name, _value in {"0": "0", "under_0": "-0.5", "0.05": "0.05", "2": "2", "2.0625": "2.0625", "2.1": "2.1", "3": "3",
                      "20": "20", "1000": "1000", "not_a_number": "nan", "without_end": "inf"}.items():
    def _current(run, value=_value):
        run.step(f"SET_CUC_CURRENT STEPPER=x CURRENT={value}")
        run.wait(.5)
        run.note(currents=run.board.currents, highest=run.board.highest)
    on("smart5", "stall_current_of_" + _name)(_current)

for _name, _value in {"0": "0", "under_0": "-5", "70": "70", "1000000": "1000000"}.items():
    def _threshold(run, value=_value):
        run.step(f"CUC_SET_THRESH STEPPER=x MT=1 TH={value}")
        run.wait(.5)
        run.note(thresholds=run.board.thresholds)
        run.step("G28 X")
    on("smart5", "stall_threshold_of_" + _name)(_threshold)


@smart5
def stall_never_comes(run):
    """The motor never looks stalled. X is pushed along the whole of its homing move."""
    run.board.stalled = lambda axis, when: False
    run.step("G28 X")
    run.wait(.1)
    run.note(currents=run.board.currents)
    run.step("G28 Y")


@smart5
def stall_comes_at_once(run):
    """The motor looks stalled from the first look on, in the middle of the bed."""
    run.board.stalled = lambda axis, when: True
    run.step("G28 X")
    run.wait(.1)
    run.note(currents=run.board.currents)


@smart5
def stall_comes_soon(run):
    """The motor looks stalled a tenth of a second into every touch, as QIDI's detector does when X and Y home faster."""
    run.board.stalled = lambda axis, when: any(
        home.axis == axis and when > home.begin + .1 for home in run.board.homes.values() if home.armed_at is not None)
    run.step("G28 X")
    run.wait(.1)
    run.note(currents=run.board.currents)


@smart5
def stall_already_at_the_end(run):
    """X homes from its end, where it homed just now."""
    run.step("G28 X")
    run.step("SET_STEPPER_ENABLE STEPPER=stepper_x ENABLE=0")
    run.step("G28 X")


@smart5
def stall_at_once_around_a_failed_home(run):
    """X's touch starts at its end, Y's home fails, and X's next touch starts at its end again. The motors were off in
    between, so the two say nothing of X's cable."""
    usual = run.board.stalled
    run.step("SET_SECOND_HOMING ENABLE=0")
    for stalled, script in ((lambda axis, when: True, "G28 X"), (lambda axis, when: False, "G28 Y"),
                            (lambda axis, when: True, "G28 X")):
        run.board.stalled = stalled
        run.step(script)
    run.board.stalled = usual
    run.step("SET_SECOND_HOMING ENABLE=1")


@smart5
def stall_early_once(run):
    """One false stall halfway in the first touch."""
    usual, seen = run.board.stalled, []

    def stalled(axis, when):
        if axis == "x" and not seen and run.board.toolhead(when)[0] < 75.:
            seen.append(when)
        return bool(seen) and when < seen[0] + .01 or usual(axis, when)
    run.board.stalled = stalled
    run.step("G28 X")


def _home_state(name, change):
    def scenario(run):
        run.board.home_state = change
        run.step("G28 X")
        run.note(currents=run.board.currents)
        run.board.home_state = lambda state: state
        run.step("G28 X")
    on("smart5", "stall_home_state_" + name)(scenario)


_home_state("lost", lambda state: None)
_home_state("still_homing", lambda state: {**state, "homing": 1})
_home_state("with_no_trigger_clock", lambda state: {**state, "trigger_clock": 0})
_home_state("with_a_trigger_clock_in_the_future",
            lambda state: {**state, "trigger_clock": (state["trigger_clock"] + 600_000_000) & 0xFFFFFFFF})


@smart5
def stall_home_state_lost_once(run):
    lost = []

    def once(state):
        if lost:
            return state
        lost.append(state)
        return None
    run.board.home_state = once
    run.step("G28 X")


@smart5
def stall_emergency_stop_in_a_touch(run):
    run.on_command("cuc_setup_home", run.emergency_stop, delay=.8)
    run.step("G28 X")
    run.wait(1.)


@smart5(then=lambda run: (run.note(currents=run.board.currents, thresholds=run.board.thresholds), run.step("G28 X Y")))
def stall_restart_in_a_touch(run):
    """RESTART as X homes. The mainboard isn't reset by it, so it keeps what the home set."""
    run.on_command("cuc_setup_home", run.restart, delay=.8)
    run.step("G28 X")
    run.wait(1.)


@smart5(then=lambda run: (run.note(currents=run.board.currents, thresholds=run.board.thresholds), run.step("G28 X Y")))
def stall_firmware_restart(run):
    run.step("G28 X Y")
    run.restart("firmware_restart")
    run.wait(1.)


@smart5
def stall_cable_out_in_a_touch(run):
    """The mainboard's cable comes out as X homes."""
    run.on_command("cuc_setup_home", lambda: setattr(run.printer.link, "cut", True), delay=.8)
    run.step("G28 X")
    run.wait(1.)


@smart5
def stall_commands_in_a_touch(run):
    """The module's commands run while X homes, as a macro from another client would."""
    def send(command):
        run.printer.klippy.get_reactor().register_async_callback(lambda when: run.step(command))
    run.on_command("cuc_setup_home", lambda: send("CUC_READ STEPPER=x"), delay=.5)
    run.on_command("cuc_setup_home", lambda: send("SET_CUC_CURRENT STEPPER=x CURRENT=1.6"), delay=.6)
    run.step("G28 X")
    run.wait(.5)


@smart5
def stall_read_without_an_answer(run):
    run.board.drop = lambda name, params: name == "config_cuc_read_back"
    run.step("CUC_READ STEPPER=x")
    run.step("G28 X")


@smart5
def stall_log(run):
    """CUC_LOG on a printer with a probe, as every one has"""
    run.printer.klippy.lookup_object("pins").register_chip("probe", run.board)
    for command in ("CUC_LOG STEPPER=x", "CUC_LOG"):
        run.step(command)


@smart5
def stall_log_without_a_probe(run):
    run.step("CUC_LOG STEPPER=x")


_OPTIONS = {"mcu": (None,), "theshold": (None, "0", "-1", "70", "10000", "x"), "mt": (None, "0", "3", "4", "-1", "1.5", "x"),
            "ec": (None, "0", "-1", "500", "5000000"), "homing_delay_us": (None, "0", "-1", "5000000", "1.5"),
            "current": (None, "0", "-1", "0.05", "2.0625", "2.1", "3", "20", "1000"),
            "microestep": (None, "0", "8", "16", "64", "256", "x"),
            **{gain: ("0", "7", "-1", "2.5", "x") for gain in ("m_kp", "m_ki", "m_kd", "s_kp", "s_ki", "s_kd")}}


def _stall_config(run):
    """What the option did to the mainboard, and a home with it."""
    run.note(currents=run.board.currents, thresholds=run.board.thresholds)
    run.step("G28 X")


for _option, _values in _OPTIONS.items():
    for _value in _values:
        on("smart5", f"stall_config_{_option}_{'missing' if _value is None else _value}",
           changes=[("cuc x", _option, _value)])(_stall_config)
for _name, _changes in {
    "an_unknown_option": [("cuc x", "bogus", "1")], "another_name": [("cuc q", "mt", "3"), ("cuc q", "mcu", "mcu"),
                                                                    ("cuc q", "current", "1")],
    "the_same_motor_twice": [("cuc y", "mt", "1")], "no_z": [("cuc z", None, None)],
}.items():
    on("smart5", "stall_config_" + _name, changes=_changes)(_stall_config)
for _name, _pin in {"inverted": "!cuc_x:virtual_endstop", "pulled_up": "^cuc_x:virtual_endstop", "another": "cuc_x:endstop"}.items():
    on("smart5", "stall_pin_" + _name, changes=[("stepper_x", "endstop_pin", _pin)])(rest)


# The stall detector of Valve Oil's mainboard firmware (firmware/smart5-mcu/stall.c)

def _flashed(build, **changes):
    """With that build of Valve Oil's firmware, and attributes of the board changed."""
    def before(run):
        run.board.flash(build)
        for name, value in changes.items():
            setattr(run.board, name, value)
    return before


def _mute(run):
    """The mainboard answers nothing about itself, and has a limit from before Klipper restarted."""
    _flashed(3, drop=lambda name, params: name == "debug_result")(run)
    for axis in "xy":
        run.board.set_limit(axis, 22)


def _homes(run):
    run.note(limits=run.board.limits())
    run.step("G28 X Y")
    run.step("G28 X Y")


def _homes_and_limits(run):
    _homes(run)
    run.note(limits=run.board.limits())


for _name, _before in {
    "qidis_firmware": lambda run: None, "the_build_before": _flashed(2), "this_build": _flashed(3),
    "a_write_that_fails": _flashed(3, writes=lambda addr, value: 0),
    "no_answer": _mute,
}.items():
    on("smart5", "detector_with_" + _name, OWN, before=_before)(_homes_and_limits)


@on("smart5", scenarios=OWN, before=_flashed(3))
def detector_that_goes_quiet(run):
    """The mainboard answers as Klipper starts, and not about its touches."""
    run.board.drop = lambda name, params: name == "debug_result"
    _homes(run)
    run.note(currents=run.board.currents)


@on("smart5", scenarios=OWN, before=_flashed(3))
def detector_without_macros(run):
    """A single touch, which sets no current before or after."""
    run.step("SET_SECOND_HOMING ENABLE=0")
    run.step("G28 X Y")
    run.note(currents=run.board.currents)


for _reason in ("restart", "firmware_restart"):
    def _restarts(run, reason=_reason):
        _homes(run)
        run.restart(reason)
        run.wait(1.)
    on("smart5", "detector_after_" + _reason, OWN, before=_flashed(3), then=_homes)(_restarts)
