## 1. Contract, steering, and the static scans

- [ ] 1.1 Write `openspec/contracts/safety/README.md` and `properties.yaml` with the ranking and the first properties from design.md, as the owner words them. Add `actors.yaml`, `unreached.yaml`, and `known.yaml` with their schemas described in the README, and a start-state list for the crash-point scenarios. Verify with `openspec validate --all --strict`.
- [ ] 1.2 Add the "What must never happen" section to `AGENTS.md` and the `context` sentence to `openspec/config.yaml`, as in design.md. Add the Safety section to `openspec/contracts/README.md`. Add `openspec/contracts/safety/**`, `installer/tests/safety/**`, `installer/release/*.sh`, and `installer/usb/*` to `.github/CODEOWNERS`. Verify with `python3 scripts/check_identifiers.py` and `python3 scripts/check_docs.py`.
- [ ] 1.3 Fill `actors.yaml` for Valve Oil's, QIDI's, and stock actors, each with what it checks before acting. Add the static scan of `installer/klipper/extras/` and `installer/klipper/macros/` to a new `scripts/check_safety.py`. Verify that a scratch timer sending `G1` in a new module fails the scan and names the module.
- [ ] 1.4 Extend `scripts/check_print_disruption.py` to `rust/vo-services/src/` as in design.md, with its exceptions listed and their reasons. Verify that a scratch `systemctl restart klipper` in a `fn` without `ensure_no_print` fails with its line, and that the current tree passes.
- [ ] 1.5 Add `Check("safety", ...)` to `scripts/check_changed.py` with the paths from design.md, running `scripts/check_safety.py` and the print-disruption scan, and remove the scan from `scripts/run_installer_core_tests.py`. Give it a CI job of its own in `check-changed.yml`. Verify with `python3 scripts/check_changed.py --plan` on a change under `rust/vo-services/src/` and one under `installer/klipper/extras/`.

## 2. Crash-point check, Max 4 install

- [ ] 2.1 Record the Smart 5's root and boot mounts in `openspec/observations/qidi-platform.md` from a read-only `mount` on an idle printer, beside the Max 4's and Plus 5's. If the Smart 5 isn't available, leave the conservative model and note the gap. Verify that the observation names each printer's root mount options.
- [ ] 2.2 Add `installer/tests/safety/` with the audit-hook recorder, the `os.fsync` wrapper, and the power-loss model. Unit tests show each recorded change, its call site, and what a cut loses.
- [ ] 2.3 Add the fork-per-change enumerator and the boot step from design.md:
  - Klipper launcher run for real;
  - firmware-update resume, THR rescue, host-reboot follow-up, boot animation, and the VO screen's start check through stand-ins;
  - Klipper's configuration loaded through the gcode_flow loader;
  - Moonraker and touchscreen app checks.

  Run it over a fresh Max 4 install. Verify that the run lists every change and checks S1.1 to S1.8 after each cut.
- [ ] 2.4 Grow the stand-ins from `installer/tests/host/` and `installer/tests/interface/` until the Max 4 install runs with no unmodelled command. Verify that the scenario passes or reports counterexamples, with no stand-in errors.
- [ ] 2.5 Add state-hash pruning of cut points, `--deep`, `--replay <id>`, and the failure output in design.md to `scripts/check_safety.py`. Verify that `--replay` on a seeded counterexample reruns only that one, and record N, the pruned count, and the time per cut point in the PR description.
- [ ] 2.6 Add the rank-1 regressions that a Max 4 install and its next runs can express:
  - the three 26.11.18.2 strandings;
  - `/sbin` replaced;
  - #604's hold marker without a boot id.

  Verify that the checker fails each on its property and passes without it.
- [ ] 2.7 Record each counterexample found in `known.yaml` with an issue. Verify that `check_safety.py` passes with warnings, and fails when a listed entry is edited so it no longer happens.

## 3. Every lifecycle operation, printer, and start state

- [ ] 3.1 Add scenarios for every supported printer and firmware:
  - updates from each source in `installer/supported_upgrade_sources.yaml`;
  - auto-update and Update now with the bundle swap, with and without `renameat2`;
  - the USB drive install;
  - restore;
  - uninstall;
  - the tltg-to-vo migration from a tltg-era state;
  - the QIDI firmware update.

  Run each from the start states in design.md. Verify that every operation, printer, and start state is in the scenario list and runs.
- [ ] 3.2 Add the remaining rank-1 regressions: #390's name migration, #445, #531, #439, and #565. Verify that each fails on its property.
- [ ] 3.3 Add the AST scan for unreached call sites in `installer/runtime/` and `installer/system/`. Fill `unreached.yaml` only with calls that can't be reached, each with a reason, and list each shell launcher's steps before it hands over to Python. Verify that a scratch write added to `runner.py` fails the scan with its line.
- [ ] 3.4 Write `installer/tests/README.md`'s section on adding a scenario, a stand-in, or a regression. Verify by following it to add one stand-in.

## 4. Deep run and gates

- [ ] 4.1 Add the deep run (every admitted firmware and source, and a second cut at every point of recovery). Run `scripts/check_safety.py --deep` in `publish-release-installer.yml` before the build, and add `workflow_dispatch` for a manual deep run on `dev`. Verify with a dispatch run on the branch, and split the PR-depth job by printer if it passes 15 minutes.
- [ ] 4.2 Ask the owner to make the `check-changed`, `core-tests`, and `safety` jobs required status checks in the `protect main` ruleset, unless that is already done. Verify with `gh api repos/thelegendtubaguy/valve-oil/rulesets/15430010`.
