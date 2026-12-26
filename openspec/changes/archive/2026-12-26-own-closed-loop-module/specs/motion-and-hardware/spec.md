## ADDED Requirements

### Requirement: Closed-loop drivers are set up before X and Y home
On printers with closed-loop X/Y drivers, Valve Oil SHALL put each driver in working mode and give it the run current, homing current, microsteps and homing thresholds from `printer.cfg` as Klipper starts, and SHALL check what the driver then holds. Each X or Y home SHALL check both drivers again first, and SHALL NOT move X or Y while one doesn't answer. A driver that doesn't answer SHALL NOT keep Klipper from starting.

#### Scenario: Klipper starts
- **WHEN** Klipper starts or restarts and both drivers answer and report no fault
- **THEN** both have their settings from `printer.cfg`, whatever they held before, when Klipper reports ready
- **AND** neither is rebooted

#### Scenario: A driver has another run current stored
- **WHEN** a driver on firmware `03.01.10.13` or `03.01.10.15` boots on a run current other than `printer.cfg`'s, and is then set up
- **THEN** the one from `printer.cfg` is stored in the driver, which starts on it the next time it boots
- **AND** the homing current is never stored as the run current

#### Scenario: A driver doesn't answer as Klipper starts
- **WHEN** one or both drivers don't answer, or answer only some requests, while Klipper starts
- **THEN** Klipper reports ready no more than 5 seconds later than it would have

#### Scenario: A home finds a driver with other settings
- **WHEN** X or Y homes and a driver holds other settings, because it wasn't answering as Klipper started, rebooted, had its firmware updated, or was left in homing mode
- **THEN** the driver is set up before X or Y moves, and the home goes on

#### Scenario: A home finds a driver that doesn't answer
- **WHEN** X or Y homes and a driver doesn't answer, or a driver's firmware is being updated
- **THEN** the home fails before X or Y moves, with an error that names the driver and says to check its motor's cable, or to wait for the update
- **AND** this is so whether or not the homing guard is on

#### Scenario: A home finds a driver that keeps its motor off
- **WHEN** X or Y homes for the first time since Klipper started or the motors were turned off, and a driver on firmware `03.01.10.15` still keeps its motor off after an overcurrent
- **THEN** the driver is rebooted and set up before X or Y moves, and the home goes on
- **AND** if it still keeps its motor off, the home fails before X or Y moves, with an error that names the motor and says to turn the printer off and on

#### Scenario: A driver won't take its settings
- **WHEN** a driver answers but refuses a setting, or still holds other values after three tries
- **THEN** the console and `klippy.log` name the driver, the values sent and the values it holds, and the printer can still home
- **AND** later homes don't say so again unless the values it holds change

#### Scenario: Currents set from the console
- **WHEN** a console command such as `SET_OPERATING_CURRENT` changes a driver's setting
- **THEN** homes keep that value until Klipper restarts, when the driver gets `printer.cfg`'s again

#### Scenario: A driver stops answering during a print
- **WHEN** a driver stops answering during a running or paused print and then answers again
- **THEN** the print isn't stopped for it, and nothing is written to the driver until X or Y next homes

#### Scenario: Driver firmware update
- **WHEN** a driver's firmware is being updated
- **THEN** neither driver is sent anything but the update, and the update's progress and result, and the driver's new version, are reported as QIDI's Klipper reports them

### Requirement: Closed-loop drivers report their temperature and stored faults
On printers with closed-loop X/Y drivers, Klipper's status SHALL give each driver's temperature in °C, with the motor on or off, and the faults stored in the driver. A driver that doesn't answer SHALL have neither, and SHALL NOT be shown with its last temperature or as having no faults. Reading them SHALL NOT delay a home or stop a print.

#### Scenario: Temperature during a print
- **WHEN** a print runs on a Max 4
- **THEN** each driver's temperature is updated about every 10 seconds, apart from while X or Y homes

#### Scenario: Driver stops answering
- **WHEN** a driver stops answering
- **THEN** its temperature is empty until it answers again

#### Scenario: Stored faults
- **WHEN** Klipper has started and a driver has an overcurrent stored in it
- **THEN** the status and one `klippy.log` line name overcurrent among that driver's stored faults, and Klipper keeps running

### Requirement: Closed-loop driver faults stop Klipper
On printers with closed-loop X/Y drivers, Klipper SHALL shut down when a driver reports overcurrent, phase loss, overvoltage, undervoltage, a position error out of tolerance, an encoder fault or overheating. The console, the VO screen and Valve Oil UI SHALL name the motor and the fault and say what to do. Missed, garbled or unknown replies SHALL NOT shut Klipper down.

#### Scenario: Fault while Klipper runs
- **WHEN** a driver reports one of those faults, during a print or not
- **THEN** Klipper shuts down, and a print in progress ends
- **AND** the console shows an error naming the motor, the fault and what to do, and the VO screen and Valve Oil UI show the same text for as long as Klipper is stopped

#### Scenario: Overcurrent on driver firmware 03.01.10.15
- **WHEN** a driver reports status 9, as firmware `03.01.10.15` does for an overcurrent
- **THEN** Klipper shuts down as above, naming overcurrent

#### Scenario: Fault while X or Y homes
- **WHEN** a driver reports a fault during an X or Y home, and the home fails
- **THEN** Klipper shuts down as above, naming the motor and the fault, rather than only failing the home

#### Scenario: Fault as Klipper starts
- **WHEN** a driver reports a fault as Klipper starts
- **THEN** the driver is rebooted once, the console says so, and Klipper shuts down as above if the driver reports a fault again

#### Scenario: Driver stops answering
- **WHEN** a driver misses four status requests in a row
- **THEN** Klipper keeps running and goes on asking, the driver's status shows it isn't connected, and the printer warnings report it until it answers

#### Scenario: Unknown status
- **WHEN** a driver reports a status with no known meaning
- **THEN** Klipper keeps running, the driver shows as not ready, and the printer warnings report it if it lasts

#### Scenario: Garbled reply
- **WHEN** a reply from a driver has a wrong checksum or length
- **THEN** it's ignored, and the request counts as unanswered

## MODIFIED Requirements

### Requirement: Position-error replies stay out of klippy.log
On printers with closed-loop X/Y drivers, `klippy.log` SHALL get no line for each position-error or temperature reply, and SHALL get one for every other reply from a driver.

#### Scenario: Position-error replies stay out of klippy.log
- **WHEN** a closed-loop X/Y driver answers a position-error query, the monitor's or another's
- **THEN** `klippy.log` gets no `$0x39` line for it, and every reader of the reply still gets it
- **AND** a driver's regular temperature replies get no line either
- **AND** other replies are logged by their function code, such as `$0x37`, `$0x40`, `$0x55`, and `$0x56`, and so are each driver's version, setup, upgrades, faults, and silences
