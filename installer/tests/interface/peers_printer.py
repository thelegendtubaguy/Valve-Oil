"""Printers for the tests of `vo-services peers`: the service with stand-ins for Moonraker, for the services that keep
what is shared, and for each printer's nginx, all on this machine. `Network` leads each printer's requests to
`10.0.0.N:80` through a stand-in of its own for the printer there, which adds the sender's address as nginx does, and
can be off, moved to another printer, or change what passes through."""
from __future__ import annotations

import http.client
import json
import socket
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from installer.tests.interface.harness import PORTS_ENV, WAIT, Printer, Service, WebSocketClient, free_ports

DATA = "/home/qidi/printer_data"
PRINTERS = f"{DATA}/valve_oil/printers.json"
GROUP = f"{DATA}/valve_oil/group.json"
KEPT = "/home/qidi/.cache/valve-oil/release"
FEED = "/home/qidi/.cache/valve-oil/latest-release.json"
BUILDS = f"{DATA}/config/vo_auto_update_state.json"
ACTION = {"Content-Type": "application/json", "X-Valve-Oil": "peers"}
SERVICES = (7125, 7133, 7135, 7136)
KINDS = ("filaments", "spools", "slots", "presets", "notifications", "alerts", "downloads", "queue", "stats")
# The ones with a switch. Slots go by the one of spools, and print statistics are always shared.
SWITCHES = tuple(kind for kind in KINDS if kind not in ("slots", "queue", "stats"))


def until(condition, message: str = "it", timeout: float = WAIT):
    """Wait for `condition` to answer something, and return that."""
    deadline = time.monotonic() + timeout
    while True:
        found = condition()
        if found:
            return found
        if time.monotonic() > deadline:
            raise AssertionError(f"{message} didn't happen within {timeout} s")
        time.sleep(0.01)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args) -> None:
        pass

    def handle_one_request(self) -> None:
        try:
            super().handle_one_request()
        except (ConnectionError, OSError):
            self.close_connection = True

    def do_GET(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.answer(self, body)

    do_POST = do_PATCH = do_DELETE = do_GET

    def reply(self, status: int, body: bytes, headers: dict | None = None) -> None:
        self.send_response(status)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int, answer) -> None:
        self.answer = answer
        super().__init__(("127.0.0.1", port), _Handler)
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def close(self) -> None:
        self.shutdown()
        self.server_close()


class Network:
    """The addresses of a test's printers, and what is wrong with the way there."""

    def __init__(self) -> None:
        self.at: dict[str, PeerPrinter] = {}
        self.off: set[str] = set()
        # change(path, request body or answer) -> what arrives, for the answers and requests that pass through.
        self.change_request = lambda path, body: body
        self.change_answer = lambda path, body: body
        self.passed: list[tuple[str, str, str, bytes, bytes]] = []  # from, to, path, request, answer
        self.servers: list[_Server] = []

    def lead(self, source: "PeerPrinter", addresses) -> str:
        """VO_SERVICES_TEST_RESOLVE for a printer, with a stand-in for each address it may ask."""
        pairs = []
        for address in addresses:
            server = _Server(0, lambda handler, body, address=address: self._pass(source, address, handler, body))
            self.servers.append(server)
            pairs.append(f"{address}:80=127.0.0.1:{server.server_address[1]}")
        return ",".join(pairs)

    def _pass(self, source, address, handler, body) -> None:
        target = self.at.get(address)
        if target is None or address in self.off or source.address in self.off:
            handler.close_connection = True
            return
        prefix = "/vo-peer/"
        if not handler.path.startswith(prefix):
            return handler.reply(404, b"")
        path = handler.path.removeprefix(prefix + "v1/")
        body = self.change_request(path, body)
        connection = http.client.HTTPConnection("127.0.0.1", target.ports[7140], timeout=30)
        try:
            connection.request(handler.command, "/peer/" + handler.path.removeprefix(prefix), body,
                               {"X-Real-IP": source.address, "Host": address})
            answer = connection.getresponse()
            data = answer.read()
        except (OSError, http.client.HTTPException):
            return handler.reply(502, b"")
        finally:
            connection.close()
        self.passed.append((source.address, address, path, body, data))
        handler.reply(answer.status, self.change_answer(path, data), {"Content-Type": answer.getheader("Content-Type")})

    def close(self) -> None:
        for server in self.servers:
            server.close()


class PeerPrinter(Printer):
    """A printer with the pairing service."""

    STAND_INS = SERVICES

    def __init__(self, implementation, network: Network, address: str, name: str, model: str, *,
                 time_scale: float = 0.05, reaches=()) -> None:
        super().__init__(time_scale=time_scale)
        self.network, self.address, self.name, self.model = network, address, name, model
        self.set_ipv4("wlan0", address)
        network.at[address] = self
        fixed = (*SERVICES, 7140)
        self.ports = dict(zip(fixed, free_ports(len(fixed))))
        self.ports |= dict(zip((5729, 5863), free_ports(2, socket.SOCK_DGRAM)))
        self.extra_env = {PORTS_ENV: ",".join(f"{port}={moved}" for port, moved in self.ports.items()),
                          "VO_SERVICES_TEST_RESOLVE": network.lead(self, reaches)}
        self.write(f"{DATA}/.vo_status.json", json.dumps({"printer": {"id": model, "name": f"QIDI {name}"}}))
        self.write(f"{DATA}/config/vo-macros/globals.cfg", 'variable_package_version: "26.12.30.1"\n')
        # What the stand-ins answer.
        self.settings: dict[tuple[str, str], object] = {}
        self.components = ["vo_spool_library"]
        self.print_state, self.progress = "standby", 0.0
        self.jobs: list[dict] = []  # Moonraker's history, newest first.
        self.trusted = True
        self.questions: dict[str, dict] = {}
        self.owner_calls: list[tuple[str, str, dict]] = []
        self.checks = 0
        self.servers = [_Server(self.ports[port], getattr(self, f"_answer_{port}")) for port in self.STAND_INS]
        self.service = Service(implementation, self)
        self.output = ""

    # ---- The stand-ins ----

    def _json(self, handler, status: int, value) -> None:
        handler.reply(status, json.dumps(value).encode(), {"Content-Type": "application/json"})

    def _answer_7125(self, handler, _body: bytes) -> None:
        url = urllib.parse.urlsplit(handler.path)
        query = dict(urllib.parse.parse_qsl(url.query))
        if url.path == "/access/user":
            return self._json(handler, 200 if self.trusted else 401, {})
        if url.path == "/server/info":
            return self._json(handler, 200, {"result": {"components": self.components}})
        if url.path == "/server/database/item":
            value = self.settings.get((query["namespace"], query["key"]))
            return self._json(handler, 404 if value is None else 200, {"result": {"value": value}})
        if url.path == "/server/history/list":
            jobs = [job for job in self.jobs if job["start_time"] > float(query.get("since", 0))]
            if query.get("order") == "asc":
                jobs.reverse()
            start = int(query.get("start", 0))
            page = jobs[start:start + int(query.get("limit", 50))]
            return self._json(handler, 200, {"result": {"count": len(jobs), "jobs": page}})
        status = {"webhooks": {"state": "ready"}, "print_stats": {"state": self.print_state},
                  "virtual_sdcard": {"progress": self.progress}, "display_status": {"progress": 0}}
        self._json(handler, 200, {"result": {"status": status}})

    def _answer_7133(self, handler, _body: bytes) -> None:
        self.checks += handler.path == "/api/check-now"
        self._json(handler, 200, {})

    def _answer_7135(self, handler, body: bytes) -> None:
        """An owner that has questions and no changes."""
        url = urllib.parse.urlsplit(handler.path)
        kind, call = url.path.removeprefix("/share/v1/").split("/")
        if handler.headers["Host"] != f"127.0.0.1:{handler.server.server_address[1]}":
            return self._json(handler, 404, {"message": "Not found."})
        value = json.loads(body) if body else {}
        self.owner_calls.append((handler.command, f"{kind}/{call}", value))
        if call == "questions":
            return self._json(handler, 200, self.questions.get(kind, {"questions": []}))
        self._json(handler, 200, {"log": "a", "changes": [], "last": 0, "more": False, "from": 0})

    def _answer_7136(self, handler, body: bytes) -> None:
        if handler.path.startswith("/share/v1/alerts"):
            time.sleep(0.2)
            return self._json(handler, 200, {"state": "1", "alerts": []})
        self._answer_7135(handler, body)

    # ---- The service ----

    def start(self) -> "PeerPrinter":
        self.service.start()
        until(self.listens, f"{self.name} listening")
        return self

    def listens(self) -> bool:
        try:
            socket.create_connection(("127.0.0.1", self.ports[7140]), timeout=1).close()
        except OSError:
            if self.service.process.poll() is not None:
                raise AssertionError(self.service.process.stdout.read()) from None
            return False
        return True

    def stop(self) -> None:
        if self.service.process is not None and self.service.process.poll() is None:
            self.service.stop()
            self.output = self.service.output

    def restart(self) -> None:
        self.stop()
        self.start()

    def close(self) -> None:
        self.stop()
        for server in self.servers:
            server.close()
        self.remove()

    def request(self, method: str, path: str, body=None, headers: dict | None = None, *, raw: bool = False):
        """A request to the service, `(status, answer)`, or with `raw` `(status, headers, bytes)`."""
        connection = http.client.HTTPConnection("127.0.0.1", self.ports[7140], timeout=30)
        try:
            data = body if body is None or isinstance(body, bytes) else json.dumps(body).encode()
            connection.request(method, path, data, headers or {})
            answer = connection.getresponse()
            text = answer.read()
        finally:
            connection.close()
        if raw:
            return answer.status, answer.headers, text
        return answer.status, json.loads(text) if text else None

    def ui(self, method: str, path: str, body=None) -> tuple[int, dict]:
        """A page's request, as it arrives from nginx."""
        given = {} if body is None and method != "GET" else body
        return self.request(method, f"/api/v1/{path}", given, {"Host": self.address, **(ACTION if method != "GET" else {})})

    @property
    def service_id(self) -> str:
        """Its ID, also while it is off."""
        return json.loads(self.read(GROUP))["id"]

    def state(self) -> dict:
        status, state = self.ui("GET", "state")
        assert status == 200, state
        return state

    def announce(self, address: str, *, serial: str = "SN1", port: int = 5729) -> None:
        """An announcement of the printer at `address`, as QIDI's software and `qidi_agent/lan.rs` send it."""
        text = ("NOTIFY * HTTP/1.1\r\nHOST: 255.255.255.255\r\nServer: UPnP/1.0\r\n"
                f"Location: {address}\r\nNT: urn:qiditech-com:device:3dprinter:1\r\nUSN: {serial}\r\n"
                "Cache-Control: max-age=1800\r\nDevModel.qidi.com: QD_MAX4\r\nDevName.qidi.com: 3DP-MAX4\r\n\r\n")
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            sender.sendto(text.encode(), ("127.0.0.1", self.ports[port]))

    def page(self) -> WebSocketClient:
        """An open page's `events`."""
        class Page(WebSocketClient):
            port = self.ports[7140]

        return Page.connect(path="/api/v1/events", host=self.address, origin=f"http://{self.address}")

    def keys(self) -> set[str]:
        """Every key in printers.json."""
        saved = json.loads(self.read(PRINTERS))
        keys = {key for printer in saved["printers"] + saved["former"] for key in printer["keys"]}
        return keys | {saved["sign"]}
