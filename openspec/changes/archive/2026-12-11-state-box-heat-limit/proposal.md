## Why

Valve Oil UI and the VO screen limit a QIDI Box's heater to the lowest Box maximum among the Box's slots with filament present, and no spec says so. Reporters who see the limit at `Max 0`, or lower than the loaded spool allows, ask why, and changes have proposed limiting by the loaded slot alone. Filament in any slot runs under the Box and through its tube to the hub, where the Box runs much hotter than its set point, so a spool that isn't loaded still softens.

## What Changes

- `valve-oil-home-controls` states the Box heat limit as both UIs already apply it. Nothing changes in the code.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `valve-oil-home-controls`: the Box heat limit follows every slot with filament present.

## Impact

None outside the spec.
