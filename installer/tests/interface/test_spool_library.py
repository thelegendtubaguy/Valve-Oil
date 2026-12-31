"""The spool library's three parts together (openspec/changes/archive/2026-12-27-add-spool-library, qidi-box-heat-and-spools): Klipper's
vo_spool_library module, Moonraker's component, and the filament service that keeps the spools. What each does alone is
in installer/tests/klipper/test_spool_library.py, installer/tests/host/test_spool_library.py, and
rust/vo-services/src/filaments/spools/."""
from __future__ import annotations

import asyncio
import contextlib
import http.client
import importlib
import io
import json
import logging
import re
import shutil
import socket
import sys
import time
import types
import unittest
import zipfile
from dataclasses import replace

from installer.runtime import moonraker_fixes, moonraker_spoolman
from installer.tests.helpers import FIXTURES_ROOT, temp_path
from installer.tests.interface.harness import Printer, Service, WebSocketClient, for_each_implementation, port
from installer.tests.interface.status_printer import LOGS, PRINTER_DATA, StatusCase
from installer.tests.klipper.test_spool_library import Gcmd, spool_library
from installer.tests.klipper.test_spool_library import Printer as KlipperPrinter
from installer.tests.moonraker_fakes import Response, Server, moonraker_modules

PORT = port(7135)
SPOOLS = f"{PRINTER_DATA}/valve_oil/spools.db"
TAG, UID = "1a2b3c4d", "04A1B2C3D4E5F6"
ME, OTHER = "00000001-0000-4000-8000-000000000000", "00000002-0000-4000-8000-000000000000"
PLA, ABS = "QFA00", "11"  # as the slots' saved filaments, which the test printer names
# A metre of 1.75 mm filament, in grams, by its density.
METRE = {PLA: 2.983, ABS: 2.526}


class LibrarySocket(WebSocketClient):
    port = PORT


class Connection:
    """Tornado's WebSocket connection, on the harness's client."""

    close_code = close_reason = None

    def __init__(self, url):
        address, path = re.fullmatch(r"ws://([^/]+)(/.*)", url).groups()
        self.client = LibrarySocket.connect(path=path, host=address, origin=None)
        if " 101 " not in self.client.head:
            raise OSError(self.client.head)

    async def read_message(self):
        try:
            opcode, payload = await asyncio.to_thread(self.client.message, 60)
            if opcode == 1:
                return payload.decode()
        except (OSError, EOFError):
            pass
        self.client.close()
        return None

    def close(self, code=None, reason=None):
        with contextlib.suppress(OSError):
            self.client.socket.shutdown(socket.SHUT_RDWR)


class Http:
    """Moonraker's HTTP client."""

    async def request(self, method, url, body=None, **options):
        return await asyncio.to_thread(self._request, method, url, body)

    async def get(self, url, **options):
        return await self.request("GET", url)

    @staticmethod
    def _request(method, url, body):
        address, path = re.fullmatch(r"http://([^/]+)(/.*)", url).groups()
        connection = http.client.HTTPConnection(address, timeout=3)
        try:
            connection.request(method, path, None if body is None else json.dumps(body),
                               {"Content-Type": "application/json"})
            answer = connection.getresponse()
            response = Response(answer.status, json.loads(answer.read()))
            response.headers = dict(answer.headers)
            return response
        except OSError as error:
            failed = Response(503)
            failed.error = str(error)
            return failed
        finally:
            connection.close()


class Klipper:
    """Klipper with the installed module, over saved variables that outlive it."""

    def __init__(self, methods):
        self.methods, self.down = methods, False
        self.start({"enable_box": 1, "box_count": 1, "last_load_slot": "slot-1"})

    def start(self, variables=None):
        """Klipper starting, with Moonraker connected to it."""
        self.printer = KlipperPrinter(variables or self.printer.save_variables.allVariables, "library")
        self.printer.webhooks.received = lambda method, params: self.methods[method](**params)
        self.module = spool_library.load_config(types.SimpleNamespace(get_printer=lambda: self.printer))
        self.printer.handlers["klippy:ready"]()
        self.down = False
        self.wait(0)

    def wait(self, seconds):
        self.printer.reactor.now += seconds
        for timer in list(self.printer.reactor.timers):
            timer.waketime = timer.callback(self.printer.reactor.now)

    def save(self, **variables):
        """QIDI's saves: a slot's state, 0 when it's empty, its filament, or the loaded slot."""
        for name, value in variables.items():
            self.printer.save_variables.save(name, value)
        self.wait(0)

    def insert(self, slot, filament=PLA, uid=None):
        self.save(**{f"filament_slot{slot}": filament, f"slot{slot}": 1})
        if uid is not None:
            self.printer.handlers[spool_library.SLOT_READ_EVENT](slot, TAG, uid)
            self.wait(0)

    def load(self, slot):
        self.save(last_load_slot=f"slot{slot}")

    def eject(self, slot):
        self.save(last_load_slot="slot-1")
        self.save(**{f"slot{slot}": 0})

    async def run_gcode(self, script, default=None):
        if self.down:
            raise ConnectionError("Klippy Host not connected")
        name, *params = script.split()
        self.printer.commands[name](Gcmd(**dict(param.split("=", 1) for param in params)))

    def spool(self, slot):
        return self.module.get_status(0)["spools"].get(f"slot{slot}")

    @property
    def waiting(self):
        """The slots whose question has no answer yet."""
        return [slot for slot, request in self.module.library.asked.items() if request.read]


class MoonrakerServer(Server):
    """Moonraker's server for the component, its requests and WebSocket going to the service."""

    def __init__(self, loop):
        super().__init__(loop, None)
        self.http_client, self.items = Http(), {}
        self.klippy_apis = Klipper(self.remote_methods)

    def get_event_loop(self):
        return types.SimpleNamespace(
            create_task=self.loop.create_task, get_loop_time=self.loop.time,
            register_timer=lambda callback: types.SimpleNamespace(start=lambda: None, stop=lambda: None))

    def lookup_component(self, name):
        return self if name == "database" else super().lookup_component(name)

    async def get_item(self, namespace, key, default):
        return self.items.get(key, default)

    def insert_item(self, namespace, key, value):
        self.items[key] = value

    def is_verbose_enabled(self):
        return True

    def add_log_rollover_item(self, name, text, log=True):
        logging.info(text)


class Moonraker:
    """The installed component in Moonraker, printing on Klipper's extruder."""

    async def start(self):
        folder = temp_path("vo-spool-library-")
        (folder / "components").mkdir()
        stock = (FIXTURES_ROOT / "moonraker_spoolman.py").read_text()
        (folder / "components/spoolman.py").write_text(moonraker_spoolman.patch_spoolman(stock))
        shutil.copy(moonraker_fixes.SPOOL_LIBRARY_PAYLOAD, folder / "vo_spool_library.py")
        self.log = io.StringIO()
        self.handler = logging.StreamHandler(self.log)
        root = logging.getLogger()
        self.level = root.level
        root.addHandler(self.handler)
        root.setLevel(logging.DEBUG)
        self.server = MoonrakerServer(asyncio.get_running_loop())
        self.klipper, self.epos = self.server.klippy_apis, 0.0
        sys.path.insert(0, str(folder))
        try:
            with moonraker_modules(folder / "components") as tornado:
                async def connect(url, **options):
                    return await asyncio.to_thread(Connection, url)

                tornado.websocket.websocket_connect = connect
                module = importlib.import_module("vo_spool_library")
                module.ADDRESS = f"http://127.0.0.1:{PORT}/spools"
                config = types.SimpleNamespace(get_server=lambda: self.server)
                self.library = module.load_component(config)
        finally:
            sys.path.remove(str(folder))
            sys.modules.pop("vo_spool_library", None)
        self.library.reconnect_delay = 0.05
        await self.library.component_init()
        await self.until(self.library.connected, "the service answered Moonraker")
        return self

    async def close(self):
        await self.library.close()
        logging.getLogger().removeHandler(self.handler)
        logging.getLogger().setLevel(self.level)

    async def until(self, condition, what):
        deadline = time.monotonic() + 10
        while not condition():
            if time.monotonic() > deadline:
                raise AssertionError(f"not within 10 s: {what}\n{self.log.getvalue()}")
            await asyncio.sleep(0.01)

    async def answered(self, slot):
        """SLOT's spool once Klipper has its answers."""
        await self.until(lambda: not self.klipper.waiting, "Klipper's questions are answered")
        return self.klipper.spool(slot)

    def extrude(self, metres):
        self.epos += metres * 1000
        self.library._handle_status_update({"toolhead": {"position": [0, 0, 0, self.epos]}}, 0.)

    async def sync(self):
        """What Moonraker's timer does each minute."""
        await self.library.report_extrusion(0.)

    async def call(self, method, path, body=None):
        """server.spoolman.proxy, as the UIs use it."""
        given = {"request_method": method, "path": f"/v1/{path}", "body": body, "use_v2_response": True}
        answer = await self.library._proxy_spoolman_request(types.SimpleNamespace(
            get_str=lambda name, default=None: given.get(name, default), get=given.get,
            get_boolean=lambda name, default=None: given.get(name, default)))
        return answer["response"], answer["error"]

    async def used(self, spool):
        found, error = await self.call("GET", f"spool/{spool}")
        assert error is None, error
        return found["used_weight"]


class LibraryCase:
    """A test mixin: the service on a temporary printer."""

    implementation = None

    def start_library(self, printer):
        service = Service(replace(self.implementation, service="filaments"), printer).start()
        self.addCleanup(lambda: service.process.poll() is None and service.stop())
        deadline = time.monotonic() + 10
        while True:
            with contextlib.suppress(OSError):
                socket.create_connection(("127.0.0.1", PORT), timeout=0.2).close()
                return service
            if service.process.poll() is not None or time.monotonic() > deadline:
                self.fail("the filament service didn't start")
            time.sleep(0.02)


class Spools(LibraryCase, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.printer = Printer()
        self.addCleanup(self.printer.remove)
        self.printer.path(SPOOLS).parent.mkdir(parents=True)
        self.service = self.start_library(self.printer)
        self.moonraker = await Moonraker().start()
        self.klipper = self.moonraker.klipper
        self.addAsyncCleanup(self.moonraker.close)

    async def assertUsed(self, spool, metres, filament=PLA):
        self.assertAlmostEqual(await self.moonraker.used(spool), metres * METRE[filament], delta=0.01)

    async def load(self, slot, filament=PLA, uid=None):
        """Put a spool in SLOT and load it. Returns its number."""
        self.klipper.insert(slot, filament, uid)
        await self.moonraker.answered(slot)
        self.klipper.load(slot)
        spool = await self.moonraker.answered(slot)
        self.assertIsNotNone(spool)
        self.assertEqual(self.moonraker.library.spool_id, spool)
        return spool

    async def test_each_spool_is_charged_for_what_was_printed_from_it(self):
        moonraker, klipper = self.moonraker, self.klipper
        first = await self.load(0)
        moonraker.extrude(3)
        second = await self.load(2, ABS)
        self.assertNotEqual(first, second)
        moonraker.extrude(1)
        klipper.load(0)
        moonraker.extrude(2)
        await klipper.run_gcode("VO_SPOOL_LIBRARY SLOT=16 SPOOL=0")
        klipper.load(16)
        moonraker.extrude(4)
        await moonraker.sync()
        await self.assertUsed(first, 5)
        await self.assertUsed(second, 1, ABS)
        self.assertEqual(moonraker.library.pending_reports, {})

    async def test_what_prints_while_the_service_restarts_is_counted(self):
        moonraker, klipper = self.moonraker, self.klipper
        spool = await self.load(0)
        moonraker.extrude(1)
        await moonraker.sync()
        self.service.stop()
        await moonraker.until(lambda: not moonraker.library.connected(), "Moonraker saw the service stop")
        moonraker.extrude(2)
        await moonraker.sync()
        # Klipper hears that nobody answered, and asks again later.
        klipper.insert(1, uid=UID)
        await moonraker.answered(1)
        self.assertEqual(klipper.module.library.unfound, {1})
        self.service = self.start_library(self.printer)
        await moonraker.until(moonraker.library.connected, "Moonraker connected again")
        moonraker.extrude(1)
        await moonraker.sync()
        self.assertEqual(moonraker.library.spool_id, spool)
        await self.assertUsed(spool, 4)
        klipper.wait(spool_library.ASK_AGAIN_SECONDS)
        await moonraker.answered(1)
        self.assertEqual(klipper.module.library.unfound, set())

    async def test_a_tagged_spool_keeps_its_count_in_another_slot(self):
        moonraker, klipper = self.moonraker, self.klipper
        spool = await self.load(2, uid=UID)
        moonraker.extrude(2)
        klipper.eject(2)
        other = await self.load(2, ABS)
        self.assertNotEqual(other, spool)
        moonraker.extrude(1)
        klipper.insert(3, uid=UID)
        self.assertEqual(await moonraker.answered(3), spool)
        klipper.load(3)
        moonraker.extrude(1)
        await moonraker.sync()
        await self.assertUsed(spool, 3)
        await self.assertUsed(other, 1, ABS)

    async def test_a_loaded_spool_counts_what_a_paired_printer_uses_and_can_be_deleted_there(self):
        moonraker, klipper = self.moonraker, self.klipper

        async def share(method, name, body=None):
            answer = await Http().request(method, f"http://127.0.0.1:{PORT}/share/v1/spools/{name}", body)
            return answer.status_code, answer.json()

        spool = await self.load(2, uid=UID)
        moonraker.extrude(1)
        await moonraker.sync()
        self.assertEqual((await share("GET", "changes"))[0], 409)
        group = {"id": ME, "name": "Max 4", "printers": [{"id": OTHER, "name": "Plus 5"}], "since": {"spools": "x"}}
        self.printer.write(f"{PRINTER_DATA}/valve_oil/group.json", json.dumps(group))
        changes, more, after = {}, True, 0
        while more:
            status, page = await share("GET", f"changes?after={after}&log={page['log'] if after else ''}")
            self.assertEqual(status, 200, page)
            changes.update((change["id"], change) for change in page["changes"])
            more, after = page["more"], page["last"]
        [change] = changes.values()
        value = change["value"]
        self.assertEqual(value["tags"], {UID: 1})
        # The other printer printed a kilogram from it, and this one goes on.
        value["parts"][change["id"]]["used"][OTHER] = [1000000, 5]
        status, taken = await share("POST", "changes", {"from": OTHER, "changes": [change]})
        self.assertEqual((status, taken["taken"], taken["waiting"]), (200, 1, 0))
        moonraker.extrude(1)
        await moonraker.sync()
        self.assertAlmostEqual(await moonraker.used(spool), 1000 + 2 * METRE[PLA], delta=0.01)
        deletion = change | {"order": change["order"] + 9, "by": OTHER, "deleted": True}
        self.assertEqual((await share("POST", "changes", {"from": OTHER, "changes": [deletion]}))[1]["taken"], 1)
        await moonraker.until(lambda: klipper.spool(2) != spool, "Klipper let go of the deleted spool")

    async def test_an_untagged_spool_taken_out_stays_only_with_a_weight(self):
        moonraker, klipper = self.moonraker, self.klipper
        dropped = await self.load(3)
        moonraker.extrude(1)
        await moonraker.sync()
        klipper.eject(3)
        weighed = await self.load(3)
        # Nothing says which spool it was, so its count goes with it.
        self.assertEqual((await moonraker.call("GET", f"spool/{dropped}"))[1]["status_code"], 404)
        found, error = await moonraker.call("PATCH", f"spool/{weighed}", {"initial_weight": 1000})
        self.assertIsNone(error)
        self.assertEqual(found["remaining_weight"], 1000)
        moonraker.extrude(1)
        await moonraker.sync()
        klipper.eject(3)
        latest = await self.load(3)
        self.assertNotEqual(latest, weighed)
        page, _ = await moonraker.call("GET", "spool")
        # The one the slot counts on now is listed too.
        self.assertEqual([spool["id"] for spool in page["spools"]], [weighed, latest])
        # The Filaments page's colors come by the same way. This printer has no filament library to have them for.
        self.assertEqual(await moonraker.call("GET", "color"), ({}, None))
        await self.assertUsed(weighed, 1)
        # Given back to a slot, it counts on.
        await klipper.run_gcode(f"VO_SPOOL_LIBRARY SLOT=3 SPOOL={weighed}")
        self.assertEqual(await moonraker.answered(3), weighed)
        moonraker.extrude(1)
        await moonraker.sync()
        await self.assertUsed(weighed, 2)

    async def test_a_deleted_spool_leaves_its_slot_and_the_next_one_counts_from_nothing(self):
        moonraker, klipper = self.moonraker, self.klipper
        spool = await self.load(1, uid=UID)
        moonraker.extrude(1)
        self.assertIsNone((await moonraker.call("DELETE", f"spool/{spool}"))[1])
        await moonraker.until(lambda: klipper.spool(1) not in (None, spool), "the loaded slot has another spool")
        again = klipper.spool(1)
        self.assertGreater(again, spool)
        moonraker.extrude(2)
        await moonraker.sync()
        await self.assertUsed(again, 2)
        self.assertEqual(moonraker.library.pending_reports, {})

    async def test_a_spool_deleted_while_klipper_was_down_is_found_out(self):
        moonraker, klipper = self.moonraker, self.klipper
        spool = await self.load(1)
        klipper.down = True
        self.assertIsNone((await moonraker.call("DELETE", f"spool/{spool}"))[1])
        await moonraker.until(lambda: moonraker.library.spool_id is None, "Moonraker heard of it")
        await asyncio.gather(*moonraker.library._vo_slot_tasks)
        klipper.start()
        self.assertEqual((klipper.spool(1), moonraker.library.spool_id), (spool, spool))
        moonraker.extrude(1)
        await moonraker.sync()
        await moonraker.until(lambda: klipper.spool(1) not in (None, spool), "the loaded slot has another spool")
        moonraker.extrude(2)
        await moonraker.sync()
        await self.assertUsed(klipper.spool(1), 2)


class SupportBundle(LibraryCase, StatusCase):
    def test_a_support_bundle_has_neither_the_spools_nor_a_tags_uid(self):
        library = self.start_library(self.printer)

        async def read_a_tag():
            moonraker = await Moonraker().start()
            moonraker.klipper.insert(2, uid=UID)
            await moonraker.answered(2)
            moonraker.klipper.load(2)
            spool = await moonraker.answered(2)
            library.stop()
            await moonraker.until(lambda: not moonraker.library.connected(), "Moonraker saw the service stop")
            moonraker.klipper.insert(3, uid=UID)
            await moonraker.answered(3)
            await moonraker.close()
            return moonraker, spool

        self.printer.path(SPOOLS).parent.mkdir(parents=True, exist_ok=True)
        moonraker, spool = asyncio.run(read_a_tag())
        self.assertGreater(spool, 0)
        self.assertIn(bytes.fromhex(UID), b"".join(path.read_bytes() for path in
                                                   self.printer.path(SPOOLS).parent.glob("spools.db*")))
        # What each side logged of it is in the bundle.
        self.printer.write(f"{LOGS}/moonraker.log", moonraker.log.getvalue())
        self.printer.write(f"{LOGS}/klippy.log", library.output)
        self.start()
        status, _, data = self.call("GET", "/api/support-bundle")
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(data)) as bundle:
            files = {name: bundle.read(name) for name in bundle.namelist()}
        self.assertIn(b"Connecting To Spoolman", files["logs/moonraker.log"])
        self.assertFalse([name for name in files if "spools" in name])
        for name, held in files.items():
            with self.subTest(file=name):
                self.assertNotIn(UID.encode(), held.upper())
                self.assertNotIn(bytes.fromhex(UID), held)


for_each_implementation("filaments", globals(), Spools)
for_each_implementation("status", globals(), SupportBundle)
del Spools
