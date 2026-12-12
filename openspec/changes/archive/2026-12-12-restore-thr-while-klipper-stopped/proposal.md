## Why

Issue #680: a Max 4's THR stopped answering Klipper, so Klipper stopped with `mcu 'THR': Unable to connect` on every start, under Valve Oil's Klipper and QIDI's. The operator wanted QIDI's stock THR firmware back and couldn't get it. `thr-firmware.sh restore` waits up to 4 minutes for Klipper to be ready and idle with every heater target at zero, and Klipper can't be ready without the THR. Uninstall skips a board Klipper doesn't report and names `thr-firmware.sh restore`, which then failed the same way.

## What Changes

- `thr-firmware.sh restore` goes ahead when Klipper has stopped in error or shutdown, since a stopped Klipper can't print or heat. It says Klipper is stopped and why.
- The THR transfer tool's first read still has to reach the THR before anything is erased. If it doesn't answer, nothing is written, the services that were running start again, and the restore says the THR firmware wasn't changed.
- After a restore with Klipper stopped, the restore doesn't wait for Klipper to become ready. It says so if Klipper stops again, and clears its record either way.

## What's left out

- `thr-firmware.sh install`, installs, and updates still need Klipper ready, idle, and every heater target at zero. They put Valve Oil's firmware on, and nothing an operator saw needs that with a stopped Klipper.
- A Klipper still starting is waited for as before. It may still become ready, and until then it can't say whether it will print.
- Uninstall still restores only boards Klipper reports. It names `thr-firmware.sh restore` for the others, and that now works with Klipper stopped.

## Capabilities

### Modified Capabilities

- `board-firmware`: `thr-firmware.sh restore` runs with Klipper stopped in error or shutdown.

## Impact

- `installer/runtime/thr_firmware.py`: the restore's Klipper wait, and the waits after its services start again.
- `docs/firmware.md` and `firmware/README.md`: when `restore` runs.
