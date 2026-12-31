"""The nginx routes for paired printers, in a real nginx: `/printer/<id>/`, which shows another printer's Valve Oil UI at
this one's address, and the ones to vo-peers (openspec/changes/archive/2026-12-27-pair-printers, "Every paired printer from one address").

nginx decides here what reaches another printer and what this printer writes on the way, and a line it can't read
leaves the printer without its web page, so the site is QIDI's with Valve Oil's patch, run as on the printer. vo-peers,
the two Moonrakers, and the other printer are stand-ins. Skipped where nginx isn't installed. On a Mac:

    docker run --rm -v "$PWD:/repo:ro" -w /repo -e PYTHONDONTWRITEBYTECODE=1 alpine:latest sh -c \\
      'apk add -q nginx python3 && python3 -m unittest installer.tests.interface.test_printer_routes'
"""
from __future__ import annotations

import contextlib
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from installer.runtime import camera_service, peers_service, remote_screen
from installer.tests.interface.harness import free_ports

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
NGINX = shutil.which("nginx") or shutil.which("nginx", path="/usr/sbin:/usr/local/sbin")
# GitHub's Ubuntu has nginx. Without it these tests fail there rather than going unnoticed.
CI = "GITHUB_ACTIONS" in os.environ
STOCK = (FIXTURES / "nginx_fluidd_site.conf").read_bytes().decode()
PLUS5 = "0b7ff3de-5c0e-4bd2-9b6e-3f0f6a1f2c11"
OFF, STRANGER, NO_ANSWER, UNPROVEN = (f"0b7ff3de-5c0e-4bd2-9b6e-3f0f6a1f2c{n}" for n in (12, 13, 14, 15))
# No cookie opens the way through, and none goes with a request.
COOKIE = "vo_printer=1766822400.0011223344556677.let-me-in"
PAGE = {"Accept": "text/html,application/xhtml+xml,*/*;q=0.8"}
LARGE = 64 << 20
CHUNK = bytes(1 << 16)


def nginx_conf(folder: Path, site: str, *, moonraker: int = 1, peers: int = 1, camera: int = 1,
               streamer: int = 1, listen: int) -> Path:
    """nginx's own configuration around a printer's site, with what QIDI's conf.d gives it."""
    for old, new in (("listen 80;", f"listen 127.0.0.1:{listen};"), ("listen 10088;", ""), ("/home/qidi/", f"{folder}/"),
                     ("/var/log/nginx/", f"{folder}/"), (f"127.0.0.1:{peers_service.LISTEN_PORT}/", f"127.0.0.1:{peers}/"),
                     (f"127.0.0.1:{camera_service.LISTEN_PORT}/", f"127.0.0.1:{camera}/")):
        site = site.replace(old, new)
    (folder / "site").write_bytes(site.encode())
    temporary = "".join(f"  {name}_temp_path {folder}/tmp-{name};\n"
                        for name in ("client_body", "proxy", "fastcgi", "uwsgi", "scgi"))
    cameras = "".join(f"  upstream mjpgstreamer{n} {{ server 127.0.0.1:{streamer if n == 1 else 1}; }}\n" for n in range(1, 5))
    conf = folder / "nginx.conf"
    conf.write_text(f"""{"user root;" if os.geteuid() == 0 else ""}
daemon off;
worker_processes 1;
pid {folder}/pid;
error_log {folder}/error.log;
events {{ worker_connections 256; }}
http {{
  map $http_upgrade $connection_upgrade {{ default upgrade; '' close; }}
  upstream apiserver {{ server 127.0.0.1:{moonraker}; }}
{cameras}{temporary}  include {folder}/site;
}}
""", encoding="utf-8")
    return conf


class Seen:
    def __init__(self, handler) -> None:
        self.method, self.path, self.headers = handler.command, handler.path, handler.headers
        self.body = b""


class StandIn(BaseHTTPRequestHandler):
    """A server that keeps each request it got, as it got it."""

    protocol_version = "HTTP/1.1"

    def log_message(self, *args) -> None:
        pass

    def handle_one_request(self) -> None:
        with contextlib.suppress(ConnectionError):
            super().handle_one_request()

    def answer(self, status: int, body: bytes = b"", **headers) -> None:
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        if status != 204:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        seen = Seen(self)
        self.server.seen.append(seen)
        left = int(self.headers.get("Content-Length") or 0)
        while left:
            chunk = self.rfile.read1(min(left, 1 << 16))
            if not chunk:
                return
            left -= len(chunk)
            self.server.received += len(chunk)
            if len(seen.body) < 1 << 16:
                seen.body += chunk
        if self.headers.get("Upgrade") == "websocket":
            self.send_response(101)
            self.send_header("Upgrade", "websocket")
            self.send_header("Connection", "upgrade")
            self.end_headers()
            self.wfile.write(b"echo:" + self.rfile.read(5))
            self.close_connection = True
            return
        self.reply()

    do_POST = do_DELETE = do_PATCH = do_GET


class Moonraker(StandIn):
    def reply(self) -> None:
        if self.path.startswith("/access/user"):
            self.answer(200 if self.server.trusts else 401, b"{}")
        else:
            self.answer(200, b"this printer's Moonraker")


class Peers(StandIn):
    def reply(self) -> None:
        route = "/api/v1/route/"
        if not self.path.startswith(route):
            self.answer(200, b"vo-peers")
            return
        address = self.server.addresses.get(self.path[len(route):])
        if self.path == route + NO_ANSWER:
            self.close_connection = True
        elif not self.server.trusts:
            self.answer(401)
        elif self.path == route + UNPROVEN:
            self.answer(403, X_VO_Reason="offline")
        elif address is None:
            self.answer(403, X_VO_Reason="unknown")
        else:
            self.answer(204, X_VO_Printer=address)


class OtherPrinter(StandIn):
    def reply(self) -> None:
        path = self.path.partition("?")[0]
        if path == "/large":
            self.send_response(200)
            self.send_header("Content-Length", str(LARGE))
            self.send_header("X-Accel-Buffering", "yes")
            self.end_headers()
            for _ in range(LARGE // len(CHUNK)):
                self.wfile.write(CHUNK)
                self.server.sent += len(CHUNK)
        elif path == "/valve-oil":
            self.answer(301, Location="/valve-oil/")
        elif path == "/login" and self.headers.get("Authorization") != "Bearer theirs":
            self.answer(401, b"log in here")
        elif path == "/tricks":
            self.answer(200, b"the other printer", Set_Cookie="vo_printer=stolen", X_Accel_Redirect="/vo-printer-away")
        elif path == "/broken":
            self.answer(502, b"its Moonraker is away")
        elif self.command == "POST" and self.headers.get("Origin") not in (None, f"http://{self.headers['Host']}"):
            self.answer(403, b"another website")
        else:
            self.answer(200, b"the other printer")


class Camera(StandIn):
    def reply(self) -> None:
        self.answer(self.server.status, self.server.shows)


def until(ready, what: str) -> None:
    for _ in range(1000):
        if ready():
            return
        time.sleep(0.01)
    raise AssertionError(f"never happened: {what}")


@unittest.skipUnless(NGINX or CI, "nginx isn't installed here, so its routes for paired printers aren't checked")
class PrinterRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.folder = Path(cls.enterClassContext(tempfile.TemporaryDirectory(prefix="vo-nginx-")))
        ui = cls.folder / "vo-valve-oil-ui"
        ui.mkdir()
        (ui / "index.html").write_text("this printer's page", encoding="utf-8")
        (ui / "away.html").write_text("isn't answering", encoding="utf-8")
        cls.servers = {name: cls.stand_in(handler) for name, handler in
                       (("moonraker", Moonraker), ("peers", Peers), ("other", OtherPrinter), ("outsider", OtherPrinter),
                        ("camera", Camera), ("streamer", Camera))}
        cls.servers["camera"].shows, cls.servers["streamer"].shows = b"zoomed", b"whole"
        closed, cls.port = free_ports(2)
        cls.servers["peers"].addresses = {PLUS5: f"127.0.0.1:{cls.servers['other'].server_port}", OFF: f"127.0.0.1:{closed}",
                                          NO_ANSWER: ""}
        conf = nginx_conf(cls.folder, remote_screen.patch_nginx_site(STOCK, valve_oil_ui=True), listen=cls.port,
                          moonraker=cls.servers["moonraker"].server_port, peers=cls.servers["peers"].server_port,
                          camera=cls.servers["camera"].server_port, streamer=cls.servers["streamer"].server_port)
        process = subprocess.Popen([NGINX, "-p", str(cls.folder), "-c", str(conf)], stderr=subprocess.DEVNULL)
        cls.addClassCleanup(process.wait)
        cls.addClassCleanup(process.terminate)

        def listening() -> bool:
            with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", cls.port)):
                return True
            return False

        until(listening, "nginx listens")
        # From here on nginx can't write a temporary file, so a request that needs one fails.
        for name in ("proxy", "client_body"):
            (cls.folder / f"tmp-{name}").rmdir()
            (cls.folder / f"tmp-{name}").write_text("", encoding="utf-8")

    @classmethod
    def stand_in(cls, handler) -> ThreadingHTTPServer:
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        server.daemon_threads = True
        server.seen, server.trusts, server.received, server.sent = [], True, 0, 0
        threading.Thread(target=server.serve_forever, daemon=True).start()
        cls.addClassCleanup(server.server_close)
        cls.addClassCleanup(server.shutdown)
        return server

    def setUp(self) -> None:
        for name, server in self.servers.items():
            server.seen, server.trusts, server.received, server.sent = [], True, 0, 0
            server.status = 200
            setattr(self, name, server)

    def connect(self, method: str, path: str, headers: dict[str, str] | None = None) -> socket.socket:
        """A connection with the request's head sent as given, since a client library would clean the path up."""
        connection = socket.create_connection(("127.0.0.1", self.port), timeout=20)
        self.addCleanup(connection.close)
        lines = {"Host": f"127.0.0.1:{self.port}", "Connection": "close", **(headers or {})}
        connection.sendall("".join([f"{method} {path} HTTP/1.1\r\n", *(f"{k}: {v}\r\n" for k, v in lines.items()),
                                    "\r\n"]).encode())
        return connection

    def read(self, connection: socket.socket) -> tuple[int, dict[str, str], bytes]:
        with connection.makefile("rb") as stream:
            status = int(stream.readline().split()[1])
            headers = {}
            while (line := stream.readline().strip()):
                name, _, value = line.decode().partition(": ")
                headers[name.lower()] = value
            # A refused WebSocket leaves the connection open for the next request.
            length = headers.get("content-length")
            return status, headers, stream.read() if length is None else stream.read(int(length))

    def ask(self, path: str, headers: dict[str, str] | None = None, *, method: str = "GET",
            body: bytes = b"") -> tuple[int, dict[str, str], bytes]:
        if body or method != "GET":
            headers = {"Content-Length": str(len(body)), **(headers or {})}
        connection = self.connect(method, path, headers)
        connection.sendall(body)
        return self.read(connection)

    # ---- The camera --------------------------------------------------------------------------------------------------

    def test_viewers_get_the_zoom_while_there_is_one_and_the_whole_picture_otherwise(self):
        zoom = self.folder / Path(camera_service.ZOOM_FILE).relative_to("/home/qidi")
        zoom.parent.mkdir(parents=True, exist_ok=True)
        self.addCleanup(zoom.unlink, missing_ok=True)
        for action in ("stream", "snapshot"):
            path = f"/webcam/?action={action}"
            with self.subTest(action=action):
                zoom.unlink(missing_ok=True)
                self.assertEqual(self.ask(path)[::2], (200, b"whole"))
                self.assertEqual((len(self.camera.seen), self.streamer.seen[-1].path), (0, f"/?action={action}"))
                zoom.write_text("{}", encoding="utf-8")
                self.assertEqual(self.ask(path)[::2], (200, b"zoomed"))
                self.assertEqual(self.camera.seen[-1].path, f"/?action={action}")
                # The camera still shows when the service can't crop it.
                self.camera.status = 502
                self.assertEqual(self.ask(path)[::2], (200, b"whole"))
                self.assertEqual(self.streamer.seen[-1].path, f"/?action={action}")
                self.camera.status = 200
                self.camera.seen.clear()
        # ustreamer's other pages are QIDI's location's, as before.
        self.assertEqual(self.ask("/webcam/state")[::2], (200, b"whole"))
        self.assertEqual(self.ask("/vo-camera-whole/")[0], 404)

    def test_only_whoever_moonraker_trusts_sets_the_camera(self):
        path, body = "/vo-camera/api/control", b'{"id": "gain", "value": 2}'
        self.assertEqual(self.ask(path, {"X-Valve-Oil": "camera"}, method="POST", body=body)[0], 200)
        seen = self.camera.seen[-1]
        self.assertEqual((seen.path, seen.body, seen.headers["X-Valve-Oil"]), ("/api/control", body, "camera"))
        self.camera.seen.clear()
        self.moonraker.trusts = False
        self.assertEqual(self.ask(path, method="POST", body=body)[0], 401)
        self.assertEqual(self.ask("/vo-camera/api/state")[0], 401)
        self.assertEqual(self.camera.seen, [])

    # ---- /printer/<id>/ ----------------------------------------------------------------------------------------------

    def test_a_request_reaches_the_other_printer_as_the_browser_sent_it(self):
        path = "/server/files/gcodes/a%2Fb%20c%23%3F%25.gcode?root=x%20y&token=theirs"
        for method, body in (("GET", b""), ("POST", b'{"a": 1}'), ("DELETE", b""), ("PATCH", b"{}")):
            with self.subTest(method=method):
                self.other.seen.clear()
                status, _, answer = self.ask(f"/printer/{PLUS5}{path}", method=method, body=body)
                self.assertEqual((status, answer), (200, b"the other printer"))
                (seen,) = self.other.seen
                self.assertEqual((seen.method, seen.path, seen.body), (method, path, body))
                self.assertEqual(seen.headers["Host"], f"127.0.0.1:{self.port}")
        self.assertEqual(self.moonraker.seen, [])
        # vo-peers is asked without what is for the other printer, and told who asks.
        self.ask(f"/printer/{PLUS5}/", {"Authorization": "Bearer theirs", "X-Api-Key": "theirs", "Cookie": COOKIE,
                                        "X-Real-IP": "10.0.0.9"})
        asked = self.peers.seen[-1]
        self.assertEqual((asked.method, asked.path), ("GET", f"/api/v1/route/{PLUS5}"))
        self.assertEqual(asked.headers["X-Real-IP"], "127.0.0.1")
        for name in ("Authorization", "X-Api-Key", "Cookie"):
            self.assertIsNone(asked.headers[name], name)

    def test_cookies_stay_with_their_printer(self):
        status, headers, body = self.ask(f"/printer/{PLUS5}/tricks", {"Cookie": COOKIE})
        # Nor can the other printer have nginx answer with something else.
        self.assertEqual((status, body), (200, b"the other printer"))
        self.assertIsNone(self.other.seen[0].headers["Cookie"])
        self.assertNotIn("set-cookie", headers)

    def test_websockets_pass_both_ways(self):
        for path, server in ((f"/printer/{PLUS5}/websocket?token=x", self.other), ("/vo-peers/api/v1/events", self.peers)):
            with self.subTest(path=path):
                server.seen.clear()
                connection = self.connect("GET", path, {"Upgrade": "websocket", "Connection": "Upgrade"})
                connection.sendall(b"hello")
                status, headers, answer = self.read(connection)
                self.assertEqual((status, headers["upgrade"], answer), (101, "websocket", b"echo:hello"))
                self.assertEqual(len(server.seen), 1)

    def test_an_upload_passes_through_while_it_arrives(self):
        connection = self.connect("POST", f"/printer/{PLUS5}/server/files/upload", {"Content-Length": str(LARGE)})
        half = LARGE // len(CHUNK) // 2
        for _ in range(half):
            connection.sendall(CHUNK)
        until(lambda: self.other.received > LARGE // 4, "the first half reaches the other printer before the second is sent")
        for _ in range(half):
            connection.sendall(CHUNK)
        self.assertEqual(self.read(connection)[0], 200)
        self.assertEqual(self.other.received, LARGE)

    def test_a_download_waits_for_a_slow_browser_instead_of_filling_this_printer(self):
        connection = self.connect("GET", f"/printer/{PLUS5}/large")
        last = -1

        def stalled() -> bool:
            nonlocal last
            before, last = last, self.other.sent
            time.sleep(0.1)
            return before == last > 0

        until(stalled, "the other printer waits")
        self.assertLess(self.other.sent, LARGE)
        status, _, body = self.read(connection)
        self.assertEqual((status, len(body)), (200, LARGE))

    def test_a_browser_without_access_gets_nothing_from_the_other_printer(self):
        self.peers.trusts = False
        websocket = {"Upgrade": "websocket", "Connection": "Upgrade"}
        for sent in ({}, {"Cookie": COOKIE}, {"Authorization": "Bearer theirs"}):
            for method in ("GET", "POST"):
                with self.subTest(sent=sent, method=method):
                    status, headers, _ = self.ask(f"/printer/{PLUS5}/files", {**PAGE, **sent}, method=method)
                    self.assertEqual((status, headers["location"]), (302, "/"))
                    # 401 would make the other printer's page ask for that printer's login.
                    status, _, body = self.ask(f"/printer/{PLUS5}/server/info", sent, method=method)
                    self.assertEqual(status, 403)
                    self.assertNotIn(b"other printer", body)
            with self.subTest(sent=sent, method="WebSocket"):
                self.assertEqual(self.ask(f"/printer/{PLUS5}/websocket?token=theirs", {**websocket, **sent})[0], 403)
        self.assertEqual(self.other.seen, [])

    def test_the_other_printers_login_works_through_this_one(self):
        self.assertEqual(self.ask(f"/printer/{PLUS5}/login")[::2], (401, b"log in here"))
        self.assertEqual(self.ask(f"/printer/{PLUS5}/login", {"Authorization": "Bearer theirs"})[0], 200)

    def test_another_websites_post_is_refused_as_at_the_printers_own_address(self):
        for origin, status in (("http://evil.example", 403), (f"http://127.0.0.1:{self.port}", 200)):
            self.assertEqual(self.ask(f"/printer/{PLUS5}/vo-status/api/restart", {"Origin": origin}, method="POST")[0], status)

    def test_only_a_paired_printer_is_reached(self):
        outsider = f"127.0.0.1:{self.outsider.server_port}"
        for path in (f"/printer/{STRANGER}/", f"/printer/{outsider}/", f"/printer/{PLUS5}@{outsider}/",
                     f"/printer/{PLUS5}.{outsider}/", f"/printer/http://{outsider}/", f"//{outsider}/printer/{STRANGER}/"):
            with self.subTest(path=path):
                self.ask(path, {"X-VO-Printer": outsider, "X-Accel-Redirect": "/vo-printer"})
        self.assertEqual(self.ask(f"/printer/{STRANGER}/")[0], 403)
        self.assertEqual(self.ask(f"/printer/{STRANGER}/", PAGE)[1]["location"], "/")
        self.assertEqual(self.other.seen, [])
        # A path can't become part of the address, and what a client says about the address counts for nothing.
        self.ask(f"/printer/{PLUS5}/@{outsider}/x", {"X-VO-Printer": outsider})
        self.assertEqual(self.other.seen[0].path, f"/@{outsider}/x")
        self.assertEqual(self.outsider.seen, [])

    def test_a_path_that_only_becomes_one_is_not_passed_on(self):
        for path in (f"//printer/{PLUS5}/x", f"/x/../printer/{PLUS5}/x", f"/%70rinter/{PLUS5}/x", f"/printer/{PLUS5}%2Fx",
                     "/vo-printer", "/vo-printer-auth", "/vo-printer-away"):
            with self.subTest(path=path):
                self.assertEqual(self.ask(path)[0], 404)
        self.assertEqual(self.other.seen, [])

    def test_moonrakers_own_printer_calls_stay_this_printers(self):
        for path in ("/printer/objects/query?print_stats", "/printer/info", f"/printer/{PLUS5}"):
            self.assertEqual(self.ask(path)[2], b"this printer's Moonraker")
        self.assertEqual((self.peers.seen, self.other.seen), ([], []))

    def test_a_printer_that_doesnt_answer_has_a_page_that_says_so(self):
        for printer, status in ((OFF, 502), (NO_ANSWER, 500), (UNPROVEN, 502)):
            answer = self.ask(f"/printer/{printer}/files", PAGE)
            self.assertEqual((answer[0], answer[2]), (status, b"isn't answering"))
            self.assertEqual((answer[1]["content-type"], answer[1]["cache-control"]), ("text/html", "no-store"))
        self.assertEqual(self.ask(f"/printer/{UNPROVEN}/server/info")[0], 502)
        self.assertEqual(self.other.seen, [])
        # A browser without access isn't told which printers are off.
        self.peers.trusts = False
        self.assertEqual(self.ask(f"/printer/{UNPROVEN}/files", PAGE)[1]["location"], "/")
        self.peers.trusts = True
        # An error of the other printer's own is passed on.
        self.assertEqual(self.ask(f"/printer/{PLUS5}/broken")[::2], (502, b"its Moonraker is away"))

    def test_a_redirect_stays_on_the_other_printer(self):
        self.assertEqual(self.ask(f"/printer/{PLUS5}/valve-oil")[1]["location"], f"/printer/{PLUS5}/valve-oil/")

    def test_passing_through_writes_no_log(self):
        for printer in (PLUS5, OFF):
            self.ask(f"/printer/{printer}/server/info?passed-through")
        # nginx answers a request before it logs it, so the logs are read once a later request is in them.
        self.ask("/valve-oil/?logged-after")
        access = self.folder / "fluidd-access.log"
        until(lambda: "logged-after" in access.read_text(encoding="utf-8"), "nginx logs a request")
        for log in (access, self.folder / "fluidd-error.log", self.folder / "error.log"):
            self.assertNotIn("passed-through", log.read_text(encoding="utf-8"), log.name)

    # ---- vo-peers ----------------------------------------------------------------------------------------------------

    def test_the_uis_calls_need_moonrakers_access(self):
        self.assertEqual(self.ask("/vo-peers/api/v1/pair?token=mine", method="POST", body=b"{}")[2], b"vo-peers")
        self.assertEqual([(seen.method, seen.path) for seen in self.moonraker.seen], [("GET", "/access/user?token=mine")])
        (seen,) = self.peers.seen
        self.assertEqual((seen.method, seen.path, seen.body), ("POST", "/api/v1/pair?token=mine", b"{}"))
        self.moonraker.trusts = False
        self.assertEqual(self.ask("/vo-peers/api/v1/state")[0], 401)
        self.assertEqual(len(self.peers.seen), 1)

    def test_other_printers_reach_only_what_is_for_them(self):
        self.moonraker.trusts = False
        self.assertEqual(self.ask("/vo-peer/v1/message", method="POST", body=b"sealed")[2], b"vo-peers")
        for path in ("/vo-peer/../api/v1/state", "/vo-peer/%2e%2e/api/v1/state", "/vo-peer/..%2fapi/v1/state",
                     "/vo-peer//../../api/v1/state", "/vo-peer"):
            with self.subTest(path=path):
                self.ask(path)
        self.assertEqual([seen.path for seen in self.peers.seen], ["/peer/v1/message"])

    def test_calls_for_this_printer_alone_answer_404(self):
        for path in ("/vo-filaments/share/v1/filaments/changes", "/vo-filaments/%73hare/v1/spools/changes",
                     "/vo-filaments//share/v1/spools/changes", "/vo-filaments/x/../share/v1/spools/changes",
                     "/vo-notify/share/v1/alerts", "/vo-peers/share/v1/presets/changes", f"/vo-peers/release/{'a' * 64}",
                     f"/vo-peers/api/v1/route/{PLUS5}", f"/vo-peers/api/v1/%72oute/{PLUS5}", "/vo-peers/peer/v1/message",
                     "/vo-peers/"):
            for method in ("GET", "POST"):
                with self.subTest(path=path, method=method):
                    self.assertEqual(self.ask(path, {"Host": "127.0.0.1:7135"}, method=method)[0], 404)
        self.assertEqual(self.peers.seen, [])


@unittest.skipUnless(NGINX or CI, "nginx isn't installed here, so the sites Valve Oil makes aren't checked")
class SiteTests(unittest.TestCase):
    def test_nginx_takes_every_printers_site_and_each_upgrade(self):
        """The Q2's site differs from the other printers' in its root. An update over an earlier block makes the same
        site as an install does."""
        q2 = STOCK.replace("root /home/qidi/fluidd;", "root /home/mks/fluidd;")
        listen, = free_ports(1)
        for valve_oil_ui in (False, True):
            installed = remote_screen.patch_nginx_site(STOCK, valve_oil_ui=valve_oil_ui)
            block = remote_screen.NGINX_BLOCK.replace("\n", "\r\n")
            sites = {"stock": STOCK, "Q2": q2}
            for earlier in sorted((FIXTURES / "nginx_screen_blocks").glob("*.conf")):
                sites[earlier.stem] = installed.replace(block, earlier.read_text(encoding="utf-8").replace("\n", "\r\n"))
            for name, site in sites.items():
                with self.subTest(site=name, valve_oil_ui=valve_oil_ui), \
                        tempfile.TemporaryDirectory(prefix="vo-nginx-") as folder:
                    patched = remote_screen.patch_nginx_site(site, valve_oil_ui=valve_oil_ui)
                    self.assertEqual(patched, installed)
                    # nginx's check opens the port too, which needs root below 1024.
                    conf = nginx_conf(Path(folder), patched, listen=listen)
                    result = subprocess.run([NGINX, "-t", "-p", folder, "-c", str(conf)], capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
