"""Valve Oil's Box feed (vo_box_motion_feed). With the Valve Oil Box firmware the Box feeds the slot loaded to the
toolhead while the buffer asks for filament, as QIDI's box_autofeed did during a print. Valve Oil keeps the feed on in
every print state, relays the buffer switch to it, and holds it off while a load or unload moves the filament. Eight
pushes in a row that leave the buffer still asking mean the filament can't move, a tangled spool with filament at the
inlet or the spool's tail with the inlet clear."""
from __future__ import annotations

from installer.tests.gcode_flow import box_hardware, checks
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup

PRINTERS = (*FIRMWARE, "q2")
ONE_SLOT = dict(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot="slot0", current_tool=0)
WRAP = "QDE_004_013"
PRINT = "\n".join(("G1 X140 Y150 F12000", "G1 X150 E0.5 F3000", "TEST_BUFFER ASK=1", "G4 P2000", "TEST_BUFFER ASK=0",
                   "G4 P1000", "G1 X160 E0.5 F3000"))
# The buffer keeps asking for longer than eight of the fake Box's half-second feeds.
STUCK = "\n".join(("G1 X140 Y150 F12000", "G1 X150 E0.5 F3000", "TEST_BUFFER ASK=1", "G4 P12000",
                   "G1 X160 E0.5 F3000"))


def printer_with_box(printer_id, version=box_hardware.VALVE_OIL_FIRMWARE, **setup):
    """A printer with one Box running `version`, slot0 loaded to the toolhead for tool 0."""
    printer = FlowPrinter(printer_id, box=BoxSetup(**ONE_SLOT, box_firmware=version, **setup))
    printer.set_filament_detected(True)
    box = printer.vendor.hardware

    def buffer(gcmd):
        box.set_buffer(asking=bool(gcmd.get_int("ASK")))

    printer.gcode.register_command("TEST_BUFFER", buffer)
    return printer, box


def sent(box, name):
    return [command.params for command in box.commands(name)]


def feed(printer):
    return printer.lookup_object("vo_box_motion").feed


def stopped_after(box):
    """Seconds from the buffer's first ask to the feed's first stop after it."""
    asked = next(command.time for command in box.commands("set_limit_a") if command.params["state"])
    return min(command.time for command in box.commands("mcb_auto_abort") if command.time >= asked) - asked


def settle(printer, seconds=3.):
    """Let the feed's check of the loaded slot run, and a push or two."""
    printer.reactor.advance(printer.reactor.monotonic() + seconds)


class BoxFeedTests(checks.FlowTestCase):
    def test_every_printer_starts_with_a_feed_for_each_box_on_the_one_box_cfg(self):
        # The Q2's box_extras needs buffer_pin, which that box.cfg doesn't have, and its box_stepper lacks a method
        # box_autofeed needs. Klipper stopped at its start with a Box on a Q2 (issue #919).
        for printer_id in PRINTERS:
            for boxes in (1, 2):
                with self.subTest(printer=printer_id, boxes=boxes):
                    printer = FlowPrinter(printer_id, box=BoxSetup(**{**ONE_SLOT, "boxes": boxes}))
                    settle(printer)
                    self.assertEqual(sorted(device.number for device in feed(printer).devices.values()),
                                     list(range(1, boxes + 1)))
                    self.assertTrue(all(device.usable for device in feed(printer).devices.values()))
                    self.assertEqual(
                        [printer.lookup_object("box_stepper slot%d" % slot).get_stepper_enable_pin()
                         for slot in range(4 * boxes)],
                        ["!mcu_box%d:%s" % (box + 1, pin) for box in range(boxes)
                         for pin in ("PC15", "PC0", "PD2", "PC10")])
                    # Klipper refuses an option no module reads, and only the Q2's box_extras reads buffer_pin.
                    self.assertEqual("buffer_pin" in printer.lookup_object("configfile").get_status(0)["settings"][
                        "box_extras"], printer_id == "q2")
                    checks.assert_no_errors(self, printer)

    def test_a_q2_box_cfg_with_the_pin_added_by_hand_starts_too(self):
        setup = BoxSetup(**ONE_SLOT)
        write_config = setup.write_config

        def by_hand(config_root):
            write_config(config_root)
            path = config_root / "box.cfg"
            path.write_text(path.read_text(encoding="utf-8").replace(
                "[box_extras]\n", "[box_extras]\nbuffer_pin : ^mcu_box1:PB0\n"), encoding="utf-8")
        setup.write_config = by_hand
        printer = FlowPrinter("q2", box=setup)
        settle(printer)
        self.assertEqual([device.usable for device in feed(printer).devices.values()], [True])
        checks.assert_no_errors(self, printer)

    def test_a_print_feeds_the_loaded_slot_while_the_buffer_asks_and_leaves_the_feed_on(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer, box = printer_with_box(printer_id)
                settle(printer)
                starts = sent(box, "mcb_auto_start")
                box.mcus[0].sent.clear()
                printer.start_print(PRINT)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(sent(box, "mcb_auto_start"), [])
                self.assertEqual(len(starts), 1)
                # FEED_SPEED 40 mm/s and FEED_LENGTH 18 mm on a 0.00425 mm step, toward the toolhead, with slot0's
                # enable pin PC15.
                self.assertEqual({key: starts[0][key] for key in ("v", "lmax", "dir", "enable")},
                                 {"v": 9412, "lmax": 4235, "dir": 1, "enable": 47})
                self.assertIn(1, [params["state"] for params in sent(box, "set_limit_a")])
                self.assertGreater(printer.vendor.autofeed.feeds, 0)
                self.assertEqual(sent(box, "mcb_auto_abort"), [])
                self.assertEqual(feed(printer).armed[1], 0)
                checks.assert_no_errors(self, printer)

    def test_the_loaded_slot_is_fed_between_prints_while_paused_and_after_a_cancel(self):
        """The Plus 5, 2026-12-23: extruding by hand between prints emptied the buffer, with no feed armed."""
        scripts = {"idle": None, "paused": "PAUSE", "cancelled": "CANCEL_PRINT", "complete": "M400"}
        for printer_id in PRINTERS:
            for state, script in scripts.items():
                with self.subTest(printer=printer_id, state=state):
                    printer, box = printer_with_box(printer_id)
                    if script is not None:
                        printer.start_print("\n".join(("G28", "M104 S220", "M109 S220", script, "")))
                        self.assertEqual(printer.status("print_stats")["state"], state)
                    settle(printer)
                    self.assertEqual(feed(printer).armed[1], 0)
                    before = printer.vendor.autofeed.feeds
                    box.set_buffer(asking=True)
                    settle(printer, 1.)
                    box.set_buffer(asking=False)
                    settle(printer)
                    fed = printer.vendor.autofeed.feeds - before
                    self.assertIn(fed, (2, 3))
                    settle(printer, 10.)
                    self.assertEqual(printer.vendor.autofeed.feeds - before, fed)
                    self.assertEqual(printer.status("print_stats")["state"], state if script else "standby")
                    checks.assert_no_errors(self, printer)

    def test_a_loads_purge_is_fed_and_the_feed_is_off_while_the_box_moves_the_filament(self):
        """The Plus 5, 2026-12-23: a load between prints purged 100 mm with no feed armed, which emptied the buffer."""
        for printer_id in PRINTERS:
            for paused in (False, True):
                for fills in (True, False):
                    with self.subTest(printer=printer_id, paused=paused, fills=fills):
                        printer, box = printer_with_box(printer_id, inlets=frozenset(("slot0", "slot1")))
                        if paused:
                            printer.start_print("\n".join(("G28", "M104 S220", "M109 S220", "PAUSE", "")))
                        state = printer.status("print_stats")["state"]
                        self.assertEqual(state == "paused", paused)
                        settle(printer)
                        self.assertEqual(feed(printer).armed[1], 0)
                        autofeed = printer.vendor.autofeed
                        before = autofeed.feeds
                        box.mcus[0].sent.clear()
                        steps, armed = [], []

                        def watch(eventtime):
                            armed_on = feed(printer).armed
                            step = printer.lookup_object("vo_box_motion").task["current_step"]
                            if step in ("BOX_UNLOAD", "BOX_LOAD") and armed_on is not None:
                                steps.append((step, armed_on[1]))
                            if armed_on is not None and armed_on[1] == 1:
                                # The purge draws from the buffer, which fills with the third push.
                                asking = not (fills and autofeed.feeds - before >= 3)
                                if asking != bool(armed):
                                    armed[:] = [True] if asking else []
                                    box.set_buffer(asking=asking)
                                if not asking:
                                    return printer.reactor.NEVER
                            return eventtime + .1
                        printer.reactor.register_timer(watch, printer.reactor.monotonic())
                        printer.command("LOAD_FILAMENT_CONTROL SLOT=1")
                        self.assertEqual(printer.variables()["last_load_slot"], "slot1")
                        # Off from the cut until the load has the filament in the extruder.
                        self.assertLessEqual(set(steps), {("BOX_LOAD", 1)})
                        settle(printer, 10.)
                        starts = box.commands("mcb_auto_start")
                        self.assertEqual([start.params["enable"] for start in starts], [32])
                        # A buffer that never fills stops the feed after eight pushes, in the ninth, with no error.
                        self.assertEqual(autofeed.feeds - before, 3 if fills else 9)
                        self.assertEqual(feed(printer).armed is not None, fills)
                        self.assertEqual(len([command for command in printer.trace if command.name == "PAUSE"]),
                                         int(paused))
                        self.assertEqual(printer.status("print_stats")["state"], state)
                        checks.assert_no_errors(self, printer)

    def test_an_unload_leaves_the_feed_off(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer, box = printer_with_box(printer_id)
                settle(printer)
                self.assertEqual(feed(printer).armed[1], 0)
                box.mcus[0].sent.clear()
                printer.command("UNLOAD_FILAMENT_CONTROL SLOT=0")
                settle(printer)
                self.assertEqual(printer.variables()["last_load_slot"], "slot16")
                self.assertEqual(sent(box, "mcb_auto_start"), [])
                self.assertIsNone(feed(printer).armed)
                checks.assert_no_errors(self, printer)

    def test_a_jog_of_the_fed_slot_is_followed_by_its_feed(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer, box = printer_with_box(printer_id)
                settle(printer)
                box.mcus[0].sent.clear()
                printer.command("VO_BOX_SLOT_JOG SLOT=0 DISTANCE=5")
                names = [command.name for command in box.commands()]
                self.assertIn("mcb_auto_abort", names)
                settle(printer)
                self.assertEqual(box.commands()[-1].name, "mcb_auto_start")
                self.assertEqual(feed(printer).armed[1], 0)
                checks.assert_no_errors(self, printer)

    def test_a_slot_moves_after_its_feed_and_after_an_abort(self):
        # The Box switches the slot's motor off as it's armed, after each push, and on every abort, and Klipper isn't
        # told. The tool change's unload and the load after it, and the reload while paused, still move the slots.
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer, box = printer_with_box(printer_id, inlets=frozenset(("slot0", "slot1")))
                states = []
                printer.gcode.register_command("TEST_MOTORS", lambda gcmd: states.append(box.unpowered()))
                printer.start_print("\n".join(("G28", "M104 S220", "M109 S220", PRINT, "TEST_MOTORS", "T1", "TEST_MOTORS",
                                               PRINT, "TEST_MOTORS", "T0", "TEST_MOTORS", PRINT, "TEST_MOTORS", "")))
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(states, [[]] * 5)
                self.assertEqual(box.unpowered(), [])
                self.assertTrue(box.filaments["slot0"].sees("toolhead"))
                self.assertFalse(box.filaments["slot1"].sees("hub"))
                checks.assert_no_errors(self, printer)

    def test_a_cancel_while_the_buffer_asks_isnt_a_tangle(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer, box = printer_with_box(printer_id)
                # Cancelled from the file while the buffer still asks, with the feed running.
                printer.start_print(PRINT.replace("TEST_BUFFER ASK=0", "CANCEL_PRINT"))
                self.assertEqual(printer.status("print_stats")["state"], "cancelled")
                settle(printer, 10.)
                self.assertNotIn(WRAP, " ".join(printer.responses.errors))
                self.assertIsNone(feed(printer).armed)
                checks.assert_no_errors(self, printer)

    def test_a_tangled_spool_stops_the_feed_and_pauses_naming_the_slot(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer, box = printer_with_box(printer_id)
                printer.start_print(STUCK)
                self.assertEqual(printer.status("print_stats")["state"], "paused")
                self.assertIn("!! Code:%s; Message:Detected wrapping filament,please check the filament." % (WRAP,),
                              printer.responses.errors)
                self.assertEqual(len(sent(box, "mcb_auto_start")), 1)
                # Eight pushes of about half a second each, well before the print's twelve-second dwell ends.
                self.assertLess(stopped_after(box), 6.)
                if printer_id in FIRMWARE:
                    # The Q2's PAUSE sets no "pausing" main status, which vo_box_runout_continue takes QIDI's tangle
                    # pause from.
                    runout = printer.status("vo_box_runout_continue")
                    self.assertEqual((runout["cause"], runout["tangled"]), ("tangled", [0]))
                # Valve Oil reports the code, not QIDI's Box code.
                self.assertEqual(printer.vendor.codes, [])
                printer.responses.lines[:] = [line for line in printer.responses.lines if WRAP not in line]
                checks.assert_no_errors(self, printer)

    def test_the_spools_tail_stops_the_feed_and_leaves_the_runout_to_the_toolhead_sensor(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer, box = printer_with_box(printer_id)
                printer.vendor.inlets.discard("slot0")
                printer.vendor.steppers["slot0"].r_endstop_state = 1
                printer.start_print(STUCK)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertNotIn(WRAP, " ".join(printer.responses.errors))
                self.assertEqual(len(sent(box, "mcb_auto_start")), 1)
                self.assertLess(stopped_after(box), 6.)
                checks.assert_no_errors(self, printer)

    def test_a_box_without_the_valve_oil_box_firmware_is_left_out_of_the_feed(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer, box = printer_with_box(printer_id, box_hardware.QIDI_FIRMWARE)
                printer.start_print(PRINT)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(sent(box, "mcb_auto_start"), [])
                warnings = [warning["id"] for warning in feed(printer).printer_warnings()]
                self.assertIn("box_firmware_not_valve_oil_box1", warnings)
                checks.assert_no_errors(self, printer)
