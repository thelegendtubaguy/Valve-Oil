# Spec Delta

## ADDED Requirements

### Requirement: Lubrication jobs under Control
Between prints, VO UI's Control and the VO screen's Control SHALL both offer Lubricate, with Oil the rods and Grease the screws, when each was last done, and the same names, wording, choices, and states. VO UI's Home SHALL also open both from the Toolhead card's menu.

#### Scenario: Not between prints
- **WHEN** a print is printing or paused, or filament dries on the bed
- **THEN** neither UI offers Lubricate or the jobs, and one that was open closes

### Requirement: A lubrication job offers one move at a time
A job SHALL say in a sentence or two what to do by hand, and offer the printer's next move, Get ready first, with Stop in its place while the printer moves. It SHALL also offer Already oiled or Already greased, and how often to remind. It SHALL have no numbered steps and nothing to tick off. While the nozzle or bed is hot, it SHALL say so with the temperature.

#### Scenario: Oiling the rods
- **WHEN** an operator opens Oil the rods, lets the printer get ready, oils the rods, and chooses Spread the oil
- **THEN** when it ends the job says the rods were oiled today, with Undo

#### Scenario: Greasing the screws
- **WHEN** an operator opens Grease the screws and the printer has got ready
- **THEN** the job offers to lower the bed, then to raise it, and then says the screws were greased today, with Undo

#### Scenario: Both UIs open
- **WHEN** a move runs that either UI or the console started
- **THEN** both UIs show it with Stop, and both show the new date when it is recorded

#### Scenario: Connection lost during a move
- **WHEN** a UI loses its connection to Moonraker or Klipper during a move, then gets it back
- **THEN** it shows the move with Stop if it still runs, or else the last date the printer has

### Requirement: A lubrication job's picture follows the printer
A job's picture SHALL follow the toolhead or the bed, and show which part of the rods or screws the printer has covered.

#### Scenario: The oil is spread
- **WHEN** the toolhead slides along the rods
- **THEN** the picture's toolhead moves with it, and the rods change from dry to oiled where it has passed

### Requirement: A lubrication job asks for a clear build plate
In VO UI and on the VO screen, Get ready SHALL ask whether the build plate is clear, after saying what the printer will do, and nothing SHALL move until the operator says the plate is clear. The later moves of the same job SHALL start without asking again.

#### Scenario: A finished print on the plate
- **WHEN** the operator chooses Not now
- **THEN** nothing moves, and the job stays open

### Requirement: Home says when a lubrication job is due
When a job is due, VO UI's Home and the VO screen's Home SHALL show one line with when it was last done, a button that opens the job, and a way to skip it this time. It SHALL show between prints, with a finished print too, and never as a dialog, a warning, or a notification. With both due, only the rods SHALL show. The last print, its name, and its actions SHALL stay complete beside it.

#### Scenario: Home asks about a print
- **WHEN** a job is due while Home asks whether the build plate is clear or whether to resume an interrupted print, or the VO screen shows a failed print's message
- **THEN** the line waits until that is gone

#### Scenario: A print finishes with the rods due
- **WHEN** a print finishes and oiling the rods is due
- **THEN** both Homes show the finished print with the line, before the operator closes it

#### Scenario: Nothing due
- **WHEN** neither job is due
- **THEN** Home shows nothing about lubrication

#### Scenario: Skipped on one UI
- **WHEN** the operator skips the job on either UI
- **THEN** the line goes from both

#### Scenario: Reminder off
- **WHEN** a job's reminder is set to never
- **THEN** Home never shows it, and the job stays under Control with its last date
