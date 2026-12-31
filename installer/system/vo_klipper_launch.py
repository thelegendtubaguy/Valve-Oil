# vo:klipper-launcher
"""Starts Valve Oil's Klipper for klipper.service. Installed by Valve Oil as /usr/local/lib/vo_klipper_launch.py;
klipper.service.d/vo-klipper.conf runs it with the klippy-env Python and QIDI's $KLIPPER_ARGS instead of QIDI's own
command.

Every start runs Valve Oil's Klipper (/home/qidi/vo-klipper): QIDI's klippy.py in the arguments is replaced with the
tree's, and the tree's goes first when there is none. It never starts QIDI's Klipper, which runs again only once
uninstall has removed this drop-in. The tree carries its own copies of QIDI's compiled modules, so it starts after
QIDI's files change.

Each start is recorded in printer_data/.vo_klipper_status.json with VO_KLIPPER_LAUNCH_ID, which Valve Oil's Klipper
writes to printer_data/.vo_klipper_ready.json once ready, the starts in a row without that acknowledgement, and a
problem when the tree no longer matches what the installer put there:
  - the tree has no installer marker;
  - the marker wasn't made for the firmware ~/update/firmware_manifest.json names now;
  - QIDI's ~/klipper/klippy doesn't have the compiled modules the installer copied from it, or has others besides
    compiled copies of modules the tree has its own Python module for and the ones no printer uses, which Valve Oil's
    Klipper never imports;
  - a file the installer put in the tree changed, or c_helper.so isn't the newest file in its folder.
Valve Oil's Klipper turns a problem into a printer warning, and an install puts the tree back. An installer run reads
the unacknowledged starts to tell a Klipper that never became ready from one that may be printing.

Nothing in the record can stop the start: any error while checking or writing it is recorded as best it can be, and the
tree still starts.
"""
import json
import os
import stat
import sys
import time

DEFAULTS = {
    "python": "/home/qidi/klippy-env/bin/python",
    "qidi_klippy": "/home/qidi/klipper/klippy",
    "tree_root": "/home/qidi/vo-klipper",
    "printer_data": "/home/qidi/printer_data",
    "firmware_manifest": "/home/qidi/update/firmware_manifest.json",
}
MARKER = ".vo-klipper.json"
STATUS = ".vo_klipper_status.json"
READY = ".vo_klipper_ready.json"
LAUNCH_ENV = "VO_KLIPPER_LAUNCH_ID"
KLIPPY_PY = "klippy/klippy.py"
QIDI_CHELPER = "chelper/c_helper.so"

# Shown to operators as they are: what no longer matches what the installer put in place.
PROBLEMS = {
    "not_installed": "Valve Oil's Klipper files are missing.",
    "firmware_changed": "QIDI's firmware changed since Valve Oil's Klipper was installed.",
    "qidi_modules_changed": "QIDI's Klipper modules changed since Valve Oil's Klipper was installed.",
    "tree_changed": "Valve Oil's Klipper files changed since they were installed.",
    "error": "Valve Oil's launcher couldn't check Valve Oil's Klipper files.",
}


def _json(path):
    try:
        with open(path, encoding="utf-8") as handle:
            value = json.load(handle)
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _safe(relative):
    parts = relative.split("/") if isinstance(relative, str) else []
    return bool(parts) and not relative.startswith("/") and all(part not in ("", ".", "..") for part in parts)


def _same(path, record):
    """Whether the file is the one recorded: by size and time, or by content when its time changed."""
    try:
        status = os.lstat(path)
        if not stat.S_ISREG(status.st_mode) or status.st_size != record["size"]:
            return False
        if status.st_mtime_ns == record["mtime_ns"]:
            return True
        # Imported here: a file whose time is unchanged needs no hashing, and this runs at every Klipper start.
        import hashlib
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
        return digest.hexdigest() == record["sha256"]
    except (OSError, KeyError, TypeError):
        return False


def _module_name(relative):
    """A module's import path under klippy/, as installer/runtime/klipper_tree.module_name gives it."""
    directory, _, name = relative.rpartition("/")
    if name == "__init__.py":
        return directory
    stem = name.split(".", 1)[0]
    return directory + "/" + stem if directory else stem


def _qidi_modules_match(qidi_klippy, recorded, tree_files, unused):
    # The tree's own Python modules, checked against the marker by _tree_matches.
    own = {_module_name(relative[len("klippy/"):]) for relative in (tree_files if isinstance(tree_files, dict) else ())
           if relative.startswith("klippy/") and relative.endswith(".py")}
    own.update(unused if isinstance(unused, list) else ())
    recorded = recorded if isinstance(recorded, dict) else {}
    found = set()
    for directory, dirnames, filenames in os.walk(qidi_klippy):
        dirnames[:] = [name for name in dirnames if name != "__pycache__"]
        for name in filenames:
            relative = os.path.relpath(os.path.join(directory, name), qidi_klippy).replace(os.sep, "/")
            if not name.endswith(".so") or relative == QIDI_CHELPER:
                continue
            # Valve Oil's Klipper imports its own module of this name or none, never QIDI's compiled one.
            if relative not in recorded and _module_name(relative) in own:
                continue
            found.add(relative)
    return (bool(recorded) and found == set(recorded)
            and all(_safe(relative) and _same(os.path.join(qidi_klippy, relative), record)
                    for relative, record in recorded.items()))


def _tree_matches(root, files):
    if not isinstance(files, dict) or KLIPPY_PY not in files:
        return False
    if not all(_safe(relative) and _same(os.path.join(root, relative), record) for relative, record in files.items()):
        return False
    # Klipper rebuilds c_helper.so when anything beside it is newer, and the printers have no compiler.
    chelper = os.path.join(root, "klippy", "chelper")
    built = os.stat(os.path.join(chelper, "c_helper.so")).st_mtime
    return all(os.stat(os.path.join(chelper, name)).st_mtime <= built for name in os.listdir(chelper)
               if os.path.isfile(os.path.join(chelper, name)))


def _stamp(path):
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return None


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _marker(paths):
    marker = _json(os.path.join(paths["tree_root"], MARKER))
    return marker if marker is not None and marker.get("schema") == 1 else None


def _soc(paths):
    manifest = _json(paths["firmware_manifest"])
    soc = manifest.get("SOC") if manifest is not None else None
    return {"version": soc.get("version"), "file": soc.get("file")} if isinstance(soc, dict) else None


def problem(paths, marker, soc):
    """What no longer matches what the installer put in place, or None."""
    for code, failed in (
        ("not_installed", lambda: marker is None),
        ("firmware_changed", lambda: soc is None or marker.get("soc") != soc),
        ("qidi_modules_changed", lambda: not _qidi_modules_match(paths["qidi_klippy"], marker.get("qidi_modules"),
                                                                 marker.get("files"), marker.get("unused_modules"))),
        ("tree_changed", lambda: not _tree_matches(paths["tree_root"], marker.get("files"))),
    ):
        if failed():
            return code
    return None


def command(argv, paths):
    """Klipper's command line for Valve Oil's Klipper: QIDI's arguments with the tree's klippy.py in place of QIDI's."""
    tree_klippy = os.path.join(paths["tree_root"], KLIPPY_PY)
    arguments = list(argv)
    # QIDI's klipper.env names it under /home/qidi, and the Q2's through /home/mks, a link to /home/qidi.
    for index, argument in enumerate(arguments):
        if argument.endswith("/" + KLIPPY_PY):
            arguments[index] = tree_klippy
            break
    else:
        arguments.insert(0, tree_klippy)
    return [paths["python"], *arguments]


def record(paths, launch_id):
    """What printer_data/.vo_klipper_status.json holds for this start."""
    data = paths["printer_data"]
    entry = {"running": "valve_oil", "launch_id": launch_id, "attempts": 1, "basis": None, "problem": None,
             "problem_code": None, "firmware": None, "version": None, "started_at": _now()}
    try:
        marker = _marker(paths)
        soc = _soc(paths)
        entry.update(firmware=soc["version"] if soc else None, version=marker.get("klipper_version") if marker else None)
        # Starts in a row without Klipper's ready acknowledgement, counted afresh when the tree is installed again.
        basis = str(_stamp(os.path.join(paths["tree_root"], MARKER)))
        previous = _json(os.path.join(data, STATUS)) or {}
        ready = _json(os.path.join(data, READY)) or {}
        attempts = previous.get("attempts")
        attempts = attempts if previous.get("basis") == basis and isinstance(attempts, int) and attempts >= 0 else 0
        if previous.get("launch_id") and ready.get("launch_id") == previous["launch_id"]:
            attempts = 0
        entry.update(basis=basis, attempts=attempts + 1)
        entry["problem_code"] = problem(paths, marker, soc)
    except Exception:
        entry["problem_code"] = "error"
    if entry["problem_code"]:
        entry["problem"] = PROBLEMS[entry["problem_code"]]
    return entry


def _write_status(paths, entry):
    path = os.path.join(paths["printer_data"], STATUS)
    temporary = f"{path}.{os.getpid()}.tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(entry, handle, sort_keys=True)
        handle.write("\n")
    os.chmod(temporary, 0o644)
    os.replace(temporary, path)


def main(argv=None, paths=None, execve=os.execve):
    argv = list(sys.argv[1:] if argv is None else argv)
    paths = dict(DEFAULTS, **(paths or {}))
    launch_id = os.urandom(16).hex()
    try:
        _write_status(paths, record(paths, launch_id))
    except Exception:
        pass
    try:
        os.chdir(paths["tree_root"])
    except OSError:
        pass
    execve(paths["python"], command(argv, paths), dict(os.environ, **{LAUNCH_ENV: launch_id}))
    return 1


if __name__ == "__main__":
    sys.exit(main())
