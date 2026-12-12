from __future__ import annotations

from .errors import InstallerError


OPERATION = "moonraker_spoolman_box_slots"
FILE = "/home/qidi/moonraker/moonraker/components/spoolman.py"
RESTART_SERVICE = "moonraker.service"

# QIDI ships Moonraker 0.9.3's Spoolman component unchanged. Upstream later fixed two problems that a QIDI Box hits
# (Arksine/moonraker b3f9566 and 06cdffa): usage after a filament change was charged only once the extruder passed
# the furthest point the previous spool reached, so every Box unload's extruder pull went uncharged on the new spool,
# and Tornado before 6.5, which QIDI ships, can drop a pinged websocket early. The ready handler also seeds the last
# extruder position, because vo_spoolman switches spools as soon as Klipper starts, before the toolhead reports a
# move. A spool picked in Fluidd while a Box slot is loaded is passed to vo_spoolman as that slot's spool.
IMPORT_STOCK = (
    "import tornado.websocket as tornado_ws",
    "from ..common import RequestType, HistoryFieldData",
)
IMPORT_PATCHED = (
    "import tornado.websocket as tornado_ws",
    "from tornado import version_info as tornado_version",
    "from ..common import RequestType, HistoryFieldData",
)
INIT_STOCK = (
    "        self._highest_epos: float = 0",
    '        self._current_extruder: str = "extruder"',
)
INIT_PATCHED = (
    "        self._highest_epos: float = 0",
    "        self._last_epos: float = 0",
    "        self._vo_slot_tasks: set = set()",
    '        self._current_extruder: str = "extruder"',
)
PING_STOCK = (
    "                    ping_interval=20.,",
    "                    ping_timeout=60.",
)
PING_PATCHED = (
    "                    # vo: Tornado before 6.5 can close a pinged websocket early",
    "                    ping_interval=None if tornado_version < (6, 5) else 20.",
)
READY_STOCK = ("            self._highest_epos = initial_e_pos",)
READY_PATCHED = ("            self._highest_epos = self._last_epos = initial_e_pos",)
STATUS_STOCK = (
    '        epos: float = toolhead.get("position", [0, 0, 0, self._highest_epos])[3]',
    '        extr = toolhead.get("extruder", self._current_extruder)',
)
STATUS_PATCHED = (
    '        epos: float = toolhead.get("position", [0, 0, 0, self._highest_epos])[3]',
    "        self._last_epos = epos",
    '        extr = toolhead.get("extruder", self._current_extruder)',
)
SET_STOCK = (
    "        self.database.insert_item(DB_NAMESPACE, ACTIVE_SPOOL_KEY, spool_id)",
    "        self.server.send_event(",
)
SET_PATCHED = (
    "        self.database.insert_item(DB_NAMESPACE, ACTIVE_SPOOL_KEY, spool_id)",
    "        # vo: charge the new spool from the current extruder position",
    "        self._highest_epos = self._last_epos",
    "        self.server.send_event(",
)
REQUEST_STOCK = (
    '            spool_id = web_request.get_int("spool_id", None)',
    "            self.set_active_spool(spool_id)",
    "        # For GET requests we will simply return the spool_id",
    '        return {"spool_id": self.spool_id}',
)
REQUEST_PATCHED = (
    '            spool_id = web_request.get_int("spool_id", None)',
    "            self.set_active_spool(spool_id)",
    "            # vo: a spool picked while a QIDI Box slot is loaded is that slot's spool",
    "            task = self.eventloop.create_task(self._vo_assign_loaded_slot(spool_id))",
    "            self._vo_slot_tasks.add(task)",
    "            task.add_done_callback(self._vo_slot_tasks.discard)",
    "        # For GET requests we will simply return the spool_id",
    '        return {"spool_id": self.spool_id}',
    "",
    "    async def _vo_assign_loaded_slot(self, spool_id: Optional[int]) -> None:",
    "        try:",
    "            result = await self.klippy_apis.query_objects(",
    '                {"vo_spoolman": ["loaded_slot"]}, default={}',
    "            )",
    '            if result.get("vo_spoolman", {}).get("loaded_slot") is None:',
    "                return",
    "            await self.klippy_apis.run_gcode(",
    '                f"VO_SPOOLMAN_SLOT SPOOL={spool_id or 0}"',
    "            )",
    "        except Exception:",
    '            logging.exception("Unable to assign the spool to the loaded QIDI Box slot")',
)
# vo_spoolman asks, for each QIDI Box slot read with a tag, which spool Spoolman 0.27 or later links the tag's UID to,
# and is answered with _VO_SPOOLMAN_TAG: the spool, or 0 for none, for Spoolman unreachable, or for an earlier Spoolman.
# An earlier Spoolman ignores the tag filter and lists every spool, so only a spool listing the UID among its tags counts.
REMOTE_STOCK = (
    "        self.server.register_remote_method(",
    '            "spoolman_set_active_spool", self.set_active_spool',
    "        )",
)
REMOTE_PATCHED = (
    "        self.server.register_remote_method(",
    '            "spoolman_set_active_spool", self.set_active_spool',
    "        )",
    "        # vo: the Spoolman spool linked to a QIDI Box slot's spool tag",
    "        self.server.register_remote_method(",
    '            "vo_spoolman_find_tag", self._vo_find_tag',
    "        )",
)
FIND_STOCK = ("    async def _handle_status_request(self, web_request: WebRequest) -> Dict[str, Any]:",)
FIND_PATCHED = (
    "    def _vo_find_tag(self, slot: int, tag: str, uid: str) -> None:",
    "        task = self.eventloop.create_task(self._vo_answer_tag(slot, tag, uid))",
    "        self._vo_slot_tasks.add(task)",
    "        task.add_done_callback(self._vo_slot_tasks.discard)",
    "",
    "    async def _vo_answer_tag(self, slot: int, tag: str, uid: str) -> None:",
    "        if (",
    "            type(slot) is not int or not 0 <= slot < 16",
    '            or not isinstance(tag, str) or re.fullmatch(r"[0-9a-f]{8}", tag) is None',
    '            or not isinstance(uid, str) or re.fullmatch(r"(?:[0-9A-F]{2}){4,10}", uid) is None',
    "        ):",
    "            return",
    "        spool_id = 0",
    "        try:",
    "            if self.ws_connected:",
    "                response = await self.http_client.get(",
    '                    f"{self.spoolman_url}/v1/spool?tag={uid}",',
    "                    connect_timeout=1., request_timeout=3., enable_cache=False",
    "                )",
    "                spools = [] if response.has_error() else response.json()",
    "                for spool in spools if isinstance(spools, list) else []:",
    '                    tags = spool.get("tags") if isinstance(spool, dict) else None',
    '                    if isinstance(tags, list) and any(isinstance(t, dict) and t.get("uid") == uid for t in tags):',
    '                        spool_id = spool["id"] if type(spool.get("id")) is int else 0',
    "                        break",
    "        except Exception:",
    '            logging.exception("Unable to find the spool of a QIDI Box spool tag")',
    "        try:",
    "            await self.klippy_apis.run_gcode(",
    '                f"_VO_SPOOLMAN_TAG SLOT={slot} TAG={tag} SPOOL={spool_id}"',
    "            )",
    "        except Exception:",
    '            logging.exception("Unable to give the QIDI Box slot its tag\'s spool")',
    "",
    "    async def _handle_status_request(self, web_request: WebRequest) -> Dict[str, Any]:",
)
# Patched by releases before 26.12.06.1, which had no tag lookup.
EARLIER_BLOCKS = (
    (IMPORT_STOCK, IMPORT_PATCHED),
    (INIT_STOCK, INIT_PATCHED),
    (PING_STOCK, PING_PATCHED),
    (READY_STOCK, READY_PATCHED),
    (STATUS_STOCK, STATUS_PATCHED),
    (SET_STOCK, SET_PATCHED),
    (REQUEST_STOCK, REQUEST_PATCHED),
)
BLOCKS = EARLIER_BLOCKS + ((REMOTE_STOCK, REMOTE_PATCHED), (FIND_STOCK, FIND_PATCHED))


class MoonrakerSpoolmanError(InstallerError):
    pass


def patch_spoolman(text: str) -> str:
    newline = "\r\n" if "\r\n" in text else "\n"
    blocks = [(newline.join(stock) + newline, newline.join(patched) + newline) for stock, patched in BLOCKS]

    def is_patched(stock: str, patched: str) -> bool:
        return text.count(patched) == 1 and text.count(stock) == patched.count(stock)

    def is_stock(stock: str, patched: str) -> bool:
        return text.count(stock) == 1 and text.count(patched) == 0

    earlier = len(EARLIER_BLOCKS)
    recognized = "class SpoolManager:" in text and 'ACTIVE_SPOOL_KEY = "spoolman.spool_id"' in text
    if recognized and all(is_patched(*block) for block in blocks):
        return text
    if recognized and all(is_stock(*block) for block in blocks[earlier:]) and (
            all(is_stock(*block) for block in blocks[:earlier]) or all(is_patched(*block) for block in blocks[:earlier])):
        result = text
        for stock, patched in blocks:
            if is_stock(stock, patched):
                result = result.replace(stock, patched, 1)
        compile(result, "spoolman.py", "exec")
        return result
    raise MoonrakerSpoolmanError("Moonraker spoolman.py does not match the reviewed QIDI source; preserving it.")
