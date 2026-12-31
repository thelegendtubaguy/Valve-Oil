from __future__ import annotations

import logging
import os
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

from installer.tests.helpers import REPO_ROOT, load_source
from installer.tests.klipper_fakes import Reactor, load_extra
from installer.tests.klipper.test_save_variables_fast import (
    PRINTER_CFG, ConfigError, Klipper, SaveCommand, load_configfile, parse_config, split_autosave,
)


# Valve Oil's Klipper's G-code dispatcher, whose register_command keeps a handler as Klipper does.
GCODE = load_source("pending_valve_oil_gcode", REPO_ROOT / "klipper/klippy/gcode.py")


class StatusPrinter(Klipper):
    command_error = ConfigError

    def __init__(self, module, cfg, before_load=None):
        self.module, self.cfg = module, cfg
        # Klipper's own G-code dispatcher, which registers each command as Klipper does.
        self.ready_gcode_handlers, self.base_gcode_handlers, self.gcode_help = {}, {}, {}
        self.register_command = types.MethodType(GCODE.GCodeDispatch.register_command, self)
        self.is_traditional_gcode = types.MethodType(GCODE.GCodeDispatch.is_traditional_gcode, self)
        self._build_status_commands = lambda: None
        self._get_extended_params = lambda gcmd: gcmd
        self.reactor = Reactor()
        # A command that waits pauses, which is when Klipper's other work, and the save thread, get to run.
        self.pauses = []
        self.paused = threading.Event()
        self.reactor.on_pause = self.pause
        self.console, self.restarts = [], []
        self.commands = self.ready_gcode_handlers
        self.configfile = module.configfile.PrinterConfig(self)
        self.fileconfig = self.configfile.read_main_config().fileconfig
        if before_load is not None:
            before_load(self)
        self.extra = module.load_config(self)

    def lookup_object(self, name):
        return self if name == "gcode" else self.configfile

    def pause(self, waketime):
        self.pauses.append(threading.current_thread())
        self.paused.set()
        thread = self.module._save_thread
        if thread is not None:
            thread.join(5)

    def request_restart(self, command):
        self.restarts.append(command)

    def run(self, command, **params):
        self.commands[command](SaveCommand(self, params, error=ConfigError))

    def finish_saves(self):
        thread = self.module._save_thread
        if thread is not None:
            thread.join(5)
            if thread.is_alive():
                raise AssertionError("background save did not finish")

    def callbacks(self):
        callbacks, self.reactor.callbacks = self.reactor.callbacks, []
        for callback in callbacks:
            callback(self.reactor.now)


class PendingConfigTest(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "printer.cfg"
        self.path.write_text(PRINTER_CFG)
        self.module = load_extra("background_save_config", stand_ins={"configfile": load_configfile()})
        self.printer = StatusPrinter(self.module, self.path)
        # SAVE_CONFIG_QD's sync.
        system = mock.patch.object(os, "system")
        system.start()
        self.addCleanup(system.stop)
        self.addCleanup(self.printer.finish_saves)
        self.config = self.printer.configfile

    def pending(self):
        status = self.config.get_status(0)
        self.assertEqual(status["save_config_pending"], bool(status["save_config_pending_items"]))
        return status["save_config_pending_items"]

    def save(self):
        self.printer.run("VO_SAVE_CONFIG_QD")
        self.printer.finish_saves()
        self.printer.callbacks()

    def native_save(self):
        # QIDI's handler writes on the main loop; the read-back that confirms it runs in the save thread.
        self.printer.run("SAVE_CONFIG_QD")
        self.printer.finish_saves()
        self.printer.callbacks()

    def disk(self):
        _regular, saved = split_autosave(self.path.read_text())
        values = parse_config(saved, self.path.parent).fileconfig
        return {s: dict(values.items(s)) for s in values.sections()}

    def test_identical_and_reverted_values_are_not_pending(self):
        self.config.set("probe", "z_offset", "0.100")
        self.assertEqual(self.pending(), {})
        self.config.set("probe", "z_offset", "0.250")
        self.assertEqual(self.pending(), {"probe": {"z_offset": "0.250"}})
        self.config.set("probe", "z_offset", "0.100")
        self.assertEqual(self.pending(), {})

    def test_value_already_saved_outside_autosave_is_not_pending(self):
        self.config.set("probe", "pin", "PB1")
        self.assertEqual(self.pending(), {})

    def test_added_then_removed_section_is_not_pending(self):
        self.config.set("bed_mesh trial", "points", "0.1, 0.2")
        self.config.remove_section("bed_mesh trial")
        self.assertEqual(self.pending(), {})

    def test_background_save_clears_only_after_reactor_acknowledgement(self):
        self.config.set("probe", "z_offset", "0.250")
        self.printer.run("VO_SAVE_CONFIG_QD")
        self.printer.finish_saves()
        self.assertEqual(self.disk()["probe"]["z_offset"], "0.250")
        self.assertTrue(self.pending())
        self.printer.callbacks()
        self.assertEqual(self.pending(), {})

    def test_native_save_without_restart_clears_pending(self):
        self.config.set("probe", "z_offset", "0.250")
        threads = []
        original = self.printer.extra._read_saved
        def recorded(*args):
            threads.append(threading.current_thread())
            return original(*args)
        with mock.patch.object(self.printer.extra, "_read_saved", side_effect=recorded):
            self.printer.run("SAVE_CONFIG_QD")
            self.assertEqual(self.disk()["probe"]["z_offset"], "0.250")
            self.assertTrue(self.pending())
            self.printer.finish_saves()
            self.printer.callbacks()
        self.assertEqual(self.pending(), {})
        self.assertTrue(threads)
        self.assertNotIn(threading.current_thread(), threads)

    def test_saved_multiline_mesh_is_not_pending(self):
        # bed_mesh.save_profile indents each row of points; reading printer.cfg back strips the indentation.
        points = "\n  0.100000, 0.200000\n  0.300000, 0.400000"
        for save in (self.save, self.native_save):
            with self.subTest(save=save.__name__):
                self.config.set("bed_mesh kamp", "version", "1")
                self.config.set("bed_mesh kamp", "points", points)
                self.assertIn("bed_mesh kamp", self.pending())
                save()
                self.assertEqual(self.disk()["bed_mesh kamp"]["points"], "\n0.100000, 0.200000\n0.300000, 0.400000")
                self.assertEqual(self.pending(), {})
                self.config.set("bed_mesh kamp", "points", points)
                self.assertEqual(self.pending(), {})
                self.config.remove_section("bed_mesh kamp")
                save()

    def test_keyword_arguments_reach_the_native_setter(self):
        self.config.set("probe", "z_offset", value="0.250")
        self.assertEqual(self.pending(), {"probe": {"z_offset": "0.250"}})

    def test_saved_option_missing_from_readded_section_is_pending(self):
        self.config.set("probe", "samples", "3")
        self.save()
        self.assertEqual(self.pending(), {})
        self.config.remove_section("probe")
        self.config.set("probe", "z_offset", "0.100")
        self.assertEqual(self.pending(), {"probe": {"z_offset": "0.100"}})
        self.save()
        self.assertEqual(self.disk(), {"probe": {"z_offset": "0.100"}})
        self.assertEqual(self.pending(), {})

    def test_final_saved_section_can_be_removed_and_saved(self):
        self.config.remove_section("probe")
        self.assertEqual(self.pending(), {"probe": None})
        self.save()
        self.assertEqual(self.disk(), {})
        self.assertEqual(self.pending(), {})

    def test_native_noop_does_not_acknowledge_unsaved_section_removal(self):
        self.config.remove_section("probe")
        self.printer.run("SAVE_CONFIG_QD")
        self.assertEqual(self.pending(), {"probe": None})

    def test_write_failure_preserves_pending_and_reports_error(self):
        self.config.set("probe", "z_offset", "0.250")
        before = self.path.read_text()
        with mock.patch.object(os, "replace", side_effect=OSError("write failed")):
            self.save()
        self.assertEqual(self.path.read_text(), before)
        self.assertEqual(self.pending(), {"probe": {"z_offset": "0.250"}})
        self.assertTrue(self.printer.console)

    def test_flush_failure_preserves_pending(self):
        self.config.set("probe", "z_offset", "0.250")
        with mock.patch.object(os, "fsync", side_effect=OSError("flush failed")):
            self.save()
        self.assertEqual(self.pending(), {"probe": {"z_offset": "0.250"}})
        self.assertTrue(self.printer.console)

    def test_native_flush_failure_preserves_pending(self):
        self.config.set("probe", "z_offset", "0.250")
        with mock.patch.object(self.module, "_fsync_saved", side_effect=OSError("flush failed")):
            self.printer.run("SAVE_CONFIG_QD")
        self.assertEqual(self.pending(), {"probe": {"z_offset": "0.250"}})
        self.assertTrue(self.printer.console)

    def test_newer_edits_and_reverts_survive_background_completion(self):
        for latest in ("0.300", "0.100"):
            with self.subTest(latest=latest):
                self.config.set("probe", "z_offset", "0.250")
                entered, release = threading.Event(), threading.Event()
                original = self.printer.extra._write
                def held(*args):
                    entered.set()
                    if not release.wait(5):
                        raise AssertionError("save gate was not released")
                    return original(*args)
                with mock.patch.object(self.printer.extra, "_write", side_effect=held):
                    self.printer.run("VO_SAVE_CONFIG_QD")
                    try:
                        self.assertTrue(entered.wait(5))
                        self.config.set("probe", "z_offset", latest)
                    finally:
                        release.set()
                    self.printer.finish_saves()
                self.printer.callbacks()
                self.assertEqual(self.disk()["probe"]["z_offset"], "0.250")
                self.assertEqual(self.pending(), {"probe": {"z_offset": latest}})

    def test_new_section_removal_survives_completion(self):
        self.config.set("probe", "z_offset", "0.250")
        self.printer.run("VO_SAVE_CONFIG_QD")
        self.printer.finish_saves()
        self.config.remove_section("probe")
        self.printer.callbacks()
        self.assertEqual(self.pending(), {"probe": None})

    def test_readback_failure_does_not_acknowledge_written_values(self):
        self.config.set("probe", "z_offset", "0.250")
        with mock.patch.object(self.printer.extra, "_read_saved", side_effect=OSError("read failed")):
            self.save()
        self.assertEqual(self.disk()["probe"]["z_offset"], "0.250")
        self.assertEqual(self.pending(), {"probe": {"z_offset": "0.250"}})
        self.assertTrue(self.printer.console)
        self.save()
        self.assertEqual(self.pending(), {})

    def test_failed_flush_then_revert_does_not_claim_disk_is_unchanged(self):
        self.config.set("probe", "z_offset", "0.250")
        with mock.patch.object(self.module, "_fsync_path", side_effect=OSError("directory flush failed")):
            self.save()
        self.assertEqual(self.disk()["probe"]["z_offset"], "0.250")
        self.config.set("probe", "z_offset", "0.100")
        self.assertTrue(self.config.get_status(0)["save_config_pending"])
        self.save()
        self.assertEqual(self.disk()["probe"]["z_offset"], "0.100")
        self.assertEqual(self.pending(), {})

    def test_out_of_order_background_callbacks_keep_latest_baseline(self):
        for value in ("0.250", "0.300"):
            self.config.set("probe", "z_offset", value)
            self.printer.run("VO_SAVE_CONFIG_QD")
            self.printer.finish_saves()
        self.printer.reactor.callbacks.reverse()
        self.printer.callbacks()
        self.assertEqual(self.pending(), {})
        self.config.set("probe", "z_offset", "0.250")
        self.assertEqual(self.pending(), {"probe": {"z_offset": "0.250"}})

    def test_older_callback_cannot_erase_newer_save_failure(self):
        self.config.set("probe", "z_offset", "0.250")
        self.printer.run("VO_SAVE_CONFIG_QD")
        self.printer.finish_saves()
        self.config.set("probe", "z_offset", "0.300")
        with mock.patch.object(self.module, "_fsync_saved", side_effect=OSError("flush failed")):
            self.printer.run("SAVE_CONFIG_QD")
        self.config.set("probe", "z_offset", "0.100")
        self.printer.callbacks()
        self.assertTrue(self.config.get_status(0)["save_config_pending"])
        self.save()
        self.assertEqual(self.pending(), {})

    def test_new_native_write_failure_keeps_original_exception_and_pending(self):
        self.config.set("probe", "z_offset", "0.250")
        with mock.patch.object(os, "rename", side_effect=OSError("rename failed")), \
             mock.patch.object(os, "replace", side_effect=OSError("replace failed")):
            with self.assertRaises((ConfigError, OSError)):
                self.printer.run("SAVE_CONFIG_QD")
        self.assertEqual(self.pending(), {"probe": {"z_offset": "0.250"}})

    def test_native_save_refused_before_writing_then_reverted_is_not_pending(self):
        self.config.set("probe", "z_offset", "0.250")
        before = self.path.read_text()
        with mock.patch.object(os, "rename", side_effect=OSError("rename failed")), \
             mock.patch.object(os, "replace", side_effect=OSError("replace failed")):
            with self.assertRaises((ConfigError, OSError)):
                self.printer.run("SAVE_CONFIG_QD")
        self.assertEqual(self.path.read_text(), before)
        self.config.set("probe", "z_offset", "0.100")
        self.assertEqual(self.pending(), {})
        self.assertFalse(self.config.get_status(0)["save_config_pending"])

    def test_restart_save_preserves_the_native_restart_request(self):
        self.config.set("probe", "z_offset", "0.250")
        self.printer.run("SAVE_CONFIG")
        self.assertEqual(self.disk()["probe"]["z_offset"], "0.250")
        self.assertEqual(self.pending(), {})
        self.assertEqual(self.printer.restarts, ["firmware_restart"])

    def test_save_without_restart_saves_as_save_config_qd(self):
        self.config.set("probe", "z_offset", "0.250")
        self.printer.run("SAVE_CONFIG", RESTART="0")
        self.printer.finish_saves()
        self.printer.callbacks()
        self.assertEqual(self.disk()["probe"]["z_offset"], "0.250")
        self.assertEqual(self.pending(), {})
        self.assertEqual(self.printer.restarts, [])
        replies = [message for _thread, message in self.printer.console]
        self.assertIn("// Saved without restarting. Values Klipper reads only when it starts, such as PID values and"
                      " the probe's z_offset, take effect at the next restart.", replies)

    def test_save_without_restart_with_nothing_pending_writes_nothing(self):
        before = self.path.read_text()
        self.printer.run("SAVE_CONFIG", RESTART="0")
        self.assertEqual(self.path.read_text(), before)
        self.assertEqual(self.printer.restarts, [])
        self.assertEqual([message for _thread, message in self.printer.console], ["// Nothing to save."])

    def test_save_with_restart_one_restarts(self):
        self.config.set("probe", "z_offset", "0.250")
        self.printer.run("SAVE_CONFIG", RESTART="1")
        self.assertEqual(self.disk()["probe"]["z_offset"], "0.250")
        self.assertEqual(self.printer.restarts, ["firmware_restart"])

    def test_save_restart_out_of_range_is_refused(self):
        self.config.set("probe", "z_offset", "0.250")
        before = self.path.read_text()
        with self.assertRaises(ConfigError):
            self.printer.run("SAVE_CONFIG", RESTART="2")
        self.assertEqual(self.path.read_text(), before)
        self.assertEqual(self.printer.restarts, [])

    def test_older_callback_cannot_replace_newer_native_save(self):
        self.config.set("probe", "z_offset", "0.250")
        self.printer.run("VO_SAVE_CONFIG_QD")
        self.printer.finish_saves()
        self.config.set("probe", "z_offset", "0.300")
        self.printer.run("SAVE_CONFIG_QD")
        self.printer.finish_saves()
        self.printer.reactor.callbacks.reverse()
        self.printer.callbacks()
        self.assertEqual(self.disk()["probe"]["z_offset"], "0.300")
        self.assertEqual(self.pending(), {})

    # QIDI's SAVE_CONFIG_QD, run by QIDI's calibration macros and the touchscreen's mesh, parses the include tree twice
    # and runs sync, over 2 s on the printer, longer than a heater may go without an update. It runs as it is in a
    # thread, and the command still ends only once printer.cfg is written and on storage.

    def test_qidis_save_without_restart_runs_beside_klippers_main_loop(self):
        self.config.set("probe", "z_offset", "0.250")
        synced, flushed = [], []
        flush = self.module._fsync_saved
        # The save holds until the command has paused once, so the thread is still running when the command first
        # looks, however fast the host.
        with mock.patch.object(os, "system", side_effect=lambda command: self.printer.paused.wait(5) and synced.append(
                (command, threading.current_thread()))), mock.patch.object(
                    self.module, "_fsync_saved", side_effect=lambda path: flush(path) or flushed.append(
                        threading.current_thread())):
            self.printer.run("SAVE_CONFIG_QD")
            self.assertEqual(self.disk()["probe"]["z_offset"], "0.250")
            # Flushing can take as long as the save, and is done by the time the command ends too.
            self.assertEqual(len(flushed), 1)
            self.assertNotIn(threading.current_thread(), flushed)
        self.assertEqual([command for command, _thread in synced], ["sync"])
        self.assertNotIn(threading.current_thread(), [thread for _command, thread in synced])
        self.assertTrue(self.printer.pauses)
        self.printer.finish_saves()
        self.printer.callbacks()
        self.assertEqual(self.pending(), {})

    def test_idle_garbage_collection_waits_for_the_save(self):
        # Klipper collects garbage when its main loop is idle, as it is while the command waits. The save makes
        # objects in its thread, and a full collection then would hold the main loop, so it waits for the save's end.
        reactor = self.printer.reactor
        collect = lambda eventtime, start_busy_time: True
        reactor.set_idle_notifier(collect)
        self.config.set("probe", "z_offset", "0.250")
        during = []
        with mock.patch.object(os, "system",
                               side_effect=lambda command: during.append(reactor._idle_callback(0., 0.))):
            self.printer.run("SAVE_CONFIG_QD")
        self.assertEqual(during, [False])
        self.assertIs(reactor._idle_callback, collect)

    def test_another_modules_wrapper_stays_on_the_main_loop(self):
        # Only Klipper's own handler is known to read the config and write files alone.
        def wrap(printer):
            stock = printer.register_command("SAVE_CONFIG_QD", None)
            printer.register_command("SAVE_CONFIG_QD", lambda gcmd: stock(gcmd))
        self.printer = StatusPrinter(self.module, self.path, before_load=wrap)
        self.config = self.printer.configfile
        self.config.set("probe", "z_offset", "0.250")
        threads = []
        with mock.patch.object(os, "system", side_effect=lambda command: threads.append(threading.current_thread())):
            self.printer.run("SAVE_CONFIG_QD")
        self.assertEqual(threads, [threading.current_thread()])
        self.assertEqual(self.disk()["probe"]["z_offset"], "0.250")

    def test_qidis_save_without_restart_still_stops_on_its_errors(self):
        # A pending value that an included file also sets is refused before anything is written, with QIDI's error.
        (self.path.parent / "probe.cfg").write_text("[probe]\nz_offset = 1.0\n")
        self.path.write_text("[include probe.cfg]\n" + PRINTER_CFG)
        self.config.set("probe", "z_offset", "0.250")
        before = self.path.read_text()
        with mock.patch.object(os, "system"):
            with self.assertRaises(Exception) as direct:
                self.config.autosave.cmd_SAVE_CONFIG_QD(types.SimpleNamespace(error=ConfigError))
            with self.assertRaises(Exception) as command:
                self.printer.run("SAVE_CONFIG_QD")
        self.assertEqual((type(command.exception), str(command.exception)),
                         (type(direct.exception), str(direct.exception)))
        self.assertIn("conflicts with included value", str(command.exception))
        self.assertEqual(self.path.read_text(), before)
        self.assertEqual(self.pending(), {"probe": {"z_offset": "0.250"}})
