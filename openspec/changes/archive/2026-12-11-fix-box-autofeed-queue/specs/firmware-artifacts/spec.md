## RENAMED Requirements

- FROM: `### Requirement: Box changes are limited to the shutdown fix, RFID commands, and reader wait bound`
- TO: `### Requirement: Box changes are limited to the shutdown fix, RFID commands, reader wait bound, and auto-feed fixes`

## MODIFIED Requirements

### Requirement: Box changes are limited to the shutdown fix, RFID commands, reader wait bound, and auto-feed fixes
The Box image SHALL be generated only from the pinned stock `02.03.01.21` application. It SHALL differ from it only in the shutdown fix, the RFID commands, the reader wait bound, the auto-feed fixes, the handler bodies and command-table entries that hold their code, and its data dictionary. The bundle MUST NOT contain a QIDI Box image; the installer generates the patched image on the printer.

#### Scenario: Patched Box handles a shutdown
- **WHEN** a Box running the patched image shuts down
- **THEN** it completes its shutdown handlers and reports the original shutdown reason instead of re-entering shutdown

#### Scenario: Reader stops answering during an exchange
- **WHEN** a Box reader stops raising its interrupt bits during an exchange, from any RFID command
- **THEN** the exchange ends 200 ms after its wait began as the reader's own timer timeout does, with error `0x20` and nothing received, and the Box keeps running instead of being reset by its watchdog
- **AND** while the reader answers, the exchange behaves exactly as stock

#### Scenario: Auto-feed with the slot motor idle
- **WHEN** the buffer signal asks for filament and the bound slot stepper has no steps to run
- **THEN** the feed runs exactly as stock, with the same messages at the same clocks and the same step clock afterwards

#### Scenario: Auto-feed behind a slot move Klipper queued ahead
- **WHEN** the buffer signal asks for filament while the bound slot stepper still has steps to run
- **THEN** no feed starts until the stepper has none left, a feed ends only once its own steps have run, and the Box's move queue holds at most one feed's chunks

#### Scenario: Auto-feed armed again or moved to another slot during a feed
- **WHEN** `mcb_auto_start` or `mcb_config_stepper` arrives while a feed runs, has all its steps queued, or is being aborted
- **THEN** the feed's queued steps are dropped, the slot's step clock and direction are put back to those saved when the feed started, and the slot motor is switched off, before the command does what it does on stock

#### Scenario: Auto-feed aborted once a feed's steps are all queued
- **WHEN** `mcb_auto_abort` arrives while a feed has all its steps queued
- **THEN** the feed is stopped and its slot's step clock put back as for a feed still queuing steps, and auto-feed is left disarmed

#### Scenario: Move queue full
- **WHEN** a step or PWM command finds no free move slot
- **THEN** the Box reports `Move queue overflow`, drops that command as stock does, and leaves interrupts masked or unmasked as they were before the command

### Requirement: Box RFID commands replace QIDI's unused reader commands
The `fm17550_select` and `fm17550_transceive` handlers built from `firmware/box-rfid/` SHALL replace the bodies of QIDI's `fm17550_write_card_cb`, `fm17550_init_cb`, and `fm17550_read_regs_cb`, and commands whose old bodies hold new code MUST be dispatched to `debug_nop`. The data dictionary SHALL differ from stock only in those commands and responses, without `sdio_set_speed` and `sdio_read_data_buffer`, and the version `02.03.01.21-valve-oil.3`, with matching `identify` length constants.

#### Scenario: Select reports any ISO14443A tag
- **WHEN** the host sends `fm17550_select` for a reader with a tag in its field, including a tag halted by an earlier read
- **THEN** the Box wakes the tag with WUPA, selects it through every cascade level, and returns status 1 with its ATQA, UID bytes, and SAK
- **AND** with no tag it returns status 0, and with an unresponsive reader status 2

#### Scenario: Transceive runs one reader exchange
- **WHEN** the host sends `fm17550_transceive` with Transceive or MFAuthent and a frame of 1 to 32 bytes
- **THEN** the Box runs that exchange on the selected tag and returns the reader's error flags, Status2, the received bit count, and at most 44 received bytes
- **AND** any other reader command or frame length is refused without touching the reader

#### Scenario: QIDI's read is unchanged
- **WHEN** QIDI's host software reads a tag with `fm17550_read_card_cb` and the reader answers
- **THEN** the Box behaves exactly as stock
