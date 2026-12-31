from __future__ import annotations

import asyncio
import hashlib
import json
import types
import unittest

from installer.runtime import moonraker_spoolman
from installer.tests.helpers import FIXTURES_ROOT
from installer.tests.moonraker_fakes import Response, Server, load_spoolman

STOCK = (FIXTURES_ROOT / "moonraker_spoolman.py").read_text()
UID, TAG = "60F20C3B", "1a2b3c4d"
# The last release that wrote each version of the file, the fixture its lookup is in, and the SHA-256 of the whole file
# it wrote over STOCK.
RELEASED = {
    "26.12.27.1": ("moonraker_spoolman_26_12_27_1_lookup.py",
                   "dfb3021256d753a5b0e8b8d441a4fc6611bdc74627777f1c1e1a1ab00e0c1181"),
    "26.12.26.2": ("moonraker_spoolman_26_12_26_2_lookup.py",
                   "a19f2e194d548564e5342b8a14ef649211f6df43bfbd40ad9a1d25ab7d951ad4"),
    "26.12.22.4": ("moonraker_spoolman_26_12_21_1_lookup.py",
                   "f4c6303eb12d945d41504ab86b1abde565427c970f8148d5fc5c72cb978ed659"),
    "26.12.20.1": ("moonraker_spoolman_26_12_19_1_lookup.py", 
                   "ab99349afb2a34e2bf4479ff04b9a6061eabe6c3220ee89c42e00e5255ce6fa7"),
    "26.12.18.1": ("moonraker_spoolman_26_12_17_2_lookup.py", 
                   "8b41cb2c8e81e66361214cd647874a66942ad4c86d42d4aefedfe9bc35212501"),
    "26.12.17.1": ("moonraker_spoolman_pre_26_12_17_2_lookup.py", 
                   "4d7d99740d612897cc7874a5c04a8bd7e80b956eb661fd3e14d17aed5e00aab1"),
    "26.12.06.1": ("moonraker_spoolman_pre_26_12_17_2_lookup.py", 
                   "2440212e05e2046d054f3a048ea1b1576b323cc3212706db552229ed0d76f9fa"),
}


def sha256(text):
    return hashlib.sha256(text.encode()).hexdigest()


def with_blocks(text, blocks):
    for before, after in blocks:
        text = text.replace("\n".join(before) + "\n", "\n".join(after) + "\n", 1)
    return text


def released_files(stock):
    """The file each release in RELEASED wrote over QIDI's, by release."""
    find = "\n".join(moonraker_spoolman.FIND_STOCK) + "\n"
    files = {}
    for release, (fixture, written) in RELEASED.items():
        lookup = (FIXTURES_ROOT / fixture).read_text()
        if release == "26.12.06.1":
            lookup = lookup.replace(', "openspool"):', "):", 1)
        text = stock.replace(find, lookup + find, 1)
        remote = moonraker_spoolman.LOCATIONS_REMOTE if release == "26.12.27.1" else moonraker_spoolman.SCAN_REMOTE
        files[release] = with_blocks(text, moonraker_spoolman.RELEASED_BLOCKS + (
            (moonraker_spoolman.REMOTE_STOCK, remote),))
        assert sha256(files[release]) == written, f"{release} wrote another file"
    return files


class MoonrakerSpoolmanTests(unittest.TestCase):
    component = load_spoolman(moonraker_spoolman.patch_spoolman(STOCK))

    def test_upstream_spool_change_reaches_moonraker_clients(self):
        async def run():
            server = Server(asyncio.get_running_loop(), None)
            config = types.SimpleNamespace(get_server=lambda: server, get=lambda name: "https://spoolman.example",
                                           getint=lambda name, default=None, minval=None: default)
            manager = self.component.SpoolManager(config)
            self.assertIn(("vo_spool_library:spool_changed", "notify_vo_spool_library_changed"), server.notifications)
            change = {"resource": "spool", "type": "updated", "payload": {"id": 7, "remaining_weight": 490}}
            manager._decode_message(json.dumps(change))
            filament = {"resource": "filament", "type": "updated", "payload": {"id": 2}}
            manager._decode_message(json.dumps(filament))
            manager._decode_message(json.dumps({"resource": "setting", "type": "updated", "payload": {"id": 1}}))
            self.assertEqual(server.events, [("vo_spool_library:spool_changed", change)])
            deleted = []
            manager.spool_id = 7
            manager.pending_reports[7] = 15
            manager.set_active_spool = deleted.append
            removed = {"resource": "spool", "type": "deleted", "payload": {"id": 7}}
            manager._decode_message(json.dumps(removed))
            self.assertEqual(deleted, [None])
            self.assertNotIn(7, manager.pending_reports)
            self.assertEqual(server.events[-1], ("vo_spool_library:spool_changed", removed))
            # The slot and tags in Klipper lose it too, and only a deleted spool.
            await asyncio.gather(*manager._vo_slot_tasks)
            self.assertEqual(server.klippy_apis.gcode, ["VO_SPOOL_LIBRARY FORGET=7"])
            manager._decode_message(json.dumps(dict(removed, payload={"id": "7 SLOT=0"})))
            self.assertFalse(manager._vo_slot_tasks)
            status = await manager._handle_status_request(None)
            self.assertIs(status["vo_spool_changes"], True)
        asyncio.run(run())

    def find(self, response=None, connected=True, **params):
        """Klipper's vo_spoolman_find_tag call for one read; the Spoolman URLs asked and the G-code answered."""
        async def run():
            server = Server(asyncio.get_running_loop(), response)
            config = types.SimpleNamespace(get_server=lambda: server, get=lambda name: "http://spoolman.local:7912",
                                           getint=lambda name, default=None, minval=None: default)
            manager = self.component.SpoolManager(config)
            manager.ws_connected = connected
            server.remote_methods["vo_spoolman_find_tag"](**{"slot": 5, "tag": TAG, "uid": UID, **params})
            while manager._vo_slot_tasks:
                await asyncio.sleep(0)
            return server.http_client.urls, server.klippy_apis.gcode
        return asyncio.run(run())

    def test_a_tag_linked_in_spoolman_gives_the_slot_its_spool(self):
        """Issue 679: Spoolman 0.27 links tags to spools by UID, and Valve Oil now asks it about each tag the Box
        reads."""
        spool = {"id": 146, "tags": [{"uid": UID, "format": "ntag"}]}
        urls, gcode = self.find(Response(body=[spool]))
        self.assertEqual(urls, ["http://spoolman.local:7912/api/v1/spool?tag=" + UID])
        self.assertEqual(gcode, ["_VO_SPOOL_LIBRARY_TAG SLOT=5 TAG=%s SPOOL=146" % TAG])

    def test_without_a_spool_from_spoolman_the_read_stands(self):
        """Every way of not getting a spool is answered with SPOOL=0, so the read's message isn't held back. A Spoolman
        before 0.27 ignores the tag filter and lists every spool, none of which may be taken for the tag's. A miss on
        the tag filter asks for the plain spool list, where card_uids spools are found."""
        for response, connected in ((Response(body=[{"id": 3}, {"id": 4, "tags": []}]), True),
                                    (Response(body=[]), True), (Response(500, {"message": "error"}), True),
                                    (OSError("unreachable"), True), (Response(body=[]), False)):
            with self.subTest(response=response, connected=connected):
                urls, gcode = self.find(response, connected)
                self.assertEqual(len(urls), (1 if isinstance(response, Exception) else 2) * int(connected))
                self.assertEqual(gcode, ["_VO_SPOOL_LIBRARY_TAG SLOT=5 TAG=%s SPOOL=0" % TAG])

    def test_a_card_uids_spool_is_found_without_a_tag_link(self):
        """Tools that provision OpenSpool tags record the UID in the spool's card_uids extra instead of linking a
        Spoolman tag; the lookup finds the spool there too."""
        spools = [{"id": 3}, {"id": 15, "extra": {"card_uids": "\"%s,04463391E52A81\"" % UID}}]
        urls, gcode = self.find(Response(body=spools))
        self.assertEqual(urls, ["http://spoolman.local:7912/api/v1/spool?tag=" + UID,
                                "http://spoolman.local:7912/api/v1/spool"])
        self.assertEqual(gcode, ["_VO_SPOOL_LIBRARY_TAG SLOT=5 TAG=%s SPOOL=15" % TAG])

    def test_only_a_slot_tag_and_uid_as_klipper_sends_them_reach_spoolman_and_klipper(self):
        for params in ({"uid": "60F20C3B&limit=1"}, {"uid": "60f20c3b"}, {"tag": "1A2B3C4D SPOOL=9"}, {"slot": 17},
                       {"slot": True}):
            with self.subTest(params=params):
                self.assertEqual(self.find(Response(body=[]), **params), ([], []))

    def test_earlier_releases_patch_gains_the_lookup_and_others_are_left_alone(self):
        patched = moonraker_spoolman.patch_spoolman(STOCK)
        self.assertEqual(moonraker_spoolman.patch_spoolman(patched), patched)
        earlier = with_blocks(STOCK, moonraker_spoolman.EARLIER_BLOCKS)
        self.assertNotIn("vo_spoolman_find_tag", earlier)
        # As 26.11.22.3 through 26.12.03.2 wrote it.
        self.assertEqual(sha256(earlier), "f0afcc4dca41af7fd3665bc244dc896bb8f397ee59ee634ee1706ff4e2652936")
        first_lookup = with_blocks(earlier, moonraker_spoolman.FIRST_LOOKUP)
        notifying = with_blocks(STOCK, moonraker_spoolman.RELEASED_BLOCKS + moonraker_spoolman.FIRST_LOOKUP)
        for written in (earlier, first_lookup, notifying):
            self.assertEqual(moonraker_spoolman.patch_spoolman(written), patched)
        # A lookup no version wrote isn't left beside this one.
        with self.assertRaises(moonraker_spoolman.MoonrakerSpoolmanError):
            moonraker_spoolman.patch_spoolman(first_lookup.replace("0 <= slot <= 16", "0 <= slot < 16", 1))
        with self.assertRaises(moonraker_spoolman.MoonrakerSpoolmanError):
            moonraker_spoolman.patch_spoolman(patched.replace("_vo_scan", "_custom_scan", 1))
        with self.assertRaises(moonraker_spoolman.MoonrakerSpoolmanError):
            moonraker_spoolman.patch_spoolman(patched.replace("_vo_locate", "_custom_locate", 1))
        crlf = STOCK.replace("\n", "\r\n")
        self.assertEqual(moonraker_spoolman.patch_spoolman(crlf), patched.replace("\n", "\r\n"))
        partial = STOCK.replace("\n".join(moonraker_spoolman.PING_STOCK), "\n".join(moonraker_spoolman.PING_PATCHED))
        with self.assertRaises(moonraker_spoolman.MoonrakerSpoolmanError):
            moonraker_spoolman.patch_spoolman(partial)

    def test_an_install_written_by_a_recent_release_upgrades_to_this_generation(self):
        """Release 26.12.27.1 wrote a scan that names Klipper's module for Spoolman and doesn't tell it of a deleted
        spool, 26.12.23.1 through 26.12.26.2 one without spool locations too, 26.12.21.1 through 26.12.22.4 one that
        doesn't name Snapmaker tags, 26.12.19.1 and
        26.12.20.1 wrote a lookup that let a failed spool-list check pass, 26.12.17.2 and 26.12.18.1 wrote one
        without card_uids, releases back to 26.12.14.1 wrote one that also refused slot 16, and 26.12.06.1 wrote
        that one without OpenSpool tags. The whole file each release wrote is recognized and upgraded, not refused."""
        for release, written in released_files(STOCK).items():
            with self.subTest(release=release):
                patched = moonraker_spoolman.patch_spoolman(written)
                self.assertEqual(patched, moonraker_spoolman.patch_spoolman(STOCK))
                self.assertIn("_vo_extra", patched)
                self.assertIn("0 <= slot <= 16", patched)
                load_spoolman(patched)  # the upgraded file compiles and imports

    def test_a_change_to_the_patch_keeps_the_version_it_replaces(self):
        """An update refuses a file an earlier release wrote once the patch no longer recognizes it."""
        self.assertEqual(
            sha256(moonraker_spoolman.patch_spoolman(STOCK)),
            "0a7c2c3357be8eb1a5d9bc642921e8a9a4fd7488ee2067c9164845d1bcf67bab",
            "The patch writes a different file. If a release wrote the one it replaces, add that one to GENERATIONS in "
            "moonraker_spoolman.py and to RELEASED here, then update this hash and SPOOLMAN_SHA256 in "
            "vo_moonraker_fixes.py.")


class RegistrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.server = Server(asyncio.get_running_loop(), None)
        self.read = "a" * 16
        self.current = self.read
        self.profile = {"vendor": "Elegoo", "name": "Elegoo PLA", "material": "PLA",
                        "colors": ["12AB34"], "format": "qidi"}
        self.pending = {}
        self.calls = []
        self.spools = []
        setattr(self.server.klippy_apis, "query_objects", self.query)
        setattr(self.server.http_client, "request", self.request)
        self.responses = []
        self.match: dict[str, object] = {"matched_spool_id": None, "matched_filament_id": None}
        self.spool = {"id": 71, "archived": False, "tags": []}
        self.linked = dict(self.spool, tags=[{"uid": UID}], used_weight=226)
        self.restart()

    def restart(self):
        config = types.SimpleNamespace(get_server=lambda: self.server, get=lambda name: "https://spoolman.example",
                                       getint=lambda name, default=None, minval=None: default)
        self.manager = MoonrakerSpoolmanTests.component.SpoolManager(config)
        self.manager.ws_connected = True
        self.manager.database = self

    async def query(self, objects, default):
        return {"vo_spool_library": {"tag_reads": {"slot%d" % slot: self.current for slot in (0, 1, 2, 3, 16)}}}

    async def get_item(self, namespace, key, default):
        return self.pending.get(key, default)

    async def insert_item(self, namespace, key, value):
        self.pending[key] = value

    async def delete_item(self, namespace, key):
        del self.pending[key]

    async def request(self, method, url, body, **kwargs):
        path = url.split("/v1/")[1]
        if method == "GET" and path == "spool":
            reply = self.spools  # the spool list every scan asks for, off the script and not counted
            return reply if isinstance(reply, Response) else Response(body=reply)
        self.calls.append((method, path, body))
        if path == "tag/scan":
            return Response(body=dict(self.match, uid=body["uid"], reader_id=body["reader_id"]))
        reply = self.responses.pop(0)
        return reply if isinstance(reply, Response) else Response(body=reply)

    async def ask(self, slot=0, **options):
        params = dict(slot=slot, tag=TAG, uid=UID, profile=self.profile, request=self.read, weight=750)
        self.server.remote_methods["vo_spoolman_find_tag"](**dict(params, **options))
        await asyncio.gather(*self.manager._vo_slot_tasks)
        return self.server.klippy_apis.gcode[-1]

    async def test_one_reader_per_pair_and_only_the_unlinked_spool_is_created(self):
        self.responses = [[], {"id": 3}, {"id": 5}, [], [], self.spool, self.spool, {"uid": UID}, self.linked]
        self.assertIn("SPOOL=71", await self.ask())
        self.assertEqual(self.pending, {})
        self.assertEqual(self.calls[3][2]["color_hex"], "12AB34")
        self.assertEqual(self.calls[6], ("POST", "spool", {"filament_id": 5, "initial_weight": 750}))
        self.assertEqual(self.calls[8], ("POST", "spool/71/tag", {"uid": UID, "format": "qidi"}))
        self.match.update(matched_spool_id=71, spool=self.linked)
        for slot in (1, 2):
            self.assertIn("SPOOL=71", await self.ask(slot))
        self.assertEqual(len(self.calls), 12)
        first, second, third = [body["reader_id"] for _, path, body in self.calls if path == "tag/scan"]
        self.assertEqual(first, second)
        self.assertNotEqual(first, third)

    async def test_the_external_spools_usb_reader_scans_as_its_own_reader(self):
        """A tag the USB reader applies to the external spool reaches Spoolman as the external spool's, not a Box's."""
        self.match.update(matched_spool_id=71, spool=self.linked)
        self.assertIn("SLOT=16 TAG=%s SPOOL=71" % TAG, await self.ask(16))
        self.assertIn("SPOOL=71", await self.ask(0))
        usb, box = [body for _, path, body in self.calls if path == "tag/scan"]
        self.assertEqual(usb["name"], "External spool")
        self.assertTrue(usb["reader_id"].endswith("-usb"))
        self.assertNotEqual(usb["reader_id"], box["reader_id"])

    async def test_only_a_known_weight_allows_creation(self):
        vendor = {"id": 3, "name": "ELEGOO"}
        filament = {"id": 5, "name": "PLA", "material": "PLA", "vendor": vendor, "diameter": 1.75, "color_hex": "12ab34"}
        for catalog in [[], [dict(filament, weight=None)], [filament]]:
            self.responses = [[vendor], catalog]
            self.assertIn("SPOOL=0", await self.ask(weight=0))
            self.assertEqual(self.pending, {})
            self.assertEqual([p for m, p, _ in self.calls if m == "POST"], ["tag/scan"])
            self.calls.clear()
        filament["weight"] = 850
        self.responses = [[vendor], [filament], [], [], self.spool, self.spool, {"uid": UID}, self.linked]
        self.assertIn("SPOOL=71", await self.ask(weight=0))
        self.assertIn(("POST", "spool", {"filament_id": 5, "initial_weight": 850}), self.calls)

    async def test_scans_name_the_tag_formats_spoolman_knows(self):
        for layout, sent in (("openspool", "openspool"), ("tigertag", "tigertag"), ("snapmaker", "snapmaker"),
                             ("something_else", None)):
            await self.ask(weight=None, profile=dict(self.profile, format=layout))
            self.assertEqual([body for _, path, body in self.calls if path == "tag/scan"][-1].get("format"), sent)

    async def test_no_inventory_changes_without_a_current_unlinked_label_and_permission(self):
        await self.ask(weight=None)
        await self.ask(profile=None)
        self.match.update(matched_filament_id=17)
        await self.ask()
        self.match.update(matched_filament_id=None, matched_spool_id=71, spool=dict(self.linked, archived=True))
        self.assertIn("SPOOL=0", await self.ask())
        self.current = None
        self.assertIn("SPOOL=0", await self.ask())
        self.assertEqual([p for _, p, _ in self.calls], ["tag/scan"] * 4)

    async def test_a_card_uids_spool_binds_on_a_read_with_no_registration(self):
        """A card_uids spool binds from the spool list with nothing created, whether or not registration
        would run."""
        self.spools = [{"id": 15, "archived": False, "extra": {"card_uids": '"%s"' % UID}}]
        self.assertIn("SPOOL=15", await self.ask(weight=None))
        self.assertEqual(self.pending, {})
        self.assertIn("SPOOL=15", await self.ask())
        self.assertEqual([m for m, _, _ in self.calls], ["POST"] * 2)  # the two scans, and nothing else

    async def test_a_spool_list_spoolman_fails_on_creates_nothing(self):
        """Registration asks the spool list for a card_uids match before creating a spool. When Spoolman fails
        that request the read ends CHECK=1 rather than creating a second spool for a tag another tool
        provisioned."""
        self.spools = Response(503)
        self.assertIn("SPOOL=0 READ=%s CHECK=1" % self.read, await self.ask())
        self.assertEqual([m for m, _, _ in self.calls], ["POST"])

    async def test_a_spool_list_spoolman_fails_on_ends_a_read_that_cannot_register_as_a_clean_miss(self):
        """Without a weight or a spool to link the read could not create a spool. A spool list Spoolman fails
        ends it as one with no match does: no spool, no CHECK=1, nothing created."""
        self.spools = Response(503)
        answer = await self.ask(weight=None)
        self.assertIn("SPOOL=0 READ=%s" % self.read, answer)
        self.assertNotIn("CHECK", answer)
        self.assertEqual([m for m, _, _ in self.calls], ["POST"])

    async def test_a_spool_list_spoolman_fails_on_answers_no_spool_to_a_lookup(self):
        """Before Klipper restarts the tag is looked up without a scan. A spool list Spoolman fails answers no
        spool there, with no CHECK=1, as a list with no match does."""
        async def get(url, **kwargs):  # the lookups call get; the rest of the suite's requests go through request
            return await self.request("GET", url, None, **kwargs)

        setattr(self.server.http_client, "get", get)
        self.spools = Response(503)
        self.responses = [[]]  # no spool links the tag
        answer = await self.ask(request=None)
        self.assertIn("SPOOL=0", answer)
        self.assertNotIn("CHECK", answer)

    async def test_another_reader_links_the_tag_while_the_catalog_is_loading(self):
        self.responses = [[], {"id": 3}, {"id": 5}, [self.linked]]
        self.assertIn("SPOOL=71", await self.ask())
        self.assertFalse(any(path == "spool" for _, path, _ in self.calls))
        self.assertEqual(self.pending, {})

    async def test_restart_after_link_failure_reuses_the_spool(self):
        self.responses = [[], {"id": 3}, {"id": 5}, [], [], self.spool, self.spool, Response(409)]
        self.assertIn("SPOOL=0", await self.ask())
        self.restart()
        self.responses = [self.spool, {"uid": UID}, self.linked]
        self.assertIn("SPOOL=71", await self.ask())
        self.assertEqual([p for _, p, _ in self.calls].count("spool"), 1)

    async def test_lost_create_reply_requires_a_manual_choice(self):
        self.responses = [[], {"id": 3}, {"id": 5}, [], [], Response(503)]
        self.assertIn("CHECK=1", await self.ask())
        self.restart()
        self.assertIn("CHECK=1", await self.ask())
        self.assertEqual(len(self.calls), 8)
        self.responses = [[], [], self.spool, {"uid": UID}, self.linked]
        self.assertIn("SPOOL=71", await self.ask(report=False, weight=None, link=71))
        self.assertEqual(self.pending, {})


if __name__ == "__main__":
    unittest.main()


class LocationTests(unittest.IsolatedAsyncioTestCase):
    """The locations of the slots' spools, against a Spoolman holding each spool's location."""

    async def asyncSetUp(self):
        self.server = Server(asyncio.get_running_loop(), None)
        self.slots, self.on, self.name = {"slot0": 12, "slot5": 14, "slot16": 9}, True, " Garage "
        self.locations = {12: "Shelf", 14: None, 9: None, 30: "Dry box"}
        self.kept, self.failing, self.patches = {}, set(), []
        setattr(self.server.klippy_apis, "query_objects", self.query)
        setattr(self.server.http_client, "request", self.request)
        config = types.SimpleNamespace(get_server=lambda: self.server, get=lambda name: "https://spoolman.example",
                                       getint=lambda name, default=None, minval=None: default)
        self.manager = MoonrakerSpoolmanTests.component.SpoolManager(config)
        self.manager.ws_connected = True
        self.manager.database = self

    async def query(self, objects, default):
        return {"vo_spool_library": {"spools": dict(self.slots), "locations": self.on}}

    async def get_item(self, namespace, key, default):
        return self.name if namespace == "fluidd" else json.loads(json.dumps(self.kept.get(key, default)))

    async def insert_item(self, namespace, key, value):
        self.kept[key] = value

    async def request(self, method, url, body, **kwargs):
        spool = int(url.rsplit("/", 1)[1])
        if spool not in self.locations or spool in self.failing:
            return Response(503 if spool in self.failing else 404)
        if method == "PATCH":
            self.patches.append((spool, body["location"]))
            self.locations[spool] = body["location"]
        return Response(body={"id": spool, "location": self.locations[spool]})

    async def sync(self, **slots):
        for slot, spool in slots.items():
            self.slots.pop(slot, None)
            if spool:
                self.slots[slot] = spool
        self.patches = []
        self.server.remote_methods["vo_spoolman_locations"]()
        await asyncio.gather(*self.manager._vo_slot_tasks)
        return self.patches

    async def test_a_spool_has_its_slot_as_location_and_gets_its_own_back(self):
        await self.sync()
        placed = {12: "Garage \u00b7 1A", 14: "Garage \u00b7 2B", 9: "Garage \u00b7 External spool", 30: "Dry box"}
        self.assertEqual(self.locations, placed)
        self.assertEqual(await self.sync(), [], "nothing changed")
        await self.sync(slot0=30, slot3=12)
        self.assertEqual((self.locations[30], self.locations[12]), ("Garage \u00b7 1A", "Garage \u00b7 1D"))
        await self.sync(slot0=None, slot3=None)
        self.assertEqual((self.locations[30], self.locations[12]), ("Dry box", "Shelf"))
        self.on = False
        await self.sync()
        self.assertEqual(self.locations, {12: "Shelf", 14: None, 9: None, 30: "Dry box"})
        self.assertEqual(list(self.kept.values()), [{}])

    async def test_a_location_changed_by_hand_stays(self):
        await self.sync()
        self.locations[12] = "Lent out"
        self.assertEqual(await self.sync(), [])
        await self.sync(slot0=None)
        self.assertEqual(self.locations[12], "Lent out")

    async def test_off_or_an_older_klipper_module_changes_nothing(self):
        for self.on in (False, None):
            self.assertEqual(await self.sync(), [])
        self.assertEqual(self.locations[12], "Shelf")

    async def test_a_spool_spoolman_fails_on_or_lost_keeps_the_rest_and_is_tried_again(self):
        self.failing = {12}
        await self.sync(slot1=77)  # 77 isn't in Spoolman
        self.assertEqual((self.locations[12], self.locations[14]), ("Shelf", "Garage \u00b7 2B"))
        self.failing = set()
        await self.sync()
        self.failing = {12}
        await self.sync(slot0=None)
        self.assertEqual(self.locations[12], "Garage \u00b7 1A")
        self.failing = set()
        await self.sync()
        self.assertEqual(self.locations[12], "Shelf")

    async def test_another_printers_slot_is_not_a_location_to_go_back_to(self):
        self.locations[12] = "Attic \u00b7 1C"
        await self.sync()
        self.assertEqual(self.locations[12], "Garage \u00b7 1A")
        await self.sync(slot0=None)
        self.assertIsNone(self.locations[12])

    async def test_a_lost_connection_waits_for_the_next_one(self):
        self.manager.ws_connected = False
        self.assertEqual(await self.sync(), [])
        self.manager.ws_connected = True
        self.manager._vo_locations_changed({"spoolman_connected": True})
        await asyncio.gather(*self.manager._vo_slot_tasks)
        self.assertEqual(self.locations[12], "Garage \u00b7 1A")

    async def test_a_printer_with_no_name_uses_its_host_name_within_spoolmans_limit(self):
        import socket
        self.name = None
        await self.sync()
        self.assertEqual(self.locations[14], f"{socket.gethostname()[:45]} \u00b7 2B")
        self.name = "x" * 90
        await self.sync()
        self.assertLessEqual(max(len(place or "") for place in self.locations.values()), 64)
