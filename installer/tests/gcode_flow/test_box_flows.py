"""Box loads, unloads, and ejects from the console, Valve Oil UI, or the touchscreen between prints, and a flow's
pause, stop, and retry, through Valve Oil's own flows (box_motion.FlowEngine, box_motion_load.LoadFlows) on the Box
hardware model (box_hardware.py)."""
from __future__ import annotations

import unittest

from installer.tests.gcode_flow import checks, slicer
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import EMPTY_SLOT, BoxSetup

PRINTERS = (*FIRMWARE, "q2")
LOADED = dict(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot0", current_tool=0)
CHUTE_WIPES = ("DROP_TRASH", "WIPE_NOZZLE_DROP")
# How far an unload between prints drops the bed, mm, unless Z's travel ends sooner.
UNLOAD_DROP = 10.
# QIDI's stock max_velocity on each printer's firmware, mm/s: the fastest QIDI moves the toolhead.
QIDI_MAX_VELOCITY = {"max4": 800., "plus5": 600., "smart5": 400., "q2": 600.}


def part_fan_at_wipes(printer, before):
    """The part fan's speed when each chute wipe in the trace starts its own commands, and its speed at the end,
    starting from BEFORE. The trace has a command before what it runs; a wipe's own commands start after the fan
    commands Valve Oil runs ahead of them."""
    trace = printer.trace
    fan = printer.lookup_object("fan_generic cooling_fan")
    index = {id(command): i for i, command in enumerate(trace)}
    # The fan's speed after each trace entry that changed it.
    after = {}
    for command, speed in fan.changes:
        if command is not None and id(command) in index:
            after[index[id(command)]] = speed

    def speed_before(position):
        speed = before
        for i in sorted(after):
            if i < position:
                speed = after[i]
        return speed

    at_wipes = []
    for i, command in enumerate(trace):
        if command.name not in CHUTE_WIPES:
            continue
        start = i + 1
        while start < len(trace) and trace[start].name == "SET_FAN_SPEED" \
                and "FAN=cooling_fan" in trace[start].line.split():
            start += 1
        at_wipes.append((command.name, speed_before(start)))
    return at_wipes, speed_before(len(trace))


def task(printer):
    """The running or paused Box flow, as clients read it."""
    return printer.status("vo_box_motion")["task"]


def part_fan(printer):
    return printer.status("fan_generic cooling_fan")["speed"]


def cool_nozzle(printer, below=170.):
    """Let the clock run until the nozzle is below BELOW and the part fan cooldown's next check has run."""
    give_up = printer.reactor.monotonic() + 900.
    while printer.status("extruder")["temperature"] >= below:
        assert printer.reactor.monotonic() < give_up, "the nozzle never cooled below %s" % below
        printer.reactor.advance(printer.reactor.monotonic() + 5.)
    printer.reactor.advance(printer.reactor.monotonic() + 2.)


class BoxFlowTests(checks.FlowTestCase):
    def printer(self, printer_id, box, **idle):
        printer = FlowPrinter(printer_id, box=box)
        printer.idle(**idle)
        printer.toolhead.extruder.heater.targets.clear()
        return printer

    def assert_parked_off(self, printer):
        """A flow that ends leaves the toolhead at the chute, on the Smart 5 straight forward of it, the heater off,
        and the extruder motor off."""
        self.assertTrue(checks.at_park(printer, printer.toolhead.commanded_pos[:2]), printer.toolhead.commanded_pos)
        self.assertEqual(printer.status("extruder")["target"], 0.)
        self.assertFalse(printer.status("stepper_enable")["steppers"]["extruder"])
        self.assertIsNone(task(printer)["flow_id"])

    def assert_paused_at(self, printer, step):
        flow = task(printer)
        self.assertEqual((flow["current_step"], flow["is_paused"]), (step, True))

    def assert_no_dwell_or_wipe(self, printer):
        """A cold flow has nothing to ooze, so it never wipes and doesn't wait once it has cut. Homing X and Y first
        lets their motors settle."""
        trace = [c for c in printer.trace]
        cuts = [i for i, c in enumerate(trace) if c.name == "CUT_FILAMENT_1"]
        self.assertEqual([c.line for c in trace if c.name in CHUTE_WIPES], [])
        homed = next((i for i, c in enumerate(trace) if i > cuts[-1] and c.name == "_VO_CUTTER_CUT"), 0) if cuts else 0
        self.assertEqual([c.line for c in trace[homed:] if c.name == "G4"], [])
        self.assertFalse(task(printer)["wipe_started"])

    def assert_bed_dropped_first(self, printer, at, drop):
        """The flow's first move drops the bed `drop` mm from `at`, and no later move goes back up."""
        moves = printer.toolhead.moves
        x, y, z = at
        self.assertEqual((moves[0].start[:3], moves[0].end[:3]), ((x, y, z), (x, y, z + drop)))
        self.assertEqual({round(move.end[2], 3) for move in moves}, {round(z + drop, 3)})

    def test_an_unload_between_prints_drops_the_bed_first(self):
        """Issue #565: after a failed print start the nozzle was down on the bed, and the unload homed X and Y and
        went to the cutter and the chute at that height, dragging the nozzle across the bed. An unload or eject that
        cuts or unloads first moves a homed Z below 10 mm to 10 mm, and leaves one at or above it. With Z not homed
        it drops the bed 10 mm from wherever it is and leaves Z not homed."""
        cases = {"z not homed": ("UNLOAD_FILAMENT_CONTROL SLOT=0", False, 2., UNLOAD_DROP),
                 "eject, z not homed": ("EJECT_FILAMENT_CONTROL SLOT=0", False, 2., UNLOAD_DROP),
                 "z homed, low": ("UNLOAD_FILAMENT_CONTROL SLOT=0", True, 2., 8.),
                 "eject, z homed, low": ("EJECT_FILAMENT_CONTROL SLOT=0", True, .2, 9.8),
                 "z homed at 10 mm": ("UNLOAD_FILAMENT_CONTROL SLOT=0", True, 10., 0.),
                 "z homed, high": ("UNLOAD_FILAMENT_CONTROL SLOT=0", True, 50., 0.)}
        for printer_id in PRINTERS:
            for case, (command, homed, z, drop) in cases.items():
                with self.subTest(printer=printer_id, case=case):
                    printer = self.printer(printer_id, BoxSetup(**LOADED), at=(150., 150., z), homed=homed)
                    printer.command(command)
                    checks.assert_no_errors(self, printer)
                    self.assert_parked_off(printer)
                    self.assertEqual(checks.cuts(printer), 1)
                    if drop:
                        self.assert_bed_dropped_first(printer, (150., 150., z), drop)
                    else:
                        self.assertEqual({move.end[2] for move in printer.toolhead.moves}, {z})
                    self.assertEqual("z" in printer.toolhead.homed, homed)

    def test_only_flows_that_cut_or_unload_drop_the_bed(self):
        """With Z not homed, a load that cuts and unloads another slot's filament first drops the bed like an unload. A
        load into an empty toolhead leaves the bed where it is, and so does an eject of a parked slot."""
        tools = {0: "slot0", 1: "slot1"}
        empty = dict(boxes=1, enable_box=1, tools=tools, loaded_slot=EMPTY_SLOT, hub=None)
        at = (150., 150., 20.)
        for printer_id in PRINTERS:
            for command, box, toolhead in (("LOAD_FILAMENT_CONTROL SLOT=1", dict(LOADED, tools=tools), True),
                                           ("LOAD_FILAMENT_CONTROL SLOT=1", empty, False),
                                           ("EJECT_FILAMENT_CONTROL SLOT=1", empty, False)):
                with self.subTest(printer=printer_id, command=command, loaded=toolhead):
                    printer = self.printer(printer_id, BoxSetup(**box), at=at, homed=False)
                    printer.set_filament_detected(toolhead)
                    printer.command(command)
                    checks.assert_no_errors(self, printer)
                    if toolhead:
                        self.assert_bed_dropped_first(printer, at, UNLOAD_DROP)
                    else:
                        self.assertEqual({move.end[2] for move in printer.toolhead.moves} - {at[2]}, set())
                    self.assertNotIn("z", printer.toolhead.homed)

    def test_a_heated_unload_heats_cuts_pulls_back_and_parks_with_the_heater_off(self):
        """With COLD=0 an unload (flow 3: BOX_HEAT, BOX_CUT, BOX_UNLOAD) heats to the top of the filament's
        range, cuts, pulls the filament back into the Box at the chute, and parks with the heater off, wiping first
        because it heated. Nothing may be pushed out of the nozzle anywhere. The wipe runs with the part fan at full
        so the hot nozzle's ooze sets on the wiper (Plus 5, 2026-11-25: with the fan off it oozed), and the fan stays
        at full after the flow until the nozzle is below 170 °C, then goes back to its earlier speed."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id, BoxSetup(**LOADED))
                printer.command("SET_FAN_SPEED FAN=cooling_fan SPEED=0.4")
                printer.trace.clear()
                printer.command("UNLOAD_FILAMENT_CONTROL SLOT=0 COLD=0")
                checks.assert_no_errors(self, printer)
                at_wipes, _ = part_fan_at_wipes(printer, 0.4)
                self.assertEqual(at_wipes, [("WIPE_NOZZLE_DROP", 1.)])
                self.assertEqual(part_fan(printer), 1.)
                cool_nozzle(printer)
                self.assertAlmostEqual(part_fan(printer), 0.4, places=2)
                self.assert_parked_off(printer)
                checks.assert_purges_only_at_the_chute(self, printer, 0, len(printer.toolhead.moves))
                checks.assert_rear_moves_around_the_chute(self, printer)
                self.assertEqual(checks.cuts(printer), 1)
                self.assertIn(240., printer.toolhead.extruder.heater.targets)
                self.assertIn("WIPE_NOZZLE_DROP", [c.name for c in printer.trace])
                self.assertEqual(printer.variables()["last_load_slot"], EMPTY_SLOT)
                self.assertIsNone(printer.vendor.hub_slot)
                self.assertFalse(printer.status("filament_switch_sensor filament_switch_sensor")["filament_detected"])
                self.assertIn("// Flow completed successfully.", printer.responses.lines)

    def test_a_cold_unload_cuts_and_pulls_back_without_heating(self):
        """Between prints a Box slot's unload runs with the nozzle cold, whether it asks with COLD=1 (Valve Oil UI,
        the VO screen) or doesn't say, as QIDI's touchscreen never does (Plus 5, 2026-11-25: its unloads heated to
        280 °C). The cutter cuts cold filament above the hotend, and its pull-back passes Klipper's
        cold-extrusion check only while Valve Oil allows retracts. A cold flow doesn't dwell or wipe. Afterwards the printer has to
        be as before: a cold retract refused again, and M109, which the flow skipped, heating again."""
        for printer_id in PRINTERS:
            for cold in (" COLD=1", ""):
                with self.subTest(printer=printer_id, command="UNLOAD_FILAMENT_CONTROL SLOT=0" + cold):
                    self.assert_cold_unload(printer_id, "UNLOAD_FILAMENT_CONTROL SLOT=0" + cold)

    def assert_cold_unload(self, printer_id, command):
        printer = self.printer(printer_id, BoxSetup(**LOADED))
        printer.command(command)
        checks.assert_no_errors(self, printer)
        self.assert_parked_off(printer)
        self.assertEqual([t for t in printer.toolhead.extruder.heater.targets if t > 0], [])
        self.assertEqual(checks.cuts(printer), 1)
        self.assert_no_dwell_or_wipe(printer)
        self.assertEqual(printer.variables()["last_load_slot"], EMPTY_SLOT)

        moves = len(printer.toolhead.moves)
        with self.assertRaisesRegex(printer.command_error, "Extrude below minimum temp"):
            printer.command("M83\nG1 E-4 F1800")
        self.assertEqual(len(printer.toolhead.moves), moves)
        printer.command("M109 S240")
        self.assertEqual(printer.status("extruder")["target"], 240.)
        self.assertGreaterEqual(printer.status("extruder")["temperature"], 239.)

    def test_a_retried_cold_unload_stays_cold(self):
        """A cold unload that stops, on caught filament or on a Box motor error raised out of the unload, pauses
        the flow. FLOW_RETRY heats a heated flow's nozzle before it reruns the step, but the operator chose to keep
        this one cold, so the retry has to stay cold. Cold retracts mustn't stay allowed
        through the pause."""
        faults = (("filament caught at the toolhead", dict(caught=True), "caught"),
                  ("a Box motor error in the unload",
                   dict(unload_error="Error during homing b_endstop: Communication timeout during homing"),
                   "unload_error"))
        for printer_id in PRINTERS:
            for name, fault, cleared in faults:
                with self.subTest(printer=printer_id, case=name):
                    printer = self.printer(printer_id, BoxSetup(**fault, **LOADED))
                    with self.assertRaises(printer.command_error):
                        printer.command("UNLOAD_FILAMENT_CONTROL SLOT=0 COLD=1")
                    self.assert_paused_at(printer, "BOX_UNLOAD")
                    with self.assertRaisesRegex(printer.command_error, "Extrude below minimum temp"):
                        printer.command("M83\nG1 E-4 F1800")

                    setattr(printer.vendor, cleared, None)
                    printer.responses.lines.clear()
                    printer.command("FLOW_RETRY")
                    checks.assert_no_errors(self, printer)
                    self.assert_parked_off(printer)
                    self.assertEqual([t for t in printer.toolhead.extruder.heater.targets if t > 0], [])
                    self.assert_no_dwell_or_wipe(printer)
                    self.assertEqual(printer.variables()["last_load_slot"], EMPTY_SLOT)

    def test_an_external_spool_unload_after_a_print_stays_cold_and_off_the_part(self):
        """After a print, with the part cooling on the plate, the external spool's unload heated the nozzle and
        homed Z onto the part (Max 4 operator report, 2026-12-08). PRINT_END turns the motors off, and QIDI's
        external heat step sends a bare G28 O, which homed Z by probing the middle of the bed. The unload has to
        run cold like a Box slot's, whether it asks with COLD=1 or doesn't say, and home only X and Y, leaving Z
        not homed after the unload's 10 mm bed drop, even when COLD=0 heats it."""
        for printer_id in PRINTERS:
            for cold in (" COLD=1", "", " COLD=0"):
                with self.subTest(printer=printer_id, command="UNLOAD_FILAMENT_CONTROL SLOT=16" + cold):
                    box = BoxSetup(boxes=1, enable_box=0, tools={0: "slot0"}, loaded_slot=EMPTY_SLOT, hub=None)
                    printer = self.printer(printer_id, box, at=(150., 150., 205.), homed=False)
                    printer.command("UNLOAD_FILAMENT_CONTROL SLOT=16" + cold)
                    checks.assert_no_errors(self, printer)
                    self.assert_parked_off(printer)
                    heated = [t for t in printer.toolhead.extruder.heater.targets if t > 0]
                    self.assertEqual(set(heated), {240.} if cold == " COLD=0" else set())
                    if cold == " COLD=0":
                        self.assertIn("WIPE_NOZZLE_DROP", [c.name for c in printer.trace])
                    else:
                        self.assert_no_dwell_or_wipe(printer)
                    self.assertEqual(checks.cuts(printer), 1)
                    self.assertEqual([c.line for c in printer.trace
                                      if c.name.upper().startswith("G28") and "Z" in c.line.upper().split()[1:]],
                                     [])
                    # Klipper's Z stays where print end left it, or as near as leaves room for the drop.
                    z_max = printer.status("toolhead")["axis_maximum"].z
                    self.assert_bed_dropped_first(printer, (150., 150., min(205., z_max - UNLOAD_DROP)), UNLOAD_DROP)
                    self.assertFalse(
                        printer.status("filament_switch_sensor filament_switch_sensor")["filament_detected"])

    def test_m603_after_a_print_is_valve_oils_cold_unload(self):
        """QIDI's M603 heated the nozzle to 250 °C before it cut, and on the Q2 it started with a
        full home that probed Z at the bed's centre, onto a part still on the plate. After a print, with Z not homed
        and the nozzle cold, M603 has to unload the Box slot's or the external spool's filament as Valve Oil's own
        Unload does (UNLOAD_FILAMENT_CONTROL SLOT=16 COLD=1 from Valve Oil UI and the VO screen), move for move:
        no heating, no Z home, the bed dropped first, the filament cut and pulled back, and the toolhead parked at
        the chute within the printer's rear limits."""
        external = dict(boxes=1, enable_box=0, tools={0: "slot0"}, loaded_slot=EMPTY_SLOT, hub=None)
        at = (150., 150., 100.)
        for printer_id in PRINTERS:
            for filament, box in (("Box slot", LOADED), ("external spool", external)):
                with self.subTest(printer=printer_id, filament=filament):
                    runs = {}
                    for command in ("M603", "UNLOAD_FILAMENT_CONTROL SLOT=16 COLD=1"):
                        printer = self.printer(printer_id, BoxSetup(**box), at=at, homed=False)
                        if box is external:
                            printer.set_filament_detected(True)
                        printer.command(command)
                        checks.assert_no_errors(self, printer)
                        runs[command] = printer
                    printer = runs["M603"]
                    moves = [(move.start, move.end, move.speed) for move in printer.toolhead.moves]
                    self.assertEqual(moves, [(move.start, move.end, move.speed) for move in
                                             runs["UNLOAD_FILAMENT_CONTROL SLOT=16 COLD=1"].toolhead.moves])

                    self.assertEqual([t for t in printer.toolhead.extruder.heater.targets if t > 0], [])
                    self.assert_no_dwell_or_wipe(printer)
                    self.assertEqual([c.line for c in printer.trace
                                      if c.name.upper().startswith("G28") and "Z" in c.line.upper().split()[1:]], [])
                    self.assertNotIn("z", printer.toolhead.homed)
                    self.assert_bed_dropped_first(printer, at, UNLOAD_DROP)
                    self.assertEqual(checks.cuts(printer), 1)
                    self.assertLess(sum(move.end[3] - move.start[3] for move in printer.toolhead.moves), 0.)
                    self.assertFalse(
                        printer.status("filament_switch_sensor filament_switch_sensor")["filament_detected"])
                    self.assertEqual(printer.variables()["last_load_slot"], EMPTY_SLOT)
                    self.assert_parked_off(printer)
                    checks.assert_rear_moves_around_the_chute(self, printer)
                    self.assertLessEqual(max(move.speed for move in printer.toolhead.moves),
                                         QIDI_MAX_VELOCITY[printer_id])

    def test_an_unload_between_prints_goes_straight_to_the_cutter(self):
        """QIDI's heat steps send MOVE_TO_TRASH before they heat, so ooze drops into the chute. Between prints the
        unload heats nothing, and with X and Y not homed it homed, went to the chute, then to the cutter, then back
        to the chute (2026-12-11 report). A cold unload or eject drops the bed first, homes X and Y if they need it,
        and goes diagonally to the cutter at the printer's top speed with no move to the chute before the cut. It
        still parks at the chute afterwards, within the printer's rear limits. With COLD=0 the unload heats, and
        goes to the chute first as QIDI's does."""
        external = dict(boxes=1, enable_box=0, tools={0: "slot0"}, loaded_slot=EMPTY_SLOT, hub=None)
        cases = {"M603, Box slot": ("M603", LOADED, True),
                 "M603, external spool": ("M603", external, True),
                 "Box slot unload": ("UNLOAD_FILAMENT_CONTROL SLOT=0", LOADED, True),
                 "Box slot eject": ("EJECT_FILAMENT_CONTROL SLOT=0", LOADED, True),
                 "external spool unload": ("UNLOAD_FILAMENT_CONTROL SLOT=16", external, True),
                 "heated Box slot unload": ("UNLOAD_FILAMENT_CONTROL SLOT=0 COLD=0", LOADED, False),
                 "heated external spool unload": ("UNLOAD_FILAMENT_CONTROL SLOT=16 COLD=0", external, False)}
        at = (150., 150., 5.)
        for printer_id in PRINTERS:
            for case, (command, box, cold) in cases.items():
                for homed in (False, True):
                    with self.subTest(printer=printer_id, case=case, homed=homed):
                        printer = self.printer(printer_id, BoxSetup(**box), at=at, homed=homed)
                        if box is external:
                            printer.set_filament_detected(True)
                        printer.command(command)
                        checks.assert_no_errors(self, printer)
                        self.assert_parked_off(printer)
                        checks.assert_rear_moves_around_the_chute(self, printer)
                        self.assertEqual(checks.cuts(printer), 1)

                        moves = printer.toolhead.moves
                        self.assertEqual(moves[0].start[:3], at)
                        self.assertEqual(moves[0].end[:3], (at[0], at[1], at[2] + (5. if homed else UNLOAD_DROP)))
                        travel = [move for move in moves[1:] if move.start[:2] != move.end[:2]
                                  and not any(line.startswith("_VO_HOME_") for line in move.stack)]
                        first = " > ".join(travel[0].stack)
                        if cold:
                            self.assert_no_dwell_or_wipe(printer)
                        else:
                            self.assertIn("MOVE_TO_TRASH > _VO_CHUTE_MOVES", first)
                            self.assertNotIn("CUT_FILAMENT_1", first)
                            continue
                        data = printer.lookup_object("gcode_macro _vo_printer").variables
                        approach = (float(data["cutter_approach_x"]), float(data["cutter_approach_y"]))
                        self.assertIn("_VO_CUTTER_STRIKE_MOTION", first)
                        self.assertEqual((travel[0].end[:2], travel[0].speed),
                                         (approach, printer.toolhead.max_velocity))
                        if homed:
                            self.assertEqual(travel[0].start[:2], at[:2])
                        cut = next(i for i, move in enumerate(moves)
                                   if any(line.startswith("_VO_CUTTER_STRIKE") for line in move.stack))
                        self.assertEqual([" > ".join(move.stack) for move in moves[:cut]
                                          if any(line.startswith("MOVE_TO_TRASH") for line in move.stack)], [])

    def test_a_cold_unload_is_refused_while_a_print_is_paused(self):
        """COLD=1 is for a printer between prints: it skips the flow's heating and lets cold pull-backs through. A
        paused print, where the operator is at the printer and an Unload is a button away, holds its filament and
        temperature for RESUME, so a cold unload is refused before anything moves, heats, or cuts. (A running
        print's refusal is test_cold_retracts.py's: here a console command can't arrive while QIDI's print loop
        runs.)"""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup(**LOADED))
                printer.start_print(slicer.print_with_pause("orca", printer_id).text)
                self.assertEqual(printer.status("print_stats")["state"], "paused")
                moves, targets = len(printer.toolhead.moves), list(printer.toolhead.extruder.heater.targets)
                printer.trace.clear()
                with self.assertRaises(printer.command_error):
                    printer.command("UNLOAD_FILAMENT_CONTROL SLOT=0 COLD=1")
                self.assertEqual(len(printer.toolhead.moves), moves)
                self.assertEqual(printer.toolhead.extruder.heater.targets, targets)
                self.assertEqual([c.name for c in printer.trace], ["UNLOAD_FILAMENT_CONTROL"])
                self.assertIsNone(task(printer)["flow_id"])
                self.assertEqual(printer.variables()["last_load_slot"], "slot0")
                self.assertEqual(printer.status("print_stats")["state"], "paused")

    def test_a_finished_flow_leaves_the_smart5_straight_forward_of_its_chute(self):
        """On the Smart 5 a home after an unload had left the toolhead in the chute moved X first and hit the rear
        window around the chute (operator report). A load, unload, or eject that finishes between prints now ends
        with the toolhead come straight forward along Y, keeping the chute's X, to Y169, which clears the window
        (operator). The other printers stay at the chute, and a flow that pauses stays where it stopped."""
        empty = dict(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot=EMPTY_SLOT)
        cases = {"cold unload": ("UNLOAD_FILAMENT_CONTROL SLOT=0", LOADED, True),
                 "heated unload": ("UNLOAD_FILAMENT_CONTROL SLOT=0 COLD=0", LOADED, True),
                 "eject": ("EJECT_FILAMENT_CONTROL SLOT=0", LOADED, True),
                 "load": ("LOAD_FILAMENT_CONTROL SLOT=0", empty, False),
                 "M603": ("M603", LOADED, True)}
        for printer_id in PRINTERS:
            for case, (command, box, detected) in cases.items():
                with self.subTest(printer=printer_id, case=case):
                    printer = self.printer(printer_id, BoxSetup(**box))
                    printer.set_filament_detected(detected)
                    printer.command(command)
                    checks.assert_no_errors(self, printer)
                    x, y = checks.chute(printer)
                    last = printer.toolhead.moves[-1]
                    if printer_id == "smart5":
                        self.assertEqual((last.start[:2], last.end[:2]), ((x, y), (x, 169.)))
                    else:
                        self.assertEqual(last.end[:2], (x, y))
                    self.assert_parked_off(printer)
                    checks.assert_rear_moves_around_the_chute(self, printer)
        printer = self.printer("smart5", BoxSetup(caught=True, **LOADED))
        with self.assertRaises(printer.command_error):
            printer.command("UNLOAD_FILAMENT_CONTROL SLOT=0 COLD=0")
        self.assertTrue(checks.at_chute(printer, printer.toolhead.commanded_pos[:2]))

    def test_a_flow_after_relative_positioning_still_parks(self):
        """QIDI's MOVE_TO_TRASH sets no G90, so relative positioning left over from a script that stopped before its
        G90 sent every Box flow's moves off the bed with "Move out of range" until Klipper restarted. Valve Oil
        switches to absolute positioning for flows outside a print."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id, BoxSetup(**LOADED))
                printer.command("G91")
                printer.command("UNLOAD_FILAMENT_CONTROL SLOT=0")
                checks.assert_no_errors(self, printer)
                self.assert_parked_off(printer)

    def test_filament_caught_at_the_toolhead_stops_the_unload_and_flow_stop_turns_the_heater_off(self):
        """Issue #348: QIDI's unload keeps pulling filament the toolhead holds, about 450 mm over a minute and a half,
        before QDE_004_008. Valve Oil stops it at the end of its pull, frees the slot's motor, and pauses the flow
        saying what's wrong. FLOW_STOP from the console then has to clear the flow and turn the
        heater off: QIDI's stop takes the G-code lock the console command already holds, which hung Klipper
        (2026-10-31)."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id, BoxSetup(caught=True, **LOADED))
                with self.assertRaisesRegex(printer.command_error, "Something is holding the filament"):
                    printer.command("UNLOAD_FILAMENT_CONTROL SLOT=0 COLD=0")
                extruder = printer.vendor.hardware.extruder
                limit = printer.lookup_object("vo_box_motion").values(0)["unload_extruder_length"] + 50.
                self.assertAlmostEqual(extruder.travel(printer.reactor.monotonic()), -limit, delta=.01)
                # Stopped before the Box pulled, which starts only once the toolhead sensor clears, so the filament is
                # still at the hub.
                self.assertEqual(printer.vendor.hub_slot, "slot0")
                self.assert_paused_at(printer, "BOX_UNLOAD")
                stepper = printer.vendor.steppers["slot0"]
                self.assertFalse(printer.lookup_object("vo_box_motion").motion.geared(0) or stepper.enabled)
                self.assertEqual(printer.status("extruder")["target"], 240.)

                printer.command("FLOW_STOP")
                self.assertIsNone(task(printer)["flow_id"])
                self.assertEqual(printer.status("extruder")["target"], 0.)
                self.assertIn("// Box flow stopped. Nozzle heater off.", printer.responses.lines)
                printer.command("M400")
                self.assertFalse(printer.is_shutdown())

    def test_flow_retry_finishes_an_unload_once_the_filament_is_free(self):
        """After the operator frees caught filament, FLOW_RETRY of a heated unload heats to the flow's temperature
        again and reruns the paused unload, which then finishes as an unload does."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id, BoxSetup(caught=True, **LOADED))
                with self.assertRaises(printer.command_error):
                    printer.command("UNLOAD_FILAMENT_CONTROL SLOT=0 COLD=0")
                printer.vendor.caught = False
                printer.responses.lines.clear()
                printer.command("FLOW_RETRY")
                checks.assert_no_errors(self, printer)
                self.assert_parked_off(printer)
                self.assertEqual(printer.variables()["last_load_slot"], EMPTY_SLOT)

    def test_an_eject_of_a_parked_slot_leaves_the_toolhead_alone(self):
        """Ejecting a slot whose filament stops at the Box (flow 4) only pulls the slot back until its inlet clears.
        QIDI's homed X and Y and parked at the chute for it (runtime, 2026-10-28, two USB Boxes)."""
        for printer_id in PRINTERS:
            for homed in (False, True):
                with self.subTest(printer=printer_id, homed=homed):
                    printer = self.printer(printer_id, BoxSetup(boxes=1, enable_box=1,
                                                                tools={0: "slot0", 1: "slot1"},
                                                                loaded_slot=EMPTY_SLOT, hub=None), homed=homed)
                    printer.set_filament_detected(False)
                    before = set(printer.toolhead.homed)
                    printer.trace.clear()
                    printer.command("EJECT_FILAMENT_CONTROL SLOT=1")
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.toolhead.moves, [])
                    self.assertEqual(set(printer.toolhead.homed), before)
                    self.assertEqual([t for t in printer.toolhead.extruder.heater.targets if t > 0], [])
                    self.assertEqual(checks.cuts(printer), 0)
                    self.assert_no_dwell_or_wipe(printer)
                    self.assertNotIn("slot1", printer.vendor.inlets)
                    self.assertIn("slot0", printer.vendor.inlets)
                    self.assertEqual(printer.status("extruder")["target"], 0.)
                    self.assertIsNone(task(printer)["flow_id"])

    def test_an_eject_of_the_loaded_slot_unloads_it_first(self):
        """Ejecting the loaded slot with filament at the toolhead (flow 5) cuts, unloads, and then pulls the slot
        back out of the Box, parking with the heater off. Between prints it runs cold, with no dwell or wipe, unless
        it says COLD=0."""
        for printer_id in PRINTERS:
            for cold in ("", " COLD=1", " COLD=0"):
                with self.subTest(printer=printer_id, command="EJECT_FILAMENT_CONTROL SLOT=0" + cold):
                    printer = self.printer(printer_id, BoxSetup(**LOADED))
                    printer.trace.clear()
                    printer.command("EJECT_FILAMENT_CONTROL SLOT=0" + cold)
                    checks.assert_no_errors(self, printer)
                    self.assert_parked_off(printer)
                    heated = {t for t in printer.toolhead.extruder.heater.targets if t > 0}
                    if cold == " COLD=0":
                        self.assertEqual(heated, {240.})
                        self.assertIn("WIPE_NOZZLE_DROP", [c.name for c in printer.trace])
                    else:
                        self.assertEqual(heated, set())
                        self.assert_no_dwell_or_wipe(printer)
                    checks.assert_purges_only_at_the_chute(self, printer, 0, len(printer.toolhead.moves))
                    self.assertEqual(checks.cuts(printer), 1)
                    self.assertNotIn("slot0", printer.vendor.inlets)
                    self.assertEqual(printer.variables()["last_load_slot"], EMPTY_SLOT)

    def test_a_load_purges_and_wipes_at_the_chute_and_parks_with_the_heater_off(self):
        """A Box load heats at the chute, pulls the slot's filament to the toolhead, extrudes until the load
        cell feels it, then its wipe (BOX_WIPE) pushes 100 mm through at the chute and drops the waste. Loading over
        another slot's filament (flow 2) cuts and unloads that first. Every gram has to go into the chute. From the
        wipe on the part fan runs at full, so the hot nozzle's ooze sets on the wiper (Plus 5, 2026-11-25: with the
        fan off it oozed), until the flow ends and the nozzle is below 170 °C, then goes back to its earlier
        speed."""
        cases = (
            ("into an empty toolhead", BoxSetup(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"},
                                                loaded_slot=EMPTY_SLOT, hub=None), False, 0),
            ("over another slot", BoxSetup(**dict(LOADED, tools={0: "slot0", 1: "slot1"})), True, 1),
        )
        for printer_id in PRINTERS:
            for name, box, toolhead, cuts in cases:
                with self.subTest(printer=printer_id, case=name):
                    printer = self.printer(printer_id, box)
                    printer.set_filament_detected(toolhead)
                    printer.trace.clear()
                    printer.command("LOAD_FILAMENT_CONTROL SLOT=1")
                    checks.assert_no_errors(self, printer)
                    at_wipes, _ = part_fan_at_wipes(printer, 0.)
                    self.assertTrue(at_wipes)
                    self.assertEqual({speed for _, speed in at_wipes}, {1.})
                    self.assertEqual(part_fan(printer), 1.)
                    cool_nozzle(printer)
                    self.assertEqual(part_fan(printer), 0.)
                    self.assert_parked_off(printer)
                    checks.assert_purges_only_at_the_chute(self, printer, 0, len(printer.toolhead.moves))
                    checks.assert_rear_moves_around_the_chute(self, printer)
                    self.assertEqual(checks.cuts(printer), cuts)
                    self.assertEqual(printer.variables()["last_load_slot"], "slot1")
                    self.assertEqual(printer.variables()["slot_sync"], "slot1")

    def test_the_part_fan_cooldown_after_a_load_holds_nothing_up(self):
        """The fan keeps cooling the nozzle after a load on a timer, so the operator can unload, heat, or start a
        print at once (user, 2026-11-25). An unload during it runs straight away and leaves the fan cooling; heating
        the nozzle puts the fan back; a speed set by anything else stays."""
        box = BoxSetup(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot=EMPTY_SLOT, hub=None)
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id, then="unload"):
                printer = self.printer(printer_id, box)
                printer.set_filament_detected(False)
                printer.command("LOAD_FILAMENT_CONTROL SLOT=1")
                self.assertEqual(part_fan(printer), 1.)
                started, targets = printer.reactor.monotonic(), len(printer.toolhead.extruder.heater.targets)
                printer.command("UNLOAD_FILAMENT_CONTROL SLOT=1")
                checks.assert_no_errors(self, printer)
                self.assert_parked_off(printer)
                self.assertEqual([t for t in printer.toolhead.extruder.heater.targets[targets:] if t > 0], [])
                self.assertLess(printer.reactor.monotonic() - started, 60.)
                temperature = printer.status("extruder")["temperature"]
                if printer_id in FIRMWARE:
                    self.assertGreaterEqual(temperature, 170.)
                # The Q2 loads cooler, so its unload ends below 170 °C, where the cooldown has already stopped.
                self.assertEqual(part_fan(printer), 1. if temperature >= 170. else 0.)
                cool_nozzle(printer)
                self.assertEqual(part_fan(printer), 0.)
            for then, script, speed in (("heat", "M104 S200", 0.), ("fan set", "M106 S128", 128 / 255.)):
                with self.subTest(printer=printer_id, then=then):
                    printer = self.printer(printer_id, box)
                    printer.set_filament_detected(False)
                    printer.command("LOAD_FILAMENT_CONTROL SLOT=1")
                    printer.command(script)
                    printer.reactor.advance(printer.reactor.monotonic() + 2.)
                    self.assertAlmostEqual(part_fan(printer), speed, places=2)
                    printer.command("M104 S0")
                    cool_nozzle(printer, below=50.)
                    self.assertAlmostEqual(part_fan(printer), speed, places=2)

    def test_the_part_fan_goes_back_to_its_speed_from_before_the_flow(self):
        """After a load of the external spool between prints the part fan stayed at full for hours, until the operator
        turned it off (Smart 5, 2026-12-11): QIDI's external wipe turns the fan to full before its WIPE_NOZZLE_DROP,
        and that full speed was what the fan went back to once the nozzle cooled. A Box slot's load turns the fan off
        before its wipe, so a fan the operator had on went off. Every Box flow puts the fan back to the speed it had
        when the flow started, whatever QIDI's own scripts set it to before the first wipe, keeping it at full until
        the nozzle is below 170 °C."""
        external = BoxSetup(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot0", hub=None,
                            inlets=frozenset({"slot0"}))
        empty = BoxSetup(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot=EMPTY_SLOT, hub=None)
        cases = {
            # name: (Box, filament at the toolhead, command, the flow waits for the external spool's filament)
            "external spool load": (external, False, "LOAD_FILAMENT_CONTROL SLOT=16", True),
            "external spool load over a Box slot": (BoxSetup(**LOADED), True, "LOAD_FILAMENT_CONTROL SLOT=16", True),
            "Box slot load": (empty, False, "LOAD_FILAMENT_CONTROL SLOT=1", False),
            "Box slot load over another slot": (BoxSetup(**dict(LOADED, tools={0: "slot0", 1: "slot1"})), True,
                                                "LOAD_FILAMENT_CONTROL SLOT=1", False),
            "heated unload": (BoxSetup(**LOADED), True, "UNLOAD_FILAMENT_CONTROL SLOT=0 COLD=0", False),
            "heated eject": (BoxSetup(**LOADED), True, "EJECT_FILAMENT_CONTROL SLOT=0 COLD=0", False),
            "heated external spool unload": (BoxSetup(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot=EMPTY_SLOT,
                                                      hub=None),
                                             True, "UNLOAD_FILAMENT_CONTROL SLOT=16 COLD=0", False),
        }
        for printer_id in PRINTERS:
            for name, (box, toolhead, command, feed) in cases.items():
                for before in (0., .4):
                    with self.subTest(printer=printer_id, case=name, fan=before):
                        printer = self.printer(printer_id, box)
                        printer.set_filament_detected(toolhead)
                        printer.command("SET_FAN_SPEED FAN=cooling_fan SPEED=%s" % (before,))
                        printer.trace.clear()
                        printer.command(command)
                        if feed:
                            printer.set_filament_detected(True)
                            printer.reactor.advance(printer.reactor.monotonic() + 6.)
                        checks.assert_no_errors(self, printer)
                        self.assertIsNone(task(printer)["flow_id"])
                        at_wipes, _ = part_fan_at_wipes(printer, before)
                        self.assertTrue(at_wipes)
                        self.assertEqual({speed for _, speed in at_wipes}, {1.})
                        hot = printer.status("extruder")["temperature"] >= 170.
                        self.assertAlmostEqual(part_fan(printer), 1. if hot else before, places=2)
                        cool_nozzle(printer, below=50.)
                        self.assertAlmostEqual(part_fan(printer), before, places=2)

    def test_a_wipe_on_its_own_puts_the_fan_back(self):
        """WIPE_NOZZLE_DROP or DROP_TRASH sent on their own between prints run with the part fan at full and put it back
        to its speed from before the wipe, at once with the nozzle cool and once it's below 170 °C with it hot."""
        for printer_id in PRINTERS:
            for wipe in CHUTE_WIPES:
                for nozzle in (100., 230.):
                    with self.subTest(printer=printer_id, wipe=wipe, nozzle=nozzle):
                        printer = self.printer(printer_id, BoxSetup(**LOADED))
                        printer.command("SET_FAN_SPEED FAN=cooling_fan SPEED=0.4")
                        printer.command("M109 S%g\nM104 S0" % (nozzle,))
                        printer.trace.clear()
                        printer.command(wipe)
                        checks.assert_no_errors(self, printer)
                        at_wipes, _ = part_fan_at_wipes(printer, .4)
                        self.assertEqual(at_wipes, [(wipe, 1.)])
                        hot = printer.status("extruder")["temperature"] >= 170.
                        self.assertEqual(hot, nozzle > 170.)
                        self.assertAlmostEqual(part_fan(printer), 1. if hot else .4, places=2)
                        cool_nozzle(printer, below=50.)
                        self.assertAlmostEqual(part_fan(printer), .4, places=2)

    def test_a_load_from_an_empty_slot_stops_and_flow_stop_turns_the_heater_off(self):
        """A load of a slot with nothing at its inlet stops with QDE_004_005 after the nozzle has heated, and nothing
        on the touchscreen or in Fluidd offered a way on (2026-10-31). FLOW_STOP has to end it with the heater off."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                box = BoxSetup(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot=EMPTY_SLOT,
                               hub=None, inlets=frozenset({"slot0"}))
                printer = self.printer(printer_id, box)
                printer.set_filament_detected(False)
                printer.command("LOAD_FILAMENT_CONTROL SLOT=1")
                self.assert_paused_at(printer, "BOX_LOAD")
                self.assertEqual(printer.status("extruder")["target"], 240.)
                printer.command("FLOW_STOP")
                self.assertEqual(printer.status("extruder")["target"], 0.)
                self.assertIsNone(task(printer)["flow_id"])
                checks.assert_no_errors(self, printer, codes=("QDE_004_005",))
                self.assertFalse(printer.is_shutdown())

    def test_use_qidi_box_off_refuses_a_box_load_and_still_unloads_and_ejects(self):
        """QIDI's LOAD_FILAMENT_CONTROL of a Box slot ignores enable_box. With the Box's tube taken off for the external
        spool and Use QIDI Box off, a Load on Fluidd's Box card heated to 275 °C and fed 1D out of the hub into the
        printer until the operator's emergency stop (operator klippy.log, Plus 5, 2026-12-09). Off, a Box slot's load
        moves and heats nothing and says to turn the Box on; a slot loaded before the switch went off still unloads,
        and an eject still runs."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id, case="load"):
                box = BoxSetup(boxes=1, enable_box=0, tools={0: "slot0", 1: "slot1"}, loaded_slot=EMPTY_SLOT,
                               hub=None)
                printer = self.printer(printer_id, box)
                printer.set_filament_detected(False)
                printer.trace.clear()
                with self.assertRaisesRegex(printer.command_error, "Box load of 1B not run: Use QIDI Box is off"):
                    printer.command("LOAD_FILAMENT_CONTROL SLOT=1")
                self.assertEqual(printer.toolhead.moves, [])
                self.assertEqual(printer.toolhead.extruder.heater.targets, [])
                self.assertIsNone(task(printer)["flow_id"])
                self.assertNotEqual(printer.variables()["last_load_slot"], "slot1")
            with self.subTest(printer=printer_id, case="unload"):
                printer = self.printer(printer_id, BoxSetup(**dict(LOADED, enable_box=0)))
                printer.command("UNLOAD_FILAMENT_CONTROL SLOT=0")
                checks.assert_no_errors(self, printer)
                self.assert_parked_off(printer)
                self.assertEqual(checks.cuts(printer), 1)
                self.assertFalse(printer.status("filament_switch_sensor filament_switch_sensor")["filament_detected"])
            with self.subTest(printer=printer_id, case="eject"):
                box = BoxSetup(boxes=1, enable_box=0, tools={0: "slot0", 1: "slot1"}, loaded_slot=EMPTY_SLOT,
                               hub=None)
                printer = self.printer(printer_id, box)
                printer.set_filament_detected(False)
                printer.command("EJECT_FILAMENT_CONTROL SLOT=1")
                checks.assert_no_errors(self, printer)
                self.assertIsNone(task(printer)["flow_id"])

    def test_an_external_spool_load_on_a_box_printer_waits_for_the_filament_and_purges_at_the_chute(self):
        """The external spool's Load with a Box attached, as Valve Oil UI, the VO screen, and Fluidd offer it with the
        toolhead empty and the hub clear. It runs the external load (flow 6) whatever last_load_slot
        says, here a Box slot left from before the Box's tube came off. It heats, then checks for filament every
        5 s until it's pushed into the toolhead, pushes it through at the chute, wipes, and ends with the heater
        off and the external spool recorded as loaded. No Box slot moves, with Use QIDI Box on or off."""
        for printer_id in PRINTERS:
            for enabled in (0, 1):
                with self.subTest(printer=printer_id, use_qidi_box=enabled):
                    box = BoxSetup(boxes=1, enable_box=enabled, tools={0: "slot0"}, loaded_slot="slot0", hub=None,
                                   inlets=frozenset({"slot0"}))
                    printer = self.printer(printer_id, box)
                    printer.set_filament_detected(False)
                    printer.trace.clear()
                    printer.command("LOAD_FILAMENT_CONTROL SLOT=16")
                    self.assert_paused_at(printer, "EXT_BITE")
                    self.assertEqual(task(printer)["flow_id"], 6)
                    self.assertEqual(printer.status("extruder")["target"], 240.)
                    printer.reactor.advance(printer.reactor.monotonic() + 12.)
                    self.assert_paused_at(printer, "EXT_BITE")
                    asked = [line for line in printer.responses.lines
                             if "No filament detected. Please insert filament and try again." in line]
                    self.assertGreaterEqual(len(asked), 3)
                    printer.set_filament_detected(True)
                    printer.reactor.advance(printer.reactor.monotonic() + 6.)
                    checks.assert_no_errors(self, printer)
                    cool_nozzle(printer)
                    self.assert_parked_off(printer)
                    checks.assert_purges_only_at_the_chute(self, printer, 0, len(printer.toolhead.moves))
                    checks.assert_rear_moves_around_the_chute(self, printer)
                    self.assertEqual(checks.cuts(printer), 0)
                    self.assertEqual(printer.variables()["last_load_slot"], EMPTY_SLOT)
                    self.assertEqual(printer.variables()["enable_box"], enabled)

    def waiting_for_the_external_spool(self, printer_id):
        printer = self.printer(printer_id, BoxSetup(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot0",
                                                    hub=None, inlets=frozenset({"slot0"})))
        printer.set_filament_detected(False)
        printer.command("LOAD_FILAMENT_CONTROL SLOT=16")
        self.assert_paused_at(printer, "EXT_BITE")
        return printer

    def test_an_external_spool_load_heats_again_only_once_its_filament_is_there(self):
        """A hotend turned off while the load waits, as by Klipper's idle timeout, stays off through the wait, and heats
        again before the load extrudes."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.waiting_for_the_external_spool(printer_id)
                printer.command("M104 S0")
                cool_nozzle(printer, below=100.)
                self.assert_paused_at(printer, "EXT_BITE")
                self.assertEqual(printer.status("extruder")["target"], 0.)
                printer.set_filament_detected(True)
                printer.reactor.advance(printer.reactor.monotonic() + 6.)
                checks.assert_no_errors(self, printer)
                cool_nozzle(printer)
                self.assert_parked_off(printer)

    def test_an_external_spool_load_that_fails_once_its_filament_is_there_pauses(self):
        """The load goes on from a timer, where an error that escaped shut Klipper down."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.waiting_for_the_external_spool(printer_id)
                engine = printer.lookup_object("vo_box_motion").engine
                load = engine.methods["EXT_LOAD"]

                def fails(flow):
                    raise printer.command_error("Extrude below minimum temp")
                engine.step("EXT_LOAD", fails)
                printer.set_filament_detected(True)
                printer.reactor.advance(printer.reactor.monotonic() + 6.)
                self.assertFalse(printer.is_shutdown())
                self.assert_paused_at(printer, "EXT_LOAD")
                self.assertEqual(task(printer)["error"]["message"], "Extrude below minimum temp")
                self.assertIn("!! Extrude below minimum temp", printer.responses.errors)
                self.assertIn("Step EXT_LOAD failed. Pausing flow.", "\n".join(printer.responses.lines))
                # The retry of a step that extrudes heats a hotend turned off since.
                printer.command("M104 S0")
                cool_nozzle(printer, below=100.)
                engine.step("EXT_LOAD", load)
                printer.command("FLOW_RETRY")
                cool_nozzle(printer)
                self.assert_parked_off(printer)

    def test_a_load_that_cant_save_its_slot_unties_it_from_the_extruder(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id, BoxSetup(boxes=1, enable_box=1, tools={0: "slot0"},
                                                            loaded_slot=EMPTY_SLOT, inlets=frozenset({"slot0"})))
                engine = printer.lookup_object("vo_box_motion").engine
                save = engine.save

                def full(name, value):
                    if name == "slot_sync":
                        raise printer.command_error("Unable to save variable")
                    save(name, value)
                engine.save = full
                with self.assertRaisesRegex(printer.command_error, "Unable to save variable"):
                    printer.command("LOAD_FILAMENT_CONTROL SLOT=0")
                self.assert_paused_at(printer, "BOX_LOAD")
                self.assertFalse(printer.vendor.hardware.geared("slot0"))

    def test_m604_after_a_print_is_the_external_spools_load(self):
        """QIDI's M604 T0 homed every axis that wasn't homed. A print's end turns the motors off, so it probed Z at the
        bed's centre, onto a part still on the plate, and it left the nozzle hot for T1 and T2 to push and purge.
        On every printer M604, with T0 or no T, has to load the external spool as Load in Valve Oil UI and on the VO
        screen does (LOAD_FILAMENT_CONTROL SLOT=16), move for move and at the filament's own temperature whatever S
        says: only X and Y home, it waits for the filament, purges at the chute, and turns the nozzle off. T1 and T2
        sent after it must neither move nor heat anything, while it waits and once it's done."""
        box = dict(boxes=1, enable_box=0, tools={0: "slot0"}, loaded_slot=EMPTY_SLOT, hub=None)
        load = "LOAD_FILAMENT_CONTROL SLOT=16"
        for printer_id in PRINTERS:
            runs = {}
            for command in (load, "M604", "M604 T0 S300"):
                with self.subTest(printer=printer_id, command=command):
                    printer = self.printer(printer_id, BoxSetup(**box), at=(150., 150., 100.), homed=False)
                    printer.set_filament_detected(False)
                    printer.command(command)
                    self.assert_paused_at(printer, "EXT_BITE")
                    if command != load:
                        self.assert_t1_and_t2_do_nothing(printer)
                    printer.set_filament_detected(True)
                    printer.reactor.advance(printer.reactor.monotonic() + 6.)
                    checks.assert_no_errors(self, printer)
                    cool_nozzle(printer)
                    self.assert_parked_off(printer)
                    if command != load:
                        self.assert_t1_and_t2_do_nothing(printer)

                    self.assertEqual([c.line for c in printer.trace
                                      if c.name.upper().startswith("G28") and "Z" in c.line.upper().split()[1:]], [])
                    self.assertNotIn("z", printer.toolhead.homed)
                    self.assertGreater(sum(move.end[3] - move.start[3] for move in printer.toolhead.moves), 0.)
                    checks.assert_purges_only_at_the_chute(self, printer, 0, len(printer.toolhead.moves))
                    checks.assert_rear_moves_around_the_chute(self, printer)
                    self.assertEqual(printer.variables()["last_load_slot"], EMPTY_SLOT)
                    runs[command] = ([(move.start, move.end, move.speed) for move in printer.toolhead.moves],
                                     list(printer.toolhead.extruder.heater.targets))
                    self.assertEqual(runs[command], runs[load])

    def assert_t1_and_t2_do_nothing(self, printer):
        before = (len(printer.toolhead.moves), list(printer.toolhead.extruder.heater.targets),
                  dict(task(printer)))
        printer.command("M604 T1 S300")
        printer.command("M604 T2 S300")
        self.assertEqual((len(printer.toolhead.moves), list(printer.toolhead.extruder.heater.targets),
                          dict(task(printer))), before)

    def test_an_external_spool_unload_on_a_box_printer_cuts_and_parks(self):
        """With the external spool loaded (last_load_slot slot16) an unload runs the external flow 7: cut and pull
        60 mm back, and park at the chute with the heater off, cold and without a wipe."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                box = BoxSetup(boxes=1, enable_box=0, tools={0: "slot0"}, loaded_slot=EMPTY_SLOT, hub=None)
                printer = self.printer(printer_id, box)
                printer.command("UNLOAD_FILAMENT_CONTROL SLOT=16")
                checks.assert_no_errors(self, printer)
                self.assert_parked_off(printer)
                self.assert_no_dwell_or_wipe(printer)
                checks.assert_purges_only_at_the_chute(self, printer, 0, len(printer.toolhead.moves))
                self.assertEqual(checks.cuts(printer), 1)
                self.assertFalse(printer.status("filament_switch_sensor filament_switch_sensor")["filament_detected"])

    def test_an_external_spool_unload_over_a_box_slots_record_unloads_the_external_spool(self):
        """Filament at the toolhead with the Box hub clear while last_load_slot still names a Box slot, as after the
        external spool was fed by hand: QIDI's decision runs no flow and says `传感器状态错误，请先清理耗材。`
        (operator klippy.log, issue 380, 2026-11-30). The filament can't be the Box's, so the unload records the
        external spool and runs the external flow 7."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                box = BoxSetup(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot0", hub=None,
                               inlets=frozenset({"slot0"}))
                printer = self.printer(printer_id, box)
                printer.set_filament_detected(True)
                printer.command("SAVE_VARIABLE VARIABLE=slot_sync VALUE='\"slot0\"'")
                printer.command("UNLOAD_FILAMENT_CONTROL SLOT=16")
                checks.assert_no_errors(self, printer)
                self.assert_parked_off(printer)
                self.assertEqual(checks.cuts(printer), 1)
                self.assertEqual(printer.status("save_variables")["variables"]["last_load_slot"], EMPTY_SLOT)
                self.assertEqual(printer.variables()["slot_sync"], "slot-1")
                self.assertFalse(printer.status("filament_switch_sensor filament_switch_sensor")["filament_detected"])

    def test_an_unload_of_another_slot_unloads_the_loaded_box_slot(self):
        """QIDI's Box unload pulls back the slot the command names, not the one loaded: with a Box slot's filament at
        the toolhead and the hub, UNLOAD_FILAMENT_CONTROL SLOT=16 looked up a Box stepper for the external spool and
        shut Klipper down after the cut (Q2 tester's klippy.log, 2026-12-11), and another Box slot's number turned
        that slot's motor backward. The unload is the loaded slot's, cold, and says so."""
        box = dict(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot="slot0", current_tool=0)
        for printer_id in PRINTERS:
            for slot in (16, 1):
                with self.subTest(printer=printer_id, slot=slot):
                    printer = self.printer(printer_id, BoxSetup(**box), at=(150., 150., 100.), homed=False)
                    printer.command("UNLOAD_FILAMENT_CONTROL SLOT=%d" % slot)
                    checks.assert_no_errors(self, printer)
                    turned = {name for name, stepper in printer.vendor.hardware.steppers.items()
                              if any(move.moved for move in stepper.moves)}
                    self.assertEqual(turned, {"slot0"})
                    self.assertIsNone(printer.vendor.hub_slot)
                    self.assertIn("slot1", printer.vendor.inlets)
                    self.assertIn("// Box: unloading 1A, whose filament is at the toolhead.", printer.responses.lines)
                    self.assertEqual([t for t in printer.toolhead.extruder.heater.targets if t > 0], [])
                    self.assertEqual(checks.cuts(printer), 1)
                    self.assertEqual(printer.variables()["last_load_slot"], EMPTY_SLOT)
                    self.assertFalse(
                        printer.status("filament_switch_sensor filament_switch_sensor")["filament_detected"])
                    self.assert_parked_off(printer)

    def test_the_external_spools_eject_is_refused(self):
        """QIDI's eject of slot 16 looks up a Box stepper for the external spool in every sensor state, an internal
        error that shuts Klipper down (harness, 2026-12-11). It's refused before anything moves, heats, or cuts."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id, BoxSetup(**LOADED))
                printer.command("EJECT_FILAMENT_CONTROL SLOT=16")
                checks.assert_no_errors(self, printer)
                self.assertIn("// Box eject of the external spool not run: the external spool isn't in a Box slot. "
                              "Unload it instead.", printer.responses.lines)
                self.assertEqual(printer.toolhead.moves, [])
                self.assertEqual(checks.cuts(printer), 0)
                self.assertEqual(printer.variables()["last_load_slot"], "slot0")


if __name__ == "__main__":
    unittest.main()
