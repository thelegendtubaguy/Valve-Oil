# Spoolman spools for QIDI Box slots for Valve Oil.
#
# Moonraker's Spoolman integration charges extrusion to one active spool.
# This module keeps a spool for each Box slot, and for the external spool,
# in the saved variable vo_spoolman_spools, and makes the loaded slot's
# spool the active one whenever the slot QIDI records as loaded changes.
# A loaded slot without a spool makes no spool active, so its filament isn't
# charged to another slot's spool. Clearing the last spool or tag makes no
# spool active too. After that, with no spools or tags saved, the active
# spool is left alone, as without this module.
#
# Spool tags: vo_box_rfid reports each of QIDI's slot reads with the hash of
# the UID of the tag it accepted (USB Boxes on the Valve Oil Box firmware).
# The tag last read in each slot, and the spool each tag belongs to, are
# saved in vo_spoolman_tags. A spool given to a slot becomes its tag's spool.
# A tag read into a slot gives the slot its spool; a tag with no spool yet
# clears the slot's spool, so the spool that was there isn't charged for the
# new one, and the slot is listed as needing a spool. A read that finds no
# tag changes no spool, as untagged spools are told apart only by hand.
# A spool is in one slot at a time: giving it to a slot takes it off another.
#
# Spoolman 0.27 and later link tags to spools by UID. Each read with a tag
# also asks Moonraker's Spoolman component, which the installer patches, for
# the spool Spoolman links that UID to, and Moonraker answers with
# _VO_SPOOLMAN_TAG. A spool Spoolman names becomes the tag's spool and goes
# to the slot, unless the slot has read again or been given a spool since.
# With no answer, or no spool, the read stands as above. The read's console
# message waits for the answer, up to FIND_TAG_SECONDS, so it isn't
# contradicted a moment later; an answer after that still counts.
#
# VO_SPOOLMAN_SLOT SLOT=<n> SPOOL=<id> sets a slot's spool; SPOOL=0 clears
# it. Without SLOT it sets the loaded slot's spool, which is how the
# installer's Moonraker patch passes on a spool picked in Fluidd. With no
# parameters it lists the spools.

import logging

SPOOLS_VARIABLE = "vo_spoolman_spools"
TAGS_VARIABLE = "vo_spoolman_tags"
EXTERNAL_SLOT = 16
SET_ACTIVE_METHOD = "spoolman_set_active_spool"
SLOT_READ_EVENT = "vo_box_rfid:slot_read"
FIND_TAG_METHOD = "vo_spoolman_find_tag"
FIND_TAG_SECONDS = 15.0
CHECK_INTERVAL = 0.5
HEX_DIGITS = "0123456789ABCDEF"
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


class Spoolman:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.webhooks = self.printer.lookup_object("webhooks")
        self.synced = UNSET
        # The saved variables the last sync found nothing left to do for.
        # Every save replaces them, so while they are the same object the
        # check twice a second has nothing to do.
        self.settled = None
        self.timer = None
        # Slots whose tag Spoolman was asked about: slot -> [tag, the read's
        # console message, when to stop holding it back], the last two None
        # once that time has passed.
        self.finding = {}
        self.gcode.register_command(
            "VO_SPOOLMAN_SLOT", self.cmd_VO_SPOOLMAN_SLOT,
            desc="Set or list the Spoolman spool for each QIDI Box slot")
        self.gcode.register_command("_VO_SPOOLMAN_TAG", self.cmd_VO_SPOOLMAN_TAG)
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.register_event_handler(SLOT_READ_EVENT, self._slot_read)

    def _ready(self):
        self.timer = self.reactor.register_timer(self._check,
                                                 self.reactor.NOW)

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
                if slot is not None and slot != EXTERNAL_SLOT and isinstance(tag, str):
                    slots[slot] = tag
        return links, slots

    def _save_variable(self, name, value):
        save_vars = self.printer.lookup_object("save_variables")
        gcmd = self.gcode.create_gcode_command(
            "SAVE_VARIABLE", "SAVE_VARIABLE",
            {"VARIABLE": name, "VALUE": repr(value)})
        save_vars.cmd_SAVE_VARIABLE(gcmd)

    def _save(self, spools, tags=None):
        old_spools = self.spools()
        if spools != old_spools:
            self._save_variable(SPOOLS_VARIABLE, dict(
                ("slot%d" % slot, spool) for slot, spool in sorted(spools.items())))
        if tags is not None and tags != self.tags():
            links, slots = tags
            self._save_variable(TAGS_VARIABLE, {
                "links": dict(sorted(links.items())),
                "slots": dict(("slot%d" % slot, tag) for slot, tag in sorted(slots.items()))})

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
        or any tag belongs to one."""
        spools = self.spools() if spools is None else spools
        links, slots = self.tags() if tags is None else tags
        if not spools and not links:
            return []
        return sorted(slot for slot, tag in slots.items()
                      if tag and tag not in links and slot not in spools
                      and not self._holding(slot))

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
        if self.settled is not None and self.settled is self._variables():
            return eventtime + CHECK_INTERVAL
        try:
            self.sync()
        except Exception:
            logging.exception("vo_spoolman: spool sync failed")
        return eventtime + CHECK_INTERVAL

    def sync(self):
        variables = self.settled = self._variables()
        spools = self.spools()
        empty = not spools and not self.tags()[0]
        if empty:
            # No spool or tag is left. From now on the active spool is left
            # alone, as without this module, but the spool this module made
            # active is cleared first: with no binding left, it would keep
            # taking the extrusion.
            if self.synced is UNSET:
                return
            slot, spool = self.synced[0], None
        else:
            slot = self.loaded_slot()
            if slot is None:
                return
            spool = spools.get(slot)
            if self.synced == (slot, spool):
                return
        self.settled = None
        try:
            self.webhooks.call_remote_method(SET_ACTIVE_METHOD,
                                             spool_id=spool)
        except self.printer.command_error:
            # Moonraker isn't connected or has no [spoolman] section; try
            # again on the next check.
            return
        self.synced = UNSET if empty else (slot, spool)
        self.settled = variables
        logging.info("vo_spoolman: %s loaded, active spool %s",
                     slot_label(slot), spool)

    def _give(self, spools, slot, spool):
        """Give SPOOL to SLOT, taking it off any other slot; returns the
        slots it was taken off."""
        moved = sorted(other for other, held in spools.items()
                       if held == spool and other != slot)
        for other in moved:
            del spools[other]
        spools[slot] = spool
        return moved

    def _slot_read(self, slot, tag, uid=None):
        """vo_box_rfid's report of QIDI's read of SLOT: the accepted tag's
        hash and its UID as hex, or None for both."""
        try:
            message = self._apply_read(slot, tag)
        except Exception:
            logging.exception("vo_spoolman: slot %s's tag read failed", slot_label(slot))
            return
        for other in [other for other, finding in self.finding.items()
                      if other == slot or (tag and finding[0] == tag)]:
            del self.finding[other]  # superseded by this read
        if self._find_tag(slot, tag, uid):
            self.finding[slot] = [tag, message, self.reactor.monotonic() + FIND_TAG_SECONDS]
        elif message:
            self.gcode.respond_info(message)
        logging.info("vo_spoolman: %s read %s%s", slot_label(slot),
                     "tag %s" % (tag,) if tag else "no tag",
                     "; %s" % (message,) if message else "")
        self.sync()

    def _find_tag(self, slot, tag, uid):
        """Ask Moonraker for the spool Spoolman links the tag's UID to;
        whether it was asked."""
        if not isinstance(slot, int) or not 0 <= slot < EXTERNAL_SLOT \
                or not isinstance(tag, str) or not tag or not isinstance(uid, str) \
                or not 8 <= len(uid) <= 20 or len(uid) % 2 or any(c not in HEX_DIGITS for c in uid):
            return False
        try:
            self.webhooks.call_remote_method(FIND_TAG_METHOD, slot=slot, tag=tag, uid=uid)
        except self.printer.command_error:
            # Moonraker has no [spoolman] section, isn't connected, or
            # doesn't have the installer's patch.
            return False
        return True

    def _apply_read(self, slot, tag):
        if not isinstance(slot, int) or not 0 <= slot < EXTERNAL_SLOT:
            return None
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
        elif slot in spools:
            message = ("Spoolman: %s has a spool with a new tag, so it's no longer spool %d. "
                       "Choose its spool with Change spool, or VO_SPOOLMAN_SLOT SLOT=%d SPOOL=<id>."
                       % (slot_label(slot), spools.pop(slot), slot))
        elif spools or links:
            message = ("Spoolman: %s has a spool with a new tag. Choose its spool with Change spool, "
                       "or VO_SPOOLMAN_SLOT SLOT=%d SPOOL=<id>." % (slot_label(slot), slot))
        self._save(spools, (links, slots))
        return message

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
        logging.info("vo_spoolman: Spoolman links %s's tag %s to spool %d", slot_label(slot), tag, spool)
        return message

    def cmd_VO_SPOOLMAN_TAG(self, gcmd):
        """Moonraker's answer to FIND_TAG_METHOD: the spool Spoolman links
        the tag read in SLOT to, or SPOOL=0 for none."""
        slot = gcmd.get_int("SLOT", minval=0, maxval=EXTERNAL_SLOT - 1)
        tag = gcmd.get("TAG").lower()
        spool = gcmd.get_int("SPOOL", 0, minval=0)
        finding = self.finding.get(slot)
        if finding is None or finding[0] != tag:
            return  # the slot has read again, or been given a spool, since
        del self.finding[slot]
        message = self._apply_spoolman_tag(slot, tag, spool) if spool else None
        if message or finding[1]:
            gcmd.respond_info(message or finding[1])
        self.sync()

    def get_status(self, eventtime):
        slot = self.loaded_slot()
        spools = self.spools()
        return {
            "loaded_slot": None if slot is None else "slot%d" % slot,
            "spools": dict(("slot%d" % slot, spool)
                           for slot, spool in spools.items()),
            "needs_spool": ["slot%d" % slot for slot in self.needs_spool(spools)],
        }

    # -------------------------------------------------------------- command
    def cmd_VO_SPOOLMAN_SLOT(self, gcmd):
        spools = self.spools()
        if gcmd.get_int("RESET", 0, minval=0, maxval=1):
            following = self.synced is not UNSET
            self.finding.clear()
            self._save({}, ({}, {}))
            self.sync()
            cleared = following and self.synced is UNSET
            gcmd.respond_info("Spoolman: cleared every slot's spool and "
                              "every tag's spool. %sThe active spool no "
                              "longer follows the loaded slot."
                              % ("No spool is active. " if cleared else ""))
            return
        spool = gcmd.get_int("SPOOL", None, minval=0)
        if spool is None:
            gcmd.respond_info(self._listing(spools))
            return
        slot = gcmd.get_int("SLOT", None, minval=0, maxval=EXTERNAL_SLOT)
        if slot is None:
            slot = self.loaded_slot()
            if slot is None:
                raise gcmd.error("Spoolman: no slot is recorded as loaded; "
                                 "name one with SLOT=")
        links, slots = self.tags()
        self.finding.pop(slot, None)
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
        else:
            spools.pop(slot, None)
            message = "Spoolman: %s has no spool." % (slot_label(slot),)
        self._save(spools, (links, slots))
        self.sync()
        gcmd.respond_info(message)

    def _listing(self, spools):
        links, slots = self.tags()
        waiting = self.needs_spool(spools, (links, slots))
        if not spools and not waiting:
            return ("Spoolman: no slot has a spool, so the active spool "
                    "doesn't follow the loaded slot. Set one with "
                    "VO_SPOOLMAN_SLOT SLOT=<n> SPOOL=<id>.")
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
        methods = getattr(self.webhooks, "_remote_methods", None)
        if isinstance(methods, dict) and SET_ACTIVE_METHOD not in methods:
            lines.append("Moonraker's Spoolman integration isn't connected; "
                         "add [spoolman] to moonraker.conf.")
        return "\n".join(lines)


def load_config(config):
    return Spoolman(config)
