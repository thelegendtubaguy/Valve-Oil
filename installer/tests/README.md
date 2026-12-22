# Installer tests

`python3 scripts/run_installer_core_tests.py` runs `scripts/check_gcode_paths.py`, checks that a test names each Klipper module in `installer/klipper/extras/`, then runs each test module in its own worker process, so a module's tests can't depend on another module having run. It runs under a Python with `requirements.txt`, setting up `build/test-venv` on first use. Modules start slowest first by their times last run (`build/test-durations.json`), and one that took 10 s or more runs a test per worker. A class whose tests share setup (a `setUpClass`, such as a listener on a fixed port) runs as one part, and a module with `setUpModule` runs whole. `--shard K/N` runs the Kth of N shares of about the same time, as CI's runners do.

## Layout

- `klipper/`: Valve Oil's Klipper modules and macros. Load a module with `klipper_fakes.load_extra` and reuse its `CommandError` and `Reactor`.
- `gcode_flow/`: slicer G-code run end to end. Each slicer pack's G-code runs through Klipper's own G-code and macro modules on a real install's config, on every printer, and the test checks what the printer did: where it purged, cuts, pauses, the state after. QIDI's compiled modules are stand-ins in `gcode_flow/qidi.py`, built only from recorded evidence (runtime, harness, or config) carried in each stand-in's docstring; a vendor command or branch with no stand-in fails with "has no stand-in", because Valve Oil runs it instead or because it isn't recorded until it's traced with `scripts/box_trace/`. See `openspec/observations/README.md` for how stand-ins replace observations.
- `firmware/`: board and QIDI firmware; the flows share `firmware/harness.py`.
- `host/`: services, screens, and host files.
- `interface/`: Valve Oil's services run as processes against a temporary printer, a fake Moonraker, and fake root commands, and check the vo-services program from outside ([`rust/README.md`](../../rust/README.md)). The `rust` check runs them against a host build.
- `lifecycle/`: install, update, uninstall, and USB.
- `safety/`: the safety checks `scripts/check_safety.py` runs, the crash-point check and the ordering check (`ordering/`). The properties they hold the code to are in [`openspec/contracts/safety/`](../../openspec/contracts/safety/README.md).

## What a test is for

- Durable behavior, safety boundaries, and release contracts, not implementation detail: not private helpers, call order, constants, exact status wording, standard-library behavior, or synthetic examples unless they enforce a security boundary.
- A change to what the printer does during a print (slicer packs, macros, Valve Oil's Klipper modules) gets a `gcode_flow/` scenario. Each test says why it's needed: the incident or risk it guards.
- Each module in `installer/klipper/extras/` has a test of what it must and must not do on the printer.
- Extend existing lifecycle, contract, matrix, or smoke coverage before adding a module; prefer end-to-end scenarios and parameterized firmware and source matrices. A new module needs a distinct boundary: an operator-visible behavior or safety invariant nothing else covers. Remove or merge tests a behavior change supersedes.
- Static invariants belong in `openspec/contracts/` or a standalone checker in `scripts/`; run checkers directly rather than wrapping them in tests.
- No test sleeps for real; tests move a fake clock.

## Testing on a fake printer

A change to what the printer does can be tried on a fake Max 4, Plus 5, Smart 5, or Q2 without a printer. `gcode_flow.printer.FlowPrinter` installs Valve Oil into the printer's stock config and runs Klipper's own G-code and macro code on it, with stand-ins for the motors, heaters, sensors, and QIDI's Box code. Each one builds in about a second and uses little memory.

```python
from installer.tests.gcode_flow import checks
from installer.tests.gcode_flow.printer import FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup


class MeshFromTheChuteTests(checks.FlowTestCase):
    def test_the_mesh_from_the_chute_stays_clear_of_the_rear(self):
        """Why the test is needed: the incident or risk it guards."""
        for printer_id in ("max4", "plus5", "smart5", "q2"):
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup())
                printer.idle(at=(*checks.chute(printer), 20.))  # homed, parked at the chute, heaters off
                printer.operator("BED_MESH_CALIBRATE")         # as the console or Fluidd sends it
                checks.assert_no_errors(self, printer)
                checks.assert_rear_moves_around_the_chute(self, printer)
                first = printer.toolhead.moves[0]              # each move's start, end, and the command stack
                self.assertEqual(first.end[0], first.start[0])  # straight forward, X unchanged
```

- **Set the printer up.** `FlowPrinter(printer_id, box=BoxSetup(...))` takes the Box setup (`BoxSetup(boxes=1, enable_box=1, tools=..., loaded_slot=...)`, or `test_box_flows.LOADED`), saved variables (`variables=`), and whether the toolhead sees filament (`filament_detected=`). `idle(at=..., homed=...)` puts it between prints, and `start_print(text)` prints G-code from the virtual SD card. `gcode_flow/slicer.py` builds the slicer packs' start, layer change, and filament change G-code.
- **Act.** `operator(script)` sends G-code the way Valve Oil UI, the VO screen, and Fluidd's console do, through Moonraker's endpoint, so the print guard sees it. `command(script)` runs it as a macro would. `set_filament_detected(False)` trips the toolhead's switch.
- **Check what it did.** `printer.toolhead.moves` holds every move, with where it started and ended and the commands that sent it. `printer.trace` holds every command run, `printer.status(name)` any object's status, `printer.variables()` the saved variables, and `printer.responses.lines` what the console showed. `gcode_flow/checks.py` has the common checks, such as no errors or unknown commands, moves clear of the rear, purges only at the chute, and where it homed.
- **Run it.** `build/test-venv/bin/python3 -m unittest installer.tests.gcode_flow.test_<name>` runs one module. `python3 scripts/run_installer_core_tests.py` sets up `build/test-venv` the first time.
- **When it stops with "has no stand-in".** The flow reached a QIDI command or step no stand-in runs. If Valve Oil runs that command itself (`QIDI_COMMANDS` in `installer/klipper/extras/box_motion.py`), its takeover is missing, so fix that. Otherwise trace it on a printer with `scripts/box_trace/` and add the stand-in to `gcode_flow/qidi.py` with the evidence in its docstring.

The installer runs against a fake printer too. In `installer/tests/helpers.py`, `stock_printer_data` builds a stock `printer_data` for a firmware, `fake_system_root` the host's files, and `build_env` points the installer at them with `VO_PRINTER_DATA_ROOT`, `VO_FIRMWARE_MANIFEST`, and `VO_MOONRAKER_URL`. `host/commands.py` stands in for the commands it runs as root, inside the fake root. The `lifecycle/` tests show both.

To see a change against the safety checks, run one printer and one part, such as `python3 scripts/check_safety.py --only ordering --printer plus5`, a couple of minutes. The full check takes hours and much of the machine's memory, and the maintainer runs it.

## Adding to the safety checks

Run a case alone with `python3 scripts/check_safety.py --replay <id>`, and run one printer with `--printer`. A failing safety check is fixed in the code, never by weakening a property or adding an exception or a known counterexample ([`openspec/contracts/safety/README.md`](../../openspec/contracts/safety/README.md)).

- **A lifecycle operation.** Write its function in `safety/scenarios.py` and add it to `OPERATIONS` with the run the operator makes next. The module's docstring covers refusals and the operator's answers. Every printer and start state then runs it, and an installer call site it reaches comes out of `openspec/contracts/safety/unreached.yaml`.
- **A start state for the installer.** Write its builder in `safety/start_states.py`, starting from `build_stock`, and add it to `START_STATES` and `openspec/contracts/safety/start-states.yaml`. The two must agree.
- **A flow or flow start state for the ordering check.** Add it to `safety/ordering/flows.py`. A step that reaches QIDI code with no stand-in is reported as a gap and isn't judged.
- **A stand-in.** A command the installer runs as root goes in `host/commands.py`, doing inside the fake root what the command does on the printer. QIDI's Klipper code goes in `gcode_flow/qidi.py`, built from recorded evidence named in its docstring.
- **A regression.** A shipped bug goes back as a patch that takes its fix out, under `safety/regressions/rank1/` for the crash-point check or `rank2/` for the ordering check. The patch's header names the property it breaks and the run that shows it (`safety/crash_regressions.py` and `safety/ordering/regressions.py` describe the header). The patch must break its property, and a rank-1 regression must also hold without its patch. A regression the stand-ins can't express goes in `NOT_EXPRESSIBLE` and the contract README's "Not covered" list, with why.
