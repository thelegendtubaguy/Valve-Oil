# Design

## Context

Every Box flow runs through `FlowEngine` in `box_motion.py`, and every filament move through `SlotRail` (`move`, `home`, `pull`), so both are single places to record from. `HomeResult.moved` and `PullResult.cleared_at` already hold the distances. `Takeover` already gets the hub, inlet, and buffer callbacks with their event times. Every cut goes through `_VO_CUTTER_STRIKE` in `cold_cut.py`, which sends an event at its end.

Klipper's main thread runs the print, so it does no file work beyond `saved_variables.cfg`. `vo-filaments` already keeps SQLite databases in `printer_data/valve_oil/`, and nginx's `/vo-filaments/` already authorizes requests to it. Valve Oil's services together may hold 15 MB (`host-optimizations`).

Distances are counted in motor steps. A slot that slips reads long, never short.

## Goals / Non-Goals

**Goals:**
- A load is as fast as the printer's own tube allows, with no setup.
- What happened in a flow can be seen afterwards, on the printer or from a file.
- Recording and tuning can't fail a flow or a print.

**Non-Goals:**
- Live animation of a running flow. Both UIs already show its steps.
- Happy Hare's telemetry format, or any of its code. The idea is reimplemented for QIDI's hardware.

## Decisions

### D1. The flow engine and the slot rail write the record

`box_flow_record.py` holds a `Recorder` that `FlowEngine` and `SlotRail` call. A record opens in `FlowEngine.run` and closes when the flow finishes, is stopped, is replaced, or is dropped. A retry stays in its flow's record. `TOOL_CHANGE_START` opens one that its flow joins and `TOOL_CHANGE_END` closes, with the extruder's net travel after the load as the purge. A pause inside a change closes it as failed, and the resume's change is a record of its own. `hub_run`, a spare slot's eject, and the stranded pull-back run outside the engine and open their own.

A record is a JSON object:

- `v`, `id`, `kind`, `slot`, `from_slot`, `filament`, `print`, `start` (wall clock), `duration`, `result`, `error`
- `steps`: name, start, duration
- `moves`: what drives it (slot, extruder, or both), start, duration, distance asked for, distance moved, speed, the sensor it ends on, and whether that triggered
- `sensors`: time, sensor, state, and each sensor's state at the start
- `marks`: cut, purge, load cell response with the distance extruded, recovery pushes and shakes, failures, and the distances the lengths are tuned from
- `lengths`: the motion settings the flow used

Times are seconds from the start, from the same monotonic clock. Every recorder call catches its own exceptions, logs the first of each flow, and drops that record.

*Alternative:* parse `klippy.log`. It rotates, has no sensor changes, and its wording would become an interface.

### D2. Klipper keeps finished records until the service has them

Klipper registers `vo_box_flows/follow` on its API socket. `vo-filaments` holds one connection to it, gets each finished record, and answers with the record's ID once it is in the database. Klipper keeps up to 50 unanswered records in memory and drops the oldest past that. The service connects again when Klipper restarts, with a growing wait up to 30 s, and a record it gets twice is stored once by its ID.

A Klipper restart loses records not yet taken, normally none. A shutdown doesn't, since Klipper still answers its socket until it restarts.

*Alternative:* Moonraker's remote methods, as the spool library uses. That adds Moonraker to the path and another patch to it.

### D3. One database, two tables

`box_flows.db` has `flow` (one row for each flow, with its numbers) and `trace` (the record, compressed). After each insert the service deletes traces past the newest 500 and the newest 100 that failed or recovered. Rows in `flow` stay. At an estimated 100 bytes a row and 1 to 2 kB a compressed trace, 100,000 flows take about 10 MB and the traces at most about 1.2 MB. It uses `synchronous=NORMAL`, as spool use does. A database that can't be read is set aside under another name and a new one started, since nothing else depends on it.

`GET /vo-filaments/api/flows` gives a page with filters for slot, kind, and result, `GET /vo-filaments/api/flows/<id>` one record, and `GET /vo-filaments/api/flows/lengths` each slot's distances over its newest 50 loads. Texts many flows share, such as a print's name, are kept once.

### D4. Tuning lives in Klipper and doesn't need the service

The last 10 distances of each kind for each slot are saved in one variable, `vo_box_measured`. A flow resolves each length in this order:

1. The operator's value for the slot
2. The operator's value for all slots
3. The slot's own measurement
4. For the fast push, the other slots' on the same Box
5. The printer's default

*Alternative:* have the service work the lengths out. A load would then depend on a service being up.

### D5. Fast push: 25 mm short of the shortest of the last 10

A distance counts when the load ran its slot to the hub itself, the toolhead sensor was clear at the start, and the fast push or the approach tripped it with no recovery. It takes 3 to tune.

The shortest is the safe end. Slipping only makes a reading longer. A shorter tube takes effect after one load, and a longer one only leaves a slower approach until 10 loads have passed. If the push is ever too long, it still stops at the sensor, as it does today.

The margin covers the spread between loads. A Max 4 measured 15 mm (1001–1016), and the sensor is read every 10 ms, 1.5 mm at full speed. At 25 mm/s the last 25 mm takes 1 s. The Max 4 gains about 0.9 s a load. The Plus 5 loses about 0.8 s, since the 850 mm it has today runs filament into its sensor, at about 845 mm, at full speed.

### D6. Pull-back limit: only ever raised, and capped

The pull stops when the sensor clears, so a longer limit costs nothing on a good unload, and a shorter one could stop a print. The measured value is the longest of the last 10 clearing distances, held between the default 55 mm and 120 mm, the value the docs give operators to try. The 50 mm on top of the setting stays and is the margin. A retry adds to the pull before it, so filament that needed two pulls raises the limit.

### D7. The installer's own values go

Max 4 and Plus 5 installs saved `FAST_LENGTH=950` and `850`, which would count as the operator's and block tuning. Max 4 installs before 26.12.23 also saved `UNLOAD_EXTRUDER_LENGTH`, 50 and later 55, which an update unsets in the same way. Those become the printer profiles' defaults, as 950 and 820 (25 mm short of 845). The Plus 5's approach limit goes from 250 to 280 mm so a load still reaches as far. An update unsets a value for all slots that is exactly what the installer saved, by saving it as `None`, while the printer has measured nothing yet. An operator who typed the same number before the update loses it and gets their printer's measurement instead. One typed later stays, as does any other value.

### D8. Cut count

`cold_cut.py` counts at the end of each strike and saves `vo_cuts` with the total, the count since the blade was replaced, that date, and when the first cut was counted. Counting starts with a cut and not at the update, as the clock can be wrong at boot. `VO_BLADE_REPLACED` starts the second count again. A strike that ends in an error counts too, since the blade was pressed.

### D9. The replay

A pure function turns a record and a time into the filament end's position, the sensors' states, and the current step, so it can be tested without drawing. Between a move's start and end the position moves evenly. A slot that slips counts more than its filament moved, so an end is placed by what the sensors saw: a move that ends on a sensor ends there, and none passes a sensor that hasn't seen it. The scene is a new flat drawing of slots, hub, tube, toolhead sensor, extruder, cutter, and nozzle, with the tube to scale from the record's distances. `BoxScene.tsx` draws the tag writer's Box and isn't reused. Controls are play, step back and forward, a scrubber with marks for steps and errors, and speed.

A saved file is the record as JSON. Opening one checks `v` and its shape, and a file from a newer version says so. It names the filament and the print file, and the save dialog says that.

## Risks / Trade-offs

- [A worn or chattering toolhead sensor trips early] → The push gets shorter and the load slower, never faster than the tube. Distances under the setting's 100 mm minimum are ignored.
- [A tube so long that every load needs recovery never gets measured] → Those distances include stalls and can't be trusted. The Box tab shows the recoveries, and the docs say to set `FAST_LENGTH` by hand once.
- [A blade that cuts badly raises the pull-back limit] → It's capped at 120 mm, and the records show the distances growing.
- [Recording costs time on Klipper's main thread during a print] → A record is a few dozen small entries, encoded once when the flow ends. Measure it in the flow tests' host run and keep it under 5 ms.
- [Going back to an earlier release] → It ignores `vo_box_measured` and `vo_cuts` and uses its own default fast push, since the installer's saved value is gone. Loads stay correct and get a little slower.
