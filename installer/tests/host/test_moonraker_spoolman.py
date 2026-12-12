from __future__ import annotations

import asyncio
import importlib.util
import sys
import types
import unittest

from installer.runtime import moonraker_spoolman
from installer.tests.helpers import FIXTURES_ROOT, temp_path

STOCK = (FIXTURES_ROOT / "moonraker_spoolman.py").read_text()
UID, TAG = "60F20C3B", "1a2b3c4d"
MODULE = "moonraker.components.spoolman"


class Response:
    def __init__(self, status_code=200, body=None):
        self.status_code, self.body = status_code, body

    def has_error(self):
        return self.status_code >= 400

    def json(self):
        return self.body


class HttpClient:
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
        self.loop, self.remote_methods = loop, {}
        self.http_client, self.klippy_apis = HttpClient(response), KlippyApis()

    def get_event_loop(self):
        return types.SimpleNamespace(register_timer=lambda callback: None, create_task=self.loop.create_task)

    def lookup_component(self, name):
        if name == "http_client":
            return self.http_client
        if name == "klippy_apis":
            return self.klippy_apis
        return types.SimpleNamespace(register_auxiliary_field=lambda field: None, register_feed=lambda name: None)

    def register_remote_method(self, name, callback):
        self.remote_methods[name] = callback

    def register_notification(self, *args):
        pass

    def register_event_handler(self, *args):
        pass

    def register_endpoint(self, *args):
        pass


def load(text):
    """The patched component, imported with stand-ins for the Moonraker and Tornado modules it imports."""
    common = types.ModuleType("moonraker.common")
    common.RequestType = types.SimpleNamespace(GET=1, POST=2)
    common.HistoryFieldData = lambda *args, **kwargs: types.SimpleNamespace(tracker=None)
    utils = types.ModuleType("moonraker.utils")
    utils.json_wrapper = types.ModuleType("moonraker.utils.json_wrapper")
    tornado = types.ModuleType("tornado")
    tornado.version_info = (6, 3, 3)
    tornado.websocket = types.ModuleType("tornado.websocket")
    packages = {"moonraker": types.ModuleType("moonraker"), "moonraker.components": types.ModuleType("moonraker.components")}
    for package in packages.values():
        package.__path__ = []
    modules = {**packages, "moonraker.common": common, "moonraker.utils": utils,
               "moonraker.utils.json_wrapper": utils.json_wrapper, "tornado": tornado,
               "tornado.websocket": tornado.websocket}
    saved = {name: sys.modules.get(name) for name in (*modules, MODULE)}
    sys.modules.update(modules)
    try:
        path = temp_path("vo-moonraker-spoolman-") / "spoolman.py"
        path.write_text(text)
        spec = importlib.util.spec_from_file_location(MODULE, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        for name, previous in saved.items():
            if previous is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous
    return module


class MoonrakerSpoolmanTests(unittest.TestCase):
    component = load(moonraker_spoolman.patch_spoolman(STOCK))

    def find(self, response=None, connected=True, **params):
        """Klipper's vo_spoolman_find_tag call for one read; the Spoolman URLs asked and the G-code answered."""
        async def run():
            server = Server(asyncio.get_running_loop(), response)
            config = types.SimpleNamespace(get_server=lambda: server, get=lambda name: "http://spoolman.local:7912",
                                           getint=lambda name, default=None, minval=None: default)
            manager = self.component.SpoolManager(config)
            manager.ws_connected = connected
            server.remote_methods["vo_spoolman_find_tag"](**{"slot": 5, "tag": TAG, "uid": UID, **params})
            while manager._vo_slot_tasks:
                await asyncio.sleep(0)
            return server.http_client.urls, server.klippy_apis.gcode
        return asyncio.run(run())

    def test_a_tag_linked_in_spoolman_gives_the_slot_its_spool(self):
        """Issue 679: Spoolman 0.27 links tags to spools by UID, and Valve Oil now asks it about each tag the Box
        reads."""
        spool = {"id": 146, "tags": [{"uid": UID, "format": "ntag"}]}
        urls, gcode = self.find(Response(body=[spool]))
        self.assertEqual(urls, ["http://spoolman.local:7912/api/v1/spool?tag=" + UID])
        self.assertEqual(gcode, ["_VO_SPOOLMAN_TAG SLOT=5 TAG=%s SPOOL=146" % TAG])

    def test_without_a_spool_from_spoolman_the_read_stands(self):
        """Every way of not getting a spool is answered with SPOOL=0, so the read's message isn't held back. A Spoolman
        before 0.27 ignores the tag filter and lists every spool, none of which may be taken for the tag's."""
        for response, connected in ((Response(body=[{"id": 3}, {"id": 4, "tags": []}]), True),
                                    (Response(body=[]), True), (Response(500, {"message": "error"}), True),
                                    (OSError("unreachable"), True), (Response(body=[]), False)):
            with self.subTest(response=response, connected=connected):
                urls, gcode = self.find(response, connected)
                self.assertEqual(len(urls), int(connected))
                self.assertEqual(gcode, ["_VO_SPOOLMAN_TAG SLOT=5 TAG=%s SPOOL=0" % TAG])

    def test_only_a_slot_tag_and_uid_as_klipper_sends_them_reach_spoolman_and_klipper(self):
        for params in ({"uid": "60F20C3B&limit=1"}, {"uid": "60f20c3b"}, {"tag": "1A2B3C4D SPOOL=9"}, {"slot": 16},
                       {"slot": True}):
            with self.subTest(params=params):
                self.assertEqual(self.find(Response(body=[]), **params), ([], []))

    def test_earlier_releases_patch_gains_the_lookup_and_others_are_left_alone(self):
        patched = moonraker_spoolman.patch_spoolman(STOCK)
        self.assertEqual(moonraker_spoolman.patch_spoolman(patched), patched)
        earlier = STOCK
        for stock, change in moonraker_spoolman.EARLIER_BLOCKS:
            earlier = earlier.replace("\n".join(stock) + "\n", "\n".join(change) + "\n", 1)
        self.assertNotIn("vo_spoolman_find_tag", earlier)
        self.assertEqual(moonraker_spoolman.patch_spoolman(earlier), patched)
        crlf = STOCK.replace("\n", "\r\n")
        self.assertEqual(moonraker_spoolman.patch_spoolman(crlf), patched.replace("\n", "\r\n"))
        partial = STOCK.replace("\n".join(moonraker_spoolman.PING_STOCK), "\n".join(moonraker_spoolman.PING_PATCHED))
        with self.assertRaises(moonraker_spoolman.MoonrakerSpoolmanError):
            moonraker_spoolman.patch_spoolman(partial)


if __name__ == "__main__":
    unittest.main()
