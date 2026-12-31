from __future__ import annotations

from . import vo_services
from .errors import InstallerError
from .naming import has_marker


# Paired printers (vo-services peers), for Valve Oil UI and the other printers through the Fluidd nginx site (see
# remote_screen.NGINX_BLOCK) and for the VO screen. It finds printers, pairs with them, and carries what they share. The
# group with its keys is in printer_data/valve_oil/printers.json, which uninstall leaves for a later install.
UNIT_OPERATION = "peers_service_unit"
UNIT = "vo-peers.service"
UNIT_FILE = f"/etc/systemd/system/{UNIT}"
LISTEN_PORT = 7140
GROUP_FILE = "valve_oil/printers.json"  # in printer_data
# Changed only while the package's vo-services is in place, so the service never runs from a program that isn't there.
NEEDS_PROGRAM = frozenset({UNIT_OPERATION})

UNIT_MARKER = "# vo:peers-unit\n"

# Restarting the unit without the program, before install or after restore, is a clean no-op. The service writes the
# group and removes releases kept for the others (auto_update.RELEASE_DIRECTORY), in folders a fresh printer doesn't have
# yet, and nothing else.
UNIT_CONTENT = UNIT_MARKER + f"""\
# Pairs this printer with other Valve Oil printers and shares with them. Installed by Valve Oil.
[Unit]
Description=Valve Oil paired printers
After=network.target
ConditionPathExists={vo_services.PROGRAM_FILE}

[Service]
Type=simple
User=qidi
ExecStart={vo_services.command("peers")}
Restart=on-failure
RestartSec=10
Nice=19
CPUAffinity=0
NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths=/home/qidi
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
"""


def patch_unit(current: str) -> str:
    if current == "" or has_marker(current, UNIT_MARKER):
        return UNIT_CONTENT
    raise InstallerError(f"Existing {UNIT_FILE} is unrecognized and was preserved.")
