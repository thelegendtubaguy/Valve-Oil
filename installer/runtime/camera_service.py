from __future__ import annotations

from . import vo_services
from .errors import InstallerError
from .naming import has_marker


# The camera's picture settings for Valve Oil UI, its zoom, and the timelapse's frames (vo-services camera). As the network share
# (shares_service.py), systemd listens on its port and starts it on the first request, and it exits when nobody has used
# it for a minute. The socket is the unit install enables and restarts, and PartOf= carries that to the service.
#
# The camera's viewers reach its streamer directly through nginx, as on QIDI's firmware, and this service only while the
# camera is zoomed in, which is when ZOOM_FILE is there (remote_screen.NGINX_BLOCK). Moonraker's timelapse always takes
# its frames here, and from the streamer when this doesn't answer (installer/system/vo_moonraker_fixes.py).
SERVICE_OPERATION = "camera_service_unit"
SOCKET_OPERATION = "camera_service_socket"
SERVICE = "vo-camera.service"
SOCKET = "vo-camera.socket"
SERVICE_FILE = f"/etc/systemd/system/{SERVICE}"
SOCKET_FILE = f"/etc/systemd/system/{SOCKET}"
LISTEN_PORT = 7141
ZOOM_FILE = "/home/qidi/printer_data/valve_oil/camera_zoom.json"
# Changed only while the package's vo-services is in place, so the service never runs from a program that isn't there.
NEEDS_PROGRAM = frozenset({SERVICE_OPERATION, SOCKET_OPERATION})

SERVICE_MARKER = "# vo:camera-unit\n"
SOCKET_MARKER = "# vo:camera-socket\n"

# Cropping takes a share of a core while someone watches a zoomed camera, so it runs below the services a print needs, on
# the camera's own CPU, and never takes more than a third of it.
SERVICE_CONTENT = SERVICE_MARKER + f"""\
# Sets the camera's picture and crops its stream to the zoom, started by {SOCKET}. Installed by Valve Oil.
[Unit]
Description=Valve Oil camera settings and zoom
Requires={SOCKET}
After={SOCKET} network.target
PartOf={SOCKET}
ConditionPathExists={vo_services.PROGRAM_FILE}

[Service]
Type=notify
User=qidi
SupplementaryGroups=video
ExecStart={vo_services.command("camera")}
TimeoutStopSec=5
Restart=no
Nice=15
CPUAffinity=0
CPUQuota=33%
MemoryMax=48M
NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths=/home/qidi/printer_data
PrivateTmp=yes
"""

SOCKET_CONTENT = SOCKET_MARKER + f"""\
# Starts the Valve Oil camera service when its settings or a zoomed camera's viewer asks for it. Installed by Valve Oil.
[Unit]
Description=Valve Oil camera socket
ConditionPathExists={vo_services.PROGRAM_FILE}

[Socket]
ListenStream=127.0.0.1:{LISTEN_PORT}
Accept=no

[Install]
WantedBy=sockets.target
"""


def _patch_created(current: str, desired: str, marker: str, name: str) -> str:
    if current == "" or has_marker(current, marker):
        return desired
    raise InstallerError(f"Existing {name} is unrecognized and was preserved.")


def patch_service(current: str) -> str:
    return _patch_created(current, SERVICE_CONTENT, SERVICE_MARKER, SERVICE_FILE)


def patch_socket(current: str) -> str:
    return _patch_created(current, SOCKET_CONTENT, SOCKET_MARKER, SOCKET_FILE)
