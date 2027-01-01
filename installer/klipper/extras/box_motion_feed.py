# QIDI Box feed of the loaded slot, for Valve Oil's vo_box_motion.
#
# Valve Oil's host code drives the Box's own feed on the Valve Oil Box
# firmware, in place of QIDI's box_autofeed (design D6):
#
# - Each Box MCU has one feed device, which QIDI's box_autofeed configures
#   (mcb_config) and keeps in _dev_by_mcu with its oid. Valve Oil sends the
#   feed commands to it on the Box MCU's own command queue:
#   mcb_config_stepper binds the loaded slot, mcb_query sets the feed timer,
#   set_limit_a relays the buffer switch, and mcb_auto_start arms it. The Box
#   then pushes the bound slot one FEED_LENGTH at FEED_SPEED and FEED_ACCEL
#   whenever the buffer asks, and again while it still asks. The arguments are
#   QIDI's (harness, 2026-12-21, box_autofeed.so on the Max 4 01.01.07.01):
#   mcb_query clock 0, 8400 ticks, no retransmits, not inverted;
#   mcb_auto_start forward, speed and acceleration and length in the slot's
#   steps, with the slot's enable pin, inverted.
# - The Box plans a push's ramps as it's armed, and can't for some speeds,
#   accelerations, and lengths: a ramp too fast for its acceleration runs out
#   of its 1024 chunks, and one that ends 1 to 7 steps short never ends. It
#   then answers MCB_ERR and feeds nothing. vo_box_motion's bounds leave only
#   the second, which a slightly higher acceleration clears, at most 4 mm/s²
#   (scripts/check_box_firmware.py), so _rejected arms it again with one.
#   klippy.log has every rejection. A feed still rejected after
#   REJECTED_RETRIES is an error on the console and pauses a print, which
#   would otherwise run the buffer empty.
# - The buffer switch (PB0 on the last Box) reaches QIDI's
#   box_autofeed.limit_a_event through Klipper's buttons_irq. vo_box_motion's
#   takeover cuts it and QIDI's auto_start and auto_abort (design D2), and
#   this relays the switch to the armed Box. It asks for filament when its
#   reading equals box_autofeed's limit_polarity (0 on every printer), as
#   QIDI's relay does (harness, 2026-12-21: limit_a_event with 0 sends
#   set_limit_a 1).
# - A feed is stopped by telling the Box the buffer wants no feed, then
#   aborting twice, each time waiting for the Box to put a stopped feed's step
#   clock back. On QIDI's 02.03.01.21 an abort in the 10 ms after a feed's last
#   step only switched the motor off, so the second abort catches it.
# - The Box switches the slot motor itself without telling Klipper: on for each
#   push, and off as it's armed, after each push, and on every abort, armed or
#   not (openspec/observations/qidi-box/hardware-and-protocols.md, "Slot motor
#   enable pins"). Klipper switches on only a motor it has as off, so arming
#   and stopping switch the slot off in Klipper too, and its next move
#   switches it on.
# - Whenever a slot's filament is at the toolhead the feed is armed on it,
#   printing, paused, or between prints, since any extrusion draws from the
#   buffer. A load arms it once the extruder has the filament. A check each
#   second (_check) arms it otherwise, such as after Klipper starts, after a
#   jog, or with a new feed setting. Only a load, unload, or another move of
#   the Box holds it off.
# - The feed stops before a flow cuts the filament, before any Valve Oil move
#   of the slot it is set up on (vo_box_motion resets that slot's step clock
#   after the stop) or of another slot of its Box, once the toolhead sensor
#   clears between prints, at Klipper start, and before a restart, when nothing
#   would relay the buffer.
# - Wrap detection: the Box answers each feed with MCB_DONE and the buffer
#   signal it ended on. Eight in a row that end with the buffer still asking
#   stop the feed, as QIDI's box_autofeed counted them (harness, 2026-12-16).
#   While printing, with filament at the slot's inlet, the spool is tangled:
#   `!! Code:QDE_004_013` and a pause, which vo_box_runout_continue treats as a
#   tangled spool of the slot fed. With the inlet clear, the tail has left
#   the slot's drive, so the feed stays stopped without a pause, and the
#   toolhead sensor takes the runout (issue #799). Between prints, while
#   paused, and once QIDI's pause or print end or Valve Oil's cancel has set
#   its main status, the feed only stops. It stays stopped until the buffer is
#   full, a print starts or resumes, a load, or VO_BOX_FEED_RETRY. With no
#   print running and filament at the inlet, vo_box_motion's feed_stopped
#   names the slot meanwhile, for Valve Oil UI and the VO screen.
# - A buffer switch stuck on full never asks, so the Box never pushes and the
#   print runs dry with no error (issue #1090). QIDI's Q2 geared the slot to
#   the extruder, which hid such a switch. So _check measures how far the
#   extruder has pulled while printing since the buffer last asked or filled,
#   the feed was last armed, or a flow or Box move last ran, and past
#   SILENT_LENGTH it pauses the print. vo_load_alert reports the pause as
#   `box_buffer`, and the UIs say how to check the buffer. A working buffer
#   asked within 28 mm of a load's end and 22 mm of filling (flow records,
#   Max 4 and Plus 5, 2026-12-31). A push longer than the default and a jog
#   toward the toolhead overfill it, so they add what they push. The pull is
#   the motor's own position, since the queued one runs seconds ahead. The
#   feed stays armed, so the Box pushes as soon as the switch asks, also while
#   paused. A resume measures again. With the slot's inlet clear, the extruder pulls the tail freely and
#   nothing is measured.
# - The Box only pushes, so a retract by hand (VO_RETRACT LENGTH= SPEED=, the
#   UIs' Retract) turns the loaded slot's and the extruder's motors together,
#   as an unload does. The slot pulls back as far and as fast, and the buffer
#   keeps what it held. With no Box slot loaded, or while a print prints, the
#   extruder retracts alone.
#
# A Box not on the Valve Oil Box firmware gets no feed. QIDI's 02.03.01.21
# has the same USB name, so the Box monitor can't keep it out of box.cfg. Its
# reported version tells them apart, and firmware without the feed commands
# has none to arm. Such a Box is listed in left_out, which
# vo_printer_warnings turns into a warning, and Klipper still starts.
#
# A box.cfg edited out of the layout the Box monitor keeps can lack
# [box_autofeed], and then no Box has a feed device. Its slots aren't fed or
# loaded either, and the warning says box.cfg is why (issue #1000).

import logging
import re

from .vo_printer_state import print_state, saved_variables, slot_label

# The Valve Oil Box firmware's version, `<QIDI's version>-valve-oil.<n>`, and
# the first revision with the auto-feed fixes the feed relies on
# (firmware/BOX_FIRMWARE.md): a feed starts only once the slot motor has no
# steps left, and re-arming or rebinding stops a running feed and puts its
# slot's step clock back first.
VALVE_OIL_VERSION = re.compile(r"-valve-oil\.(\d+)\b")
MIN_REVISION = 3
COMMANDS = {
    "config_stepper": "mcb_config_stepper oid=%c stepper_oid=%c",
    "query": "mcb_query oid=%c clock=%u rest_ticks=%u retransmit_count=%c"
             " invert=%c",
    "start": "mcb_auto_start oid=%c v=%u a=%u lmax=%u dir=%i enable=%i"
             " invert=%i",
    "abort": "mcb_auto_abort oid=%c",
    "set_limit": "set_limit_a oid=%c state=%c",
}
# QIDI's arm (slot_sync's auto_start): forward, and its feed timer period in
# Box clock ticks.
FEED_FORWARD = 1
QUERY_TICKS = 8400
# How many times an arm the Box rejects is sent again, each 1 mm/s² faster.
REJECTED_RETRIES = 10
# Each Box slot's enable pin, as the Box MCU numbers STM32 pins (PC15, PC0,
# PD2, PC10 in config/box.cfg), all inverted.
ENABLE_PINS = (47, 32, 50, 42)
# The Box puts a stopped feed's saved step clock back 10 ms after an abort.
FEED_ABORT_SETTLE = .1
# The Box monitor writes an empty box.cfg again when the printer starts.
EMPTY_BOX_CFG = ("If you edited box.cfg, delete everything in it and restart"
                 " the printer, and Valve Oil writes it again.")
# How often _check looks for a loaded slot that isn't fed, s.
CHECK_TIME = 1.
# Feeds in a row ending with the buffer still asking before a Box can't feed.
WRAP_PUSHES = 8
# How far the extruder pulls without the buffer asking before its switch
# counts as stuck on full, mm, with the default push of SILENT_PUSH mm.
SILENT_LENGTH = 50.
SILENT_PUSH = 18
SILENT_MESSAGE = (
    "The Box isn't feeding %s. Its buffer hasn't asked for filament while the "
    "extruder pulled %d mm, so the nozzle has likely run dry. The buffer is "
    "the spring-loaded part after the Box's hub, where the slots' tubes join. "
    "Tight filament pulls it to the end of its travel, and the Box should push "
    "more there. If it's at that end now, its switch or wiring has failed, so "
    "cancel and print from the external spool until it's fixed. If it's stuck "
    "anywhere else, free it, check that the tubes are pushed all the way in, "
    "and resume.")
WRAP_CODE = "QDE_004_013"
WRAP_MESSAGE = "Detected wrapping filament,please check the filament."
# QIDI's main statuses set as a pause, print end, or cancel starts.
PRINT_STOPPING = ("pausing", "print_completing", "cancelling")
# vo_box_motion's takeover triggers (box_motion.BUFFER, AUTO_FEED, SLOT_SYNC).
BUFFER, AUTO_FEED, SLOT_SYNC = "buffer", "auto_feed", "slot_sync"
RETRACT_STATE = "_vo_retract"
BOX_MCU = re.compile(r"^mcu_box(\d+)$")
SLOT_NAME = re.compile(r"^slot(\d+)$")


class FeedDevice:
    """One Box MCU's feed device: its oid, the commands found, and whether its
    firmware is the Valve Oil Box firmware."""

    def __init__(self, mcu, oid, number):
        self.mcu, self.oid, self.number = mcu, oid, number
        self.commands = {}
        self.version = None
        self.usable = False
        # The slot the feed was last bound to, which the Box keeps.
        self.bound = None
        # When the feed was last stopped, or None while it's armed;
        # vo_box_watch logs a feed the Box starts after a stop.
        self.stopped = None

    def send(self, name, *args):
        self.commands[name].send([self.oid] + list(args))


class BoxFeed:
    def __init__(self, owner):
        self.owner = owner
        self.printer = owner.printer
        self.reactor = self.printer.get_reactor()
        self.gcode = owner.gcode
        self.devices = {}
        # (device, slot) the feed is armed on, or None, the speed,
        # acceleration, and length it was armed with, and how many arms in a
        # row the Box has rejected.
        self.armed = None
        self.armed_with = None
        self.rejected = 0
        # The slot whose feed stopped because its Box can't feed it.
        self.gave_up = None
        # That slot while the operator has to be told, or None.
        self.stuck = None
        # The extruder's position when the buffer last asked or the feed or a
        # flow last changed, or None to measure from the next check.
        self.pulled_from = None
        # How far jogs have pushed the loaded slot since the buffer last asked.
        self.jogged = 0.
        # The slot a print is pausing or paused for because the buffer never
        # asked, or None. vo_load_alert reads it.
        self.silent = None
        # Whether a pause, print end, or cancel has started.
        self.stopping = False
        self.pushes = 0
        # Whether the buffer asks for filament, as last read.
        self.wants = 0
        self.polarity = 0
        # {Box number: reported version} of each Box left out of feeds.
        self.left_out = {}
        # Whether a USB Box has slots but no feed device.
        self.missing = False
        self.gcode.register_command(
            "VO_RETRACT", self.cmd_RETRACT,
            desc="Retract LENGTH mm at SPEED mm/s, and the loaded QIDI Box "
                 "slot with it")
        self.gcode.register_command(
            "VO_BOX_FEED_RETRY", self.cmd_FEED_RETRY,
            desc="Feed the loaded QIDI Box slot again after its Box stopped")
        owner.takeover.cut(BUFFER, self._buffer)
        owner.takeover.cut(AUTO_FEED)
        # The Q2's box_extras runs the loaded slot's slot_sync at klippy:ready,
        # after the takeover, which gears that slot to the extruder: it then
        # has no feed, and no unload or eject can move it.
        owner.takeover.cut(SLOT_SYNC)
        # After vo_box_motion's own, which finds the Box slots.
        # vo-actor: Klipper start; stops every Box's feed, and no slot moves
        # or is bound to a feed yet, so it switches no motor off.
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.register_event_handler(
            "print_stats:printer_stats_changed", self._print_changed)
        self.printer.register_event_handler(
            "print_stats_manager:main_stats_changed", self._main_status)
        self.printer.register_event_handler("gcode:request_restart",
                                            self._restarting)

    # ------------------------------------------------------------ start-up
    def _ready(self):
        # Klipper starts whatever the Boxes report.
        try:
            self._start()
        except Exception:
            logging.exception("vo_box_motion: setting up the Box feed failed")
            self.devices = {}

    def _start(self):
        self.armed, self.pushes = None, 0
        autofeed = self.printer.lookup_object("box_autofeed", None)
        self.devices = self._find_devices(autofeed)
        self.missing = any(
            BOX_MCU.match(mcu.get_name()) and mcu not in self.devices
            for mcu in (box_stepper.stepper.get_mcu() for box_stepper
                        in self.owner.motion.hardware.slots.values()))
        self.left_out = {device.number: device.version
                         for device in self.devices.values()
                         if not device.usable}
        for number, version in sorted(self.left_out.items()):
            logging.warning("vo_box_motion: Box %s reports firmware %s, which "
                            "has no Valve Oil Box feed; it isn't fed or "
                            "loaded", number, version)
        for device in self.devices.values():
            if device.usable:
                device.mcu.register_response(
                    lambda params, device=device: self._answer(device, params),
                    "MCB_DONE", device.oid)
                # vo-actor: an arm the Box rejected, sent again while that
                # Box's feed is still armed.
                device.mcu.register_response(
                    lambda params, device=device:
                    self.reactor.register_async_callback(
                        lambda eventtime: self._rejected(device)),
                    "MCB_ERR", device.oid)
        self.polarity = getattr(autofeed, "limit_polarity", 0)
        # What QIDI's relay last read. QIDI's box_autofeed asks the switch for
        # its state five times in the first second after klippy:ready, and
        # each answer reaches _buffer (harness, 2026-12-21, box_autofeed.so
        # on the Max 4, Plus 5, and Smart 5), so a switch that asked before
        # Klipper started is read then.
        self.wants = int(getattr(autofeed, "limit_a_state", 0) or 0)
        # Klipper start: whatever was armed before isn't fed, also on a Box
        # left out, whose firmware has the same stop commands.
        self._stop_devices(list(self.devices.values()))
        if any(device.usable for device in self.devices.values()):
            # vo-actor: a Box slot's filament at the toolhead with no flow and
            # no Box move running; arms that slot's feed, never one geared to
            # the extruder, or stops it once the filament has gone.
            self.reactor.register_timer(
                self._check, self.reactor.monotonic() + CHECK_TIME)

    def _restarting(self, print_time):
        try:
            self.stop()
        except Exception:
            logging.exception("vo_box_motion: stopping the Box feed for a "
                              "restart failed")

    def _find_devices(self, autofeed):
        by_mcu = getattr(autofeed, "_dev_by_mcu", None)
        if not isinstance(by_mcu, dict):
            if self.owner.motion.hardware.slots:
                logging.info("vo_box_motion: QIDI's box_autofeed has no Box "
                             "feed devices; no Box feeds")
            return {}
        devices = {}
        for box_stepper in self.owner.motion.hardware.slots.values():
            mcu = box_stepper.stepper.get_mcu()
            record = by_mcu.get(mcu)
            if mcu in devices or not isinstance(record, dict) \
                    or not isinstance(record.get("oid"), int):
                continue
            match = BOX_MCU.match(mcu.get_name())
            device = FeedDevice(mcu, record["oid"],
                                int(match.group(1)) if match else 0)
            for name, msgformat in COMMANDS.items():
                command = mcu.try_lookup_command(msgformat)
                if command is not None:
                    device.commands[name] = command
            get_status = getattr(mcu, "get_status", None)
            device.version = (get_status() if callable(get_status)
                              else {}).get("mcu_version")
            found = VALVE_OIL_VERSION.search(device.version or "")
            device.usable = (found is not None
                             and int(found.group(1)) >= MIN_REVISION
                             and len(device.commands) == len(COMMANDS))
            devices[mcu] = device
        return devices

    def printer_warnings(self, unsupported=()):
        """vo_printer_warnings' warning for each Box left out, and for a
        box.cfg that sets up no feed. UNSUPPORTED are the Boxes whose
        firmware it already warns this release can't update, with the support
        issue."""
        missing = [{
            "id": "box_feed_missing",
            "level": "warning",
            "title": "box.cfg is missing what the QIDI Box needs to load.",
            "message": "It has no working [box_autofeed] section, so Valve"
                       " Oil doesn't load the Box's slots or feed them during"
                       " a print. " + EMPTY_BOX_CFG,
        }] if self.missing else []
        return missing + [{
            "id": "box_firmware_not_valve_oil_box%d" % number,
            "level": "warning",
            "title": "Box %d is left out until it has the Valve Oil Box "
                     "firmware." % number,
            "message": "It runs %s, so Valve Oil doesn't load its slots or "
                       "feed them during a print. %s"
                       % (version or "firmware without a version",
                          ("Valve Oil can't update it yet. Open the support "
                           "issue that Box %d's firmware warning links."
                           if number in unsupported else
                           "Run ./box-firmware.sh install --box %d over SSH "
                           "to update it.") % (number,)),
        } for number, version in sorted(self.left_out.items())]

    # ---------------------------------------------------------- the buffer
    def _buffer(self, eventtime, state):
        self.wants = int(int(state) == self.polarity)
        self.pulled_from = None
        if self.wants:
            self.jogged = 0.
        else:
            self.gave_up = self.stuck = None
        if self.armed is not None:
            try:
                self.armed[0].send("set_limit", self.wants)
            except Exception:
                logging.exception("vo_box_motion: relaying the buffer failed")

    def _answer(self, device, params):
        # MCU replies arrive on Klipper's serial thread.
        params = dict(params)
        # vo-actor: a push of the armed feed that ended; _cant_feed pauses the
        # print only while printing, after eight in a row left the buffer
        # asking with filament at the slot's inlet.
        self.reactor.register_async_callback(
            lambda eventtime: self._done(device, params))

    def _done(self, device, params):
        """MCB_DONE: a push ended, with the buffer signal it ended on."""
        if self.armed is None or self.armed[0] is not device:
            return
        if not params.get("limit_state"):
            self.pushes = 0
            return
        self.pushes += 1
        if self.pushes >= WRAP_PUSHES:
            try:
                self._cant_feed()
            except Exception:
                logging.exception("vo_box_motion: stopping a Box that can't "
                                  "feed failed")

    def _rejected(self, device):
        """MCB_ERR: the Box couldn't plan the push it was armed with, and
        feeds nothing until it's armed with one it can."""
        if self.armed is None or self.armed[0] is not device:
            logging.warning("vo_box_motion: Box %d rejected a feed that isn't "
                            "armed any more (MCB_ERR)", device.number)
            return
        slot = self.armed[1]
        speed, accel, length = self.armed_with
        push = "%s mm a push at %s mm/s and %s mm/s²" % (
            length, speed, accel + self.rejected)
        self.rejected += 1
        try:
            if self.rejected <= REJECTED_RETRIES:
                logging.warning("vo_box_motion: Box %d rejected %s's feed, "
                                "%s (MCB_ERR); arming it at %s mm/s²",
                                device.number, slot_label(slot), push,
                                accel + self.rejected)
                self._start_pushes(device, slot)
            else:
                self._cant_plan(device, slot, push)
        except Exception:
            logging.exception("vo_box_motion: arming the feed Box %d rejected "
                              "failed", device.number)

    def _cant_plan(self, device, slot, push):
        """No push near the one set works, so SLOT isn't fed."""
        label = slot_label(slot)
        printing = print_state(self.printer) == "printing" \
            and not self.stopping
        line = ("Box %d can't feed %s with its feed settings, %s. Put its "
                "feed speed, accel, and length back to their defaults in the "
                "Box settings." % (device.number, label, push))
        logging.error("vo_box_motion: %s", line)
        self.gcode.respond_raw("!! " + line)
        self.stop(slot)
        self.gave_up = slot
        if printing:
            self._pause(label)

    def _start_pushes(self, device, slot):
        speed, accel, length = self.armed_with
        step_dist = self.owner.motion.hardware.stepper(slot).get_step_dist()
        device.send("start", int(round(speed / step_dist)),
                    int((accel + self.rejected) / step_dist),
                    int(round(length / step_dist)),
                    FEED_FORWARD, ENABLE_PINS[slot % 4], 1)

    def _cant_feed(self):
        slot = self.armed[1]
        label = slot_label(slot)
        self.stop(slot)
        self.gave_up = slot
        printing = print_state(self.printer) == "printing" \
            and not self.stopping
        runout = self.printer.lookup_object("vo_box_runout_continue", None)
        inlet = runout.inlet_filament(slot) if runout is not None else None
        if not printing:
            logging.info("vo_box_motion: %d pushes left the buffer asking "
                         "for %s with no print running; its feed stopped",
                         WRAP_PUSHES, label)
            # With the inlet clear, the extruder has only the tail to pull.
            if inlet is not False:
                self.stuck = slot
                self.gcode.respond_info(
                    "The Box stopped feeding %s, because its buffer stayed "
                    "empty after %d pushes. Check that its spool turns "
                    "freely, then run VO_BOX_FEED_RETRY."
                    % (label, WRAP_PUSHES))
        elif inlet is False:
            logging.info("vo_box_motion: %d pushes left the buffer asking "
                         "with %s's inlet clear; its feed stopped and the "
                         "toolhead sensor takes the runout",
                         WRAP_PUSHES, label)
        else:
            logging.info("vo_box_motion: %d pushes left the buffer asking "
                         "with filament at %s's inlet; pausing as a tangled "
                         "spool", WRAP_PUSHES, label)
            line = "Code:%s; Message:%s" % (WRAP_CODE, WRAP_MESSAGE)
            logging.info("vo_box_motion: %s", line)
            self.gcode.respond_raw("!! " + line)
            if runout is not None:
                runout.spool_tangled(slot)
            self._pause(label)

    # ------------------------------------------------- a buffer stuck on full
    def _check_silent(self, slot, eventtime):
        """Pause a print whose extruder has pulled more than the buffer and
        the tube hold while the buffer never asked. SLOT is the one loaded."""
        if self.silent is not None:
            return
        if self.owner.engine.flow is not None:
            self.jogged = 0.
        if slot is None or self.armed is None or self.armed[1] != slot \
                or self.wants or self.stopping or not self._free(slot) \
                or print_state(self.printer) != "printing":
            self.pulled_from = None
            return
        extruder = self.printer.lookup_object("extruder")
        position = extruder.find_past_position(
            self.printer.lookup_object("mcu").estimated_print_time(eventtime))
        if self.pulled_from is None:
            self.pulled_from = position
            return
        pulled = position - self.pulled_from
        if pulled <= SILENT_LENGTH + self.jogged \
                + max(0., self.armed_with[2] - SILENT_PUSH):
            return
        runout = self.printer.lookup_object("vo_box_runout_continue", None)
        if runout is not None and runout.inlet_filament(slot) is False:
            self.pulled_from = None
            return
        self.silent = slot
        # vo-actor: a print that runs dry because the buffer never asked; the
        # pause waits for the G-code lock and for the print to still run.
        self.reactor.register_async_callback(
            lambda eventtime: self._pause_silent(slot, pulled))

    def jog(self, slot, moved):
        """SLOT was jogged MOVED mm, negative back toward the spool."""
        if slot == self.loaded_slot():
            self.jogged = max(0., self.jogged + moved)

    def _pause_silent(self, slot, pulled):
        label = slot_label(slot)
        line = SILENT_MESSAGE % (label, pulled)
        logging.info("vo_box_motion: %s", line)
        self.gcode.respond_raw("!! " + line)
        self._pause(label)
        # A print that ended first, or a pause that failed, leaves it printing
        # or over. A timelapse's pause may have cleared it meanwhile.
        self.pulled_from = None
        self.silent = slot if print_state(self.printer) == "paused" else None

    def _pause(self, label):
        # The print stops at its next line.
        try:
            self.printer.lookup_object("vo_print_guard").run_in_print(
                "PAUSE\n\nM400")
        except self.printer.command_error as e:
            logging.error("vo_box_motion: the pause for %s, which its Box "
                          "can't feed, failed: %s", label, e)

    # ------------------------------------------------------ print state
    def _print_changed(self, old, new):
        self.stopping = False
        if new != "paused":
            self.silent = self.pulled_from = None
        if new == "printing":
            self.gave_up = self.stuck = None

    def _main_status(self, old, new):
        self.stopping = new in PRINT_STOPPING

    # -------------------------------------------------------- the loaded slot
    def _check(self, eventtime):
        if self.printer.is_shutdown():
            return self.reactor.NEVER
        try:
            slot = self.loaded_slot()
            self._check_silent(slot, eventtime)
            if slot != self.stuck:
                self.stuck = None
            if slot is None:
                if self.armed is not None \
                        and print_state(self.printer) != "printing" \
                        and self._free(self.armed[1]):
                    logging.info("vo_box_motion: %s has left the toolhead; "
                                 "stopping its feed",
                                 slot_label(self.armed[1]))
                    self.stop(self.armed[1])
            elif slot != self.gave_up and self.usable(slot) \
                    and self._free(slot):
                self.arm(slot, self._free)
        except Exception:
            logging.exception("vo_box_motion: checking the Box feed failed")
        return self.reactor.monotonic() + CHECK_TIME

    def _free(self, slot):
        """Whether no flow or Box move runs, and SLOT isn't geared."""
        motion = self.owner.motion
        return self.owner.engine.flow is None and not motion.queue.busy() \
            and not motion.geared(slot)

    def loaded_slot(self):
        """The Box slot loaded to the toolhead, or None."""
        engine = self.owner.engine
        variables = saved_variables(self.printer)
        match = SLOT_NAME.match(str(variables.get("last_load_slot", "")))
        if match is None or not engine.toolhead_filament():
            return None
        # With the hub clear, the filament at the toolhead may be the external
        # spool's. A print from the Box keeps feeding with a hub sensor that
        # sees nothing.
        if not engine.hub_filament() and not (
                print_state(self.printer) == "printing"
                and str(variables.get("enable_box", 0)).strip() == "1"):
            return None
        slot = int(match.group(1))
        return slot if slot in self.owner.motion.hardware.slots else None

    # ----------------------------------------------------------- commands
    def cmd_FEED_RETRY(self, gcmd):
        if self.stuck is None:
            gcmd.respond_info("The Box's feed isn't stopped.")
            return
        # _check arms it, once no Box move runs.
        self.gave_up = self.stuck = None

    def _retract_slot(self):
        """The slot a retract by hand pulls back too, or None."""
        if print_state(self.printer) == "printing":
            return None
        flow = self.owner.engine.flow
        if flow is not None and not flow.paused:
            return None
        slot = self.loaded_slot()
        # One a failed load left tied to the extruder follows it already.
        if slot is None or self.owner.motion.geared(slot):
            return None
        extruder = self.printer.lookup_object("extruder")
        # Klipper refuses the move with a cold nozzle.
        if not extruder.get_heater().can_extrude:
            return None
        return slot

    def cmd_RETRACT(self, gcmd):
        extruder = self.printer.lookup_object("extruder")
        length = gcmd.get_float("LENGTH", above=0.,
                                maxval=extruder.max_e_dist)
        speed = gcmd.get_float("SPEED", above=0.)
        slot = self._retract_slot()
        if slot is None:
            self.gcode.run_script_from_command(
                "SAVE_GCODE_STATE NAME=%s\nM83\nG1 E-%.5f F%.3f\n"
                "RESTORE_GCODE_STATE NAME=%s"
                % (RETRACT_STATE, length, speed * 60., RETRACT_STATE))
            return
        # As fast as both motors go.
        values = self.owner.values(slot)
        speed = min(speed, extruder.max_e_velocity, values["unload_speed"])
        accel = min(extruder.max_e_accel, values["unload_accel"])
        with self.owner.motion.borrow(slot) as rail:
            rail.pull(length, speed, accel, lambda: False)
        self.owner.loads.record_hub(slot, True)

    # -------------------------------------------------------------- feeds
    def _device(self, slot):
        box_stepper = self.owner.motion.hardware.slots.get(slot)
        if box_stepper is None:
            return None
        return self.devices.get(box_stepper.stepper.get_mcu())

    def usable(self, slot):
        """Whether SLOT's Box is on the Valve Oil Box firmware, so it can be
        fed and loaded."""
        device = self._device(slot)
        return device is not None and device.usable

    def refusal(self, slot):
        """Why SLOT can't be fed or loaded, or None."""
        if self.usable(slot):
            return None
        if self._device(slot) is None:
            return "box.cfg has no working [box_autofeed] for its Box"
        return "its Box isn't on the Valve Oil Box firmware"

    def remedy(self, slot):
        """What gets SLOT loading again after a refusal."""
        if self._device(slot) is None:
            return EMPTY_BOX_CFG
        return "Update the Box firmware to use it."

    def fed(self, slot):
        """Whether a feed is or was last set up on SLOT, by Valve Oil or by
        QIDI's code before Valve Oil took over, so a move of SLOT stops it
        and resets the slot's step clock first."""
        device = self._device(slot)
        return (device is not None and device.bound == slot) \
            or self.owner.motion.hardware.feed_slot(slot)

    def on_box(self, slot):
        """Whether the feed is armed on a slot of SLOT's Box."""
        return self.armed is not None and self.armed[0] is self._device(slot)

    def arm(self, slot, still=None):
        """Feed SLOT from its Box whenever the buffer asks, at the slot's
        FEED_SPEED and FEED_ACCEL for FEED_LENGTH a push. A feed armed on
        another Box stops first; the Valve Oil Box firmware stops one running
        on this Box itself. STILL is asked again after the waits, with SLOT.
        Returns whether it armed."""
        label = slot_label(slot)
        device = self._device(slot)
        if device is None or not device.usable:
            logging.info("vo_box_motion: %s not fed: %s", label,
                         self.refusal(slot))
            return False
        if self.owner.motion.geared(slot):
            logging.info("vo_box_motion: %s not fed: it is geared to the "
                         "extruder", label)
            return False
        values = self.owner.values(slot)
        push = (values["feed_speed"], values["feed_accel"],
                values["feed_length"])
        if self.armed == (device, slot) and self.armed_with == push:
            return True
        if self._switch_off([slot]):
            self.reactor.pause(self.reactor.monotonic()
                               + 2. * FEED_ABORT_SETTLE)
        while self.armed is not None and self.armed[0] is not device:
            self.stop(self.armed[1])
        # A flow or a move may have started during the waits above.
        if still is not None and not still(slot):
            return False
        stepper = self.owner.motion.hardware.stepper(slot)
        device.send("config_stepper", stepper.get_oid())
        device.send("query", 0, QUERY_TICKS, 0, 0)
        device.send("set_limit", self.wants)
        # Before the start, whose rejection may come while it's sent.
        self.armed, device.bound, self.pushes = (device, slot), slot, 0
        self.armed_with, self.rejected = push, 0
        self.pulled_from = None
        self.gave_up = self.stuck = None
        device.stopped = None
        self._start_pushes(device, slot)
        logging.info("vo_box_motion: feeding %s, %s mm a push at %s mm/s and "
                     "%s mm/s²", label, push[2], *push[:2])
        return True

    def stop(self, slot=None):
        """Stop the feed on SLOT's Box, or on every Box, and wait until a
        stopped feed has put its slot's step clock back."""
        if slot is None:
            devices = list(self.devices.values())
        else:
            device = self._device(slot)
            devices = [] if device is None else [device]
        if self.armed is not None and self.armed[0] in devices:
            self.armed, self.pushes = None, 0
        self._stop_devices(devices, slot)

    def _switch_off(self, slots):
        """Switch off in Klipper the motors of SLOTS it has on,
        FEED_ABORT_SETTLE from now; whether there were any. The caller waits
        until that has passed, so it comes before a push or a move switches
        the motor on."""
        stepper_enable = self.printer.lookup_object("stepper_enable")
        found = False
        for slot in slots:
            stepper = self.owner.motion.hardware.stepper(slot)
            enable = stepper_enable.lookup_enable(stepper.get_name())
            if enable.is_motor_enabled():
                enable.motor_disable(stepper.get_mcu().estimated_print_time(
                    self.reactor.monotonic()) + FEED_ABORT_SETTLE)
                found = True
        return found

    def _stop_devices(self, devices, slot=None):
        devices = [device for device in devices
                   if "abort" in device.commands
                   and "set_limit" in device.commands]
        if not devices:
            return
        for device in devices:
            device.send("set_limit", 0)
            device.stopped = self.reactor.monotonic()
        # The aborts switch off the slot each Box was last armed on, which
        # may be from before Klipper started, so SLOT too.
        self._switch_off({s for s in [slot, *(d.bound for d in devices)]
                          if s is not None})
        for _ in range(2):
            for device in devices:
                device.send("abort")
            self.reactor.pause(self.reactor.monotonic() + FEED_ABORT_SETTLE)
