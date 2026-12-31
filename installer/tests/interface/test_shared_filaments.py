"""The filament service's calls for paired printers (openspec/changes/archive/2026-12-27-pair-printers), with the installer that writes the
same database before the service starts and takes its writes back when an install fails, and Klipper's module that reads
it. How printers end up with the same filaments is in rust/vo-services/src/filaments/shared/tests.rs."""
from __future__ import annotations

import contextlib
import dataclasses
import http.client
import json
import socket
import sqlite3
import time
import unittest
from dataclasses import replace

from installer.runtime import filament_library
from installer.tests.interface.harness import FakeMoonraker, Printer, Service, for_each_implementation, port
from installer.tests.klipper_fakes import load_extra

PRINTER_DATA = "/home/qidi/printer_data"
ME, OTHER = "00000001-0000-4000-8000-000000000000", "00000002-0000-4000-8000-000000000000"
FILAMENT = "11111111-0000-4000-8000-000000000000"
PRINTING = {"print_stats": {"state": "printing"}, "idle_timeout": {"state": "Printing"}}
PACKAGE = filament_library.load_package()
SHIPPED = PACKAGE.by_id()


def values(maximum=260):
    entry = dict(SHIPPED["QFA00"].entry, filament_vendor="Acme", nozzle_temperature=[230, maximum])
    entry.pop("filament_id")
    return entry


def change(order, name="Shop PETG", by=OTHER, **value):
    return {"kind": "filaments", "id": FILAMENT, "order": order, "by": by, "deleted": False,
            "value": {"name": name, "entry": values(), "names": [["QFJ00", name]], **value}}


class SharedFilaments:
    implementation = None

    def setUp(self):
        self.printer = Printer(time_scale=0.01)
        self.addCleanup(self.printer.remove)
        self.data = self.printer.path(PRINTER_DATA)
        self.printer.write(f"{PRINTER_DATA}/config/saved_variables.cfg", "[Variables]\nfilament_slot0 = 'QFA00'\n")
        self.printer.write(f"{PRINTER_DATA}/valve_oil/group.json",
                           json.dumps({"id": ME, "name": "Max 4", "printers": [], "since": {"filaments": "x"}}))
        self.install()

    def install(self, package=PACKAGE):
        return filament_library.prepare(
            printer_data_root=self.data, config_root=self.data / "config", installer_root=self.data / "none",
            environ={"VO_SYSTEM_ROOT": str(self.printer.root)}, printer=None, firmware="", backup=None, package=package)

    def start(self):
        self.service = Service(replace(self.implementation, service="filaments"), self.printer).start()
        self.addCleanup(self.stop)
        self.until(lambda: self.library() is not None)

    def stop(self):
        if self.service.process.poll() is None:
            self.service.stop()

    def until(self, condition):
        deadline = time.monotonic() + 10
        while not condition():
            self.assertLess(time.monotonic(), deadline, "not within 10 s")
            time.sleep(0.01)

    def listens(self):
        with socket.socket() as connection:
            return connection.connect_ex(("127.0.0.1", port(7135))) == 0

    def call(self, method, path, body=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", port(7135), timeout=5)
        try:
            connection.request(method, path, body if isinstance(body, (str, type(None))) else json.dumps(body), headers)
            answer = connection.getresponse()
            return answer.status, json.loads(answer.read())
        finally:
            connection.close()

    def get(self, path):
        status, body = self.call("GET", path)
        self.assertEqual(status, 200, body)
        return body

    def give(self, *changes):
        status, body = self.call("POST", "/share/v1/filaments/changes", {"from": OTHER, "changes": list(changes)})
        self.assertEqual(status, 200, body)
        return body["taken"], body["waiting"]

    def library(self):
        """The own and edited filaments, as {name: ID}."""
        with contextlib.suppress(OSError):
            status, body = self.call("GET", "/api/library")
            if status == 200:
                return {item["name"]: item["id"] for item in body["filaments"] if item["origin"] != "valve_oil"}
        return None

    def save(self, filament_id, name, maximum=260):
        entry = dict(values(maximum), filament_id=filament_id or "")
        status, body = self.call("POST", "/api/save", {"id": filament_id, "name": name, "entry": entry},
                                 **{"X-Valve-Oil": "filaments", "Content-Type": "application/json"})
        self.assertEqual(status, 200, body)
        return body["filament"]["id"]

    def changes(self):
        return {item["id"]: item for item in self.get("/share/v1/filaments/changes")["changes"]}

    def test_an_install_and_one_taken_back_keep_each_filaments_uuid(self):
        self.start()
        own, edited = self.save(None, "Shop PETG"), self.save("QFA00", SHIPPED["QFA00"].name)
        shared = self.changes()
        self.assertEqual([edited, len(shared)], ["QFA00", 2])
        self.stop()
        # A release without that shipped filament, which fails after the service of the new one ran.
        smaller = dataclasses.replace(PACKAGE, filaments=PACKAGE.filaments[1:])
        self.assertNotIn("QFA00", smaller.by_id())
        outcome = self.install(smaller)
        self.start()
        self.assertEqual(self.changes(), shared)
        self.stop()
        filament_library.undo(self.data, outcome)
        self.start()
        self.assertEqual(self.changes(), shared)
        self.assertEqual(self.library(), {"Shop PETG": own, SHIPPED["QFA00"].name: "QFA00"})
        # The next one goes through.
        self.stop()
        self.install()
        self.start()
        self.assertEqual(self.changes(), shared)
        self.assertEqual(self.save(own, "Shop PETG HF"), own)
        self.assertEqual(set(self.changes()), set(shared))

    def test_the_release_before_works_on_the_same_database(self):
        self.start()
        own = self.save(None, "Shop PETG")
        before = self.changes()
        self.stop()
        # As it reads and writes the library, with none of the tables for sharing in its schema.
        with contextlib.closing(sqlite3.connect(filament_library.database_path(self.data))) as database, database:
            self.assertEqual(database.execute("SELECT id FROM merged WHERE origin = 'own'").fetchall(), [(own,)])
            database.execute("DELETE FROM operator WHERE id = ?", (own,))
            database.execute("INSERT INTO operator (id, origin, position, name, entry) VALUES (?, 'own', 0, 'New', ?)",
                             (own, json.dumps(dict(values(), filament_id=own))))
        self.install()
        self.start()
        self.until(lambda: len(self.changes()) == 2)
        after = self.changes()
        [old] = before
        self.assertTrue(after.pop(old)["deleted"])
        [new] = after.values()
        self.assertEqual((new["value"]["name"], new["value"]["names"]), ("New", [[own, "New"]]))

    def test_a_change_waits_for_the_end_of_a_print_and_for_moonraker(self):
        moonraker = FakeMoonraker(self.printer)
        self.addCleanup(moonraker.close)
        self.start()
        self.assertEqual(self.give(change(5)), (1, 0))
        self.assertEqual(self.library(), {"Shop PETG": "QFJ00"})
        self.assertEqual(self.give(change(5)), (0, 0))
        moonraker.objects.update(PRINTING)
        self.assertEqual(self.give(change(6, "Renamed")), (1, 1))
        self.stop()
        self.start()
        self.assertEqual(self.library(), {"Shop PETG": "QFJ00"})
        self.assertEqual(self.changes()[FILAMENT]["value"]["name"], "Renamed")
        moonraker.objects["print_stats"] = {"state": "paused"}
        time.sleep(0.5)
        self.assertEqual(self.library(), {"Shop PETG": "QFJ00"})
        moonraker.objects.update({"print_stats": {"state": "complete"}, "idle_timeout": {"state": "Ready"}})
        self.until(lambda: self.library() == {"Renamed": "QFJ00"})
        moonraker.drop = True
        self.assertEqual(self.give(change(7, "Again")), (1, 1))
        time.sleep(0.5)
        self.assertEqual(self.library(), {"Renamed": "QFJ00"})
        moonraker.drop = False
        self.until(lambda: self.library() == {"Again": "QFJ00"})

    def test_klipper_gets_a_shared_filament_and_the_tags_written_for_it(self):
        moonraker = FakeMoonraker(self.printer)
        self.addCleanup(moonraker.close)
        self.start()
        self.save(None, "Mine")
        self.give(change(5), change(4, "Old name", names=[["QFJ07", "Old name"]]))
        self.stop()
        database = filament_library.database_path(self.data)
        with contextlib.closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as reading:
            entries, names = load_extra("filament_library").qidi_shape(
                reading.execute("SELECT id, name, entry FROM merged"))
            tags = reading.execute("SELECT tag_id, tag_name, id, own FROM tag_names").fetchall()
        self.assertEqual(names["QFJ01"], "Shop PETG")
        self.assertEqual(entries["Shop PETG"], dict(values(), filament_id="QFJ01"))
        self.assertEqual(set(tags), {("QFJ00", "Mine", "QFJ00", 1), ("QFJ01", "Shop PETG", "QFJ01", 1),
                                     ("QFJ00", "Shop PETG", "QFJ01", 0), ("QFJ07", "Old name", "QFJ01", 0)})

    def test_only_this_printers_own_services_are_answered(self):
        self.start()
        path = "/share/v1/filaments/changes"
        for headers in ({"Host": "printer.local"}, {"Host": "127.0.0.1"}, {"Origin": "http://elsewhere"}):
            for method, body in (("GET", None), ("POST", {"from": OTHER, "changes": [change(5)]})):
                self.assertEqual(self.call(method, path, body, **headers)[0], 403, headers)
        for method, bad in (("GET", "/share/v1/spoons/changes"), ("GET", "/share/v1/filaments"),
                            ("DELETE", path), ("GET", "/share/v1/filaments/nothing")):
            self.assertEqual(self.call(method, bad)[0], 404, bad)
        for body in ("", "[]", {"from": "someone", "changes": []}, {"from": OTHER}):
            self.assertEqual(self.call("POST", path, body)[0], 400, body)
        self.assertEqual(self.call("GET", f"{path}?after=x")[0], 400)
        self.assertEqual(self.call("POST", "/share/v1/filaments/questions", {"answers": [{"id": "x"}]})[0], 400)
        # What can't be right in a page is left out, and the rest is taken.
        self.assertEqual(self.give({"id": 5}, change(5) | {"id": "text"}, change(5, by="x"), change(5))[0], 1)
        # A library that can't be read says so, and is left as it is.
        self.stop()
        database = filament_library.database_path(self.data)
        database.write_bytes(b"not a database, and longer than nothing")
        self.service = Service(replace(self.implementation, service="filaments"), self.printer).start()
        self.until(self.listens)
        status, body = self.call("GET", path)
        self.assertEqual(status, 500)
        self.assertIn("The filament library couldn't be read or saved", body["message"])
        self.assertEqual(database.read_bytes(), b"not a database, and longer than nothing")


for_each_implementation("filaments", globals(), SharedFilaments)

if __name__ == "__main__":
    unittest.main()
