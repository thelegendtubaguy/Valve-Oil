from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from .errors import InstallerError
from .naming import has_marker


# Fixes for QIDI's compiled Moonraker components, which can't be patched as source. The module is installed in
# Moonraker's virtualenv and a .pth file imports it when Moonraker's Python starts; the module then patches QIDI's
# code as Moonraker loads it, and loads upstream Moonraker's MQTT component, installed beside it, in place of QIDI's. It
# also loads the printer's spool library, a component of Valve Oil's own. Removing the files restores stock Moonraker.
MODULE_OPERATION = "moonraker_fixes_module"
PATH_OPERATION = "moonraker_fixes_path"
MQTT_OPERATION = "moonraker_fixes_mqtt"
SPOOL_LIBRARY_OPERATION = "moonraker_fixes_spool_library"
SITE_PACKAGES = "/home/qidi/moonraker-env/lib/python3.9/site-packages"
MODULE_NAME = "vo_moonraker_fixes"
MODULE_FILE = f"{SITE_PACKAGES}/{MODULE_NAME}.py"
PATH_FILE = f"{SITE_PACKAGES}/vo-moonraker-fixes.pth"
RESTART_SERVICE = "moonraker.service"
MODULE_PAYLOAD = Path(__file__).resolve().parents[1] / "system/vo_moonraker_fixes.py"
MQTT_FILE = f"{SITE_PACKAGES}/vo_moonraker_mqtt.py"
MQTT_PAYLOAD = Path(__file__).resolve().parents[1] / "system/vo_moonraker_mqtt.py"
MQTT_MARKER = "# vo:moonraker-mqtt\n"
SPOOL_LIBRARY_FILE = f"{SITE_PACKAGES}/vo_spool_library.py"
SPOOL_LIBRARY_PAYLOAD = Path(__file__).resolve().parents[1] / "system/vo_spool_library.py"
SPOOL_LIBRARY_MARKER = "# vo:spool-library\n"
# Package-created files start with a marker line so later package versions replace earlier ones.
MODULE_MARKER = "# vo:moonraker-fixes\n"
PATH_MARKER = "# vo:moonraker-fixes-path\n"
PATH_CONTENT = PATH_MARKER + f"import {MODULE_NAME}\n"


@lru_cache(maxsize=1)
def module_source() -> str:
    try:
        source = MODULE_PAYLOAD.read_text(encoding="utf-8")
    except OSError as exc:
        raise InstallerError("Moonraker fixes module is missing from the package.") from exc
    if not source.startswith(MODULE_MARKER):
        raise InstallerError("Moonraker fixes module is missing its marker line.")
    compile(source, f"{MODULE_NAME}.py", "exec")
    return source


@lru_cache(maxsize=1)
def mqtt_source() -> str:
    try:
        source = MQTT_PAYLOAD.read_text(encoding="utf-8")
    except OSError as exc:
        raise InstallerError("Moonraker MQTT component is missing from the package.") from exc
    if not source.startswith(MQTT_MARKER):
        raise InstallerError("Moonraker MQTT component is missing its marker line.")
    compile(source, MQTT_FILE, "exec")
    return source


@lru_cache(maxsize=1)
def spool_library_source() -> str:
    try:
        source = SPOOL_LIBRARY_PAYLOAD.read_text(encoding="utf-8")
    except OSError as exc:
        raise InstallerError("Moonraker spool library component is missing from the package.") from exc
    if not source.startswith(SPOOL_LIBRARY_MARKER):
        raise InstallerError("Moonraker spool library component is missing its marker line.")
    compile(source, SPOOL_LIBRARY_FILE, "exec")
    return source


def _patch_created(current: str, content: str, marker: str, path: str) -> str:
    if current == "" or has_marker(current, marker):
        return content
    raise InstallerError(f"Existing {path} is unrecognized and was preserved.")


def patch_module(current: str) -> str:
    return _patch_created(current, module_source(), MODULE_MARKER, MODULE_FILE)


def patch_path_file(current: str) -> str:
    return _patch_created(current, PATH_CONTENT, PATH_MARKER, PATH_FILE)


def patch_mqtt(current: str) -> str:
    return _patch_created(current, mqtt_source(), MQTT_MARKER, MQTT_FILE)


def patch_spool_library(current: str) -> str:
    return _patch_created(current, spool_library_source(), SPOOL_LIBRARY_MARKER, SPOOL_LIBRARY_FILE)
