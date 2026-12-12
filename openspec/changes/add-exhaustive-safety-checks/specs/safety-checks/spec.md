## ADDED Requirements

### Requirement: Ranked safety properties
The repository SHALL keep its safety properties in one machine-checked contract, `openspec/contracts/safety/`. Each property SHALL be one plain sentence with an id, its rank, and the reason for any exception it allows. The ranks SHALL be:

1. the printer can start and can be recovered;
2. Valve Oil doesn't cause a print to fail.

Every other kind of fault is outside these checks. A change to a property, an exception, a bound, or a scenario list SHALL need the code owner's review.

#### Scenario: A change weakens a property
- **WHEN** a pull request removes a property, adds an exception, lowers a bound, or drops a scenario
- **THEN** it can't merge without the code owner's approval

#### Scenario: Two properties conflict
- **WHEN** the safe choice for one property breaks another
- **THEN** the higher-ranked property wins, and the contract records the exception and why

### Requirement: Every crash point of every lifecycle operation is checked
The crash-point check SHALL cut power before each change a lifecycle operation makes to the printer's files, services, boot partition, or boards, and after the last, on each supported printer and firmware. After each cut it SHALL boot, run the next run an operator would, and check the rank-1 properties.

#### Scenario: The covered operations
- **WHEN** the check runs
- **THEN** it covers install, update from each supported source, auto-update, Update now, the USB drive install, restore, uninstall, the tltg-to-vo name migration, and a QIDI firmware update

#### Scenario: A cut leaves the printer startable
- **WHEN** power is cut at any point of any covered operation, and the printer boots and the next run finishes
- **THEN** the printer starts, Klipper and Moonraker start with the configuration on disk, the chosen touchscreen app shows, and the operator's saved settings, calibration, and own config files are kept
- **AND** uninstall from that state returns the printer to the stock files Valve Oil's uninstall promises

#### Scenario: A run refuses
- **WHEN** after a cut, or from a listed start state, the next run refuses to continue
- **THEN** the check passes only if the refusal names a documented recovery, and that recovery, run as documented, leaves the rank-1 properties holding

### Requirement: Lifecycle checks start where operators are
Each covered operation SHALL run from stock and from each state operators reach without a power cut, and the contract SHALL list those start states.

#### Scenario: A state the operator made
- **WHEN** the printer holds a state an operator reached, such as an earlier release, a QIDI update over Valve Oil, or an operator's link in the config folder
- **THEN** each operation runs from it and its crash points are checked as from stock

### Requirement: A cut loses what wasn't on disk
Each cut SHALL lose whatever the operation hadn't yet made durable. The deep run SHALL also cut power at every point of the recovery that follows a cut.

#### Scenario: Data not yet on disk
- **WHEN** power is cut after a write that wasn't flushed, or after a rename whose directory wasn't flushed
- **THEN** the check runs recovery with that write or rename lost

### Requirement: Nothing reaches the printer outside the checks
The checks SHALL fail on an installer call site that can change the printer and that no scenario reaches, unless the reviewed list of unreached call sites names it with a reason. They SHALL also fail on a command with no stand-in, and on a Klipper module or macro that can move, heat, extrude, or act on a print without an entry in the actor registry, which records what each actor checks before it acts.

#### Scenario: A new write in the installer
- **WHEN** a change adds a file write that no lifecycle scenario reaches
- **THEN** the checks fail and name the call site and the two ways forward: a scenario that reaches it, or a reviewed entry

#### Scenario: A new timer that moves a motor
- **WHEN** a change adds a Klipper module with a timer that sends motion
- **THEN** the checks fail until the actor registry lists it

### Requirement: Failures show a replayable counterexample
A failing check SHALL show:

- which property broke, in its plain sentence;
- the shortest sequence of steps it found that breaks it, as operations, cut points, and injected actions with their source lines;
- a command that replays that sequence alone.

It SHALL tell the reader to fix the code, not the property.

#### Scenario: A crash-point failure
- **WHEN** a cut between two writes leaves Klipper unable to start
- **THEN** the output names both writes, the cut, what the next boot and run did, Klipper's error, and the replay command

### Requirement: The checks catch bugs that shipped
The repository SHALL keep a set of regressions, each putting back a bug that shipped before. Each regression SHALL make the checks fail on the property the bug broke. A check that stops catching one fails.

#### Scenario: A check loses its teeth
- **WHEN** a change to the checks, the stand-ins, or a property lets a regression pass
- **THEN** the checks fail and name the regression

### Requirement: Merges and releases are gated
The checks SHALL run for every pull request into `dev` or `main` that changes what they cover, and a pull request SHALL not merge while they fail. A release SHALL not publish unless the deep run passes on the commit it builds from.

#### Scenario: A failing pull request
- **WHEN** a pull request's checks fail
- **THEN** it can't merge

#### Scenario: A failing deep run at release
- **WHEN** the deep run fails on the release commit
- **THEN** the release workflow stops before publishing

### Requirement: Agents learn the ranking before writing code
The agent instructions SHALL give the ranking, where the properties live, and what to do when a safety check fails, which is to fix the code or bring the counterexample to the owner and never weaken a property.

#### Scenario: An agent's change breaks a property
- **WHEN** an agent's change fails a safety check
- **THEN** the instructions it already read and the failure message both tell it to fix the code or report the counterexample, and not to change the property
