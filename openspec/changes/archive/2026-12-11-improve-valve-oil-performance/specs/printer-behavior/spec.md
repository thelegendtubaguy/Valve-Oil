# Spec Delta

## ADDED Requirements

### Requirement: Z homing's check stops
After Z homes, QIDI's check touches the bed twice and repeats while the two touches disagree by 0.03 mm or more. Valve Oil SHALL fail homing with an error after 10 such pairs in a row instead of repeating them without end, and SHALL keep QIDI's check and its re-zero of the bed sensor until then.

#### Scenario: The touches agree within 10 pairs
- **WHEN** a checking pair agrees within 0.03 mm before 10 pairs in a row have disagreed
- **THEN** Z homes as it does with QIDI's check

#### Scenario: The touches never agree
- **WHEN** 10 checking pairs in a row disagree by 0.03 mm or more
- **THEN** homing fails with an error saying how far the last pair disagreed, and Z isn't moved again
