## MODIFIED Requirements

### Requirement: Turning empty QIDI Box slots' spools while the Box heats
While a USB QIDI Box heater has a nonzero target, Valve Oil configuration SHALL turn each empty slot of that Box back 25 mm at 20 mm/s every 300 s, one slot at a time, starting 300 s after the target is set. A slot is empty only when its saved state is `0`, it is neither `slot_sync` nor `last_load_slot`, and its inlet sensor reads no filament. Turns SHALL NOT hold back or reorder toolhead motion.

#### Scenario: Box heat on during a print
- **WHEN** a print runs from a Box slot with that Box's heater target set, and other slots of the Box hold spools with no filament fed
- **THEN** each of those slots turns its spool every 300 s, scheduled on the slot motor's own motion queue after every step Klipper has already generated, and the print does not pause or slow
- **AND** slots with filament at the inlet, parked at the hub, or loaded do not move

#### Scenario: Turning switched off or not due
- **WHEN** the Box heater target is 0, the print is paused, or a Box flow or tool change is running
- **THEN** no slot of that Box starts a turn

#### Scenario: The motor after a turn
- **WHEN** a turn has run
- **THEN** the slot motor is disabled again if it was disabled, and a Box flow that starts during the turn waits for it to finish

### Requirement: QIDI Box humidity warning
When a print's Box print start (`BOX_PRINT_START EXTRUDER=`) or tool change (`T_MANAGER T=`) takes a QIDI Box slot whose filament type takes up moisture, while that Box's `aht20_f heater_box<N>` humidity is at or above `vo_box_humidity_threshold`, Valve Oil configuration SHALL warn in the console and as a printer warning, unless `vo_box_humidity_warning` is `0`. The print start or tool change SHALL run unchanged, and the check SHALL NOT wait, pause, stop, heat, or start drying.

#### Scenario: Moisture-sensitive filament in a humid Box
- **WHEN** a print's tool change takes slot 1C, whose filament type is PETG, while Box 1 reads 52 % humidity with the default warning level
- **THEN** the console and the printer warnings name Box 1, 1C, the filament, and 52 %
- **AND** the tool change and the print run as they would without the check

#### Scenario: No warning
- **WHEN** the slot's filament type is PLA, ABS, or ASA, the Box reads below the warning level, the tool prints from the external spool, the tool change comes outside a print, or `vo_box_humidity_warning` is `0`
- **THEN** nothing is said and no printer warning is raised

### Requirement: Start-up tag read leaves out untagged slots
The start-up tag read SHALL leave out each slot whose last two reads found no tag while filament was at its inlet and whose inlet sensor hasn't changed since, with a console line naming the slots. A read of the slot that names a tag, or a change of its inlet sensor while Klipper runs, SHALL return it to the start-up read, and the slot's own read SHALL stay unchanged.

#### Scenario: Slot read no tag
- **WHEN** Klipper starts and a slot whose last two reads found no tag still has its filament at the inlet
- **THEN** the start-up read neither feeds nor reads that slot
- **AND** the console names the slot and says to read its tag from the slot after a spool change with the printer off

#### Scenario: Spool changed while Klipper runs
- **WHEN** the slot's inlet sensor changes while Klipper runs
- **THEN** the next start-up read reads the slot

#### Scenario: One tagless read
- **WHEN** a slot's last read found no tag and the one before it named a tag, or there was none
- **THEN** the next start-up read reads the slot

#### Scenario: Box on QIDI's firmware
- **WHEN** a slot's Box no longer runs the Valve Oil Box firmware
- **THEN** the Box is left out of `box.cfg` until it's flashed, and the start-up read doesn't read its slots

#### Scenario: Tagged slot
- **WHEN** a slot's last read named a tag
- **THEN** the start-up read reads it at every start

#### Scenario: Read from the slot
- **WHEN** the operator reads a left-out slot's tag
- **THEN** the read feeds and reads the slot as before, and a tag it names returns the slot to the start-up read

## REMOVED Requirements

### Requirement: Startup tag read waits for the vendor Box controller
**Reason**: Valve Oil runs the start-up tag read itself once Klipper is ready, so it can't run before QIDI's controller.

**Migration**: See `qidi-box-motion` "Box tag reads".
