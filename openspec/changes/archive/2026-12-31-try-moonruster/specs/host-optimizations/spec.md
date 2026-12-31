# Spec Delta

## ADDED Requirements

### Requirement: Operators can run Moonruster in place of QIDI's Moonraker
`moonruster.sh on` SHALL run Moonruster, which the package carries, in place of QIDI's Moonraker, on the same configuration, database, address, and service, and `moonruster.sh off` SHALL put QIDI's back. The two SHALL never run at once. Until an operator turns it on, nothing of Moonruster SHALL be installed, and Moonraker SHALL run as it does without this feature.

#### Scenario: Turned on
- **WHEN** an operator runs `moonruster.sh on` on an idle printer
- **THEN** Moonruster serves the printer's history, settings, and files once it is connected to Klipper, and `moonruster.sh status` says so

#### Scenario: Not the time for it
- **WHEN** a print runs or is paused, or an install or board flash is unfinished
- **THEN** `on` and `off` are refused and change nothing

#### Scenario: The database from before
- **WHEN** an operator turns Moonruster on for the first time
- **THEN** Moonraker's database is copied before Moonruster runs, and the copy stays until uninstall

#### Scenario: The configuration has something Moonruster can't use
- **WHEN** `moonraker.conf`, or a file it includes, has sections Moonruster has nothing for
- **THEN** `on` lists them and asks before anything changes, and leaves the configuration as it is

#### Scenario: Moonruster doesn't start
- **WHEN** Moonruster doesn't answer, or doesn't reach Klipper, after `on`
- **THEN** QIDI's Moonraker runs again, and the command says so and fails

#### Scenario: The power fails during a change
- **WHEN** the power fails at any point of `on`, `off`, an update, or uninstall
- **THEN** one of the two servers starts with the printer, and running the command again finishes the change

### Requirement: QIDI's Moonraker takes over when Moonruster fails
QIDI's Moonraker SHALL start in Moonruster's place, without anyone there, after two starts in a row in which Moonruster didn't answer for a minute, after three crashes within an hour, or when Moonruster's program or the record of its starts is missing or damaged. QIDI's SHALL then stay until the operator turns Moonruster on again or an update brings another build of it. The printer's warnings, `moonruster.sh status`, and the support bundle SHALL say that it took over and why.

#### Scenario: It keeps stopping during a print
- **WHEN** Moonruster crashes for the third time within an hour while a print runs
- **THEN** QIDI's Moonraker starts, the print goes on, and VO UI and the VO screen warn once they reconnect

#### Scenario: It hangs
- **WHEN** Moonruster runs but stops answering
- **THEN** it is ended and started again, which counts as a crash

#### Scenario: Restarted by hand
- **WHEN** the operator restarts Moonraker several times within a minute while Moonruster answers
- **THEN** Moonruster keeps running

### Requirement: Installs keep the choice of Moonraker
An install, an update, and a QIDI firmware update SHALL keep the operator's choice and bring Moonruster to the package's build when it is on. A failure to do so SHALL be reported without failing the run. Uninstall SHALL remove Moonruster, its records, and the database copy, and leave QIDI's Moonraker running.

#### Scenario: An update brings another build
- **WHEN** an update installs a package with another build of Moonruster on a printer where it is on, also after QIDI's Moonraker took over
- **THEN** Moonraker restarts once more with the new build

#### Scenario: Uninstalled
- **WHEN** Valve Oil is uninstalled while Moonruster is on
- **THEN** QIDI's Moonraker runs from QIDI's unit, and nothing of Moonruster is left
