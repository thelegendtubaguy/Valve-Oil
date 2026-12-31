# Starts a print with choices made before it, for a scheduled print
# (vo_print_schedule) and a queued one (vo_print_queue), as Start in the print
# dialog does: the slots' SAVE_VARIABLE lines, VO_PRINT_CHOICE, and
# SDCARD_PRINT_FILE.
#
# QIDI's virtual_sdcard opens every print from printer_data/.cache by its bare
# name, never from gcodes. For Start, Moonraker empties .cache, copies the file
# there, and names a 3MF's plate (moonraker_klippy_apis.py), so this does the
# same first. Without it the file isn't there, or an older one of that name
# prints. The last print's power-loss record goes before its file does, since
# QIDI's resume would print the new file from it (vo_print_guard).
#
# The choices are {"file", "slots": {tool: slot}, "mesh_profile",
# "polar_cooler"}, with None for a mesh or polar cooler left to the printer's
# settings, and "plateindex" for one plate of a 3MF with several. start() is called with the G-code lock held, so nothing else
# starts a print while its file is copied, and raises why a start failed.

import logging
import os
import shutil
import xml.etree.ElementTree
import zipfile

# Copied between pauses, as virtual_sdcard extracts a 3MF, so a slow write
# doesn't hold up Klipper.
COPY_SIZE = 256 * 1024


def quoted(value):
    """Always quoted, so Klipper reads a name such as 1e5 or one with spaces
    as the text it is (print-choice.ts)."""
    return '"%s"' % (value.replace("\\", "\\\\").replace('"', '\\"'),)


def plate(path):
    """The plate a 3MF was sliced from, as Moonraker's start reads it."""
    try:
        with zipfile.ZipFile(path) as archive:
            root = xml.etree.ElementTree.fromstring(
                archive.read("Metadata/slice_info.config"))
        for item in root.iter("metadata"):
            if item.get("key") == "index":
                return max(1, int(item.get("value", "1")))
    except Exception as e:
        logging.info("vo_print_starter: no plate read from %s: %s", path, e)
    return 1


def plates(path):
    """[(index, the tools it uses)] for each plate of a 3MF with several, in
    its order, or [] for any other file. Only a plate whose G-code is there
    can be printed."""
    if not path.lower().endswith(".3mf"):
        return []
    found = []
    try:
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
            root = xml.etree.ElementTree.fromstring(
                archive.read("Metadata/slice_info.config"))
        for item in root.iter("plate"):
            index = next((int(entry.get("value", ""))
                          for entry in item.findall("metadata")
                          if entry.get("key") == "index"), 0)
            if index > 0 and "Metadata/plate_%d.gcode" % index in names \
                    and index not in [other for other, _ in found]:
                # Numbered from 1 there.
                found.append((index, sorted({
                    int(filament.get("id", "")) - 1
                    for filament in item.findall("filament")})))
    except Exception as e:
        logging.info("vo_print_starter: no plates read from %s: %s", path, e)
        return []
    return found if len(found) > 1 else []


class PrintStarter:
    def __init__(self, printer):
        self.printer = printer
        self.reactor = printer.get_reactor()
        self.gcode = printer.lookup_object("gcode")
        # The file, size, and time of the copy last put in .cache.
        self.copied = None

    def start(self, choices):
        self._fill_cache(choices["file"])
        self.gcode.run_script_from_command(self.script(choices))

    def source(self, filename):
        sdcard = self.printer.lookup_object("virtual_sdcard")
        return os.path.join(sdcard.sdcard_dirname, filename)

    def _fill_cache(self, filename):
        """Leave a copy of the file alone in .cache, where virtual_sdcard opens
        it and QIDI's power-loss resume prints whichever file is first."""
        source = self.source(filename)
        cache = self.printer.lookup_object("virtual_sdcard").cache_dir
        target = os.path.join(cache, os.path.basename(source))
        if not os.path.isfile(source):
            raise self.printer.command_error(
                "No file named %s." % (filename,))
        info = os.stat(source)
        os.makedirs(cache, exist_ok=True)
        copied = (source, info.st_size, info.st_mtime_ns)
        if self.copied == copied \
                and os.listdir(cache) == [os.path.basename(source)]:
            # Copied for a start that was then refused.
            cached = os.stat(target)
            if (cached.st_size, cached.st_mtime_ns) == copied[1:]:
                return
        self.copied = None
        guard = self.printer.lookup_object("vo_print_guard", None)
        if guard is not None:
            guard.forget_record()
        for name in os.listdir(cache):
            path = os.path.join(cache, name)
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path)
            else:
                os.unlink(path)
        if info.st_size >= shutil.disk_usage(cache).free:
            raise self.printer.command_error(
                "The printer's disk is too full to print this file.")
        with open(source, "rb") as original, open(target, "wb") as copy:
            data = original.read(COPY_SIZE)
            while data:
                copy.write(data)
                data = original.read(COPY_SIZE)
                if data:
                    self.reactor.pause(self.reactor.monotonic() + .001)
        shutil.copystat(source, target)
        self.copied = copied

    def script(self, choices):
        # QIDI's tool map, value_t<tool>, as the print dialog saves it.
        script = ["SAVE_VARIABLE VARIABLE=%s VALUE=\"'slot%d'\""
                  % ("value_t%d" % tool, slot)
                  for tool, slot in sorted(choices["slots"].items())]
        words = []
        if choices["mesh_profile"] is not None:
            words.append("MESH_PROFILE=%s" % quoted(choices["mesh_profile"]))
        if choices["polar_cooler"] is not None:
            words.append("POLAR_COOLER=%d" % choices["polar_cooler"])
        if words:
            script.append("VO_PRINT_CHOICE FILE=%s %s" % (
                quoted(choices["file"]), " ".join(words)))
        start = "SDCARD_PRINT_FILE FILENAME=%s" % quoted(choices["file"])
        if choices["file"].lower().endswith(".3mf"):
            start += " PLATEINDEX=%d" % (
                choices.get("plateindex")
                or plate(self.source(choices["file"])))
        script.append(start)
        return "\n".join(script)
