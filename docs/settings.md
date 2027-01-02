# Settings and commands

## Print tunes

In Settings → Alerts → Sounds and lights, choose a print start tune and a
print finish tune independently. Print start defaults to Off and print finish defaults to the original beep. Play previews the
selected tune on the printer's beeper. The start tune plays when the print
enters the printing state. The finish tune plays on successful completion.
Resuming, cancelling or failing a print does not trigger either tune.
Quiet hours can mute the beeper as usual.

The choices use the built-in load alert tunes. MIDI files cannot be uploaded
from this menu.

[← Back to the README](../README.md)

Every setting this project adds, in one place. Run these from Fluidd's console. Valve Oil UI's [Settings](valve-oil-ui.md#printer-settings) sets the saved settings too.

## Saved settings

Set with `SAVE_VARIABLE VARIABLE=<name> VALUE=<value>`. They survive restarts and updates, and work with files you've already sliced unless noted.

| Setting | Default | What it does |
|---|---|---|
| [`vo_keep_loaded_between_prints`](print-start.md#end-of-print-filament) | `1` | `1` keeps Box filament loaded after a print; `0` cuts and unloads it. |
| [`vo_polar_cooler_attached`](print-start.md#polar-cooler) | `1` | `0` says no polar cooler is plugged in, so the print dialog and the fan controls don't offer it. Klipper can't tell on its own. Max 4 and Plus 5 only. |
| [`vo_start_bed_mesh_profile`](print-start.md#reuse-a-saved-bed-mesh) | `""` | A profile name loads that saved bed mesh at print start; empty measures a fresh mesh. Quote it: `VALUE='"default"'`. |
| [`vo_staggered_start_heating`](print-start.md#staggered-heating) | `0` | `1` heats the bed, chamber, then nozzle in turn. Needs current start G-code. |
| [`vo_staggered_start_heating_dwell_seconds`](print-start.md#staggered-heating) | `10` | Pause between staggered heating stages, in seconds. |
| [`vo_chamber_heat_aux_fan`](print-start.md#auxiliary-fan-while-heating-the-chamber) | `50` | The auxiliary fan's speed in % while print start waits for the chamber: `0`, `25`, `50`, `75`, or `100`. `0` leaves the fan as it is. Max 4, Plus 5, and Q2. |
| [`vo_pause_timeout_hours`](print-start.md#long-pauses) | `72` | Hours a print can sit paused before it's cancelled. |
| [`vo_bed_mesh_fade_end`](print-start.md#bed-mesh-fade) | `10` | Height in mm by which the bed mesh fades out, from 1 mm. `0` applies the mesh at every height, as QIDI does. Values above `0` and below `5` count as `5`. Takes effect when Klipper next restarts. |
| [`vo_bed_mesh_min`](print-start.md#bed-mesh-area-and-probe-points) | Unset | The bed mesh's lowest X and Y in mm, as `[30,30]`. Unset, the `mesh_min` in `printer.cfg` is used. Takes effect when Klipper next restarts. |
| [`vo_bed_mesh_max`](print-start.md#bed-mesh-area-and-probe-points) | Unset | The bed mesh's highest X and Y in mm, as `[290,290]`. Unset, the `mesh_max` in `printer.cfg` is used. Takes effect when Klipper next restarts. |
| [`vo_bed_mesh_probe_count`](print-start.md#bed-mesh-area-and-probe-points) | Unset | Probe points along X and Y, as `[9,9]`. Unset, the `probe_count` in `printer.cfg` is used. Takes effect when Klipper next restarts. |
| [`vo_measure_z_offset`](print-start.md#measure-the-z-offset-before-each-print) | `0` | `1` measures the Z offset with a test line before each print. |
| [`vo_measure_new_filaments`](tools.md#measure-new-filaments-during-prints) | `0` | `1` measures a filament's pressure advance and max flow the first time a print uses it. |
| [`vo_measure_z_offset_pause`](print-start.md#measure-the-z-offset-before-each-print) | `1` | `0` prints with the saved Z offset when it can't be measured, instead of pausing. |
| [`vo_motors_off_minutes`](print-start.md#motors-off-between-prints) | `5` | Minutes with nothing running, unless a print is running or paused, before the motors turn off: `5`, `10`, `30`, or `60`. `0` leaves them on until QIDI's 12-hour idle timeout, and on the Q2, whose idle timeout leaves the motors on, until a print ends or is cancelled. |
| [`vo_box_link_monitor`](troubleshooting.md#box-link-monitor) | `0` | `1` records Box disconnect details to `vo_box_link.log`. |
| [`vo_homing_guard`](fixes.md#xy-homing-grinding-into-the-frame) | `1` | `0` stops the guard that checks each X and Y touch is armed before it moves and ends one grinding into the frame. Max 4 only. |
| [`vo_step_loss_monitor`](tools.md#xy-step-loss-monitor) | `1` | Pauses the print and warns when an X or Y motor slips, and cancels it during print start. `0` turns it off. On the Smart 5 it's `0` unless you set it, and slips are then only written to `klippy.log`. Max 4 and Smart 5 only. |
| [`vo_step_loss_recovery`](tools.md#correcting-the-position-after-a-slip) | `0` | `1` corrects the toolhead position after a print's first slip and keeps printing instead of pausing. It keeps the step-loss monitor on, whatever `vo_step_loss_monitor` says. Max 4 and Smart 5 only. |
| [`vo_quiet_z_motors`](tools.md#max-4-z-motors) | `1` | `0` switches the Z motors to QIDI's louder mode while printing. Takes effect at the next print start or resume. Max 4 only. |
| [`vo_hotend_fan_pin`](tools.md#hotend-fan) | `"thr:pa15"` on the Max 4, `"thr:pa11"` on the others | The toolhead board pin the hotend fan is on: QIDI's, or `thr:pb10`. Unset, the pin in `printer.cfg` is used, and saved here when it's `THR:PB10`. Quote it: `VALUE='"thr:pb10"'`. Takes effect when Klipper next restarts. |
| [`vo_hotend_fan_speed_check`](tools.md#hotend-fan) | `1` | `0` runs the hotend fan without checking that it turns, for a fan with two wires, which can't report its speed. Saved as `0` when `printer.cfg` has no `tachometer_pin` for the fan. Takes effect when Klipper next restarts. |
| [`vo_board_fan_speed`](tools.md#max-4-fans) | `60` | The mainboard fan's speed in %, from `60`, QIDI's, to `100`. Unset, the speed in `printer.cfg` is used. Max 4 only. |
| [`vo_exhaust_fan_frequency`](tools.md#fan-pwm-frequency) | `100` | How often the exhaust fan switches on and off below full speed, in Hz, from `30` to `1000`. Takes effect when Klipper next restarts. |
| [`vo_resonance_sweep`](tools.md#input-shaper-calibration) | `1` | `0` runs QIDI's resonance test for input shaper calibration instead of the newer sweeping one. |
| [`vo_box_humidity_warning`](qidi-box.md#box-humidity) | `1` | `0` stops the console line and printer warning when a print takes a QIDI Box slot in a humid Box. |
| [`vo_box_humidity_all_types`](qidi-box.md#box-humidity) | `0` | `1` includes all known filament types in the humidity warning. By default only moisture-sensitive types warn. |
| [`vo_box_humidity_threshold`](qidi-box.md#box-humidity) | `40` | QIDI Box humidity in %, from `10` to `90`, at or above which that warning comes. |
| [`vo_box_runout`](qidi-box.md#when-a-spool-runs-out) | `"pause"` | What a print does when a QIDI Box slot with no backups runs out: `pause`, `type` to carry on from a loaded slot of the same filament type, or `type_color` from one of the same type and color. Quote it: `VALUE='"type"'`. |
| [`vo_box_fan_threshold`](qidi-box.md#box-fans-on-a-warm-printer) | `35` | Box air temperature in °C, from `35` to `45`, above which USB QIDI Box circulation fans run. |
| [`vo_box_fan_hysteresis`](qidi-box.md#box-fans-on-a-warm-printer) | `0.5` | How far in °C, from `0` to `2`, the Box air falls below `vo_box_fan_threshold` before the fans start their minute's run-on. |
| [`vo_box1_left_fan_speed`](qidi-box.md#box-fan-speed) | `100` | Speed in %, from `0` to `100`, of the left circulation fan of USB QIDI Box 1 until its side of the heating plate gets hot. `vo_box2_left_fan_speed` is Box 2's, up to `vo_box4_left_fan_speed`. |
| [`vo_box1_right_fan_speed`](qidi-box.md#box-fan-speed) | `100` | The same for the right fan. |
| [`vo_box_fan_ramp_start`](qidi-box.md#box-fan-speed) | `80` | Heating plate temperature in °C, from `40` to `130`, above which a Box fan set below `100` gets faster. |
| [`vo_box_fan_ramp_full`](qidi-box.md#box-fan-speed) | `100` | Heating plate temperature in °C, from `40` to `130`, from which every Box fan runs at full speed. |
| [`vo_box_fan_frequency`](tools.md#fan-pwm-frequency) | `100` | How often the circulation fans of every USB QIDI Box switch on and off below full speed, in Hz, from `30` to `1000`. Takes effect when Klipper next restarts. |
| [`vo_box_heater_pwm_cycle_time`](qidi-box.md#box-heater-switching-speed) | `0.1` | Seconds per on-off cycle of each USB QIDI Box heater, from `0.01` to `0.1`. Shorter can stop lights flickering. Takes effect when Klipper next restarts. |
| [`vo_load_alert_tune`](qidi-box.md#load-alert) | `"fanfare"` | The tune the beeper plays while an external spool load waits for filament, and when a print pauses on its own: `fanfare`, `chime`, `cuckoo`, `arcade`, `robot`, `waltz`, or `off`. Quote it: `VALUE='"robot"'`. |
| [`vo_load_alert_light`](qidi-box.md#load-alert) | `1` | `0` stops the RGB light breathing amber while an external spool load waits for filament or a print has paused on its own. Max 4, Plus 5, and Smart 5. |
| [`vo_print_ready_tune`](print-tune-custom.md) | `"off"` | Plays after the Valve Oil prime line. |
| [`vo_printer_ready_tune`](print-tune-custom.md) | `"off"` | Plays once after printer boot when Klipper is ready. |
| [`vo_finish_light`](print-start.md#finished-print-light) | `1` | `0` stops the RGB light breathing in the printer's color when a print finishes. Max 4, Plus 5, and Smart 5. |
| [`vo_print_start_tune`](settings.md#print-tunes) | `"off"` | Plays the selected beeper tune when a print starts. Uses the same choices as the external spool load tune. |
| [`vo_print_finish_tune`](settings.md#print-tunes) | `"off"` | Plays the selected beeper tune when a print completes successfully. Uses the same choices as the external spool load tune. |
| [`vo_quiet_hours`](#quiet-hours) | `0` | `1` turns on [quiet hours](#quiet-hours). |
| [`vo_quiet_hours_start`](#quiet-hours) | `22` | The hour quiet hours start, from `0` to `23`, on the printer's clock. |
| [`vo_quiet_hours_end`](#quiet-hours) | `8` | The hour quiet hours end, from `0` to `23`. The same hour as the start turns them off. |
| [`vo_quiet_hours_speed`](#quiet-hours) | `75` | A print's speed and acceleration during quiet hours, in %, from `50` to `100`. |
| [`vo_quiet_hours_exhaust`](#quiet-hours) | `50` | The fastest the exhaust fan runs during quiet hours, in %, from `0` to `100`. |
| [`vo_quiet_hours_lights`](#quiet-hours) | `1` | `0` leaves the lights as they are during quiet hours. |
| [`vo_quiet_hours_beeper`](#quiet-hours) | `1` | `0` lets the beeper sound during quiet hours. |

## Commands

Valve Oil's earlier `TLTG_` command names, and the earlier `OPTIMIZED_` names of several print macros, still work. Each runs the `VO_` command and says what it's called now. The `OPTIMIZED_` macros the slicer packs call keep their names.

| Command | What it does |
|---|---|
| [`VO_PRINT_CHOICE FILE= [MESH_PROFILE=] [POLAR_COOLER=0\|1]`](print-start.md#mesh-and-polar-cooler-for-one-print) | Chooses the bed mesh (a saved mesh's name, or `""` for an adaptive mesh) and the polar cooler for the next print of `FILE`, as Valve Oil UI's print dialog does. Only that print uses it. `CLEAR=1` drops it. Not during a print. |
| [`VO_PRINT_SCHEDULE FILE= AT= [SLOTS=] [MESH_PROFILE=] [POLAR_COOLER=0\|1]`](print-start.md#schedule-a-print) | Starts `FILE` at `AT`, in seconds since 1970, up to 7 days ahead, as Valve Oil UI's print dialog does with **Later**. `SLOTS=0:3,1:16` gives each tool's Box slot, 0 to 15 for 1A to 4D and 16 for the external spool. If another print starts first, it goes in the [queue](print-start.md#queue-prints) at `AT` instead. `CANCEL=1` drops the scheduled print, and `DISMISS=1` dismisses the note about one that didn't start. Not during a print. |
| [`VO_MEASURE_Z_OFFSET NOZZLETEMP= BEDTEMP= NOZZLE=`](print-start.md#measure-the-z-offset-before-each-print) | Measures the Z offset with a test line between prints and shows it without changing anything. |
| [`VO_PROBE_OFFSET_ACKNOWLEDGE`](print-start.md#the-probes-z-offset) | Acknowledges that Valve Oil reset the probe's Z offset to QIDI's value, so prints can start again. |
| [`VO_USER_MACROS_RELOAD`](valve-oil-ui.md#your-own-macros) | Loads your own macros from `vo-user-macros.cfg` again without restarting Klipper, and lists any it couldn't load with the reason. Valve Oil UI sends it when you save a macro. |
| [`VO_KLIPPER`](klipper.md#if-it-doesnt-match-what-was-installed) | Says which release of Valve Oil's Klipper is running, and what changed since it was installed. |
| [`VO_BOX_MOTION`](qidi-box.md#load-and-unload-speed) | Shows or sets how fast and how far the QIDI Box moves filament when it loads, unloads, parks, and feeds a print, for all slots or one. `RESET=1` puts everything back to the defaults and measures the lengths again. |
| [`VO_RETRACT LENGTH= SPEED=`](qidi-box.md#extruding-and-retracting-by-hand) | Retracts the filament at the toolhead by `LENGTH` mm at `SPEED` mm/s, and pulls a loaded QIDI Box slot back with it. |
| [`VO_BOX_FEED_RETRY`](qidi-box.md#extruding-and-retracting-by-hand) | Has the QIDI Box feed the loaded slot again after it stopped with no print running. |
| [`VO_BOX_SLOT_JOG SLOT= DISTANCE=`](qidi-box.md#moving-a-slot-by-hand) | Moves a QIDI Box slot's filament toward the toolhead or back toward the spool by a set distance. |
| [`VO_BOX_PURGE_REST`](qidi-box.md#a-print-that-ends-after-a-slot-ran-out) | Purges the rest of a QIDI Box slot that ran out from the toolhead at the waste chute. Not during a print. |
| [`VO_BOX_SLOT_EJECT SLOT=`](qidi-box.md#ejecting-during-a-print) | Ejects a QIDI Box slot the running print doesn't use, while it prints. |
| [`VO_BOX_HUMIDITY`](qidi-box.md#box-humidity) | Shows each QIDI Box's humidity and temperature, how long it has been at or above the warning level, and the humidity warning settings. |
| [`M300 [S<Hz>] [P<ms>]`](tools.md#beeper-songs) | Plays a note on the beeper, as Marlin's `M300` does. `S0` rests. |
| [`VO_LOAD_ALERT_TEST [TUNE=] [PART=call\|answer\|both]`](qidi-box.md#load-alert) | Plays a load alert tune on the beeper: the part played while waiting, the part played when the filament goes in, or both. |
| [`VO_BOX_RFID_REPORT SLOT= [SECONDS=]`](qidi-box.md#spools-that-dont-read) | Reads the spool tag in a QIDI Box slot into a report you can share. Needs the Valve Oil Box firmware. |
| [`VO_BOX_RFID_SCAN SLOT=`](qidi-box.md#finding-a-spools-tag) | Turns the spool on an empty QIDI Box slot backward, up to a little over one full turn, until its tag comes past, and reads it. Needs the Valve Oil Box firmware. |
| [`VO_BOX_RFID_WRITE SLOT= [FILAMENT=] [COLORS=] [FORMAT=OPENSPOOL] [NAME=0] [SECONDS=]`](qidi-box.md#writing-spool-tags) | Writes a filament to the spool tag in a QIDI Box slot, in QIDI's layout or as OpenSpool, turning an empty slot's spool until the tag comes past. Needs the Valve Oil Box firmware. |
| [`VO_BOX_RFID_BLANK_TAG SLOT= FILAMENT= COLORS=`, `VO_BOX_RFID_BLANK_TAG SLOT= IGNORE=1`](qidi-box.md#blank-tags) | Sets a QIDI Box slot whose spool has a blank tag to a filament, and writes the tag the next time it comes past the reader, or stops asking about that tag. Needs the Valve Oil Box firmware. |
| [`VO_BOX_RFID_TEST SLOT= ACTION=SCAN\|WRITE`](qidi-box.md#writing-spool-tags) | Diagnostic: lists the tags a QIDI Box reader sees, or writes one with every option. |
| [`VO_BOX_BACKUPS SLOT= ORDER=`](qidi-box.md#choosing-backups) | Sets the backup order for a QIDI Box slot. `SLOT=0 ORDER=3,1` uses 1D then 1B for 1A. `ORDER=clear` removes the order. |
| [`VO_RUNOUT_CONTINUE SLOT=`](qidi-box.md#when-a-slot-runs-out-during-a-print) | Continues a print paused because a QIDI Box slot or the external spool ran out, from the given Box slot or the external spool (16), for the rest of the print. |
| [`VO_BOX_TANGLE_CLEAR SLOT=`](qidi-box.md#when-a-spool-is-tangled) | Clears a QIDI Box slot's **Tangled** mark once its spool turns freely. |
| [`VO_CUT_FILAMENT`](qidi-box.md#cutting-the-filament) | Cuts the filament at the toolhead, at any nozzle temperature, homing X and Y first if needed. Not during a print. |
| [`VO_BLADE_REPLACED`](qidi-box.md#how-many-cuts-the-blade-has-made) | Starts counting the filament cutter's cuts from 0 for a new blade. |
| [`UNLOAD_FILAMENT_CONTROL SLOT= COLD=`, `EJECT_FILAMENT_CONTROL SLOT= COLD=`](qidi-box.md#unloading-and-ejecting-cold) | Unloads or ejects a Box slot, or unloads the external spool, without heating the nozzle between prints, the default; `COLD=0` heats it first. `COLD=1` is refused during a print. |
| [`VO_LIGHT_EFFECT EFFECT= [RED= GREEN= BLUE=] [BRIGHTNESS=] [SPEED=] [DIRECTION=]`](valve-oil-ui.md#the-rgb-light) | Sets the RGB light's effect on the Max 4, Plus 5, and Smart 5: `solid`, `breathe`, `flow`, `rainbow`, `comet`, `spread`, or `flash`, or `status` for QIDI's status light, `off`, or `on` for the last effect. Colors are 0 to 255, brightness 0 to 100, speed `slow`, `normal`, or `fast`, and direction 0 or 1. What it leaves out stays as it was. |
| [`VO_FILAMENT_SENSOR ENABLE=0\|1`](tools.md#external-spool-runout-sensor) | Stops or restores external spool runout pauses until Klipper restarts. |
| [`VO_SPOOL_LIBRARY SLOT= SPOOL=`](spoolman.md#giving-each-slot-its-spool) | Sets the spool for a QIDI Box slot or the external spool, in the [spool library](qidi-box.md#the-spool-library) or Spoolman, whichever you use. Its filament is counted whenever that slot is loaded. No parameters lists them, and `RESET=1` clears them. |
| [`VO_SPOOL_LIBRARY SLOT= NEW=1`](qidi-box.md#the-spool-library) | Starts a new spool for a QIDI Box slot or the external spool (16) in the spool library. |
| [`VO_SPOOL_LIBRARY AUTO_CREATE=1 [WEIGHT=]`](spoolman.md#adding-new-spools-from-tags) | Adds new spools from Box tags to Spoolman. `WEIGHT=` sets the starting weight in grams, and `WEIGHT=0` uses the catalog's. Without either weight, choose the spool manually. `AUTO_CREATE=0` turns this off (the default) and keeps the starting weight. |
| [`VO_SPOOL_LIBRARY LOCATIONS=1`](spoolman.md#seeing-each-spools-slot-in-spoolman) | Sets the location of each slot's spool in Spoolman to its printer and slot, and puts the earlier location back when the spool leaves the slot. `LOCATIONS=0` turns this off (the default). |
| [`VO_RESET_TOOL_MAPPINGS`](tools.md) | Restores the default Box tool-to-slot mapping. Idle only. |
| [`VO_STEP_LOSS_CORRECT`](tools.md#correcting-the-position-after-a-slip) | Moves Klipper's X/Y position by the slip the X and Y motors report since X and Y were homed, instead of homing. Needs the step-loss monitor on. Max 4 only. |
| [`VO_TEST_PROBE CONFIRM=1`](tools.md#nozzle-load-cell-check) | Checks the nozzle load cell without moving. |
| [`VO_BED_SOAK BED= [CHAMBER=]`](tools.md#bed-soak-test) | Measures how long the bed and chamber take to reach temperature and the bed to stop moving. |
| [`VO_BED_SOAK_STOP`](tools.md#bed-soak-test) | Stops the bed soak test. |
| [`VO_BED_DRY TEMP= HOURS=`](tools.md#drying-filament-on-the-bed) | Dries filament on the bed between prints, 40 to 100 °C for 1 to 24 hours. Homing and print starts are refused while it runs. |
| [`VO_BED_DRY_STOP`](tools.md#drying-filament-on-the-bed) | Stops drying filament on the bed and turns the bed and chamber off. |
| [`VO_LUBRICATE JOB= [MOVE=]`](tools.md#oiling-the-rods-and-greasing-the-screws) | Gets the printer ready to oil its rods (`JOB=rods`) or grease its Z screws (`JOB=screws`), then with `MOVE=spread`, `MOVE=down`, or `MOVE=up` makes the job's next move. Between prints only. **The toolhead and bed move**, so clear the build plate first. |
| [`VO_LUBRICATE_RECORD JOB= [UNDO=1] [SKIP=1] [EVERY=]`](tools.md#oiling-the-rods-and-greasing-the-screws) | Records a job as done now. `UNDO=1` takes that back, `SKIP=1` skips it this time, and `EVERY=` sets the days between reminders, 0 for never. |
| [`VO_PROBE_ACCURACY_CENTER`](tools.md) | Probe accuracy at the bed center. |
| [`VO_CORNER_BED_SCREW_CHECK`](tools.md#bed-screws) | Levels, then shows bed screw adjustments. |
| [`COMPARE_BELTS_RESPONSES`, `AXES_SHAPER_CALIBRATION`, `CREATE_VIBRATIONS_PROFILE`, `AXES_MAP_CALIBRATION`, `EXCITATE_AXIS_AT_FREQ`](tools.md#shaketune) | Shake&Tune's tools. Results are in `config/vo_shaketune/`. |
| [`VO_SHAKETUNE_APPLY AXIS= SHAPER= FREQ=`](tools.md#shaketune) | Sets an input shaper for one axis, to save with the pending changes. Valve Oil UI's **Apply** uses it. |
| [`VO_SHAKETUNE_HOLD AXIS= FREQUENCY= [DURATION=120]`](tools.md#shaketune) | Shakes X or Y at one frequency for up to 2 minutes. Valve Oil UI's **Shake** uses it. |
| [`VO_CHOPPER_TUNING_CALIBRATE`, `VO_CHOPPER_TUNING_VERIFY`](tools.md#chopper-tuning) | Tunes the X and Y drivers' chopper settings and saves the winner, or checks the saved ones against the previous. Results are in `config/vo_chopper_tuning/`. |
| [`VO_CHOPPER_TUNING_RESTORE`, `VO_CHOPPER_TUNING_STOP`, `VO_CHOPPER_TUNING_STATUS`](tools.md#chopper-tuning) | Goes back to the previous or default chopper settings, stops a measurement, or says which settings each motor is on. |
| [`VO_PHASE_CORRECTION_CALIBRATE`, `VO_PHASE_CORRECTION_VERIFY`](tools.md#phase-correction) | Measures the X and Y motors' ripple and saves a correction, or checks how much it removes. Results are in `config/vo_phase_correction/`. |
| [`VO_PHASE_CORRECTION_ENABLE`, `VO_PHASE_CORRECTION_DISABLE`, `VO_PHASE_CORRECTION_RESTORE`, `VO_PHASE_CORRECTION_STOP`, `VO_PHASE_CORRECTION_STATUS`](tools.md#phase-correction) | Switches phase correction on or off, goes back to the previous calibration, stops a measurement, or says whether each motor is corrected. |
| [`SHAPER_CALIBRATE`, `TEST_RESONANCES` with `SWEEPING_PERIOD=`, `SWEEPING_ACCEL=`, `ACCEL_PER_HZ=`](tools.md#input-shaper-calibration) | Klipper's resonance test settings for one run. `SWEEPING_PERIOD=0` runs QIDI's test. |
| [`VO_SKEW_PROFILE SAVE= [XY=] [XZ=] [YZ=]`, `VO_SKEW_PROFILE USE=`, `VO_SKEW_PROFILE OFF=1`, `VO_SKEW_PROFILE REMOVE=`](tools.md#skew-correction) | Saves a skew profile from a calculator's `SET_SKEW` lengths and chooses it, chooses a saved one, turns skew correction off, or removes a profile. |
| [`VO_PRESSURE_CURVE_CALIBRATE TEMP=`](tools.md#pressure-advance) | Measures the loaded filament's pressure advance at a nozzle temperature and keeps it for that filament. |
| [`VO_MAX_FLOW_CALIBRATE TEMP=`](tools.md#max-flow) | Measures the highest flow the hotend keeps up with for the loaded filament at a nozzle temperature. |
| [`VO_MAX_FLOW_LIMIT ENABLE=`](tools.md#max-flow) | `0` lets the print that runs go over the loaded filament's max flow until it ends, and `1` holds it to the max flow again. |
| [`VO_HOTEND SET=`](tools.md#hotends) | Chooses the fitted hotend, whose measured pressure advance and max flow prints use. `NAME="<name>" SIZE=<mm>` adds one and chooses it, and `REMOVE=` removes one you added with what was measured with it. |
| [`VO_PRESSURE_CURVE_REMOVE FILAMENT=`](tools.md#pressure-advance) | Removes what was measured of a filament with the chosen hotend, or with `HOTEND=<ID>`. |
| [`VO_PRESSURE_CURVE_EDIT FILAMENT=`](tools.md#edit-what-was-measured) | Changes what the printer measured of a filament with the chosen hotend, or with `HOTEND=<ID>`. `MAX_FLOW=<mm³/s>` sets its max flow, `EXTRA=<mm>,<mm>,...` the filament pushed ahead at each flow of its curve, and `RESET=1` puts back what was measured. |
| [`SAVE_CONFIG RESTART=0`](tools.md#saving-without-a-restart) | Saves calibration results to `printer.cfg` without restarting Klipper. |
| [`RELOAD_GCODE_MACROS`](tools.md#reloading-macros) | Puts macros you edited into use without restarting Klipper. Valve Oil's Klipper only. |

## In your slicer

| Setting | Where | What it does |
|---|---|---|
| [Chamber **Minimal** temperature](print-start.md#minimum-chamber-temperature) | OrcaSlicer 2.4.2+ filament profile | Starts printing once the chamber reaches this, while it keeps heating toward the target. |

## Updates

Fluidd's Settings page has a **Valve Oil** section, and Valve Oil UI has [System → Updates](valve-oil-ui.md#updates), with the **Automatic updates** switch, the **Update window**, and **Update now**. Valve Oil UI and the VO screen also have **Check for updates**, how often the printer asks GitHub for a new release, every 6 hours unless you change it. Valve Oil UI also has **Receive experimental updates**, off by default, which installs development builds instead of releases. See [Experimental updates](install.md#experimental-updates). Over SSH:

| Command | What it does |
|---|---|
| [`~/valve-oil/install.sh`](install.md#updating) | Installs or updates Valve Oil, with the [QIDI firmware update](install.md#qidi-firmware-updates) when one is waiting, and follows, continues, or reports a firmware update already started. `--dry-run` shows what it would do; `--yes` runs without questions, and starts a waiting firmware update without asking. |
| [`~/valve-oil/auto-update.sh --enable`, `--disable`](install.md#automatic-updates) | Turns automatic updates on or off, without a password. The update check runs either way. |
| [`~/valve-oil/auto-update.sh --status`](install.md#automatic-updates) | Says whether automatic updates are on, the update window, how often the check asks GitHub for a new release, when it last asked, and what's waiting. |
| [`~/valve-oil/auto-update.sh --window 2-5`, `--window any`](install.md#update-window) | Sets the hours automatic updates start in, or any hour. |
| [`~/valve-oil/auto-update.sh --timezone America/Chicago`](#time-zone) | Sets the printer's time zone, which the update window is read in. |
| [`~/valve-oil/auto-update.sh --run`](install.md#automatic-updates) | Runs the update check now. It installs only with automatic updates on. |
| [`~/valve-oil/box-firmware.sh status`, `install`, `restore`, `rescue`](firmware.md#qidi-box-firmware) | Shows, flashes, or restores QIDI's firmware on each USB Box. |
| [`~/valve-oil/mainboard-firmware.sh status`, `install`, `restore`, `rescue`](firmware.md#mainboard-firmware) | Shows, flashes, or restores QIDI's firmware on the mainboard. |
| [`~/valve-oil/thr-firmware.sh status`, `install`, `restore`](firmware.md#toolhead-board-firmware) | Shows, flashes, or restores QIDI's firmware on the toolhead board (THR). |

See [Installing, updating, and uninstalling](install.md) for the dry run and the OS optimizations.

## Quiet hours

Quiet hours make the printer quieter every night between two hours, for a long print you leave running while people sleep nearby. Turn them on and set them in Valve Oil UI's **Settings → Alerts** or on the VO screen's **Settings → Printer**. They start at `vo_quiet_hours_start` and end at `vo_quiet_hours_end` on the printer's clock, in its [time zone](#time-zone), so 22 to 8 runs from 22:00 to 08:00 the next morning. During them:

- A running print moves at the share of its speed and acceleration set in **Print speed**, from 50% to 100%. Retracts, purges, and QIDI Box loads keep their speed. The print's own speed and acceleration commands can't raise it, and **Speed** in the print's Tune panel stays yours to change on top of it. A paused print, calibrations, and moves you make between prints aren't slowed.
- The exhaust fan runs no faster than **Exhaust fan limit**, whatever the print or you ask for. The part cooling, auxiliary, hotend, and board fans aren't changed, since a print needs them.
- With **Lights off**, the chamber light and the RGB light turn off, except during a print with timelapse on, whose frames would be dark. You can still turn a light on, and it stays on. The RGB light doesn't breathe for a print that finishes meanwhile, or for the [load alert](qidi-box.md#load-alert).
- With **Beeper off**, the beeper plays nothing, from the print file, a pause, or the load alert.

When they end, a print goes back to the speed and acceleration it asks for, the exhaust fan to the last speed asked for, and the lights that were on come back on. Anything you changed during quiet hours stays as you left it.

## Time zone

The printer's time zone is the one its clock, the VO screen, and the [update window](install.md#update-window) use. QIDI's firmware leaves every printer on UTC. The first install or update that finds the printer still on UTC sets its zone, from the zone saved with the update window when there is one, else from the printer's public internet address (`ipapi.co`, or `worldtimeapi.org` if that doesn't answer). If neither answers, the printer stays on UTC and the next install or update tries again. Once Valve Oil has set the zone, and on a printer already on another zone, installs and updates leave it alone.

Change it in Valve Oil UI's **Settings → General**, which also offers your browser's zone, on the VO screen's **Settings → About**, or over SSH with `~/valve-oil/auto-update.sh --timezone America/Chicago`. The VO screen's clock follows within a minute, and the [clock](#clock) follows the zone when nobody has picked one. Valve Oil UI shows times in your browser's zone, wherever the printer is.

[Uninstall](install.md#uninstall) puts back the zone the printer had before Valve Oil first set it.

## Clock

The printer's clock, 12-hour or 24-hour, is shared by Valve Oil UI, the VO screen, and Fluidd, in every browser. It's Fluidd's own time format setting. Valve Oil sets it from the printer's [time zone](#time-zone) to the clock most people in that zone's country use, 12-hour in the US, Canada, Australia, and India, for example, and 24-hour in most of Europe. A printer on UTC stays on 24-hour. It keeps following the zone until you pick a clock.

Pick **From time zone**, **12-hour**, or **24-hour** in Valve Oil UI's **Settings → General** or on the VO screen's **Settings → About**. A time format picked in Fluidd's own settings counts as a pick too. Valve Oil UI and the VO screen change within a minute, and an open Fluidd tab when it's reloaded.

[Uninstall](install.md#uninstall) takes the clock off again when Valve Oil set it from the zone and nobody changed it since.

## Touchscreen

Valve Oil UI's **Settings → Touchscreen** and the VO screen's **Settings → Screen** have these:

| Setting | What it does |
|---|---|
| [Brightness](vo-screen.md#brightness-and-sleep) | The VO screen's brightness, from 50% to 100%. |
| [Sleep when idle](vo-screen.md#brightness-and-sleep) | **Never**, **5**, **10** (the default), or **30** minutes without a touch before the VO screen shows its screensaver. |
| [Sleep during prints](vo-screen.md#brightness-and-sleep) | Off by default. When on, the VO screen also sleeps while a print is running, and wakes if the print pauses. |
| [Screensaver](vo-screen.md#brightness-and-sleep) | **Off**, **Clock** (the default), **Logo**, **Gallery**, **Spools**, **Stats**, **Rain**, or **Custom image**. Choose the picture for **Custom image** in Valve Oil UI. |
| [Turn off case light on sleep](vo-screen.md#brightness-and-sleep) | On by default. Turns the case light off when the VO screen sleeps and back on when it wakes, except during a print with timelapse enabled. On the VO screen it's the **Case light** button under **Control → Lights**. |
| [Turn off RGB light on sleep](vo-screen.md#brightness-and-sleep) | Off by default. On the Max 4, Plus 5, and Smart 5, turns the RGB light off when the VO screen sleeps and back on in its effect when it wakes. On the VO screen it's the **RGB** button under **Control → Lights**. |

Over SSH, an install chooses the app:

| Command | What it does |
|---|---|

## QIDI's cloud

Valve Oil keeps the printer off QIDI's servers, on every install, so a QIDI account can't be used on it. QIDI's own LAN only mode stays on. QIDI's phone app doesn't work either. Fluidd, Valve Oil UI, and your slicers keep working on your network, and QIDI Studio still finds the printer there. Each attempt to turn LAN only mode off is logged in `moonraker.log` as `vo_moonraker_fixes: general.lan_mode set to ... was answered with 1; LAN only mode stays on`.

Nothing on the printer reaches QIDI or the other services QIDI's software contacts: QIDI's cloud, download, MQTT, and P2P servers, Peergine's P2P servers, the services that look up the printer's public address and location, Moonraker's announcements feed, and the time server QIDI's touchscreen app uses. Their names point nowhere in a marked block of `/etc/hosts`, connections to their addresses fail at once, and QIDI's remote access client, `frpc`, stays stopped. Moonraker no longer runs QIDI's cloud connection at all; see [MQTT and Home Assistant](#mqtt-and-home-assistant). The printer still uses its DNS servers, your network's and the public ones QIDI's firmware adds (`1.1.1.1` and `8.8.8.8`), and reaches the rest of the internet, so Valve Oil's updates and the add-ons you install, such as ZeroTier and OctoEverywhere, keep working.

Uninstall removes the block and puts QIDI's own MQTT connection back. LAN only mode stays on until you turn it off in QIDI's app on the touchscreen.

### MQTT and Home Assistant

QIDI's Moonraker came with QIDI's own MQTT connection, which connected only to QIDI's cloud and ignored an `[mqtt]` section in `moonraker.conf`, so Moonraker couldn't talk to your own MQTT broker. Valve Oil runs Moonraker's own MQTT instead, from Moonraker `v0.9.3`, the version QIDI's Moonraker is built on. Without an `[mqtt]` section it connects nowhere.

To connect to your broker, for example for Home Assistant, add an `[mqtt]` section to `moonraker.conf` (Fluidd's **Configuration** page) and save and restart Moonraker:

```ini
[mqtt]
address: 192.168.1.10
username: printer
password: your-password
```

Every option is in [Moonraker's MQTT documentation](https://moonraker.readthedocs.io/en/latest/configuration/#mqtt).

## Moonruster

| Command | What it does |
|---|---|
| [`~/valve-oil/moonruster.sh on`, `off`, `status`](moonruster.md) | Runs Moonruster in place of QIDI's Moonraker, which is the default, keeps QIDI's, or says which one runs. |

## QIDI's AI detection

QIDI's AI detection, which watches the camera for spaghetti and objects left on the bed, is always off with Valve Oil. On the Max 4 it runs on the printer, and every install and update turns off its service, `algo_app`. The service can use about 190 MB of the printer's 486 MB of memory during a print. Nothing on the Plus 5 or Smart 5 runs detection. On the Max 4, a QIDI firmware update starts the service again. After one that Valve Oil runs, Valve Oil's install turns it straight back off.

Valve Oil also keeps QIDI's AI detection settings in Moonraker off, on every printer. Each attempt to turn one on is answered with off and logged in `moonraker.log` with that setting's name, such as `ai.noodle_detection`.

Uninstall puts the service back as Valve Oil found it when you choose to undo the [OS optimizations](install.md#os-optimizations), and `--keep-system-optimizations` keeps it off. Those settings stay off until you turn them on.

## Add-ons

| Command | What it does |
|---|---|
| [`~/valve-oil/addons.sh list`](addons.md#from-ssh) | Lists the add-ons and which are installed. |
| [`~/valve-oil/addons.sh install <id>`, `update <id>`, `remove <id>`](addons.md#from-ssh) | Installs, updates, or removes an add-on, such as `octoeverywhere`, `obico`, `tailscale`, or `zerotier`, as Fluidd's **Add-ons** settings do. |
| [`~/valve-oil/addons.sh relink obico [--server <url>]`](addons.md#changing-the-server-or-unlinking) | Unlinks Obico, optionally moves it to another Obico server, and restarts it so it can be linked again. |
