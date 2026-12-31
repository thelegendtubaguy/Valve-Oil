# vo:moonraker-fixes
# Moonraker fixes for Valve Oil, installed in QIDI's Moonraker virtualenv and
# imported by vo-moonraker-fixes.pth.
#
# Valve Oil keeps the printer off QIDI's servers. QIDI's Moonraker always
# loads QIDI's compiled mqtt component, which connects only to QIDI's cloud
# broker with the account QIDI's cloud gave the printer, and ignores the
# [mqtt] section of moonraker.conf. Here Moonraker loads upstream Moonraker's
# MQTT component instead (vo_moonraker_mqtt.py, beside this module): with an
# [mqtt] section it connects to that broker as Moonraker documents, for
# example for Home Assistant; without one it connects nowhere. QIDI's
# frp_manager acts only when QIDI's mqtt component calls it, so it starts no
# FRP.
#
# A few keys of QIDI's config table are kept at one value (PINNED):
# - QIDI's LAN-only mode (general.lan_mode) stays on: the touchscreen app then
#   shows LAN Only Mode instead of a cloud login, and stops its own cloud
#   requests before they connect.
# - QIDI's AI detection switches (ai.*, which the touchscreen app writes "1" or
#   "0") stay off. Valve Oil keeps QIDI's AI detection service stopped, so a
#   switch turned on would detect nothing.
# Each is written when Moonraker starts and after any config write that
# changed it; a write of a pinned key itself stores the pinned value and
# answers with it, and skips QIDI's handler, which for general.lan_mode would
# otherwise close the operator's MQTT connection or reconnect QIDI's.
#
# QIDI's /api/qidiclient/* endpoints are served by the one agent connected
# and fail when a slicer has registered as an agent too. They prefer the
# touchscreen app's agent here, which is Valve Oil's agent under the app's
# name.
#
# QIDI's Moonraker checks over D-Bus, as it starts, that the touchscreen app
# and Klipper answer, and only logs what they say. Neither call has a time
# limit, so a Klipper that holds its D-Bus name and doesn't answer keeps
# Moonraker from starting at all: no API, no Fluidd, no touchscreen, until the
# printer restarts (issue #390). Here each D-Bus call made while QIDI's D-Bus
# component starts waits at most DBUS_STARTUP_CALL_TIMEOUT, and one that
# doesn't answer by then gets an error in the form QIDI's code returns for a
# failed call. Its calls once Moonraker has started are left as they are.
#
# Moonraker builds server.files.list by walking the whole root on its event
# loop, and answers each request with a walk of its own. A large G-code
# library, or a USB drive mounted under gcodes/USB, makes one walk take
# seconds, and clients that re-list on every file change (the touchscreen
# app, browsers, phone apps) then keep Moonraker walking back to back: its
# event loop stops for seconds at a time, the touchscreen shows no
# temperatures, Klipper's ready state reaches Moonraker minutes late, and
# requests time out (issue #489). Here the walk runs in a worker thread,
# requests that arrive before a walk starts share it, and the next walk of
# a root starts no sooner than FILE_LIST_GAP_FACTOR times the last one's
# duration after it, at most FILE_LIST_GAP_MAX. Every request still gets a
# list read after it arrived. A walk runs in a thread only when QIDI's code
# for it uses nothing beyond what this fix was reviewed with.
#
# QIDI's moonraker_status_update component reads the status of Moonraker's
# database and timelapse components once a second and keeps a deep copy of
# each, since the database's status is its live config table, which QIDI's
# handlers change in place. It compares the copies with the last ones it
# kept and sends the touchscreen app what changed. Here a copy is made only
# when the status differs from a copy already made. An unchanged status gets
# that copy back, which holds the same types, values, and key order as a new
# copy would, so every comparison, message, and log line stays QIDI's. This
# applies only to the QIDI files listed in STATUS_UPDATE_SHA256.
#
# Every program Moonraker starts runs at Moonraker's own priority, nice -5,
# which Valve Oil gives Moonraker so it answers ahead of the touchscreen and
# the camera. A timelapse render, ffmpeg encoding the print's frames on two
# threads for minutes after the print, then took most of CPUs 0 and 3 from
# Moonraker, and nearly all of them from the VO screen and Valve Oil's
# services at nice 10. Here an ffmpeg Moonraker starts runs FFMPEG_NICE_STEPS
# below Moonraker, at nice 10 like those services, with the same command line
# otherwise, so the video it makes is the same.
#
# moonraker-timelapse takes each frame with wget from the camera's streamer,
# which captures about a frame a second while nobody watches, so that frame can
# be from before the toolhead was parked. Here a frame of the printer's own
# camera comes from Valve Oil's camera service (vo-services camera), which
# wakes the camera and answers with a frame captured after the request. When
# that service doesn't answer in FRESH_FRAME_TIME, the frame comes from the
# streamer after all. Klipper calls vo_timelapse_wake as the toolhead sets off
# to where the frame is taken, so the camera is awake by the time it gets there.
#
# moonraker-timelapse deletes a print's frames when the next file is selected,
# also while ffmpeg still makes the video from them. Here it tells Klipper's
# vo_print_queue when it starts to save a video or the frames, how far it is,
# and when it has ended, so a queued print waits for it. When the operator
# starts the print without the video, Klipper calls vo_timelapse_stop, which
# ends that ffmpeg. The video and the frames are saved as before. The frames'
# zip is written in a worker thread, as Moonraker answers nobody while it
# writes tens of megabytes on its event loop.
#
# Moonraker reads its own memory use once a second from
# /proc/self/smaps_rollup, for which the kernel walks every page Moonraker
# has. Measured on a Plus 5 that read takes 7.9 ms, of 14.3 ms of CPU for all
# the once-a-second statistics. Here the same number comes from
# /proc/self/statm, which takes 0.34 ms, and the files the statistics come
# from stay open. The kernel counts statm's pages for each thread in batches of
# up to 64, so it can differ by some hundred kB.
#
# Four smaller fixes change QIDI's code in one place each, only in the files
# listed in REVIEWED_SHA256:
# - a status update looks only at the objects that changed for each client,
#   rather than at everything the client subscribed to,
# - a client that subscribes again gets the answer to its request without an
#   update sent just before it, and one that subscribes to nothing no longer
#   counts as a subscriber,
# - an edit of a job in the history passes its value to the database apart from
#   the statement, so an apostrophe in it no longer fails, and
# - an upload stays in its root folder, not in one beside it whose name starts
#   with the root's.
#
# Moonraker loads the printer's own spool library (vo_spool_library.py, beside
# this module) after its core components, without a section for it in
# moonraker.conf. It isn't loaded when moonraker.conf has a [spoolman] section,
# or when Moonraker's Spoolman component, which it builds on, isn't the one
# Valve Oil's patch writes (SPOOLMAN_SHA256). Moonraker starts the same without
# it.
#
# The .pth file imports this module in every Python started from Moonraker's
# virtualenv, so importing it only registers import hooks for Moonraker's
# MQTT component and for moonraker.server, moonraker.components.database,
# moonraker.components.extensions, moonraker.components.dbus_manager,
# moonraker.components.file_manager.file_manager,
# moonraker.components.moonraker_status_update,
# moonraker.components.shell_command, moonraker.components.timelapse,
# moonraker.components.proc_stats, moonraker.components.klippy_connection, and
# moonraker.components.history, and the modules the fixes use are imported when
# Moonraker loads those components.

import sys

MQTT_MODULE = "moonraker.components.mqtt"
SERVER_MODULE = "moonraker.server"
SPOOLMAN_MODULE = "moonraker.components.spoolman"
DATABASE_MODULE = "moonraker.components.database"
EXTENSIONS_MODULE = "moonraker.components.extensions"
DBUS_MODULE = "moonraker.components.dbus_manager"
FILE_MANAGER_MODULE = "moonraker.components.file_manager.file_manager"
STATUS_UPDATE_MODULE = "moonraker.components.moonraker_status_update"
SHELL_COMMAND_MODULE = "moonraker.components.shell_command"
TIMELAPSE_MODULE = "moonraker.components.timelapse"
PROC_STATS_MODULE = "moonraker.components.proc_stats"
KLIPPY_CONNECTION_MODULE = "moonraker.components.klippy_connection"
HISTORY_MODULE = "moonraker.components.history"
# QIDI's files these fixes were reviewed with, by sha256 with LF line endings:
# the same in Max 4 01.01.07.01 and 01.01.07.02, Plus 5 01.01.02.01 and
# 01.01.02.02, Smart 5 01.01.02.01, and Q2 01.01.03.04.
REVIEWED_SHA256 = {
    PROC_STATS_MODULE:
        "30d4df123a54ecd1124f520d0d2168fc136d534b9459728bd4c8d40c5dcc2268",
    KLIPPY_CONNECTION_MODULE:
        "b7e8ae15dd8b21250e7de2ce87b1d07e99b210546c8743119d02fe80a40b554c",
    HISTORY_MODULE:
        "1af4d0e199a8122f0ed4413a91c179a46130b274facaf0c5a08285fdac684460",
}
# vo_print_queue's endpoint for the timelapse, told at least this often, in
# seconds, as it stops waiting for a Moonraker it no longer hears.
TIMELAPSE_ENDPOINT = "vo_print_queue/timelapse"
TIMELAPSE_EVERY = 10.
# Between looks at how far the video is.
TIMELAPSE_STEP = 1.
# How long a stop looks for the ffmpeg of a video that has just begun.
TIMELAPSE_STOP = 5.
# The printer's own camera, as the timelapse asks for it.
OWN_CAMERA = frozenset(
    "http://%s/?action=snapshot" % (address,) for address in (
        "localhost/webcam", "127.0.0.1/webcam",
        "localhost:8080", "127.0.0.1:8080"))
# Where the camera service listens (installer/runtime/camera_service.py).
CAMERA_SERVICE = ("127.0.0.1", 7141)
# How long a frame from it may take, in seconds. It waits 0.9 s for a new one.
FRESH_FRAME_TIME = 1.5
NICE = "/usr/bin/nice"
FFMPEG_NICE_STEPS = 15
# QIDI's moonraker_status_update.py, by sha256: Max 4 01.01.06.03 and both
# 01.01.06.04 builds; Max 4 01.01.06.05, 01.01.07.01, and 01.01.07.02, Plus 5
# 01.01.02.01 and 01.01.02.02, and Smart 5 01.01.02.01.
STATUS_UPDATE_SHA256 = frozenset({
    "e971bb825f7efae15d4363bc0aecfa85679d46eabd375647f1be6d75dddada5c",
    "399cdf24df802630d62c33be9430f7a5bdee1a047c9cc5cf9ce3463425bef586",
})
# Copies kept for reuse; QIDI's component has two status providers.
STATUS_COPIES_KEPT = 8
FILE_LIST_GAP_FACTOR = 2.
FILE_LIST_GAP_MAX = 15.
# A walk at least this long is logged, at most once per FILE_LIST_LOG_EVERY.
FILE_LIST_SLOW = 1.
FILE_LIST_LOG_EVERY = 600.
# Every name QIDI's walk (get_file_list and the methods it calls) uses in
# the reviewed Moonraker. Code that uses another, such as the metadata
# store, stays on the event loop.
FILE_LIST_THREAD_NAMES = frozenset({
    "Any", "Dict", "Exception", "List", "Path", "StrOrPath", "Union",
    "VALID_GCODE_EXTS", "add", "append", "bool", "check_reserved_path",
    "error", "exists", "expanduser", "file_paths", "full_access_roots",
    "get", "get_path_info", "info", "is_file", "is_symlink", "isdir",
    "isinstance", "items", "join", "len", "logging", "lower", "name", "os",
    "parents", "parts", "path", "pathlib", "reserved_paths", "resolve",
    "server", "sorted", "splitext", "st_dev", "st_ino", "st_mtime",
    "st_size", "stat", "str", "update", "walk",
})
FILE_LIST_THREAD_METHODS = ("get_file_list", "get_path_info",
                            "check_reserved_path")
MQTT_FILE_NAME = "vo_moonraker_mqtt.py"
# The spool library's module, and its name among Moonraker's components.
SPOOL_LIBRARY = "vo_spool_library"
# spoolman.py as Valve Oil's patch writes it over QIDI's, by sha256 with LF
# line endings. QIDI ships the same file on every printer, some with CRLF.
SPOOLMAN_SHA256 = (
    "0a7c2c3357be8eb1a5d9bc642921e8a9a4fd7488ee2067c9164845d1bcf67bab")
# QIDI's config table key: (the value it is kept at, what the log says when a
# write is answered with it).
PINNED = {
    "general.lan_mode": ("1", "LAN only mode stays on"),
    "ai.noodle_detection": ("0", "QIDI's AI detection stays off"),
    "ai.spool_detection": ("0", "QIDI's AI detection stays off"),
    "ai.foreign_object_detection": ("0", "QIDI's AI detection stays off"),
    "ai.bed_detection": ("0", "QIDI's AI detection stays off"),
}
DBUS_STARTUP_CALL_TIMEOUT = 5.


def _imports():
    global asyncio, inspect, logging, math, os, time
    import asyncio
    import inspect
    import logging
    import math
    import os
    import time


def _reviewed_source(module):
    """The module's source with LF line endings, when it is the file
    REVIEWED_SHA256 lists for it."""
    import hashlib
    try:
        with open(module.__file__, "rb") as file:
            source = file.read().replace(b"\r\n", b"\n")
    except Exception:
        return None
    if hashlib.sha256(source).hexdigest() != REVIEWED_SHA256[module.__name__]:
        logging.info("vo_moonraker_fixes: %s left as it is; it differs from "
                     "the version this fix is for", module.__name__)
        return None
    return source.decode()


def _edit(module, source, owner, name, edits):
    """Replace a method with the same source, edited. Each edit names text
    that is in the method once, and what takes its place."""
    import __future__
    import textwrap
    first = vars(owner)[name].__code__.co_firstlineno
    lines = source.splitlines(True)[first - 1:]
    method = textwrap.dedent("".join(inspect.getblock(lines)))
    for before, after in edits:
        if method.count(before) != 1:
            raise ValueError("%s has changed" % (name,))
        method = method.replace(before, after)
    names = {}
    exec(compile(method, "<%s, edited by Valve Oil>" % (module.__name__,),
                 "exec", __future__.annotations.compiler_flag),
         vars(module), names)
    setattr(owner, name, names[name])


# ---- MQTT -------------------------------------------------------------------

def mqtt_file():
    import os
    return os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        MQTT_FILE_NAME)


class _MqttFinder:
    """Loads upstream Moonraker's MQTT component in place of QIDI's."""

    def find_spec(self, name, path=None, target=None):
        if name != MQTT_MODULE:
            return None
        if self in sys.meta_path:
            sys.meta_path.remove(self)
        import importlib.util
        import logging
        import os
        source = mqtt_file()
        if not os.path.isfile(source):
            logging.info("vo_moonraker_fixes: %s is missing; QIDI's MQTT "
                         "component loads", source)
            return None
        logging.info("vo_moonraker_fixes: Moonraker's MQTT component "
                     "loads in place of QIDI's")
        return importlib.util.spec_from_file_location(name, source)


# ---- Pinned config keys ----------------------------------------------------

def _pinned_key(section, key):
    name = "%s.%s" % (str(section).strip(), str(key).strip())
    return name if name in PINNED else None


async def _pin(database, names):
    items = getattr(database, "config_items", None)
    for name in names:
        value = PINNED[name][0]
        try:
            cursor = await database.get_value_from_config(*name.split(".", 1))
            row = dict(await cursor.fetchone() or {})
            if str(row.get("value")) != value:
                await database.update_value_from_config(*name.split(".", 1),
                                                        value)
                logging.info("vo_moonraker_fixes: %s kept at %s", name, value)
        except Exception:
            logging.exception("vo_moonraker_fixes: keeping %s at %s failed",
                              name, value)
        if isinstance(items, dict) and name in items:
            items[name] = value


def _unpinned(database):
    """The pinned keys a write changed: QIDI's handlers keep config_items as
    they write the table. All of them when it can't tell."""
    items = getattr(database, "config_items", None)
    if not isinstance(items, dict):
        return list(PINNED)
    return [name for name, (value, _) in PINNED.items()
            if str(items.get(name, value)) != value]


def _then_pin(method):
    # Startup reads the table; each later write is checked in memory, as the
    # print state writes many times a minute.
    startup = method.__name__ == "_init_config_items"

    async def pinned(self, *args, **kwargs):
        try:
            return await method(self, *args, **kwargs)
        finally:
            names = list(PINNED) if startup else _unpinned(self)
            if names:
                await _pin(self, names)
    pinned._vo_pinned = method
    pinned.__name__ = method.__name__
    return pinned


def _pinned_stay(handler):
    async def _handle_config_update_request(self, web_request, *args,
                                            **kwargs):
        try:
            section = web_request.get("section", None)
            key = web_request.get("key", None)
        except Exception:
            section = key = None
        name = _pinned_key(section, key)
        if name is not None:
            pinned, outcome = PINNED[name]
            try:
                value = web_request.get("value", None)
            except Exception:
                value = None
            if str(value) != pinned:
                logging.info("vo_moonraker_fixes: %s set to %r was answered "
                             "with %s; %s", name, value, pinned, outcome)
            await _pin(self, [name])
            return {"status": "success", "result": {name: pinned}}
        try:
            return await handler(self, web_request, *args, **kwargs)
        finally:
            names = _unpinned(self)
            if names:
                await _pin(self, names)
    _handle_config_update_request._vo_pinned = handler
    return _handle_config_update_request


DATABASE_METHODS = ("_init_config_items", "_handle_config_update_request",
                    "_handle_config_update_batch_request",
                    "_handle_config_delete_request")


def apply_database(module):
    """Patch QIDI's moonraker.components.database after it is imported."""
    _imports()
    for component_class in vars(module).values():
        if not isinstance(component_class, type):
            continue
        methods = {name: vars(component_class).get(name)
                   for name in DATABASE_METHODS}
        if not all(inspect.iscoroutinefunction(method)
                   for method in methods.values()):
            continue
        for name, method in methods.items():
            if hasattr(method, "_vo_pinned"):
                continue
            wrap = _pinned_stay \
                if name == "_handle_config_update_request" else _then_pin
            setattr(component_class, name, wrap(method))
        return True
    logging.info("vo_moonraker_fixes: QIDI's LAN-only mode and AI detection "
                 "switches not kept; Moonraker's database code differs from "
                 "the version this fix is for")
    return False


# ---- D-Bus startup checks ---------------------------------------------------

def _dbus_startup_bounded(component_init):
    async def component_init_(self, *args, **kwargs):
        self.__dict__["_vo_dbus_starting"] = True
        try:
            return await component_init(self, *args, **kwargs)
        finally:
            self.__dict__["_vo_dbus_starting"] = False
    component_init_._vo_dbus_startup = component_init
    return component_init_


def _dbus_call_bounded(send_request):
    async def send_request_(self, service, *args, **kwargs):
        call = send_request(self, service, *args, **kwargs)
        if not self.__dict__.get("_vo_dbus_starting"):
            return await call
        try:
            return await asyncio.wait_for(call, DBUS_STARTUP_CALL_TIMEOUT)
        except asyncio.TimeoutError:
            logging.info("vo_moonraker_fixes: %s did not answer Moonraker's "
                         "D-Bus check within %.0f s; Moonraker starts "
                         "without its answer", service,
                         DBUS_STARTUP_CALL_TIMEOUT)
            # As QIDI's send_request returns a call that failed.
            return {"error": "Low-level DBus call failed",
                    "details": "No answer within %.0f s"
                    % DBUS_STARTUP_CALL_TIMEOUT}
    send_request_._vo_dbus_call = send_request
    return send_request_


def apply_dbus(module):
    """Patch QIDI's moonraker.components.dbus_manager after it is
    imported."""
    _imports()
    component_class = getattr(module, "DbusManager", None)
    members = vars(component_class) \
        if isinstance(component_class, type) else {}
    component_init = members.get("component_init")
    send_request = members.get("send_request")
    if callable(getattr(send_request, "_vo_dbus_call", None)):
        return True
    if not inspect.iscoroutinefunction(component_init) \
            or not inspect.iscoroutinefunction(send_request):
        logging.info("vo_moonraker_fixes: D-Bus startup checks left "
                     "without a time limit; Moonraker's D-Bus code differs "
                     "from the version this fix is for")
        return False
    component_class.component_init = _dbus_startup_bounded(component_init)
    component_class.send_request = _dbus_call_bounded(send_request)
    return True


# ---- Agent selection --------------------------------------------------------

def _is_touchscreen_app(connection):
    # QIDI's touchscreen app identifies as an agent named after the printer
    # model, with the URL "local": QD_MAX4, QD_PLUS5 or QD_Q2, and S5 on the Smart 5.
    data = getattr(connection, "client_data", None)
    if not isinstance(data, dict):
        return False
    name = data.get("name")
    return data.get("url") == "local" and isinstance(name, str) \
        and (name.startswith("QD_") or name == "S5")


def _app_agent_first(select):
    """ExtensionManager._select_qidiclient: with several agents and none
    named, the touchscreen app's agent rather than an error."""
    def _select_qidiclient(self, web_request, *args, **kwargs):
        agents = getattr(self, "agents", None)
        try:
            named = web_request.get_str("agent", None)
        except Exception:
            named = None
        if named is None and isinstance(agents, dict) and len(agents) > 1:
            for connection in agents.values():
                if _is_touchscreen_app(connection):
                    return connection
        return select(self, web_request, *args, **kwargs)
    _select_qidiclient._vo_select = select
    return _select_qidiclient


def apply_extensions(module):
    """Patch QIDI's moonraker.components.extensions after it is imported."""
    _imports()
    for component_class in vars(module).values():
        select = vars(component_class).get("_select_qidiclient") \
            if isinstance(component_class, type) else None
        if callable(select):
            if not hasattr(select, "_vo_select"):
                component_class._select_qidiclient = _app_agent_first(select)
            return True
    logging.info("vo_moonraker_fixes: agent selection left as it is; "
                 "Moonraker's extensions code differs from the version "
                 "this fix is for")
    return False


# ---- Status copies ----------------------------------------------------------

# Types copy.deepcopy returns as they are, compared by value.
_COPY_VALUES = frozenset({str, int, bool, type(None), bytes})


def _same_copy(kept, status):
    """Whether copy.deepcopy(status) would hold the same types, values, and
    key order as kept, an earlier copy. A part that is the very object in
    status is one deepcopy returned as it is. A float counts only when equal
    with the same sign, so NaN and -0.0 always get a new copy."""
    if kept is status:
        return True
    kind = type(status)
    if type(kept) is not kind:
        return False
    if kind is dict:
        if len(kept) != len(status):
            return False
        for (key, value), (status_key, status_value) in zip(kept.items(),
                                                            status.items()):
            if key is not status_key and not _same_copy(key, status_key):
                return False
            if value is not status_value \
                    and not _same_copy(value, status_value):
                return False
        return True
    if kind is list or kind is tuple:
        return len(kept) == len(status) and all(
            _same_copy(*pair) for pair in zip(kept, status))
    if kind is float:
        return kept == status \
            and math.copysign(1., kept) == math.copysign(1., status)
    return kind in _COPY_VALUES and kept == status


class _StatusCopies:
    """Stands in for the copy module in QIDI's moonraker_status_update, whose
    only use of it is copy.deepcopy(component.get_status(eventtime)). Copies
    are handed out, kept in its state, and sent, and never changed, so one
    can be handed out again."""

    def __init__(self, deepcopy):
        self._deepcopy = deepcopy
        self.kept = []

    def deepcopy(self, status):
        for kept in self.kept:
            try:
                if _same_copy(kept, status):
                    return kept
            except Exception:
                break
        made = self._deepcopy(status)
        self.kept.insert(0, made)
        del self.kept[STATUS_COPIES_KEPT:]
        return made


def apply_status_update(module):
    """Patch QIDI's moonraker.components.moonraker_status_update after it is
    imported."""
    _imports()
    import copy
    import hashlib
    if isinstance(getattr(module, "copy", None), _StatusCopies):
        return True
    try:
        with open(module.__file__, "rb") as source:
            digest = hashlib.sha256(source.read()).hexdigest()
    except Exception:
        digest = None
    if digest not in STATUS_UPDATE_SHA256 \
            or getattr(module, "copy", None) is not copy:
        logging.info("vo_moonraker_fixes: Moonraker's status copies left as "
                     "they are; moonraker_status_update.py differs from the "
                     "versions this fix is for")
        return False
    module.copy = _StatusCopies(copy.deepcopy)
    logging.info("vo_moonraker_fixes: Moonraker's status copied only when "
                 "it changes")
    return True


# ---- Statistics -------------------------------------------------------------

class _KeptOpen:
    """Stands in for the pathlib.Path QIDI's code reads a /proc or /sys file
    from, and keeps the file open between reads."""

    def __init__(self, path):
        self.path = str(path)
        self.file = None

    def read_text(self):
        file = self.file
        if file is None:
            file = self.file = open(self.path, "rb", buffering=0)
        data = b""
        try:
            while True:
                part = os.pread(file.fileno(), 16384, len(data))
                if not part:
                    return data.decode()
                data += part
        except OSError:
            # Opened again for the next read.
            self.file = None
            raise


class _OwnMemory(_KeptOpen):
    """/proc/self/statm, in the words of smaps_rollup."""

    def read_text(self):
        pages = int(super().read_text().split()[1])
        return "Rss: %d kB" % (pages * os.sysconf("SC_PAGE_SIZE") // 1024,)


def apply_proc_stats(module):
    """Patch Moonraker's moonraker.components.proc_stats after it is
    imported."""
    _imports()
    source = _reviewed_source(module)
    if source is None:
        return False
    stats = module.ProcStats
    init = stats.__init__
    if hasattr(init, "_vo_kept_open"):
        return True

    def __init__(self, *args, **kwargs):
        init(self, *args, **kwargs)
        self.smaps = _OwnMemory("/proc/self/statm")
        for name in ("temp_file", "netdev_file", "cpu_stats_file",
                     "meminfo_file"):
            setattr(self, name, _KeptOpen(getattr(self, name)))

    __init__._vo_kept_open = init
    stats.__init__ = __init__
    return True


# ---- Klipper's connection ---------------------------------------------------

def apply_klippy_connection(module):
    """Patch Moonraker's moonraker.components.klippy_connection after it is
    imported, as upstream Moonraker's b559b9a and b8388db do."""
    _imports()
    source = _reviewed_source(module)
    if source is None:
        return False
    _edit(module, source, module.KlippyConnection, "_process_status_update", ((
        """\
        for name, fields in sub.items():
            if name in status:
                val: Dict[str, Any] = dict(status[name])
                if fields is not None:
                    val = {k: v for k, v in val.items() if k in fields}
                if val:
                    conn_status[name] = val
""", """\
        for name in sub.keys() & status.keys():
            fields = sub[name]
            val: Dict[str, Any] = dict(status[name])
            if fields is not None:
                val = {k: v for k, v in val.items() if k in fields}
            if val:
                conn_status[name] = val
"""),))
    _edit(module, source, module.KlippyConnection, "_request_subscripton", (
        # Only once Klipper has answered, so a request that fails leaves the
        # client what it had.
        ("        if status_diff:\n",
         "        self.subscriptions.pop(conn, None)\n"
         "        if status_diff:\n"),
        ("        self.subscriptions[conn] = requested_sub\n",
         "        if requested_sub:\n"
         "            self.subscriptions[conn] = requested_sub\n")))
    return True


# ---- History ----------------------------------------------------------------

def apply_history(module):
    """Patch QIDI's moonraker.components.history after it is imported."""
    _imports()
    source = _reviewed_source(module)
    if source is None:
        return False
    _edit(module, source, module.History, "_handle_update_one_job_id", ((
        """SET {update_fields} = '{update_value}' "
            f"WHERE job_id = {job_id}"
""", """SET {update_fields} = ? "
            f"WHERE job_id = {job_id}", [str(update_value)]
"""),))
    return True


# ---- Import hooks -----------------------------------------------------------

def _walks_in_thread(component_class):
    """Whether QIDI's walk uses only what this fix was reviewed with."""
    for name in FILE_LIST_THREAD_METHODS:
        code = getattr(vars(component_class).get(name), "__code__", None)
        if code is None or not set(code.co_names) <= FILE_LIST_THREAD_NAMES:
            return False
    return True


class _FileLists:
    """One root's server.files.list walks: the walk waiting to start, which
    every request that arrives before it starts shares, and when the last
    one ended and how long it took."""

    def __init__(self):
        self.waiting = None
        self.running = None
        self.ended = 0.
        self.took = 0.
        self.logged = None


async def _walk(component, root, lists, in_thread):
    running = lists.running
    if running is not None:
        await asyncio.wait([running])
    gap = min(FILE_LIST_GAP_MAX, FILE_LIST_GAP_FACTOR * lists.took)
    delay = lists.ended + gap - time.monotonic()
    if delay > 0:
        await asyncio.sleep(delay)
    # Requests from now on wait for the next walk, which reads after them.
    this = lists.running = lists.waiting
    lists.waiting = None
    start = time.monotonic()
    try:
        if in_thread:
            try:
                return await component.event_loop.run_in_thread(
                    component.get_file_list, root, True)
            except RuntimeError:
                # Moonraker added a reserved path while the walk read them,
                # as it does when Klipper connects; walk again here.
                pass
        return component.get_file_list(root, list_format=True)
    finally:
        end = time.monotonic()
        lists.took, lists.ended = end - start, end
        if lists.running is this:
            lists.running = None
        if lists.took >= FILE_LIST_SLOW and (
                lists.logged is None
                or end - lists.logged >= FILE_LIST_LOG_EVERY):
            lists.logged = end
            logging.info("vo_moonraker_fixes: listing <%s> took %.1f s; the "
                         "next waits %.1f s after it", root, lists.took,
                         min(FILE_LIST_GAP_MAX,
                             FILE_LIST_GAP_FACTOR * lists.took))


def _file_list_shared(handler, in_thread):
    async def _handle_filelist_request(self, web_request, *args, **kwargs):
        root = web_request.get_str('root', "gcodes")
        paths = getattr(self, "file_paths", None)
        if not isinstance(paths, dict) or root not in paths \
                or not callable(getattr(getattr(self, "event_loop", None),
                                        "run_in_thread", None)):
            return await handler(self, web_request, *args, **kwargs)
        roots = self.__dict__.setdefault("_vo_file_lists", {})
        lists = roots.setdefault(root, _FileLists())
        if lists.waiting is None:
            lists.waiting = asyncio.ensure_future(
                _walk(self, root, lists, in_thread))
        # A request that goes away leaves the walk to the others.
        return await asyncio.shield(lists.waiting)
    _handle_filelist_request._vo_file_list = handler
    return _handle_filelist_request


def apply_file_manager(module):
    """Patch QIDI's moonraker.components.file_manager.file_manager after it
    is imported."""
    _imports()
    quick = apply_file_reads(module)
    component_class = getattr(module, "FileManager", None)
    members = vars(component_class) \
        if isinstance(component_class, type) else {}
    handler = members.get("_handle_filelist_request")
    if callable(getattr(handler, "_vo_file_list", None)):
        return True
    if not inspect.iscoroutinefunction(handler) \
            or not callable(members.get("get_file_list")):
        logging.info("vo_moonraker_fixes: file lists left as they are; "
                     "Moonraker's file manager differs from the version "
                     "this fix is for")
        return False
    in_thread = quick or _walks_in_thread(component_class)
    component_class._handle_filelist_request = \
        _file_list_shared(handler, in_thread)
    logging.info("vo_moonraker_fixes: file lists shared and spaced%s",
                 ", walked off the event loop" if in_thread
                 else "; walked on the event loop, as Moonraker's file "
                 "manager differs from the version this fix is for")
    return True


# ---- File reads -------------------------------------------------------------
#
# QIDI's file manager reads each file with five to seven system calls, and
# checks it against every reserved path and each of its parent folders, which
# takes milliseconds a file on the printer. It does this for server.files.list,
# for each folder listing (GET /server/files/directory, which Fluidd's and
# Valve Oil UI's Files pages ask for), and in the scan of the gcodes folder as
# Moonraker starts, and the folder listing and the scan run on Moonraker's
# event loop. Here, as in upstream Moonraker's pull request #1096:
# - each folder is read once with os.scandir, and each entry is stat'ed once,
# - which reserved paths hold a folder is worked out once for the folder, and
#   only a link gets the whole check,
# - a folder listing reads the folder in a worker thread and adds the G-code
#   metadata on the event loop, and
# - the startup scan's check for a folder it already scanned compares the
#   folder's device and inode, as it was meant to, with a new set each scan.
# Every answer stays QIDI's: the same entries in the same order, the same
# fields, times, and permissions, and the same errors. This applies only to
# the QIDI files listed in FILE_MANAGER_SHA256.

# QIDI's file_manager.py, by sha256. QIDI's code is the same in all of them.
FILE_MANAGER_SHA256 = frozenset({
    # Max 4 01.01.06.03 and both 01.01.06.04 builds.
    "3e5a67ebfe5d68f48125fb7e170f5fbc4953def95b57db5ab34a4756b4f13668",
    # The same with CRLF line endings: Max 4 01.01.06.05, 01.01.07.01, and
    # 01.01.07.02, Plus 5 01.01.02.01 and 01.01.02.02, Smart 5 01.01.02.01,
    # and Q2 01.01.03.04.
    "b0c26fdb2930911ff3c018f3cd68380bbf74682a64049a39a004b66e19d27302",
    # Each as Valve Oil's 3MF metadata patch leaves it, with the metadata
    # extractor below Moonraker's priority.
    "29bef2dd414ec0092635f247bcdeb7608ebd079d2c844a69db21a8ef7da64a02",
    "becc283c71d1a5e269f17140550d2ad1c9d86b8ed83eb32eb3799d99b58813de",
    # Each as an earlier release's patch left it, until this release's
    # replaces it.
    "1e6fc075f918040a61c8efab1cbe292230d146041279b3efbc3d0acd36841a7e",
    "981394a8f615c4037f487f5de34c6cc75c677d7f7d4a96a0dbea35243d992fe7",
})


class _Reserved:
    """Moonraker's reserved paths and the root's write access, read once for
    one listing, so a listing in a worker thread never iterates the dict the
    event loop adds to."""

    def __init__(self, manager, root):
        import pathlib
        self.path = pathlib.Path
        self.paths = list(manager.reserved_paths.values())
        self.writable = root in manager.full_access_roots

    def holds(self, path):
        """check_reserved_path(path, False, False)."""
        real = self.path(path).expanduser().resolve()
        if ".git" in real.parts:
            return True
        for res_path, can_read in self.paths:
            if (res_path == real or res_path in real.parents) \
                    and not can_read:
                return True
        return False

    def folder(self, path):
        """What get_path_info finds for every entry of the folder at path
        that isn't a link: whether the folder is in .git, what the reserved
        paths holding the folder leave (None, "r", or ""), and whether each
        reserved path named as an entry of it can be read."""
        real = self.path(path).resolve()
        above = None
        for res_path, can_read in self.paths:
            if res_path == real or res_path in real.parents:
                if not can_read:
                    above = ""
                    break
                above = "r"
        named = {}
        for res_path, can_read in self.paths:
            if res_path != real and res_path.parent == real:
                named[res_path.name] = \
                    named.get(res_path.name, True) and bool(can_read)
        return ".git" in real.parts, above, named

    def info(self, entry, fstat, folder):
        """get_path_info(entry.path, root), from the entry's stat."""
        try:
            linked = entry.is_symlink()
        except OSError:
            linked = True
        if linked:
            # As get_path_info does it.
            path = self.path(entry.path)
            real_path = path.resolve()
            if ".git" in real_path.parts:
                permissions = ""
            else:
                permissions = "rw"
                if not self.writable \
                        or (path.is_symlink() and path.is_file()):
                    permissions = "r"
                for res_path, can_read in self.paths:
                    if res_path == real_path or res_path in real_path.parents:
                        if not can_read:
                            permissions = ""
                            break
                        permissions = "r"
        else:
            # The entry resolves to the folder's real path and its name.
            in_git, above, named = folder
            entry_can_read = named.get(entry.name)
            if in_git or entry.name == ".git" or above == "" \
                    or entry_can_read is False:
                permissions = ""
            elif above is not None or entry_can_read is not None \
                    or not self.writable:
                permissions = "r"
            else:
                permissions = "rw"
        return {
            'modified': fstat.st_mtime,
            'size': fstat.st_size,
            'permissions': permissions
        }


def _walk_entries(top):
    """os.walk(top, followlinks=True), with os.DirEntry lists."""
    try:
        scandir_it = os.scandir(top)
    except OSError:
        return
    dirs = []
    nondirs = []
    with scandir_it:
        while True:
            try:
                entry = next(scandir_it)
            except StopIteration:
                break
            except OSError:
                return
            try:
                is_dir = entry.is_dir()
            except OSError:
                is_dir = False
            (dirs if is_dir else nondirs).append(entry)
    yield top, dirs, nondirs
    for entry in dirs:
        yield from _walk_entries(os.path.join(top, entry.name))


def _entry_mode(entry):
    """The entry's st_mode following links, 0 where os.path.isdir and
    os.path.isfile would find nothing."""
    try:
        return entry.stat().st_mode
    except OSError:
        return 0


def _file_reads(module):
    """QIDI's methods, reading each entry once."""
    import shutil
    import stat
    gcode_exts = module.VALID_GCODE_EXTS

    def get_file_list(self, root, list_format=False):
        # Use os.walk find files in sd path and subdirs
        filelist = {}
        path = self.file_paths.get(root, None)
        if path is None or not os.path.isdir(path):
            msg = f"Failed to build file list, invalid path: {root}: {path}"
            logging.info(msg)
            raise self.server.error(msg)
        logging.info(f"Updating File List <{root}>...")
        st = os.stat(path)
        visited_dirs = {(st.st_dev, st.st_ino)}
        reserved = _Reserved(self, root)
        for dir_path, dir_entries, file_entries in _walk_entries(path):
            scan_dirs = []
            # Filter out directories that have already been visited. This
            # prevents infinite recursion as links are followed.
            for entry in dir_entries:
                try:
                    st = entry.stat()
                except OSError:
                    continue
                key = (st.st_dev, st.st_ino)
                if key not in visited_dirs:
                    visited_dirs.add(key)
                    if not reserved.holds(entry.path):
                        scan_dirs.append(entry)
            dir_entries[:] = scan_dirs
            folder = None
            for entry in file_entries:
                ext = os.path.splitext(entry.name)[-1].lower()
                if root == 'gcodes' and ext not in gcode_exts:
                    continue
                try:
                    fstat = entry.stat()
                except OSError:
                    continue
                if folder is None:
                    folder = reserved.folder(dir_path)
                filelist[entry.path[len(path) + 1:]] = \
                    reserved.info(entry, fstat, folder)
        if list_format:
            flist = []
            for fname in sorted(filelist, key=str.lower):
                fdict = {'path': fname}
                fdict.update(filelist[fname])
                flist.append(fdict)
            return flist
        return filelist

    def read_directory(self, path, root, is_extended):
        """The folder listing, and the files whose G-code metadata it
        adds."""
        reserved = _Reserved(self, root)
        folder = reserved.folder(path)
        flist = {'dirs': [], 'files': []}
        with_metadata = []
        with os.scandir(path) as scandir_it:
            entries = list(scandir_it)
        for entry in entries:
            try:
                fstat = entry.stat()
            except OSError:
                continue
            path_info = reserved.info(entry, fstat, folder)
            if stat.S_ISDIR(fstat.st_mode):
                path_info['dirname'] = entry.name
                flist['dirs'].append(path_info)
            elif stat.S_ISREG(fstat.st_mode):
                path_info['filename'] = entry.name
                ext = os.path.splitext(entry.name)[-1].lower()
                if (
                    root == "gcodes" and
                    ext in gcode_exts and
                    is_extended
                ):
                    with_metadata.append((path_info, entry.path))
                flist['files'].append(path_info)
        usage = shutil.disk_usage(path)
        flist['disk_usage'] = usage._asdict()
        flist['root_info'] = {
            'name': root,
            'permissions': "rw" if root in self.full_access_roots else "r"
        }
        return flist, with_metadata

    def add_metadata(self, root, with_metadata):
        for path_info, full_path in with_metadata:
            rel_path = self.get_relative_path(root, full_path)
            metadata = self.gcode_metadata.get(rel_path, {})
            path_info.update(metadata)

    def _list_directory(self, path, root, is_extended=False):
        if not os.path.isdir(path):
            raise self.server.error(
                f"Directory does not exist ({path})")
        self.check_reserved_path(path, False)
        flist, with_metadata = read_directory(self, path, root, is_extended)
        add_metadata(self, root, with_metadata)
        return flist

    def directory_off_loop(handler, get_request):
        async def _handle_directory_request(self, web_request, *args,
                                            **kwargs):
            if args or kwargs \
                    or web_request.get_request_type() != get_request:
                return await handler(self, web_request, *args, **kwargs)
            directory = web_request.get_str('path', "gcodes")
            root, dir_path = self._convert_request_path(directory)
            is_extended = web_request.get_boolean('extended', False)
            if not os.path.isdir(dir_path):
                raise self.server.error(
                    f"Directory does not exist ({dir_path})")
            self.check_reserved_path(dir_path, False)
            flist, with_metadata = await self.event_loop.run_in_thread(
                read_directory, self, dir_path, root, is_extended)
            add_metadata(self, root, with_metadata)
            return flist
        _handle_directory_request._vo_file_reads = handler
        return _handle_directory_request

    def parse_gcode_metadata(observer, file_path, path_info):
        # InotifyObserver.parse_gcode_metadata, given the file's path info.
        rel_path = observer.file_manager.get_relative_path("gcodes", file_path)
        ext = os.path.splitext(rel_path)[-1].lower()
        if (
            ext not in gcode_exts or
            path_info.get('size', 0) == 0
        ):
            evt = asyncio.Event()
            evt.set()
            return evt
        if ext == ".ufp":
            rel_path = os.path.splitext(rel_path)[0] + ".gcode"
            path_info['ufp_path'] = file_path
        elif ext == '.3mf':
            path_info['_3mf_path'] = file_path
            return observer.gcode_metadata.parse_3mf_thumbnail(rel_path,
                                                               path_info)
        return observer.gcode_metadata.parse_metadata(rel_path, path_info)

    def scan_node(self, visited_dirs=None):
        if visited_dirs is None:
            visited_dirs = set()
        dir_path = self.get_path()
        st = os.stat(dir_path)
        key = (st.st_dev, st.st_ino)
        if key in visited_dirs:
            return []
        metadata_events = []
        visited_dirs.add(key)
        fm = self.iobsvr.file_manager
        gcodes = self.get_root() == "gcodes"
        reserved = folder = None
        # Read whole, as os.listdir does, before any watch is added.
        with os.scandir(dir_path) as scandir_it:
            entries = list(scandir_it)
        for entry in entries:
            item_path = entry.path
            mode = _entry_mode(entry)
            if stat.S_ISDIR(mode):
                if fm.check_reserved_path(item_path, True, False):
                    continue
                new_child = self.create_child_node(entry.name, False)
                if new_child is not None:
                    metadata_events.extend(new_child.scan_node(visited_dirs))
            elif gcodes and stat.S_ISREG(mode):
                # Only a G-code file's path info is read; any other file
                # gets a finished event without it.
                path_info = {}
                if os.path.splitext(entry.name)[-1].lower() in gcode_exts:
                    if reserved is None:
                        reserved = _Reserved(fm, "gcodes")
                        folder = reserved.folder(dir_path)
                    path_info = reserved.info(entry, entry.stat(), folder)
                metadata_events.append(
                    parse_gcode_metadata(self.iobsvr, item_path, path_info))
        return metadata_events

    return {
        "get_file_list": get_file_list,
        "_list_directory": _list_directory,
        "directory_off_loop": directory_off_loop,
        "scan_node": scan_node,
    }


def apply_file_reads(module):
    """Replace QIDI's file listing and scanning in
    moonraker.components.file_manager.file_manager when the file is one
    FILE_MANAGER_SHA256 lists."""
    import hashlib
    manager_class = getattr(module, "FileManager", None)
    node_class = getattr(module, "InotifyNode", None)
    handler = vars(manager_class).get("_handle_directory_request") \
        if isinstance(manager_class, type) else None
    if callable(getattr(handler, "_vo_file_reads", None)):
        return True
    try:
        with open(module.__file__, "rb") as source:
            digest = hashlib.sha256(source.read()).hexdigest()
    except Exception:
        digest = None
    request_type = getattr(module, "RequestType", None)
    if digest not in FILE_MANAGER_SHA256 \
            or not inspect.iscoroutinefunction(handler) \
            or not isinstance(node_class, type) \
            or getattr(request_type, "GET", None) is None:
        logging.info("vo_moonraker_fixes: file reads left as they are; "
                     "file_manager.py differs from the versions this fix "
                     "is for")
        return False
    methods = _file_reads(module)
    manager_class.get_file_list = methods["get_file_list"]
    manager_class._list_directory = methods["_list_directory"]
    manager_class._handle_directory_request = \
        methods["directory_off_loop"](handler, request_type.GET)
    node_class.scan_node = methods["scan_node"]
    # As upstream Moonraker's 0f5e024 does.
    with open(module.__file__, encoding="utf-8") as source:
        _edit(module, source.read(), manager_class, "_parse_upload_args", ((
            "if not dest_path.startswith(root_path):\n",
            "if os.path.commonpath([root_path, dest_path]) \\\n"
            "            != os.path.abspath(root_path):\n"),))
    logging.info("vo_moonraker_fixes: files read once each, folder listings "
                 "read off the event loop")
    return True


# ---- ffmpeg priority --------------------------------------------------------

def _runs_ffmpeg(cmd):
    if "ffmpeg" not in cmd:
        return False
    import shlex
    try:
        program = shlex.split(cmd)[:1]
    except ValueError:
        return False
    return bool(program) and os.path.basename(program[0]) == "ffmpeg"


class _FreshFrame:
    """A timelapse frame's wget: from the camera service, or else from the
    camera's streamer."""

    def __init__(self, fresh, plain):
        self.fresh = fresh
        self.plain = plain

    async def run(self, **kwargs):
        try:
            if await self.fresh.run(**dict(
                    kwargs, timeout=FRESH_FRAME_TIME, log_complete=False)):
                return True
        except Exception:
            logging.debug("vo_moonraker_fixes: no frame from the camera "
                          "service", exc_info=True)
        return await self.plain.run(**kwargs)


def _own_frame(cmd):
    """The command for a frame of the printer's own camera, asking the camera
    service instead. None for any other command."""
    words = cmd.split()
    if words[:1] != ["wget"] or "-O" not in words:
        return None
    url = next((word for word in words if word in OWN_CAMERA), None)
    return url and cmd.replace(
        url, "http://%s:%d/?action=snapshot&fresh=1" % CAMERA_SERVICE, 1)


def _commands_changed(build):
    """ShellCommandFactory.build_shell_command: an ffmpeg command started
    through nice, a timelapse frame from the camera service, any other command
    as it is."""
    def build_shell_command(self, cmd, *args, **kwargs):
        if isinstance(cmd, str):
            fresh = _own_frame(cmd)
            if fresh is not None:
                return _FreshFrame(build(self, fresh, *args, **kwargs),
                                   build(self, cmd, *args, **kwargs))
            if _runs_ffmpeg(cmd):
                cmd = f"{NICE} -n {FFMPEG_NICE_STEPS} {cmd}"
        return build(self, cmd, *args, **kwargs)
    build_shell_command._vo_niced = build
    return build_shell_command


def apply_shell_command(module):
    """Patch Moonraker's moonraker.components.shell_command after it is
    imported."""
    _imports()
    factory = getattr(module, "ShellCommandFactory", None)
    build = vars(factory).get("build_shell_command") \
        if isinstance(factory, type) else None
    if not callable(build) or not os.access(NICE, os.X_OK):
        logging.info("vo_moonraker_fixes: ffmpeg left at Moonraker's "
                     "priority, and timelapse frames as they are; Moonraker's shell_command code or nice "
                     "differs from what this fix is for")
        return False
    if not hasattr(build, "_vo_niced"):
        factory.build_shell_command = _commands_changed(build)
    return True


# ---- timelapse --------------------------------------------------------------

class _TimelapseSaving:
    """What one Timelapse component is saving, told to Klipper."""

    def __init__(self, component):
        self.component = component
        self.running = 0
        self.progress = 0
        self.told = None
        self.teller = None
        self.stopped = False

    async def tell(self, progress):
        self.told = progress
        try:
            await self.component.klippy_apis._send_klippy_request(
                TIMELAPSE_ENDPOINT, {"progress": progress}, None)
        except Exception:
            # Klipper is stopped, or restarting. A print can't start then.
            logging.debug("vo_moonraker_fixes: timelapse progress not told",
                          exc_info=True)

    async def _keep_telling(self):
        heard = time.monotonic()
        while True:
            await asyncio.sleep(TIMELAPSE_STEP)
            if self.progress != self.told \
                    or time.monotonic() >= heard + TIMELAPSE_EVERY:
                heard = time.monotonic()
                await self.tell(self.progress)

    async def around(self, save):
        self.running += 1
        if self.running == 1:
            self.progress, self.stopped = 0, False
            # The last video's 100 percent otherwise.
            self.component.lastrenderprogress = 0
            await self.tell(0)
            self.teller = asyncio.ensure_future(self._keep_telling())
        try:
            return await save()
        finally:
            # The frames' zip and the video are asked for together, and a print
            # between them would delete the frames.
            await asyncio.sleep(0)
            self.running -= 1
            if not self.running:
                self.teller.cancel()
                await self.tell(None)

    async def stop(self):
        """End the ffmpeg that makes the video, once it has started."""
        self.stopped = True
        factory = self.component.server.lookup_component("shell_command")
        folder = self.component.temp_dir
        until = time.monotonic() + TIMELAPSE_STOP
        while self.running and time.monotonic() < until:
            found = [command for command in list(factory.running_commands)
                     if any(os.path.basename(word) == "ffmpeg"
                            for word in command.command)
                     and any(word.startswith(folder)
                             for word in command.command)]
            for command in found:
                logging.info("vo_moonraker_fixes: the operator started a "
                             "print without waiting for the timelapse video")
                await command.cancel()
            if found:
                return
            await asyncio.sleep(.2)

    def remove_unfinished(self):
        """The part of a video a stopped ffmpeg leaves, which nothing else
        removes from the frames' folder."""
        folder = self.component.temp_dir
        for name in os.listdir(folder):
            if name.startswith("timelapse_") and name.endswith(".mp4"):
                os.remove(os.path.join(folder, name))


async def _zip_frames(zip_class, path, frames):
    """Write the frames' zip as saveFramesZip does, off the event loop."""
    def write():
        with zip_class(path, "w") as zipped:
            for frame in frames:
                zipped.write(frame, frame.split("/")[-1])
    await asyncio.get_running_loop().run_in_executor(None, write)


def _zip_in_thread(module, timelapse):
    with open(module.__file__, encoding="utf-8") as source:
        _edit(module, source.read(), timelapse, "saveFramesZip", ((
            """\
        zipObj = ZipFile(self.out_dir + outfileFull, "w")

        for frame in filelist:
            zipObj.write(frame, frame.split("/")[-1])
""", """\
        await _vo_zip_frames(ZipFile, self.out_dir + outfileFull, filelist)
"""),))
    module._vo_zip_frames = _zip_frames


def apply_timelapse(module):
    """Patch Moonraker's moonraker.components.timelapse after it is
    imported."""
    _imports()
    timelapse = getattr(module, "Timelapse", None)
    methods = vars(timelapse) if isinstance(timelapse, type) else {}
    if inspect.iscoroutinefunction(methods.get("saveFramesZip")) \
            and not hasattr(methods.get("render"), "_vo_told"):
        try:
            _zip_in_thread(module, timelapse)
        except Exception as error:
            logging.info("vo_moonraker_fixes: the timelapse frames' zip is "
                         "written on the event loop: %s", error)
    init, render, save_frames, progress = (methods.get(name) for name in (
        "__init__", "render", "saveFramesZip", "ffmpeg_cb"))
    if not callable(init) or not callable(progress) \
            or not inspect.iscoroutinefunction(render) \
            or not inspect.iscoroutinefunction(save_frames):
        logging.info("vo_moonraker_fixes: queued prints don't wait for a "
                     "timelapse; its code differs from what this fix is for")
        return False
    if hasattr(render, "_vo_told"):
        return True

    def __init__(self, *args, **kwargs):
        init(self, *args, **kwargs)
        self._vo_saving = _TimelapseSaving(self)
        self.server.register_remote_method(
            "vo_timelapse_stop", self._vo_saving.stop)
        self.server.register_remote_method(
            "vo_timelapse_wake", self._vo_wake_camera)

    async def wake_camera(self):
        """Have the camera capture every frame by the time one is taken."""
        if not self.config['enabled'] \
                or self.config['snapshoturl'] not in OWN_CAMERA:
            return
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(*CAMERA_SERVICE), FRESH_FRAME_TIME)
            try:
                writer.write(b"GET /?action=wake HTTP/1.0\r\n\r\n")
                await asyncio.wait_for(reader.read(), FRESH_FRAME_TIME)
            finally:
                writer.close()
        except (OSError, asyncio.TimeoutError):
            # The frame wakes it, a little later.
            logging.debug("vo_moonraker_fixes: the camera wasn't woken",
                          exc_info=True)

    # QIDI's newer component also passes render the name of the print.
    async def told_render(self, *args, **kwargs):
        # Asked again while it runs, or without frames, it saves nothing.
        saving = self._vo_saving
        if self.renderisrunning:
            return await render(self, *args, **kwargs)
        result = await saving.around(
            lambda: render(self, *args, **kwargs))
        if saving.stopped:
            try:
                saving.remove_unfinished()
            except OSError:
                logging.exception("vo_moonraker_fixes: the stopped video")
        return result

    async def told_save_frames(self, *args, **kwargs):
        if self.saveisrunning:
            return await save_frames(self, *args, **kwargs)
        return await self._vo_saving.around(
            lambda: save_frames(self, *args, **kwargs))

    def told_progress(self, response):
        progress(self, response)
        self._vo_saving.progress = self.lastrenderprogress

    told_render._vo_told = render
    timelapse.__init__ = __init__
    timelapse._vo_wake_camera = wake_camera
    timelapse.render = told_render
    timelapse.saveFramesZip = told_save_frames
    timelapse.ffmpeg_cb = told_progress
    return True


# ---- Spool library ----------------------------------------------------------

def _spoolman_reviewed():
    import hashlib
    import importlib.util
    with open(importlib.util.find_spec(SPOOLMAN_MODULE).origin, "rb") as file:
        source = file.read().replace(b"\r\n", b"\n")
    return hashlib.sha256(source).hexdigest() == SPOOLMAN_SHA256


def _load_spool_library(server, config):
    if config.has_section("spoolman"):
        return
    if not _spoolman_reviewed():
        logging.info("vo_moonraker_fixes: the printer's spool library isn't "
                     "loaded; Moonraker's spoolman.py differs from the "
                     "version it is for")
        return
    import importlib
    module = importlib.import_module(SPOOL_LIBRARY)
    server.register_component(SPOOL_LIBRARY, module.load_component(config))
    logging.info("vo_moonraker_fixes: the printer's spool library loaded")


def _then_spool_library(load, core):
    """Server.load_component: the spool library loads once the core
    components, which it uses, all have."""
    def load_component(self, config, component_name, *args, **kwargs):
        component = load(self, config, component_name, *args, **kwargs)
        if not self.__dict__.get("_vo_spool_library_tried") \
                and all(name in self.components for name in core):
            self._vo_spool_library_tried = True
            try:
                _load_spool_library(self, config)
            except Exception:
                logging.exception("vo_moonraker_fixes: the printer's spool "
                                  "library failed to load")
        return component
    load_component._vo_spool_library = load
    return load_component


def apply_server(module):
    """Patch Moonraker's moonraker.server after it is imported."""
    _imports()
    server_class = getattr(module, "Server", None)
    load = vars(server_class).get("load_component") \
        if isinstance(server_class, type) else None
    core = getattr(module, "CORE_COMPONENTS", None)
    if hasattr(load, "_vo_spool_library"):
        return True
    if not callable(load) or not core:
        logging.info("vo_moonraker_fixes: the printer's spool library isn't "
                     "loaded; Moonraker's server code differs from the "
                     "version this is for")
        return False
    server_class.load_component = _then_spool_library(load, core)
    return True


class _Finder:
    """Patches one of QIDI's Moonraker modules once, when Moonraker imports
    it."""

    def __init__(self, module_name, patch):
        self.module_name = module_name
        self.patch = patch

    def find_spec(self, name, path=None, target=None):
        if name != self.module_name:
            return None
        sys.meta_path.remove(self)
        import importlib.util
        spec = importlib.util.find_spec(name)
        loader = getattr(spec, "loader", None)
        exec_module = getattr(loader, "exec_module", None)
        if exec_module is None:
            return spec

        def patched_exec_module(module):
            exec_module(module)
            try:
                self.patch(module)
            except Exception:
                import logging
                logging.exception("vo_moonraker_fixes: fix for %s failed",
                                  name)
        try:
            loader.exec_module = patched_exec_module
        except Exception:
            pass
        return spec


def install():
    if not any(isinstance(finder, _MqttFinder) for finder in sys.meta_path):
        sys.meta_path.insert(0, _MqttFinder())
    installed = {finder.module_name for finder in sys.meta_path
                 if isinstance(finder, _Finder)}
    for module_name, patch in ((DATABASE_MODULE, apply_database),
                               (EXTENSIONS_MODULE, apply_extensions),
                               (DBUS_MODULE, apply_dbus),
                               (FILE_MANAGER_MODULE, apply_file_manager),
                               (STATUS_UPDATE_MODULE, apply_status_update),
                               (SHELL_COMMAND_MODULE, apply_shell_command),
                               (TIMELAPSE_MODULE, apply_timelapse),
                               (PROC_STATS_MODULE, apply_proc_stats),
                               (KLIPPY_CONNECTION_MODULE,
                                apply_klippy_connection),
                               (HISTORY_MODULE, apply_history),
                               (SERVER_MODULE, apply_server)):
        if module_name not in installed:
            sys.meta_path.insert(0, _Finder(module_name, patch))


install()
