"""The Box hardware (box_hardware.py) on every printer: Klipper's own homing code homing a slot motor on its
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
# How far that goes in the 20 ms QIDI's timer takes, at most, to copy a sensor's change to its endstop's pin, mm.
RELAY = SPEED * .02 + box_hardware.STEP_DIST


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
    printer = FlowPrinter(printer_id, box=BoxSetup(**setup), filament_detected=False)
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

    def move(self, distance, speed=SPEED):
        """A plain move of the slot motor, DISTANCE mm, waited for."""
        start = self.get_last_move_time()
        axis_r, accel_t, cruise_t, cruise_v = self.calc_move_time(distance, speed, ACCEL)
        self.trapq_append(self.trapq, start, accel_t, cruise_t, accel_t, self.position, 0., 0., axis_r, 0., 0., 0.,
                          cruise_v, ACCEL)
        self.next_cmd_time = end = start + 2. * accel_t + cruise_t
        self.position += distance
        self.printer.reactor.advance(end + .1)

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

    def home(self, toolhead, endstop, distance, triggered=False, relayed=True):
        # Every Box sensor reads 0 with filament: toward filament ends untriggered, back until clear triggered.
        self.toolhead, self.endstop, self.distance, self.triggered = toolhead, endstop, distance, triggered
        self.result = self.error = None
        reactor, extras = self.printer.reactor, self.printer.vendor.box_extras
        relay = {"b_endstop": extras.b_endstop_timer, "e_endstop": extras.e_endstop_timer}.get(endstop.name) \
            if relayed else None
        if relay is not None:
            reactor.update_timer(relay, reactor.NOW)
            reactor.advance(reactor.monotonic() + 1.)
        self.printer.command("TEST_HOME")
        if relay is not None:
            reactor.update_timer(relay, reactor.NEVER)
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

        # To the hub: the motor stops on the trigger, once QIDI's timer has copied the sensor to the endstop's pin.
        start = reactor.monotonic()
        moved = homer.home(toolhead, box.hub, 3000.)
        self.assertIsNone(homer.error)
        self.assertAlmostEqual(moved, path.hub - 100., delta=RELAY)
        self.assertAlmostEqual(box.filaments["slot0"].tip, path.hub, delta=RELAY)
        trigger = box.hub.homes[-1][2]
        self.assertAlmostEqual(trigger - start - 1., reach_time(path.hub - 100., SPEED, ACCEL), delta=.05)
        self.assertLess(reactor.monotonic() - trigger, .05)
        self.assertEqual(box.hub.query_endstop(reactor.monotonic()), 0)
        self.assertEqual(printer.vendor.hub_slot, "slot0")
        last = stepper.moves[-1]
        self.assertIs(last.trapq, toolhead.trapq)
        self.assertEqual((last.distance, last.speed, last.accel), (3000., SPEED, ACCEL))
        self.assertAlmostEqual(last.moved, path.hub - 100., delta=RELAY)
        # The hub endstop stops and resets every slot on the Box: each slot's step clock is reset.
        self.assertTrue(all(s.resets and s.resets[-1] >= trigger for s in box.steppers.values()))

        # On to the toolhead sensor, which the filament switch also sees.
        self.assertAlmostEqual(homer.home(toolhead, box.toolhead, 1500.), path.hub_to_toolhead,
                               delta=2. * RELAY)
        self.assertTrue(printer.status("filament_switch_sensor filament_switch_sensor")["filament_detected"])

        # Back until the hub clears, and on back until the inlet clears.
        self.assertAlmostEqual(homer.home(toolhead, box.hub, -1500., triggered=True), -path.hub_to_toolhead,
                               delta=2. * RELAY)
        self.assertIsNone(printer.vendor.hub_slot)
        self.assertFalse(printer.status("filament_switch_sensor filament_switch_sensor")["filament_detected"])
        inlet = box.inlets["slot0"]
        self.assertAlmostEqual(homer.home(toolhead, inlet, -1500., triggered=True), -path.hub,
                               delta=RELAY)
        self.assertNotIn("slot0", printer.vendor.inlets)

        # A snag 50 mm before the hub: the move runs its full length and Klipper reports the miss.
        box.place("slot0", 100., jam=path.hub - 50.)
        reach = path.hub + 100.
        homer.home(toolhead, box.hub, reach)
        self.assertEqual(homer.error, "No trigger on b_endstop after full movement")
        self.assertAlmostEqual(box.filaments["slot0"].tip, path.hub - 50.)
        self.assertIsNone(box.hub.homes[-1][2])
        last = stepper.moves[-1]
        self.assertAlmostEqual(last.end - last.start, move_time(reach, SPEED, ACCEL), places=6)
        self.assertAlmostEqual(last.moved, reach, places=6)
        self.assertGreaterEqual(reactor.monotonic(), last.end)
        self.assertIsNone(printer.vendor.hub_slot)

        # A slot with no filament in it never reaches the hub either.
        box.place("slot0", None)
        homer.home(toolhead, box.hub, 100.)
        self.assertEqual(homer.error, "No trigger on b_endstop after full movement")

    def test_a_hub_home_stops_only_while_the_sensor_is_relayed(self):
        """As on a Plus 5: with nothing copying the hub sensor to its pin, a pull back runs on past the clear hub."""
        for relayed in (True, False):
            with self.subTest(relayed=relayed):
                printer = build("plus5")
                box = printer.vendor.hardware
                box.place("slot0", box.path("slot0").hub + 200.)
                homer = Homer(printer, printer.lookup_object("homing").module)
                homer.home(SlotToolhead(printer, "slot0"), box.hub, -600., triggered=True, relayed=relayed)
                self.assertFalse(box.detects("hub"))
                self.assertEqual(homer.error, None if relayed else "No trigger on b_endstop after full movement")

    def test_a_motor_the_box_switched_off_moves_nothing(self):
        """Klipper switches a motor on with its first step, but not one it has on already, and the Box's auto-feed
        switches it off without telling Klipper."""
        for by_the_box in (False, True):
            with self.subTest(by_the_box=by_the_box):
                printer = build("plus5")
                box = printer.vendor.hardware
                box.place("slot0", 100.)
                toolhead = SlotToolhead(printer, "slot0")
                if by_the_box:
                    printer.reactor.advance(printer.reactor.monotonic() + 1.)
                    box.steppers["slot0"].mcu.pins["slot0"] = [
                        hardware.PinChange("off", printer.reactor.monotonic())]
                else:
                    printer.lookup_object("stepper_enable").lookup_enable("slot0").motor_disable(
                        toolhead.get_last_move_time())
                homer = Homer(printer, printer.lookup_object("homing").module)
                homer.home(toolhead, box.hub, 300.)
                self.assertEqual(homer.error, "No trigger on b_endstop after full movement")
                self.assertAlmostEqual(box.filaments["slot0"].tip, 100. if by_the_box else 400.)


class FilamentTests(checks.FlowTestCase):
    def test_insert_and_remove_press_the_inlet(self):
        printer = build("max4")
        box = printer.vendor.hardware
        box.insert("slot2")
        self.assertIn("slot2", printer.vendor.inlets)
        self.assertEqual(box.inlets["slot2"].query_endstop(0.), 0)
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
                    readings.append((box.filaments["slot0"].tip - path.toolhead, box.load_cell.reading(eventtime)))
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
                self.assertEqual(box.load_cell.reading(), baseline)
                box.load_cell.respond_after = None
                printer.command("G1 E10 F300")
                self.assertEqual(box.load_cell.reading(), baseline)
                self.assertIs(printer.lookup_object("probe_air").mcu_probe, box.load_cell)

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

    def test_filament_the_extruder_pulls_out_of_its_gears_reads_where_its_tip_is(self):
        # Two tips in the gears cross the same points at the same moment; neither may keep a reading from before.
        printer = build("plus5")
        box = printer.vendor.hardware
        path = box.path("slot0")
        printer.lookup_object("heaters").lookup_heater("extruder").set_smoothed_temp(220.)
        box.place("slot0", "nozzle")
        box.place("slot1", "nozzle")
        printer.command("M83\nG1 E-120 F600\nM400")
        printer.reactor.advance(printer.reactor.monotonic() + 1.)
        for slot in ("slot0", "slot1"):
            filament = box.filaments[slot]
            # Just out of the gears, which no longer see it, and still at the toolhead sensor.
            self.assertEqual(filament.tip, path.gears)
            self.assertEqual(filament.sensed, {"inlet": True, "hub": True, "toolhead": True, "gears": False})
        # Out of the gears, the slot motor pulls it on back past the toolhead sensor and the hub. Still synced to the
        # extruder, the motor moves on the motion queue a Valve Oil move hands it.
        box.place("slot1", None)
        printer.vendor.steppers["slot0"].extruder_stepper.sync_to_extruder("extruder")
        toolhead = SlotToolhead(printer, "slot0")
        Homer(printer, printer.lookup_object("homing").module).home(toolhead, box.hub, -1500., triggered=True)
        self.assertAlmostEqual(box.filaments["slot0"].tip, path.hub, delta=RELAY)
        self.assertFalse(box.filaments["slot0"].sensed["toolhead"])

    def test_filament_whose_spool_ran_out_leaves_the_slot_motor_and_is_purged(self):
        printer = build("max4", tools={0: "slot0", 1: "slot1"}, loaded_slot="slot0", inlets=frozenset({"slot0", "slot1"}),
                        current_tool=0)
        box, vendor = printer.vendor.hardware, printer.vendor
        path = box.path("slot0")
        printer.set_filament_detected(True)
        vendor.inlets.discard("slot0")
        # Its tail is past the inlet, so its slot motor no longer moves it.
        toolhead = SlotToolhead(printer, "slot0")
        toolhead.move(-200.)
        self.assertEqual(box.filaments["slot0"].tip, path.nozzle)
        self.assertNotIn("slot0", vendor.inlets)
        # Its tail passes the hub and the toolhead sensor, and the piece left is purged.
        vendor.hub_slot = None
        printer.set_filament_detected(False)
        self.assertNotIn("slot0", box.filaments)
        # The next slot loads into an empty toolhead.
        vendor.hub_slot = "slot1"
        printer.set_filament_detected(True)
        self.assertEqual(list(box.filaments), ["slot1"])

    def test_the_toolhead_is_empty_only_with_no_filament_or_tail_in_it(self):
        printer = build("max4", inlets=frozenset({"slot0"}))
        box, now = printer.vendor.hardware, printer.reactor.monotonic()
        path = box.path("slot0")
        box.place("slot0", path.hub + 100.)
        self.assertTrue(box.toolhead_empty(now + 1.))
        box.place("slot0", "toolhead")
        self.assertFalse(box.toolhead_empty(now + 1.))
        # Filament on its way there counts from the time it arrives.
        box.place("slot0", path.toolhead - 50.)
        motor = SlotToolhead(printer, "slot0")
        start = motor.get_last_move_time()
        axis_r, accel_t, cruise_t, cruise_v = motor.calc_move_time(100., SPEED, ACCEL)
        motor.trapq_append(motor.trapq, start, accel_t, cruise_t, accel_t, 0., 0., 0., axis_r, 0., 0., 0., cruise_v,
                           ACCEL)
        self.assertTrue(box.toolhead_empty(start + .1))
        self.assertFalse(box.toolhead_empty(start + move_time(100., SPEED, ACCEL)))

    def test_a_spools_tail_is_in_the_toolhead_until_new_filament_reaches_the_nozzle(self):
        printer = build("max4", inlets=frozenset({"slot0"}))
        box, now = printer.vendor.hardware, printer.reactor.monotonic()
        box.place("slot0", "nozzle")
        box.filaments["slot0"].gone.add("inlet")
        box.want_toolhead(False)
        self.assertFalse(box.detects("toolhead"))
        self.assertFalse(box.toolhead_empty(now))
        box.place("slot1", "nozzle")
        box.place("slot1", "hub")
        self.assertTrue(box.toolhead_empty(now))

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
        homer.home(toolhead, box.inlets["slot1"], path.hub, triggered=True)
        self.assertEqual(homer.error, "No trigger on r_endstop after full movement")
        self.assertAlmostEqual(box.filaments["slot1"].tip, path.hub - box_hardware.MERGE_GAP)
        self.assertEqual(printer.vendor.hub_slot, "slot0")


class SetupTests(checks.FlowTestCase):
    def test_box_setup_places_the_filament(self):
        for printer_id in PRINTERS:
            for detected in (True, False):
                with self.subTest(printer=printer_id, toolhead=detected):
                    printer = FlowPrinter(printer_id, box=BoxSetup(
                        boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1", 2: "slot2"}, loaded_slot="slot0",
                        current_tool=0, inlet_ends={"slot2": None}), variables={"slot1": 1},
                        filament_detected=detected)
                    box = printer.vendor.hardware
                    path = box.default_path
                    # The loaded slot at the nozzle with the toolhead sensor seeing it, else at the hub.
                    self.assertEqual(box.filaments["slot0"].tip, path.nozzle if detected else path.hub)
                    self.assertEqual(printer.vendor.hub_slot, "slot0")
                    self.assertEqual(box.detects("toolhead"), detected)
                    # Saved 1: parked behind the hub; otherwise just past the inlet sensor.
                    self.assertEqual(box.filaments["slot1"].tip, path.hub - box_hardware.PARK_LENGTH)
                    self.assertEqual(box.filaments["slot2"].tip, box_hardware.INSERT_TIP)
                    self.assertEqual(box.filaments["slot2"].held, 0.)
                    self.assertNotIn("slot3", box.filaments)
                    self.assertEqual(set(printer.vendor.inlets), {"slot0", "slot1", "slot2"})
                    self.assertEqual([box.inlets[slot].query_endstop(0.) for slot in ("slot0", "slot3")], [0, 1])

    def test_qidis_changes_move_the_filament(self):
        printer = FlowPrinter("plus5", box=BoxSetup(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"},
                                                    loaded_slot="slot0", current_tool=0))
        box, vendor = printer.vendor.hardware, printer.vendor
        path = box.default_path
        # An unload: the toolhead sensor clears with the filament pulled back behind it, then it parks.
        printer.set_filament_detected(False)
        self.assertEqual(box.filaments["slot0"].tip, path.toolhead - box_hardware.CLEAR)
        vendor.hub_slot = None
        self.assertEqual(box.filaments["slot0"].tip, path.hub - box_hardware.PARK_LENGTH)
        self.assertFalse(box.detects("hub"))
        # A load: the slot to the hub and on to the nozzle.
        vendor.hub_slot = "slot1"
        printer.set_filament_detected(True)
        self.assertEqual(box.filaments["slot1"].tip, path.nozzle)
        # The spool runs out: its tail passes the inlet and the hub with the tip staying, then the toolhead sensor,
        # and what is left is purged.
        vendor.inlets.discard("slot1")
        self.assertNotIn("slot1", vendor.inlets)
        self.assertEqual(vendor.hub_slot, "slot1")
        vendor.hub_slot = None
        self.assertEqual(box.filaments["slot1"].tip, path.nozzle)
        self.assertTrue(box.detects("toolhead"))
        printer.set_filament_detected(False)
        self.assertNotIn("slot1", box.filaments)
        self.assertFalse(box.detects("hub") or box.detects("toolhead"))
        # Taken out of an inlet short of the hub, filament is gone.
        vendor.inlets.discard("slot0")
        self.assertNotIn("slot0", box.filaments)
        vendor.inlets.add("slot0")
        self.assertEqual(box.filaments["slot0"].tip, box_hardware.INSERT_TIP)

    def test_a_cut_ends_the_filament_at_the_cutter(self):
        printer = FlowPrinter("max4", box=BoxSetup(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot0",
                                                   current_tool=0))
        box = printer.vendor.hardware
        printer.toolhead.extruder.heater.set_temp(240.)
        printer.reactor.advance(printer.reactor.monotonic() + 60.)
        printer.vendor.steppers["slot0"].extruder_stepper.sync_to_extruder("extruder")
        printer.command("CUT_FILAMENT_1\nM400")
        # Cut at the cutter, then the strike's own 4 mm pull back.
        self.assertAlmostEqual(box.filaments["slot0"].tip, box.default_path.cutter - 4., places=6)
        printer.command("M83\nG1 E-50 F600\nM400")
        self.assertFalse(printer.status("filament_switch_sensor filament_switch_sensor")["filament_detected"])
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

        # The buffer switch is a button on the last Box, which reads 0 while it asks, and Valve Oil's feed reads it.
        self.assertEqual(box.buffer_pin, "mcu_box2:PB0")
        box.set_buffer(asking=True)
        self.assertEqual(printer.lookup_object("vo_box_motion").feed.wants, 1)

        # Valve Oil's feed stopped every Box at Klipper start; only this test's commands count from here.
        for box_mcu in box.mcus:
            box_mcu.sent.clear()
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
        self.assertEqual(box.feeds.offsets["slot5"], FEED_TIME)
        start.send([oid, 9412, 9412, 4235, 1, 1, 1])
        self.assertEqual(mcu.feed.saved, 0.)
        self.assertEqual(box.feeds.offsets["slot5"], FEED_TIME)

        # Without the buffer asking, the feed ends and no other starts; an abort while armed disarms it.
        limit.send([oid, 0])
        printer.reactor.advance(reactor.monotonic() + 2. * FEED_TIME)
        done = len(answers)
        abort.send([oid])
        printer.reactor.advance(reactor.monotonic() + 2. * FEED_TIME)
        self.assertEqual(len(answers), done)
        self.assertEqual(mcu.feed.state, 0)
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
        self.assertEqual(box.feeds.offsets["slot0"], 0.)
        self.assertEqual(mcu.feed.state, 0)

    def test_auto_feed_switches_the_slots_motor_without_telling_klipper(self):
        # hardware-and-protocols.md, "Slot motor enable pins": off when armed, on for each push, off after it, and off
        # on every abort, for the slot last armed.
        printer = build("max4", boxes=1)
        box, reactor = printer.vendor.hardware, printer.reactor
        stepper = box.steppers["slot0"]
        mcu = stepper.get_mcu()
        oid = printer.lookup_object("box_autofeed")._dev_by_mcu[mcu]["oid"]
        line = printer.lookup_object("stepper_enable").lookup_enable("slot0")
        config = mcu.lookup_command("mcb_config_stepper oid=%c stepper_oid=%c")
        limit = mcu.lookup_command("set_limit_a oid=%c state=%c")
        abort = mcu.lookup_command("mcb_auto_abort oid=%c")

        def powered():
            now = reactor.monotonic()
            return any(start <= now < end for start, end in stepper._enabled())

        def switch_on():
            line.motor_disable(reactor.monotonic())
            line.motor_enable(reactor.monotonic() + .1)
            reactor.advance(reactor.monotonic() + .2)
            self.assertTrue(powered())

        switch_on()
        config.send([oid, stepper.get_oid()])
        limit.send([oid, 0])
        self.assertTrue(powered())
        mcu.lookup_command("mcb_auto_start oid=%c v=%u a=%u lmax=%u dir=%i enable=%i invert=%i").send(
            [oid, 1, 1, 1, 1, 47, 1])
        self.assertFalse(powered())
        self.assertTrue(line.is_motor_enabled())
        self.assertEqual(box.unpowered(), ["slot0"])
        limit.send([oid, 1])
        self.assertTrue(powered())
        limit.send([oid, 0])
        reactor.advance(reactor.monotonic() + 2. * FEED_TIME)
        self.assertFalse(powered())
        abort.send([oid])
        # Idle and bound to another slot, an abort still switches off the slot last armed.
        config.send([oid, box.steppers["slot1"].get_oid()])
        switch_on()
        abort.send([oid])
        self.assertFalse(powered())
        # Klipper's own later change wins.
        switch_on()
        self.assertEqual(box.unpowered(), [])

    def test_a_box_command_the_board_doesnt_have_stops_the_test(self):
        printer = build("max4")
        mcu = printer.vendor.hardware.mcus[0]
        with self.assertRaises(hardware.HarnessGap):
            mcu.lookup_command("stepper_abort oid=%c").send([0])
        hardware.GAPS.clear()
