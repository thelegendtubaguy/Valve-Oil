#!/usr/bin/env python3
"""Check Moonruster in place of QIDI's Moonraker on a stand-in printer: systemd, QIDI's Moonraker from its firmware
package with Valve Oil's changes, and the program and launcher `moonruster.sh` installs, in an arm64 container of the
printers' Debian and Python. Klipper is a stand-in on its socket.

Each server writes a print's history, settings, and QIDI's record of a print for a power loss, and the other reads and
changes them, on the one database. Moonruster is then stopped from answering and killed, and has to give way to QIDI's
Moonraker by itself. It also checks Moonruster's memory against the limit the launcher gives it, and that the license
notices are for the pinned source (scripts/rust_licenses.py).

Needs Docker, and takes four minutes once Moonruster (scripts/build_moonruster.py) and the image are built, most of it
waiting for systemd's watchdog.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import pwd
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import time
import zipfile
from io import BytesIO
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.printer_python import BASE_IMAGE  # noqa: E402

HOME = Path("/home/qidi")
DATA = HOME / "printer_data"
NOTE = DATA / ".vo_moonruster.json"
DROPIN = Path("/etc/systemd/system/moonraker.service.d/vo-moonruster.conf")
COPY = DATA / ".vo_moonruster_database.db"
CONFIG = "/server/database/config/"
RECORD = {"file_position": "9000", "current_layer": "5", "gcode_position": "[1,2.5,3,4]", "exclude_objects": '["A"]'}
ARCHIVE = "http://archive.debian.org"
DOCKERFILE = f"""FROM {BASE_IMAGE}
RUN printf 'deb {ARCHIVE}/debian bullseye main\\ndeb {ARCHIVE}/debian-security bullseye-security main\\n' \\
      > /etc/apt/sources.list && rm -f /etc/apt/sources.list.d/* \\
    && apt-get -o Acquire::Check-Valid-Until=false update -qq \\
    && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \\
      dbus gcc libc6-dev libsodium23 procps python3 sudo systemd >/dev/null
RUN useradd --create-home --shell /bin/bash --groups sudo qidi && echo qidi:qiditech | chpasswd
RUN python -m venv {HOME}/moonraker-env && {HOME}/moonraker-env/bin/pip install --no-cache-dir -q --prefer-binary \\
      tornado==6.3.3 pillow==9.5.0 distro==1.9.0 jinja2==3.1.4 msgspec==0.18.6 uvloop==0.19.0 aiohttp==3.9.5 \\
      websockets==12.0 pyserial==3.5 pyserial-asyncio==0.6 importlib_metadata==6.7.0 lmdb==1.4.1 zeroconf==0.131.0 \\
      ldap3==2.9.1 'streaming-form-data>=1.11,<2' inotify-simple==1.3.5 libnacl==2.1.0 paho-mqtt==1.6.1 \\
      python-periphery==2.4.1 dbus-next==0.2.3 preprocess-cancellation==0.2.1
"""
# As QIDI's unit is, with Valve Oil's RemainAfterExit=no.
UNIT = f"""[Service]
Type=simple
User=qidi
WorkingDirectory={HOME}/moonraker
Environment="MOONRAKER_ARGS={HOME}/moonraker/moonraker/moonraker.py -d {DATA}"
ExecStart={HOME}/moonraker-env/bin/python $MOONRAKER_ARGS
Restart=always
RestartSec=10
"""
MOONRAKER_CONF = f"""[server]
host: 0.0.0.0
port: 7125
klippy_uds_address: {DATA}/comms/klippy.sock
[machine]
provider: none
[authorization]
trusted_clients:
    127.0.0.0/8
[history]
[octoprint_compat]
"""


def qidi_moonraker() -> Path:
    """QIDI's Moonraker from the Max 4 firmware package, which QIDI's published configuration doesn't have."""
    from scripts.check_firmware import CACHE, THR_MANIFEST, stock_archive
    from scripts.usb_drive_image import read_deb

    archive = stock_archive(json.loads(THR_MANIFEST.read_text(encoding="utf-8")))
    folder = CACHE / f"moonraker-{archive.name[:16]}"
    if not folder.is_dir():
        with zipfile.ZipFile(archive) as package:
            name = next(name for name in package.namelist() if "_SOC_" in name)
            members = read_deb(package.read(name))
        partial = folder.with_name(folder.name + ".part")
        shutil.rmtree(partial, ignore_errors=True)
        data = next(data for name, data in members.items() if name.startswith("data.tar"))
        with tarfile.open(fileobj=BytesIO(data)) as files:
            for member in files:
                path = Path(member.name)
                if member.isfile() and path.is_relative_to("home/qidi/moonraker/moonraker"):
                    member.name = str(path.relative_to("home/qidi/moonraker"))
                    files.extract(member, partial)
        partial.replace(folder)
    return folder


def outside() -> int:
    from scripts import build_moonruster

    program = build_moonruster.build()
    subprocess.run([sys.executable, str(REPO_ROOT / "scripts/rust_licenses.py"), "--program", "moonruster", "--check"],
                   check=True)
    tag = f"valve-oil/moonruster-check:{hashlib.sha256(DOCKERFILE.encode()).hexdigest()[:16]}"
    if subprocess.run(["docker", "image", "inspect", tag], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
        subprocess.run(["docker", "build", "--quiet", "--platform", "linux/arm64", "--tag", tag, "-"],
                       input=DOCKERFILE.encode(), check=True)
    # systemd needs its own cgroups, which it may write.
    container = subprocess.run(
        ["docker", "run", "--detach", "--rm", "--platform", "linux/arm64", "--privileged", "--cgroupns", "private",
         "--network", "none", "--tmpfs", "/run", "--tmpfs", "/tmp:exec",
         "-v", f"{REPO_ROOT}:/repo:ro", "-v", f"{program}:/moonruster:ro", "-v", f"{qidi_moonraker()}:/qidi:ro",
         tag, "/lib/systemd/systemd"], check=True, stdout=subprocess.PIPE, text=True).stdout.strip()
    try:
        return subprocess.run(["docker", "exec", container, "/usr/local/bin/python3", "-B",
                               "/repo/scripts/check_moonruster.py", "--inside"], check=False).returncode
    finally:
        subprocess.run(["docker", "kill", container], stdout=subprocess.DEVNULL, check=False)


# ---- In the container ----

class Klipper:
    """Klipper's API socket, on a printer that is ready and has a print when print_stats says so."""

    def __init__(self) -> None:
        self.objects = {
            "webhooks": {"state": "ready", "state_message": "Printer is ready"},
            "print_stats": {"filename": "", "total_duration": 0.0, "print_duration": 0.0, "filament_used": 0.0,
                            "state": "standby", "message": "", "info": {"total_layer": None, "current_layer": None}},
            "virtual_sdcard": {"file_path": None, "progress": 0.0, "is_active": False, "file_position": 0},
            "idle_timeout": {"state": "Idle", "printing_time": 0.0}, "pause_resume": {"is_paused": False}}
        self.clients: list[socket.socket] = []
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
        method, asked = request["method"], request.get("params", {}).get("objects", {})
        if method == "info":
            return {"state": "ready", "state_message": "Printer is ready", "software_version": "x", "hostname": "h",
                    "klipper_path": "/tmp", "python_path": "/tmp/p", "log_file": "/tmp/k.log", "config_file": "/tmp/p.cfg"}
        if method == "list_endpoints":
            return {"endpoints": ["info", "gcode/script", "gcode/help", "objects/list", "objects/query",
                                  "objects/subscribe", "register_remote_method", "query_endstops/status"]}
        if method == "objects/list":
            return {"objects": sorted(self.objects)}
        if method in ("objects/query", "objects/subscribe"):
            return {"eventtime": time.monotonic(), "status": {name: self.objects[name] for name in asked
                                                              if name in self.objects}}
        return "ok" if method == "gcode/script" else {}

    def print(self, state: str, **changes) -> None:
        self.objects["print_stats"].update(state=state, **changes)
        for client in list(self.clients):
            self.send(client, {"method": "process_status_update", "params": {
                "eventtime": time.monotonic(), "status": {"print_stats": {"state": state, **changes}}}})
        time.sleep(1)


def request(method: str, path: str, body: dict | None = None) -> dict:
    connection = http.client.HTTPConnection("127.0.0.1", 7125, timeout=30)
    try:
        connection.request(method, path, None if body is None else json.dumps(body),
                           {"Content-Type": "application/json"})
        response = connection.getresponse()
        answer = response.read()
        assert response.status == 200, f"{method} {path} answered {response.status}: {answer[:500]!r}"
        return json.loads(answer)
    finally:
        connection.close()


def until(what: str, condition, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if condition():
                return
        except (OSError, AssertionError, http.client.HTTPException):
            pass
        time.sleep(0.2)
    raise AssertionError(f"{what} didn't happen within {seconds:.0f} s\n{journal()}")


def journal() -> str:
    logged = subprocess.run(["journalctl", "--no-pager", "-n", "60", "-u", "moonraker.service"], capture_output=True, text=True, check=False).stdout
    log = DATA / "logs/moonraker.log"
    return logged + (log.read_text(errors="replace")[-4000:] if log.exists() else "")


def running() -> tuple[str, int]:
    """Which server moonraker.service runs, and its process."""
    pid = int(subprocess.run(["systemctl", "show", "-p", "MainPID", "--value", "moonraker.service"], check=True,
                             capture_output=True, text=True).stdout)
    program = os.readlink(f"/proc/{pid}/exe") if pid else ""
    return "moonruster" if program.endswith("/moonruster") else "qidi" if "python" in program else "", pid


def serves(server: str) -> bool:
    return running()[0] == server and request("GET", "/server/info")["result"]["klippy_state"] == "ready"


def moonruster(action: str) -> str:
    done = subprocess.run(["runuser", "-u", "qidi", "--", str(HOME / "valve-oil/moonruster.sh"), action],
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False)
    print(done.stdout, end="", flush=True)
    assert done.returncode == 0 and "isn't running" not in done.stdout, journal()
    return done.stdout


def history() -> list[tuple]:
    jobs = request("GET", "/server/history/list?order=asc")["result"]["jobs"]
    return [(job["filename"], job["status"], job["total_duration"]) for job in jobs]


def setting(section: str, key: str) -> object:
    return request("POST", CONFIG + "select", {"section": section, "key": key})["result"]["result"][f"{section}.{key}"]


class Check:
    def __init__(self) -> None:
        self.klipper = Klipper()
        self.prints: list[tuple] = []

    def write(self, server: str) -> None:
        """A finished print, two settings, and the record of a print the power ended, by this server."""
        until(f"{server} serving", lambda: serves(server), 60)
        name = f"{len(self.prints)} by {server}.gcode"
        self.klipper.print("printing", filename=name, total_duration=1.0)
        self.klipper.print("complete", total_duration=9.0)
        self.klipper.print("standby", filename="")
        self.prints.append((name, "completed", 9.0))
        request("POST", CONFIG + "update", {"section": "check", "key": "last", "value": name})
        request("POST", "/server/database/item", {"namespace": "check", "key": "last", "value": {"name": name}})
        request("POST", CONFIG + "update_batch", {"items": [
            {"section": "print_state", "key": key, "value": value} for key, value in RECORD.items()]})
        self.read(server)

    def read(self, server: str) -> None:
        """Everything the servers before this one wrote."""
        until(f"{server} serving", lambda: serves(server), 60)
        assert history() == self.prints, (history(), self.prints)
        last = self.prints[-1][0]
        assert setting("check", "last") == last, setting("check", "last")
        record = {key: setting("print_state", key) for key in RECORD}
        assert record == RECORD, record
        item = request("GET", "/server/database/item?namespace=check&key=last")["result"]["value"]
        assert item == {"name": last}, item
        print(f"{server} has {len(self.prints)} prints, the settings, and the power-loss record", flush=True)

    def run(self) -> None:
        self.write("qidi")
        assert "Moonruster is off" in moonruster("status")
        moonruster("on")
        self.read("moonruster")
        assert "is on and runs" in moonruster("status")
        # A power loss ends the server, and the record is still there at the next start.
        self.write("moonruster")
        moonruster("off")
        self.read("qidi")
        assert not DROPIN.exists() and not NOTE.exists() and COPY.exists()
        self.write("qidi")
        moonruster("on")
        self.write("moonruster")
        self.memory()
        self.gives_way()
        self.write("qidi")
        moonruster("on")
        self.read("moonruster")
        moonruster("off")
        self.read("qidi")

    def memory(self) -> None:
        _, pid = running()
        limits = Path(f"/proc/{pid}/limits").read_text()
        limit = int(next(line for line in limits.splitlines() if line.startswith("Max data size")).split()[3])
        status = dict(line.split(":", 1) for line in Path(f"/proc/{pid}/status").read_text().splitlines())
        used = int(status["VmData"].split()[0]) * 1024
        print(f"Moonruster's data is {used >> 20} of {limit >> 20} MB, and {status['VmRSS'].strip()} is in memory", flush=True)
        assert used * 2 < limit, (used, limit)

    def gives_way(self) -> None:
        """Moonruster hangs, which only the watchdog ends, and is killed at its next start."""
        until("a minute of answers", lambda: json.loads(NOTE.read_text())["starts"] == 0, 90)
        _, pid = running()
        os.kill(pid, 19)  # SIGSTOP
        stopped = time.monotonic()
        until("the watchdog", lambda: running()[1] != pid and serves("moonruster"), 120)
        print(f"systemd ended a Moonruster that hung, and it answered again after {time.monotonic() - stopped:.0f} s")
        for _ in range(3):
            server, pid = running()
            if server == "qidi":
                break
            os.kill(pid, 9)
            until("the next start", lambda: running()[1] not in (0, pid) and serves(running()[0]), 60)
        assert running()[0] == "qidi", journal()
        assert "QIDI's Moonraker runs since" in moonruster("status")
        # It stays through a restart of the service.
        subprocess.run(["systemctl", "restart", "moonraker.service"], check=True)
        until("QIDI's Moonraker", lambda: serves("qidi"), 60)


def prepare() -> None:
    from installer.runtime import moonraker_file_manager, moonraker_fixes, moonraker_klippy_apis, moonraker_spoolman

    shutil.copytree("/qidi", HOME / "moonraker")
    components = HOME / "moonraker/moonraker/components"
    for name, patch in (("klippy_apis.py", moonraker_klippy_apis.patch_klippy_apis),
                        ("file_manager/file_manager.py", moonraker_file_manager.patch_file_manager),
                        ("spoolman.py", moonraker_spoolman.patch_spoolman)):
        path = components / name
        path.write_bytes(patch(path.read_bytes().decode()).encode())  # QIDI's line endings kept
    site = next((HOME / "moonraker-env/lib").glob("python3*/site-packages"))
    for payload in (moonraker_fixes.MODULE_PAYLOAD, moonraker_fixes.MQTT_PAYLOAD, moonraker_fixes.SPOOL_LIBRARY_PAYLOAD):
        shutil.copy(payload, site)
    (site / Path(moonraker_fixes.PATH_FILE).name).write_text(moonraker_fixes.PATH_CONTENT, encoding="utf-8")
    # The package as the bundle has it (scripts/build_installer_bundle.py).
    bundle = HOME / "valve-oil"
    shutil.copytree("/repo/installer", bundle / "installer", ignore=shutil.ignore_patterns("tests", "__pycache__", "usb"))
    shutil.copy("/repo/installer/release/moonruster.sh", bundle)
    (bundle / "installer/system/moonruster").mkdir(exist_ok=True)
    shutil.copy("/moonruster", bundle / "installer/system/moonruster/moonruster")
    for name in ("config", "gcodes", "logs", "comms", "database", "misc"):
        (DATA / name).mkdir(parents=True, exist_ok=True)
    (DATA / "config/moonraker.conf").write_text(MOONRAKER_CONF, encoding="utf-8")
    account = pwd.getpwnam("qidi")
    for folder in (HOME / "moonraker", bundle, DATA):
        for path in (folder, *folder.rglob("*")):
            os.chown(path, account.pw_uid, account.pw_gid)
    Path("/etc/systemd/system/moonraker.service").write_text(UNIT, encoding="utf-8")


def inside() -> int:
    prepare()
    check = Check()
    subprocess.run(["systemctl", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "start", "moonraker.service"], check=True)
    check.run()
    print("Moonruster and QIDI's Moonraker each took over from the other.")
    return 0


if __name__ == "__main__":
    raise SystemExit(inside() if sys.argv[1:] == ["--inside"] else outside())
