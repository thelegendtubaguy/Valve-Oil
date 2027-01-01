# Proposal

## Why

On a Smart 5 between prints, measured on 2026-12-31, Moonruster took 12 MB and 0.5% of a core where QIDI's Moonraker took 44 MB and 2.5%. The printers' boards have about 200 MB of memory free. The maintainer decided on 2026-12-31 that Moonruster runs by default.

## What Changes

- Installs and updates run Moonruster without asking.
- `./moonruster.sh off` becomes the operator's choice to keep QIDI's Moonraker. It is remembered until `on` or an uninstall.
- QIDI's Moonraker stays when `moonraker.conf` has something Moonruster can't use, and when Moonruster doesn't run on the printer. The install says why and never fails over it.
- A power cut soon after a start no longer counts against Moonruster once it has answered.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `host-optimizations`: installs run Moonruster unless it's ruled out.

## Impact

This changes the last part of each install, the launcher for `moonraker.service`, the safety check's stand-ins and run list, docs, and tests. An install restarts Moonraker once more when it changes Moonruster.
