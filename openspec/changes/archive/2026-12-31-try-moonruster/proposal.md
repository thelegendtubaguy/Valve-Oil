# Proposal

## Why

The printers' boards have about 200 MB of memory free. QIDI's Moonraker with Valve Oil's changes takes about 52 MB of it and 4% of a core, measured, and Moonruster, a Moonraker server in Rust, is estimated to save about 30 MB and 1.5% of a core. Moonruster needs more printers to show that it can be relied on, so testers need a way to turn it on and to get back.

## What Changes

- `./moonruster.sh on`, `off`, and `status` in the installer's folder choose which server runs.
- Off is the default, and nothing of Moonruster is then on the printer outside the package.
- QIDI's Moonraker takes over by itself when Moonruster doesn't answer or keeps stopping.
- Installs and updates keep the choice, and uninstall removes everything.

It has no setting in Valve Oil UI or on the VO screen, as it's for testers. Moonruster doesn't run Moonraker components written in Python, and `on` says which sections of `moonraker.conf` that leaves out.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `host-optimizations`: run Moonruster in place of QIDI's Moonraker when an operator asks for it.

## Impact

This adds a command, a launcher for `moonraker.service`, Moonruster's program in the bundle, its license notices, a build and a check of it, docs, and tests.
