# Spec Delta

## MODIFIED Requirements

### Requirement: Motors off setting
The saved variable `vo_motors_off_minutes` SHALL be `0`, `5` (the default), `10`, `30`, or `60`, and any other value SHALL count as `5`. A change SHALL apply from the next move or command. Valve Oil UI and the VO screen SHALL show it in Settings as Never, 5, 10, 30, and 60 minutes.

#### Scenario: Never
- **WHEN** `vo_motors_off_minutes` is `0`
- **THEN** the motors stay on until QIDI's idle timeout or the end of a print turns them off

#### Scenario: A value the settings don't offer
- **WHEN** `vo_motors_off_minutes` is `15`
- **THEN** the motors turn off after 5 minutes, and Valve Oil UI and the VO screen show 5 minutes
