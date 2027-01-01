# vo:moonraker-launcher
"""Starts Moonruster or QIDI's Moonraker for moonraker.service.

An install or update, or `moonruster.sh on`, puts this beside the program in a folder of /usr/local/lib/vo-moonruster,
with the drop-in moonraker.service.d/vo-moonruster.conf that runs it (installer/runtime/moonruster.py):

  start <sha256> <QIDI's command>   ExecStart=, which becomes one of the two servers, so they never run together
  stopped                           ExecStopPost=, which counts the crashes

QIDI's Moonraker starts, as QIDI's unit starts it, when the program is missing or isn't the one with that hash, when
the note can't be read or written, after STARTS starts in a row that didn't answer for STEADY_SECONDS, and after CRASHES
crashes in an hour. It then stays until `moonruster.sh on` runs again or an update brings another program. It also
starts while an install restarts Moonraker to see that QIDI's runs with its changes. The note,
printer_data/.vo_moonruster.json, holds the counts, which server started last, and when and why it went back. A start
in a boot that ended without a stop, once Moonruster had answered, was ended by the power and doesn't count.

Moonruster gets systemd's watchdog, which ends it when it stops answering, and a limit on its memory, which MemoryMax=
can't give it as the printers' kernels have no memory cgroups. QIDI's Moonraker gets neither.
"""
import hashlib
import http.client
import json
import os
import resource
import socket
import sys
import time

NOTE = "/home/qidi/printer_data/.vo_moonruster.json"
BOOT_ID = "/proc/sys/kernel/random/boot_id"
PROGRAM = os.path.join(os.path.dirname(os.path.abspath(__file__)), "moonruster")
ADDRESS = ("127.0.0.1", 7125)
STARTS, STEADY_SECONDS, POLL_SECONDS = 2, 60, 5
CRASHES, CRASH_SECONDS = 3, 3600
WATCHDOG_SECONDS = 60
MEMORY_BYTES = 256 * 1024 * 1024
# Shown to operators as they are.
REASONS = {
    "note": "Valve Oil's record of its starts couldn't be read or written.",
    "program": "The Moonruster program is missing or damaged.",
    "exec": "The Moonruster program couldn't be started.",
    "starts": "Moonruster started twice without answering for a minute.",
    "crashes": "Moonruster stopped by itself three times within an hour.",
    "install": "Moonruster didn't start, or didn't connect to Klipper, when it was turned on.",
}


def new_note(sha256, before=None):
    """The note for a program, after the note `before` of the program it replaces.

    "accepted" are the sections of moonraker.conf the operator turned Moonruster on without, and "failed" how many
    programs in a row QIDI's Moonraker took over from. The installer reads both."""
    before = before or {}
    note = {"program": sha256, "running": None, "starts": 0, "answered": False, "crashes": [], "fell_back": None,
            "accepted": before.get("accepted", []), "failed": before.get("failed", 0) if before.get("fell_back") else 0}
    if before.get("only_qidi"):
        note["only_qidi"] = True
    return note


def read_note():
    with open(NOTE, encoding="utf-8") as handle:
        note = json.load(handle)
    if not (isinstance(note, dict) and {"program", "running", "starts", "answered", "crashes", "fell_back"} <= set(note)
            and type(note["starts"]) is int
            and isinstance(note["crashes"], list) and all(type(at) in (int, float) for at in note["crashes"])):
        raise ValueError("not a note")
    return note


def write_note(note):
    temporary = NOTE + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(note, handle, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, NOTE)


def recent(crashes, now):
    return [at for at in crashes if abs(now - at) < CRASH_SECONDS]


def is_program(sha256):
    digest = hashlib.sha256()
    try:
        with open(PROGRAM, "rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
    except OSError:
        return False
    return digest.hexdigest() == sha256


def boot_id():
    try:
        with open(BOOT_ID, encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return None


def fall_back(note, reason, now):
    note["fell_back"] = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)), "reason": REASONS[reason]}
    note["failed"] = note.get("failed", 0) + 1


def choose(sha256, now):
    """The note for this start, written, with the server to run in "running"."""
    try:
        note = read_note()
    except (OSError, ValueError):
        note = new_note(sha256)
        fall_back(note, "note", now)
    if note["program"] != sha256:
        note = new_note(sha256, note)  # an update brought another program
    boot = boot_id()
    if note["answered"] and note["running"] == "moonruster" and note.get("boot") != boot:
        note["starts"] = max(0, note["starts"] - 1)
    note.update(running="qidi", answered=False, boot=boot, crashes=recent(note["crashes"], now))
    if note["fell_back"] or note.get("only_qidi"):
        pass
    elif not is_program(sha256):
        fall_back(note, "program", now)
    elif note["starts"] >= STARTS:
        fall_back(note, "starts", now)
    elif len(note["crashes"]) >= CRASHES:
        fall_back(note, "crashes", now)
    else:
        note.update(running="moonruster", starts=note["starts"] + 1)
    try:
        write_note(note)
    except OSError:
        if note["running"] == "moonruster":
            note["running"] = "qidi"
            fall_back(note, "note", now)
    return note


def answers():
    connection = http.client.HTTPConnection(*ADDRESS, timeout=POLL_SECONDS)
    try:
        connection.request("GET", "/server/info")
        return connection.getresponse().status < 500  # it may ask for a login
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def watch(clock=time.monotonic, sleep=time.sleep):
    """Note Moonruster's first answer, and forget the starts before it once it has answered for STEADY_SECONDS."""
    since = None
    while True:
        if not answers():
            since = None
        else:
            since = clock() if since is None else since
            note = read_note()
            if note["running"] != "moonruster":
                return
            steady = clock() - since >= STEADY_SECONDS
            if steady or not note["answered"]:
                write_note(dict(note, answered=True, starts=0 if steady else note["starts"]))
            if steady:
                return
        sleep(POLL_SECONDS)


def watch_apart():
    """watch() in a process of its own, which the service ends with the server, as this one becomes the server."""
    child = os.fork()
    if child:
        os.waitpid(child, 0)
        return
    try:
        if os.fork() == 0:
            os.nice(10)
            watch()
    finally:
        os._exit(0)


def set_watchdog(seconds):
    """systemd's watchdog for this process, whichever program it becomes. 0 turns it off."""
    usec = str(seconds * 1000000)
    if "NOTIFY_SOCKET" in os.environ:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as notify:
            notify.sendto(b"WATCHDOG_USEC=" + usec.encode(), os.environ["NOTIFY_SOCKET"])
    return {"WATCHDOG_USEC": usec}


def limit_memory(most):
    # The soft limit only: Moonruster lifts it for ffmpeg.
    resource.setrlimit(resource.RLIMIT_DATA, (most, resource.getrlimit(resource.RLIMIT_DATA)[1]))


def start(sha256, command, execve=os.execve):
    unlimited = resource.getrlimit(resource.RLIMIT_DATA)[0]
    try:
        note = choose(sha256, time.time())
        if note["running"] == "moonruster":
            try:
                watch_apart()
                limit_memory(MEMORY_BYTES)
                execve(PROGRAM, [PROGRAM, *command[1:]], dict(os.environ, **set_watchdog(WATCHDOG_SECONDS)))
            except OSError:
                limit_memory(unlimited)
                set_watchdog(0)
                note["running"] = "qidi"
                fall_back(note, "exec", time.time())
                write_note(note)
        if note["fell_back"]:
            sys.stderr.write("QIDI's Moonraker starts in place of Moonruster. %s\n" % note["fell_back"]["reason"])
    except Exception as error:  # noqa: BLE001 - whatever happens, a Moonraker starts
        sys.stderr.write("QIDI's Moonraker starts. The launcher failed with %r\n" % error)
    execve(command[0], command, {name: value for name, value in os.environ.items() if name != "NOTIFY_SOCKET"})


def stopped(result, now):
    """Count a crash. A stop that was asked for doesn't count, nor does its start once Moonruster had answered."""
    note = read_note()
    if note["running"] != "moonruster":
        return
    if result != "success":
        note["crashes"] = recent(note["crashes"], now) + [now]
    elif note["answered"]:
        note.update(starts=max(0, note["starts"] - 1), answered=False)
    write_note(note)


if __name__ == "__main__":
    if sys.argv[1] == "start":
        start(sys.argv[2], sys.argv[3:])
    else:
        stopped(os.environ.get("SERVICE_RESULT"), time.time())
