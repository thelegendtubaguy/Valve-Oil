# vo:spool-library
# The printer's own spool library as a Moonraker component, installed in
# QIDI's Moonraker virtualenv beside vo_moonraker_fixes.py, which loads it.
#
# It is Moonraker's Spoolman component as Valve Oil patches it
# (installer/runtime/moonraker_spoolman.py), connected to the library that
# vo-services filaments serves on this printer. Counting, reconnecting, the
# server.spoolman.* requests, and the notifications are all Spoolman's.
# What differs:
# - Its settings are fixed here, so moonraker.conf needs no section for it.
# - Clients see it as vo_spool_library, not spoolman, and it stays out of
#   Spoolman's announcements and the print history, so Fluidd shows nothing.
# - Its active spool has a database key of its own, so a number from a
#   Spoolman server is never charged here, nor the other way round.
# - Klipper reaches it through its own remote methods, and one request finds,
#   starts, or changes a slot's spool.
# - Its spools have no locations.
# - A spool the library turns out not to have leaves its slot, since Klipper
#   may have been down when it was deleted.

import logging
import re

from moonraker.components.spoolman import ACTIVE_SPOOL_KEY, SpoolManager

ADDRESS = "http://127.0.0.1:7135/spools"
# Each spool's use is written at most once a minute.
SYNC_RATE = 60
LIBRARY_SPOOL_KEY = "vo_spool_library.spool_id"
ACTIONS = ("find", "start", "new", "give", "filament")
# Longer than any name in the filament library.
MAX_TEXT = 128


class _Settings:
    """The settings SpoolManager reads from its section of moonraker.conf."""

    def __init__(self, server):
        self.server = server

    def get_server(self):
        return self.server

    def get(self, option):
        return {"server": ADDRESS}[option]

    def getint(self, option, **_limits):
        return {"sync_rate": SYNC_RATE}[option]


class _Database:
    """Moonraker's database, with the library's active spool in place of
    Spoolman's."""

    def __init__(self, database):
        self.database = database

    def get_item(self, namespace, key, default):
        return self.database.get_item(namespace, self._key(key), default)

    def insert_item(self, namespace, key, value):
        return self.database.insert_item(namespace, self._key(key), value)

    @staticmethod
    def _key(key):
        return LIBRARY_SPOOL_KEY if key == ACTIVE_SPOOL_KEY else key


class _LeftOut:
    """Stands in for the print history and the announcements."""

    def register_auxiliary_field(self, field):
        pass

    def register_feed(self, name):
        pass


class _Server:
    """Moonraker's server while SpoolManager sets itself up."""

    def __init__(self, server):
        self._server = server

    def __getattr__(self, name):
        return getattr(self._server, name)

    def lookup_component(self, name):
        if name in ("history", "announcements"):
            return _LeftOut()
        component = self._server.lookup_component(name)
        return _Database(component) if name == "database" else component

    def register_remote_method(self, name, callback):
        """Spoolman's methods aren't the library's. Klipper tells the two
        apart by the methods that are there."""


class _HttpClient:
    """Moonraker's HTTP client. SpoolManager looks up its active spool with
    get and charges spools with PUT. GONE is told of each one the library
    says it doesn't have, whose use SpoolManager then drops."""

    def __init__(self, client, gone):
        self._client = client
        self._gone = gone

    async def get(self, url, **options):
        return self._seen(url, await self._client.get(url, **options))

    async def request(self, method, url, **options):
        response = await self._client.request(method=method, url=url,
                                              **options)
        return self._seen(url, response) if method == "PUT" else response

    def _seen(self, url, response):
        spool = re.search(r"/v1/spool/(\d+)(?:/use)?$", url)
        if spool and response.status_code == 404:
            self._gone({"id": int(spool.group(1))})
        return response


def _is_filament(value):
    if not isinstance(value, dict):
        return False
    texts = [value.get(key) for key in ("library", "vendor", "name", "material")]
    colors = value.get("colors")
    return (all(text is None or (isinstance(text, str) and len(text) <= MAX_TEXT
                                 and not re.search("[\x00-\x1f\x7f]", text))
                for text in texts)
            and isinstance(colors, list) and len(colors) <= 16
            and all(isinstance(color, str)
                    and re.fullmatch("[0-9A-Fa-f]{6}", color)
                    for color in colors)
            and isinstance(value.get("gradient", False), bool))


class SpoolLibrary(SpoolManager):
    def __init__(self, config):
        server = config.get_server()
        super().__init__(_Settings(_Server(server)))
        self.server = server
        self.http_client = _HttpClient(self.http_client, self._vo_forget)
        server.register_remote_method("vo_spool_library_slot", self._slot)
        server.register_remote_method("vo_spool_library_set_active",
                                      self.set_active_spool)

    async def component_init(self):
        try:
            await super().component_init()
        except Exception:
            # Raising here would put a warning in every client.
            logging.exception("vo_spool_library: spools aren't counted")

    def _vo_locations_changed(self, *args):
        """Locations are Spoolman's."""

    def _slot(self, slot, read, action, spool=None, tag=None, filament=None):
        """Klipper asks for the spool of SLOT, and is answered with
        _VO_SPOOL_LIBRARY_TAG. READ names the request."""
        if (type(slot) is not int or not 0 <= slot <= 16
                or not isinstance(read, str)
                or not re.fullmatch("[0-9a-f]{16}", read)
                or action not in ACTIONS
                or (spool is not None
                    and (type(spool) is not int or spool <= 0))
                or (tag is not None
                    and (not isinstance(tag, str)
                         or not re.fullmatch("(?:[0-9A-F]{2}){4,10}", tag)))
                or (filament is not None and not _is_filament(filament))):
            logging.warning("vo_spool_library: ignored a slot request that "
                            "isn't in the form Klipper sends")
            return
        self._vo_start(self._answer(read, {
            "slot": slot, "action": action, "spool": spool, "tag": tag,
            "filament": filament}))

    async def _answer(self, read, body):
        spool, note = 0, " CHECK=1"
        try:
            # One at a time, so the library has them in Klipper's order.
            async with self._vo_registration:
                if self.ws_connected and not self.is_closing:
                    spool, note = await self._ask(body)
        except Exception as error:
            # The request holds a tag's UID, so only the kind is logged.
            logging.warning("vo_spool_library: no answer for slot %d: %s",
                            body["slot"], type(error).__name__)
        await self._vo_tell(f"_VO_SPOOL_LIBRARY_TAG SLOT={body['slot']} "
                            f"READ={read} SPOOL={spool}{note}")

    async def _ask(self, body):
        response = await self.http_client.request(
            method="POST", url=f"{self.spoolman_url}/v1/spool/slot",
            body=body, connect_timeout=1., request_timeout=3.,
            enable_cache=False)
        if response.has_error():
            logging.warning("vo_spool_library: the library answered slot %d "
                            "with %d", body["slot"], response.status_code)
            return 0, " CHECK=1"
        spool = response.json()["spool"]
        if spool is None:
            return 0, ""
        # The colors a spool's tag may not know all of.
        filament = spool.get("filament") or {}
        colors = str(filament.get("multi_color_hexes") or "")
        if not re.fullmatch("[0-9A-Fa-f]{6}(?:,[0-9A-Fa-f]{6})+", colors):
            return self._vo_id(spool), ""
        gradient = filament.get("multi_color_direction") == "longitudinal"
        return self._vo_id(spool), f" COLORS={colors} GRADIENT={gradient:d}"


def load_component(config):
    return SpoolLibrary(config)
