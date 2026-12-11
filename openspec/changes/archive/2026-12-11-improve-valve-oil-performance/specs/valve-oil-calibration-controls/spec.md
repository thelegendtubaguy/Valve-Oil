# Spec Delta

## ADDED Requirements

### Requirement: Bed-soak history loads when it is needed
Tune's Bed tab SHALL load the newest matching bed-soak run needed by Setup and SHALL keep an active run current. It SHALL load older runs only after the operator opens Past runs, in bounded batches that preserve the existing order, open, and delete behavior.

#### Scenario: Operator opens Bed setup
- **WHEN** the Bed tab opens while Past runs is closed
- **THEN** Setup loads only the newest run for each bed and chamber target pair needed for its guidance
- **AND** older runs for the same pair are not downloaded

#### Scenario: Operator opens Past runs
- **WHEN** the operator opens Past runs
- **THEN** the remaining archive loads in bounded batches rather than one unbounded group
- **AND** runs keep the same newest-first order and can be opened or deleted as before

#### Scenario: A bed-soak test is active
- **WHEN** the current run receives new temperatures, meshes, or results
- **THEN** Tune refreshes that run with priority whether or not Past runs is open
- **AND** closing Past runs does not stop live progress or Setup's latest-run guidance
