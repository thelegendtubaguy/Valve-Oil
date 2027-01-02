# Valve Oil's Klipper, which runs while Valve Oil is installed.
#
# Valve Oil's Klipper is upstream Klipper v0.14 with QIDI's changes,
# installed beside QIDI's ~/klipper at ~/vo-klipper. The launcher in front of
# klipper.service starts it at every Klipper start and records the start in
# .vo_klipper_status.json, with a problem when its files or the firmware no
# longer match what was installed, or a compiled module was added to QIDI's
# Klipper, which printer_warnings.py turns into a printer warning.
#
#   VO_KLIPPER   says Klipper's version and any problem
#
# When Klipper is ready it writes .vo_klipper_ready.json with the launch id
# the launcher passes in VO_KLIPPER_LAUNCH_ID, so the launcher and the
# installer know this start came up. A Klipper started without the launcher
# has no id and writes nothing.

import json
import logging
import os
import threading

STATUS_FILE = ".vo_klipper_status.json"
READY_FILE = ".vo_klipper_ready.json"
LAUNCH_ID_ENV = "VO_KLIPPER_LAUNCH_ID"
MAX_BYTES = 8192
MAX_TEXT = 300
REPAIR = "Install Valve Oil again to put it back."


def _read(path):
    try:
        with open(path, encoding="utf-8") as handle:
            value = json.loads(handle.read(MAX_BYTES + 1))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _text(value):
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()[:MAX_TEXT]


def _sentence(text):
    return text.rstrip(". ") + "."


class KlipperStatus:
    def __init__(self, config):
        self.printer = config.get_printer()
        start_args = self.printer.get_start_args()
        config_file = start_args.get("config_file")
        # printer_data/config/printer.cfg -> printer_data
        self.data_dir = (os.path.dirname(os.path.dirname(
            os.path.abspath(config_file))) if config_file else None)
        self.launch_id = os.environ.get(LAUNCH_ID_ENV) or None
        self.software_version = _text(start_args.get("software_version"))
        self.ready_writer = None
        self.state = None
        self.printer.register_event_handler("klippy:ready", self._ready)
        gcode = self.printer.lookup_object("gcode")
        gcode.register_command(
            "VO_KLIPPER", self.cmd_VO_KLIPPER,
            desc="Say Klipper's version and any problem with its files")

    def _path(self, name):
        return os.path.join(self.data_dir, name)

    # ------------------------------------------------------------ ready
    def _ready(self):
        if self.launch_id is None or self.data_dir is None:
            return
        # Other modules' ready handlers run after this one and can still
        # stop Klipper, so acknowledge once they have all run and Klipper
        # is still ready.
        reactor = self.printer.get_reactor()
        reactor.register_timer(self._acknowledge, reactor.monotonic() + 1.)

    def _acknowledge(self, eventtime):
        if self.printer.get_state_message()[1] != "ready":
            logging.info("vo_klipper: Klipper didn't stay ready; no ready "
                         "acknowledgement for this start")
            return self.printer.get_reactor().NEVER
        # On its own thread: the write waits for the printer's storage.
        self.ready_writer = threading.Thread(
            target=self._write_ready, name="vo-klipper-ready", daemon=True)
        self.ready_writer.start()
        return self.printer.get_reactor().NEVER

    def _write_ready(self):
        path = self._path(READY_FILE)
        tmp = "%s.%d.tmp" % (path, os.getpid())
        try:
            with open(tmp, "w", encoding="utf-8") as handle:
                handle.write(json.dumps({"launch_id": self.launch_id}) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
        except OSError:
            logging.exception("vo_klipper: couldn't write %s", path)
            try:
                os.unlink(tmp)
            except OSError:
                pass

    # ----------------------------------------------------------- status
    def _status(self):
        # The launcher's record of this start describes this Klipper, and
        # changes only when Klipper starts again: read once.
        if self.state is not None:
            return self.state
        launch = {}
        if self.launch_id is not None and self.data_dir is not None:
            launch = _read(self._path(STATUS_FILE))
            if launch.get("launch_id") != self.launch_id:
                launch = {}
        self.state = {"version": (_text(launch.get("version"))
                                  or self.software_version),
                      "problem": _text(launch.get("problem"))}
        return self.state

    def problem(self, eventtime=None):
        """What no longer matches what was installed, or None."""
        return self._status()["problem"]

    # ---------------------------------------------------------- command
    def _report(self):
        state = self._status()
        report = "Valve Oil's Klipper%s is running." % (
            " " + state["version"] if state["version"] else "")
        if state["problem"]:
            report += " %s %s" % (_sentence(state["problem"]), REPAIR)
        return report

    def cmd_VO_KLIPPER(self, gcmd):
        gcmd.respond_info(self._report())


def load_config(config):
    return KlipperStatus(config)
