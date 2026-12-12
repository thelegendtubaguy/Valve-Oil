## MODIFIED Requirements

### Requirement: QIDI Box chute wipes cool the nozzle
Valve Oil's configuration SHALL run the part fan at full speed from the first of QIDI's Box chute wipes, `DROP_TRASH` and `WIPE_NOZZLE_DROP`, in a Box flow or tool change until that flow or tool change ends, and SHALL then put the part fan back to its speed from before the flow or tool change started, whatever QIDI's own scripts set it to before the first wipe.

#### Scenario: Wipes after a load or unload
- **WHEN** QIDI's Box code wipes the nozzle at the chute after a load's purge, including the external spool's, or at the end of an unload that heated
- **THEN** the part fan runs at full speed from the first wipe through the dwells, chute moves, and later wipes until the flow ends
- **AND** afterwards it returns to the speed it had before the flow started, off outside a print unless the operator had it on

#### Scenario: Cooling the nozzle after a flow between prints
- **WHEN** such a flow ends while no print is running or paused, with the nozzle heater off and the nozzle at 170 °C or hotter
- **THEN** the part fan stays at full speed until the nozzle is below 170 °C and then returns to its speed from before the flow, without holding up later commands, prints, or Box flows
- **AND** heating the nozzle or starting a print returns it at once, and a part fan speed set by anything else is kept

#### Scenario: A tool change during a print
- **WHEN** a print's tool change runs a chute wipe, as QIDI's purge of a slot that ran out does
- **THEN** the part fan runs at full speed from the wipe until the tool change ends and then returns to the print's speed from before the tool change

#### Scenario: Purge and wipe reported apart
- **WHEN** QIDI's Box wipe step runs
- **THEN** Valve Oil's status reports whether a chute wipe has started in the running flow, so Valve Oil UI and Fluidd show the purge before the wipe and the wipe after

#### Scenario: A wipe on its own
- **WHEN** a chute wipe runs outside a Box flow or tool change
- **THEN** the part fan runs at full speed during the wipe and returns to its speed from before the wipe when it ends
