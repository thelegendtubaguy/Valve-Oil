## MODIFIED Requirements

### Requirement: Klipper main-loop health
Valve Oil's Box flows SHALL leave no timer registered once they end. Valve Oil's configuration SHALL warn when Klipper's timers pile up or its main loop stays saturated, SHALL report Klipper's recent load when an endstop sync fails, and SHALL log MCU commands that Klipper sends too late to take effect on time.

#### Scenario: Timers pile up or the main loop stays busy
- **WHEN** Klipper's timer count grows 50 or more past its count a minute after starting, or its main thread stays at least 45% busy for five minutes
- **THEN** the console and `klippy.log` say so, at most once an hour for each

#### Scenario: Many Box loads in one Klipper session
- **WHEN** a print runs hundreds of QIDI Box loads
- **THEN** Klipper's timer count stays near its count after starting

#### Scenario: Load-cell check still in use
- **WHEN** a Box load's load-cell check runs
- **THEN** its timer runs until the check ends, by the load cell feeling the filament or by its limits, and is then unregistered

#### Scenario: Endstop sync timeout
- **WHEN** a homing move fails with `Communication timeout during homing`, or a load-cell probe move fails with `WEIGHT sensor error`, QIDI's report of a failed endstop sync
- **THEN** the console and `klippy.log` name the MCUs involved, the MCUs whose sync timed out, and for each MCU the largest gap between its status reports by its own clock and by Klipper's receive time, along with Klipper's main-thread load and largest timer delay over the previous 10 seconds and the timer count
- **AND** the console also gives, for each MCU, the least time it had left before its timeout when Klipper read the report that renews it and whose report that was, the longest time a report took from the MCU to Klipper, and any retransmits, invalid bytes, or serial-port errors during the sync
- **AND** `klippy.log` lists each MCU's last status reports with their receive and send spacing, and how often Klipper's threads were preempted and the per-CPU serial and USB interrupt and softirq counts during the sync
- **AND** the error is otherwise unchanged

#### Scenario: Passing endstop syncs
- **WHEN** homing or probing moves pass their endstop syncs
- **THEN** once none has run for 3 seconds, `klippy.log` gets one line for them with the sync count and, for each MCU, the least time it had left before its timeout, whose report renewed it, the longest report delay, and any link errors
- **AND** the console gets nothing

#### Scenario: Late MCU command
- **WHEN** Klipper sends an MCU a command whose format has a `clock` or `report_clock` parameter, through Klipper's Python command wrappers, and that clock is less than 5 ms ahead of the MCU's estimated time, or of the clock of an earlier command it is held behind, or 2^31 MCU ticks or more ahead, which the MCU's 32-bit clock reads as past
- **THEN** `klippy.log` gets a warning naming the MCU, the command, how many ms late or ahead it is, for one too far ahead how far the MCU's clock reaches, and the Python calls that sent it, at most once every 10 s for each MCU and command, with a count of the ones in between
- **AND** the command is sent unchanged, and commands without a clock parameter are not checked

### Requirement: Background actions wait for what the printer is doing
A Valve Oil timer, delayed command, or event handler that moves, heats, sets a fan, or acts on a print SHALL check the printer's state when it runs, not when it was scheduled. It SHALL leave a print, a probe, a home, and another flow's motors alone, except the listed safety stops.

#### Scenario: Background work comes due during homing or probing
- **WHEN** a background action comes due while the printer homes or probes
- **THEN** it doesn't move the toolhead or a motor the probe uses, and Klipper doesn't shut down

#### Scenario: Background work comes due during a print
- **WHEN** a background action comes due while a print is running, paused, or ending, or during a Box flow
- **THEN** it doesn't start, pause, resume, or end the print, or move what the print or flow is using, except the step-loss monitor's stops, the pause timeout's cancel, the Box feed's pause for a tangled spool, the continue from another slot after a tangle where the operator set it to, and `box_spool_roll` turning empty slots on their own queue

#### Scenario: Between prints and after a restart
- **WHEN** a background action comes due after a print ends with the part on the bed, or after Klipper restarts with a print paused
- **THEN** it doesn't home or probe Z, and a resume starts at the print's height with filament at the toolhead
