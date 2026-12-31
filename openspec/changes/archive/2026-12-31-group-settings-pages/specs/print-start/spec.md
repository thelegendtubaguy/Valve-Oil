# Spec Delta

## MODIFIED Requirements

### Requirement: Bed mesh fade
Valve Oil's configuration SHALL fade the bed mesh from 1 mm to the height in the saved variable `vo_bed_mesh_fade_end`, default `10`, converging on the mesh's average, and SHALL leave fade off when it is `0`. A height above `0` and below `5` SHALL count as `5`. A change SHALL take effect when Klipper next restarts. A `fade_start`, `fade_end`, or `fade_target` in `printer.cfg`'s `[bed_mesh]` SHALL leave the fade as configured there. Valve Oil UI SHALL show the setting in Settings.

#### Scenario: Default fade
- **WHEN** a print starts with a bed mesh and `vo_bed_mesh_fade_end` unset
- **THEN** mesh correction fades out by 10 mm, and moves above 10 mm are not split by the mesh

#### Scenario: Fade turned off
- **WHEN** `vo_bed_mesh_fade_end` is `0` and Klipper has restarted
- **THEN** the mesh applies at every height, as in QIDI's configuration

#### Scenario: Small fade height
- **WHEN** `vo_bed_mesh_fade_end` is `2` and a print start loads a mesh with a point 1.5 mm below Z0
- **THEN** the mesh fades out by 5 mm and loads, where Klipper would refuse a mesh with a point further from Z0 than the fade distance

### Requirement: Bed mesh area and probe points
Valve Oil's configuration SHALL set `[bed_mesh]`'s `mesh_min`, `mesh_max`, and `probe_count` from the saved variables `vo_bed_mesh_min`, `vo_bed_mesh_max`, and `vo_bed_mesh_probe_count`, each an X and a Y, before Klipper builds the bed mesh. An unset or `None` value SHALL leave `printer.cfg`'s. A change SHALL take effect when Klipper next restarts. Valve Oil UI and the VO screen SHALL offer them in Settings, with a way back to `printer.cfg`'s.

#### Scenario: More probe points for a warped bed
- **WHEN** `vo_bed_mesh_probe_count` is `[11,11]` on a printer whose `printer.cfg` probes 7 by 7 with `bicubic`, and Klipper has restarted
- **THEN** a full bed mesh probes 11 by 11, and print start's adaptive mesh scales its points from 11

#### Scenario: Values kept through a QIDI firmware update
- **WHEN** the bed mesh values are saved and a QIDI firmware update puts `printer.cfg` back to stock
- **THEN** Klipper's next start uses the saved values, as before the update

### Requirement: Auxiliary fan while the chamber heats
While Valve Oil's print start waits for the chamber, on a printer with a chamber heater and an auxiliary fan, it SHALL run the auxiliary fan at the saved variable `vo_chamber_heat_aux_fan`, in % from `0` to `100`, default `50`, and SHALL put back the fan's earlier speed when the wait ends. It SHALL NOT slow a faster fan. Valve Oil UI SHALL show the setting in Settings as Off, 25, 50, 75, and 100%.

#### Scenario: A cold chamber at print start
- **WHEN** a print starts with a chamber target on a Max 4, Plus 5, or Q2, with or without staggered heating, and the setting unsaved
- **THEN** the auxiliary fan runs at 50% until the chamber reaches its start threshold, then goes back to its earlier speed

#### Scenario: A fan already running faster
- **WHEN** the auxiliary fan runs at 100% when print start begins waiting for the chamber
- **THEN** the fan stays at 100% through the wait

#### Scenario: Turned off, or nothing to wait for
- **WHEN** `vo_chamber_heat_aux_fan` is `0`, or the chamber is already at its start threshold
- **THEN** print start leaves the auxiliary fan as it is

#### Scenario: Outside print start
- **WHEN** QIDI's `M191` waits for the chamber, or a print is printing
- **THEN** Valve Oil leaves the auxiliary fan to whatever sets it

#### Scenario: A start that stops during the wait
- **WHEN** a print is cancelled or Klipper restarts while print start waits for the chamber
- **THEN** the cancel turns the auxiliary fan off as it does for any cancel, a restart leaves it off, and the next print start runs the fan again from its current speed
