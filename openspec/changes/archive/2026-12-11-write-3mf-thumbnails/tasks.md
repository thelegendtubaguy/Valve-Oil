## 1. QIDI's app

- [x] 1.1 Record how QIDI's app writes and removes `.gcode.3mf` plate pictures in `openspec/observations/qidi-platform.md`.
- [x] 1.2 Add the two thumbnail sites to every reviewed build in `installer/runtime/qidiclient_firmware_popup.py`, with new patched and blocked hashes, and keep the earlier forms upgradable.
- [x] 1.3 Check each site's bytes and surrounding code against all six reviewed builds, and each build's patched, earlier, and restored forms by SHA-256.
- [x] 1.4 Tests: every reviewed build has both sites, and the Q2 build's site count and forms.

## 2. Valve Oil's agent

- [x] 2.1 `qidi_agent/thumbnails.rs`: write, remove, rescan, and scan jobs from Moonraker's file list changes, the agent's start, and a USB drive being mounted, with bounded reads and atomic writes.
- [x] 2.2 The agent's unit gives `gcodes/.thumbs` to `qidi` as root before each start.
- [x] 2.3 Interface tests: files present at start, uploads, changes, deletes, moves of files and folders, plate indexes, a folder copied in, a drive mounted later, and paths outside `gcodes`.
- [x] 2.4 Rebuild and commit `installer/system/vo_services/vo-services`.

## 3. Release

- [x] 3.1 `CHANGELOG.md` entry under the unreleased package version.
- [x] 3.2 Run `scripts/check_changed.py`.
