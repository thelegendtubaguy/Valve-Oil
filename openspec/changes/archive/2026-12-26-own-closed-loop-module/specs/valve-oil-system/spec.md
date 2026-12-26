## ADDED Requirements

### Requirement: The support bundle has the closed-loop drivers' stored faults
On a printer with closed-loop X/Y drivers, the support bundle's printer details SHALL name the faults stored in each driver, or say that there are none or that they couldn't be read.

#### Scenario: A bundle from a Max 4
- **WHEN** an operator downloads a support bundle from a Max 4 whose Y driver has an overcurrent stored
- **THEN** its printer details name overcurrent for Y and say X has no stored faults

#### Scenario: Klipper isn't running
- **WHEN** an operator downloads a support bundle while Klipper doesn't answer
- **THEN** the printer details say the stored faults couldn't be read, and the bundle downloads as usual
