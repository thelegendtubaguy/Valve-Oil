## MODIFIED Requirements

### Requirement: Transfers admit only known images and bootloaders
The tools SHALL program only the stock or patched application pinned for that board and the printer's target firmware, or QIDI's image the Box manifest lists as the one that target firmware's package carries, only through a bootloader of a validated build, and only with explicit write confirmation, using backups of that board's bootloader and application.

#### Scenario: Mainboard images per printer
- **WHEN** the tools program a mainboard
- **THEN** this project's mainboard build is offered only on the Max 4, and a Plus 5 mainboard receives only QIDI's stock image

#### Scenario: Box images per printer
- **WHEN** the Box tool programs a USB Box on a printer whose target firmware's package carries a Box image the manifest lists for it, as the Q2's carries `02.03.01.13`
- **THEN** it programs only the pinned Valve Oil Box build, QIDI's stock image that build is made from, or that listed image
- **AND** on a printer whose package carries the stock image the build is made from, the listed image is never programmed

#### Scenario: A transfer is not restarted
- **WHEN** a transfer's start command or first data packet is not acknowledged
- **THEN** the tool does not resend it, because the bootloader's write position only rewinds at reset

#### Scenario: Known image through an admitted bootloader
- **WHEN** the image, backups, and write confirmation are valid and the installed bootloader matches its backup
- **THEN** the tool resets the board into its bootloader and transfers the image in acknowledged 1 KiB packets

#### Scenario: Unknown input
- **WHEN** the image, backup, confirmation, or bootloader identity is not admitted
- **THEN** no reset or erase command is sent

#### Scenario: Bootloader differing from a validated build only in inert bytes
- **WHEN** a bootloader's SHA-256 matches no validated build, but it matches one once the bytes the manifest declares inert for that build (bytes the build never reads or runs) are put back to the build's values
- **THEN** the board is admitted, flashed, and rescued as that build, its report names the build it matched, and a bootloader with any other byte changed is not admitted

### Requirement: Earlier Box and mainboard builds are updated from QIDI's stock image
A Box or mainboard application that matches an earlier build of this project, QIDI's image of an earlier board version listed in the manifest as a predecessor, or QIDI's image the manifest lists as the one a printer's package carries, each by exact size and SHA-256, SHALL be admitted for backups and replaced with the image pinned for the printer's target firmware, made from QIDI's stock application for that board. A predecessor image MUST NOT be programmed.

#### Scenario: Where the stock application comes from
- **WHEN** an earlier build, a predecessor, or a carried image is replaced
- **THEN** the pinned image is made from QIDI's stock application found in that board's firmware backups, the printer's update folder, or, for the USB Box, the copy the installer bundle carries, each checked against the manifest's size and SHA-256

#### Scenario: A Q2 Box on QIDI's firmware
- **WHEN** an install, an update check, or `box-firmware.sh install` finds a Q2's USB Box on QIDI's `02.03.01.13` behind an admitted bootloader
- **THEN** the Box is backed up and receives the Valve Oil Box build made from QIDI's `02.03.01.21`, verified by readback
- **AND** `box-firmware.sh restore` and Box rescue on a Q2 program QIDI's `02.03.01.13`, from that Box's backups or the printer's update folder, and with no verified copy of it no service is stopped and no Box is reset

#### Scenario: Predecessors wait for the target firmware
- **WHEN** a board runs a predecessor and the printer doesn't run the target firmware yet
- **THEN** the board is not replaced, because the flash changes the board's version and the installed Klipper may not support it

#### Scenario: Earlier Valve Oil Box firmware is updated
- **WHEN** `box-firmware.sh install` finds a Box running an earlier build of this project
- **THEN** it builds the current image from QIDI's verified stock application and installs it
- **AND** with no verified stock application available it stops before any service is stopped or Box is reset

#### Scenario: Earlier mainboard fix is updated
- **WHEN** `mainboard-firmware.sh install` finds the mainboard reporting an earlier build of the closed-loop reply fix
- **THEN** it builds the current image from QIDI's verified stock mainboard application and installs it
- **AND** with no verified stock application available it stops before any service is stopped or the mainboard is reset

#### Scenario: Mainboard on QIDI's image of an earlier version
- **WHEN** the board step or `mainboard-firmware.sh` finds a Max 4 mainboard on QIDI's `02.01.01.11`, which `01.01.06.03` and the first `01.01.06.04` package carry, behind an admitted bootloader
- **THEN** while the printer runs that firmware the mainboard is not reset or programmed, and the board step reports it as waiting
- **AND** once the printer runs the target firmware it receives the pinned image built from QIDI's `02.01.01.12`, verified by readback, and with no verified copy of that stock application no reset or erase occurs

#### Scenario: Another image reporting a predecessor's version
- **WHEN** a board reports a predecessor's version but its application does not match the listed image
- **THEN** it is not admitted, and it is not reset or programmed

### Requirement: Unverified flashes block until rescue
When programming may have begun and readback has not verified the board, the flow SHALL leave Klipper and the touchscreen stopped and keep a pending record that blocks every installer operation except that board's rescue. Rescue SHALL program QIDI's application for the printer, the image its QIDI package carries, from a verified backup or the printer's update folder through the waiting bootloader and verify it by readback before restoring services and clearing the record.

#### Scenario: Interrupted mainboard transfer
- **WHEN** a mainboard transfer fails after the application was erased
- **THEN** installs, updates, and Box operations refuse to run until `mainboard-firmware.sh rescue` restores and verifies stock firmware

#### Scenario: Interrupted Q2 Box transfer
- **WHEN** a Q2 Box's transfer fails after its application was erased
- **THEN** `box-firmware.sh rescue` programs and verifies QIDI's `02.03.01.13`, which the Q2's package carries
