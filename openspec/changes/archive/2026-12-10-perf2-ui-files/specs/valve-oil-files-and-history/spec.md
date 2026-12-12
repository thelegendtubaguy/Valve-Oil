## ADDED Requirements

### Requirement: Files and history follow the printer's notices
Valve Oil UI SHALL read the G-code file list and the recent print history once while connected and keep them current from Moonraker's file and history notices, without reading them again when Home, Files, or History opens. It SHALL read a list again for a change a notice doesn't describe, at most once a second and only while a screen shows the list, and once after a reconnect.

#### Scenario: Upload
- **WHEN** a file is uploaded while Home shows recent files
- **THEN** it appears on Home, and Valve Oil UI asks Moonraker for that file's metadata only

#### Scenario: New folder
- **WHEN** a USB drive is mounted as a folder in the G-code folder while Files is open
- **THEN** Valve Oil UI reads the file list again and shows the drive's files

### Requirement: File metadata is asked for once per version
Valve Oil UI SHALL ask Moonraker for a file's metadata only when its row comes near the screen and no metadata for the file's current version is kept. A file Moonraker has no metadata for SHALL be asked for again only after the next change in the G-code folder or after 2 minutes. A failed request SHALL NOT be kept.

#### Scenario: Long folder
- **WHEN** Files opens a folder of 2000 files
- **THEN** only the rows near the screen ask for metadata, and more as the list scrolls

### Requirement: Thumbnails follow the file's version
Thumbnails and the G-code preview's download SHALL be requested so the browser keeps them until the file changes. A file uploaded again under the same name SHALL show its new thumbnail.

#### Scenario: Re-upload
- **WHEN** a file is uploaded again with a different picture
- **THEN** Home and Files show the new thumbnail without a page reload

### Requirement: Search shows every match
A search in Files SHALL list every matching file in the chosen sort order.

#### Scenario: Many matches
- **WHEN** a search matches more than 300 files and the list is sorted newest first
- **THEN** the newest matching file is first and every match can be scrolled to

### Requirement: The preview asks before loading a large file
The G-code preview screen SHALL wait for a tap before loading a file larger than 200 MB on a device with 8 GB of memory or more, 100 MB with 4 GB, and 50 MB with less or on a touch device that doesn't report its memory.

#### Scenario: Large file on a phone
- **WHEN** a phone opens the preview of a 120 MB file
- **THEN** the screen shows the file's size and a Load button, and loads the file when tapped

### Requirement: Zips made during a print are stored
A zip of several files made while a print runs or is paused SHALL store the files without compressing them, so Moonraker spends less CPU beside the print.

#### Scenario: Download during a print
- **WHEN** an operator downloads three files as a zip during a print
- **THEN** the zip holds the three files uncompressed
