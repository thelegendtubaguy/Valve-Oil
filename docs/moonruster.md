# Trying Moonruster

[← Back to the documentation](README.md)

[Moonruster](https://github.com/thelegendtubaguy/moonruster) is a Moonraker server written in Rust, which uses less memory and processor time than QIDI's. Valve Oil brings it along for testers, and it's off until you turn it on. Your print history, settings, files, and add-ons are the same with either.

Turn it on or off over SSH while the printer is idle:

```sh
cd ~/valve-oil
./moonruster.sh on       # run Moonruster
./moonruster.sh status   # which server runs, and why Moonruster stopped if it did
./moonruster.sh off      # go back to QIDI's Moonraker
```

Each change restarts Moonraker, so Valve Oil UI and the touchscreen lose the printer for up to half a minute. Updates and QIDI firmware updates keep your choice, and uninstalling Valve Oil puts QIDI's Moonraker back.

## What doesn't work

If your `moonraker.conf` has a section Moonruster can't use, `on` lists it and asks before it changes anything. QIDI's own `moonraker.conf` has none of them. They are:

- `[update_manager]`. Valve Oil's own updates still work.
- `[analysis]`
- `[notifier]`. Use Valve Oil's [notifications](notifications.md) instead.
- Moonraker components from other projects, which are written in Python.

`moonraker.conf` stays as it is, and those sections work again once Moonruster is off.

## If it stops working

QIDI's Moonraker takes over by itself when Moonruster doesn't answer after two starts or crashes three times within an hour. Valve Oil UI and the VO screen then show a warning. A print goes on meanwhile, but the pages can't reach the printer for up to a minute. QIDI's stays until you run `./moonruster.sh on` again or an update brings a newer Moonruster.

If something doesn't work with Moonruster on but Moonruster still runs, `./moonruster.sh off` brings QIDI's back.

## What to report

Open an issue when QIDI's Moonraker took over by itself, or when something works with Moonruster off and not with it on. Say what you did and about when, and attach the [support bundle](troubleshooting.md#reporting-a-problem). Make the bundle before you run `./moonruster.sh off`, since it says why Moonruster stopped.
