"""Each printer's Box load retry positions and shake strokes (printer_profile.cfg box_retry_* and box_shake_*), which
Valve Oil's load recovery drives the toolhead to and along with filament in the extruder."""
import re
import unittest

from installer.tests.helpers import REPO_ROOT
from installer.tests.printer_geometry import CUTTER_CORNERS, REAR_LIMITS, TRAVEL


def profile(printer) -> dict:
    text = (REPO_ROOT / "installer/klipper/printers" / printer / "printer_profile.cfg").read_text(encoding="utf-8")
    return {name: float(value) for name, value in
            re.findall(r"^variable_((?:box_retry|box_shake|cutter)_\w+): *(-?[\d.]+)$", text, re.M)}


class BoxLoadRecoveryPositionTests(unittest.TestCase):
    def test_retry_positions_and_shake_strokes_stay_in_travel_and_clear_of_the_cutter_and_rear(self):
        """A position out of travel stalls the motors or fails the move mid-load, one behind the bed outside its rear
        window meets the motor mounts or chute, and a move along Y on the cutter's side presses the cutter."""
        for printer in TRAVEL:
            with self.subTest(printer=printer):
                p = profile(printer)
                points = [(p["box_retry_first_x"], p["box_retry_first_y"]),
                          (p["box_retry_second_x"], p["box_retry_second_y"])]
                along_y = ((p["box_shake_x"], p["box_shake_front_y"]), (p["box_shake_x"], p["box_shake_back_y"]))
                along_x = ((p["box_shake_left_x"], p["box_shake_y"]), (p["box_shake_right_x"], p["box_shake_y"]))
                self.assertLess(along_y[0][1], along_y[1][1])
                self.assertLess(along_x[0][0], along_x[1][0])
                for x, y in (*points, *along_y, *along_x):
                    self.assertTrue(TRAVEL[printer]["X"][0] <= x <= TRAVEL[printer]["X"][1], f"X{x:g}")
                    self.assertTrue(TRAVEL[printer]["Y"][0] <= y <= TRAVEL[printer]["Y"][1], f"Y{y:g}")
                    for rear_y, x_low, x_high in REAR_LIMITS[printer]:
                        self.assertFalse(y > rear_y and not x_low <= x <= x_high, f"X{x:g} Y{y:g} behind Y{rear_y}")
                side = p["cutter_side"]
                corner_x, corner_y = CUTTER_CORNERS.get(printer, (p["cutter_guard_x"], float("inf")))

                def at_cutter(x, y):
                    return x * side < corner_x * side and y < corner_y
                # Each stroke runs along one axis, so it reaches the cutter only if an end does or, along X, it
                # crosses the guard in front of the corner.
                for x, y in (*points, *along_y, *along_x):
                    self.assertFalse(at_cutter(x, y), f"X{x:g} Y{y:g} at the cutter")
                (left, y), (right, _) = along_x
                self.assertFalse(y < corner_y and left < corner_x < right, f"Y{y:g} crosses the cutter")


if __name__ == "__main__":
    unittest.main()
