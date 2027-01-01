# Spec Delta

## MODIFIED Requirements

### Requirement: Operators can run Moonruster in place of QIDI's Moonraker
Moonruster, which the package carries, SHALL run in place of QIDI's Moonraker on the same configuration, database, address, and service. `moonruster.sh off` SHALL put QIDI's back, and `moonruster.sh on` SHALL run Moonruster again. The two SHALL never run at once, and QIDI's Moonraker SHALL stay installed with Valve Oil's changes to it.

#### Scenario: Turned on
- **WHEN** an operator runs `moonruster.sh on` on an idle printer
- **THEN** Moonruster serves the printer's history, settings, and files once it is connected to Klipper, and `moonruster.sh status` says so

#### Scenario: Not the time for it
- **WHEN** a print runs or is paused, or an install or board flash is unfinished
- **THEN** `on` and `off` are refused and change nothing

#### Scenario: The database from before
- **WHEN** Moonruster is turned on for the first time
- **THEN** Moonraker's database is copied before Moonruster runs, and the copy stays until uninstall

#### Scenario: The configuration has something Moonruster can't use
- **WHEN** an operator runs `moonruster.sh on`, and `moonraker.conf`, or a file it includes, has sections Moonruster has nothing for
- **THEN** `on` lists them and asks before anything changes, and leaves the configuration as it is

#### Scenario: Moonruster doesn't start
- **WHEN** Moonruster doesn't answer, or doesn't reach Klipper, after `on`
- **THEN** QIDI's Moonraker runs again, and the command says so and fails

#### Scenario: The power fails during a change
- **WHEN** the power fails at any point of an install, an update, `on`, `off`, or uninstall
- **THEN** one of the two servers starts with the printer, and running the command again finishes the change

### Requirement: QIDI's Moonraker takes over when Moonruster fails
QIDI's Moonraker SHALL start in Moonruster's place, without anyone there, after two starts in a row in which Moonruster didn't answer for a minute, after three crashes within an hour, or when Moonruster's program or the record of its starts is missing or damaged. QIDI's SHALL then stay until the operator turns Moonruster on again or an update brings another build of it. After three builds in a row that QIDI's took over from, updates SHALL leave it until the operator turns it on. The printer's warnings, `moonruster.sh status`, and the support bundle SHALL say that it took over and why.

#### Scenario: It keeps stopping during a print
- **WHEN** Moonruster crashes for the third time within an hour while a print runs
- **THEN** QIDI's Moonraker starts, the print goes on, and VO UI and the VO screen warn once they reconnect

#### Scenario: It hangs
- **WHEN** Moonruster runs but stops answering
- **THEN** it is ended and started again, which counts as a crash

#### Scenario: Restarted by hand
- **WHEN** the operator restarts Moonraker several times within a minute while Moonruster answers
- **THEN** Moonruster keeps running

#### Scenario: The power fails soon after a start
- **WHEN** the power fails within a minute of each of several starts, and Moonruster had answered in each
- **THEN** Moonruster keeps running

## ADDED Requirements

### Requirement: Installs run Moonruster unless it's ruled out
An install, an update, and a QIDI firmware update SHALL run the package's build of Moonruster, without asking, unless the operator turned it off, `moonraker.conf` has sections it has nothing for that the operator hasn't agreed to lose, or QIDI's Moonraker took over from this build. They SHALL keep the operator's `off` until `on` or an uninstall. They SHALL never fail over Moonruster or leave the printer without a Moonraker, and SHALL say in one line why QIDI's stays. Uninstall SHALL remove Moonruster, its records, and the database copy, and leave QIDI's Moonraker running.

#### Scenario: A new install
- **WHEN** an install ends on an idle printer whose `moonraker.conf` has nothing Moonruster can't use
- **THEN** Moonruster runs and is connected to Klipper, and the install says how to keep QIDI's

#### Scenario: Turned off
- **WHEN** the operator ran `moonruster.sh off`, and Valve Oil is installed or updated, or a QIDI firmware update runs
- **THEN** QIDI's Moonraker stays

#### Scenario: The configuration has something only QIDI's Moonraker can use
- **WHEN** an install or update finds a section in `moonraker.conf` that Moonruster has nothing for, also one added while Moonruster ran
- **THEN** QIDI's Moonraker runs, and the install names the section and the command that runs Moonruster anyway

#### Scenario: Moonruster doesn't run on this printer
- **WHEN** Moonruster doesn't answer or doesn't reach Klipper within a minute of its start in an install, and QIDI's Moonraker does
- **THEN** QIDI's Moonraker runs from QIDI's unit, the install ends as successful, and later installs of the same build leave it

#### Scenario: It can't be tried now
- **WHEN** Klipper isn't connected, a print has started, the disk is full, sudo needs a password nobody gives, or QIDI's unit isn't one Valve Oil knows
- **THEN** the install ends as successful, and the next one tries again

#### Scenario: The install changed QIDI's Moonraker
- **WHEN** an install changes QIDI's Moonraker, also where Moonruster runs
- **THEN** QIDI's Moonraker starts and answers with the changes before they are kept, and Moonruster starts after that

#### Scenario: An update brings another build
- **WHEN** an update installs a package with another build of Moonruster, also after QIDI's Moonraker took over
- **THEN** Moonraker restarts with the new build

#### Scenario: Uninstalled
- **WHEN** Valve Oil is uninstalled
- **THEN** QIDI's Moonraker runs from QIDI's unit, and nothing of Moonruster is left

## REMOVED Requirements

### Requirement: Installs keep the choice of Moonraker
**Reason**: Installs now run Moonruster by default. "Installs run Moonruster unless it's ruled out" takes its place and keeps the operator's `off`.
**Migration**: None. No release had the earlier behavior.
