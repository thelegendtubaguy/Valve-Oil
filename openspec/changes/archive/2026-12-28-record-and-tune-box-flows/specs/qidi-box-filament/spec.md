# Spec Delta

## ADDED Requirements

### Requirement: Cuts are counted
The printer SHALL count every press of the filament cutter, by hand, in a Box flow, and in a print, in total and since the operator last replaced the blade. Both counts SHALL last across restarts and updates. Valve Oil UI and the VO screen SHALL show them in their settings and offer Blade replaced once the blade in use has cut, which starts the second count again. Counting SHALL NOT fail a cut.

#### Scenario: Cuts add up
- **WHEN** a print with 40 filament changes ends and the operator then cuts once by hand
- **THEN** both counts are 41 higher on both UIs

#### Scenario: A new blade
- **WHEN** the operator presses Blade replaced and confirms
- **THEN** the count since the blade was replaced is 0, both UIs say when it was replaced, and the total stays

#### Scenario: A cut that stops with an error
- **WHEN** a cut presses the cutter and then stops with an error
- **THEN** it counts as a cut

#### Scenario: A printer updated to this release
- **WHEN** a printer that has made cuts before gets this release
- **THEN** both counts start at 0, and from the first cut on both UIs say when counting started
