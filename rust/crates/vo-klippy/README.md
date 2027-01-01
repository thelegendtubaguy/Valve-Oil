# vo-klippy

`vo_klippy.so` is a library Valve Oil's Klipper loads with cffi. It decodes the accelerometer's `sensor_bulk_data`
messages, which Python did at about 0.2 of a core on a Max 4 streaming the LIS2DW at 1600 Hz. It also plans the
resonance test's moves, which took Klippy's one core through the toolhead's lookahead on a Max 4 until the boards ran
out of steps. It reads each QIDI Box's temperature and humidity sensor and the spool tags at its readers, and makes the
Box's status, in place of QIDI's compiled `aht20_f.so`, `box_rfid.so`, and `multi_color_controller.so`.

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
