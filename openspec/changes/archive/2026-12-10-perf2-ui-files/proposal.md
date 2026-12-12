## Why

Valve Oil UI read the whole G-code folder, the last 200 print jobs, and the metadata of every file on Home again each time Home, Files, or History opened, and again after every file change, including the pictures Moonraker writes beside each upload. Moonraker shares the printer's four slow cores with Klipper, and whole-folder reads starved it in issue #489. A Files folder asked for the metadata of every file in it at once, searching stopped at the first 300 matches before sorting them, a file uploaded again under the same name kept its old thumbnail, and a file Moonraker has no metadata for was asked for again on every render.

## What Changes

- The G-code file list and the recent print history are read once and then kept current from Moonraker's file and history notices while the page is open. A notice the UI can't apply, such as a new folder or a job change other than added, finished, or deleted, reads again, at most once a second and only while a screen shows the list. A reconnect reads them once.
- A file's metadata is asked for once per version of the file, only once its row comes near the screen. A folder listing's metadata and the file list's modified times stand in for asking. "No metadata" is kept until the next change in the G-code folder, or for 2 minutes.
- Thumbnails and G-code downloads carry the file's modified time, so the browser keeps them until the file changes and a file uploaded again shows its new picture.
- Search shows every match, in the chosen order. A long folder or search shows 200 rows and adds more as you scroll.
- History's totals, queue, and timelapse are read only while History is open, and its first page comes from the kept history.
- The Timelapse tab stops fetching the latest frame while the browser tab is hidden.
- The G-code preview screen asks before loading a file too big for the device's memory, keeps one parsed file instead of two on a device with less than 4 GB, and while following a print adds only the moves printed since the last update.
- A download of several files as a zip during a print stores them without compressing.

## Capabilities

### New Capabilities

- `valve-oil-files-and-history`: how Valve Oil UI reads and keeps the printer's files, file metadata, and print history, file search, and the G-code preview's size prompt.

### Modified Capabilities

None.

## Impact

- `ui/src/state/files.ts`, `ui/src/state/history.ts`, `ui/src/state/file-cache.ts`, `ui/src/state/power-loss.ts`.
- `ui/src/components/files/`, `ui/src/components/history/`, `ui/src/components/gcode-preview/`, `ui/src/components/FileCard.tsx`, `ui/src/components/Panels.tsx`, `ui/src/screens/GcodePreview.tsx`, `ui/src/screens/Home.tsx`, `ui/src/workers/parseGcode.ts`.
- `ui/dev/fake-moonraker.mjs` lets the browser keep versioned thumbnails as Moonraker does.
