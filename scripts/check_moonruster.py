#!/usr/bin/env python3
"""Check Moonruster in place of QIDI's Moonraker on a stand-in printer: systemd, QIDI's Moonraker from its firmware
package with Valve Oil's changes, and the program and launcher `moonruster.sh` installs, in an arm64 container of the
printers' Debian and Python. Klipper is a stand-in on its socket.

Each server writes a print's history, settings, and QIDI's record of a print for a power loss, and the other reads and
changes them, on the one database, and reads no file again that the other has read. Each also has to give the printer's
clients the same answers (scripts/moonruster_clients.py). An install's last part turns Moonruster on by itself, keeps
QIDI's Moonraker where it has to, and puts it back when a program doesn't run. Moonruster is then stopped from answering
and killed, and has to give way to QIDI's Moonraker by itself. It also checks Moonruster's memory against the limit the launcher gives it, and that the license
notices are for the pinned source (scripts/rust_licenses.py).

Needs Docker, and takes about seven minutes once Moonruster (scripts/build_moonruster.py) and the image are built, most of it
waiting for systemd's watchdog.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import pwd
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import traceback
import zipfile
from io import BytesIO
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.printer_python import BASE_IMAGE  # noqa: E402

if sys.argv[1:] == ["--inside"]:
    from scripts import moonruster_clients  # noqa: E402 - only the container has what it needs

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
      dbus ffmpeg gcc iproute2 libc6-dev libsodium23 nginx-light procps python3 sudo systemd wget >/dev/null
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
# Valve Oil gives Moonraker some of the CPUs (vo-priority.conf), and a server mustn't count only those.
CPUS = "[Service]\nCPUAffinity=0\n"
NGINX = """map $http_upgrade $connection_upgrade { default upgrade; '' close; }
upstream apiserver { ip_hash; server 127.0.0.1:7125; }
upstream mjpgstreamer1 { ip_hash; server 127.0.0.1:8080; }
""" + "".join(f"upstream mjpgstreamer{number} {{ server 127.0.0.1:{8078 + number}; }}\n" for number in (2, 3, 4))
SERVICE = "[Service]\nExecStart=/bin/sleep infinity\n"
# What an install does about Moonraker (installer/runtime/runner.py), once "changed" its files.
INSTALL = """
import os, sys
from pathlib import Path
from installer.runtime import moonruster, sudo, system_optimizations
from installer.runtime.cli import resolve_runtime_paths
from installer.runtime.reporter import PlainReporter
environ, reporter = dict(os.environ), PlainReporter(sys.stdout)
paths = resolve_runtime_paths(bundle_root=Path.cwd(), environ=environ)
if "changed" in sys.argv:
    system_optimizations._ServiceRestarts(
        paths=paths, root=Path("/"), run=moonruster.subprocess.run, urlopen=moonruster.urllib.request.urlopen,
        sudo_password=sudo.PUBLIC_DEFAULT_SUDO_PASSWORD)._restart_moonraker(required=True)
moonruster.settle(paths=paths, reporter=reporter, environ=environ)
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
        return subprocess.run(["docker", "exec", container, f"{HOME}/moonraker-env/bin/python", "-B",
                               "/repo/scripts/check_moonruster.py", "--inside"], check=False, timeout=1200).returncode
    finally:
        subprocess.run(["docker", "kill", container], stdout=subprocess.DEVNULL, check=False)


# ---- In the container ----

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
    assert done.returncode == 0 and "doesn't answer" not in done.stdout, journal()
    return done.stdout


def install(what: str, *arguments: str) -> str:
    """An install's part, as the printer's user. Prints how long it took, and how long nothing answered."""
    answered, gap, done = time.monotonic(), 0.0, False

    def watch() -> None:
        nonlocal answered, gap
        while not done:
            try:
                request("GET", "/server/info")
                gap, answered = max(gap, time.monotonic() - answered), time.monotonic()
            except (OSError, AssertionError, http.client.HTTPException):
                pass
            time.sleep(0.02)

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    started = time.monotonic()
    said = subprocess.run(["runuser", "-u", "qidi", "--", f"{HOME}/moonraker-env/bin/python", "-c", INSTALL, *arguments],
                          cwd=HOME / "valve-oil", stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, check=False)
    took, done = time.monotonic() - started, True
    watcher.join()
    print(f"{said.stdout}an install with {what} took {took:.1f} s more, and nothing answered for {gap:.1f} s", flush=True)
    assert said.returncode == 0, journal()
    return said.stdout


def history() -> list[tuple]:
    jobs = request("GET", "/server/history/list?order=asc")["result"]["jobs"]
    return [(job["filename"], job["status"], job["total_duration"]) for job in jobs]


def read_files() -> dict[str, str]:
    """Each file whose metadata is known, with the id its last reading gave it."""
    files = request("GET", "/server/files/directory?path=gcodes&extended=true")["result"]["files"]
    return {file["filename"]: file["uuid"] for file in files if "uuid" in file}


def setting(section: str, key: str) -> object:
    return request("POST", CONFIG + "select", {"section": section, "key": key})["result"]["result"][f"{section}.{key}"]


class Check:
    def __init__(self) -> None:
        self.klipper = moonruster_clients.stand_ins()
        self.prints: list[tuple] = []
        self.seen: dict[str, str] = {}

    def write(self, server: str) -> None:
        """A finished print, two settings, and the record of a print the power ended, by this server."""
        until(f"{server} serving", lambda: serves(server), 60)
        name = f"{len(self.prints)} by {server}.gcode"
        for file, data in ((name, b"G28\n"), (f"{name}.3mf", moonruster_clients.sliced())):
            moonruster_clients.upload(file, data)
        until("metadata", lambda: read_files() != {} and f"{name}.3mf" in read_files(), 30)
        self.seen.update({file: ident for file, ident in read_files().items() if file not in self.seen})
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
        time.sleep(2)  # it goes over its files once it has started
        assert read_files() == self.seen, "read again: " + str(sorted(read_files().items() ^ self.seen.items()))
        print(f"{server} has {len(self.prints)} prints, the settings, the power-loss record, and what it knows of files", flush=True)

    def run(self) -> None:
        answers = self.clients("qidi")  # its prints end the record of one the power ended
        self.write("qidi")
        assert "Moonruster is off" in moonruster("status")
        install("nothing installed before")
        self.read("moonruster")
        _, pid = running()
        install("the same release")
        assert running() == ("moonruster", pid)
        install("changes to QIDI's Moonraker", "changed")
        self.read("moonruster")
        assert "is on and runs" in moonruster("status")
        self.write("moonruster")
        moonruster("off")
        self.read("qidi")
        assert not DROPIN.exists() and not NOTE.exists() and COPY.exists()
        install("Moonruster turned off")
        self.write("qidi")
        moonruster("on")
        self.clients("moonruster", answers)
        self.write("moonruster")
        self.memory()
        self.installs()
        self.gives_way()
        self.write("qidi")
        moonruster("on")
        self.read("moonruster")
        moonruster("off")
        self.read("qidi")

    def installs(self) -> None:
        """Installs that have to keep QIDI's Moonraker, and one after each that may run Moonruster again."""
        conf = DATA / "config/moonraker.conf"
        text = conf.read_text()
        conf.write_text(text + "\n[notifier phone]\nurl: tgram://1/2\n")
        assert "can't use [notifier phone]" in install("a section added")
        self.read("qidi")
        conf.write_text(text)
        install("the section gone")
        self.read("moonruster")
        program = HOME / "valve-oil/installer/system/moonruster/moonruster"
        for what, does in (("a program that stops at once", "exit 1"), ("a program that never answers", "exec sleep 600")):
            program.write_text(f'#!/bin/sh\n[ "$1" = --unsupported ] && exit 0\n{does}\n')
            assert "so QIDI's Moonraker runs" in install(what)
            self.read("qidi")
            assert not DROPIN.exists() and "runs since" in moonruster("status")
            assert install("that program again").strip() == ""
        shutil.copy("/moonruster", program)
        install("a program that runs again")
        self.read("moonruster")

    def clients(self, server: str, expected: dict | None = None) -> dict:
        """What the printer's clients get from this server, and whether it's `expected`."""
        until(f"{server} serving", lambda: serves(server), 60)
        answers = moonruster_clients.answers(self.klipper)
        different = [what for what in answers if expected and answers[what] != expected[what]]
        for what in different:
            print(f"DIFFERENT {what}\n  QIDI's: {json.dumps(expected[what])[:1500]}\n  Moonruster: {json.dumps(answers[what])[:1500]}")
        assert not different
        print(f"{server} answered the printer's clients in {len(answers)} ways", flush=True)
        return answers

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
    from installer.runtime import (moonraker_file_manager, moonraker_fixes, moonraker_klippy_apis, moonraker_spoolman,
                                   moonraker_used_extruders)
    from installer.runtime.system_optimizations import _patched_moonraker_metadata_text

    shutil.copytree("/qidi", HOME / "moonraker")
    components = HOME / "moonraker/moonraker/components"
    for name, patch in (("klippy_apis.py", moonraker_klippy_apis.patch_klippy_apis),
                        ("file_manager/file_manager.py", moonraker_file_manager.patch_file_manager),
                        ("file_manager/metadata.py", lambda text: moonraker_used_extruders.patch_used_extruders(
                            _patched_moonraker_metadata_text(text))),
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
    shutil.copy("/repo/config/moonraker.conf", DATA / "config")
    account = pwd.getpwnam("qidi")
    for folder in (HOME / "moonraker", bundle, DATA):
        for path in (folder, *folder.rglob("*")):
            os.chown(path, account.pw_uid, account.pw_gid)
    units = Path("/etc/systemd/system")
    (units / "moonraker.service.d").mkdir()
    for name, content in (("moonraker.service", UNIT), ("moonraker.service.d/vo-priority.conf", CPUS),
                          ("klipper.service", SERVICE)):
        (units / name).write_text(content, encoding="utf-8")
    Path("/etc/nginx/conf.d/qidi.conf").write_text(NGINX, encoding="utf-8")
    shutil.copy("/repo/installer/tests/fixtures/nginx_fluidd_site.conf", "/etc/nginx/sites-enabled/default")
    for address in (moonruster_clients.PRINTER, moonruster_clients.NEAR, moonruster_clients.FAR):
        subprocess.run(["ip", "address", "add", f"{address}/32", "dev", "lo"], check=True)


def inside() -> int:
    prepare()
    check = Check()
    subprocess.run(["systemctl", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "restart", "dbus.service", "nginx.service", "klipper.service", "moonraker.service"],
                   check=True)
    check.run()
    print("Moonruster and QIDI's Moonraker each took over from the other.")
    return 0


if __name__ == "__main__":
    if sys.argv[1:] != ["--inside"]:
        raise SystemExit(outside())
    code = 1
    try:
        code = inside()
    except Exception:  # noqa: BLE001 - said, and then ended with the stand-ins' threads
        traceback.print_exc()
    sys.stdout.flush()
    os._exit(code)
