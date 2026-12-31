# The maths of a pressure curve calibration, for Valve Oil. vo_pressure_curve
# runs it as a process of its own, so that Klipper never waits for it:
#   python vo_pressure_curve_fit.py <recording>
# It prints {"flow": [...], "extra": [...], ...} or {"error": "..."}.
#
# The recording is one of vo_pressure_curve's, or of scripts/pa_test. In each
# block the extruder's speed steps an eighth up and an eighth down around one
# flow, with pressure advance off, and the nozzle's load cell follows it late.
#
# How far the force settles gives the force at that flow. How late it follows
# gives the filament the hot end stores for each count of force, which is the
# same at every flow for a filament. The two together are the extra filament
# to push in at each flow.

import json
import math
import sys

import numpy as np

# The load cell's readings are this much late (Max 4)
SENSOR_DELAY = .00333
STEP = .0005
# Cycles left out at a block's start, while the force settles
SETTLE_CYCLES = 2
MIN_CYCLES = 4
# The share of the stored filament that gives the sharpest corners. The rest
# moves too slowly for a corner. From printed corner patterns in PETG, which
# had them at 60 to 85 % of a curve that was 0.98 of the one measured here.
CORNER_SHARE = .78
# What the curve is given for, in mm3/s, as far as MAX_BEYOND times the
# highest flow measured
FLOWS = (.5, 1., 2., 4., 8., 12., 16., 20., 25., 30., 40.)
MAX_BEYOND = 2.
# Limits a good measurement keeps
FIT_LIMIT = .8
POWER_LIMITS = (.25, 1.)
STORED_LIMITS = (4e-7, 5e-6)
SPREAD_LIMIT = .2
FORCE_LIMIT = .15
# The force left from the flow before, in counts, which matters at low flows
FORCE_NOISE = 20000.
MIN_FLOWS = 4


class BadMeasurement(Exception):
    pass


def read(lines):
    """(times, counts, extruder moves, marks) of a recording."""
    times, values, moves, marks = [], [], {}, []
    for line in lines:
        record = json.loads(line)
        if "force" in record:
            start, rate, clocks, counts = record["force"]
            times.append(start + np.array(clocks) * rate - SENSOR_DELAY)
            values.append(np.array(counts, float))
        elif "mark" in record:
            marks.append((record["time"], record["mark"]))
        for move in record.get("extruder", {}).get("data", ()):
            moves[move[0]] = move[1:4]
    if not times or not moves:
        raise BadMeasurement("nothing was recorded")
    starts = np.array(sorted(moves))
    return (np.concatenate(times), np.concatenate(values), starts,
            np.array([moves[start] for start in starts]),
            sorted(marks, key=lambda mark: mark[0]))


def speed_at(starts, moves, t):
    index = np.clip(np.searchsorted(starts, t, side="right") - 1, 0,
                    len(starts) - 1)
    length, speed, accel = moves[index].T
    since = t - starts[index]
    return np.where((since >= 0.) & (since <= length), speed + accel * since,
                    0.)


def fit_block(recording, start, end, speed, leg):
    """(force, seconds the force is late, counts per mm/s, share explained)
    of one block, or None when it's too short."""
    times, counts, starts, moves, _ = recording
    t = np.arange(start, end, STEP)
    asked = speed_at(starts, moves, t)
    period = int(round(2. * leg / STEP))
    # The block's first move runs at the flow itself, and a wipe after it
    # moves the filament much faster
    fast = np.flatnonzero((asked > speed * 1.1) & (asked < speed * 1.15))
    if not len(fast):
        return None
    apart = np.flatnonzero(np.diff(fast) > period)
    if len(apart):
        fast = fast[:apart[0] + 1]
    first = fast[0] + SETTLE_CYCLES * period
    cycles = (fast[-1] + 1 - first) // period
    if cycles < MIN_CYCLES:
        return None
    window = slice(first, first + cycles * period)
    t, asked = t[window], asked[window]
    low, high = np.searchsorted(times, (t[0], t[-1]))
    if high - low < len(t) * STEP * 300 or np.diff(times[low:high]).max() > .05:
        raise BadMeasurement("the load cell's readings have gaps")
    force = np.interp(t, times, counts)
    level = force.mean()
    # The force drifts a little over a block
    phase = np.arange(len(t)) / len(t) - .5
    force = force - np.polyval(np.polyfit(phase, force, 2), phase)
    wave = force.reshape(cycles, period).mean(0)
    asked = asked.reshape(cycles, period).mean(0)
    asked = np.fft.rfft(asked - asked.mean())
    wave = np.fft.rfft(wave - wave.mean())
    omega = 2. * np.pi * np.fft.rfftfreq(period, STEP)
    # Above 60 Hz there is only noise
    use = (omega > 0.) & (omega < 2. * np.pi * 60.)
    asked, wave, omega = asked[use], wave[use], omega[use]
    total = (abs(wave)**2).sum()

    def follow(late):
        shape = asked / (1. + 1j * omega * late)
        gain = (wave * shape.conj()).real.sum() / (abs(shape)**2).sum()
        return (abs(wave - gain * shape)**2).sum() / total, gain

    lates = np.geomspace(.002, .4, 400)
    left = [follow(late)[0] for late in lates]
    late = lates[int(np.argmin(left))]
    return level, late, follow(late)[1], 1. - min(left)


def analyze(lines):
    recording = read(lines)
    times, counts, _, _, marks = recording
    rest = np.median(counts[times < times[0] + .4])
    found = {}
    for (start, mark), (end, _) in zip(marks, marks[1:]):
        if mark.get("PHASE") != "steps" or float(mark.get("K", 0.)):
            continue
        speed = float(mark["V"]) * float(mark["PER_MM"])
        block = fit_block(recording, start, end, speed, float(mark["LEG"]))
        if block is not None:
            found.setdefault(speed, []).append(block)
    return curve(found, rest)


def curve(found, rest, area=math.pi * .875**2):
    """The curve from {extruder speed: [fit_block()'s]}."""
    speeds = np.array(sorted(found))
    if len(speeds) < MIN_FLOWS:
        raise BadMeasurement("only %d flows were measured" % (len(speeds),))
    side = np.sign(np.median([block[0] for block in found[speeds[-1]]]) - rest)
    forces, stored, rows = [], [], []
    for speed in speeds:
        blocks = found[speed]
        levels = np.array([side * (block[0] - rest) for block in blocks])
        force = np.median(levels)
        if force <= 0. or np.median(np.abs(levels - force)) \
                > FORCE_LIMIT * force + FORCE_NOISE / 2.:
            raise BadMeasurement("the force at %.1f mm3/s didn't repeat"
                                 % (speed * area,))
        good = [block[1] / abs(block[2]) for block in blocks
                if block[3] >= FIT_LIMIT and block[2] * side > 0.]
        forces.append(force)
        stored += good
        rows.append({"flow": round(speed * area, 2), "force": round(force),
                     "stored": [float("%.3g" % value) for value in good],
                     "blocks": len(blocks)})
    if len(stored) < len(speeds):
        raise BadMeasurement("the force didn't follow the extruder")
    per_count = float(np.median(stored))
    spread = float(np.median(np.abs(np.array(stored) / per_count - 1.)))
    if not STORED_LIMITS[0] < per_count < STORED_LIMITS[1] \
            or spread > SPREAD_LIMIT:
        raise BadMeasurement("the force didn't follow the extruder evenly")
    # Force grows as a power of the flow
    forces = np.array(forces)
    power, offset = np.polyfit(np.log(speeds), np.log(forces), 1,
                               w=forces / (forces + FORCE_NOISE))
    if power <= POWER_LIMITS[0]:
        raise BadMeasurement("the force didn't rise with the flow. The nozzle"
                             " may be partly blocked or colder than it reads.")
    if power >= POWER_LIMITS[1]:
        raise BadMeasurement("the force rose too fast with the flow")
    top = speeds[-1] * area * MAX_BEYOND
    flows = [flow for flow in FLOWS if flow <= top]
    extra = [CORNER_SHARE * per_count * math.exp(offset)
             * (flow / area)**power for flow in flows]
    # What was measured, beside the curve fitted through it
    points = [[row["flow"], round(CORNER_SHARE * per_count * row["force"], 5)]
              for row in rows]
    return {"flow": flows, "extra": [round(value, 5) for value in extra],
            "points": points,
            "highest": round(speeds[-1] * area, 1),
            "stored": per_count, "spread": round(spread, 3),
            "power": round(float(power), 3), "measured": rows}


def main(path):
    try:
        with open(path) as lines:
            result = analyze(lines)
    except BadMeasurement as error:
        result = {"error": str(error)}
    except (ValueError, KeyError, TypeError, OSError) as error:
        result = {"error": "the recording can't be read (%s)" % (error,)}
    json.dump(result, sys.stdout)


if __name__ == "__main__":
    main(sys.argv[1])
