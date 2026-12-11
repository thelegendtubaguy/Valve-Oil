## ADDED Requirements

### Requirement: Every ordering of actions within a print or Box flow is checked
The ordering check SHALL run each print, Box, and calibration flow on each printer the harness covers, from each start state the contract lists, with background actors running whenever they come due. Wherever an event could arrive on the printer, it SHALL inject each registered actor, operator command from Klipper's registered commands and Valve Oil's macros, sensor event, and listed failure, up to the contract's bound, and check the rank-2 properties.

#### Scenario: A background action during probing
- **WHEN** a registered background action comes due while the printer homes or probes
- **THEN** the check fails unless nothing it does reaches the toolhead or a motor the probing uses, and Klipper doesn't shut down

#### Scenario: An operator command mid-flow
- **WHEN** an operator command arrives at any point of a print or Box flow, from any client
- **THEN** the check fails if the command makes anything move, heat, extrude, or act on the print where or when a rank-2 property forbids it

#### Scenario: A flow from a state the operator left
- **WHEN** a flow starts from a listed start state, such as a part on the bed after a print, a paused print Klipper restarted, or a Box attached with Use QIDI Box off
- **THEN** the flow and every injected event are checked against the rank-2 properties as from a fresh printer

#### Scenario: The same rule on the stock printer
- **WHEN** a counterexample also happens with QIDI's stock configuration
- **THEN** the failure says so, and the rule still applies to installs of this package
