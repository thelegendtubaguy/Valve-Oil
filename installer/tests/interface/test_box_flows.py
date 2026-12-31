"""Box flow records from Klipper's socket to Valve Oil UI's requests and the support bundle (openspec/specs/qidi-box-motion,
"Flow records are kept"). The records are the ones the flow tests make (test_box_flow_record.py), and Klipper's side of
the socket is tested in installer/tests/klipper/test_box_flow_record.py."""
from __future__ import annotations

import io
import json
import sqlite3
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from installer.tests.helpers import REPO_ROOT, temp_path
from installer.tests.interface.harness import WAIT, Printer, Service, for_each_implementation, port
from installer.tests.interface.status_printer import (KLIPPY_SOCKET, PRINTER_DATA, FakeKlipper, KlipperError,
                                                      StatusCase)

BASE = f"http://127.0.0.1:{port(7135)}/api/flows"
DATABASE = f"{PRINTER_DATA}/valve_oil/box_flows.db"
FIXTURE = json.loads((REPO_ROOT / "ui/src/components/box/flows/fixtures/flows.json").read_text(encoding="utf-8"))
# The fixture has its names as IDs, in place of the random ones.
RECORDS = {name: {**record, "id": f"{number:016x}"} for number, (name, record) in enumerate(FIXTURE.items(), 1)}


def measured(name: str, what: str) -> float:
    return next(mark["mm"] for mark in RECORDS[name]["marks"] if mark["name"] == "measured" and mark["what"] == what)


class Klipper(FakeKlipper):
    """Klipper's socket as box_flow_record.py answers it. `waiting` holds each record until the service has it."""

    def __init__(self, path: Path, waiting: dict | None = None) -> None:
        self.waiting, self.template = dict(waiting or {}), None
        self.stored: list[str] = []
        super().__init__(path, {}, methods={"vo_box_flows/follow": self.follow, "vo_box_flows/stored": self.store})

    def follow(self, params: dict) -> dict:
        self.template = params["response_template"]
        for number in list(self.waiting):
            self.send(number)
        return {"waiting": len(self.waiting)}

    def store(self, params: dict) -> dict:
        self.stored.append(params["id"])
        self.waiting.pop(params["id"], None)
        return {}

    def send(self, number: str) -> None:
        params = {"id": number, "record": json.dumps(self.waiting[number])}
        self.clients[-1].sendall(json.dumps({**self.template, "params": params}).encode() + b"\x03")

    def record(self, record: dict) -> None:
        self.waiting[record["id"]] = record
        if self.template is not None:
            self.send(record["id"])


def get(path: str = "") -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(BASE + path, timeout=10) as answer:
            return answer.status, json.loads(answer.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


class BoxFlows:
    implementation = None

    def setUp(self) -> None:
        self.printer = Printer(time_scale=0.05)
        self.addCleanup(self.printer.remove)
        self.printer.path(DATABASE).parent.mkdir(parents=True)
        self.service = None

    def klipper(self, *records: dict) -> Klipper:
        klipper = Klipper(self.printer.path(KLIPPY_SOCKET), {record["id"]: record for record in records})
        self.addCleanup(klipper.close)
        return klipper

    def start(self) -> None:
        self.service = Service(self.implementation, self.printer).start()
        self.addCleanup(self.service.stop)
        self.until(self.answers)

    @staticmethod
    def answers() -> bool:
        try:
            return get()[0] == 200
        except OSError:
            return False

    def until(self, condition) -> None:
        deadline = time.monotonic() + WAIT
        while not condition():
            if time.monotonic() > deadline:
                self.fail("it didn't happen in time")
            time.sleep(0.02)

    def test_records_are_saved_answered_listed_and_read_back_whole(self) -> None:
        klipper = self.klipper(RECORDS["load"], RECORDS["change"])
        self.start()
        self.until(lambda: len(klipper.stored) == 2)
        klipper.record(RECORDS["failed"])
        self.until(lambda: len(klipper.stored) == 3)
        self.assertEqual(klipper.waiting, {})
        flows = get()[1]["flows"]
        self.assertEqual([flow["kind"] for flow in flows], ["load", "change", "load"])
        self.assertEqual([flow["result"] for flow in flows], ["failed", "done", "done"])
        self.assertEqual(flows[0]["error"]["code"], "QDE_004_006")
        # The distances vo_box_motion measured.
        self.assertEqual((flows[2]["push"], flows[1]["push"], flows[1]["pull"]),
                         (measured("load", "push"), measured("change", "push"), measured("change", "pull")))
        self.assertEqual(get("/" + RECORDS["change"]["id"]), (200, RECORDS["change"]))
        self.assertEqual([flow["id"] for flow in get("?result=failed,recovered")[1]["flows"]],
                         [RECORDS["failed"]["id"]])
        self.assertEqual([flow["kind"] for flow in get("?limit=1&before=3")[1]["flows"]], ["change"])
        self.assertEqual(get("/lengths")[1]["slots"]["0"]["push"], [measured("load", "push")])

    def test_klipper_and_the_service_can_restart(self) -> None:
        first = self.klipper(RECORDS["load"])
        self.start()
        self.until(lambda: first.stored)
        first.close()
        # A record sent twice, as when its answer was lost, is one flow.
        second = self.klipper(RECORDS["load"], RECORDS["unload"])
        self.until(lambda: len(second.stored) == 2)
        self.assertEqual(len(get()[1]["flows"]), 2)
        self.service.stop()
        self.assertEqual(len(second.stored), 2)
        second.template = None
        second.record(RECORDS["recovered"])
        self.start()
        self.until(lambda: len(second.stored) == 3)
        self.assertEqual([flow["result"] for flow in get()[1]["flows"]], ["recovered", "done", "done"])

    def test_klipper_without_box_flows_is_asked_once(self) -> None:
        def missing(_params: dict) -> None:
            raise KlipperError("No registered callback for path 'vo_box_flows/follow'")
        klipper = self.klipper()
        klipper.methods["vo_box_flows/follow"] = missing
        klipper.state = "startup"
        self.start()
        asked = lambda: [request["method"] for request in klipper.requests].count("vo_box_flows/follow")
        self.until(lambda: asked() > 2)
        klipper.state = "ready"
        self.until(lambda: klipper.requests[-1]["method"] == "info")
        time.sleep(0.3)
        before = asked()
        time.sleep(0.5)
        self.assertEqual((asked(), klipper.connections), (before, 1))

    def test_a_damaged_file_loses_only_what_it_held(self) -> None:
        self.printer.write(DATABASE, "damaged " * 1000)
        klipper = self.klipper(RECORDS["load"])
        self.start()
        self.until(lambda: klipper.stored)
        self.assertEqual(len(get()[1]["flows"]), 1)
        self.assertTrue(self.printer.path(DATABASE + ".damaged").exists())


class BundledFlows(StatusCase):
    def test_the_support_bundle_has_the_records(self) -> None:
        database = self.printer.path(DATABASE)
        database.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(database) as connection:
            connection.executescript((REPO_ROOT / "rust/vo-services/src/filaments/flows.sql").read_text("utf-8"))
            connection.execute("INSERT INTO flow (id, start, seconds, kind, result) VALUES (1, 2, 3, 'load', 'failed')")
            connection.execute("INSERT INTO trace VALUES (1, 1, x'00')")
        connection.close()
        self.start()
        status, _, data = self.call("GET", "/api/support-bundle")
        self.assertEqual(status, 200)
        copied = temp_path("flows-") / "box_flows.db"
        with zipfile.ZipFile(io.BytesIO(data)) as bundle:
            copied.write_bytes(bundle.read("valve-oil/box_flows.db"))
        connection = sqlite3.connect(copied)
        self.addCleanup(connection.close)
        self.assertEqual(connection.execute("SELECT f.kind, f.result, t.record FROM flow f JOIN trace t USING (seq)")
                         .fetchall(), [("load", "failed", b"\0")])


for_each_implementation("filaments", globals(), BoxFlows)
for_each_implementation("status", globals(), BundledFlows)
del BoxFlows, BundledFlows


if __name__ == "__main__":
    unittest.main()
