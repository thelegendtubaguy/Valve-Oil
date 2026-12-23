"""Valve Oil's Box feed during a print (vo_box_motion_feed). With the Valve Oil Box firmware the Box feeds the loaded
slot while the buffer asks for filament, as QIDI's box_autofeed did. Valve Oil arms the feed at print start and resume,
relays the buffer switch to it, and stops it on pause, cancel, and print end. A load's purge is fed in any state. Eight pushes in a row that leave the
buffer still asking mean the filament can't move, a tangled spool with filament at the inlet or the spool's tail with
the inlet clear."""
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
    """Seconds from the feed's start to its first stop, for a buffer that asks from then on."""
    start = box.commands("mcb_auto_start")[0].time
    return min(command.time for command in box.commands("mcb_auto_abort") if command.time >= start) - start


class BoxFeedTests(checks.FlowTestCase):
    def test_a_print_feeds_the_loaded_slot_while_the_buffer_asks_and_stops_at_the_end(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer, box = printer_with_box(printer_id)
                box.mcus[0].sent.clear()
                printer.start_print(PRINT)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                starts = sent(box, "mcb_auto_start")
                self.assertEqual(len(starts), 1)
                # FEED_SPEED 40 mm/s and FEED_LENGTH 18 mm on a 0.00425 mm step, toward the toolhead, with slot0's
                # enable pin PC15.
                self.assertEqual({key: starts[0][key] for key in ("v", "lmax", "dir", "enable")},
                                 {"v": 9412, "lmax": 4235, "dir": 1, "enable": 47})
                self.assertIn(1, [params["state"] for params in sent(box, "set_limit_a")])
                self.assertGreater(printer.vendor.autofeed.feeds, 0)
                names = [command.name for command in box.commands()]
                self.assertEqual(names[-1], "mcb_auto_abort")
                self.assertIsNone(feed(printer).armed)
                checks.assert_no_errors(self, printer)

    def test_a_loads_purge_is_fed_between_prints_and_while_paused_until_the_buffer_is_full(self):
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
                        autofeed = printer.vendor.autofeed
                        before = autofeed.feeds
                        box.mcus[0].sent.clear()
                        box.set_buffer(asking=True)

                        def full(eventtime):
                            # The buffer fills with the third push.
                            if fills and autofeed.feeds - before >= 3:
                                box.set_buffer(asking=False)
                                return printer.reactor.NEVER
                            return eventtime + .1
                        printer.reactor.register_timer(full, printer.reactor.monotonic())
                        printer.command("LOAD_FILAMENT_CONTROL SLOT=1")
                        self.assertEqual(printer.variables()["last_load_slot"], "slot1")
                        starts = box.commands("mcb_auto_start")
                        self.assertEqual([start.params["enable"] for start in starts], [32])
                        # A buffer that never fills stops the feed after eight pushes, in the ninth, with no error.
                        self.assertEqual(autofeed.feeds - before, 3 if fills else 9)
                        self.assertEqual(len([command for command in printer.trace if command.name == "PAUSE"]),
                                         int(paused))
                        self.assertEqual(box.commands()[-1].name, "mcb_auto_abort")
                        self.assertIsNone(feed(printer).armed)
                        self.assertEqual(printer.status("print_stats")["state"], state)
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

    def test_pause_stops_the_feed_and_resume_arms_it_again(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer, box = printer_with_box(printer_id)
                printer.start_print(PRINT.replace("G4 P1000", "G4 P1000\nPAUSE"))
                self.assertEqual(printer.status("print_stats")["state"], "paused")
                self.assertEqual(box.commands()[-1].name, "mcb_auto_abort")
                self.assertIsNone(feed(printer).armed)
                box.mcus[0].sent.clear()
                printer.command("RESUME")
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(len(sent(box, "mcb_auto_start")), 1)
                self.assertEqual(box.commands()[-1].name, "mcb_auto_abort")
                checks.assert_no_errors(self, printer)

    def test_cancel_stops_the_feed(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer, box = printer_with_box(printer_id)
                # Cancelled from the file while the buffer still asks, with the feed running.
                printer.start_print(PRINT.replace("TEST_BUFFER ASK=0", "CANCEL_PRINT"))
                self.assertEqual(printer.status("print_stats")["state"], "cancelled")
                self.assertEqual(len(sent(box, "mcb_auto_start")), 1)
                self.assertEqual(box.commands()[-1].name, "mcb_auto_abort")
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
