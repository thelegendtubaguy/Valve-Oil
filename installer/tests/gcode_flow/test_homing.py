"""Homing through Valve Oil's homing_override, on every printer."""
from __future__ import annotations

import types

from installer.tests.gcode_flow import checks
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup
from installer.tests.printer_geometry import REAR_LIMITS

PRINTERS = (*FIRMWARE, "q2")
# Each X/Y home's axis homes after the homing override's own G28.6245197: Y, then X, then each again. The Smart 5's
# second home of each is QIDI's checked second homing. Each of the Max 4's already touches twice, so it does one round.
XY_TOUCHES = {"max4": ["Y", "X"], **dict.fromkeys(("plus5", "smart5", "q2"), ["Y", "X", "Y", "X"])}
# X alone with Y homed: the Max 4's X/Y prep makes Y's position up, so it homes Y too; the Smart 5 touches X twice,
# its single touch and its checked second homing.
LONE_X_TOUCHES = {"max4": XY_TOUCHES["max4"], "plus5": ["X"], "smart5": ["X", "X"], "q2": ["X"]}


class HomingTests(checks.FlowTestCase):
    def test_an_xy_home_keeps_the_bed_mesh_and_a_z_home_clears_it(self):
        """Homing X and Y on a paused print, as the step-loss monitor asks after a slip, cleared the print's mesh, and
        the resumed print ran flat over a bed that isn't (a Max 4 on 2026-11-28). The mesh is measured from Z's zero,
        so only a home that includes Z clears it."""
        for printer_id in PRINTERS:
            for axes, kept in (("X Y", True), ("X", True), ("Y", True), ("Z", False), ("", False)):
                with self.subTest(printer=printer_id, axes=axes or "all"):
                    printer = FlowPrinter(printer_id, box=BoxSetup())
                    printer.idle()
                    printer.command("BED_MESH_PROFILE LOAD=kamp")
                    printer.command(("G28 " + axes).strip())
                    self.assertEqual(printer.status("bed_mesh")["profile_name"], "kamp" if kept else "")
                    checks.assert_no_errors(self, printer)

    def test_a_home_counts_as_homed_only_the_axes_it_homed(self):
        """The Max 4's X/Y home sets X and Y to a made-up position with SET_KINEMATIC_POSITION before homing them,
        which counts Z as homed too. After the motors were off, an X/Y home left Z counted as homed where Klipper last
        had it, and an unload then took that as where the nozzle was. A home leaves an axis it didn't home homed
        only if it was homed before. X alone with Y not homed homes Y too, first, and on the Max 4, whose X/Y home
        makes Y's position up, X alone always does."""
        cases = (("X Y", "", "xy"), ("X", "", "xy"), ("Y", "", "y"), ("X", "z", "xyz"), ("X Y", "xyz", "xyz"),
                 ("Z", "", "xyz"), ("", "", "xyz"), ("X", "y", "xy"), ("X", "yz", "xyz"))
        for printer_id in FIRMWARE:
            for axes, before, after in cases:
                with self.subTest(printer=printer_id, axes=axes or "all", before=before):
                    printer = FlowPrinter(printer_id, box=BoxSetup())
                    printer.idle()
                    printer.toolhead.homed.intersection_update(before)
                    printer.command(("G28 " + axes).strip())
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("toolhead")["homed_axes"], after)

    def start(self, printer_id, at, homed):
        """A printer with the toolhead at `at`, the axes in `homed` homed, and homing traced from here."""
        printer = FlowPrinter(printer_id, box=BoxSetup())
        printer.toolhead.set_position([*at, 30., 0.], homing_axes=[i for i, a in enumerate("xyz") if a in homed])
        printer.toolhead.homed.intersection_update(homed)
        return printer, checks.trace_homes(printer), len(printer.toolhead.moves)

    def test_an_xy_home_touches_y_first_and_comes_straight_forward_out_of_the_chute(self):
        """A Smart 5 home after an unload left the toolhead in the waste chute homed X first, to the left, and the
        toolhead hit the rear window it backs into (operator report). Every printer's X/Y home touches Y first, which
        homes toward the front, so from the chute the toolhead comes straight forward, then X, with no X move
        behind the rear limit, from the chute or the middle of the bed."""
        for printer_id in PRINTERS:
            for command, homed, then in (("G28", "", ["Z"]), ("G28 X Y", "", []), ("G28 X Y", "xyz", []),
                                         ("G28 O X Y", "z", [])):
                for where in ("chute", "bed"):
                    with self.subTest(printer=printer_id, command=command, homed=homed, start=where):
                        printer = FlowPrinter(printer_id, box=BoxSetup())
                        km = printer.lookup_object("gcode_macro _km_globals").variables
                        at = (km["park_x"], km["park_y"]) if where == "chute" else (
                            (km["print_min"][0] + km["print_max"][0]) / 2, (km["print_min"][1] + km["print_max"][1]) / 2)
                        printer, homes, since = self.start(printer_id, at, homed)
                        printer.command(command)
                        checks.assert_no_errors(self, printer)
                        self.assertEqual([axes for axes, _, _ in homes[1:]], XY_TOUCHES[printer_id] + then)
                        checks.assert_x_homes_clear_of_the_rear(self, printer, homes, since)
                        self.assertEqual(printer.status("toolhead")["homed_axes"], "xyz" if then or "z" in homed
                                         else "xy")

    def test_x_alone_from_behind_the_rear_limit_comes_straight_forward_first(self):
        """X homed alone, as G28 X or a lazy G28 O X Y with Y homed and X not, from the chute where an unload, cancel,
        or pause left the toolhead, moved X behind the bed. The toolhead first comes straight forward along Y to the
        bed's rear edge, then homes X; with Y not homed, Y homes first."""
        for printer_id in PRINTERS:
            for command, homed in (("G28 X", "yz"), ("G28 O X Y", "yz"), ("G28 X", "y"), ("G28 X", "z"),
                                   ("G28 O X Y", "")):
                with self.subTest(printer=printer_id, command=command, homed=homed):
                    printer = FlowPrinter(printer_id, box=BoxSetup())
                    km = printer.lookup_object("gcode_macro _km_globals").variables
                    printer, homes, since = self.start(printer_id, (km["park_x"], km["park_y"]), homed)
                    printer.command(command)
                    checks.assert_no_errors(self, printer)
                    touches = [axes for axes, _, _ in homes[1:]]
                    if "y" in homed:
                        self.assertEqual(touches, LONE_X_TOUCHES[printer_id])
                    else:
                        self.assertEqual(touches, XY_TOUCHES[printer_id])
                    checks.assert_x_homes_clear_of_the_rear(self, printer, homes, since)
                    if touches[0] == "X":
                        # Straight forward to the bed's rear edge, keeping Y's homed position, before X moves.
                        leave = printer.toolhead.moves[since]
                        self.assertEqual((leave.start[:2], leave.end[:2]),
                                         ((km["park_x"], km["park_y"]), (km["park_x"], km["print_max"][1])))
                        self.assertLessEqual(km["print_max"][1], min(limit[0] for limit in REAR_LIMITS[printer_id]))
                    self.assertIn("x", printer.status("toolhead")["homed_axes"])
                    self.assertIn("y", printer.status("toolhead")["homed_axes"])

    def test_positions_are_trusted_once_a_home_has_found_them(self):
        """A home that stops before it finds an axis leaves it at a made-up position Klipper counts as homed. It isn't
        trusted until a home finds it. The Max 4's X/Y and Y homes make positions up too, and its Y home loses X."""
        def known(printer):
            unknown = printer.lookup_object("gcode_macro _vo_printer").variables["homing_positions_unknown"]
            return "".join(axis for axis in printer.status("toolhead")["homed_axes"] if axis not in unknown)
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup())
                lost_x = "yz" if printer_id == "max4" else "xyz"
                for command, axes in (("_VO_PREP_XY_HOME SET_Z=1 MOVE_Z=5", ""), ("G28 Y", "y"), ("G28 X", "xy"),
                                      ("G28 Z", "xyz"), ("_VO_PREP_XY_HOME SET_Z=1 MOVE_Z=5", ""), ("G28", "xyz"),
                                      ("_VO_PREP_XY_HOME SET_Z=1 MOVE_Z=5", ""), ("G28 Z", "xyz"), ("M84", ""),
                                      ("G28 X Y", "xy"), ("G28 Z", "xyz"), ("G28 X Y", "xyz"), ("G28 Y", lost_x),
                                      ("G28 O X Y", "xyz")):
                    printer.command(command)
                    self.assertEqual(known(printer), axes, command)
                checks.assert_no_errors(self, printer)

    def test_a_failed_home_leaves_no_made_up_position_homed(self):
        """A home that failed outside a print left the axes it hadn't found at made-up positions Klipper counted as
        homed. QIDI's `G28 O`, which a load and a cut start with, skips homed axes, so the next move to the chute left
        from where the toolhead wasn't."""
        for printer_id in PRINTERS:
            for home, before, kept in (("G28", "", ""), ("G28", "xyz", ""), ("G28 X Y", "xyz", "z")):
                if home == "G28 X Y" and printer_id != "max4":
                    continue  # Only the Max 4's X/Y home makes positions up.
                with self.subTest(printer=printer_id, home=home, homed=before):
                    printer = FlowPrinter(printer_id, box=BoxSetup())
                    printer.idle()
                    printer.toolhead.homed.intersection_update(before)
                    report = printer.gcode.register_command("_VO_HOME_SHIFT_REPORT", None)

                    def fail(gcmd):
                        raise gcmd.error("the home failed")
                    printer.gcode.register_command("_VO_HOME_SHIFT_REPORT", fail)
                    with self.assertRaisesRegex(printer.command_error, "the home failed"):
                        printer.command(home)
                    printer.gcode.register_command("_VO_HOME_SHIFT_REPORT", None)
                    printer.gcode.register_command("_VO_HOME_SHIFT_REPORT", report)
                    self.assertEqual(printer.status("toolhead")["homed_axes"], kept)
                    since = len(printer.trace)
                    printer.command("MOVE_TO_TRASH")
                    homes = [command.line for command in printer.trace[since:] if command.name.upper() == "G28.6245197"]
                    self.assertTrue(homes)
                    self.assertTrue(checks.at_chute(printer, printer.toolhead.get_position()[:2]))

    def test_an_error_after_a_home_keeps_its_axes_homed(self):
        """Only a position no home has found goes with an error."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup())
                printer.idle()
                printer.command("G28")
                with self.assertRaises(printer.command_error):
                    printer.command("G1 X9999 F3000")
                self.assertEqual(printer.status("toolhead")["homed_axes"], "xyz")

    def test_a_stall_on_the_way_is_put_right_by_the_second_touch(self):
        """Either motor's stall ends a touch on the Plus 5 and Q2, so something in the way of one ends it there. Each axis
        is touched again, which finds the frame, and the log says how far off the first was."""
        for printer_id in ("plus5", "q2"):
            for short in ([60., 0.], [0., 45.], [60., 45.]):
                with self.subTest(printer=printer_id, short=short):
                    printer = FlowPrinter(printer_id, box=BoxSetup())
                    printer.command("G28")
                    printer.toolhead.manual_move([150., 150.], 200.)
                    kin = printer.toolhead.kin

                    def off():
                        real = kin.calc_position({stepper.get_name(): stepper.position for stepper in kin.steppers})
                        return [there - ours for there, ours in zip(real, printer.toolhead.get_position()[:2])]
                    printer.lookup_object("homing").short_touches = list(short)
                    printer.command("G28 X Y")
                    checks.assert_no_errors(self, printer)
                    for error in off():
                        self.assertAlmostEqual(error, 0., places=2)
                    found = [line for line in checks.homes_log(printer) if " home found " in line][-4:]
                    # Y homes toward its lower end and X toward its upper one.
                    for line, expected in zip(found, (-short[0], short[1], 0., 0.)):
                        self.assertAlmostEqual(float(line.split(", ")[1].split(" mm")[0]), expected, delta=.02)

    def test_every_home_logs_both_motors(self):
        """A report of a print that carried on beside its part after a power loss couldn't be settled, since the log had
        neither both motors' angles at one standstill nor where the toolhead stood before the home. Every X/Y home logs
        both motors before it and after each axis, and the home after a print's motors-off still says how far off the
        toolhead was, on every printer. The drivers' counters are read only where the config has TMC2240s."""
        for printer_id in PRINTERS:
            for command in ("G28", "G28 X Y"):
                with self.subTest(printer=printer_id, command=command):
                    printer = FlowPrinter(printer_id, box=BoxSetup())
                    printer.idle()
                    drivers = [printer.lookup_object("tmc2240 " + name, None) for name in ("stepper_x", "stepper_y")]
                    for counter, driver in zip((100, 900), drivers):
                        if driver is not None:
                            driver.fields = types.SimpleNamespace(get_field=lambda name, value: value)
                            driver.mcu_tmc = types.SimpleNamespace(get_register=lambda name, counter=counter: counter)
                    printer.command(command)
                    printer.command("M84")
                    printer.command(command)
                    checks.assert_no_errors(self, printer)
                    log = checks.homes_log(printer)
                    second = log[[i for i, line in enumerate(log) if line.startswith("before homing: ")][-1]:]
                    motors = [line for line in second if "stepper_x " in line and "stepper_y " in line]
                    self.assertEqual([line.split(":")[0] for line in motors],
                                     ["before homing"] + ["after the %s home" % axis for axis in XY_TOUCHES[printer_id]])
                    for line in motors:
                        self.assertEqual("stepper_x counter 100, " in line and "stepper_y counter 900, " in line,
                                         printer_id in ("plus5", "q2"))
                    # Within the motors' whole steps.
                    offsets = [line for line in second if " home found " in line]
                    self.assertEqual(len(offsets), len(XY_TOUCHES[printer_id]))
                    for line in offsets:
                        self.assertRegex(line, r"[+-]0\.00\d mm off, with the motors off in between$")

    def test_motors_off_clears_qidis_homed_flag_and_says_nothing(self):
        """QIDI's M84 on the Plus 5 and Smart 5 printed "执行 M84：正在重置归零状态标志位..." at every motors-off,
        including each move without homing from the VO screen and Valve Oil UI. Valve Oil's clears the same flag
        quietly, and on the Max 4, which has no flag, only turns the motors off."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup())
                printer.idle()
                has_flag = printer.lookup_object("gcode_macro _HOME_STATE", None) is not None
                if has_flag:
                    printer.command("SET_GCODE_VARIABLE MACRO=_HOME_STATE VARIABLE=is_homed VALUE=1")
                printer.responses.lines.clear()
                printer.command("M84")
                self.assertEqual(printer.status("toolhead")["homed_axes"], "")
                if has_flag:
                    self.assertEqual(printer.status("gcode_macro _HOME_STATE")["is_homed"], 0)
                self.assertEqual([line for line in printer.responses.lines if "M84" in line], [])
                checks.assert_no_errors(self, printer)
