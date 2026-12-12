## MODIFIED Requirements

### Requirement: QIDI Box heater refresh
Valve Oil's configuration SHALL give each USB QIDI Box heater QIDI's 5 s heater limit on the Box MCU, with QIDI's Klipper or Valve Oil's, and SHALL make it resend an unchanged output at most about one second after the last one it sent, so that a Klipper main-loop stall of up to about three seconds does not let that limit expire. Other heaters, their limits, and heater verification SHALL be unchanged.

#### Scenario: Steady Box heater through a host stall
- **WHEN** a Box heater holds a steady output, including full power, and Klipper's main loop stalls for up to about three seconds
- **THEN** the Box heater output is refreshed before its MCU limit expires and the Box stays connected

#### Scenario: Box heater limit on Valve Oil's Klipper
- **WHEN** Valve Oil's Klipper configures the Box MCUs
- **THEN** each Box heater's limit is 5 s, and the bed, chamber, and extruder heaters keep Valve Oil's Klipper's limit

#### Scenario: Other heaters keep Klipper's timing
- **WHEN** the extruder, bed, or chamber heater holds a steady output
- **THEN** it is resent on Klipper's normal schedule
