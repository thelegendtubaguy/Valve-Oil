## ADDED Requirements

### Requirement: An open VO UI tab follows VO screen settings changed elsewhere
VO UI SHALL show a VO screen setting changed on the VO screen or in another browser without a reload, once the tab or the settings showing it are shown again a minute or more after VO UI last read them, or once Moonraker reconnects.

#### Scenario: Sleep set on the touchscreen while VO UI is open
- **WHEN** an operator chooses a sleep time on the VO screen while VO UI's Touchscreen settings are open in a browser tab, and switches back to that tab a few minutes later
- **THEN** VO UI shows the new sleep time without a reload
