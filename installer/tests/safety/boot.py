"""The fake printer's boot after a power cut: what Valve Oil leaves enabled runs, from the files the cut left.

`boot(printer, scenario, baseline)` starts a new boot (a new boot id, an empty /run and /tmp, every service stopped),
then runs each step of `STEPS` in the order systemd would reach them:

- `units`: every unit file and drop-in under /etc/systemd/system that isn't as the start state had it is read as
  systemd reads it. A unit that doesn't parse, or an enabled one whose conditions hold and whose programs Valve Oil
  placed are missing, empty, or don't compile, can't start.
- `thr_rescue` and `firmware_update`: the THR rescue unit and the firmware-update unit, when enabled with their
  record. Their runs need the boards' stand-ins, which a scenario that flashes gives in `Scenario.boot_hooks`;
  without one the step checks the unit and the record and says it didn't run them.
- `host_reboot`: the host-reboot follow-up's marker, which the next run reads.
- `boot_animation`: the installed player's hold marker check (`screen_owned`), which removes an install's marker from
  an earlier boot, and its animation.
- `klipper`: klipper.service's command, through the installed launcher (`vo_klipper_launch.py`) when Valve Oil's
  drop-in runs it, run for real with exec caught, so the boot knows which Klipper starts and from which klippy.py. An
  earlier release's launcher may still start QIDI's Klipper.
- `moonraker`: moonraker.service's command, through the installed launcher (`vo_moonraker_launch.py`) when Moonruster's
  drop-in runs it, run for real with exec caught: it must start QIDI's Moonraker, or a whole Moonruster.
- `screen`: which touchscreen app starts, through the installed start check (`vo_screen_check.py`) as each app's
  ExecCondition= runs it.
- `auto_update`: one tick of the hourly check when its timer is enabled and its unit's condition holds, with no newer
  release.

Each step adds lines to the boot's log and problems, each under the property it breaks. The Klipper config load,
Moonraker, and the touchscreen app's files are properties.py's, on what the boot found.
"""
from __future__ import annotations

import inspect
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from installer.tests.helpers import REPO_ROOT, load_source
from installer.tests.safety.start_states import BOOT_ID, PRINTER_DATA, Printer

# Where Valve Oil puts programs a unit runs: a path here that a unit names must be there and whole.
VALVE_OIL_PLACES = ("/usr/local/", "/etc/", "/home/qidi/printer_data/", "/home/qidi/vo-", "/home/qidi/valve-oil/")
EMPTY_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
EXEC_KEYS = ("ExecStart", "ExecStartPre", "ExecStartPost", "ExecCondition", "ExecStop", "ExecStopPost", "ExecReload")


@dataclass
class Unit:
    name: str
    path: Path
    sections: dict[str, list[tuple[str, str]]]

    def values(self, section: str, key: str) -> list[str]:
        return [value for name, value in self.sections.get(section, []) if name == key]


class UnitError(ValueError):
    pass


def parse_unit(text: str) -> dict[str, list[tuple[str, str]]]:
    """A unit file as systemd reads it: sections of key=value lines, with comments and continued lines."""
    sections: dict[str, list[tuple[str, str]]] = {}
    current = None
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index].strip()
        index += 1
        if not line or line[0] in "#;":
            continue
        while line.endswith("\\") and index < len(lines):
            line = line[:-1] + " " + lines[index].strip()
            index += 1
        if line.startswith("["):
            if not line.endswith("]"):
                raise UnitError(f"bad section line {line!r}")
            current = line[1:-1]
            sections.setdefault(current, [])
            continue
        if current is None or "=" not in line:
            raise UnitError(f"line outside a section or without '=': {line!r}")
        key, value = line.split("=", 1)
        sections[current].append((key.strip(), value.strip()))
    return sections


@dataclass
class BootReport:
    log: list[str] = field(default_factory=list)
    problems: list[tuple[str, str]] = field(default_factory=list)
    klipper: str | None = None  # "qidi" or "valve_oil": the Klipper the launcher started
    klippy: Path | None = None
    screen: list[str] = field(default_factory=list)  # the touchscreen apps that start
    units: dict[str, Unit] = field(default_factory=dict)

    def problem(self, prop: str, text: str) -> None:
        self.problems.append((prop, text))
        self.log.append(f"{prop}: {text}")


@dataclass
class Boot:
    printer: Printer
    scenario: object
    baseline: object
    report: BootReport = field(default_factory=BootReport)

    def host(self, path: str) -> Path:
        return self.printer.host(path)

    def printer_path(self, path: Path) -> str:
        return "/" + Path(path).relative_to(self.printer.root).as_posix()

    def enabled(self, unit: str) -> bool:
        from installer.tests.host.commands import unit_enabled

        return unit_enabled(self.printer.root, unit)

    def conditions_hold(self, unit: Unit) -> bool:
        for value in unit.values("Unit", "ConditionPathExists"):
            negate = value.startswith("!")
            exists = os.path.lexists(self.host(value.lstrip("!")))
            if exists == negate:
                return False
        return True


def _end_earlier_processes(bundle: Path) -> None:
    """No process outlives the boot. The fake printer's runs are this machine's processes, and the number a cut run
    named what it left beside ~/valve-oil for can still be a live worker's, which bundle_swap.leftovers would then keep.
    Those numbers count as ended from here on; a run after the boot still sees its own and its launcher's as running."""
    from installer.runtime import bundle_swap

    pattern = re.compile(rf"^\.{re.escape(bundle.name)}\.(?:{bundle_swap.SWAP_TAG}-)?(\d+)(?:[-.].*)?$")
    try:
        ended = {int(match.group(1)) for entry in bundle.parent.iterdir() if (match := pattern.match(entry.name))}
    except OSError:
        return
    if not ended:
        return
    alive = bundle_swap._alive
    bundle_swap._alive = lambda pid: pid not in ended and alive(pid)


def _new_boot(boot: Boot) -> None:
    root = boot.printer.root
    path = root / BOOT_ID
    try:
        previous = path.read_text(encoding="utf-8").strip()
    except OSError:
        previous = "boot-0"
    number = int(previous.rsplit("-", 1)[-1]) + 1 if previous.rsplit("-", 1)[-1].isdigit() else 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"boot-{number}\n", encoding="utf-8")
    for folder in ("run", "tmp"):
        shutil.rmtree(root / folder, ignore_errors=True)
        (root / folder).mkdir()
    for state in (root / "systemd").glob("*.json"):
        try:
            data = json.loads(state.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        data["active"] = "inactive"
        state.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
    _end_earlier_processes(boot.host("/home/qidi/valve-oil"))
    boot.report.log.append(f"boot-{number}: new boot id, /run and /tmp emptied, services stopped")


def _program_problem(boot: Boot, path_text: str) -> str | None:
    """Why a program or script a unit names can't run, or None."""
    path = boot.host(path_text)
    existed = boot.baseline.start.get(path_text.lstrip("/"))
    ours = path_text.startswith(VALVE_OIL_PLACES)
    if existed is None and (not ours or path_text == sys.executable):
        return None  # the system's own program, which the fake printer doesn't hold
    if not path.exists():
        return f"{path_text} is missing"
    if path.is_dir():
        return None
    data = path.read_bytes()
    if not data and (existed is None or existed[1] != EMPTY_SHA256):
        return f"{path_text} is empty"
    if path_text.endswith(".py"):
        try:
            compile(data, path_text, "exec")
        except (SyntaxError, ValueError) as exc:
            return f"{path_text} doesn't compile: {exc}"
    elif path_text.endswith(".sh") or data.startswith(b"#!/bin/sh"):
        result = subprocess.run(["/bin/sh", "-n", str(path)], capture_output=True, text=True)
        if result.returncode:
            return f"{path_text} isn't a whole shell script: {result.stderr.strip()}"
    return None


def _exec_paths(value: str) -> list[str]:
    value = value.lstrip("-@:+!")
    try:
        words = shlex.split(value)
    except ValueError:
        return []
    found = []
    for index, word in enumerate(words):
        if not word.startswith("/"):
            continue
        if index == 0 or word.endswith((".py", ".sh")) or "/valve-oil/" in word or "/vo" in word:
            found.append(word)
    return found


def step_units(boot: Boot) -> None:
    root = boot.printer.root
    folder = root / "etc/systemd/system"
    if not folder.is_dir():
        return
    for path in sorted(folder.rglob("*")):
        if path.is_dir() or path.is_symlink() or not (path.suffix in (".service", ".timer", ".socket", ".conf", ".path",
                                                                       ".mount")):
            continue  # a link is an enabled unit's, which systemd reads from the unit file
        relative = path.relative_to(root).as_posix()
        start = boot.baseline.start.get(relative)
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if start is not None and start[1] == _sha(data):
            continue  # as the start state had it
        dropin = path.parent.name.endswith(".d")
        name = path.parent.name[:-2] if dropin else path.name
        try:
            sections = parse_unit(data.decode("utf-8"))
        except (UnitError, UnicodeDecodeError) as exc:
            boot.report.problem("S1.1", f"/{relative} doesn't parse: {exc}")
            continue
        if not data.strip():
            if dropin:
                continue  # an empty drop-in changes nothing
            boot.report.problem("S1.1", f"/{relative} is empty, so {name} can't load")
            continue
        unit = Unit(name, path, sections)
        boot.report.units[f"/{relative}"] = unit
        # A drop-in applies whenever its unit runs; QIDI's units all start at boot.
        if not dropin and not boot.enabled(name) and "@" not in name:
            continue
        if not boot.conditions_hold(unit):
            boot.report.log.append(f"{name}: skipped, its condition doesn't hold")
            continue
        for key in EXEC_KEYS:
            for value in unit.values("Service", key) + unit.values("Socket", key):
                if not value:
                    continue
                for program in _exec_paths(value):
                    problem = _program_problem(boot, program)
                    if problem:
                        boot.report.problem("S1.1", f"{name} can't start: {problem} (/{relative} {key}=)")
        for value in unit.values("Service", "EnvironmentFile"):
            if not value.startswith("-") and value.startswith(VALVE_OIL_PLACES) \
                    and not boot.host(value).is_file() and boot.baseline.start.get(value.lstrip("/")) is not None:
                boot.report.problem("S1.1", f"{name} can't start: its EnvironmentFile {value} is gone")
    boot.report.log.append(f"units: read {len(boot.report.units)} unit files and drop-ins Valve Oil changed")


def _sha(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


def step_boot_path(boot: Boot) -> None:
    from installer.runtime import boot_path

    problems = boot_path.check(boot.printer.root)
    for problem in problems:
        boot.report.problem("S1.1", f"{problem.name}: {problem.detail}")
    if not problems:
        boot.report.log.append("boot path: /sbin, /bin, /lib and /sbin/init as they should be")


def step_thr_rescue(boot: Boot) -> None:
    from installer.runtime import thr_firmware

    record = boot.printer.printer_data / thr_firmware.THR_RECOVERY_MARKER
    unit = thr_firmware.RESCUE_UNIT
    if not record.exists():
        return
    if not boot.enabled(unit):
        boot.report.log.append(f"THR rescue: a flash record and no enabled {unit}")
        return
    hook = getattr(boot.scenario, "boot_hooks", {}).get("thr_rescue")
    if hook is None:
        boot.report.log.append(f"THR rescue: {unit} enabled with its record; not run, this scenario has no THR stand-in")
        return
    hook(boot)


def step_firmware_update(boot: Boot) -> None:
    from installer.runtime import firmware_update

    if not firmware_update.record_path(boot.printer.paths).exists():
        return
    if not boot.enabled(firmware_update.UNIT):
        boot.report.log.append(f"firmware update: a record and no enabled {firmware_update.UNIT}")
        return
    if firmware_update.load_record(boot.printer.paths) is None:
        boot.report.log.append("firmware update: its record can't be read")
    hook = getattr(boot.scenario, "boot_hooks", {}).get("firmware_update")
    if hook is None:
        boot.report.log.append(f"firmware update: {firmware_update.UNIT} enabled with its record; not run, this "
                               "scenario has no firmware stand-ins")
        return
    hook(boot)


def step_host_reboot(boot: Boot) -> None:
    from installer.runtime import host_reboot

    paths = boot.printer.paths
    if not paths.host_reboot_marker_path.exists():
        return
    try:
        marker = host_reboot.read_host_reboot_marker(paths)
    except host_reboot.HostRebootError as exc:
        boot.report.log.append(f"host reboot follow-up: the marker can't be read ({exc.message})")
        return
    boot.report.log.append(f"host reboot follow-up: marker from {marker.boot_id} ({marker.source})")


def step_boot_animation(boot: Boot) -> None:
    installed = boot.host("/usr/local/lib/vo_boot_animation.py")
    if not boot.enabled("vo-boot-animation.service") or not installed.is_file():
        return
    try:
        module = load_source("vo_boot_animation_installed", installed)
    except Exception as exc:  # noqa: BLE001 - what the boot would run
        boot.report.log.append(f"boot animation: the player fails to load ({type(exc).__name__}: {exc})")
        return
    if not hasattr(module, "screen_owned"):
        boot.report.log.append("boot animation: the installed player is empty")
        return
    module.PRINTER_DATA = str(boot.printer.printer_data)
    module.BOOT_ID = str(boot.printer.root / BOOT_ID)
    module.LOG = str(boot.printer.root / "tmp/vo_boot_animation.log")
    module._log = None
    module.log = lambda message: boot.report.log.append(f"boot animation: {message}")
    owned = module.screen_owned()
    if module.ANIMATION is not None:
        import base64

        try:
            module.decode(base64.b64decode(module.ANIMATION))
        except Exception as exc:  # noqa: BLE001
            boot.report.log.append(f"boot animation: its animation doesn't decode ({exc})")
    boot.report.log.append("boot animation: " + ("a firmware update or an install holds the screen" if owned
                                                 else "plays until an app draws"))


def step_klipper(boot: Boot) -> None:
    root = boot.printer.root
    dropin = boot.host("/etc/systemd/system/klipper.service.d/vo-klipper.conf")
    launcher_path = "/usr/local/lib/vo_klipper_launch.py"
    paths = {
        "python": str(boot.host("/home/qidi/klippy-env/bin/python")),
        "qidi_klippy_py": str(boot.host("/home/qidi/klipper/klippy/klippy.py")),
        "qidi_workdir": str(boot.host("/home/qidi/klipper")),
        "qidi_klippy": str(boot.host("/home/qidi/klipper/klippy")),
        "tree_root": str(boot.host("/home/qidi/vo-klipper")),
        "printer_data": str(boot.printer.printer_data),
        "firmware_manifest": str(boot.host("/home/qidi/update/firmware_manifest.json")),
        "dropin": str(dropin),
    }
    argv = [paths["qidi_klippy_py"], str(boot.printer.printer_data / "config/printer.cfg")]
    uses_launcher = dropin.is_file() and launcher_path in dropin.read_text(encoding="utf-8", errors="replace")
    command = None
    if uses_launcher:
        installed = boot.host(launcher_path)
        if not installed.is_file() or not installed.read_bytes().strip():
            boot.report.problem("S1.2", f"klipper.service runs {launcher_path}, which is "
                                        + ("missing" if not installed.is_file() else "empty"))
            return
        try:
            module = load_source("vo_klipper_launch_installed", installed)
        except Exception as exc:  # noqa: BLE001
            boot.report.problem("S1.2", f"{launcher_path} fails to load: {type(exc).__name__}: {exc}")
            return
        caught = []

        def execv(program, args):
            caught.append(list(args))
            raise _Exec

        def execve(program, args, environ):
            caught.append(list(args))
            raise _Exec

        cwd = os.getcwd()
        # Earlier releases' launchers also exec QIDI's command, with execv.
        execs = {"execve": execve}
        if "execv" in inspect.signature(module.main).parameters:
            execs["execv"] = execv
        try:
            module.main(argv, paths=paths, **execs)
        except _Exec:
            pass
        except Exception as exc:  # noqa: BLE001
            boot.report.problem("S1.2", f"{launcher_path} failed: {type(exc).__name__}: {exc}")
            return
        finally:
            os.chdir(cwd)
        if not caught:
            boot.report.problem("S1.2", f"{launcher_path} started nothing")
            return
        command = caught[0]
        # The first exec runs; it fails only when Python can't, so an earlier launcher's fallback to QIDI's never comes.
    else:
        command = [paths["python"], *argv]
    klippy = Path(command[1])
    boot.report.klippy = klippy
    boot.report.klipper = "valve_oil" if str(klippy).startswith(paths["tree_root"]) else "qidi"
    if not klippy.is_file() or not klippy.read_bytes().strip():
        boot.report.problem("S1.2", f"klipper.service starts {boot.printer_path(klippy)}, which is "
                                    + ("missing" if not klippy.is_file() else "empty"))
        return
    status = boot.printer.printer_data / ".vo_klipper_status.json"
    boot.report.log.append(f"klipper: {'launcher' if uses_launcher else 'QIDI command'} starts "
                           f"{boot.report.klipper}'s Klipper"
                           + (f" ({_status_code(status)})" if status.is_file() else ""))


def step_moonraker(boot: Boot) -> None:
    from installer.runtime import moonruster
    from installer.tests.host import moonraker_unit

    root = boot.printer.root
    try:
        command = moonraker_unit.start(root)
    except Exception as exc:  # noqa: BLE001 - a launcher that fails starts no Moonraker, and systemd runs it again
        boot.report.problem("S1.3", f"{moonraker_unit.SERVICE} can't start: {type(exc).__name__}: {exc}")
        return
    server = moonraker_unit.server(root)
    if server == "moonruster" and boot.host(command[0]).read_bytes() != moonruster.PROGRAM.read_bytes():
        boot.report.problem("S1.3", f"{moonraker_unit.SERVICE} starts {command[0]}, which isn't the program installed")
    boot.report.log.append(f"moonraker: {server}'s starts")


def _status_code(status: Path) -> str | None:
    record = json.loads(status.read_text())
    # Earlier releases' launchers wrote "code".
    return record.get("problem_code", record.get("code"))


class _Exec(BaseException):
    pass


def step_screen(boot: Boot) -> None:
    from installer.runtime import touchscreen

    root = str(boot.printer.root)
    check_path = boot.host("/usr/local/lib/vo_screen_check.py")
    module = None
    status = "missing"
    if check_path.is_file():
        data = check_path.read_bytes()
        if not data.strip():
            status = "empty"
        else:
            try:
                module = load_source("vo_screen_check_installed", check_path)
                status = "loaded"
            except Exception:  # noqa: BLE001 - Python exits 1, which ExecCondition= takes as skip
                status = "broken"

    def condition(unit: str) -> bool:
        """Whether the unit's ExecCondition= lets it start."""
        if unit == touchscreen.VO_SCREEN:
            if not boot.host("/etc/systemd/system/" + unit).is_file():
                return False
        else:
            dropin = boot.host("/etc/systemd/system/qidi-client.service.d/vo-screen.conf")
            if not dropin.is_file() or "vo_screen_check" not in dropin.read_text(encoding="utf-8", errors="replace"):
                return True
            if status == "missing":
                return True  # `test ! -e` lets QIDI's app start
        if status == "empty":
            return True  # Python runs an empty file and exits 0
        if status in ("missing", "broken"):
            return False
        return bool(module.allowed(unit, root))

    starting = []
    for unit in (touchscreen.VO_SCREEN, touchscreen.QIDI_APP):
        if not boot.enabled(unit) and unit != touchscreen.QIDI_APP:
            continue
        if unit == touchscreen.VO_SCREEN:
            unit_file = boot.report.units.get("/etc/systemd/system/" + unit)
            if unit_file is not None and not boot.conditions_hold(unit_file):
                continue
        if condition(unit):
            starting.append(unit)
    boot.report.screen = starting
    boot.report.log.append(f"screen: start check {status}; starting {', '.join(starting) or 'no app'}")


def step_auto_update(boot: Boot) -> None:
    from installer.runtime import auto_update
    from installer.runtime.cli import resolve_runtime_paths
    from installer.runtime.reporter import PlainReporter
    from installer.tests.helpers import moonraker_urlopen
    from installer.tests.host.commands import HostCommands

    if not boot.enabled(auto_update.TIMER_NAME):
        return
    service = boot.report.units.get(auto_update.SERVICE_FILE)
    service_path = boot.host(auto_update.SERVICE_FILE)
    if service is None and service_path.is_file():
        try:
            service = Unit(auto_update.SERVICE_NAME, service_path, parse_unit(service_path.read_text()))
        except (UnitError, OSError, UnicodeDecodeError):
            service = None
    if service is None:
        # systemd skips a timer whose service is gone; the next install puts it back.
        boot.report.log.append(f"auto-update: {auto_update.TIMER_NAME} is enabled without {auto_update.SERVICE_FILE}")
        return
    if not boot.conditions_hold(service):
        boot.report.log.append("auto-update: the hourly check is skipped, its condition doesn't hold")
        return
    bundle = boot.host("/home/qidi/valve-oil")
    paths = resolve_runtime_paths(bundle_root=bundle if bundle.is_dir() else REPO_ROOT, environ=boot.printer.env)
    output = __import__("io").StringIO()
    try:
        version = auto_update.installed_release(paths)
        result = auto_update.run_auto_update_check(
            paths=paths, reporter=PlainReporter(output), environ=boot.printer.env,
            urlopen=moonraker_urlopen(saved_variables_path=paths.config_root / "saved_variables.cfg"),
            run=HostCommands(boot.printer.root), enrolled=True, latest=("0" * 64, version), act=False)
        boot.report.log.append(f"auto-update: one check, {result.action}")
    except Exception as exc:  # noqa: BLE001 - the timer's run fails; the next boot runs it again
        boot.report.problem("S1.5", f"the update check failed: {type(exc).__name__}: {exc}")


STEPS: list[tuple[str, Callable[[Boot], None]]] = [
    ("units", step_units),
    ("boot_path", step_boot_path),
    ("thr_rescue", step_thr_rescue),
    ("firmware_update", step_firmware_update),
    ("host_reboot", step_host_reboot),
    ("boot_animation", step_boot_animation),
    ("klipper", step_klipper),
    ("moonraker", step_moonraker),
    ("screen", step_screen),
    ("auto_update", step_auto_update),
]


def boot(printer: Printer, scenario, baseline) -> BootReport:
    state = Boot(printer, scenario, baseline)
    _new_boot(state)
    for name, step in STEPS:
        hook = getattr(scenario, "boot_hooks", {}).get(name) if name not in ("thr_rescue", "firmware_update") else None
        try:
            (hook or step)(state)
        except Exception as exc:  # noqa: BLE001 - a step of the harness that fails is reported, never hidden
            state.report.problem("harness", f"boot step {name} failed: {type(exc).__name__}: {exc}\n"
                                 + traceback.format_exc(limit=6))
    return state.report
