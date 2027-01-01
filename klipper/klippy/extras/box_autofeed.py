# Valve Oil: the QIDI Box's own feed as hardware, in place of QIDI's compiled
# box_autofeed.so
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# Each Box MCU has a feed device, which pushes the slot it's bound to whenever
# it's told that the buffer asks for filament. The buffer's switch is on the
# last Box. This module sets both up from [box_autofeed] and sends what
# vo_box_motion asks for, which says when a slot is fed
# (rust/crates/vo-klippy/src/box_feed.rs).
import logging, re
import vo_klippy

COMMANDS = {
    "bind": "mcb_config_stepper oid=%c stepper_oid=%c",
    "query": "mcb_query oid=%c clock=%u rest_ticks=%u retransmit_count=%c"
             " invert=%c",
    "start": "mcb_auto_start oid=%c v=%u a=%u lmax=%u dir=%i enable=%i"
             " invert=%i",
    "abort": "mcb_auto_abort oid=%c",
    "set_limit": "set_limit_a oid=%c state=%c"}
UNUSED_OPTIONS = ("default_ticks", "v_feed", "a_feed", "lmax", "dir")
# A switch that asked before Klipper started only says so when it's asked
FIRST_LOOKS, LOOK_TIME = 5, .2
BOX_MCU = re.compile(r"^mcu_box(\d+)$")

# The feed device of one Box's MCU
class FeedDevice:
    def __init__(self, mcu):
        self.mcu = mcu
        match = BOX_MCU.match(mcu.get_name())
        # The Box's number on the screen, 0 for one that isn't a USB Box
        self.number = int(match.group(1)) if match else 0
        self.oid = mcu.create_oid()
        self.commands = {}
        # When the feed was last stopped, None while it's armed
        self.stopped = None
        mcu.register_config_callback(self._build_config)
    def _build_config(self):
        found = {name: self.mcu.try_lookup_command(msgformat)
                 for name, msgformat in COMMANDS.items()}
        self.commands = {name: cmd for name, cmd in found.items()
                         if cmd is not None}
        if not self.commands:
            # Klipper starts with a Box whose firmware has no feed
            logging.info("box_autofeed: %s has no feed", self.mcu.get_name())
            return
        self.mcu.add_config_cmd("mcb_config oid=%d" % (self.oid,))
        # vo_box_watch and Valve Oil's log checks follow the feeds by these
        self.listen("MCB_STATE", lambda params: logging.info(
            "[MCB] STATE %s", params))
    # Replies come on Klipper's serial thread
    def listen(self, name, callback):
        self.mcu.register_response(callback, name, self.oid)
    def has_all(self):
        return len(self.commands) == len(COMMANDS)
    def version(self):
        return self.mcu.get_status().get("mcu_version") or ""
    def send(self, name, *args):
        if name == "start":
            self.stopped = None
        elif name == "abort" and self.stopped is None:
            self.stopped = self.mcu.get_printer().get_reactor().monotonic()
        self.commands[name].send([self.oid] + list(args))

class BoxAutofeed:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        # Called with the time and the switch's reading
        self.buffer_changed = []
        self.looks = 0
        # The switch's reading while the buffer asks for filament
        self.polarity = config.getint("limit_polarity", 0)
        buttons = self.printer.load_object(config, "buttons_irq")
        self.switch = buttons.register_buttons(
            [config.get("limit_pin")], self._switched,
            config.getfloat("debounce_us", 200000.), False)
        # Every box.cfg has QIDI's own feed settings, but the feed runs at
        # vo_box_motion's
        for option in UNUSED_OPTIONS:
            config.get(option, None)
        # By Box, as its slots count
        self.devices = {}
        for section in config.get_prefix_sections("box_config "):
            box = self.printer.load_object(config, section.get_name())
            self.devices[box.number] = FeedDevice(box.slots[0].mcu())
        self.printer.register_event_handler("klippy:ready", self._ready)
    def _ready(self):
        self.looks = FIRST_LOOKS
        self.reactor.register_timer(self._look, self.reactor.NOW)
    def _look(self, eventtime):
        if not self.looks or self.printer.is_shutdown():
            return self.reactor.NEVER
        self.looks -= 1
        self.switch.query()
        return eventtime + LOOK_TIME
    def _switched(self, eventtime, state):
        for callback in self.buffer_changed:
            callback(eventtime, state)

def load_config(config):
    return BoxAutofeed(config)
