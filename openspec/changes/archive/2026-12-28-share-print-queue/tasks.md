# Tasks

## 1. Between printers

- [x] 1.1 Start from a `dev` with `queue-prints` and `pair-printers`.
- [x] 1.2 Add copies set aside for a printer to `vo_print_queue`, kept through restarts, skipped by the plate question, and taken back by the operator, with tests.
- [x] 1.3 Add the print queue switch and its message number, the notice of a changed queue, and reading it, with tests for another model, an older release, and the switch off.
- [x] 1.4 Send a queued file in pieces with its limit while printing, and check it on arrival. Tests cover the rate, a dropped connection, a changed file, a full disk, and a name already in use.
- [x] 1.5 Set aside, commit, start, and drop or give back, with tests in `sim.rs` that restart or cut off either printer at each step and find the print made at most once.

## 2. Both UIs

- [x] 2.1 Show the other printers' queued prints in Valve Oil UI's Queue tab and take one through the print dialog, with the copy's progress, and on Home while its own queue is empty. The fake Moonraker has a second printer to take from.
- [x] 2.2 The same on the VO screen's queue page and print options, with fixtures at 800x480 and 480x272.
- [x] 2.3 Show a copy another printer has, with taking it back, and the switch in Settings, in both.
- [x] 2.4 Translate the new text in every language and rebuild `vo-services`. The translation checks and `cargo test` pass.

## 3. History on the VO screen

- [x] 3.1 Add a History tab to Prints with the printer's past prints, newest first, and a page for one with its details and Print again, with fixtures at 800x480 and 480x272.

## 4. Docs and checks

- [x] 4.1 Add the print queue to `docs/paired-printers.md` and the changelog. `scripts/check_docs.py` passes.
- [x] 4.2 Run `python3 scripts/check_changed.py` with everything passing.
