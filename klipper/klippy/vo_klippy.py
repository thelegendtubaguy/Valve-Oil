# Valve Oil: loads vo_klippy.so, Valve Oil's Rust library for the toolhead
# load cell (extras/probe_air.py), the touches of a Z home (vo_z_home.py), a
# QIDI Box's temperature sensor (extras/aht20_f.py) and Klippy's busiest
# paths, such as decoding accelerometer data off the serial thread and making
# and planning the resonance test's moves.
# The busiest paths have Python ones for a Klippy without the library, as
# QIDI's own Klipper runs. The Box's sensor has none, so a Box doesn't heat
# then. The load cell has none, so Klippy doesn't start then on a printer
# whose probe it is.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import array, logging, os
import chelper

LIB_NAME = "vo_klippy.so"
# A host build for tests, in place of chelper/vo_klippy.so
LIB_ENV = "VO_KLIPPY_LIB"

SYMBOLS = ("vo_bulk_ring_bytes", "vo_bulk_ring_init", "vo_bulk_ring_sink",
           "vo_bulk_ring_clear", "vo_bulk_ring_pending",
           "vo_bulk_ring_dropped", "vo_bulk_decode", "vo_bulk_pack_live",
           "vo_aht20_bytes", "vo_aht20_init", "vo_aht20_sink",
           "vo_aht20_step",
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
           "vo_lc_touch", "vo_lc_message", "vo_zh_next")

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
