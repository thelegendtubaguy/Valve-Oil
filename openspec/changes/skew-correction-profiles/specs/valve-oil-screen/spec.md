# Spec Delta

## ADDED Requirements

### Requirement: Skew profile on the touchscreen
Settings → Printer on the VO screen SHALL offer Off and the saved skew profiles once there is a profile, with VO UI's command. Adding and removing profiles stays in VO UI, where a calculator's line can be pasted.

#### Scenario: Choosing a profile
- **WHEN** an operator chooses another skew profile on the VO screen
- **THEN** the next print uses it, and VO UI shows it chosen

#### Scenario: No profiles
- **WHEN** no skew profile is saved
- **THEN** the VO screen shows no skew setting
