from __future__ import annotations

from .errors import InstallerError


OPERATION = "moonraker_print_start_3mf_plate"
FILE = "/home/qidi/moonraker/moonraker/components/klippy_apis.py"
RESTART_SERVICE = "moonraker.service"

# QIDI's printer.print.start defaults a missing plate to 1, so a 3MF sliced from another plate fails in
# virtual_sdcard with a missing plate_1.gcode. Slicer uploads pass the plate; Fluidd, history reprints, and the
# job queue do not. A start without a plate now prints the plate the 3MF was sliced on, which is also the plate
# its metadata and preview describe.
REQUEST_STOCK = ("        plateindex: str = web_request.get_str('plateindex', '1')",)
REQUEST_PATCHED = ("        plateindex: Optional[str] = web_request.get_str('plateindex', None)",)
# QIDI's cloud download always sends a plate and publishes it; keep its value defined.
CLOUD_STOCK = ("                plateindex,          # plateindex",)
CLOUD_PATCHED = ('                plateindex or "1",   # plateindex',)
START_STOCK = (
    "    async def start_print(",
    "        self,",
    "        filename: str,",
    "        wait_klippy_started: bool = False,",
    "        user: Optional[UserInfo] = None,",
    '        plateindex: str = "1",',
    '        uid: str = "native",',
    "        need_extract: bool = True,",
    "    ) -> str:",
)
START_PATCHED = (
    "    def _vo_3mf_plate_index(self, filename: str) -> str:",
    "        # vo: a 3MF started without a plate prints the plate it was sliced on",
    '        if not filename.lower().endswith(".3mf"):',
    '            return "1"',
    "        import xml.etree.ElementTree as ET",
    '        path = os.path.join(os.path.expanduser("~"), "printer_data", "gcodes", filename)',
    "        try:",
    "            with zipfile.ZipFile(path) as zf:",
    '                root = ET.fromstring(zf.read("Metadata/slice_info.config"))',
    '            for item in root.findall(".//metadata"):',
    '                if item.get("key") == "index":',
    '                    index = int(item.get("value", "1"))',
    '                    return str(index) if index > 0 else "1"',
    "        except Exception as e:",
    '            logging.warning(f"Unable to read the sliced plate of {filename}: {e}")',
    '        return "1"',
    "",
    "    async def start_print(",
    "        self,",
    "        filename: str,",
    "        wait_klippy_started: bool = False,",
    "        user: Optional[UserInfo] = None,",
    "        plateindex: Optional[str] = None,",
    '        uid: str = "native",',
    "        need_extract: bool = True,",
    "    ) -> str:",
    "        if plateindex is None:",
    "            plateindex = self._vo_3mf_plate_index(filename)",
)
# QIDI's start empties ~/printer_data/.cache, which holds the running or paused print's own file, before it sends
# SDCARD_PRINT_FILE, and its cloud download empties it before the download. Klipper then refuses the start, but QIDI's
# power-loss resume loads the first file in .cache at the print's saved position, so after a power cut it would resume
# the other file over the part. A start during a print is now refused before either touches .cache, with Klipper's
# own refusal (print_guard.py).
HELPER_STOCK = ("    async def _gcode_start_print(self, web_request: WebRequest) -> str:",)
HELPER_PATCHED = (
    "    async def _vo_refuse_start_during_print(self) -> None:",
    "        # vo: a start empties .cache, the print's own file, which the power-loss resume loads",
    '        status = await self.query_objects({"print_stats": ["state"], "virtual_sdcard": ["is_active"]}, default={})',
    '        state = (status.get("print_stats") or {}).get("state")',
    '        if state in ("printing", "paused", "extracting") or (status.get("virtual_sdcard") or {}).get("is_active"):',
    "            raise self.server.error(",
    "                \"SDCARD_PRINT_FILE can't run while a print is running or paused. Cancel the print first.\", 409)",
    "",
    "    async def _gcode_start_print(self, web_request: WebRequest) -> str:",
)
WEB_STOCK = ("        need_extract: bool = web_request.get_boolean('need_extract', True)",)
WEB_PATCHED = WEB_STOCK + ("        await self._vo_refuse_start_during_print()",)
CACHE_STOCK = ('        homedir = os.path.expanduser("~")', "        if(need_extract) :")
CACHE_PATCHED = ("        await self._vo_refuse_start_during_print()",) + CACHE_STOCK
# QIDI's Moonraker keeps the power-loss record of a print that failed or that the power cut off, also once another
# print starts, and the resume prints the file in .cache from the record's layer and position. So the record goes
# before .cache is emptied for another file. Klipper deletes it too as it starts a print (print_guard.py), so a failure
# here doesn't stop the start.
FORGET_HELPER_STOCK = ("    async def _gcode_restart(self, web_request: WebRequest) -> str:",)
FORGET_HELPER_PATCHED = (
    "    async def _vo_forget_print_record(self) -> None:",
    "        # vo: the last print's power-loss record goes before its file in .cache does",
    "        try:",
    '            await self.server.lookup_component("database").delete_value_from_config("print_state", None)',
    "        except Exception:",
    '            logging.exception("Unable to delete the last print\'s power-loss record")',
    "",
) + FORGET_HELPER_STOCK
# QIDI's start copies the file into .cache on Moonraker's event loop, so Moonraker answered nobody until a large file was
# copied: no temperatures, no pause, and no other request. The copy, with the emptying before it, now runs in a worker
# thread. One start runs at a time, so a second one can't empty .cache while the first one's file is copied, and the
# cloud download waits for it before it empties .cache too.
LOCK_STOCK = ("        self.eventloop = self.server.get_event_loop()",)
LOCK_PATCHED = LOCK_STOCK + ("        self._vo_start_lock = asyncio.Lock()",)
NO_SPACE_STOCK = (
    '            msg = "!! Insufficient disk space, unable to read the file."',
    '            self.server.send_event("server:gcode_response", msg)',
)
NO_SPACE_PATCHED = (
    NO_SPACE_STOCK[0],
    "            # vo: runs in a worker thread, and events are sent on the event loop",
    "            self.eventloop.asyncio_loop.call_soon_threadsafe(",
    '                self.server.send_event, "server:gcode_response", msg)',
)
FILL_STOCK = (
    "                os.makedirs(cache_path, exist_ok=True)",
    "                ",
    "                for item in os.listdir(cache_path):",
    "                    item_path = os.path.join(cache_path, item)",
    "                    if os.path.isfile(item_path):",
    "                        os.unlink(item_path)",
    "                    elif os.path.isdir(item_path):",
    "                        shutil.rmtree(item_path)",
    "                        ",
    "                metadata = self.fm.gcode_metadata.metadata.get(filename, None)",
    "                self.copy_file_to_cache(os.path.join(gcodes_path, filename), os.path.join(base_path, target))",
)
FILL_PATCHED = (
    "                def fill_cache() -> None:",
    *(f"    {line}".rstrip() for line in FILL_STOCK[:8]),
    f"    {FILL_STOCK[10]}",
    "",
    FILL_STOCK[9],
    "                await self._vo_forget_print_record()",
    "                # vo: Moonraker answers others while a large file is copied",
    "                await self.eventloop.run_in_thread(fill_cache)",
)
START_END_STOCK = (
    '        self.server.send_event("klippy_apis:job_start_complete", user)',
    "        return ret",
)
START_END_PATCHED = START_END_STOCK + (
    "",
    "    _vo_start_print = start_print",
    "",
    "    async def start_print(self, *args: Any, **kwargs: Any) -> str:",
    "        # vo: one start at a time, from the look at the print's state to Klipper's answer",
    "        async with self._vo_start_lock:",
    "            return await self._vo_start_print(*args, **kwargs)",
)
CLOUD_CACHE_STOCK = ("            # 4. 清空目录内部（不删除目录本身）",)
CLOUD_CACHE_PATCHED = (
    "            # vo: not while a start fills .cache, nor once it prints from it",
    "            async with self._vo_start_lock:",
    "                await self._vo_refuse_start_during_print()",
    "                await self._vo_forget_print_record()",
) + CLOUD_CACHE_STOCK
# QIDI loads aiohttp, megabytes of Moonraker's memory, only for the cloud download, which seldom or never runs.
IMPORT_STOCK = ("import traceback", "import aiohttp", "import time")
IMPORT_PATCHED = ("import traceback", "import asyncio", "import time")
AIOHTTP_STOCK = ("        upload_dir = '/home/qidi/printer_data/.cache'",)
AIOHTTP_PATCHED = ("        import aiohttp  # vo: not for every Moonraker, only for this download",) + AIOHTTP_STOCK
# Patched by releases before 26.12.15.1, which let a start during a print empty .cache.
PREVIOUS_BLOCKS = ((REQUEST_STOCK, REQUEST_PATCHED), (CLOUD_STOCK, CLOUD_PATCHED), (START_STOCK, START_PATCHED))
# Patched by releases up to 26.12.30.1, which copied the file on the event loop and kept the last print's record.
ON_LOOP_BLOCKS = PREVIOUS_BLOCKS + (
    (HELPER_STOCK, HELPER_PATCHED), (WEB_STOCK, WEB_PATCHED), (CACHE_STOCK, CACHE_PATCHED))
BLOCKS = ON_LOOP_BLOCKS + (
    (LOCK_STOCK, LOCK_PATCHED), (NO_SPACE_STOCK, NO_SPACE_PATCHED), (FILL_STOCK, FILL_PATCHED),
    (START_END_STOCK, START_END_PATCHED), (CLOUD_CACHE_STOCK, CLOUD_CACHE_PATCHED), (IMPORT_STOCK, IMPORT_PATCHED),
    (AIOHTTP_STOCK, AIOHTTP_PATCHED), (FORGET_HELPER_STOCK, FORGET_HELPER_PATCHED))


class MoonrakerKlippyApisError(InstallerError):
    pass


def patch_klippy_apis(text: str) -> str:
    newline = "\r\n" if "\r\n" in text else "\n"
    blocks = [(newline.join(stock) + newline, newline.join(patched) + newline) for stock, patched in BLOCKS]

    def is_patched(stock: str, patched: str) -> bool:
        return text.count(patched) == 1 and text.count(stock) == patched.count(stock)

    def is_stock(stock: str, patched: str) -> bool:
        return text.count(stock) == 1 and text.count(patched) == 0

    recognized = "class KlippyAPI(APITransport):" in text and "import zipfile" in text
    # A current install, one from an earlier release, or QIDI's own file.
    for boundary in (len(BLOCKS), len(ON_LOOP_BLOCKS), len(PREVIOUS_BLOCKS), 0):
        if recognized and all((is_patched if i < boundary else is_stock)(*block)
                              for i, block in enumerate(blocks)):
            result = text
            for stock, patched in blocks[boundary:]:
                result = result.replace(stock, patched, 1)
            compile(result, "klippy_apis.py", "exec")
            return result
    raise MoonrakerKlippyApisError("Moonraker klippy_apis.py does not match the reviewed QIDI source; preserving it.")
