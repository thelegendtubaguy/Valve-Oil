# Spec Delta

## MODIFIED Requirements

### Requirement: Notification addresses stay on the printer
The addresses, which hold tokens and passwords, SHALL be readable only by the printer's own user and by the paired printers that share notification services with it. Valve Oil UI, the logs, and the support bundle SHALL NOT show one whole. Uninstall SHALL keep them for a later install and remove everything else notifications put on the printer. A printer with no service set up and no paired printer sharing alerts SHALL NOT be followed for notifications.

#### Scenario: Looking at a service set up before
- **WHEN** an operator opens a service to edit it
- **THEN** its address shows with its secrets masked, and saving without a new address keeps it

#### Scenario: A service from a paired printer
- **WHEN** an operator opens a service that was set up on a paired printer
- **THEN** its address shows with its secrets masked there too
