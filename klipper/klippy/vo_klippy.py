# Valve Oil: loads vo_klippy.so, Valve Oil's Rust library for the QIDI Box, the
# load-cell probe, the touches of a Z home, the closed-loop motors, and
# Klippy's busiest paths, such as decoding accelerometer data off the serial
# thread and making and planning the resonance test's moves.
# The busiest paths have Python ones for a Klippy without the library, as
# QIDI's own Klipper runs. The rest have none. Then Klippy doesn't start on a
# printer whose probe is the load cell, X and Y don't home on closed-loop
# motors, and the Box doesn't load, heat or read tags, and clients see none.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import array, json, logging, os
import chelper

LIB_NAME = "vo_klippy.so"
# A host build for tests, in place of chelper/vo_klippy.so
LIB_ENV = "VO_KLIPPY_LIB"

SYMBOLS = ("vo_bulk_ring_bytes", "vo_bulk_ring_init", "vo_bulk_ring_sink",
           "vo_bulk_ring_clear", "vo_bulk_ring_pending",
           "vo_bulk_ring_dropped", "vo_bulk_decode", "vo_bulk_pack_live",
           "vo_aht20_bytes", "vo_aht20_init", "vo_aht20_sink",
           "vo_aht20_step",
           "vo_tag_bytes", "vo_tag_found_bytes", "vo_tag_init",
           "vo_tag_sink_of", "vo_tag_sink", "vo_tag_start", "vo_tag_step",
           "vo_tag_answer", "vo_tag_stop", "vo_tag_spool_turns",
           "vo_tag_spool_stopped", "vo_tag_write_next",
           "vo_tag_found", "vo_tag_area", "vo_tag_openspool",
           "vo_tag_filament", "vo_tag_ident",
           "vo_box_status_bytes", "vo_box_status_init",
           "vo_box_library_read", "vo_box_status_update",
           "vo_box_command", "vo_box_slot_read",
           "vo_box_feed_bytes", "vo_box_feed_init", "vo_box_feed",
           "vo_box_lights", "vo_box_heat_left",
           "vo_box_tag_filament", "vo_box_tags",
           "vo_sweep_bytes", "vo_sweep_init", "vo_sweep_append",
           "vo_sweep_stop", "vo_sweep_generate",
           "vo_mbus_bytes", "vo_mbus_init", "vo_mbus_register",
           "vo_mbus_add", "vo_mbus_frame", "vo_mbus_next", "vo_mbus_hear",
           "vo_mbus_stop", "vo_mbus_message",
           "vo_cld_bytes", "vo_cld_job_bytes", "vo_cld_init", "vo_cld_begin",
           "vo_cld_step", "vo_cld_hear", "vo_cld_status", "vo_cld_homes",
           "vo_cld_set_homes", "vo_cld_motor_off", "vo_cld_is_set_up",
           "vo_cld_ready", "vo_cld_command_name", "vo_cld_command_help",
           "vo_cld_command_value",
           "vo_cuc_numbers", "vo_cuc_current", "vo_cuc_look",
           "vo_cuc_ended", "vo_cuc_message",
           "vo_lc_config", "vo_lc_command", "vo_lc_reply",
           "vo_lc_console", "vo_lc_millivolts", "vo_lc_bytes",
           "vo_lc_init", "vo_lc_mailbox", "vo_lc_sink", "vo_lc_next",
           "vo_lc_touch", "vo_lc_message", "vo_zh_next",
           "vo_exact_home")

_tried = False
_loaded = None

def lib_path():
    path = os.environ.get(LIB_ENV)
    if path:
        return path
    klippy = os.path.dirname(os.path.realpath(__file__))
    return os.path.join(klippy, "chelper", LIB_NAME)

def _load():
    path = lib_path()
    if not os.path.exists(path):
        logging.info("vo_klippy: %s isn't there", path)
        return None
    try:
        # chelper's declarations include this library's, parsed when the
        # tree was built (chelper/_chelper_cdef.py)
        ffi = chelper.get_declared_ffi()
        lib = ffi.dlopen(path)
        # A library missing a function fails here, not mid-measurement
        for name in SYMBOLS:
            getattr(lib, name)
    except Exception:
        logging.exception("vo_klippy: can't load %s", path)
        return None
    logging.info("vo_klippy: loaded %s", path)
    return ffi, lib

# (ffi, lib) for vo_klippy.so, or None when it can't be loaded. It loads
# when first asked for, and only once.
def get_lib():
    global _tried, _loaded
    if not _tried:
        _tried = True
        _loaded = _load()
    return _loaded

# What a G-code command of a QIDI Box's comes to (box_command.rs), from the
# saved values it may read and the filament library's text: {"run": [G-code]},
# {"say": text}, {"fail": text} or {"values": {...}}.
def box_command(gcmd, saved, library, list_name):
    loaded = get_lib()
    if loaded is None:
        return {"fail": "%s needs Klipper's vo_klippy.so"
                        % (gcmd.get_command(),)}
    ffi, lib = loaded
    call = json.dumps({
        "name": gcmd.get_command(), "line": gcmd.get_commandline(),
        "params": gcmd.get_command_parameters(), "saved": saved,
        "list": list_name}, default=str).encode()
    library = library.encode()
    # Room for the line a few times over, in an error about it
    out = ffi.new("uint8_t[]", 8192 + 4 * len(call))
    count = lib.vo_box_command(call, len(call), library, len(library), out,
                               len(out))
    if count < 0:
        return {"fail": "%s is too long" % (gcmd.get_command(),)}
    return json.loads(ffi.buffer(out, count)[:])

# What the maker's data of a tag (the bytes of its struct vo_tag_decoded) calls its
# spool, and the filament library's entry it is for, whose nozzle maximum is at
# most limit (box_filament.rs). The names of the makers' numbers are in
# catalog. {"brand", "material", "kind", "name", "id"}, or None for a tag that
# has no such data
def tag_filament(decoded, layout, library, catalog, limit):
    loaded = get_lib()
    if loaded is None:
        return None
    ffi, lib = loaded
    out, data = ffi.new("uint8_t[]", 4096), ffi.from_buffer(decoded)
    count = lib.vo_box_tag_filament(
        ffi.cast("struct vo_tag_decoded *", data), layout, library, len(library), catalog, len(catalog), limit,
        out, len(out))
    return json.loads(ffi.buffer(out, count)[:]) if count > 0 else None

# What follows for the spool tags in the Box's slots from what call says
# happened (box_tags.rs)
def box_tags(call):
    loaded = get_lib()
    if loaded is None:
        raise ValueError("Klipper's vo_klippy.so can't be used")
    ffi, lib = loaded
    text = json.dumps(call).encode()
    # Twice what it can come to, in a half each
    out = ffi.new("uint8_t[]", 8192 + 4 * len(text))
    count = lib.vo_box_tags(text, len(text), out, len(out))
    if count < 0:
        raise ValueError("vo_box_tags gave %d" % (count,))
    return json.loads(ffi.buffer(out, count)[:])

# Bytes of one sample in Shake&Tune's live view datagram, '<dfff'
LIVE_SAMPLE_BYTES = 20

# Packs an array('d') of time, x, y, z, as an LIS2DW's batch gives it, into
# the live view's sample records at offset in buf, a bytearray with room for
# them. False without the library, or when it refuses.
def pack_live(samples, buf, offset):
    loaded = get_lib()
    count = len(samples) // 4
    if loaded is None or samples.typecode != 'd' \
            or len(buf) - offset < count * LIVE_SAMPLE_BYTES:
        return False
    ffi, lib = loaded
    if not count:
        return True
    try:
        out = ffi.from_buffer("uint8_t[]", buf)
        return lib.vo_bulk_pack_live(ffi.from_buffer("double[]", samples),
                                     count, out + offset) == 0
    except Exception:
        logging.exception("vo_klippy: packing the live view's samples failed")
        return False

# A resonance test's (time, accel, freq) entries, kept as one array of
# doubles. It reads as the list of tuples the test generators return, at
# about a fifth of the memory, and the sweep planner takes the array as it is.
class TestSeq:
    __slots__ = ("flat",)
    def __init__(self, flat):
        self.flat = flat
    def __len__(self):
        return len(self.flat) // 3
    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self)))]
        count = len(self)
        if index < 0:
            index += count
        if not 0 <= index < count:
            raise IndexError("test entry out of range")
        flat, i = self.flat, 3 * index
        return (flat[i], flat[i + 1], flat[i + 2])
    def __iter__(self):
        flat = self.flat
        return zip(flat[0::3], flat[1::3], flat[2::3])

# The entries SweepingVibrationsTestGenerator.gen_test makes for these
# parameters, the same doubles, made by vo_klippy.so; or None without the
# library, or for parameters it refuses.
def generate_test(freq_start, freq_end, accel_per_hz, hz_per_sec,
                  sweeping_accel, sweeping_period):
    loaded = get_lib()
    if loaded is None:
        return None
    ffi, lib = loaded
    try:
        gen = ffi.new("struct vo_sweep_gen *", {
            "freq_start": freq_start, "freq_end": freq_end,
            "accel_per_hz": accel_per_hz, "hz_per_sec": hz_per_sec,
            "sweeping_accel": sweeping_accel,
            "sweeping_period": sweeping_period})
        count = lib.vo_sweep_generate(gen, ffi.NULL, 0)
        if count < 0:
            logging.info("vo_klippy: can't make this resonance test (%d);"
                         " using the Python generator", count)
            return None
        flat = array.array('d', [0.]) * (3 * count)
        made = lib.vo_sweep_generate(
            gen, ffi.from_buffer("double[]", flat), count)
    except Exception:
        logging.exception("vo_klippy: resonance test generation failed")
        return None
    if made != count:
        return None
    return TestSeq(flat)
