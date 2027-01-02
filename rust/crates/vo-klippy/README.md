# vo-klippy

`vo_klippy.so` is a library Valve Oil's Klipper loads with cffi. It decodes the accelerometer's `sensor_bulk_data`
messages, which Python did at about 0.2 of a core on a Max 4 streaming the LIS2DW at 1600 Hz. It also plans the
resonance test's moves, which took Klippy's one core through the toolhead's lookahead on a Max 4 until the boards ran
out of steps. In place of QIDI's compiled modules, it reads each QIDI Box's temperature and humidity sensor and the spool
tags at its readers, makes the Box's status, and says when its slots are fed. It also runs the toolhead's load cell,
which is the probe, the Max 4's X and Y motor drivers, and the Smart 5's motors.

Klipper's serial thread hands each matching message block to `vo_bulk_ring_sink`, which keeps its sequence and data in
a ring in memory Klippy allocates (`vo_bulk_ring_bytes`, `vo_bulk_ring_init`). The message never reaches Python. Once
a batch, Klippy's main thread calls `vo_bulk_decode`, which turns the waiting frames into (time, x, y, z) doubles as
`FixedFreqReader.pull_samples` and `LIS2DW._convert_samples` do, with the same bits, and returns the last chip clock
for the clock sync. `vo_bulk_ring_clear` drops what waits, and `vo_bulk_ring_pending` and `vo_bulk_ring_dropped` count
frames waiting and frames lost to a full ring or a malformed block. `src/lib.rs` documents the C interface and the
ring's memory ordering.

The library uses only `core`, so it calls nothing from the C library of the Python process that loads it, and it
allocates nothing. Its release build is `no_std`. A call with a bad pointer or argument returns an error instead of
panicking. Python's `round(v, 6)` is reproduced bit for bit (`src/round.rs`), with a fast path and an exact one for
values near a tie. `core` has no square root, so the sweep takes it from the CPU's `fsqrt` on aarch64 and works it out
from integers elsewhere, both the IEEE result Python's `math.sqrt` gives.

## Resonance sweep

`ResonanceTestExecutor.run_test` sends each entry of the test sequence through the toolhead as one move, or two when
the direction changes, about 48,000 of them for a sweep to 135 Hz. The `vo_sweep_` functions (`src/sweep.rs`) plan the
same moves and call `trapq_append` with the arguments `_process_lookahead` would, so Klippy runs Python once per whole
hertz instead of once per move.

```c
typedef void (*vo_trapq_append_fn)(void *tq, double print_time,
    double accel_t, double cruise_t, double decel_t,
    double start_pos_x, double start_pos_y, double start_pos_z,
    double axes_r_x, double axes_r_y, double axes_r_z,
    double start_v, double cruise_v, double accel);
struct vo_sweep_args {
    const double *seq;     /* 3*count doubles: next_t, accel, freq per entry */
    uint32_t count;
    double start_pos[3];   /* at rest */
    double dir[3];         /* TestAxis.get_dir() */
    double end_accel;      /* the final stop's, stock's old_max_accel */
};
struct vo_sweep_bounds { double min_pos[3], max_pos[3], max_v, max_accel, test_accel; };
struct vo_sweep_out {
    double end_time, end_pos[3], end_v, freq;
    int32_t new_hz, done;
};
size_t vo_sweep_bytes(void);
int32_t vo_sweep_init(void *state, size_t bytes, const struct vo_sweep_args *a,
                      struct vo_sweep_bounds *bounds);
int32_t vo_sweep_append(void *state, void *tq, vo_trapq_append_fn append,
                        double print_time, double max_duration, struct vo_sweep_out *out);
int32_t vo_sweep_stop(void *state, void *tq, vo_trapq_append_fn append,
                      double print_time, double accel, struct vo_sweep_out *out);
struct vo_sweep_gen {
    double freq_start, freq_end, accel_per_hz, hz_per_sec;
    double sweeping_accel, sweeping_period;   /* period 0 for the vibrations alone */
};
int64_t vo_sweep_generate(const struct vo_sweep_gen *gen, double *out, uint64_t capacity);
```

- `vo_sweep_init` checks the arguments and plans the whole test without appending, for its bounds. These cover every
  commanded position, the largest cruise speed, and the largest acceleration of a segment that accelerates or
  decelerates, final stop included. `test_accel` is the largest |accel| of any entry, which leaves the final stop
  out as stock `run_test`'s `max_accel` does. The state keeps `seq`, which the caller keeps until the sweep is done.
- `vo_sweep_append` appends from the next entry, starting at `print_time`. It returns after the entry that crosses a
  whole hertz (`new_hz`, where stock calls `on_frequency`), once the span appended reaches `max_duration`, or once the
  final stop is appended (`done`). `end_pos` is the toolhead's commanded position and `end_v` the signed velocity
  along `dir`.
- `vo_sweep_stop` decelerates from where the last append left off to rest at `accel`, and ends the sweep.
- `vo_sweep_generate` makes the test sequence itself, the doubles `SweepingVibrationsTestGenerator.gen_test` makes,
  bit for bit. It writes at most `capacity` entries and returns how many the whole test has, so a first call with no
  `out` counts them. Klippy keeps the sequence as one array of doubles, about 0.9 MB for a sweep to 135 Hz, where
  Python's list of tuples took about 5 MB and 0.1 s of a Max 4's core to build.

Each move is the trapezoid the lookahead settles on for these moves, from the entry's start speed to its end speed at
its acceleration, with `Move.set_junction`'s times. The plan keeps stock's quirks. A move under 1e-9 mm is dropped and
the toolhead's position stays where it was, an entry at rest with no acceleration is a dwell, and a dwell never marks a
whole hertz.

The calls return 0 or a negative code, and append nothing on an error.

| Code | Meaning |
|---|---|
| -1 | A null or misaligned pointer, a null `tq`, or a null `append` |
| -2 | `bytes` below `vo_sweep_bytes()` |
| -3 | A `count` of 0, or one too large to address |
| -4 | An entry that isn't finite, or a `next_t` below 0 or below the entry before |
| -5 | A start position that isn't finite, or a direction that isn't finite or is zero |
| -6 | An `end_accel`, or a stop's `accel`, that isn't finite and above 0 |
| -7 | A plan whose times, positions, or speeds overflow |
| -8 | A state `vo_sweep_init` didn't set up, or last refused |
| -9 | A `print_time` that isn't finite, or a `max_duration` that is NaN |

## QIDI Box sensor

The `vo_aht20_` functions (`src/aht20.rs`) are everything between the AHT20's bus and a checked reading. Klippy's
timer (`klippy/extras/aht20_f.py`) calls `vo_aht20_step`, reports the event it gives, sends the command it asks for
without waiting, and calls again after `wait` seconds. The board's reply goes from the serial thread to
`vo_aht20_sink`.

```c
struct vo_aht20_out {
    int32_t event;         /* 0 nothing, 1 a reading, 2 a failed measurement, 3 the fourth in a row */
    int32_t humidity;      /* percent */
    double temperature;    /* C */
    const char *fault;     /* why a measurement failed */
    double wait;
    int32_t off;           /* the wait is an off heater's, which a target ends */
    int32_t write_len; uint8_t write[4];
    int32_t read_len;
};
size_t vo_aht20_bytes(void);
int32_t vo_aht20_init(void *state, size_t bytes, uint32_t prefix_len);
void vo_aht20_sink(void *state, double eventtime, uint8_t *data, int32_t len);
int32_t vo_aht20_step(void *state, double now, double report_wait, int32_t off, struct vo_aht20_out *out);
```

A failed measurement has no temperature, and the heater is off until the next reading. A read without a reply is sent
again after 10, 10, 20, 40, and 80 ms, and the measurement fails 160 ms after the last. After one with no reply, a late
reply isn't taken for the next measurement's. The commands, their timing, and the conversion are what QIDI's module
was seen doing. `installer/tests/klipper/test_aht20_f_native.py` compares the two and lists each difference with why.

## Motor driver bus

The `vo_mbus_` functions (`src/motor_bus.rs`) are the Max 4's bus to its X and Y motor drivers, which share one pair of
wires behind the mainboard. `klippy/extras/cl_interface.py` hands `vo_mbus_add` each request and `vo_mbus_hear` each
frame the mainboard passes on. `vo_mbus_next` says what to send, which request nothing answered, and when to ask again.

- One request is out at a time. It ends with its reply, or 0.5 s later.
- A reply counts when its start, length and sum are right and it is from the asked address for the asked function. A
  damaged one goes nowhere and leaves the request 0.1 s, as it may be noise before the real one. Any other whole one is
  passed on and ends nothing.
- A request that would start a driver's loader, erase its settings, or start its factory test is refused. Nothing in
  Valve Oil's Klipper writes driver firmware.
- After `vo_mbus_stop`, which a Klipper shutdown calls, nothing goes out.

## Motor drivers

The `vo_cld_` functions (`src/closed_loop.rs`) are what `[closed_loop x]` and `[closed_loop y]` do: setting a driver up
as Klipper starts, checking it before each home, the poll, the faults that stop Klipper, the console commands, and every
text about them. Each is a job. `vo_cld_begin` starts one in memory Klippy owns. `vo_cld_step` runs it to the next
thing only Klippy can do, which is to send a request and wait for its reply, to pause, or to show a text, and
`klippy/extras/closed_loop.py` does that and calls again. In Rust a job is a plain `async` function, whose state the
compiler keeps, so there is no state machine written out by hand. Nothing allocates or blocks.

## Smart 5 motors

The Smart 5's mainboard drives the X, Y and Z motors itself and stops an axis when its motor stalls. The `vo_cuc_`
functions (`src/stall.rs`) check every number it's told, since it has no highest current and shuts down over values it
can't use. They also check what it says of a touch before `klippy/extras/cuc.py` hands `homing.py` the time of the
stall. The mainboard must have stopped watching, the time must be within the touch, and two touches in a row that end as
they begin fail the home.

## Load cell

The `vo_lc_` functions (`src/load_cell.rs`) are Klippy's side of the toolhead's load cell, which is the probe and Z's
endstop. The board zeroes it, watches it and stops Z. These functions make its commands, check its replies, ask again
when one is lost, know whether it's configured, decide what a touch came to, and have every text.
`klippy/extras/probe_air.py` does what they say and has the calls into Klipper.

```c
struct vo_lc_setup {       /* the board's clock rate, oids, threshold in uV, and message ids */
    double frequency; uint32_t oid, trsync_oid, threshold;
    int32_t commands[8];   /* the ids of vo_lc_command()'s */
    uint32_t prefix_lens[6]; /* the id and oid bytes of vo_lc_reply()'s */
};
struct vo_lc_run {         /* one operation in progress */
    int32_t op; uint64_t clock;
    int32_t action;        /* 0 done, 1 send, 2 send and wait for the acknowledgement, 3 wait */
    uint32_t len; uint8_t data[64];
    double pause;
    int32_t value;         /* counts, or a configuration */
    uint32_t homing, trigger_clock;
    char text[80];         /* for the log or the console */
    uint32_t place, asked; /* the library's own */
};
struct vo_lc_console { const char *name, *help; int32_t op; };
int32_t vo_lc_config(double delta_v, int32_t one_board);
double vo_lc_millivolts(int32_t counts);
const char *vo_lc_command(uint32_t place);
const char *vo_lc_reply(uint32_t place);
int32_t vo_lc_console(uint32_t place, struct vo_lc_console *command);
size_t vo_lc_bytes(void);
int32_t vo_lc_init(void *state, size_t bytes, const struct vo_lc_setup *setup);
void *vo_lc_mailbox(void *state, uint32_t place);
void vo_lc_sink(void *mailbox, double eventtime, uint8_t *data, int32_t len);
int32_t vo_lc_next(void *state, struct vo_lc_run *run);
int32_t vo_lc_touch(void *state, const struct vo_lc_run *run, uint32_t reason, uint64_t now, uint64_t *trigger);
const char *vo_lc_message(int32_t code);
```

- An operation is a struct of the caller's. `vo_lc_next` moves it on and leaves in it what to do next, until it's done
  or returns the code of what went wrong. `vo_lc_message` has the operator's words for a code.
- Each of the board's six replies has a mailbox, one word the serial thread writes and Klippy's thread reads. A reply
  that isn't exactly what the board's dictionary says never gets there. The query is then asked again after 10, 20, 40,
  80 and 160 ms, as Klipper does.
- `vo_lc_touch` takes a contact only when Klipper's trigger synchronisation ended with one, and the board says it has
  stopped watching, at a clock between the start of the touch and now.
- The threshold is whole microvolts from 1 to 20,000. 0 would turn the board's trigger off.

## Z home

`vo_zh_next` (`src/z_home.rs`) decides the last touches of a Z home. `klippy/vo_z_home.py` zeroes a struct, calls it with
where each touch made contact, and does what `action` says.

```c
struct vo_zh_check {
    int32_t action;        /* 1 touch, 2 the touch that sets Z 0, 3 done, 4 failed */
    uint32_t zero;         /* zero the load cell before the touch, once the nozzle is up */
    uint32_t lifts;        /* lift to `lift` first */
    uint32_t count, failed; double lift, heights[3]; /* mm */
    char text[320];        /* for the log, or the error */
};
int32_t vo_zh_next(struct vo_zh_check *check, double height);
```

- Two checking touches and the last one have to be within 0.03 mm of each other. QIDI compares only the first two.
- After a check fails, each touch starts from a zero of its own. After 10 in a row the home fails.


## X and Y homes

`vo_exact_home` (`src/exact_home.rs`) says how far off an X/Y home was. `extras/vo_exact_home.py` reads where both motors stand in their electrical cycles, fills in `cycle`, `at`, and what it saved of earlier homes (`known`, `learned`, `count`, `seen`), and calls it once a home. It then moves Klipper's position back by `off` when `action` is 1, and saves `known`, `learned`, `count`, and `seen` for the next home.

```c
struct vo_exact_home {
    double cycle[2];      // each motor's electrical cycle, mm of its belt
    double turn[2];       // what its place is known over, its turn with an encoder
    double at[2];         // Klipper's position for each motor less its place in its turn
    double learned[2];    // what `at` should be, once `known` isn't 0
    double seen[20][2];   // the last homes' `at` less `whole` cycles, the oldest first
    int32_t whole[2];     // the cycles the last power cut moved each encoder's count by
    uint32_t since;       // the homes since it, 1000 once `whole` is settled
    uint32_t held;        // not 0 while a print runs, which `whole` stays as it is for
    uint32_t known, count;
    int32_t action;       // 0 still learning, 1 `off` is known, 2 too far off to tell
    double off[2];
};
int32_t vo_exact_home(struct vo_exact_home *home);
```

## QIDI Box status

The `vo_box_` functions (`src/box_status.rs`) make the status clients read as `multi_color_controller`. Klippy's module
(`klippy/extras/multi_color_controller.py`) gives them the saved variables and the filament library as JSON, and the
Box's sensors as numbers.

```c
struct vo_box_filament { uint32_t name, name_len, entry, entry_len, id, id_len; };
struct vo_box_reading {
    int32_t temperature, target;    /* hundredths of a degree */
    int32_t humidity;
    uint8_t inserted[4];            /* filament at each slot's inlet */
};
struct vo_box_status_in {
    const uint8_t *saved;           /* the saved variables, a JSON object */
    const uint8_t *library;         /* the filament library, QIDI's JSON */
    const struct vo_box_filament *index;
    uint32_t saved_len, library_len, filaments;
    int32_t hub, toolhead, has_box;
    uint32_t version;               /* another number with each other saved or library */
    struct vo_box_reading boxes[4];
};
size_t vo_box_status_bytes(void);
int32_t vo_box_status_init(void *state, size_t bytes);
int32_t vo_box_library_read(const uint8_t *text, uint32_t len, struct vo_box_filament *index, uint32_t room);
int32_t vo_box_status_update(void *state, const struct vo_box_status_in *in, uint8_t *out, uint32_t room);
int32_t vo_box_command(const uint8_t *call, uint32_t len, const uint8_t *library, uint32_t library_len, uint8_t *out, uint32_t room);
int32_t vo_box_slot_read(int32_t end, const uint8_t *block, int32_t slot, uint8_t *out, uint32_t room);
```

- `vo_box_library_read` finds each filament's name, entry, and ID in the library's text, once for each text. A slot's
  filament is then looked up by its ID without reading the rest.
- `vo_box_status_update` writes the fields that changed since the last call as one JSON object, which Klippy merges into
  the status it has. It keeps a hash of each field for that, 3.8 KB. It returns 0 when none changed, at once when its
  readings and `version` are the last ones, and -2 when `out` is too small, after which the state has to be set up again.
  A Box's temperature counts as another from 0.1 °C on.
- `vo_box_command` (`src/box_command.rs`) checks a G-code command, its parameters as Klipper split them, and says what
  Klipper is to do with it, as one of `{"run": [G-code]}`, `{"say": text}`, `{"fail": text}`, and `{"values": {...}}`.
  It has the commands QIDI's module had and the `VO_BOX_RFID_` ones.
- `vo_box_slot_read` gives the console's line for a slot's tag read and the variables it saves.
- `src/box_status/json.rs` reads JSON in place and copies a string as it was written, escapes included. It allocates
  nothing and has no number formatting of `core`'s, which would add about 40 KB.

`installer/tests/gcode_flow/test_box_status.py` compares the status and the commands with QIDI's module on one simulated
printer and lists each difference with why.

## Tests

`cargo test -p vo-klippy` in `rust/` runs its tests, which feed it blocks encoded as Klipper encodes them and compare
its output with Python's semantics and with results taken from CPython. The sweep's tests replay
`SweepingVibrationsTestGenerator`'s sequences against `run_test`'s loop written out plainly.

## Spool tags

The `vo_tag_` functions (`src/tag.rs`, `src/tag/`) read and write the RFID tags on filament spools, at a QIDI Box's
readers for `klippy/extras/box_rfid.py` and at a USB reader for `installer/klipper/extras/usb_tag_reader.py`.

- `card.rs` walks one tag as an `async fn` whose every `await` is one exchange with the reader. It selects the tag, opens
  it with the keys it may have, reads its data, and checks, writes and reads back.
- `slot.rs` reads the tag of a slot whose spool turns. It looks every 0.3 s for up to 30 s, takes a block two looks agree
  on, tells the slot's tag from the one in the slot beside it, and writes a blank tag the operator answered for.
- `layout.rs` has each maker's layout, with `json.rs` for OpenSpool's and `crypto.rs` for the keys and Creality's record.
- `link.rs` runs a walk and has the C interface. The future lives in memory Klippy allocates and is polled by hand, with
  no executor and no waker.

```c
size_t vo_tag_bytes(void);
size_t vo_tag_found_bytes(void);
int32_t vo_tag_init(void *state, size_t bytes, const struct vo_tag_link *link);
void *vo_tag_sink_of(void *state, int32_t which);
void vo_tag_sink(void *sink, double eventtime, uint8_t *data, int32_t len);
int32_t vo_tag_start(void *state, int32_t what, const uint8_t *ident, int32_t openspool, const uint8_t *data, size_t len);
int32_t vo_tag_step(void *state, double now, struct vo_tag_out *out);
int32_t vo_tag_answer(void *state, double now, int32_t status, int32_t logged_in, const uint8_t *data, size_t len);
void vo_tag_stop(void *state);
void vo_tag_spool_turns(void *state, const double *legs, size_t count);
void vo_tag_spool_stopped(void *state);
int32_t vo_tag_write_next(void *state, uint32_t id, const uint8_t *area);
const struct vo_tag_found *vo_tag_found(const void *state);
```

At a Box's reader, `vo_tag_sink` runs on the serial thread. It takes a reply, goes on with the walk, and sends the next
command with chelper's `serialqueue_send`, which any thread may call. Klippy's main thread starts a walk, ends its waits,
gives up on a reply that hasn't come after 0.4 s, and answers what only Python knows, which is the filament a tag names
in the filament library. The two threads share a lock that neither waits for, since they may share a core. A reply that
arrives while the main thread has it stays in a mailbox of one, and whoever lets go of the lock looks there again. A walk
asks for one reply at a time, so one place is enough, and a reply nothing asked for is dropped.

A walk for a reader without a link gives its exchanges to the caller, which makes them and answers.

`vo_tag_area`, `vo_tag_openspool`, `vo_tag_filament` and `vo_tag_ident` turn a filament into a tag's data and back, and
another reader's UID into what a Box's reader selects.

What QIDI's module does was recorded on a simulated Box. `installer/tests/klipper/test_box_rfid_native.py` compares the
two and lists each difference with why, and `installer/tests/klipper/test_box_rfid.py` reads and writes a tag of every
layout.
