## Why

An operator loading filament from the QIDI Box watched the VO screen's Box tab say `Heating nozzle to 240 °C for 1C` with no way to see how far the nozzle had got. The tab shows the step and its target but not the nozzle's temperature, so the wait for the load gives no sign of progress. Valve Oil UI's Box card and External spool card show the same text with no reading, and Valve Oil UI's top bar shows the nozzle only on wide screens.

## What Changes

- While a QIDI Box step heats the nozzle for a load, unload, or eject, the VO screen's Box tab and Valve Oil UI's Box card and External spool card show the nozzle's live temperature and target beside the step's text, as `187 / 240 °C`, updating as the nozzle heats. With no target, the reading is the temperature alone.
- The step's text then leaves the target out, since the reading gives it: `Heating nozzle for 1C` beside `187 / 240 °C`.
- A failed heat step keeps its text with the target and shows no reading, and other steps show no reading.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `valve-oil-home-controls`: a Box step that heats the nozzle shows the nozzle's temperature on the Box card and the VO screen's Box tab.

## Impact

- `rust/crates/vo-screen/src/data/box_model.rs` and `src/screens/qbox/slots.rs`: the reading and the step's text on the Box tab, with fixtures for a load heating with a Box, in Russian, and for the external spool without one. The VO screen already subscribes to the extruder's temperature and target while awake, and the Box tab doesn't show while it sleeps, so its subscription is unchanged.
- `ui/src/state/box-model.ts` and `ui/src/components/box/Operation.tsx`: the reading and the step's text on Valve Oil UI's Box card and External spool card, with its messages in English, Spanish, and Russian.
- `installer/system/vo_services/vo-services` is rebuilt.
- Left out: the Printing screen's pause card and Valve Oil UI's pause reason, which show only a failed step, and so no reading. QIDI's touchscreen app and Fluidd are unchanged.
