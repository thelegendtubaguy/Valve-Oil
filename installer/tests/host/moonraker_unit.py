"""moonraker.service on a fake printer: what systemd starts and stops for the unit and Moonruster's drop-in on it.

The installed launcher (installer/system/vo_moonraker_launch.py) runs for real, but for the exec that ends it, and its
changes are recorded as any other change of an install is, so a crash check cuts inside it too."""
from __future__ import annotations

import contextlib
import io
import json
import time
import types
from pathlib import Path
from unittest import mock

from installer.runtime import moonruster

SERVICE = moonruster.SERVICE
STATE = Path("systemd") / f"{SERVICE}.json"
BOOT_ID = "proc/sys/kernel/random/boot_id"
NOTE = f"home/qidi/printer_data/{moonruster.NOTE}"


class Started(BaseException):
    """What an exec does: the launcher never returns."""


class CannotStart(Exception):
    """systemd can't start the unit."""


def launcher(root: Path, path: str) -> types.ModuleType:
    """The launcher installed at `path`, on this printer's files. This checkout's own goes by its name there, which a
    recorder gives as the call site."""
    installed = root / path.lstrip("/")
    try:
        source = installed.read_bytes()
        named = moonruster.LAUNCHER if source == moonruster.LAUNCHER.read_bytes() else installed
        module = types.ModuleType("vo_moonraker_launch")
        module.__file__ = str(installed)
        exec(compile(source, str(named), "exec"), module.__dict__)  # noqa: S102 - the package's own file
        module.NOTE, module.BOOT_ID = str(root / NOTE), str(root / BOOT_ID)
        module.watch_apart = module.limit_memory = lambda *arguments: None
    except (OSError, SyntaxError, AttributeError) as exc:
        raise CannotStart(f"{path} doesn't run: {type(exc).__name__}: {exc}") from exc
    return module


def lines(root: Path, name: str) -> list[list[str]]:
    """The commands the drop-in gives for `name`."""
    dropin = root / moonruster.DROPIN_FILE.lstrip("/")
    text = dropin.read_text(encoding="utf-8") if dropin.exists() else ""
    return [line.split("=", 1)[1].split() for line in text.splitlines() if line.startswith(name + "=/")]


def server(root: Path) -> str | None:
    """Which server runs: "qidi", "moonruster", or None."""
    try:
        return json.loads((root / STATE).read_text(encoding="utf-8")).get("server", "qidi")
    except OSError:
        return "qidi"


def _ran(root: Path, name: str | None) -> None:
    path = root / STATE
    state = {"exists": True, "service": SERVICE, "enabled": "enabled"}
    with contextlib.suppress(OSError):
        state.update(json.loads(path.read_text(encoding="utf-8")))
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({**state, "active": "active" if name else "inactive", "server": name}, sort_keys=True),
                    encoding="utf-8")


def start(root: Path, now: float | None = None) -> list[str]:
    """What systemd starts: the command that ends up running."""
    command = (root / f"etc/systemd/system/{SERVICE}").read_text(encoding="utf-8").split("\nExecStart=")[1].split("\n")[0].split()
    for words in lines(root, "ExecStart"):
        assert words[:2] == ["/usr/bin/python3", "-I"] and words[3] == "start", words
        module, started = launcher(root, words[2]), []

        def execve(program, arguments, environment):
            started[:] = [program, *arguments[1:]]
            raise Started

        with mock.patch.object(module, "time", types.SimpleNamespace(**{**vars(time), "time": lambda: now or time.time()})), \
                contextlib.redirect_stderr(io.StringIO()), contextlib.suppress(Started):
            module.start(words[4], words[5:], execve=execve)
        command = started
    _ran(root, "moonruster" if command[0].endswith("/moonruster") else "qidi")
    return command


def stop(root: Path, result: str = "success", now: float | None = None) -> None:
    _ran(root, None)
    for words in lines(root, "ExecStopPost"):
        with contextlib.suppress(OSError, ValueError, CannotStart):  # systemd goes on whatever it exits with
            launcher(root, words[2]).stopped(result, now or time.time())
