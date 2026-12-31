# Design

## Context

`vo_pressure_curve` measures the loaded filament from a G-code command that refuses to run during a print, raises an error when it fails, and ends with the nozzle off and the toolhead clear of the chute. A QIDI Box print loads filament in two places: `BOX_PRINT_START` at print start, and `T_MANAGER` at a filament change. In both, the nozzle is purged and wiped at the chute after the load.

## Goals / Non-Goals

**Goals:**
- One measuring path for the page, print start, and a filament change.
- The print's own purge, wipe, and heating stay as they are and run after the measurement.

**Non-Goals:**
- Changing how a measurement is made or what counts as a good one.

## Decisions

**Measure right after the load, before the flush.** The flush, the wipes, and the heat waits that follow already bring any nozzle to a known state, so the measurement only has to put back what those don't set. Measuring after them would need the nozzle cleaned and cooled a second time before probing at print start.

**The hook at a filament change is in `T_MANAGER`, not in the slicer G-code.** Files already sliced work, both slicers' packs stay as they are, and it runs only for a change that loaded a slot. It runs inside the same guards as the load, which let moves through a cancelled part, keep the toolhead sensor off, and put the part fan back. A load that a resume finishes isn't measured. The next change to that filament is.

**Only a print that ran Valve Oil's print start measures.** Print start marks the print. A print with QIDI's start G-code, one resumed after a power loss, and one Klipper restarted during never have the mark, so a change in them runs as before.

**Purge hot first.** The filament before is still in the nozzle, and may need more heat than the new one. The measurement purges 100 mm at the hottest of the nozzle's target, the new filament's highest temperature, and at a change the last filament's, as the slicer's flush does, then goes to the measuring temperature.

**The temperature is the print file's `nozzle_temperature` for the tool**, read once from the settings at the file's end. Without it, print start uses the first layer's temperature and a change the temperature the page would offer.

**A print's measurement ends early on three things.** Klipper's cancel ends the scripts that run but not ones sent after, so the measurement compares the abort counter, as `vo_measure_z_offset` does. A pause waits for the G-code queue, which a measurement holds for minutes, so it also looks at `vo_load_alert`'s count of the operator's pauses that wait. An empty toolhead sensor ends it too, because an extruder without filament would read as a slipping one. None of these count as a failure.

**A failed measurement is saved** in `vo_unmeasured_filaments` by filament ID and name, with which of the two failed, and that one isn't tried again by itself. Otherwise a filament that can't be measured would cost up to 12 minutes in every print. A measurement by hand that works, or **Remove**, clears it.

**The start's filament prep doesn't reuse a filament that will be measured.** With a filament kept loaded between prints, the prep cleans the nozzle without a purge. When that filament is still to be measured, the prep takes the Box load branch instead. That finds the slot loaded, moves nothing, and purges and cleans as after any load.

**What is new is worked out before the prep reads it.** Print start's homing macro runs `_VO_FIND_NEW_FILAMENTS`, which lists the slots with something to measure. The prep's macro reads that list as it starts, for the reuse decision and the stage list.

## Risks / Trade-offs

- [A part waits about 12 minutes at a filament's first change, and may show a line or be weaker there] → The setting is off by default, its docs say so, and **Skip** ends it.
- [Nobody checks a result before the print uses it] → The same checks as by hand apply: the force has to repeat and follow the extruder, or nothing is saved.
- [The bed and chamber are hot, and may be heating, while the load cell is read] → Pressure advance compares forces a fraction of a second apart. A slow drift of the load cell moves the max flow's force from rest, which the growth check compares within 8 seconds. Runs so far had a cold bed, so a run with a heating chamber is worth doing before a release.
- [A pause during print start takes effect only after the prep, as today] → The measurement ends at once, so the wait is no longer than before.

## Migration Plan

Off by default, with nothing to convert. An older version ignores `vo_unmeasured_filaments` and the setting.
