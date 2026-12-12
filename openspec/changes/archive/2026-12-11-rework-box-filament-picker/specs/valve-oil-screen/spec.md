## MODIFIED Requirements

### Requirement: QIDI Box slots on the touchscreen
The VO screen SHALL show each QIDI Box slot's filament, color, and state as VO UI shows them, and SHALL let an operator set a slot's filament, write it to the spool's tag, and load, unload, or eject a slot. It SHALL show only the slot actions VO UI's Box card shows for where the slot's filament is. The materials and brands it offers SHALL be the lists edited in VO UI, offered as VO UI's filament dialog offers them, with its Same as, In use, and named colors.

#### Scenario: Slot changed on the touchscreen
- **WHEN** an operator sets a slot's filament from the VO screen
- **THEN** VO UI shows the same filament for that slot

#### Scenario: Tag written on the touchscreen
- **WHEN** an operator writes a slot's spool tag from the VO screen
- **THEN** the slot is set to the filament and color written, the printer gets the command VO UI sends for the write, and the VO screen shows how the write ended in VO UI's words

## ADDED Requirements

### Requirement: A slot's filament is set from a summary on the touchscreen
The VO screen's slot filament page SHALL show Same as and the chosen Material, Brand, Filament, and Color, each opening a page of its choices. Picking a choice SHALL return to the summary. Filament SHALL be listed only when the brand makes more than one of the type. Save and the tag actions SHALL stay on the summary.

#### Scenario: Setting a slot step by step
- **WHEN** an operator taps Material, picks PLA and then PLA-CF, taps Brand and picks QIDI, and taps Color and picks Black
- **THEN** each pick returns to the summary, which reads PLA · PLA-CF, QIDI, and Black, and Save saves that filament and color

#### Scenario: A family with one type
- **WHEN** an operator picks a family with a single type on the Material page
- **THEN** the summary shows again at once

### Requirement: Touchscreen choices scroll instead of paging
The VO screen's Brand and Filament pages SHALL scroll when their choices don't fit, and Same as and In use SHALL scroll sideways, with no More or page buttons. The Color page SHALL show the whole palette at once, so a picked color always stays in view with its check.

#### Scenario: A brand with many filaments
- **WHEN** an operator opens Filament for Bambu PLA
- **THEN** every Bambu PLA filament is reachable by scrolling the page, and none is behind More

#### Scenario: Picking a color
- **WHEN** an operator picks any palette color
- **THEN** the palette doesn't move, and the picked color shows its check until the summary shows again
