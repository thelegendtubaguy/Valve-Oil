from __future__ import annotations

import fcntl
import fnmatch
import json
import unittest
from pathlib import Path
from unittest import mock

from installer.runtime import box_config
from installer.tests.helpers import REPO_ROOT, _JsonResponse, moonraker_http, temp_path

MONITOR = box_config.monitor()


class Printer:
    """printer_data and /dev/serial/by-id, with a clock the monitor's waits advance and events at given times."""

    def __init__(self, box_cfg: str):
        root = temp_path("box-monitor-")
        self.data = root / "printer_data"
        (self.data / "config").mkdir(parents=True)
        self.box_cfg = self.data / "config/box.cfg"
        self.box_cfg.write_text(box_cfg, encoding="utf-8")
        self.by_id = root / "by-id"
        self.by_id.mkdir()
        (self.by_id / "usb-Klipper_QIDI_MAIN_V2_1.0.12_M41N-if00").write_text("")
        self.now, self.events, self.restarts, self.busy = 0.0, [], 0, None
        self.print_started = False  # a print that started after the monitor's idle check

    def box(self, serial: str) -> str:
        return str(self.by_id / f"usb-Klipper_QIDI_BOX_V2_1.2.1_{serial}-if00")

    def plug(self, *serials: str) -> None:
        for serial in serials:
            Path(self.box(serial)).write_text("")

    def unplug(self, *serials: str) -> None:
        for serial in serials:
            Path(self.box(serial)).unlink()

    def at(self, seconds: float, action) -> None:
        self.events.append((self.now + seconds, action))

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        for event in [event for event in self.events if event[0] <= self.now]:
            self.events.remove(event)
            event[1]()

    def run(self):
        def restart():
            if self.print_started:
                raise MONITOR.PrintRunning("a print is running or paused")
            self.restarts += 1

        return MONITOR.run(str(self.data), boxes_now=lambda: MONITOR.connected(str(self.by_id)),
                           busy=lambda: self.busy, restart=restart,
                           clock=lambda: self.now, sleep=self.sleep, say=lambda message: None,
                           by_id=str(self.by_id))

    def record(self) -> dict:
        return json.loads((self.data / MONITOR.RECORD).read_text())["boxes"]

    def waiting(self) -> dict | None:
        path = self.data / MONITOR.STATE
        return json.loads(path.read_text()).get("waiting") if path.exists() else None

    def left_out(self) -> list | None:
        path = self.data / MONITOR.STATE
        return json.loads(path.read_text()).get("left_out") if path.exists() else None

    def named(self, product: str, serial: str) -> str:
        return str(self.by_id / f"usb-Klipper_{product}_{serial}-if00")

    def paths(self):
        return type("Paths", (), {"printer_data_root": self.data})()


class BoxConfigTests(unittest.TestCase):
    def test_monitor_and_driver_updates_wait_for_all_active_or_unknown_print_states(self):
        from installer.runtime import closed_loop_firmware

        cases = (("printing", False, "printing"), ("paused", False, "printing"),
                 ("extracting", False, "printing"), ("standby", True, "printing"),
                 ("standby", None, "printer_state_unknown"),
                 ("standby", False, None), ("complete", False, None))
        for state, active, expected in cases:
            with self.subTest(state=state, active=active):
                status = {"print_stats": {"state": state}, "virtual_sdcard": {"is_active": active},
                          "heaters": {"available_heaters": []}, "idle_timeout": {"state": "Idle"}}
                def get(url):
                    if url.endswith("/server/info"):
                        return {"klippy_state": "ready"}
                    self.assertIn("virtual_sdcard", url)
                    return {"status": status}

                with mock.patch.object(MONITOR, "_get", side_effect=get):
                    reason = MONITOR.printer_busy()
                self.assertEqual(reason, {"printing": "a print is running",
                                          "printer_state_unknown": "the print state is unknown", None: None}[expected])
                api = closed_loop_firmware.KlipperAPI(Path("unused-test-socket"))
                with mock.patch.object(api, "state", return_value="ready"), \
                        mock.patch.object(api, "query", side_effect=lambda *names: {
                            name: status[name] for name in names if name in status}):
                    self.assertEqual(closed_loop_firmware.idle_blocker(api), expected)


    def test_box_cfg_follows_the_boxes_in_qidis_layout_and_each_box_keeps_its_number(self):
        # QIDI's touchscreen app's box.cfg for two Boxes, with their serials redacted, is exactly what Valve Oil writes.
        qidi = (REPO_ROOT / "config/box.cfg").read_text(encoding="utf-8")
        redacted = qidi.split("serial: ")[1].split("\n")[0]
        self.assertEqual(MONITOR.generate([redacted, redacted]), qidi)
        self.assertEqual(MONITOR.generate([]), "# No Box Config\n")

        # An existing printer: the Boxes keep the numbers box.cfg gives them, against the order of their names, and
        # nothing is written or restarted.
        printer = Printer("")
        printer.plug("AAA", "BBB")
        printer.box_cfg.write_text(MONITOR.generate([printer.box("BBB"), printer.box("AAA")]), encoding="utf-8")
        before = printer.box_cfg.read_text()
        printer.run()
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), (before, 0))
        self.assertEqual(printer.record(), {printer.box("BBB"): 1, printer.box("AAA"): 2})
        self.assertEqual(oct((printer.data / MONITOR.RECORD).stat().st_mode & 0o777), "0o600")

        # A Box board reset drops both Boxes off USB for a few seconds: the list returns to what box.cfg holds.
        printer.unplug("AAA", "BBB")
        printer.at(1.0, lambda: printer.plug("BBB"))
        printer.at(4.0, lambda: printer.plug("AAA"))
        printer.run()
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), (before, 0))

        # Box 1 is disconnected: box.cfg lists Box 2 alone, without a gap, and Klipper restarts once.
        printer.unplug("BBB")
        printer.run()
        self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate([printer.box("AAA")]))
        self.assertEqual(printer.restarts, 1)
        self.assertEqual((printer.data / MONITOR.PREVIOUS).read_text(), before)

        # It comes back, on whatever port: both Boxes have their numbers and slots again.
        printer.plug("BBB")
        printer.run()
        self.assertEqual(printer.box_cfg.read_text(), before)

        # A new Box takes the lowest number no connected Box has: Box 1's while Box 1 is away.
        printer.unplug("BBB")
        printer.plug("CCC")
        printer.run()
        self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate([printer.box("CCC"), printer.box("AAA")]))
        self.assertEqual(printer.record(), {printer.box("CCC"): 1, printer.box("AAA"): 2})

        # Every Box gone.
        printer.unplug("AAA", "CCC")
        printer.run()
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), ("# No Box Config\n", 4))

    def test_a_box_whose_firmware_klipper_cant_use_is_left_out_and_named(self):
        # Issue #836: a second Box on firmware older than QIDI's 02.03.01.21 lacks the auto-feed commands QIDI's
        # box_autofeed configures on every Box in the other printers' layout, so with it in box.cfg Klipper stopped at
        # its start and the printer couldn't print with the first Box either.
        printer = Printer("# No Box Config\n")
        printer.plug("AAA")
        maker = printer.named("QIDI_BOX_V1_1.1.1", "NEW")
        Path(maker).write_text("")
        self.assertEqual(printer.run(), "box.cfg now lists 1 Box; Klipper restarted; Box 2 is left out")
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), (MONITOR.generate([printer.box("AAA")]), 1))
        # Klipper's printer warnings name it by its number and USB product, never its serial number.
        self.assertEqual(printer.left_out(), [{"number": 2, "product": "QIDI_BOX_V1_1.1.1"}])
        self.assertNotIn("NEW", (printer.data / MONITOR.STATE).read_text())
        # Every firmware but the Valve Oil Box firmware's USB product is left out, on every printer: QIDI's Q2 image
        # 02.03.01.13, older images named by their version, and any product no release knows yet.
        for product in ("QIDI_BOX_V2_1.1.3", "02.03.00.11", "QIDI_BOX_V3_1.0.0"):
            self.assertFalse(MONITOR.klipper_can_use(printer.named(product, "X")), product)
        self.assertTrue(MONITOR.klipper_can_use(printer.box("X")))

        # The monitor runs again, as at boot. Nothing changes, and the Box is still named.
        self.assertEqual(printer.run(), "box.cfg already lists the Boxes; Box 2 is left out")
        self.assertEqual((printer.restarts, printer.left_out()), (1, [{"number": 2, "product": "QIDI_BOX_V1_1.1.1"}]))
        # box-firmware.sh and the installer find it as the monitor numbers it, and the firmware update's box.cfg
        # leaves it out too.
        paths = printer.paths()
        self.assertEqual(box_config.left_out(paths, [1], by_id=str(printer.by_id)), [(2, maker)])
        self.assertEqual(box_config.write_for_connected(paths, by_id=str(printer.by_id)), 1)
        self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate([printer.box("AAA")]))

        # Flashed to firmware Klipper can use, it comes back under a new name with its serial number and number, and
        # Klipper restarts with both Boxes.
        Path(maker).unlink()
        printer.plug("NEW")
        printer.run()
        self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate([printer.box("AAA"), printer.box("NEW")]))
        self.assertEqual((printer.restarts, printer.left_out()), (2, None))
        self.assertEqual(box_config.left_out(paths, [1, 2], by_id=str(printer.by_id)), [])

        # A Box left out while a print runs changes neither box.cfg nor Klipper, and is named at once.
        printer.unplug("NEW")
        printer.busy = "a print is running"
        printer.box_cfg.write_text(MONITOR.generate([printer.box("AAA")]), encoding="utf-8")
        Path(maker).write_text("")
        printer.run()
        self.assertEqual((printer.restarts, printer.waiting()), (2, None))
        self.assertEqual(printer.left_out(), [{"number": 2, "product": "QIDI_BOX_V1_1.1.1"}])
        # Unplugged, it is no longer named, and nothing restarts.
        Path(maker).unlink()
        printer.run()
        self.assertEqual((printer.restarts, printer.left_out()), (2, None))
        self.assertFalse((printer.data / MONITOR.STATE).exists())

        # The reporter's printer. A box.cfg written before this release lists the Box, and Klipper stopped on it, so
        # Moonraker reports no print. The monitor writes box.cfg without it and restarts Klipper.
        printer.busy = None
        Path(maker).write_text("")
        printer.box_cfg.write_text(MONITOR.generate([printer.box("AAA"), maker]), encoding="utf-8")
        printer.run()
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), (MONITOR.generate([printer.box("AAA")]), 3))
        # A print running meanwhile holds the change, and the warning names both the change and the Box.
        printer.box_cfg.write_text(MONITOR.generate([printer.box("AAA"), maker]), encoding="utf-8")
        printer.busy = "a print is running"

        def print_ends():
            self.assertEqual(printer.waiting(), {"reason": "a print is running", "boxes": 2})
            self.assertEqual(printer.left_out(), [{"number": 2, "product": "QIDI_BOX_V1_1.1.1"}])
            printer.busy = None

        printer.at(600, print_ends)
        printer.run()
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), (MONITOR.generate([printer.box("AAA")]), 4))
        self.assertEqual((printer.waiting(), printer.left_out()), (None, [{"number": 2, "product": "QIDI_BOX_V1_1.1.1"}]))

        # A box.cfg in another layout is the operator's, so nothing is left out of it, and nothing is named.
        edited = MONITOR.generate([printer.box("AAA")]) + "[include my_box.cfg]\n"
        printer.box_cfg.write_text(edited, encoding="utf-8")
        printer.run()
        self.assertEqual((printer.box_cfg.read_text(), printer.left_out()), (edited, None))
        self.assertEqual(box_config.left_out(paths, [1], by_id=str(printer.by_id)), [])

    def test_mcu_id_and_save_config_backups_are_kept_as_qidis_app_kept_them(self):
        printer = Printer("# No Box Config\n")
        printer.plug("AAA")
        mainboard = printer.by_id / "usb-Klipper_QIDI_MAIN_V2_1.0.12_M41N-if00"
        mcu_id = printer.data / "config/MCU_ID.cfg"
        mcu_id.write_text("[mcu]\nserial: /dev/serial/by-id/usb-Klipper_QIDI_MAIN_V2_1.0.11_M41N-if00\n"
                          "restart_method: command\n")
        backup = printer.data / "config/printer-20261120_054123.cfg"
        kept = [printer.data / "config/printer.cfg", printer.data / "config/my-printer-20261120.cfg"]
        for path in (backup, *kept):
            path.write_text("[printer]\n")

        # The app's exact file for the mainboard connected, and the backups go. Klipper restarts once, for the Box's
        # box.cfg, and not for MCU_ID.cfg, as the app didn't.
        printer.run()
        self.assertEqual(mcu_id.read_text(), f"[mcu]\nserial: {mainboard}\nrestart_method: command\n")
        self.assertFalse(backup.exists())
        self.assertTrue(all(path.exists() for path in kept))
        self.assertEqual(printer.restarts, 1)

        # Without a mainboard on USB, as on a Smart 5 whose mainboard is on a UART, nothing is touched.
        mainboard.unlink()
        backup.write_text("[printer]\n")
        printer.run()
        self.assertIn("1.0.12", mcu_id.read_text())
        self.assertTrue(backup.exists())

    def test_a_box_change_waits_for_an_idle_printer_and_for_board_work(self):
        printer = Printer("# No Box Config\n")
        printer.plug("AAA")
        lock = (printer.data / MONITOR.INSTALLER_LOCK).open("a+")
        self.addCleanup(lock.close)
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        printer.busy = "a print is running"

        def install_ends():
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

        def print_ends():
            # Meanwhile nothing changed, and a printer warning said why.
            self.assertEqual(printer.box_cfg.read_text(), "# No Box Config\n")
            self.assertEqual(printer.waiting(), {"reason": "a print is running", "boxes": 1})
            printer.busy = None

        printer.at(60, install_ends)
        printer.at(600, print_ends)
        printer.run()
        self.assertGreaterEqual(printer.now, 600)
        self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate([printer.box("AAA")]))
        self.assertEqual(printer.restarts, 1)
        self.assertIsNone(printer.waiting())

        # A firmware update or a board waiting for its rescue owns the boards until it ends.
        printer.unplug("AAA")
        rescue = printer.data / ".vo_box_firmware_pending.json"
        rescue.write_text("{}")
        printer.at(30, rescue.unlink)
        printer.run()
        self.assertGreaterEqual(printer.now, 630)
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), ("# No Box Config\n", 2))

    def test_a_print_started_after_the_idle_check_holds_klippers_restart_until_it_ends(self):
        # box.cfg is written once the printer is idle; a print that starts before the restart isn't ended by it.
        printer = Printer("# No Box Config\n")
        printer.plug("AAA")
        printer.print_started = True
        printer.at(900, lambda: setattr(printer, "print_started", False))
        printer.run()
        self.assertGreaterEqual(printer.now, 900)
        self.assertEqual(printer.restarts, 1)
        self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate([printer.box("AAA")]))

    def test_klipper_is_restarted_only_when_moonraker_reports_no_print(self):
        printing = {"print_stats": {"state": "standby"}, "virtual_sdcard": {"is_active": True}}
        cases = (("ready", printing, True), ("ready", {"print_stats": {"state": "paused"},
                                                      "virtual_sdcard": {"is_active": False}}, True),
                 ("ready", {"print_stats": {"state": "standby"}}, True),  # no print state: fails closed
                 ("ready", {"print_stats": {"state": "standby"}, "virtual_sdcard": {"is_active": False}}, False),
                 ("shutdown", printing, False))
        for klippy_state, status, refused in cases:
            restarts = []

            def urlopen(request, timeout=0):
                url = getattr(request, "full_url", str(request))
                if "/machine/services/restart" in url:
                    restarts.append(url)
                    return _JsonResponse({"result": "ok"})
                if "/server/info" in url:
                    return _JsonResponse({"result": {"klippy_state": klippy_state}})
                return _JsonResponse({"result": {"status": status}})

            with self.subTest(klippy_state=klippy_state, status=status), moonraker_http(urlopen) as moonraker:
                if refused:
                    with self.assertRaises(MONITOR.PrintRunning):
                        MONITOR.restart_klipper(moonraker)
                else:
                    MONITOR.restart_klipper(moonraker)
                self.assertEqual(len(restarts), 0 if refused else 1)

    def test_box_cfg_is_left_to_the_operator_when_valve_oil_doesnt_own_it(self):
        # QIDI's firmware package installs a box.cfg of comments, which lists no Box.
        printer = Printer("# [include box1.cfg]\r\n# [include box2.cfg]\r\n# [include box3.cfg]\r\n# [include box4.cfg]")
        printer.plug("AAA")
        printer.run()
        self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate([printer.box("AAA")]))
        # A box.cfg in another layout, such as one edited by hand, stays as it is.
        edited = MONITOR.generate([printer.box("AAA")]) + "[include my_box.cfg]\n"
        printer.box_cfg.write_text(edited, encoding="utf-8")
        printer.unplug("AAA")
        printer.run()
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), (edited, 1))

    def test_a_box_keeps_its_number_when_its_firmware_changes_its_usb_name(self):
        # Flashing a Q2's Boxes from QIDI's 02.03.01.13 to the Valve Oil build renames them on USB (QIDI_BOX_V2_1.1.3
        # to QIDI_BOX_V2_1.2.1) while their serial numbers stay. Numbering the new names afresh would hand Box 1's slots
        # to Box 2 here, since BBB's new name sorts first.
        def named(product, serial):
            return str(printer.by_id / f"usb-Klipper_QIDI_BOX_V2_{product}_{serial}-if00")

        printer = Printer("")
        old = [named("1.1.3", "ZZZ"), named("1.1.3", "BBB")]
        for path in old:
            Path(path).write_text("")
        printer.box_cfg.write_text(MONITOR.generate(old, MONITOR.Q2_EXTRAS_TEMPLATE), encoding="utf-8")
        # Until they are flashed both are left out, and keep the numbers QIDI's box.cfg gave them.
        printer.run()
        self.assertEqual(printer.record(), {old[0]: 1, old[1]: 2})
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), ("# No Box Config\n", 1))
        # Both Boxes are flashed at once and come back under their new names.
        new = [named("1.2.1", "ZZZ"), named("1.2.1", "BBB")]
        for before, after in zip(old, new):
            Path(before).unlink()
            Path(after).write_text("")
        printer.run()
        self.assertEqual(printer.record(), {new[0]: 1, new[1]: 2})
        self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate(new))
        # Restored to QIDI's firmware, Box 2 is left out, and keeps its number for when it is flashed again.
        Path(new[1]).unlink()
        Path(old[1]).write_text("")
        printer.run()
        self.assertEqual(printer.record(), {new[0]: 1, new[1]: 2})
        self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate(new[:1]))
        self.assertEqual(printer.left_out(), [{"number": 2, "product": "QIDI_BOX_V2_1.1.3"}])
        Path(old[1]).unlink()
        Path(new[1]).write_text("")
        printer.run()
        self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate(new))
        # A new Box still takes the lowest number no connected Box has, and a name without a serial number matches
        # no recorded Box.
        Path(new[0]).unlink()
        added = named("1.2.1", "CCC")
        Path(added).write_text("")
        printer.run()
        self.assertEqual(printer.record(), {added: 1, new[1]: 2})
        self.assertEqual([MONITOR.usb_serial(name) for name in (
            "usb-Klipper_QIDI_BOX_V2_1.2.1_B0X1-if00", "usb-Klipper_02.03.00.11_3F2A-if00", "usb-Klipper-if00",
            "usb-Klipper_QIDI_BOX_V2_1.2.1_B0X1")], ["B0X1", "3F2A", None, None])

    def test_box_cfg_has_one_layout_on_every_printer(self):
        # Every printer's box.cfg has [box_autofeed] for Valve Oil's feed and no buffer_pin, the Q2's and Q2C's too.
        # The layout doesn't depend on the printer, so these tests' printers have nothing naming them.
        two = MONITOR.generate(["/dev/serial/by-id/a", "/dev/serial/by-id/b"])
        self.assertIn("[box_extras]\nb_button_pin : ^mcu_box2:PB1\n", two)
        self.assertIn("[box_autofeed]\nlimit_pin:^!mcu_box2:PB0\n", two)
        self.assertNotIn("buffer_pin", two)

    def test_a_q2s_box_cfg_in_qidis_layout_is_written_again_in_valve_oils_when_idle(self):
        # The Q2's Box runs QIDI's 1.1.3 firmware, whose USB product string differs from the other printers' Boxes.
        q2_box = "usb-Klipper_QIDI_BOX_V2_1.1.3_Q2B0X-if00"
        others = ["usb-Klipper_QIDI_MAIN_V2_1.0.12_M41N-if00", "usb-Klipper_stm32f103xe_THR-if00",
                  "usb-Klipper_rp2040_ACC-if00", "usb-1a86_USB_Serial-if00-port0"]
        self.assertTrue(MONITOR.is_box(q2_box))
        self.assertTrue(MONITOR.is_box("usb-Klipper_QIDI_BOX_V2_1.2.1_B0X1-if00"))
        self.assertEqual([name for name in others if MONITOR.is_box(name)], [])
        # udev's model is the USB product string: the rule's Box lines start the monitor for the Q2 Box and no other
        # board, so an unflashed Q2 Box is still named.
        models = [line.split('ENV{ID_MODEL}=="')[1].split('"')[0]
                  for line in box_config.RULE_CONTENT.splitlines() if 'ACTION=="add|remove"' in line]
        self.assertTrue(any(fnmatch.fnmatchcase("QIDI_BOX_V2_1.1.3", model) for model in models))
        self.assertFalse(any(fnmatch.fnmatchcase(other, model) for model in models
                             for other in ("QIDI_MAIN_V2_1.0.12", "stm32f103xe", "rp2040")))

        # The Q2's app writes buffer_pin into [box_extras] and no [box_autofeed]. Its box.cfg for one Box, read on a
        # Q2 with the serial redacted, is one Valve Oil recognizes and writes again.
        qidi = (REPO_ROOT / "installer/tests/fixtures/qidi_box/q2-box.cfg").read_text(encoding="utf-8")
        redacted = qidi.split("serial: ")[1].split("\n")[0]
        self.assertEqual(MONITOR.generate([redacted], MONITOR.Q2_EXTRAS_TEMPLATE), qidi)
        self.assertEqual(MONITOR.parse(qidi, MONITOR.Q2_EXTRAS_TEMPLATE), [redacted])
        self.assertIsNone(MONITOR.parse(qidi))
        self.assertTrue(MONITOR.owned(qidi))

        # A Q2 whose Box is on the Valve Oil Box firmware, with QIDI's box.cfg naming it: the file is written in the
        # shared layout, and Klipper restarted, only once no print runs or is paused.
        printer = Printer("")
        printer.plug("AAA")
        printer.box_cfg.write_text(qidi.replace(redacted, printer.box("AAA")), encoding="utf-8")
        printer.busy = "a print is running"

        def print_ends():
            self.assertEqual(printer.box_cfg.read_text(), qidi.replace(redacted, printer.box("AAA")))
            self.assertEqual((printer.restarts, printer.waiting()), (0, {"reason": "a print is running", "boxes": 1}))
            printer.busy = None

        printer.at(600, print_ends)
        self.assertEqual(printer.run(), "box.cfg now lists 1 Box; Klipper restarted")
        self.assertGreaterEqual(printer.now, 600)
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), (MONITOR.generate([printer.box("AAA")]), 1))
        self.assertEqual(printer.record(), {printer.box("AAA"): 1})
        self.assertEqual(printer.run(), "box.cfg already lists the Boxes")
        self.assertEqual(printer.restarts, 1)

        # A Q2 whose Box is still on QIDI's 02.03.01.13: it is left out until flashed and named with its USB product,
        # and Klipper starts without it, so the printer prints from the external spool.
        printer = Printer("")
        printer.box_cfg.write_text(qidi.replace(redacted, str(printer.by_id / q2_box)), encoding="utf-8")
        for name in [q2_box] + others[1:3]:
            (printer.by_id / name).write_text("")
        self.assertEqual(printer.run(), "box.cfg now lists 0 Boxes; Klipper restarted; Box 1 is left out")
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), ("# No Box Config\n", 1))
        self.assertEqual(printer.left_out(), [{"number": 1, "product": "QIDI_BOX_V2_1.1.3"}])
        # It keeps the number QIDI's box.cfg gave it, and box-firmware.sh finds it there.
        self.assertEqual(printer.record(), {str(printer.by_id / q2_box): 1})
        self.assertEqual(box_config.left_out(printer.paths(), [], by_id=str(printer.by_id)),
                         [(1, str(printer.by_id / q2_box))])

        # After QIDI's package resets box.cfg, the firmware update lists the flashed Q2 Box in the shared layout and
        # leaves an unflashed one out, and the monitor then leaves the file as it is.
        for flashed in (True, False):
            with self.subTest(flashed=flashed):
                printer = Printer("# [include box1.cfg]\r\n# [include box2.cfg]\r\n# [include box3.cfg]\r\n"
                                  "# [include box4.cfg]")
                box = printer.box("Q2B0X") if flashed else str(printer.by_id / q2_box)
                Path(box).write_text("")
                self.assertEqual(box_config.write_for_connected(printer.paths(), by_id=str(printer.by_id)),
                                 1 if flashed else 0)
                self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate([box] if flashed else []))
                self.assertEqual(printer.run(), "box.cfg already lists the Boxes" + ("" if flashed else
                                                                                     "; Box 1 is left out"))
                self.assertEqual(printer.restarts, 0)

if __name__ == "__main__":
    unittest.main()
