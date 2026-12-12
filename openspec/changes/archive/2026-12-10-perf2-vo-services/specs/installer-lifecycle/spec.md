## MODIFIED Requirements

### Requirement: The add-ons page reads add-ons' state without repeating work
The add-ons service SHALL keep the add-on list it read across its own restarts and the printer's, while the package, the add-ons' folders and records, the unit files, and the paths of add-ons installed outside Valve Oil stay as they were and the service's program is the same. Add-ons' service states SHALL be at most 9 seconds old, Tailscale's and ZeroTier's connection state at most 25 seconds old, and both SHALL be current after an action or an add-on change.

#### Scenario: The printer starts with nothing changed
- **WHEN** the add-ons service starts and the list it kept was read by the same program from what is on disk now
- **THEN** it answers with that list at once, without running `addons.sh list`
- **AND** a changed package, add-on, or unit, a change at a path an add-on installed outside Valve Oil uses, or another program build, reads the list again as at a first start
- **AND** other changes in the home folder, such as a shell's history or an upload, don't

#### Scenario: An add-on's service stops
- **WHEN** an installed add-on's service stops or fails after the list was read
- **THEN** the list the page gets shows the service's state now within 9 seconds

#### Scenario: Several viewers or a running change
- **WHEN** the page is polled often, because a change runs or more than one page is open
- **THEN** systemd is asked for the add-ons' service states at most once in 9 seconds, and Tailscale's and ZeroTier's programs at most once in 25 seconds
- **AND** their actions (log in, log out, join, leave) and finished add-on changes are followed by a fresh answer
