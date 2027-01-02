## ADDED Requirements

### Requirement: No probe without its library
On a printer whose probe is the load cell, Valve Oil's Klipper SHALL refuse to start when its Rust library can't be loaded or lacks a function, since nothing else in it reads the load cell, checks a touch or stops one.

#### Scenario: The library is missing
- **WHEN** Klipper starts with `[probe_air]` in its config and `vo_klippy.so` is missing, damaged or older than the tree
- **THEN** Klipper stops with an error that names the library and says to run Valve Oil's installer again
- **AND** no home, probe or heater runs
