"""The Smart 5's mainboard, which drives the X, Y and Z coils itself and tells a stall from the voltage they need.

It does what the handlers in QIDI's mainboard firmware 02.01.01.110 do, read from its machine code. What it doesn't know
is marked `assumed`.
- `config_cuc` shuts the board down for a motor over 3, a current under 0.1 A, or other microsteps than 16, 32 and 64. It
  has no highest current. It takes `cu` in hundredths of an ampere, gives Z 0.9 A whatever `cu` says, and doesn't read
  the six gains. It stops every motor's detector.
- `config_cuc_set_current_ref` sets a motor's current in mA, and has no limit at all.
- `cuc_setup_home` with a threshold arms the motor's detector 0.2 s after it arrives. Without one it stops it. The board
  has no other use for its error reason.
- From `clock` on, a detector that has seen a stall triggers the trigger sync. The board only looks while `query_cuc` has
  its timer running, every 2 ms.
- A stall is a voltage (volts squared, in thousandths) under the threshold for 13 of the control loop's periods of 20 us.
  By the code a motor at rest looks the same. Printers home all the same, though the detector is armed 0.05 s before the
  motor turns, so something keeps that from counting. What does isn't known, and this board doesn't count it (assumed).
"""
from __future__ import annotations

from .board import MainBoard

MOTORS = {0: "y", 1: "x", 2: "z", 3: "spare"}
FIXED_CURRENT = {2: .9, 3: .9}
MICROSTEPS = (16, 32, 64)
ARM_AFTER = .2
LOOK = .002
SEEN_AFTER = 13 * 20e-6
# Where each motor meets the end of its axis, and how far past it the motor is before its voltage falls. Assumed
ENDS = {"x": (0, -2.), "y": (1, -4.), "z": (2, 0.)}
GIVE = .35


class _Home:
    def __init__(self):
        self.polls = 0      # Counts up with each query_cuc, so only the last one's timer runs
        self.stop()

    def stop(self):
        self.armed_at = self.clock = self.trsync = self.fired = None
        self.homing = self.trigger_clock = 0
        self.seen_from = None


class Smart5Board(MainBoard):
    frequency = 600_000_000
    COMMANDS = (
        "config_cuc oid=%c mt=%u ec=%u cu=%u ms=%u m_kp=%u m_ki=%u m_kd=%u s_kp=%u s_ki=%u s_kd=%u",
        "config_cuc_enable oid=%c status=%u", "config_cuc_read oid=%c mt=%u", "config_cuc_reset_thresh oid=%c mt=%u",
        "config_cuc_set_current_ref oid=%c mt=%u current=%u", "config_cuc_set_thresh oid=%c mt=%u thresh=%u",
        "cuc_setup_home oid=%c clock=%u threshold=%u mt=%u trsync_oid=%c trigger_reason=%c error_reason=%c",
        "query_cuc oid=%c rest_ticks=%u", "query_cuc_home_state oid=%c")
    RESPONSES = ("config_cuc_read_back oid=%c data=%u", "config_cuc_read_thresh oid=%c data=%u",
                 "cuc_home_state oid=%c homing=%c trigger_clock=%u")
    STRINGS = ("Invalid motor ID for CUC configuration", "Invalid current setting for CUC configuration",
               "Invalid microstep setting for CUC configuration", "Invalid motor ID for CUC read",
               "Invalid motor ID for setting current reference", "Invalid motor ID for CUC homing",
               "Invalid CUC stall threshold", "Invalid oid type")

    def __init__(self, world, pins):
        self.toolhead = lambda when: None
        self.stalled = self._stalled        # stalled(axis, when), for a test to change
        self.home_state = lambda state: state
        self.highest = {}                   # The most current each motor was ever told to take, A
        super().__init__(world, pins)

    def power_on(self):
        super().power_on()
        self.homes, self.currents, self.thresholds = {}, {}, {}
        self.polling = False

    def _current(self, motor, amperes):
        self.currents[MOTORS[motor]] = amperes
        self.highest[MOTORS[motor]] = max(amperes, self.highest.get(MOTORS[motor], 0.))

    def _known(self, now, oid):
        if oid not in self.homes:
            self.shutdown(now, "Invalid oid type")
        return oid in self.homes

    def do_config_cuc(self, now, oid, mt, ec, cu, ms, **gains):
        for home in self.homes.values():
            home.fired, home.armed_at = None, None
        self.homes[oid] = _Home()
        if mt > 3:
            self.shutdown(now, "Invalid motor ID for CUC configuration")
        elif cu / 100. < .1:
            self.shutdown(now, "Invalid current setting for CUC configuration")
        elif ms & 255 not in MICROSTEPS:
            self.shutdown(now, "Invalid microstep setting for CUC configuration")
        else:
            self._current(mt, FIXED_CURRENT.get(mt, cu / 100.))
            self.thresholds[MOTORS[mt]] = ec

    def do_config_cuc_set_current_ref(self, now, oid, mt, current):
        if mt & 255 > 3:
            self.shutdown(now, "Invalid motor ID for setting current reference")
        else:
            self._current(mt & 255, current / 1000.)

    def do_config_cuc_set_thresh(self, now, oid, mt, thresh):
        if not self._known(now, oid):
            return
        if mt > 3 or not thresh:
            self.shutdown(now, "Invalid CUC stall threshold")
        else:
            self.thresholds[MOTORS[mt]] = thresh

    def do_config_cuc_reset_thresh(self, now, oid, mt):
        self.reply("config_cuc_read_thresh", oid=oid, data=self.thresholds.get(MOTORS[mt], 0))

    def do_config_cuc_read(self, now, oid, mt):
        if mt & 255 > 3:
            self.shutdown(now, "Invalid motor ID for CUC read")
        else:
            # What it measures in one coil, which depends on where the motor stands. Assumed to be all of it
            self.reply("config_cuc_read_back", oid=oid, data=int(1000 * self.currents.get(MOTORS[mt & 255], 0.)))

    def do_query_cuc(self, now, oid, rest_ticks):
        if self._known(now, oid):
            home = self.homes[oid]
            home.polls += 1
            if rest_ticks:
                self.at(now + LOOK, lambda when, polls=home.polls: self._poll(oid, home, polls, when))

    def do_query_cuc_home_state(self, now, oid):
        if self._known(now, oid):
            home = self.homes[oid]
            state = self.home_state({"homing": home.homing, "trigger_clock": home.trigger_clock})
            if state is not None:
                self.reply("cuc_home_state", oid=oid, **state)

    def do_cuc_setup_home(self, now, oid, clock, threshold, mt, trsync_oid, trigger_reason, error_reason):
        if not self._known(now, oid):
            return
        home = self.homes[oid]
        if mt & 255 > 3:
            self.shutdown(now, "Invalid motor ID for CUC homing")
            return
        home.homing = 0
        home.seen_from = None
        home.armed_at = None
        if threshold:
            home.armed_at, home.axis = now + ARM_AFTER, MOTORS[mt & 255]
            home.trigger_clock, home.begin = clock, self.time_of(clock, now)
            home.trsync, home.reason = trsync_oid, trigger_reason

    def _poll(self, oid, home, polls, when):
        if self.homes.get(oid) is not home or home.polls != polls or self.is_shutdown:
            return
        self.at(when + LOOK, lambda later: self._poll(oid, home, polls, later))
        if home.armed_at is None or when < home.armed_at:
            return
        home.homing = 1
        if not self.stalled(home.axis, when):
            home.seen_from = None
        elif home.seen_from is None:
            home.seen_from = when
        if home.seen_from is not None and when >= max(home.seen_from + SEEN_AFTER, home.begin):
            home.trigger_clock = self.clock(when) & 0xFFFFFFFF
            home.armed_at, home.homing = None, 0
            self.trigger(when, home.trsync, home.reason)

    def _stalled(self, axis, when):
        place = self.toolhead(when)
        if place is None or axis not in ENDS:
            return True
        number, end = ENDS[axis]
        return place[number] < end - GIVE and self.toolhead(when - LOOK)[number] != place[number]
