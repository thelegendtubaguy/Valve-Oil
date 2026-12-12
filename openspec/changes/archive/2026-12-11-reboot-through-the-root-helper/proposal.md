## Why

The printer restart Valve Oil schedules after an install, update, or uninstall still gets root through `sudo` with the `qidi` password. Two transient units do it, the delayed reboot (`vo-host-reboot`) and an automatic update's follow-up check that reboots once Klipper has been idle (`vo-host-reboot-followup`). Both start as `qidi`, without the root helper, so their root steps `sudo` with QIDI's public default. After an operator changes the password the restart doesn't happen, and nothing says so, since nobody is there to read it. The same goes for a printer whose `sudo` refuses `qidi`. Arming the units also authenticates `sudo` first.

## What Changes

- Both units start as root, as the update check's unit starts its run. Their `bootstrap.py` keeps a root helper and switches to the printer's user, as Valve Oil's other unattended runs do.
- Arming them, and the reboot itself, go through the root helper when the run has one, and otherwise through `systemd-run` and `systemctl` as `qidi`, which QIDI's polkit rule allows without a password. `sudo` isn't run and nothing is asked.
- The checks before the restart stay as they are: the delay, the idle and Klipper-ready checks, waiting 10 minutes of Klipper idle after an automatic update, the operator's approval at uninstall, and never during a print.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `privileged-operations`: the scheduled restart is unattended work and needs no password.

## Impact

- `installer/runtime/host_reboot.py`, and its callers in `cli.py`, `runner.py`, and `firmware_update.py`.
- `installer/tests/host/test_host_reboot.py`.
- `CHANGELOG.md`.
