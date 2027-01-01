from __future__ import annotations

import ast
import configparser
import copy
import logging
import os
import random
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

from installer.tests.helpers import load_source
from installer.tests.klipper_fakes import KLIPPY, CommandError, Reactor, load_extra


save_variables_fast = load_extra("save_variables_fast")

INITIAL = (
    "[Variables]\n"
    "box_count = 2\n"
    "box_drying_roll_enable = 1\n"
    "enable_box = 1\n"
    "last_load_slot = 'slot3'\n"
    "retry_step = None\n"
    "runout_0 = 0\n"
    "slot3 = 2\n"
    "vo_spoolman_spools = {'slot0': 1, 'slot1': 2}\n"
    "\n"
)


class SaveVariables:
    """QIDI's save_variables: loadVariables as shipped."""

    default_values = {"box_count": 0, "enable_box": 0}

    def __init__(self, filename):
        self.filename = filename
        self.loadVariables()

    def loadVariables(self):
        varfile = configparser.ConfigParser()
        varfile.read(self.filename)
        self.allVariables = {
            name: ast.literal_eval(val) for name, val in varfile.items("Variables")}
        for key, default in self.default_values.items():
            setattr(self, key, self.allVariables.get(key, default))


class QidiSave:
    """What a save by QIDI's Box modules leaves."""

    def __init__(self, save_variables):
        self.save_variables = save_variables
        self.saves = 0

    def save_variable(self, varname, value):
        self.saves += 1
        sv = self.save_variables
        newvars = dict(sv.allVariables)
        newvars[varname] = value
        varfile = configparser.ConfigParser()
        varfile.add_section("Variables")
        for name, val in sorted(newvars.items()):
            varfile.set("Variables", name, repr(val))
        try:
            with open(sv.filename, "w") as f:
                varfile.write(f)
        except Exception:
            raise CommandError("Unable to save variable %s as %s" % (varname, value))
        sv.loadVariables()


def state(save_vars):
    return (
        Path(save_vars.filename).read_text(encoding="utf-8"),
        [(name, type(value), repr(value)) for name, value in save_vars.allVariables.items()],
        {name: repr(getattr(save_vars, name)) for name in save_vars.default_values},
    )


class SaveVariableCommandTest(unittest.TestCase):
    def test_a_save_is_on_storage_before_it_replaces_the_file(self) -> None:
        # Renamed in unflushed, the new file can come back empty after a power cut.
        root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: [p.unlink() for p in root.iterdir()] and root.rmdir())
        path = root / "saved_variables.cfg"
        path.write_text(INITIAL, encoding="utf-8")
        fast = object.__new__(save_variables_fast.SaveVariablesFast)
        fast.save_vars, fast.original = SaveVariables(str(path)), None
        events = []
        replace = os.replace
        with mock.patch.object(os, "fsync", side_effect=lambda fd: events.append(("fsync", os.fstat(fd).st_ino))), \
                mock.patch.object(os, "replace", side_effect=lambda source, target: (
                    events.append(("replace", os.stat(source).st_ino)), replace(source, target))):
            fast.cmd_SAVE_VARIABLE(types.SimpleNamespace(get={"VARIABLE": "box_count", "VALUE": "3"}.get,
                                                         error=CommandError))
        self.assertEqual([kind for kind, _ in events], ["fsync", "replace"])
        self.assertEqual(events[0][1], events[1][1])
        self.assertEqual(fast.save_vars.allVariables["box_count"], 3)

    def test_matches_qidi_handler(self) -> None:
        root = Path(tempfile.mkdtemp())
        path = root / "saved_variables.cfg"
        path.write_text(INITIAL, encoding="utf-8")
        self.addCleanup(lambda: [p.unlink() for p in root.iterdir()] and root.rmdir())
        save_vars = SaveVariables(str(path))
        expected = Path(root / "expected.cfg")
        expected.write_text(INITIAL, encoding="utf-8")
        qidi_vars = SaveVariables(str(expected))
        fast = object.__new__(save_variables_fast.SaveVariablesFast)
        fast.save_vars = save_vars
        fast.original = None

        class Command:
            error = CommandError

            def __init__(self, params):
                self.params = params

            def get(self, name):
                return self.params[name]

        for name, value in (("last_load_slot", "'slot5'"), ("z_offset", "0.05"), ("enable_box", "1")):
            fast.cmd_SAVE_VARIABLE(Command({"VARIABLE": name, "VALUE": value}))
            QidiSave(qidi_vars).save_variable(name, ast.literal_eval(value))
            self.assertEqual(state(save_vars), state(qidi_vars))


class FailedSaveTest(unittest.TestCase):
    """Klipper shuts down on any error that isn't a command error. A save that fails is one, and leaves a file that
    Klipper can still start with."""

    REFUSED = ("'50%'", "'%(size)s'", "{'file': 'Benchy 15% infill.gcode'}", "two words", "1e999")

    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "saved_variables.cfg"
        self.addCleanup(lambda: [self.path.unlink(), self.path.parent.rmdir()])
        self.path.write_text(INITIAL, encoding="utf-8")
        self.module = load_source("vo_test_save_variables", KLIPPY / "extras/save_variables.py")

    def start(self):
        printer = types.SimpleNamespace(command_error=CommandError, lookup_object=lambda name: types.SimpleNamespace(
            register_command=lambda *args, **kwargs: None))
        return self.module.load_config(types.SimpleNamespace(
            get_printer=lambda: printer, get=lambda name: str(self.path), error=Exception))

    def test_a_failed_save_is_a_command_error_and_changes_nothing(self) -> None:
        save_vars = self.start()
        fast = object.__new__(save_variables_fast.SaveVariablesFast)
        fast.save_vars, fast.original = save_vars, save_vars.cmd_SAVE_VARIABLE
        before = dict(save_vars.allVariables)
        for save in (save_vars.cmd_SAVE_VARIABLE, fast.cmd_SAVE_VARIABLE):
            for value in self.REFUSED:
                with self.subTest(value=value, save=save.__self__.__class__.__name__):
                    params = {"VARIABLE": "odd", "VALUE": value}
                    with self.assertRaises(CommandError):
                        save(types.SimpleNamespace(get=params.get, error=CommandError))
                    self.assertEqual(self.path.read_text(encoding="utf-8"), INITIAL)
                    self.assertEqual((save_vars.allVariables, self.start().allVariables), (before, before))

    def test_text_with_a_percent_sign_is_saved_and_reads_back(self) -> None:
        save_vars = self.start()
        value = {"file": "%(size)s 100%% 5\u2030.gcode", "tools": {0: {"filament": ("PLA", "15% CF")}}, "at": [1.5, None]}
        params = {"VARIABLE": "vo_test", "VALUE": repr(save_variables_fast.without_percent(value))}
        save_vars.cmd_SAVE_VARIABLE(types.SimpleNamespace(get=params.get, error=CommandError))
        self.assertNotIn("%", self.path.read_text(encoding="utf-8"))
        self.assertEqual(save_variables_fast.with_percent(self.start().allVariables["vo_test"]), value)
        # Saved by a release that had no placeholder.
        self.assertEqual(save_variables_fast.with_percent({"file": "5\u2030.gcode"}), {"file": "5\u2030.gcode"})


QIDI_SAVE_VARIABLES = os.environ.get("VO_QIDI_SAVE_VARIABLES", "")


@unittest.skipUnless(os.path.isfile(QIDI_SAVE_VARIABLES),
                     "set VO_QIDI_SAVE_VARIABLES to a copy of QIDI's klippy/extras/save_variables.py")
class QidiSaveVariablesTest(unittest.TestCase):
    """The same saves through QIDI's own save_variables.py, which is never part of this repository, and through the
    faster save leave byte-identical files and the same values. The Q2 01.01.03.02 file has SHA-256
    4b7f1c7a0548d33ab59083a678a68bcfe7464ffbcb3ecb5eb93592d430f88160."""

    SAVES = (
        ("last_load_slot", "'slot1'"), ("last_load_slot", "'slot1'"), ("z_offset", "0.05"), ("box_count", "1"),
        ("slot_sync", "'slot0'"), ("retry_step", "None"), ("New_Key", "5"), ("new_key", "6"), ("pct", "'50%'"),
        ("nested", "{'a': [1, (2, 3)], 4: None}"), ("quote", "\"it's \\\"q\\\"\""), ("diff_mv", "0.07"),
        ("filament_slot3", "2"), ("vo_spoolman_spools", "{'slot0': 3}"),
    )

    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: [p.unlink() for p in root.iterdir()] and root.rmdir())
        self.root = root
        self.qidi = load_source("qidi_save_variables", Path(QIDI_SAVE_VARIABLES),
                                stand_ins={"requests": types.ModuleType("requests")})

    def load(self, name):
        path = self.root / name
        path.write_text(INITIAL, encoding="utf-8")
        printer = types.SimpleNamespace(
            command_error=CommandError,
            lookup_object=lambda name: types.SimpleNamespace(register_command=lambda *a, **k: None))
        config = types.SimpleNamespace(get_printer=lambda: printer, get=lambda name: str(path), error=Exception)
        return self.qidi.load_config(config)

    def fast(self, save_vars):
        fast = object.__new__(save_variables_fast.SaveVariablesFast)
        fast.save_vars = save_vars
        fast.original = save_vars.cmd_SAVE_VARIABLE
        return fast

    def test_save_variable_matches_qidi(self) -> None:
        qidi, fast_vars = self.load("qidi.cfg"), self.load("fast.cfg")
        fast = self.fast(fast_vars)

        class Command:
            error = CommandError

            def __init__(self, params):
                self.params = params

            def get(self, name):
                return self.params[name]

        for name, value in self.SAVES:
            with self.subTest(save=(name, value)):
                command = Command({"VARIABLE": name, "VALUE": value})
                errors = []
                for save in (qidi.cmd_SAVE_VARIABLE, fast.cmd_SAVE_VARIABLE):
                    try:
                        save(command)
                    except Exception as error:  # QIDI's own refusals, such as a "%" in the value
                        errors.append(type(error))
                    else:
                        errors.append(None)
                self.assertEqual(errors[1], errors[0])
                self.assertEqual(state(fast_vars), state(qidi))


class RandomSavesTest(unittest.TestCase):
    """A Box print start saves about 20 variables and a tool change about 8, so the faster save writes the file's text
    directly. Whatever mix of saves a print sends, the file and the values Klipper reports must be what QIDI's saves
    leave."""

    def test_random_saves_leave_what_qidi_leaves(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: [p.unlink() for p in root.iterdir()] and root.rmdir())
        rng = random.Random(20261208)

        class Command:
            error = CommandError

            def __init__(self, params):
                self.params = params

            def get(self, name):
                return self.params[name]

        def qidi_save(save_vars, varname, value):
            try:
                QidiSave(save_vars).save_variable(varname, value)
            except Exception as e:
                return type(e).__name__
            return None

        def random_value(depth=0):
            kind = rng.randrange(9 if depth < 2 else 6)
            if kind == 0:
                return rng.randrange(-3, 4)
            if kind == 1:
                return rng.choice((0.07, -0.0, 1e300, 2.5, 1 / 3))
            if kind == 2:
                return rng.choice(("slot3", "it's", 'say "q"', "a\nb", "tab\tx", "\u6599\u76d2", "#;=:", "", "\\"))
            if kind == 3:
                return rng.choice((None, True, False))
            if kind == 4:
                return rng.choice(("50%", {1, 2}, b"x", 3j))
            if kind == 5:
                return rng.choice((0, 1, "slot1", None))
            if kind == 6:
                return [random_value(depth + 1) for _ in range(rng.randrange(3))]
            if kind == 7:
                return tuple(random_value(depth + 1) for _ in range(rng.randrange(3)))
            return {rng.choice(("a", 1, 2.5, None)): random_value(depth + 1) for _ in range(rng.randrange(3))}

        names = ("runout_0", "slot3", "enable_box", "retry_step", "last_load_slot", "box_count", "new_key",
                 "z_offset", "vo_spoolman_spools", "diff_mv")
        for run in range(40):
            qidi_path, fast_path = root / ("qidi%d.cfg" % run), root / ("fast%d.cfg" % run)
            qidi_path.write_text(INITIAL, encoding="utf-8")
            fast_path.write_text(INITIAL, encoding="utf-8")
            qidi_vars, fast_vars = SaveVariables(str(qidi_path)), SaveVariables(str(fast_path))
            fast = object.__new__(save_variables_fast.SaveVariablesFast)
            fast.save_vars = fast_vars
            fast.original = lambda gcmd: QidiSave(fast_vars).save_variable(
                gcmd.get("VARIABLE"), ast.literal_eval(gcmd.get("VALUE")))
            for step in range(60):
                varname = rng.choice(names)
                # Often the value already saved, the most common save.
                value = copy.deepcopy(qidi_vars.allVariables.get(varname, 0)) if rng.random() < .3 else random_value()
                text = repr(value)
                with self.subTest(run=run, step=step, save=(varname, value)):
                    command = Command({"VARIABLE": varname, "VALUE": text})
                    if varname in qidi_vars.allVariables and repr(qidi_vars.allVariables[varname]) == text:
                        # SAVE_VARIABLE leaves the file alone for the value it already has.
                        before = state(fast_vars)
                        fast.cmd_SAVE_VARIABLE(command)
                        self.assertEqual(state(fast_vars), before)
                        continue
                    qidi = qidi_save(qidi_vars, varname, ast.literal_eval(text)) if _literal(text) else "CommandError"
                    try:
                        fast.cmd_SAVE_VARIABLE(command)
                        outcome = None
                    except Exception as e:
                        outcome = type(e).__name__
                    if not _literal(text):
                        outcome = "CommandError" if outcome else None
                    self.assertEqual(outcome, qidi)
                    self.assertEqual(state(fast_vars), state(qidi_vars))


def _literal(text):
    try:
        ast.literal_eval(text)
    except Exception:
        return False
    return True


class EarlierNamesTest(unittest.TestCase):
    """Settings saved under tltg_ names before 26.11.18.2 carry over to their vo_ names."""

    def test_copies_each_tltg_variable_to_its_unsaved_vo_name(self) -> None:
        root = Path(tempfile.mkdtemp())
        path = root / "saved_variables.cfg"
        path.write_text(
            "[Variables]\n"
            "enable_box = 1\n"
            "tltg_box_load_fast_speed_1 = 90\n"
            "tltg_keep_loaded_between_prints = 0\n"
            "tltg_spoolman_spools = {'slot0': 4}\n"
            "tltg_start_bed_mesh_profile = 'default'\n"
            "tltg_staggered_start_heating_dwell_seconds = 12.5\n"
            "vo_keep_loaded_between_prints = 1\n"
            "\n",
            encoding="utf-8",
        )
        self.addCleanup(lambda: [p.unlink() for p in root.iterdir()] and root.rmdir())
        save_vars = SaveVariables(str(path))
        fast = object.__new__(save_variables_fast.SaveVariablesFast)
        fast.save_vars = save_vars

        fast._copy_earlier_names()

        reread = SaveVariables(str(path)).allVariables
        self.assertEqual(reread, save_vars.allVariables)
        self.assertEqual(reread["vo_box_load_fast_speed_1"], 90)
        self.assertEqual(reread["vo_spoolman_spools"], {"slot0": 4})
        self.assertEqual(reread["vo_start_bed_mesh_profile"], "default")
        self.assertEqual(reread["vo_staggered_start_heating_dwell_seconds"], 12.5)
        # A vo_ setting already saved is the operator's; the tltg_ ones stay for earlier releases.
        self.assertEqual(reread["vo_keep_loaded_between_prints"], 1)
        self.assertEqual(reread["tltg_keep_loaded_between_prints"], 0)
        written = path.read_text(encoding="utf-8")
        fast._copy_earlier_names()
        self.assertEqual(path.read_text(encoding="utf-8"), written)


AUTOSAVE_HEADER = (
    "\n"
    "#*# <---------------------- SAVE_CONFIG ---------------------->\n"
    "#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.\n"
    "#*#\n"
)
OPERATORS_CONFIG = "[printer]\nkinematics = corexy\n\n[probe]\npin = PB1\n"
PRINTER_CFG = OPERATORS_CONFIG + AUTOSAVE_HEADER + "#*# [probe]\n#*# z_offset = 0.100\n"

class ConfigError(Exception):
    """Klipper's configfile.error."""


def parse_config(data, folder):
    """Klipper's config parse, which reads every [include] file again each time."""
    fileconfig = configparser.RawConfigParser(strict=False, inline_comment_prefixes=(";", "#"))
    try:
        fileconfig.read_string(data)
        for section in fileconfig.sections():
            if section.startswith("include "):
                fileconfig.read_string((folder / section.split()[1]).read_text(encoding="utf-8"))
    except configparser.Error as e:
        raise ConfigError(str(e))
    return types.SimpleNamespace(fileconfig=fileconfig)


def split_autosave(data):
    """Klipper's reading of printer.cfg: the operator's part, and the SAVE_CONFIG block without its line prefixes.
    A block with a line missing its prefix is ignored."""
    regular, found, block = data.partition(AUTOSAVE_HEADER)
    lines = block.strip().split("\n") if found else []
    if any(line != "#*#" and not line.startswith("#*# ") for line in lines):
        return data, ""
    return regular, "\n".join(line[4:] for line in lines)


def load_configfile():
    """Valve Oil's Klipper's configfile, with its errors as ConfigError."""
    module = load_source("vo_test_save_configfile", KLIPPY / "configfile.py")
    module.error = ConfigError
    return module


class Reads:
    """Each thread that reads printer.cfg, and a held read, which keeps a background save in progress until the test
    lets it go."""

    def __init__(self, configfile, klipper_thread):
        self.threads = set()
        self.reading, self.release = threading.Event(), threading.Event()
        self.release.set()
        read_config_file = configfile.ConfigFileReader.read_config_file

        def read(reader, filename):
            self.threads.add(threading.current_thread())
            self.reading.set()
            if threading.current_thread() is not klipper_thread:
                self.release.wait(5)
            return read_config_file(reader, filename)
        configfile.ConfigFileReader.read_config_file = read


class SaveCommand:
    """A G-code command as the SAVE_CONFIG handlers read it: its parameters, its error, and console replies."""

    def __init__(self, printer, params, error=None):
        self.params, self.printer = params, printer
        if error is not None:
            self.error = error

    def get_int(self, name, default, minval=None, maxval=None):
        value = int(self.params.get(name, default))
        if (minval is not None and value < minval) or (maxval is not None and value > maxval):
            raise self.error("Error on '%s': %s out of range" % (name, value))
        return value

    def respond_info(self, message):
        self.printer.respond_raw("// " + message)

    def respond_raw(self, message):
        self.printer.respond_raw(message)

    error = Exception


class Klipper:
    """Klipper's config, printer, and G-code objects as background_save_config uses them, with QIDI's SAVE_CONFIG
    and SAVE_CONFIG_QD registered and a probe offset waiting to be saved."""

    command_error = ConfigError

    def __init__(self, module, cfg):
        self.cfg = cfg
        self.reactor = Reactor()
        self.commands = {}
        configfile = load_configfile()
        module.configfile = configfile
        self.configfile = configfile.PrinterConfig(self)
        self.fileconfig = self.configfile.read_main_config().fileconfig
        self.reads = Reads(configfile, threading.current_thread())
        self.console = []
        self.saving = lambda: False
        self.qidi_saves_during_a_background_save = []
        self.commands = {"SAVE_CONFIG": self.qidi_save, "SAVE_CONFIG_QD": self.qidi_save}
        module.load_config(self)
        self.configfile.set("probe", "z_offset", "0.250")

    def get_printer(self):
        return self

    def get_reactor(self):
        return self.reactor

    def get_start_args(self):
        return {"config_file": str(self.cfg)}

    def lookup_object(self, name):
        return self if name == "gcode" else self.configfile

    def register_command(self, name, handler, desc=None):
        previous = self.commands.pop(name, None)
        if handler is not None:
            self.commands[name] = handler
        return previous

    def respond_raw(self, message):
        self.console.append((threading.current_thread(), message))

    def qidi_save(self, gcmd):
        # QIDI renames printer.cfg to a backup and the new file into its place, with no fsync.
        self.qidi_saves_during_a_background_save.append(self.saving())
        new = self.cfg.with_name("printer_new.cfg")
        new.write_text(self.cfg.read_text(encoding="utf-8") + "#*# # saved by QIDI\n", encoding="utf-8")
        os.replace(self.cfg, self.cfg.with_name("printer-qidi.cfg"))
        os.replace(new, self.cfg)

    def run(self, command, **params):
        self.commands[command](SaveCommand(self, params))

    def finish_saves(self):
        self.reads.release.set()
        for thread in self.reads.threads - {threading.current_thread()}:
            thread.join(5)


class BackgroundSaveConfigTest(unittest.TestCase):
    """VO_SAVE_CONFIG_QD writes printer.cfg off Klipper's main thread, and no other save writes it meanwhile."""

    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.cfg = self.folder / "printer.cfg"
        self.cfg.write_text(PRINTER_CFG, encoding="utf-8")
        self.module = load_extra("background_save_config")

    def klipper(self):
        klipper = Klipper(self.module, self.cfg)
        self.addCleanup(klipper.finish_saves)
        return klipper

    def start_held_save(self, klipper):
        """Start a background save and hold it where it first reads printer.cfg."""
        klipper.reads.release.clear()
        klipper.run("VO_SAVE_CONFIG_QD")
        self.assertTrue(klipper.reads.reading.wait(5))
        self.assertNotIn(threading.current_thread(), klipper.reads.threads)
        (thread,) = klipper.reads.threads
        return thread

    def files(self):
        return {path.name: path.read_text(encoding="utf-8") for path in self.folder.iterdir()}

    def test_pending_values_are_saved_without_reading_or_writing_on_klippers_thread(self) -> None:
        klipper = self.klipper()
        thread = self.start_held_save(klipper)
        # The command has returned while the save still reads the config, so Klipper's main thread isn't held.
        self.assertTrue(thread.is_alive())
        self.assertEqual(self.files(), {"printer.cfg": PRINTER_CFG})

        klipper.finish_saves()

        self.assertNotIn(threading.current_thread(), klipper.reads.threads)
        files = self.files()
        regular, saved = split_autosave(files.pop("printer.cfg"))
        self.assertEqual(regular.rstrip(), OPERATORS_CONFIG.rstrip())
        values = parse_config(saved, self.folder).fileconfig
        self.assertEqual({name: dict(values[name]) for name in values.sections()}, {"probe": {"z_offset": "0.250"}})
        # The file a restart read until now stays as the backup, and nothing half-written is left beside it.
        self.assertEqual(list(files.values()), [PRINTER_CFG])
        self.assertEqual(klipper.console, [])

    def test_save_that_conflicts_with_an_included_file_leaves_printer_cfg_alone_and_says_so(self) -> None:
        # A save comments out the value it replaces in printer.cfg, but can't in a file printer.cfg includes.
        (self.folder / "probe.cfg").write_text("[probe]\nz_offset = 1.0\n", encoding="utf-8")
        self.cfg.write_text("[include probe.cfg]\n" + PRINTER_CFG, encoding="utf-8")
        before = self.files()
        klipper = self.klipper()

        klipper.run("VO_SAVE_CONFIG_QD")
        klipper.finish_saves()

        self.assertEqual(self.files(), before)
        # The save's thread hands its report to Klipper's own thread, which is the one that writes the console.
        self.assertEqual(klipper.console, [])
        for callback in klipper.reactor.callbacks:
            callback(klipper.reactor.now)
        self.assertEqual([thread for thread, _message in klipper.console], [threading.current_thread()])

    def test_every_other_config_save_waits_for_a_background_save_to_finish(self) -> None:
        for command in ("SAVE_CONFIG", "SAVE_CONFIG_QD", "VO_SAVE_CONFIG_QD"):
            # A Klipper RESTART builds new objects while a save started before it may still be writing.
            for restarted in (False, True):
                with self.subTest(command, after_restart=restarted):
                    klipper = self.klipper()
                    thread = self.start_held_save(klipper)
                    later = self.klipper() if restarted else klipper
                    later.saving = thread.is_alive
                    # A waiting command pauses, which is when Klipper's other work, and the save, get to run.
                    later.reactor.on_pause = lambda waketime: klipper.finish_saves()

                    later.run(command)
                    still_saving = thread.is_alive()
                    klipper.finish_saves()
                    later.finish_saves()

                    self.assertFalse(still_saving)
                    self.assertEqual(later.qidi_saves_during_a_background_save,
                                     [] if command == "VO_SAVE_CONFIG_QD" else [False])

    def test_printer_cfg_qidi_saves_is_flushed_to_storage_before_the_command_ends(self) -> None:
        # QIDI renames the new printer.cfg into place unflushed; a power cut soon after leaves it empty.
        for command in ("SAVE_CONFIG", "SAVE_CONFIG_QD"):
            with self.subTest(command):
                klipper = self.klipper()
                flushed = []
                with mock.patch.object(os, "fsync", side_effect=lambda fd: flushed.append(os.fstat(fd).st_ino)):
                    klipper.run(command)
                self.assertEqual(klipper.qidi_saves_during_a_background_save, [False])
                self.assertIn(self.cfg.stat().st_ino, flushed)
                self.assertIn(self.folder.stat().st_ino, flushed)


if __name__ == "__main__":
    unittest.main()
