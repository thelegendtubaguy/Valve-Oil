"""Filament put in a Box slot, through vo_box_motion's insert part (box_motion_insert.py) on the Box hardware
stand-ins, on every printer: the grab, the run to the hub between prints in slot order with its park and tag read, an
insert during a print or with the hub occupied, a run that never reaches the hub, the start-up tag read, and Klipper
shutting down with a grab or run to the hub still queued. The Q2C runs the Q2's profile."""
from __future__ import annotations

import dataclasses
import shutil

from installer.tests.gcode_flow import checks, printer as harness
from installer.tests.gcode_flow.box_hardware import INSERT_TIP, Path
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import EMPTY_SLOT, BoxSetup

PRINTERS = (*FIRMWARE, "q2")
# QIDI's grab: 50 mm into the slot.
GRAB = 50.
# QIDI's run to the hub (box_motion_insert.py): the first home's reach, each back-off, and each home after it, mm.
HUB_REACH = 3000.
# QIDI's tag read of a spool without a tag polls for 30 s.
READ_TIME = 30.
# The fastest a run that reads a tag goes, so the tag doesn't pass between two polls.
READ_SPEED = 60.
MISSED = "!! Code:QDE_004_001; Message:Slot loading failure, please check the trigger, please reload %s."


def build(printer_id, variables=None, **overrides):
    """A printer between prints with one Box, nothing loaded, the hub and toolhead clear, and no filament in a slot."""
    setup = dict(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot=EMPTY_SLOT, current_tool=-1,
                 inlets=frozenset())
    setup.update(overrides)
    printer = FlowPrinter(printer_id, box=BoxSetup(**setup), variables=variables, filament_detected=False)
    printer.idle()
    return printer


def uninstalled_printer(printer_id, setup, saved_variables, filament_detected=False):
    """The printer on QIDI's stock printer_data, as an uninstall leaves it once QIDI's app has written box.cfg, with
    SAVED_VARIABLES' file."""
    root = harness.stock_printer(printer_id)
    # The boards' serial numbers, which printer.cfg includes; this repository keeps none.
    (root / "config/MCU_ID.cfg").write_text("", encoding="utf-8")
    setup.write_config(root / "config", qidi_q2=printer_id == "q2")
    shutil.copyfile(saved_variables, root / "config/saved_variables.cfg")
    return FlowPrinter(printer_id, box=setup, printer_data=root, filament_detected=filament_detected)


def assert_no_stock_errors(test, printer):
    """No errors from QIDI's stock software, whose Max 4, Plus 5, and Smart 5 cut macros send _CG28, a home only the
    Q2's stock macros define."""
    printer.unknown_commands[:] = [line for line in printer.unknown_commands if line.split()[0] != "_CG28"]
    checks.assert_no_errors(test, printer)


def run_for(printer, seconds):
    printer.reactor.advance(printer.reactor.monotonic() + seconds)


def settings(printer, slot):
    return printer.lookup_object("vo_box_motion").values(int(slot[4:]))


def moves(printer, slot):
    """Valve Oil's moves on SLOT's motor, off QIDI's own queue."""
    stepper = printer.vendor.hardware.steppers[slot]
    return [move for move in stepper.moves if move.trapq is not stepper.trapq]


def hub_run(printer, slot, grabbed=True):
    """The moves of SLOT's run to the hub, after its grab when GRABBED, as (mm queued, peak speed, acceleration)."""
    return [(round(move.distance, 6), move.speed, move.accel) for move in moves(printer, slot)[int(grabbed):]]


def expected_hub_run(printer, slot, fastest=READ_SPEED):
    """The run to the hub and the park with SLOT's settings, as (mm, speed, acceleration), at FASTEST at most, as one
    that reads a tag goes."""
    values = settings(printer, slot)
    return [(HUB_REACH, min(values["hub_speed"], fastest), values["hub_accel"]),
            (-values["park_length"], min(values["park_speed"], fastest), values["park_accel"])]


def homes_reached(printer):
    """Whether each home to the hub reached it."""
    return [trigger_time is not None for _, _, trigger_time in printer.vendor.hardware.hub.homes]


class InsertTests(checks.FlowTestCase):
    def assert_hub_run(self, got, expected):
        """GOT ran EXPECTED's moves: each distance and acceleration, a short move peaking below its speed."""
        self.assertEqual([(mm, accel) for mm, _, accel in got], [(mm, accel) for mm, _, accel in expected])
        for (_, peak, _), (_, speed, _) in zip(got, expected):
            self.assertLessEqual(peak, speed + 1e-6)
        self.assertAlmostEqual(got[0][1], expected[0][1])

    def test_inserts_between_prints_run_to_the_hub_in_slot_order_and_park(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, {"auto_read_rfid": 1})
                hardware = printer.vendor.hardware
                hardware.insert("slot3")
                hardware.insert("slot1")
                run_for(printer, 2 * (READ_TIME + 30.))

                # Both grab 50 mm at once, then run to the hub one at a time in slot order: one home, and the park.
                for slot in ("slot1", "slot3"):
                    grab = moves(printer, slot)[0]
                    self.assertAlmostEqual(grab.distance, GRAB)
                    self.assert_hub_run(hub_run(printer, slot), expected_hub_run(printer, slot))
                    park = settings(printer, slot)["park_length"]
                    self.assertAlmostEqual(hardware.filaments[slot].tip, Path().hub - park, places=1)
                self.assertEqual(homes_reached(printer), [True] * 2)
                self.assertLess(moves(printer, "slot1")[-1].end, moves(printer, "slot3")[1].start)
                # Each slot's tag read ran while it turned, and the next waited for it to end.
                self.assertEqual(printer.vendor.rfid_reads, ["slot1", "slot3"])
                self.assertGreaterEqual(moves(printer, "slot3")[1].start - moves(printer, "slot1")[1].start,
                                        READ_TIME - 1.)
                variables = printer.variables()
                self.assertEqual((variables["slot1"], variables["slot3"]), (1, 1))
                self.assertEqual(variables["last_load_slot"], "slot16")
                self.assertEqual(variables.get("vo_box_hub_slot", ""), "")
                self.assertFalse(hardware.detects("hub"))
                self.assertFalse(printer.status("vo_box_motion")["busy"])
                # Valve Oil's own run, with none of QIDI's.
                self.assertNotIn("RELOAD_ALL", [command.name for command in printer.trace])
                self.assertEqual(printer.vendor.slot_loads, [])
                checks.assert_no_errors(self, printer)

    def test_a_tag_read_knows_while_its_slots_spool_turns(self):
        """vo_box_rfid takes only a tag that turns with the slot's spool (issue 933), so each read says when the run
        to the hub and back starts, at which speeds, and when it ends."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, {"auto_read_rfid": 1})
                rfid, reactor, calls = printer.lookup_object("vo_box_rfid"), printer.get_reactor(), []
                rfid.spool_turns = lambda slot, *legs: calls.append((reactor.monotonic(), slot, legs))
                rfid.spool_stopped = lambda slot: calls.append((reactor.monotonic(), slot))
                printer.vendor.hardware.insert("slot1")
                run_for(printer, READ_TIME + 30.)
                (started, slot, legs), (stopped, stopped_slot) = calls
                self.assertEqual((slot, stopped_slot), (1, 1))
                self.assertEqual(legs, tuple((speed, accel) for _, speed, accel in expected_hub_run(printer, "slot1")))
                _grab, home, *_rest, park = moves(printer, "slot1")
                self.assertLessEqual(started, home.start)
                self.assertGreaterEqual(stopped, park.end - 0.1)
                self.assertLess(stopped, started + READ_TIME)
                checks.assert_no_errors(self, printer)

    def test_a_read_first_takes_a_parked_neighbors_tag_off_the_reader(self):
        """On a Plus 5 (2026-12-26) 1D's tag, standing at the reader it shares with 1C, hid 1C's own in 5 of 6 reads.
        A parked neighbor goes 120 mm back when that clears the reader, and back where it was when it doesn't, as
        when the tag is the read slot's own. One that isn't parked never moves."""
        cases = {"the neighbor's tag": (["tag", None], 1, [-120.]), "the slot's own tag": (["tag", "tag"], 1, [-120., 120.]),
                 "another tag behind it": (["tag", "own"], 1, [-120.]), "no tag": ([None], 1, []),
                 "a neighbor only grabbed": (["tag"], 3, []), "a neighbor that failed": (["tag"], -1, []),
                 "an empty neighbor": (["tag"], 0, [])}
        for printer_id in PRINTERS:
            printer = build(printer_id, {"auto_read_rfid": 1})
            for slot in ("slot2", "slot3"):
                printer.vendor.hardware.insert(slot)
            run_for(printer, 2 * (READ_TIME + 30.))
            rfid = printer.lookup_object("vo_box_rfid")
            for name, (tags, saved, expected) in cases.items():
                with self.subTest(printer=printer_id, case=name):
                    answers = list(tags)
                    rfid.tag_at_reader = lambda slot, answers=answers: answers.pop(0)
                    printer.command("SAVE_VARIABLE VARIABLE=slot3 VALUE=%d" % (saved,))
                    before, reads = len(moves(printer, "slot3")), len(moves(printer, "slot2"))
                    printer.command("READ_RFID SLOT=2")
                    neighbor = moves(printer, "slot3")[before:]
                    self.assertEqual([round(move.distance, 6) for move in neighbor], expected)
                    self.assertEqual(answers, [])
                    for move in neighbor:
                        self.assertLessEqual(move.end, moves(printer, "slot2")[reads].start)
                    self.assertEqual(printer.variables()["slot3"], saved)
                    self.assertFalse(printer.status("vo_box_motion")["busy"])
            checks.assert_no_errors(self, printer)

    def test_a_tag_read_keeps_speeds_set_below_its_own(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, {"auto_read_rfid": 1, "vo_box_hub_speed": 40, "vo_box_park_speed": 30})
                printer.vendor.hardware.insert("slot1")
                run_for(printer, READ_TIME + 30.)
                got = hub_run(printer, "slot1")
                self.assertEqual([speed for _, speed, _ in expected_hub_run(printer, "slot1")], [40, 30])
                self.assert_hub_run(got, expected_hub_run(printer, "slot1"))
                self.assertAlmostEqual(got[1][1], 30)

    def test_filament_put_back_after_an_eject_of_the_loaded_slot_runs_to_the_hub(self):
        """The Plus 5, 2026-12-23: slot_sync still named the ejected slot, so its next filament was never grabbed and
        the slot showed as loaded."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, {"auto_read_rfid": 1})
                hardware = printer.vendor.hardware
                hardware.insert("slot0")
                run_for(printer, READ_TIME + 60.)
                printer.command("LOAD_FILAMENT_CONTROL SLOT=0")
                self.assertEqual(printer.variables()["slot_sync"], "slot0")
                printer.command("EJECT_FILAMENT_CONTROL SLOT=0")
                variables = printer.variables()
                self.assertEqual((variables["slot0"], variables["last_load_slot"], variables["slot_sync"]),
                                 (0, EMPTY_SLOT, "slot-1"))
                hardware.insert("slot0")
                run_for(printer, READ_TIME + 60.)
                self.assertEqual(printer.variables()["slot0"], 1)
                checks.assert_no_errors(self, printer)

    def test_inserts_between_prints_only_grab_with_tag_reads_on_insertion_off(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, {"auto_read_rfid": 0})
                printer.vendor.hardware.insert("slot2")
                run_for(printer, 20.)

                self.assertEqual([move.distance for move in moves(printer, "slot2")], [GRAB])
                self.assertEqual(printer.vendor.hardware.hub.homes, [])
                self.assertEqual(printer.variables()["slot2"], 3)
                self.assertEqual(printer.vendor.rfid_reads, [])
                checks.assert_no_errors(self, printer)

    def test_insert_with_filament_at_the_hub_only_grabs(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, {"auto_read_rfid": 1}, loaded_slot="slot0", tools={0: "slot0"})
                hardware = printer.vendor.hardware
                hardware.place("slot0", "toolhead")
                hardware.insert("slot1")
                run_for(printer, 20.)

                self.assertEqual([move.distance for move in moves(printer, "slot1")], [GRAB])
                self.assertEqual(moves(printer, "slot0"), [])
                self.assertEqual(hardware.hub.homes, [])
                self.assertEqual(printer.variables()["slot1"], 3)
                self.assertEqual(printer.vendor.rfid_reads, [])
                checks.assert_no_errors(self, printer)

    def test_insert_while_printing_only_grabs(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, {"auto_read_rfid": 1}, loaded_slot="slot0", current_tool=0)
                hardware = printer.vendor.hardware
                hardware.place("slot0", "nozzle")
                runs = printer.lookup_object("vo_box_motion").inserts
                printer.gcode.register_command("TEST_INSERT", lambda gcmd: hardware.insert("slot2"))
                x, y = 150., 150.
                printer.start_print("\n".join([
                    "; used_extruders = 0", f"G1 X{x - 10:g} Y{y:g} F12000", "G1 Z2 F600",
                    f"G1 X{x:g} Y{y:g} E0.5 F3000", "TEST_INSERT", "G4 P3000",
                    f"G1 X{x + 5:g} Y{y:g} E0.25 F3000", f"G1 X{x:g} Y{y:g} E0.25 F3000"]))
                run_for(printer, 20.)

                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual([move.distance for move in moves(printer, "slot2")], [GRAB])
                self.assertEqual(hardware.hub.homes, [])
                self.assertEqual(printer.variables()["slot2"], 3)
                self.assertEqual(printer.variables().get("runout_2", 0), 0)
                self.assertEqual(printer.vendor.rfid_reads, [])
                # Grabbed during the print, it doesn't run to the hub once the print ends.
                self.assertEqual((runs.hub_runs, runs.idle_inserts), ([], set()))
                checks.assert_no_errors(self, printer)

    def test_reload_all_runs_valve_oils_hub_runs_and_not_qidis(self):
        """vo_box_motion takes RELOAD_ALL from QIDI. QIDI's own steps the slots through box_stepper, outside Valve Oil's
        slot-move queue."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, {"auto_read_rfid": 0})
                printer.vendor.hardware.insert("slot1")
                printer.vendor.hardware.insert("slot3")
                run_for(printer, 20.)
                printer.command("RELOAD_ALL")

                for slot in ("slot1", "slot3"):
                    self.assert_hub_run(hub_run(printer, slot), expected_hub_run(printer, slot, fastest=150.))
                    self.assertEqual(printer.variables()[slot], 1)
                self.assertEqual((printer.vendor.slot_loads, printer.vendor.qidi_moves), ([], []))
                checks.assert_no_errors(self, printer)

    def test_reload_all_first_runs_valve_oils_grab_and_not_qidis(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, {"auto_read_rfid": 0}, loaded_slot="slot0", tools={0: "slot0"},
                                inlets=frozenset({"slot0", "slot1"}))
                printer.command("RELOAD_ALL FIRST=1")
                run_for(printer, 20.)

                self.assertEqual([move.distance for move in moves(printer, "slot1")], [GRAB])
                self.assertEqual(printer.variables()["slot1"], 3)
                self.assertEqual((printer.vendor.slot_loads, printer.vendor.qidi_moves), ([], []))
                checks.assert_no_errors(self, printer)

    def test_a_run_that_never_reaches_the_hub_saves_the_slot_failed_and_leaves_the_rest_grabbed(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, {"auto_read_rfid": 1})
                hardware = printer.vendor.hardware
                # Slot 1B's filament snags 100 mm in, short of the hub.
                hardware.place("slot1", INSERT_TIP, jam=100.)
                printer.vendor.insert("slot1")
                hardware.insert("slot2")
                run_for(printer, 120.)

                values = settings(printer, "slot1")
                # The slot still parks after a home that misses.
                self.assert_hub_run(hub_run(printer, "slot1"), [
                    (HUB_REACH, READ_SPEED, values["hub_accel"]),
                    (-values["park_length"], values["park_speed"], values["park_accel"])])
                self.assertEqual(homes_reached(printer), [False])
                self.assertEqual(printer.variables()["slot1"], -1)
                self.assertIn(MISSED % ("1B",), printer.responses.errors)
                # The run stops there, and slot 1C stays grabbed at its inlet.
                self.assertEqual([move.distance for move in moves(printer, "slot2")], [GRAB])
                self.assertEqual(printer.variables()["slot2"], 3)
                self.assertFalse(printer.status("vo_box_motion")["busy"])
                self.assertFalse(printer.is_shutdown())

    def test_start_up_tag_read_leaves_out_slots_whose_last_reads_found_no_tag(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup(
                    boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot=EMPTY_SLOT, current_tool=-1,
                    inlets=frozenset()), variables={"auto_init_detect": 1, "vo_box_tagless_reads": {1: 2}},
                    filament_detected=False)
                # The stand-in tag reader isn't one vo_box_rfid follows, as a reader on the Valve Oil Box firmware is.
                rfid = printer.lookup_object("vo_box_rfid")
                rfid._followed = lambda slot: True
                hardware = printer.vendor.hardware
                for slot in ("slot0", "slot1", "slot3"):
                    hardware.place(slot, INSERT_TIP)
                # QIDI's INIT_GLOBALS sends INIT_RFID_READ 5 s after Klipper is ready, before a test can put
                # filament in, so the test sends it as that macro does. A running install's marker skips it.
                skipped, rfid.start_up_read_skipped = rfid.start_up_read_skipped, lambda: True
                printer.command("INIT_RFID_READ")
                self.assertEqual(printer.vendor.rfid_reads, [])
                self.assertIn("start-up Box tag read is skipped", printer.responses.lines[-1])
                rfid.start_up_read_skipped = skipped
                printer.command("INIT_RFID_READ")

                self.assertEqual(printer.vendor.rfid_reads, ["slot0", "slot3"])
                self.assertEqual(moves(printer, "slot1"), [])
                for slot in ("slot0", "slot3"):
                    # Nothing grabbed first: the filament was in the slot before Klipper started.
                    self.assert_hub_run(hub_run(printer, slot, grabbed=False), expected_hub_run(printer, slot))
                    self.assertEqual(printer.variables()[slot], 1)
                lines = "\n".join(printer.responses.lines)
                self.assertIn("The start-up Box tag read leaves out 1B.", lines)
                self.assertIn("The start-up Box tag read finished", lines)
                self.assertEqual(printer.lookup_object("multi_color_controller").rfid_reads, 0)
                self.assertFalse(rfid.init_read)
                checks.assert_no_errors(self, printer)

    def test_shutdown_drops_a_queued_grab_or_run_to_the_hub(self):
        for printer_id in PRINTERS:
            for when in ("before the grabs", "during the first run to the hub"):
                with self.subTest(printer=printer_id, when=when):
                    printer = build(printer_id, {"auto_read_rfid": 1})
                    hardware = printer.vendor.hardware
                    inserts = printer.lookup_object("vo_box_motion").inserts
                    reactor = printer.reactor
                    waiting = []

                    def shut_down(eventtime):
                        # Once slot 1B runs to the hub with slot 1C waiting its turn.
                        if inserts.running is None:
                            return eventtime + .1
                        waiting.extend(inserts.hub_runs)
                        printer.invoke_shutdown("Lost communication with MCU 'mcu'")
                        return reactor.NEVER
                    hardware.insert("slot1")
                    hardware.insert("slot2")
                    if when == "before the grabs":
                        printer.invoke_shutdown("Lost communication with MCU 'mcu'")
                    else:
                        reactor.register_timer(shut_down, reactor.NOW)
                    run_for(printer, 120.)

                    if when == "before the grabs":
                        self.assertEqual((moves(printer, "slot1"), moves(printer, "slot2")), ([], []))
                    else:
                        self.assertEqual(waiting, [2])
                        self.assertEqual([move.distance for move in moves(printer, "slot2")], [GRAB])
                        self.assertEqual(hub_run(printer, "slot1")[0][0], HUB_REACH)
                        self.assertEqual(len(hub_run(printer, "slot1")), 1)
                    # Both stay saved at the inlet, which is where a restart finds them.
                    self.assertEqual((printer.variables()["slot1"], printer.variables()["slot2"]), (3, 3))
                    self.assertEqual((inserts.hub_runs, inserts.idle_inserts, inserts.running), ([], set(), None))

    def test_qidis_box_code_takes_the_slot_state_loads_unloads_and_ejects_leave(self):
        """After an uninstall QIDI's Box code finds the state its own flow would have saved (design D9), starts with
        it, and carries on. It unloads a slot Valve Oil loaded, loads one Valve Oil unloaded, and leaves one Valve Oil
        ejected empty."""
        saved_names = ("slot0", "slot1", "last_load_slot", "slot_sync", "value_t0", "extrude_state")
        parked = dict(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot=EMPTY_SLOT, hub=None,
                      inlets=frozenset({"slot0", "slot1"}))
        in_toolhead = dict(parked, loaded_slot="slot0", hub="loaded", current_tool=0)
        ejected = dict(parked, inlets=frozenset({"slot1"}))
        cases = {"LOAD_FILAMENT_CONTROL SLOT=0": (parked, in_toolhead),
                 "UNLOAD_FILAMENT_CONTROL SLOT=0": (in_toolhead, parked),
                 "EJECT_FILAMENT_CONTROL SLOT=0": (in_toolhead, ejected)}
        for printer_id in PRINTERS:
            for command, (before, after) in cases.items():
                with self.subTest(printer=printer_id, command=command):
                    def at_toolhead(setup):
                        return setup["loaded_slot"] == "slot0"
                    printer = FlowPrinter(printer_id, box=BoxSetup(**before), variables={"slot0": 1, "slot1": 1},
                                          filament_detected=at_toolhead(before))
                    printer.idle()
                    start = printer.root / "before.cfg"
                    saved = printer.config_root / "saved_variables.cfg"
                    shutil.copyfile(saved, start)
                    printer.command(command)
                    checks.assert_no_errors(self, printer)
                    left = {name: printer.variables().get(name) for name in saved_names}

                    # QIDI's own flow from the same start saves the same.
                    qidi = uninstalled_printer(printer_id, BoxSetup(**before), start, at_toolhead(before))
                    qidi.idle()
                    qidi.command(command)
                    assert_no_stock_errors(self, qidi)
                    self.assertEqual(left, {name: qidi.variables().get(name) for name in saved_names})

                    # QIDI's code starts with what Valve Oil left, and the filament where it is.
                    setup = dataclasses.replace(printer.box_setup, **after)
                    stock = uninstalled_printer(printer_id, setup, saved, at_toolhead(after))
                    self.assertFalse([name for name in stock.objects if name.startswith("vo_")])
                    run_for(stock, 10.)
                    stock.idle()
                    self.assertEqual({name: stock.variables().get(name) for name in saved_names}, left)
                    if command.startswith("LOAD"):
                        stock.command("UNLOAD_FILAMENT_CONTROL SLOT=0")
                        self.assertEqual(stock.variables()["last_load_slot"], EMPTY_SLOT)
                        self.assertIsNone(stock.vendor.hub_slot)
                    elif command.startswith("UNLOAD"):
                        stock.command("LOAD_FILAMENT_CONTROL SLOT=0")
                        self.assertEqual(stock.variables()["last_load_slot"], "slot0")
                        self.assertEqual(stock.vendor.hub_slot, "slot0")
                    else:
                        stock.command("RELOAD_ALL")
                        self.assertEqual(stock.vendor.slot_loads, [])
                        self.assertEqual((stock.variables()["slot0"], stock.variables()["slot1"]), (0, 1))
                    assert_no_stock_errors(self, stock)

    def test_qidis_box_code_takes_the_slot_state_inserts_leave(self):
        """Slots saved as QIDI saves them (design D9): 1 parked behind the hub, -1 failed, 3 at the inlet, 0 empty.
        After an uninstall QIDI's RELOAD_ALL runs the failed and grabbed slots to the hub and leaves the parked and
        empty ones alone."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = build(printer_id, {"auto_read_rfid": 1})
                hardware = printer.vendor.hardware
                hardware.insert("slot0")
                # Slot 1B's filament snags short of the hub, which stops the runs, so 1C stays grabbed.
                hardware.place("slot1", INSERT_TIP, jam=100.)
                printer.vendor.insert("slot1")
                hardware.insert("slot2")
                # Slot 1D's filament is pulled back out at once.
                hardware.insert("slot3")
                hardware.remove("slot3")
                run_for(printer, 2 * (READ_TIME + 30.) + 60.)
                states = {slot: printer.variables().get(slot) for slot in ("slot0", "slot1", "slot2", "slot3")}
                self.assertEqual(states, {"slot0": 1, "slot1": -1, "slot2": 3, "slot3": 0})
                setup = printer.box_setup
                saved = printer.config_root / "saved_variables.cfg"

                stock = uninstalled_printer(printer_id, setup, saved)
                self.assertFalse([name for name in stock.objects if name.startswith("vo_")])
                run_for(stock, 10.)
                stock.idle()
                stock.command("RELOAD_ALL")
                self.assertEqual(stock.vendor.slot_loads, [("slot1", False), ("slot2", False)])
                self.assertEqual((stock.variables()["slot0"], stock.variables()["slot3"]), (1, 0))
                self.assertFalse(stock.is_shutdown(), stock.shutdown_message)
                checks.assert_no_errors(self, stock)

