"""What a printer's clients see of its Moonraker, for scripts/check_moonruster.py, which compares QIDI's with Moonruster.

Everything goes through nginx with QIDI's site, over HTTP and websockets, from an address on the printer's network and
from one that isn't. Klipper, the camera, the spool library, and the agent that answers QIDI's clients are stand-ins. It
runs in the check's container with the Python of Moonraker's virtualenv.
"""
from __future__ import annotations

import asyncio
import http.client
import io
import json
import re
import socket
import subprocess
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import tornado.ioloop
import tornado.web
import tornado.websocket
from PIL import Image
from websockets.sync.client import connect

DATA = Path("/home/qidi/printer_data")
PRINTER, NEAR, FAR = "192.168.1.50", "192.168.1.20", "203.0.113.9"
DIFFERS = ("modified", "time", "eventtime", "size", "uuid", "last_seen", "job_id", "uid",
           "print_start_time", "vo_3mf_extractor")
# Fields of a file that later Moonrakers than QIDI's have too
LATER = {"file_processors", "filament_colors", "extruder_colors", "filament_temps", "referenced_tools"}
# How the two colors lie in the spools of these slots
DIRECTIONS = {4: "longitudinal", 5: "coaxial"}
READ = "a" * 16  # one tag read, as Klipper names it


class Klipper:
    """Klipper's API socket, on a printer that is ready and has a print when print_stats says so."""

    def __init__(self) -> None:
        self.objects = {
            "webhooks": {"state": "ready", "state_message": "Printer is ready"},
            "print_stats": {"filename": "", "total_duration": 0.0, "print_duration": 0.0, "filament_used": 0.0,
                            "state": "standby", "message": "", "info": {"total_layer": None, "current_layer": None}},
            "virtual_sdcard": {"file_path": None, "progress": 0.0, "is_active": False, "file_position": 0},
            "idle_timeout": {"state": "Idle", "printing_time": 0.0}, "pause_resume": {"is_paused": False},
            "toolhead": {"position": [0, 0, 0, 100.0], "extruder": "extruder"},
            "vo_spool_library": {"spools": {}, "locations": False, "tag_reads": {"slot3": READ}, "loaded_slot": None}}
        self.clients: list[socket.socket] = []
        self.scripts: list[str] = []
        self.lock = threading.Lock()
        path = DATA / "comms/klippy.sock"
        listener = socket.socket(socket.AF_UNIX)
        listener.bind(str(path))
        path.chmod(0o777)
        listener.listen()
        threading.Thread(target=self.accept, args=(listener,), daemon=True).start()

    def accept(self, listener: socket.socket) -> None:
        while True:
            client = listener.accept()[0]
            self.clients.append(client)
            threading.Thread(target=self.serve, args=(client,), daemon=True).start()

    def send(self, client: socket.socket, message: dict) -> None:
        try:
            with self.lock:
                client.sendall(json.dumps(message).encode() + b"\x03")
        except OSError:
            pass

    def serve(self, client: socket.socket) -> None:
        waiting = b""
        while data := client.recv(65536):
            *requests, waiting = (waiting + data).split(b"\x03")
            for request in map(json.loads, requests):
                self.send(client, {"id": request.get("id"), "result": self.result(request)})

    def result(self, request: dict) -> object:
        method, params = request["method"], request.get("params", {})
        if method == "info":
            return {"state": "ready", "state_message": "Printer is ready", "software_version": "x", "hostname": "h",
                    "klipper_path": "/tmp", "python_path": "/tmp/p", "log_file": "/tmp/k.log", "config_file": "/tmp/p.cfg"}
        if method == "list_endpoints":
            return {"endpoints": ["info", "gcode/script", "gcode/help", "objects/list", "objects/query",
                                  "objects/subscribe", "register_remote_method", "query_endstops/status"]}
        if method == "gcode/help":
            return {"G28": "Home", "LIGHT": None}
        if method == "query_endstops/status":
            return {"x": "open", "y": "TRIGGERED"}
        if method == "objects/list":
            return {"objects": sorted(self.objects)}
        if method in ("objects/query", "objects/subscribe"):
            return {"eventtime": time.monotonic(), "status": {name: self.objects[name] for name in params["objects"]
                                                              if name in self.objects}}
        if method == "gcode/script":
            self.scripts.append(params["script"])
            return "ok"
        return {}

    def tell(self, method: str, **params) -> None:
        for client in list(self.clients):
            self.send(client, {"method": method, "params": params})

    def status(self, name: str, **changes) -> None:
        self.objects[name].update(changes)
        self.tell("process_status_update", eventtime=time.monotonic(), status={name: changes})

    def print(self, state: str, **changes) -> None:
        self.status("print_stats", state=state, **changes)
        time.sleep(1)


class Camera(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        picture = io.BytesIO()
        Image.new("RGB", (320, 240), (40, 90, 200)).save(picture, "JPEG")
        self.send_response(200)
        self.send_header("Content-Length", str(len(picture.getvalue())))
        self.end_headers()
        self.wfile.write(picture.getvalue())

    def log_message(self, *_args) -> None:
        pass


class Spools(tornado.websocket.WebSocketHandler):
    """Valve Oil's spool library, as far as Moonraker asks it."""

    asked: list = []

    async def get(self, path: str = "") -> None:
        if self.request.headers.get("Upgrade", "").lower() == "websocket":
            await super().get(path)
        else:
            self.answer(path)

    def answer(self, path: str) -> None:
        body = json.loads(self.request.body or b"null")
        self.asked.append((self.request.method, path, body))
        spool = {"id": 5, "archived": False, "tags": [], "extra": {}, "location": None, "filament": {"color_hex": "12ab34"}}
        if path == "/slot" and body["slot"] in DIRECTIONS:
            spool["filament"] = {"multi_color_hexes": "12ab34,ffffff", "multi_color_direction": DIRECTIONS[body["slot"]]}
        self.set_header("Content-Type", "application/json")
        self.write(json.dumps({"spool": spool} if path == "/slot" else spool if path else [spool]))

    post = put = patch = answer

    def on_message(self, message) -> None:
        pass


def stand_ins() -> Klipper:
    """Every stand-in, listening."""
    for port in (7141, 8080):  # Valve Oil's camera service and QIDI's
        threading.Thread(target=ThreadingHTTPServer(("127.0.0.1", port), Camera).serve_forever, daemon=True).start()

    def spools() -> None:
        asyncio.set_event_loop(asyncio.new_event_loop())
        tornado.web.Application([(r"/spools/api/v1/spool(.*)", Spools)]).listen(7135, "127.0.0.1")
        tornado.ioloop.IOLoop.current().start()

    threading.Thread(target=spools, daemon=True).start()
    return Klipper()


def ask(method: str, path: str, body=None, *, source: str = NEAR, headers=None) -> tuple[int, object]:
    """An HTTP request through nginx. `body` is JSON, or bytes with their own headers."""
    connection = http.client.HTTPConnection(PRINTER, 80, timeout=60, source_address=(source, 0))
    try:
        if body is not None and not isinstance(body, bytes):
            body, headers = json.dumps(body).encode(), {"Content-Type": "application/json", **(headers or {})}
        connection.request(method, path, body, headers or {})
        response = connection.getresponse()
        answer = response.read()
        try:
            return response.status, json.loads(answer)
        except ValueError:
            return response.status, answer.decode(errors="replace")
    finally:
        connection.close()


def upload(name: str, data: bytes, to: str = "/server/files/upload", **fields) -> tuple[int, object]:
    parts = [f'--XX\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
             for key, value in fields.items()]
    parts.append(f'--XX\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
                 "Content-Type: application/octet-stream\r\n\r\n".encode() + data + b"\r\n--XX--\r\n")
    return ask("POST", to, b"".join(parts), headers={"Content-Type": "multipart/form-data; boundary=XX"})


class WebSocket:
    """A client that keeps what it is told, and answers what it is asked as an agent."""

    def __init__(self, source: str = NEAR, headers: dict | None = None) -> None:
        plain = socket.create_connection((PRINTER, 80), timeout=30, source_address=(source, 0))
        self.socket = connect(f"ws://{PRINTER}/websocket", sock=plain, origin=f"http://{PRINTER}",
                              additional_headers=headers)
        self.told: list[dict] = []
        self.asked: list[dict] = []
        self.answers: dict[int, dict] = {}
        self.ready = threading.Condition()
        threading.Thread(target=self.read, daemon=True).start()

    def read(self) -> None:
        try:
            for message in map(json.loads, self.socket):
                with self.ready:
                    if "method" in message and "id" in message:
                        self.asked.append({key: value for key, value in message.items() if key != "id"})
                        self.socket.send(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": {"files": ["a"]}}))
                    elif "method" in message:
                        self.told.append(message)
                    else:
                        self.answers[message["id"]] = message
                    self.ready.notify_all()
        except Exception:  # noqa: BLE001 - the server ended
            return

    def call(self, method: str, **params) -> object:
        ident = time.monotonic_ns()
        self.socket.send(json.dumps({"jsonrpc": "2.0", "id": ident, "method": method, "params": params}))
        with self.ready:
            assert self.ready.wait_for(lambda: ident in self.answers, 60), method
            answer = self.answers.pop(ident)
        return answer.get("result", answer.get("error"))

    def events(self, name: str) -> list:
        """What the server told of this, once it has told nothing for a second, as it may answer a request first."""
        def told() -> list:
            return [message["params"] for message in self.told if message["method"] == name]
        with self.ready:
            while self.ready.wait_for(lambda before=len(told()): len(told()) > before, 1):
                pass
            return told()


def sliced() -> bytes:
    """A .3mf with one sliced plate."""
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as files:
        files.writestr("Metadata/slice_info.config", '<config><plate><metadata key="index" value="2"/>'
                       '<metadata key="prediction" value="60"/><metadata key="weight" value="3"/>'
                       '<metadata key="nozzle_diameters" value="0.4"/>'
                       '<filament id="1" type="PLA" used_m="1" used_g="3"/></plate></config>')
        files.writestr("Metadata/project_settings.config", json.dumps(
            {"filament_colour": ["#111111"], "filament_type": ["PLA"], "filament_settings_id": ["A"], "layer_height": "0.2"}))
        files.writestr("Metadata/plate_2.gcode", "; generated by OrcaSlicer 2.5.0 on 2026-12-01 at 10:00:00\nG1 X1\n")
    return archive.getvalue()


def answers(klipper: Klipper) -> dict[str, object]:
    """What this printer's clients get now, without what differs from one run to the next."""
    found: dict[str, object] = {}
    log = DATA / "logs/moonraker.log"
    start = log.stat().st_size

    def scripts(what: str, action, wait: float = 1) -> None:
        before = len(klipper.scripts)
        answer = action()
        time.sleep(wait)
        found[what] = answer, klipper.scripts[before:]

    def step(what: str, method: str, path: str, body=None, **options) -> None:
        found[what] = ask(method, path, body, **options)

    # Where a client is
    client = WebSocket()
    found["websocket"] = type(client.call("server.info")["klippy_state"]).__name__
    found["a login for one connection"] = ask("GET", "/access/oneshot_token")[0]
    step("from elsewhere", "GET", "/server/info", source=FAR)
    step("from elsewhere, claiming to be near", "GET", "/server/info", source=FAR,
         headers={"X-Forwarded-For": NEAR, "X-Real-IP": NEAR})
    # OrcaSlicer may send a wrong key, over HTTP and as it opens its websocket
    wrong = {"X-Api-Key": "0" * 32}
    for where, source in (("near", NEAR), ("elsewhere", FAR)):
        found[f"from {where} with a wrong API key"] = ask("GET", "/api/version", source=source, headers=wrong)[0]
    found["a websocket with a wrong API key"] = type(WebSocket(headers=wrong).call("server.info").get("klippy_state")).__name__
    try:
        found["a websocket from elsewhere"] = WebSocket(FAR).call("server.info")
    except Exception as error:  # noqa: BLE001 - refused
        found["a websocket from elsewhere"] = type(error).__name__
    found["a website the configuration names"] = ask("GET", "/printer/info", headers={"Origin": "http://app.fluidd.xyz"})
    found["addresses"] = sorted(set(re.findall(r"IP: (\S+)", log.read_text(errors="replace")[start:])))

    # Spools. Their use is written once a minute, so it's read at the end.
    step("spool library", "GET", "/server/spoolman/status")
    Spools.asked.clear()
    step("pick a spool", "POST", "/server/spoolman/spool_id", {"spool_id": 5})
    for position in (110.0, 130.0, 125.0):
        klipper.status("toolhead", position=[0, 0, 0, position])
        time.sleep(0.2)
    for slot, spool in ((3, "of one color"), (4, "whose colors blend"), (5, "of two colors")):
        scripts(f"a slot's spool {spool}", lambda slot=slot: klipper.tell(
            "vo_spool_library_slot", slot=slot, read=READ, action="find", tag="60F20C3B"))

    # Files and prints
    gcode = b"; generated by OrcaSlicer 2.5.0 on 2026-12-01 at 10:00:00\nG28\n"
    scripts("upload", lambda: upload("up.gcode", gcode))
    scripts("upload into a folder and print", lambda: upload("in.gcode", gcode, path="sub", print="true"))
    scripts("upload a .3mf and print a plate", lambda: upload("up.3mf", sliced(), print="true", plateindex="2"))
    scripts("a slicer's upload", lambda: upload("slicer.gcode", gcode, "/api/files/local", print="true"))
    scripts("print", lambda: ask("POST", "/printer/print/start", {"filename": "sub/in.gcode"}))
    scripts("print a plate", lambda: ask("POST", "/printer/print/start", {"filename": "up.3mf", "plateindex": "2"}))
    scripts("print over a websocket", lambda: client.call("printer.print.start", filename="up.gcode"))
    scripts("print what isn't there", lambda: ask("POST", "/printer/print/start", {"filename": "none.gcode"})[0] >= 400)
    found["told of files"] = sorted((event[0]["action"], event[0]["item"]["path"])
                                    for event in client.events("notify_filelist_changed"))
    folder = ask("GET", "/server/files/directory?path=gcodes&extended=true")[1]["result"]
    found["a folder with its metadata"] = folder["root_info"], [
        {key: value for key, value in entry.items() if key not in LATER} for entry in folder["files"]
        if entry["filename"] in ("up.gcode", "up.3mf")]
    for name in ("up.gcode", "sub/in.gcode", "up.3mf", "slicer.gcode"):
        step(f"delete {name}", "DELETE", f"/server/files/gcodes/{name}")
    step("delete a folder", "DELETE", "/server/files/directory?path=gcodes/sub&force=true")

    # Cameras of every kind Valve Oil UI adds, one with an address that isn't one, and what they're changed to
    webcams = "/server/webcams/"
    for name, service, stream in (("hls", "hlsstream", "http://10.0.0.5:8888/cam/index.m3u8"),
                                  ("page", "iframe", "http://10.0.0.5/live.html"),
                                  ("ip", "ipstream", "http://10.0.0.5/video.mp4"), ("bad", "mjpegstreamer", "http://[bad"),
                                  ("go2rtc", "webrtc-go2rtc", "http://10.0.0.5:1984/stream.html?src=cam")):
        step(f"add a camera, {name}", "POST", webcams + "item", {"name": name, "service": service, "stream_url": stream,
                                                                 "snapshot_url": "", "flip_horizontal": name == "ip",
                                                                 "rotation": 90 if name == "hls" else 0})
    step("cameras", "GET", webcams + "list")
    found["cameras over a websocket"] = client.call("server.webcams.list")
    camera = next((entry for entry in ask("GET", webcams + "list")[1]["result"]["webcams"] if entry["name"] == "bad"), {})
    step("change a camera", "POST", webcams + "item", {"uid": camera.get("uid"), "name": "good", "enabled": False,
                                                       "stream_url": "/webcam/?action=stream"})
    step("a camera that isn't there", "GET", webcams + "item?uid=none")
    for entry in ask("GET", webcams + "list")[1]["result"]["webcams"]:
        if entry.get("source") == "database":
            step(f"remove the camera {entry['name']}", "DELETE", f"{webcams}item?uid={entry['uid']}")
    found["told of cameras"] = len(client.events("notify_webcams_changed"))

    # What OctoEverywhere and Obico ask besides, over HTTP and as Obico passes on its website's requests
    for path in ("/printer/objects/list", "/printer/gcode/help", "/printer/query_endstops/status",
                 "/machine/device_power/devices"):
        step(f"an add-on asks {path}", "GET", path)
    jog = "SAVE_GCODE_STATE NAME=OBICO_JOG\nG91\nG1 X1 F3000"
    scripts("Obico moves the toolhead", lambda: client.call("printer.gcode.script", script=jog))
    scripts("Obico passes a script on", lambda: ask("POST", "/printer/gcode/script", {"script": "M117 a"}))
    found["an add-on's subscription"] = client.call("printer.objects.subscribe", objects={"toolhead": None, "display_status": None})

    # QIDI's clients, which an agent answers
    listing = "/api/qidiclient/files/list"
    step("QIDI's client without an agent", "GET", listing)
    agent = WebSocket()
    agent.call("server.connection.identify", client_name="QD_PLUS5", version="1", type="agent", url="local")
    step("QIDI's client", "GET", listing + "?a=1")
    step("QIDI's client asks for its agent", "GET", "/api/qidiclient/files/stats?agent=QD_PLUS5")
    step("QIDI's client asks for the filaments", "GET", "/api/qidiclient/config/offical_filament_list")
    step("QIDI's client sends something", "POST", listing, {"b": 2})
    found["QIDI's client over a websocket"] = client.call("api.qidiclient.files.list")
    found["the agent was asked"] = agent.asked
    agent.call("connection.send_event", event="hello", data={"a": 1})
    time.sleep(0.5)
    found["told by the agent"] = client.events("notify_agent_event")
    agent.socket.close()

    # Timelapse, with ffmpeg
    lapse = "/machine/timelapse/"
    step("timelapse settings", "GET", lapse + "settings")
    step("timelapse without a picture", "POST", lapse + "settings", {"previewimage": False})
    for _ in range(3):
        klipper.tell("timelapse_newframe", macropark={"enable": True}, hyperlapse="False")
        time.sleep(1)
    step("the last picture", "GET", lapse + "lastframeinfo")
    status, video = ask("POST", lapse + "render")
    found["video"] = status, video["result"]["status"] if status == 200 else video
    videos = ask("GET", "/server/files/list?root=timelapse")[1]["result"]
    found["videos"] = [[re.sub(r"\d{8}_\d{4}", "<date>", file["path"]), probe(DATA / "timelapse" / file["path"])]
                       for file in videos]
    for file in videos:
        ask("DELETE", "/server/files/timelapse/" + file["path"])
    found["told of the timelapse"] = [event[0]["action"] for event in client.events("notify_timelapse_event")
                                      if event[0].get("status") != "running"]
    step("timelapse as before", "POST", lapse + "settings", {"enabled": True, "previewimage": True})

    # The printer's own services. No rule here lets Moonraker restart one, so each try fails.
    for service in ("klipper", "sshd"):
        step(f"restart {service}", "POST", f"/machine/services/restart?service={service}")
        found[f"restart {service} over a websocket"] = client.call("machine.services.restart", service=service)
    step("restart Moonraker", "POST", "/machine/services/restart?service=moonraker")
    ask("GET", "/machine/system_info")  # QIDI's names the machine from the second time on
    system = ask("GET", "/machine/system_info")[1]["result"]["system_info"]
    found["system"] = {key: system[key] for key in ("cpu_info", "provider", "available_services", "machine_name")}

    for _ in range(70):
        if any(method == "PUT" for method, _path, _body in Spools.asked):
            break
        time.sleep(1)
    found["spool library asked"] = sorted({(method, path) for method, path, _body in Spools.asked})
    found["filament used"] = round(sum(body["use_length"] for method, _, body in Spools.asked if method == "PUT"), 3)
    klipper.status("toolhead", position=[0, 0, 0, 100.0])
    step("no spool", "POST", "/server/spoolman/spool_id", {})
    found["told of spools"] = sorted({message["method"] for message in client.told if "spool" in message["method"]})
    client.socket.close()
    return settled(found)


def settled(value):
    """An answer without what differs from one time to the next."""
    if isinstance(value, dict):
        return {key: "" if key in DIFFERS else settled(item) for key, item in value.items() if key != "traceback"}
    return [settled(item) for item in value] if isinstance(value, (list, tuple)) else value


def probe(video: Path) -> str:
    """A video's size and pictures."""
    return subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries",
                           "stream=codec_name,width,height,nb_read_frames", "-of", "csv", str(video)],
                          capture_output=True, text=True, check=False).stdout.strip()
