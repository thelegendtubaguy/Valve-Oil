## 1. Restart through the root helper

- [x] 1.1 Start `vo-host-reboot` and `vo-host-reboot-followup` as root, and arm them and reboot through the root helper or `systemd-run`/`systemctl` with no `sudo`; keep the delay, idle, ready, operator-approved, and print checks; verify with tests where `sudo` takes the default, the password changed, and `sudo` refuses `qidi`, that nothing is asked or piped and the restart still happens.
- [x] 1.2 Check what the units write keeps its owner and mode, and add the `CHANGELOG.md` line; run `python3 scripts/check_changed.py`.
