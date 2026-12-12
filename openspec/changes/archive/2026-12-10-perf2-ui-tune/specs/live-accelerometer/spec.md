## ADDED Requirements

### Requirement: A viewer connects only while the stream can run
Motion SHALL hold no connection to the live stream while a print is printing or paused, or after the stream has paused for being left unattended until the operator resumes it or a test starts. A page that is hidden SHALL close its connection within 5 seconds, and at once while it holds a frequency.

#### Scenario: Motion open through a print
- **WHEN** a print starts while Motion is shown, and runs for an hour
- **THEN** Motion says the live view waits for the print to end, and holds no connection to the live stream until the print ends, when the stream comes back

#### Scenario: Left open after the pause
- **WHEN** the stream has paused after 10 minutes with no test
- **THEN** Motion holds no connection until the operator presses Resume, which streams again
