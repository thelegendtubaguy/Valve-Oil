## MODIFIED Requirements

### Requirement: THR transfer is admitted and byte-verified
The THR transfer SHALL require supported firmware, idle ready state with zero heater targets (or, for `thr-firmware.sh restore`, a Klipper stopped in error or shutdown), exclusive service ownership, and exact known THR application/bootloader identities with validated recovery timing. It MUST preserve stock recovery files before erase, run in recovery mode with a journal, and verify the complete resulting application and unchanged bootloader before success. It MUST NOT change `printer.cfg`.

#### Scenario: Known stock or patched application is detected
- **WHEN** safe preconditions hold and readback matches an admitted image
- **THEN** stock firmware receives only the THR image pinned for the target firmware with retained recovery files
- **AND** an already-patched board is verified without another erase or transfer
- **AND** a board with an earlier build listed in the manifest receives the pinned patch of QIDI's stock THR image from the THR firmware backups or the printer's update folder, with that stock image as the transfer's recovery backup, and without one no erase or transfer occurs
- **AND** only previously active services are restored and printer readiness is checked

#### Scenario: Klipper is still restarting
- **WHEN** the operation starts while Klipper is restarting or Moonraker cannot yet report its state
- **THEN** the installer waits for Klipper to become ready before admission, allowing at least 60 seconds
- **AND** an active or paused print or a nonzero heater target fails admission without waiting
- **AND** if Klipper does not become ready in time, no service is stopped and no THR serial session or programming occurs

#### Scenario: Installed bootloader is unrecognized
- **WHEN** an update of an existing installation reads a THR bootloader that matches no admitted identity
- **THEN** the installer reports that this project's THR firmware is unavailable for this bootloader and THR firmware was not changed
- **AND** it asks the operator to attach the capture's shareable summary to a GitHub issue
- **AND** the read-only capture stays with the recovery files, only previously active services are restored, and no firmware blocker remains
- **AND** the configuration installation result is unaffected

#### Scenario: Interrupted transfer falls back to stock firmware
- **WHEN** a recovery-mode transfer reports that the stock fallback image was programmed
- **THEN** the installer verifies complete readback against the stock application, restores previous service states without a firmware blocker, keeps input shaper calibration, and reports that this project's THR firmware was not applied

#### Scenario: Admission fails or firmware work is interrupted
- **WHEN** firmware admission fails or firmware work does not reach verified readback
- **THEN** no unknown image is programmed and verified configuration installation is preserved
- **AND** potentially changed or unverified firmware retains recovery evidence, stopped serial-owning services, and a durable record against later installer operations until a rescue verifies the THR
- **AND** configuration restore never claims to revert MCU firmware

#### Scenario: A transfer that doesn't reach verified readback is rescued
- **WHEN** the transfer fails or its readback doesn't verify
- **THEN** the installer runs the THR tool's rescue of the record before anything else
- **AND** a rescue that verifies the pinned image counts as flashed, and one that verifies another admitted image counts as not applied; either restores previous service states and removes the record

#### Scenario: A flash the installer didn't finish is finished later
- **WHEN** the record remains because the installer was stopped, the printer restarted or lost power, or a rescue couldn't finish
- **THEN** a unit the installer enabled before the first erase runs the rescue at boot, before Klipper and the touchscreen start, and settles the record when the rescue verifies the THR
- **AND** the next install, update, or enrolled automatic update runs the rescue first, after any running rescue unit ends, and otherwise stops at the record
- **AND** a record without the rescue's inputs, from an earlier release, is left for manual recovery

#### Scenario: Bootloader without validated recovery timing
- **WHEN** an admitted bootloader has no validated recovery timing
- **THEN** no erase or transfer occurs and previous service states are restored

#### Scenario: Dry run
- **WHEN** the installer runs with `--dry-run`
- **THEN** it reports the proposed THR work without service changes, serial access, or firmware backup creation

### Requirement: thr-firmware.sh puts QIDI's THR firmware back
The installer bundle SHALL provide `thr-firmware.sh` with a read-only `status`, and `install` and `restore` actions that write only after the operator types `FLASH`, never inside an automatic update. `restore` SHALL write QIDI's stock THR image, from the THR firmware backups or `~/update`, with the same recovery, rescue record, and readback verification as an install, including on a printer Valve Oil was uninstalled from. `restore` SHALL also run with Klipper stopped in error or shutdown.

#### Scenario: Restore after an uninstall
- **WHEN** the operator runs `thr-firmware.sh restore` on a printer whose THR runs Valve Oil's firmware and confirms with `FLASH`
- **THEN** the THR holds QIDI's stock image, verified by readback with its bootloader unchanged, and the services that were running are running again
- **AND** where Valve Oil isn't installed, its boot rescue unit, generator, and catch are removed

#### Scenario: No copy of QIDI's image
- **WHEN** neither the THR firmware backups nor `~/update` hold QIDI's stock THR image
- **THEN** `restore` stops before stopping a service or writing to the THR

#### Scenario: A restore that didn't finish
- **WHEN** a restore is interrupted after the THR was erased
- **THEN** the next boot, or the next `thr-firmware.sh install` or `restore`, finishes it as a restore before anything else

#### Scenario: Restore while Klipper is stopped
- **WHEN** the operator runs `thr-firmware.sh restore` while Klipper has stopped in error or shutdown, such as `mcu 'THR': Unable to connect`, and confirms with `FLASH`
- **THEN** the restore says Klipper is stopped and why, writes QIDI's stock image if the THR answers, verifies it by readback, and starts the services that were running
- **AND** it says so if Klipper stops again after the restore, and leaves no record behind
- **AND** while Klipper is still starting, the restore waits until Klipper is ready or stopped

#### Scenario: Restore while Klipper is stopped and the THR doesn't answer
- **WHEN** the THR answers no read during a restore that went ahead with Klipper stopped
- **THEN** nothing is written to the THR, the services that were running start again, and the restore says the THR firmware was not changed
