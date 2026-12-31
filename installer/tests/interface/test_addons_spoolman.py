"""vo-addons sets where spools are kept for Valve Oil UI: on the printer, on a Spoolman server, or nowhere. It checks a
server's address reaches a Spoolman, writes it into the one file Moonraker read it from or removes the section, saves
whether Moonraker loads the spool library, restarts Moonraker while the printer is idle, and puts everything back when
Moonraker never took the change (openspec/specs/qidi-box-heat-and-spools). These run it against a fake Moonraker whose
configuration and restart a test controls, and a stand-in Spoolman over HTTP and HTTPS."""
from __future__ import annotations

import fcntl
import json
import os
import time

from installer.tests.interface.addons_printer import (
    INSTALLER_LOCK,
    MOONRAKER_CONF,
    SHOWN_PRINT_STATE_SECONDS,
    AddonsCase,
    StandIn,
)
from installer.tests.interface.harness import for_each_implementation

STATUS = "/api/addons/spoolman"
# How long the address read from Moonraker is kept while its files stay the same.
SAVED_KEPT_SECONDS = 60.0
CONFIGURE = "/api/addons/spoolman/configure"
CHOICE = "/home/qidi/printer_data/valve_oil/spool_library.json"
SPOOLMAN_INFO = {"version": "0.22.1", "db_type": "sqlite", "debug_mode": False}
ORIGINAL = b"[server]\r\nport: 7125\r\n"
BUSY = "Where spools are kept can be changed only while the printer is idle."
CHANGED = "Where spools are kept has changed. Reload this page before trying again."
IDLE = {"print_stats": {"state": "standby"}, "idle_timeout": {"state": "Idle"}}


class Spoolman(AddonsCase):
    def setUp(self) -> None:
        super().setUp()
        self.printer.path(MOONRAKER_CONF).parent.mkdir(parents=True, exist_ok=True)
        self.printer.path(MOONRAKER_CONF).write_bytes(ORIGINAL)
        self.orig: dict = {}
        self.files = [{"filename": "moonraker.conf", "sections": ["server"]}]
        self.connected = False
        # Whether Moonraker runs with the spool library, as of its last start.
        self.library = True
        # What Moonraker does when asked to restart: by default it reads the file again.
        self.on_restart = self.reload
        self.config_answers: list = []
        self.moonraker.routes.update({
            "GET /server/config": lambda _body: self.config_answers.pop(0) if self.config_answers else self.config(),
            "GET /server/info": lambda _body: {"result": {
                "components": ["file_manager", *(["vo_spool_library"] if self.library else [])]}},
            "GET /server/spoolman/status": lambda _body: {"result": {"spoolman_connected": self.connected}},
            "POST /server/restart": lambda _body: self.on_restart(),
        })
        self.spoolman = StandIn({"GET /api/v1/info": SPOOLMAN_INFO})
        self.addCleanup(self.spoolman.close)
        self.address = f"http://127.0.0.1:{self.spoolman.port}"

    def config(self) -> dict:
        return {"result": {"orig": json.loads(json.dumps(self.orig)), "files": self.files, "config": {}}}

    def reload(self, address: str | None = None):
        """Moonraker restarting on the file as it is now."""
        server = address
        if server is None:
            for line in self.printer.read(MOONRAKER_CONF).splitlines():
                if line.startswith("server:"):
                    server = line.split(":", 1)[1].strip()
        self.orig.pop("spoolman", None)
        self.files[0]["sections"] = ["server"]
        if server is not None:
            self.orig["spoolman"] = {"server": server}
            if address is None:
                self.files[0]["sections"].append("spoolman")
        self.library = server is None and self.choice() is not False
        return {"result": "ok"}

    def choice(self) -> bool | None:
        """The saved choice, or None without one."""
        path = self.printer.path(CHOICE)
        return json.loads(path.read_text())["enabled"] if path.exists() else None

    def conf(self) -> bytes:
        return self.printer.path(MOONRAKER_CONF).read_bytes()

    def keeps(self) -> str:
        return self.get(STATUS)[1]["keeps"]

    def on_server(self, text: str | None = None) -> bytes:
        """Moonraker running with the stand-in Spoolman."""
        self.printer.path(MOONRAKER_CONF).write_bytes(
            (text or f"[server]\nport: 7125\n\n[spoolman]\nserver: {self.address}\n").encode())
        self.reload()
        return self.conf()

    def turned_off(self) -> None:
        """Moonraker running with neither."""
        self.printer.write(CHOICE, '{"enabled": false}')
        self.reload()

    def edited(self) -> None:
        """moonraker.conf written again, as an edit before Moonraker's restart leaves it."""
        conf = self.printer.path(MOONRAKER_CONF)
        modified = conf.stat().st_mtime_ns + 1_000_000_000
        os.utime(conf, ns=(modified, modified))

    def config_reads(self) -> int:
        return len([request for request in self.moonraker.requests if request[:2] == ("GET", "/server/config")])

    def restarts(self) -> int:
        return len([request for request in self.moonraker.requests if request[:2] == ("POST", "/server/restart")])

    def probes(self) -> list:
        return [request for request in self.spoolman.requests if request[1] == "/api/v1/info"]

    # ---- Reading it ----

    def test_status_reads_moonrakers_address_and_connection(self) -> None:
        self.start()
        self.assertEqual(self.get(STATUS), (200, {"keeps": "printer", "server": None, "connected": False,
                                                  "printer_busy": False}))
        # Moonraker's configuration is read again once one of its files changes.
        self.orig["spoolman"] = {"server": "spoolman.local:7912"}
        self.edited()
        self.connected = True
        self.assertEqual(self.get(STATUS), (200, {"keeps": "spoolman", "server": "http://spoolman.local:7912",
                                                  "connected": True, "printer_busy": False}))
        # One set up by hand that a new address couldn't be is shown as written.
        self.orig["spoolman"] = {"server": " https://user:pass@proxy.example/spoolman "}
        self.edited()
        self.assertEqual(self.get(STATUS)[1]["server"], "https://user:pass@proxy.example/spoolman")
        self.orig["spoolman"] = {}
        self.edited()
        self.assertEqual(self.get(STATUS)[1]["server"], "")
        self.moonraker.objects = {"print_stats": {"state": "printing"}, "idle_timeout": {"state": "Printing"}}
        time.sleep(SHOWN_PRINT_STATE_SECONDS * self.time_scale * 1.1)
        self.assertTrue(self.get(STATUS)[1]["printer_busy"])
        # An answer without both states counts as busy, so nothing restarts Moonraker on it.
        self.moonraker.objects = {"print_stats": {"state": "standby"}}
        time.sleep(SHOWN_PRINT_STATE_SECONDS * self.time_scale * 1.1)
        self.assertTrue(self.get(STATUS)[1]["printer_busy"])

    def test_the_address_is_kept_while_moonrakers_files_stay_as_they_were(self) -> None:
        self.start()
        self.get(STATUS)
        self.get(STATUS)
        self.assertEqual(self.config_reads(), 1)
        # Moonraker restarted on a file edited before the last read: shown within a minute.
        self.orig["spoolman"] = {"server": "spoolman.local:7912"}
        self.assertEqual(self.get(STATUS)[1]["server"], None)
        time.sleep(SAVED_KEPT_SECONDS * self.time_scale * 1.1)
        self.assertEqual(self.get(STATUS)[1]["server"], "http://spoolman.local:7912")
        self.assertEqual(self.config_reads(), 2)

    def test_a_configuration_moonraker_doesnt_give_is_refused(self) -> None:
        self.start()
        unreadable = (503, {"error": "Couldn't read Moonraker's configuration."})
        for answer in ((500, {"error": "x"}), {"result": {"orig": [], "files": []}},
                       {"result": {"orig": {}, "files": []}}, {"result": {"orig": {}, "files": [{"filename": 1}]}},
                       {"result": {"orig": {"spoolman": "x"}, "files": [{"filename": "a", "sections": []}]}}):
            with self.subTest(answer=answer):
                self.config_answers = [answer]
                self.assertEqual(self.get(STATUS), unreadable)
                self.config_answers = [answer]
                self.assertEqual(self.post(CONFIGURE, {"server": self.address, "previous": "printer"}), unreadable)
        self.assertEqual(self.printer.path(MOONRAKER_CONF).read_bytes(), ORIGINAL)

    # ---- Saving it ----

    def test_an_idle_save_writes_the_address_restarts_moonraker_and_waits_for_it(self) -> None:
        self.start()
        self.connected = True
        status, body = self.post(CONFIGURE, {"server": self.address + "/", "previous": "printer"})
        self.assertEqual((status, body), (200, {"keeps": "spoolman", "server": self.address, "connected": True,
                                                "printer_busy": False}))
        self.assertEqual(self.printer.path(MOONRAKER_CONF).read_bytes(),
                         ORIGINAL + f"\r\n[spoolman]\r\nserver: {self.address}\r\n".encode())
        self.assertEqual(self.restarts(), 1)
        [(method, path, headers, _)] = self.probes()
        self.assertEqual((method, headers["accept"]), ("GET", "application/json"))
        self.assertNotIn("authorization", headers)
        self.assertEqual(self.get(STATUS)[1]["server"], self.address)
        # The same address again changes nothing and restarts nothing.
        self.assertEqual(self.post(CONFIGURE, {"server": self.address, "previous": self.address})[0], 200)
        self.assertEqual(self.restarts(), 1)

    def test_a_busy_printer_or_an_address_that_isnt_spoolman_leaves_everything_as_it_was(self) -> None:
        self.start()
        self.moonraker.objects = {"print_stats": {"state": "paused"}, "idle_timeout": {"state": "Idle"}}
        self.assertEqual(self.post(CONFIGURE, {"server": self.address, "previous": "printer"}),
                         (409, {"error": BUSY}))
        self.assertEqual(self.probes(), [])
        self.moonraker.objects = IDLE
        unreachable = (502, {"error": "The printer couldn't reach Spoolman at that address."})
        for info in ((404, {"detail": "Not Found"}), {"version": "1"}, b"<html>", (302, {})):
            with self.subTest(info=info):
                self.spoolman.routes["GET /api/v1/info"] = info
                self.assertEqual(self.post(CONFIGURE, {"server": self.address, "previous": "printer"}), unreachable)
        self.spoolman.routes["GET /api/v1/info"] = SPOOLMAN_INFO
        self.spoolman.close()
        self.assertEqual(self.post(CONFIGURE, {"server": self.address, "previous": "printer"}), unreachable)
        self.assertEqual(self.restarts(), 0)
        self.assertEqual(self.printer.path(MOONRAKER_CONF).read_bytes(), ORIGINAL)

    def test_addresses_that_could_change_the_configuration_are_refused(self) -> None:
        self.start()
        enter = "Enter an HTTP or HTTPS address without credentials, a query, or a fragment."
        for value, message in (
            ("file:///etc/hosts", enter), ("http://a:p@spoolman.local", enter), ("http://a\n[server]", enter),
            ("http://a/#fragment", enter), ("http://a/?x=1", enter), ("spoolman.local:7912", enter), (7912, enter),
            ("Printer", enter), ("http://" + "a" * 200, enter),
            ("http://a/../x", "Invalid Spoolman address."), ("http://a:0", "Invalid Spoolman address."),
            ("http://a:99999", "Invalid Spoolman address."),
        ):
            with self.subTest(value=value):
                self.assertEqual(self.post(CONFIGURE, {"server": value, "previous": "printer"}), (400, {"error": message}))
        for body in ({"server": self.address}, {"server": self.address, "previous": 3}):
            self.assertEqual(self.post(CONFIGURE, body), (400, {"error": "Missing saved Spoolman address."}))
        self.assertEqual(self.post(CONFIGURE, {"previous": "printer"}), (400, {"error": enter}))
        self.assertEqual(self.probes(), [])

    def test_a_name_lookup_that_doesnt_finish_fails_within_its_limit(self) -> None:
        self.start(resolve={"slow.test:7912": "wait"})
        started = time.monotonic()
        self.assertEqual(self.post(CONFIGURE, {"server": "http://slow.test:7912", "previous": "printer"}),
                         (502, {"error": "The printer couldn't reach Spoolman at that address."}))
        self.assertLess(time.monotonic() - started, 5.5)

    def test_an_https_spoolman_is_checked_against_the_printers_trust_store(self) -> None:
        spoolman = StandIn({"GET /spoolman/api/v1/info": SPOOLMAN_INFO}, tls=True)
        self.addCleanup(spoolman.close)
        self.start(resolve={f"spoolman.test:{spoolman.port}": f"127.0.0.1:{spoolman.port}"})
        address = f"https://spoolman.test:{spoolman.port}/spoolman"
        # Not yet trusted: no certificate in the store.
        self.assertEqual(self.post(CONFIGURE, {"server": address, "previous": "printer"})[0], 502)
        self.trust_stand_ins()
        self.assertEqual(self.post(CONFIGURE, {"server": address, "previous": "printer"})[1]["server"], address)
        self.assertEqual(spoolman.requests[-1][2]["host"], f"spoolman.test:{spoolman.port}")

    def test_a_change_on_disk_or_elsewhere_is_never_overwritten(self) -> None:
        self.start()
        self.orig["spoolman"] = {"server": "http://other.local:7912"}
        self.assertEqual(self.post(CONFIGURE, {"server": self.address, "previous": "printer"}),
                         (409, {"error": CHANGED}))
        # Moonraker's config says one thing and the file another.
        self.files[0]["sections"].append("spoolman")
        self.printer.write(MOONRAKER_CONF, "[server]\n\n[spoolman]\nserver: http://third.local\n")
        self.assertEqual(self.post(CONFIGURE, {"server": self.address, "previous": "http://other.local:7912"}),
                         (409, {"error": "Spoolman's configuration changed on disk. Reload Moonraker's configuration "
                                         "before trying again."}))
        self.assertIn("third.local", self.printer.read(MOONRAKER_CONF))

    def test_an_included_file_is_changed_in_place_and_other_options_kept(self) -> None:
        included = self.printer.path(MOONRAKER_CONF).with_name("spoolman.conf")
        old = "# Keep me\n[spoolman]\nserver = previous.local:7912 # keep\nsync_rate: 6\n"
        included.write_text(old)
        self.files.append({"filename": "spoolman.conf", "sections": ["spoolman"]})
        self.orig["spoolman"] = {"server": "previous.local:7912"}
        self.on_restart = lambda: self.reload(self.address)
        self.start()
        self.assertEqual(self.post(CONFIGURE, {"server": self.address, "previous": "http://previous.local:7912"})[0],
                         200)
        self.assertEqual(included.read_text(), old.replace("previous.local:7912", self.address))
        self.assertEqual(self.printer.path(MOONRAKER_CONF).read_bytes(), ORIGINAL)

    def test_a_linked_file_or_one_outside_the_config_folder_is_refused(self) -> None:
        outside = self.printer.write("/home/qidi/elsewhere/spoolman.conf", "[spoolman]\nserver: http://previous.local\n")
        self.printer.path(MOONRAKER_CONF).with_name("linked.conf").symlink_to(outside)
        self.orig["spoolman"] = {"server": "http://previous.local"}
        self.start()
        refused = (409, {"error": "Couldn't identify a single Spoolman configuration file to change safely."})
        for files in ([{"filename": "linked.conf", "sections": ["spoolman"]}],
                      [{"filename": "../../elsewhere/spoolman.conf", "sections": ["spoolman"]}],
                      [{"filename": "a.conf", "sections": ["spoolman"]}, {"filename": "b.conf", "sections": ["spoolman"]}],
                      [{"filename": "missing.conf", "sections": ["spoolman"]}]):
            with self.subTest(files=files):
                self.files[1:] = files
                self.assertEqual(self.post(CONFIGURE, {"server": self.address, "previous": "http://previous.local"}),
                                 refused)
        self.files[:] = [{"filename": "printer.cfg", "sections": ["server"]}]
        self.assertEqual(self.post(CONFIGURE, {"server": self.address, "previous": "http://previous.local"}), refused)
        self.assertIn("previous.local", self.printer.read("/home/qidi/elsewhere/spoolman.conf"))

    def test_a_config_folder_reached_through_a_link_saves(self) -> None:
        folder = self.printer.path(MOONRAKER_CONF).parent
        real = self.printer.path("/home/qidi/real-config")
        folder.rename(real)
        folder.symlink_to(real, target_is_directory=True)
        self.start()
        self.assertEqual(self.post(CONFIGURE, {"server": self.address, "previous": "printer"})[0], 200)
        self.assertIn(b"[spoolman]", (real / "moonraker.conf").read_bytes())

    # ---- On the printer and Off ----

    def test_keeps_follows_the_saved_choice_unless_moonraker_has_a_server(self) -> None:
        self.start()
        for saved, keeps in (('{"enabled": false}', "off"), ('{"enabled": true}', "printer"), ("{", "printer"),
                             ("[]", "printer"), ("{}", "printer")):
            with self.subTest(saved=saved):
                self.printer.write(CHOICE, saved)
                self.assertEqual(self.keeps(), keeps)
        self.printer.write(CHOICE, '{"enabled": false}')
        self.orig["spoolman"] = {}
        self.edited()
        self.assertEqual(self.keeps(), "spoolman")

    def test_leaving_a_server_removes_the_section_and_saves_the_choice(self) -> None:
        self.start()
        for server, keeps, choice in (("printer", "printer", None), (None, "off", False)):
            with self.subTest(keeps=keeps):
                self.on_server()
                before = self.restarts()
                self.assertEqual(self.post(CONFIGURE, {"server": server, "previous": self.address}),
                                 (200, {"keeps": keeps, "server": None, "connected": False, "printer_busy": False}))
                self.assertEqual(self.conf(), b"[server]\nport: 7125\n")
                self.assertEqual(self.choice(), choice)
                self.assertEqual(self.restarts(), before + 1)
                self.assertEqual(self.keeps(), keeps)
        # Neither asks a Spoolman server anything, which may be why the operator is leaving it.
        self.assertEqual(self.probes(), [])

    def test_removing_the_section_takes_its_options_and_keeps_the_rest(self) -> None:
        self.start()
        self.on_server(f"[server]\r\nport: 7125\r\n\r\n# Spools\r\n[spoolman]\r\n# Every 6 s\r\nsync_rate: 6\r\n"
                       f"server: {self.address} # mine\r\n\r\n# Prints\r\n[timelapse]\r\nserver: x\r\n")
        self.orig["spoolman"] = {"server": self.address, "sync_rate": "6"}
        self.on_restart = lambda: self.orig.pop("spoolman") and {"result": "ok"}
        self.library = True
        self.assertEqual(self.post(CONFIGURE, {"server": "printer", "previous": self.address})[0], 200)
        self.assertEqual(self.conf(), b"[server]\r\nport: 7125\r\n\r\n# Spools\r\n\r\n# Prints\r\n[timelapse]\r\n"
                                      b"server: x\r\n")

    def test_changing_between_the_printer_and_off_only_saves_the_choice_and_restarts(self) -> None:
        self.start()
        for server, previous, keeps in ((None, "printer", "off"), ("printer", None, "printer")):
            with self.subTest(keeps=keeps):
                before = self.restarts()
                status, body = self.post(CONFIGURE, {"server": server, "previous": previous})
                self.assertEqual((status, body["keeps"]), (200, keeps))
                self.assertEqual(self.library, keeps == "printer")
                self.assertEqual(self.restarts(), before + 1)
                # The same choice again changes nothing.
                self.assertEqual(self.post(CONFIGURE, {"server": server, "previous": server})[0], 200)
                self.assertEqual(self.restarts(), before + 1)
        self.assertEqual(self.conf(), ORIGINAL)
        self.assertEqual([path.name for path in self.printer.path(CHOICE).parent.iterdir()], ["spool_library.json"])

    def test_a_server_chosen_after_off_leaves_the_printer_keeping_spools_without_it(self) -> None:
        self.turned_off()
        self.start()
        self.assertEqual(self.post(CONFIGURE, {"server": self.address, "previous": None})[1]["keeps"], "spoolman")
        # The section removed by hand.
        self.printer.path(MOONRAKER_CONF).write_bytes(ORIGINAL)
        self.reload()
        self.edited()
        self.assertEqual(self.keeps(), "printer")

    def test_a_busy_printer_or_a_choice_changed_elsewhere_leaves_everything_as_it_was(self) -> None:
        self.start()
        changes = {"printer": (None, self.address), "off": ("printer", self.address), "spoolman": ("printer", None)}
        for keeps, servers in changes.items():
            {"printer": self.reload, "off": self.turned_off, "spoolman": self.on_server}[keeps]()
            conf, choice = self.conf(), self.choice()
            previous = {"printer": "printer", "off": None, "spoolman": self.address}[keeps]
            for server in servers:
                with self.subTest(keeps=keeps, server=server):
                    self.moonraker.objects = {"print_stats": {"state": "paused"}, "idle_timeout": {"state": "Idle"}}
                    self.assertEqual(self.post(CONFIGURE, {"server": server, "previous": previous}),
                                     (409, {"error": BUSY}))
                    self.moonraker.objects = IDLE
                    for stale in {"printer", None, "http://other.local:7912"} - {previous}:
                        self.assertEqual(self.post(CONFIGURE, {"server": server, "previous": stale}),
                                         (409, {"error": CHANGED}))
                    self.assertEqual((self.conf(), self.choice()), (conf, choice))
        self.assertEqual(self.restarts(), 0)

    def test_a_section_changed_on_disk_is_not_removed(self) -> None:
        self.start()
        self.on_server()
        self.printer.write(MOONRAKER_CONF, "[server]\n\n[spoolman]\nserver: http://third.local\n")
        self.assertEqual(self.post(CONFIGURE, {"server": None, "previous": self.address})[0], 409)
        self.assertIn("third.local", self.printer.read(MOONRAKER_CONF))
        self.assertIsNone(self.choice())
        self.assertEqual(self.restarts(), 0)

    def test_a_choice_that_cant_be_saved_leaves_moonrakers_configuration(self) -> None:
        self.start()
        conf = self.on_server()
        self.printer.write("/home/qidi/printer_data/valve_oil", "not a folder")
        self.assertEqual(self.post(CONFIGURE, {"server": None, "previous": self.address}),
                         (500, {"error": "Couldn't save Moonraker's configuration."}))
        self.assertEqual(self.conf(), conf)
        self.assertEqual(self.restarts(), 0)

    # ---- Moonraker's restart ----

    def test_a_restart_that_doesnt_happen_puts_the_section_and_the_choice_back(self) -> None:
        self.start()
        refused = lambda: (400, {"error": {"code": 400, "message": "no"}})  # noqa: E731
        ignored = lambda: {"result": "ok"}  # noqa: E731
        for on_restart in (refused, ignored):
            for saved in (None, '{"enabled": true, "by": "hand"}'):
                with self.subTest(refused=on_restart is refused, saved=saved):
                    self.printer.path(CHOICE).unlink(missing_ok=True)
                    if saved:
                        self.printer.write(CHOICE, saved)
                    self.on_restart = on_restart
                    conf = self.on_server()
                    self.assertEqual(self.post(CONFIGURE, {"server": None, "previous": self.address})[0], 503)
                    self.assertEqual(self.conf(), conf)
                    self.assertEqual(self.printer.read(CHOICE) if saved else self.choice(), saved)
                    # Between the printer and Off.
                    self.printer.path(MOONRAKER_CONF).write_bytes(ORIGINAL)
                    self.reload()
                    self.assertEqual(self.post(CONFIGURE, {"server": None, "previous": "printer"})[0], 503)
                    self.assertEqual(self.printer.read(CHOICE) if saved else self.choice(), saved)
                    self.assertEqual(self.keeps(), "printer")

    def test_a_moonraker_that_restarted_without_loading_the_library_keeps_the_new_files(self) -> None:
        def restart():
            self.reload()
            self.library = False
            return {"result": "ok"}

        self.start()
        self.on_server()
        self.on_restart = restart
        status, body = self.post(CONFIGURE, {"server": "printer", "previous": self.address})
        self.assertEqual(status, 503)
        self.assertIn("The new setting is saved", body["error"])
        self.assertEqual(self.conf(), b"[server]\nport: 7125\n")

    def test_a_restart_moonraker_refuses_puts_the_file_back_at_once(self) -> None:
        self.on_restart = lambda: (400, {"error": {"code": 400, "message": "no"}})
        self.start()
        self.assertEqual(self.post(CONFIGURE, {"server": self.address, "previous": "printer"}),
                         (503, {"error": "Moonraker refused to restart, so the previous setting was put back."}))
        self.assertEqual(self.printer.path(MOONRAKER_CONF).read_bytes(), ORIGINAL)
        self.assertEqual(len([r for r in self.moonraker.requests if r[1] == "/server/config"]), 1)

    def test_a_restart_that_never_happens_puts_the_file_back(self) -> None:
        self.on_restart = lambda: {"result": "ok"}
        self.start()
        self.assertEqual(self.post(CONFIGURE, {"server": self.address, "previous": "printer"}),
                         (503, {"error": "Moonraker didn't restart, so the previous setting was put back. Check "
                                         "Moonraker and try again."}))
        self.assertEqual(self.printer.path(MOONRAKER_CONF).read_bytes(), ORIGINAL)
        # It asked every 0.5 s for 30 s, here scaled down.
        reads = len([r for r in self.moonraker.requests if r[1] == "/server/config"])
        self.assertGreater(reads, 20)

    def test_a_restart_acknowledged_with_something_else_still_waits(self) -> None:
        def restart():
            self.reload()
            return {"result": "restarting"}

        self.on_restart = restart
        self.start()
        self.assertEqual(self.post(CONFIGURE, {"server": self.address, "previous": "printer"})[1]["server"], self.address)

    def test_a_moonraker_that_goes_away_and_doesnt_come_back_keeps_the_new_file(self) -> None:
        def restart():
            self.config_answers = [(503, {"error": "down"})] * 10000
            return {"result": "ok"}

        self.on_restart = restart
        self.start()
        self.assertEqual(self.post(CONFIGURE, {"server": self.address, "previous": "printer"}),
                         (503, {"error": "The new setting is saved, but Moonraker hasn't come back with it yet. "
                                         "Check Moonraker and reload this page."}))
        self.assertIn(f"server: {self.address}".encode(), self.printer.path(MOONRAKER_CONF).read_bytes())

    def test_a_moonraker_that_comes_back_after_going_away_saves(self) -> None:
        def restart():
            self.reload()
            self.config_answers = [(503, {"error": "down"})] * 3
            return {"result": "ok"}

        self.on_restart = restart
        self.start()
        self.assertEqual(self.post(CONFIGURE, {"server": self.address, "previous": "printer"})[0], 200)

    # ---- The locks ----

    def test_an_installer_run_holds_it_off(self) -> None:
        lock = self.printer.path(INSTALLER_LOCK)
        lock.parent.mkdir(parents=True, exist_ok=True)
        with lock.open("a") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.start()
            self.assertEqual(self.post(CONFIGURE, {"server": self.address, "previous": "printer"}),
                             (409, {"error": "Valve Oil is busy. Wait until it finishes before changing where spools "
                                             "are kept."}))
        self.assertEqual(self.printer.path(MOONRAKER_CONF).read_bytes(), ORIGINAL)
        self.assertEqual(self.post(CONFIGURE, {"server": self.address, "previous": "printer"})[0], 200)

    def test_an_addon_change_holds_it_off(self) -> None:
        self.printer.set_fake_state("addons.sh", {**self.printer.fake_state("addons.sh"), "hold": True})
        self.start()
        self.assertEqual(self.post("/api/addons/obico/install")[0], 202)
        self.assertEqual(self.post(CONFIGURE, {"server": self.address, "previous": "printer"}),
                         (409, {"error": "Another add-on change is still running."}))
        self.assertEqual(self.printer.path(MOONRAKER_CONF).read_bytes(), ORIGINAL)
        self.printer.set_fake_state("addons.sh", {**self.printer.fake_state("addons.sh"), "hold": False})


for_each_implementation("addons", globals(), Spoolman)
