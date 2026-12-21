# Handoff: where this change stands (2026-12-21)

Branch `856`, last merged with `origin/dev` at `f0c20eb3`. Tasks 1.1–5.3, 7.1, and 7.2 are done except 3.2, 3.8, and 3.10 (see `tasks.md`). Nothing has run on a printer. No full `check_changed`, `run_installer_core_tests`, or `check_safety` run has happened on this branch yet. Only targeted test modules have run.

## Commits on this branch

- `2f7ac69e` Valve Oil UI, the VO screen, and `vo-services` read `vo_box_motion`. `AGENTS.md` rule changed (1.1).
- `766175e3` One `box.cfg` layout, Valve Oil Box firmware only, Max 4 staged-speed migration (5.1–5.3).
- `85cd3691` `vo_box_motion` primitives and settings (2.1, 2.2).
- `1755acde` QIDI's load recovery recorded in the stand-in, profile positions (3.4, 3.5).
- `41d71bf4` Flow engine and takeover registry (3.1, 3.2 partly), the feed (4.1–4.3), slot jog/spool roll/spare slots on the one queue (2.3), Box homes ignored by the X/Y homing listeners, hardware fakes (1.2).
- `dc1b59da` Design and specs updated for the maintainer's decisions.
- `8819132c` Insert and tag reads (3.3), load/unload/eject (3.6–3.8 partly), tool change, print start, resume, runout (3.9), fakes placing filament from `BoxSetup`.

## Maintainer decisions already taken (recorded in design.md D4, D5, D7, D8 and the specs)

1. Load recovery shakes copy QIDI exactly, extruding at QIDI's positions. The gcode_flow chute-purge and prime-line checks exempt only those shake strokes (`checks.load_recovery_shake()`).
2. Shake speed and accel are the same on every printer (10,000 mm/s², 350–500 mm/s, capped by the printer's limits).
3. With the load cell silent, gear and shake 12 mm, run QIDI's second 140 mm check, then ungear and extrude 30 mm and 50 mm at the chute while checking. Fail with `QDE_004_024`.
4. `diff_mv` keeps QIDI's rule with its 0.07 floor, lowered once per failed load.
5. One set of default speeds on every printer. The installer still saves the Max 4's 950 mm fast push, 25 mm/s approach, and 55 mm retract, and the Plus 5's 850 mm fast push.
6. A Box reporting firmware other than the Valve Oil Box firmware is left out at Klipper start by its reported version, with a printer warning and no config error.
7. Every printer runs the same flows (the Q2's tangle pause now marks the slot Tangled like the others).

## How the code is laid out

All in `installer/klipper/extras/`, installed as `vo_<name>.py`, section `[vo_box_motion]` in `installer/klipper/macros/box_motion.cfg`.

- `box_motion.py`: `BoxMotion` (the `vo_box_motion` object and status), `MotionSettings` (the D8 table, `VO_BOX_MOTION`), `BoxHardware`, `SlotQueue`/`SlotMover`/`SlotRail`/`SlotMotion` (moves, homes through Klipper's `HomingMove`, gear/ungear, step-clock reset), `FlowEngine` (`run`, `select_flow`, `fail(msg, code)`, `start_wipe`, `save`, `run_gcode`, `wait`, `set_tool_change`), and `Takeover`. A part takes a QIDI command by listing it in its `COMMANDS` tuple and cuts a QIDI trigger by listing it in `CUTS` (`inlet`, `hub`, `buffer`, `auto_feed`, `slot_sync`).
- `box_motion_insert.py` (`box.inserts`): inlet and hub trigger handling, the 50 mm grab, the hub run and park (QIDI's retry pattern from the harness: a 3000 mm home, then back off 100 mm and home 300 mm up to 5 times until two homes in a row reach the hub, always parking, else -1 and `QDE_004_001`), `RELOAD_ALL`, `READ_RFID`, `INIT_RFID_READ`, `INIT_BOX_STATE`.
- `box_motion_load.py` (`box.loads`): the `BOX_*`/`EXT_*` steps, `load`, `unload`, `eject`, `pull_back_stranded`, and `LOAD_/UNLOAD_/EJECT_FILAMENT_CONTROL`, `UNLOAD_FILAMENT`, `EXTRUDER_LOAD`, `EXTRUDER_UNLOAD`, `SLOT_UNLOAD`, `TIGHTEN_FILAMENT`.
- `box_motion_print.py` (`box.prints`): `T0`–`T15`, `T_MANAGER`, `TOOL_CHANGE_START/END`, `CLEAR_TOOLCHANGE_STATE`, `BOX_PRINT_START`, `TRY_RESUME_PRINT`, the runout purge and reload, `on_hub`, `on_inlet_runout`, and no-op `AUTO_RELOAD_FUNC`, `BUFFER_MONITORING`, `INIT_SYNC_BUFFER_STATE`.
- `box_motion_feed.py` (`box.feed`): `arm(slot)`, `stop()`, `usable(slot)`, `fed(slot)`, the buffer relay, the eight-push tangle and tail check, and the firmware-version check.

The published status is design D4's `task` (`flow_id`, `current_queue`, `current_step`, `is_paused`, `active_slot`, `unloading_slot`, `wipe_started`, `error`) plus `busy`, `tool_change`, and the settings fields (`fields`, `limits`, `defaults`, `settings`, `effective`, `slots`, `problems`). Valve Oil UI (`ui/src/qidi/qidi-box-task.ts`, `ui/src/state/box-model.ts`), the VO screen (`rust/crates/vo-screen/src/data/box_model.rs`), `vo-services` (`qidi_agent/errors.rs`), and `load_alert.py` read it. `multi_color_controller.box_warning_info` stays QIDI's.

Test fakes: `installer/tests/gcode_flow/box_hardware.py` models each slot's filament along the path, and is the only record of where it is. `BoxSetup` places filament from `loaded_slot`, `inlets`, `hub_slot`, and saved slot state. Endstops read 0 with filament, as on the printer. `set_buffer(asking=...)`, `load_cell.respond_after`, `BoxSetup(box_firmware=...)`, `BoxSetup.caught`, `BoxSetup.unload_error`, `inlet_ends`. QIDI's recovery tables are in `qidi.py` (`LOAD_RETRY_MOVES`, `LOAD_STALL_SHAKES`, `LOAD_CELL_SHAKES`, `LOAD_CELL_CHECK`).

Harness scripts against QIDI's real modules are in `~/.cache/valve-oil/spare-harness/scripts/`: `i856h.py`–`i856l.py` (load recovery), `vo856_insert_probe.py` (hub retries), and `vo856_d2.py` with `vo856_run.sh <tree> /h/vo856_d2.py <qidi|now|all>`. That script mounts this worktree's extras and checks that no QIDI callback moves a slot, saves, or sends G-code.

## Test state at handoff (targeted modules, run one at a time)

Passing: gcode_flow `test_box_hardware`, `test_box_inserts`, `test_box_load`, `test_box_feed`, `test_slicer_filament_change`, `test_runout_continue`, `test_slicer_pause`, `test_print_start`, `test_cancel`, `test_power_loss_resume`, `test_qidi_load_recovery`. Klipper `test_box_motion`, `test_box_motion_engine`, `test_box_motion_feed`, `test_box_motion_print`, `test_box_runout_family`, `test_load_alert`, `test_box_spare_slots`, `test_box_spool_roll`, `test_box_rfid`, `test_q2_box_names`, `test_box_load_recovery_positions`, and the homing-listener modules. Installer `test_source_patch_lifecycle_matrix`, `test_firmware_update_flow`, `test_box_firmware_flow`, `test_box_config`. UI vitest for the touched files, `vo-screen` and `vo-services` targeted cargo tests, workspace `cargo fmt` and `clippy`.

Failing:
- `gcode_flow.test_box_flows`, 41 failures, all in tests still written for QIDI's flows or in flow code:
  - The flow status doesn't report the paused step (`('', False) != ('BOX_LOAD', True)`, and `EXT_BITE` for the external load). Covers the empty-slot load, caught unload, retried cold unload, and external spool load.
  - Eject of an unloaded slot doesn't home X/Y (`'' != 'xy'`).
  - External unload with `COLD=0` heats once where the test expects two heats.
  - The "another slot's unload" test wraps QIDI's `extruder_unload_single_func`, which Valve Oil no longer calls.
  - Smart 5 caught unload doesn't leave the toolhead at the chute.
- `gcode_flow.test_box_spare_slots.test_qidi_slot_motion_waits_for_a_grab` tests `_wrap_motion` through QIDI's eject. Remove it with `_wrap_motion` (6.1).
- `scripts/check_actors.py` flags `klippy:ready` in `box_motion.py`, `box_spare_slots.py`, `box_spool_roll.py`, and `box_motion_feed.py`, because its scanner matches every list `.append` to `SlotMover.append`. Rename that method.

## What's left, by task

- **3.2:** rerun `vo856_d2.py now` on all four builds. It should report `acted=[]`. Also confirm `INIT_BOX_STATE`'s `slot_sync` save is gone now that the insert part takes the command. Take `E_LOAD` and `E_UNLOAD` too (D1 lists them, and stock `M604` sends `E_LOAD SLOT=16`), unless the maintainer says otherwise.
- **3.8:** adapt `test_box_flows.py` to Valve Oil's flows and fix the flow-code failures above. It is where cold unload and eject, `M603`, the bed drop and X/Y-only homing, the chute wipe fan, and the external spool are covered.
- **3.10:** add the load, unload, and eject cases to the uninstall test in `test_box_inserts.py`, which runs QIDI's stand-ins on the state Valve Oil leaves.
- **6.1:** remove `box_feed_motion`, `box_eject`, `box_watch`'s staged hooks, `box_loaded_slot`'s unload patch, `box_filament_guard`'s `get_max_temp_id` part, `klipper_health`'s load-cell timer cleanup, plus the now-dead `box_spare_slots._wrap_motion`, `box_rfid._guard_init_read`, `BoxHardware.feed_device`, and their tests. `box_slot_jog` and `cold_cut` blockers still read QIDI's task and must read `vo_box_motion`'s.
- **6.2:** cut `box_flow_recovery` per D10. Its buffer-monitoring code (`_buffer_monitored`) is dead. Its `T_MANAGER` wrapper still wraps the taken `T_MANAGER`. The takeover discards `box_flow_recovery`'s and `box_humidity`'s wrappers of `T_MANAGER`, `TOOL_CHANGE_START/END`, and `BOX_PRINT_START`, and `box_motion_print.py` calls their private hooks (`_start_moving`, `_end_filament_change`, `_learn_extruder_position`, `_take`) and the load part calls `drop_bed_before`, `flow_scope`, and `unload_watch`. Keep or move those. The takeover relies on `box_flow_recovery.cfg` loading before `box_motion.cfg` (alphabetical include).
- **6.3:** shrink `qidi.py`'s stand-ins and update `openspec/contracts/gcode-paths/`.
- **8.1:** docs. `docs/qidi-box.md` (around lines 177–200) still describes `RESET=1`, `FAST_SPEED_1`, and `=vendor`. `box_motion.py` still accepts `RESET=1` but Valve Oil UI no longer sends it, so document it or drop it. `docs/qidi-box.md:555`, `docs/firmware.md:74`, and `firmware/BOX_FIRMWARE.md` describe left-out Boxes per printer. Document the new printer warning for a Box on QIDI's firmware. `ui/dev/fake/box.mjs` has made-up `hub_accel`, `feed_speed`, and `feed_length` values, so align them with `box_motion.py`'s defaults.
- **8.2:** changelog.
- **9.1:** merge `origin/dev`, run `scripts/check_changed.py`, then the safety ordering check one printer at a time (`check_safety.py --only ordering --printer <p>`, `--jobs 2`, under a memory watchdog, `TMPDIR=/tmp/sct`). Cover T during a print with a failed or raised step, a same-slot change without `TOOL_CHANGE_END` then cancel or a new print, RESUME after a failed tool change, runout auto-continue, the Q2 tangle pause, the runout purge with no sensor clear, pause, cancel, resume, and print end with the feed armed, unload, eject, and tool change stopping the feed first, and Klipper restarting with a feed running. The install now edits `saved_variables.cfg` after commit (`installer/runtime/runner.py`), which may need an `openspec/contracts/safety/unreached.yaml` entry.
- **9.2:** sync the specs and archive.

## Maintainer answers (2026-12-21) and what they need

1. **A Box on QIDI's firmware:** unloads and ejects of its slots run. Only loads, tool changes, and tag reads are refused (spec and D7 updated). `box_motion_load.py` refuses all of them today, so change it and add a test.
2. **`M106 S0` before the load-cell check:** keep it, as QIDI does. No change.
3. **Cold unload or eject, Box or external spool, never wipes.** The spec already says so ("no dwell or wipe"), but the cold external-spool unload still wipes, so fix it and check the cold Box unload and eject too. The filament sensor left off between prints after `ext_heat`'s `DISABLE_ALL_SENSOR` stays as QIDI does it, since the runout sensor only acts during a print and print start and resume set it.
4. **Runout purge cap:** undecided. The maintainer needs more information. Before asking again, gather what QIDI's 50 purge cycles extrude in all, how long a slot's leftover tail can be on each printer (inlet to toolhead path, from the profiles and `box_hardware.py`'s path), what field logs show for runout purges, and what happens to the print when the cap is hit (the pause, its `QDE_004_017` wording, and how the operator continues). Bring a recommendation.
5. **Resume with the tool's slot already loaded:** just resume, as the code does now.

## Working notes for the next orchestrator

- The maintainer wants subagents to do the work and never more than one test run at a time. Wrap every test, build, or harness command in `lockf /tmp/vo856/tests.lock ...`. Only the orchestrator runs `check_changed`, `run_installer_core_tests`, or `check_safety`.
- `build/test-venv` is set up in this worktree.
- Every printer runs the same flows. A difference comes only from path lengths and bed size in the printer profile.
