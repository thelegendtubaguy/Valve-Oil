"""`vo-services pressure-curve` works out a filament's pressure curve from what vo_pressure_curve recorded at the waste
chute (openspec/specs/tuning, "A filament is measured at the waste chute"). The recordings here are those of a simulated
hot end whose curve is known, with the module's own moves."""
from __future__ import annotations

import json
import math

from installer.tests.interface.harness import Printer, Service, for_each_implementation
from installer.tests.klipper.test_pressure_curve_recording import module

RECORDING = "/home/qidi/printer_data/logs/pressure-curve/last.jsonl"
AREA = math.pi * .875 ** 2


def recording(*, power: float = .62, force: float = 100000., stored: float = 1.3e-6, side: int = -1, passes: int = 2,
              flows: tuple[float, ...] = module.FLOWS, start: float = 1000., rest: float = -900000.) -> list[str]:
    """What the module writes while a hot end that stores STORED mm of filament for each count of force, and presses
    FORCE counts at 1 mm/s and more by POWER, extrudes the module's blocks. SIDE is the way the load cell counts."""
    clock, moves, marks = start + 1., [], []
    for _ in range(passes):
        for flow in flows:
            block, speed, leg = module.block_moves(flow, AREA)
            marks.append((clock, {"PHASE": "steps", "V": speed, "LEG": leg}))
            for length, at in block:
                moves.append([clock, length / at, at, 0.])
                clock += length / at
            marks.append((clock, {"PHASE": "between"}))
            clock += .5
    lines = [{"extruder": {"data": moves[i:i + 50]}} for i in range(0, len(moves), 50)]
    pressed, step, counts, index = 0., 1 / 1250, [], 0
    for tick in range(int((clock - start) / step)):
        now = start + tick * step
        while index < len(moves) - 1 and moves[index][0] + moves[index][1] < now:
            index += 1
        begins, length, speed, _ = moves[index]
        asked = speed if begins <= now <= begins + length else 0.
        counts.append(round(rest + side * pressed))
        # In eighths, as a slow flow's force changes much faster than the readings come
        for _ in range(8):
            pressed = max(0., pressed + (asked - (pressed / force) ** (1. / power)) / stored * step / 8)
    lines += [{"force": [start + first * step + .00333, step, list(range(len(counts[first:first + 128]))),
                         counts[first:first + 128]]} for first in range(0, len(counts), 128)]
    lines += [{"mark": values, "time": when} for when, values in marks]
    return [json.dumps(line, separators=(",", ":")) for line in lines]


class PressureCurve:
    implementation = None

    def setUp(self) -> None:
        self.printer = Printer()
        self.addCleanup(self.printer.remove)

    def work_out(self, lines: list[str]) -> dict:
        self.printer.write(RECORDING, "".join(line + "\n" for line in lines))
        result = Service(self.implementation, self.printer, RECORDING).run(timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout)
        return json.loads(result.stdout)

    def test_a_hot_ends_curve_is_found(self) -> None:
        for side in (-1, 1):
            with self.subTest(side=side):
                curve = self.work_out(recording(side=side))
                self.assertEqual((curve["highest"], curve["flow"][-1]), (20., 40.))
                self.assertTrue(module.usable(curve))
                self.assertEqual([flow for flow, _ in curve["points"]], list(module.FLOWS))
                for flow, extra in [*zip(curve["flow"], curve["extra"]), *curve["points"]]:
                    true = .78 * 1.3e-6 * 100000. * (flow / AREA) ** .62
                    self.assertAlmostEqual(extra / true, 1., delta=.08, msg=str(flow))

    def test_a_measurement_that_cant_be_right_says_why(self) -> None:
        cut = recording(passes=1)
        gap = [line for i, line in enumerate(cut) if not (line.startswith('{"force"') and i % 20 == 7)]
        for lines, reason in (
                (recording(power=.2, force=250000.), "the force didn't rise with the flow. The nozzle may be partly"
                                                     " blocked or colder than it reads."),
                (recording(flows=module.FLOWS[:3]), "only 3 flows were measured"),
                (gap, "the load cell's readings have gaps"), ([], "nothing was recorded")):
            with self.subTest(reason):
                self.assertEqual(self.work_out(lines), {"error": reason})
        self.assertIn("the recording can't be read", self.work_out([*cut, '{"force":[1,'])["error"])

    def test_a_missing_recording_and_other_arguments(self) -> None:
        result = Service(self.implementation, self.printer, RECORDING).run(timeout=60)
        self.assertIn("the recording can't be read", json.loads(result.stdout)["error"])
        result = Service(self.implementation, self.printer).run(timeout=60)
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage:", result.stdout)


for_each_implementation("pressure-curve", globals(), PressureCurve)
