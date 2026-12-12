## MODIFIED Requirements

### Requirement: Unattended work needs no password
Valve Oil's automatic updates, the QIDI firmware update continuing after a restart, USB installs, the printer restart Valve Oil schedules after an install, update, or uninstall, and the actions Valve Oil UI starts (**Update now**, **Uninstall**, add-on changes, and the Wi-Fi scan) SHALL work whatever the `qidi` password is, and whether or not `sudo` accepts `qidi`. Valve Oil SHALL NOT store the password anywhere.

#### Scenario: Password changed
- **WHEN** an operator has changed the `qidi` password, from Valve Oil UI or over SSH
- **THEN** automatic updates, **Update now**, **Uninstall**, add-on changes, and the Wi-Fi scan still work, and the printer still restarts after an install or update that needs it, once it is idle

#### Scenario: Install over SSH with a changed password
- **WHEN** an operator runs an install or update over SSH as `qidi` and the password isn't QIDI's default
- **THEN** the installer asks for the password for its own steps, as before, and the restart it schedules asks for nothing

#### Scenario: A Q2 whose mks password was changed
- **WHEN** an operator runs an install or update over SSH as `qidi` on a Q2 whose `mks` password isn't QIDI's default
- **THEN** it asks for the `mks` password once for its own steps, a run that can't ask stops where it needs root, and the restart it schedules asks for nothing

### Requirement: The operator changes the password from Valve Oil UI
Valve Oil UI SHALL let the operator change the `qidi` password after entering the current one. It SHALL refuse an empty or weak new password, and the password SHALL never appear in logs, status, or support bundles.

#### Scenario: Wrong current password
- **WHEN** an operator enters a wrong current password
- **THEN** the password stays as it was and Valve Oil UI says the current password was wrong

#### Scenario: Password changed from Valve Oil UI
- **WHEN** an operator enters the current password and an acceptable new one
- **THEN** the `qidi` password is the new one, for SSH logins and, where `qidi` may use `sudo`, for sudo
