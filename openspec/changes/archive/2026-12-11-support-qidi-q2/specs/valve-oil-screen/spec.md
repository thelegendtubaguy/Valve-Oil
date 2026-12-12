## MODIFIED Requirements

### Requirement: One touchscreen app at a time, chosen by the operator
While Valve Oil is installed, exactly one of QIDI's app and the VO screen SHALL run on the touchscreen, the one the operator chose. The operator SHALL be able to change the choice from the VO screen and from VO UI, and from nowhere else, and the choice SHALL hold across reboots, updates, QIDI firmware updates, and power cuts, except that where the VO screen is not offered an install or update SHALL record QIDI's app. The VO screen SHALL be offered on an 800x480 or 480x272 touchscreen.

#### Scenario: Installed
- **WHEN** an install finishes without the operator keeping QIDI's app at the install prompt or with `--keep-stock-screen`, and the printer reboots
- **THEN** the touchscreen shows the VO screen, QIDI's app is on the printer but not running, and VO UI shows the VO screen as chosen

#### Scenario: Installed on a Q2
- **WHEN** an install or update on a Q2 finds no touchscreen app on record and the operator doesn't choose the VO screen
- **THEN** QIDI's app is recorded as chosen and stays on the touchscreen

#### Scenario: A touchscreen of another size
- **WHEN** an install or update finds a touchscreen that is neither 800x480 nor 480x272
- **THEN** the VO screen is not asked about or installed, QIDI's app is recorded as chosen and stays on the touchscreen, the run says so when the VO screen was chosen or asked for, and a switch to the VO screen is refused with that reason

#### Scenario: Updated from a version without the VO screen
- **WHEN** a printer other than a Q2, with no touchscreen app on record, updates to a release with the VO screen, over SSH, with `--yes`, from Update now, or as an automatic update, without `--keep-stock-screen`
- **THEN** the VO screen is recorded as chosen without asking and takes the touchscreen when the update ends, never while a print is running, paused, or starting, and it falls back to QIDI's app like any other VO screen that can't run

#### Scenario: Switched from either UI
- **WHEN** an operator switches the touchscreen from the VO screen or from VO UI while no print is running
- **THEN** the other app takes the touchscreen, only it runs, and it is still the app on the screen after a reboot, a Valve Oil update, an automatic update, and a QIDI firmware update

#### Scenario: Switch refused during a print
- **WHEN** an operator asks to switch while a print is running, paused, or starting, or while an install, update, or QIDI firmware update is in progress
- **THEN** the switch is refused with the reason, and the app on the screen keeps running

#### Scenario: The app that isn't chosen is started
- **WHEN** something starts or restarts the app that isn't chosen, such as Fluidd's service control or a QIDI firmware update
- **THEN** that app does not start, and the chosen app keeps running on the touchscreen

#### Scenario: Uninstall
- **WHEN** Valve Oil is uninstalled from SSH, VO UI, or the VO screen
- **THEN** QIDI's app takes the touchscreen once the uninstall has finished its other work, and no VO screen service remains
