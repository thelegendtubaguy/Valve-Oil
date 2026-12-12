## 1. Warning

- [x] 1.1 A board the lossy-link check reports gets a printer warning naming it, until it has gone an hour without a resend or Klipper restarts.
- [x] 1.2 The console line and Diagnostics give the warning's advice.
- [x] 1.3 Tests: a warning raised from #544-style resend runs, kept through a pause and between prints, cleared an hour after the last resend and by a Klipper restart, kept by resends during a stall, and one warning per lossy board.

## 2. Release

- [x] 2.1 `docs/troubleshooting.md` describes the printer warning and when it clears.
- [x] 2.2 The unreleased `CHANGELOG.md` line for the lossy-link console warning covers the printer warning.
- [x] 2.3 Sync the spec, archive the change, and run `scripts/check_changed.py`.
