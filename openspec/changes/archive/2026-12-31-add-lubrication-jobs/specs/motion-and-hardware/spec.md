# Spec Delta

## ADDED Requirements

### Requirement: The printer gets ready for a lubrication job
To get ready for oiling its rods or greasing its screws, the printer SHALL home the axes that aren't homed, X and Y together before Z, then park the toolhead at the waste chute the way every chute move goes. Only then SHALL the bed move, up to just below the nozzle's height for the screws, and to the middle of its travel for the rods unless it is lower. The nozzle, bed, and chamber targets SHALL stay as they were.

#### Scenario: Ready for the screws
- **WHEN** an operator gets an idle printer ready to have its screws greased
- **THEN** the printer homes, the toolhead parks at the chute, and the bed then goes up and stays there

#### Scenario: Ready for the rods
- **WHEN** an operator gets an idle printer ready to have its rods oiled
- **THEN** the printer homes, the toolhead parks at the chute, and the bed goes halfway down

### Requirement: The motors stay on during a lubrication job
Once the printer is ready for a lubrication job, the motors SHALL stay on, so that the toolhead and the bed stay where they are, until the job is recorded, a print starts, or 30 minutes pass without a move.

#### Scenario: The operator takes a while
- **WHEN** the operator works for 10 minutes after the printer got ready
- **THEN** the next move starts from where the printer stands, without homing again

#### Scenario: Left open
- **WHEN** 30 minutes pass without a move
- **THEN** the motors turn off as after any move, nothing is recorded, and the job starts with getting ready again

### Requirement: The printer spreads oil along the X and Y rods
Once ready, the printer SHALL spread the oil on request, sliding the toolhead back and forth along X and along Y several times at no more than its homing speed, then parking it at the waste chute again. On every printer the sweeps SHALL stay in front of the area behind the bed and off the cutter's side of the bed.

#### Scenario: Oil spread
- **WHEN** the operator starts spreading the oil and the sweeps finish
- **THEN** the toolhead has slid along both axes without going to the cutter's side, or behind the bed other than at the chute, and the rods are recorded as oiled

#### Scenario: Stopped partway
- **WHEN** the operator stops the sweeps
- **THEN** the toolhead slows to a stop within a second and stays there, and the rods aren't recorded as oiled

#### Scenario: The page closes or loses its connection
- **WHEN** the client that started the sweeps closes or loses its connection
- **THEN** the sweeps carry on to their end and are recorded, and any client can stop them meanwhile

### Requirement: The printer moves the bed for greasing its screws
Once ready, the printer SHALL lower the bed to near the bottom of its travel and raise it again, one move for each request, at the speed the printer's own bed moves use, with the toolhead still at the waste chute. The screws SHALL be recorded as greased once the bed has gone down and come back up.

#### Scenario: Down and up
- **WHEN** the operator greases what shows, lowers the bed, greases the rest, and raises the bed again
- **THEN** each move waits for its own request, and the screws are recorded as greased when the second one ends

#### Scenario: Left down
- **WHEN** the operator lowers the bed and leaves it there
- **THEN** the screws aren't recorded as greased

#### Scenario: Stopped partway
- **WHEN** the operator stops the bed
- **THEN** it slows to a stop within a second, and the same move is offered again

### Requirement: Lubrication moves run only between prints
The printer SHALL refuse a lubrication move, with a message that says why, while a print is printing or paused, while filament dries on the bed, while a QIDI Box flow runs or waits, while the installer holds its lock, and when the printer isn't ready for that job or another of its moves comes first. A refused move SHALL move nothing. A print started during a lubrication move SHALL start after it ends.

#### Scenario: A print is paused
- **WHEN** a lubrication move is asked for while a print is paused
- **THEN** it is refused, nothing moves, and the print resumes as before

#### Scenario: Both screens ask for the same move
- **WHEN** Valve Oil UI and the VO screen both ask to spread the oil before the first request has started
- **THEN** the oil is spread once, and the second request is refused

### Requirement: A lubrication move that doesn't finish records nothing
A lubrication move that is stopped, fails, or is cut short by Klipper SHALL record nothing. A stop during a home SHALL take effect once the home has ended.

#### Scenario: Stopped while homing
- **WHEN** the operator stops the printer while it homes to get ready
- **THEN** it finishes homing, and neither the toolhead nor the bed moves after that

#### Scenario: Klipper stops during a move
- **WHEN** Klipper stops or restarts during a lubrication move
- **THEN** nothing moves again by itself, and the job keeps its earlier date

### Requirement: The printer keeps when it was lubricated
The printer SHALL keep, for the rods and for the screws, when they were last done and how often to remind of them, through a Klipper restart, a power cut, an update, and a reinstall. An operator SHALL be able to record a job as done without moving anything, and undo the last record.

#### Scenario: Valve Oil is updated
- **WHEN** Valve Oil is updated or installed again
- **THEN** both jobs keep their dates and reminders

#### Scenario: Recorded by mistake
- **WHEN** the operator records a job as done and then undoes it
- **THEN** the job has its earlier date again, and is due if it was

### Requirement: The operator chooses how often to be reminded
The reminder SHALL be 2 weeks, 4 weeks, or 2 months for the rods, 1, 2, or 3 months for the screws, or never. It SHALL start at 4 weeks and 3 months on every printer.

#### Scenario: Reminder off
- **WHEN** the operator sets a job's reminder to never
- **THEN** the job is never due, and its last date stays

### Requirement: A lubrication job is due after its time and a print
A job SHALL be due once its time has passed since it was last done or skipped, and only if the printer has started a print since it was last done.

#### Scenario: An idle printer
- **WHEN** the rods were oiled 10 weeks ago and nothing has printed since
- **THEN** oiling the rods isn't due, and it becomes due when a print starts

#### Scenario: First install on an older printer
- **WHEN** Valve Oil with this feature is first installed on a printer in use for a year
- **THEN** neither job is due that day, and both say that no date is recorded

#### Scenario: Skipped
- **WHEN** a due job is skipped
- **THEN** it isn't due again until its whole time has passed once more, and its last date stays

#### Scenario: The printer's clock is wrong
- **WHEN** the clock reads earlier than a job's last date, as before the printer has set its time after a power cut
- **THEN** the job isn't due, and its date stays

## MODIFIED Requirements

### Requirement: Motors off between prints
Valve Oil configuration SHALL turn the motors off with `M84` once nothing has moved or run for the minutes `vo_motors_off_minutes` sets, unless a print is running or paused, and the console SHALL say so. It SHALL NOT change heaters, fans, or QIDI's idle timeout, and SHALL NOT move the bed first.

#### Scenario: Idle after a move
- **WHEN** a home, a manual move, or a calibration ends and nothing moves or runs for the set minutes with no print running or paused
- **THEN** `M84` runs once and the console says the motors are off
- **AND** heater targets and fan speeds are unchanged

#### Scenario: Activity restarts the count
- **WHEN** something moves or a command runs before the time is up
- **THEN** the count starts again after it ends

#### Scenario: A print in progress
- **WHEN** a print is running or paused
- **THEN** the motors stay on however long nothing moves

#### Scenario: Something may still need the motors
- **WHEN** the time is up while a command runs, a manual Z calibration is open, the printer is ready for a lubrication job, QIDI's Box code runs a flow or a tool change, or a Box slot motor is still turning
- **THEN** the motors turn off only once that has ended

#### Scenario: Motors already off
- **WHEN** every motor is already off when the time is up
- **THEN** nothing runs and the console says nothing
