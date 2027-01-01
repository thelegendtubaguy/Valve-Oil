# QIDI Box inserts, hub runs, and tag reads for Valve Oil.
#
# A part of vo_box_motion (design D5, the insert and the tag read; task 3.3),
# installed beside it as vo_box_motion_insert.py. It imports nothing from
# vo_box_motion, which imports it, and reaches everything through the
# BoxMotion object it is given.
#
# The inlet and hub sensors (design D2):
# - An inlet change saves slot<N> 3 with filament and 0 clear, as QIDI's
#   callback did, in any print state (design D9), and so does a slot whose
#   filament went while Klipper was off. An inlet that clears while
#   vo_box_spare_slots ejects the slot is that eject's, and one that clears
#   on the slot a print is printing from goes to the print part
#   (vo_box_motion_print's on_inlet_runout).
# - Filament put in a slot grabs 50 mm at once, through vo_box_spare_slots,
#   which runs the timed grabs and ejects one at a time while printing and
#   together, a moment apart, between prints and while a print is paused. A
#   grab waits while a Box flow or tool change runs.
# - The hub sensor while printing goes to the print part (on_hub), which
#   holds the runout watch.
#
# The run to the hub. Between prints, with tag reads on insertion on
# (auto_read_rfid 1) and the hub clear, each slot inserted between prints
# runs to the hub once every grab has run, one at a time in slot order.
# QIDI's slot_load (harness, 2026-12-21, box_stepper.so on the Max 4, Plus 5,
# Smart 5, and Q2 builds, out/<printer>-t4-hubclear.txt and
# scripts/vo856_insert_probe.py) homes to the hub up to 3000 mm. Once that
# reaches the hub, it backs off 100 mm and homes again up to 300 mm, up to 5
# times, until two homes in a row reach the hub. Then, reached or not, it
# parks 260 mm back. It saves the slot 1 and last_load_slot slot16 when the
# first home and two in a row after it reached the hub, and otherwise saves
# the slot -1 and reports QDE_004_001. Valve Oil homes to the hub once, at
# HUB_SPEED and HUB_ACCEL, and parks PARK_LENGTH back at PARK_SPEED and
# PARK_ACCEL: a load homes to the hub again, so nothing uses the repeats. It
# saves and reports as QIDI's did, on that one home. After a failed run the
# slots after it stay grabbed.
# last_load_slot is left alone while the toolhead sensor sees filament, which
# the stranded-filament rule reads.
# vo_box_hub_slot names the slot while its filament is at the hub.
#
# Tag reads. A read runs the slot to the hub and parks it with its reader
# (Klipper's box_rfid card_reader_<n>, which vo_box_rfid listens to) polling,
# so the spool turns past it and vo_box_rfid can tell its tag from the other
# slot's on the reader, and waits for the read to end, about 30 s for a
# spool without a tag, as QIDI's slot read did. A run that reads a tag goes at
# most READ_SPEED to the hub. A parked slot turns its spool only part of a turn
# on the way, so from the hub it goes back at READ_BACK_SPEED until the read
# ends, up to a full turn, READ_TURN, and parks from there (issue 1060). It
# goes back no further than the shortest run to the hub a grabbed slot made,
# which leaves the filament 50 mm in the slot. The other slot's tag, standing
# at the reader, drowns out the slot's own (issue 933), so a parked slot beside
# the one read first goes CLEAR_LENGTH back when that takes a tag off the
# reader:
# - READ_RFID SLOT=<n>, with the slot's filament at its inlet, the hub clear,
#   and no print running or paused;
# - the start-up read (_VO_BOX_START_UP): with auto_init_detect on and the hub
#   clear, each slot with filament at its inlet, in slot order, stopping at
#   the first that fails,
#   except the slots vo_box_rfid leaves out (their last two reads found no
#   tag and their filament hasn't left the inlet since) and slots on a Box
#   that has no feed or isn't on the Valve Oil Box firmware;
# - the run to the hub after an insert, and RELOAD_ALL's, with
#   auto_read_rfid 1.
#
# At start-up, _VO_BOX_START_UP puts saved slot_sync right, then reads the
# tags, START_UP seconds after Klipper is ready on every printer. QIDI's
# start-up macros ran INIT_BOX_STATE and INIT_RFID_READ after 5 s on the Max 4,
# Plus 5, and Smart 5, and only INIT_RFID_READ, after 0.2 s, on the Q2, so both
# commands do nothing now. slot_sync is put right as INIT_BOX_STATE did
# (harness, 2026-11-23), without arming the feed, which arms itself, and
# without the error that shut Klipper down on a slot_sync that isn't a slot
# name.
#
# RELOAD_ALL FIRST=<n> grabs the slot as an insert does. RELOAD_ALL alone,
# between prints with the hub clear, runs each slot saved 3 or -1 with
# filament at its inlet to the hub in slot order, as QIDI's did.
#
# A Klipper shutdown or restart drops every grab and hub run not yet started,
# and the slot stays saved 3.

import logging

EMPTY, PARKED, AT_INLET, SLOT_FAILED = 0, 1, 3, -1
# Klipper's button state of a Box sensor: 0 with filament.
FILAMENT = 0
EXTERNAL = "slot16"
HUB = "hub"
# vo_box_motion's RUN distance (box_motion.py), and what a flow's record names
# as the end of the move back that reads a tag.
RUN, TAG = "run", "tag"
# How far a run to the hub goes at most, mm, as QIDI's does.
HUB_REACH = 3000.
HUB_RECORD = "vo_box_hub_slot"
HUB_MISSED = ("QDE_004_001", "Slot loading failure, please check the "
              "trigger, please reload %s.")
LEFT_INLET = ("%s's filament left its inlet while its tag was read, so it's "
              "out of the feeder. Push it back into the inlet.")
# A slot's tag read looks every 0.3 s for up to 30 s.
READ_WAIT, READ_POLL = 32., .3
# The fastest a run that reads a tag turns the spool, mm/s: 18 mm between two
# polls. A tag passes the reader in 10 to 30 mm of a turn, and at 150 mm/s the
# spool turns 45 mm between polls, so its tag can go by unseen.
READ_SPEED = 60.
# How fast it goes back from the hub, 9 mm between two polls, since a tag has
# to be read twice.
READ_BACK_SPEED = 30.
# How far back from the hub a read goes at most, mm: a little over one turn,
# 450 to 650 mm (Plus 5, 2026-11-16). At READ_BACK_SPEED it ends within QIDI's
# 30 s. A slot whose distance to the hub is shorter goes back less, and until
# its Box measured one, CLEAR_LENGTH past where it parks.
READ_TURN = 700.
# How far back a parked slot goes, mm, to take its tag off the reader before
# the slot beside it is read. A Bambu Lab tag answered over 65 mm of a Plus 5
# slot's motion (2026-12-26).
CLEAR_LENGTH = 120.
WAIT_STEP = .25
# When the Box's start-up runs, s after Klipper is ready. The tag read holds
# Klipper's G-code queue for up to 30 s a slot, so the other start-up scripts
# go first: Valve Oil's input shaper at 1 s and version line at 6 s, and QIDI's
# INIT_GLOBALS at 5 s.
START_UP = 7.
PRINTING = ("printing", "paused")


def _text(value):
    return str(value if value is not None else "").strip().strip("'\"") \
        .strip()


class InsertMotion:
    # QIDI's commands this part runs instead of QIDI's (design D1), taken at
    # klippy:ready.
    COMMANDS = ("RELOAD_ALL", "READ_RFID", "INIT_RFID_READ", "INIT_BOX_STATE")

    def __init__(self, box):
        self.box = box
        self.engine = box.engine
        self.printer = box.printer
        self.reactor = box.reactor
        self.gcode = box.gcode
        # Slots inserted between prints whose grab may run on to the hub.
        self.idle_inserts = set()
        # Slots waiting for their run to the hub, in slot order, and the slot
        # running.
        self.hub_runs = []
        self.running = None
        self.ticking = False
        for name in self.COMMANDS:
            box.takeover.command(name, getattr(self, "cmd_" + name),
                                 getattr(self, "cmd_%s_help" % (name,)))
        box.motion.hardware.on("inlet", self.on_inlet)
        box.motion.hardware.on("hub", self.on_hub)
        self.gcode.register_command("_VO_BOX_HUB_RUN", self.cmd_HUB_RUN,
                                    desc=self.cmd_HUB_RUN_help)
        self.gcode.register_command("_VO_BOX_START_UP", self.cmd_START_UP,
                                    desc=self.cmd_START_UP_help)
        self.timer = None
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.register_event_handler("klippy:shutdown", self._shutdown)

    # ------------------------------------------------------------- the Box
    def _slots(self):
        return self.box.motion.hardware.slots

    def _variables(self):
        return self.engine.variables()

    def _inlet(self, slot):
        """Whether SLOT's inlet sensor sees filament, None if unknown."""
        state = getattr(self._slots().get(slot), "r_endstop_state", None)
        return None if state is None else state == FILAMENT

    def _spare(self):
        return self.printer.lookup_object("vo_box_spare_slots", None)

    def _reader(self, slot):
        reader = self.printer.lookup_object(
            "box_rfid card_reader_%d" % (slot // 2 + 1,), None)
        return reader if callable(getattr(reader, "start_rfid_read", None)) \
            else None

    def _rfid(self):
        return self.printer.lookup_object("vo_box_rfid", None)

    def _reads_on_insert(self):
        return _text(self._variables().get("auto_read_rfid")) == "1"

    def _save_slot(self, slot, value):
        self.engine.save("slot%d" % (slot,), value)

    def busy(self):
        """Whether a run to the hub runs or waits."""
        return self.running is not None or bool(self.hub_runs)

    def _wake(self):
        if self.timer is None:
            # vo-actor: runs the queued runs to the hub between prints, one
            # at a time through _VO_BOX_HUB_RUN once every grab has run;
            # drops them once a print starts, a Box flow runs, or the hub
            # fills.
            self.timer = self.reactor.register_timer(self._tick,
                                                     self.reactor.NOW)
        else:
            self.reactor.update_timer(self.timer, self.reactor.NOW)

    def save_emptied(self):
        """At klippy:ready, save 0 for each slot whose filament went while
        Klipper was off. Its inlet may have told that before anyone heard."""
        for slot in self._slots():
            if self._inlet(slot) is False:
                try:
                    self._save_slot(slot, EMPTY)
                except Exception:
                    logging.exception("vo_box_motion: saving %s's inlet "
                                      "failed", self.engine.slot_label(slot))

    def _ready(self):
        # vo-actor: Klipper start, once, through _VO_BOX_START_UP; saves
        # slot_sync slot-1 when no slot is loaded, and reads tags only between
        # prints with the hub clear and no Box flow.
        self.reactor.register_timer(
            self._start_up, self.reactor.monotonic() + START_UP)

    def _start_up(self, eventtime):
        if self._slots() and not self.printer.is_shutdown():
            try:
                self.gcode.run_script("_VO_BOX_START_UP")
            except self.printer.command_error as e:
                logging.info("vo_box_motion: the Box's start-up stopped: %s",
                             e)
            except Exception:
                logging.exception("vo_box_motion: the Box's start-up failed")
        return self.reactor.NEVER

    def _shutdown(self):
        self.idle_inserts.clear()
        self.hub_runs = []

    # ------------------------------------------------------------- triggers
    def on_inlet(self, slot, eventtime, state):
        """A slot's inlet sensor changed (Klipper's button state, 0 with
        filament)."""
        label = self.engine.slot_label(slot)
        spare = self._spare()
        try:
            if spare is not None and spare.inlet_changed(slot, state):
                return
        except Exception:
            logging.exception("vo_box_motion: %s inlet check of the eject "
                              "failed", label)
        try:
            self._save_slot(slot, AT_INLET if state == FILAMENT else EMPTY)
        except Exception:
            logging.exception("vo_box_motion: saving %s's inlet failed", label)
        print_state = self.engine.print_state()
        if state == FILAMENT:
            logging.info("vo_box_motion: filament put in %s", label)
            self.grab(slot, idle=print_state not in PRINTING)
            return
        logging.info("vo_box_motion: %s's inlet cleared", label)
        self.idle_inserts.discard(slot)
        if slot in self.hub_runs:
            self.hub_runs.remove(slot)
        try:
            self.box.prints.note_run_out(slot)
        except Exception:
            logging.exception("vo_box_motion: recording that %s ran out "
                              "failed", label)
        if print_state == "printing" and self.engine.loaded_slot() == slot:
            try:
                self.box.prints.on_inlet_runout(slot)
            except Exception:
                logging.exception("vo_box_motion: %s's runout at its inlet "
                                  "failed", label)

    def on_hub(self, eventtime, state):
        """The hub sensor changed (0 with filament)."""
        if self.engine.print_state() != "printing":
            return
        try:
            self.box.prints.on_hub(eventtime, state)
        except Exception:
            logging.exception("vo_box_motion: the hub's runout watch failed")

    # ------------------------------------------------------------ the grab
    def grab(self, slot, idle=False):
        """Grab SLOT's filament 50 mm into the slot, once the slot-move queue
        lets it; IDLE when it was put in between prints, so the grab may run
        on to the hub. False if it isn't grabbed."""
        label = self.engine.slot_label(slot)
        spare = self._spare()
        if spare is None or not self.box.feed.usable(slot):
            logging.info("vo_box_motion: %s not grabbed: %s", label,
                         "vo_box_spare_slots isn't loaded" if spare is None
                         else self.box.feed.refusal(slot))
            return False
        if not spare.queue_grab(slot):
            return False
        if idle:
            self.idle_inserts.add(slot)
        else:
            self.idle_inserts.discard(slot)
        return True

    def grabbed(self, slot):
        """vo_box_spare_slots' grab of SLOT has run: one put in between
        prints runs on to the hub with tag reads on insertion on and the hub
        clear."""
        if slot not in self.idle_inserts:
            return
        self.idle_inserts.discard(slot)
        if not self._reads_on_insert() or self.engine.hub_filament():
            logging.info("vo_box_motion: %s stays grabbed: %s",
                         self.engine.slot_label(slot),
                         "filament is at the hub" if self._reads_on_insert()
                         else "tag reads on insertion are off")
            return
        if slot not in self.hub_runs and slot != self.running:
            self.hub_runs = sorted(self.hub_runs + [slot])
            self._wake()

    # ------------------------------------------------------ the hub runs
    def _refusal(self, slot):
        """Why SLOT can't run to the hub now, or None."""
        if slot not in self._slots():
            return "it isn't a QIDI Box slot"
        refusal = self.box.feed.refusal(slot)
        if refusal is not None:
            return refusal
        state = self.engine.print_state()
        if state in PRINTING:
            return "a print is %s" % (state,)
        if self.engine.flow is not None:
            return "a Box flow is running or paused"
        if self.engine.hub_filament():
            return "filament is at the hub"
        if not self._inlet(slot):
            return "its inlet sensor sees no filament"
        if self.box.motion.geared(slot):
            return "it is geared to the extruder"
        return None

    def _tick(self, eventtime):
        if self.printer.is_shutdown() or self.running is not None \
                or self.ticking or not self.hub_runs:
            return self.reactor.NEVER
        spare = self._spare()
        if spare is not None and spare.grabbing():
            return eventtime + WAIT_STEP
        state = self.engine.print_state()
        why = ("a print is %s" % (state,) if state in PRINTING
               else "a Box flow is running or paused"
               if self.engine.flow is not None
               else "filament is at the hub" if self.engine.hub_filament()
               else None)
        if why is not None:
            logging.info("vo_box_motion: %s not run to the hub: %s",
                         ", ".join(self.engine.slot_label(n)
                                   for n in self.hub_runs), why)
            self.hub_runs = []
            return self.reactor.NEVER
        self.ticking = True
        try:
            # Holds Klipper's G-code queue for the run, as QIDI's RELOAD_ALL
            # did.
            self.gcode.run_script("_VO_BOX_HUB_RUN SLOT=%d"
                                  % (self.hub_runs[0],))
        except self.printer.command_error as e:
            logging.info("vo_box_motion: a run to the hub stopped: %s", e)
            self.hub_runs = []
        except Exception:
            logging.exception("vo_box_motion: a run to the hub failed")
            self.hub_runs = []
        finally:
            self.ticking = False
        return eventtime + WAIT_STEP if self.hub_runs else self.reactor.NEVER

    cmd_HUB_RUN_help = ("Run a grabbed QIDI Box slot to the hub and park it, "
                        "reading its tag")

    def cmd_HUB_RUN(self, gcmd):
        slot = gcmd.get_int("SLOT")
        # Only a run still waiting, once.
        if slot not in self.hub_runs:
            return
        self.hub_runs.remove(slot)
        why = self._refusal(slot)
        if why is None and self._variables().get("slot%d" % (slot,)) \
                not in (AT_INLET, SLOT_FAILED):
            why = "its saved state changed"
        if why is not None:
            logging.info("vo_box_motion: %s not run to the hub: %s",
                         self.engine.slot_label(slot), why)
            return
        if not self.hub_run(slot, read=self._reads_on_insert()):
            self._stop_after(slot)

    def _stop_after(self, slot):
        if self.hub_runs:
            logging.info("vo_box_motion: %s stay grabbed after %s's run to "
                         "the hub failed", ", ".join(
                             self.engine.slot_label(n) for n in self.hub_runs),
                         self.engine.slot_label(slot))
        self.hub_runs = []

    def _check_up(self):
        """Stop a run to the hub between its moves once Klipper shut down."""
        if self.printer.is_shutdown():
            raise self.printer.command_error("Klipper shut down")

    def _clear_reader(self, slot, rfid):
        """Before SLOT's read, pull the slot beside it back CLEAR_LENGTH when
        it's parked and that takes a tag off the reader they share. A tag that
        stays is SLOT's own, and the other slot goes back where it was. A slot
        that isn't parked is left alone: one just inserted is gripped by only
        50 mm."""
        tag = rfid.tag_at_reader(slot)
        other = slot ^ 1
        if tag is None or other not in self._slots() \
                or self._variables().get("slot%d" % (other,)) != PARKED \
                or not self._inlet(other) or self.box.motion.geared(other):
            return
        values = self.box.values(other)
        speed, accel = values["park_speed"], values["park_accel"]
        self.box.motion.move(other, -CLEAR_LENGTH, speed, accel)
        self._check_up()
        cleared = rfid.tag_at_reader(slot) != tag
        if not cleared:
            self.box.motion.move(other, CLEAR_LENGTH, speed, accel)
            self._check_up()
        logging.info("vo_box_motion: a tag was at the reader before %s's "
                     "read; %s %s", self.engine.slot_label(slot),
                     self.engine.slot_label(other),
                     "pulled back %.0f mm to clear it" % (CLEAR_LENGTH,)
                     if cleared else "stays where it was, as it isn't its tag")

    def hub_run(self, slot, read=False):
        """Run SLOT's filament to the hub and park it PARK_LENGTH back,
        reading its tag on the way with READ. True once parked and saved 1;
        False when the hub didn't detect it, with the slot parked, saved -1,
        and QDE_004_001 reported, or when the filament left its inlet. Run
        from a G-code command, with _refusal() None."""
        engine = self.engine
        label = engine.slot_label(slot)
        obj = self.box.motion.hardware.box_stepper(slot)
        values = self.box.values(slot)
        reader = self._reader(slot) if read else None
        rfid = self._rfid() if reader is not None else None
        hub_speed, park_speed = values["hub_speed"], values["park_speed"]
        if reader is not None:
            hub_speed = min(hub_speed, READ_SPEED)
            park_speed = min(park_speed, READ_SPEED)
        back_speed = min(park_speed, READ_BACK_SPEED)
        grabbed = self._variables().get("slot%d" % (slot,)) == AT_INLET
        out = False
        self.running = slot
        self.box.recorder.begin("hub", slot)
        try:
            if rfid is not None:
                self._clear_reader(slot, rfid)
            started = self.reactor.monotonic()
            if reader is not None:
                reader.start_rfid_read(obj)
            if rfid is not None:
                rfid.spool_turns(slot, (hub_speed, values["hub_accel"]),
                                 (back_speed, values["park_accel"]))
            logging.info("vo_box_motion: running %s to the hub%s", label,
                         ", reading its tag" if reader is not None else "")
            with self.box.motion.borrow(slot) as rail:
                run = rail.home(HUB, HUB_REACH, hub_speed,
                                values["hub_accel"])
                reached, back = run.triggered, 0.
                if reached:
                    engine.save(HUB_RECORD, "slot%d" % (slot,))
                    if grabbed and run.moved > values["park_length"]:
                        self.box.measure(RUN, slot, run.moved)
                self._check_up()
                if reached and self._reading(reader):
                    back = self._read_back(rail, slot, reader, back_speed,
                                           values["park_accel"])
                    out = not self._inlet(slot)
                if not self._reading(reader):
                    park_speed = values["park_speed"]
                if not out:
                    rail.move(back - values["park_length"], park_speed,
                              values["park_accel"])
            if not reached:
                self.box.recorder.paused(None, dict(
                    zip(("code", "message"),
                        (HUB_MISSED[0], HUB_MISSED[1] % (label,)))))
                self.box.recorder.end("failed")
            elif out:
                self.box.recorder.paused(None, {"message": LEFT_INLET
                                                % (label,)})
                self.box.recorder.end("failed")
            self.box.recorder.finished()
        except Exception:
            self.box.recorder.end("failed")
            raise
        finally:
            if rfid is not None:
                rfid.spool_stopped(slot)
            self.running = None
            if self.hub_runs:
                self._wake()
        if self._variables().get(HUB_RECORD) == "slot%d" % (slot,):
            engine.save(HUB_RECORD, "")
        if out:
            # Its inlet clearing saved it empty.
            self.gcode.respond_raw("!! " + LEFT_INLET % (label,))
            return False
        if not reached:
            self._save_slot(slot, SLOT_FAILED)
            code, message = HUB_MISSED
            line = "Code:%s; Message:%s" % (code, message % (label,))
            logging.info("vo_box_motion: %s", line)
            self.gcode.respond_raw("!! " + line)
            return False
        self._save_slot(slot, PARKED)
        if not engine.toolhead_filament():
            engine.save_none_loaded()
        logging.info("vo_box_motion: %s parked %s mm behind the hub", label,
                     values["park_length"])
        while self._reading(reader) \
                and self.reactor.monotonic() < started + READ_WAIT:
            engine.wait(READ_POLL)
        return True

    @staticmethod
    def _reading(reader):
        """Whether READER's slot read still runs."""
        return getattr(reader, "read_rfid_timer", None) is not None

    def _read_back(self, rail, slot, reader, speed, accel):
        """Pull SLOT back from the hub until READER's read ends, up to a full
        turn of the spool or as far as the slot still holds the filament. It
        also stops if the inlet clears. Returns how far it went."""
        room = self.box.behind_hub(slot)
        if room is None:
            room = self.box.values(slot)["park_length"] + CLEAR_LENGTH
        limit = min(READ_TURN, room)
        back = rail.back(limit, speed, accel,
                         lambda: not self._reading(reader)
                         or not self._inlet(slot), TAG)
        logging.info("vo_box_motion: %s went %.0f of %.0f mm back from the "
                     "hub for its tag; the read %s",
                     self.engine.slot_label(slot), back, limit,
                     "still runs" if self._reading(reader) else "has ended")
        return back

    # --------------------------------------------------------- tag reads
    def read_tag(self, slot):
        """Read SLOT's tag: run it to the hub and park it, its reader polling
        on the way. Raises a command error saying why when it can't run now.
        True once parked, False when the hub never detected it."""
        why = self._refusal(slot)
        if why is not None:
            raise self.printer.command_error(
                "Box slot %s's tag not read: %s."
                % (self.engine.slot_label(slot), why))
        return self.hub_run(slot, read=True)

    def _slot_param(self, gcmd, name):
        raw = gcmd.get(name).strip().lower()
        number = raw[4:] if raw.startswith("slot") else raw
        if not number.isdigit() or int(number) not in self._slots():
            raise gcmd.error("Unknown QIDI Box slot '%s'" % (raw,))
        return int(number)

    # ------------------------------------------------------------- commands
    cmd_READ_RFID_help = ("Run a QIDI Box slot's filament to the hub and "
                          "back, reading its spool tag")

    def cmd_READ_RFID(self, gcmd):
        self.read_tag(self._slot_param(gcmd, "SLOT"))

    cmd_INIT_RFID_READ_help = ("Does nothing; Valve Oil reads the spool tags "
                               "itself at Klipper start")

    def cmd_INIT_RFID_READ(self, gcmd):
        pass

    cmd_START_UP_help = ("Check the saved QIDI Box state, then read the spool "
                         "tag of each slot with filament, as at Klipper start")

    def cmd_START_UP(self, gcmd):
        self.check_saved_slot()
        self.read_start_up_tags(gcmd)

    def read_start_up_tags(self, gcmd):
        rfid = self._rfid()
        if rfid is not None and rfid.start_up_read_skipped():
            logging.info("vo_box_motion: a Valve Oil install is running; the "
                         "start-up tag read is left out")
            gcmd.respond_info("Valve Oil is installing, so the start-up Box "
                              "tag read is skipped. It runs at the next "
                              "Klipper start.")
            return
        slots = sorted(self._slots())
        if not slots or not self._variables().get("auto_init_detect"):
            return
        why = None
        state = self.engine.print_state()
        if state in PRINTING:
            why = "a print is %s" % (state,)
        elif self.engine.hub_filament():
            why = "filament is at the hub"
        elif self.engine.flow is not None:
            why = "a Box flow is running or paused"
        if why is not None:
            logging.info("vo_box_motion: start-up tag read not run: %s", why)
            gcmd.respond_info("The start-up Box tag read didn't run because "
                              "%s." % (why,))
            return
        left_out = rfid.start_up_left_out() if rfid is not None else []
        if left_out:
            gcmd.respond_info(
                "The start-up Box tag read leaves out %s. The last reads "
                "found no spool tag, and the filament hasn't left the slot "
                "since. If you changed a spool there with the printer off, "
                "read its tag from the slot." % (", ".join(
                    self.engine.slot_label(n) for n in left_out),))
        reads = [slot for slot in slots
                 if self._inlet(slot) and slot not in left_out
                 and self.box.feed.usable(slot)]
        if not reads:
            return
        gcmd.respond_info("The start-up Box tag read is running. Klipper "
                          "stays busy until it finishes, about 30 s for each "
                          "slot with filament whose tag it can't read.")
        start = self.reactor.monotonic()
        if rfid is not None:
            rfid.init_read = True
        try:
            for slot in reads:
                why = self._refusal(slot)
                if why is not None:
                    logging.info("vo_box_motion: start-up tag read stops at "
                                 "%s: %s", self.engine.slot_label(slot), why)
                    break
                if not self.hub_run(slot, read=True):
                    break
        finally:
            if rfid is not None:
                rfid.init_read = False
        gcmd.respond_info("The start-up Box tag read finished after %.0f s."
                          % (self.reactor.monotonic() - start,))

    cmd_INIT_BOX_STATE_help = ("Does nothing; Valve Oil checks the saved Box "
                               "state itself at Klipper start")

    def cmd_INIT_BOX_STATE(self, gcmd):
        pass

    def check_saved_slot(self):
        """Save slot_sync slot-1 unless a Box slot is loaded through the hub to
        the toolhead. A Box flow under way saves it itself."""
        engine = self.engine
        if not self._slots() or engine.flow is not None:
            return
        variables = self._variables()
        synced = variables.get("slot_sync", "slot-1")
        if synced == "slot-1":
            return
        loaded = variables.get("last_load_slot") or EXTERNAL
        number = engine.slot_number(loaded)
        if engine.slot_number(synced) is None:
            why = "slot_sync %r isn't a slot" % (synced,)
        elif not engine.hub_filament() or not engine.toolhead_filament():
            why = "no filament is loaded through the hub"
        elif loaded == EXTERNAL:
            return
        elif number is None \
                or number >= int(variables.get("box_count") or 0) * 4:
            why = "last_load_slot %r isn't a Box slot" % (loaded,)
        else:
            # QIDI's re-armed the feed here; Valve Oil's arms itself.
            return
        logging.info("vo_box_motion: slot_sync cleared at start-up: %s", why)
        engine.save("slot_sync", "slot-1")

    cmd_RELOAD_ALL_help = ("Grab a QIDI Box slot's filament (FIRST=<n>), or "
                           "run every inserted slot to the hub")

    def cmd_RELOAD_ALL(self, gcmd):
        first = gcmd.get("FIRST", None)
        state = self.engine.print_state()
        if first is not None:
            # QIDI's inlet callback sent it from a reactor callback, where an
            # error stops Klipper, so a bad slot is only answered.
            number = first.strip()
            slot = int(number) if number.isdigit() else None
            if slot not in self._slots():
                gcmd.respond_info("Unknown QIDI Box slot '%s'" % (first,))
            elif self._inlet(slot):
                self.grab(slot, idle=state not in PRINTING)
            return
        if state in PRINTING:
            gcmd.respond_info("Box slots don't run to the hub while a print "
                              "is %s." % (state,))
            return
        slots = [slot for slot in sorted(self._slots())
                 if self._variables().get("slot%d" % (slot,))
                 in (AT_INLET, SLOT_FAILED) and self._inlet(slot)]
        read = self._reads_on_insert()
        for slot in slots:
            why = self._refusal(slot)
            if why is not None:
                gcmd.respond_info("Box slot %s not run to the hub: %s."
                                  % (self.engine.slot_label(slot), why))
                return
            if slot in self.hub_runs:
                self.hub_runs.remove(slot)
            if not self.hub_run(slot, read=read):
                return
