"""The printer's own spool library loads into Moonraker as a component built on its Spoolman component, without a word
in moonraker.conf, beside nothing else that keeps spools, and never in the way of Moonraker starting."""
from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import sys
import types
import unittest

from installer.runtime import moonraker_fixes, moonraker_spoolman
from installer.tests.helpers import FIXTURES_ROOT, temp_path
from installer.tests.host.test_moonraker_fixes import load_payload
from installer.tests.moonraker_fakes import Response, Server, moonraker_modules

STOCK = (FIXTURES_ROOT / "moonraker_spoolman.py").read_text()
PATCHED = moonraker_spoolman.patch_spoolman(STOCK)
CORE_COMPONENTS = ["database", "klippy_apis", "history", "http_client", "announcements"]
UID, READ = "60F20C3B", "0123456789abcdef"
FILAMENT = {"library": "QFJ00", "vendor": "QIDI", "name": "PLA Rapido", "material": "PLA", "colors": ["FF0000"]}


class Database:
    def __init__(self):
        self.items = {"spoolman.spool_id": 40}

    async def get_item(self, namespace, key, default):
        return self.items.get(key, default)

    def insert_item(self, namespace, key, value):
        self.items[key] = value


class Registry:
    """The print history or the announcements, with what registered there."""

    def __init__(self):
        self.registered = []

    def register_auxiliary_field(self, field):
        self.registered.append(field)

    register_feed = register_auxiliary_field


class MoonrakerServer(Server):
    """QIDI's Moonraker's server as far as it loads components (moonraker/server.py, v0.9.3's)."""

    def __init__(self, data_path, sections=()):
        super().__init__(asyncio.get_running_loop(), Response(body={"spool": None}))
        self.data_path, self.sections = data_path, sections
        self.components, self.warnings, self.requests = {}, [], []
        self.answer = Response(body={"spool": None})
        self.http_client.request = self.request
        self.parts = {"database": Database(), "klippy_apis": self.klippy_apis, "history": Registry(),
                      "http_client": self.http_client, "announcements": Registry()}

    def get_app_args(self):
        return {"instance_uuid": "printer", "data_path": str(self.data_path)}

    async def request(self, method, url, body=None, **options):
        self.requests.append((method, url, body))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def lookup_component(self, name):
        return self.components[name]

    def register_component(self, name, component):
        self.components[name] = component

    def load_component(self, config, name, default=None):
        if name not in self.components:
            self.components[name] = self.parts.get(name, f"[{name}]")
        return self.components[name]

    def load_components(self):
        # The library may read nothing here: moonraker.conf has no settings for it.
        config = types.SimpleNamespace(get_server=lambda: self, has_section=lambda name: name in self.sections)
        for name in (*CORE_COMPONENTS, *self.sections):
            self.load_component(config, name)


class SpoolLibraryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = temp_path("vo-spool-library-")
        self.data, self.site_packages, self.components = (root / name for name in ("data", "site-packages", "components"))
        for folder in (self.data / "valve_oil", self.site_packages, self.components):
            folder.mkdir(parents=True)
        shutil.copy(moonraker_fixes.MODULE_PAYLOAD, self.site_packages / "vo_moonraker_fixes.py")
        shutil.copy(moonraker_fixes.SPOOL_LIBRARY_PAYLOAD, self.site_packages / "vo_spool_library.py")
        self.spoolman = self.components / "spoolman.py"
        self.spoolman.write_text(PATCHED)

    def start(self, *sections):
        """Moonraker's server once it has loaded its components, as a fresh process does."""
        class Fresh(MoonrakerServer):
            load_component = MoonrakerServer.load_component

        sys.path.insert(0, str(self.site_packages))
        try:
            with moonraker_modules(self.components):
                fixes = load_payload(self.site_packages / "vo_moonraker_fixes.py")
                self.assertTrue(fixes.apply_server(types.SimpleNamespace(Server=Fresh, CORE_COMPONENTS=CORE_COMPONENTS)))
                server = Fresh(self.data, sections)
                server.load_components()
        finally:
            sys.path.remove(str(self.site_packages))
            sys.modules.pop("vo_spool_library", None)
        # Moonraker always starts with everything else it loads.
        self.assertLessEqual({*CORE_COMPONENTS, *sections}, set(server.components))
        return server

    async def connected(self):
        server = self.start()
        library = server.components["vo_spool_library"]
        library.ws_connected = True
        return server, library

    async def ask(self, server, library, **request):
        """Klipper's request for a slot, and the G-code it is answered with."""
        server.klippy_apis.gcode.clear()
        server.remote_methods["vo_spool_library_slot"](
            **{"slot": 5, "read": READ, "action": "find", "spool": None, "tag": UID, "filament": FILAMENT, **request})
        await asyncio.gather(*library._vo_slot_tasks)
        return server.klippy_apis.gcode

    async def test_it_loads_without_a_spoolman_server(self):
        # A printer whose spools were turned off in an earlier version keeps them again.
        for turned_off in (False, True):
            with self.subTest(turned_off=turned_off):
                if turned_off:
                    (self.data / "valve_oil/spool_library.json").write_text('{"enabled": false}')
                server = self.start("webcam")
                self.assertIn("vo_spool_library", server.components)
                # Fluidd shows spools only for a component named spoolman.
                self.assertNotIn("spoolman", server.components)
                self.assertEqual(server.components["history"].registered, [])
                self.assertEqual(server.components["announcements"].registered, [])
                # Klipper tells which place is in use by the methods there are.
                self.assertEqual(set(server.remote_methods), {"vo_spool_library_slot", "vo_spool_library_set_active"})
                self.assertIn(("vo_spool_library:spool_changed", "notify_vo_spool_library_changed"), server.notifications)
                library = server.components["vo_spool_library"]
                self.assertEqual((library.spoolman_url, library.ws_url, library.sync_rate_seconds),
                                 ("http://127.0.0.1:7135/spools/api", "ws://127.0.0.1:7135/spools/api/v1/spool", 60))
        self.spoolman.write_bytes(PATCHED.replace("\n", "\r\n").encode())  # as on the Max 4
        self.assertIn("vo_spool_library", self.start().components)

    async def test_it_stays_out_when_a_spoolman_server_keeps_the_spools(self):
        self.assertNotIn("vo_spool_library", self.start("spoolman").components)

    async def test_moonraker_starts_without_it_when_it_cant_load(self):
        for source in (STOCK, PATCHED + "# QIDI's next version\n"):
            self.spoolman.write_text(source)
            self.assertNotIn("vo_spool_library", self.start("webcam").components)
        self.spoolman.write_text(PATCHED)
        payload = self.site_packages / "vo_spool_library.py"
        for broken in (payload.read_text().replace("def __init__(self, config):", "def __init__(self):"), None):
            payload.unlink() if broken is None else payload.write_text(broken)
            with self.assertLogs(level="ERROR"):
                self.assertNotIn("vo_spool_library", self.start("webcam").components)

    async def test_the_source_it_is_for_is_the_one_the_patch_writes(self):
        fixes = load_payload()
        self.assertEqual(fixes.SPOOLMAN_SHA256, hashlib.sha256(PATCHED.encode()).hexdigest())

    async def test_its_active_spool_and_spoolmans_stay_apart(self):
        server, library = await self.connected()
        items = server.components["database"].items
        library._connect_websocket = lambda: asyncio.sleep(0)
        await library.component_init()
        self.assertIsNone(library.spool_id)  # not Spoolman's 40
        server.remote_methods["vo_spool_library_set_active"](spool_id=7)
        self.assertEqual(items, {"spoolman.spool_id": 40, "vo_spool_library.spool_id": 7})
        restarted = self.start()
        restarted.components["database"].items.update(items)
        library = restarted.components["vo_spool_library"]
        library._connect_websocket = lambda: asyncio.sleep(0)
        await library.component_init()
        self.assertEqual(library.spool_id, 7)

    async def test_a_database_that_fails_warns_no_client(self):
        """An error out of component_init becomes a Moonraker warning in every UI."""
        server, library = await self.connected()

        async def broken(*args):
            raise OSError("database")

        server.components["database"].get_item = broken
        with self.assertLogs(level="ERROR"):
            await library.component_init()

    async def test_klippers_request_reaches_the_library_and_its_answer_klipper(self):
        server, library = await self.connected()
        for action, spool, tag, filament, answer, expected in (
                ("find", 4, UID, FILAMENT, {"spool": {"id": 17}}, "SPOOL=17"),
                ("find", None, UID, None, {"spool": None}, "SPOOL=0"),
                ("find", None, UID, None, {"spool": {"id": 17, "filament": {
                    "multi_color_hexes": "000000,A34342", "multi_color_direction": "longitudinal"}}},
                 "SPOOL=17 COLORS=000000,A34342 GRADIENT=1"),
                ("find", None, UID, None, {"spool": {"id": 17, "filament": {"multi_color_hexes": "x SPOOL=3"}}},
                 "SPOOL=17"),
                ("start", None, None, dict(FILAMENT, library=None, colors=["FF0000", "00FF00"], gradient=True),
                 {"spool": {"id": 18}}, "SPOOL=18")):
            with self.subTest(action=action):
                server.requests.clear()
                server.answer = Response(body=answer)
                gcode = await self.ask(server, library, action=action, spool=spool, tag=tag, filament=filament)
                self.assertEqual(gcode, [f"_VO_SPOOL_LIBRARY_TAG SLOT=5 READ={READ} {expected}"])
                self.assertEqual(server.requests, [
                    ("POST", "http://127.0.0.1:7135/spools/api/v1/spool/slot",
                     {"slot": 5, "action": action, "spool": spool, "tag": tag, "filament": filament})])

    async def test_no_answer_is_told_to_klipper_and_the_tag_to_no_log(self):
        server, library = await self.connected()
        failed = [f"_VO_SPOOL_LIBRARY_TAG SLOT=5 READ={READ} SPOOL=0 CHECK=1"]
        for answer in (OSError(f"refused {UID}"), Response(500, {"message": UID}), Response(body={}),
                       Response(body={"spool": {"id": f"{UID}"}})):
            with self.subTest(answer=answer), self.assertLogs() as logs:
                server.answer = answer
                self.assertEqual(await self.ask(server, library), failed)
                self.assertNotIn(UID, "\n".join(logs.output))
        server.requests.clear()
        library.ws_connected = False
        self.assertEqual(await self.ask(server, library), failed)
        self.assertEqual(server.requests, [])

    async def test_only_a_request_as_klipper_sends_it_reaches_the_library_and_klipper(self):
        server, library = await self.connected()
        for wrong in ({"slot": 17}, {"slot": True}, {"read": f"{READ} SPOOL=9"}, {"read": None}, {"action": "drop"},
                      {"spool": 0}, {"spool": "17"}, {"tag": UID.lower()}, {"tag": UID[:6]}, {"filament": "PLA"},
                      {"filament": {**FILAMENT, "colors": ["red"]}}, {"filament": {**FILAMENT, "name": "a\nb"}},
                      {"filament": {**FILAMENT, "vendor": "Q" * 200}}):
            with self.subTest(wrong=wrong), self.assertLogs() as logs:
                self.assertEqual(await self.ask(server, library, **wrong), [])
                self.assertEqual(server.requests, [])
                self.assertNotIn(UID, "\n".join(logs.output).upper())

    async def test_its_spools_have_no_locations(self):
        server, library = await self.connected()
        library._vo_locations_changed({"spoolman_connected": True})
        self.assertFalse(library._vo_slot_tasks)
        self.assertEqual(server.requests, [])

    async def test_a_deleted_spool_leaves_its_slot(self):
        server, library = await self.connected()
        server.remote_methods["vo_spool_library_set_active"](spool_id=17)
        library.pending_reports[17] = 12.5
        library._decode_message(json.dumps({"type": "deleted", "resource": "spool", "payload": {"id": 17}}))
        await asyncio.gather(*library._vo_slot_tasks)
        self.assertEqual(server.klippy_apis.gcode, ["VO_SPOOL_LIBRARY FORGET=17"])
        self.assertIsNone(library.spool_id)
        self.assertEqual(library.pending_reports, {})

    async def test_a_spool_the_library_no_longer_has_leaves_its_slot(self):
        """Klipper may have been down when it was deleted. Only the library's 404 says so, and any other answer keeps
        the use for the next report."""
        for status, gone in ((404, True), (500, False), (503, False), (403, False), (400, False)):
            with self.subTest("the use report", status=status):
                server, library = await self.connected()
                server.remote_methods["vo_spool_library_set_active"](spool_id=17)
                library.pending_reports.update({17: 12.5, 18: 3.0})
                server.answer = Response(status, {"message": "no"})
                await library.report_extrusion(0.)
                await asyncio.gather(*library._vo_slot_tasks)
                self.assertEqual(server.klippy_apis.gcode,
                                 ["VO_SPOOL_LIBRARY FORGET=17", "VO_SPOOL_LIBRARY FORGET=18"] if gone else [])
                self.assertEqual(library.pending_reports, {} if gone else {17: 12.5, 18: 3.0})
                self.assertEqual(library.spool_id, None if gone else 17)
            with self.subTest("the check on connecting", status=status):
                server, library = await self.connected()
                server.remote_methods["vo_spool_library_set_active"](spool_id=17)
                library.pending_reports[17] = 12.5
                server.http_client.response = Response(status, {"message": "no"})
                await library._check_spool_deleted()
                await asyncio.gather(*library._vo_slot_tasks)
                self.assertEqual(server.klippy_apis.gcode, ["VO_SPOOL_LIBRARY FORGET=17"] if gone else [])
                self.assertEqual(library.pending_reports, {} if gone else {17: 12.5})
                self.assertEqual(library.spool_id, None if gone else 17)


if __name__ == "__main__":
    unittest.main()
