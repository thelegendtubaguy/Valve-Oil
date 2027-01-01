#!/usr/bin/env python3
"""Write the reference results that vo-services' port of Klipper's SHAPER_CALIBRATE is tested against.

`vo-services shaketune resonances` (`rust/vo-services/src/shaketune/resonances.rs`) works out what Klipper's own
`shaper_calibrate.py` (`klipper/klippy/extras/`) does. This script runs that Python on synthetic recordings and writes
what it says, recommends, and puts in its CSV files to `rust/vo-services/src/shaketune/testdata/resonances.json`. The
recordings are described by the specs of `scripts/shaketune_reference.py`, among them its own input shaper and belt
recordings, so none is committed.

Klipper v0.14 writes a shaper's response in the wrong rows of a single recording's CSV file, the one at 0.2 Hz times the
row's number. The port writes the one at the row's frequency, and so does this script.

    uv run --with numpy python3 scripts/shaper_calibrate_reference.py

`--check` compares with the committed file instead of writing it.
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from shaketune_reference import KLIPPY, TESTDATA, cases as shaketune_cases, measurement, samples  # noqa: E402

REFERENCE = TESTDATA / "resonances.json"


def sweep(name: str, seed: int, modes: list, *, low: float = 5., high: float = 133., fs: float = 1600.,
          hz_per_sec: float = 1., accel: float = 150., noise: float = 40., axis: int = 0) -> dict:
    direction = [0., 0., 0.]
    direction[axis] = 1.
    direction[1 - axis] = .3
    return measurement(name, fs, (high - low) / hz_per_sec, seed, noise=noise, dir=direction, sweep={
        "f_start": low, "f_end": high, "accel_per_hz": accel, "modes": modes})


def cases() -> dict[str, dict]:
    """Each case's tool, params, and recordings."""
    def case(*recordings: dict, tool: str = "shaper_calibrate", **params) -> dict:
        return {"tool": tool, "measurements": list(recordings),
                "params": dict({"max_freq": 200., "max_smoothing": None, "scv": 5.}, **params)}
    recorded = shaketune_cases()
    return {
        # A Max 4's peaks (openspec/observations/qidi-platform.md)
        "max4_x": case(sweep("x", 3, [[51.7, .06, .6], [100., .05, .35]]), scv=8.),
        "max4_y": case(sweep("y", 4, [[39.2, .05, .6], [47., .05, .4]], axis=1), scv=8.),
        "fast_accelerometer": case(sweep("x", 5, [[64., .04, .8]], fs=3200., hz_per_sec=4.)),
        "q2_range": case(sweep("x", 6, [[93., .08, .5], [121., .05, .4]], low=20., high=150., hz_per_sec=2.),
                         max_freq=225.),
        "limited_smoothing": case(sweep("x", 7, [[31., .05, .6]], high=80., hz_per_sec=2.), max_freq=120.,
                                  max_smoothing=.12),
        "resonance_above_the_search": case(sweep("x", 8, [[172., .04, .6]], low=60., high=200., hz_per_sec=4.),
                                           max_freq=300.),
        "noise_only": case(measurement("x", 1600., 10., 9)),
        "two_accelerometers": case(sweep("/tmp/resonances_x_adxl345_t0_1.csv", 10, [[44., .05, .6]], low=20., high=70.,
                                         hz_per_sec=2.),
                                   sweep("/tmp/resonances_x_adxl345_t1,1.csv", 11, [[61., .05, .5]], low=20., high=70.,
                                         hz_per_sec=2., fs=1557.3), max_freq=105.),
        "shaketune_input_shaper": case(*recorded["input_shaper"]["measurements"], max_freq=165.),
        "shaketune_input_shaper_slow": case(*recorded["input_shaper_slow"]["measurements"], max_freq=105.),
        "shaketune_belts": case(*recorded["belts"]["measurements"], max_freq=165.),
        "resonances": case(sweep("x", 12, [[51.7, .06, .6]], hz_per_sec=4.), tool="test_resonances"),
        "resonances_two_accelerometers": case(*recorded["belts"]["measurements"], tool="test_resonances", max_freq=60.),
    }


def shaper_calibrate():
    """Klipper's module and numpy, without the rest of Klipper."""
    sys.path.insert(0, str(KLIPPY))
    package = types.ModuleType("extras")
    package.__path__ = [str(KLIPPY / "extras")]
    sys.modules["extras"] = package
    return importlib.import_module("extras.shaper_calibrate"), importlib.import_module("numpy")


def reference(case: dict) -> dict:
    """What cmd_SHAPER_CALIBRATE or cmd_TEST_RESONANCES makes of the case's recordings."""
    module, np = shaper_calibrate()
    helper = module.ShaperCalibrate(None)
    params = case["params"]
    data = None
    for spec in case["measurements"]:
        one = helper.process_accelerometer_data(spec["name"], np.array(samples(spec)))
        if data is None:
            data = one
        else:
            data.add_data(one)
    result, shapers = {}, None
    if case["tool"] == "shaper_calibrate":
        data.normalize_to_frequencies()
        lines = []
        best, shapers = helper.find_best_shaper(data, max_smoothing=params["max_smoothing"], scv=params["scv"],
                                                max_freq=params["max_freq"], logger=lines.append)
        result = {"name": best.name, "freq": float(best.freq), "lines": lines}
        if len(case["measurements"]) == 1:
            shapers = [s._replace(vals=np.interp(data.freq_bins, s.freq_bins, s.vals)) for s in shapers]
    with tempfile.NamedTemporaryFile(suffix=".csv") as output:
        helper.save_calibration_data(output.name, data, shapers, params["max_freq"])
        result["csv"] = Path(output.name).read_text().splitlines()
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="compare with the committed file instead of writing it")
    args = parser.parse_args()
    found = {name: dict(case, klipper=reference(case)) for name, case in cases().items()}
    text = json.dumps(found, indent=1) + "\n"
    if args.check:
        same = json.loads(REFERENCE.read_text()) == json.loads(text)
        print("The committed file is what Klipper's Python gives." if same else "The committed file differs.")
        return 0 if same else 1
    REFERENCE.write_text(text)
    print(f"Wrote {REFERENCE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
