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
FORGET_START_STOCK = ("                os.makedirs(cache_path, exist_ok=True)",)
FORGET_START_PATCHED = ("                await self._vo_forget_print_record()",) + FORGET_START_STOCK
FORGET_DOWNLOAD_STOCK = ("            # 4. 清空目录内部（不删除目录本身）",)
FORGET_DOWNLOAD_PATCHED = ("            await self._vo_forget_print_record()",) + FORGET_DOWNLOAD_STOCK
# Patched by releases before 26.12.15.1, which let a start during a print empty .cache.
FIRST_BLOCKS = ((REQUEST_STOCK, REQUEST_PATCHED), (CLOUD_STOCK, CLOUD_PATCHED), (START_STOCK, START_PATCHED))
# Patched by releases from 26.12.15.1, which kept the last print's power-loss record.
PREVIOUS_BLOCKS = FIRST_BLOCKS + ((HELPER_STOCK, HELPER_PATCHED), (WEB_STOCK, WEB_PATCHED),
                                  (CACHE_STOCK, CACHE_PATCHED))
BLOCKS = PREVIOUS_BLOCKS + ((FORGET_HELPER_STOCK, FORGET_HELPER_PATCHED), (FORGET_START_STOCK, FORGET_START_PATCHED),
                            (FORGET_DOWNLOAD_STOCK, FORGET_DOWNLOAD_PATCHED))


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
    for boundary in (len(BLOCKS), len(PREVIOUS_BLOCKS), len(FIRST_BLOCKS), 0):
        if recognized and all((is_patched if i < boundary else is_stock)(*block)
                              for i, block in enumerate(blocks)):
            result = text
            for stock, patched in blocks[boundary:]:
                result = result.replace(stock, patched, 1)
            compile(result, "klippy_apis.py", "exec")
            return result
    raise MoonrakerKlippyApisError("Moonraker klippy_apis.py does not match the reviewed QIDI source; preserving it.")
