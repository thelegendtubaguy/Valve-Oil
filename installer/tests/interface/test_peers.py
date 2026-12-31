"""vo-services peers: finding printers, pairing two of them, and what pages get (openspec/changes/archive/2026-12-27-pair-printers). Each
printer is a service of its own on this machine, with `peers_printer.py`'s stand-ins around it."""
from __future__ import annotations

import hashlib
import io
import json
import secrets
import stat
import threading
import time
import uuid
import zipfile
from dataclasses import replace

from installer.tests.interface.harness import for_each_implementation
from installer.tests.interface.peers_printer import (ACTION, BUILDS, FEED, GROUP, KEPT, KINDS, PRINTERS, SWITCHES,
                                                     Network, PeerPrinter, until)
from installer.tests.interface.status_printer import StatusCase

MAX4, PLUS5, SMART5, Q2 = "10.0.0.4", "10.0.0.5", "10.0.0.6", "10.0.0.7"
MODELS = {MAX4: ("Max 4", "max4"), PLUS5: ("Plus 5", "plus5"), SMART5: ("Smart 5", "smart5"), Q2: ("Q2", "q2")}


class PeersCase:
    def setUp(self) -> None:
        self.network = Network()
        self.addCleanup(self.network.close)

    def printer(self, address: str, *, start: bool = True, **options) -> PeerPrinter:
        printer = PeerPrinter(self.implementation, self.network, address, *MODELS[address], reaches=MODELS, **options)
        self.addCleanup(printer.close)
        return printer.start() if start else printer

    def two(self, **options) -> tuple[PeerPrinter, PeerPrinter]:
        return self.printer(MAX4, **options), self.printer(PLUS5, **options)

    def ask(self, asker: PeerPrinter, asked: PeerPrinter) -> dict:
        """Ask to pair, and return the question on the asked printer, which takes one only every 5 s."""
        until(lambda: asker.ui("POST", "pair", {"address": asked.address})[0] == 200, "asking")
        return until(lambda: asked.state()["pairing"], "the question")

    def accept(self, asked: PeerPrinter) -> None:
        """Accept the question that is shown."""
        status, state = asked.ui("POST", "pair/accept", {"digits": asked.state()["pairing"]["digits"]})
        self.assertEqual(status, 200, state)

    def pair(self, asker: PeerPrinter, asked: PeerPrinter) -> None:
        self.ask(asker, asked)
        self.accept(asked)
        for one, other in ((asker, asked), (asked, asker)):
            until(lambda: any(printer["name"] == other.name and printer["online"] for printer in one.state()["printers"]),
                  f"{one.name} reaching {other.name}")

    def together(self, *printers: PeerPrinter) -> None:
        """Wait until each reaches all the others, and only them."""
        for printer in printers:
            names = sorted(other.name for other in printers if other is not printer)
            until(lambda: sorted(its["name"] for its in printer.state()["printers"] if its["online"]) == names
                  and len(printer.state()["printers"]) == len(names), f"{printer.name} reaching {names}")

    def ended(self, printer: PeerPrinter) -> dict:
        return until(lambda: printer.state()["ended"], "the end of the pairing")


class FindingCase(PeersCase):
    def test_a_printer_that_announces_itself_is_offered_until_its_turned_down(self) -> None:
        one, other = self.two()
        page = one.page()
        self.addCleanup(page.close)
        self.assertEqual(page.json()["state"]["found"], [])
        # It listens for announcements a moment after its page opens, and a printer repeats its own.
        until(lambda: one.announce(PLUS5) or one.state()["found"], "finding the printer")
        found = page.json()["state"]["found"]
        self.assertEqual(found, [{"id": other.state()["id"], "name": "Plus 5", "model": "plus5", "address": PLUS5,
                                  "version": "26.12.30.1", "offer": True}])
        status, state = one.ui("POST", f"found/{found[0]['id']}/dismiss")
        self.assertEqual((status, state["found"][0]["offer"]), (200, False))
        one.restart()
        found = until(lambda: one.announce(PLUS5) or one.state()["found"], "finding it again")
        self.assertFalse(found[0]["offer"])

    def test_a_stock_printer_and_other_packets_arent_shown(self) -> None:
        one = self.printer(MAX4)
        # Nothing answers for Valve Oil there, or it isn't an address of a local network.
        for address in (SMART5, "8.8.8.8", "not an address", MAX4):
            one.announce(address)
        self.printer(PLUS5)
        until(lambda: one.announce(PLUS5) or one.state()["found"], "finding the Valve Oil printer")
        self.assertEqual([printer["address"] for printer in one.state()["found"]], [PLUS5])

    def test_a_greeting_has_nothing_more_than_the_page_that_offers_it_shows(self) -> None:
        one = self.printer(MAX4)
        status, hello = one.request("GET", "/peer/v1/hello")
        self.assertEqual((status, hello), (200, {
            "id": one.state()["id"], "name": "Max 4", "model": "max4", "version": "26.12.30.1", "pair": True,
            "protocol": 1}))


class PairingCase(PeersCase):
    def test_accepted(self) -> None:
        one, other = self.two()
        question = self.ask(one, other)
        asking = one.state()["pairing"]
        self.assertEqual((asking["side"], question["side"]), ("asking", "asked"))
        self.assertRegex(question["digits"], r"^\d{6}$")
        self.assertEqual(asking["digits"], question["digits"])
        self.assertEqual((asking["printer"]["name"], question["printer"]["name"]), ("Plus 5", "Max 4"))
        self.assertGreater(question["expires"], time.time() - 5)
        self.assertEqual(one.state()["printers"], [])
        self.accept(other)
        for printer, its in ((one, other), (other, one)):
            state = until(lambda: next((state for state in [printer.state()]
                                        if state["printers"] and state["printers"][0]["online"]
                                        and state["printers"][0]["address"]), None), "pairing")
            self.assertEqual((state["pairing"], state["ended"]), (None, None))
            self.assertEqual({key: state["printers"][0][key] for key in ("name", "model", "address", "version")},
                             {"name": its.name, "model": its.model, "address": its.address, "version": "26.12.30.1"})
            self.assertEqual(state["printers"][0]["id"], its.state()["id"])
            public = json.loads(printer.read(GROUP))
            self.assertEqual((public["id"], public["name"]), (state["id"], printer.name))
            self.assertEqual(public["printers"], [{"id": its.state()["id"], "name": its.name}])
            self.assertEqual(set(public["since"]), set(KINDS))

    def test_accept_counts_only_for_the_request_the_operator_saw(self) -> None:
        one, other = self.two()
        smart = self.printer(SMART5)
        first = self.ask(one, other)["digits"]
        one.ui("POST", "pair/cancel")
        until(lambda: other.state()["pairing"] is None, "the question going away")
        # Another request is there by the time the operator presses Accept.
        second = self.ask(smart, other)["digits"]
        if first != second:  # The same once in a million times.
            status, answer = other.ui("POST", "pair/accept", {"digits": first})
            self.assertEqual(status, 409)
            self.assertIn("Smart 5 is asking to pair now", answer["message"])
        self.assertEqual(other.ui("POST", "pair/accept", {})[0], 400)
        self.assertEqual((other.state()["pairing"]["accepted"], other.state()["printers"]), (False, []))
        self.assertEqual(other.ui("POST", "pair/accept", {"digits": second})[0], 200)
        self.together(other, smart)

    def test_the_question_names_only_what_both_will_share(self) -> None:
        def named(printer, state=None) -> list[str]:
            # The one with a Smart 5 in its group may bring the other a printer of its own model, whose queue it would
            # share, and only the names of its group are told before the pairing. test_peers_queue.py has the rest.
            share = (state or printer.state())["pairing"]["share"]
            self.assertEqual("queue" in share, printer is other)
            return [kind for kind in share if kind != "queue"]

        one, other = self.printer(MAX4), self.printer(PLUS5, start=False)
        other.components = ["spoolman"]  # So it has no switch for spools.
        other.start()
        one.ui("PATCH", "share", {"presets": False})
        other.ui("PATCH", "share", {"alerts": False})
        # The others of a group don't count, as what this one passes on is what the operator agrees to.
        third = self.printer(SMART5)
        third.ui("PATCH", "share", {"filaments": False})
        self.pair(third, one)
        question = self.ask(one, other)
        self.assertEqual(named(other), ["filaments", "notifications", "downloads"])
        page = one.page()
        self.addCleanup(page.close)
        self.assertEqual(named(one, page.json()["state"]), named(other))
        # A switch that's changed meanwhile shows on both.
        self.assertEqual(named(one, one.ui("PATCH", "share", {"presets": True})[1]),
                         ["filaments", "presets", "notifications", "downloads"])
        other.ui("PATCH", "share", {"filaments": False, "downloads": False})
        for printer in (one, other):
            until(lambda: named(printer) == ["presets", "notifications"], "the switches")
        until(lambda: named(one, page.json()["state"]) == ["presets", "notifications"], "the page hearing it")
        one.ui("PATCH", "share", {"presets": False, "notifications": False})
        until(lambda: named(other) == [], "nothing being shared")
        self.assertEqual(other.state()["pairing"]["digits"], question["digits"])

    def test_nothing_unsealed_says_who_is_paired(self) -> None:
        one, other = self.two()
        self.pair(one, other)
        self.network.passed.clear()
        third = self.printer(SMART5)
        self.ask(third, one)
        shown = third.state()["pairing"]
        self.assertEqual(shown["group"], ["Plus 5"])
        passed = [(path, request + answer) for *_, path, request, answer in list(self.network.passed)
                  if path.startswith("pair/")]
        self.assertTrue({"pair/ask", "pair/key", "pair/result"} <= {path for path, _ in passed})
        for path, body in passed:
            self.assertNotIn(other.service_id.encode(), body, path)
            self.assertNotIn(b"Plus 5", body, path)
            self.assertNotIn(b"public", body, path)
            self.assertNotIn(b"filaments", body, path)

    def test_the_keys_stay_in_a_file_of_the_printers_own_user(self) -> None:
        one, other = self.two()
        self.pair(one, other)
        keys = one.keys() | other.keys()
        shown = [json.dumps(printer.state()) + printer.read(GROUP) for printer in (one, other)]
        for printer in (one, other):
            self.assertEqual(stat.S_IMODE(printer.path(PRINTERS).stat().st_mode), 0o600)
            printer.stop()
            shown.append(printer.output)
        passed = b"".join(request + answer for *_, request, answer in self.network.passed)
        for key in keys:
            self.assertNotIn(key.encode(), passed)
            self.assertNotIn(bytes.fromhex(key), passed)
            self.assertFalse(any(key in text for text in shown))

    def test_declined_is_ignored_for_ten_minutes(self) -> None:
        one, other = self.two(time_scale=0.02)
        self.ask(one, other)
        other.ui("POST", "pair/decline")
        self.assertEqual(self.ended(one), {"reason": "declined", "printer": "Plus 5"})
        self.assertIsNone(other.state()["pairing"])
        time.sleep(0.2)  # Past the least time between two requests.
        status, answer = one.ui("POST", "pair", {"address": PLUS5})
        self.assertEqual(status, 409)
        self.assertIn("declined", answer["message"])
        self.assertIsNone(other.state()["pairing"])
        # Ten minutes are 12 s here.
        until(lambda: one.ui("POST", "pair", {"address": PLUS5})[0] == 200, "asking again", 20)

    def test_nobody_answers(self) -> None:
        one, other = self.two(time_scale=0.01)
        digits = self.ask(one, other)["digits"]
        self.assertEqual(self.ended(one), {"reason": "timeout", "printer": "Plus 5"})
        until(lambda: other.state()["pairing"] is None, "the question going away")
        self.assertEqual(other.ui("POST", "pair/accept", {"digits": digits})[0], 409)
        self.assertEqual((one.state()["printers"], other.state()["printers"]), ([], []))
        # Closing the message keeps it closed.
        self.assertIsNone(one.ui("POST", "pair/cancel")[1]["ended"])

    def test_cancelled_by_the_printer_that_asked(self) -> None:
        one, other = self.two()
        self.ask(one, other)
        self.assertIsNone(one.ui("POST", "pair/cancel")[1]["pairing"])
        until(lambda: other.state()["pairing"] is None, "the question going away")
        self.assertIsNone(one.state()["ended"])

    def test_either_printer_restarts_first(self) -> None:
        one, other = self.two()
        self.ask(one, other)
        other.restart()
        self.assertEqual(self.ended(one), {"reason": "restarted", "printer": "Plus 5"})
        self.assertIsNone(other.state()["pairing"])
        self.ask(one, other)
        one.restart()
        self.assertEqual(one.state()["ended"], {"reason": "restarted", "printer": "Plus 5"})
        until(lambda: other.state()["pairing"] is None, "the question going away")
        self.assertEqual((one.state()["printers"], other.state()["printers"]), ([], []))
        # It is said once.
        one.restart()
        self.assertIsNone(one.state()["ended"])

    def test_the_asked_printer_restarts_right_after_it_accepted(self) -> None:
        one, other = self.two()
        self.ask(one, other)
        self.network.off.add(MAX4)
        self.accept(other)
        other.restart()
        self.network.off.clear()
        for printer in (one, other):
            until(lambda: printer.state()["printers"], "the pairing going on")

    def test_a_device_that_keeps_asking_gets_one_question_shown(self) -> None:
        one, other = self.two()
        smart = self.printer(SMART5)
        question = self.ask(one, other)
        status, answer = smart.ui("POST", "pair", {"address": PLUS5})
        self.assertEqual(status, 409)
        self.assertIn("being paired already", answer["message"])
        for _ in range(20):
            self.assertEqual(other.request("POST", "/peer/v1/pair/ask", {"id": "x"})[0], 409)
        self.assertEqual(other.state()["pairing"], question)

    def test_something_in_between_changes_what_they_send(self) -> None:
        one, other = self.two()

        def rename(path: str, body: bytes) -> bytes:
            return body.replace(b"Max 4", b"Max 5") if path == "pair/ask" else body

        self.network.change_request = rename
        status, answer = one.ui("POST", "pair", {"address": PLUS5})
        self.assertEqual(status, 502)
        self.assertIn("changed", answer["message"])
        self.assertIsNone(other.state()["pairing"])
        self.assertEqual((one.state()["printers"], other.state()["printers"]), ([], []))

    def test_an_address_without_a_printer_that_can_pair_is_refused_with_why(self) -> None:
        one = self.printer(MAX4)
        for address, status, words in ((SMART5, 502, "Nothing answers"), (MAX4, 409, "own address"),
                                       ("8.8.8.8", 400, "local network"), ("", 400, "IP address")):
            answer = one.ui("POST", "pair", {"address": address})
            self.assertEqual(answer[0], status, answer)
            self.assertIn(words, answer[1]["message"])
            self.assertIsNone(one.state()["pairing"])


class GroupCase(PeersCase):
    def test_a_third_printer_reaches_one_that_was_off(self) -> None:
        one, other = self.two()
        self.pair(one, other)
        other.stop()
        third = self.printer(SMART5)
        question = self.ask(third, one)
        self.assertEqual(third.state()["pairing"]["group"], ["Plus 5"])
        self.assertEqual(question["printer"]["name"], "Smart 5")
        self.accept(one)
        until(lambda: len(third.state()["printers"]) == 2, "both in the list")
        other.start()
        self.together(one, other, third)

    def test_two_printers_of_a_group_pair_with_new_ones_at_once(self) -> None:
        one, other = self.two()
        self.pair(one, other)
        third, fourth = self.printer(SMART5), self.printer(Q2)
        self.ask(third, one)
        self.ask(fourth, other)
        self.accept(one)
        self.accept(other)
        self.together(one, other, third, fourth)

    def test_a_group_of_sixteen_takes_no_more(self) -> None:
        one, other = self.two()
        # It listens before it has written its list, and answers after.
        one.state()
        one.stop()
        saved = json.loads(one.read(PRINTERS))
        saved["printers"] = [{"id": str(uuid.uuid4()), "count": 1, "removed": False, "public": secrets.token_hex(32),
                              "keys": [], "name": f"Printer {number}", "model": "max4", "version": "26.12.30.1",
                              "address": None, "seen": None} for number in range(15)]
        one.write(PRINTERS, json.dumps(saved))
        one.start()
        self.assertEqual(len(one.state()["printers"]), 15)
        for asker, asked in ((one, other), (other, one)):
            status, answer = asker.ui("POST", "pair", {"address": asked.address})
            self.assertEqual(status, 409, answer)
            self.assertIn("16", answer["message"])
            self.assertIsNone(asked.state()["pairing"])

    def test_a_group_keeps_a_printer_paired_again_while_another_was_off(self) -> None:
        one, other = self.two()
        third = self.printer(SMART5)
        self.pair(one, other)
        self.pair(third, one)
        self.together(one, other, third)
        other.stop()
        one.ui("DELETE", f"printers/{third.service_id}")
        until(lambda: third.state()["printers"] == [], "the unpaired printer hearing of it")
        self.pair(third, one)
        other.start()
        self.together(one, other, third)

    def test_unpaired_while_it_is_off(self) -> None:
        one, other = self.two()
        third = self.printer(SMART5)
        self.pair(one, other)
        self.pair(third, one)
        self.together(one, other, third)
        other.stop()
        self.assertEqual(one.ui("DELETE", f"printers/{other.service_id}")[0], 200)
        self.together(one, third)
        other.start()
        self.assertEqual(self.ended(other)["reason"], "unpaired")
        self.assertEqual(other.state()["printers"], [])
        self.together(one, third)
        # They can pair again.
        self.pair(other, third)
        self.together(one, other, third)

    def test_a_printer_leaves(self) -> None:
        one, other = self.two()
        third = self.printer(SMART5)
        self.pair(one, other)
        self.pair(third, one)
        self.together(one, other, third)
        self.assertEqual(one.ui("DELETE", f"printers/{one.service_id}")[1]["printers"], [])
        self.together(other, third)
        self.assertIsNone(one.state()["ended"])
        self.assertEqual(json.loads(one.read(GROUP))["since"], {})

    def test_a_printer_that_gets_another_address_is_reached_there(self) -> None:
        one, other = self.two()
        self.pair(one, other)
        # Its old address goes to another device, which gets nothing.
        stranger = self.printer(SMART5)
        self.network.at[PLUS5] = stranger
        self.network.at[Q2], other.address = other, Q2
        other.set_ipv4("wlan0", Q2)
        until(lambda: one.state()["printers"][0]["address"] == Q2, "the new address")
        self.together(one, other)
        self.assertEqual(stranger.state()["printers"], [])

    def test_another_device_at_its_address_gets_nothing(self) -> None:
        one, other = self.two()
        self.pair(one, other)
        other.stop()
        self.network.at[PLUS5] = self.printer(SMART5)
        until(lambda: not one.state()["printers"][0]["online"], "the printer being away", 20)
        self.assertEqual(one.request("GET", f"/api/v1/route/{other.service_id}", headers={
            "X-Real-IP": "10.0.0.99", "Host": MAX4})[0], 403)

    def test_a_message_counts_once_and_only_from_a_paired_printer(self) -> None:
        one, other = self.two()
        self.pair(one, other)
        seen = [(target, body) for _, target, path, body, _ in list(self.network.passed) if path == "message"]
        self.assertTrue(seen)
        # Each learns the other's address with its first message, which can come after the pairing shows.
        before = MAX4, PLUS5
        until(lambda: (other.state()["printers"][0]["address"], one.state()["printers"][0]["address"]) == before,
              "each other's address")
        at = {MAX4: one, PLUS5: other}
        for address, body in seen:
            for changed in (body, body[:-1] + bytes([body[-1] ^ 1]), body[:20], b""):
                status, _, answer = at[address].request("POST", "/peer/v1/message", changed,
                                                        {"X-Real-IP": SMART5, "Host": address}, raw=True)
                self.assertGreaterEqual(status, 400, answer)
        self.assertEqual((other.state()["printers"][0]["address"], one.state()["printers"][0]["address"]), before)
        self.together(one, other)

    def test_a_damaged_file_starts_again_unpaired(self) -> None:
        one, other = self.two()
        self.pair(one, other)
        one.stop()
        one.write(PRINTERS, '{"id": 5')
        one.start()
        self.assertEqual(one.state()["printers"], [])
        self.assertEqual(one.read(f"{PRINTERS}.damaged"), '{"id": 5')
        self.pair(one, other)


class PagesCase(PeersCase):
    def test_a_write_needs_the_header_and_a_json_body(self) -> None:
        one = self.printer(MAX4)
        json_only = {"Content-Type": "application/json"}
        for headers in ({}, json_only, {**ACTION, "Origin": "http://elsewhere", "Host": MAX4}):
            status, answer = one.request("PATCH", "/api/v1/share", {"spools": False}, headers)
            self.assertGreaterEqual(status, 400)
            self.assertIn("message", answer)
        self.assertEqual(one.ui("PATCH", "share", {"nonsense": True})[0], 400)
        # No printer of its model is there to share a queue with.
        share = {kind: True for kind in SWITCHES}
        self.assertEqual(one.state()["share"], share)
        self.assertFalse(one.ui("PATCH", "share", {"spools": False})[1]["share"]["spools"])
        one.restart()
        self.assertEqual(one.state()["share"], {**share, "spools": False})

    def test_spools_kept_elsewhere_have_no_switch(self) -> None:
        one = self.printer(MAX4, start=False)
        one.components = ["spoolman"]
        one.start()
        self.assertNotIn("spools", one.state()["share"])

    def test_calls_for_this_printer_alone_need_its_own_host(self) -> None:
        one = self.printer(MAX4)
        local = {"Host": f"127.0.0.1:{one.ports[7140]}"}
        self.assertEqual(one.request("POST", "/share/v1/news", {"kind": "filaments"}, local)[0], 200)
        for path, body in (("/share/v1/news", {"kind": "filaments"}), (f"/release/{'0' * 64}", None)):
            method = "POST" if body else "GET"
            self.assertEqual(one.request(method, path, body, {"Host": MAX4})[0], 404)

    def test_what_the_printer_does_is_in_the_state(self) -> None:
        one = self.printer(MAX4, start=False)
        one.settings = {("fluidd", "uiSettings.general.instanceName"): "Garage", ("valve_oil_ui", "identity.color"): "#FF8800"}
        one.print_state, one.progress = "printing", 0.4242
        one.start()
        state = one.state()
        self.assertEqual([state[key] for key in ("name", "color", "state", "progress")],
                         ["Garage", "#ff8800", "printing", 0.42])

    def test_questions_pass_to_the_service_that_keeps_the_items(self) -> None:
        one, other = self.two()
        self.assertEqual(one.ui("GET", "questions/filaments"), (200, {"questions": []}))
        asked = {"questions": [{"id": "a", "mine": {"name": "Shop PETG"}, "theirs": {"name": "Shop PETG"}, "same": True}],
                 "not_shared": [{"name": "Telegram", "reason": "full"}]}
        one.questions["filaments"] = asked
        self.assertEqual(one.owner_calls, [])  # An unpaired printer asks no one.
        self.pair(one, other)
        state = until(lambda: next((s for s in [one.state()] if s["questions"]), None), "the count of questions")
        self.assertEqual(state["questions"], {"filaments": 1})
        self.assertEqual(state["not_shared"], [{"kind": "filaments", "name": "Telegram", "reason": "full"}])
        self.assertEqual(one.ui("GET", "questions/filaments"), (200, asked))
        answers = {"answers": [{"id": "a", "join": "mine"}]}
        one.questions.clear()
        self.assertEqual(one.ui("POST", "questions/filaments", answers)[0], 200)
        self.assertIn(("POST", "filaments/questions", answers), one.owner_calls)
        until(lambda: one.state()["questions"] == {}, "the questions going away")
        # Spools never have any, so their service isn't asked with each charge.
        asked = {call for _, call, _ in one.owner_calls}
        self.assertIn("spools/changes", asked)
        self.assertFalse(asked & {"spools/questions", "slots/questions"})

    def test_a_browser_is_passed_on_only_with_this_printers_access(self) -> None:
        one, other = self.two()
        self.pair(one, other)
        path = f"/api/v1/route/{other.state()['id']}"
        browser = {"X-Real-IP": "10.0.0.99", "Host": MAX4}
        status, headers, _ = one.request("GET", path, headers=browser, raw=True)
        self.assertEqual((status, headers["X-VO-Printer"]), (204, PLUS5))
        for unknown in ("nonsense", one.state()["id"]):
            self.assertEqual(one.request("GET", f"/api/v1/route/{unknown}", headers=browser)[0], 403)
        one.trusted = False
        stranger = {"X-Real-IP": "10.0.0.98", "Host": MAX4}
        self.assertEqual(one.request("GET", path, headers=stranger)[0], 401)
        # No cookie or login of its own changes that.
        for sent in ({"Cookie": "vo_printer=1766822400.0011223344556677." + "0" * 64}, {"Authorization": "Bearer mine"}):
            self.assertEqual(one.request("GET", path, headers={**stranger, **sent})[0], 401)


class ReleaseCase(PeersCase):
    ARCHIVE = bytes(range(256)) * 1000 + b"end"  # 4 pieces

    def setUp(self) -> None:
        super().setUp()
        self.checksum = hashlib.sha256(self.ARCHIVE).hexdigest()

    def keep(self, printer: PeerPrinter) -> None:
        printer.write(FEED, json.dumps({"at": "2026-12-27T00:00:00Z", "channel": "release", "checksum": self.checksum,
                                        "version": "26.12.31.1"}))
        kept = printer.path(f"{KEPT}/{self.checksum}.tar.gz")
        kept.parent.mkdir(parents=True, exist_ok=True)
        kept.write_bytes(self.ARCHIVE)

    def get(self, printer: PeerPrinter) -> tuple[int, dict, bytes]:
        headers = {"Host": f"127.0.0.1:{printer.ports[7140]}", "Connection": "close"}
        return printer.request("GET", f"/release/{self.checksum}", headers=headers, raw=True)

    def hold_messages(self, sender: PeerPrinter | None = None) -> threading.Event:
        """Hold what the printers, or `sender` alone, say to each other until the event is set. Releases still pass."""
        go_on = threading.Event()
        self.addCleanup(go_on.set)
        its = sender and uuid.UUID(sender.state()["id"]).bytes

        def held(path: str, body: bytes) -> bytes:
            if path == "message" and its in (None, body[1:17]):
                go_on.wait()
            return body

        self.network.change_request = held
        return go_on

    def test_copied_from_a_printer_whose_address_isnt_checked_yet(self) -> None:
        one, other = self.two()
        go_on = self.hold_messages(other)
        self.pair(one, other)
        self.keep(one)
        self.assertIsNone(other.state()["printers"][0]["address"])
        go_on.set()
        self.assertEqual(self.get(other)[0], 200)

    def test_copied_from_a_printer_that_restarted_and_heard_nothing_yet(self) -> None:
        one, other = self.two()
        self.pair(one, other)
        self.keep(one)
        self.assertEqual(self.get(other)[0], 200)
        self.hold_messages()
        one.restart()
        self.assertEqual(self.get(other)[0], 200)

    def test_copied_from_the_printer_that_has_it(self) -> None:
        one, other = self.two()
        self.assertEqual(self.get(other)[0], 404)
        self.assertNotIn("X-VO-Keep", self.get(other)[1])
        self.pair(one, other)
        self.keep(one)
        status, headers, archive = self.get(other)
        self.assertEqual((status, headers["X-VO-Keep"], headers["X-VO-From"]), (200, "1", '"Max 4"'))
        self.assertEqual(archive, self.ARCHIVE)
        # What went over the network doesn't show it.
        self.assertNotIn(self.ARCHIVE[:256], b"".join(answer for *_, answer in self.network.passed))
        # A printer that prints or is paused has none.
        for state in ("printing", "paused"):
            one.print_state = state
            self.assertEqual(self.get(other)[0], 404)

    def test_a_copy_that_changed_on_the_way_or_was_cut_ends_short(self) -> None:
        one, other = self.two()
        self.pair(one, other)
        self.keep(one)

        def changed(path: str, body: bytes) -> bytes:
            return body[:-100] + bytes([body[-100] ^ 1]) + body[-99:] if path == "release" else body

        for change in (changed, lambda path, body: body[:-100] if path == "release" else body):
            self.network.change_answer = change
            with self.assertRaises((ConnectionError, OSError, Exception)) as caught:
                self.get(other)
            self.assertNotIsInstance(caught.exception, AssertionError)

    def test_one_that_downloads_it_makes_the_others_wait(self) -> None:
        one, other = self.two()
        self.pair(one, other)
        self.assertEqual(self.get(one)[0], 404)  # Now it downloads the release itself.
        self.assertEqual(self.get(other)[0], 202)
        self.keep(one)
        self.assertEqual(self.get(other)[0], 200)

    def test_word_of_a_release_makes_the_other_ask_github_once(self) -> None:
        one, other = self.two(time_scale=0.02)
        self.keep(one)
        other.print_state = "printing"
        self.pair(one, other)
        time.sleep(0.5)
        self.assertEqual(other.checks, 0)
        other.print_state = "standby"
        until(lambda: other.checks, "asking GitHub")
        time.sleep(2)
        self.assertEqual((one.checks, other.checks), (0, 1))

    def test_the_copy_goes_once_every_printer_has_it(self) -> None:
        one, other = self.two(time_scale=0.02)
        self.pair(one, other)
        self.keep(one)
        kept = one.path(f"{KEPT}/{self.checksum}.tar.gz")
        time.sleep(1.5)
        self.assertTrue(kept.exists())
        other.write(BUILDS, json.dumps({"installed_checksum": self.checksum}))
        until(lambda: not kept.exists(), "deleting the copy")


class SupportBundleCase(PeersCase, StatusCase):
    def setUp(self) -> None:
        """Pair two printers, and give the one whose bundle is made what the first keeps."""
        PeersCase.setUp(self)
        status, self.implementation = self.implementation, replace(self.implementation, service="peers")
        self.paired, other = self.two()
        self.pair(self.paired, other)
        self.implementation = status
        StatusCase.setUp(self)
        for path in (PRINTERS, GROUP):
            self.printer.write(path, self.paired.read(path))

    def test_a_support_bundle_has_no_key(self) -> None:
        self.start()
        status, _, data = self.call("GET", "/api/support-bundle")
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(data)) as bundle:
            held = {name: bundle.read(name) for name in bundle.namelist()}
        self.assertTrue(held)
        for key in self.paired.keys():
            with_it = [name for name, text in held.items() if key.encode() in text or bytes.fromhex(key) in text]
            self.assertEqual(with_it, [])


for case in (FindingCase, PairingCase, GroupCase, PagesCase, ReleaseCase):
    for_each_implementation("peers", globals(), case)
for_each_implementation("status", globals(), SupportBundleCase)
