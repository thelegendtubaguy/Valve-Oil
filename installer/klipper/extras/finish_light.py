# The finished print light for Valve Oil, and the status light's progress.
#
# When a print completes, the RGB light breathes in the printer's accent
# color, the one Valve Oil UI and the VO screen save in Moonraker's database
# (identity.color in valve_oil_ui), or in Valve Oil's own amber when none is
# saved or Moonraker doesn't answer. It runs through VO_LIGHT_EFFECT, so Valve
# Oil UI and the VO screen show the light breathing. A cancelled print, or one
# that stopped on an error, doesn't light.
#
# It lights only over QIDI's status light (VO_LIGHT_EFFECT's effect status),
# so an effect the operator picked, or the light turned off, stays as it is.
# The light goes back to the status light, with the colors VO_LIGHT_EFFECT had
# before, when the next print starts or the setting is turned off. An effect
# or color set meanwhile, from Valve Oil UI, the VO screen, or a macro, takes
# over and is left as it is. Klipper restarting puts the light back to the
# status light, as VO_LIGHT_EFFECT's own variables go back to status then.
#
# The accent is read once, as the print completes, from Moonraker's Unix
# socket on a thread of its own, so Klipper doesn't wait on Moonraker.
#
# QIDI's status light fills with the print's progress, but QIDI's neopixel
# module counts the lit LEDs only when a client reads its status. Valve Oil UI
# reads it and the VO screen doesn't, so with only the VO screen the bar stayed
# at the print start's one LED (issue #745). While a print runs, this module
# reads the light's status every PROGRESS_EVERY seconds. QIDI's module then
# sends the new count only when it changed, and only on the status light.
#
# Saved variable:
#   vo_finish_light  1 (default) breathes when a print completes, 0 doesn't

import json
import logging
import os
import socket
import threading

VARIABLE = "vo_finish_light"
MACRO = "gcode_macro VO_LIGHT_EFFECT"
LIGHT_COMMANDS = ("NEOPIXEL_ENABLE", "NEOPIXEL_MODE", "VO_LIGHT_EFFECT")
# QIDI's RGB light on the Max 4, Plus 5, and Smart 5.
LIGHT = "neopixel RGB"
PROGRESS_EVERY = 10.0
# Valve Oil's own accent, as Valve Oil UI and the VO screen have it.
DEFAULT_COLOR = (0xf2, 0xb0, 0x5a)
NAMESPACE = "valve_oil_ui"
KEY = "identity.color"
# Moonraker's Unix socket, under printer_data.
SOCKET = os.path.join("comms", "moonraker.sock")
ASK_TIMEOUT = 2.0
ETX = b"\x03"
CHECK = 1.0
ACTIVE = ("printing", "paused")
TRUE_WORDS = ("1", "true", "yes", "on", "enable", "enabled")


def parse_color(value):
    """(r, g, b) from "#rrggbb" or "#rgb", or None."""
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if len(text) == 4 and text.startswith("#"):
        text = "#" + "".join(c * 2 for c in text[1:])
    if len(text) != 7 or not text.startswith("#"):
        return None
    try:
        return tuple(int(text[i:i + 2], 16) for i in (1, 3, 5))
    except ValueError:
        return None


def ask_accent(path, timeout=None):
    """The accent saved in Moonraker's database as (r, g, b), or None when
    none is saved or Moonraker doesn't answer."""
    request = json.dumps({"jsonrpc": "2.0", "id": 1,
                          "method": "server.database.get_item",
                          "params": {"namespace": NAMESPACE, "key": KEY}})
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout or ASK_TIMEOUT)
        sock.connect(path)
        sock.sendall(request.encode("utf-8") + ETX)
        buffer = b""
        while True:
            while ETX in buffer:
                raw, buffer = buffer.split(ETX, 1)
                message = json.loads(raw.decode("utf-8"))
                if isinstance(message, dict) and message.get("id") == 1:
                    result = message.get("result")
                    return parse_color(result.get("value")
                                       if isinstance(result, dict) else None)
            chunk = sock.recv(4096)
            if not chunk:
                return None
            buffer += chunk
    except (OSError, ValueError):
        return None
    finally:
        sock.close()


class FinishLight:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        config_file = self.printer.get_start_args().get("config_file", "")
        # printer_data/config/printer.cfg -> printer_data
        self.socket_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(config_file))),
            SOCKET)
        self.last_state = None
        # While the light breathes for a finished print: the color it
        # breathes and VO_LIGHT_EFFECT's colors from before.
        self.lit = None
        self.asker = None
        self.progress_at = 0.
        self.printer.register_event_handler("klippy:ready", self._ready)

    def _ready(self):
        handlers = getattr(self.gcode, "ready_gcode_handlers", None) or \
            getattr(self.gcode, "base_gcode_handlers", {})
        if not all(cmd in handlers for cmd in LIGHT_COMMANDS) \
                or self.printer.lookup_object(MACRO, None) is None:
            logging.info("vo_finish_light: inactive: no RGB light")
            return
        self.last_state = self._print_state(self.reactor.monotonic())
        # vo-actor: a print reaching complete, a print starting, or a running
        # print's progress; sends only the RGB light commands, which move
        # nothing.
        self.reactor.register_timer(self._tick, self.reactor.NOW)

    # ----------------------------------------------------------------- state
    def _on(self):
        variables = getattr(self.printer.lookup_object("save_variables", None),
                            "allVariables", None) or {}
        raw = variables.get(VARIABLE, 1)
        if isinstance(raw, str):
            return raw.strip().lower() in TRUE_WORDS
        try:
            return float(raw) != 0
        except (TypeError, ValueError):
            return True

    def _print_state(self, eventtime):
        stats = self.printer.lookup_object("print_stats", None)
        if stats is None:
            return None
        return stats.get_status(eventtime).get("state")

    def _effect(self):
        """VO_LIGHT_EFFECT's effect and color now."""
        macro = self.printer.lookup_object(MACRO, None)
        variables = getattr(macro, "variables", None) or {}
        color = tuple(variables.get(name) for name in ("red", "green", "blue"))
        return variables.get("effect"), color

    def _ours(self):
        """Whether the light still breathes as this module set it."""
        return self.lit is not None \
            and self._effect() == ("breathe", self.lit["color"])

    # ----------------------------------------------------------------- timer
    def _tick(self, eventtime):
        if self.printer.is_shutdown():
            return self.reactor.NEVER
        try:
            state = self._print_state(eventtime)
            if state != self.last_state:
                if state == "complete" and self.last_state in ACTIVE:
                    self._finished()
                elif state in ACTIVE and self.lit is not None:
                    logging.info("vo_finish_light: a print started")
                    self._put_back()
                self.last_state = state
            if state == "printing":
                if eventtime >= self.progress_at:
                    self._progress(eventtime)
            else:
                self.progress_at = eventtime + PROGRESS_EVERY
            if self.lit is not None and not self._ours():
                self._taken_over()
            if self.lit is not None and not self._on():
                logging.info("vo_finish_light: turned off")
                self._put_back()
        except Exception:
            logging.exception("vo_finish_light: light failed")
        return eventtime + CHECK

    def _progress(self, eventtime):
        """Lets QIDI's status light show the print's progress now."""
        self.progress_at = eventtime + PROGRESS_EVERY
        light = self.printer.lookup_object(LIGHT, None)
        if light is not None:
            light.get_status(eventtime)

    def _finished(self):
        if not self._on():
            return
        if self._effect()[0] != "status":
            logging.info("vo_finish_light: the print completed; the light"
                         " keeps the operator's effect")
            return
        path = self.socket_path

        def ask():
            color = ask_accent(path)
            # vo-actor: the print still complete and the light still showing
            # status; sends only the RGB light commands.
            self.reactor.register_async_callback(
                lambda eventtime: self._light(color))
        self.asker = threading.Thread(target=ask, name="vo_finish_light")
        self.asker.daemon = True
        self.asker.start()

    def _light(self, accent):
        eventtime = self.reactor.monotonic()
        effect, before = self._effect()
        if self._print_state(eventtime) != "complete" or not self._on() \
                or effect != "status":
            return
        color = accent or DEFAULT_COLOR
        logging.info("vo_finish_light: the print completed; breathing"
                     " #%02x%02x%02x%s", color[0], color[1], color[2],
                     "" if accent else " (no accent saved)")
        self._run("VO_LIGHT_EFFECT EFFECT=breathe RED=%d GREEN=%d BLUE=%d"
                  % color)
        self.lit = {"color": color, "before": before}

    def _put_back(self):
        lit = self.lit
        self.lit = None
        if lit is None or self._effect() != ("breathe", lit["color"]):
            return
        before = lit["before"]
        if all(isinstance(v, int) for v in before):
            self._run("VO_LIGHT_EFFECT EFFECT=status RED=%d GREEN=%d BLUE=%d"
                      % before)
        else:
            self._run("VO_LIGHT_EFFECT EFFECT=status")

    def _taken_over(self):
        lit = self.lit
        self.lit = None
        if self._effect() != ("off", lit["color"]):
            logging.info("vo_finish_light: the light was changed; leaving it")
            return
        # Turned off: turning it on again brings back the status light.
        logging.info("vo_finish_light: the light was turned off")
        names = ("red", "green", "blue")
        script = ["SET_GCODE_VARIABLE MACRO=VO_LIGHT_EFFECT"
                  " VARIABLE=last_effect VALUE='\"status\"'"]
        for name, value in zip(names, lit["before"]):
            if isinstance(value, int):
                script.append("SET_GCODE_VARIABLE MACRO=VO_LIGHT_EFFECT"
                              " VARIABLE=%s VALUE=%d" % (name, value))
        self._run("\n".join(script))

    def _run(self, script):
        try:
            self.gcode.run_script(script)
        except Exception:
            logging.exception("vo_finish_light: %s failed", script)

    def get_status(self, eventtime):
        # Klipper lists only objects with a status, and Valve Oil UI and the
        # VO screen show the setting only when this module is listed.
        return {}


def load_config(config):
    return FinishLight(config)
