"""PID_CALIBRATE in Valve Oil's Klipper: its progress, its stop, and a heater that runs on the result without a restart.

The bed here is a plate that a heater warms, the air cools, and a sensor trails."""
from __future__ import annotations

import types
import unittest

from installer.tests.helpers import load_source
from installer.tests.klipper.test_heaters import KLIPPY, Printer, heaters
from installer.tests.klipper_fakes import CommandError

pid_calibrate = load_source("vo_test_pid_extras.pid_calibrate", KLIPPY / "extras/pid_calibrate.py", stand_ins={
    "vo_test_pid_extras": types.SimpleNamespace(heaters=heaters),
    "vo_test_pid_extras.heaters": heaters})


class Bed(Printer):
    """A stock printer's bed, and PID_CALIBRATE as Klipper loads it."""

    HEATING, COOLING, TRAIL = .6, .004, .15  # °C/s at full power, per °C over the air and s, and per s

    def __init__(self):
        super().__init__("heater_bed")
        self.plate = self.sensed = 25.
        self.saved, self.endpoints, self.commands = {}, {}, {}
        self.objects["configfile"].set = lambda section, option, value: self.saved.__setitem__(option, value)
        self.objects["webhooks"] = types.SimpleNamespace(register_endpoint=self.endpoints.__setitem__)
        self.objects["toolhead"].get_last_move_time = lambda: 0.
        self.objects["gcode"].register_mux_command = (
            lambda name, key, value, function, desc=None: self.commands.__setitem__((name, value), function))
        self.epoch = 0
        self.pheaters.abort_waits = self.abort
        self.pheaters.get_all_heaters = lambda: ["heater_bed"]
        self.pheaters.set_temperature = self.heat
        self.while_heating = lambda: None
        self.status = []
        handlers = {}
        self.register_event_handler = handlers.__setitem__
        self.pid = pid_calibrate.load_config(types.SimpleNamespace(get_printer=lambda: self))
        handlers["klippy:connect"]()

    def abort(self):
        self.epoch += 1

    def tick(self):
        duty = self.heater.last_pwm_value
        for _ in range(3):
            self.plate += (duty * self.HEATING - (self.plate - 25.) * self.COOLING) * .1
            self.sensed += (self.plate - self.sensed) * self.TRAIL * .1
        self.read(self.sensed)
        return self.sensed

    def heat(self, heater, temp, wait=False):
        """Klipper's wait, which a stop ends."""
        heater.set_temp(temp)
        epoch = self.epoch
        while heater.check_busy(0.) and self.epoch == epoch:
            self.tick()
            self.status.append(self.pid.get_status(0.))
            self.while_heating()

    def calibrate(self, target=60.):
        command = types.SimpleNamespace(get=lambda name: "heater_bed", get_float=lambda name: target,
                                        get_int=lambda name, default: default, error=CommandError,
                                        respond_info=self.console.append)
        self.commands["PID_CALIBRATE", "heater_bed"](command)


class PidCalibrateTests(unittest.TestCase):
    def test_the_heater_runs_on_the_result_without_a_restart(self) -> None:
        bed = Bed()
        stock = bed.heater.control
        bed.calibrate()
        control = bed.heater.control
        self.assertIsInstance(control, heaters.ControlPID)
        self.assertIsNot(control, stock)
        self.assertEqual(bed.saved["control"], "pid")
        for option, gain in (("pid_Kp", control.Kp), ("pid_Ki", control.Ki), ("pid_Kd", control.Kd)):
            self.assertAlmostEqual(float(bed.saved[option]), gain * heaters.PID_PARAM_BASE, delta=.001)
        self.assertEqual(bed.heater.target_temp, 0.)
        bed.heater.set_temp(60.)
        for _ in range(3000):
            bed.tick()
        self.assertLess(max(abs(bed.tick() - 60.) for _ in range(600)), 1.)

    def test_its_status_says_what_it_heats_and_how_far_it_is(self) -> None:
        bed = Bed()
        self.assertEqual(bed.pid.get_status(0.), {"heater": None, "progress": 0.})
        bed.calibrate()
        progress = [status["progress"] for status in bed.status]
        self.assertEqual({status["heater"] for status in bed.status}, {"heater_bed"})
        self.assertEqual(progress, sorted(progress))
        self.assertGreater(progress[-1], .9)
        self.assertEqual(bed.pid.get_status(0.), {"heater": None, "progress": 0.})

    def test_a_stop_turns_the_heater_off_and_keeps_its_control(self) -> None:
        bed = Bed()
        stock = bed.heater.control
        bed.while_heating = lambda: len(bed.status) == 200 and bed.endpoints["pid_calibrate/stop"](None)
        with self.assertRaisesRegex(CommandError, "PID_CALIBRATE stopped"):
            bed.calibrate()
        self.assertEqual((len(bed.status), bed.saved, bed.heater.target_temp), (200, {}, 0.))
        self.assertIs(bed.heater.control, stock)
        self.assertIsNone(bed.pid.get_status(0.)["heater"])

    def test_a_stop_without_a_calibration_leaves_other_waits_alone(self) -> None:
        bed = Bed()
        bed.endpoints["pid_calibrate/stop"](None)
        self.assertEqual(bed.epoch, 0)


if __name__ == "__main__":
    unittest.main()
