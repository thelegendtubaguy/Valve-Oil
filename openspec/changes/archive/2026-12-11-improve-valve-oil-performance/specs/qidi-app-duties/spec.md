# Spec Delta

## ADDED Requirements

### Requirement: QIDI file inventory work is shared across related requests
Valve Oil's QIDI agent SHALL answer file-list and file-stats methods from one ordered inventory snapshot while that snapshot is fresh. The results SHALL preserve the existing agent schema, sorting, metadata, corrupt-file handling, cache exclusions, and USB behavior.

#### Scenario: List and stats are requested together
- **WHEN** a client asks for the file list and file stats without an intervening file change
- **THEN** both answers are derived from the same inventory pass
- **AND** stats is worked out from that pass without serializing the list
- **AND** both replies match the existing interface results

#### Scenario: Moonraker reports a file change
- **WHEN** the QIDI agent receives its existing file-list-changed notification after a create, upload, rename, modify, or delete
- **THEN** the next list or stats request uses a refreshed inventory
- **AND** concurrent requests share that refresh rather than starting parallel scans

#### Scenario: A file changes outside Moonraker
- **WHEN** a USB or external process changes a file without the existing notification
- **THEN** a list or stats request reflects the change no later than one second after the prior snapshot was built
- **AND** symlinks, `.cache`, malformed archives, and disappearing files retain their existing handling
