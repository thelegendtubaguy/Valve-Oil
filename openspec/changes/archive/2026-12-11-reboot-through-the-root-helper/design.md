## Context

`host_reboot.py` starts two transient units with `systemd-run --uid=<qidi>`. `vo-host-reboot` runs `bootstrap.py complete-host-reboot` a few seconds after an install, update, uninstall, or QIDI firmware update, and `vo-host-reboot-followup` runs `auto-update.sh --run` 30 s after an automatic update's install. Started as `qidi`, their `bootstrap.py` forks no root helper, so `recover_pending_system_optimization` and the reboot `sudo` with QIDI's default password. Arming them calls `authenticate_sudo` first, which an SSH run as `qidi` answers with the default or the password the operator typed.

The archived change `run-root-work-without-the-sudo-password` moved the update check and the QIDI firmware update units to root and added the root helper. These two units were missed.

## Decisions

### The units start as root

Both units drop `--uid`, as the update check's unit has no `User=`. `bootstrap.py` started as root forks the root helper, then switches to the user who owns `printer_data`, with that user's groups and `HOME`, `USER`, and `LOGNAME`. A transient unit has the same umask either way. So the reboot marker, the reboot recommendation, state files, and journals under `~/printer_data` and `~/valve-oil` get the owner and mode they get today, and only the commands that went through `sudo` run as root, now in the helper. Neither unit passes the lock-held variable, so `bootstrap.py` doesn't start itself again through `systemd-run`.

### Arming without a password

A run with the root helper, such as the update check, **Update now**, a USB install, a `sudo` install, or the QIDI firmware update, sends the `systemd-run` to the helper. A run without one, such as an install over SSH as `qidi`, runs `systemd-run` itself, which QIDI's polkit rule lets `qidi` use to start a unit as root (`openspec/observations/qidi-platform.md`, "The `qidi` password and root"). The command has `--no-ask-password` and no input, so polkit never prompts on the operator's terminal.

The reboot inside `complete-host-reboot` goes to the unit's root helper. A unit an earlier release armed as `qidi` has no helper, and its `systemctl reboot` runs as `qidi`, which the same rule allows. The print check before it stays in `printer_disruption.reboot`.

Falling back to `sudo` when `systemd-run` is refused would keep the default-password path this change removes, so a refused unit is reported like a failed `sudo` was, and the reboot stays pending for the next run.

## Risks / Trade-offs

- [QIDI or the operator removes the polkit rule] → an SSH install as `qidi` can't arm the restart and says `Host reboot could not be scheduled; it remains pending.` Runs with the root helper are unaffected.
- [A bundle outside the printer user's home] → `bootstrap.py` started as root copies it to `~/valve-oil` before switching, as a `sudo` install does today. Installs run from `~/valve-oil` or a folder under the home.
