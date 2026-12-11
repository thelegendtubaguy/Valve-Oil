## Context

`vo_box_runout_continue` reports, while a print is paused by a runout, the Box slots it can continue from (same material family, QIDI's own pick first, then slot order, then the external spool) and continues from one with `VO_RUNOUT_CONTINUE`. `vo_load_alert` sounds a pause once Klipper's G-code lock has been free for a second, so a pause resumed inside the command that paused stays quiet.

## Decisions

- **Trigger on QIDI's `box_filament_exhausted` sub status.** It's set for a Box runout whether QIDI's reload is off or found no slot, from the runout macro or QIDI's own code. `auto_reloading_failed` means QIDI's reload already loaded a slot and failed, so the operator looks first.
- **Run from a reactor callback through `run_script`.** The sub status changes inside the command that paused. The callback queues on the G-code lock, which Klipper hands straight to it when that command ends, so the pause never settles and the alert stays quiet when the load works. A failed load lets go of the lock with the print paused, and the alert plays as for any runout.
- **Reuse `_continue_slot`.** The automatic pick saves the tool's slot, resumes, and on a failed load puts the slot back and reports QIDI's reason, exactly as the operator's pick does.
- **Exact type, ignoring case.** The family match stays for the operator's list. The automatic pick also drops the slot that ran out, in case its inlet still reads filament after a break.
- **One try per pause.** `auto_tried` clears only when the print resumes or ends, so a load that fails and sets the runout again can't loop.

## Risks

- A multicolor print changes color where a spool runs out, and two tools can end up on one slot. The docs and the setting's text say so, and the setting is off by default.
