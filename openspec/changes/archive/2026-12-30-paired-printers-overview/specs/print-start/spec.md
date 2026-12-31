# Spec Delta

## ADDED Requirements

### Requirement: A running print warns when its spool may not last
Where the weights are known, both UIs SHALL warn while a print runs that its spool, with the ones that take over from it, may have less left than the rest of the print needs, and SHALL say how much is left and how much is needed where there is room. The warning SHALL NOT pause the print. Nothing SHALL be said about a print that several slots feed, since how much of each is still to come isn't known.

#### Scenario: Too little left
- **WHEN** a print from 1B still needs 65 g, 1B has 41 g left, and nothing takes over from it
- **THEN** both UIs say that 1B may run out, and the print goes on

#### Scenario: A spool takes over
- **WHEN** 1B has 41 g left of the 65 g needed and 1C, with 500 g, takes over from it
- **THEN** nothing is said

#### Scenario: Several filaments
- **WHEN** a print from 1A and 1B is halfway
- **THEN** nothing is said about either spool
