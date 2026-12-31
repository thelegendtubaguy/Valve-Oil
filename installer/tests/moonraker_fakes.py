"""Stand-ins for the parts of Moonraker its Spoolman component uses, for tests of that component as Valve Oil patches it
and of the printer's spool library, which is built on it."""
from __future__ import annotations

import contextlib
import importlib
import json
import sys
import types

from installer.tests.helpers import temp_path

SPOOLMAN = "moonraker.components.spoolman"


class Response:
    def __init__(self, status_code=200, body=None):
        self.status_code, self.body = status_code, body
        self.error = f"HTTP {status_code}" if self.has_error() else None

    def raise_for_status(self):
        if self.has_error():
            raise OSError(self.status_code)

    def has_error(self):
        return self.status_code >= 400

    def json(self):
        return self.body


class HttpClient:
    """Answers every GET with one response, or raises it."""

    def __init__(self, response):
        self.response, self.urls = response, []

    async def get(self, url, headers=None, **kwargs):
        self.urls.append(url)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


class KlippyApis:
    def __init__(self):
        self.gcode = []

    async def run_gcode(self, script, default=None):
        self.gcode.append(script)


class Server:
    """What Moonraker's Spoolman component looks up and registers at load."""

    def __init__(self, loop, response):
        self.loop, self.remote_methods, self.events, self.notifications = loop, {}, [], []
        self.http_client, self.klippy_apis = HttpClient(response), KlippyApis()

    def get_app_args(self):
        return {"instance_uuid": "printer"}

    def get_event_loop(self):
        return types.SimpleNamespace(register_timer=lambda callback: None, create_task=self.loop.create_task,
                                     get_loop_time=self.loop.time)

    def lookup_component(self, name):
        if name == "http_client":
            return self.http_client
        if name == "klippy_apis":
            return self.klippy_apis
        return types.SimpleNamespace(register_auxiliary_field=lambda field: None, register_feed=lambda name: None)

    def register_remote_method(self, name, callback):
        self.remote_methods[name] = callback

    def register_notification(self, event, notify_name=None):
        self.notifications.append((event, f"notify_{notify_name or event.split(':')[-1]}"))

    def send_event(self, name, payload):
        self.events.append((name, payload))

    def register_event_handler(self, *args):
        pass

    def register_endpoint(self, *args):
        pass


@contextlib.contextmanager
def moonraker_modules(components):
    """The Moonraker and Tornado modules the component imports, with Moonraker's components in the folder COMPONENTS.
    What was imported before comes back after it."""
    common = types.ModuleType("moonraker.common")
    common.RequestType = types.SimpleNamespace(GET=1, POST=2)
    common.HistoryFieldData = lambda *args, **kwargs: types.SimpleNamespace(
        tracker=types.SimpleNamespace(update=lambda value: None))
    utils = types.ModuleType("moonraker.utils")
    utils.json_wrapper = types.ModuleType("moonraker.utils.json_wrapper")
    setattr(utils.json_wrapper, "loads", json.loads)
    tornado = types.ModuleType("tornado")
    tornado.version_info = (6, 3, 3)
    tornado.websocket = types.ModuleType("tornado.websocket")
    package, folder = types.ModuleType("moonraker"), types.ModuleType("moonraker.components")
    package.__path__, folder.__path__ = [], [str(components)]
    modules = {"moonraker": package, "moonraker.components": folder, "moonraker.common": common,
               "moonraker.utils": utils, "moonraker.utils.json_wrapper": utils.json_wrapper, "tornado": tornado,
               "tornado.websocket": tornado.websocket}
    saved = {name: sys.modules.get(name) for name in (*modules, SPOOLMAN)}
    sys.modules.update(modules)
    sys.modules.pop(SPOOLMAN, None)
    try:
        yield tornado
    finally:
        for name, previous in saved.items():
            if previous is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous


def load_spoolman(text):
    """The Spoolman component from its source TEXT."""
    components = temp_path("vo-moonraker-spoolman-")
    (components / "spoolman.py").write_text(text)
    with moonraker_modules(components):
        return importlib.import_module(SPOOLMAN)
