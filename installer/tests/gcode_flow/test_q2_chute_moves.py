"""The Q2's moves to its waste chute with X and Y already homed. QIDI's Q2 lazy home sends a bare G28.6245197 when
every axis it was asked for is homed, which the Q2's homing override runs as a full home: X and Y from where the
toolhead is, then a Z probe at the bed's centre, onto the part mid-print."""
from __future__ import annotations

import unittest

from installer.tests.gcode_flow import checks, slicer
from installer.tests.gcode_flow.printer import FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup

BOX = dict(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot0")


class Q2ChuteMoveTests(checks.FlowTestCase):
    def assert_homes_only_unhomed_axes(self, printer, since=0):
        """No bare G28.6245197; from `since` on no home at all, and a whole print start homes X and Y once."""
        lines = [command.line.upper().split() for command in printer.trace[since:]]
        self.assertNotIn(["G28.6245197"], lines)
        homes = [line for line in lines if line[:1] == ["G28.6245197"]]
        if since:
            self.assertEqual(homes, [])
        else:
            # The full home: homing_override's own G28.6245197 X Y Z, then Y, X, Y, X.
            self.assertEqual(sum(1 for line in homes if "X" in line[1:]), 3, homes)

    def test_chute_moves_with_x_and_y_homed_do_not_home(self):
        for command in ("OPTIMIZED_MOVE_TO_TRASH", "_VO_MOVE_TO_TRASH_MOTION", "G28 O X Y"):
            with self.subTest(command=command):
                printer = FlowPrinter("q2", box=BoxSetup())
                printer.toolhead.set_position([120., 100., 30., 0.], homing_axes=(0, 1, 2))
                since = len(printer.trace)
                printer.command(command)
                checks.assert_no_errors(self, printer)
                self.assert_homes_only_unhomed_axes(printer, since)
                self.assertEqual(printer.toolhead.get_position()[2], 30.)

    def homes(self, printer):
        """Each G28.6245197 with the XY it starts from, as the harness's home queues no moves; the first is the one the
        homing override runs for, the rest are the homes it sends."""
        homes = []
        home = printer.gcode.register_command("G28.6245197", None)

        def traced(gcmd):
            homes.append(("".join(a for a in "XYZ" if gcmd.get(a, None) is not None),
                          tuple(printer.toolhead.get_position()[:2])))
            home(gcmd)
        printer.gcode.register_command("G28.6245197", traced)
        return homes

    def assert_x_moves_clear_of_the_pocket(self, printer, since, homes):
        """Behind Y270 the toolhead fits only in line with the chute: no X move, and no X home, from there."""
        for move in printer.toolhead.moves[since:]:
            if move.start[0] != move.end[0]:
                self.assertLessEqual(max(move.start[1], move.end[1]), 270., move)
        for axes, (_, y) in homes[1:]:
            if "X" in axes:
                self.assertLessEqual(y, 270., homes)

    def assert_z_homes_near_the_centre(self, printer, homes):
        """Z homes within the randomize radius of the print area's centre, not where X and Y homing left it."""
        km = printer.lookup_object("gcode_macro _km_globals").variables
        radius = printer.lookup_object("gcode_macro _vo_globals").variables["z_home_randomize_radius"]
        for i, position in enumerate(homes[-1][1]):
            self.assertLessEqual(abs(position - (km["print_min"][i] + km["print_max"][i]) / 2), radius, homes)

    def test_a_full_home_finds_y_then_x_then_each_again_then_z_on_the_bed(self):
        """QIDI's Q2 full home, Y, X, Y again, with a second X touch as on every printer, then Z on the bed."""
        printer = FlowPrinter("q2", box=BoxSetup())
        homes = self.homes(printer)
        printer.command("G28")
        checks.assert_no_errors(self, printer)
        self.assertEqual([axes for axes, _ in homes], ["XYZ", "Y", "X", "Y", "X", "Z"])
        self.assert_z_homes_near_the_centre(printer, homes)
        self.assertEqual(printer.status("toolhead")["homed_axes"], "xyz")

    def test_homing_x_alone_from_the_chute_leaves_the_pocket_first(self):
        """A cancel leaves the toolhead in the chute's pocket and PRINT_END's M84 unhomes it. Homing X alone from
        there with Y unhomed drove toward +X into the pocket's wall; Y homes first, out of the pocket."""
        printer = FlowPrinter("q2", box=BoxSetup())
        printer.toolhead.set_position([85., 287.5, 30., 0.])
        printer.toolhead.homed.clear()
        homes = self.homes(printer)
        since = len(printer.toolhead.moves)
        printer.command("G28 X")
        checks.assert_no_errors(self, printer)
        self.assertEqual([axes for axes, _ in homes][1:3], ["Y", "X"])
        self.assert_x_moves_clear_of_the_pocket(printer, since, homes)
        self.assertIn("x", printer.status("toolhead")["homed_axes"])

    def test_homing_x_alone_with_y_homed_leaves_the_pocket_first(self):
        """With Y homed, X alone homes only X, after coming straight forward out of the chute's pocket."""
        printer = FlowPrinter("q2", box=BoxSetup())
        printer.toolhead.set_position([85., 287.5, 30., 0.], homing_axes=(1,))
        homes = self.homes(printer)
        since = len(printer.toolhead.moves)
        printer.command("G28 X")
        checks.assert_no_errors(self, printer)
        self.assertEqual([axes for axes, _ in homes], ["X", "X"])
        self.assert_x_moves_clear_of_the_pocket(printer, since, homes)
        self.assertEqual(printer.status("toolhead")["homed_axes"], "xy")

    def test_an_axis_with_a_made_up_position_counts_as_unhomed(self):
        """A full home that stops after giving X, Y, and Z made-up positions leaves them homed in Klipper's eyes. X
        alone from the chute's pocket then left it from a Y that was never found, and Z alone moved to the Z-home
        point from made-up X and Y; each homes the made-up axes first."""
        for command, unknown, expected in (("G28 X", "y", ["X", "Y", "X", "Y", "X"]),
                                           ("G28 Z", "xy", ["Z", "Y", "X", "Y", "X", "Z"]),
                                           ("G28 O X Y", "xy", ["XY", "Y", "X", "Y", "X"]),
                                           ("_VO_MOVE_TO_TRASH_MOTION", "xy", ["XY", "Y", "X", "Y", "X"]),
                                           ("MOVE_TO_TRASH", "xy", ["XY", "Y", "X", "Y", "X"]),
                                           ("CUT_FILAMENT_1", "xy", ["XY", "Y", "X", "Y", "X"]),
                                           ("_VO_CUT_FILAMENT_MOTION", "xy", ["XY", "Y", "X", "Y", "X"]),
                                           ("G28 O", "yz", ["XYZ", "Y", "X", "Y", "X", "Z"]),
                                           ("G28 O", "xz", ["XYZ", "Y", "X", "Y", "X", "Z"])):
            with self.subTest(command=command):
                printer = FlowPrinter("q2", box=BoxSetup())
                printer.toolhead.set_position([85., 287.5, 30., 0.], homing_axes=(0, 1, 2))
                printer.lookup_object("gcode_macro _vo_printer").variables["homing_positions_unknown"] = unknown
                homes = self.homes(printer)
                since = len(printer.toolhead.moves)
                printer.command(command)
                checks.assert_no_errors(self, printer)
                self.assertEqual([axes for axes, _ in homes], expected)
                self.assert_x_moves_clear_of_the_pocket(printer, since, homes)

    def test_a_pause_does_not_lift_or_park_from_a_made_up_position(self):
        """QIDI's pause lifts in relative moves and parks only with X and Y homed; with Z's position made up the
        lift is skipped, and the chute moves after it are absolute and stay inside the printer."""
        for unknown, before, homes_expected in (("z", "G90", []), ("z", "G91", []),
                                                ("xyz", "G90", ["XY", "Y", "X", "Y", "X"])):
            with self.subTest(unknown=unknown, before=before):
                printer = FlowPrinter("q2", box=BoxSetup())
                printer.toolhead.set_position([150., 20., 30., 0.], homing_axes=(0, 1, 2))
                printer.lookup_object("gcode_macro _vo_printer").variables["homing_positions_unknown"] = unknown
                homes = self.homes(printer)
                since = len(printer.toolhead.moves)
                # Something is running, as a pause does nothing on an idle printer.
                printer.lookup_object("idle_timeout").state = "Printing"
                printer.command(before)
                printer.command("PAUSE W=1")
                checks.assert_no_errors(self, printer)
                self.assertEqual([axes for axes, _ in homes], homes_expected)
                # No park to QIDI's clear position first: a home starts where the toolhead was, and without one
                # the first move is the chute path's, diagonally to its entrance.
                if homes:
                    self.assertEqual(tuple(homes[0][1][:2]), (150., 20.))
                else:
                    self.assertEqual(printer.toolhead.moves[since].end[:2], (85., 260.))
                for move in printer.toolhead.moves[since:]:
                    self.assertEqual((move.start[2], move.end[2]), (30., 30.), move)
                    # Behind the bed QIDI's wipe keeps to X85-X140.
                    if max(move.start[1], move.end[1]) > 270.:
                        self.assertTrue(85. <= min(move.start[0], move.end[0])
                                        and max(move.start[0], move.end[0]) <= 140., move)
                self.assertEqual(printer.toolhead.get_position()[:2], [85., 287.5])

    def test_shaper_calibrate_refuses_a_made_up_position(self):
        """The Q2's SHAPER_CALIBRATE reaches QIDI's own test where the sweeping test isn't installed, so the macro
        itself refuses after a stopped home."""
        for unknown, runs in (("", True), ("z", False)):
            with self.subTest(unknown=unknown):
                printer = FlowPrinter("q2", box=BoxSetup())
                printer.toolhead.set_position([150., 20., 30., 0.], homing_axes=(0, 1, 2))
                printer.lookup_object("gcode_macro _vo_printer").variables["homing_positions_unknown"] = unknown
                ran = []
                printer.gcode.register_command("RESHAPER_CALIBRATE", None)
                printer.gcode.register_command("RESHAPER_CALIBRATE", lambda gcmd: ran.append(gcmd.get_commandline()))
                try:
                    printer.command("SHAPER_CALIBRATE")
                    raised = False
                except Exception as exc:
                    raised = "Home X, Y and Z first." in str(exc)
                self.assertEqual((bool(ran), raised), (runs, not runs))

    def test_vendor_chute_and_cut_moves_are_absolute_after_g91_with_x_and_y_homed(self):
        """The lazy home sets absolute moves only when it homes; with X and Y homed, a G91 left over made the moves
        relative, sending X85 to X170 through the pocket's wall at X112."""
        for command, start in (("MOVE_TO_TRASH", [160., 20., 30., 0.]),
                               ("MOVE_TO_TRASH", [85., 287.5, 30., 0.]),
                               ("CUT_FILAMENT_1", [85., 287.5, 30., 0.])):
            ends = {}
            for before in ("G90", "G91"):
                with self.subTest(command=command, start=start[:2], before=before):
                    printer = FlowPrinter("q2", box=BoxSetup())
                    printer.toolhead.set_position(start, homing_axes=(0, 1, 2))
                    printer.command(before)
                    since = len(printer.toolhead.moves)
                    printer.command(command)
                    checks.assert_no_errors(self, printer)
                    ends[before] = [move.end[:2] for move in printer.toolhead.moves[since:]]
            self.assertEqual(ends["G91"], ends["G90"], command)

    def test_homing_z_alone_homes_only_z_from_the_bed(self):
        """Z alone with X and Y homed homes Z on the bed, leaving the chute's pocket straight forward first; with
        them unhomed it's a full home."""
        for name, homed, start, expected in (
                ("X and Y homed, in the chute", (0, 1), [85., 287.5, 30., 0.], ["Z", "Z"]),
                ("nothing homed", (), [135., 135., 30., 0.], ["Z", "Y", "X", "Y", "X", "Z"])):
            with self.subTest(case=name):
                printer = FlowPrinter("q2", box=BoxSetup())
                printer.toolhead.set_position(start, homing_axes=homed)
                homes = self.homes(printer)
                since = len(printer.toolhead.moves)
                printer.command("G28 Z")
                checks.assert_no_errors(self, printer)
                self.assertEqual([axes for axes, _ in homes], expected)
                self.assert_z_homes_near_the_centre(printer, homes)
                self.assert_x_moves_clear_of_the_pocket(printer, since, homes)
                self.assertEqual(printer.status("toolhead")["homed_axes"], "xyz")

    def test_an_xy_home_keeps_the_mesh_only_while_z_is_homed(self):
        """With Z unhomed, as after M84, the back-off moves through a kept mesh would move Z, which Klipper refuses
        part way through the home; the mesh goes unless Z's zero is still the one it was measured from."""
        for command, homed, kept in (("G28 X", "xy", False), ("G28 X Y", "xyz", True)):
            with self.subTest(command=command, homed=homed):
                printer = FlowPrinter("q2", box=BoxSetup())
                printer.idle()
                printer.command("BED_MESH_PROFILE LOAD=kamp")
                printer.toolhead.homed.intersection_update(homed)
                printer.command(command)
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("bed_mesh")["profile_name"], "kamp" if kept else "")

    def test_home_shift_is_marked_before_positions_change_and_reported_after_each_back_off(self):
        """The home shift log keeps the position before anything homing sets it, and reads each X/Y home once that
        axis has backed off; the second Y and X homes are read too. A Z home alone has nothing to log."""
        names = {"_VO_HOME_SHIFT_MARK": "mark", "_VO_HOME_SHIFT_REPORT": "report", "SET_KINEMATIC_POSITION": "set",
                 "_VO_LEAVE_CHUTE": "leave chute", "G28.6245197": "home"}
        for command, homed, expected in (
                ("G28", (), ["mark XY", "set", "home Y", "report Y", "home X", "report X", "home Y", "report Y",
                             "home X", "report X", "leave chute", "home Z"]),
                ("G28 X Y", (0, 1, 2), ["mark XY", "home Y", "report Y", "home X", "report X", "home Y",
                                        "report Y", "home X", "report X"]),
                ("G28 Y", (0, 1, 2), ["mark Y", "home Y", "report Y"]),
                ("G28 X", (1,), ["mark X", "leave chute", "home X", "report X"]),
                ("G28 Z", (0, 1), ["leave chute", "home Z"])):
            with self.subTest(command=command, homed=homed):
                printer = FlowPrinter("q2", box=BoxSetup())
                printer.toolhead.set_position([85., 287.5, 30., 0.], homing_axes=homed)
                since = len(printer.trace)
                printer.command(command)
                checks.assert_no_errors(self, printer)
                steps = []
                for traced in printer.trace[since:]:
                    words = traced.line.upper().split()
                    if words[0] in names:
                        steps.append(" ".join([names[words[0]], *(w.split("=")[-1] for w in words[1:]
                                                                    if words[0] != "SET_KINEMATIC_POSITION")]))
                # The first home is the one the homing override runs for.
                self.assertEqual(steps[1:], expected)

    def test_positions_are_trusted_once_every_axis_has_really_homed(self):
        printer = FlowPrinter("q2", box=BoxSetup())
        def unknown():
            return printer.lookup_object("gcode_macro _vo_printer").variables["homing_positions_unknown"]
        printer.command("_VO_PREP_XY_HOME SET_Z=1 MOVE_Z=5")
        self.assertEqual(unknown(), "xyz")
        printer.command("G28 Y")
        self.assertEqual(unknown(), "xz")
        printer.command("G28 X")
        self.assertEqual(unknown(), "z")
        printer.command("G28 Z")
        self.assertEqual(unknown(), "")
        printer.command("_VO_PREP_XY_HOME SET_Z=1 MOVE_Z=5")
        printer.command("G28")
        self.assertEqual(unknown(), "")
        checks.assert_no_errors(self, printer)

    def test_print_start_homes_once(self):
        for name, box in (("no Box", BoxSetup()), ("Box", BoxSetup(**BOX))):
            for slicer_name in slicer.PACKS:
                with self.subTest(box=name, slicer=slicer_name):
                    printer = FlowPrinter("q2", box=box)
                    printer.set_filament_detected(True)
                    job = slicer.print_from_start(slicer_name, "q2", filaments=[slicer.Filament()] * 8, tool=0)
                    printer.print_file(job.text)
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    self.assert_homes_only_unhomed_axes(printer)

    def test_box_resume_heats_in_the_chute_without_homing(self):
        printer = FlowPrinter("q2", box=BoxSetup(**BOX))
        printer.start_print("G1 X100 Y100 E1 F3000\nPAUSE\nG1 X120 Y100 E1 F3000", nozzle=250.)
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        # The harness doesn't model the Q2's RS-485 Box; this makes RESUME take its Box branch.
        printer.objects["box_extras"] = object()
        printer.gcode.register_command("TRY_RESUME_PRINT", None)
        printer.gcode.register_command("TRY_RESUME_PRINT", lambda gcmd: None)
        since = len(printer.trace)
        printer.command("RESUME")
        self.assertIn("OPTIMIZED_MOVE_TO_TRASH", [command.name.upper() for command in printer.trace[since:]])
        self.assert_homes_only_unhomed_axes(printer, since)

    def test_filament_change_the_vendor_flow_left_in_place_goes_to_the_chute_without_homing(self):
        printer = FlowPrinter("q2", box=BoxSetup(**BOX))
        stayed = {}

        def change(gcmd):
            # As a tool change that returned without moving leaves it.
            x, y = printer.toolhead.get_position()[:2]
            when = printer.status("toolhead")["estimated_print_time"]
            printer.gcode.run_script_from_command(
                "SET_GCODE_VARIABLE MACRO=OPTIMIZED_CUT_FILAMENT VARIABLE=change_time VALUE=%f\n"
                "SET_GCODE_VARIABLE MACRO=OPTIMIZED_CUT_FILAMENT VARIABLE=change_x VALUE=%f\n"
                "SET_GCODE_VARIABLE MACRO=OPTIMIZED_CUT_FILAMENT VARIABLE=change_y VALUE=%f" % (when, x, y))
            stayed["trace"] = len(printer.trace)
        printer.gcode.register_command("_TEST_CHANGE", change)
        printer.start_print("G1 X100 Y100 E1 F3000\n_TEST_CHANGE\nM109.0 S250\nG1 X120 Y100 E1 F3000", nozzle=250.)
        checks.assert_no_errors(self, printer)
        self.assertIn("_VO_MOVE_TO_TRASH_MOTION", [command.name.upper() for command in printer.trace[stayed["trace"]:]])
        self.assert_homes_only_unhomed_axes(printer, stayed["trace"])


if __name__ == "__main__":
    unittest.main()
