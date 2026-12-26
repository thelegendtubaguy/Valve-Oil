# Spec Delta

## ADDED Requirements

### Requirement: Power-loss resume keeps the print's skew correction
The vendor power-loss resume of a print that was corrected for skew SHALL continue with the correction the print had, whatever is chosen or saved since, and the correction SHALL end with the print. A print that wasn't corrected when the power went off SHALL resume without correction, and a vendor resume that differs from the version this was written for SHALL run unchanged.

#### Scenario: Power lost during a corrected print
- **WHEN** a corrected print loses power and is resumed, after its profile was removed
- **THEN** the rest of the part lines up with the layers below

#### Scenario: Power lost during an uncorrected print
- **WHEN** a print without correction loses power, a profile is chosen, and the print is resumed
- **THEN** the rest of the part isn't corrected
