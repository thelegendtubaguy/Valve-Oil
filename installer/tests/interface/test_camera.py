"""vo-camera sets the camera's picture and crops its stream to the zoom, on 127.0.0.1:7141 (openspec/specs/
valve-oil-system, "Operators set the camera's picture" and "The camera zooms for everyone who watches"). A stand-in for
crowsnest's ustreamer listens on 127.0.0.1:8080, and `v4l2-ctl` answers with what the Max 4's camera lists."""
from __future__ import annotations

import http.client
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from installer.tests.interface.harness import REPO_ROOT, FakeMoonraker, Printer, Service, for_each_implementation, port

TESTDATA = REPO_ROOT / "rust/vo-services/src/camera/testdata"
LISTING = (TESTDATA / "max4.txt").read_text(encoding="utf-8")
PICTURE = (TESTDATA / "restarts.jpg").read_bytes()  # 160x120
CONF = "/home/qidi/printer_data/config/crowsnest.conf"
ZOOM = "/home/qidi/printer_data/valve_oil/camera_zoom.json"
DEVICE = "/dev/v4l/by-id/usb-camera-index0"
SAVED = f"""[crowsnest]
log_level: verbose

[cam 1]
mode: ustreamer  # what streams it
port: 8080
device: {DEVICE}
resolution: 1920x1080
max_fps: 15
custom_flags: --slowdown
"""
SCALE = 0.05
MIDDLE = {"factor": 2, "x": 0.5, "y": 0.5}


def clock() -> float:
    """The clock ustreamer's grab times are in."""
    return time.clock_gettime(time.CLOCK_MONOTONIC)


def size(picture: bytes) -> tuple[int, int]:
    """A JPEG's width and height, from its frame header."""
    at = picture.index(b"\xff\xc0")
    return int.from_bytes(picture[at + 7:at + 9], "big"), int.from_bytes(picture[at + 5:at + 7], "big")


class Streamer:
    """ustreamer's stream and snapshot, 50 frames a second. With `slow`, it captures as with --slowdown: about a frame a
    second, and every frame from `wakes_after` a client's start. A new client gets the last frame captured first."""

    def __init__(self) -> None:
        self.up = True
        self.slow = False
        self.wakes_after = 0.1
        self.behind = 0.7  # how old the last frame is while it sleeps
        self.headers = True  # say when each frame was captured
        self.awake_since: float | None = None
        self.taken: list[float] = []  # when the frames sent with extra_headers were captured
        self.streams = 0  # open now
        self.asked: list[str] = []
        streamer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                pass

            def do_GET(self) -> None:
                streamer.asked.append(self.path)
                if not streamer.up:
                    self.send_error(503)
                    return
                self.send_response(200)
                if self.path == "/?action=snapshot":
                    self.send_header("Content-Length", str(len(PICTURE)))
                    self.end_headers()
                    self.wfile.write(PICTURE)
                    return
                self.send_header("Content-Type", "multipart/x-mixed-replace;boundary=boundarydonotcross")
                self.end_headers()
                streamer.streams += 1
                if streamer.streams == 1:
                    streamer.awake_since = clock()
                picture = b"" if "zero_data=1" in self.path else PICTURE
                try:
                    while streamer.up:
                        grabbed = streamer.captured()
                        extra = ""
                        if "extra_headers=1" in self.path and streamer.headers:
                            streamer.taken.append(grabbed)
                            extra = f"X-UStreamer-Online: true\r\nX-UStreamer-Grab-Time: {grabbed:.6f}\r\n"
                        self.wfile.write(b"--boundarydonotcross\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n%s\r\n"
                                         % (len(picture), extra.encode()) + picture + b"\r\n")
                        time.sleep(0.02)
                except OSError:
                    pass
                finally:
                    streamer.streams -= 1

        self.server = ThreadingHTTPServer(("127.0.0.1", port(8080)), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def captured(self) -> float:
        """When the newest frame was captured."""
        now = clock()
        if self.slow and (self.awake_since is None or now < self.awake_since + self.wakes_after):
            return now - self.behind
        return now

    def close(self) -> None:
        self.up = False
        self.server.shutdown()
        self.server.server_close()


class Camera:
    implementation = None

    def setUp(self) -> None:
        self.printer = Printer(time_scale=SCALE)
        self.addCleanup(self.printer.remove)
        self.printer.add_fake("v4l2-ctl", "/usr/bin/v4l2-ctl")
        self.printer.set_fake_state("v4l2-ctl", {"listing": LISTING})
        self.printer.write(DEVICE, "")
        self.printer.write(CONF, SAVED)
        self.printer.path(ZOOM).parent.mkdir(parents=True)
        self.streamer = Streamer()
        self.addCleanup(self.streamer.close)
        self.moonraker = FakeMoonraker(self.printer)
        self.addCleanup(self.moonraker.close)
        # crowsnest streams at every size but one, as a camera whose link can't carry it.
        self.restarts: list[str] = []
        self.moonraker.routes["POST /machine/services/restart"] = self.restart
        self.timelapse(False)
        self.service = Service(self.implementation, self.printer).start()
        self.addCleanup(self.stop)
        self.assertTrue(self.service.wait_ready())

    def stop(self) -> None:
        if self.service.process.poll() is None:
            self.service.stop()
        else:
            self.service.process.stdout.close()

    def restart(self, body: bytes) -> dict:
        self.restarts.append(json.loads(body)["service"])
        self.streamer.up = "resolution: 1280x960" not in self.printer.read(CONF)
        return {"result": "ok"}

    def timelapse(self, on: bool) -> None:
        self.moonraker.routes["GET /machine/timelapse/settings"] = {"result": {"enabled": on}}

    def print_is(self, state: str) -> None:
        self.moonraker.objects["print_stats"] = {"state": state}

    def request(self, method: str, path: str, body: dict | None = None, *,
                header: str | None = "camera") -> tuple[int, bytes]:
        connection = http.client.HTTPConnection("127.0.0.1", port(7141), timeout=20)
        try:
            headers = {"Content-Type": "application/json"} | ({"X-Valve-Oil": header} if header else {})
            connection.request(method, path, None if body is None else json.dumps(body), headers)
            answer = connection.getresponse()
            return answer.status, answer.read()
        finally:
            connection.close()

    def state(self) -> dict:
        status, body = self.request("GET", "/api/state")
        self.assertEqual(status, 200)
        return json.loads(body)

    def post(self, path: str, body: dict | None = None, status: int = 200) -> dict:
        answered, answer = self.request("POST", f"/api/{path}", body or {})
        self.assertEqual(answered, status, answer)
        answer = json.loads(answer)
        # What the page words in its own language.
        self.assertEqual("code" in answer, status != 200)
        return answer

    def values(self, state: dict) -> dict:
        return {control["id"]: control["value"] for control in state["controls"]}

    def watch(self) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
        connection = http.client.HTTPConnection("127.0.0.1", port(7141), timeout=20)
        self.addCleanup(connection.close)
        connection.request("GET", "/?action=stream")
        return connection, connection.getresponse()

    def frame(self, answer: http.client.HTTPResponse) -> bytes:
        while not (line := answer.readline()).lower().startswith(b"content-length"):
            self.assertTrue(line, "the stream ended")
        length = int(line.split(b":")[1])
        answer.readline()
        return answer.read(length)

    def wait(self, ready, what: str) -> None:
        deadline = time.monotonic() + 10
        while not ready():
            self.assertLess(time.monotonic(), deadline, what)
            time.sleep(0.02)

    def test_a_control_is_set_at_once_and_saved_for_crowsnest(self):
        before = self.state()
        self.assertEqual(before["camera"]["size"], "1920x1080")
        self.assertEqual(before["camera"]["fps"], 15)
        self.assertEqual((before["changed"], before["busy"], before["zoom_locked"]), (False, False, False))
        self.assertEqual(before["zoom"], {"factor": 1.0, "x": 0.5, "y": 0.5})

        state = self.post("control", {"id": "brightness", "value": 20})
        self.assertEqual((self.values(state)["brightness"], state["changed"]), (20, True))
        # Manual exposure is saved before the exposure it lets the camera take, whichever was set first.
        self.post("control", {"id": "exposure", "value": 200})
        self.post("control", {"id": "exposure_auto", "value": False})
        set_now = [call[4] for call in self.printer.calls("v4l2-ctl") if call[3] == "-c"]
        self.assertEqual(set_now, ["brightness=20", "exposure_absolute=200", "exposure_auto=1"])
        self.assertEqual(self.printer.read(CONF),
                         SAVED + "v4l2ctl: exposure_auto=1,brightness=20,exposure_absolute=200\n")
        self.assertEqual(self.restarts, [])

        for wrong in ({"id": "brightness", "value": 5000}, {"id": "focus", "value": 1}, {}):
            self.post("control", wrong, 400)
        self.assertEqual(self.request("POST", "/api/control", {"id": "brightness", "value": 1}, header=None)[0], 403)

    def test_a_control_the_camera_refuses_isnt_saved(self):
        self.printer.set_fake_state("v4l2-ctl", {"listing": LISTING, "refuse": ["gamma"]})
        self.post("control", {"id": "gamma", "value": 120}, 502)
        self.assertEqual(self.printer.read(CONF), SAVED)

    def test_reset_puts_back_what_was_changed_and_keeps_the_operators_own(self):
        own = SAVED + "v4l2ctl: focus_auto=0\n"
        self.printer.write(CONF, own)
        first = self.values(self.state())
        self.post("control", {"id": "contrast", "value": 10})
        self.post("control", {"id": "exposure_auto", "value": False})
        state = self.post("reset")
        self.assertEqual((self.values(state), state["changed"]), (first, False))
        self.assertEqual(self.printer.read(CONF), own)

    def test_a_new_resolution_restarts_the_camera_between_prints_only(self):
        for busy in ("printing", "paused"):
            self.print_is(busy)
            self.assertTrue(self.state()["busy"])
            self.post("stream", {"size": "1280x720", "fps": 10}, 409)
        self.print_is("standby")
        self.moonraker.drop = True
        self.post("stream", {"size": "1280x720", "fps": 10}, 409)
        self.moonraker.drop = False
        for wrong in ({"size": "1x1", "fps": 10}, {"size": "1280x720", "fps": 0}, {"size": "1280x720", "fps": 240}, {}):
            self.post("stream", wrong, 400)
        self.assertEqual((self.restarts, self.printer.read(CONF)), ([], SAVED))

        state = self.post("stream", {"size": "1280x720", "fps": 10})
        self.assertEqual((state["camera"]["size"], state["camera"]["fps"]), ("1280x720", 10))
        self.assertEqual(self.printer.read(CONF), SAVED.replace("1920x1080", "1280x720").replace("max_fps: 15", "max_fps: 10"))
        self.assertEqual(self.restarts, ["crowsnest"])
        self.post("stream", {"size": "1280x720", "fps": 10})
        self.assertEqual(self.restarts, ["crowsnest"])

    def test_a_resolution_the_camera_doesnt_start_with_is_taken_back(self):
        self.assertIn("1280x960", [size["size"] for size in self.state()["camera"]["sizes"]])
        self.post("stream", {"size": "1280x960", "fps": 10}, 503)
        self.assertEqual(self.printer.read(CONF), SAVED)
        self.assertEqual(self.restarts, ["crowsnest"] * 2)
        self.wait(lambda: self.streamer.up, "the camera streams again")

    def test_a_print_that_starts_as_the_resolution_changes_keeps_the_camera(self):
        answers = iter([{"state": "standby"}])

        class Starting(dict):
            def get(self, name, default=None):
                return next(answers, {"state": "printing"}) if name == "print_stats" else default

        self.moonraker.objects = Starting()
        self.post("stream", {"size": "1280x720", "fps": 10}, 409)
        self.assertEqual((self.restarts, self.printer.read(CONF)), ([], SAVED))

    def test_the_zoom_crops_what_everyone_sees(self):
        self.assertEqual(size(self.request("GET", "/?action=snapshot")[1]), (160, 120))
        _, answer = self.watch()
        self.assertEqual(answer.getheader("Content-Type"), "multipart/x-mixed-replace;boundary=boundarydonotcross")
        self.assertEqual(size(self.frame(answer)), (160, 120))
        self.assertFalse(self.printer.path(ZOOM).exists())

        self.assertEqual(self.post("zoom", MIDDLE)["zoom"], MIDDLE)
        # nginx sends viewers here while the file is there.
        self.assertEqual(json.loads(self.printer.read(ZOOM)), MIDDLE)
        self.assertEqual(size(self.request("GET", "/?action=snapshot")[1]), (80, 48))
        self.wait(lambda: size(self.frame(answer)) == (80, 48), "the open stream zooms too")
        for wrong in ({"factor": 9, "x": 0.5, "y": 0.5}, {"factor": 2}):
            self.post("zoom", wrong, 400)

        self.post("zoom", {"factor": 1, "x": 0.5, "y": 0.5})
        self.assertFalse(self.printer.path(ZOOM).exists())
        self.wait(lambda: size(self.frame(answer)) == (160, 120), "the open stream shows the whole picture again")

    def test_the_zoom_stays_as_it_is_while_a_timelapse_records(self):
        self.print_is("printing")
        self.post("zoom", MIDDLE)
        self.timelapse(True)
        for state in ("printing", "paused"):
            self.print_is(state)
            self.assertTrue(self.state()["zoom_locked"])
            self.post("zoom", {"factor": 3, "x": 0.5, "y": 0.5}, 409)
        self.assertEqual(self.state()["zoom"], MIDDLE)
        self.print_is("complete")
        self.assertFalse(self.state()["zoom_locked"])

    def test_one_connection_to_the_camera_serves_everyone_and_ends_with_them(self):
        viewers = [self.watch() for _ in range(3)]
        for _, answer in viewers:
            self.frame(answer)
        self.assertEqual(self.streamer.asked, ["/?action=stream"])
        # A still asked for as a frame comes is that frame, so it isn't cropped again.
        for _ in range(10):
            self.frame(viewers[0][1])
            self.request("GET", "/?action=snapshot")
        self.assertLess(self.streamer.asked.count("/?action=snapshot"), 10)
        for connection, answer in viewers:
            answer.close()
            connection.close()
        self.wait(lambda: self.streamer.streams == 0, "the camera's stream closes")
        # Stills asked for together are one, too.
        self.streamer.asked.clear()
        for _ in range(3):
            self.request("GET", "/?action=snapshot")
        self.assertEqual(self.streamer.asked, ["/?action=snapshot"])

    def fresh(self) -> tuple[float, float, bytes]:
        """When a timelapse asked for a frame, when it had it, and the frame."""
        asked = clock()
        status, picture = self.request("GET", "/?action=snapshot&fresh=1")
        self.assertEqual(status, 200)
        return asked, clock(), picture

    def test_a_timelapse_frame_is_captured_after_it_was_asked_for(self):
        """ustreamer captures a frame a second with nobody streaming, so its snapshot can be from before the toolhead
        was parked. The camera sleeps again once the frame is there."""
        self.streamer.slow = True
        for zoom, shown in ((None, (160, 120)), (MIDDLE, (80, 48))):
            if zoom:
                self.post("zoom", zoom)
            self.streamer.asked.clear()
            self.streamer.taken.clear()
            asked, _, picture = self.fresh()
            self.assertEqual(size(picture), shown)
            self.assertLess(self.streamer.taken[0], asked, "the streamer sends an older frame first")
            self.assertEqual(self.streamer.asked, ["/stream?extra_headers=1"])
            self.wait(lambda: self.streamer.streams == 0, "the camera sleeps again")

    def test_a_timelapse_gets_the_last_frame_when_no_new_one_comes(self):
        self.streamer.slow, self.streamer.behind = True, 5.
        for wakes_after, headers in ((60., True), (0.1, False)):
            self.streamer.wakes_after, self.streamer.headers = wakes_after, headers
            asked, got, picture = self.fresh()
            self.assertEqual(size(picture), (160, 120))
            self.assertLess(got - asked, 1.4, "Moonraker stops waiting after 1.5 s")
            self.assertEqual(self.streamer.asked[-1], "/?action=snapshot")
        self.streamer.up = False
        time.sleep(0.1)  # a still asked for at once is the last one again
        self.assertEqual(self.request("GET", "/?action=snapshot&fresh=1")[0], 502)

    def test_the_camera_wakes_ahead_of_a_frame_and_sleeps_after_it(self):
        self.streamer.slow, self.streamer.wakes_after = True, 0.2
        for _ in range(2):
            self.assertEqual(self.request("GET", "/?action=wake")[0], 204)
        self.wait(lambda: self.streamer.streams == 1, "one stream wakes it")
        self.assertEqual(self.streamer.asked, ["/stream?zero_data=1"])
        time.sleep(0.2)
        asked, _, _ = self.fresh()
        self.assertGreater(self.streamer.taken[0], asked - 0.3, "the camera captures every frame already")
        self.wait(lambda: self.streamer.streams == 0, "the camera sleeps again")
        # A frame that is never asked for doesn't keep it awake either.
        self.request("GET", "/?action=wake")
        self.wait(lambda: self.streamer.streams == 1, "it wakes again")
        self.wait(lambda: self.streamer.streams == 0, "it sleeps again after a while")

    def test_a_camera_that_doesnt_answer_is_a_502_so_nginx_turns_to_its_streamer(self):
        self.streamer.up = False
        for action in ("snapshot", "stream"):
            self.assertEqual(self.request("GET", f"/?action={action}")[0], 502, action)

    def test_a_printer_without_its_camera_says_so(self):
        self.printer.path(DEVICE).unlink()
        self.assertEqual(self.state(), {"camera": None})
        self.post("control", {"id": "brightness", "value": 1}, 404)

    def test_it_ends_once_nobody_uses_it(self):
        connection, answer = self.watch()
        self.frame(answer)
        time.sleep(60 * SCALE + 0.5)
        self.frame(answer)
        self.assertIsNone(self.service.process.poll())
        answer.close()
        connection.close()
        self.assertEqual(self.service.process.wait(timeout=10), 0)


for_each_implementation("camera", globals(), Camera)
