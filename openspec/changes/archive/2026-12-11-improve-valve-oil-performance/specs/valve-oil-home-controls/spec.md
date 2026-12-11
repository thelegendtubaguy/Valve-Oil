# Spec Delta

## MODIFIED Requirements

### Requirement: The light effect preview holds still during a print
Home's Fans and lights card SHALL animate its light effect previews only while the Light control tab is shown and on screen, and SHALL hold them still while a print is running or paused. Outside prints the previews SHALL move as the effects do, updating no more than 15 times a second. A preview that isn't animating SHALL draw once and then do no further animation or style work. When the browser asks for reduced motion, every preview SHALL stay still.

#### Scenario: A print starts
- **WHEN** a print starts with the Light control tab shown
- **THEN** the previews stop moving and the real light carries on with its effect

#### Scenario: Between prints
- **WHEN** no print is running or paused and the Light control tab is shown
- **THEN** the previews move at the effect's speed, color, brightness, and direction
- **AND** they update no more than 15 times a second

#### Scenario: Fans is the shown tab
- **WHEN** the operator leaves the Fans control tab shown for five seconds
- **THEN** the hidden light previews do not change their cells' styles or keep an animation loop running
- **AND** the card and the cards around it keep the same size and position

#### Scenario: Reduced motion is requested
- **WHEN** the browser reports `prefers-reduced-motion: reduce`
- **THEN** every light preview stays still on either tab
- **AND** the light controls and printer commands are unchanged
