# AGENTS.md

The checks hold the project's rules, and a failing check says what to fix. Branch from the latest `origin/dev`.

## Where changes go

- `config/` is QIDI's stock config, mapped to `installer/stock/` by `openspec/contracts/stock-config.json`. Don't put Valve Oil's changes there. Change stock values with a guarded `installer/package.yaml` `patches.*`, or with a guarded host-file patch in `installer/runtime/` when QIDI generates the file with varying sections (`config/box.cfg`).
- Klipper macros and modules: `installer/klipper/` (read its `README.md`). Installer and runtime: `installer/`. Tests: `installer/tests/` (`README.md`).
- Slicer G-code: `orcaslicer_gcode/<printer>/` and `qidistudio_gcode/<printer>/`.
- Valve Oil UI at `/valve-oil/`: `ui/` (read `ui/README.md` for translations and `ui/src/qidi/`, first ported from the Fluidd fork and now Valve Oil UI's own).
- Valve Oil's Rust programs: `rust/` (read its `README.md`). The VO screen, the touchscreen app, is `rust/crates/vo-screen/` (read its `README.md`).
- Fluidd: the fork `https://github.com/thelegendtubaguy/fluidd`, branch `qidi`, rebased onto `fluidd-core/fluidd` and pinned by `installer/package.yaml` `system_optimizations.fluidd_build`. `installer/runtime/fluidd_box_filaments.py` patches QIDI's own Fluidd only when the fork can't be served, and takes fixes only. Fluidd's own UI is documented in the fork.
- Agent skills: `.agents/skills/`, which `.claude/skills` links to. If that link is a plain file (a Windows checkout without symlinks), read the matching `.agents/skills/*/SKILL.md` before OpenSpec work or a new QIDI firmware release.
- Docs: `README.md` and `docs/`, for operators. Read `DEVELOPMENT.md` "Writing docs" first. Internals, timings, and edge cases nobody acts on stay out.

## Before changing behavior, read

- QIDI's stock config for the printer and firmware: `installer/stock/qidi-<printer>-defaults/`.
- The area's spec: `openspec/specs/<area>/spec.md` (rules in `openspec/config.yaml`).
- For a G-code path (start print, end print, filament change, runout, homing, Z offset, fans): its contract and generated view in `openspec/contracts/gcode-paths/`, and `openspec/contracts/README.md` for changing them.
- Vendor behavior: `openspec/observations/` (`README.md`) and the flow tests, which run QIDI's own compiled modules on simulated hardware (`installer/tests/gcode_flow/box_hardware.py`). `scripts/box_trace/` traces QIDI's Box code on a live printer.

## Product rules

The maintainer's standing decisions. A change that breaks one says why, and the maintainer decides.

- Safety comes first. Never leave a printer unable to start or recover, and never fail a print. UI problems rank below both, and a choice that trades one for another takes the higher. The properties are in `openspec/contracts/safety/README.md`. When a safety check fails, fix the code. Never weaken a property or add an exception or a known counterexample to make it pass, and bring the counterexample to the maintainer instead.
- Every printer runs the same flows and macros. A printer differs only where its hardware forces it, not where QIDI's software does.
- Valve Oil UI and the VO screen do the same thing for the same action, with the same states and wording, unless a difference makes sense for where each runs, such as a small touchscreen at the printer against a browser with a keyboard. A change to one changes the other, or says why it doesn't.
- Show only the actions that apply now. Hide one that can't apply rather than showing it disabled.
- Settings rows, dialogs, and forms get a bare label. A line under one is there only when it changes what the operator does.
- Prints sliced with QIDI's stock slicer G-code keep working as they do on stock, and a change must not break them. Valve Oil's new features come with its own G-code (`orcaslicer_gcode/`, `qidistudio_gcode/`). Add no wrappers or workarounds to bring them to stock G-code.
- Operators take only Valve Oil's start and end G-code from the slicer. Fix a problem on the printer, in Klipper modules or macros, not in other slicer G-code fields or profile settings.
- Defaults are the safe choice, and an install or update puts back what the operator saved.

## Keep changes small

- Fix a problem someone has seen, in an issue, a log, or a measurement. Open an issue before reworking behavior that works.
- Add no setting, option, enum, manifest field, or abstraction that nothing in the change uses.
- Use the check the code already has (`_slot_empty` in `box_rfid.py`, `print_in_progress` in `installer/runtime/safety.py`) rather than writing another.
- Behavior that runs around prints or over a connection handles a paused print, the time between prints, a lost Klipper or Moonraker connection, and a service restart.
- Merge the latest `origin/dev` before asking for review. Dev moves fast, and what it already covers comes out of the change.
- Prove behavior with targeted tests or replays of field logs. Add no overnight or soak test runners.
- QIDI behavior a test can run goes into a flow test, not prose in `openspec/observations/`. Agents miss docs, and a test runs every time. Never write a stand-in for QIDI's compiled modules. The tests run the printers' own files (`installer/tests/gcode_flow/qidi_modules.py`), and only hardware is simulated.
- A QIDI module Valve Oil has replaced, such as `box_stepper.so`, `cl_interface.so`, or `cs1237.so`, isn't installed, and in the tests ours runs in its place. QIDI's file stays pinned there (`REPLACED` in `qidi_modules.py`) as the reference. A comparison test runs both on the same simulated hardware and fails on any difference that isn't listed with its reason (`installer/tests/klipper/test_*_native.py`, `installer/tests/gcode_flow/test_box_modules.py`, `installer/tests/motors/`, `installer/tests/load_cell/`). Write the replacement from what QIDI's module was seen doing, copy nothing from its binary, and put what can be Rust in `rust/crates/vo-klippy`.
- A Klipper module that sends G-code gets a flow test that has it send some. Add nothing to `NOT_RUN` in `installer/tests/gcode_flow/gcode_senders.py`.
- Copy no code under a licence GPLv3 can't take, such as PolyForm Strict. Reimplement the idea once it has shown it works.

## Pull requests and issues

- One change is one PR. Don't stack PRs. Work split across agents merges into one branch before the PR.
- A contributor's PR merges with a merge commit so their commits keep authorship. Reworking one keeps their commits in the branch.
- Credit outside findings by link, without an @ mention.
- The maintainer posts every reply on issues. An agent gives the triage and a draft reply and posts nothing on an issue.

## Writing

For everything a person reads: docs, `CHANGELOG.md`, specs, UI text, commit messages, and PR descriptions.

- Don't join two clauses with a colon. Write two sentences or use a conjunction. Colons are fine in code, list items, table cells, and to introduce a list.
- Leave out how the work was done, such as test setups, where screenshots came from, or notes on the process.
- A PR description says what changed and what was tested.
- A performance PR says what CPU or memory each change saves, marked as measured on a named printer or estimated, with every before and after taken on one base commit it names.

## Checks

Before a PR, run `python3 scripts/check_changed.py`. It runs the checks for what you changed since `origin/dev`, as CI does, and fails on a changed path no check covers. A change to the THR flashing tool or protocol also needs `scripts/check_thr_recovery.py` with a recoverable build's `--bootloader-backup` (`firmware/FLASHING.md`), which CI can't run. While iterating, run only the check for what the edit touches, and fix everything already in view before running it again.

## Test printers

Install a checkout with `scripts/build_copy_dry_run.sh --host <printer-ip> --install`. It fails unless it installed. Don't run `install.sh` over SSH through your own wrapper for the password or waiting.

- While a printer prints, run only light commands on it, such as Moonraker queries and log greps with bounded output. The boards have about 200 MB free, and reading a large file into memory stalls Klipper long enough to fail the print. Copy a print file off the printer to analyse it.
- Send no G-code that changes a running print (mesh, Z offset, pressure advance, speeds) without the operator's OK.
- Home X and Y together (`G28 X Y`) before a scripted move. A single-axis home can leave the other axis at a placeholder position Klipper still counts as homed.

## Versions

`python3 scripts/bump_installer_version.py <version>` sets the version, and `CHANGELOG.md` gets a section for it listing what changes for operators. A change operators can't see gets no changelog line. An unreleased version can be renumbered or folded, since the installer admits state from any version of this package. Edit `installer/supported_upgrade_sources.yaml` by hand when adding a guarded patch target.
