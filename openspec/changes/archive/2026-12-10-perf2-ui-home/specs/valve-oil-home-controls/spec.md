## ADDED Requirements

### Requirement: The camera streams only while seen
Valve Oil UI's cameras on Home and on Tune SHALL stream only while the browser tab is shown and the camera is on screen or about to scroll onto it, and SHALL end their stream when they leave the page. A camera that comes back into view SHALL start streaming again on its own.

#### Scenario: Tab hidden or camera scrolled away
- **WHEN** the operator switches to another tab, or scrolls the camera off screen
- **THEN** the printer stops sending that camera's stream to the page
- **AND** coming back shows the live camera again without a reload

#### Scenario: Leaving Home
- **WHEN** the operator opens another screen
- **THEN** Home's camera stream ends

### Requirement: The light effect preview holds still during a print
Home's Fans and lights card SHALL animate its light effect previews only while the Light control tab is shown and on screen, and SHALL hold them still while a print is running or paused. Outside prints the previews SHALL move as the effects do.

#### Scenario: A print starts
- **WHEN** a print starts with the Light control tab shown
- **THEN** the previews stop moving and the real light carries on with its effect

#### Scenario: Between prints
- **WHEN** no print is running or paused and the Light control tab is shown
- **THEN** the previews move at the effect's speed

### Requirement: Quick input on steppers and sliders is kept
Valve Oil UI's − and + steppers SHALL step each click from the value the previous click asked for, show it at once, and send one change once the clicks stop. A slider SHALL keep the value being dragged, or set with arrow keys, when the printer reports a new value meanwhile, and SHALL send it when the drag or the keys end. A jog made before the printer reports the previous one SHALL be limited to the axis travel from where the previous jog went.

#### Scenario: Three quick clicks on a heater target
- **WHEN** the operator clicks + three times within a second on a nozzle target of 200 °C with 5 °C steps
- **THEN** the target shows 215 °C and the printer is set to 215 °C

#### Scenario: A print changes the fan mid-drag
- **WHEN** the operator drags the part fan's slider and the print changes the fan's speed before the release
- **THEN** the thumb stays where it is dragged and the release sets the fan to it

#### Scenario: Two quick jogs at the end of travel
- **WHEN** the operator jogs X by 25 mm twice within a second, ending past the axis maximum
- **THEN** the second jog stops at the axis maximum, or says the toolhead is at the end of travel, instead of failing as out of range
