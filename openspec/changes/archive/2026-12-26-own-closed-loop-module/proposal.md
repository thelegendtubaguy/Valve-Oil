# Proposal

## Why

The Max 4's X and Y motor drivers get their run current, homing current, microsteps and homing thresholds from QIDI's compiled Klipper module `closed_loop.so`, about 6 s after Klipper reports ready. Until then a driver runs on whatever it loaded when it last booted, and that can be wrong.

- **Wrong run current.** In 25 readings taken before QIDI's write, on 5 Max 4 printers, 6 were wrong, on 3 of the printers ([#921](https://github.com/thelegendtubaguy/valve-oil/issues/921), [#791](https://github.com/thelegendtubaguy/valve-oil/issues/791), [#799](https://github.com/thelegendtubaguy/valve-oil/issues/799)). A driver held 700 or 1200 mA where `printer.cfg` says 1500. In #921 and #799 phase correction switched itself off over it.
- **It comes back.** On #791 the X driver took 1500 mA and loaded 1200 again after each of two power cycles. QIDI's module sends the run current in a form the driver runs on but doesn't store, as the driver's code shows in an emulator, so an old stored value comes back at every boot. The settings have to be checked at every start.
- **Nothing checks.** The module doesn't read the settings back, and homing doesn't wait for them. In 203 Klipper starts from operators' logs no home began before they arrived. On the project's Max 4 one did on 2026-12-24, when a print was started as Klipper came up. Y's first touch ran before the settings, and without the homing guard's check that the detector had started, because the driver's version wasn't known yet.
- **An overcurrent goes unseen.** On the current driver firmware, `03.01.10.15`, a driver that trips on overcurrent turns its motor off and reports status 9. The module stops Klipper for statuses 2 to 8 only, so a print would carry on with a dead motor. This comes from the driver's code, and no log shows it yet.
- **It stops looking.** Once a driver has gone unanswered for about 50 s, the module never asks it again, so a later fault isn't seen. It also acts on replies without checking their checksum, so one garbled reply can stop a print.
- **Temperatures and past faults stay in the drivers.** Each driver measures its temperature and stores up to five faults it has had. QIDI's module asks for the temperature only on a console command, writes it to `klippy.log` as a raw number, and never asks for the faults. Valve Oil's 26.12.23.1 changelog says the Max 4's drivers don't report a temperature, which is wrong.

Valve Oil can't fix this inside a compiled module, so it works around it. Phase correction waits up to 10 s for QIDI's write, and sets a flag in the module before each encoder read so it doesn't shut Klipper down. The step-loss monitor replaces the module's logging to keep its lines out of `klippy.log`.

## What Changes

- Valve Oil's Klipper gets its own `closed_loop` module, and QIDI's `closed_loop.so` is no longer copied into it. The `[closed_loop x]` and `[closed_loop y]` sections, their options, and the fields of the status they publish stay the same.
- The drivers are set up before Klipper reports ready, and what they hold is read back. Each X or Y home checks both drivers again first, and doesn't start on one that isn't answering.
- A driver that has the wrong run current stored gets the one from `printer.cfg` stored in it, so it also starts on the right one after it reboots.
- A driver that doesn't answer never keeps Klipper from starting.
- Status 9 stops Klipper as an overcurrent, and a fault that comes during an X or Y home stops it too.
- After an overcurrent, a driver on `03.01.10.15` keeps its motor off until it reboots, even when it reads healthy again. The first X or Y home after Klipper starts or the motors are turned off tests for that and reboots the driver.
- A driver fault names the motor, the fault and what to do in the console, on the VO screen and in Valve Oil UI. Valve Oil UI shows a two-line message from Klipper whole, where it cuts it to the first line today.
- A driver that stops answering raises the printer warning that one that never answered raises today.
- A driver is asked for its status for as long as Klipper runs, and replies with a wrong checksum are ignored.
- The Max 4's X and Y motor driver temperatures show on Valve Oil UI's Temperatures card and chart, as on the Plus 5, Q2 and Q2C.
- The faults stored in each driver show on Valve Oil UI's Diagnostics tab and go in the support bundle.
- Healthy drivers are no longer rebooted at every Klipper start.
- Phase correction's wait and flag and the step-loss monitor's log replacement go away.
- These console commands of QIDI's module go away: `DEBUG_CL`, `ENTER_DEBUG_MODE`, `EXIT_DEBUG_MODE`, `TEST_READ_DATA`, `COMP_CODER` and `CLEAR_CODER`. Nothing in QIDI's config, QIDI's other modules, Valve Oil or the 25 operators' configs checked uses them. `DEBUG_CL` sends any bytes to a driver, including the ones that erase its settings. The shutdown on a jump between two encoder reads goes with them, because only `COMP_CODER` asked for those reads.
- The commands that stay refuse a value out of range. QIDI's stop Klipper on one.

## What this leaves out

- **`cl_interface.so`**, which queues the requests to the drivers. No problem has been traced to it, and the homing guard, the step-loss monitor and phase correction already use it directly.
- **`upgrade_motor.so`**, which sends a driver new firmware. Its transfers have been verified on a printer, and a mistake there can leave a driver without firmware.
- **The drivers' own firmware.**
- **Current, microstep and threshold values**, which stay QIDI's from `printer.cfg`.
- **A Diagnostics log check for driver faults.** Klipper's message already names a fault as it happens, and the Diagnostics tab lists the stored ones.
- **The driver's supply voltage**, which its `0x38` reply holds. Nobody has needed it, and that request hasn't been tried on a printer.
- **The module in the G-code harness.** That changes every flow's test, so it's a PR of its own.
- **Setting a driver up during a print**, apart from a home the print itself runs. A driver writes a changed setting with its motor off for a moment.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `motion-and-hardware`: adds how the closed-loop X/Y drivers are set up and what their faults do, and words the `klippy.log` requirement for Valve Oil's module.
- `bed-probe-and-diagnostics`: the warning for a closed-loop driver that doesn't answer covers one that stops answering.
- `valve-oil-ui`: the motor driver temperatures cover the Max 4, and the Diagnostics tab lists the faults stored in its drivers.
- `valve-oil-system`: the support bundle has the stored faults.
- `tuning`: phase correction compares and saves the run current the driver was set up with, without waiting for QIDI's write.

The `klipper` spec needs no change. It already says a compiled module that Valve Oil's Klipper has its own Python module for isn't copied or counted as a difference.

## Impact

- `klipper/klippy/extras/closed_loop.py` (new), `klipper/klippy/extras/homing.py`, and the `extras/closed_loop.so` pins in `installer/package.yaml`, removed for every printer and firmware since the Klipper tree is shared.
- `installer/runtime/klipper_tree.py`, which starts refusing a pin for a module the tree has in Python.
- `installer/klipper/extras/phase_correction.py`, `step_loss_monitor.py` and `closed_loop_watch.py`, and Klipper's message strip in `ui/src/App.tsx`.
- Valve Oil UI's Temperatures card, chart and Diagnostics tab, and `rust/vo-services/src/status/` for the support bundle.
- The Max 4's driver firmware update (`installer/runtime/closed_loop_firmware.py`), which reads this module's status. Its code doesn't change.
- Tests and their stand-ins, `scripts/check_actors.py`, `openspec/observations/qidi-platform.md`, `klipper/README.md`, the firmware release skill, `docs/troubleshooting.md`, `docs/fixes.md` and `CHANGELOG.md`.
- Only the Max 4 has these drivers. Other printers never load the module.
- Uninstalling returns to QIDI's Klipper and its `closed_loop.so`, which Valve Oil never changes.

`research/` holds what was found out about QIDI's module, Klipper's start, the drivers' firmware, operators' logs and this repository.
