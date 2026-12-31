# Each slot's spool for Valve Oil, in the printer's spool library or Spoolman.
#
# Moonraker charges extrusion to one active spool. This module keeps a spool
# for each QIDI Box slot, and for the external spool, and makes the loaded
# slot's spool the active one whenever the slot QIDI records as loaded
# changes. A loaded slot without a spool makes no spool active, so its
# filament isn't charged to another slot's spool.
#
# Where spools are kept is Moonraker's choice, and shows in the remote method
# it has registered: vo_spool_library_slot for the library on the printer,
# else spoolman_set_active_spool for a Spoolman server. The two have separate
# slots, so a number from one never reaches the other, and a slot that empties
# loses its spool in both. While neither is connected the last one stays, and
# a tag read before either has connected since Klipper started waits for it.
#
# The spool library (LibrarySlots) does its own bookkeeping. This module asks
# it about a slot through vo_spool_library_slot, and Moonraker answers with
# _VO_SPOOL_LIBRARY_TAG: when a tag is read ("find"), when a slot without a
# spool is loaded ("start"), when the operator starts or gives a spool ("new",
# "give"), and when a slot's filament changes ("filament"). Nothing waits for
# an answer. A slot has no spool until there is one, and find, start, and
# filament are asked again after a while. The slots' spools are saved in
# vo_spool_library_spools, 0 for one the operator left without, and the hash
# of each one's tag in vo_spool_library_tags, so a spool with another tag
# never takes over its count. Nothing is written to the console.
#
# A slot whose colors blend along the filament has them in vo_gradient_slot<n>
# too. That counts only while they are the slot's colors, so whatever sets
# other colors ends it. A tag may know fewer colors than the operator gave its
# spool, and never that they blend, so the library's answer to a tag's read
# has the spool's colors, and the slot gets them back.
#
# After a Klipper restart a slot's tag is known by its hash until it's read,
# and the library needs its UID. A spool the operator starts or gives until
# then is saved as "owed" the tag, and gets it at the tag's next read in any
# slot, before the library can answer with the spool the tag had.
#
# The rest is Spoolman's. Its spools are in the saved variable
# vo_spoolman_spools. Clearing the last spool or tag makes no spool active
# too, once Spoolman is connected if it wasn't. After that, with no spools or
# tags saved, the active spool is left alone, as without this module.
#
# Spool tags: vo_box_rfid reports each of QIDI's slot reads with the hash of
# the UID of the tag it accepted (USB Boxes on the Valve Oil Box firmware),
# and vo_usb_tag_reader each tag a USB reader applies to the external spool.
# The tag last read in each slot, and the spool each tag belongs to, are
# saved in vo_spoolman_tags. A spool given to a slot becomes its tag's spool.
# A tag read into a slot gives the slot its spool; a tag with no spool yet
# clears the slot's spool, so the spool that was there isn't charged for the
# new one, and the slot is listed as needing a spool. SPOOL=0 for such a slot
# (Without tracking in both UIs) leaves it without one, saved in
# vo_spoolman_untracked, until the slot reads another tag. A read that finds no
# tag changes no spool, as untagged spools are told apart only by hand.
# A spool is in one slot at a time: giving it to a slot takes it off another.
#
# Empty slots: a Box slot QIDI records going from filled to empty, after an
# eject or with the spool taken out, loses its spool and its tag, so the
# next spool put in, tagged or not, isn't charged to it. The spool stays
# its tag's, so putting it back brings it back. A slot that runs out while
# loaded keeps its spool for the filament still feeding, and loses it when
# the slot fills again or stops being loaded, unless the slot reads a tag
# or is given a spool first. A spool given to an empty slot stays when its
# filament goes in, and a new tag read then becomes that spool's. What each
# slot was last seen holding is saved in vo_spoolman_slot_filament, so this
# holds across restarts. The external spool has no inlet sensor and keeps
# its spool. The library's slots follow the same rules, but only the empty
# ones with a spool are saved, as "given" in vo_spool_library_tags.
#
# Spoolman 0.27 and later link tags to spools by UID. Each read with a tag
# also asks Moonraker's Spoolman component, which the installer patches, for
# the spool Spoolman links that UID to, and Moonraker answers with
# _VO_SPOOL_LIBRARY_TAG. A spool Spoolman names becomes the tag's spool and goes
# to the slot, unless the slot has read again or been given a spool since.
# With no answer, or no spool, the read stands as above. The read's console
# message waits for the answer, up to FIND_TAG_SECONDS, so it isn't
# contradicted a moment later; an answer after that still counts.
#
# VO_SPOOL_LIBRARY SLOT=<n> SPOOL=<id> sets a slot's spool; SPOOL=0 clears
# it. Without SLOT it sets the loaded slot's spool, which is how the
# installer's Moonraker patch passes on a spool picked in Fluidd. NEW=1 starts
# a new spool in the library, and FORGET=<id> takes a deleted spool off its
# slot and tags. With no parameters it lists the spools.
#
# VO_SPOOL_LIBRARY LOCATIONS=1 has each slot's spool show that slot as its
# location in Spoolman. Moonraker's Spoolman component is told whenever the
# slots' spools or the choice change, reads both from this module's status,
# and puts a spool's earlier location back once no slot has it. It reads them
# again itself whenever Klipper or Spoolman connects, so a call it misses
# needs no retry. While the slots are the library's, the status has None for
# the choice, and Moonraker changes no location.

import logging
import os
import re

AUTO_VARIABLE = "vo_spoolman_auto_create"
LOCATIONS_VARIABLE = "vo_spoolman_locations"
SPOOLS_VARIABLE = "vo_spoolman_spools"
TAGS_VARIABLE = "vo_spoolman_tags"
UNTRACKED_VARIABLE = "vo_spoolman_untracked"
FILAMENT_VARIABLE = "vo_spoolman_slot_filament"
FILLED, EMPTY, RAN_OUT = "filled", "empty", "ran out"
# Given its spool while empty, and not read since it filled.
GIVEN, GIVEN_FILLED = "given", "given, filled"
# In FILAMENT_VARIABLE beside the slots, which is all earlier releases read:
# Spoolman's active spool was a slot's, and no slot has a spool now.
CLEAR_ACTIVE = "clear_active"
EXTERNAL_SLOT = 16
SET_ACTIVE_METHOD = "spoolman_set_active_spool"
SLOT_READ_EVENT = "vo_box_rfid:slot_read"
FIND_TAG_METHOD = "vo_spoolman_find_tag"
LOCATIONS_METHOD = "vo_spoolman_locations"
LIBRARY, SPOOLMAN = "library", "spoolman"
LIBRARY_SPOOLS_VARIABLE = "vo_spool_library_spools"
LIBRARY_TAGS_VARIABLE = "vo_spool_library_tags"
LIBRARY_SLOT_METHOD = "vo_spool_library_slot"
GRADIENT_VARIABLE = "vo_gradient_slot%d"
LIBRARY_ACTIVE_METHOD = "vo_spool_library_set_active"
FIND, START, NEW, GIVE, FILAMENT = "find", "start", "new", "give", "filament"
CHOICES = (NEW, GIVE)  # the operator's, never repeated
# How long an answer is waited for before the library is asked again, doubling
# up to the maximum.
ASK_AGAIN_SECONDS, ASK_AGAIN_MAX = 10.0, 60.0
FIND_TAG_SECONDS = 15.0
CHECK_INTERVAL = 0.5
HEX_DIGITS = "0123456789ABCDEF"
LIBRARY_ID = re.compile(r"QF[A-Z][0-9]{2}")
COLOR = re.compile(r"#?([0-9A-Fa-f]{6})")
UNSET = object()


def slot_label(slot):
    """Name a slot the way the QIDI Box card does: slot 5 is 2B."""
    if slot == EXTERNAL_SLOT:
        return "External spool"
    return "%d%s" % (slot // 4 + 1, "ABCD"[slot % 4])


def _slot_number(value):
    if isinstance(value, str) and value.startswith("slot") \
            and value[4:].isdigit():
        number = int(value[4:])
        if 0 <= number <= EXTERNAL_SLOT:
            return number
    return None


def _spool_id(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _hexes(colors):
    """COLORS as RRGGBB, without what isn't one."""
    found = [COLOR.fullmatch(str(color).strip()) for color in colors]
    return [match.group(1).upper() for match in found if match]


def _is_uid(uid):
    return (isinstance(uid, str) and 8 <= len(uid) <= 20 and not len(uid) % 2
            and all(c in HEX_DIGITS for c in uid))


def _filament_state(was, filled, loaded):
    """What a slot last seen holding WAS holds now, and whether its spool was
    taken out. A slot that empties while loaded has run out, and its spool
    counts as taken out once it fills again or stops being loaded."""
    if was in (FILLED, RAN_OUT) and not filled and loaded:
        return RAN_OUT, False
    return FILLED if filled else EMPTY, (was == FILLED and not filled) or was == RAN_OUT


class Request:
    """What the library was asked about a slot, until its answer."""

    def __init__(self, action, sent, spool, tag, unread, filament, again, tries):
        self.read = os.urandom(8).hex()  # None once it has failed
        # What the slot needed, and what was asked for it.
        self.action, self.sent, self.spool = action, sent, spool
        # The tag sent, or the slot's saved one when its UID isn't known.
        self.tag, self.unread = tag, unread
        self.filament, self.again, self.tries = filament, again, tries


class LibrarySlots:
    """The slots' spools in the library on the printer, and what the library
    is asked about them."""

    def __init__(self, owner):
        self.owner = owner
        self.printer = owner.printer
        self.seen = {}  # Box slot -> FILLED, EMPTY, or RAN_OUT
        self.filaments = {}  # slot -> what _saved_filament had for its spool
        # The tag last read in each slot since Klipper started, (hash, UID),
        # and the slots whose tag the library hasn't answered for. Never save
        # or log a UID.
        self.reads = {}
        self.unfound = set()
        self.asked = {}  # slot -> Request
        self.due = owner.reactor.NEVER  # when to ask again

    # ----------------------------------------------------------------- state
    def saved(self):
        """(spool by slot number, its tag's hash by slot number). A spool of 0
        is a slot the operator left without one."""
        variables = self.owner._variables()
        found = []
        for name, kind in ((LIBRARY_SPOOLS_VARIABLE, int), (LIBRARY_TAGS_VARIABLE, str)):
            values = variables.get(name)
            values = values if isinstance(values, dict) else {}
            found.append({_slot_number(key): value for key, value in values.items()
                          if _slot_number(key) is not None and type(value) is kind})
        spools = {slot: spool for slot, spool in found[0].items() if spool >= 0}
        return spools, {slot: tag for slot, tag in found[1].items() if tag and slot in spools}

    def spools(self):
        return {slot: spool for slot, spool in self.saved()[0].items() if spool}

    def _given(self):
        """The slots saved as empty with a spool, for what goes in next."""
        saved = self.owner._variables().get(LIBRARY_TAGS_VARIABLE)
        given = saved.get("given") if isinstance(saved, dict) else None
        return {_slot_number(key) for key in given} - {None} if isinstance(given, list) else set()

    def owed(self):
        """The spool each tag, by hash, goes to at its next read, or 0 for a
        new one, as the spool it was to go to was deleted."""
        saved = self.owner._variables().get(LIBRARY_TAGS_VARIABLE)
        owed = saved.get("owed") if isinstance(saved, dict) else None
        return {tag: spool for tag, spool in owed.items()
                if isinstance(tag, str) and type(spool) is int and spool >= 0} if isinstance(owed, dict) else {}

    def _was(self, slot, spools, seen):
        """What SLOT was last seen holding."""
        return seen.get(slot, FILLED if slot in spools and slot not in self._given() else EMPTY)

    def _save(self, spools, tags, seen=None, owed=None):
        old_spools, old_tags = self.saved()
        old_given, old_owed = self._given(), self.owed()
        seen = self.seen if seen is None else seen
        owed = old_owed if owed is None else owed
        tags = {slot: tag for slot, tag in tags.items() if slot in spools}
        given = {slot for slot in spools if slot != EXTERNAL_SLOT
                 and (seen[slot] == EMPTY if slot in seen else slot in old_given)}
        saved = {"slot%d" % slot: tag for slot, tag in sorted(tags.items())}
        if given:
            saved["given"] = ["slot%d" % slot for slot in sorted(given)]
        if owed:
            saved["owed"] = dict(sorted(owed.items()))
        saves = [(LIBRARY_TAGS_VARIABLE, saved, (tags, given, owed) != (old_tags, old_given, old_owed)),
                 (LIBRARY_SPOOLS_VARIABLE, {"slot%d" % slot: spool for slot, spool in sorted(spools.items())},
                  spools != old_spools)]
        if set(old_spools) - set(spools):
            # Power lost between the two never leaves a spool without its tag.
            saves.reverse()
        for name, value, changed in saves:
            if changed:
                self.owner._save_variable(name, value)

    def _saved_filament(self, slot):
        """(filament ID, colors, whether they blend) as saved for SLOT."""
        variables = self.owner._variables()
        colors, blended = variables.get("color_slot%d" % slot), variables.get(GRADIENT_VARIABLE % slot)
        gradient = (isinstance(colors, list) and isinstance(blended, list) and len(colors) > 1
                    and _hexes(colors) == _hexes(blended))
        return variables.get("filament_slot%d" % slot), colors, gradient

    def _filament(self, slot):
        """The slot's filament for the library, or None when it has none."""
        saved, colors, gradient = self._saved_filament(slot)
        saved = str(saved if saved is not None else "").strip()
        library = saved if LIBRARY_ID.fullmatch(saved) else None
        if library is None and not (saved.isdigit() and int(saved)):
            return None
        kind = name = vendor = color = ""
        # Its text from the filament library, else QIDI's, which has the
        # numbers of earlier firmware and Fluidd's own picker too.
        resolver = self.printer.lookup_object("vo_box_runout_continue", None)
        if resolver is not None:
            try:
                kind, name, vendor, color = resolver.filament(slot, self.owner.reactor.monotonic())
            except Exception:
                logging.exception("vo_spool_library: %s's filament can't be read", slot_label(slot))
        if library is None and not kind:
            return None
        return {"library": library, "vendor": vendor or None, "name": name or None, "material": kind or None,
                "colors": _hexes(colors if isinstance(colors, list) else color.split(",")), "gradient": gradient}

    def _give_colors(self, slot, colors, gradient):
        """Give SLOT, whose tag was just read, the colors its spool has in the
        library, when they are the tag's and more, or blend."""
        now, was = self._saved_filament(slot)[1:]
        now = _hexes(now) if isinstance(now, list) else []
        if len(colors) < 2 or not now or not set(now) <= set(colors) or (now, was) == (colors, gradient):
            return
        # First, so the two are never saved as another look between them.
        if gradient:
            self.owner._save_variable(GRADIENT_VARIABLE % slot, colors)
        elif was:
            self.owner._save_variable(GRADIENT_VARIABLE % slot, [])
        if now != colors:
            self.owner._save_variable("color_slot%d" % slot, colors)
        self.filaments[slot] = self._saved_filament(slot)

    # ------------------------------------------------------------ following
    def follow(self):
        """Take the spool off each Box slot whose filament was taken out."""
        spools, tags = self.saved()
        seen = dict(self.seen)
        loaded = _slot_number(self.owner._variables().get("last_load_slot"))
        for slot in range(EXTERNAL_SLOT):
            filled = self.owner._slot_filled(slot)
            if filled is None:
                continue
            seen[slot], gone = _filament_state(self._was(slot, spools, seen), filled, slot == loaded)
            if gone:
                spools.pop(slot, None)
                self.unfound.discard(slot)
                for held in (self.reads, self.filaments, self.asked, self.owner.held):
                    held.pop(slot, None)
        self._save(spools, tags, seen)
        self.seen = seen  # after a failed save the slot is emptied again
        for slot in spools:
            self.filaments.setdefault(slot, self._saved_filament(slot))

    def read(self, slot, tag, uid):
        """A tag was read in SLOT. Another tag than its spool's is another
        spool, as is any tag once the slot has run out, and on the external
        spool, which nothing sees being changed."""
        if not tag or not _is_uid(uid):
            return
        for other in [other for other, read in self.reads.items() if read[0] == tag and other != slot]:
            del self.reads[other]
            self.unfound.discard(other)
            self._drop_question(other)
        self.reads[slot] = (tag, uid)
        ran_out = self.seen.get(slot) == RAN_OUT
        if ran_out:
            self.seen[slot] = FILLED if self.owner._slot_filled(slot) else EMPTY
        spools, tags = self.saved()
        if slot in spools:
            if tags.get(slot) == tag:
                if not spools[slot]:
                    return  # the operator left this spool without one
            elif tags.get(slot) or ran_out or slot == EXTERNAL_SLOT or not spools[slot]:
                del spools[slot]
                self.filaments.pop(slot, None)
                self._save(spools, tags)
        self.unfound.add(slot)
        self._drop_question(slot)

    def _drop_question(self, slot):
        if slot in self.asked and self.asked[slot].action not in CHOICES:
            del self.asked[slot]

    # --------------------------------------------------------------- asking
    def _needed(self, slot, spools, loaded):
        if slot in self.unfound:
            return FIND
        if slot not in spools:
            return START if slot == loaded else None
        if (spools[slot] and self.seen.get(slot) != RAN_OUT
                and self.filaments.get(slot) != self._saved_filament(slot) and self._filament(slot) is not None):
            return FILAMENT
        return None

    def ask(self):
        """Ask the library what the slots need and it hasn't been asked."""
        self.due = self.owner.reactor.NEVER
        if self.owner.place != LIBRARY:
            return
        now = self.owner.reactor.monotonic()
        spools = self.saved()[0]
        loaded = self.owner.loaded_slot()
        for slot in range(EXTERNAL_SLOT + 1):
            request = self.asked.get(slot)
            if request is None or request.again <= now:
                # One given up on still takes a late answer until another
                # request replaces it.
                action = self._needed(slot, spools, loaded)
                if action is None or not self.send(slot, action):
                    continue
                request = self.asked[slot]
            self.due = min(self.due, request.again)

    def send(self, slot, action, spool=None):
        """Ask the library, returning whether Moonraker took the question."""
        spools, tags = self.saved()
        tag, uid = self.reads.get(slot, (None, None))
        if action == FILAMENT or (action == FIND and slot not in tags):
            spool = spools.get(slot) or None
        before = self.asked.get(slot)
        tries = before.tries + 1 if before is not None and before.action == action else 0
        sent, filament, owed = action, self._filament(slot), self.owed()
        if action == FIND and tag in owed:
            spool = owed[tag] or spool
            sent = GIVE if spool else NEW
            if spool and tries % 2:
                # Giving a deleted spool fails as if the library were away.
                # Asked about its filament, the library says it's gone.
                sent, uid, filament = FILAMENT, None, None
        request = Request(action, sent, spool, tag, tags.get(slot) if tag is None else None,
                          self._saved_filament(slot), self.owner.reactor.monotonic()
                          + min(ASK_AGAIN_SECONDS * 2 ** min(tries, 8), ASK_AGAIN_MAX), tries)
        try:
            self.owner.webhooks.call_remote_method(LIBRARY_SLOT_METHOD, slot=slot, read=request.read, action=sent,
                                                   spool=spool, tag=uid, filament=filament)
        except self.printer.command_error:
            return False  # Moonraker has just disconnected
        self.asked[slot] = request
        return True

    def answer(self, slot, read, spool, failed, colors=(), gradient=False):
        """Moonraker's answer: the slot's spool, or 0 for none, and the
        spool's colors when it has several."""
        request = self.asked.get(slot)
        if request is None or not read or request.read != read:
            return  # superseded
        request.read = None
        if failed or (not spool and request.sent not in (FIND, FILAMENT)):
            if request.action in CHOICES:
                del self.asked[slot]
            return
        if request.action == FIND and request.sent == FILAMENT:
            if not spool:
                self.forget(request.spool)
        else:
            self._take(slot, request, spool)
            if request.sent == FIND and spool and request.filament == self._saved_filament(slot):
                self._give_colors(slot, _hexes(colors), gradient)
        del self.asked[slot]

    def _take(self, slot, request, spool):
        spools, tags = self.saved()
        owed = self.owed()
        # Another tag read since leaves the slot's saved one its old spool.
        unread = request.unread if request.action in CHOICES and tags.get(slot) == request.unread else None
        # A spool is in one slot at a time, and its tag stays its own.
        for other in [other for other, held in spools.items() if (held == spool != 0) != (other == slot)]:
            del spools[other]
            tags.pop(other, None)
            self.filaments.pop(other, None)
        if spool:
            spools[slot] = spool
            self.filaments[slot] = request.filament
            if request.tag:
                tags = {other: tag for other, tag in tags.items() if tag != request.tag}
                tags[slot] = request.tag
                owed.pop(request.tag, None)
            elif unread:
                tags[slot] = unread
                owed[unread] = spool
            filled = self.owner._slot_filled(slot)
            if filled is not None and request.action not in (FIND, FILAMENT):
                # A spool the operator gives an empty slot is the next one put
                # in. One started for a slot that ran out is still feeding.
                self.seen[slot] = FILLED if filled else RAN_OUT if request.action == START else EMPTY
        self._save(spools, tags, owed=owed)
        if self.reads.get(slot, (None,))[0] == request.tag:
            self.unfound.discard(slot)

    # -------------------------------------------------------------- choices
    def without(self, slot):
        """Leave SLOT without a spool until its spool is changed."""
        spools, tags = self.saved()
        spools[slot] = 0
        if slot in self.reads:
            tags[slot] = self.reads[slot][0]
        self._save(spools, tags)
        self.unfound.discard(slot)
        self.asked.pop(slot, None)
        self.filaments.pop(slot, None)

    def forget(self, spool):
        """SPOOL was deleted."""
        spools, tags = self.saved()
        for slot in [slot for slot, held in spools.items() if held == spool]:
            del spools[slot]
            self.filaments.pop(slot, None)
        self._save(spools, tags, owed={tag: 0 if held == spool else held for tag, held in self.owed().items()})

    def reset(self):
        self._save({}, {})
        self.asked.clear()
        self.filaments.clear()
        self.unfound.update(self.reads)


class SpoolLibrary:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.webhooks = self.printer.lookup_object("webhooks")
        self.place = None  # LIBRARY or SPOOLMAN while Moonraker has it
        self.last = None  # the last of them since Klipper started
        # What came in before either was connected: each slot's read, and
        # Spoolman's console messages.
        self.held = {}
        self.unsaid = []
        self.library = LibrarySlots(self)
        # The loaded slot and active spool last sent to each place, which
        # Moonraker keeps apart.
        self.synced = {LIBRARY: UNSET, SPOOLMAN: UNSET}
        # The saved variables the last sync found nothing left to do for.
        # Every save replaces them, so while they are the same object the
        # check twice a second has nothing to do.
        self.settled = None
        self.timer = None
        # Slots whose tag Spoolman was asked about: slot -> [tag, the read's
        # console message, when to stop holding it back], the last two None
        # once that time has passed.
        self.finding = {}
        # Only the current read can link a manual choice. Never save a UID.
        self.reads = {}
        self.requests = {}
        self.gcode.register_command(
            "VO_SPOOL_LIBRARY", self.cmd_VO_SPOOL_LIBRARY,
            desc="Set or list the spool of each QIDI Box slot and the external spool")
        self.gcode.register_command("_VO_SPOOL_LIBRARY_TAG", self.cmd_VO_SPOOL_LIBRARY_TAG)
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.register_event_handler(SLOT_READ_EVENT, self._slot_read)

    def _ready(self):
        self.timer = self.reactor.register_timer(self._check,
                                                 self.reactor.NOW)

    # ----------------------------------------------------------------- place
    def _connected(self, method):
        """Whether Moonraker has METHOD registered. Klipper forgets a closed
        connection's methods only when one is called."""
        methods = getattr(self.webhooks, "_remote_methods", {})
        return any(not connection.is_closed() for connection in methods.get(method, ()))

    def _follow_place(self):
        """Follow where Moonraker keeps spools now."""
        place = (LIBRARY if self._connected(LIBRARY_SLOT_METHOD)
                 else SPOOLMAN if self._connected(SET_ACTIVE_METHOD) else None)
        if place == self.place:
            return
        self.place, self.settled = place, None
        if place is None:
            return
        last, self.last = self.last, place
        held, self.held = self.held, {}
        unsaid, self.unsaid = self.unsaid, []
        logging.info("vo_spool_library: spools are kept in %s", "the library" if place == LIBRARY else "Spoolman")
        self.library.asked.clear()  # its answers went with the connection
        if place == LIBRARY:
            for pending in (self.reads, self.finding, self.requests):
                pending.clear()
            self.synced[LIBRARY] = UNSET
        elif last != SPOOLMAN:
            for message in unsaid:
                self.gcode.respond_info(message)
            for slot, read in held.items():
                self._spoolman_read(slot, *read)
            # Moonraker may have read the status before the slots were
            # Spoolman's.
            self._update_locations()

    def _in_library(self):
        """Whether the slots shown and changed are the library's. Before
        Moonraker has connected they are Spoolman's when it has any."""
        if self.last is None:
            return not self.spools() and not self.tags()[0] and self._auto_weight() is None
        return self.last == LIBRARY

    def _say(self, message):
        """Write MESSAGE to the console if spools are kept in Spoolman."""
        if self.last == SPOOLMAN:
            self.gcode.respond_info(message)
        elif self.last is None:
            self.unsaid.append(message)

    # ----------------------------------------------------------------- state
    def _variables(self):
        save_vars = self.printer.lookup_object("save_variables", None)
        return getattr(save_vars, "allVariables", None) or {}

    def spools(self):
        """Saved spools by slot number, ignoring anything malformed."""
        saved = self._variables().get(SPOOLS_VARIABLE)
        spools = {}
        if isinstance(saved, dict):
            for key, spool in saved.items():
                slot = _slot_number(key)
                if slot is not None and _spool_id(spool):
                    spools[slot] = spool
        return spools

    def tags(self):
        """(spool by tag, tag by slot number) from the saved tags. A slot's
        tag is "" after a read that found none."""
        saved = self._variables().get(TAGS_VARIABLE)
        saved = saved if isinstance(saved, dict) else {}
        links, slots = {}, {}
        if isinstance(saved.get("links"), dict):
            for tag, spool in saved["links"].items():
                if isinstance(tag, str) and tag and _spool_id(spool):
                    links[tag] = spool
        if isinstance(saved.get("slots"), dict):
            for key, tag in saved["slots"].items():
                slot = _slot_number(key)
                if slot is not None and isinstance(tag, str):
                    slots[slot] = tag
        return links, slots

    def untracked(self):
        """The new tag each slot was set to go without a spool for, by
        number. A slot reading another tag asks for a spool again."""
        saved = self._variables().get(UNTRACKED_VARIABLE)
        untracked = {}
        if isinstance(saved, dict):
            for key, tag in saved.items():
                slot = _slot_number(key)
                if slot is not None and isinstance(tag, str) and tag:
                    untracked[slot] = tag
        return untracked

    def _save_untracked(self, untracked):
        if untracked != self.untracked():
            self._save_variable(UNTRACKED_VARIABLE, dict(
                ("slot%d" % slot, tag) for slot, tag in sorted(untracked.items())))

    def filament(self):
        """What each Box slot was last seen holding, by number: FILLED,
        EMPTY, RAN_OUT for a slot that went empty while loaded, or GIVEN or
        GIVEN_FILLED for a slot given its spool while empty and not read
        since it filled."""
        saved = self._variables().get(FILAMENT_VARIABLE)
        seen = {}
        if isinstance(saved, dict):
            for key, state in saved.items():
                slot = _slot_number(key)
                if slot is not None and slot != EXTERNAL_SLOT and state in (FILLED, EMPTY, RAN_OUT, GIVEN, GIVEN_FILLED):
                    seen[slot] = state
        return seen

    def _clear_active(self):
        """Whether Spoolman's active spool is one no slot has any more."""
        saved = self._variables().get(FILAMENT_VARIABLE)
        return isinstance(saved, dict) and saved.get(CLEAR_ACTIVE) is True

    def _save_filament(self, seen, clear=None):
        marked = self._clear_active()
        clear = marked if clear is None else clear
        if seen != self.filament() or clear != marked:
            saved = dict(("slot%d" % slot, state) for slot, state in sorted(seen.items()))
            if clear:
                saved[CLEAR_ACTIVE] = True
            self._save_variable(FILAMENT_VARIABLE, saved)

    def _slot_filled(self, slot):
        """Whether QIDI records SLOT as holding filament, or None when it
        records nothing for it."""
        state = self._variables().get("slot%d" % (slot,))
        return state != 0 if type(state) is int else None

    def _awaiting_tag(self, slot):
        """Whether SLOT was given its spool while empty, has filled since,
        and hasn't been read: a read now is of that spool."""
        return self.filament().get(slot) in (GIVEN, GIVEN_FILLED) and self._slot_filled(slot) is True

    def _chosen(self, slot, spool):
        """SLOT was given SPOOL by hand, or cleared with 0. A spool given
        while it's empty stays when it fills. Either way, a slot that ran
        out keeps what it has when it fills."""
        seen = self.filament()
        filled = self._slot_filled(slot)
        if slot == EXTERNAL_SLOT or filled is None:
            return
        if spool and not filled:
            seen[slot] = GIVEN
        elif seen.get(slot) == RAN_OUT:
            seen[slot] = FILLED if filled else EMPTY
        self._save_filament(seen)

    def _was_read(self, slot, tag):
        """SLOT was read. A tag read in a slot that ran out is the new
        spool's, so filling keeps what it brought. Any read once a slot
        given its spool while empty fills ends the wait for its tag."""
        seen = self.filament()
        filled = self._slot_filled(slot)
        if (seen.get(slot) == RAN_OUT and tag) or (seen.get(slot) in (GIVEN, GIVEN_FILLED) and filled):
            seen[slot] = FILLED if filled else EMPTY
            self._save_filament(seen)

    def _empty(self, slot, spools, links, slots, untracked):
        """Forget what SLOT held, now that it's empty; returns its spool.
        The spool stays its tag's, so putting it back brings it back."""
        spool = spools.pop(slot, None)
        tag = slots.get(slot)
        if spool and tag and tag not in links and spool not in links.values():
            links[tag] = spool
        if tag:
            slots[slot] = ""
        untracked.pop(slot, None)
        for pending in (self.reads, self.finding, self.requests):
            pending.pop(slot, None)
        return spool

    def _follow_filament(self):
        """Clear the spool and tag of each Box slot QIDI records going from
        filled to empty. A loaded slot is cleared once it fills again or
        stops being loaded, so the filament still feeding is charged to its
        spool."""
        seen = self.filament()
        spools = self.spools()
        links, slots = self.tags()
        if not spools and not links and self._auto_weight() is None:
            # Nothing follows the slots. Forget what was seen, so a spool
            # given later isn't cleared for a change made before it.
            self._save_filament({})
            return
        # The slot charged while loaded. QIDI leaves slot_sync naming a slot
        # after unloading it, so it doesn't count.
        loaded = _slot_number(self._variables().get("last_load_slot"))
        untracked = self.untracked()
        now = {}
        cleared = []
        for slot in range(EXTERNAL_SLOT):
            filled = self._slot_filled(slot)
            if filled is None:
                continue
            was = seen.get(slot)
            if was in (GIVEN, GIVEN_FILLED):
                if slot in spools and (filled or was == GIVEN):
                    # Still waiting for the given spool's filament or tag.
                    now[slot] = GIVEN_FILLED if filled else GIVEN
                    continue
                # Its spool went elsewhere, or it emptied before a read.
                was = FILLED if was == GIVEN_FILLED else EMPTY
            now[slot], gone = _filament_state(was, filled, slot == loaded)
            if gone:
                spool = self._empty(slot, spools, links, slots, untracked)
                if spool:
                    cleared.append((slot, spool, filled))
        self._save(spools, (links, slots))
        self._save_untracked(untracked)
        self._save_filament(now)
        for slot, spool, filled in cleared:
            message = "Spoolman: %s %s, so it no longer has spool %d." % (
                slot_label(slot), "has a new spool" if filled else "is empty", spool)
            self._say(message)
            logging.info("vo_spool_library: %s", message)

    def _save_variable(self, name, value):
        save_vars = self.printer.lookup_object("save_variables")
        gcmd = self.gcode.create_gcode_command(
            "SAVE_VARIABLE", "SAVE_VARIABLE",
            {"VARIABLE": name, "VALUE": repr(value)})
        save_vars.cmd_SAVE_VARIABLE(gcmd)

    def _save(self, spools, tags=None):
        old_spools = self.spools()
        old_links = self.tags()[0]
        if ((old_spools or old_links) and not spools and not (old_links if tags is None else tags[0])
                and (self.place != SPOOLMAN or self.synced[SPOOLMAN] is UNSET)):
            # sync() can't clear the active spool now, and would leave it
            # alone after a restart.
            self._save_filament(self.filament(), clear=True)
        if spools != old_spools:
            self._save_variable(SPOOLS_VARIABLE, dict(
                ("slot%d" % slot, spool) for slot, spool in sorted(spools.items())))
            if self._locations():
                self._update_locations()
        if tags is not None and tags != self.tags():
            links, slots = tags
            self._save_variable(TAGS_VARIABLE, {
                "links": dict(sorted(links.items())),
                "slots": dict(("slot%d" % slot, tag) for slot, tag in sorted(slots.items()))})

    def _locations(self):
        """Whether each slot's spool shows the slot as its location."""
        return self._variables().get(LOCATIONS_VARIABLE) is True

    def _update_locations(self):
        try:
            self.webhooks.call_remote_method(LOCATIONS_METHOD)
        except self.printer.command_error:
            pass  # Moonraker reads the slots itself once it connects.

    def loaded_slot(self):
        """The slot QIDI records as feeding the toolhead, or None."""
        variables = self._variables()
        if variables.get("enable_box") != 1:
            return EXTERNAL_SLOT
        if self.printer.lookup_object("box_extras", None) is None:
            return EXTERNAL_SLOT
        # box_extras reports the saved last_load_slot as loaded_slot; read
        # it directly instead of building box_extras' whole status twice a
        # second.
        return _slot_number(variables.get("last_load_slot", "slot16"))

    def needs_spool(self, spools=None, tags=None):
        """Slots holding a tag that belongs to no spool, with no spool given
        and Spoolman's answer no longer awaited, while any slot has a spool
        or any tag belongs to one, or registration is on. A slot set to go
        without a spool for its tag isn't listed."""
        spools = self.spools() if spools is None else spools
        links, slots = self.tags() if tags is None else tags
        if not spools and not links and self._auto_weight() is None:
            return []
        untracked = self.untracked()
        return sorted(slot for slot, tag in slots.items()
                      if tag and tag not in links and slot not in spools
                      and untracked.get(slot) != tag and not self._holding(slot))

    def _holding(self, slot):
        """Whether SLOT's read is still held back for Spoolman's answer."""
        finding = self.finding.get(slot)
        return finding is not None and finding[2] is not None

    # ------------------------------------------------------------ following
    def _check(self, eventtime):
        if self.printer.is_shutdown():
            return self.reactor.NEVER
        for finding in self.finding.values():
            if finding[2] is not None and finding[2] <= eventtime:
                # No answer yet: the read stands as it was made.
                message, finding[1:] = finding[1], [None, None]
                if message:
                    self.gcode.respond_info(message)
        try:
            self._follow_place()
            if self.settled is None or self.settled is not self._variables() or eventtime >= self.library.due:
                self.sync()
        except Exception:
            logging.exception("vo_spool_library: spool sync failed")
        return eventtime + CHECK_INTERVAL

    def sync(self):
        try:
            self._follow_filament()
        except Exception:
            # A failed save leaves the slots as they were; the active spool
            # still follows the loaded slot.
            logging.exception("vo_spool_library: following the slots' filament failed")
        try:
            self.library.follow()
            self.library.ask()
        except Exception:
            logging.exception("vo_spool_library: following the library's slots failed")
            self.library.due = self.reactor.monotonic() + ASK_AGAIN_SECONDS
        variables = self.settled = self._variables()
        if self.place is None:
            return  # _follow_place syncs again once Moonraker connects
        library = self.place == LIBRARY
        spools = self.library.spools() if library else self.spools()
        empty = not library and not spools and not self.tags()[0]
        if empty:
            # No spool or tag is left. From now on the active spool is left
            # alone, as without this module, but the spool this module made
            # active is cleared first: with no binding left, it would keep
            # taking the extrusion.
            if self.synced[SPOOLMAN] is UNSET and not self._clear_active():
                return
            slot = spool = None
        else:
            slot = self.loaded_slot()
            if slot is None:
                return
            spool = spools.get(slot)
            if self.synced[self.place] == (slot, spool):
                return
        self.settled = None
        try:
            self.webhooks.call_remote_method(LIBRARY_ACTIVE_METHOD if library else SET_ACTIVE_METHOD,
                                             spool_id=spool)
        except self.printer.command_error:
            # Moonraker isn't connected; try again on the next check.
            return
        self.synced[self.place] = UNSET if empty else (slot, spool)
        self.settled = variables
        logging.info("vo_spool_library: %s, active spool %s",
                     "no slot has a spool" if empty else "%s loaded" % slot_label(slot), spool)
        if not library:
            try:
                self._save_filament(self.filament(), clear=False)
            except Exception:
                logging.exception("vo_spool_library: the active spool is cleared again after a restart")

    def _give(self, spools, slot, spool):
        """Give SPOOL to SLOT, taking it off any other slot; returns the
        slots it was taken off."""
        moved = sorted(other for other, held in spools.items()
                       if held == spool and other != slot)
        for other in moved:
            del spools[other]
        spools[slot] = spool
        return moved

    def _slot_read(self, slot, tag, uid=None, profile=None):
        """vo_box_rfid's report of QIDI's read of SLOT: the accepted tag's
        hash and its UID as hex, or None for both."""
        if type(slot) is not int or not 0 <= slot <= EXTERNAL_SLOT:
            return
        try:
            self._follow_place()
            self.library.read(slot, tag, uid)
        except Exception:
            logging.exception("vo_spool_library: slot %s's tag read failed", slot_label(slot))
        if self.last == SPOOLMAN:
            self._spoolman_read(slot, tag, uid, profile)
            return
        if self.place is None and (tag or slot not in self.held):
            self.held[slot] = (tag, uid, profile)
        self.sync()

    def _spoolman_read(self, slot, tag, uid, profile):
        try:
            message, linked = self._apply_read(slot, tag)
        except Exception:
            logging.exception("vo_spool_library: slot %s's tag read failed", slot_label(slot))
            return
        for other, read in list(self.reads.items()):
            if other == slot or read[0] == tag:
                del self.reads[other]
                self.finding.pop(other, None)
                self.requests.pop(other, None)
        asked = False
        if isinstance(tag, str) and tag and _is_uid(uid):
            self.reads[slot] = (tag, uid, profile)
            registering = self._auto_weight() is not None
            weight = self._auto_weight() if slot not in self.spools() else None
            # With registration on, a tag that became a spool's is linked in
            # Spoolman too, as when the spool is chosen after a read.
            asked = self._find_tag(slot, message, weight=weight, link=linked if registering else None,
                                   report=True)
        if not asked and message:
            self.gcode.respond_info(message)
        logging.info("vo_spool_library: %s read %s%s", slot_label(slot),
                     "tag %s" % (tag,) if tag else "no tag",
                     "; %s" % (message,) if message else "")
        self.sync()

    def _registration(self):
        """(whether new spools are created, the starting weight in grams or 0 for
        the catalog's), the weight kept while creation is off."""
        saved = self._variables().get(AUTO_VARIABLE)
        saved = saved if isinstance(saved, dict) else {}
        weight = saved.get("weight")
        return saved.get("on") is True, weight if type(weight) is int and 0 <= weight <= 100000 else 0

    def _auto_weight(self):
        # None disables registration. Zero uses only the catalog weight.
        on, weight = self._registration()
        return weight if on else None

    def _find_tag(self, slot, message=None, weight=None, link=None, report=False):
        tag, uid, profile = self.reads[slot]
        request = os.urandom(8).hex()
        try:
            self.webhooks.call_remote_method(FIND_TAG_METHOD, slot=slot, tag=tag, uid=uid,
                                             request=request, profile=profile, weight=weight, link=link,
                                             report=report)
        except self.printer.command_error:
            # Moonraker has no [spoolman] section, isn't connected, or
            # doesn't have the installer's patch.
            return False
        self.requests[slot] = request
        self.finding[slot] = [tag, message, self.reactor.monotonic() + FIND_TAG_SECONDS]
        return True

    def _apply_read(self, slot, tag):
        """Returns the console message, if any, and the spool a new tag
        became the spool of, if it did."""
        awaiting = self._awaiting_tag(slot)
        linked = None
        spools = self.spools()
        links, slots = self.tags()
        previous = slots.get(slot)
        tag = tag if isinstance(tag, str) and tag else ""
        for other in [other for other, held in slots.items() if tag and held == tag]:
            slots[other] = ""
        slots[slot] = tag
        message = None
        if not tag:
            pass
        elif tag in links:
            spool = links[tag]
            if spools.get(slot) != spool:
                moved = self._give(spools, slot, spool)
                message = "Spoolman: %s is spool %d, from its tag%s." % (
                    slot_label(slot), spool,
                    "; taken off %s" % (", ".join(slot_label(s) for s in moved),) if moved else "")
        elif tag == previous and slot in spools:
            # The same tag read again in a slot given its spool before tags
            # were followed: it's that spool's tag.
            links[tag] = spools[slot]
        elif awaiting and slot in spools:
            # The first read of the spool given to the slot while it was
            # empty: it's that spool's tag.
            linked = links[tag] = spools[slot]
            message = "Spoolman: %s's tag is now spool %d's." % (slot_label(slot), linked)
        elif slot in spools:
            message = ("Spoolman: %s has a spool with a new tag, so it's no longer spool %d. "
                       "Choose its spool with Change spool, or VO_SPOOL_LIBRARY SLOT=%d SPOOL=<id>."
                       % (slot_label(slot), spools.pop(slot), slot))
        elif spools or links:
            message = ("Spoolman: %s has a spool with a new tag. Choose its spool with Change spool, "
                       "or VO_SPOOL_LIBRARY SLOT=%d SPOOL=<id>." % (slot_label(slot), slot))
        self._save(spools, (links, slots))
        self._was_read(slot, tag)
        return message, linked

    def _apply_spoolman_tag(self, slot, tag, spool):
        """Spoolman links TAG, read in SLOT, to SPOOL: make SPOOL the tag's
        spool and the slot's. Returns the console message, if any."""
        spools = self.spools()
        links, slots = self.tags()
        if slots.get(slot) != tag:
            return None  # RESET=1, or the tag was read in another slot since
        links[tag] = spool
        message = None
        if spools.get(slot) != spool:
            moved = self._give(spools, slot, spool)
            message = "Spoolman: %s is spool %d, from its tag in Spoolman%s." % (
                slot_label(slot), spool,
                "; taken off %s" % (", ".join(slot_label(s) for s in moved),) if moved else "")
        self._save(spools, (links, slots))
        logging.info("vo_spool_library: Spoolman links %s's tag %s to spool %d", slot_label(slot), tag, spool)
        return message

    def cmd_VO_SPOOL_LIBRARY_TAG(self, gcmd):
        """Moonraker's answer to LIBRARY_SLOT_METHOD, the slot's spool, or to
        FIND_TAG_METHOD, the spool Spoolman links the tag read in SLOT to.
        SPOOL=0 for none."""
        slot = gcmd.get_int("SLOT", minval=0, maxval=EXTERNAL_SLOT)
        if gcmd.get("TAG", None) is None:
            try:
                self.library.answer(slot, gcmd.get("READ", "").lower(), gcmd.get_int("SPOOL", 0, minval=0),
                                    gcmd.get_int("CHECK", 0) != 0, gcmd.get("COLORS", "").split(","),
                                    gcmd.get_int("GRADIENT", 0) != 0)
                self.sync()
            except Exception:
                # An error here would show on the console, or shut Klipper down.
                logging.exception("vo_spool_library: the library's answer for %s failed", slot_label(slot))
            return
        tag = gcmd.get("TAG").lower()
        spool = gcmd.get_int("SPOOL", 0, minval=0)
        finding = self.finding.get(slot)
        request = gcmd.get("READ", "").lower()
        if finding is None or finding[0] != tag or request != self.requests.get(slot):
            return  # superseded, even if the same tag was read again
        del self.finding[slot]
        message = self._apply_spoolman_tag(slot, tag, spool) if spool else None
        self.requests.pop(slot, None)
        if gcmd.get_int("CHECK", 0):
            message = "Spoolman: check the spool and tag for %s in Spoolman before trying again." % slot_label(slot)
        if message or finding[1]:
            gcmd.respond_info(message or finding[1])
        self.sync()

    def get_status(self, eventtime):
        slot = self.loaded_slot()
        library = self._in_library()
        spools = self.library.spools() if library else self.spools()
        on, weight = self._registration()
        return {
            "place": self.place,
            "auto_create": on and not library,
            "starting_weight": weight,
            "locations": None if library else self._locations(),
            "loaded_slot": None if slot is None else "slot%d" % slot,
            "spools": dict(("slot%d" % slot, spool)
                           for slot, spool in spools.items()),
            "tag_reads": {"slot%d" % s: value for s, value in self.requests.items()},
            "needs_spool": [] if library else ["slot%d" % slot for slot in self.needs_spool(spools)],
        }

    # -------------------------------------------------------------- command
    def cmd_VO_SPOOL_LIBRARY(self, gcmd):
        self._follow_place()
        library = self._in_library()
        name = "Spool library" if library else "Spoolman"
        spools = self.spools()
        if gcmd.get_int("RESET", 0, minval=0, maxval=1):
            if library:
                self.library.reset()
                self.sync()
                return
            following = self.synced[SPOOLMAN] is not UNSET
            self.finding.clear()
            self.reads.clear()
            self.requests.clear()
            self._save({}, ({}, {}))
            self._save_untracked({})
            self.sync()
            cleared = following and self.synced[SPOOLMAN] is UNSET
            gcmd.respond_info("Spoolman: cleared every slot's spool and "
                              "every tag's spool. %sThe active spool no "
                              "longer follows the loaded slot."
                              % ("No spool is active. " if cleared else ""))
            return
        locations = gcmd.get_int("LOCATIONS", None, minval=0, maxval=1)
        if locations is not None:
            self._save_variable(LOCATIONS_VARIABLE, locations == 1)
            self._update_locations()
            gcmd.respond_info("Spoolman: %s." % (
                "each slot's spool has the slot as its location" if locations
                else "spools keep their own locations",))
            return
        auto = gcmd.get_int("AUTO_CREATE", None, minval=0, maxval=1)
        weight = gcmd.get_int("WEIGHT", None, minval=0, maxval=100000)
        if auto is not None:
            saved = self._registration()[1] if weight is None else weight
            self._save_variable(AUTO_VARIABLE, {"on": auto == 1, "weight": saved})
            self.requests.clear()
            self.finding.clear()
            self.reads.clear()
            gcmd.respond_info("%s: automatic registration %s%s." % (
                name, "in Spoolman " if library else "", "on" if auto else "off"))
            return
        if weight is not None:
            raise gcmd.error("%s: set the starting weight%s with AUTO_CREATE=1 WEIGHT=<grams>."
                             % (name, " in Spoolman" if library else ""))
        forget = gcmd.get_int("FORGET", None, minval=1)
        if forget is not None:
            if library:
                self.library.forget(forget)
            else:
                self._forget(forget)
            self.sync()
            return
        new = gcmd.get_int("NEW", 0, minval=0, maxval=1)
        if new and not library:
            raise gcmd.error("Spoolman: NEW=1 is for spools kept on the printer. Add the spool in Spoolman.")
        spool = gcmd.get_int("SPOOL", None, minval=0)
        if spool is None and not new:
            gcmd.respond_info(self._library_listing() if library else self._listing(spools))
            return
        slot = gcmd.get_int("SLOT", None, minval=0, maxval=EXTERNAL_SLOT)
        if slot is None:
            slot = self.loaded_slot()
            if slot is None:
                raise gcmd.error("%s: no slot is recorded as loaded; "
                                 "name one with SLOT=" % name)
        if library:
            if new or spool:
                # The slot has the spool once the library answers.
                if self.place != LIBRARY or not self.library.send(slot, NEW if new else GIVE, spool):
                    logging.info("vo_spool_library: %s keeps its spool, as the library isn't connected",
                                 slot_label(slot))
            else:
                self.library.without(slot)
            self.sync()
            return
        links, slots = self.tags()
        untracked = self.untracked()
        waiting = slot in self.needs_spool(spools, (links, slots))
        self.finding.pop(slot, None)
        self.requests.pop(slot, None)
        untracked.pop(slot, None)
        if spool:
            moved = self._give(spools, slot, spool)
            tag = slots.get(slot)
            if tag:
                for other in [t for t, held in links.items() if held == spool]:
                    del links[other]
                links[tag] = spool
            message = "Spoolman: %s is spool %d%s." % (
                slot_label(slot), spool,
                "; taken off %s" % (", ".join(slot_label(s) for s in moved),) if moved else "")
        elif waiting:
            # Without tracking: the slot stops asking for a spool until it
            # reads another tag.
            untracked[slot] = slots[slot]
            message = ("Spoolman: %s goes without a spool. It asks for one again when it reads another tag."
                       % (slot_label(slot),))
        else:
            spools.pop(slot, None)
            message = "Spoolman: %s has no spool." % (slot_label(slot),)
        self._save(spools, (links, slots))
        self._save_untracked(untracked)
        self._chosen(slot, spool)
        self.sync()
        if spool and self._auto_weight() is not None and slot in self.reads:
            self._find_tag(slot, link=spool)
        self.reads.pop(slot, None)
        gcmd.respond_info(message)

    def _forget(self, spool):
        """SPOOL was deleted in Spoolman: no slot or tag has it."""
        spools = self.spools()
        links, slots = self.tags()
        held = [slot for slot, value in sorted(spools.items()) if value == spool]
        self._save({slot: value for slot, value in spools.items() if value != spool},
                   ({tag: value for tag, value in links.items() if value != spool}, slots))
        if held:
            self._say("Spoolman: spool %d was deleted, so %s no longer has it."
                      % (spool, ", ".join(slot_label(slot) for slot in held)))

    def _library_listing(self):
        spools = self.library.spools()
        lines = ["%s: spool %d" % (slot_label(slot), spool) for slot, spool in sorted(spools.items())]
        lines = ["Spool library:"] + lines if lines else ["Spool library: no slot has a spool."]
        loaded = self.loaded_slot()
        if loaded is not None:
            lines.append("Loaded: %s, %s" % (slot_label(loaded), "spool %d" % spools[loaded] if loaded in spools
                                             else "no spool"))
        if self.place is None:
            lines.append("Moonraker isn't connected to the spool library or Spoolman.")
        return "\n".join(lines)

    def _listing(self, spools):
        links, slots = self.tags()
        waiting = self.needs_spool(spools, (links, slots))
        if not spools and not waiting:
            return ("Spoolman: no slot has a spool, so the active spool "
                    "doesn't follow the loaded slot. Set one with "
                    "VO_SPOOL_LIBRARY SLOT=<n> SPOOL=<id>.")
        lines = ["Spoolman spools:"]
        for slot in sorted(set(spools) | set(waiting)):
            if slot in spools:
                tagged = links.get(slots.get(slot)) == spools[slot]
                lines.append("%s: spool %d%s" % (slot_label(slot), spools[slot],
                                                 ", from its tag" if tagged else ""))
            else:
                lines.append("%s: a new tag, no spool yet" % (slot_label(slot),))
        loaded = self.loaded_slot()
        if loaded is not None:
            spool = spools.get(loaded)
            lines.append("Loaded: %s, %s" % (
                slot_label(loaded),
                "spool %d" % spool if spool else "no spool"))
        if self.place is None:
            lines.append("Moonraker's Spoolman integration isn't connected; "
                         "add [spoolman] to moonraker.conf.")
        return "\n".join(lines)


def load_config(config):
    return SpoolLibrary(config)
