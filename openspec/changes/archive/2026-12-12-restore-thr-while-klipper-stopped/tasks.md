## 1. Restore

- [x] 1.1 `thr-firmware.sh restore` goes ahead with Klipper stopped in error or shutdown, says why Klipper stopped, and doesn't wait for Klipper ready after the services start again.
- [x] 1.2 Tests: a restore with Klipper stopped in error or shutdown, with Klipper ready or stopped again afterwards, a THR that doesn't answer, a Klipper still starting, and an install with Klipper stopped.

## 2. Release

- [x] 2.1 `docs/firmware.md` and `firmware/README.md` say `restore` runs with Klipper stopped.
- [x] 2.2 `CHANGELOG.md` entry under the unreleased package version.
- [x] 2.3 Sync the spec, archive the change, and run `scripts/check_changed.py`.
