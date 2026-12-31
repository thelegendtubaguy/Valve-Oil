"""Valve Oil's Klipper shapes a CoreXY stepper's position with a version of its own (kin_shaper.c), which leaves out work
the general one throws away. It gives exactly the general one's positions, so the same steps, with both axes shaped, one,
or none. step_trace.py compares whole prints. This builds the C with the host's compiler."""
from __future__ import annotations

import ctypes
import math
import random
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from installer.tests.helpers import FIXTURES_ROOT, REPO_ROOT

CHELPER = REPO_ROOT / "klipper/klippy/chelper"
HARNESS = FIXTURES_ROOT / "corexy_shaper/harness.c"
CC = shutil.which("cc") or shutil.which("gcc")
SAMPLES = 41
# Pulse sizes and times, as shaper_defs.py gives them for 57.6 Hz MZV and 47.8 Hz ZV
MZV = ([.2929, .4142, .2929], [0., .0065, .013])
ZV = ([.5391, .4609], [0., .01047])
NONE = ([], [])


def moves(count: int) -> list:
    """Short moves in random directions, joined end to end, with speeds that rise and fall."""
    rng = random.Random(7)
    x, y, out = 150., 150., []
    for i in range(count):
        angle, duration = rng.uniform(0, 2 * math.pi), rng.uniform(.001, .03)
        speed, accel = rng.uniform(20, 300), rng.uniform(-600, 9000)
        dx, dy = math.cos(angle), math.sin(angle)
        out.append((duration, x, y, dx, dy, speed, accel))
        distance = (speed + .5 * accel * duration) * duration
        x, y = x + dx * distance, y + dy * distance
    return out


@unittest.skipUnless(CC, "needs a C compiler")
class CoreXYShaperTest(unittest.TestCase):
    def test_the_corexy_version_gives_the_general_ones_positions(self) -> None:
        plan = moves(60)
        doubles = lambda values: (ctypes.c_double * max(1, len(values)))(*values)
        rows = (ctypes.c_double * 7 * len(plan))(*plan)
        seen = {}
        with tempfile.TemporaryDirectory() as tmp:
            library = Path(tmp) / "harness.so"
            # -O2 lets the compiler fuse a multiply and an add where the processor can, as in the printers' library.
            subprocess.run([CC, "-O2", "-shared", "-fPIC", "-w", "-I", str(CHELPER), "-o", str(library), str(HARNESS),
                            "-lm"], check=True, capture_output=True, text=True)
            positions = ctypes.CDLL(str(library)).harness_positions
            for name, x, y in (("both", MZV, ZV), ("x", MZV, NONE), ("y", NONE, ZV), ("none", NONE, NONE)):
                for motor in (b"+", b"-"):
                    with self.subTest(shaped=name, motor=motor):
                        corexy, general = doubles([0.] * len(plan) * SAMPLES), doubles([0.] * len(plan) * SAMPLES)
                        count = positions(ctypes.c_char(motor), len(x[0]), doubles(x[0]), doubles(x[1]), len(y[0]),
                                          doubles(y[0]), doubles(y[1]), rows, len(plan), SAMPLES, corexy, general)
                        self.assertGreater(count, 1000)
                        self.assertEqual(corexy[:count], general[:count])
                        seen[name, motor] = corexy[:count]
        # Each case is another motion, so none compared the same thing twice.
        self.assertEqual(len({tuple(values) for values in seen.values()}), 8)


if __name__ == "__main__":
    unittest.main()
