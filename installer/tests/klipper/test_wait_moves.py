"""M400 and everything else that waits for the toolhead (wait_moves in klipper/klippy/toolhead.py) ends as the queued
moves do. Upstream checks every 100 ms, so each wait ended up to 100 ms late, and a home or a filament change waits
many times.

The risks these tests guard:
- a wait that ends while the toolhead still moves, so a macro cuts, probes or changes a motor current too early
- a wait that spins, which would take the time Klipper's other work needs"""
from __future__ import annotations

import unittest

from installer.tests.klipper.test_resonance_sweep_native import Machine


class WaitMovesTests(unittest.TestCase):
    def wait(self, machine):
        """Runs wait_moves. Returns how long after the queued moves' end it returned, and how often it paused."""
        pauses = machine.pauses
        machine.toolhead.wait_moves()
        return machine.reactor.now - machine.toolhead.print_time, machine.pauses - pauses

    def test_ends_within_2_ms_of_the_moves(self):
        for distance in (.1, 1., 7., 33.3, 80.):
            for speed in (5., 50., 300.):
                with self.subTest(distance=distance, speed=speed):
                    machine = Machine()
                    machine.toolhead.manual_move([100. + distance, None, None], speed)
                    late, pauses = self.wait(machine)
                    self.assertGreater(late, 0.)
                    self.assertLessEqual(late, .002)
                    duration = machine.toolhead.print_time - 100.
                    self.assertLessEqual(pauses, duration / .1 + 3)

    def test_nothing_queued_returns_at_once(self):
        machine = Machine()
        self.assertEqual(self.wait(machine)[1], 0)
        machine.toolhead.manual_move([110., None, None], 50.)
        self.wait(machine)
        self.assertEqual(self.wait(machine)[1], 0)

    def test_a_board_clock_estimate_that_runs_slow_still_ends_after_the_moves(self):
        """The boards' print time is an estimate, so a pause can end just before the moves do."""
        machine = Machine()
        machine.mcu.estimated_print_time = lambda eventtime: 100. + (eventtime - 100.) * .999
        machine.toolhead.manual_move([180., None, None], 20.)
        _, pauses = self.wait(machine)
        end = machine.toolhead.print_time
        reached = machine.mcu.estimated_print_time(machine.reactor.now)
        self.assertGreater(reached, end)
        self.assertLessEqual(reached - end, .002)
        self.assertLessEqual(pauses, (end - 100.) / .1 + 5)


if __name__ == "__main__":
    unittest.main()
