"""vo_box_motion_feed, with Klipper's box_autofeed and vo_klippy.so: the Box's feed of the loaded slot on the Valve Oil
Box firmware (design D6): arming with QIDI's commands whenever a slot's filament is at the toolhead, relaying the buffer switch,
staying out of flows and Box moves, stopping on a move of the fed slot, a restart, and Klipper start, wrap detection,
and leaving out a Box on other firmware (D7)."""
from __future__ import annotations

import types
import unittest
from unittest import mock

from installer.tests.klipper_fakes import PrintStats, Reactor, load_extra, needs_library

FEED = load_extra("box_motion_feed")
AUTOFEED = FEED.box_autofeed
# Every Box slot motor: rotation_distance 13.6 at 3200 steps a turn.
STEP_DIST = 0.00425
VALVE_OIL = "02.03.01.21-valve-oil.5"
# How long the Box takes to put a stopped feed's step clock back, twice.
ABORT_TIME = .2


class Command:
    def __init__(self, log, mcu, name):
        self.log, self.mcu, self.name = log, mcu, name

    def send(self, data=(), minclock=0, reqclock=0):
        self.log.append((self.mcu, self.name, list(data)))


class BoxMcu:
    """A Box MCU, with the commands its firmware has, sending to LOG."""

    def __init__(self, printer, name, oid, version=VALVE_OIL, commands=None):
        self.printer, self.log, self.name, self.oid, self.version = printer, printer.log, name, oid, version
        self.commands = set(AUTOFEED.COMMANDS) if commands is None else commands
        self.responses, self.config = {}, []

    def get_printer(self):
        return self.printer

    def create_oid(self):
        return self.oid

    def register_config_callback(self, callback):
        callback()

    def add_config_cmd(self, cmd):
        self.config.append(cmd)

    def get_name(self):
        return self.name

    def get_status(self, eventtime=None):
        return {"mcu_version": self.version}

    def estimated_print_time(self, eventtime):
        return eventtime

    def try_lookup_command(self, msgformat):
        name = msgformat.split()[0]
        if not any(AUTOFEED.COMMANDS[key].split()[0] == name for key in self.commands):
            return None
        return Command(self.log, self.name, name)

    def register_response(self, callback, name, oid=None):
        self.responses[(name, oid)] = callback


class Stepper:
    def __init__(self, mcu, oid):
        self.mcu, self.oid = mcu, oid

    def get_name(self):
        return "slot%d" % (self.oid - 10,)

    def get_mcu(self):
        return self.mcu

    def get_oid(self):
        return self.oid

    def get_step_dist(self):
        return STEP_DIST


class Hardware:
    def __init__(self, slots):
        self.slots, self.handlers = slots, {}

    def on(self, sensor, handler):
        self.handlers[sensor] = handler

    def stepper(self, slot):
        return self.slots[slot].stepper

    def box_number(self, box):
        return box + 1


class Enable:
    """Klipper's tracking of a slot motor's enable pin, and when it was switched off."""

    def __init__(self):
        self.enabled, self.offs = False, []

    def is_motor_enabled(self):
        return self.enabled

    def motor_disable(self, print_time):
        self.enabled = False
        self.offs.append(print_time)


class Printer:
    """A printer with two USB Boxes of four slots each, Box 2 on FIRMWARE."""

    def __init__(self, firmware=VALVE_OIL, box2_commands=None, variables=None):
        self.reactor = Reactor()
        self.reactor.on_pause = lambda waketime: setattr(self.reactor, "now", max(self.reactor.now, waketime))
        self.log, self.handlers, self.events = [], {}, []
        self.mcus = [BoxMcu(self, "mcu_box1", 22), BoxMcu(self, "mcu_box2", 23, firmware, box2_commands)]
        slots = {slot: types.SimpleNamespace(stepper=Stepper(self.mcus[slot // 4], 10 + slot)) for slot in range(8)}
        self.autofeed = types.SimpleNamespace(
            polarity=0, devices={box: AUTOFEED.FeedDevice(mcu) for box, mcu in enumerate(self.mcus)})
        self.print_stats = PrintStats()
        self.scripts, self.raw = [], []
        self.inlet, self.tangled = {}, []
        self.variables = {"enable_box": 1, "last_load_slot": "slot1", **(variables or {})}
        self.geared, self.busy, self.shut_down = set(), False, False
        # The toolhead and hub sensors.
        self.toolhead = self.hub = True
        self.engine = types.SimpleNamespace(flow=None, toolhead_filament=lambda: self.toolhead,
                                            hub_filament=lambda: self.hub)
        self.objects = {
            "box_autofeed": self.autofeed, "print_stats": self.print_stats,
            "save_variables": types.SimpleNamespace(allVariables=self.variables),
            "vo_box_runout_continue": types.SimpleNamespace(inlet_filament=lambda slot: self.inlet.get(slot, True),
                                                            spool_tangled=self.tangled.append),
            "mcu": types.SimpleNamespace(estimated_print_time=lambda eventtime: eventtime),
            "extruder": types.SimpleNamespace(find_past_position=lambda print_time: 0.),
        }
        self.enables = {"slot%d" % slot: Enable() for slot in slots}
        self.objects["stepper_enable"] = types.SimpleNamespace(lookup_enable=self.enables.__getitem__)
        self.objects["vo_print_guard"] = types.SimpleNamespace(run_in_print=self.scripts.append)
        self.gcode = types.SimpleNamespace(respond_raw=self.raw.append, respond_info=lambda text: None,
                                           register_command=lambda name, handler, desc=None: None)
        self.hardware = Hardware(slots)
        self.owner = types.SimpleNamespace(
            printer=self, gcode=self.gcode, engine=self.engine,
            motion=types.SimpleNamespace(hardware=self.hardware, geared=lambda slot: slot in self.geared,
                                         queue=types.SimpleNamespace(busy=lambda: self.busy)),
            values=lambda slot: dict({"feed_speed": 26, "feed_accel": 40, "feed_length": 18}, **self.slot_values.get(slot, {})))
        self.slot_values = {}
        self.feed = FEED.BoxFeed(self.owner)

    def get_reactor(self):
        return self.reactor

    def is_shutdown(self):
        return self.shut_down

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def register_event_handler(self, event, handler):
        self.handlers.setdefault(event, []).append(handler)

    def send_event(self, event, *params):
        for handler in self.handlers.get(event, []):
            handler(*params)

    def ready(self):
        self.send_event("klippy:ready")
        self.log.clear()
        return self

    def state(self, new):
        old, self.print_stats.state = self.print_stats.state, new
        self.send_event("print_stats:printer_stats_changed", old, new)

    def tick(self):
        """The feed's own check of the loaded slot runs."""
        timer, = self.reactor.timers
        self.reactor.now = max(self.reactor.now, timer.waketime)
        timer.waketime = timer.callback(self.reactor.now)
        return self

    def push(self, mcu, limit_state, oid=None):
        """The Box answers a push's end, from Klipper's serial thread."""
        mcu = self.mcus[mcu]
        oid = mcu.oid if oid is None else oid
        mcu.responses[("MCB_DONE", oid)]({"oid": oid, "steps": 4235, "limit_state": limit_state})
        callbacks, self.reactor.callbacks = self.reactor.callbacks, []
        for callback in callbacks:
            callback(self.reactor.now)

    def reject(self, mcu):
        """The Box answers an arm whose push it can't plan, from Klipper's serial thread."""
        mcu = self.mcus[mcu]
        mcu.responses[("MCB_ERR", mcu.oid)]({"oid": mcu.oid})
        callbacks, self.reactor.callbacks = self.reactor.callbacks, []
        for callback in callbacks:
            callback(self.reactor.now)

    def buffer(self, state):
        """The buffer switch's button reading, as Klipper's buttons_irq passes it."""
        self.hardware.handlers["buffer"](self.reactor.now, state)

    def sent(self):
        return [(mcu, name, data) for mcu, name, data in self.log]


STOP_BOX1 = [("mcu_box1", "set_limit_a", [22, 0]), ("mcu_box1", "mcb_auto_abort", [22]),
             ("mcu_box1", "mcb_auto_abort", [22])]


def arm_commands(mcu, oid, stepper_oid, wants, v=6118, a=9411, lmax=4235, enable=32):
    return [(mcu, "mcb_config_stepper", [oid, stepper_oid]), (mcu, "mcb_query", [oid, 0, 8400, 0, 0]),
            (mcu, "set_limit_a", [oid, wants]), (mcu, "mcb_auto_start", [oid, v, a, lmax, 1, enable, 1])]


@needs_library
class ArmTests(unittest.TestCase):
    def test_arming_sends_qidis_commands_at_the_slots_feed_speed_and_length(self):
        # QIDI's arm (harness, 2026-12-21) at 26 mm/s rather than 40: v 6118, a 9411, lmax 4235 steps, forward, the
        # slot's enable pin (1B: PC0, pin 32), inverted.
        printer = Printer().ready()
        self.assertTrue(printer.feed.arm(1))
        self.assertEqual(printer.sent(), arm_commands("mcu_box1", 22, 11, 0))
        self.assertTrue(printer.feed.fed(1))
        self.assertFalse(printer.feed.fed(0))

    def test_a_slots_own_feed_speed_and_length_and_its_enable_pin(self):
        printer = Printer().ready()
        printer.slot_values[6] = {"feed_speed": 15, "feed_accel": 20, "feed_length": 30}
        printer.feed.arm(6)
        # 2C: Box 2's feed device, PD2 (pin 50).
        self.assertEqual(printer.sent(), arm_commands("mcu_box2", 23, 16, 0, v=3529, a=4705, lmax=7059, enable=50))

    def test_arming_the_same_slot_again_sends_nothing(self):
        printer = Printer().ready()
        printer.feed.arm(1)
        printer.log.clear()
        self.assertTrue(printer.feed.arm(1))
        self.assertEqual(printer.sent(), [])

    def test_arming_another_box_stops_the_first_boxs_feed_first(self):
        printer = Printer().ready()
        printer.feed.arm(1)
        printer.log.clear()
        printer.feed.arm(4)
        self.assertEqual(printer.sent(), STOP_BOX1 + arm_commands("mcu_box2", 23, 14, 0, enable=47))

    def test_arming_another_slot_of_the_same_box_leaves_the_stop_to_the_firmware(self):
        # The Valve Oil Box firmware's mcb_config_stepper stops a running feed and puts its step clock back.
        printer = Printer().ready()
        printer.feed.arm(1)
        printer.log.clear()
        printer.feed.arm(2)
        self.assertEqual(printer.sent(), arm_commands("mcu_box1", 22, 12, 0, enable=50))

    def test_a_geared_slot_isnt_armed(self):
        printer = Printer().ready()
        printer.geared.add(1)
        self.assertFalse(printer.feed.arm(1))
        self.assertEqual(printer.sent(), [])


@needs_library
class MotorTests(unittest.TestCase):
    """The Box switches the slot's motor off as it's armed and on every abort without telling Klipper, which switches
    on only a motor it has as off."""

    def test_arming_a_slot_klipper_has_on_switches_it_off_before_the_box_can_push(self):
        printer = Printer().ready()
        enable = printer.enables["slot1"]
        enable.enabled = True
        arming = []
        send = Command.send
        with mock.patch.object(Command, "send", lambda self, *args: (arming.append(printer.reactor.now),
                                                                      send(self, *args))):
            self.assertTrue(printer.feed.arm(1))
        self.assertFalse(enable.enabled)
        self.assertEqual(len(enable.offs), 1)
        # Klipper's change has run before the Box hears of the slot, so it can't switch a push off.
        self.assertLess(enable.offs[0], min(arming))
        self.assertGreater(enable.offs[0], arming[0] - 1.)

    def test_a_flow_or_move_that_starts_while_the_check_arms_keeps_the_feed_off(self):
        for start in (lambda printer: setattr(printer.engine, "flow", object()),
                      lambda printer: setattr(printer, "busy", True), lambda printer: printer.geared.add(1)):
            printer = Printer().ready()
            printer.enables["slot1"].enabled = True
            wait = printer.reactor.on_pause

            def started(waketime):
                wait(waketime)
                start(printer)
            printer.reactor.on_pause = started
            printer.tick()
            self.assertEqual(printer.sent(), [])
            self.assertIsNone(printer.feed.armed_slot)

    def test_a_stop_switches_off_the_slot_and_the_one_the_box_is_bound_to(self):
        printer = Printer().ready()
        printer.feed.arm(1)
        for slot in ("slot0", "slot1", "slot2"):
            printer.enables[slot].enabled = True
        start = printer.reactor.now
        printer.feed.stop(2)
        self.assertEqual({slot for slot, enable in printer.enables.items() if enable.offs}, {"slot1", "slot2"})
        for slot in ("slot1", "slot2"):
            # After now, so it reaches the Box in time, and before the stop returns and the slot can move.
            self.assertGreater(printer.enables[slot].offs[0], start)
            self.assertLess(printer.enables[slot].offs[0], printer.reactor.now)


@needs_library
class BufferTests(unittest.TestCase):
    def test_the_buffer_switch_is_relayed_to_the_armed_box(self):
        printer = Printer().ready()
        # Not armed: only read.
        printer.buffer(0)
        self.assertEqual(printer.sent(), [])
        printer.feed.arm(1)
        self.assertEqual(printer.sent()[2], ("mcu_box1", "set_limit_a", [22, 1]))
        printer.log.clear()
        # QIDI's polarity: a reading of 0 asks for filament, 1 doesn't.
        printer.buffer(1)
        printer.buffer(0)
        self.assertEqual(printer.sent(), [("mcu_box1", "set_limit_a", [22, 0]), ("mcu_box1", "set_limit_a", [22, 1])])


@needs_library
class LoadedSlotTests(unittest.TestCase):
    """The feed is on whenever a Box slot's filament is at the toolhead, and off while the Box moves filament."""

    def test_the_loaded_slot_is_fed_in_every_print_state(self):
        printer = Printer().ready().tick()
        self.assertEqual(printer.sent(), arm_commands("mcu_box1", 22, 11, 0))
        printer.log.clear()
        for state in ("printing", "paused", "printing", "complete", "cancelled", "error", "standby"):
            printer.state(state)
            printer.tick()
        for status in ("pausing", "print_completing", "cancelling", "filament_load_"):
            printer.send_event("print_stats_manager:main_stats_changed", "printing", status)
            printer.tick()
        self.assertEqual(printer.sent(), [])
        self.assertEqual(printer.feed.armed_slot, 1)

    def test_nothing_is_armed_during_a_flow_a_box_move_or_with_the_slot_geared(self):
        printer = Printer().ready()
        printer.engine.flow = object()
        printer.tick()
        printer.engine.flow, printer.busy = None, True
        printer.tick()
        printer.busy = False
        printer.geared.add(1)
        printer.tick()
        self.assertEqual(printer.sent(), [])
        printer.geared.clear()
        printer.tick()
        self.assertEqual(printer.sent(), arm_commands("mcu_box1", 22, 11, 0))

    def test_nothing_is_armed_without_a_box_slots_filament_at_the_toolhead(self):
        for variables in ({"last_load_slot": "slot16"}, {"last_load_slot": "slot-1"}, {"last_load_slot": "slot9"}):
            with self.subTest(variables):
                printer = Printer(variables=variables).ready()
                printer.state("printing")
                self.assertEqual(printer.tick().sent(), [])
        printer = Printer().ready()
        printer.toolhead = False
        self.assertEqual(printer.tick().sent(), [])

    def test_with_the_hub_clear_only_a_print_from_the_box_is_fed(self):
        # The filament at the toolhead may be the external spool's.
        for box_on, state, fed in ((1, "standby", False), (0, "printing", False), (1, "printing", True)):
            with self.subTest(box_on=box_on, state=state):
                printer = Printer(variables={"enable_box": box_on}).ready()
                printer.hub = False
                printer.state(state)
                printer.tick()
                self.assertEqual(printer.feed.armed_slot is not None, fed)

    def test_the_loaded_slot_is_fed_with_use_qidi_box_off(self):
        printer = Printer(variables={"enable_box": 0}).ready().tick()
        self.assertEqual(printer.feed.armed_slot, 1)

    def test_filament_that_leaves_the_toolhead_stops_the_feed_except_during_a_print(self):
        printer = Printer().ready().tick()
        printer.log.clear()
        printer.toolhead = False
        printer.state("printing")
        self.assertEqual(printer.tick().sent(), [])
        printer.state("paused")
        self.assertEqual(printer.tick().sent(), STOP_BOX1)
        self.assertIsNone(printer.feed.armed_slot)

    def test_a_new_feed_setting_is_used_at_once(self):
        printer = Printer().ready().tick()
        printer.log.clear()
        printer.slot_values[1] = {"feed_speed": 15, "feed_accel": 20, "feed_length": 30}
        self.assertEqual(printer.tick().sent(), arm_commands("mcu_box1", 22, 11, 0, v=3529, a=4705, lmax=7059))

    def test_a_box_left_out_isnt_armed_and_a_shutdown_ends_the_check(self):
        printer = Printer(firmware="02.03.01.21", variables={"last_load_slot": "slot5"}).ready()
        with self.assertNoLogs(level="INFO"):
            self.assertEqual(printer.tick().sent(), [])
        printer.shut_down = True
        printer.tick()
        self.assertEqual(printer.reactor.timers[0].waketime, printer.reactor.NEVER)


@needs_library
class RejectedTests(unittest.TestCase):
    """The Box answers MCB_ERR to a push it can't plan and feeds nothing."""

    def test_a_rejected_feed_is_logged_and_armed_again_a_little_faster(self):
        printer = Printer().ready()
        printer.feed.arm(1)
        printer.log.clear()
        for accel in (41, 42):
            with self.assertLogs(level="WARNING") as logs:
                printer.reject(0)
            self.assertIn("Box 1 rejected 1B's feed, 18 mm a push at 26 mm/s and %d mm/s²" % (accel - 1), logs.output[0])
        self.assertEqual([(name, data[2]) for _mcu, name, data in printer.sent()],
                         [("mcb_auto_start", 9647), ("mcb_auto_start", 9882)])
        # The check leaves it as armed, and the next arm starts from the setting again.
        self.assertEqual(printer.tick().sent()[2:], [])
        printer.log.clear()
        printer.slot_values[1] = {"feed_length": 20}
        self.assertEqual(printer.tick().sent()[-1][2][2], 9411)

    def test_a_feed_rejected_every_time_is_an_error_on_the_console_and_pauses_a_print(self):
        for state, scripts in (("printing", ["PAUSE\n\nM400"]), ("standby", []), ("paused", [])):
            with self.subTest(state=state):
                printer = Printer().ready()
                printer.state(state)
                printer.feed.arm(1)
                with self.assertLogs(level="WARNING") as logs:
                    for _ in range(10):
                        printer.reject(0)
                    self.assertEqual(printer.raw, [])
                    printer.log.clear()
                    printer.reject(0)
                self.assertEqual(len(printer.raw), 1)
                self.assertTrue(printer.raw[0].startswith("!! Box 1 can't feed 1B with its feed settings, 18 mm"))
                self.assertIn(printer.raw[0][3:], logs.output[-1])
                self.assertEqual(printer.sent(), STOP_BOX1)
                self.assertEqual(printer.scripts, scripts)
                self.assertEqual(printer.tangled, [])
                # It isn't armed again until the buffer is full, a print starts or resumes, or a load.
                self.assertEqual(printer.tick().sent(), STOP_BOX1)

    def test_a_rejection_after_the_feed_stopped_is_only_logged(self):
        printer = Printer().ready()
        printer.feed.arm(1)
        printer.feed.stop()
        printer.log.clear()
        with self.assertLogs(level="WARNING") as logs:
            printer.reject(0)
        self.assertIn("isn't armed any more", logs.output[0])
        self.assertEqual((printer.sent(), printer.raw), ([], []))


@needs_library
class StopTests(unittest.TestCase):
    def test_klipper_start_stops_every_boxs_feed(self):
        printer = Printer()
        printer.send_event("klippy:ready")
        self.assertEqual(printer.sent(), [
            ("mcu_box1", "set_limit_a", [22, 0]), ("mcu_box2", "set_limit_a", [23, 0]),
            ("mcu_box1", "mcb_auto_abort", [22]), ("mcu_box2", "mcb_auto_abort", [23]),
            ("mcu_box1", "mcb_auto_abort", [22]), ("mcu_box2", "mcb_auto_abort", [23])])

    def test_a_stop_waits_for_the_box_to_put_the_step_clock_back(self):
        printer = Printer().ready()
        printer.feed.arm(1)
        start = printer.reactor.now
        printer.feed.stop(1)
        self.assertAlmostEqual(printer.reactor.now - start, ABORT_TIME)
        self.assertIsNone(printer.feed.armed_slot)
        # The Box keeps the slot bound, so its next move still resets its step clock first.
        self.assertTrue(printer.feed.fed(1))

    def test_a_restart_stops_the_feed_first(self):
        printer = Printer().ready()
        printer.feed.arm(1)
        printer.log.clear()
        printer.send_event("gcode:request_restart", 0.)
        self.assertEqual([command for command in printer.sent() if command[0] == "mcu_box1"], STOP_BOX1)
        self.assertIsNone(printer.feed.armed_slot)

    def test_stopping_another_box_leaves_the_feed_armed(self):
        printer = Printer().ready()
        printer.feed.arm(1)
        printer.feed.stop(5)
        self.assertEqual(printer.feed.armed_slot, 1)


@needs_library
class WrapTests(unittest.TestCase):
    """Eight pushes in a row ending with the buffer still asking (QIDI's count, harness 2026-12-16)."""

    def printing(self, inlet=True):
        printer = Printer().ready()
        printer.inlet[1] = inlet
        printer.state("printing")
        printer.tick()
        printer.log.clear()
        return printer

    def test_a_tangled_spool_stops_the_feed_and_pauses_the_print(self):
        printer = self.printing()
        for _ in range(7):
            printer.push(0, 1)
        self.assertEqual((printer.sent(), printer.scripts), ([], []))
        printer.push(0, 1)
        self.assertEqual(printer.sent(), STOP_BOX1)
        self.assertEqual(printer.raw, ["!! Code:QDE_004_013; Message:Detected wrapping filament,please check the "
                                       "filament."])
        self.assertEqual(printer.scripts, ["PAUSE\n\nM400"])
        self.assertEqual(printer.tangled, [1])
        self.assertIsNone(printer.feed.armed_slot)

    def test_a_push_that_fills_the_buffer_starts_the_count_again(self):
        printer = self.printing()
        for state in [1] * 7 + [0] + [1] * 7:
            printer.push(0, state)
        self.assertEqual((printer.sent(), printer.scripts), ([], []))

    def test_with_the_inlet_clear_the_feed_stops_without_a_pause(self):
        # The tail has left the slot's drive; the toolhead sensor takes the runout (issue #799).
        printer = self.printing(inlet=False)
        for _ in range(8):
            printer.push(0, 1)
        self.assertEqual(printer.sent(), STOP_BOX1)
        self.assertEqual((printer.raw, printer.scripts, printer.tangled), ([], [], []))

    def test_an_unknown_inlet_pauses(self):
        printer = self.printing(inlet=None)
        for _ in range(8):
            printer.push(0, 1)
        self.assertEqual(len(printer.scripts), 1)

    def test_with_no_print_running_or_one_stopping_the_feed_only_stops(self):
        for state, status in (("standby", "idle"), ("paused", "paused"), ("printing", "pausing"),
                              ("printing", "print_completing"), ("printing", "cancelling")):
            with self.subTest(state=state, status=status):
                printer = Printer().ready()
                printer.state(state)
                printer.send_event("print_stats_manager:main_stats_changed", "", status)
                printer.tick()
                printer.log.clear()
                for _ in range(8):
                    printer.push(0, 1)
                self.assertEqual(printer.sent(), STOP_BOX1)
                self.assertEqual((printer.raw, printer.scripts), ([], []))

    def test_a_box_that_cant_feed_is_left_until_something_changes(self):
        for name, change in {"the buffer is full": lambda printer: printer.buffer(1),
                             "a print starts or resumes": lambda printer: printer.state("printing"),
                             "a load": lambda printer: printer.feed.arm(1)}.items():
            with self.subTest(name):
                printer = Printer().ready().tick()
                for _ in range(8):
                    printer.push(0, 1)
                printer.tick()
                self.assertIsNone(printer.feed.armed_slot)
                change(printer)
                printer.tick()
                self.assertEqual(printer.feed.armed_slot, 1)

    def test_answers_from_a_box_not_fed_are_ignored(self):
        printer = self.printing()
        for _ in range(8):
            printer.push(1, 1)
        self.assertEqual((printer.sent(), printer.scripts), ([], []))


@needs_library
class FirmwareTests(unittest.TestCase):
    """A Box on QIDI's firmware, which can reach box.cfg under the Valve Oil Box firmware's USB name (D7)."""

    def test_a_box_on_qidis_02_03_01_21_is_left_out_and_klipper_starts(self):
        printer = Printer(firmware="02.03.01.21").ready()
        self.assertIn("isn't on the Valve Oil Box firmware", printer.feed.refusal(5))
        self.assertEqual((printer.feed.usable(5), printer.feed.usable(1)), (False, True))
        self.assertFalse(printer.feed.arm(5))
        self.assertEqual(printer.sent(), [])
        # Its answers aren't listened to.
        self.assertNotIn(("MCB_DONE", 23), printer.mcus[1].responses)
        self.assertEqual(printer.feed.printer_warnings(), [{
            "id": "box_firmware_not_valve_oil_box2", "level": "warning",
            "title": "Box 2 is left out until it has the Valve Oil Box firmware.",
            "message": "It runs 02.03.01.21, so Valve Oil doesn't load its slots or feed them during a print. Run "
                       "./box-firmware.sh install --box 2 over SSH to update it."}])
        self.assertEqual(Printer().ready().feed.printer_warnings(), [])
        # A read found firmware this release can't update, and the Box's own warning has the support issue.
        warning, = printer.feed.printer_warnings({2})
        self.assertNotIn("box-firmware.sh", warning["message"])
        self.assertIn("Open the support issue that Box 2's firmware warning links.", warning["message"])

    def test_an_earlier_valve_oil_build_without_the_feed_fixes_is_left_out(self):
        printer = Printer(firmware="02.03.01.21-valve-oil.2").ready()
        self.assertIn("isn't on the Valve Oil Box firmware", printer.feed.refusal(5))

    def test_firmware_without_the_feed_commands_is_left_out(self):
        # QIDI's 02.03.01.13 has none of them; Klipper still starts.
        printer = Printer(firmware="02.03.01.13", box2_commands=set())
        printer.send_event("klippy:ready")
        self.assertIn("isn't on the Valve Oil Box firmware", printer.feed.refusal(5))
        self.assertFalse(any(mcu == "mcu_box2" for mcu, _name, _data in printer.sent()))
        self.assertFalse(printer.feed.arm(4))

    def test_no_box_autofeed_means_no_feed(self):
        printer = Printer()
        del printer.objects["box_autofeed"]
        printer.send_event("klippy:ready")
        self.assertEqual((printer.feed.devices, printer.sent()), ({}, []))
        self.assertFalse(printer.feed.arm(1))
        # The Boxes run the Valve Oil Box firmware, so the reason given is box.cfg and not the firmware (issue #1000).
        self.assertIn("box.cfg", printer.feed.refusal(1))
        self.assertNotIn("firmware", printer.feed.refusal(1) + printer.feed.remedy(1))
        self.assertEqual([warning["id"] for warning in printer.feed.printer_warnings()], ["box_feed_missing"])


class NoLibraryTests(unittest.TestCase):
    def test_without_the_library_no_box_is_fed_or_loaded_and_klipper_starts(self):
        printer = Printer()
        with mock.patch.object(FEED, "vo_klippy", types.SimpleNamespace(get_lib=lambda: None)):
            printer.ready()
        self.assertFalse(printer.feed.usable(1))
        self.assertFalse(printer.feed.arm(1))
        self.assertIn("vo_klippy.so", printer.feed.refusal(1))
        self.assertIn("update Valve Oil", printer.feed.remedy(1))
        self.assertEqual((printer.feed.printer_warnings(), printer.reactor.timers), ([], []))


if __name__ == "__main__":
    unittest.main()
