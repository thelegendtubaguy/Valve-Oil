# Design

## Context

`research/qidi-modules.md` has what QIDI's modules do. Four facts shape the design.

- **The bus can't turn a motor.** The step pulses go from the mainboard to the drivers on their own wires. The bus carries settings and questions.
- **The drivers and the mainboard stop a touch themselves.** A Max 4 driver pulls a pin, and the Smart 5's mainboard triggers Klipper's trigger synchronisation. Klippy learns of it afterwards.
- **A stop's place depends on the time a move starts**, to the step. The same commands at the same times give the same stop.
- **A restart of Klipper resets neither the drivers nor the Smart 5's mainboard**, so what a home set stays until something sets it again.

## Decisions

### Rust decides, Python does

`motor_bus.rs` has the queue, the times and the checks of every frame. `closed_loop.rs` has what a driver is asked and told and what its answers mean. `stall.rs` has the limits and the checks of a touch. Nothing in them allocates, blocks or calls back.

What a driver's setup or a check before a home does is a sequence with waits in it. In `closed_loop.rs` each is an `async` function, whose state the compiler lays out in memory Klippy owns. `vo_cld_step` runs it to the next thing only Klippy can do. So the sequence reads from top to bottom and no state machine is written out by hand.

Each Python part is there because Klipper's API is Python.

| Python | Why it can't move |
|---|---|
| Reading `[cl_interface]`, `[closed_loop x]`, `[cuc x]` | `config` is a Klippy object, and an option nothing reads stops Klipper |
| The oid, `config_clmotor`, `config_cuc` and the ids of the commands | `MCU` hands them out while it configures the board |
| Sending, and waiting for a reply | The port belongs to `serialhdl.py`, and a wait has to give the reactor's other work its turn |
| The timers, and raising `cl:x` and `cl:y` | The reactor and the event handlers are Klippy's, and the homing guard, the step-loss monitor and phase correction listen |
| `CUCTriggerDispatch`, `home_start`, `home_wait` and the rest of the endstop | `homing.py` and `stepper.py` call them |
| Registering the console commands, and errors | `gcode.py` has to get a Python function and a Python exception |
| `get_status` | Moonraker, macros and the screens read a Python dict |

### One request at a time, for half a second

The drivers share a pair of wires, and QIDI's bus waits 0.5 s. That stays. A request ends only with a whole frame from the asked address that names the asked function. A damaged frame may be noise before the real one, so the request gets 0.1 s more. 0.1 s is over ten times what a driver takes, and a driver that answers garbage all the time still costs less than a silent one.

A reply that is whole and answers nothing that's out is still raised as an event, since a module that asked and gave up may want it.

### What could harm a motor isn't sent

`motor_bus.rs` refuses a frame that starts a driver's loader, erases its settings, changes the bus speed or starts its factory test, whoever asks. Run currents over 3000 mA are refused where they come in, from `printer.cfg` and the commands. A reply never becomes a setting, and a test feeds random replies to every job and checks it.

### No driver firmware writing

Valve Oil's Klipper runs on the Max 4's `01.01.07.01` and `.07.02`, which ship the same driver firmware. The installer writes it only on the way from `01.01.06.x`, with QIDI's Klipper, before it changes anything. A transfer that stops halfway leaves a motor without firmware until QIDI's Klipper writes it again, so code for it that no supported printer needs is a risk without a use. If QIDI ships new driver firmware, the installer's way stays open.

### The Smart 5's touch

The commands go in QIDI's order. The trigger dispatch always stops, whatever else failed, since the motors ignore every move until it has. A trigger counts when the mainboard says it has stopped watching, at a clock between the start of the touch and now.

One touch that ends within 0.02 s can be right, when the toolhead already stands at the end. The one after it starts 50 mm away. When that ends as soon as well, the motor looks stalled whenever it turns, and every further try would push the toolhead 50 mm on. So the home fails.

`config_cuc` sets the current only when the mainboard is configured. After a RESTART in the middle of a home the mainboard still has the homing current, so X's and Y's current is sent again then. Z's isn't, since the mainboard gives Z 0.9 A whatever `config_cuc` says, and sending 0.8 A would change it.

### Without the library

Klipper starts. Nothing is sent to the Max 4's drivers, and the Smart 5's motors have no current. An X or Y home fails before it moves, and the error says to reinstall Valve Oil.

### The comparison

`installer/tests/motors/` runs Klippy and `homing.py` for real, in virtual time, against a modelled mainboard, drivers and motors. QIDI's modules and Valve Oil's do each scenario. What differs is in `apart.json`, and why in `differences.py`. Any other difference fails, down to a command's time. CI runs it where it builds the library.

## Risks

- **The drivers and the mainboard are models**, made from what real ones were seen sending and from their programs. They show what Klippy does with an answer, not when a real driver gives it. The sessions on printers have to.
- **The Smart 5's mainboard doesn't take a motor at rest for a stalled one.** A stall is a voltage over the threshold, and a motor at rest needs far less. An earlier text here had the comparison the wrong way round.
- **A wider move than the modules.** `closed_loop.py` worked, and its logic is now in another language. 6,000 random sessions of both gave the same frames, apart from the order of two drivers' requests that were due at the same moment and where a poll falls while a driver is silent.
