## Why

A Q2 owner reports that the exhaust fan makes an annoying noise below full speed that is gone at 100%, which points at QIDI's 100 Hz PWM. On a Max 4, 100 Hz sounded best for the Box circulation fans, 500 and 1000 Hz were quieter but rougher, and 250 Hz sounded about the same as 100 Hz on the exhaust fan. No one frequency suits every fan, so the owner needs to try them.

## What Changes

- Saved settings for the PWM frequency of the exhaust fan and of the USB Box circulation fans, 30 to 1000 Hz, applied when Klipper next starts. Unset, each fan keeps QIDI's 100 Hz.
- Valve Oil UI's Settings → Printer shows each setting on a printer with the fans it is for.

Left out:

- The VO screen doesn't offer these settings. The maintainer keeps this advanced setting to Valve Oil UI.
- A lowest speed for the exhaust fan, which the same owner says often doesn't turn at 1 to 3%. It waits on the lowest speed that starts a Q2's fan.
- Other fans, which nobody has reported.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `motion-and-hardware`: exhaust and Box circulation fan PWM frequency.

## Impact

- `installer/klipper/extras/fan_frequency.py`, `installer/klipper/macros/fan_frequency.cfg`, `installer/package.yaml`.
- `ui/src/state/vo-settings.ts`, translations.
- `docs/tools.md`, `docs/settings.md`, `docs/valve-oil-ui.md`, `CHANGELOG.md`.
