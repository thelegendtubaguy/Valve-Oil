"""Two printers that pair and share each kind, with the services that keep the items: vo-services peers, filaments, and
notify on both (openspec/changes/archive/2026-12-27-pair-printers). What each service does with a change is in its own tests."""
from __future__ import annotations

import http.client
import json
import socket
import sys
import time
from dataclasses import replace
from datetime import date, datetime, timedelta

from installer.runtime import filament_library
from installer.tests.interface.harness import FakeMoonraker, Service, for_each_implementation
from installer.tests.interface.peers_printer import DATA, GROUP, KINDS, SWITCHES, until
from installer.tests.interface.test_notify import HELPER
from installer.tests.interface.test_peers import MAX4, MODELS, PLUS5, PeersCase
from installer.tests.interface.test_shared_presets import PresetsPrinter, preset

PACKAGE = filament_library.load_package()
UID = "04A1B2C3D4E5F6"
SECRET = "very-secret-topic"


class WholePrinter(PresetsPrinter):
    """A printer with the real services around the pairing service."""

    STAND_INS = (7125, 7133)

    def __init__(self, implementation, *args, **options) -> None:
        super().__init__(implementation, *args, **options)
        python = self.write("/usr/bin/python3", HELPER.format(python=sys.executable, fake=str(self.fake_dir)))
        python.chmod(0o755)
        self.write(f"{DATA}/config/saved_variables.cfg", "[Variables]\n")
        data = self.path(DATA)
        (data / "valve_oil").mkdir(parents=True, exist_ok=True)
        filament_library.prepare(
            printer_data_root=data, config_root=data / "config", installer_root=data / "none",
            environ={"VO_SYSTEM_ROOT": str(self.root)}, printer=None, firmware="", backup=None, package=PACKAGE)
        status = {"webhooks": {"state": "ready", "state_message": "Printer is ready"},
                  "print_stats": {"state": "standby", "filename": "", "message": ""},
                  "vo_load_alert": {"pause": None}, "vo_step_loss_monitor": {"cancellation": None}}
        self.moonraker = FakeMoonraker(self, http=False, methods={
            "printer.objects.subscribe": lambda _params: {"eventtime": 1.0, "status": status}})
        self.owners = {7135: Service(replace(implementation, service="filaments"), self),
                       7136: Service(replace(implementation, service="notify"), self)}

    def start(self) -> "WholePrinter":
        for port, service in self.owners.items():
            service.start()
            until(lambda port=port: self._open(port), f"{service.implementation.service} listening")
        return super().start()

    def _open(self, port: int) -> bool:
        with socket.socket() as connection:
            return connection.connect_ex(("127.0.0.1", self.ports[port])) == 0

    def close(self) -> None:
        for service in self.owners.values():
            if service.process is not None and service.process.poll() is None:
                service.stop()
        self.moonraker.close()
        super().close()

    def ask(self, port: int, method: str, path: str, body: dict | None = None, action: str = "") -> dict:
        headers = {"Content-Type": "application/json", **({"X-Valve-Oil": action} if action else {})}
        connection = http.client.HTTPConnection("127.0.0.1", self.ports[port], timeout=10)
        try:
            connection.request(method, path, None if body is None else json.dumps(body), headers)
            answer = connection.getresponse()
            value = json.loads(answer.read())
        finally:
            connection.close()
        assert answer.status == 200, (answer.status, value)
        return value

    # ---- What the operator has on it ----

    def save_filament(self, name: str, filament_id: str | None = None) -> str:
        entry = dict(PACKAGE.by_id()["QFA00"].entry, filament_vendor="Acme", filament_id=filament_id or "")
        body = {"id": filament_id, "name": name, "entry": entry}
        return self.ask(7135, "POST", "/api/save", body, "filaments")["filament"]["id"]

    def filaments(self) -> dict[str, str]:
        listed = self.ask(7135, "GET", "/api/library")["filaments"]
        return {item["name"]: item["id"] for item in listed if item["origin"] != "valve_oil"}

    def insert(self, slot: int, library: str | None, uid: str | None, name: str = "Shop PETG") -> dict:
        """A spool put in a slot, with its tag if it has one, as Moonraker's component tells it."""
        filament = {"library": library, "vendor": "Acme", "name": name, "material": "PETG", "colors": ["FF0000"]}
        body = {"slot": slot, "action": "start", "spool": None, "tag": uid, "filament": filament}
        return self.ask(7135, "POST", "/spools/api/v1/spool/slot", body)["spool"]

    def use(self, spool: int, grams: float) -> None:
        self.ask(7135, "PUT", f"/spools/api/v1/spool/{spool}/use", {"use_weight": grams})

    def spools(self) -> list[dict]:
        return self.ask(7135, "GET", "/spools/api/v1/spool")["spools"]

    def everywhere(self) -> dict[str, tuple]:
        """The Spools page's list, which has what is in the other printers' slots too: whether a spool can be opened here,
        and where another printer has it."""
        listed = self.ask(7135, "GET", "/spools/api/v1/spool?there=1")["spools"]
        at = [spool.get("loaded_on") for spool in listed]
        return {spool["filament"]["name"]: (spool["id"] > 0, where and (where["name"], where["slot"]))
                for spool, where in zip(listed, at)}

    def slots(self, spools: dict[int, int]) -> None:
        """What Klipper saves of the spools in the slots."""
        kept = {f"slot{slot}": spool for slot, spool in spools.items()}
        self.write(f"{DATA}/config/saved_variables.cfg", f"[Variables]\nvo_spool_library_spools = {kept}\n")

    def add_service(self, name: str) -> None:
        body = {"id": None, "name": name, "url": f"ntfys://{SECRET}-{name.replace(' ', '-')}",
                "events": ["finished"], "photo": False}
        self.ask(7136, "POST", "/api/save", body, "notify")

    def services(self) -> list[str]:
        return [item["name"] for item in self.ask(7136, "GET", "/api/destinations")["destinations"]]

    def save(self, *presets: dict) -> None:
        self.presets = [*self.presets, *presets]
        self.look()

    def prints(self, state: str) -> None:
        self.moonraker.status_update({"print_stats": {"state": state, "filename": "cube.gcode", "message": ""}})


class SharedCase(PeersCase):
    def printer(self, address: str, **options) -> WholePrinter:
        printer = WholePrinter(self.implementation, self.network, address, *MODELS[address], reaches=MODELS, **options)
        self.addCleanup(printer.close)
        return printer.start()

    def test_two_printers_share_each_kind(self) -> None:
        one, other = self.two()
        petg = one.save_filament("Shop PETG")
        spool = one.insert(1, petg, UID)
        one.use(spool["id"], 100)
        one.presets = [preset("PLA", 1, extruder=220)]
        one.add_service("Phone")
        other.save_filament("Shop ABS")
        self.pair(one, other)
        for printer in (one, other):
            until(lambda: set(printer.filaments()) == {"Shop PETG", "Shop ABS"}, "the filaments on both")
        until(lambda: other.names == ["PLA"], "the preset")
        until(lambda: other.services() == ["Phone"], "the notification service")
        [arrived] = until(other.spools, "the spool")
        self.assertEqual(arrived["used_weight"], 100)
        # The same spool goes into the other printer, and both count.
        self.assertEqual(other.insert(2, other.filaments()["Shop PETG"], UID)["id"], arrived["id"])
        other.use(arrived["id"], 50)
        one.use(spool["id"], 25)
        for printer in (one, other):
            until(lambda: [found["used_weight"] for found in printer.spools()] == [175], "what both used")
        # A change made on the printer that got the filament comes back.
        other.save_filament("Shop PETG HF", other.filaments()["Shop PETG"])
        until(lambda: one.filaments().get("Shop PETG HF") == petg, "the new name")
        self.assertEqual((one.state()["questions"], other.state()["questions"]), ({}, {}))
        for *_, request, answer in self.network.passed:
            self.assertNotIn(SECRET.encode(), request + answer)

    def test_the_spools_page_shows_what_is_in_the_other_printers_slots(self) -> None:
        one, other = self.two()
        tagged = one.insert(1, None, UID)["id"]
        loose = one.insert(0, None, None, "Shop PLA")["id"]
        one.slots({0: loose, 1: tagged})
        self.pair(one, other)
        name = one.name
        until(lambda: other.everywhere() == {"Shop PLA": (False, (name, 0)), "Shop PETG": (True, (name, 1))}, "both slots")
        # Only that page has it, and the printer they are in says nothing of itself.
        self.assertEqual([spool["filament"]["name"] for spool in other.spools()], ["Shop PETG"])
        self.assertEqual(one.everywhere(), {"Shop PLA": (True, None), "Shop PETG": (True, None)})
        one.slots({1: tagged})
        until(lambda: other.everywhere() == {"Shop PETG": (True, (name, 1))}, "the emptied slot")
        self.assertEqual(one.ui("DELETE", f"printers/{other.service_id}")[0], 200)
        until(lambda: other.everywhere() == {"Shop PETG": (True, None)}, "nothing of an unpaired printer's slots")

    def test_a_slots_new_spool_doesnt_wait_for_the_minutes_look(self) -> None:
        # At this pace that look comes after 30 s, and a change that is told within seconds.
        one, other = self.two(time_scale=0.5)
        self.pair(one, other)
        first = one.insert(1, None, UID)["id"]
        until(lambda: other.everywhere() == {"Shop PETG": (True, None)}, "the spool", 20)
        time.sleep(3)  # What pairing made it look at is over.
        one.slots({1: first, 2: first + 1})
        one.insert(2, None, "04FFEEDDCCBBAA", "Shop PLA")
        both = {"Shop PETG": (True, (one.name, 1)), "Shop PLA": (True, (one.name, 2))}
        until(lambda: other.everywhere() == both, "the slots")

    def test_an_unpaired_printer_keeps_its_items_and_gets_no_more(self) -> None:
        one, other = self.two()
        one.save_filament("Shop PETG")
        one.insert(1, None, UID)
        one.presets = [preset("PLA", 1, extruder=220)]
        one.add_service("Phone")
        self.pair(one, other)

        def has(printer: WholePrinter) -> list:
            return [sorted(printer.filaments()), len(printer.spools()), printer.names, printer.services()]

        everything = [["Shop PETG"], 1, ["PLA"], ["Phone"]]
        until(lambda: has(other) == everything, "everything on the other printer")
        self.assertEqual(one.ui("DELETE", f"printers/{other.service_id}")[0], 200)
        until(lambda: other.state()["printers"] == [], "the other printer hearing of it")
        spool = one.spools()[0]["id"]
        one.use(spool, 40)
        one.save_filament("Later")
        one.save(preset("Later", 1, extruder=200))
        one.add_service("Later")
        other.save_filament("Its own")
        time.sleep(3.5)  # More than a minute there.
        self.assertEqual(has(other), [["Its own", "Shop PETG"], *everything[1:]])
        self.assertEqual(other.spools()[0]["used_weight"], 0)
        self.assertEqual(sorted(one.filaments()), ["Later", "Shop PETG"])

    def test_services_that_stop_during_a_print_cost_neither_the_print_nor_a_change(self) -> None:
        one, other = self.two()
        petg = one.save_filament("Shop PETG")
        spool = one.insert(1, petg, UID)
        self.pair(one, other)
        [arrived] = until(other.spools, "the spool")
        until(lambda: "Shop PETG" in other.filaments(), "the filament")
        other.print_state = "printing"
        other.prints("printing")
        # Each service of the printing printer stops while the other one changes what they share, and starts again.
        others = other.filaments()["Shop PETG"]
        for number, service in enumerate([other.service, *other.owners.values()]):
            service.stop()
            one.use(spool["id"], 10)
            one.save_filament(f"Shop PETG {number}", petg)
            other.away = number == 1  # Moonraker too, once.
            time.sleep(0.3)
            other.away = False
            service.start()
        until(other.listens, "the service listening")
        one.stop()
        until(lambda: not other.state()["printers"][0]["online"], "the other printer being away", 20)
        one.service.start()
        # Use is added once, and what the print has stays as it was until it ends.
        until(lambda: other.spools()[0]["used_weight"] == 30, "what the other printer used", 20)
        time.sleep(1)
        self.assertEqual((other.spools()[0]["id"], other.spools()[0]["used_weight"]), (arrived["id"], 30))
        self.assertEqual(other.filaments(), {"Shop PETG": others})
        # Nothing was asked of Klipper but what it does.
        asked = {method for _, method, _ in other.moonraker.calls}
        self.assertLessEqual(asked, {"printer.objects.subscribe", "server.info", "server.connection.identify"})
        other.print_state = "complete"
        other.prints("complete")
        until(lambda: other.filaments() == {"Shop PETG 2": others}, "the last change after the print", 20)
        self.assertEqual(other.spools()[0]["used_weight"], 30)

    def test_an_alert_shows_on_the_paired_printers_page(self) -> None:
        one, other = self.two()
        self.pair(one, other)
        page = other.page()
        self.addCleanup(page.close)
        one.moonraker.wait_for("printer.objects.subscribe")
        one.prints("printing")
        one.prints("complete")

        def alert() -> dict:
            while True:
                message = page.json()
                if message["type"] == "alert":
                    return message["alert"]

        shown = alert()
        self.assertEqual([shown[key] for key in ("printer", "name", "event", "message", "active")],
                         [one.state()["id"], "Max 4", "finished", "cube", True])
        one.prints("printing")
        self.assertEqual(alert(), {**shown, "active": False})

    def test_a_print_counts_in_the_other_printers_statistics_once_it_has_ended(self) -> None:
        one, other = self.two()
        noon = datetime.now().replace(hour=12) - timedelta(days=1)
        day = (noon.date() - date(1970, 1, 1)).days
        job = {"job_id": "000001", "status": "completed", "start_time": noon.timestamp(),
               "end_time": noon.timestamp() + 3900, "print_duration": 3600.0, "total_duration": 3900.0,
               "filament_used": 1000.0, "metadata": {"filament_total": 5000.0, "filament_weight_total": 15.0}}
        other.jobs = [job]
        self.pair(one, other)

        def counts(prints: int) -> bool:
            status, answer = one.ui("GET", "stats")
            self.assertEqual(status, 200, answer)
            days = f"{day},{3600 * prints},{1000 * prints},{3000 * prints},{prints},0,3600"
            return {"id": other.service_id, "since": day, "days": days} in answer["printers"]

        until(lambda: counts(1), "the print from before pairing")
        before = one.state()["stats"]
        other.print_state = "printing"
        until(lambda: one.state()["printers"][0]["state"] == "printing", "the next print")
        other.jobs = [{**job, "job_id": "000002"}, job]
        other.print_state = "complete"
        until(lambda: counts(2), "the print that ended")
        self.assertNotEqual(one.state()["stats"], before)

    def test_what_was_turned_off_before_pairing_isnt_shared(self) -> None:
        one, other = self.two()
        for printer in (one, other):
            printer.save_filament(f"Filament of {printer.name}")
            printer.insert(1, None, UID if printer is one else UID[::-1])
            printer.presets = [preset(f"Preset of {printer.name}", 1, extruder=220)]
            printer.add_service(f"Service of {printer.name}")
        # One printer's switch is enough, whichever printer asks.
        off = {"presets": one, "spools": one, "slots": one, "notifications": other}
        for kind, printer in ((kind, off[kind]) for kind in SWITCHES if kind in off):
            status, state = printer.ui("PATCH", "share", {kind: False})
            self.assertEqual((status, state["share"][kind]), (200, False))
        self.pair(one, other)
        for printer in (one, other):
            until(lambda: len(printer.filaments()) == 2, "the filaments, which are on")
            since = json.loads(printer.read(GROUP))["since"]
            self.assertEqual(set(since), {kind for kind in KINDS if off.get(kind) is not printer})
            self.assertEqual(printer.state()["share"], {kind: off.get(kind) is not printer for kind in SWITCHES})
        time.sleep(3.5)  # More than a minute there.
        for printer in (one, other):
            self.assertEqual(printer.names, [f"Preset of {printer.name}"])
            self.assertEqual(printer.services(), [f"Service of {printer.name}"])
            self.assertEqual(len(printer.spools()), 1)
        # Turned on, they are shared as in a first pairing.
        for kind, printer in off.items():
            printer.ui("PATCH", "share", {kind: True})
        for printer in (one, other):
            until(lambda: [len(printer.presets), len(printer.spools()), len(printer.services())] == [2, 2, 2],
                  "everything on both")


for_each_implementation("peers", globals(), SharedCase)
