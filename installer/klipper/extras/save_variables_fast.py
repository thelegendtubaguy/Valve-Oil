# Faster SAVE_VARIABLE for Valve Oil.
#
# QIDI's SAVE_VARIABLE rewrites saved_variables.cfg from the values it holds in
# memory, then reads and parses the whole file back. That takes about 40 ms on
# Klipper's main thread for every variable, even when the value is unchanged,
# and print start and end save several variables in a row.
#
# This handler writes the same file and keeps the same values in memory, but it
# skips a save that would not change the stored value, takes the new value from
# memory instead of re-reading the file it just wrote, and replaces the file
# atomically so a power cut during the write cannot leave it half written.
# Variable names and values whose trip through the file is not exact, and any
# error, go to QIDI's handler unchanged.
#
# The file's text is written directly, the bytes ConfigParser writes for
# names it would only lowercase and values with no "%" or line break, in a
# tenth of the time; anything else goes through ConfigParser as before.
#
# Valve Oil's own variables were named tltg_ before 26.11.18.2 and are vo_
# now. When Klipper starts, each tltg_ variable whose vo_ name isn't saved yet
# is saved under that name too, with the same value. The tltg_ variables stay,
# so an earlier release still finds its settings.
#
# Klipper's saved variables can't hold a "%", which ConfigParser reads as the
# start of a reference. Modules that save text someone else chose, such as a
# file's name, save it as without_percent gives it and read it back with
# with_percent.

import ast
import configparser
import copy
import io
import logging
import math
import os
import re

NAME = re.compile(r"[a-z0-9_]+\Z")
FILE_NAME = re.compile(r"[A-Za-z0-9_]+\Z")
_SCALARS = (str, int, bool, type(None))
# Saved for a "%". Text gets two of them, so a name saved with one of its own
# reads back unchanged. pressure_curve.py saves one, and refuses names with it.
PERCENT = "\u2030"


def _replaced(value, old, new):
    kind = type(value)
    if kind is str:
        return value.replace(old, new)
    if kind is list or kind is tuple:
        return kind(_replaced(item, old, new) for item in value)
    if kind is dict:
        return {key: _replaced(item, old, new) for key, item in value.items()}
    return value


def without_percent(value):
    """`value` to save, with no "%" in its texts."""
    return _replaced(value, "%", PERCENT * 2)


def with_percent(value):
    """What without_percent was given, from what was saved."""
    return _replaced(value, PERCENT * 2, "%")


def _exact(value):
    """Whether value comes back from its repr unchanged."""
    kind = type(value)
    if kind in _SCALARS:
        return True
    if kind is float:
        return math.isfinite(value)
    if kind is list or kind is tuple:
        return all(_exact(item) for item in value)
    if kind is dict:
        return all(type(key) in _SCALARS
                   or (type(key) is float and math.isfinite(key))
                   for key in value) \
            and all(_exact(item) for item in value.values())
    return False


_PLAIN = (str, int, float, bool, type(None))


def _plain_copy(value):
    """copy.deepcopy of saved values. Dicts, lists, and tuples of plain
    values are copied directly, several times faster, and anything else, or
    a dict or list held twice, by copy.deepcopy."""
    def copied(value):
        kind = type(value)
        if kind in _PLAIN:
            return value
        if kind is dict or kind is list:
            # copy.deepcopy keeps a dict or list held twice as one object.
            if id(value) in seen:
                raise TypeError(kind)
            seen.add(id(value))
            if kind is dict:
                return {key: copied(item) for key, item in value.items()}
            return [copied(item) for item in value]
        if kind is tuple:
            items = tuple(copied(item) for item in value)
            # As with copy.deepcopy, a tuple whose items copy to themselves is
            # returned as it is.
            if all(new is old for new, old in zip(items, value)):
                return value
            return items
        raise TypeError(kind)
    seen = set()
    try:
        return copied(value)
    except (TypeError, RecursionError):
        return copy.deepcopy(value)


def _file_text(items):
    """saved_variables.cfg's text for (name, value text) pairs, the bytes
    ConfigParser writes for them, or None when ConfigParser would do more
    than lowercase the names, for a name of other characters or a value with
    "%", which it checks, or a line break, which it indents."""
    lines = {}
    for name, text in items:
        if type(name) is not str or not FILE_NAME.match(name) \
                or type(text) is not str or "%" in text or "\n" in text:
            return None
        # A later name equal to an earlier one once lowercased replaces its
        # value and keeps its place, as in ConfigParser.
        lines[name.lower()] = text
    return "[Variables]\n%s\n" % "".join(
        "%s = %s\n" % line for line in lines.items())


def _config_text(items):
    """The file's text for (name, value text) pairs. Raises what
    ConfigParser raises for them."""
    text = _file_text(items)
    if text is not None:
        return text
    varfile = configparser.ConfigParser()
    varfile.add_section("Variables")
    for name, value in items:
        varfile.set("Variables", name, value)
    out = io.StringIO()
    varfile.write(out)
    return out.getvalue()


def _write(path, text):
    """Replace the file at path with text, keeping its mode and group. The
    new text is on storage before it takes the file's name: renamed in
    unflushed, a power cut can leave the file empty."""
    path = os.path.realpath(path)
    temp = os.path.join(os.path.dirname(path),
                        ".%s.vo-tmp" % (os.path.basename(path),))
    try:
        with open(temp, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        try:
            st = os.stat(path)
        except FileNotFoundError:
            pass
        else:
            os.chmod(temp, st.st_mode & 0o7777)
            try:
                os.chown(temp, -1, st.st_gid)
            except OSError:
                pass
        os.replace(temp, path)
    except Exception:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


class SaveVariablesFast:
    def __init__(self, config):
        self.printer = config.get_printer()
        if not config.has_section("save_variables"):
            logging.info("vo_save_variables_fast: [save_variables] is not"
                         " configured; SAVE_VARIABLE unchanged")
            return
        self.save_vars = self.printer.load_object(config, "save_variables")
        if not all(hasattr(self.save_vars, name) for name in
                   ("allVariables", "filename", "cmd_SAVE_VARIABLE")):
            logging.info("vo_save_variables_fast: unrecognized save_variables"
                         " module; SAVE_VARIABLE unchanged")
            return
        self._copy_earlier_names()
        self.original = self.save_vars.cmd_SAVE_VARIABLE
        self.gcode = gcode = self.printer.lookup_object("gcode")
        gcode.register_command("SAVE_VARIABLE", None)
        gcode.register_command(
            "SAVE_VARIABLE", self.cmd_SAVE_VARIABLE,
            desc=getattr(self.save_vars, "cmd_SAVE_VARIABLE_help", None))
        # Modules that call the handler directly, such as box feed motion.
        self.save_vars.cmd_SAVE_VARIABLE = self.cmd_SAVE_VARIABLE

    def _copy_earlier_names(self):
        save_vars = self.save_vars
        current = save_vars.allVariables
        if type(current) is not dict:
            return
        copies = {}
        for name, value in current.items():
            if type(name) is not str or not name.startswith("tltg_"):
                continue
            new = "vo_" + name[len("tltg_"):]
            if new not in current and NAME.match(new) and _exact(value) \
                    and "%" not in repr(value):
                copies[new] = value
        if not copies:
            return
        variables = dict(sorted(dict(current, **copies).items()))
        try:
            _write(save_vars.filename, _config_text(
                [(key, repr(val)) for key, val in variables.items()]))
        except Exception:
            logging.exception("vo_save_variables_fast: saving the vo_ names"
                              " of tltg_ variables failed")
            return
        save_vars.allVariables = variables
        logging.info("vo_save_variables_fast: saved %s under their vo_"
                     " names", ", ".join(sorted("tltg_" + name[3:]
                                                for name in copies)))

    def cmd_SAVE_VARIABLE(self, gcmd):
        save_vars = self.save_vars
        name = gcmd.get("VARIABLE")
        try:
            text = repr(ast.literal_eval(gcmd.get("VALUE")))
            value = ast.literal_eval(text)
        except Exception:
            return self.original(gcmd)
        # QIDI's file reader lowercases names and expands "%", and some values
        # do not parse back from their repr; leave those to QIDI's handler.
        if not NAME.match(name) or "%" in text or repr(value) != text:
            return self.original(gcmd)
        current = save_vars.allVariables
        if name in current and repr(current[name]) == text:
            return
        variables = _plain_copy(current)
        variables[name] = value
        # Sorted, the order QIDI's reload of the written file produces.
        variables = dict(sorted(variables.items()))
        try:
            file_text = _config_text(
                [(key, repr(val)) for key, val in variables.items()])
        except Exception:
            return self.original(gcmd)
        try:
            _write(save_vars.filename, file_text)
        except Exception:
            msg = "Unable to save variable"
            logging.exception(msg)
            raise gcmd.error(msg)
        # New objects, as QIDI's reload makes, so status updates see the change.
        save_vars.allVariables = variables
        if name in getattr(save_vars, "default_values", {}):
            setattr(save_vars, name, value)


def load_config(config):
    return SaveVariablesFast(config)
