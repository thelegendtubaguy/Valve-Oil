# Spec Delta

## MODIFIED Requirements

### Requirement: Host records follow Valve Oil's own files
An install, update, or automatic-update check SHALL take a host file whose record holds a different hash back as Valve Oil's only when the file is byte for byte what a Valve Oil build wrote at that path over the original the record keeps, and SHALL otherwise preserve and report it as modified by the operator.

#### Scenario: A record left by a restore is repaired
- **WHEN** the installed state records an earlier build's hash for a host file Valve Oil changed, and the file is exactly what the installing build, a release or dev build from 26.11.22.3 up to the merge of #610, for Moonraker's `spoolman.py` and `metadata.py` any release, or the record copy kept in `printer_data` says Valve Oil wrote there over the same original
- **THEN** the run records the file as Valve Oil's, replaces it with its own build's file as for an unchanged one, and keeps the record of what was there before Valve Oil
- **AND** it prints one line per repaired file naming it, and a dry run says which records it would repair
- **AND** the next run finds nothing to repair, and uninstall puts back QIDI's originals and removes Valve Oil's files

#### Scenario: A file a release doesn't recognize keeps its record
- **WHEN** a run finds a host file an earlier release changed, still as that release left it, and its own change doesn't recognize the file
- **THEN** it leaves the file and its record as they are, and says so
- **AND** a later run whose change recognizes the file updates it
- **AND** where the record was rebuilt from what was there, the file is recorded as unsupported instead, so uninstall leaves it

#### Scenario: A file the operator changed stays theirs
- **WHEN** such a file matches no Valve Oil build
- **THEN** the run leaves it and its record as they are and reports it as modified after install and preserved
- **AND** uninstall leaves it in place

### Requirement: Recoverable Moonraker metadata optimization
Normal install and update SHALL apply recognized Moonraker metadata optimizations independently of optional OS optimization policy, retain original source preimages, and preserve unrecognized or operator-modified source.

#### Scenario: Multi-plate 3MF metadata follows the selected plate
- **WHEN** Valve Oil's metadata extractor reads a `.gcode.3mf` archive
- **THEN** G-code, metadata, and thumbnail selection use its valid selected plate index
- **AND** missing or invalid plate metadata falls back to plate 1

#### Scenario: File metadata names the filaments a print uses
- **WHEN** Valve Oil's metadata extractor reads a `.gcode.3mf` archive whose selected plate lists its filaments in the slice information
- **THEN** `used_extruders` holds those filaments as zero-based tools, whatever the plate's `plate_N.json` lists
- **AND** a plate without filaments in the slice information keeps the `plate_N.json` list
- **AND** a G-code file without a `; used_extruders` line names every filament its `; filament used [mm]` footer gives a nonzero length

#### Scenario: File metadata says what each filament weighs
- **WHEN** the extractor reads a G-code file with a `; filament used [g]` footer, or a `.gcode.3mf` archive whose selected plate gives each filament's grams
- **THEN** `filament_weights` holds the grams of each filament by its zero-based tool, 0 for one the print doesn't use
- **AND** a file that doesn't say has no `filament_weights`

#### Scenario: 3MF prints start on the sliced plate
- **WHEN** a print of a `.gcode.3mf` archive is started without a plate number, such as from Fluidd, a history reprint, or the job queue
- **THEN** the plate selected in the archive's slice information is printed, the same plate its metadata describes
- **AND** an explicit plate number from the request is used unchanged, and non-3MF files and archives without valid plate information use plate 1

#### Scenario: Unchanged archives reuse persistent metadata
- **WHEN** startup observation or upload handling encounters a 3MF with cached metadata matching its size, modification time, extractor stamp, and object-processing policy
- **THEN** extraction is skipped without changing cached thumbnails or last-printed fields
- **AND** new, changed, unstamped, or invalidated archives remain eligible for extraction
- **AND** an unavailable extractor never validates a cached archive

#### Scenario: Mixed metadata requests complete without a stuck queue
- **WHEN** G-code and 3MF requests share a pending metadata queue
- **THEN** both entrypoints use the same cache-aware worker
- **AND** a request that becomes valid while queued is removed and its waiter released
- **AND** exhausting extraction retries is not treated as a successful metadata refresh and does not prevent later requests from completing

#### Scenario: Manual 3MF rescans use archive-aware extraction
- **WHEN** an operator requests a metadata rescan for a 3MF within the G-code root
- **THEN** the archive is explicitly re-extracted through the shared metadata queue, or the request joins extraction already pending for that archive
- **AND** existing QIDI thumbnail files are not deleted
- **AND** extraction failure returns an error and preserves prior metadata
- **AND** escaped, reserved, and missing archive paths are rejected before extraction
- **AND** ordinary G-code rescan behavior remains unchanged

#### Scenario: File-manager deployment remains reversible
- **WHEN** recognized file-manager source requires the cache patch
- **THEN** the installer validates the reviewed metadata class and metascan handler before backup, preserves unrelated source and line endings, and replaces the file atomically
- **AND** source changes require a successful Moonraker restart; restart failure compensates the file change or retains a recovery blocker
- **AND** repeated reconciliation retains the first restore preimage without accumulating backups
- **AND** uninstall restoration reverts only the unchanged installed file; concurrent changes and operator drift are preserved
- **AND** the print-start plate selection is deployed the same way to Moonraker's Klippy API source, which is left unchanged when unrecognized
- **AND** the used-filament extraction is deployed the same way to Moonraker's metadata extractor after its plate selection, and is left unchanged when the extractor is unrecognized
