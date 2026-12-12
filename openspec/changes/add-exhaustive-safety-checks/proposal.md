## Why

Valve Oil's worst bugs came from a bad moment, not from a wrong value. Examples:

- An auto-update was killed partway through the name migration, which left the printer without Valve Oil UI or its services (#390).
- A power cut left an emptied backup that blocked the next run.
- A hold marker that outlived the USB installer's reboot kept the touchscreen on the boot logo (#604).
- An operator's link in the config folder made every install, update, and uninstall refuse (#531).
- A QIDI update over Valve Oil lost the ledger, so uninstall left system changes behind (#439).

Today's tests cut power at a handful of chosen moments (`installer/tests/lifecycle/test_power_cut_recovery.py`, plus the firmware, THR, Box flash, and host-tuning tests). Nothing cuts power during an auto-update, Update now, the bundle swap, the boot logo write, the USB install, or the name migration. A bug at a moment nobody thought to test ships.

The owner ranks the risks in this order:

1. never leave a printer that can't start or can't be recovered;
2. never fail a print;
3. everything else, such as the UI.

This change covers rank 1 with a check that cuts power at every point of every lifecycle operation, on the real installer. For rank 2 it lists every Klipper actor that can move, heat, extrude, or act on a print, and fails a new one that isn't listed. Checking every ordering of those actors within a print or Box flow is a separate change, `add-ordering-checks`, built on this one's registry.

The installer, its lifecycle operations, and the Klipper modules and macros are Python. Valve Oil's background services and the VO screen are Rust (`rust/`). They start installs, updates, and uninstalls only through the Python installer, so a lifecycle run that starts from them still goes through the checked code.

## What Changes

- **Safety properties.** A short list of what must always hold, in plain words with the owner's ranking, kept as a machine-checked contract under `openspec/contracts/safety/`. It holds both ranks. This change checks rank 1, and `add-ordering-checks` checks rank 2. Weakening a property needs the owner's review.
- **Crash-point check.** It covers install, update from each supported source, auto-update, Update now, the USB drive install, restore, uninstall, the tltg-to-vo name migration, and the QIDI firmware update, on each printer. It cuts power before every change the installer makes. It then boots the fake printer, runs whatever runs next, and checks that the printer can start and be recovered. Scenarios start from the states operators reach as well as from stock. These include earlier releases, a QIDI update over Valve Oil, and a config folder holding an operator's links. A deeper run cuts power a second time during that recovery.
- **Coverage gates.** The checks fail on an installer call site that changes the printer when no scenario reaches it, and on a command with no stand-in. They also fail on a Klipper module or macro that can move, heat, extrude, or act on a print when the actor registry doesn't list it.
- **The print-disruption scan covers Rust.** `scripts/check_print_disruption.py` checks that the installer and the Python services ask Klipper before they end a print. The Rust services carry their own `ensure_no_print`, and nothing scans them. The scan extends to them.
- **Proof that the checks work.** Rank-1 bugs that shipped before are put back one at a time, and each must make the checks fail.
- **One check, chosen by path.** `scripts/check_safety.py` becomes a check in `scripts/check_changed.py`, so CI and local runs pick it for installer and Klipper changes. The release workflow runs the deep pass before it publishes.
- **Steering.** `AGENTS.md` gets the ranking in a few lines and where the properties live. Each failure message names the broken property and the replay command, and tells the reader to fix the code.
- **Findings.** Each counterexample the checks find is fixed in its own PR with a changelog line.

## Capabilities

### New Capabilities

- `safety-checks`: the safety properties, the crash-point check that holds the lifecycle to them, the actor registry, what the checks must cover, what a failure shows, and how they gate merges and releases.

### Modified Capabilities

None. Operator-facing recovery and print behavior is already required in `installer-core`, `install-and-update`, and the printer specs such as `print-start` and `pause-cancel-and-resume`. That includes "Nothing Valve Oil runs ends a print", which the extended scan checks. This change checks those requirements and doesn't restate them.

## Impact

- New `openspec/contracts/safety/` (properties, actor registry, the reviewed list of unreached call sites, known counterexamples), `scripts/check_safety.py`, and `installer/tests/safety/` (crash enumerator, power-loss model, host stand-ins, regression patches).
- `scripts/check_changed.py` gains a `safety` check. `scripts/check_print_disruption.py` scans `rust/vo-services/`. `publish-release-installer.yml` runs the deep pass.
- `AGENTS.md`, `openspec/contracts/README.md`, `installer/tests/README.md`, and `.github/CODEOWNERS`. The required status check on the repository ruleset is the owner's to set in GitHub.
- No change to what operators get, except fixes for counterexamples, each in its own PR.
- `openspec/contracts/gcode-paths/` is unchanged here. `add-ordering-checks` decides which of its entries a rank-2 property takes over.
