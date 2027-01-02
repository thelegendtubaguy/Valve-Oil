# QIDI Box feed of the loaded slot, for Valve Oil's vo_box_motion.
#
# Valve Oil's host code drives the Box's own feed on the Valve Oil Box
# firmware, in place of QIDI's box_autofeed (design D6):
#
# - Each Box MCU has one feed device, which Klipper's box_autofeed sets up. It
#   is bound to the loaded slot and armed, and then the Box pushes that slot
#   one FEED_LENGTH at FEED_SPEED and FEED_ACCEL whenever the buffer asks, and
#   again while it still asks. The commands and their values are QIDI's
#   (harness, 2026-12-21, box_autofeed.so on the Max 4 01.01.07.01).
# - The Box plans a push's ramps as it's armed, and can't for some speeds,
#   accelerations, and lengths: a ramp too fast for its acceleration runs out
#   of its 1024 chunks, and one that ends 1 to 7 steps short never ends. It
#   then answers MCB_ERR and feeds nothing. vo_box_motion's bounds leave only
#   the second, which a slightly higher acceleration clears, at most 4 mm/s²
#   (scripts/check_box_firmware.py), so it's armed again with one. klippy.log
#   has every rejection. A feed still rejected after 10 tries is an error on
#   the console and pauses a print, which would otherwise run the buffer empty.
# - The buffer switch (PB0 on the last Box) reads 0 while it asks, and is
#   relayed to the armed Box.
# - A feed is stopped by telling the Box the buffer wants no feed, then
#   aborting twice, each time waiting for the Box to put a stopped feed's step
#   clock back.
# - The Box switches the slot motor itself without telling Klipper: on for each
#   push, and off as it's armed, after each push, and on every abort, armed or
#   not (openspec/observations/qidi-box/hardware-and-protocols.md, "Slot motor
#   enable pins"). Klipper switches on only a motor it has as off, so arming
#   and stopping switch the slot off in Klipper too, and its next move
#   switches it on.
# - Whenever a slot's filament is at the toolhead the feed is armed on it,
#   printing, paused, or between prints, since any extrusion draws from the
#   buffer. A load arms it once the extruder has the filament. A check each
#   second arms it otherwise, such as after Klipper starts, after a jog, or
#   with a new feed setting. Only a load, unload, or another move of the Box
#   holds it off.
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
#   the extruder, which hid such a switch. So each check measures how far the
#   extruder has pulled while printing since the buffer last asked or filled,
#   the feed was last armed, or a flow or Box move last ran, and past 50 mm it
#   pauses the print. vo_load_alert reports the pause as `box_buffer`, and the
#   UIs say how to check the buffer. A working buffer asked within 28 mm of a
#   load's end and 22 mm of filling (flow records, Max 4 and Plus 5,
#   2026-12-31). A push longer than the default and a jog toward the toolhead
#   overfill it, so they add what they push. The pull is the motor's own
#   position, since the queued one runs seconds ahead. The feed stays armed, so
#   the Box pushes as soon as the switch asks, also while paused. A resume
#   measures again. With the slot's inlet clear, the extruder pulls the tail
#   freely and nothing is measured.
# - The Box only pushes, so a retract by hand (VO_RETRACT LENGTH= SPEED=, the
#   UIs' Retract) turns the loaded slot's and the extruder's motors together,
#   as an unload does. The slot pulls back as far and as fast, and the buffer
#   keeps what it held. With no Box slot loaded, or while a print prints, the
#   extruder retracts alone.
#
# A Box not on the Valve Oil Box firmware gets no feed. QIDI's 02.03.01.21
# has the same USB name, so the Box monitor can't keep it out of box.cfg. Its
# reported version tells them apart, and firmware without the feed commands
# has none to arm. vo_printer_warnings warns about such a Box, and Klipper
# still starts. A box.cfg edited out of the layout the Box monitor keeps can
# lack [box_autofeed], and then no Box has a feed device. Its slots aren't fed
# or loaded either, and the warning says box.cfg is why (issue #1000).
#
# vo_klippy.so decides all of that (rust/crates/vo-klippy/src/box_feed.rs).
# This module tells it what happens and how the printer stands, and carries out
# the steps it gives. Without the library no Box is fed or loaded.

import json
import logging

from . import box_autofeed
from .vo_printer_state import print_state, saved_variables

vo_klippy = box_autofeed.vo_klippy
# The Box puts a stopped feed's saved step clock back 10 ms after an abort, and
# Klipper's own switching of a motor comes this long after it's asked, s.
SETTLE = .1
CHECK_TIME = 1.
NO_LIBRARY = ("Klipper's vo_klippy.so can't be used",
              "Restart the printer, then update Valve Oil if it stays so.")
SLOTS = 4


class BoxFeed:
    def __init__(self, owner):
        self.owner = owner
        self.printer = owner.printer
        self.reactor = self.printer.get_reactor()
        self.gcode = owner.gcode
        self.hardware = owner.motion.hardware
        # The library and its state, None without it
        self.native = self.state = None
        # Each Box's feed device, by Box, and what the library last said: the
        # slot that is fed, the one that is stuck, the one whose buffer never
        # asked, each Box's bound slot, and whether each Box is fed.
        self.devices = {}
        self.view = {"armed": None, "stuck": None, "silent": None, "wants": 0,
                     "bound": [], "fed": []}
        self.gcode.register_command(
            "VO_RETRACT", self.cmd_RETRACT,
            desc="Retract LENGTH mm at SPEED mm/s, and the loaded QIDI Box "
                 "slot with it")
        self.gcode.register_command(
            "VO_BOX_FEED_RETRY", self.cmd_FEED_RETRY,
            desc="Feed the loaded QIDI Box slot again after its Box stopped")
        self.hardware.on("buffer", self._buffer)
        # After vo_box_motion's own, which finds the Box slots.
        # vo-actor: Klipper start; stops every Box's feed, and no slot moves
        # or is bound to a feed yet, so it switches no motor off.
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.register_event_handler(
            "print_stats:printer_stats_changed", lambda old, new:
            self._happened("print_state", state=new))
        self.printer.register_event_handler(
            "print_stats_manager:main_stats_changed", lambda old, new:
            self._happened("print_status", status=new))
        self.printer.register_event_handler("gcode:request_restart",
                                            self._restarting)

    # ------------------------------------------------------------ start-up
    def _ready(self):
        # Klipper starts whatever the Boxes report.
        try:
            self._start()
        except Exception:
            logging.exception("vo_box_motion: setting up the Box feed failed")
            self.native = None

    def _start(self):
        self.native = vo_klippy.get_lib()
        if self.native is None:
            return
        ffi, lib = self.native
        size = lib.vo_box_feed_bytes()
        # uint64_t for 8-byte alignment
        self.state = ffi.new("uint64_t[]", (size + 7) // 8)
        if lib.vo_box_feed_init(self.state, size) != 0:
            raise ValueError("vo_box_feed_init failed")
        autofeed = self.printer.lookup_object("box_autofeed", None)
        self.devices = getattr(autofeed, "devices", {})
        slots = self.hardware.slots
        boxes = [self.devices.get(box) for box in
                 range(max(slots, default=-1) // SLOTS + 1)]
        self.versions = ["" if device is None else device.version()
                         for device in boxes]
        self._run("start", polarity=getattr(autofeed, "polarity", 0), on=self._motors_on(), boxes=[
            {"number": self.hardware.box_number(box), "version": version,
             "has_feed": device is not None,
             "can_feed": device is not None and device.has_all(),
             "can_stop": device is not None
             and {"abort", "set_limit"} <= device.commands.keys()}
            for box, (device, version) in enumerate(
                zip(boxes, self.versions))])
        for box, fed in enumerate(self.view["fed"]):
            if fed:
                self._listen(box, boxes[box])
        if any(self.view["fed"]):
            # vo-actor: a Box slot's filament at the toolhead with no flow and
            # no Box move running; arms that slot's feed, never one geared to
            # the extruder, or stops it once the filament has gone.
            self.reactor.register_timer(
                self._check, self.reactor.monotonic() + CHECK_TIME)

    def _listen(self, box, device):
        device.listen("MCB_DONE", lambda params: self._later(
            "pushed", box=box, asks=bool(params.get("limit_state"))))
        device.listen("MCB_ERR", lambda params: self._later(
            "rejected", box=box))

    def _later(self, what, **facts):
        """_happened() for a reply, which comes on Klipper's serial thread."""
        # vo-actor: a push of the armed feed that ended, which pauses the
        # print only while printing, after eight in a row left the buffer
        # asking with filament at the slot's inlet; or an arm the Box
        # rejected, sent again while that Box's feed is still armed.
        self.reactor.register_async_callback(
            lambda eventtime: self._happened(what, **facts))

    def _restarting(self, print_time):
        try:
            self.stop()
        except Exception:
            logging.exception("vo_box_motion: stopping the Box feed for a "
                              "restart failed")

    # --------------------------------------------------------- the library
    def _tell(self, what, step=1., **facts):
        """What follows from WHAT, with the printer's state."""
        ffi, lib = self.native
        facts.setdefault("state", print_state(self.printer))
        call = json.dumps(dict(facts, do=what)).encode()
        out = ffi.new("uint8_t[]", 16384)
        count = lib.vo_box_feed(self.state, call, len(call), step, out,
                                len(out))
        if count < 0:
            raise ValueError("vo_box_feed gave %d for %s" % (count, what))
        answer = json.loads(ffi.buffer(out, count)[:])
        self.view = answer["view"]
        return answer

    def _run(self, what, **facts):
        answer = self._tell(what, **facts)
        for name, *values in answer["do"]:
            getattr(self, "_do_" + name)(*values)
        return answer

    def _happened(self, what, **facts):
        """_run() for an event, whose errors are only logged."""
        if self.native is None:
            return
        try:
            if what == "pushed":
                facts["inlet"] = self._inlet()
            self._run(what, on=self._motors_on(), **facts)
        except Exception:
            logging.exception("vo_box_motion: the Box feed's %s failed", what)

    # The steps the library gives.
    def _do_send(self, box, name, values):
        self.devices[box].send(name, *values)

    def _do_bind(self, slot):
        self.devices[slot // SLOTS].send(
            "bind", self.hardware.stepper(slot).get_oid())

    def _do_off(self, slots):
        """Switch SLOTS' motors off in Klipper, SETTLE from now, before a push
        or a move switches one on."""
        for slot in slots:
            stepper = self.hardware.stepper(slot)
            self._enable(stepper).motor_disable(
                stepper.get_mcu().estimated_print_time(
                    self.reactor.monotonic()) + SETTLE)

    def _do_wait(self, seconds):
        self.reactor.pause(self.reactor.monotonic() + seconds)

    def _do_info(self, text):
        logging.info("vo_box_motion: %s", text)

    def _do_warning(self, text):
        logging.warning("vo_box_motion: %s", text)

    def _do_error(self, text):
        logging.error("vo_box_motion: %s", text)

    def _do_say(self, text):
        self.gcode.respond_info(text)

    def _do_raw(self, text):
        self.gcode.respond_raw(text)

    def _do_tangled(self, slot):
        runout = self.printer.lookup_object("vo_box_runout_continue", None)
        if runout is not None:
            runout.spool_tangled(slot)

    def _do_pause(self, slot):
        # The print stops at its next line.
        try:
            self.printer.lookup_object("vo_print_guard").run_in_print(
                "PAUSE\n\nM400")
        except self.printer.command_error as e:
            logging.error("vo_box_motion: the pause for slot %d, which its "
                          "Box can't feed, failed: %s", slot, e)

    def _do_pause_silent(self, slot, line):
        # vo-actor: a print that runs dry because the buffer never asked; the
        # pause waits for the G-code lock and for the print to still run.
        self.reactor.register_async_callback(
            lambda eventtime: self._pause_silent(slot, line))

    def _pause_silent(self, slot, line):
        self._do_info(line)
        self._do_raw("!! " + line)
        self._do_pause(slot)
        self._happened("silent_paused", slot=slot)

    def _do_arm(self, slot):
        self.arm(slot, self._is_free)

    # ------------------------------------------------------- the printer
    def _enable(self, stepper):
        return self.printer.lookup_object("stepper_enable").lookup_enable(
            stepper.get_name())

    def _motors_on(self):
        return [slot for slot in self.hardware.slots if self._enable(
            self.hardware.stepper(slot)).is_motor_enabled()]

    def _geared(self):
        return [slot for slot in self.hardware.slots
                if self.owner.motion.geared(slot)]

    def _is_busy(self):
        return self.owner.engine.flow is not None \
            or self.owner.motion.queue.busy()

    def _is_free(self, slot):
        """Whether no flow or Box move runs, and SLOT isn't geared."""
        return not self._is_busy() and not self.owner.motion.geared(slot)

    def _inlet(self):
        """Whether filament is at the fed slot's inlet, or None."""
        armed = self.view["armed"]
        runout = self.printer.lookup_object("vo_box_runout_continue", None)
        if armed is None or runout is None:
            return None
        return runout.inlet_filament(armed)

    def _pull_facts(self, eventtime):
        """Where the extruder's motor is, mm, while a fed slot prints."""
        if self.view["armed"] is None \
                or print_state(self.printer) != "printing":
            return {}
        mcu = self.printer.lookup_object("mcu")
        extruder = self.printer.lookup_object("extruder")
        return {"extruder": extruder.find_past_position(
                    mcu.estimated_print_time(eventtime)),
                "inlet": self._inlet()}

    def _loaded_facts(self):
        """What tells which slot is loaded to the toolhead."""
        engine, variables = self.owner.engine, saved_variables(self.printer)
        return {"last": str(variables.get("last_load_slot", "")),
                "uses_box": str(variables.get("enable_box", 0)).strip()
                == "1",
                "toolhead": engine.toolhead_filament(),
                "hub": engine.hub_filament()}

    # ---------------------------------------------------------- the events
    def _buffer(self, eventtime, state):
        self._happened("buffer", reading=int(state))

    def _check(self, eventtime):
        if self.printer.is_shutdown():
            return self.reactor.NEVER
        try:
            facts = dict(self._loaded_facts(), **self._pull_facts(eventtime))
        except Exception:
            logging.exception("vo_box_motion: checking the Box feed failed")
        else:
            self._happened("check", busy=self._is_busy(),
                           flow=self.owner.engine.flow is not None,
                           geared=self._geared(), **facts)
        return self.reactor.monotonic() + CHECK_TIME

    def jog(self, slot, moved):
        """SLOT was jogged MOVED mm, negative back toward the spool."""
        self._happened("jog", slot=slot, moved=moved, **self._loaded_facts())

    # ----------------------------------------------------------- commands
    def cmd_FEED_RETRY(self, gcmd):
        self._happened("retry")

    def cmd_RETRACT(self, gcmd):
        if self.native is None:
            raise gcmd.error("VO_RETRACT needs Klipper's vo_klippy.so")
        extruder = self.printer.lookup_object("extruder")
        flow = self.owner.engine.flow
        answer = self._tell(
            "retract", line=gcmd.get_commandline(),
            params=gcmd.get_command_parameters(),
            longest=str(extruder.max_e_dist), geared=self._geared(),
            runs_flow=flow is not None and not flow.paused,
            is_hot=extruder.get_heater().can_extrude, **self._loaded_facts())
        if "fail" in answer:
            raise gcmd.error(answer["fail"])
        if "run" in answer:
            self.gcode.run_script_from_command(answer["run"])
            return
        pull = answer["pull"]
        slot = pull["slot"]
        # As fast as both motors go.
        values = self.owner.values(slot)
        with self.owner.motion.borrow(slot) as rail:
            rail.pull(float(pull["length"]),
                      min(float(pull["speed"]), extruder.max_e_velocity,
                          values["unload_speed"]),
                      min(extruder.max_e_accel, values["unload_accel"]),
                      lambda: False)
        self.owner.loads.record_hub(slot, True)

    # -------------------------------------------------------------- feeds
    @property
    def armed_slot(self):
        """The slot that is fed, or None."""
        return self.view["armed"]

    @property
    def stuck(self):
        """The slot its Box stopped feeding, while the operator has to be
        told, or None."""
        return self.view["stuck"]

    @property
    def silent(self):
        """The slot a print is pausing or paused for because the buffer never
        asked, or None."""
        return self.view["silent"]

    @property
    def wants(self):
        """1 while the buffer asks for filament, or 0."""
        return self.view["wants"]

    def usable(self, slot):
        """Whether SLOT's Box can be fed and loaded."""
        box = slot // SLOTS
        return self.native is not None and slot in self.hardware.slots \
            and box < len(self.view["fed"]) and self.view["fed"][box]

    def _refusal(self, slot):
        if self.native is None:
            return NO_LIBRARY
        answer = self._tell("refusal", slot=slot)
        return answer.get("why"), answer.get("remedy")

    def refusal(self, slot):
        """Why SLOT can't be fed or loaded, or None."""
        return None if self.usable(slot) else self._refusal(slot)[0]

    def remedy(self, slot):
        """What gets SLOT loading again after a refusal."""
        return self._refusal(slot)[1]

    def printer_warnings(self, unsupported=()):
        """vo_printer_warnings' warning for each Box left out, and for a
        box.cfg that sets up no feed. UNSUPPORTED are the Boxes whose
        firmware it already warns this release can't update, with the support
        issue."""
        if self.native is None:
            return []
        return self._tell("warnings", versions=self.versions,
                          unsupported=sorted(unsupported))["warnings"]

    def fed(self, slot):
        """Whether a feed is or was last set up on SLOT, so a move of SLOT
        stops it and resets the slot's step clock first."""
        return slot in self.view["bound"]

    def on_box(self, slot):
        """Whether the feed is armed on a slot of SLOT's Box."""
        armed = self.view["armed"]
        return armed is not None and armed // SLOTS == slot // SLOTS

    def arm(self, slot, still=None):
        """Feed SLOT from its Box whenever the buffer asks, at the slot's
        FEED_SPEED and FEED_ACCEL for FEED_LENGTH a push. STILL is asked again
        after each wait, with SLOT. Returns whether it armed."""
        if self.native is None or slot not in self.hardware.slots:
            return False
        step = self.hardware.stepper(slot).get_step_dist()
        while True:
            values = self.owner.values(slot)
            answer = self._run(
                "arm", step=step, slot=slot, speed=values["feed_speed"],
                accel=values["feed_accel"], length=values["feed_length"],
                geared=self._geared(), on=self._motors_on())
            if "armed" in answer:
                return answer["armed"]
            # A flow or a move may have started during the waits.
            if still is not None and not still(slot):
                return False

    def stop(self, slot=None):
        """Stop the feed on SLOT's Box, or on every Box, and wait until a
        stopped feed has put its slot's step clock back."""
        if self.native is not None:
            self._run("stop", slot=slot, on=self._motors_on())
