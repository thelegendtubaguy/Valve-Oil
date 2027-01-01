# Tools for reading bulk sensor data from the mcu
#
# Copyright (C) 2020-2023  Kevin O'Connor <kevin@koconnor.net>
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging, threading, struct, array
import chelper, vo_klippy

# This "bulk sensor" module facilitates the processing of sensor chip
# measurements that do not require the host to respond with low
# latency.  This module helps collect these measurements into batches
# that are then processed periodically by the host code (as specified
# by BatchBulkHelper.batch_interval).  It supports the collection of
# thousands of sensor measurements per second.
#
# Processing measurements in batches reduces load on the mcu, reduces
# bandwidth to/from the mcu, and reduces load on the host.  It also
# makes it easier to export the raw measurements via the webhooks
# system (aka API Server).

BATCH_INTERVAL = 0.500

# Helper to process accumulated messages in periodic batches
class BatchBulkHelper:
    def __init__(self, printer, batch_cb, start_cb=None, stop_cb=None,
                 batch_interval=BATCH_INTERVAL):
        self.printer = printer
        self.batch_cb = batch_cb
        if start_cb is None:
            start_cb = (lambda: None)
        self.start_cb = start_cb
        if stop_cb is None:
            stop_cb = (lambda: None)
        self.stop_cb = stop_cb
        self.is_started = False
        self.batch_interval = batch_interval
        self.batch_timer = None
        self.client_cbs = []
        self.webhooks_start_resp = {}
    # Periodic batch processing
    def _start(self):
        if self.is_started:
            return
        self.is_started = True
        try:
            self.start_cb()
        except self.printer.command_error as e:
            logging.exception("BatchBulkHelper start callback error")
            self.is_started = False
            del self.client_cbs[:]
            raise
        reactor = self.printer.get_reactor()
        systime = reactor.monotonic()
        waketime = systime + self.batch_interval
        self.batch_timer = reactor.register_timer(self._proc_batch, waketime)
    def _stop(self):
        del self.client_cbs[:]
        self.printer.get_reactor().unregister_timer(self.batch_timer)
        self.batch_timer = None
        if not self.is_started:
            return
        try:
            self.stop_cb()
        except self.printer.command_error as e:
            logging.exception("BatchBulkHelper stop callback error")
            del self.client_cbs[:]
        self.is_started = False
        if self.client_cbs:
            # New client started while in process of stopping
            self._start()
    def _proc_batch(self, eventtime):
        try:
            msg = self.batch_cb(eventtime)
        except self.printer.command_error as e:
            logging.exception("BatchBulkHelper batch callback error")
            self._stop()
            return self.printer.get_reactor().NEVER
        if not msg:
            return eventtime + self.batch_interval
        for client_cb in list(self.client_cbs):
            res = client_cb(msg)
            if not res:
                # This client no longer needs updates - unregister it
                self.client_cbs.remove(client_cb)
                if not self.client_cbs:
                    self._stop()
                    return self.printer.get_reactor().NEVER
        return eventtime + self.batch_interval
    # Client registration
    def add_client(self, client_cb):
        self.client_cbs.append(client_cb)
        self._start()
    # Webhooks registration
    def _add_api_client(self, web_request):
        whbatch = BatchWebhooksClient(web_request)
        self.add_client(whbatch.handle_batch)
        web_request.send(self.webhooks_start_resp)
    def add_mux_endpoint(self, path, key, value, webhooks_start_resp):
        self.webhooks_start_resp = webhooks_start_resp
        wh = self.printer.lookup_object('webhooks')
        wh.register_mux_endpoint(path, key, value, self._add_api_client)

# A webhooks wrapper for use by BatchBulkHelper
class BatchWebhooksClient:
    def __init__(self, web_request):
        self.cconn = web_request.get_client_connection()
        self.template = web_request.get_dict('response_template', {})
    def handle_batch(self, msg):
        if self.cconn.is_closed():
            return False
        if isinstance(msg, NativeBatch):
            # Valve Oil: JSON can't carry the array, so API clients get the
            # batch as stock Klipper sends it.
            msg = msg.stock()
        tmp = dict(self.template)
        tmp['params'] = msg
        self.cconn.send(tmp)
        return True

# Valve Oil: a batch decoded by vo_klippy.so. 'samples' holds its samples as
# an array('d') of time, x, y, z, for clients that take them whole. 'data',
# the list of (time, x, y, z) tuples every other client reads, is made the
# first time one reads it.
class NativeBatch(dict):
    __slots__ = ()
    def __missing__(self, key):
        if key != 'data':
            raise KeyError(key)
        data = self['data'] = list(struct.iter_unpack('dddd',
                                                      self['samples']))
        return data
    def __contains__(self, key):
        return key == 'data' or dict.__contains__(self, key)
    def get(self, key, default=None):
        try:
            return self[key]
        except KeyError:
            return default
    def stock(self):
        msg = {key: value for key, value in self.items() if key != 'samples'}
        msg['data'] = self['data']
        return msg

SENSOR_BULK_FMT = "sensor_bulk_data oid=%c sequence=%hu data=%*s"

# Helper class to store incoming messages in a queue
class BulkDataQueue:
    def __init__(self, mcu, msg_fmt=SENSOR_BULK_FMT, oid=None):
        # Measurement storage (accessed from background thread)
        self.lock = threading.Lock()
        self.raw_samples = []
        # Register callback with mcu
        if ' ' not in msg_fmt:
            # Pre-0.14 callers (QIDI's compiled load cell modules) pass a
            # response name, not its format
            mcu.register_response(self._handle_data, msg_fmt, oid)
            return
        mcu.register_serial_response(self._handle_data, msg_fmt, oid)
    def _handle_data(self, params):
        with self.lock:
            self.raw_samples.append(params)
    def pull_queue(self):
        with self.lock:
            raw_samples = self.raw_samples
            self.raw_samples = []
        return raw_samples
    def clear_queue(self):
        self.pull_queue()


######################################################################
# Clock synchronization
######################################################################

# It is common for sensors to produce measurements at a fixed
# frequency.  If the mcu can reliably obtain all of these
# measurements, then the code here can calculate a precision timestamp
# for them.  That is, it can determine the actual sensor measurement
# frequency, the time of the first measurement, and thus a precise
# time for all measurements.
#
# This system works by having the mcu periodically report a precision
# timestamp along with the total number of measurements the sensor has
# taken as of that time.  In brief, knowing the total number of
# measurements taken over an extended period provides an accurate
# estimate of measurement frequency, which can then also be utilized
# to determine the time of the first measurement.

# Helper class for chip clock synchronization via linear regression
class ClockSyncRegression:
    def __init__(self, mcu, chip_clock_smooth, decay = 1. / 20.):
        self.mcu = mcu
        self.chip_clock_smooth = chip_clock_smooth
        self.decay = decay
        self.last_chip_clock = self.last_exp_mcu_clock = 0.
        self.mcu_clock_avg = self.mcu_clock_variance = 0.
        self.chip_clock_avg = self.chip_clock_covariance = 0.
    def reset(self, mcu_clock, chip_clock):
        self.mcu_clock_avg = self.last_mcu_clock = mcu_clock
        self.chip_clock_avg = chip_clock
        self.mcu_clock_variance = self.chip_clock_covariance = 0.
        self.last_chip_clock = self.last_exp_mcu_clock = 0.
    def update(self, mcu_clock, chip_clock):
        # Update linear regression
        decay = self.decay
        diff_mcu_clock = mcu_clock - self.mcu_clock_avg
        self.mcu_clock_avg += decay * diff_mcu_clock
        self.mcu_clock_variance = (1. - decay) * (
            self.mcu_clock_variance + diff_mcu_clock**2 * decay)
        diff_chip_clock = chip_clock - self.chip_clock_avg
        self.chip_clock_avg += decay * diff_chip_clock
        self.chip_clock_covariance = (1. - decay) * (
            self.chip_clock_covariance + diff_mcu_clock*diff_chip_clock*decay)
    def set_last_chip_clock(self, chip_clock):
        base_mcu, base_chip, inv_cfreq = self.get_clock_translation()
        self.last_chip_clock = chip_clock
        self.last_exp_mcu_clock = base_mcu + (chip_clock-base_chip) * inv_cfreq
    def get_clock_translation(self):
        inv_chip_freq = self.mcu_clock_variance / self.chip_clock_covariance
        if not self.last_chip_clock:
            return self.mcu_clock_avg, self.chip_clock_avg, inv_chip_freq
        # Find mcu clock associated with future chip_clock
        s_chip_clock = self.last_chip_clock + self.chip_clock_smooth
        scdiff = s_chip_clock - self.chip_clock_avg
        s_mcu_clock = self.mcu_clock_avg + scdiff * inv_chip_freq
        # Calculate frequency to converge at future point
        mdiff = s_mcu_clock - self.last_exp_mcu_clock
        s_inv_chip_freq = mdiff / self.chip_clock_smooth
        return self.last_exp_mcu_clock, self.last_chip_clock, s_inv_chip_freq
    def get_time_translation(self):
        base_mcu, base_chip, inv_cfreq = self.get_clock_translation()
        clock_to_print_time = self.mcu.clock_to_print_time
        base_time = clock_to_print_time(base_mcu)
        inv_freq = clock_to_print_time(base_mcu + inv_cfreq) - base_time
        return base_time, base_chip, inv_freq

MAX_BULK_MSG_SIZE = 51

# Read sensor_bulk_data and calculate timestamps for devices that take
# samples at a fixed frequency (and produce fixed data size samples).
class FixedFreqReader:
    def __init__(self, mcu, chip_clock_smooth, unpack_fmt):
        self.mcu = mcu
        self.clock_sync = ClockSyncRegression(mcu, chip_clock_smooth)
        unpack = struct.Struct(unpack_fmt)
        self.unpack_from = unpack.unpack_from
        self.bytes_per_sample = unpack.size
        self.samples_per_block = MAX_BULK_MSG_SIZE // self.bytes_per_sample
        self.last_sequence = self.max_query_duration = 0
        self.last_overflows = 0
        self.bulk_queue = self.oid = self.query_status_cmd = None
        # Valve Oil: native mode (see NativeBulkRing)
        self.unpack_fmt = unpack_fmt
        self.native = None
    def setup_query_command(self, msgformat, oid, cq):
        # Lookup sensor query command (that responds with sensor_bulk_status)
        self.oid = oid
        self.query_status_cmd = self.mcu.lookup_query_command(
            msgformat, "sensor_bulk_status oid=%c clock=%u query_ticks=%u"
            " next_sequence=%hu buffered=%u possible_overflows=%hu",
            oid=oid, cq=cq)
        # Valve Oil: vo_klippy.so takes the sensor_bulk_data messages on the
        # serial thread when it can, and they never reach Python
        if self.unpack_fmt == NATIVE_UNPACK_FMT:
            self.native = NativeBulkRing.create(self.mcu, oid)
            if self.native is not None:
                return
        # Read sensor_bulk_data messages and store in a queue
        self.bulk_queue = BulkDataQueue(self.mcu, oid=oid)
    # Valve Oil: whether pull_samples_native() can be used
    def is_native(self):
        return self.native is not None
    def get_last_overflows(self):
        # Valve Oil: messages the ring dropped, for want of room or as
        # malformed, are lost samples as the chip's own overflows are, so
        # clients that warn about overflows warn about them too
        if self.native is not None:
            return self.last_overflows + self.native.dropped
        return self.last_overflows
    def _clear_duration_filter(self):
        self.max_query_duration = 1 << 31
    def note_start(self):
        self.last_sequence = 0
        self.last_overflows = 0
        # Clear local queue (clear any stale samples from previous session)
        if self.native is not None:
            self.native.clear()
        else:
            self.bulk_queue.clear_queue()
        # Set initial clock
        self._clear_duration_filter()
        self._update_clock(is_reset=True)
        self._clear_duration_filter()
    def note_end(self):
        # Clear local queue (free no longer needed memory)
        if self.native is not None:
            self.native.clear()
        else:
            self.bulk_queue.clear_queue()
    def _update_clock(self, is_reset=False):
        params = self.query_status_cmd.send([self.oid])
        mcu_clock = self.mcu.clock32_to_clock64(params['clock'])
        seq_diff = (params['next_sequence'] - self.last_sequence) & 0xffff
        self.last_sequence += seq_diff
        buffered = params['buffered']
        po_diff = (params['possible_overflows'] - self.last_overflows) & 0xffff
        self.last_overflows += po_diff
        duration = params['query_ticks']
        if duration > self.max_query_duration:
            # Skip measurement as a high query time could skew clock tracking
            self.max_query_duration = max(2 * self.max_query_duration,
                                          self.mcu.seconds_to_clock(.000005))
            return
        self.max_query_duration = 2 * duration
        msg_count = (self.last_sequence * self.samples_per_block
                     + buffered // self.bytes_per_sample)
        # The "chip clock" is the message counter plus .5 for average
        # inaccuracy of query responses and plus .5 for assumed offset
        # of hardware processing time.
        chip_clock = msg_count + 1
        avg_mcu_clock = mcu_clock + duration // 2
        if is_reset:
            self.clock_sync.reset(avg_mcu_clock, chip_clock)
        else:
            self.clock_sync.update(avg_mcu_clock, chip_clock)
    # Convert sensor_bulk_data responses into list of samples
    def pull_samples(self):
        # Valve Oil: the same samples, decoded by vo_klippy.so
        if self.native is not None:
            samples = self.pull_samples_native(IDENTITY_AXES_MAP, False)
            return [(t, int(x), int(y), int(z))
                    for t, x, y, z in struct.iter_unpack("dddd", samples)]
        # Query MCU for sample timing and update clock synchronization
        self._update_clock()
        # Pull sensor_bulk_data messages from local queue
        raw_samples = self.bulk_queue.pull_queue()
        if not raw_samples:
            return []
        # Load variables to optimize inner loop below
        last_sequence = self.last_sequence
        time_base, chip_base, inv_freq = self.clock_sync.get_time_translation()
        unpack_from = self.unpack_from
        bytes_per_sample = self.bytes_per_sample
        samples_per_block = self.samples_per_block
        # Process every message in raw_samples
        count = seq = 0
        samples = [None] * (len(raw_samples) * samples_per_block)
        for params in raw_samples:
            seq_diff = (params['sequence'] - last_sequence) & 0xffff
            seq_diff -= (seq_diff & 0x8000) << 1
            seq = last_sequence + seq_diff
            msg_cdiff = seq * samples_per_block - chip_base
            data = params['data']
            for i in range(len(data) // bytes_per_sample):
                ptime = time_base + (msg_cdiff + i) * inv_freq
                udata = unpack_from(data, i * bytes_per_sample)
                samples[count] = (ptime,) + udata
                count += 1
        self.clock_sync.set_last_chip_clock(seq * samples_per_block + i)
        del samples[count:]
        return samples

    # Valve Oil: native mode's pull_samples(). Returns an array('d') of
    # time, x, y, z for each sample, with each axis taken and scaled as
    # axes_map gives it (a chip's (index, scale) per axis) and, with
    # round6, everything rounded as round(v, 6) rounds it.
    def pull_samples_native(self, axes_map, round6=True):
        self._update_clock()
        native = self.native
        pending = native.pending()
        native.note_drops()
        if not pending:
            return array.array("d")
        time_base, chip_base, inv_freq = self.clock_sync.get_time_translation()
        samples, last_chip_clock = native.decode(
            pending, self.last_sequence, self.samples_per_block,
            self.bytes_per_sample, time_base, chip_base, inv_freq,
            axes_map, round6)
        if last_chip_clock is not None:
            self.clock_sync.set_last_chip_clock(last_chip_clock)
        return samples


######################################################################
# Valve Oil: sensor_bulk_data decoded by vo_klippy.so
######################################################################

# In Python, the serial thread wakes and parses each sensor_bulk_data
# message (about 200 a second from an LIS2DW at 1600 Hz), and then
# pull_samples() unpacks each sample. On the Max 4 that took about 0.2 of a
# core while an accelerometer streamed, all of it holding the GIL. Here the
# serial thread hands those messages to vo_klippy.so's ring without waking
# Python, and one call a batch decodes them.

NATIVE_UNPACK_FMT = "<hhh"
# Room for about 20 s of an LIS2DW at 1600 Hz (200 messages a second)
NATIVE_RING_SLOTS = 4096
IDENTITY_AXES_MAP = ((0, 1.), (1, 1.), (2, 1.))
# Memory whose fastsink was never freed, kept for the life of the process
UNFREED_RINGS = []

# A board's message handed on the serial thread to a function of
# vo_klippy.so, with memory that function keeps it in (chelper's "fastsink")
class SerialSink:
    # The serialqueue and the message block's bytes after its header, the
    # message's id and the oid, or None when the board's messages can't be
    # handed over
    @staticmethod
    def find(mcu, oid, msgformat):
        serial = mcu._serial
        sq = serial.get_serialqueue()
        if sq is None:
            return None
        if not hasattr(chelper.get_ffi()[1], "serialqueue_add_fastsink"):
            logging.info("bulk_sensor: c_helper.so has no fastsink;"
                         " using the Python path")
            return None
        resp = serial.get_msgparser().lookup_command(msgformat)
        prefix = list(resp.msgid_bytes)
        resp.name_to_type['oid'].encode(prefix, oid)
        return sq, prefix
    def __init__(self, mcu, sq, prefix, ffi, sink, memory):
        # The callback and its memory cross from vo_klippy's FFI to
        # chelper's as addresses. Every object they point into stays
        # referenced here until free() has unregistered them.
        self.memory = memory
        ffi_main, self.ffi_lib = chelper.get_ffi()
        self.sink = ffi_main.cast("fastsink_cb", int(ffi.cast(
            "uintptr_t", sink)))
        self.ctx = ffi_main.cast("void *", int(ffi.cast("uintptr_t",
                                                        memory)))
        self.prefix = ffi_main.new("uint8_t[]", bytes(prefix))
        # The mcu's own klippy:disconnect handler, registered first, has
        # already stopped the serial thread when this one runs. Holding the
        # serialqueue keeps it from being freed before free().
        self.fastsink = None
        mcu.get_printer().register_event_handler("klippy:disconnect",
                                                 self.free)
        self.sq = sq
        self.fastsink = self.ffi_lib.serialqueue_add_fastsink(
            sq, self.prefix, len(prefix), self.sink, self.ctx)
        if self.fastsink == ffi_main.NULL:
            self.fastsink = self.sq = None
            raise ValueError("serialqueue_add_fastsink failed")
    def free(self):
        if self.fastsink is None:
            return
        self.ffi_lib.serialqueue_free_fastsink(self.sq, self.fastsink)
        self.fastsink = self.sq = None
    def __del__(self):
        # When an earlier klippy:disconnect handler fails, free() never
        # runs, and the serial thread may still write to the memory after a
        # restart drops this object
        if getattr(self, "fastsink", None) is not None:
            UNFREED_RINGS.append(self.memory)

class NativeBulkRing(SerialSink):
    def __init__(self, mcu, oid, sq, prefix):
        self.mcu = mcu
        self.oid = oid
        self.ffi, self.lib = ffi, lib = vo_klippy.get_lib()
        nbytes = lib.vo_bulk_ring_bytes(NATIVE_RING_SLOTS)
        # uint64_t for 8-byte alignment
        self.ring = ffi.new("uint64_t[]", (nbytes + 7) // 8)
        res = lib.vo_bulk_ring_init(self.ring, nbytes, NATIVE_RING_SLOTS,
                                    len(prefix))
        if res != 0:
            raise ValueError("vo_bulk_ring_init returned %d" % (res,))
        self.args = ffi.new("struct vo_bulk_decode_args *")
        self.result = ffi.new("struct vo_bulk_decode_result *")
        self.out = None
        self.out_samples = 0
        self.dropped = 0
        self.dropped_base = lib.vo_bulk_ring_dropped(self.ring)
        SerialSink.__init__(self, mcu, sq, prefix, ffi, lib.vo_bulk_ring_sink,
                            self.ring)
    # A NativeBulkRing for the sensor's sensor_bulk_data, or None when
    # the Python path has to read them
    @classmethod
    def create(cls, mcu, oid):
        if vo_klippy.get_lib() is None:
            return None
        try:
            source = cls.find(mcu, oid, SENSOR_BULK_FMT)
            if source is None:
                return None
            native = cls(mcu, oid, *source)
        except Exception:
            logging.exception("bulk_sensor: can't decode mcu '%s' oid %d"
                              " natively; using the Python path",
                              mcu.get_name(), oid)
            return None
        logging.info("bulk_sensor: mcu '%s' oid %d decoded by vo_klippy",
                     mcu.get_name(), oid)
        return native
    def clear(self):
        self.lib.vo_bulk_ring_clear(self.ring)
        self.dropped = 0
        self.dropped_base = self.lib.vo_bulk_ring_dropped(self.ring)
    def pending(self):
        return self.lib.vo_bulk_ring_pending(self.ring)
    def note_drops(self):
        dropped = self.lib.vo_bulk_ring_dropped(self.ring) - self.dropped_base
        if dropped > self.dropped:
            logging.warning("bulk_sensor: mcu '%s' oid %d: %d messages"
                            " dropped because the ring was full or they"
                            " were malformed",
                            self.mcu.get_name(), self.oid,
                            dropped - self.dropped)
            self.dropped = dropped
    # Decodes up to pending messages. Returns the samples and the last
    # sample's chip clock, None when nothing was decoded.
    def decode(self, pending, last_sequence, samples_per_block,
               bytes_per_sample, time_base, chip_base, inv_freq,
               axes_map, round6):
        ffi, lib = self.ffi, self.lib
        want = pending * samples_per_block
        if want > self.out_samples:
            self.out_samples = max(want, 2 * self.out_samples)
            self.out = ffi.new("double[]", 4 * self.out_samples)
        a = self.args
        a.last_sequence = last_sequence
        a.samples_per_block = samples_per_block
        a.bytes_per_sample = bytes_per_sample
        a.time_base = time_base
        a.chip_base = chip_base
        a.inv_freq = inv_freq
        for i, (index, scale) in enumerate(axes_map):
            a.axis_index[i] = index
            a.axis_scale[i] = scale
        a.round6 = 1 if round6 else 0
        r = self.result
        res = lib.vo_bulk_decode(self.ring, a, self.out, self.out_samples, r)
        samples = array.array("d")
        if res < 0:
            logging.error("bulk_sensor: mcu '%s' oid %d: vo_bulk_decode"
                          " returned %d; dropping its messages",
                          self.mcu.get_name(), self.oid, res)
            lib.vo_bulk_ring_clear(self.ring)
            return samples, None
        if not r.frames:
            return samples, None
        samples.frombytes(ffi.buffer(self.out, 32 * r.samples))
        return samples, r.last_chip_clock
