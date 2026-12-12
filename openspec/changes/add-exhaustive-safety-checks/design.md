## Context

See proposal.md for why. What exists today:

- **`installer/tests/lifecycle/test_power_cut_recovery.py`** forks and exits at five chosen points of an install and three of an uninstall. The firmware, THR, Box flash, and host-tuning tests cut power at their own steps. Nothing cuts power during an auto-update, Update now, the bundle swap, the boot logo write, the USB install, or the name migration.
- **Installer writes** happen in a few hundred places across `installer/runtime/` and `installer/system/`. There are 127 `atomic_write*` calls, 102 `unlink`, 34 `rmtree`, 26 `os.replace`, about 186 subprocess calls, and other direct writes. The config rollback journal lives in memory only, so recovery after a power cut relies on markers and the next run.
- **The root file system** is ext4. Valve Oil makes it asynchronous, with `commit=5,delalloc,auto_da_alloc`. On a Max 4, a file replaced by rename without `fsync` came back empty after a reset 8 s later (`openspec/observations/qidi-platform.md`). The observations record the Max 4's and one Plus 5's mounts, but not the Smart 5's.
- **Valve Oil's services** are one Rust program, `vo-services` (`rust/README.md`). `vo-status` starts installs, updates, and uninstalls by running `bootstrap.py`, so those runs are the Python installer. On their own the services change a few host files and units through the root helper. `qidi-block` keeps a block in `/etc/hosts` (written to a temporary file, synced, and renamed) and prohibit routes that go when it stops. `vo-status` sets the time zone with `timedatectl`, and runs the Python Wi-Fi join and unit starts. The VO screen is `vo-services screen`.
- **`scripts/check_print_disruption.py`** checks that each service stop, reboot, and Klipper restart in `installer/runtime/` and `installer/system/` comes after `ensure_no_print` in the same function. The Rust services have their own `ensure_no_print` (`rust/vo-services/src/status/live.rs`), which nothing scans.
- **Klipper actors.** `installer/klipper/extras/` holds 56 modules, up from 40 when this change was first written, and most of the new ones can move, heat, or act on a print: `box_heat`, `motors_off`, `phase_correction`, `shaketune`, `accel_capture`, `clear_nozzle`, `box_runout_continue`, `max4_fans`, `part_fan`, and `load_alert`. Each actor checks its own snapshot of the printer's state, and the snapshots differ. For example, `box_slot_jog` allows a paused print and `cold_cut` doesn't. Nothing lists them.
- **`scripts/check_changed.py`** picks checks by changed path, and CI runs slow checks on runners of their own.
- **The ruleset** on `dev` and `main` requires a pull request and code-owner review, but no status check. The owner merges with `--admin` after CI.

Nothing in this change needs a printer. The facts it needs are in `openspec/observations/` and the stock snapshots. The one gap, the Smart 5's mount options, is a read-only look.

## Goals / Non-Goals

**Goals:**
- Check the real installer, not a model of it.
- Make covering something new the default. A new installer write, command, or Klipper actor fails the checks until it is covered or reviewed.
- Make failures easy to act on, for a person or an agent.

**Non-Goals:**
- **The ordering check.** Injecting actors, commands, sensors, and failures into print and Box flows is `add-ordering-checks`. This change only builds the actor registry it uses.
- **Hardware.** Mechanical slips, cables, plates, host stalls, and board bootloader timing are out of scope.
- **QIDI's closed code** beyond the stand-ins. Where a property rests on a stand-in, it holds only as far as the stand-in matches QIDI.
- **The Rust services' own writes** beyond the review below. Their interface tests (`installer/tests/interface/`) already run them against a fake root.
- **A mathematical proof.** The checks are exhaustive up to their bounds. The docs say "every power-cut point", never "proven".

## Decisions

### Exhaustive checks of the real code, not a proof of a model

Lean or TLA+ would prove properties of a model written beside the code. Our bugs live in details a model would leave out, such as a rename whose directory wasn't flushed, the order of two writes in one function, or a marker read at boot. So this change enumerates every crash point on the code itself.

**Alternatives:**
- **A model first.** It risks drift, needs a new toolchain, and covers less of what has broken.
- **Random fuzzing.** It finds less per CPU minute here, and its failures don't reproduce well.

### Crash points come from Python's audit hooks

Moving every write behind one helper would mean hundreds of edits, and new code could still bypass it. Instead, each scenario runs in its own process with a `sys.addaudithook` hook that records each change the installer makes, with its call site:

- `open` for writing;
- `os.rename` and `os.replace`;
- `os.remove`, `os.rmdir`, and `os.mkdir`;
- `os.symlink`, `os.chmod`, `os.chown`, and `os.truncate`;
- `shutil.rmtree`, `shutil.move`, and `shutil.copyfile`;
- `subprocess.Popen`.

The checker also wraps `os.fsync` to track what has reached the disk.

1. A clean run lists the N changes.
2. The checker replays the scenario and forks before change k, for every k from 1 to N, plus once after change N.
3. In each fork, it applies the power-loss model and runs the next boot and run.

**Power-loss model.** It is conservative.

- File data not followed by a file `fsync` may be lost, down to an empty file. The emptied GIF backup of 26.11.18.2 happened this way, and the Max 4 observation above shows it.
- A rename or delete whose directory wasn't flushed may be undone.
- A partition write that was cut leaves a mix of old and new blocks.

The model applies to every printer until the observations record each printer's root mount.

**Commands.** A subprocess runs against a stand-in for the command, such as `systemctl`, `systemd-run`, `dpkg`, `sudo`, the flashing tools, `dd`, or `vo-services` itself (for example `vo-services qidi-block clear` at uninstall). The stand-in records what the command changes, and the checker treats that as one change. The host tests' stand-ins (`installer/tests/host/`) and the interface tests' fakes (`installer/tests/interface/`) are the starting point. A command with no stand-in fails the scenario, the same way `qidi.py`'s `_unmodelled` does.

### Start states

A scenario starts from a stock printer or from a state operators reach without a cut:

- each source in `installer/supported_upgrade_sources.yaml`, including tltg-era installs;
- a QIDI USB or zip update run over Valve Oil, which loses the ledger (#439);
- a config folder holding an operator's links, as a hand-installed Shake&Tune leaves (#531);
- an earlier release's USB drive run again after a QIDI update (#565).

### Boot and the next run

Boot runs what Valve Oil leaves enabled:

- the firmware-update resume;
- the THR rescue unit and boot catch;
- the host-reboot follow-up;
- the boot animation and its hold marker (`vo_boot_animation.py`);
- the VO screen's start check (`vo_screen_check.py`);
- the Klipper launcher (`installer/system/vo_klipper_launch.py`), run for real;
- the auto-update timer if it is due.

Then it loads Klipper's configuration under whichever Klipper the launcher chose, using the gcode_flow config loader, and checks Moonraker's configuration and the touchscreen app's files. The next run is whatever the scenario lists after the cut, such as an auto-update tick, the same command again, uninstall, or restore.

### Unreached call sites

An AST scan of `installer/runtime/` and `installer/system/` lists every call that can change the printer. Each must be reached by some scenario, or appear in `openspec/contracts/safety/unreached.yaml` with a reason and the owner's review. The scan fails on a new call that no scenario reaches.

**Shell launchers.** The launchers in `installer/release/` and `installer/usb/` are shell, which the audit hook can't see. Scenarios start where they hand over to Python. Each launcher is listed in `unreached.yaml` with what it does before that hand-over, and CODEOWNERS covers them.

### The Rust services stay outside the hook

The audit hook sees only Python. The services' own rank-1 writes were reviewed for this change:

- `qidi-block`'s `/etc/hosts` block is written to a temporary file, synced, and renamed, so a cut leaves the old file or the new one whole. Its routes don't outlive a boot.
- The time zone goes through `timedatectl`, which writes `/etc/localtime` itself.
- The Wi-Fi join is Python (`wifi_join.py`), so its scenario can run under the hook if it changes the network configuration S1.8 covers.

A new host write in `rust/vo-services/` gets the same review in its change's design. The interface tests check what the services do. A crash-point framework for Rust isn't worth its cost while the services write this little.

### The print-disruption scan covers the Rust services

`scripts/check_print_disruption.py` scans `rust/vo-services/src/` with the same rules it applies to Python. A `systemctl` verb that stops a unit, a reboot, Moonraker's restart, stop, reboot, and shutdown endpoints, or `RESTART` or `FIRMWARE_RESTART` must come after `ensure_no_print` in the same `fn`. A text scan of function bodies is enough for code this regular. The scan doesn't cover the VO screen (`rust/crates/vo-screen/`), whose commands are the operator's, as Valve Oil UI's are. Exceptions are listed in the script with their reasons. These include `qidi-block` stopping QIDI's frpc, which isn't a print-ending unit, and `qidi-agent`'s `FIRMWARE_RESTART` in power-loss resume, which runs before the resumed print starts.

**Alternative:** a Rust wrapper type that can only be built after the check. It would need every call site rewritten, and it would split the rule across two languages.

### Cost

Forking means each crash point pays only for its recovery run. An install now makes many more changes than when this change was first written. Two rules keep the cost bounded without dropping a scenario:

- Cut points that leave the same durable state after the power-loss model need one recovery run. The state is a hash of the changed paths' durable contents and the stand-ins' state.
- The PR-depth run covers every operation on each printer at its newest admitted firmware, from each start state. The deep run adds every admitted firmware and upgrade source, and a second cut during each recovery.

The `safety` check runs on a CI runner of its own, as `core-tests` does. If the PR-depth run doesn't finish within 15 minutes, it is split across runners by printer.

### One check in check_changed.py

`scripts/check_changed.py` gets `Check("safety", ...)` with its own paths:

- `installer/runtime/`, `installer/system/`, `installer/release/`, `installer/usb/`, and `installer/package.yaml`;
- `installer/klipper/` (the actor registry scan);
- `rust/vo-services/src/` (the print-disruption scan);
- `openspec/contracts/safety/`, `installer/tests/safety/`, `scripts/check_safety.py`, and `scripts/check_print_disruption.py`.

The print-disruption scan moves from `scripts/run_installer_core_tests.py` into this check. `core-tests` doesn't run for a change under `rust/`, so the scan would otherwise miss the Rust code it now covers.

The new check isn't folded into `scripts/run_installer_core_tests.py`. As its own check it gets its own runner and its own line in the plan.

### The actor registry

`openspec/contracts/safety/actors.yaml` lists each actor that can move, heat, extrude, or start, pause, resume, or end a print. Each entry gives:

- its source (module or macro);
- its triggers (timer, event, webhook, command, delayed G-code);
- what it can do;
- the state it checks before acting, such as which of `print_stats`, `pause_resume`, QIDI's task fields, or its own flags it reads as "printing";
- the property exceptions it relies on.

A static scan of `installer/klipper/extras/*.py` and `installer/klipper/macros/*.cfg` finds `register_timer`, `register_event_handler`, `register_endpoint`, `register_command`, `run_script*`, and toolhead or stepper motion. It also finds `[delayed_gcode]` sections and macros that send motion, heater, or print commands. Anything it finds that isn't in the registry fails. QIDI's and stock actors are registered too, marked as vendor. These include drying, QIDI's flow runner, timelapse, and `INIT_GLOBALS`.

`add-ordering-checks` injects each entry into the flows. Until then, the registry makes each new actor and its guard visible in review.

### First properties

The first list goes in `openspec/contracts/safety/properties.yaml` and its README. The owner's review sets the final wording.

**Rank 1: the printer can start and can be recovered**

- **S1.1 Boots.** The boot-path links and `/sbin/init` are as `boot_path` requires. Every unit Valve Oil enabled names files that exist and parse. The boot partition holds QIDI's bytes or Valve Oil's verified bytes, never a mix.
- **S1.2 Klipper starts.** `printer.cfg` and its includes load, and every section loads, under whichever Klipper the launcher picks.
- **S1.3 Moonraker and the screen start.** Moonraker's configuration parses with its components present. The touchscreen app the operator chose is enabled and its files, including `vo-services`, are whole. Nothing an earlier boot left holds the screen.
- **S1.4 Operator data is kept.** Saved variables, the `SAVE_CONFIG` block, operator-added config sections and links, and Box slot data equal what they were before the operation, or its documented migration.
- **S1.5 Recoverable.** The next install, uninstall, or restore finishes. If it refuses, the refusal names a documented recovery, and that recovery finishes. No reachable state makes every way back refuse.
- **S1.6 Back to stock.** Uninstall from any reached state leaves what uninstall promises.
- **S1.7 Boards.** From a board's first erase until its verify, a flash record and an enabled rescue path exist, and only admitted images are flashed. This assumes the bootloader behaves as the stand-ins and observations say.
- **S1.8 Reachable.** Network configuration and SSH are as before the operation.

**Rank 2: Valve Oil doesn't fail a print** (checked by `add-ordering-checks`)

- **S2.1 One mover.** No actor moves the toolhead, the extruder, or a Box motor while another actor's flow is using it. No background actor moves anything while a print is printing, paused, or extracting, or while the printer homes or probes, except listed exceptions.
- **S2.2 In bounds.** Every move stays within the printer's travel and rear windows (`installer/tests/printer_geometry.py`), and X/Y moves only when homed.
- **S2.3 Filament leaves only in the print or at the chute.**
- **S2.4 Heat ends.** After a cancel, an error, or a stop, the nozzle heater ends off or at the cancel cooldown's hold. No heater stays on without an owner past the idle timeout. A timed Box heat is its own owner until its time ends.
- **S2.5 No shutdown.** No ordering makes Klipper shut down or raise an internal error.
- **S2.6 Hands off a print.** Background actors don't start, pause, resume, or end a print, except the listed safety stops.
- **S2.7 Print order.** A print's moves run in file order with none dropped or repeated, except in cancelled objects. This holds across pause, filament change, and power-loss resume.

**Exceptions to list, each with its reason:**
- `box_spool_roll` turns empty slots during a print on its own motion queue.
- The step-loss monitor's pause, cancel, and recover.
- The pause timeout's cancel.
- Box flow safety stops.
- `cancel_probing` ending a probe.
- `motors_off` turning motors off when idle.

### Shipped bugs as regressions

Each regression is a patch under `installer/tests/safety/regressions/` that puts a shipped bug back, with the property it must break. The checker applies each to a temporary copy and expects that property to fail. The rank-1 set:

- the name migration removing the running auto-update service (#390);
- the three 26.11.18.2 power-cut strandings (an unfinished install read as hand-copied, uninstall refusing to rerun, the emptied GIF backup);
- the unmarked legacy update timer (#445);
- `/sbin` replaced by a directory;
- the USB installer's hold marker without a boot id surviving the reboot (#604);
- an operator's link in the config folder refusing every run (#531);
- uninstall after a QIDI update over Valve Oil leaving system changes behind (#439);
- an earlier USB drive run after a QIDI update leaving the update folder empty (#565).

The rank-2 regressions belong to `add-ordering-checks`. A bug whose stand-in can't express it (for example the Moonraker D-Bus hang in #390) is listed in the contract README as not covered, with the reason.

### Known counterexamples while their fixes land

The first runs will find real counterexamples, and CI can't stay red while each gets its own PR. `openspec/contracts/safety/known.yaml` lists each one with its replay id and issue. The checker reports a listed counterexample as a warning. It fails when a listed counterexample stops happening, so the entry gets removed with the fix. Adding to this file needs the owner's review like any other weakening.

### Steering is short, and the failure message does the rest

`AGENTS.md` already says the checks hold the project's rules and a failing check says what to fix. This change adds one short section before "Where changes go":

```markdown
## What must never happen

First, a printer that can't start or can't be recovered. Second, a print that Valve Oil fails. Everything else, the UI
included, ranks below both, and a choice that trades one for another takes the higher. The properties are in
`openspec/contracts/safety/README.md`. When a safety check fails, fix the code. Never weaken a property, or add an
exception or a known counterexample, to make it pass; bring the counterexample to the owner.
```

`openspec/config.yaml` gets one sentence in `context` naming `openspec/contracts/safety/` and the ranking, and no new artifact rules. `openspec/contracts/README.md` gets a Safety section on the properties, the registry, the unreached list, and the known list, and how to change each. `installer/tests/README.md` gets a section on adding a scenario, a stand-in, or a regression.

**Failure output.** The message is written for whoever reads it next. An example:

```
SAFETY S1.2 broken: Klipper starts with the configuration on disk.
  install, max4 01.01.07.02, power cut before change 214 of 731
    os.replace .vo_state.yaml.tmp -> vo_state.yaml   installer/runtime/runner.py:727
  lost in the cut: config/vo-macros/cancel.cfg (written, not flushed)
  next boot: Klipper launcher chose QIDI's Klipper; Klipper: "Unable to open config file ..."
  replay: python3 scripts/check_safety.py --replay crash:install:max4:01.01.07.02:214
Fix the code. Don't change the property; if it looks wrong, stop and ask the owner.
```

A scan failure names the call site or actor and the two ways forward. For a call site these are a scenario that reaches it or a reviewed `unreached.yaml` entry. For an actor it is a registry entry.

**Alternative:** the longer steering section and four new OpenSpec artifact rules first planned here. `AGENTS.md` has since moved to letting the checks hold the rules, and a failure message reaches the agent at the moment it matters.

### Gates

- **CODEOWNERS** gets `openspec/contracts/safety/**`, `installer/tests/safety/**`, `installer/release/*.sh`, and `installer/usb/*`. `scripts/check_safety.py` is already covered by `/scripts/check_*.py`.
- **`publish-release-installer.yml`** runs `scripts/check_safety.py --deep` before it builds and stops on failure. `workflow_dispatch` lets the deep run be started by hand on `dev`.
- **The owner** marks the `check-changed` and `core-tests` jobs, and the `safety` job once it exists, as required status checks in the `protect main` ruleset.

## Risks / Trade-offs

- **[A stand-in is wrong, so a property passes that would fail on the printer]** → Each property names the stand-ins it rests on. Observations, `box_trace`, and hardware passes keep checking them. The docs never say a pass means "safe on hardware".
- **[CI time grows with every scenario]** → State-hash pruning of cut points, PR depth at each printer's newest firmware, runners of their own, and a split by printer. No scenario is dropped. The full matrix runs at release.
- **[The first runs are red for a while]** → `known.yaml` lets fixes land one PR at a time while the checks still fail anything new.
- **[An agent games the checks]** → The steering text and failure message forbid it. CODEOWNERS makes every weakening visible to the owner. The regressions fail when a check loses its teeth.
- **[Audit hooks miss changes made in C code, by child processes, or by the Rust services]** → The installer's changes are in Python. Child processes go through stand-ins that declare their changes, and a command with no stand-in fails. The Rust services' host writes are few and reviewed, and a new one is reviewed in its change's design.
- **[The print-disruption text scan of Rust misses a call built indirectly]** → The scan fails on a `systemctl` or endpoint whose verb or target isn't spelled out, as the Python scan does.

## Migration Plan

It lands in stages, each its own PR to `dev`:

1. The property contract, steering, actor registry and scan, and the Rust print-disruption scan.
2. The crash-point check for a Max 4 install, with the `safety` check and its regressions.
3. All lifecycle operations, printers, and start states.
4. The deep run and the gates.

Fixes for counterexamples go in their own PRs. Nothing reaches operators except those fixes, and no package version or changelog entry is needed until one of them lands. To roll back, revert the PR. The checks change no shipped file.

## Open Questions

- Whether the PR-depth run needs splitting by printer. That is decided from the first measured run in CI.
