"""What the load cell tests do to a printer. Each scenario runs the same on QIDI's modules and Valve Oil's.

A scenario is a function of a printer.Printer inside a running Klippy, and `@scenario` says how that printer is set up
and which printers run it. It says what it did with `run.step`, which records the outcome of each command: its error,
how long it took, where the nozzle ended up, and what the console said.
"""
from __future__ import annotations

SCENARIOS = {}
EVERY = ("max4", "plus5", "smart5", "q2", "q2c")
# The Smart 5 has its own mcu.py and homing.py, half the threshold, and one Z motor. The Max 4 stands for the rest.
BOTH_KINDS = ("max4", "smart5")
TILTING = ("max4", "plus5", "q2", "q2c")
SCREWS = ("max4", "plus5", "q2")
FAILING = "shutdown", "error"


def scenario(printers=("max4",), **setup):
    def register(function):
        SCENARIOS[function.__name__] = {"run": function, "printers": printers, **setup}
        return function
    return register


def homed(run):
    """X and Y homed at the middle of the bed, which these tests take as done, and Z homed and lifted."""
    ready(run)
    run.step("G28 Z")
    run.step("G1 Z5 F600\nM400")


def ready(run):
    run.settle()
    run.step("SET_KINEMATIC_POSITION X=100 Y=100 Z=0")


# What works


@scenario(EVERY)
def start(run):
    """Klipper starts, and the module sets the load cell up."""
    run.settle()
    run.note(status=run.probe.get_status(run.printer.world.now), offsets=run.probe.get_offsets(),
             parameters=run.probe.get_probe_params(), position_endstop=run.probe.mcu_probe.get_position_endstop(),
             settings=run.lookup("configfile").get_status(0)["settings"]["probe_air"],
             steppers=[stepper.get_name() for stepper in run.probe.mcu_probe.get_steppers()],
             commands=sorted(name for name in run.printer.gcode.ready_gcode_handlers if "WEI" in name))


@scenario(EVERY)
def home_and_probe(run):
    """A cold home, a probe, and the probe's accuracy. The home's last touch is Z 0."""
    homed(run)
    run.step("PROBE")
    run.step("PROBE_ACCURACY SAMPLES=4")


@scenario()
def probe_with_a_lift_still_queued(run):
    """The zero is taken when the command runs, before the moves queued ahead of it are done."""
    ready(run)
    run.step("G28 Z")
    run.step("G1 Z5 F600")
    run.step("PROBE")
    run.step("G1 Z5 F600")
    run.step("PROBE SAMPLES=1")


@scenario(BOTH_KINDS, noise=2_000)
def home_with_noise(run):
    homed(run)
    run.step("PROBE_ACCURACY SAMPLES=4")


def _home_while_the_rest_drifts(run, counts_a_second):
    """A home with the load cell's rest drifting from its start, and whether Klipper takes Z for homed after it."""
    ready(run)
    began = run.printer.world.now
    run.bed.drift = lambda when: int(counts_a_second * (when - began))
    run.step("G28 Z")
    run.note(homed=run.lookup("toolhead").get_status(run.printer.world.now)["homed_axes"])


@scenario(BOTH_KINDS)
def home_while_the_nozzle_heats(run):
    """The load cell's rest drifts as the hotend warms, as on a Smart 5 that had just reached 140 C. It passes the
    threshold before the touch that sets Z 0."""
    _home_while_the_rest_drifts(run, 4_000)


@scenario(BOTH_KINDS)
def home_while_the_nozzle_cools(run):
    """The same the other way, which a touch has to press harder against."""
    _home_while_the_rest_drifts(run, -4_000)


@scenario(BOTH_KINDS)
def home_while_the_nozzle_heats_slowly(run):
    _home_while_the_rest_drifts(run, 1_000)


@scenario(BOTH_KINDS)
def home_while_the_rest_never_settles(run):
    """The rest passes the threshold within every touch, whatever it was zeroed at."""
    _home_while_the_rest_drifts(run, 100_000)


def _home_with_one_bad_touch(run, number):
    ready(run)
    for _ in range(number - 1):
        run.at_touch(0, lambda now: None)
    # Long enough for a reading to fall into, whenever the board takes them
    run.at_touch(.1, lambda now: setattr(
        run.bed, "reading", lambda when, counts: 5_000 if now <= when < now + .001 else counts))
    run.step("G28 Z")


@scenario(BOTH_KINDS)
def home_with_one_bad_last_touch(run):
    """One reading far off, a millimetre above the bed, ends the touch that sets Z 0."""
    _home_with_one_bad_touch(run, 4)


@scenario(BOTH_KINDS)
def home_with_one_bad_checking_touch(run):
    _home_with_one_bad_touch(run, 3)


@scenario(BOTH_KINDS)
def home_with_false_contacts(run):
    """The rest jumps once the home has zeroed the load cell, so every touch ends as it starts until homing.py zeroes
    it again."""
    ready(run)
    run.after_zero(1, lambda now: setattr(run.bed, "drift", lambda when: 60_000 * (when >= now)))
    run.step("G28 Z")


@scenario(BOTH_KINDS)
def home_that_never_agrees(run):
    """Each touch is 0.05 mm from the one before until homing.py gives up."""
    ready(run)
    state = {"touches": 0}

    def touched(now, reason):
        state["touches"] += 1
        up = .05 * (state["touches"] % 2)
        run.bed.height = lambda x, y: up
    run.on_stop(touched)
    run.step("G28 Z")


@scenario(EVERY)
def bed_mesh(run):
    run.bed.height = lambda x, y: .1 * ((x - 100) / 100) ** 2 - .05 * (y / 100)
    homed(run)
    run.step("BED_MESH_CALIBRATE PROBE_COUNT=3,3 ALGORITHM=lagrange")
    run.note(mesh=run.lookup("bed_mesh").get_status(0)["probed_matrix"])


@scenario(("max4",))
def bed_mesh_with_a_retry(run):
    """A point whose first two samples disagree is lifted, zeroed, and probed again."""
    homed(run)
    state = {"touches": 0}

    def touched(now, reason):
        state["touches"] += 1
        up = .04 if state["touches"] in (3, 4) else 0.
        run.bed.height = lambda x, y: up
    run.on_stop(touched)
    run.step("BED_MESH_CALIBRATE PROBE_COUNT=3,3 ALGORITHM=lagrange")


@scenario(TILTING)
def z_tilt(run):
    homed(run)
    run.bed.height = lambda x, y: .0008 * x
    run.step("Z_TILT_ADJUST")


@scenario(SCREWS)
def screws(run):
    run.bed.height = lambda x, y: .0008 * x - .0004 * y
    homed(run)
    run.step("SCREWS_TILT_CALCULATE")


@scenario()
def long_first_touch(run):
    """The first touch from a bed far down moves for longer than the boards' clocks compare right for."""
    ready(run)
    run.step("G28 Z")


SCENARIOS["long_first_touch"]["start_height"] = 260.


# The diagnostic commands


@scenario(BOTH_KINDS)
def diagnostics(run):
    run.settle()
    for load in (0, 1_500_000, -200_000):
        run.bed.drift = lambda when, load=load: load
        run.printer.wait(.01)
        for command in run.DIAGNOSTICS:
            run.step(command)
    run.step("QUERY_PROBE")
    run.step("WEIGHTING_DEBUG_QUERY REG=3 LEN=4")


@scenario()
def diagnostics_at_the_limit(run):
    run.settle()
    run.bed.reading = lambda when, counts: 0x7FFFFF
    run.printer.wait(.01)
    run.step("WEIGHTING_DEBUG_QUERY")
    run.bed.reading = lambda when, counts: -0x800000
    run.printer.wait(.01)
    run.step("WEIGHTING_DEBUG_QUERY")
    run.step("WEIGHTING_DEBUG_ZERO_DATA")


@scenario(EVERY)
def thresholds(run):
    """What each touch asks the board for, and what a direct call returns."""
    homed(run)
    probe = run.probe.mcu_probe
    run.call("home_zero", probe.home_zero)
    run.call("query_endstop", probe.query_endstop, run.printer.world.now)
    run.call("probing_move", probe.probing_move, [100., 100., -2., 0.], 2.5)
    run.call("probe_prepare", probe.probe_prepare, None)
    run.call("probe_finish", probe.probe_finish, None)


def _delta(value):
    def run_with(run):
        homed(run)
    run_with.__name__ = f"delta_v_{value}"
    scenario(changes=(("probe_air", "delta_v", value),))(run_with)


for _value in ("0.04", "0.0799", "0.1", "1", "0.0004", "25"):
    _delta(_value)


def _refused(name, *changes):
    def run_with(run):
        homed(run)
    run_with.__name__ = name
    scenario(changes=changes)(run_with)


_refused("config_without_delta_v", ("probe_air", "delta_v", None))
_refused("config_with_no_delta_v", ("probe_air", "delta_v", "0"))
_refused("config_with_negative_delta_v", ("probe_air", "delta_v", "-0.1"))
_refused("config_without_voltage", ("probe_air", "voltage", None))
_refused("config_with_another_voltage", ("probe_air", "voltage", "3.3"))
_refused("config_with_no_voltage", ("probe_air", "voltage", "0"))
_refused("config_without_sensor_type", ("probe_air", "sensor_type", None))
_refused("config_with_another_sensor", ("probe_air", "sensor_type", "hx711"))
_refused("config_without_a_data_pin", ("probe_air", "dout_pin", None))
_refused("config_with_the_pins_on_two_boards", ("probe_air", "dout_pin", "PLAIN_X"))
_refused("config_with_an_inverted_pin", ("probe_air", "dout_pin", "!THR:PB4"))
_refused("config_without_z_offset", ("probe_air", "z_offset", None))
_refused("config_with_an_unknown_option", ("probe_air", "sesnor", "1"))
_refused("config_with_offsets", ("probe_air", "x_offset", "2"), ("probe_air", "y_offset", "-3"),
         ("probe_air", "speed", "4"), ("probe_air", "samples", "3"))


@scenario(changes=(("probe_air", "probe_accel", "100"),))
def its_own_acceleration(run):
    homed(run)
    run.step("PROBE")
    run.note(acceleration=run.lookup("toolhead").get_max_velocity()[1])


# What goes wrong


@scenario(BOTH_KINDS)
def pressed_before_the_move(run):
    """The nozzle is pushed after the zero, so the load cell is over its threshold before the touch starts."""
    homed(run)
    run.after_zero(1, lambda now: setattr(run.bed, "drift", lambda when: -60_000 * (when >= now)))
    run.step("PROBE SAMPLES=1")


@scenario(BOTH_KINDS)
def nothing_under_the_nozzle(run):
    """The touch reaches its travel limit."""
    homed(run)
    run.bed.height = lambda x, y: -50.
    run.step("PROBE")
    run.step("PROBE SAMPLES=1")


@scenario()
def nothing_under_the_nozzle_at_home(run):
    ready(run)
    run.bed.height = lambda x, y: -900.
    run.step("G28 Z")


SCENARIOS["nothing_under_the_nozzle_at_home"]["changes"] = (("stepper_z", "position_max", "40"),)


@scenario(BOTH_KINDS)
def one_wild_reading(run):
    """One reading far off, well above the bed. The board has no way to tell it from contact."""
    homed(run)
    run.at_touch(.35, lambda now: setattr(
        run.bed, "reading", lambda when, counts: 0 + 5_000 if now <= when < now + .0007 else counts))
    run.step("PROBE")


@scenario(BOTH_KINDS)
def load_cell_dies_during_a_touch(run):
    homed(run)
    run.at_touch(.3, lambda now: run.kill_load_cell())
    run.step("PROBE")
    run.settle()
    run.step("PROBE")


@scenario(BOTH_KINDS)
def load_cell_dies_during_a_home(run):
    ready(run)
    run.at_touch(.3, lambda now: run.kill_load_cell())
    run.step("G28 Z")


@scenario()
def load_cell_at_its_limit_during_a_touch(run):
    homed(run)
    run.at_touch(.3, lambda now: setattr(run.bed, "reading", lambda when, counts: 0x7FFFFF))
    run.step("PROBE")


@scenario()
def load_cell_dead_before_a_probe(run):
    """The zero can't be taken."""
    homed(run)
    run.kill_load_cell()
    run.step("PROBE")


@scenario()
def load_cell_dead_at_start(run):
    run.settle()
    run.step("SET_KINEMATIC_POSITION X=100 Y=100 Z=0")
    run.step("G28 Z")


SCENARIOS["load_cell_dead_at_start"]["dead"] = True


@scenario()
def load_cell_loses_its_configuration(run):
    """The chip answers but keeps its power-on configuration."""
    ready(run)
    run.step("CS_WEIGHT_READ_CONFIG")
    run.step("CS_WEIGHT_BEGIN")
    run.step("G28 Z")


SCENARIOS["load_cell_loses_its_configuration"]["keeps_config"] = False


@scenario(BOTH_KINDS)
def toolhead_cable_out_during_a_touch(run):
    homed(run)
    run.at_touch(.3, lambda now: setattr(run.printer.thr, "cut", True))
    run.step("PROBE")
    run.until_down()


@scenario(BOTH_KINDS)
def mainboard_cable_out_during_a_touch(run):
    homed(run)
    run.at_touch(.3, lambda now: setattr(run.printer.main, "cut", True))
    run.step("PROBE")
    run.until_down()


@scenario()
def toolhead_cable_out_between_probes(run):
    homed(run)
    run.printer.thr.cut = True
    run.step("PROBE")
    run.until_down()


def _lost(name, reply, script, printers=("max4",)):
    def run_with(run):
        homed(run)
        run.printer.thr.drop = lambda said: said == reply
        for command in script:
            run.step(command)
    run_with.__name__ = name
    scenario(printers)(run_with)


_lost("zero_reply_lost", "query_cs1237_zero_read", ("PROBE", "WEIGHTING_DEBUG_ZERO_DATA", "WEIGHTING_TEST"), BOTH_KINDS)
_lost("home_state_reply_lost", "cs1237_home_state", ("PROBE",), BOTH_KINDS)
_lost("reading_reply_lost", "query_cs1237_data", ("WEIGHTING_DEBUG_QUERY",))
_lost("configuration_reply_lost", "query_cs1237_begin_read", ("CS_WEIGHT_BEGIN",))
_lost("configuration_read_reply_lost", "query_cs1237_zero_config_read", ("CS_WEIGHT_READ_CONFIG",))


def _wrong(name, reply, change, script=("PROBE", "PROBE"), printers=("max4",)):
    def run_with(run):
        homed(run)
        run.printer.thr.rewrite = {reply: change}
        run.step(script[0])
        run.printer.thr.rewrite = {}
        for command in script[1:]:
            run.step(command)
    run_with.__name__ = name
    scenario(printers)(run_with)


_wrong("zero_reply_empty", "query_cs1237_zero_read", lambda params: {"data": b""})
_wrong("zero_reply_short", "query_cs1237_zero_read", lambda params: {"data": b"\x01\x02"})
_wrong("zero_reply_at_the_limit", "query_cs1237_zero_read", lambda params: {"data": b"\xff\xff\x7f\x00"})
_wrong("home_state_still_armed", "cs1237_home_state", lambda params: {"homing": 1}, printers=BOTH_KINDS)
_wrong("home_state_without_a_clock", "cs1237_home_state", lambda params: {"trigger_clock": 0}, printers=BOTH_KINDS)
_wrong("home_state_from_before_the_touch", "cs1237_home_state",
       lambda params: {"trigger_clock": (params["trigger_clock"] - 3 * 72_000_000) & 0xFFFFFFFF})
_wrong("home_state_from_the_future", "cs1237_home_state",
       lambda params: {"trigger_clock": (params["trigger_clock"] + 72_000_000) & 0xFFFFFFFF})
_wrong("reading_reply_empty", "query_cs1237_data", lambda params: {"data": b""},
       ("WEIGHTING_DEBUG_QUERY", "WEIGHTING_DEBUG_QUERY"))
_wrong("configuration_reply_wrong", "query_cs1237_begin_read", lambda params: {"config": 0x0C},
       ("CS_WEIGHT_BEGIN", "PROBE"))
_wrong("configuration_read_wrong", "query_cs1237_zero_config_read", lambda params: {"config": 0x0C},
       ("CS_WEIGHT_READ_CONFIG",))


@scenario()
def probe_after_a_lost_home_state(run):
    homed(run)
    run.printer.thr.drop = lambda said: said == "cs1237_home_state"
    run.step("PROBE")
    run.printer.thr.drop = lambda said: False
    run.step("G1 Z5 F600\nM400")
    run.step("PROBE")


@scenario()
def two_readings_at_once(run):
    """Two callers ask for a reading while the other still waits, as two of QIDI's Box checks did."""
    run.settle()
    answers = []

    def ask(eventtime):
        try:
            answers.append(["reading", len(run.reading() or b"")])
        except Exception as error:
            answers.append([type(error).__name__, str(error)])
    completions = [run.printer.reactor.register_callback(ask) for _ in range(2)]
    for completion in completions:
        completion.wait()
    run.note(answers=answers)


@scenario()
def configuration_wrong_at_start(run):
    """The board says the chip has kept another configuration, so its readings mean nothing."""
    homed(run)


SCENARIOS["configuration_wrong_at_start"]["rewrite"] = {
    "query_cs1237_begin_read": lambda params: {"config": 0x0C}}


@scenario()
def configuration_reply_lost_at_start(run):
    run.settle()
    run.step("SET_KINEMATIC_POSITION X=100 Y=100 Z=0")
    run.step("G28 Z")


SCENARIOS["configuration_reply_lost_at_start"]["drop"] = "query_cs1237_begin_read"


@scenario(BOTH_KINDS)
def emergency_stop_during_a_touch(run):
    homed(run)
    run.at_touch(.3, lambda now: run.emergency_stop())
    run.step("PROBE")


@scenario(BOTH_KINDS)
def firmware_restart_during_a_touch(run):
    """Klipper restarts while the nozzle goes down, and the next one homes."""
    homed(run)
    run.at_touch(.3, lambda now: run.restart("firmware_restart"))
    run.step("PROBE")


SCENARIOS["firmware_restart_during_a_touch"]["then"] = home_and_probe


@scenario()
def restart_between_probes(run):
    """A Klipper that finds the board configured goes on with it."""
    homed(run)
    run.step("PROBE")
    run.printer.wait(.05)
    run.restart("restart")


SCENARIOS["restart_between_probes"]["then"] = home_and_probe


@scenario()
def probe_without_homing(run):
    run.settle()
    run.step("PROBE")
    run.step("PROBE_ACCURACY")


@scenario()
def samples_that_never_agree(run):
    homed(run)
    state = {"touches": 0}

    def touched(now, reason):
        state["touches"] += 1
        up = .05 * (state["touches"] % 2)
        run.bed.height = lambda x, y: up
    run.on_stop(touched)
    run.step("PROBE SAMPLES_TOLERANCE_RETRIES=2")
    run.step("PROBE SAMPLES=1")
