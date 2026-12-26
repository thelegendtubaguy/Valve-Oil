"""Where each printer's toolhead can go, for the tests that check moves against it."""

# Toward the back, each printer's toolhead fits only between narrowing X limits: (behind Y, lowest X, highest X).
# These were measured on the printers. A move that breaks one is a real finding even when no crash has been seen, and
# a limit is relaxed or dropped only when the maintainer says so, not from a slicer's bed exclusions.
REAR_LIMITS = {
    # Behind Y384 the Max 4's toolhead clears the left motor mount from X54 and the right one up to X337; behind Y399
    # its cable reaches the cable chain mount past X189 (operator measurement, 2026-11-23).
    "max4": ((384, 54, 337), (399, 54, 189)),
    # Behind Y320 the Plus 5's toolhead can only be between X75 and X231 (operator, 2026-11-11).
    "plus5": ((320, 75, 231),),
    # Behind the Smart 5's bed its toolhead has to stay between X66 and X100 (operator).
    "smart5": ((180, 66, 100),),
    # Behind the Q2's bed QIDI moves only between X85 and X180 (the rear scrape reaches X180 at Y283), and behind
    # Y283, along the chute and its wiper, only up to X140, plus QIDI's scrape arcs at X140 Y283 (to X141.2).
    "q2": ((270, 85, 180), (283, 85, 141.5)),
}
TRAVEL = {"max4": {"X": (-2, 392), "Y": (-5, 410)}, "plus5": {"X": (-7, 326), "Y": (-5, 340)},
          "smart5": {"X": (-2, 185), "Y": (-4, 200)}, "q2": {"X": (-1, 275), "Y": (-1, 295)}}
# The cutter's lever, on the cutter's side of each printer's cutter_guard_x (printer_profile.cfg), meets a toolhead that
# moves along Y there. On the Q2 it sits in front of Y16 and left of X11, the corner QIDI's Q2 slicer profile keeps
# clear for it. On the other printers nothing says how far back it reaches, so the whole cutter side of the guard
# counts.
CUTTER_CORNERS = {"q2": (11, 16)}
