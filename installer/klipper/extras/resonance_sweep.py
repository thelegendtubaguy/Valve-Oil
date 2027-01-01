# Sweeping resonance test for Valve Oil.
#
# QIDI's resonance test (SHAPER_CALIBRATE, TEST_RESONANCES) shakes the
# toolhead back and forth about the test point and stops to reverse twice per
# cycle, where friction and belt slack can distort what the accelerometer
# measures. Valve Oil's Klipper has upstream's test, which adds a slow
# back-and-forth sweep, 400 mm/s^2 each way over a 1.2 s period, so the
# toolhead spends most of the test moving one way with the shaking on top of
# it, and wanders about 20 mm either side of the test point. This module adds:
#
# - A switch. The saved variable `vo_resonance_sweep` set to false, or a
#   command's SWEEPING_PERIOD=0, runs the test without the sweep, as QIDI's.
# - A limit. M204 and SET_VELOCITY_LIMIT clamp to printer.cfg's max_accel, and
#   a sweeping run's fastest shake with the sweep on top can need more: at
#   QIDI's accel_per_hz of 150 and 133.33 Hz, 20400 mm/s^2 against the Plus
#   5's 20000. A command that sets none of ACCEL_PER_HZ, SWEEPING_ACCEL, and
#   FREQ_END then has its acceleration per Hz lowered to the largest whole
#   number that fits, 147 on the Plus 5, and the console says so. One that
#   sets any of them is refused instead. A printer profile can set a lower
#   limit for a sweeping run, `resonance_sweep_max_accel` in `_vo_printer`.
#   QIDI's test shakes the toolhead in place at up to about 37 mm/s, but the
#   sweep carries it along at up to about 120 mm/s while it shakes, where a
#   stepper has less torque: on the Smart 5 a sweeping run at QIDI's 20000
#   mm/s^2 skipped steps, though QIDI's full test reaches the same
#   acceleration.
# - The running test's axis and frequency, for the step-loss monitor.

import logging

from . import vo_accel_capture


class TestProgress:
    """The running resonance test's axis, and the print times it starts,
    reaches each whole hertz, and ends, for the X/Y step-loss monitor's slip
    reports. Moves are planned up to 2.5 s ahead, so these come from the
    toolhead's lookahead callbacks rather than from when the test code runs."""
    def __init__(self, printer):
        self.printer = printer
        self.test = None

    def _at_queue_end(self, callback):
        # Tracking never stops a test.
        try:
            self.printer.lookup_object('toolhead') \
                .register_lookahead_callback(callback)
        except Exception:
            logging.exception("vo_resonance_sweep: test progress")

    @staticmethod
    def _axis_name(axis):
        """x, y, or z for a test along one axis, else None."""
        for name, part in zip('xyz', axis.get_dir()):
            if abs(part) > 0.999999:
                return name
        return None

    def begin(self, axis):
        name = self._axis_name(axis)
        test = {'axis': name, 'start': None, 'end': None, 'marks': []}
        self.test = test
        self._at_queue_end(lambda pt: test.__setitem__('start', pt))

    def mark(self, freq):
        test = self.test
        if test is not None and test['end'] is None:
            self._at_queue_end(lambda pt: test['marks'].append((pt, freq)))

    def finish(self):
        test = self.test
        if test is not None:
            self._at_queue_end(lambda pt: test.__setitem__('end', pt))

    def track(self, executor):
        """Record each test EXECUTOR, Klipper's resonance test's, runs."""
        run_test = executor.run_test

        def tracked_run_test(test_seq, axis, gcmd):
            self.begin(axis)
            try:
                run_test(test_seq, axis, gcmd)
            finally:
                self.finish()
        executor.run_test = tracked_run_test
        executor.on_frequency = self.mark

    def during(self, start, end):
        """(axis, low_hz, high_hz) for the test running at some time between
        two print times, with the frequencies None where the test doesn't
        report them; None if no test ran then."""
        test = self.test
        if test is None or test['start'] is None or end < test['start'] \
                or (test['end'] is not None and start > test['end']):
            return None
        marks = test['marks']
        if not marks:
            return test['axis'], None, None
        def freq_at(print_time):
            for mark_time, freq in marks:
                if mark_time >= print_time:
                    return freq
            return marks[-1][1]
        return (test['axis'], freq_at(max(start, test['start'])),
                freq_at(end))


class ResonanceSweep:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.progress = TestProgress(self.printer)
        self.printer.register_event_handler("klippy:connect", self._connect)

    def _connect(self):
        tester = self.printer.lookup_object('resonance_tester', None)
        if tester is None:
            logging.info("vo_resonance_sweep: no [resonance_tester]")
            return
        self.generator = tester.generator
        self.prepare_test = self.generator.prepare_test
        self.generator.prepare_test = self._prepare_test
        self.progress.track(tester.executor)

    def _prepare_test(self, gcmd, is_z):
        vo_accel_capture.require_homed(self.printer, gcmd)
        self.prepare_test(gcmd, is_z)
        generator = self.generator
        if (gcmd.get("SWEEPING_PERIOD", None) is None
                and not vo_accel_capture.sweep_enabled(self.printer)):
            generator.test_sweeping_period = 0.
        vibrations = generator.vibration_generator
        if generator.test_sweeping_period:
            if not is_z:
                vibrations.test_accel_per_hz = \
                    vo_accel_capture.fit_accel_per_hz(
                        self.printer, gcmd, vibrations.test_accel_per_hz,
                        vibrations.freq_end, generator.test_sweeping_accel)
            gcmd.respond_info(
                "Resonance test with sweeping: ACCEL_PER_HZ=%g"
                " SWEEPING_PERIOD=%g SWEEPING_ACCEL=%g"
                % (vibrations.test_accel_per_hz,
                   generator.test_sweeping_period,
                   generator.test_sweeping_accel))
        else:
            gcmd.respond_info(
                "Resonance test without sweeping: ACCEL_PER_HZ=%g"
                % (vibrations.test_accel_per_hz,))

    def get_status(self, eventtime):
        # Klipper lists only objects with a status, and Valve Oil UI
        # shows the setting only when this module is listed.
        return {}


def load_config(config):
    return ResonanceSweep(config)
