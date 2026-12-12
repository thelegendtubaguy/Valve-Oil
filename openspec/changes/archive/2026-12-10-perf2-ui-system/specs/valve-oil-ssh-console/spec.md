## ADDED Requirements

### Requirement: The console doesn't keep calling an absent service unseen
When the console's service doesn't answer, the console SHALL keep trying only while its window shows on a visible page, and SHALL try again when it's opened or the page is shown. A shell the page had in the last 10 minutes SHALL be sought regardless, so it isn't left to end.

#### Scenario: Service missing, window closed
- **WHEN** the console said the service is unavailable and the operator closed its window
- **THEN** the page stops trying, and opening the window tries again

#### Scenario: Connection lost with a shell running
- **WHEN** the connection drops while a shell runs and the window is closed
- **THEN** the console reconnects to the same shell as soon as the service answers
