from __future__ import annotations

import ast
import json
import sys
import types
import unittest

from installer.tests.klipper_fakes import KLIPPY, CommandError, Reactor, load_extra

if str(KLIPPY) not in sys.path:
    sys.path.insert(0, str(KLIPPY))

import webhooks as klipper_webhooks  # noqa: E402  (Valve Oil's Klipper's)

spool_library = load_extra("spool_library")

FIRST, SECOND, THIRD = "1a2b3c4d", "5e6f7a8b", "9c0d1e2f"  # tag hashes, as vo_box_rfid names tags
FIRST_UID, SECOND_UID = "60F20C3B", "04A2B3C4D5E6F7"  # their UIDs, which vo_box_rfid passes for Spoolman


class SaveVariables:
    """Klipper's saved variables. Every save, SAVE_VARIABLE or a QIDI Box module's, leaves a new dict."""

    def __init__(self, variables):
        self.allVariables = variables

    def save(self, name, value):
        self.allVariables = dict(self.allVariables, **{name: value})

    def cmd_SAVE_VARIABLE(self, gcmd):
        self.save(gcmd.params["VARIABLE"], ast.literal_eval(gcmd.params["VALUE"]))


class Moonraker:
    """Moonraker's connection to Klipper. Klipper sends it each remote method called."""

    def __init__(self, webhooks):
        self.webhooks, self.closed = webhooks, False

    def is_closed(self):
        return self.closed

    def send(self, message):
        message = json.loads(json.dumps(message))
        self.webhooks.received(message["method"], message["params"])


class Webhooks(klipper_webhooks.WebHooks):
    """Klipper's own remote methods, with a Moonraker that keeps spools in `place`: Spoolman's, as Moonraker's component
    and the installer's patch register them (vo_spoolman_find_tag once finds_tags is set), or the printer's library."""

    METHODS = {"spoolman": ("spoolman_set_active_spool", "vo_spoolman_locations"),
               "library": ("vo_spool_library_slot", "vo_spool_library_set_active"), "off": ()}

    def __init__(self, printer, place):
        super().__init__(printer)
        self.active_spools, self.calls, self.finds, self.asks, self.located = {}, 0, [], [], 0
        self.moonraker = self.place = None
        if place != "away":
            self.connect(place)

    def connect(self, place):
        self.moonraker, self.place = Moonraker(self), place
        for method in self.METHODS[place]:
            self.register(method)

    def register(self, method):
        self._handle_rpc_registration(types.SimpleNamespace(
            get_dict=lambda name: {"method": method}, get_str=lambda name: method,
            get_client_connection=lambda: self.moonraker))

    def disconnect(self):
        self.moonraker.closed = True

    @property
    def active(self):
        """The active spool, which Moonraker keeps for each place."""
        return self.active_spools.get(self.place)

    @active.setter
    def active(self, spool):
        self.active_spools[self.place] = spool

    @property
    def finds_tags(self):
        return "vo_spoolman_find_tag" in self._remote_methods

    @finds_tags.setter
    def finds_tags(self, finds):
        if finds:
            self.register("vo_spoolman_find_tag")
        else:
            self._remote_methods.pop("vo_spoolman_find_tag", None)

    def received(self, method, params):
        if method == "vo_spoolman_find_tag":
            self.finds.append(params)
        elif method == "vo_spool_library_slot":
            self.asks.append(params)
        elif method == "vo_spoolman_locations":
            self.located += 1
        else:
            self.active, self.calls = params["spool_id"], self.calls + 1


class Gcmd:
    error = CommandError

    def __init__(self, **params):
        self.params = dict((name, str(value)) for name, value in params.items())

    def get(self, name, default=None):
        return self.params.get(name, default)

    def get_int(self, name, default=None, minval=None, maxval=None):
        return int(self.params[name]) if name in self.params else default

    def respond_info(self, message):
        Printer.console.append(message)


class Printer:
    console: list[str] = []

    def __init__(self, variables, place="spoolman"):
        self.reactor, self.handlers, self.commands = Reactor(), {}, {}
        self.command_error = CommandError
        self.save_variables, self.webhooks = SaveVariables(variables), Webhooks(self, place)
        Printer.console = []

    def get_start_args(self):
        return {}

    def get_reactor(self):
        return self.reactor

    def is_shutdown(self):
        return False

    def register_event_handler(self, event, handler):
        self.handlers[event] = handler

    def lookup_object(self, name, default=None):
        return {"gcode": self, "webhooks": self.webhooks, "save_variables": self.save_variables,
                "box_extras": object(), "vo_box_runout_continue": self}.get(name, default)

    def filament(self, slot, eventtime):
        """vo_box_runout_continue's: the type, name, vendor, and color of the slot's filament."""
        return {"QFA00": ("PLA", "PLA Rapido", "QIDI", "FAFAFA"), "11": ("ABS", "ABS-GF", "Generic", "060606")}.get(
            str(self.save_variables.allVariables.get("filament_slot%d" % slot)), ("", "", "", ""))

    def register_command(self, name, handler, desc=None):
        self.commands[name] = handler

    def create_gcode_command(self, command, commandline, params):
        return Gcmd(**params)

    def respond_info(self, message):
        Printer.console.append(message)


class SlotsTestCase(unittest.TestCase):
    PLACE = "spoolman"

    def module(self, place=None, **variables):
        self.printer = Printer({"enable_box": 1, "box_count": 1, "last_load_slot": "slot1", **variables},
                               place or self.PLACE)
        module = spool_library.load_config(types.SimpleNamespace(get_printer=lambda: self.printer))
        self.printer.handlers["klippy:ready"]()
        return module

    def slot(self, **params):
        self.printer.commands["VO_SPOOL_LIBRARY"](Gcmd(**params))

    def read(self, slot, tag, uid=None):
        """vo_box_rfid's report of QIDI's read of a slot: the accepted tag and its UID, or None."""
        self.printer.handlers[spool_library.SLOT_READ_EVENT](slot, tag, uid)

    def answer(self, spool, **params):
        """Moonraker's answer to the oldest lookup not yet answered: the spool Spoolman links the tag to, or 0."""
        find = self.printer.webhooks.finds.pop(0)
        self.printer.commands["_VO_SPOOL_LIBRARY_TAG"](Gcmd(SLOT=find["slot"], TAG=find["tag"], SPOOL=spool,
                                                    READ=find["request"], **params))

    def tick(self):
        for timer in list(self.printer.reactor.timers):
            timer.waketime = timer.callback(self.printer.reactor.now)

    def status(self, module):
        return module.get_status(0)

    def restart(self, place=None):
        """Klipper restarting: a new module over the saved variables."""
        return self.module(place, **self.printer.save_variables.allVariables)

    def save(self, **variables):
        """QIDI's saves, such as a slot's state as its inlet sensor changes (0 when it clears) or last_load_slot."""
        for name, value in variables.items():
            self.printer.save_variables.save(name, value)
        self.tick()


class SpoolmanTests(SlotsTestCase):
    # Issue 803: a spool taken out of a slot stayed the slot's spool, so the next spool put in was charged to it.
    def test_an_ejected_slot_loses_its_spool_and_putting_the_spool_back_brings_it_back(self):
        module = self.module(vo_spoolman_spools={"slot1": 30, "slot2": 41},
                             vo_spoolman_tags={"links": {}, "slots": {"slot2": THIRD}}, slot0=1, slot1=2, slot2=1)
        self.read(0, FIRST)
        self.slot(SLOT=0, SPOOL=29)
        self.save(slot0=3)
        self.save(slot0=0)  # ejected
        self.assertEqual(self.status(module)["spools"], {"slot1": 30, "slot2": 41})
        self.assertEqual(Printer.console[-1], "Spoolman: 1A is empty, so it no longer has spool 29.")
        self.save(slot0=3)
        self.read(0, None)  # an untagged spool in its place
        self.save(slot0=1)
        self.assertEqual(self.status(module)["spools"], {"slot1": 30, "slot2": 41})
        self.save(slot0=0)
        self.save(slot0=1)
        self.read(0, FIRST)
        self.assertEqual(self.status(module)["spools"], {"slot0": 29, "slot1": 30, "slot2": 41})

        # 1C's spool was given before its tag was followed, so only the slot knew the tag was 41's.
        self.save(slot2=0)
        self.save(slot2=1)
        self.read(2, THIRD)
        self.assertEqual(self.status(module)["spools"], {"slot0": 29, "slot1": 30, "slot2": 41})

    def test_an_ejected_slot_stops_asking_for_a_spool(self):
        module = self.module(vo_spoolman_spools={"slot1": 30}, slot0=1, slot2=1)
        self.read(0, FIRST)
        self.slot(SLOT=0, SPOOL=0)  # Without tracking
        self.read(2, SECOND)
        self.assertEqual(self.status(module)["needs_spool"], ["slot2"])
        self.save(slot0=0, slot2=0)
        self.assertEqual(self.status(module)["needs_spool"], [])
        self.read(0, FIRST)
        self.assertEqual(self.status(module)["needs_spool"], ["slot0"], "Without tracking was for the spool taken out")

    def test_a_spool_given_to_an_empty_slot_stays_when_its_filament_goes_in(self):
        module = self.module(vo_spoolman_spools={"slot1": 30}, slot0=0)
        self.slot(SLOT=0, SPOOL=29)
        module = self.restart()
        self.save(slot0=3)
        self.save(slot0=1)
        self.read(0, None)
        self.assertEqual(self.status(module)["spools"], {"slot0": 29, "slot1": 30})

    def test_a_new_tag_on_a_spool_given_to_the_empty_slot_becomes_its_tag(self):
        """A new tag read in a slot with a spool meant a swapped spool and cleared it, so a spool chosen before putting
        it in was dropped, and with registration on Spoolman gained a second spool for it."""
        module = self.module(vo_spoolman_spools={"slot1": 30}, slot0=0)
        self.printer.webhooks.finds_tags = True
        self.slot(AUTO_CREATE=1)
        self.slot(SLOT=0, SPOOL=29)
        self.read(0, None)  # a read before the filament goes in doesn't count
        module = self.restart()
        self.printer.webhooks.finds_tags = True
        self.printer.save_variables.save("slot0", 3)
        self.read(0, FIRST, FIRST_UID)  # before the check sees the slot fill
        lookup, = self.printer.webhooks.finds
        self.assertEqual((lookup["link"], lookup["weight"]), (29, None))
        self.answer(29)
        self.assertEqual(self.status(module)["spools"], {"slot0": 29, "slot1": 30})
        self.assertEqual(self.status(module)["needs_spool"], [])
        self.assertEqual(Printer.console, ["Spoolman: 1A's tag is now spool 29's."])
        self.read(0, SECOND, SECOND_UID)  # only the first read: another tag later is another spool
        self.answer(0)
        self.assertEqual(self.status(module)["spools"], {"slot1": 30})

        self.save(slot0=0)
        self.save(slot0=1)
        self.printer.webhooks.finds_tags = False
        self.read(0, FIRST, FIRST_UID)
        self.assertEqual(self.status(module)["spools"], {"slot0": 29, "slot1": 30})

    def test_a_spool_given_to_an_empty_slot_waits_only_while_it_is_the_slots(self):
        module = self.module(vo_spoolman_spools={"slot1": 30}, slot0=0, slot2=0)
        self.slot(SLOT=0, SPOOL=29)
        self.slot(SLOT=2, SPOOL=29)  # moved before its filament went in
        self.save(slot0=1)
        self.read(0, FIRST)
        self.assertEqual(self.status(module)["needs_spool"], ["slot0"])

        self.save(slot2=1)
        self.save(slot2=0)  # taken out again before a read
        self.assertEqual(self.status(module)["spools"], {"slot1": 30})

    def test_spoolmans_answer_for_a_spool_since_taken_out_changes_nothing(self):
        module = self.module(vo_spoolman_spools={"slot1": 30}, slot0=1)
        self.printer.webhooks.finds_tags = True
        self.slot(AUTO_CREATE=1)
        self.read(0, FIRST, FIRST_UID)
        self.save(slot0=0)
        self.answer(146)
        self.slot(SLOT=0, SPOOL=29)
        self.assertEqual(self.status(module)["spools"], {"slot0": 29, "slot1": 30})
        self.assertEqual(self.printer.webhooks.finds, [], "no stale read is linked to the spool given later")

    def test_slot_errors_count_as_filament_and_reset_forgets_what_slots_held(self):
        module = self.module(vo_spoolman_spools={"slot0": 29, "slot1": 30}, slot0=1)
        self.tick()
        self.save(slot0=-1)
        self.save(slot0=-2)
        self.assertEqual(self.status(module)["spools"], {"slot0": 29, "slot1": 30})
        self.save(slot0=0)
        self.assertEqual(self.status(module)["spools"], {"slot1": 30})
        self.slot(RESET=1)
        self.assertNotIn(spool_library.FILAMENT_VARIABLE, {
            name for name, value in self.printer.save_variables.allVariables.items() if value})

    def test_a_failed_save_still_lets_the_active_spool_follow_the_loaded_slot(self):
        self.module(vo_spoolman_spools={"slot0": 29, "slot2": 41}, slot0=1, slot2=1)
        self.tick()
        save_variables = self.printer.save_variables

        def failing(gcmd):
            raise CommandError("Unable to save variable")
        save_variables.cmd_SAVE_VARIABLE = failing
        with self.assertLogs(level="ERROR"):
            self.save(slot0=0, last_load_slot="slot2")
        self.assertEqual(self.printer.webhooks.active, 41)

    def test_a_slot_emptied_while_klipper_is_stopped_loses_its_spool_at_the_start(self):
        self.module(vo_spoolman_spools={"slot0": 29, "slot1": 30}, slot0=1)
        self.tick()
        self.printer.save_variables.save("slot0", 0)
        module = self.restart()
        self.tick()
        self.assertEqual(self.status(module)["spools"], {"slot1": 30})

    def test_a_loaded_slot_that_runs_out_keeps_its_spool_until_it_fills_again(self):
        """The filament still feeding after the inlet clears is the old spool's. A spool put in during the pause isn't,
        unless its tag or the operator says so."""
        module = self.module(vo_spoolman_spools={"slot1": 30}, slot1=2)
        self.tick()
        self.save(slot1=0)
        self.assertEqual((self.status(module)["spools"], self.printer.webhooks.active), ({"slot1": 30}, 30))
        module = self.restart()
        self.tick()
        self.assertEqual((self.status(module)["spools"], self.printer.webhooks.active), ({"slot1": 30}, 30))
        self.save(slot1=3)  # an untagged spool put in during the pause
        self.assertEqual((self.status(module)["spools"], self.printer.webhooks.active), ({}, None))
        self.assertEqual(Printer.console[-1], "Spoolman: 1B has a new spool, so it no longer has spool 30.")
        self.save(slot1=1, last_load_slot="slot16")
        self.read(1, None)
        self.assertEqual(self.status(module)["spools"], {})

    def test_a_spool_put_in_after_a_runout_keeps_the_spool_its_tag_or_the_operator_gives_it(self):
        module = self.module(vo_spoolman_spools={"slot1": 30, "slot2": 41},
                             vo_spoolman_tags={"links": {SECOND: 31}, "slots": {}}, slot1=2, slot2=1)
        self.tick()
        self.save(slot1=0)
        self.printer.save_variables.save("slot1", 3)
        self.read(1, SECOND)  # read before the slot was seen filling
        self.save(slot1=1)
        self.assertEqual(self.status(module)["spools"], {"slot1": 31, "slot2": 41})

        self.save(slot1=0)
        self.slot(SPOOL=32)  # chosen during the pause
        self.save(slot1=3)
        self.read(1, THIRD)  # a tag Valve Oil hasn't seen
        self.assertEqual(self.status(module)["spools"], {"slot1": 32, "slot2": 41})

        self.save(slot1=0)
        self.save(last_load_slot="slot2")  # the print carries on from another slot
        self.assertEqual(self.status(module)["spools"], {"slot2": 41})
        self.assertEqual(self.printer.webhooks.active, 41)

    def test_a_new_tagged_spool_never_charges_the_slots_old_spool(self):
        """Issue 480: a new spool in 1A kept 1A's old, empty spool, and an auto-reload to 1A charged the old spool. A
        tag that belongs to no spool clears the slot's spool and asks for one; a spool given to the slot then belongs
        to its tag."""
        module = self.module(vo_spoolman_spools={"slot0": 29, "slot1": 30})
        self.tick()
        self.assertEqual(self.printer.webhooks.active, 30)
        self.read(0, FIRST)
        self.assertEqual(self.status(module)["spools"], {"slot1": 30})
        self.assertEqual(self.status(module)["needs_spool"], ["slot0"])
        self.assertIn("1A", Printer.console[-1])
        self.printer.save_variables.save("last_load_slot", "slot0")  # the auto-reload
        self.tick()
        self.assertIsNone(self.printer.webhooks.active)

        self.slot(SLOT=0, SPOOL=63)
        self.tick()
        self.assertEqual(self.printer.webhooks.active, 63)
        self.assertEqual(self.status(module)["needs_spool"], [])
        self.read(0, FIRST)
        self.assertEqual(self.status(module)["spools"], {"slot0": 63, "slot1": 30})

    def test_without_tracking_stops_a_new_tag_asking_until_the_slot_reads_another(self):
        """Without tracking sent SPOOL=0, which left the unlinked tag waiting, so the slot stayed New spool. The choice
        lasts through reads of the same tag and a restart. Another tag asks again, and a spool given later still
        becomes the tag's spool."""
        module = self.module(vo_spoolman_spools={"slot1": 30})
        self.read(0, FIRST)
        self.assertEqual(self.status(module)["needs_spool"], ["slot0"])
        self.slot(SLOT=0, SPOOL=0)
        self.assertEqual(self.status(module)["needs_spool"], [])
        self.assertIn("1A goes without a spool", Printer.console[-1])
        self.read(0, FIRST)
        self.assertEqual(self.status(module)["needs_spool"], [])
        restarted = spool_library.load_config(types.SimpleNamespace(get_printer=lambda: self.printer))
        self.assertEqual(self.status(restarted)["needs_spool"], [])
        self.read(0, SECOND)
        self.assertEqual(self.status(module)["needs_spool"], ["slot0"])

        self.slot(SLOT=0, SPOOL=0)
        self.slot(SLOT=0, SPOOL=63)
        self.assertEqual(self.printer.save_variables.allVariables["vo_spoolman_untracked"], {})
        self.slot(SLOT=0, SPOOL=0)
        self.read(0, SECOND)
        self.assertEqual(self.status(module)["spools"], {"slot0": 63, "slot1": 30}, "the tag is 63's")
        # Unassigning a spool whose tag is known is not Without tracking.
        self.assertEqual(self.printer.save_variables.allVariables["vo_spoolman_untracked"], {})

    def test_reset_forgets_slots_left_without_tracking(self):
        module = self.module(vo_spoolman_spools={"slot1": 30})
        self.read(0, FIRST)
        self.slot(SLOT=0, SPOOL=0)
        self.slot(RESET=1)
        self.slot(SLOT=1, SPOOL=30)
        self.read(0, FIRST)
        self.assertEqual(self.status(module)["needs_spool"], ["slot0"])

    def test_a_tagged_spool_takes_its_spool_to_the_slot_its_tag_is_read_in(self):
        """Moving a spool between slots needs no picking: its tag brings its spool, which leaves the slot it was in,
        and the active spool follows when that slot is loaded."""
        module = self.module(vo_spoolman_spools={"slot1": 30})
        self.read(0, FIRST)
        self.slot(SLOT=0, SPOOL=63)
        self.read(1, SECOND)
        self.slot(SPOOL=30)  # Fluidd's Change spool, which the Moonraker patch passes on for the loaded slot
        self.read(2, FIRST)
        self.assertEqual(self.status(module)["spools"], {"slot1": 30, "slot2": 63})
        self.printer.save_variables.save("last_load_slot", "slot2")
        self.tick()
        self.assertEqual(self.printer.webhooks.active, 63)
        self.read(0, SECOND)
        self.assertEqual(self.status(module)["spools"], {"slot0": 30, "slot2": 63})

        self.slot(SLOT=3, SPOOL=63)  # a spool given by hand to another slot leaves the one it was in
        self.assertEqual(self.status(module)["spools"], {"slot0": 30, "slot3": 63})

    def test_reads_without_a_tag_change_no_spool(self):
        """Untagged spools, and reads that miss a tag, can't be told apart: the slot keeps the spool it was given."""
        module = self.module(vo_spoolman_spools={"slot0": 29})
        self.read(0, None)
        self.read(0, FIRST)
        self.slot(SLOT=0, SPOOL=29)
        self.read(0, None)
        self.assertEqual(self.status(module)["spools"], {"slot0": 29})
        self.assertEqual(self.status(module)["needs_spool"], [])

    def test_without_slot_spools_the_active_spool_and_console_are_left_alone(self):
        """Operators who pick one active spool in Fluidd, without slot spools, see no change from tags."""
        module = self.module(slot0=1)
        self.printer.webhooks.active = 12
        self.read(0, FIRST)
        self.read(1, SECOND)
        self.save(slot0=0)
        self.assertEqual((self.printer.webhooks.active, self.printer.webhooks.calls), (12, 0))
        self.assertEqual(Printer.console, [])
        self.assertEqual(self.status(module)["spools"], {})
        self.assertNotIn(spool_library.FILAMENT_VARIABLE, self.printer.save_variables.allVariables)

    def test_reset_forgets_slot_spools_and_tags(self):
        module = self.module(vo_spoolman_spools={"slot1": 30})
        self.read(1, THIRD)
        self.slot(SPOOL=30)
        self.slot(RESET=1)
        self.read(1, THIRD)
        self.assertEqual(self.status(module), {"place": "spoolman", "loaded_slot": "slot1", "spools": {}, "needs_spool": [], "tag_reads": {},
                                               "auto_create": False, "starting_weight": 0, "locations": False})

    def test_clearing_the_last_spool_clears_the_active_spool(self):
        """A spool cleared from the loaded slot, as the last spool anywhere, stayed Moonraker's active spool, so
        everything extruded afterwards kept charging it, and RESET left it active the same way. The cleared state
        behaves as a fresh one afterwards: the active spool is left alone."""
        self.module(vo_spoolman_spools={"slot1": 30})
        self.slot(SPOOL=31)  # Fluidd's Change spool, which the Moonraker patch passes on for the loaded slot
        self.assertEqual(self.printer.webhooks.active, 31)
        self.slot(SLOT=1, SPOOL=0)
        self.assertIsNone(self.printer.webhooks.active)
        self.printer.webhooks.active = 12  # picked by hand afterwards, as on a printer without slot spools
        self.tick()
        self.assertEqual((self.printer.webhooks.active, self.printer.webhooks.calls), (12, 2))
        self.slot(SPOOL=32)
        self.slot(RESET=1)
        self.assertIsNone(self.printer.webhooks.active)
        self.assertIn("No spool is active.", Printer.console[-1])
        self.slot(RESET=1)  # nothing was following the loaded slot, so nothing was cleared
        self.assertNotIn("No spool is active.", Printer.console[-1])

    def test_a_tag_linked_in_spoolman_brings_its_spool_the_first_time(self):
        """Issue 679: a tag linked to a spool in Spoolman still had to be given its spool once in Valve Oil. Spoolman's
        link now gives the slot its spool at the first read, even with no slot spools yet, and is kept for reads while
        Spoolman is away."""
        module = self.module()
        self.printer.webhooks.finds_tags = True
        self.read(0, FIRST, FIRST_UID)
        lookup, = self.printer.webhooks.finds
        self.assertEqual((lookup["slot"], lookup["tag"], lookup["uid"], lookup["weight"]), (0, FIRST, FIRST_UID, None))
        self.answer(146)
        self.assertEqual(self.status(module)["spools"], {"slot0": 146})
        self.assertEqual(Printer.console, ["Spoolman: 1A is spool 146, from its tag in Spoolman."])
        self.printer.save_variables.save("last_load_slot", "slot0")
        self.tick()
        self.assertEqual(self.printer.webhooks.active, 146)

        self.printer.webhooks.finds_tags = False  # Moonraker restarting, or no longer patched
        self.read(2, FIRST, FIRST_UID)
        self.assertEqual(self.status(module)["spools"], {"slot2": 146})

    def test_spoolmans_link_wins_over_the_one_valve_oil_learned(self):
        """A tag moved to another spool in Spoolman follows Spoolman; Valve Oil's link is used until it answers."""
        module = self.module(vo_spoolman_spools={"slot1": 30})
        self.read(0, FIRST)
        self.slot(SLOT=0, SPOOL=63)
        self.printer.webhooks.finds_tags = True
        self.read(0, FIRST, FIRST_UID)
        self.answer(30)
        self.assertEqual(self.status(module)["spools"], {"slot0": 30})
        self.assertIn("taken off 1B", Printer.console[-1])
        self.read(0, FIRST, FIRST_UID)
        self.answer(0)  # unlinked in Spoolman since: the link Spoolman gave last stands
        self.assertEqual(self.status(module)["spools"], {"slot0": 30})

    def test_a_tag_spoolman_doesnt_know_asks_for_its_spool_once_spoolman_answers(self):
        """A new tag's request to choose a spool waits for Spoolman, so it isn't printed and then contradicted, and is
        printed when Spoolman has no spool for it or doesn't answer in time. A late answer still counts."""
        module = self.module(vo_spoolman_spools={"slot1": 30, "slot3": 31})
        self.printer.webhooks.finds_tags = True
        self.read(1, SECOND, SECOND_UID)
        self.assertEqual((Printer.console, self.status(module)["needs_spool"]), ([], []))
        self.answer(0)
        self.assertIn("1B has a spool with a new tag", Printer.console[-1])
        self.assertEqual(self.status(module)["needs_spool"], ["slot1"])

        Printer.console.clear()
        self.read(2, THIRD, "0BADCAFE")
        self.printer.reactor.now += spool_library.FIND_TAG_SECONDS
        self.tick()
        self.assertEqual(len(Printer.console), 1)
        self.assertIn("1C has a spool with a new tag", Printer.console[-1])
        self.assertEqual(self.status(module)["needs_spool"], ["slot1", "slot2"])
        self.answer(12)
        self.assertEqual(self.status(module)["spools"], {"slot2": 12, "slot3": 31})
        self.assertEqual(Printer.console[-1], "Spoolman: 1C is spool 12, from its tag in Spoolman.")

    def test_an_answer_for_a_read_since_replaced_changes_nothing(self):
        """Spoolman's answer can come after the spool moved to another slot, the slot read again, or the operator
        chose the slot's spool."""
        module = self.module(vo_spoolman_spools={"slot1": 30})
        self.printer.webhooks.finds_tags = True
        self.read(0, FIRST, FIRST_UID)
        self.read(3, FIRST, FIRST_UID)
        self.answer(63)
        self.answer(64)
        self.read(2, THIRD, "0BADCAFE")
        self.slot(SLOT=2, SPOOL=41)
        self.answer(65)
        self.read(1, SECOND, SECOND_UID)
        self.read(1, None)
        self.answer(66)
        self.assertEqual(self.status(module)["spools"], {"slot2": 41, "slot3": 64})

    def test_missing_weight_leaves_the_new_spool_for_manual_selection(self):
        module = self.module()
        self.printer.webhooks.finds_tags = True
        self.slot(AUTO_CREATE=1)
        self.assertTrue(self.status(module)["auto_create"])
        self.assertEqual(self.status(module)["starting_weight"], 0)
        self.read(1, FIRST, FIRST_UID)
        self.read(1, FIRST, FIRST_UID)
        self.answer(72)  # superseded by the second read
        self.assertEqual(module.spools(), {})
        self.answer(0)
        self.assertEqual(self.status(module)["tag_reads"], {})
        self.assertEqual(self.status(module)["needs_spool"], ["slot1"])
        self.assertEqual(self.printer.webhooks.finds, [])
        self.slot(SLOT=1, SPOOL=71)
        self.assertEqual(self.printer.webhooks.finds[0]["link"], 71)
        self.answer(71)
        self.assertEqual(self.printer.webhooks.active, 71)
        self.read(2, FIRST, FIRST_UID)
        self.assertIsNone(self.printer.webhooks.finds[0]["weight"])
        self.assertNotIn(FIRST_UID, str(self.status(module)) + str(self.printer.save_variables.allVariables))

    def test_manual_choice_and_reset_supersede_registration(self):
        module = self.module()
        self.printer.webhooks.finds_tags = True
        self.slot(AUTO_CREATE=1, WEIGHT=1000)
        self.assertEqual(self.status(module)["starting_weight"], 1000)
        self.read(1, FIRST, FIRST_UID)
        self.assertEqual(self.printer.webhooks.finds[0]["weight"], 1000)
        self.slot(SLOT=1, SPOOL=31)
        self.answer(72)
        self.assertEqual(module.spools(), {1: 31})
        self.assertEqual(self.printer.webhooks.finds[0]["link"], 31)
        self.slot(RESET=1)
        self.answer(31)
        self.assertEqual(module.spools(), {})
        self.slot(AUTO_CREATE=0)
        self.assertFalse(self.status(module)["auto_create"])
        self.read(1, FIRST, FIRST_UID)
        self.assertIsNone(self.printer.webhooks.finds[0]["weight"])
        # Turning creation back on keeps the starting weight. WEIGHT=0 goes back to the catalog's.
        self.assertEqual(self.status(module)["starting_weight"], 1000)
        self.slot(AUTO_CREATE=1)
        self.assertEqual((self.status(module)["auto_create"], self.status(module)["starting_weight"]), (True, 1000))
        self.slot(AUTO_CREATE=1, WEIGHT=0)
        self.assertEqual(self.status(module)["starting_weight"], 0)

    def test_moonraker_is_told_when_slots_change_only_while_locations_are_on(self):
        module = self.module(vo_spoolman_spools={"slot1": 30}, slot0=1)
        self.tick()  # Moonraker connects
        told = self.printer.webhooks.located
        self.slot(SLOT=0, SPOOL=29)
        self.assertEqual(self.printer.webhooks.located, told)
        self.slot(LOCATIONS=1)
        self.assertTrue(self.status(module)["locations"])
        self.assertEqual(self.printer.webhooks.located, told + 1)
        self.save(last_load_slot="slot0")  # a filament change moves no spool
        self.assertEqual(self.printer.webhooks.located, told + 1)
        self.save(slot0=0)
        self.save(slot0=1, last_load_slot="slot1")
        self.assertEqual((self.status(module)["spools"], self.printer.webhooks.located), ({"slot1": 30}, told + 2))
        module = self.restart()
        self.assertTrue(self.status(module)["locations"])
        self.printer.webhooks.disconnect()
        self.slot(LOCATIONS=0)
        self.assertFalse(self.status(module)["locations"])

    def test_moonraker_unavailable_retries_without_errors(self):
        self.module(vo_spoolman_spools={"slot1": 30})
        self.printer.webhooks.disconnect()
        self.tick()
        self.printer.webhooks.connect("spoolman")
        self.tick()
        self.assertEqual(self.printer.webhooks.active, 30)

    def test_a_spool_deleted_in_spoolman_leaves_its_slot_and_tag(self):
        """A slot kept the number of a spool deleted in Spoolman, and its tag brought that number back."""
        module = self.module(vo_spoolman_spools={"slot1": 30}, vo_spoolman_tags={"links": {FIRST: 30}, "slots": {}})
        self.slot(SLOT=0, SPOOL=29)
        self.assertEqual(self.printer.webhooks.active, 30)
        self.slot(FORGET=30)
        self.assertEqual((self.status(module)["spools"], self.printer.webhooks.active), ({"slot0": 29}, None))
        self.assertIn("spool 30 was deleted", Printer.console[-1])
        self.read(2, FIRST)
        self.assertEqual(self.status(module)["spools"], {"slot0": 29})

    # The USB tag reader reports the external spool's tags as slot 16's reads (vo_usb_tag_reader).
    def test_the_external_spools_tag_brings_its_spool_and_follows_it_to_and_from_the_box(self):
        module = self.module(enable_box=0)
        self.printer.webhooks.finds_tags = True
        self.read(16, FIRST, FIRST_UID)
        lookup, = self.printer.webhooks.finds
        self.assertEqual((lookup["slot"], lookup["tag"]), (16, FIRST))
        self.answer(146)
        self.assertEqual(self.status(module)["spools"], {"slot16": 146})
        self.assertEqual(Printer.console[-1], "Spoolman: External spool is spool 146, from its tag in Spoolman.")
        self.tick()
        self.assertEqual(self.printer.webhooks.active, 146)
        # The same spool put in a Box slot takes its spool there, and back.
        self.printer.webhooks.finds_tags = False
        self.read(2, FIRST, FIRST_UID)
        self.assertEqual(self.status(module)["spools"], {"slot2": 146})
        self.read(16, FIRST, FIRST_UID)
        self.assertEqual(self.status(module)["spools"], {"slot16": 146})

    def test_a_new_tag_on_the_external_spool_clears_its_old_spool(self):
        """As for a Box slot: the external spool's old spool isn't charged for the new one."""
        module = self.module(enable_box=0, vo_spoolman_spools={"slot1": 31, "slot16": 30})
        self.read(16, SECOND)
        self.assertEqual(self.status(module)["spools"], {"slot1": 31})
        self.assertEqual(self.status(module)["needs_spool"], ["slot16"])
        self.assertIn("External spool has a spool with a new tag", Printer.console[-1])
        self.slot(SLOT=16, SPOOL=63)
        self.read(16, SECOND)
        self.assertEqual(self.status(module)["spools"], {"slot1": 31, "slot16": 63})


class LibraryTests(SlotsTestCase):
    """The printer's own spool library, which Moonraker answers for through vo_spool_library_slot (issue 859). The
    operator sets nothing up, so whatever goes wrong shows nowhere and costs a print nothing."""

    PLACE = "library"

    def tearDown(self):
        self.assertEqual(Printer.console, [], "the library writes nothing to the console")
        kept = str(self.printer.save_variables.allVariables)
        self.assertFalse([uid for uid in (FIRST_UID, SECOND_UID) if uid in kept], "a UID is never saved")
        self.assertNotIn("vo_spoolman", kept)

    def ask(self, action, slot, **expected):
        """The one question the library was asked since the last, checked."""
        self.assertEqual([(ask["action"], ask["slot"]) for ask in self.printer.webhooks.asks], [(action, slot)])
        self.asked = self.printer.webhooks.asks.pop()
        self.assertRegex(self.asked["read"], "^[0-9a-f]{16}$")
        self.assertEqual({name: self.asked[name] for name in expected}, expected)
        return self.asked

    def answer(self, spool, asked=None, **params):
        asked = asked or self.asked
        self.printer.commands["_VO_SPOOL_LIBRARY_TAG"](Gcmd(SLOT=asked["slot"], READ=asked["read"], SPOOL=spool, **params))

    def quiet(self):
        self.tick()
        self.assertEqual(self.printer.webhooks.asks, [])

    def wait(self, seconds):
        self.printer.reactor.now += seconds
        self.tick()

    def test_the_first_load_starts_a_spool(self):
        module = self.module(slot1=1, last_load_slot="slot16", filament_slot1="QFA00", color_slot1=["ff0000", "00FF00"],
                             vo_spool_library_spools={"slot16": 3})
        self.quiet()  # a spool that isn't loaded leaves nothing behind
        self.save(last_load_slot="slot1", slot1=2)
        self.ask("start", 1, spool=None, tag=None, filament={
            "library": "QFA00", "vendor": "QIDI", "name": "PLA Rapido", "material": "PLA", "colors": ["FF0000", "00FF00"],
            "gradient": False})
        self.assertIsNone(self.printer.webhooks.active, "the external spool isn't charged for it")
        self.answer(17)
        self.assertEqual(self.printer.webhooks.active, 17)
        self.assertEqual(self.status(module), {"place": "library", "loaded_slot": "slot1", "spools": {"slot1": 17, "slot16": 3},
                                               "needs_spool": [], "tag_reads": {}, "auto_create": False, "starting_weight": 0,
                                               "locations": None})
        self.quiet()
        self.restart()
        self.quiet()
        self.assertEqual(self.printer.webhooks.active, 17)

    def test_a_slots_filament_from_what_the_printer_has(self):
        for saved, colors, expected in (
                (11, 2, {"library": None, "vendor": "Generic", "name": "ABS-GF", "material": "ABS", "colors": ["060606"],
                         "gradient": False}),
                ("QFL70", ["FAFAFA"], {"library": "QFL70", "vendor": None, "name": None, "material": None,
                                       "colors": ["FAFAFA"], "gradient": False}),
                ("None", ["FAFAFA"], None)):
            with self.subTest(saved=saved):
                self.module(slot1=1, filament_slot1=saved, color_slot1=colors)
                self.tick()
                self.ask("start", 1, filament=expected)

    def test_a_tagged_spool_takes_its_count_to_any_slot(self):
        module = self.module(slot0=3, slot2=0, last_load_slot="slot16", vo_spool_library_spools={"slot16": 3})
        self.read(0, FIRST, FIRST_UID)
        self.ask("find", 0, spool=None, tag=FIRST_UID)
        self.answer(0)
        self.quiet()  # a new tag is given a spool only once it's loaded
        self.save(last_load_slot="slot0")
        self.ask("start", 0, tag=FIRST_UID)
        self.answer(5)
        self.save(last_load_slot="slot16")
        self.save(slot0=0)
        self.assertEqual(self.status(module)["spools"], {"slot16": 3})
        self.save(slot2=3)
        self.read(2, FIRST, FIRST_UID)
        self.ask("find", 2, spool=None, tag=FIRST_UID)
        self.answer(5)
        self.assertEqual(self.status(module)["spools"], {"slot2": 5, "slot16": 3})
        self.read(16, FIRST, FIRST_UID)  # and to the USB tag reader, with no word of it leaving the slot
        self.ask("find", 16, spool=None)
        self.answer(5)
        self.assertEqual(self.status(module)["spools"], {"slot16": 5})

    def test_a_tag_read_gives_the_slot_back_the_colors_its_spool_was_given(self):
        """A tag that knows two of a spool's three colors, and not that they blend, would undo what the operator set
        each time the slot is read."""
        set_by_hand = ["000000", "A34342", "FFFFFF"]
        self.module(slot1=2, filament_slot1="QFZ27", color_slot1=set_by_hand, vo_gradient_slot1=set_by_hand,
                    vo_spool_library_spools={"slot1": 17}, vo_spool_library_tags={"slot1": FIRST})
        self.quiet()
        saved = self.printer.save_variables
        look = lambda: (saved.allVariables["color_slot1"], saved.allVariables["vo_gradient_slot1"])
        saved.save("color_slot1", ["000000", "A34342"])  # QIDI's read of the tag
        self.read(1, FIRST, FIRST_UID)
        self.ask("find", 1)
        self.answer(17, COLORS="000000,A34342,FFFFFF", GRADIENT=1)
        self.assertEqual(look(), (set_by_hand, set_by_hand))
        self.quiet()
        for case, now, params in (("a tag with another color was rewritten", ["0000FF"], {"GRADIENT": 1}),
                                  ("an earlier Moonraker component", ["000000", "A34342"], None)):
            with self.subTest(case):
                saved.save("color_slot1", now)
                self.read(1, FIRST, FIRST_UID)
                self.ask("find", 1)
                self.answer(17, **({} if params is None else {"COLORS": "000000,A34342,FFFFFF", **params}))
                self.assertEqual(look()[0], now)
                self.quiet()
        # The operator's next choice still reaches the spool.
        self.save(vo_gradient_slot1=[], color_slot1=set_by_hand)
        self.assertEqual(self.ask("filament", 1, spool=17)["filament"]["gradient"], False)

    def test_a_tag_read_late_goes_to_the_slots_untagged_spool_and_no_other_does(self):
        """A tag the Box missed at first keeps the count begun without it. A spool with another tag never takes a
        tagged one's count, also when the swap was made with the printer off."""
        module = self.module(slot1=2, vo_spool_library_spools={"slot1": 17})
        self.quiet()
        self.read(1, None)
        self.quiet()
        self.read(1, FIRST, FIRST_UID)
        self.ask("find", 1, spool=17, tag=FIRST_UID)
        self.answer(17)
        self.assertEqual((self.status(module)["spools"], self.printer.webhooks.active), ({"slot1": 17}, 17))
        module = self.restart()
        self.read(1, SECOND, SECOND_UID)
        self.assertEqual((self.status(module)["spools"], self.printer.webhooks.active), ({}, None))
        self.ask("find", 1, spool=None, tag=SECOND_UID)
        self.answer(0)
        self.ask("start", 1, tag=SECOND_UID)

    def test_a_slot_that_runs_out_keeps_its_spool_for_the_filament_still_feeding(self):
        module = self.module(slot1=2, slot2=1, vo_spool_library_spools={"slot1": 17})
        self.tick()
        self.save(slot1=0)
        self.assertEqual((self.status(module)["spools"], self.printer.webhooks.active), ({"slot1": 17}, 17))
        self.save(filament_slot1="QFA00")  # for the spool about to go in
        self.assertEqual(self.printer.webhooks.asks, [])
        self.save(slot1=3)
        self.assertIsNone(self.printer.webhooks.active)
        self.ask("start", 1, spool=None)
        self.answer(18)
        self.save(slot1=0)
        self.save(last_load_slot="slot2")  # the print carries on from another slot
        self.assertEqual(self.status(module)["spools"], {})
        self.ask("start", 2)

    def test_a_tagged_spool_put_in_after_a_runout_never_takes_over_the_last_ones_count(self):
        module = self.module(slot1=2, vo_spool_library_spools={"slot1": 17})
        self.tick()
        self.save(slot1=0)
        self.printer.save_variables.save("slot1", 3)
        self.read(1, FIRST, FIRST_UID)  # read before the slot was seen filling
        self.ask("find", 1, spool=None)
        self.answer(9)
        self.save(slot1=1)
        self.assertEqual((self.status(module)["spools"], self.printer.webhooks.active), ({"slot1": 9}, 9))

    def test_a_slot_emptied_while_klipper_is_stopped_loses_its_spool_at_the_start(self):
        self.module(slot0=1, slot1=0, vo_spool_library_spools={"slot0": 17, "slot1": 18})
        self.printer.save_variables.save("slot0", 0)
        module = self.restart()
        self.tick()
        self.assertEqual(self.status(module)["spools"], {"slot1": 18}, "the loaded slot ran out")

    def test_without_a_box_the_external_spool_counts(self):
        module = self.module(enable_box=0, last_load_slot="", filament_slot16="QFA00", color_slot16=["FF0000"])
        self.tick()
        self.ask("start", 16)
        self.answer(4)
        self.assertEqual((self.status(module)["spools"], self.printer.webhooks.active), ({"slot16": 4}, 4))
        self.save(filament_slot16="QFL70")
        self.ask("filament", 16, spool=4)
        self.answer(4)
        self.read(16, FIRST, FIRST_UID)  # the USB tag reader's, for a spool put on in its place
        self.assertEqual((self.status(module)["spools"], self.printer.webhooks.active), ({}, None))
        self.ask("find", 16, spool=None)
        self.answer(0)
        self.ask("start", 16, tag=FIRST_UID)

    def test_a_changed_filament_goes_to_the_slots_spool(self):
        self.module(slot0=1, slot1=2, filament_slot0="QFA00", color_slot0=["FF0000"],
                    vo_spool_library_spools={"slot0": 16, "slot1": 17})
        self.quiet()
        self.save(color_slot0=["0000FF"])
        self.assertEqual(self.ask("filament", 0, spool=16)["filament"]["colors"], ["0000FF"])
        self.answer(16)
        self.quiet()
        self.save(filament_slot2="QFA00")  # a slot without a spool
        self.quiet()

    def test_no_answer_or_a_failed_one_is_asked_again_after_a_while(self):
        """The service stopped or its file unreadable: the slot has no count, and one starts once it answers."""
        module = self.module(slot1=2)
        self.tick()
        first = self.ask("start", 1)
        self.answer(0, CHECK=1)
        self.quiet()
        self.wait(10)
        second = self.ask("start", 1)
        self.assertNotEqual(first["read"], second["read"])
        self.answer(11, first)
        self.assertEqual(self.status(module)["spools"], {}, "an answer to an earlier question")
        self.wait(10)
        self.quiet()  # longer each time
        self.wait(10)
        third = self.ask("start", 1)
        for _ in range(20):
            self.wait(60)
        self.assertEqual(len(self.printer.webhooks.asks), 20, "it never gives up, about once a minute")
        self.printer.webhooks.asks, last = [], self.printer.webhooks.asks[-1]
        self.answer(12, third)
        self.assertEqual(self.status(module)["spools"], {})
        self.printer.reactor.now += 50
        self.answer(13, last)
        self.answer(14, last)
        self.assertEqual((self.status(module)["spools"], self.printer.webhooks.active), ({"slot1": 13}, 13))

    def test_the_operators_choices(self):
        module = self.module(slot0=1, slot1=2, vo_spool_library_spools={"slot0": 16, "slot1": 17})
        self.read(1, FIRST, FIRST_UID)
        self.ask("find", 1)
        self.answer(17)
        self.slot(SLOT=1, NEW=1)
        self.assertEqual(self.status(module)["spools"], {"slot0": 16, "slot1": 17}, "until the library answers")
        self.ask("new", 1, spool=None, tag=FIRST_UID)
        self.answer(18)
        self.assertEqual((self.status(module)["spools"], self.printer.webhooks.active), ({"slot0": 16, "slot1": 18}, 18))

        self.slot(SPOOL=16)  # an earlier spool for the loaded slot, taken off another
        self.ask("give", 1, spool=16, tag=FIRST_UID)
        self.answer(16)
        self.assertEqual((self.status(module)["spools"], self.printer.webhooks.active), ({"slot1": 16}, 16))

        self.slot(SLOT=1, SPOOL=0)
        module = self.restart()
        self.read(1, FIRST, FIRST_UID)
        self.quiet()
        self.assertEqual((self.status(module)["spools"], self.printer.webhooks.active), ({}, None))
        self.read(1, SECOND, SECOND_UID)  # another spool is counted again
        self.ask("find", 1)

    def test_a_failed_choice_is_not_repeated(self):
        module = self.module(slot1=2, vo_spool_library_spools={"slot1": 17})
        for params, action in (({"NEW": 1}, "new"), ({"SPOOL": 9}, "give")):
            for failed in ({"CHECK": 1}, {}):
                self.slot(SLOT=1, **params)
                self.ask(action, 1)
                self.answer(0, **failed)
                self.wait(600)
        self.slot(SLOT=1, NEW=1)
        self.ask("new", 1)
        self.wait(600)
        self.quiet()
        self.assertEqual(self.status(module)["spools"], {"slot1": 17})
        self.answer(18)  # late, with nothing asked since
        self.assertEqual(self.status(module)["spools"], {"slot1": 18})

    def test_a_spool_given_to_an_empty_slot_stays_when_its_filament_goes_in(self):
        module = self.module(slot0=0, slot1=2, vo_spool_library_spools={"slot1": 17})
        self.slot(SLOT=0, SPOOL=16)
        self.ask("give", 0)
        self.answer(16)
        for _ in range(2):  # through Klipper restarts, as with a Spoolman spool
            module = self.restart()
            self.tick()
            self.assertEqual(self.status(module)["spools"], {"slot0": 16, "slot1": 17})
        self.save(slot0=3)
        self.read(0, FIRST, FIRST_UID)
        self.ask("find", 0, spool=16)
        self.answer(16)
        self.assertEqual(self.status(module)["spools"], {"slot0": 16, "slot1": 17})
        self.printer.save_variables.save("slot0", 0)  # and taken out while Klipper is stopped
        module = self.restart()
        self.tick()
        self.assertEqual(self.status(module)["spools"], {"slot1": 17})

    def tag_waits(self, action, spool):
        """Slot 1's spool 17 has a tag, Klipper restarted without reading it, and the slot was given `spool`."""
        self.module(slot0=1, slot1=2, last_load_slot="slot16",
                    vo_spool_library_spools={"slot1": 17, "slot16": 3}, vo_spool_library_tags={"slot1": FIRST})
        self.slot(SLOT=1, **({"NEW": 1} if action == "new" else {"SPOOL": spool}))
        self.ask(action, 1, tag=None)
        self.answer(spool)
        return self.restart()

    def test_a_spool_given_before_its_tag_was_read_takes_the_tag_at_its_next_read(self):
        """Klipper restarted without a start-up read, so it knows the tag only by its hash. The tag stayed the old
        spool's, which came back at the next read, also after the spool was taken out and put back."""
        for action, spool in (("new", 18), ("give", 9)):
            for taken_out in (False, True):
                with self.subTest(action=action, taken_out=taken_out):
                    self.tag_waits(action, spool)
                    if taken_out:
                        self.save(slot1=0)
                        self.assertNotIn("slot1", self.restart().library.spools())
                    module = self.restart()
                    slot = 0 if taken_out else 1  # put back in any slot
                    self.save(**{"slot%d" % slot: 3})
                    self.read(slot, FIRST, FIRST_UID)
                    self.ask("give", slot, spool=spool, tag=FIRST_UID)
                    self.answer(0, CHECK=1)
                    self.wait(10)
                    self.ask("filament", slot, spool=spool, filament=None)  # does the library still have it?
                    self.answer(spool)
                    self.ask("give", slot, spool=spool, tag=FIRST_UID)
                    self.answer(spool)
                    self.assertEqual(self.status(module)["spools"], {"slot%d" % slot: spool, "slot16": 3})
                    self.read(slot, FIRST, FIRST_UID)
                    self.ask("find", slot, spool=None)  # the library knows it now

    def test_a_tag_waiting_for_its_spool_is_not_given_to_another(self):
        module = self.tag_waits("new", 18)
        self.save(slot1=0)
        self.save(slot1=1)
        self.read(1, SECOND, SECOND_UID)
        self.ask("find", 1, spool=None, tag=SECOND_UID)
        self.answer(5)
        self.assertEqual(self.status(module)["spools"], {"slot1": 5, "slot16": 3})
        self.save(slot0=3)
        self.read(0, FIRST, FIRST_UID)
        self.ask("give", 0, spool=18)

    def test_a_tag_waiting_for_a_deleted_spool_starts_another(self):
        """The library drops an untagged spool when its slot starts the next one. Its tag must not go back to the
        spool it had before."""
        for told in (True, False):  # or deleted while Klipper was down
            with self.subTest(told=told):
                self.tag_waits("new", 18)
                self.save(slot1=0)
                self.save(slot0=3)
                if told:
                    self.slot(FORGET=18)
                self.read(0, FIRST, FIRST_UID)
                if not told:
                    self.ask("give", 0, spool=18)
                    self.answer(0, CHECK=1)
                    self.wait(10)
                    self.ask("filament", 0, spool=18, filament=None)
                    self.answer(0)
                self.ask("new", 0, spool=None, tag=FIRST_UID)
                self.answer(19)
                self.assertEqual(self.printer.save_variables.allVariables["vo_spool_library_spools"],
                                 {"slot0": 19, "slot16": 3})

    def test_a_deleted_spool_leaves_its_slot(self):
        module = self.module(slot0=1, slot1=2, vo_spool_library_spools={"slot0": 16, "slot1": 17})
        self.tick()
        self.slot(FORGET=17)
        self.assertEqual((self.status(module)["spools"], self.printer.webhooks.active), ({"slot0": 16}, None))
        self.ask("start", 1)
        self.answer(18)
        self.slot(RESET=1)
        self.assertEqual((self.status(module)["spools"], self.printer.webhooks.active), ({}, None))
        self.ask("start", 1)

    def test_an_answer_that_cannot_be_saved_raises_nothing_and_is_asked_for_again(self):
        """An error out of the answer would show on the console, and any but Klipper's own shuts it down mid print."""
        for error in (CommandError("Unable to save variable"), OSError("No space left on device")):
            with self.subTest(error=error):
                module = self.module(slot1=2)
                self.tick()
                self.ask("start", 1)
                save = self.printer.save_variables.cmd_SAVE_VARIABLE

                def failing(gcmd, error=error):
                    raise error
                self.printer.save_variables.cmd_SAVE_VARIABLE = failing
                with self.assertLogs(level="ERROR"):
                    self.answer(17)
                self.quiet()
                self.printer.save_variables.cmd_SAVE_VARIABLE = save
                self.wait(10)
                self.ask("start", 1)
                self.answer(17)
                self.assertEqual(self.status(module)["spools"], {"slot1": 17})

    def test_a_slot_whose_emptying_cannot_be_saved_is_emptied_once_it_can(self):
        module = self.module(slot0=1, slot1=2, vo_spool_library_spools={"slot0": 16, "slot1": 17})
        self.tick()
        save = self.printer.save_variables.cmd_SAVE_VARIABLE

        def failing(gcmd):
            raise CommandError("Unable to save variable")
        self.printer.save_variables.cmd_SAVE_VARIABLE = failing
        with self.assertLogs(level="ERROR"):
            self.save(slot0=0)
        self.assertEqual(self.printer.webhooks.active, 17)
        self.printer.save_variables.cmd_SAVE_VARIABLE = save
        self.wait(10)
        self.assertEqual(self.status(module)["spools"], {"slot1": 17})

    def test_variables_change_only_with_a_slots_spool(self):
        self.module(slot1=2, last_load_slot="slot1", vo_spool_library_spools={"slot1": 17})
        before = self.printer.save_variables.allVariables
        self.read(1, None)
        self.read(1, FIRST, FIRST_UID)
        self.ask("find", 1)
        self.answer(0, CHECK=1)
        self.wait(10)
        self.printer.webhooks.disconnect()
        self.wait(10)
        self.printer.webhooks.connect("library")
        self.wait(10)
        self.assertIs(self.printer.save_variables.allVariables, before)


class PlaceTests(SlotsTestCase):
    """Where spools are kept follows what Moonraker has registered, also while a print runs or is paused, when the
    slots keep moving and the operator can't be asked."""

    KEPT = {"slot1": 2, "slot2": 1, "vo_spoolman_spools": {"slot1": 30, "slot2": 41},
            "vo_spool_library_spools": {"slot1": 17, "slot2": 18}}

    def change(self, place):
        """Moonraker restarting with the choice changed."""
        self.printer.webhooks.disconnect()
        self.tick()
        self.printer.webhooks.connect(place)
        self.tick()

    def test_changing_place_and_back_keeps_each_ones_slots(self):
        module = self.module(**self.KEPT)
        self.tick()
        self.assertEqual((self.status(module)["place"], self.printer.webhooks.active), ("spoolman", 30))
        self.change("library")
        self.assertEqual((self.status(module)["place"], self.printer.webhooks.active), ("library", 17))
        self.assertEqual(self.status(module)["spools"], {"slot1": 17, "slot2": 18})
        self.save(slot2=0)  # taken out while the library is in use
        self.change("spoolman")
        self.assertEqual((self.status(module)["spools"], self.printer.webhooks.active), ({"slot1": 30}, 30))
        self.save(slot1=0)
        self.save(slot1=1)  # ran out and filled again on Spoolman
        self.change("library")
        self.assertEqual((self.status(module)["spools"], self.printer.webhooks.active), ({}, None))
        self.assertEqual([ask["action"] for ask in self.printer.webhooks.asks], ["start"])
        self.assertEqual(Printer.console, ["Spoolman: 1B has a new spool, so it no longer has spool 30."])

    def test_a_spool_picked_without_slot_spools_is_still_spoolmans_after_the_library(self):
        self.module(slot1=2)
        self.printer.webhooks.active = 12  # picked in Fluidd
        self.change("library")
        self.assertIsNone(self.printer.webhooks.active)
        self.change("spoolman")
        self.save(last_load_slot="slot2")
        self.assertEqual(self.printer.webhooks.active, 12)

    def test_the_last_slot_emptied_while_the_library_is_in_use_leaves_spoolman_no_active_spool(self):
        module = self.module(slot1=2, vo_spoolman_spools={"slot1": 30})
        self.tick()
        self.assertEqual(self.printer.webhooks.active, 30)
        self.change("library")
        self.save(slot1=0)
        self.save(slot1=1)
        self.change("spoolman")
        self.assertEqual((self.status(module)["spools"], self.printer.webhooks.active), ({}, None))
        self.assertEqual(Printer.console, [])

    def test_a_spool_no_slot_has_is_not_active_when_spoolman_comes_back_after_a_klipper_restart(self):
        """Spoolman's only slot spool was active, and its slot emptied on the library with Klipper restarted since.
        Moonraker brought it back as the active spool, and filament was charged to it."""
        for place in ("library", "off"):
            with self.subTest(place=place):
                self.module(slot1=2, vo_spoolman_spools={"slot1": 30})
                self.tick()
                self.restart(place)
                self.tick()
                self.save(slot1=0)
                self.save(slot1=1)
                module = self.restart(place)
                self.tick()
                self.printer.webhooks.active_spools["spoolman"] = 30  # as Moonraker's database has it
                self.change("spoolman")
                self.assertIsNone(self.printer.webhooks.active)
                self.assertEqual(self.status(module)["spools"], {})
                self.printer.webhooks.active = 12  # picked in Fluidd since
                self.save(last_load_slot="slot2")
                self.change(place)
                self.change("spoolman")
                self.assertEqual(self.printer.webhooks.active, 12, "cleared once")
                self.restart()
                self.tick()
                self.assertEqual(self.printer.webhooks.calls, 0)

    def test_the_librarys_slots_are_never_locations_in_spoolman(self):
        """Moonraker's Spoolman component reads the status as soon as it connects, which can be before Klipper has seen
        that spools are kept in Spoolman again. It is told once the spools listed are Spoolman's."""
        module = self.module(**self.KEPT, vo_spoolman_locations=True)
        self.change("library")
        self.assertEqual((self.status(module)["spools"], self.status(module)["locations"]),
                         ({"slot1": 17, "slot2": 18}, None))
        told = self.printer.webhooks.located
        self.save(slot2=0)
        self.assertEqual(self.printer.webhooks.located, told)
        self.printer.webhooks.disconnect()
        self.printer.webhooks.connect("spoolman")
        self.assertIsNone(self.status(module)["locations"])
        self.tick()
        self.assertEqual((self.status(module)["spools"], self.status(module)["locations"]), ({"slot1": 30}, True))
        self.assertEqual(self.printer.webhooks.located, told + 1)

    def test_replies_name_the_place_in_use(self):
        for place, name in (("library", "Spool library: "), ("spoolman", "Spoolman: ")):
            with self.subTest(place=place):
                self.module(place, last_load_slot="slot-1")
                self.slot()
                self.slot(AUTO_CREATE=1)
                self.assertEqual([line[:len(name)] for line in Printer.console], [name] * 2)
                for params in ({"WEIGHT": 750}, {"SPOOL": 5}):
                    with self.assertRaisesRegex(CommandError, "^" + name):
                        self.slot(**params)

    def test_an_answer_from_the_other_place_changes_nothing(self):
        module = self.module("library", slot0=1, slot1=2, vo_spool_library_spools={"slot1": 17})
        self.read(0, FIRST, FIRST_UID)
        asked, = self.printer.webhooks.asks
        self.change("spoolman")
        self.printer.webhooks.finds_tags = True
        self.printer.commands["_VO_SPOOL_LIBRARY_TAG"](Gcmd(SLOT=0, READ=asked["read"], SPOOL=5))
        self.assertEqual(self.status(module)["spools"], {})
        self.read(0, FIRST, FIRST_UID)
        find, = self.printer.webhooks.finds
        self.change("library")
        self.printer.commands["_VO_SPOOL_LIBRARY_TAG"](Gcmd(SLOT=0, TAG=FIRST, READ=find["request"], SPOOL=146))
        self.assertEqual(self.status(module)["spools"], {"slot1": 17})
        self.assertEqual(self.printer.webhooks.asks[-1]["action"], "find", "the library learns of the slot's tag")

    def test_a_disconnect_keeps_the_last_places_slots_and_follows_them(self):
        """Moonraker restarting during a print, a pause, or a runout. The slots go on as they were, and it's told of
        the change once it's back."""
        for place, active in (("spoolman", 41), ("library", 18)):
            with self.subTest(place=place):
                module = self.module(place, **self.KEPT)
                self.tick()
                kept = self.status(module)["spools"]
                self.printer.webhooks.disconnect()
                self.tick()
                self.assertEqual((self.status(module)["place"], self.status(module)["spools"]), (None, kept))
                self.save(slot1=0)
                self.save(last_load_slot="slot2")
                self.assertEqual(self.status(module)["spools"], {"slot2": active})
                self.printer.webhooks.connect(place)
                self.tick()
                self.assertEqual((self.status(module)["place"], self.printer.webhooks.active), (place, active))

    def test_a_tag_read_while_the_library_is_away_is_asked_about_once_it_is_back(self):
        module = self.module("library", slot0=1, slot1=2, vo_spool_library_spools={"slot1": 17})
        self.tick()
        self.printer.webhooks.disconnect()
        self.read(0, FIRST, FIRST_UID)
        self.save(slot2=1)
        self.assertEqual(self.printer.webhooks.asks, [])
        self.printer.webhooks.connect("library")
        self.tick()
        self.assertEqual([(ask["action"], ask["tag"]) for ask in self.printer.webhooks.asks], [("find", FIRST_UID)])
        self.assertEqual(self.status(module)["spools"], {"slot1": 17})

    def test_reads_before_moonraker_connects_wait_for_its_place(self):
        """The Box reads its slots as Klipper starts, before Moonraker has said where spools are kept."""
        variables = {"slot0": 1, "slot1": 2, "vo_spoolman_spools": {"slot0": 29, "slot1": 30},
                     "vo_spool_library_spools": {"slot0": 16, "slot1": 17}}
        module = self.module("away", **variables)
        self.read(0, FIRST, FIRST_UID)
        self.save(slot2=1)
        self.assertEqual(Printer.console, [])
        self.printer.webhooks.connect("spoolman")
        self.tick()
        self.assertEqual((self.status(module)["spools"], self.status(module)["needs_spool"]), ({"slot1": 30}, ["slot0"]))
        self.assertIn("1A has a spool with a new tag", Printer.console[-1])

        module = self.module("away", **variables)
        self.read(0, FIRST, FIRST_UID)
        self.printer.webhooks.connect("library")
        self.tick()
        self.assertEqual((Printer.console, self.status(module)["spools"]), ([], {"slot0": 16, "slot1": 17}))
        self.assertEqual([ask["spool"] for ask in self.printer.webhooks.asks], [16])
        self.assertEqual(self.printer.save_variables.allVariables["vo_spoolman_spools"], {"slot0": 29, "slot1": 30})

    def test_with_spools_off_nothing_is_asked_or_said(self):
        module = self.module("off", slot0=1, slot1=2, vo_spool_library_spools={"slot0": 16})
        self.read(0, FIRST, FIRST_UID)
        self.save(slot0=0)
        self.assertEqual((self.status(module)["place"], self.status(module)["spools"]), (None, {}))
        self.assertEqual((Printer.console, self.printer.webhooks.asks, self.printer.webhooks.calls), ([], [], 0))


if __name__ == "__main__":
    unittest.main()
