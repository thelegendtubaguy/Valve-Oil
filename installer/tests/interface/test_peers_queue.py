"""Two paired printers of one model, where the free one prints what the other has queued: vo-services peers on both, each
with Klipper's own queue module (installer/klipper/extras/print_queue.py) behind its stand-in for Moonraker. What a
restart or a lost answer does at each step is in rust/vo-services/src/peers/sim_queue.rs."""
from __future__ import annotations

import json
import threading
import time
import types
import urllib.parse
import zipfile

from installer.tests.interface.harness import for_each_implementation
from installer.tests.interface.peers_printer import DATA, PeerPrinter, until
from installer.tests.interface.test_peers import MAX4, PLUS5, PeersCase
from installer.tests.klipper.test_print_schedule import _Printer as Klipper
from installer.tests.klipper_fakes import CommandError, Reactor

GCODES = f"{DATA}/gcodes"
PNG = b"\x89PNG\r\n\x1a\n" + bytes(400)


class QueuePrinter(PeerPrinter):
    def __init__(self, *args, **options) -> None:
        self.klipper_lock = threading.RLock()
        self.klipper = None
        super().__init__(*args, **options)
        gcodes = self.path(GCODES)
        gcodes.mkdir(parents=True, exist_ok=True)
        # The service makes no folders of its own there.
        self.path(f"{DATA}/valve_oil").mkdir(parents=True, exist_ok=True)
        reactor = Reactor()
        reactor.pause = lambda waketime: waketime
        self.klipper = Klipper(reactor, str(gcodes))
        self.klipper.send_event("klippy:ready")
        self.scanned: list[str] = []

    @property
    def queue(self):
        return self.klipper.objects["vo_print_queue"]

    def status(self) -> dict:
        with self.klipper_lock:
            self.queue.files_read = None
            return self.queue.get_status(0.)

    def names(self) -> list[tuple[str, int]]:
        return [(entry["file"], entry["copies"]) for entry in self.status()["entries"]]

    def klippy(self, what: str, **params) -> dict:
        """A request to the queue, as Moonraker passes it on."""
        sent = []
        request = types.SimpleNamespace(error=CommandError, send=sent.append,
                                        get=lambda name, *default: params[name] if name in params else default[0])
        with self.klipper_lock:
            getattr(self.queue, "_handle_" + what)(request)
        return sent[0]

    def _answer_7125(self, handler, body: bytes) -> None:
        url = urllib.parse.urlsplit(handler.path)
        query = dict(urllib.parse.parse_qsl(url.query))
        result = lambda value: self._json(handler, 200, {"result": value})
        if url.path.startswith("/printer/vo_print_queue/"):
            try:
                return result(self.klippy(url.path.rsplit("/", 1)[1], **json.loads(body)))
            except CommandError as error:
                return self._json(handler, 400, {"error": {"code": 400, "message": str(error)}})
        if url.path == "/server/files/metadata" and query["filename"].endswith(".3mf"):
            return result({"filename": query["filename"], "estimated_time": 60, "vo_plates": [
                {"index": 1, "estimated_time": 60}, {"index": 2, "estimated_time": 120}]})
        if url.path == "/server/files/metadata":
            return result({"filename": query["filename"], "estimated_time": 4320, "thumbnails": [
                {"width": 300, "height": 300, "size": len(PNG), "relative_path": ".thumbs/a.png"}]})
        if url.path == "/server/files/metascan":
            self.scanned.append(query["filename"])
            return result({})
        if url.path == "/printer/objects/query" and self.klipper is not None:
            return result({"status": {
                "webhooks": {"state": "ready"}, "print_stats": {"state": self.klipper.print_stats.state},
                "virtual_sdcard": {"progress": self.progress}, "display_status": {"progress": 0},
                "vo_print_queue": self.status()}})
        super()._answer_7125(handler, body)


class QueueCase(PeersCase):
    def two_max4(self) -> tuple[QueuePrinter, QueuePrinter]:
        """One that prints with two prints queued, and a free one."""
        printers = []
        for address, name in ((MAX4, "Garage"), (PLUS5, "Desk")):
            printer = QueuePrinter(self.implementation, self.network, address, name, "max4", reaches=(MAX4, PLUS5))
            self.addCleanup(printer.close)
            printers.append(printer.start())
        busy, free = printers
        self.content = bytes(range(256)) * 9000
        parts = busy.path(GCODES) / "parts"
        (parts / ".thumbs").mkdir(parents=True)
        (parts / ".thumbs/a.png").write_bytes(PNG)
        (parts / "my cube.gcode").write_bytes(self.content)
        (parts / "clip.gcode").write_bytes(b"M118 clip\n")
        self.cube = busy.klippy("change", action="add", file="parts/my cube.gcode", slots={"0": 16}, copies=2)["id"]
        self.clip = busy.klippy("change", action="add", file="parts/clip.gcode", slots={"0": 16})["id"]
        busy.klipper.set_state("printing")
        self.assertIn("queue", self.ask(busy, free)["share"])
        self.accept(free)
        until(lambda: (its := (free.state()["printers"] or [{}])[0]).get("queue") and its["state"] == "printing", "word of the queue")
        return busy, free

    def take(self, free: QueuePrinter, print_id: str, **changes) -> tuple[int, dict]:
        shown = free.ui("GET", "queue")[1]["printers"][0]
        body = {"printer": shown["id"], "id": print_id, "file": "parts/my cube.gcode", "slots": {"0": 16},
                "mesh_profile": None, "polar_cooler": 1, "plate": free.status()["plate"]}
        return free.ui("POST", "queue/take", {**body, **changes})

    def test_a_free_printer_prints_what_the_other_has_queued(self) -> None:
        busy, free = self.two_max4()
        shown, = free.ui("GET", "queue")[1]["printers"]
        self.assertEqual((shown["name"], shown["state"]), ("Garage", "printing"))
        cube = shown["prints"][0]
        self.assertEqual((cube["id"], cube["file"], cube["copies"]), (self.cube, "parts/my cube.gcode", 2))
        self.assertEqual((cube["metadata"]["estimated_time"], cube["picture"]), (4320, True))
        status, headers, picture = free.request(
            "GET", f"/api/v1/queue/{shown['id']}/{self.cube}/picture", headers={"Host": free.address}, raw=True)
        self.assertEqual((status, headers["Content-Type"], picture), (200, "image/png", PNG))
        self.assertEqual(self.take(free, self.cube)[0], 200)
        until(lambda: free.klipper.print_stats.state == "printing", "the start")
        until(lambda: not busy.status()["away"] and not free.state()["take"], "the last word")
        self.assertEqual(busy.names(), [("parts/my cube.gcode", 1), ("parts/clip.gcode", 1)])
        self.assertEqual((free.path(GCODES) / "my cube.gcode").read_bytes(), self.content)
        self.assertEqual(free.scanned, ["my cube.gcode"])
        self.assertIn('VO_PRINT_CHOICE FILE="my cube.gcode" POLAR_COOLER=1', free.klipper.scripts[-1])
        # Nothing of the file can be read on the network.
        self.assertNotIn(self.content[:256], b"".join(answer for *_, answer in self.network.passed))
        # It prints now, and takes no other.
        self.assertEqual(self.take(free, self.clip)[0], 409)

    def test_one_plate_of_a_file_is_printed_alone(self) -> None:
        busy, free = self.two_max4()
        with zipfile.ZipFile(busy.path(GCODES) / "toy.gcode.3mf", "w") as archive:
            archive.writestr("Metadata/slice_info.config", "<config>%s</config>" % "".join(
                f'<plate><metadata key="index" value="{plate}"/><filament id="1"/></plate>' for plate in (1, 2)))
            for plate in (1, 2):
                archive.writestr(f"Metadata/plate_{plate}.gcode", f"M118 plate {plate}\n")
        busy.klippy("change", action="add", file="toy.gcode.3mf", slots={"0": 16})
        toys = lambda: [toy for toy in free.ui("GET", "queue")[1]["printers"][0]["prints"] if toy["file"] == "toy.gcode.3mf"]
        until(lambda: len(toys()) == 2, "both plates")
        self.assertEqual([(toy["plateindex"], toy["metadata"]["estimated_time"]) for toy in toys()], [(1, 60), (2, 120)])
        self.assertNotIn("vo_plates", toys()[0]["metadata"])
        self.assertEqual(self.take(free, toys()[1]["id"], file="toy.gcode.3mf")[0], 200)
        until(lambda: free.klipper.print_stats.state == "printing", "the start")
        self.assertIn("PLATEINDEX=2", free.klipper.scripts[-1])
        self.assertEqual(free.names(), [])
        self.assertEqual([entry["plateindex"] for entry in busy.status()["entries"]], [None, None, 1])

    def test_a_printing_printer_sends_slowly(self) -> None:
        busy, free = self.two_max4()
        (busy.path(GCODES) / "large.gcode").write_bytes(bytes(8_000_000))
        large = busy.klippy("change", action="add", file="large.gcode", slots={"0": 16})["id"]
        started = time.monotonic()
        self.take(free, large)
        until(lambda: free.klipper.print_stats.state == "printing", "the start")
        # 8 MB at 2 MB a second is 4 seconds, which the tests' clock makes 0.2.
        self.assertGreater(time.monotonic() - started, 0.19)

    def test_a_file_cut_or_changed_on_the_way_prints_nowhere_and_goes_back(self) -> None:
        busy, free = self.two_max4()
        for change in (lambda body: body[:-100], lambda body: body[:-100] + bytes([body[-100] ^ 1]) + body[-99:]):
            self.network.change_answer = lambda path, body: change(body) if path == "file" else body
            self.assertEqual(self.take(free, self.cube)[0], 200)
            take = until(lambda: (take := free.state()["take"]) and take["stage"] == "failed" and take, "the failure")
            self.assertEqual((take["name"], take["file"], take["reason"]), ("Garage", "parts/my cube.gcode", "away"))
            until(lambda: busy.names()[0] == ("parts/my cube.gcode", 2), "the copy's return")
            self.assertEqual(list(free.path(GCODES).glob("*.gcode")), [])
            free.ui("POST", "queue/dismiss")
            self.assertIsNone(free.state()["take"])
        self.assertEqual(free.klipper.scripts, [])

    def test_klippers_refusal_is_passed_on(self) -> None:
        busy, free = self.two_max4()
        free.klipper.refusal = "Close the door."
        self.take(free, self.clip)
        take = until(lambda: (take := free.state()["take"]) and take["stage"] == "failed" and take, "the failure")
        self.assertEqual((take["reason"], take["message"]), ("refused", "Close the door."))
        until(lambda: busy.names()[1:] == [("parts/clip.gcode", 1)], "the copy's return")

    def test_a_copy_waits_for_a_printer_that_is_away_and_can_be_taken_back(self) -> None:
        busy, free = self.two_max4()

        def cut(path: str, body: bytes) -> bytes:
            """The network ends once the print has started, before the other printer hears of it."""
            if free.klipper.print_stats.state == "printing":
                self.network.off.add(MAX4)
                return b""
            return body

        self.network.change_request = cut
        self.take(free, self.clip)
        until(lambda: MAX4 in self.network.off, "the cut")
        away, = busy.status()["away"]
        self.assertEqual((away["file"], away["name"], away["place"]), ("parts/clip.gcode", "Desk", 1))
        self.network.change_request = lambda path, body: body
        self.network.off.clear()
        until(lambda: not busy.status()["away"], "the last word")
        self.assertEqual(busy.names(), [("parts/my cube.gcode", 2)])

    def test_printers_of_two_models_have_no_queue_to_share(self) -> None:
        one, other = self.two()
        self.assertNotIn("queue", self.ask(one, other)["share"])
        self.assertNotIn("queue", one.state()["pairing"]["share"])
        self.accept(other)
        until(lambda: one.state()["printers"], "the pairing")
        self.assertNotIn("queue", one.state()["share"])

    def test_a_queue_switched_off_isnt_shown(self) -> None:
        busy, free = self.two_max4()
        self.assertFalse(busy.ui("PATCH", "share", {"queue": False})[1]["share"]["queue"])
        until(lambda: free.state()["printers"][0]["queue"] is None, "the queue going")
        self.assertEqual(free.ui("GET", "queue")[1], {"printers": []})

    def test_bad_requests_change_nothing(self) -> None:
        busy, free = self.two_max4()
        for changes in ({"slots": {"0": None}}, {"slots": {"0": 17}}, {"slots": None}, {"plate": None}, {"id": 7},
                        {"printer": "x"}):
            with self.subTest(changes):
                self.assertEqual(self.take(free, self.clip, **changes)[0], 400)
        self.assertEqual((len(busy.names()), busy.status()["away"], free.state()["take"]), (2, [], None))


for_each_implementation("peers", globals(), QueueCase)
