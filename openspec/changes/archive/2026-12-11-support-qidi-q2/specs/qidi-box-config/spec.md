## MODIFIED Requirements

### Requirement: Valve Oil writes box.cfg for USB Boxes
Valve Oil SHALL stop the touchscreen app from writing `box.cfg` or `MCU_ID.cfg` or restarting Klipper for the Boxes, and SHALL write `box.cfg` itself in the layout the printer's own touchscreen app writes for the USB Boxes connected and `MCU_ID.cfg` in the app's form for the mainboard connected.

#### Scenario: The touchscreen app starts or sees a Box
- **WHEN** the patched app starts, or a USB Box connects or disconnects
- **THEN** the app writes no `box.cfg` or `MCU_ID.cfg`, saves no `box_count`, and restarts no Klipper for the Boxes
- **AND** it still shows the Boxes' firmware versions and notices

#### Scenario: Mainboard name changes
- **WHEN** the mainboard's `/dev/serial/by-id` name differs from `MCU_ID.cfg`, as after a mainboard flash
- **THEN** Valve Oil rewrites `MCU_ID.cfg` in the app's form and removes `SAVE_CONFIG`'s `printer-*.cfg` backups, as the app does, and leaves Klipper running; Klipper reads the new name at its next start

#### Scenario: The set of Boxes changes
- **WHEN** a USB Box connects or disconnects and the Box list then stays the same for 5 seconds
- **THEN** Valve Oil writes `box.cfg` atomically in QIDI's layout, with `# No Box Config` for no Box, only when the file would change
- **AND** a list that returns to what the file already holds, as after a Box board reset, writes nothing and restarts nothing

#### Scenario: The Q2's layout
- **WHEN** Valve Oil writes `box.cfg` for one or more USB Boxes on a printer whose QIDI firmware manifest names a Q2 SOC file, or, without a manifest naming a printer, whose Valve Oil install state records a Q2 firmware
- **THEN** `[box_extras]` holds `b_button_pin`, `b_endstop_pin`, `e_endstop_pin` and, after a blank line, `buffer_pin : ^mcu_box<N>:PB0`, as the Q2's app writes it, and there is no `[box_autofeed]`
- **AND** on a printer the manifest or the install state names as another, `box.cfg` keeps the other printers' layout, with `[box_autofeed]`

#### Scenario: Nothing names the printer
- **WHEN** neither QIDI's firmware manifest nor Valve Oil's install state can be read to name the printer, as while QIDI's Offline Update has emptied the update folder on a printer without Valve Oil's state
- **THEN** Valve Oil writes the Q2's layout on a 480x272 touchscreen and the other printers' layout on any other, or when the screen's size can't be read
- **AND** on a Q2, a `box.cfg` written in the other printers' layout meanwhile is written again in the Q2's once the printer can be told

#### Scenario: box.cfg in another layout
- **WHEN** `box.cfg` is neither in the layout the patched app writes nor lists no Box, such as a file edited by hand
- **THEN** Valve Oil leaves it as it is and restarts nothing

#### Scenario: Unreviewed touchscreen app
- **WHEN** Valve Oil is installed and the touchscreen app on disk isn't a reviewed build, or isn't running, as with the VO screen on the touchscreen
- **THEN** Valve Oil's monitor still writes `box.cfg` and `MCU_ID.cfg`
