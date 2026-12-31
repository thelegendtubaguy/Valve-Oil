"""vo_finish_light: when a print completes over QIDI's status light, the RGB light breathes in the accent color saved
in Moonraker's database, or in Valve Oil's own without one, through VO_LIGHT_EFFECT. It goes back to the status light,
with the colors from before, when the next print starts or the setting is turned off, and leaves a light someone
changed meanwhile as they set it. While a print runs, it reads QIDI's light's status every ten seconds, which is when
QIDI's neopixel module fills the status light to the print's progress."""
from __future__ import annotations

import json
import os
import socket
import tempfile
import threading
import unittest

from installer.tests.klipper_fakes import PrintStats, Reactor, load_extra

finish = load_extra("finish_light")


class Status:
    def __init__(self, status):
        self.status = status

    def get_status(self, eventtime):
        return self.status


class Light:
    """QIDI's neopixel RGB, recording when its status is read."""

    def __init__(self):
        self.reads = []

    def get_status(self, eventtime=None):
        self.reads.append(eventtime)
        return {}


class Macro:
    """VO_LIGHT_EFFECT's variables, as lights.cfg starts them."""

    def __init__(self):
        self.variables = {"effect": "status", "last_effect": "status", "red": 255, "green": 255, "blue": 255,
                          "brightness": 100, "speed": "normal", "direction": 1}


class GCode:
    """Runs VO_LIGHT_EFFECT and SET_GCODE_VARIABLE on the macro's variables, as lights.cfg does, and records every
    script."""

    def __init__(self, macro, light=True):
        self.macro, self.scripts = macro, []
        self.ready_gcode_handlers = {name: object() for name in light and light_commands() or ()}

    def run_script(self, script):
        self.scripts.append(script)
        for line in script.splitlines():
            words = line.split()
            params = dict(word.split("=", 1) for word in words[1:])
            if words[0] == "VO_LIGHT_EFFECT":
                self.light_effect(params)
            elif words[0] == "SET_GCODE_VARIABLE":
                value = params["VALUE"]
                self.macro.variables[params["VARIABLE"]] = json.loads(value.strip("'"))

    def light_effect(self, params):
        v = self.macro.variables
        effect = params.get("EFFECT", v["effect"]).lower()
        if effect == "on":
            effect = v["last_effect"]
        v["effect"] = effect
        if effect != "off":
            v["last_effect"] = effect
        for name in ("red", "green", "blue"):
            v[name] = int(params.get(name.upper(), v[name]))


def light_commands():
    return finish.LIGHT_COMMANDS


class Moonraker:
    """Moonraker's Unix socket, answering server.database.get_item with `accent` (None for no item), or not at
    all."""

    def __init__(self, path, accent=None, answer=True):
        self.accent, self.answer, self.requests = accent, answer, []
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(path)
        self.server.listen(1)
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            with conn:
                data = b""
                while b"\x03" not in data:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    data += chunk
                request = json.loads(data.split(b"\x03")[0])
                self.requests.append(request)
                if not self.answer:
                    continue
                if self.accent is None:
                    reply = {"jsonrpc": "2.0", "id": request["id"],
                             "error": {"code": 404, "message": "Key 'identity.color' in namespace 'valve_oil_ui' not found"}}
                else:
                    reply = {"jsonrpc": "2.0", "id": request["id"],
                             "result": {"namespace": "valve_oil_ui", "key": "identity.color", "value": self.accent}}
                # A notification first, as a socket can get one before the answer.
                conn.sendall(json.dumps({"jsonrpc": "2.0", "method": "notify_proc_stat_update", "params": [{}]}).encode()
                             + b"\x03" + json.dumps(reply).encode() + b"\x03")

    def close(self):
        self.server.close()


class Printer:
    def __init__(self, root, *, light=True, variables=None):
        self.reactor = Reactor()
        self.macro = Macro()
        self.gcode = GCode(self.macro, light)
        self.print_stats = PrintStats("standby")
        self.light = Light()
        self.objects = {
            "gcode": self.gcode,
            "print_stats": self.print_stats,
            "save_variables": type("SaveVariables", (), {"allVariables": dict(variables or {})})(),
            finish.MACRO: self.macro,
        }
        if light:
            self.objects[finish.LIGHT] = self.light
        self.config_file = os.path.join(root, "printer_data", "config", "printer.cfg")
        self.handlers = {}
        self.module = finish.load_config(type("Config", (), {"get_printer": lambda _: self})())
        self.handlers["klippy:ready"]()

    def get_reactor(self):
        return self.reactor

    def get_start_args(self):
        return {"config_file": self.config_file}

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def register_event_handler(self, event, handler):
        self.handlers[event] = handler

    def is_shutdown(self):
        return False

    @property
    def variables(self):
        return self.objects["save_variables"].allVariables

    def run(self, until):
        """Runs timers and callbacks in time order until the clock reaches until, waiting for a finished print's
        question to Moonraker to be answered before going on."""
        reactor = self.reactor
        while True:
            asker = self.module.asker
            if asker is not None:
                asker.join(5)
                self.module.asker = None
            while reactor.callbacks:
                reactor.callbacks.pop(0)(reactor.now)
            due = [t for t in reactor.timers if t.waketime <= until]
            if not due:
                reactor.now = until
                return
            timer = min(due, key=lambda t: t.waketime)
            reactor.now = max(reactor.now, timer.waketime)
            timer.waketime = timer.callback(reactor.now)

    def state(self, state, at):
        self.print_stats.state = state
        self.run(at)

    def print_through(self, at, end="complete"):
        self.state("printing", at)
        self.state(end, at + 10.)


BREATHE_PURPLE = "VO_LIGHT_EFFECT EFFECT=breathe RED=139 GREEN=94 BLUE=201"


class FinishLightTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="vo-fl-")
        os.makedirs(os.path.join(self.root, "printer_data", "comms"))
        self.socket_path = os.path.join(self.root, "printer_data", "comms", "moonraker.sock")
        self.moonraker = None

    def tearDown(self):
        if self.moonraker:
            self.moonraker.close()
        if os.path.exists(self.socket_path):
            os.unlink(self.socket_path)
        os.rmdir(os.path.join(self.root, "printer_data", "comms"))
        os.rmdir(os.path.join(self.root, "printer_data"))
        os.rmdir(self.root)

    def printer(self, accent="#8b5ec9", answer=True, **kwargs):
        if accent is not False:
            self.moonraker = Moonraker(self.socket_path, None if accent is True else accent, answer)
        return Printer(self.root, **kwargs)

    def test_a_completed_print_breathes_the_accent_until_the_next_print_starts(self):
        printer = self.printer()
        printer.print_through(110.)
        self.assertEqual(printer.gcode.scripts, [BREATHE_PURPLE])
        self.assertEqual(self.moonraker.requests[0]["method"], "server.database.get_item")
        self.assertEqual(self.moonraker.requests[0]["params"], {"namespace": "valve_oil_ui", "key": "identity.color"})
        self.assertEqual(printer.macro.variables["effect"], "breathe")
        printer.state("standby", 500.)
        self.assertEqual(len(printer.gcode.scripts), 1, "it breathes until the next print")
        printer.state("printing", 600.)
        self.assertEqual(printer.gcode.scripts[1:], ["VO_LIGHT_EFFECT EFFECT=status RED=255 GREEN=255 BLUE=255"])
        self.assertEqual(printer.macro.variables["effect"], "status")

    def test_the_colors_from_before_come_back(self):
        printer = self.printer(accent="#3ea35f")
        printer.macro.variables.update(red=10, green=20, blue=30)
        printer.print_through(110.)
        printer.state("printing", 200.)
        self.assertEqual(printer.gcode.scripts[-1], "VO_LIGHT_EFFECT EFFECT=status RED=10 GREEN=20 BLUE=30")

    def test_valve_oils_color_without_an_accent_or_moonraker(self):
        for accent, answer in ((True, True), ("blue", True), ("#8b5ec9", False), (False, True)):
            with self.subTest(accent=accent, answer=answer):
                printer = self.printer(accent=accent, answer=answer)
                if not answer:
                    finish.ASK_TIMEOUT, timeout = 0.2, finish.ASK_TIMEOUT
                    self.addCleanup(setattr, finish, "ASK_TIMEOUT", timeout)
                printer.print_through(110.)
                self.assertEqual(printer.gcode.scripts, ["VO_LIGHT_EFFECT EFFECT=breathe RED=242 GREEN=176 BLUE=90"])
                if self.moonraker:
                    self.moonraker.close()
                    os.unlink(self.socket_path)
                    self.moonraker = None

    def test_a_short_accent_is_read(self):
        printer = self.printer(accent="#F0A")
        printer.print_through(110.)
        self.assertEqual(printer.gcode.scripts, ["VO_LIGHT_EFFECT EFFECT=breathe RED=255 GREEN=0 BLUE=170"])

    def test_a_paused_print_that_completes_lights(self):
        printer = self.printer()
        printer.state("printing", 110.)
        printer.state("paused", 120.)
        printer.state("printing", 130.)
        printer.state("complete", 140.)
        self.assertEqual(printer.gcode.scripts, [BREATHE_PURPLE])

    def test_cancelled_failed_or_no_print_stays_dark(self):
        for end in ("cancelled", "error", "standby"):
            with self.subTest(end=end):
                printer = self.printer()
                printer.print_through(110., end=end)
                printer.state("complete", 200.)
                self.assertEqual(printer.gcode.scripts, [])
                self.moonraker.close()
                os.unlink(self.socket_path)
                self.moonraker = None

    def test_klipper_ready_on_a_completed_print_doesnt_light(self):
        printer = self.printer()
        printer.print_stats.state = "complete"
        printer.handlers["klippy:ready"]()
        printer.run(200.)
        self.assertEqual(printer.gcode.scripts, [])

    def test_the_operators_effect_or_the_light_off_stays(self):
        for effect in ("solid", "off", "rainbow"):
            with self.subTest(effect=effect):
                printer = self.printer()
                printer.macro.variables["effect"] = effect
                printer.print_through(110.)
                printer.state("printing", 200.)
                self.assertEqual(printer.gcode.scripts, [])
                self.moonraker.close()
                os.unlink(self.socket_path)
                self.moonraker = None

    def test_setting_off_stays_dark_and_turning_it_off_puts_the_status_light_back(self):
        printer = self.printer(variables={"vo_finish_light": 0})
        printer.print_through(110.)
        self.assertEqual(printer.gcode.scripts, [])
        printer.variables["vo_finish_light"] = 1
        printer.print_through(200.)
        self.assertEqual(printer.gcode.scripts, [BREATHE_PURPLE])
        printer.variables["vo_finish_light"] = "off"
        printer.run(300.)
        self.assertEqual(printer.gcode.scripts[1:], ["VO_LIGHT_EFFECT EFFECT=status RED=255 GREEN=255 BLUE=255"])

    def test_a_light_changed_while_breathing_is_left_as_set(self):
        printer = self.printer()
        printer.print_through(110.)
        printer.gcode.run_script("VO_LIGHT_EFFECT EFFECT=solid")
        printer.run(200.)
        printer.state("printing", 300.)
        self.assertEqual(printer.gcode.scripts, [BREATHE_PURPLE, "VO_LIGHT_EFFECT EFFECT=solid"])
        self.assertEqual(printer.macro.variables["effect"], "solid")

    def test_a_new_color_while_breathing_is_left_as_set(self):
        printer = self.printer()
        printer.print_through(110.)
        printer.gcode.run_script("VO_LIGHT_EFFECT RED=0")
        printer.state("printing", 300.)
        self.assertEqual(printer.macro.variables["effect"], "breathe")
        self.assertEqual(printer.gcode.scripts, [BREATHE_PURPLE, "VO_LIGHT_EFFECT RED=0"])

    def test_turned_off_then_on_brings_back_the_status_light(self):
        printer = self.printer()
        printer.macro.variables.update(red=10, green=20, blue=30)
        printer.print_through(110.)
        printer.gcode.run_script("VO_LIGHT_EFFECT EFFECT=off")
        printer.run(200.)
        self.assertEqual(printer.macro.variables["effect"], "off")
        printer.gcode.run_script("VO_LIGHT_EFFECT EFFECT=on")
        self.assertEqual({k: printer.macro.variables[k] for k in ("effect", "red", "green", "blue")},
                         {"effect": "status", "red": 10, "green": 20, "blue": 30})
        printer.state("printing", 300.)
        self.assertEqual(printer.gcode.scripts[-1], "VO_LIGHT_EFFECT EFFECT=on", "nothing more at the next print")

    def test_a_print_started_before_moonraker_answers_stays_on_the_status_light(self):
        printer = self.printer()
        printer.state("printing", 110.)
        printer.print_stats.state = "complete"
        printer.reactor.now = 121.
        printer.module._tick(121.)
        printer.print_stats.state = "printing"
        printer.module._tick(122.)
        printer.run(130.)
        self.assertEqual(printer.gcode.scripts, [])

    def test_a_running_print_shows_its_progress_every_ten_seconds(self):
        printer = self.printer()
        printer.run(150.)
        printer.state("printing", 185.)
        self.assertEqual(printer.light.reads, [160., 170., 180.])
        printer.state("paused", 200.)
        printer.state("printing", 205.)
        self.assertEqual(printer.light.reads[3:], [], "not while paused, nor at once on resume")
        printer.state("printing", 211.)
        self.assertEqual(printer.light.reads[3:], [210.], "ten seconds after the pause ends")
        printer.state("complete", 300.)
        self.assertEqual(printer.light.reads[4:], [], "not after the print")
        self.assertEqual(printer.gcode.scripts, [BREATHE_PURPLE], "it sends nothing itself")

    def test_no_rgb_light_does_nothing(self):
        printer = self.printer(light=False)
        printer.print_through(110.)
        self.assertEqual(printer.gcode.scripts, [])
        self.assertEqual(printer.reactor.timers, [])


if __name__ == "__main__":
    unittest.main()
