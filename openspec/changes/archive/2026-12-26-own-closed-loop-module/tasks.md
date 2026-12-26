# Tasks

## 1. Stand-in for the drivers

- [x] 1.1 Add one driver stand-in for the tests in `installer/tests/klipper/`, from `ClDriver` and `ClInterface` in `test_phase_correction.py` and the homing and `0xF2` state of `Drivers` in `test_homing_guard.py`. It holds settings in RAM and as saved, reboots, refuses, goes silent, answers late or garbled, reports faults and stores them as the driver does, reports a temperature, clears faults when its motor is disabled, holds its motor off after an overcurrent, and has the update helper's calls. Verify it with a test of each.
- [x] 1.2 Move `research/qidi-module.json` into the tests' data, and add a test that every frame in it but the one its `about` calls malformed has a right checksum.

## 2. The module

- [x] 2.1 Add `klipper/klippy/extras/closed_loop.py` with the options, the exchange helper, the command table and the published status. Verify each kept command's frames and each option at 0 against the recording for hardware 9.1 and 1.3, except the read `SET_OPERATING_CURRENT` drops, that a value out of range is refused with a message, that a `query_cycle` under 2 is raised to 2, and that the stock sections of every admitted Max 4 firmware load with no unread option.
- [x] 2.2 Add setup in `klippy:connect`. Verify that ready comes after the settings on drivers that booted on 700 mA, that nothing is written until `0x55` 2 is acknowledged, that a silenced driver is recovered, that a `G28` sent the moment Klipper is ready finds both drivers set up and their versions known, that a refusal or difference is tried three times and then reported once Klipper is ready, that a driver without a 38-byte `0x47` counts as set up, that a healthy driver gets no `0x41` and one that got it is sent nothing for 5 s, that batch mode sends nothing, that silent, slow and every-third-reply drivers stay under 2 s each, that no exception reaches Klipper, and that `RESTART` during the wait starts the next session.
- [x] 2.3 Add the poll. Verify one status and one temperature request a cycle and no version request once it's known, that a driver silent for an hour is found again, that one silent during a session is `not connect` at the fourth miss, that nothing is sent during an X or Y home, during a Y home that homes X, during an update or after a shutdown, that it goes on after a home that failed, that garbled, short and foreign replies are ignored, and that the status dict is a new one when a value changes and the same one when none does.
- [x] 2.4 Add faults, with a call that reads both drivers' status once for a home that failed. Verify every status from 0 to 13, that the console line and Klipper's message name the motor, the fault and what to do, and a fault at start that clears and one that stays.
- [x] 2.5 Add the update helper's part. Verify the calls against the recording, and `closed_loop_firmware.py`'s own `update_drivers` through a success on both drivers, a timeout with retries, and a driver that never returns, with progress reaching the status throughout.
- [x] 2.6 Add the temperature to the status and register it with `heaters.register_monitor`. Verify the degrees at each step of QIDI's table within 3 °C, null for a silent driver and for a reading of 0, that it's read with the motor off, and that its replies aren't logged.
- [x] 2.7 Read the stored faults from the poll, once after ready and once after a silence. Verify an empty, partly full and full list, a code with no known name, one `klippy.log` line a driver, that a driver that doesn't answer `0x4A` has null and is otherwise treated as before, and that start and homes don't ask for it.
- [x] 2.8 Send the 6-byte `0x83` on setup's first try, as the design's conditions say. Verify with the stand-in that a driver with 700 or 1200 stored boots on 1500 after one setup, at start and at a home, that one already right gets no flash write, that a value from `SET_OPERATING_CURRENT` isn't stored, also when the driver reboots and is set up at a home, that nothing is stored before `0x55` 2 is acknowledged, that a driver that refuses or ignores the frame ends up on 1500 through QIDI's within the time limits, and that hardware 1.3 and unknown versions get QIDI's frame.
- [x] 2.9 Make `scripts/check_actors.py` scan the module, and give its timers their `vo-actor` notes.

## 3. Homing

- [x] 3.1 In `klipper/klippy/extras/homing.py`, call the check at the start of `xy_home_second_genera`, count the X and Y homes running around it, and read the drivers' status when it fails. Verify with the real `homing.py` and `homing_guard.py`, guard on and off, homes with drivers that are right, rebooted, never set up, left in homing mode, silent, being updated, without a 38-byte `0x47`, with only their thresholds changed, and on homing current with their thresholds changed, which must not save the homing current. Verify that X and Y don't move when the check fails, that a lost arm acknowledgement after a setup is still caught, that `SET_OPERATING_CURRENT`'s value survives a home, that a driver that won't take its settings is tried and reported once over several homes, and that batch mode homes.
- [x] 3.2 Add the test for a driver that keeps its motor off. Verify, for X and for Y and with the guard on and off, that one a reboot frees homes and one it doesn't fails the home before X or Y moves, that it runs at the first home after a start and after the motors were turned off and not at others, that it ends with the detector disarmed, and that only `03.01.10.15` gets it.
- [x] 3.3 Verify that a fault during an X or Y touch shuts Klipper down with the fault's message, though the failed `G28` turns the motors off.
- [x] 3.4 Verify a home during a paused print and one after a driver dropped out mid-print, and that the poll writes nothing to a driver in either.

## 4. Installing it

- [x] 4.1 Make `klipper_tree.plan()` refuse a pinned module the tree has in Python, and remove `extras/closed_loop.so` from all seven lists in `installer/package.yaml`, one of which pins another build. Verify the refusal, that the bundle smoke test plans every list, that each printer's tree holds `closed_loop.py` and no `closed_loop.so`, and that a printer whose `~/klipper` has a changed or missing `closed_loop.so` still matches.
- [x] 4.2 Update `klipper/README.md` for the module and for the lines that still say operators choose a Klipper. In `.agents/skills/qidi-firmware-release-update/SKILL.md`, say not to pin `closed_loop.so` and to compare a new firmware's with the last one. Verify with the docs check.

## 5. Removing the workarounds

- [x] 5.1 In `phase_correction.py`, read a driver's settings only while `is_set_up()`, raise `DriverSilent` at once otherwise, and remove the start-up wait and the `coder_zero` flag. Verify that a driver that booted on 700 mA is compared and saved at 1500, also when it's first set up at a home, that a command for a driver not set up returns with the message to home first, that `SET_OPERATING_CURRENT` still makes the settings be read again, and that the other phase correction tests pass on the stand-in.
- [x] 5.2 Remove `quiet_closed_loop_log()` and its stand-in from `step_loss_monitor.py`. Replace its tests with one that the new module logs every reply but `0x39` and `0x3B` and that the monitor still gets `0x39`.
- [x] 5.3 Make `closed_loop_watch.py` take `not connect` as not answering, and correct its header. Verify with the real module and watch that a driver silent during a session raises the warning and that it goes when the driver answers.

## 6. Showing a fault

- [x] 6.1 In `ui/src/App.tsx`, make the strip show a message of two lines or fewer whole and wrapped, and keep longer ones behind Show all. Verify in Valve Oil UI's and the VO screen's tests that both show the whole of the longest driver fault message while Klipper is stopped.
- [x] 6.2 Show the Max 4's X and Y driver temperatures on the Temperatures card and chart. In `ui/src/state/printer.ts`, count `closed_loop ` objects as driver temperatures, subscribing to only the fields the UI uses. Verify with the fake Moonraker's Max 4, with the motors on, off and with a silent driver, and that Moonraker's stored history fills the chart.
- [x] 6.3 Add the stored faults card to the Diagnostics tab, in every language. Verify it with faults, none and unread, with Klipper shut down, and that it isn't there on other printers.
- [x] 6.4 Add the stored faults to the support bundle's printer details. Verify a bundle with faults, none, unread, Klipper stopped, and from a printer without these drivers, which gets no line.

## 7. Docs and changelog

- [x] 7.1 Update `openspec/observations/qidi-platform.md` with what `research/` found about the drivers' firmware, `cl_interface.so` and the start, and drop what the tests now hold. Correct that `00 83` and `00 84` get no reply because the driver doesn't answer them. Correct that `not connect` comes at the fourth missed status. Verify with the docs check.
- [x] 7.2 In `docs/troubleshooting.md`, add the driver faults and the home error with what to do, and correct "Each Klipper start takes a few seconds before the drivers answer". Say where the stored faults are and what they can't tell. Add the home error to the list in `docs/fixes.md`.
- [x] 7.3 Add `CHANGELOG.md` lines for the settings checked at start and at each home, the overcurrent stop and its message, the warning for a driver that stops answering, the driver temperatures, which corrects what 26.12.23.1's changelog said, the stored faults, the run current stored in the drivers, and the six console commands that are gone, and fold the unreleased phase correction line for #921 into them.
- [x] 7.4 Run `python3 scripts/check_changed.py` and fix what it reports.

## Workflow follow-up

- When syncing the `tuning` spec, retitle the scenario "QIDI writes a closed-loop driver's current" to "A closed-loop driver's current is written". The delta keeps the old title because `openspec validate` takes a new one for a dropped scenario.
- Ask the maintainer to run the safety checks for the Max 4, which are run by hand (`openspec/contracts/safety/README.md`). No property, exception or known counterexample may change.
- Archive the change in the same branch before the PR.
- Name a Max 4 check in the PR description, covering a cold start, a `RESTART` and a `FIRMWARE_RESTART`, each followed by `G28 X Y`, with both drivers' settings read back and the time ready was held up. It also covers a run current stored in a driver and read back after it reboots, the stored faults, and each driver's temperature after a night off, against the bed's and chamber's.
