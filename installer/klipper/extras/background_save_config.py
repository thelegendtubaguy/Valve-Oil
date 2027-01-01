# Background SAVE_CONFIG_QD for Valve Oil.
#
# QIDI's SAVE_CONFIG_QD writes pending SAVE_CONFIG values to printer.cfg without
# restarting. It re-reads and parses the whole include tree twice and runs
# `sync` on Klipper's main thread, which stalls Klipper for over two seconds at
# print start, longer than a heater holding a steady power can go without a
# refresh before its MCU shuts down.
#
# VO_SAVE_CONFIG_QD writes the same file in a background thread. The backup is
# a hard link and the new file replaces printer.cfg atomically, so a restart
# during the save always finds a complete printer.cfg. SAVE_CONFIG,
# SAVE_CONFIG_QD, and a second VO_SAVE_CONFIG_QD wait for a save in progress
# so two writers never replace printer.cfg at once.
#
# QIDI's SAVE_CONFIG writes the new printer.cfg without fsync: it renames
# printer.cfg to the dated backup, then renames the new file into its place.
# QIDI's image mounts / with `sync`, but Valve Oil's OS optimization takes that
# off, and ext4 then writes the new file's contents up to about 30 s after the
# rename. Since that rename doesn't replace an existing file, ext4 doesn't
# flush the contents first, so a power cut in that time leaves printer.cfg
# empty, as after input shaper calibration from the screen (M901). SAVE_CONFIG
# and SAVE_CONFIG_QD here flush printer.cfg and its folder after QIDI's handler
# has written them, before Klipper restarts.
#
# SAVE_CONFIG RESTART=0, from Kalico (KalicoCrew/kalico#191), saves as
# SAVE_CONFIG_QD does and doesn't restart Klipper. Values Klipper reads only
# when it starts, such as PID values and the probe's z_offset, take effect at
# the next restart, and the console says so.
#
# QIDI's own SAVE_CONFIG_QD, which QIDI's calibration macros and the
# touchscreen's mesh run, still parses the include tree twice and runs `sync`.
# Here it runs in a thread with its checks, file, errors, and `sync` as they
# are, while the command waits with reactor pauses; G-code commands wait for
# it as for any command, and timers and heater checks keep running. Klipper's
# idle garbage collection waits for the save to end.

import logging
import os
import threading
import time

import configfile

WAIT_INTERVAL = 0.05

# Module-level so a save started before a Klipper RESTART is still waited for
# afterwards; RESTART keeps imported modules.
_save_thread = None


class BackgroundSaveConfig:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.autosave = self.printer.lookup_object("configfile").autosave
        loaded = config.fileconfig
        self.saved_values = {s: dict(loaded.items(s)) for s in loaded.sections()}
        autosave = self.autosave.fileconfig
        self.saved_autosave = {s: set(autosave.options(s))
                               for s in autosave.sections()}
        self.save_serial = self.finished_serial = 0
        self.persistence_uncertain = False
        for name in ("set", "remove_section"):
            setattr(self.autosave, name,
                    self._track_changes(getattr(self.autosave, name)))
        self._refresh_pending()
        handlers = {}
        for name in ("SAVE_CONFIG_QD", "SAVE_CONFIG"):
            original = self.gcode.register_command(name, None)
            if original is not None:
                handlers[name] = handler = self._waiting(
                    name, original, self._stock_save_qd(name, original))
                if name == "SAVE_CONFIG":
                    handler = self._restart_choice(
                        handler, handlers.get("SAVE_CONFIG_QD"))
                self.gcode.register_command(
                    name, handler,
                    desc="Overwrite config file (waits for a background save)")
        self.gcode.register_command(
            "VO_SAVE_CONFIG_QD", self.cmd_VO_SAVE_CONFIG_QD,
            desc="Save pending SAVE_CONFIG values without blocking Klipper")

    def _restart_choice(self, save, save_without_restart):
        """SAVE_CONFIG, which with RESTART=0 saves as SAVE_CONFIG_QD does."""
        def handler(gcmd):
            if gcmd.get_int("RESTART", 1, minval=0, maxval=1):
                return save(gcmd)
            if save_without_restart is None:
                raise gcmd.error("SAVE_CONFIG RESTART=0 needs SAVE_CONFIG_QD,"
                                 " which this Klipper doesn't have")
            if not self.autosave.save_config_pending:
                gcmd.respond_info("Nothing to save.")
                return None
            result = save_without_restart(gcmd)
            gcmd.respond_info(
                "Saved without restarting. Values Klipper reads only when it"
                " starts, such as PID values and the probe's z_offset, take"
                " effect at the next restart.")
            return result
        return handler

    def _track_changes(self, original):
        def change(*args, **kwargs):
            result = original(*args, **kwargs)
            self._refresh_pending()
            return result
        return change

    def _refresh_pending(self):
        # Values read back from printer.cfg have each line stripped, as
        # configparser strips continuation lines, so compare them that way.
        # A saved autosave option missing from the current section counts
        # too, since saving would drop it from printer.cfg.
        current = self.autosave.fileconfig
        pending = {}
        for section in set(self.saved_autosave).difference(current.sections()):
            pending[section] = None
        for section in current.sections():
            saved = self.saved_values.get(section, {})
            values = dict(current.items(section))
            changed = {key: value for key, value in values.items()
                       if _normal(value) != _normal(saved.get(key))}
            dropped = self.saved_autosave.get(section, set()).difference(values)
            if changed or dropped:
                pending[section] = values if dropped else changed
        self.autosave.status_save_pending = pending
        self.autosave.save_config_pending = (
            bool(pending) or self.persistence_uncertain)

    def _next_save(self):
        self.save_serial += 1
        return self.save_serial

    def _read_saved(self, cfgname):
        reader = configfile.ConfigFileReader()
        regular, autosave = self.autosave._find_autosave_data(
            reader.read_config_file(cfgname))
        saved = reader.build_fileconfig_with_includes(regular, cfgname)
        values = {s: dict(saved.items(s)) for s in saved.sections()}
        autosave = reader.build_fileconfig(autosave, cfgname)
        for section in autosave.sections():
            values.setdefault(section, {}).update(autosave.items(section))
        return values, {s: set(autosave.options(s))
                        for s in autosave.sections()}

    def _finish_save(self, serial, saved):
        # A queued background completion can arrive after a newer native save.
        if serial <= self.finished_serial:
            return
        self.finished_serial = serial
        self.persistence_uncertain = saved is None
        if saved is not None:
            self.saved_values, self.saved_autosave = saved
        self._refresh_pending()

    def _stock_save_qd(self, name, handler):
        """Whether handler is Klipper's own SAVE_CONFIG_QD, which reads the
        config and writes files only, and so can run in a thread. It is
        ConfigAutoSave's, as register_command keeps it. Another module's
        wrapper stays on the main loop."""
        # A bound method is made anew on each lookup; equal ones share the
        # function and the object.
        return (name == "SAVE_CONFIG_QD" and _registered_handler(handler)
                == self.autosave.cmd_SAVE_CONFIG_QD)

    def _off_main_loop(self, call, value):
        """Run call(value) in the save thread and wait for it with reactor
        pauses; its result, or its error raised here."""
        global _save_thread
        outcome = {}

        def save():
            try:
                outcome["result"] = call(value)
            except Exception as e:
                outcome["error"] = e
        _save_thread = threading.Thread(target=save,
                                        name="vo-save-config-qd")
        resume_gc = _hold_idle_gc(self.reactor)
        try:
            _save_thread.start()
            self._wait_for_save()
        finally:
            resume_gc()
        if "error" in outcome:
            raise outcome["error"]
        return outcome.get("result")

    def _waiting(self, name, original, in_thread=False):
        def handler(gcmd):
            self._wait_for_save()
            serial = self._next_save()
            cfgname = self.printer.get_start_args()["config_file"]
            before = _file_id(cfgname)
            try:
                if in_thread:
                    result = self._off_main_loop(original, gcmd)
                else:
                    result = original(gcmd)
            except Exception:
                # A save refused before it wrote anything, such as for an
                # option that conflicts with an included file, leaves
                # printer.cfg as it was.
                if _file_id(cfgname) != before:
                    self._finish_save(serial, None)
                raise
            if _file_id(cfgname) == before:
                # Nothing to save, as with no pending sections.
                return result
            try:
                if in_thread:
                    self._off_main_loop(_fsync_saved, cfgname)
                else:
                    _fsync_saved(cfgname)
            except Exception as e:
                self._finish_save(serial, None)
                self._confirm_failed(gcmd.respond_raw, cfgname, e)
                return result
            if name == "SAVE_CONFIG":
                # Klipper restarts after this and reads printer.cfg again,
                # so holding the main loop to read it back costs no print.
                try:
                    saved = self._read_saved(cfgname)
                except Exception as e:
                    self._finish_save(serial, None)
                    self._confirm_failed(gcmd.respond_raw, cfgname, e)
                else:
                    self._finish_save(serial, saved)
            else:
                self._confirm_in_background(serial, cfgname)
            return result
        return handler

    def _confirm_failed(self, respond, cfgname, e):
        logging.error("vo_background_save_config: confirming '%s' failed:"
                      " %s", cfgname, e)
        respond("!! Unable to confirm %s on storage: %s" % (cfgname, e))

    def _confirm_in_background(self, serial, cfgname):
        # QIDI's SAVE_CONFIG_QD already held the main loop to parse and write
        # printer.cfg, so the read-back runs in the save thread, which every
        # later save waits for.
        global _save_thread
        def confirm():
            try:
                saved = self._read_saved(cfgname)
            except Exception as e:
                error = e
                def failed(eventtime):
                    self._finish_save(serial, None)
                    self._confirm_failed(self.gcode.respond_raw, cfgname,
                                         error)
                self.reactor.register_async_callback(failed)
                return
            self.reactor.register_async_callback(
                lambda eventtime: self._finish_save(serial, saved))
        _save_thread = threading.Thread(target=confirm,
                                        name="vo-save-config-confirm")
        _save_thread.start()

    def _wait_for_save(self):
        while _save_thread is not None and _save_thread.is_alive():
            self.reactor.pause(self.reactor.monotonic() + WAIT_INTERVAL)

    def cmd_VO_SAVE_CONFIG_QD(self, gcmd):
        global _save_thread
        self._wait_for_save()
        if (not self.autosave.fileconfig.sections()
                and not self.autosave.save_config_pending):
            return
        autosave_text = configfile.ConfigFileReader().build_config_string(
            self.autosave.fileconfig)
        cfgname = self.printer.get_start_args()["config_file"]
        serial = self._next_save()
        _save_thread = threading.Thread(
            target=self._save, args=(autosave_text, cfgname, serial),
            name="vo-save-config")
        _save_thread.start()

    def _save(self, autosave_text, cfgname, serial):
        start = time.monotonic()
        try:
            self._write(autosave_text, cfgname)
            saved = self._read_saved(cfgname)
        except Exception as e:
            logging.exception("VO_SAVE_CONFIG_QD failed")
            msg = "!! VO_SAVE_CONFIG_QD: unable to save config: %s" % (e,)
            def failed(eventtime):
                self._finish_save(serial, None)
                self.gcode.respond_raw(msg)
            self.reactor.register_async_callback(failed)
            return
        self.reactor.register_async_callback(
            lambda eventtime: self._finish_save(serial, saved))
        logging.info("VO_SAVE_CONFIG_QD: saved '%s' in %.3f s",
                     cfgname, time.monotonic() - start)

    def _write(self, autosave_text, cfgname):
        # Same file contents and checks as QIDI's SAVE_CONFIG_QD, against a
        # snapshot of the pending values taken when the command ran.
        lines = [("#*# " + l).strip() for l in autosave_text.split("\n")]
        lines.insert(0, "\n" + configfile.AUTOSAVE_HEADER.rstrip())
        lines.append("")
        autosave_data = "\n".join(lines)
        reader = configfile.ConfigFileReader()
        data = reader.read_config_file(cfgname)
        regular_data, _old_autosave = self.autosave._find_autosave_data(data)
        autosave = reader.build_fileconfig(autosave_text, cfgname)
        regular_data = self.autosave._strip_duplicates(regular_data, autosave)
        included = reader.build_fileconfig_with_includes(regular_data, cfgname)
        for section in autosave.sections():
            for option in autosave.options(section):
                if included.has_option(section, option):
                    raise configfile.error(
                        "SAVE_CONFIG section '%s' option '%s' conflicts with"
                        " included value" % (section, option))
        data = regular_data.rstrip() + autosave_data
        datestr = time.strftime("-%Y%m%d_%H%M%S")
        backup_name = cfgname + datestr
        temp_name = cfgname + "_autosave"
        if cfgname.endswith(".cfg"):
            backup_name = cfgname[:-4] + datestr + ".cfg"
            temp_name = cfgname[:-4] + "_autosave.cfg"
        logging.info("VO_SAVE_CONFIG_QD to '%s' (backup in '%s')",
                     cfgname, backup_name)
        with open(temp_name, "w") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if os.path.lexists(backup_name):
            os.unlink(backup_name)
        os.link(cfgname, backup_name)
        os.replace(temp_name, cfgname)
        _fsync_path(os.path.dirname(os.path.abspath(cfgname)))


def _hold_idle_gc(reactor):
    """Keep Klipper's idle garbage collection from running until the
    returned function is called. Klipper collects when its main loop is idle
    and enough objects were made; while QIDI's save makes them in the save
    thread, the waiting command leaves the loop idle, and a full collection
    then holds it, as on the Plus 5, for 0.3 s. Held, the collection waits
    for the end of the save, as it did when the save held the main loop."""
    notifier = reactor._idle_callback
    reactor.set_idle_notifier(lambda eventtime, start_busy_time: False)
    return lambda: reactor.set_idle_notifier(notifier)


def _registered_handler(handler):
    """The handler given to Klipper's register_command, which keeps a
    command such as SAVE_CONFIG_QD, which isn't a letter and a number, in a
    lambda that parses its parameters first:
        origfunc = func
        func = lambda params: origfunc(self._get_extended_params(params))
    so the handler is read from that lambda's closure. Anything else is
    returned as it is."""
    code = getattr(handler, "__code__", None)
    closure = getattr(handler, "__closure__", None)
    if (code is None or not closure
            or not getattr(handler, "__qualname__", "").startswith(
                "GCodeDispatch.register_command.")):
        return handler
    cells = dict(zip(code.co_freevars, closure))
    if "origfunc" not in cells:
        return handler
    try:
        return cells["origfunc"].cell_contents
    except ValueError:
        return handler


def _normal(value):
    if value is None:
        return None
    return "\n".join(line.strip() for line in str(value).split("\n"))


def _file_id(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_ino, st.st_mtime_ns, st.st_size)


def _fsync_path(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _fsync_saved(cfgname):
    """Flush a printer.cfg that was renamed into place, and its folder."""
    path = os.path.abspath(cfgname)
    _fsync_path(path)
    _fsync_path(os.path.dirname(path))


def load_config(config):
    return BackgroundSaveConfig(config)
