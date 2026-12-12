## MODIFIED Requirements

### Requirement: Lossy MCU links are reported
Valve Oil's configuration SHALL report an MCU whose commands Klipper keeps resending after Klipper is ready, before the losses grow into a stall that stops a print, and SHALL keep a printer warning naming it until its link has gone an hour without a resend or Klipper restarts. It SHALL NOT pause or stop a print for it.

#### Scenario: Klipper keeps resending an MCU its commands
- **WHEN** Klipper's resends to one MCU, by its serial counters read once a second, come in 3 or more separate runs of readings within 10 minutes
- **THEN** the console and `klippy.log` name the MCU, how many runs the last 10 minutes held and how many Klipper has had since it started, and say to reseat the board's cable and, if it keeps happening, to replace the cable or contact QIDI support
- **AND** while the link stays that way, the report comes again at most once an hour
- **AND** Diagnostics reports each such report with the MCU and its count

#### Scenario: A lossy MCU stays warned about
- **WHEN** an MCU's link has been reported lossy
- **THEN** the printer warnings name the MCU and give the same advice at once, whether a print runs, is paused, or none runs
- **AND** the warning goes once an hour passes without a resend to that MCU, or when Klipper restarts

#### Scenario: Occasional resends or a stall
- **WHEN** an MCU's resends come in fewer than 3 runs in any 10 minutes, or all come during a reported command stall
- **THEN** no lossy link is reported and no printer warning is raised
