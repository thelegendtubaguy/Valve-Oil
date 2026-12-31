## Why

QIDI runs a USB Box's two circulation fans at full speed whenever they run. An owner who took their Box apart and measured it found that the fans resonate with its internals, and nothing short of other fans helps. The speed with the least noise differs from Box to Box and from ear to ear.

On a Max 4, an empty Box heated to 65 °C took 40 minutes with both fans held at 60%, and its heating plate reached 115 °C, past the 110 °C where Valve Oil holds the heater back. With the fans at 60% up to 80 °C on the plate and rising to full speed at 100 °C, the plate stayed under 109 °C and the heater was never held back.

## What Changes

- A saved speed for each circulation fan of each USB Box, 0 to 100%, 100% until an operator changes it.
- A fan set below 100% speeds up with its own side of the heating plate, from its saved speed at 80 °C to full speed at 100 °C. Both temperatures are settings for every Box.
- A fan whose speed was just saved runs for about 20 seconds, so the operator hears it.
- Valve Oil UI's Settings → Printer shows a slider for each fan, and the two temperatures once a fan is below 100%.

Left out:

- The VO screen doesn't offer these settings. The maintainer keeps this advanced setting to Valve Oil UI.
- No lowest speed and no full speed while the Box heats. The maintainer decided the operator chooses, and the heating plate limit still holds the heater back.
- The Box's board fan and RS-485 Boxes, whose fans Klipper doesn't run.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `qidi-box-heat-and-spools`: USB Box circulation fan speeds.

## Impact

- `installer/klipper/extras/box_circulation.py`.
- `ui/src/state/vo-settings.ts`, `ui/src/components/settings/PrinterSettings.tsx`, translations.
- `docs/qidi-box.md`, `docs/settings.md`, `docs/valve-oil-ui.md`, `CHANGELOG.md`.
