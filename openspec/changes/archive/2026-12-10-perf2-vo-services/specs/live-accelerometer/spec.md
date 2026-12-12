## MODIFIED Requirements

### Requirement: Live view never runs during a print or unattended
The live view SHALL NOT start while a print is printing or paused, and it SHALL stop when one starts. It SHALL start again within 10 seconds after the print ends while Motion stays open. A live view with no test or hold running SHALL pause after 10 minutes until the operator resumes it. Tests and holds SHALL keep running however the viewer behaves.

#### Scenario: A print starts while Motion is open
- **WHEN** a print starts while the live view streams
- **THEN** the stream stops, and Motion says the live view waits for the print to end

#### Scenario: A print ends while Motion is open
- **WHEN** a print ends, completes, or is cancelled while Motion waits for it
- **THEN** the stream starts again within 10 seconds

#### Scenario: Left open for a long time
- **WHEN** Motion has streamed for 10 minutes with no test or hold running
- **THEN** the stream pauses, and Motion offers to resume it
