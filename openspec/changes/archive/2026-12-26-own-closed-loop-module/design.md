# Design

## Context

See proposal.md for why. `research/` holds the evidence. `qidi-module.md` and the tests' `closed_loop_frames.json` cover what QIDI's module sends, prints and publishes, `klipper-start.md` what works inside `klippy:connect`, `driver-firmware.md` what the drivers do, `field-logs.md` operators' logs, and `repository.md` what was checked and needs no change. What shapes this design:

- **Three compiled modules.** `cl_interface.so` owns the bus. It sends one request at a time, frees the bus after 0.5 s without a reply, and raises each reply as the `cl:x` or `cl:y` event. `upgrade_motor.so` sends firmware. `closed_loop.so` holds the settings, commands, status poll and published status.
- **A written run current is lost at the next boot.** QIDI's `0x83` frame has a zero after the current. The driver acknowledges it with `02`, runs on it and doesn't store it, so it loads its old stored value when it next boots. That was seen on two printers and run on the driver's code. A reboot is over in about 3 s, so a 10 s poll doesn't notice one.
- **Any other changed setting costs a moment without torque.** The driver turns its outputs off, writes flash, turns them on and takes its angle again. An unchanged one does nothing.
- **A write that's stored takes the live run current with it.** While a driver is on homing current that saves the homing current as its run current.
- **Every `[closed_loop]` driver seen in the field** is hardware 9.1 on `03.01.10.15`. A second hardware, 1.3, takes other function codes, and QIDI's module still supports it.

## Goals / Non-Goals

**Goals:**
- Every X or Y home starts by checking both drivers.
- Every reader of today's interface (status fields, `cl:` events, commands) works unchanged.
- Less work for Klipper's main loop than QIDI's module.

**Non-Goals:**
- A general closed-loop driver layer. Only the Max 4 has these drivers.
- Moving the homing guard's, step-loss monitor's or phase correction's own requests into the module.

## Decisions

### The module replaces QIDI's by name, in the shared tree

`klipper/klippy/extras/closed_loop.py` serves the same sections, and `extras/closed_loop.so` leaves every firmware's `qidi_modules` list. The install, launcher record and difference report need no new code.

Python loads a `.so` ahead of a `.py` of the same name, so one list that still names it would bring QIDI's module back without a message. `klipper_tree.plan()` compares whole paths today and doesn't notice. It gets a refusal of any pin whose module the tree has in Python, which the bundle smoke test then runs over every list.

It reads every option QIDI's module reads, with the same defaults, because Klipper refuses to start on an option no module reads.

### Python in Klippy, not Rust

The drivers sit behind the mainboard, whose serial port Klippy holds, so the module runs in Klippy. Handling the frames in `vo_klippy.so` would cost more than it saves. On a Mac, in an arm64 container with the printers' Python 3.9, building a request and decoding its reply took 0.30 µs, and only handing the same frames to a library took 0.42 µs.

One log line took 2 µs in the same run, so the cost is kept down by doing less. In operators' logs QIDI's poll writes about 2,100 lines an hour.
- The poll asks each driver for its status and temperature only. The version is asked for until it's known, and again after a silence or a firmware update.
- The `Stepper status` line at every poll goes, which with the version replies leaves a third of the poll's lines.
- The published status is one dict, replaced by a new one only when a value changes. It must never be changed in place, since Klipper skips an object it has already sent. While an update runs, `get_status` compares the helper's progress each time.

### Setup happens in two places

**In `klippy:connect`**, and **at the start of each X or Y home**. For each driver, setup:

1. Reads status (`0x37`) and version (`0x40`). A driver that doesn't answer the first gets `0x50 03`, which ends the silence an interrupted firmware update can leave it in, and is asked once more.
2. Leaves homing state and mode (`0x55` 2, `0x56` 2), and writes nothing until `0x55` 2 is acknowledged. Ten of the 277 starts in the logs followed a Klipper stop in the middle of a home.
3. Writes `0x51`, `0x93`, `0x88`, `0x83` and `0x84`, QIDI's frames in QIDI's order, with the exception for `0x83` below. An acknowledgement with data `00` is a refusal. `0x83`'s is `02`, not `01`.
4. Reads `0x47` and compares run current, homing current, microsteps and the `0x88` flag, and repeats step 3 on a difference, three tries in all.

**A home** waits for the toolhead to stop and then, for both drivers:

1. Reads `0x37`, which alone decides whether the driver answers. A fault shuts Klipper down.
2. Reads `0x47`, unless the driver has answered it with another length. One that never answers it is asked twice at each check, which costs its home about 1 s a check. No driver seen does that. If the driver isn't set up yet or holds something else, it runs setup and is done.
3. Sends `0x51` again, because `0x47` doesn't hold the homing thresholds. An unchanged one does nothing in the driver. It goes only to a driver whose `0x47` shows the right run current, or after an acknowledged `0x55` 2, so a changed one can't save the homing current.

This runs in each X or Y homing call, and a `G28` on the Max 4 makes four, or five when the guard homes X inside Y. From the measured reply times that's about 0.2 s a `G28` on Valve Oil's mainboard firmware and 1.2 s on QIDI's. A driver that reboots after the check is found at the next call.

What a driver should hold starts as `printer.cfg`'s values and follows the setting commands, so a home doesn't undo `SET_OPERATING_CURRENT`.

Setting drivers up from the status poll as well was rejected. X and Y don't move until they're homed, so nothing needs the settings sooner, and a poll that writes could meet a print, a move, another setup or a firmware update that starts between two of its frames.

### The home's check runs before the homing guard's

`homing.py` calls the check at the start of `xy_home_second_genera`, before the first arm. It isn't inside `SET_HOMING_STATE`. The guard takes any `0x55` or `0x56` acknowledgement after its arm script starts as the arm's, so setup's own frames there made it report a driver armed that wasn't. The check raises Klipper's command error, so a driver that's silent or being updated gives this message rather than the guard's, with the guard on or off.

`homing.py` also counts the X and Y homes that are running, in a `try`/`finally` around `xy_home_second_genera`. The `homing:home_rails` events can't be used for that. A home that fails never sends its last one, and the guard's X home ends inside the Y home.

### The run current is stored in the driver

QIDI's 7-byte `0x83` frame sets the run current until the driver reboots. The 6-byte one, without the zero, also stores it. In the driver's code, on `03.01.10.13` and `03.01.10.15`, it does nothing when the driver already runs on that value, and otherwise writes flash once and is then loaded at each boot. Without it, a driver with a wrong value stored that reboots during a print runs on that value until the next X or Y home.

Setup's first try sends the 6-byte frame when all of these hold, and QIDI's otherwise:
- `0x55` 2 was acknowledged, as for every setting, so the homing current can't be stored as the run current. Homing isn't changed. The driver stores its homing current apart from its run current, and only switches between them in RAM.
- The driver's version is one of those two. Hardware 1.3 takes its own frames.
- The value is `printer.cfg`'s. One from `SET_OPERATING_CURRENT` lasts until Klipper restarts. The driver itself stores it when another setting is changed after it, and the next Klipper start puts `printer.cfg`'s back.

The second and third tries send QIDI's frame, so a driver that doesn't take the 6-byte one ends up as it does with QIDI's module. `SET_OPERATING_CURRENT` sends QIDI's frame.

The write doesn't move the motor. With its outputs off, a driver keeps following the encoder, so it holds wherever the toolhead is, also after it was pushed by hand. It does leave the outputs on, even with its motor disabled, until the motors are next turned on and off. When that happens as Klipper starts, X or Y is hard to push by hand until then. It happens once for a driver, and again only if the stored value is lost. A reboot can turn the motor by up to two full steps, 0.4 mm, as QIDI's do at each Klipper start. All of this comes from the driver's code run against a simulated motor.

### Time limits

Three unanswered requests in a row end the attempt for a driver, and so do 2 s in all, whichever comes first. The count alone isn't a limit. A driver that answered every third request held ready up for 24 s in a run. The slowest working case took 1.5 s, so the most both drivers can add is 4 s. With both answering it was 0.2 s on Valve Oil's mainboard firmware's reply times and 1.2 s on QIDI's.

### Exchanges

A request waits on a completion for a reply with the right address, function, length and checksum, as in the helper in `research/klipper-start.md`. Two things there matter:
- `cl_interface` ignores the timeout it's given and never says a request went unanswered, so the wait allows 0.5 s for each request already queued.
- The connect handler catches `Exception` and nothing wider. An error that gets out stops Klipper starting, and `RESTART` ends the handler with `GreenletExit`, which must get out. The `cl:` handlers never raise, since that shuts Klipper down.

Every request checks `is_any_upgrading()` first, because `cl_interface` would send it into the update. In Klipper's batch mode nothing answers, so setup and the home's check are skipped.

After any `0x41` the module sends that driver nothing for 5 s, and a home waits that long. The driver answers with its old state for up to 100 ms and is then gone for up to about 3 s.

### Settings a driver won't take

A driver that answers and still holds other values is reported, and the printer can home. Refusing could leave a printer unable to print over a reply read wrongly on a driver version not seen yet, and today the difference goes unnoticed. It's tried and reported once, and again only when the difference changes or Klipper restarts, or every home would spend seconds on it and repeat the message. A driver without a 38-byte `0x47` reply counts as set up on its acknowledgements. What's found during connect is sent to the console once Klipper is ready, since nothing listens before.

### Faults

Status 2 to 9 shuts Klipper down, on every driver firmware. Anything else but 0 and 1 shows as `not ready`, which `vo_closed_loop_watch` already warns about after 30 s. Status 9 is an overcurrent on `03.01.10.15`. On `03.01.10.13` it would mean the current sensors aren't calibrated, but that driver only has it while it starts, when it reads as 1, so the versions need no telling apart.

**At start.** A driver that reports a fault in `klippy:connect` is sent `0x41` once, as QIDI's module sends every driver, and is left to the poll and the next home. Only a reboot clears overheating, and overcurrent on `03.01.10.15`. For at least 10 s after a reboot most faults read as 1, so Klipper can be ready before one shows again.

**During a home.** The poll is off then, and a failed `G28` turns the motors off, which clears most faults. So when an X or Y home fails, `homing.py` has the module read `0x37` once from both drivers before the error leaves `xy_home_second_genera`, and a fault shuts Klipper down from there. It does the same when the homing guard stops a touch, before the toolhead backs off for another, since a driver that turned its motor off falls behind too.

**Held off after an overcurrent.** On `03.01.10.15` the driver keeps its outputs off until it reboots, but reads idle once the motor is disabled. A `RESTART`, or an `M84` before the next poll, would leave it looking healthy. Status reads don't tell, but arming does, because a held-off driver never starts its end-of-axis detector. The first X or Y home after Klipper starts, or after a driver's motor is turned off, tests both drivers on that firmware. The Max 4's homing macro turns X and Y off at every `G28`, which `stepper_enable:motor_off` doesn't tell, so the module follows each motor's enable line. In the tests that adds 0.3 s to a `G28` on Valve Oil's mainboard firmware and 0.7 s on QIDI's:

1. `0x56` 2, then `0xF2` for the count of starts.
2. `0x56` 1, then `0xF2` until the count is one higher, for up to 0.6 s. A healthy driver takes about 0.1 s.
3. `0x56` 2, always.

A real driver passed the test in 0.1 s, 5 s after a reboot. A driver that fails gets `0x41`, setup and one more test, and if it fails again the home fails before X or Y moves. The homing guard's own arm check isn't enough. It tests only the driver of the axis being homed and the Max 4 homes Y first, so with the X driver held off the toolhead would start on one motor. It can also be turned off. The test isn't done as Klipper starts, where it would hold up ready.

**The message** has two lines. The first names the motor and the fault, such as "The Y motor's driver reported an overcurrent and turned the motor off." The second says what to do, such as turning the printer off, checking the motor's cable and that the toolhead moves freely, and turning it on again. It goes to the console with `!!` and then to `invoke_shutdown`. The VO screen shows Klipper's whole message in place of its pages while Klipper is stopped. Valve Oil UI shows it in a strip above every page, cut to its first line until Show all is pressed, so the strip gets to show a message of two lines or fewer whole. `vo_printer_warnings` isn't the way to show it, because Valve Oil UI leaves it out while Klipper is stopped.

### The poll

It runs every `query_cycle` for as long as Klipper is up, for silent drivers too, and first 5 s after ready. As in QIDI's module, a `query_cycle` under 2 is raised to 2, and a driver shows as `not connect` at the fourth missed request in a row and keeps its version. It skips a turn while `homing.py` counts an X or Y home, where a reply from the homing driver can end its touch early, and stops at a Klipper shutdown, when the mainboard passes nothing on. In the logs, QIDI's `No response from stepper` came only from those shutdowns and lost mainboards.

`vo_closed_loop_watch` takes only `not ready` or a missing version as not answering, so today a driver that goes silent raises no warning. It gets `not connect` too.

### Temperatures

The poll also asks each driver for its temperature (`0x3B`). The reply is the driver's average of four readings of a thermistor, as a 12-bit number and not degrees. QIDI's module and the driver share a table that gives it in degrees at 60, 70 and so on to 120 °C, and `SET_MOTOR_TEMP_PROTECT` 12 is the 120 °C entry, where the driver turns its motor off.

The module converts with a thermistor curve fitted to that table (beta 4400, 1.52 times its fixed resistor at 25 °C). It's within 3 °C of the table from 60 to 120 °C. Below 60 °C there's no table, and the curves that fit nearly as well differ by about 6 °C at room temperature. One reading on a printer that has been off overnight, against its bed and chamber sensors, settles the cool end.

The status gets `temperature` in whole degrees, and the module registers it with `heaters.register_monitor`, as `tmc.py` does, so Moonraker keeps its history and Valve Oil UI's chart works as for the TMC2240s. It's null while a driver is silent and for a reading of 0, which a driver gives for the first 10 s or so after it boots. Unlike a TMC2240, the driver also measures with its motor off. The replies stay out of `klippy.log`, which would get 720 lines an hour from them.

The VO screen lists no sensors on any printer, so it doesn't show these either.

### Stored faults

The poll asks each driver for its stored faults (`0x4A`) once after ready and once after a silence, so neither start nor a home waits for them. The reply is five status codes, with `ff` for an empty one. They're in the driver's flash and survive a power cut. The status gets them as `stored_faults`, and `klippy.log` gets a line for each driver. A driver that doesn't answer has null, which isn't the same as none.

They aren't simply the last five. In the emulated driver code a fault goes in the first empty place, and once all five are full each new one replaces the first. One that lasts can fill several places, and one equal to the first isn't stored again. So they're listed by name once each, without an order or a count, and the text says the driver doesn't record when they happened. The project's Max 4 has one undervoltage stored in each driver and nothing else, which fits the printer being switched off. Most printers may show the same, so the text for an undervoltage says that's normal.

Valve Oil UI shows them in a card on the Diagnostics tab, only on a printer with these drivers. The support bundle's `printer-details.txt` gets a line for each driver from Klipper's status, asked for as the bundle is made, so the status that pages poll doesn't carry them. The `klippy.log` line alone isn't enough, since the bundle takes only the newest 16 MB of a log. The VO screen has no Diagnostics.

### Firmware updates stay QIDI's

`UPGRADE_MOTOR` is registered by `upgrade_helper.register_gcode`, called at load as QIDI's module does. The module registers the version, hardware and `version_ok` through `cl_interface.register_device_property`, which the helper's hardware check reads.

The module has to end the update. When a driver answers `0x37` and the helper's status for it is `await_motor_status`, the module calls `complete_upgrade(addr)`, or every update ends in a timeout. It then forgets the version and asks for it after 3 s and at each second until it's known, since the updater waits for the new version and `idle`. Settings wait for the next home.

`stepper_state` is `upgrading` while `cl_interface.is_upgrading(addr)`, and `not ready` after an update that failed until the driver answers.

### Commands

The commands that stay send one frame each, so they are one table of name, function code, field size and range rather than a method each. Hardware 1.3 takes `A0`, `A4` and `A5` for microsteps, run current and homing mode, and `A1` to `A3` in place of the other settings at setup, as QIDI's module sends them. `SET_OPERATING_CURRENT` drops the read QIDI's sends with it. No reply to that read reaches Klipper, and waiting for one holds the bus 0.5 s. `SET_RESET_MOTOR` stays and marks the driver not set up.

### Phase correction asks the module

The module's object gets `is_set_up()`, which is true once a driver's setup has finished, with or without a difference reported, and false again after a reboot or an update. Phase correction reads a driver's settings only while it's true. Otherwise it raises its `DriverSilent` at once, with a message to home X and Y first, because its commands hold the G-code lock and a wait there could last until a restart. `CL_STARTUP_SECONDS`, `startup_ends`, `started()` and `arm_encoder()` go. The `0x83` acknowledgement still marks its settings stale.

## Risks / Trade-offs

- [A frame differs from QIDI's in a way that affects homing] → a test compares every start and command frame with the recording of QIDI's module, where only the 6-byte `0x83` differs.
- [The 6-byte `0x83` has been tried on one real driver only] → the project's Max 4's Y driver, on `03.01.10.15`, stored 1400 and then 1500 with it, and each came back after a reboot. A driver that refuses it gets QIDI's frame at the next try.
- [Power is lost while a driver stores a value] → it boots on its factory settings, as with any setting QIDI's module changes, and the next start sets it up and stores the value again.
- [The home's check refuses a home that works today] → only when a driver answers none of three requests. In the logs no driver missed two in a row while the mainboard ran, and the guard, on by default, already stops such a home.
- [Something relied on the reboot at each start] → homing state is left explicitly, silence is ended explicitly, and a driver that reports a fault or holds its motor off still gets a reboot.
- [The held-off test reboots a healthy driver] → only if its main loop is busy for over 0.6 s, and it costs that home about 5 s. The failing side has been run only on the driver's code in an emulator, since it takes a real overcurrent.
- [Real drivers may answer later or lose more replies just after a cold start than the simulated ones] → 28 of 34 power-cycled starts in the logs have a driver answering in the same second as Klipper connects, and one that's late is set up at the first home.
- [A temperature is wrong below 60 °C] → it's checked against the printer's own sensors before release, and the driver's 120 °C cut-off doesn't use the converted value.
- [`0x4A` has been asked on one printer only] → a driver that doesn't answer it shows as unknown, and nothing else depends on it.
- [Stopping on status 9 ends a print that goes on today] → with a dead X or Y motor, that print is already lost.
- [QIDI changes `closed_loop.so` for new driver firmware and nothing notices, since it's no longer pinned] → the firmware release skill gets a step to compare it.
- [An operator's macro uses a removed command] → the changelog names them.

## Migration Plan

An update installs the tree without `closed_loop.so`, and the next Klipper start uses the new module. No saved setting changes. An earlier release put back over this one, by hand or after a failed update, installs its own tree with QIDI's module, which was checked with a stand-in module. Uninstalling returns to QIDI's Klipper.
