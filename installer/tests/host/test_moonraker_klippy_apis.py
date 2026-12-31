from __future__ import annotations

import asyncio
import importlib.util
import os
import shutil
import sys
import threading
import time
import types
import unittest
from unittest import mock

from installer.runtime import moonraker_klippy_apis
from installer.tests.helpers import FIXTURES_ROOT, temp_path

STOCK = (FIXTURES_ROOT / "moonraker_klippy_apis.py").read_text()
MODULE = "moonraker.components.klippy_apis"
REFUSAL = "SDCARD_PRINT_FILE can't run while a print is running or paused. Cancel the print first."


class ServerError(Exception):
    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.status_code = status_code


class WebRequest:
    def __init__(self, **args):
        self.args = args

    def get_str(self, name, default=None):
        return self.args.get(name, default)

    def get_boolean(self, name, default=None):
        return self.args.get(name, default)

    def get_json_list(self, name, default=None):
        return self.args.get(name, default)

    def get_current_user(self):
        return None


def load(text):
    """The patched component, imported with stand-ins for the Moonraker modules it imports."""
    utils = types.ModuleType("moonraker.utils")
    utils.Sentinel = types.SimpleNamespace(MISSING=object())
    common = types.ModuleType("moonraker.common")
    common.WebRequest, common.APITransport = WebRequest, object
    common.RequestType = types.SimpleNamespace(GET=1, POST=2)
    file_manager = types.ModuleType("moonraker.components.file_manager.file_manager")
    file_manager.FileManager = object
    packages = {name: types.ModuleType(name) for name in (
        "moonraker", "moonraker.components", "moonraker.components.file_manager")}
    for package in packages.values():
        package.__path__ = []
    modules = {**packages, "moonraker.utils": utils, "moonraker.common": common,
               "moonraker.components.file_manager.file_manager": file_manager,
               # Only the cloud download needs it, and Moonraker keeps megabytes for it once it is imported.
               "aiohttp": None}
    saved = {name: sys.modules.get(name) for name in (*modules, MODULE)}
    sys.modules.update(modules)
    try:
        path = temp_path("vo-moonraker-klippy-apis-") / "klippy_apis.py"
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


class Loop:
    """Moonraker's event loop, as far as a start uses it."""

    def run_in_thread(self, callback, *args):
        self.asyncio_loop = asyncio.get_running_loop()
        return self.asyncio_loop.run_in_executor(None, callback, *args)


class MoonrakerKlippyApisTests(unittest.TestCase):
    component = load(moonraker_klippy_apis.patch_klippy_apis(STOCK))

    def api(self, state, active=False):
        """KlippyAPI on a home with a print's file in .cache and another in gcodes, Klipper reporting `state`."""
        home = temp_path("vo-klippy-apis-home-")
        (home / "printer_data/.cache").mkdir(parents=True)
        (home / "printer_data/gcodes").mkdir(parents=True)
        (home / "printer_data/.cache/printing.gcode").write_text("G1 X1\n")
        (home / "printer_data/gcodes/other.gcode").write_text("G1 X2\n")
        api = self.component.KlippyAPI.__new__(self.component.KlippyAPI)
        # What each delete of the power-loss record found in .cache.
        api.forgotten = []

        class Database:
            async def delete_value_from_config(self, section, key):
                assert (section, key) == ("print_state", None)
                api.forgotten.append(sorted(os.listdir(home / "printer_data/.cache")))
                if api.database_error:
                    raise api.database_error
        api.database_error = None
        api.events = []
        api.server = types.SimpleNamespace(
            error=ServerError, lookup_component={"database": Database()}.__getitem__,
            send_event=lambda *args: api.events.append(
                (threading.current_thread() is threading.main_thread(), *args)))
        api.eventloop, api._vo_start_lock = Loop(), asyncio.Lock()
        api.fm = types.SimpleNamespace(gcode_metadata=types.SimpleNamespace(metadata={}))
        api.gcode = []

        async def query_objects(objects, default=None):
            return {"print_stats": {"state": state}, "virtual_sdcard": {"is_active": active}}

        async def run_gcode(script, default=None):
            api.gcode.append(script)
            return "ok"
        api.query_objects, api.run_gcode = query_objects, run_gcode
        return api, home

    def cache(self, home):
        return sorted(os.listdir(home / "printer_data/.cache"))

    def test_a_start_during_a_print_keeps_its_file_in_the_cache(self):
        """The power-loss resume loads the first file in .cache at the print's position, so a start emptying it
        before Klipper refused it would resume the other file over the part."""
        for state, active in (("printing", True), ("paused", False), ("extracting", False), ("standby", True)):
            with self.subTest(state=state, active=active):
                api, home = self.api(state, active)
                with mock.patch.dict(os.environ, {"HOME": str(home)}):
                    for start in (lambda: api.start_print("other.gcode"),
                                  lambda: api._gcode_start_print(WebRequest(filename="other.gcode")),
                                  lambda: api._gcode_start_print(WebRequest(
                                      filename="other.gcode", fileurl="https://example.invalid/other.gcode",
                                      consumable=[1]))):
                        with self.assertRaisesRegex(ServerError, REFUSAL):
                            asyncio.run(start())
                self.assertEqual(self.cache(home), ["printing.gcode"])
                self.assertEqual(api.gcode, [])
                self.assertEqual(api.forgotten, [])

    def test_a_start_between_prints_replaces_the_cache(self):
        for state in ("standby", "complete", "cancelled", "error", None):
            with self.subTest(state=state):
                api, home = self.api(state)
                with mock.patch.dict(os.environ, {"HOME": str(home)}):
                    asyncio.run(api.start_print("other.gcode"))
                self.assertEqual(self.cache(home), ["other.gcode"])
                self.assertEqual(api.gcode, ['SDCARD_PRINT_FILE FILENAME="other.gcode" PLATEINDEX="1" UID="native"'])
                # The last print's record goes while its own file is still the one a resume would print.
                self.assertEqual(api.forgotten, [["printing.gcode"]])

    def test_a_download_deletes_the_last_prints_record_before_its_file(self):
        api, home = self.api("error")
        source = moonraker_klippy_apis.patch_klippy_apis(STOCK).replace("/home/qidi", str(home))
        component = load(source)

        # Without a client the download itself fails, after .cache is emptied.
        with mock.patch.dict(sys.modules, {"aiohttp": types.ModuleType("aiohttp")}), self.assertLogs(level="ERROR"):
            asyncio.run(component.KlippyAPI._async_download_and_start_print(
                api, "https://example.invalid/other.gcode", "other.gcode"))
        self.assertEqual(api.forgotten, [["printing.gcode"]])
        self.assertEqual(self.cache(home), [])

    def test_a_record_that_cant_be_deleted_doesnt_stop_the_start(self):
        api, home = self.api("standby")
        api.database_error = RuntimeError("database is locked")
        with mock.patch.dict(os.environ, {"HOME": str(home)}), self.assertLogs(level="ERROR"):
            asyncio.run(api.start_print("other.gcode"))
        self.assertEqual(self.cache(home), ["other.gcode"])
        self.assertEqual(len(api.gcode), 1)

    def slow_copy(self):
        """A copy that takes a while, as a large file on the printer's eMMC does."""
        def copy(origin, target):
            time.sleep(.2)
            shutil.copyfile(origin, target)
        return mock.patch.object(self.component, "shutil", types.SimpleNamespace(copy=copy, rmtree=shutil.rmtree))

    def test_moonraker_answers_while_the_file_is_copied(self):
        api, home = self.api("standby")

        async def start():
            ticks = 0
            started = asyncio.ensure_future(api.start_print("other.gcode"))
            while not started.done():
                ticks += 1
                await asyncio.sleep(.01)
            return ticks
        with mock.patch.dict(os.environ, {"HOME": str(home)}), self.slow_copy():
            self.assertGreater(asyncio.run(start()), 5)
        self.assertEqual(self.cache(home), ["other.gcode"])
        self.assertEqual(api.events[0], (True, "server:gcode_response", "// metadata=null"))

    def test_a_second_start_waits_for_the_first_and_is_then_refused(self):
        for second in (lambda api: api.start_print("second.gcode"),
                       lambda api: api._async_download_and_start_print("https://example.invalid/a.gcode", "a.gcode")):
            api, home = self.api("standby")
            (home / "printer_data/gcodes/second.gcode").write_text("G1 X3\n")
            state = {"state": "standby"}

            async def query_objects(objects, default=None):
                return {"print_stats": dict(state), "virtual_sdcard": {}}

            async def run_gcode(script, default=None):
                self.assertEqual((home / "printer_data/.cache/other.gcode").read_text(), "G1 X2\n")
                state["state"] = "printing"
                api.gcode.append(script)
                return "ok"
            api.query_objects, api.run_gcode = query_objects, run_gcode

            async def both():
                api._vo_start_lock = asyncio.Lock()
                return await asyncio.gather(api.start_print("other.gcode"), second(api), return_exceptions=True)
            listdir, exists = os.listdir, os.path.exists
            cloud = "/home/qidi/printer_data/.cache"
            here = lambda path: str(path).replace(cloud, str(home / "printer_data/.cache"))  # noqa: E731
            with mock.patch.dict(os.environ, {"HOME": str(home)}), self.slow_copy(), \
                    mock.patch.dict(sys.modules, {"aiohttp": types.ModuleType("aiohttp")}), \
                    mock.patch.object(os, "listdir", lambda path: listdir(here(path))), \
                    mock.patch.object(os.path, "exists", lambda path: exists(here(path))):
                first, other = asyncio.run(both())
            self.assertEqual(first, "ok")
            self.assertEqual(len(api.gcode), 1)
            self.assertEqual(self.cache(home), ["other.gcode"])
            self.assertEqual(api.forgotten, [["printing.gcode"]])  # by the first, and not of the print it started
            if other is None:  # the download reports its refusal to the cloud
                self.assertEqual(api.events[-1][2]["failCause"], REFUSAL)
            else:
                self.assertRegex(str(other), REFUSAL)

    def test_a_file_that_cant_be_copied_is_reported_as_before(self):
        api, home = self.api("standby")
        full = types.SimpleNamespace(f_frsize=1, f_bfree=1)
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            with mock.patch.object(os, "statvfs", lambda path: full), \
                    self.assertRaisesRegex(ServerError, "Insufficient disk space, unable to read the file.") as failed:
                asyncio.run(api.start_print("other.gcode"))
            self.assertEqual(failed.exception.status_code, 500)
            self.assertEqual(api.events, [
                (True, "server:gcode_response", "!! Insufficient disk space, unable to read the file.")])
            with self.assertRaises(FileNotFoundError):
                asyncio.run(api.start_print("gone.gcode"))
            self.assertEqual(api.gcode, [])
            # Neither keeps the next one from starting.
            asyncio.run(api.start_print("other.gcode"))
        self.assertEqual(len(api.gcode), 1)

    def test_an_earlier_releases_patch_is_brought_up_to_date(self):
        current = moonraker_klippy_apis.patch_klippy_apis(STOCK)
        for blocks in (moonraker_klippy_apis.PREVIOUS_BLOCKS, moonraker_klippy_apis.ON_LOOP_BLOCKS):
            earlier = STOCK
            for stock, patched in blocks:
                earlier = earlier.replace("\n".join(stock) + "\n", "\n".join(patched) + "\n", 1)
            self.assertNotEqual(earlier, current)
            self.assertEqual(moonraker_klippy_apis.patch_klippy_apis(earlier), current)
        self.assertEqual(moonraker_klippy_apis.patch_klippy_apis(current), current)
        crlf = STOCK.replace("\n", "\r\n")
        self.assertEqual(moonraker_klippy_apis.patch_klippy_apis(crlf), current.replace("\n", "\r\n"))

    def test_an_unknown_file_is_left_alone(self):
        changed = STOCK.replace("        if(need_extract) :\n", "        if need_extract:\n", 1)
        with self.assertRaises(moonraker_klippy_apis.MoonrakerKlippyApisError):
            moonraker_klippy_apis.patch_klippy_apis(changed)


if __name__ == "__main__":
    unittest.main()
