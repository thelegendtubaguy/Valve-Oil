## MODIFIED Requirements

### Requirement: Unattended work needs no password
Valve Oil's automatic updates, the QIDI firmware update continuing after a restart, USB installs, the printer restart Valve Oil schedules after an install, update, or uninstall, and the actions Valve Oil UI starts (**Update now**, **Uninstall**, add-on changes, and the Wi-Fi scan) SHALL work whatever the `qidi` password is, and whether or not `sudo` accepts `qidi`. Valve Oil SHALL NOT store the password anywhere.

#### Scenario: Password changed
- **WHEN** an operator has changed the `qidi` password, from Valve Oil UI or over SSH
- **THEN** automatic updates, **Update now**, **Uninstall**, add-on changes, and the Wi-Fi scan still work, and the printer still restarts after an install or update that needs it, once it is idle

#### Scenario: Install over SSH with a changed password
- **WHEN** an operator runs an install or update over SSH as `qidi` and the password isn't QIDI's default
- **THEN** the installer asks for the password for its own steps, as before, and the restart it schedules asks for nothing
