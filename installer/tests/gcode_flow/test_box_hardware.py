"""The Box hardware stand-ins (box_hardware.py) on every printer: Klipper's own homing code homing a slot motor on its
own motion queue to each of the Box's sensors and missing one, the Box MCU's feed commands and answers, the buffer
switch, the load cell, and filament pushed into and pulled out of an inlet. The Q2C runs the Q2's profile."""
from __future__ import annotations

import importlib.util

from installer.tests.gcode_flow import box_hardware, checks, hardware
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup
from installer.tests.helpers import REPO_ROOT
from installer.tests.klipper_fakes import FEED_TIME

PRINTERS = (*FIRMWARE, "q2")
# QIDI's run to the hub: 85 mm/s at 50 mm/s^2 (hardware-and-protocols.md, the Plus 5's traced load).
SPEED, ACCEL = 85., 50.


def klipper_homing():
    """Klipper's own homing.py (klipper/klippy/extras), loaded from its file."""
    spec = importlib.util.spec_from_file_location("vo_test_klipper_homing", REPO_ROOT / "klipper/klippy/extras/homing.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build(printer_id, **overrides):
    setup = dict(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot16", current_tool=-1,
                 inlets=frozenset())
    setup.update(overrides)
    printer = FlowPrinter(printer_id, box=BoxSetup(**setup))
    printer.idle()
    return printer


def reach_time(distance, speed, accel):
    """Seconds a long trapezoidal move from standstill takes to cover its first DISTANCE mm."""
    ramp = speed * speed / (2. * accel)
    if distance <= ramp:
        return (2. * distance / accel) ** .5
    return speed / accel + (distance - ramp) / speed


def move_time(distance, speed, accel):
    """Seconds a whole trapezoidal move of DISTANCE mm from standstill to standstill takes."""
    ramp = speed * speed / accel
    if distance <= ramp:
        return 2. * (distance / accel) ** .5
    return 2. * speed / accel + (distance - ramp) / speed


class SlotToolhead:
    """A slot motor on a motion queue of its own, with the toolhead methods Klipper's HomingMove calls, as Klipper's
    manual_stepper provides them."""

    def __init__(self, printer, slot):
        import chelper
        from extras import force_move

        self.printer = printer
        self.stepper = printer.vendor.steppers[slot].stepper
        self.motion_queuing = printer.lookup_object("motion_queuing")
        self.trapq = self.motion_queuing.allocate_trapq()
        self.trapq_append = self.motion_queuing.lookup_trapq_append()
        self.sk = chelper.get_ffi()[1].cartesian_stepper_alloc(b"x")
        self.calc_move_time = force_move.calc_move_time
        self.position = self.next_cmd_time = 0.
        self.stepper.set_trapq(None)
        self.stepper.set_stepper_kinematics(self.sk)
        self.stepper.set_trapq(self.trapq)
        self.set_position([0., 0., 0., 0.])
        printer.lookup_object("stepper_enable").lookup_enable(slot).motor_enable(self.get_last_move_time())

    def flush_step_generation(self):
        pass

    def get_position(self):
        return [self.position, 0., 0., 0.]

    def set_position(self, newpos, homing_axes=()):
        self.position = newpos[0]
        self.stepper.set_position([newpos[0], 0., 0.])

    def get_last_move_time(self):
        self.next_cmd_time = max(self.next_cmd_time, self.printer.toolhead.get_last_move_time())
        return self.next_cmd_time

    def dwell(self, delay):
        self.next_cmd_time += max(0., delay)

    def drip_move(self, newpos, speed, drip_completion):
        start = self.get_last_move_time()
        distance = newpos[0] - self.position
        axis_r, accel_t, cruise_t, cruise_v = self.calc_move_time(distance, speed, ACCEL)
        self.trapq_append(self.trapq, start, accel_t, cruise_t, accel_t, self.position, 0., 0., axis_r, 0., 0., 0.,
                          cruise_v, ACCEL)
        self.next_cmd_time = end = start + 2. * accel_t + cruise_t
        self.position = newpos[0]
        self.motion_queuing.drip_update_time(start, end, drip_completion)
        self.motion_queuing.wipe_trapq(self.trapq)

    def get_kinematics(self):
        return self

    def get_steppers(self):
        return [self.stepper]

    def calc_position(self, stepper_positions):
        return [stepper_positions[self.stepper.get_name()], 0., 0.]


class Homer:
    """TEST_HOME: one homing move of a slot motor through a homing.py's HomingMove, run as a G-code command."""

    def __init__(self, printer, module):
        self.printer, self.module = printer, module
        self.result = self.error = None
        printer.gcode.register_command("TEST_HOME", self.cmd_TEST_HOME)

    def home(self, toolhead, endstop, distance, triggered=True):
        self.toolhead, self.endstop, self.distance, self.triggered = toolhead, endstop, distance, triggered
        self.result = self.error = None
        self.printer.command("TEST_HOME")
        return self.result

    def cmd_TEST_HOME(self, gcmd):
        hmove = self.module.HomingMove(self.printer, [(self.endstop, self.endstop.name)], self.toolhead)
        start = self.toolhead.get_position()[0]
        try:
            self.result = hmove.homing_move([start + self.distance, 0., 0., 0.], SPEED, probe_pos=True,
                                            triggered=self.triggered)[0] - start
        except self.printer.command_error as error:
            self.error = str(error)


class HomingTests(checks.FlowTestCase):
    def test_a_slot_homes_to_each_sensor_and_misses_on_every_printer(self):
        for printer_id in PRINTERS:
            printer = build(printer_id)
            box = printer.vendor.hardware
            path = box.path("slot0")
            homer = Homer(printer, None)
            for name, module in (("Klipper's", klipper_homing()), ("installed", printer.lookup_object("homing").module)):
                with self.subTest(printer=printer_id, homing=name):
                    homer.module = module
                    self.home_and_miss(printer, box, path, homer)

    def home_and_miss(self, printer, box, path, homer):
        reactor = printer.reactor
        box.place("slot0", 100.)
        box.place("slot1", None)
        toolhead = SlotToolhead(printer, "slot0")
        stepper = toolhead.stepper

        # To the hub: the motor stops on the trigger, within a step, and the clock stops there too.
        start = reactor.monotonic()
        moved = homer.home(toolhead, box.hub, 3000.)
        self.assertIsNone(homer.error)
        self.assertAlmostEqual(moved, path.hub - 100., delta=box_hardware.STEP_DIST)
        self.assertAlmostEqual(box.filaments["slot0"].tip, path.hub, places=6)
        trigger = box.hub.homes[-1][2]
        self.assertAlmostEqual(trigger - start, reach_time(path.hub - 100., SPEED, ACCEL), delta=.05)
        self.assertLess(reactor.monotonic() - trigger, .05)
        self.assertEqual(box.hub.query_endstop(reactor.monotonic()), 1)
        self.assertEqual(printer.vendor.hub_slot, "slot0")
        last = stepper.moves[-1]
        self.assertIs(last.trapq, toolhead.trapq)
        self.assertEqual((last.distance, last.speed, last.accel), (3000., SPEED, ACCEL))
        self.assertAlmostEqual(last.moved, path.hub - 100., places=6)
        # The hub endstop stops and resets every slot on the Box: each slot's step clock is reset.
        self.assertTrue(all(s.resets and s.resets[-1] >= trigger for s in box.steppers.values()))

        # On to the toolhead sensor, which the filament switch also sees.
        self.assertAlmostEqual(homer.home(toolhead, box.toolhead, 1500.), path.hub_to_toolhead,
                               delta=box_hardware.STEP_DIST)
        self.assertTrue(printer.status("filament_switch_sensor filament_switch_sensor")["filament_detected"])

        # Back until the hub clears, and on back until the inlet clears.
        self.assertAlmostEqual(homer.home(toolhead, box.hub, -1500., triggered=False), -path.hub_to_toolhead,
                               delta=box_hardware.STEP_DIST)
        self.assertIsNone(printer.vendor.hub_slot)
        self.assertFalse(printer.status("filament_switch_sensor filament_switch_sensor")["filament_detected"])
        inlet = printer.vendor.steppers["slot0"].r_endstop
        self.assertAlmostEqual(homer.home(toolhead, inlet, -1000., triggered=False), -path.hub,
                               delta=box_hardware.STEP_DIST)
        self.assertNotIn("slot0", printer.vendor.inlets)

        # A snag 50 mm before the hub: the move runs its full length and Klipper reports the miss.
        box.place("slot0", 100., jam=path.hub - 50.)
        homer.home(toolhead, box.hub, 400.)
        self.assertEqual(homer.error, "No trigger on b_endstop after full movement")
        self.assertAlmostEqual(box.filaments["slot0"].tip, path.hub - 50.)
        self.assertIsNone(box.hub.homes[-1][2])
        last = stepper.moves[-1]
        self.assertAlmostEqual(last.end - last.start, move_time(400., SPEED, ACCEL), places=6)
        self.assertAlmostEqual(last.moved, 400., places=6)
        self.assertGreaterEqual(reactor.monotonic(), last.end)
        self.assertIsNone(printer.vendor.hub_slot)

        # A slot with no filament in it never reaches the hub either.
        box.place("slot0", None)
        homer.home(toolhead, box.hub, 100.)
        self.assertEqual(homer.error, "No trigger on b_endstop after full movement")

    def test_a_disabled_motor_moves_nothing(self):
        printer = build("plus5")
        box = printer.vendor.hardware
        box.place("slot0", 100.)
        toolhead = SlotToolhead(printer, "slot0")
        printer.lookup_object("stepper_enable").lookup_enable("slot0").motor_disable(toolhead.get_last_move_time())
        homer = Homer(printer, printer.lookup_object("homing").module)
        homer.home(toolhead, box.hub, 300.)
        self.assertEqual(homer.error, "No trigger on b_endstop after full movement")
        self.assertEqual(box.filaments["slot0"].tip, 100.)


class FilamentTests(checks.FlowTestCase):
    def test_insert_and_remove_press_the_inlet(self):
        printer = build("max4")
        box = printer.vendor.hardware
        box.insert("slot2")
        self.assertIn("slot2", printer.vendor.inlets)
        self.assertEqual(box.inlets["slot2"].query_endstop(0.), 1)
        self.assertIn("slot2", printer.variables())
        box.remove("slot2")
        self.assertNotIn("slot2", printer.vendor.inlets)
        self.assertEqual(printer.variables()["slot2"], 0)

    def test_the_extruder_moves_filament_in_its_gears_and_the_load_cell_responds(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id)
                box = printer.vendor.hardware
                path = box.path("slot0")
                box.place("slot0", "toolhead")
                printer.vendor.steppers["slot0"].extruder_stepper.sync_to_extruder("extruder")
                printer.lookup_object("heaters").lookup_heater("extruder").set_smoothed_temp(220.)
                box.load_cell.respond_after = 40.
                readings = []

                def sample(eventtime):
                    readings.append((box.filaments["slot0"].tip - path.toolhead, box.load_cell.read_mv(eventtime)))
                    return eventtime + .5 if eventtime < start + 12. else printer.reactor.NEVER
                start = printer.reactor.monotonic()
                printer.reactor.register_timer(sample, start + .25)
                printer.command("M83\nG1 E30 F300\nG1 E30 F300\nM400")
                printer.reactor.advance(printer.reactor.monotonic() + 1.)
                self.assertAlmostEqual(box.filaments["slot0"].tip, path.toolhead + 60.)
                baseline = box.load_cell.baseline_mv
                self.assertTrue(all(mv == baseline for pushed, mv in readings if pushed < 40.))
                self.assertTrue(all(mv == baseline + box.load_cell.response_mv
                                    for pushed, mv in readings if 40. <= pushed < 59.))
                # Not while nothing extrudes.
                self.assertEqual(box.load_cell.read_mv(), baseline)
                box.load_cell.respond_after = None
                printer.command("G1 E10 F300")
                self.assertEqual(box.load_cell.read_mv(), baseline)
                self.assertIs(printer.lookup_object("probe_air").load_cell, box.load_cell)

    def test_the_extruder_pulls_a_geared_slot_back_and_caught_filament_stays(self):
        printer = build("smart5")
        box = printer.vendor.hardware
        path = box.path("slot0")
        printer.lookup_object("heaters").lookup_heater("extruder").set_smoothed_temp(220.)
        box.place("slot0", path.toolhead + 20.)
        printer.vendor.steppers["slot0"].extruder_stepper.sync_to_extruder("extruder")
        printer.command("M83\nG1 E-30 F600\nM400")
        printer.reactor.advance(printer.reactor.monotonic() + 1.)
        self.assertAlmostEqual(box.filaments["slot0"].tip, path.toolhead - 10.)
        self.assertFalse(printer.status("filament_switch_sensor filament_switch_sensor")["filament_detected"])
        box.place("slot0", path.toolhead + 20., held=path.toolhead)
        printer.command("G1 E-30 F600\nM400")
        self.assertEqual(box.filaments["slot0"].tip, path.toolhead)
        self.assertTrue(box.detects("toolhead"))

    def test_a_slot_stops_short_of_another_slots_filament_at_the_hub(self):
        printer = build("q2")
        box = printer.vendor.hardware
        path = box.path("slot1")
        box.place("slot0", "toolhead")
        box.place("slot1", 100.)
        toolhead = SlotToolhead(printer, "slot1")
        homer = Homer(printer, printer.lookup_object("homing").module)
        # The hub already reads filament, so a home to it ends at once.
        self.assertAlmostEqual(homer.home(toolhead, box.hub, 300.), 0., delta=box_hardware.STEP_DIST)
        # A push the inlet sensor can't end runs its length, and the filament stops short of the hub.
        homer.home(toolhead, box.inlets["slot1"], 300., triggered=False)
        self.assertEqual(homer.error, "No trigger on r_endstop after full movement")
        self.assertAlmostEqual(box.filaments["slot1"].tip, path.hub - box_hardware.MERGE_GAP)
        self.assertEqual(printer.vendor.hub_slot, "slot0")


class FeedTests(checks.FlowTestCase):
    def test_feed_commands_are_recorded_and_run_on_the_box(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                self.feed_on(build(printer_id, boxes=2))

    def feed_on(self, printer):
        box = printer.vendor.hardware
        reactor = printer.reactor
        autofeed = printer.lookup_object("box_autofeed")
        stepper = box.steppers["slot5"]
        mcu = stepper.get_mcu()
        self.assertEqual(mcu.get_name(), "mcu_box2")
        oid = autofeed._dev_by_mcu[mcu]["oid"]
        answers = []
        for name in ("MCB_STATE", "MCB_DONE", "MCB_ABORT"):
            mcu.register_response(answers.append, name, oid)
        config = mcu.lookup_command("mcb_config_stepper oid=%c stepper_oid=%c")
        limit = mcu.lookup_command("set_limit_a oid=%c state=%c")
        start = mcu.lookup_command("mcb_auto_start oid=%c v=%u a=%u lmax=%u dir=%i enable=%i invert=%i")
        abort = mcu.lookup_command("mcb_auto_abort oid=%c")

        # The buffer switch is a button on the last Box, which QIDI's box_autofeed relays.
        self.assertEqual(box.buffer_pin, "mcu_box2:PB0")
        box.set_buffer(True)
        self.assertEqual(autofeed.limit_a_state, 1)

        config.send([oid, stepper.get_oid()])
        limit.send([oid, 1])
        start.send([oid, 9412, 9412, 4235, 1, 1, 1])
        self.assertEqual([c.name for c in box.commands()], ["mcb_config_stepper", "set_limit_a", "mcb_auto_start"])
        self.assertEqual(box.commands("mcb_auto_start")[0].params,
                         {"oid": oid, "v": 9412, "a": 9412, "lmax": 4235, "dir": 1, "enable": 1, "invert": 1})
        self.assertEqual(box.commands("mcb_auto_start")[0].mcu, "mcu_box2")
        printer.reactor.advance(reactor.monotonic() + 2.5 * FEED_TIME)
        names = [a["#name"] for a in answers]
        self.assertEqual(names[:3], ["MCB_STATE", "MCB_DONE", "MCB_STATE"])
        self.assertEqual(answers[1]["limit_state"], 1)

        # Arming again during a feed puts the slot's step clock back first (the Valve Oil Box firmware), so the feed
        # the buffer starts at once saves the clock as it was before any feed.
        self.assertEqual(autofeed.offset("slot5"), FEED_TIME)
        start.send([oid, 9412, 9412, 4235, 1, 1, 1])
        self.assertEqual(autofeed._devices[mcu].saved, 0.)
        self.assertEqual(autofeed.offsets["slot5"], FEED_TIME)

        # Without the buffer asking, the feed ends and no other starts; an abort while armed disarms it.
        limit.send([oid, 0])
        printer.reactor.advance(reactor.monotonic() + 2. * FEED_TIME)
        done = len(answers)
        abort.send([oid])
        printer.reactor.advance(reactor.monotonic() + 2. * FEED_TIME)
        self.assertEqual(len(answers), done)
        self.assertEqual(autofeed._devices[mcu].state, 0)
        self.assertEqual([c.name for c in box.commands()][-2:], ["set_limit_a", "mcb_auto_abort"])

    def test_an_abort_during_a_feed_stops_it(self):
        printer = build("max4")
        box = printer.vendor.hardware
        autofeed = printer.lookup_object("box_autofeed")
        stepper = box.steppers["slot0"]
        mcu = stepper.get_mcu()
        oid = autofeed._dev_by_mcu[mcu]["oid"]
        answers = []
        mcu.register_response(answers.append, "MCB_ABORT", oid)
        mcu.lookup_command("mcb_config_stepper oid=%c stepper_oid=%c").send([oid, stepper.get_oid()])
        mcu.lookup_command("set_limit_a oid=%c state=%c").send([oid, 1])
        mcu.lookup_command("mcb_auto_start oid=%c v=%u a=%u lmax=%u dir=%i enable=%i invert=%i").send(
            [oid, 1, 1, 1, 1, 1, 1])
        mcu.lookup_command("mcb_auto_abort oid=%c").send([oid])
        printer.reactor.advance(printer.reactor.monotonic() + 1.)
        self.assertEqual(len(answers), 1)
        self.assertEqual(autofeed.offsets["slot0"], 0.)
        self.assertEqual(autofeed._devices[mcu].state, 0)

    def test_an_unknown_box_command_has_no_stand_in(self):
        printer = build("max4")
        mcu = printer.vendor.hardware.mcus[0]
        with self.assertRaises(hardware.HarnessGap):
            mcu.lookup_command("stepper_abort oid=%c")
        hardware.GAPS.clear()
