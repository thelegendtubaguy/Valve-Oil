## Context

See proposal.md for why. Valve Oil already owns parts of the Box:
- `box.cfg` writing
- the Box firmware
- drying and heat
- tag decoding
- slot jogs (`box_slot_jog`)
- the insert grab and spare-slot ejects (`box_spare_slots`)
- runout policy (`box_runout_continue`)

Everything else in a Box flow runs in QIDI's compiled modules, with Valve Oil wrapped around it. The facts that shape the design:

- **The hardware is the same on every printer.** Each USB Box has the same board, pins, and firmware, and the Valve Oil Box firmware is pinned for the Max 4, Plus 5, Smart 5, Q2, and Q2C. `box.cfg` puts the hub sensor (`b_endstop`, PA9), the toolhead feed sensor (`e_endstop`, PA10), the hub button (PB1), and the buffer switch (PB0) on the same pins of the last Box everywhere (`config/box.cfg`, `installer/tests/fixtures/qidi_box/q2-box.cfg`). Every printer has the same `[probe_air]` load cell on its toolhead.
- **QIDI's flows differ by printer only in its host code.** The Max 4 uses staged homes. The Plus 5, Smart 5, and Q2 use single homes. The Q2 adds a 200 mm push before the hub and feeds by gearing the slot to the extruder.
- **QIDI's touchscreen app no longer runs while Valve Oil is installed** (issue #770). The only clients of the flow state are Valve Oil UI, the VO screen, and Valve Oil's own macros and modules.
- **QIDI's Box objects provide hardware handles Valve Oil can use directly.** These are each slot's Klipper `MCU_stepper` and enable, the hub, toolhead, and inlet endstops, the Box MCU's command queue for the `mcb_*` and `set_limit_a` commands, and the tag readers. `box_slot_jog` already moves a slot stepper on its own trapq.
- **QIDI's code acts on its own.** It reacts through button callbacks registered with Klipper's `buttons` (inlet, hub), reactor timers (`b_button_callback`'s runout watch, the load-cell timers), and `box_autofeed`'s buffer relay. It also arms auto-feed from `INIT_BOX_STATE` at every Klipper start.

## Goals / Non-Goals

**Goals:**
- One flow engine and one set of motion primitives, with no branch on printer, build, or firmware. Only path lengths come from the printer profile.
- QIDI's flow, callback, timer, and feed code never runs while Valve Oil is installed. Uninstalling gives it all back, with saved slot state QIDI can read.
- Every outcome the current requirements promise is kept, including the cold unload, never homing Z, stranded filament, flow stop and retry, and the caught filament stop. It now comes from Valve Oil's own code instead of a wrapper.

**Non-Goals:**
- Replacing QIDI's Klipper config sections (`[box_stepper slotN]`, `[box_extras]`, `[multi_color_controller]`). They stay as hardware providers so `box.cfg` and uninstall stay simple.
- RS-485 Box adapters (`BoxAdapterV2`), which no printer has shown.
- A fallback that runs QIDI's flows by choice. There is no setting to go back to them.

## Decisions

**D1. Valve Oil registers the flow commands, and QIDI's are unregistered.**
- At `klippy:ready`, Valve Oil's new `vo_box_motion` module takes over these commands with `register_command(name, None)` and its own handler, as `box_spare_slots` does for `RELOAD_ALL`:
  - `LOAD_/UNLOAD_/EJECT_FILAMENT_CONTROL`
  - `T_MANAGER`
  - `BOX_PRINT_START`
  - `TRY_RESUME_PRINT`
  - `AUTO_RELOAD_FUNC`
  - `AUTO_RELOAD_FILAMENT`
  - `FLOW_RETRY`, `FLOW_STOP`
  - `RELOAD_ALL`
  - `UNLOAD_FILAMENT`
  - `E_LOAD`, `E_UNLOAD`
  - `EXTRUDER_LOAD`, `EXTRUDER_UNLOAD`, `SLOT_UNLOAD`
  - `TIGHTEN_FILAMENT`
  - `READ_RFID`, `INIT_RFID_READ`, which move the slot to the reader; `box_rfid` still decodes the tag
  - `INIT_BOX_STATE`
  - `BUFFER_MONITORING`, `INIT_SYNC_BUFFER_STATE`
  - `TOOL_CHANGE_START/END`
  - `CLEAR_TOOLCHANGE_STATE`
- The command names stay, so slicer G-code, Valve Oil's macros, Valve Oil UI, and the VO screen keep sending what they send.
- The alternative was to keep wrapping QIDI's methods with new arguments. That is what produced today's per-printer layouts and `box_flow_recovery`'s size, and it is rejected.

**D2. QIDI's own triggers are cut at the source.**
- In each slot's button callbacks, the entries for `runout_button_callback` and `box_extras.b_button_callback` are replaced with Valve Oil's handlers. `box_spare_slots` already finds these entries in `buttons.mcu_buttons[mcu].callbacks`.
- `box_autofeed`'s buffer callback is replaced the same way.
- `auto_start`/`auto_abort` and `slot_sync` become no-ops that log the call.
- The load-cell timers are never started, because Valve Oil never calls `detect_filament_loaded`.
- A harness check against QIDI's real modules shows that with Valve Oil's module loaded, no QIDI callback moves a slot, saves a variable, or sends G-code during an insert, a runout, or a buffer change.

**D3. Slot moves use Klipper's homing for sensor stops.**
- A move that ends on a sensor uses Klipper's `HomingMove` with the Box MCU's own `MCU_endstop`: the hub, the toolhead feed sensor, or the inlet. It runs on the slot stepper's own trapq, as `box_slot_jog` does today.
- This stops the move on the MCU within one step of the trigger. `box_slot_jog`'s polling overshoots by up to one 40 mm piece, and that would make park and approach lengths inexact.
- Moves of a fixed length, such as the park, a back-off, or the 50 mm grab, are plain trapq moves.
- `box_slot_jog`, `box_spare_slots`, and `box_spool_roll` move onto these primitives, so there is one mover and S2.1 holds.

**D4. One flow engine with QIDI's step names.**
- A flow is a list of steps: `BOX_HEAT`, `BOX_CUT`, `BOX_UNLOAD`, `BOX_LOAD`, `BOX_WIPE`, `BOX_EJECT`, and the `EXT_*` steps for the external spool. Each step is a Valve Oil method.
- The engine publishes `vo_box_motion.task` with the fields Valve Oil UI and the VO screen read today: `flow_id`, `current_queue`, `current_step`, `is_paused`, `active_slot`, `unloading_slot` (the slot a `BOX_UNLOAD` pulls back), `wipe_started`, and `error` with its code. When the Box pauses the print, or keeps it paused, with no paused flow, as when a runout purge never clears, `pause_error` gives that reason in the same shape. It is separate from `error` because `error` keeps the last failure of any flow until the next one starts, and it clears when the print goes on or ends. The screens switch from `multi_color_controller.task`, `vo_box_flow_recovery.wiping`, and the console to it without new wording.
- Beside `task`, `busy` says a Valve Oil slot move runs outside a flow (an insert's grab or hub run, a tag read, a jog, a spool turn, or a spare-slot eject), and `tool_change` says a tool change is between `TOOL_CHANGE_START` and `TOOL_CHANGE_END`. They replace QIDI's `box_button_state` and `is_tool_change`, which QIDI's callbacks and commands set and which no longer run.
- A failed step pauses the flow. `FLOW_RETRY` reruns it and `FLOW_STOP` ends it, with no G-code lock held across the stop (#174).
- Flow selection follows the decision tables recorded in `installer/tests/gcode_flow/qidi.py`, except flow −1. Where QIDI's table gives −1 (filament at the toolhead, hub clear, a Box slot recorded), Valve Oil runs its stranded-filament pull-back first.

**D5. Load, unload, insert, and eject are the same moves on every printer.**
- **Insert:**
  1. Grab 50 mm.
  2. Home to the hub at `HUB_SPEED`/`HUB_ACCEL`.
  3. Back off and re-approach the hub up to the attempts QIDI made.
  4. Park `PARK_LENGTH` back.
  5. Read the tag on the way, between prints, and save the slot 1.
- **Load:**
  1. Home to the hub.
  2. Home to the toolhead feed sensor within `FAST_LENGTH` at `FAST_SPEED`, then at `APPROACH_SPEED` for the measured remainder.
  3. Gear the slot to the extruder and extrude until the load cell responds, at most 140 mm, as QIDI's check does, through `[probe_air]`.
  4. Ungear the slot and arm the feed.
- **Unload:**
  1. Stop the feed and reset the slot's step clock.
  2. Gear the slot to the extruder.
  3. Retract `UNLOAD_EXTRUDER_LENGTH`.
  4. Pull until the toolhead sensor clears, within the caught-filament limit.
  5. Home back to the hub clear at `UNLOAD_SPEED`/`UNLOAD_ACCEL`.
  6. Park `PARK_LENGTH` back at `PARK_SPEED`/`PARK_ACCEL`.
- **Eject:** home back until the inlet clears.
- **Tag read:** the insert's run to the hub and park, with the reader polled on the way.
- **Paths, not code, differ by printer.** The default `FAST_LENGTH` and the approach limit after it are the only per-printer values, from each printer profile. Until they are measured, they are QIDI's:

  | Printer | Fast push | Approach limit |
  |---|---|---|
  | Max 4 | 930 mm | 240 mm |
  | Plus 5 | 720 mm | 250 mm |
  | Smart 5 | 610 mm | 250 mm |
  | Q2, Q2C | 660 mm | 350 mm |

  The project's current release defaults are 950 mm on the Max 4 and 850 mm on the Plus 5. The Q2's 200 mm push becomes part of its run to the hub.
- **Load recovery is QIDI's, in one routine.** QIDI's code on every build tries the same things in the same order, and only the toolhead positions follow the bed size. Valve Oil runs that one routine everywhere, taking the positions from the printer profile, as it does for the cutter and chute.
  - When the toolhead feed sensor doesn't trip:
    1. Move the toolhead to the first retry position and push the slot up to 150 mm at 10 mm/s until the sensor trips.
    2. Move to the second retry position and push again.
    3. Gear the slot to the extruder and shake the toolhead, extruding 6.5 mm on each fast stroke and 1 mm slowly after it, 30 mm in all. Then ungear.
    4. Push once more, then fail with `QDE_004_006` at the chute.
  - When the toolhead sensor trips but the load cell doesn't respond:
    1. Lower `diff_mv` as below, then shake the toolhead with the slot still geared to the extruder, extruding 3 mm on each stroke, 12 mm in all, ending at the chute.
    2. Run a second full load-cell check, with a fresh baseline, up to 140 mm, the slot still geared, against the lowered `diff_mv`.
    3. Ungear the slot. At the chute, extrude 30 mm and then 50 mm, checking the load cell all the while. The load passes if it responds.
    4. Otherwise fail with `QDE_004_024`.
  - The shakes extrude at QIDI's positions for the printer, from the profile's `box_retry_*` and `box_shake_*` values. They are the only Box-flow extrusion away from the chute, and the `gcode_flow` checks that a flow purges only at the chute exempt them and nothing else.
  - Shakes run at 10,000 mm/s² and 350–500 mm/s on every printer, capped at the printer's `max_velocity` and `max_accel`.
  - QIDI's values (harness, 2026-12-21, all four builds):

    | Printer | First retry | Second retry | Shake strokes |
    |---|---|---|---|
    | Max 4 | X30 Y30 | X390 Y30 | X30 Y125–255, then X125–255 Y380 |
    | Plus 5 | X30 Y30 | X315 Y30 | X30 Y95–225, then X95–225 Y315 |
    | Smart 5 | X3 Y3 | X150 Y3 | X3 Y25–155, then X25–155 Y180 |
    | Q2, Q2C | X0 Y17 | none in QIDI's code, X260 Y17 chosen | X0 Y70–200, then X70–200 Y270 |

  - QIDI's code differs from this in these places, all in software:
    - The Q2's code tries only one position. Valve Oil adds a second at X260 Y17, mirroring the others at the right front. The Q2's cutter is at the front left, so the position is clear of it, and 15 mm inside the Q2's 275 mm X travel.
    - The Q2's code has no load-cell check and just extrudes 25 mm, though the Q2 has the same `[probe_air]` load cell. Valve Oil checks it on the Q2 too.
    - QIDI's code extrudes the last 30 mm and 50 mm at the chute without checking the load cell, and fails the load whatever it does. Valve Oil checks it during them and passes the load if it responds.
    - QIDI's load-cell shake drops its acceleration change through a `M400M204` typo, and the Smart 5's runs at F15000. Valve Oil copies neither.
  - **The load-cell threshold keeps QIDI's rule, its floor included.** From QIDI's real modules in the harness on all four builds (2026-12-21):
    - A check takes a baseline, the median of about 20 readings, and passes once five readings in a row, 0.2 s apart, each differ from it by more than `diff_mv`, either way. A lower `diff_mv` lets a load pass on a smaller force.
    - The check uses the saved `diff_mv`, 0.1 when none is saved. A load whose first check fails saves `max(diff_mv - 0.01, 0.07)` once, before the shake. A saved value below 0.07 is raised to 0.07. This holds on every printer, the Q2 included.
    - Saved values carry over on update, so a printer QIDI already lowered keeps its value. Support bundles show two reporters' Plus 5s at 0.09 and every other Box printer at the default, and the floor keeps any printer from drifting below 0.07.

**Runout purge (maintainer, 2026-12-21).**
- A slot's rest is purged for up to 40 cycles of 100 mm (4 m) on every printer. It replaces the slot's load path plus a margin. The rest can be the whole tube from the slot's inlet to the toolhead, about 2 m on the Max 4 and Plus 5 and perhaps 3.1 m, and a field Max 4 purge took about 20 cycles. QIDI stops after 50 cycles.
- Each cycle, and the last 25 mm, ends with `VO_WIPE_NOZZLE_DROP`, so waste doesn't build up in the chute or on the nozzle. The tool change that follows doesn't cut or wipe.
- When the cap is hit the print pauses. The operator pulls the rest out and resumes, and the empty slot's tools move to its backup then.

**D6. One feed during printing, driven by Valve Oil on the Valve Oil Box firmware.**
- Valve Oil's host code replaces `box_autofeed.so`'s role, as follows:
  - It configures the Box's feed device for the loaded slot.
  - It reads the buffer switch on PB0 itself.
  - It relays the switch with `set_limit_a`.
  - It arms with `mcb_auto_start` at `FEED_SPEED`/`FEED_LENGTH`.
  - It always stops a running feed before re-arming or moving the slot. The firmware already restores the step clock on a stop.
- Wrap detection becomes Valve Oil's own. Eight feeds in a row ending with the buffer still asking count as a wrap, as QIDI counted them.
- A wrap pauses the print from the feed, which runs in the background, and `box_runout_continue` may then carry on from another slot where the operator set it to. Both are exceptions to safety property S2.6 (maintainer, 2026-12-21), in place of the one for `box_flow_recovery`'s stops, which are gone.
- The feed stops on pause, cancel, end, unload, and Klipper start, and arms on load, resume, and print start. That closes the "armed through pauses" fault.
- The Q2 and Q2C use the same feed. Their `box.cfg` gets the same feed section as the other printers, in place of `[box_extras] buffer_pin`. The Q2's two rotation distances, `BUFFER_MONITORING`, and the slot geared to the extruder during a print go away.
- The alternative was to gear the slot to the extruder on every printer, as the Q2 does. It was rejected because it needs the slot geared through every print move, which is where the step-clock faults came from, and the USB Box printers' buffers were built for Box-side pushes.

**D7. A Box not on the Valve Oil Box firmware is left out.**
- The feed in D6 needs the firmware's fixed feed and step-clock commands. The Box monitor that writes `box.cfg` already leaves out a Box by its USB product when Klipper can't use its firmware. QIDI's `02.03.01.21` has the same USB product as the Valve Oil Box firmware, so `box.cfg` may still list a Box on it.
- At Klipper start, `vo_box_motion` reads the version each listed Box reports and leaves out one not on the Valve Oil Box firmware with the feed fixes. It raises a printer warning and no config error, gives the Box no feed, and loads, tool changes, and tag reads refuse its slots. Unloads and ejects still run, so its filament can come out.
- The installer and the update check flash every Box, as they already offer to (`./box-firmware.sh install`).
- The printer still starts and prints from the external spool with any Box left out.

**D8. One settings table, settable for all slots or one slot.**
- The settings are saved as `vo_box_<setting>`, with `_slotN` for one slot. The flow engine reads them at each move, so the slot is always known and every setting can be set for one slot.
- On update, the Max 4's `vo_box_load_fast_speed_1` becomes `vo_box_load_fast_speed`. The faster of `unload_speed_1`/`_2` becomes `vo_box_unload_speed`, because the slower stage only ramped up to it. The old names are then removed, with their slot overrides. Klipper can't delete a saved variable, so the installer removes them from `saved_variables.cfg` after the install commits.
- Release defaults are the measured path lengths and the Max 4's 25 mm/s approach and 55 mm extruder retract, which the project already ships. The installer saves them. Every speed and acceleration, and the extruder retract, have one default on every printer, the value most of QIDI's builds use for that move: approach 10 mm/s, fast push 100 mm/s, unload 100 mm/s at 50 mm/s², extruder retract 120 mm, and feed 18 mm at 40 mm/s.
- `VO_BOX_MOTION` and the Load/unload motion card show one table on every printer.

**D9. Saved slot state keeps QIDI's meaning.**
- Valve Oil writes `slotN` (0, 1, 2, 3, −1, −2), `last_load_slot`, `slot_sync`, `value_tN`, `extrude_state`, and `last_load_filament_id` as QIDI does, through `SAVE_VARIABLE`.
- After an uninstall, QIDI's code finds the Box as it left it. `vo_box_hub_slot` stays Valve Oil's record of filament at the hub.

**D10. Modules fold into `vo_box_motion` or stay as policy.**
- These go: `box_feed_motion`, `box_eject`, the staged hooks in `box_watch`, the unload patch in `box_loaded_slot`, the `get_max_temp_id` part of `box_filament_guard`, and the load-cell timer cleanup in `klipper_health`.
- `box_flow_recovery` keeps only what isn't a QIDI wrapper:
  - the bed drop and X/Y-only homing for flows
  - the cold context
  - cancelled parts
  - power-loss resume
  - the stranded and caught-filament rules, which the engine calls
- `box_runout_continue` keeps its slot policy and calls the engine's reload instead of QIDI's.

## Risks / Trade-offs

- **[Every Box tool change in a print runs new code]** → End-to-end `gcode_flow` scenarios run each flow on all five printers with hardware fakes. The safety ordering flows run against `vo_box_motion`. A harness check runs Valve Oil's module beside QIDI's real modules on each build. The maintainer checks loads, unloads, tool changes, runouts, and feeding on printers before release.
- **[A Box on QIDI's `02.03.01.13` or `02.03.01.21` stops being used until flashed]** → The update flashes it as it does other Boxes, and a printer warning says why it's left out.
- **[Homing on Box endstops from a non-toolhead trapq is new to Valve Oil]** → The harness runs Klipper's real homing code against the Box MCU fake before any printer run. The 50 mm grab and parks stay plain moves.
- **[The Q2's second retry position isn't QIDI's]** → X260 Y17 is on the side away from the cutter and inside the Q2's travel, and each recovery step is logged with its outcome, so field logs show whether it helps.
- **[Default path lengths are QIDI's, not measured]** → They reproduce today's reach. Measuring each printer is a later change that touches only the profile values.
- **[Fluidd's Box display goes stale during a flow]** → Valve Oil UI and the VO screen are the Box clients, and Fluidd is being dropped. Fluidd's Load and Unload still send commands Valve Oil runs.
- **[Uninstall must hand a consistent Box back to QIDI]** → D9's saved state, plus an uninstall test that runs QIDI's stand-ins on the saved state Valve Oil leaves.

## Migration Plan

1. The update flashes the Valve Oil Box firmware on Boxes not yet on it. This happens while idle, as today.
2. The update rewrites `box.cfg` with the shared feed section and migrates the saved settings (D8).
3. Klipper restarts, and `vo_box_motion` takes the commands and callbacks at ready.
4. A flow running in QIDI's code when the update starts isn't possible. The installer already refuses to run during a print or a Box flow.
5. Rollback is an install of the previous release. It writes its own `box.cfg`, and QIDI's flows find D9's saved state.
