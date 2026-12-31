"""QIDI's Moonraker as shipped, with the edits vo_moonraker_fixes makes to its statistics, its Klipper connection, its
history and its uploads."""
from __future__ import annotations

import asyncio
import importlib.util
import sqlite3
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

from installer.tests.helpers import FIXTURES_ROOT, temp_path
from installer.tests.host.test_moonraker_file_reads import QIDI_FILES, ServerError, load_file_manager, load_payload


class Stub(types.ModuleType):
    """A Moonraker module QIDI's code imports names from."""

    __path__: list[str] = []

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return type(name, (), {"__init__": lambda self, *args, **kwargs: None})


def load(name, *, fixes=None, path=None):
    """QIDI's component `name`, with fixes' edits when given."""
    stubs = {stub: Stub(stub) for stub in (
        "moonraker", "moonraker.components", "moonraker.common", "moonraker.utils", "moonraker.utils.json_wrapper",
        "moonraker.utils.ioctl_macros")}
    stubs["moonraker.common"].RequestType = types.SimpleNamespace(GET=1, POST=2, DELETE=4)
    stubs["moonraker.common"].SqlTableDefinition = object
    module_name = f"moonraker.components.{name}"
    with mock.patch.dict(sys.modules, stubs):
        spec = importlib.util.spec_from_file_location(module_name, path or FIXTURES_ROOT / f"moonraker_{name}.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    if fixes is not None:
        module.edited = getattr(fixes, f"apply_{name}")(module)
    return module


class Loop:
    def register_timer(self, callback):
        return callback

    async def run_in_thread(self, callback, *args):
        return callback(*args)


CONFIG_ITEMS = {"printing.polar_cooler": "1", "nozzle.diameter": ["0.4"]}


class Statistics(unittest.TestCase):
    """Moonraker's notify_proc_stat_update, from files that stand in for /proc and /sys."""

    FILES = {
        "TEMPERATURE_PATH": "48750\n",
        "NET_DEV_PATH": "Inter-|   Receive  |  Transmit\n face |bytes packets|bytes packets\n"
                        "    lo: 10 1 0 0 0 0 0 0 20 2 0 0 0 0 0 0\n  eth0: 300 3 4 5 0 0 0 0 600 6 7 8 0 0 0 0\n",
        "CPU_STAT_PATH": "cpu  100 0 50 800 0 0 0 0 0 0\ncpu0 50 0 25 400 0 0 0 0 0 0\nintr 5 1\nctxt 9\n",
        "MEM_AVAIL_PATH": "MemTotal:         494216 kB\nMemFree:           20000 kB\nMemAvailable:     201000 kB\n",
    }

    def setUp(self):
        self.fixes = load_payload()
        self.root = temp_path("vo-proc-")

    def stats(self, fixes=None):
        module = load("proc_stats", fixes=fixes)
        for name, text in self.FILES.items():
            (self.root / name).write_text(text)
            setattr(module, name, str(self.root / name))
        (self.root / "smaps_rollup").write_text("5500-7ff [rollup]\nRss:               52096 kB\nPss: 50000 kB\n")
        module.STATM_FILE_PATH = str(self.root / "smaps_rollup")
        sent = []
        components = {
            "websockets": types.SimpleNamespace(get_count=lambda: 3),
            "database": types.SimpleNamespace(get_status=lambda eventtime: CONFIG_ITEMS,
                                              log_system_stats=lambda cpu, memory: None),
            "timelapse": types.SimpleNamespace(get_status=lambda eventtime: {"enabled": True}),
        }
        ignore = lambda *args: None  # noqa: E731
        server = types.SimpleNamespace(
            get_event_loop=Loop, register_endpoint=ignore, register_event_handler=ignore,
            register_notification=ignore, lookup_component=components.__getitem__,
            send_event=lambda name, data: sent.append(data))
        stats = module.ProcStats(types.SimpleNamespace(get_server=lambda: server))
        if fixes is not None:
            self.assertTrue(module.edited)
            (self.root / "statm").write_text(f"90000 {52096 * 1024 // fixes.os.sysconf('SC_PAGE_SIZE')} 3000 1 0 2 0\n")
            self.assertEqual(stats.smaps.path, "/proc/self/statm")
            stats.smaps = self.fixes._OwnMemory(self.root / "statm")
            for name in ("smaps", "temp_file", "netdev_file", "cpu_stats_file", "meminfo_file"):
                self.addCleanup(lambda kept=getattr(stats, name): kept.file and kept.file.close())
        return stats, sent

    def updates(self, stats, sent):
        """What clients get for two updates a second apart, less the clocks."""
        def write(name, before, after):
            path = self.root / name
            path.write_text(path.read_text().replace(before, after))
        asyncio.run(stats._handle_stat_update(100.))
        write("CPU_STAT_PATH", "100 0 50 800", "160 0 70 920")
        write("NET_DEV_PATH", "300 3", "900 9")
        write("TEMPERATURE_PATH", "48750", "51250")
        asyncio.run(stats._handle_stat_update(101.))
        for data in sent:
            del data["moonraker_stats"]["time"], data["moonraker_stats"]["cpu_usage"]
            for device in data["network"].values():
                device.pop("bandwidth", None)
        return sent

    def test_the_numbers_stay_what_they_were(self):
        stock = self.updates(*self.stats())
        fixed = self.updates(*self.stats(self.fixes))
        self.assertEqual(stock[1]["system_cpu_usage"], {"cpu": 40.})
        self.assertEqual(stock[1]["cpu_temp"], 51.25)
        self.assertEqual(stock[1]["moonraker_stats"], {"memory": 52096, "mem_units": "kB"})
        self.assertEqual(fixed, stock)

    def test_each_file_is_opened_once_and_again_after_it_failed(self):
        stats, sent = self.stats(self.fixes)
        opened = []
        with mock.patch.object(self.fixes, "open", create=True, side_effect=lambda path, *args, **kwargs: (
                opened.append(Path(path).name) or open(path, *args, **kwargs))):
            self.updates(stats, sent)
            self.assertEqual(sorted(opened), sorted([*self.FILES, "statm"]))
            stats.temp_file.path = str(self.root / "gone")
            stats.temp_file.file.close()
            stats.temp_file.file = None
            self.assertIsNone(stats._get_cpu_temperature())
            (self.root / "gone").write_text("30000\n")
            self.assertEqual(stats._get_cpu_temperature(), 30.)

    @unittest.skipUnless(sys.platform.startswith("linux"), "reads Linux's /proc")
    def test_the_memory_is_the_same_kind_of_number(self):
        rollup = Path("/proc/self/smaps_rollup").read_text().split("Rss:")[1].split()
        self.fixes._imports()
        words = self.fixes._OwnMemory("/proc/self/statm").read_text().split()
        self.assertEqual(words[2], rollup[1])
        self.assertAlmostEqual(int(words[1]), int(rollup[0]), delta=2048)

    def test_another_version_is_left_as_it_is(self):
        for name in ("proc_stats", "klippy_connection", "history"):
            path = temp_path("vo-moonraker-other-") / f"{name}.py"
            path.write_text((FIXTURES_ROOT / f"moonraker_{name}.py").read_text(encoding="utf-8") + "# newer\n",
                            encoding="utf-8")
            with self.subTest(name=name):
                self.assertFalse(load(name, fixes=self.fixes, path=path).edited)
            crlf = (FIXTURES_ROOT / f"moonraker_{name}.py").read_bytes().replace(b"\n", b"\r\n")
            path.write_bytes(crlf)
            with self.subTest(name=name, line_endings="crlf, as QIDI ships it"):
                self.assertTrue(load(name, fixes=self.fixes, path=path).edited)


class Client:
    def __init__(self):
        self.got = []

    def send_status(self, status, eventtime):
        if status:
            self.got.append(status)


class KlipperConnection(unittest.TestCase):
    def connection(self, fixes=None):
        module = load("klippy_connection", fixes=fixes)
        connection = module.KlippyConnection.__new__(module.KlippyConnection)
        connection.subscriptions, connection.subscription_cache = {}, {}
        connection.subscription_lock = asyncio.Lock()
        connection.server = types.SimpleNamespace(error=ServerError)
        self.answer = {}

        async def request(web_request, timeout=None):
            if isinstance(self.answer, Exception):
                raise self.answer
            return {"eventtime": 5., "status": {name: dict(fields) for name, fields in self.answer.items()}}
        connection._request_standard = request
        return connection

    def subscribe(self, connection, client, objects):
        request = types.SimpleNamespace(get_args=lambda: {"objects": objects}, get_subscribable=lambda: client)
        return asyncio.run(connection._request_subscripton(request))["status"]

    def test_each_client_gets_the_same_updates(self):
        subscriptions = ({"extruder": ["temperature", "target"], "fan": None, "toolhead": None, "gone": None},
                         {"extruder": None}, {"fan": ["rpm"]}, {})
        updates = ({"extruder": {"temperature": 210., "power": .5}}, {"fan": {"speed": .3}, "other": {"a": 1}},
                   {"toolhead": {"position": [1, 2, 3]}, "extruder": {"power": .4}}, {"extruder": {}}, {})
        got = []
        for fixes in (None, load_payload()):
            connection = self.connection(fixes)
            connection.subscriptions = {Client(): dict(wanted) for wanted in subscriptions}
            for number, update in enumerate(updates):
                connection._process_status_update(float(number), {name: dict(item) for name, item in update.items()})
            got.append([client.got for client in connection.subscriptions])
        self.assertEqual(got[1], got[0])
        self.assertEqual(got[1][0], [{"extruder": {"temperature": 210.}}, {"fan": {"speed": .3}},
                                     {"toolhead": {"position": [1, 2, 3]}}])

    def test_a_client_that_subscribes_again_gets_only_its_answer(self):
        connection = self.connection(load_payload())
        page, other = Client(), Client()
        self.answer = {"fan": {"speed": 0.}}
        self.subscribe(connection, page, {"fan": None})
        self.subscribe(connection, other, {"fan": None})
        self.answer = {"fan": {"speed": 1.}}
        self.assertEqual(self.subscribe(connection, page, {"fan": None}), {"fan": {"speed": 1.}})
        self.assertEqual(page.got, [])
        self.assertEqual(other.got, [{"fan": {"speed": 1.}}])
        connection._process_status_update(6., {"fan": {"speed": .5}})
        self.assertEqual(page.got, [{"fan": {"speed": .5}}])
        # A request Klipper doesn't answer leaves the client its updates, and an empty one ends them.
        self.answer = ServerError("timeout")
        with self.assertRaises(ServerError):
            self.subscribe(connection, page, {"fan": ["rpm"]})
        self.assertEqual(connection.subscriptions[page], {"fan": None})
        self.answer = {}
        self.assertEqual(self.subscribe(connection, page, {}), {})
        self.assertNotIn(page, connection.subscriptions)


class HistoryEdits(unittest.TestCase):
    def update(self, value, fixes):
        module = load("history", fixes=fixes)
        database = sqlite3.connect(":memory:")
        self.addCleanup(database.close)
        database.execute("CREATE TABLE job_history (job_id INTEGER PRIMARY KEY, status TEXT, print_duration REAL)")
        database.executemany("INSERT INTO job_history VALUES (?, ?, ?)", ((1, "interrupted", 1.), (26, "completed", 2.)))

        class Table:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def execute(self, sql, params=()):
                return database.execute(sql, params)
        history = module.History.__new__(module.History)
        history.history_table = Table()
        field = "print_duration" if isinstance(value, float) else "status"
        arguments = {"job_id": "00001A", "update_fields": field, "update_value": value}
        request = types.SimpleNamespace(get_str=arguments.get, get=arguments.get)
        self.assertEqual(asyncio.run(history._handle_update_one_job_id(request)), {"result": "success"})
        return database.execute("SELECT * FROM job_history ORDER BY job_id").fetchall()

    def test_an_edit_changes_one_job_to_the_value_it_names(self):
        fixes = load_payload()
        for value in ("cancelled", 12.5):
            with self.subTest(value=value):
                self.assertEqual(self.update(value, fixes), self.update(value, None))
        for value in ("it's done", "x', print_duration = 0 WHERE 1 --"):
            with self.subTest(value=value):
                self.assertEqual(self.update(value, fixes), [(1, "interrupted", 1.), (26, value, 2.)])


class Uploads(unittest.TestCase):
    def test_an_upload_stays_in_its_root(self):
        root = temp_path("vo-uploads-")
        (root / "gcodes").mkdir()
        (root / "gcodes_old").mkdir()
        module = load_file_manager(QIDI_FILES[1], load_payload())
        manager = module.FileManager.__new__(module.FileManager)
        manager.server = types.SimpleNamespace(error=ServerError)
        manager.file_paths = {"gcodes": str(root / "gcodes")}

        def parse(**fields):
            return manager._parse_upload_args({"filename": "part.gcode", "tmp_file_path": "/tmp/upload", **fields})
        self.assertEqual(parse()["dest_path"], str(root / "gcodes/part.gcode"))
        self.assertEqual(parse(path="folder")["dest_path"], str(root / "gcodes/folder/part.gcode"))
        for path in ("../gcodes_old", "..", "folder/../../gcodes_old"):
            with self.subTest(path=path), self.assertRaises(ServerError):
                parse(path=path)


class EditedMethods(unittest.TestCase):
    def test_a_method_that_changed_isnt_edited(self):
        fixes = load_payload()
        module = load("history", fixes=fixes)
        source = (FIXTURES_ROOT / "moonraker_history.py").read_text(encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "add_job has changed"):
            fixes._edit(module, source, module.History, "add_job", (("not in it", ""),))


if __name__ == "__main__":
    unittest.main()
