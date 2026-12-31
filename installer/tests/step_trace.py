"""Batch-mode runs of Klipper that can be compared exactly: every message to the boards in a fixed order, the exit code,
and the log.

Batch mode's own output (`klippy.py -o`) is written by the serial queue's thread against the host's clock, so how the
queues interleave differs between two runs, and its end can be missing when Klippy exits. Here a test copy of the tree
records each message with its clocks as Klipper hands it to the queue (fixtures/step_trace/trace.c), which depends on
neither. After a homing or probing move it does, since batch mode takes the print time there from the host's clock. The
library that ships has no trace. The idea and the rules for comparing are Kaliru's
(https://github.com/Rusti3D/kaliru, tools/refdiff.py).

To compare two trees on the same G-code, on Linux with gcc, cffi and greenlet:
  python3 -m installer.tests.step_trace <klippy A> <klippy B> --config printer.cfg --dict mcu.dict --gcode test.gcode
A config with a heater needs QIDI's compiled modules (--extra), which load under Python 3.9 on arm64."""
from __future__ import annotations

import argparse
import difflib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from itertools import zip_longest
from pathlib import Path
from typing import NamedTuple

from installer.tests.helpers import FIXTURES_ROOT, REPO_ROOT

SEND_BATCH = "// Add a batch of messages to the given command_queue\n"
SENT = "    if (! len)\n        return;\n    qm = list_first_entry(msgs, struct queue_message, node);\n"
# What differs in the log of two equal runs: times, addresses, the host's statistics and slow moments, and the
# copy's first build.
MASKS = [(re.compile(pattern, re.M), text) for pattern, text in (
    (r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d - ", ""),
    (r"^(Start printer at|Linux system has run) .*$", r"\1 <time>"),
    (r"\b\d{10}\.\d+\b", "<time>"),
    (r"\b0x[0-9a-f]{6,}\b", "<address>"),
    (r"^(Stats \d+\.\d+: .*|Building C code module .*)$", "<host>"),
    (r"^Reactor \d+\.\d+ busy for .*(\n- .*)*$", "<host>"),
)]


class Run(NamedTuple):
    trace: list         # one line for each message, see trace.c
    code: int
    log: str
    stderr: str


def copy_tree(klippy: Path, root: Path) -> None:
    """A test copy of a klippy folder with the trace, whose C helper builds on its first run."""
    shutil.copytree(klippy, root / "klippy", ignore=shutil.ignore_patterns("c_helper.so", "__pycache__"))
    # klippy.py imports QIDI's compiled box_detect and pyudev, which batch mode doesn't use
    (root / "klippy/extras/box_detect.py").write_text("")
    (root / "klippy/pyudev.py").write_text("")
    path = root / "klippy/chelper/serialqueue.c"
    source = path.read_text()
    if source.count(SEND_BATCH) != 1 or source.count(SENT) != 1:
        raise AssertionError("serialqueue_send_batch changed, so step_trace.py can't add its trace")
    trace = (FIXTURES_ROOT / "step_trace/trace.c").read_text()
    path.write_text(source.replace(SEND_BATCH, trace + SEND_BATCH)
                    .replace(SENT, "    vo_trace_batch(sq, cq, msgs);\n" + SENT))


def run(root: Path, gcode: str) -> Run:
    """Run G-code through the copy in `root` with its printer.cfg and mcu.dict."""
    files = {name: root / f"run.{name}" for name in ("gcode", "trace", "log")}
    for path in files.values():
        path.unlink(missing_ok=True)
    files["gcode"].write_text(gcode)
    result = subprocess.run([sys.executable, "klippy/klippy.py", "printer.cfg", "-i", files["gcode"].name,
                             "-o", os.devnull, "-d", "mcu.dict", "-l", str(files["log"])], cwd=root, text=True,
                            capture_output=True, timeout=3600, env={**os.environ, "VO_STEP_TRACE": str(files["trace"])})
    trace, log = (files[name].read_text() if files[name].exists() else "" for name in ("trace", "log"))
    return Run(trace.splitlines(), result.returncode, log.replace(str(root), "<root>"), result.stderr)


def commands(trace: list, dictionary: bytes) -> str:
    """The trace's messages as parsedump.py writes them, a command a line."""
    sys.path.insert(0, str(REPO_ROOT / "klipper/klippy"))
    try:
        import msgproto
    finally:
        sys.path.pop(0)
    parser = msgproto.MessageParser()
    parser.process_identify(dictionary, decompress=False)
    around = bytes(msgproto.MESSAGE_HEADER_SIZE), bytes(msgproto.MESSAGE_TRAILER_SIZE)
    return "\n".join(line for message in trace
                     for line in parser.dump(bytes.fromhex(message.rsplit(" ", 1)[1]).join(around))[1:])


def masked(log: str) -> list:
    for pattern, text in MASKS:
        log = pattern.sub(text, log)
    return [line for line in log.splitlines() if line != "<host>"]


def differences(a: Run, b: Run) -> list:
    """What differs between two runs, nothing when they are the same. Runs that sent nothing prove nothing."""
    out = [] if a.trace and b.trace else ["a run sent no messages:\n" + "\n".join(a.log.splitlines()[-15:])]
    if a.code != b.code:
        out.append(f"exit code {a.code} against {b.code}")
    # Found in one pass, since difflib takes minutes on traces this long.
    first = next((i for i, (x, y) in enumerate(zip_longest(a.trace, b.trace)) if x != y), None)
    if first is not None:
        out.append(f"message {first} of {len(a.trace)} and {len(b.trace)}:\n" + "\n".join(
            f"{sign} {line}" for sign, side in (("-", a), ("+", b)) for line in side.trace[first:first + 3]))
    log = list(difflib.unified_diff(masked(a.log), masked(b.log), "a", "b", n=1, lineterm=""))
    if log:
        out.append("log:\n" + "\n".join(log[:40]))
    return out


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("trees", nargs=2, type=Path, metavar="KLIPPY")
    for name in ("config", "dict", "gcode"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    parser.add_argument("--extra", nargs="+", default=[], type=Path, help="Klipper modules both trees get")
    args = parser.parse_args(argv)
    runs = []
    for tree in args.trees:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            copy_tree(tree, root)
            shutil.copy(args.config, root / "printer.cfg")
            shutil.copy(args.dict, root / "mcu.dict")
            for extra in args.extra:
                shutil.copy(extra, root / "klippy/extras")
            runs.append(run(root, args.gcode.read_text()))
    found = differences(*runs)
    print("\n".join(found) or f"the same {len(runs[0].trace)} messages, exit code {runs[0].code} and log")
    return bool(found)


if __name__ == "__main__":
    raise SystemExit(main())
