# Max 4 mainboard fan speed for Valve Oil.
#
# The saved variable vo_board_fan_speed sets [controller_fan board_fan]'s
# speed in %, from 60 (QIDI's) to 100, within a second and without a restart.
# controller_fan reads fan_speed at each of its once-a-second checks, and
# idle_speed for the 30 s after, which is set too when it followed fan_speed
# in the config. Unset, or any other value, keeps the configured speeds.

import logging

SPEED_VARIABLE = "vo_board_fan_speed"
BOARD_FAN = "controller_fan board_fan"
SPEED_RANGE = (60., 100.)
CHECK_TIME = 1.


class Max4Fans:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.board_fan = None
        self.configured = None  # the board fan's (fan_speed, idle_speed)
        self.idle_follows = False
        self.applied = None
        self.ignored = None
        self.status = {"board_fan_speed": None}
        self.printer.register_event_handler("klippy:ready", self._ready)

    def get_status(self, eventtime=None):
        return self.status

    def _ready(self):
        fan = self.printer.lookup_object(BOARD_FAN, None)
        if fan is None or not all(isinstance(getattr(fan, attr, None), float)
                                  for attr in ("fan_speed", "idle_speed")):
            logging.info("vo_max4_fans: no %s with fan_speed and idle_speed;"
                         " its speed left alone", BOARD_FAN)
            return
        self.board_fan = fan
        self.configured = (fan.fan_speed, fan.idle_speed)
        self.idle_follows = fan.idle_speed == fan.fan_speed
        self.applied = fan.fan_speed
        self.status = dict(self.status, board_fan_speed=fan.fan_speed)
        reactor = self.printer.get_reactor()
        # vo-actor: nothing; every check, print or not, sets the mainboard
        # fan's speed from the saved setting.
        reactor.register_timer(self._update, reactor.NOW)

    def _saved_speed(self):
        """The saved speed as a fraction, or None for the configured one."""
        variables = getattr(self.printer.lookup_object("save_variables", None),
                            "allVariables", None) or {}
        if SPEED_VARIABLE not in variables:
            self.ignored = None
            return None
        value = variables[SPEED_VARIABLE]
        try:
            percent = float(value)
        except (TypeError, ValueError):
            percent = None
        if isinstance(value, bool) or percent is None \
                or not SPEED_RANGE[0] <= percent <= SPEED_RANGE[1]:
            if self.ignored != repr(value):
                self.ignored = repr(value)
                logging.warning("vo_max4_fans: %s=%r is not between %g and"
                                " %g %%; the mainboard fan keeps %g %%",
                                SPEED_VARIABLE, value, SPEED_RANGE[0],
                                SPEED_RANGE[1], self.configured[0] * 100.)
            return None
        self.ignored = None
        return percent / 100.

    def _update(self, eventtime):
        speed = self._saved_speed()
        fan_speed, idle_speed = self.configured
        if speed is not None:
            fan_speed = speed
            if self.idle_follows:
                idle_speed = speed
        if fan_speed != self.applied:
            self.board_fan.fan_speed = fan_speed
            self.board_fan.idle_speed = idle_speed
            self.applied = fan_speed
            self.status = dict(self.status, board_fan_speed=fan_speed)
            logging.info("vo_max4_fans: mainboard fan at %g %%",
                         fan_speed * 100.)
        return eventtime + CHECK_TIME


def load_config(config):
    return Max4Fans(config)
