## ADDED Requirements

### Requirement: Every ordering of actions within a print or Box flow is checked
The ordering check SHALL run each print, Box, and calibration flow of the G-code flow harness on each printer it covers. At every point where Klipper can switch tasks, it SHALL inject each registered actor, operator command, sensor event, and listed failure, up to the contract's bound, and check the rank-2 properties. Operator commands SHALL come from what Klipper registers and the macros Valve Oil installs, so a command from any client is covered.

#### Scenario: A background action during probing
- **WHEN** a registered background action comes due while the printer homes or probes
- **THEN** the check fails unless nothing it does reaches the toolhead or a motor the probing uses, and Klipper doesn't shut down

#### Scenario: An operator command mid-flow
- **WHEN** an operator command arrives at any point of a print or Box flow, from any client
- **THEN** the check fails if the command makes anything move, heat, extrude, or act on the print where or when a rank-2 property forbids it

#### Scenario: The same rule on the stock printer
- **WHEN** a counterexample also happens with QIDI's stock configuration
- **THEN** the failure says so, and the rule still applies to installs of this package
