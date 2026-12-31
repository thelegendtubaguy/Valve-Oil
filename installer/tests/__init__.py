"""The installer's tests.

Tests run the printer's path, which runs its root commands through `sudo` and `systemd-run`. A test that forgot to pass
the test host's `run` (installer/tests/host/commands.py) would run them on the machine running the tests, against its
real /etc. Starting `sudo`, `su`, or `systemd-run` from a test process fails the test instead.

The bundle's vo-services and vo_klippy.so aren't in the repository (scripts/build_vo_services.py builds them), and these
tests never run them, so they install small stand-ins from fixtures/programs/ in their place.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from installer.runtime import klipper_tree, vo_services

_REFUSED = {"sudo", "su", "systemd-run"}


class _NoHostRoot(subprocess.Popen):
    def __init__(self, args, *rest, **kwargs):
        if isinstance(args, (list, tuple)) and args and os.path.basename(os.fsdecode(args[0])) in _REFUSED:
            from installer.tests.host.commands import UnmodelledCommand

            raise UnmodelledCommand(f"A test ran the real {os.fsdecode(args[0])}: pass the test host's run "
                                    f"(installer/tests/host/commands.py). {list(args)}")
        super().__init__(args, *rest, **kwargs)


subprocess.Popen = _NoHostRoot
_PROGRAMS = Path(__file__).resolve().parent / "fixtures/programs"
vo_services.PAYLOAD = _PROGRAMS / "vo-services"
klipper_tree.VO_KLIPPY_PAYLOAD = _PROGRAMS / "vo_klippy.so"
