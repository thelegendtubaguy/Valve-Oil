"""vo-services notify: destinations are set up over its API and messages about the printer go out through Apprise
(openspec/specs/valve-oil-system, "The printer sends notifications"). A stand-in for the printer's Python records what
the service hands `installer/system/vo_notify.py` and answers as it does; test_vo_notify.py covers that script."""
from __future__ import annotations

import http.client
import io
import json
import stat
import sys
import threading
import time
import unittest
import zipfile
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from installer.tests.interface.harness import WAIT, FakeMoonraker, Printer, Service, for_each_implementation, port
from installer.tests.interface.status_printer import StatusCase

DESTINATIONS = "/home/qidi/printer_data/valve_oil/notifications.json"
CACHE = "/home/qidi/.cache/valve-oil/notify"
SHARED = "/home/qidi/printer_data/valve_oil/notifications-shared.json"
GROUP = "/home/qidi/printer_data/valve_oil/group.json"
SECRET = "very-secret-topic"
THIS, OTHER, THEIRS, OTHERS = (f"{number:08}-0000-4000-8000-000000000000" for number in (1, 2, 3, 4))
POST_HEADERS = {"Content-Type": "application/json", "X-Valve-Oil": "notify"}
# Answers `check` by the address and `send` with the failures the test asked for, and keeps each run.
HELPER = """#!{python}
import json, pathlib, sys, time
fake = pathlib.Path({fake!r})
script, wheels, cache, job = sys.argv[2:]
given = json.load(sys.stdin) if job != "services" else None
if job == "send":
    for message in given["messages"]:
        message["photo"] = message["photo"] and pathlib.Path(message["photo"]).read_bytes().hex()
with open(fake / "apprise.jsonl", "a") as runs:
    runs.write(json.dumps([job, given]) + "\\n")
(pathlib.Path(cache) / "apprise-1").mkdir(parents=True, exist_ok=True)
if job == "services":
    answer = {{"services": [{{"id": "ntfys", "name": "ntfy"}}]}}
elif job == "check":
    known = given["url"].startswith("ntfys://")
    answer = {{"ok": True, "service": "ntfy", "photo": True, "address": "ntfys://v...c"}} if known else \\
        {{"ok": False, "error": "Apprise doesn't recognize this address."}}
else:
    while (fake / "held").exists():
        time.sleep(0.02)
    failing = fake / "failing"
    fails = int(failing.read_text()) if failing.exists() else 0
    failing.write_text(str(max(0, fails - 1)))
    answer = {{"results": [{{"id": m["id"], "ok": not fails, "error": "No route to host" if fails else None}}
                         for m in given["messages"]]}}
print(json.dumps(answer))
"""


def service(name: str, topic: str) -> dict:
    """A service as another printer shares it."""
    return {"name": name, "service": "ntfy", "takes_photo": True, "address": f"ntfys://{topic[0]}...c",
            "events": ["finished"], "photo": False, "url": f"ntfys://{topic}"}


class NotifyCase:
    def setUp(self) -> None:
        self.printer = Printer(time_scale=0.05)
        self.addCleanup(self.printer.remove)
        python = self.printer.write("/usr/bin/python3", HELPER.format(python=sys.executable,
                                                                      fake=str(self.printer.fake_dir)))
        python.chmod(0o755)
        self.status = {"webhooks": {"state": "ready", "state_message": "Printer is ready"},
                       "print_stats": {"state": "standby", "filename": "", "message": ""},
                       "vo_load_alert": {"pause": None}, "vo_step_loss_monitor": {"cancellation": None}}
        self.moonraker = FakeMoonraker(
            self.printer,
            objects={"print_stats": {"state": "complete", "total_duration": 4980.0}},
            methods={"printer.objects.subscribe": lambda _params: {"eventtime": 1.0, "status": self.status}})
        self.addCleanup(self.moonraker.close)
        self.service = Service(self.implementation, self.printer)
        self.addCleanup(self.service.stop)

    # ---- The service ----

    def call(self, method: str, path: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, dict]:
        connection = http.client.HTTPConnection("127.0.0.1", port(7136), timeout=WAIT)
        try:
            connection.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers or {})
            answer = connection.getresponse()
            return answer.status, json.loads(answer.read())
        finally:
            connection.close()

    def post(self, path: str, body: dict) -> tuple[int, dict]:
        return self.call("POST", path, body, POST_HEADERS)

    def start(self) -> None:
        self.service.start()
        self.until(self.listening, "the service listening")

    def listening(self) -> bool:
        try:
            return self.call("GET", "/api/destinations")[0] == 200
        except OSError:
            return False

    def until(self, condition, what: str):
        deadline = time.monotonic() + WAIT
        while time.monotonic() < deadline:
            value = condition()
            if value:
                return value
            time.sleep(0.02)
        raise AssertionError(f"{what} not within {WAIT} s")

    def add(self, **more) -> int:
        """Set up a destination and wait until the service follows the printer."""
        followed = len(self.moonraker.called("printer.objects.subscribe"))
        status, answer = self.post("/api/save", {"id": None, "name": "Phone", "url": f"ntfys://{SECRET}",
                                                 "events": ["attention", "finished", "failed"], "photo": False, **more})
        self.assertEqual(status, 200, answer)
        if not followed:
            self.moonraker.wait_for("printer.objects.subscribe")
        return answer["id"]

    def runs(self, job: str) -> list:
        try:
            lines = (self.printer.fake_dir / "apprise.jsonl").read_text().splitlines()
        except FileNotFoundError:
            return []
        return [given for name, given in map(json.loads, lines) if name == job]

    def messages(self) -> list[dict]:
        return [message for run in self.runs("send") for message in run["messages"]]

    def sent(self, count: int) -> list[dict]:
        return self.until(lambda: len(self.messages()) >= count and self.messages(), f"{count} messages")

    # ---- Setting up ----

    def test_a_destination_is_kept_privately_and_shown_without_its_secrets(self) -> None:
        self.start()
        destination = self.add()
        status, answer = self.call("GET", "/api/destinations")
        self.assertEqual(status, 200)
        self.assertNotIn(SECRET, json.dumps(answer))
        self.assertEqual(answer["destinations"], [{
            "id": destination, "name": "Phone", "service": "ntfy", "takes_photo": True, "address": "ntfys://v...c",
            "events": ["attention", "finished", "failed"], "photo": False, "last": None}])
        self.assertEqual(stat.S_IMODE(self.printer.path(DESTINATIONS).stat().st_mode), 0o600)

        # An edit without an address keeps it, and it survives a restart.
        self.assertEqual(self.post("/api/save", {"id": destination, "name": "My phone", "url": None,
                                                 "events": ["finished"], "photo": True})[0], 200)
        self.assertEqual(len(self.runs("check")), 1)
        self.service.stop()
        self.start()
        self.assertEqual(self.post("/api/test", {"id": destination})[0], 200)
        [message] = self.messages()
        self.assertEqual(message["url"], f"ntfys://{SECRET}")
        self.assertEqual(message["title"], "Test notification")

    def test_a_test_message_that_fails_says_why_on_the_page_and_in_the_log(self) -> None:
        self.start()
        destination = self.add()
        (self.printer.fake_dir / "failing").write_text("1")
        status, answer = self.post("/api/test", {"id": destination})
        self.assertEqual((status, answer["error"]), (502, "No route to host"))
        [shown] = self.call("GET", "/api/destinations")[1]["destinations"]
        self.assertEqual(shown["last"]["error"], "No route to host")
        self.service.stop()
        self.assertIn("Test message to Phone failed: No route to host", self.service.output)
        self.assertNotIn(SECRET, self.service.output)

    def test_what_cant_be_saved_is_refused(self) -> None:
        self.start()
        new = {"id": None, "name": "Phone", "url": f"ntfys://{SECRET}", "events": ["finished"], "photo": False}
        for change, status in (({"url": "nonsense"}, 400), ({"url": None}, 400), ({"name": " "}, 400),
                               ({"name": "x" * 61}, 400), ({"events": ["layer"]}, 400), ({"id": 9}, 404),
                               ({"url": "ntfys://" + "x" * 2048}, 400)):
            self.assertEqual(self.post("/api/save", {**new, **change})[0], status, change)
        self.assertEqual(self.call("POST", "/api/save", new, {"Content-Type": "application/json"})[0], 403)
        self.assertEqual(self.post("/api/test", {"id": 1})[0], 404)
        self.assertFalse(self.printer.path(DESTINATIONS).exists())
        for index in range(10):
            self.assertEqual(self.post("/api/save", {**new, "name": f"Phone {index}"})[0], 200)
        self.assertEqual(self.post("/api/save", new)[0], 400)

    def test_nothing_is_followed_or_kept_without_a_destination(self) -> None:
        self.start()
        self.assertEqual(self.call("GET", "/api/services")[1], {"services": [{"id": "ntfys", "name": "ntfy"}]})
        time.sleep(0.3)
        self.assertEqual(self.moonraker.connected(), [])
        destination = self.add()
        self.until(self.printer.path(f"{CACHE}/seen.json").exists, "what was told being kept")
        self.assertEqual(self.post("/api/delete", {"id": destination})[0], 200)
        self.until(lambda: not self.moonraker.connected(), "Moonraker's connection closing")
        self.until(lambda: list(self.printer.path(CACHE).iterdir()) == [], "the cache emptying")

    # ---- Alerts for paired printers ----

    def alerts(self, since: str | None = None) -> dict:
        status, answer = self.call("GET", "/share/v1/alerts" + (f"?since={since}" if since else ""))
        self.assertEqual(status, 200, answer)
        return answer

    def shared(self) -> dict:
        """Ask for the alerts as vo-peers does, and wait until the service follows the printer."""
        answer = self.alerts()
        self.moonraker.wait_for("printer.objects.subscribe")
        self.until(self.printer.path(f"{CACHE}/seen.json").exists, "what was told being kept")
        return answer

    def told(self, answer: dict) -> list[tuple[str, str]]:
        return [(alert["event"], alert["message"]) for alert in answer["alerts"]]

    def test_alerts_are_told_without_a_destination_while_they_hold(self) -> None:
        self.start()
        now = self.shared()
        self.assertEqual(now["alerts"], [])
        printing = {"state": "printing", "filename": "cube.gcode"}
        self.moonraker.status_update({"print_stats": printing})
        self.moonraker.status_update({"print_stats": {"state": "paused"}, "vo_load_alert": {
            "pause": {"reason": "tangled", "step": "", "since": 100.0}}})
        now = self.alerts(now["state"])
        self.assertEqual(self.told(now), [("paused", "The spool is tangled")])
        self.moonraker.status_update({"print_stats": printing, "vo_load_alert": {"pause": None}})
        now = self.alerts(now["state"])
        self.assertEqual(now["alerts"], [])
        self.moonraker.status_update({"print_stats": {"state": "complete"}})
        now = self.alerts(now["state"])
        self.assertEqual(self.told(now), [("finished", "cube")])
        self.moonraker.status_update({"print_stats": {"state": "standby", "filename": ""}})
        now = self.alerts(now["state"])
        self.assertEqual(now["alerts"], [])
        self.moonraker.status_update({"print_stats": printing})
        self.moonraker.status_update({"print_stats": {"state": "error", "message": "Move out of range"}})
        now = self.alerts(now["state"])
        self.assertEqual(self.told(now), [("failed", "Move out of range")])
        self.moonraker.status_update({"print_stats": printing})
        now = self.alerts(now["state"])
        self.assertEqual(now["alerts"], [])
        self.moonraker.status_update({"webhooks": {"state": "shutdown", "state_message": "Timer too close\nMore"}})
        now = self.alerts(now["state"])
        self.assertEqual(self.told(now), [("klipper", "Timer too close")])
        # Nothing was sent, as there is no destination.
        self.assertEqual(self.messages(), [])

    def test_an_alert_keeps_its_id_through_a_restart_and_is_over_when_it_ended_meanwhile(self) -> None:
        self.start()
        now = self.shared()
        self.status = {**self.status, "print_stats": {"state": "paused", "filename": "cube.gcode", "message": ""},
                       "vo_load_alert": {"pause": {"reason": "tangled", "step": "", "since": 100.0}}}
        self.moonraker.status_update({"print_stats": {"state": "printing", "filename": "cube.gcode"}})
        self.moonraker.status_update({name: self.status[name] for name in ("print_stats", "vo_load_alert")})
        [alert] = self.alerts(now["state"])["alerts"]
        self.service.stop()
        self.start()
        self.assertEqual(self.alerts()["alerts"], [alert])
        self.service.stop()
        self.status = {**self.status, "print_stats": {"state": "printing", "filename": "cube.gcode", "message": ""},
                       "vo_load_alert": {"pause": None}}
        self.start()
        self.until(lambda: self.alerts()["alerts"] == [], "the pause being over")

    def test_a_printer_is_followed_for_alerts_only_while_they_are_asked_for(self) -> None:
        self.start()
        self.shared()
        self.until(lambda: not self.moonraker.connected(), "Moonraker's connection closing")  # 90 s on the printer
        self.until(lambda: list(self.printer.path(CACHE).iterdir()) == [], "the cache emptying")

    def test_only_the_printer_itself_is_answered_about_sharing(self) -> None:
        self.start()
        self.pair()
        self.add()
        for headers in ({"Host": "192.168.1.20"}, {"Origin": "http://192.168.1.20"}):
            for call in ("alerts", "notifications/changes", "notifications/questions"):
                status, answer = self.call("GET", f"/share/v1/{call}", headers=headers)
                self.assertEqual(status, 403)
                self.assertNotIn(SECRET, json.dumps(answer))

    # ---- Sharing with paired printers ----

    def pair(self, since: str = "one") -> None:
        """What vo-peers writes for a paired printer."""
        self.printer.write(GROUP, json.dumps({"id": THIS, "name": "Max 4", "since": {"notifications": since},
                                              "printers": [{"id": OTHER, "name": "Plus 5"}]}))

    def changes(self) -> dict[str, dict]:
        """The shared services by their UUID, as another printer gets them."""
        status, answer = self.call("GET", "/share/v1/notifications/changes")
        self.assertEqual(status, 200, answer)
        return {change["id"]: change for change in answer["changes"]}

    def give(self, *changes: dict) -> dict:
        """Take changes from the other printer, as vo-peers passes them on."""
        status, answer = self.call("POST", "/share/v1/notifications/changes", {"from": OTHER, "changes": [
            {"order": 1000, "by": OTHER, "deleted": False, **change} for change in changes]})
        self.assertEqual(status, 200, answer)
        return answer

    def shown(self) -> list[dict]:
        return self.call("GET", "/api/destinations")[1]["destinations"]

    def names(self) -> list[str]:
        return [destination["name"] for destination in self.shown()]

    def test_services_are_shared_with_their_addresses_which_no_page_or_log_shows(self) -> None:
        self.pair()
        self.start()
        self.add()
        [(uuid, change)] = self.changes().items()
        self.assertEqual((change["by"], change["value"]["url"], change["value"]["name"]),
                         (THIS, f"ntfys://{SECRET}", "Phone"))
        self.assertNotIn("id", change["value"])

        # An edit without the address keeps it on both.
        self.post("/api/save", {"id": 1, "name": "My phone", "url": None, "events": ["finished"], "photo": False})
        edited = self.changes()[uuid]
        self.assertEqual((edited["value"]["name"], edited["value"]["url"]), ("My phone", f"ntfys://{SECRET}"))
        self.assertGreater(edited["order"], change["order"])

        # One from the other printer sends this printer's messages, and shows as this printer's own do.
        self.assertEqual(self.give({"id": THEIRS, "value": service("Workshop", "their-secret-topic")})["waiting"], 0)
        [mine, theirs] = self.shown()
        self.assertEqual((theirs["name"], theirs["address"], theirs["last"]), ("Workshop", "ntfys://t...c", None))
        self.assertEqual(self.post("/api/test", {"id": theirs["id"]})[0], 200)
        self.assertEqual(self.messages()[-1]["url"], "ntfys://their-secret-topic")
        self.assertIsNone(self.shown()[0]["last"])
        shown = json.dumps([self.shown(), self.call("GET", "/share/v1/notifications/questions")[1]])
        self.service.stop()
        for secret in (SECRET, "their-secret-topic"):
            self.assertNotIn(secret, shown + self.service.output)
        for path in (DESTINATIONS, SHARED):
            self.assertEqual(stat.S_IMODE(self.printer.path(path).stat().st_mode), 0o600)

        # Both keep their identity through a restart, and a deletion reaches the other printer.
        self.start()
        self.assertEqual(self.changes()[uuid], edited)
        self.post("/api/delete", {"id": mine["id"]})
        self.assertTrue(self.changes()[uuid]["deleted"])
        self.give({"id": THEIRS, "order": 1001, "deleted": True, "value": None})
        self.assertEqual(self.shown(), [])

    def test_the_same_service_on_both_is_asked_about_with_its_address_masked(self) -> None:
        self.pair()
        self.start()
        self.add()
        self.give({"id": THEIRS, "value": service("Plus phone", SECRET)}, {"id": OTHERS, "value": service("Mail", "x")})
        self.assertEqual(self.names(), ["Phone", "Mail"])
        status, asked = self.call("GET", "/share/v1/notifications/questions")
        self.assertEqual(status, 200)
        self.assertNotIn(SECRET, json.dumps(asked))
        [question] = asked["questions"]
        self.assertEqual((question["mine"]["name"], question["theirs"]["name"], question["same"], question["printer"]),
                         ("Phone", "Plus phone", False, OTHER))
        self.assertEqual(question["theirs"]["address"], "ntfys://v...c")
        # It changes on the other printer while the operator looks at it.
        self.give({"id": THEIRS, "order": 1001, "value": service("Shed phone", SECRET)})
        before = self.changes()
        status, refused = self.call("POST", "/share/v1/notifications/questions",
                                    {"answers": [{"id": question["id"], "join": "theirs"}]})
        self.assertEqual((status, list(refused)), (409, ["message"]))
        self.assertEqual((self.changes(), self.names()), (before, ["Phone", "Mail"]))
        [question] = self.call("GET", "/share/v1/notifications/questions")[1]["questions"]
        status, left = self.call("POST", "/share/v1/notifications/questions",
                                 {"answers": [{"id": question["id"], "join": "theirs"}]})
        self.assertEqual((status, left["questions"]), (200, []))
        self.assertEqual(self.names(), ["Shed phone", "Mail"])
        self.assertIn({"joined": min(self.changes())}, [change["value"] for change in self.changes().values()])
        # The printer's messages go there once.
        self.moonraker.status_update({"print_stats": {"state": "printing", "filename": "cube.gcode"}})
        self.moonraker.status_update({"print_stats": {"state": "complete"}})
        self.assertEqual(sorted(message["url"] for message in self.sent(2)), [f"ntfys://{SECRET}", "ntfys://x"])

    def test_services_from_others_wait_for_the_print_and_for_moonraker(self) -> None:
        self.pair()
        self.start()
        self.moonraker.objects["print_stats"]["state"] = "paused"
        self.assertEqual(self.give({"id": THEIRS, "value": service("Workshop", "x")})["waiting"], 1)
        self.assertEqual(self.shown(), [])
        self.assertIn(THEIRS, self.changes(), "it is passed on meanwhile")
        self.service.stop()
        self.start()
        self.moonraker.objects["print_stats"]["state"] = "complete"
        self.changes()
        self.assertEqual(self.names(), ["Workshop"])
        self.moonraker.objects["print_stats"]["state"] = "printing"
        self.assertEqual(self.give({"id": THEIRS, "order": 1001, "value": service("Shed", "x")})["waiting"], 1)
        self.moonraker.objects["print_stats"]["state"] = "complete"
        # Nobody has to ask again.
        self.until(lambda: self.names() == ["Shed"], "the change after the print")

    def test_more_than_ten_together_leaves_each_printer_with_its_own(self) -> None:
        self.pair()
        self.start()
        for index in range(6):
            self.add(name=f"Phone {index}", url=f"ntfys://topic-{index}")
        self.give(*({"id": f"{index:08}-0000-4000-8000-000000000000", "value": service(f"Mail {index}", f"mail-{index}")}
                    for index in range(5)))
        self.assertEqual(len(self.shown()), 6)
        answer = self.call("GET", "/share/v1/notifications/questions")[1]
        self.assertEqual(answer["not_shared"], [{"name": f"Mail {index}", "reason": "full"} for index in range(5)])
        self.post("/api/delete", {"id": self.shown()[0]["id"]})
        self.changes()
        self.assertEqual(len(self.shown()), 10)

    def test_a_service_deleted_while_not_shared_stays_on_the_other_printer(self) -> None:
        self.pair()
        self.start()
        self.add()
        self.add(name="Mail", url="ntfys://mail")
        before = self.changes()
        self.post("/api/delete", {"id": 1})
        self.pair(since="two")
        self.assertEqual({uuid: change["deleted"] for uuid, change in self.changes().items()},
                         dict.fromkeys(before, False))
        self.assertEqual(sorted(self.names()), ["Mail", "Phone"])

    def test_a_damaged_earlier_or_downgraded_list_changes_nothing_on_the_others(self) -> None:
        self.pair()
        self.start()
        self.add()
        self.add(name="Mail", url="ntfys://mail")
        self.changes()
        earlier = self.printer.read(DESTINATIONS)
        self.post("/api/save", {"id": 1, "name": "My phone", "url": None, "events": ["finished"], "photo": False})
        self.post("/api/delete", {"id": 2})
        self.add(name="Workshop", url="ntfys://workshop")
        self.give({"id": THEIRS, "value": service("Shed", "shed")})
        shared = self.changes()
        self.assertEqual(sorted(self.names()), ["My phone", "Shed", "Workshop"])
        saved = json.loads(self.printer.read(DESTINATIONS))["destinations"]
        # A release before paired printers knows no mark and no UUID, and drops what it can't read.
        downgraded = [{field: value for field, value in {**one, "name": "Phone"}.items() if field != "uuid"}
                      for one in saved[:2]]
        for what, text in (("unreadable", "{"), ("damaged in part", json.dumps({"destinations": [saved[0], {"id": 2}]})),
                           ("no list", "{}"), ("earlier", earlier),
                           ("downgraded", json.dumps({"destinations": downgraded}))):
            with self.subTest(what=what):
                self.service.stop()
                self.printer.write(DESTINATIONS, text)
                self.start()
                self.assertEqual(self.changes(), shared)
                self.assertEqual(sorted(self.names()), ["My phone", "Shed", "Workshop"])
                self.assertEqual(self.changes(), shared)
        # From then on its changes are the operator's again.
        self.post("/api/delete", {"id": next(one["id"] for one in self.shown() if one["name"] == "Shed")})
        self.assertTrue(self.changes()[THEIRS]["deleted"])

    def test_what_only_a_later_release_knows_of_a_service_stays(self) -> None:
        self.pair()
        self.start()
        later = {**service("Workshop", "x"), "events": ["layer", "finished"], "sound": "bell"}
        self.give({"id": THEIRS, "value": later})
        [shown] = self.shown()
        self.assertEqual((shown["events"], "sound" in shown), (["finished"], False))
        self.service.stop()
        self.start()
        self.assertEqual(self.changes()[THEIRS]["value"], later)
        self.assertEqual(self.changes()[THEIRS]["by"], OTHER)
        self.post("/api/save", {"id": shown["id"], "name": "Workshop", "url": None, "events": ["failed"], "photo": False})
        self.assertEqual(self.changes()[THEIRS]["value"], {**later, "events": ["failed", "layer"]})

    def test_a_failed_test_says_why(self) -> None:
        (self.printer.fake_dir / "failing").write_text("1")
        self.start()
        destination = self.add()
        self.assertEqual(self.post("/api/test", {"id": destination}), (502, {"error": "No route to host"}))
        [shown] = self.call("GET", "/api/destinations")[1]["destinations"]
        self.assertEqual(shown["last"]["error"], "No route to host")

    # ---- Messages ----

    def test_a_finished_print_is_told_once_in_the_printers_words(self) -> None:
        self.moonraker.routes["GET /server/database/item"] = lambda _body: {
            "result": {"value": "fr" if "vo_screen.language" in self.moonraker.requests[-1][1] else "Garage Max"}}
        self.start()
        self.add()
        self.moonraker.status_update({"print_stats": {"state": "printing", "filename": "parts/cube.gcode"}})
        self.moonraker.status_update({"print_stats": {"state": "complete"}})
        [message] = self.sent(1)
        self.assertEqual(message["title"], "Garage Max · Impression terminée")
        self.assertEqual(message["body"], "cube\n1 h 23")
        self.assertEqual(message["kind"], "success")
        # A restart of the service and of Moonraker's connection repeat nothing.
        self.status["print_stats"] = {"state": "complete", "filename": "parts/cube.gcode", "message": ""}
        self.moonraker.disconnect()
        self.moonraker.wait_for("printer.objects.subscribe", 2)
        self.service.stop()
        self.start()
        self.moonraker.wait_for("printer.objects.subscribe", 3)
        time.sleep(0.5)
        self.assertEqual(len(self.messages()), 1)

    def test_only_the_events_a_destination_picked_reach_it(self) -> None:
        self.start()
        self.add(name="All", url="ntfys://all-of-them", events=["started", "cancelled"])
        self.add(name="End", url="ntfys://only-the-end", events=["cancelled"])
        self.moonraker.status_update({"print_stats": {"state": "printing", "filename": "cube.gcode"}})
        self.assertEqual([message["url"] for message in self.sent(1)], ["ntfys://all-of-them"])
        self.moonraker.status_update({"print_stats": {"state": "cancelled"}})
        self.assertEqual(sorted(message["url"] for message in self.sent(3)[1:]),
                         ["ntfys://all-of-them", "ntfys://only-the-end"])

    def queue(self, *ran_out: str) -> dict:
        """vo_print_queue's status with a clip and a hook, and the IDs of those whose spool ran out."""
        filament = {"type": "PLA", "name": "PLA Basic", "vendor": "QIDI", "color": "#D02020"}
        entries = [{"id": name, "file": f"parts/{name}.gcode", "filaments": {"0": filament},
                    "missing": ["0"] if name in ran_out else [], "ran_out": ["0"] if name in ran_out else []}
                   for name in ("clip", "hook")]
        return {"entries": entries, "next": next((one["id"] for one in entries if not one["missing"]), None)}

    def test_a_queued_prints_spool_that_ran_out_is_told_once_and_the_end_names_the_next_print(self) -> None:
        self.start()
        self.add(events=["attention", "queue_runout", "finished"])
        self.add(name="End", url="ntfys://only-the-end", events=["finished"])
        printing = {"state": "printing", "filename": "cube.gcode", "message": ""}
        self.moonraker.status_update({"print_stats": printing, "vo_print_queue": self.queue()})
        self.moonraker.status_update({"vo_print_queue": self.queue("clip")})
        [message] = self.sent(1)
        self.assertEqual((message["url"], message["title"], message["kind"]),
                         (f"ntfys://{SECRET}", "A queued print needs a spool", "warning"))
        self.assertTrue(message["body"].startswith("clip\nQIDI PLA Basic ran out.\n"), message["body"])
        # A service that restarts finds it in Klipper's status still, and the print over.
        self.service.stop()
        self.status.update(print_stats={**printing, "state": "complete"}, vo_print_queue=self.queue("clip"))
        self.start()
        messages = self.sent(3)[1:]
        self.assertEqual([message["title"] for message in messages], ["Print finished"] * 2)
        for message in messages:
            self.assertTrue(message["body"].endswith("\nNext is hook, once the build plate is clear."), message["body"])

    def test_a_service_saved_before_the_queue_gets_its_runouts_unless_turned_off(self) -> None:
        self.pair()
        saved = {"id": 1, "uuid": THEIRS, **service("Phone", SECRET), "events": ["attention", "finished"]}
        self.printer.write(DESTINATIONS, json.dumps({"mark": None, "destinations": [saved]}))
        self.start()
        self.assertEqual(self.shown()[0]["events"], ["attention", "queue_runout", "finished"])
        # Paired printers with the earlier release see no change.
        self.assertEqual(self.changes()[THEIRS]["value"]["events"], ["attention", "finished"])
        self.post("/api/save", {"id": 1, "name": "Phone", "url": None, "events": ["attention", "finished"],
                                "photo": False})
        self.service.stop()
        self.start()
        self.assertEqual(self.shown()[0]["events"], ["attention", "finished"])
        # Off on the others too, which hold it as any event they don't know, also after an edit there.
        ours = self.changes()[THEIRS]
        self.give({"id": THEIRS, "order": ours["order"] + 1, "value": {
            **ours["value"], "events": ["attention", "failed", *ours["value"]["events"][2:]]}})
        self.assertEqual(self.shown()[0]["events"], ["attention", "failed"])

    def test_a_print_lost_to_a_power_cut_is_told_when_klipper_is_back(self) -> None:
        self.start()
        self.add()
        self.moonraker.status_update({"print_stats": {"state": "printing", "filename": "cube.gcode"}})
        seen = self.printer.path(f"{CACHE}/seen.json")
        self.until(lambda: seen.exists() and "cube.gcode" in seen.read_text(), "the print being kept")
        self.service.stop()
        self.start()
        [message] = self.sent(1)
        self.assertEqual(message["title"], "Print failed")
        self.assertIn("restarted before it finished", message["body"])

    def test_a_klipper_stop_during_a_print_is_told_with_its_reason(self) -> None:
        self.start()
        self.add()
        self.moonraker.status_update({"print_stats": {"state": "printing", "filename": "cube.gcode"}})
        self.moonraker.status_update({"webhooks": {"state": "shutdown", "state_message": "Timer too close\nMore"}})
        self.moonraker.notify("notify_klippy_shutdown")
        [message] = self.sent(1)
        self.assertEqual((message["title"], message["body"], message["kind"]),
                         ("Klipper stopped", "cube\nTimer too close", "failure"))

    def camera(self) -> tuple[bytes, list[str]]:
        """A camera; its picture, and the paths asked of it."""
        picture, asked = b"\xff\xd8picture", []

        class Camera(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                pass

            def do_GET(self) -> None:
                self.send_response(200 if self.path == "/snapshot" else 404)
                self.send_header("Content-Length", str(len(picture)))
                self.end_headers()
                self.wfile.write(picture)
                asked.append(self.path)

        camera = ThreadingHTTPServer(("127.0.0.1", port(8080)), Camera)
        self.addCleanup(camera.server_close)
        self.addCleanup(camera.shutdown)
        threading.Thread(target=camera.serve_forever, daemon=True).start()
        return picture, asked

    def test_a_message_keeps_its_photo_while_a_test_message_is_sent(self) -> None:
        picture, asked = self.camera()
        held = self.printer.fake_dir / "held"
        self.start()
        destination = self.add(photo=True)
        held.write_text("")
        self.addCleanup(held.unlink, missing_ok=True)
        testing = threading.Thread(target=self.post, args=("/api/test", {"id": destination}))
        testing.start()
        self.sent(1)
        # The print's message takes its picture and waits for the test to be sent.
        self.moonraker.status_update({"print_stats": {"state": "printing", "filename": "cube.gcode"}})
        self.moonraker.status_update({"print_stats": {"state": "complete"}})
        self.until(lambda: len(asked) == 2, "the message's picture")
        time.sleep(0.3)
        held.unlink()
        testing.join()
        self.assertEqual([message["photo"] for message in self.sent(2)], [picture.hex()] * 2)

    def test_a_failed_message_is_tried_again_without_its_photo(self) -> None:
        picture, _ = self.camera()
        (self.printer.fake_dir / "failing").write_text("1")
        self.start()
        self.add(photo=True)
        self.moonraker.status_update({"print_stats": {"state": "printing", "filename": "cube.gcode"}})
        self.moonraker.status_update({"print_stats": {"state": "complete"}})
        first, second = self.sent(2)
        self.assertEqual(first["photo"], picture.hex())
        self.assertIsNone(second["photo"])
        self.assertEqual(first["title"], second["title"])
        self.assertFalse(self.printer.path(f"{CACHE}/photo.jpg").exists())
        self.until(lambda: self.call("GET", "/api/destinations")[1]["destinations"][0]["last"]["error"] is None,
                   "the last message going out")

    def test_a_pause_message_is_dropped_once_the_print_goes_on(self) -> None:
        (self.printer.fake_dir / "failing").write_text("9")
        self.start()
        self.add()
        self.moonraker.status_update({"print_stats": {"state": "printing", "filename": "cube.gcode"}})
        self.moonraker.status_update({"print_stats": {"state": "paused"}, "vo_load_alert": {
            "pause": {"reason": "tangled", "step": "", "since": 100.0}}})
        self.assertEqual(self.sent(1)[0]["title"], "The spool is tangled")
        self.moonraker.status_update({"print_stats": {"state": "printing"}, "vo_load_alert": {"pause": None}})
        time.sleep(1.5)  # past the first retry, 15 s on the printer
        self.assertEqual(len(self.messages()), 1)


class SupportBundleCase(StatusCase):
    def setUp(self) -> None:
        """The printer has what vo-notify keeps of two services, one of them from a paired printer."""
        keeper = type("Keeper", (NotifyCase, unittest.TestCase), {
            "implementation": replace(self.implementation, service="notify"), "runTest": lambda _self: None})()
        self.addCleanup(keeper.doCleanups)
        keeper.setUp()
        keeper.pair()
        keeper.start()
        keeper.add()
        keeper.give({"id": THEIRS, "value": service("Shed", "their-secret-topic")})
        self.kept = {path: keeper.printer.read(path) for path in (DESTINATIONS, SHARED)}
        keeper.doCleanups()
        super().setUp()
        # A damaged list is set aside beside the new one.
        for path, text in {**self.kept, f"{DESTINATIONS}.unreadable": self.kept[DESTINATIONS]}.items():
            self.printer.write(path, text)

    def test_a_support_bundle_has_no_services_address(self) -> None:
        secrets = [SECRET, "their-secret-topic"]
        for path, text in self.kept.items():
            self.assertTrue(all(secret in text for secret in secrets), path)
        self.start()
        status, _, data = self.call("GET", "/api/support-bundle")
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(data)) as bundle:
            held = {name: bundle.read(name) for name in bundle.namelist()}
        self.assertTrue(held)
        for secret in secrets:
            self.assertEqual([name for name, text in held.items() if secret.encode() in text], [])

    def test_a_support_bundle_says_why_a_message_failed_and_not_whose_service_it_is(self) -> None:
        last = {"at": "2026-12-31T04:40:00Z", "error": "Failed to send Telegram notification to …: Unauthorized, error=401."}
        shown = {"service": "Telegram", "events": ["finished", "failed"], "photo": False, "last": last}
        # As vo-notify's GET /api/destinations gives it
        answer = json.dumps({"destinations": [{**shown, "id": 1, "name": "Ana's phone", "takes_photo": True,
                                               "address": "mailtos://ana.silva:****@example.com"}], "max": 10}).encode()

        class Notify(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(200 if self.path == "/api/destinations" else 404)
                self.send_header("Content-Length", str(len(answer)))
                self.end_headers()
                self.wfile.write(answer)

            def log_message(self, *_args) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", port(7136)), Notify)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.start()
        status, _, data = self.call("GET", "/api/support-bundle")
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(data)) as bundle:
            self.assertEqual(json.loads(bundle.read("notifications.json")), [shown])


for_each_implementation("notify", globals(), NotifyCase)
for_each_implementation("status", globals(), SupportBundleCase)

if __name__ == "__main__":
    unittest.main()
