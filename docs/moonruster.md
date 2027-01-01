# Moonruster

[← Back to the documentation](README.md)

[Moonruster](https://github.com/thelegendtubaguy/moonruster) is the Moonraker server Valve Oil runs in place of QIDI's. It's written in Rust and uses less of the printer's memory and processor. Your print history, settings, files, and add-ons stay the same, and your slicers connect as before.

Installs and updates turn it on. To keep QIDI's Moonraker, or to go back to Moonruster, run one of these over SSH while the printer is idle:

```sh
cd ~/valve-oil
./moonruster.sh off      # run QIDI's Moonraker, also after updates
./moonruster.sh on       # run Moonruster again
./moonruster.sh status   # which one runs, and why
```

Each change restarts Moonraker, so Valve Oil UI and the touchscreen lose the printer for up to half a minute. Updates and QIDI firmware updates keep it off once you turn it off. Uninstalling Valve Oil puts QIDI's Moonraker back, and installing it again later turns Moonruster on.

## When QIDI's Moonraker stays

Moonruster can't use these sections of `moonraker.conf`. QIDI's own file has none of them, but you or another project may have added one.

- `[update_manager]`. Valve Oil's own updates work without it.
- `[analysis]`
- `[notifier]`. Use Valve Oil's [notifications](notifications.md) instead.
- Moonraker components from other projects, which are written in Python.

An install or update that finds one keeps QIDI's Moonraker, or goes back to it if you added the section since, and says which section it is. To run Moonruster without them, run `./moonruster.sh on`. It lists them and asks first. `moonraker.conf` stays as it is, and those sections work again once Moonruster is off.

If you add one of these sections while Moonruster runs, it does nothing until the next update or until you run `./moonruster.sh off`.

## If it stops working

QIDI's Moonraker takes over by itself when Moonruster doesn't start, can't reach Klipper after an update, or keeps crashing. Valve Oil UI and the VO screen then show a warning. A print goes on meanwhile, but the pages can't reach the printer for up to a minute. QIDI's Moonraker stays until an update brings a newer Moonruster or you run `./moonruster.sh on`. After three versions in a row that didn't work on your printer, updates stop trying. `./moonruster.sh off` stops them sooner and clears the warning.

If something doesn't work but Moonruster still runs, `./moonruster.sh off` brings QIDI's Moonraker back.

Open an issue when QIDI's Moonraker took over by itself, or when something works with Moonruster off and not with it on. Say what you did and about when, and attach the [support bundle](troubleshooting.md#reporting-a-problem). Make the bundle before you run `./moonruster.sh off`, since it says why Moonruster stopped.
