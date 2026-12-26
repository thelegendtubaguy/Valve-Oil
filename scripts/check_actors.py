#!/usr/bin/env python3
"""Check that each background actor in Valve Oil's Klipper tree says what it checks before it acts.

A background actor is code Klipper runs on its own rather than for a command the operator or a print sent: a reactor
timer or callback, a handler for a state event (klippy:ready, idle_timeout, print_stats, pause_resume, a Box or
step-loss event, an MCU reply), a G-code output handler, or a `[delayed_gcode]` section. One that acts on the printer
can fail a print, so its registration carries a `# vo-actor: <what it waits for>` comment, on the registration's
lines or in the comment block directly above it. A `[delayed_gcode]` section carries it inside the section, or in
the comment block directly above its header.

An actor acts when the code reachable from its callback runs G-code (`run_script`, `run_script_from_command`), moves
the toolhead, a stepper, or a Box motor, enables or disables a motor, sets a heater, fan, pin, or position filter,
pauses, resumes, or cancels a print, or shuts Klipper down. Reachable code follows calls to the module's own
functions and methods, matching a method by name on any object, and to those of the Valve Oil modules it imports
(`from .vo_<name> import`). A function passed as an argument isn't followed, since a callback registered there is
checked at its own registration and a command handler runs for its command. A callback the scan can't resolve, or a
callable the object holds (`self.callback(...)`), counts as acting. A `[delayed_gcode]` body acts when it sends a
command other than a report, a variable, a dwell, or scheduling, following the Valve Oil macros it calls; a command
it can't resolve counts as acting.

Observer-only actors, such as a timer that polls status or logs, need no comment.
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
KLIPPER = "installer/klipper"
# The module of Valve Oil's own Klipper tree that stands in for one of QIDI's.
CLOSED_LOOP = "klipper/klippy/extras/closed_loop.py"
MARK = "vo-actor:"

REGISTRATIONS = frozenset({"register_timer", "register_callback", "register_async_callback",
                           "register_event_handler", "register_output_handler", "register_response"})
# Events Klipper sends inside the flow that caused them, or while it connects or stops; their handlers aren't
# background actors.
IN_FLOW_EVENTS = ("klippy:connect", "klippy:mcu_identify", "klippy:shutdown", "klippy:disconnect",
                  "klippy:firmware_restart", "gcode:request_restart", "gcode:command_error", "homing:", "stepper:")
ACTIONS = frozenset({
    "run_script", "run_script_from_command",
    "manual_move", "move", "drip_move", "set_position", "move_with_transform", "home_rails", "trapq_append",
    "motor_enable", "motor_disable", "motor_off", "set_motor_enable",
    "set_temp", "set_temperature", "set_speed", "set_speed_from_command", "set_pin", "set_digital", "set_pwm",
    "do_pause", "do_resume", "do_cancel", "send_pause_command", "cmd_PAUSE", "cmd_RESUME", "cmd_CANCEL_PRINT",
    "cmd_M84", "invoke_shutdown", "request_restart", "set_trapq", "set_stepper_kinematics",
    "set_position_filter", "set_enable", "do_enable", "do_disable", "_do_enable", "_do_disable", "_set_pin",
})
# Attributes of another Klipper object whose assignment changes what a fan, heater, or sensor does, or whether a
# print counts as paused.
ACTING_ATTRIBUTES = frozenset({"fan_speed", "idle_speed", "heater_temp", "target_temp", "is_paused",
                               "sensor_enabled", "min_extrude_temp"})

GCODE_SECTION_RE = re.compile(r"^\[(gcode_macro|delayed_gcode)\s+([^\]]+)\]\s*$", re.IGNORECASE)
SECTION_RE = re.compile(r"^\[[^\]]+\]")
COMMAND_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_.]*)")
# Commands that only report, set a macro variable, save a variable, or schedule a delayed_gcode.
OBSERVER_GCODES = frozenset({"RESPOND", "M117", "M118", "SET_GCODE_VARIABLE", "SAVE_VARIABLE",
                             "UPDATE_DELAYED_GCODE", "G4", "M400"})


def _name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return None


def _event(call: ast.Call) -> str | None:
    """The event name a register_event_handler call names, or its prefix when built with +, or None."""
    if not call.args:
        return None
    first = call.args[0]
    if isinstance(first, ast.BinOp) and isinstance(first.op, ast.Add):
        first = first.left
    if isinstance(first, ast.Constant) and isinstance(first.value, str):
        return first.value
    return None


def _callback(call: ast.Call, method: str) -> ast.AST | None:
    if method == "register_event_handler":
        return call.args[1] if len(call.args) > 1 else None
    return call.args[0] if call.args else None


class Module:
    """One Python module's functions, for the reachability walk."""

    def __init__(self, tree: ast.Module, siblings: list[ast.Module] = ()):
        self.parents: dict[ast.AST, ast.AST] = {}
        for parent in ast.walk(tree):
            for child in ast.iter_child_nodes(parent):
                self.parents[child] = parent
        self.methods: dict[str, list[ast.AST]] = {}
        self.functions: dict[str, list[ast.AST]] = {}
        # A sibling Valve Oil module this one imports from lends its functions and methods, after the module's own.
        for source in (tree, *siblings):
            for node in source.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    self.functions.setdefault(node.name, []).append(node)
                elif isinstance(node, ast.ClassDef):
                    for item in node.body:
                        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            self.methods.setdefault(item.name, []).append(item)

    def enclosing_function(self, node: ast.AST) -> ast.AST | None:
        node = self.parents.get(node)
        while node is not None and not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            node = self.parents.get(node)
        return node

    def resolve_name(self, name: str, at: ast.AST) -> list[ast.AST] | None:
        """Functions a bare name refers to at a node: a def in an enclosing function, then a module function."""
        scope = self.enclosing_function(at)
        while scope is not None:
            body = scope.body if isinstance(scope.body, list) else [scope.body]
            found = [item for item in _walk_own(body, keep_defs=True)
                     if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == name]
            if found:
                return found
            scope = self.enclosing_function(scope)
        return self.functions.get(name)

    def targets(self, ref: ast.AST, at: ast.AST) -> list[ast.AST] | None:
        """What a callback expression runs; None when it can't be resolved."""
        if isinstance(ref, ast.Lambda):
            return [ref]
        if isinstance(ref, ast.Call):
            if _name(ref.func) == "partial" and ref.args:
                return self.targets(ref.args[0], at)
            # A factory such as self._make_handler(name) returns the callback; its body holds it.
            return self.targets(ref.func, at)
        if isinstance(ref, ast.Attribute):
            # Any object's method of a name the module defines counts as that method.
            return self.methods.get(ref.attr)
        if isinstance(ref, ast.Name):
            return self.resolve_name(ref.id, at)
        return None

    def action(self, roots: list[ast.AST]) -> str | None:
        """The first action reachable from the roots, said as the function and what it does, or None."""
        seen: set[int] = set()
        stack = [(root, getattr(root, "name", "lambda")) for root in roots]
        while stack:
            function, label = stack.pop()
            if id(function) in seen:
                continue
            seen.add(id(function))
            body = function.body if isinstance(function.body, list) else [function.body]
            for node in _walk_own(body):
                if isinstance(node, (ast.Assign, ast.AugAssign)):
                    for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                        if isinstance(target, ast.Attribute) and target.attr in ACTING_ATTRIBUTES \
                                and not (isinstance(target.value, ast.Name) and target.value.id == "self"):
                            return f"{label}() sets {target.attr}"
                if not isinstance(node, ast.Call):
                    continue
                called = _name(node.func)
                if called in ACTIONS:
                    return f"{label}() calls {called}()"
                if called is None or called.startswith("register_") or called == "Thread":
                    continue
                if isinstance(node.func, (ast.Attribute, ast.Name)):
                    targets = self.targets(node.func, node)
                    if targets is None and isinstance(node.func, ast.Attribute) \
                            and isinstance(node.func.value, ast.Name) and node.func.value.id == "self":
                        # A callable the object holds, such as a pin setter it was handed, may act.
                        return f"{label}() calls self.{called}(), which the scan can't resolve"
                    for target in targets or []:
                        stack.append((target, getattr(target, "name", "lambda")))
        return None


def _walk_own(body: list[ast.AST], keep_defs: bool = False):
    """Nodes in a function body, leaving out the bodies of nested functions and lambdas, which run only when called.
    KEEP_DEFS yields the nested definitions themselves."""
    nested = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
    stack = [node for node in body if not isinstance(node, nested)]
    if keep_defs:
        yield from (node for node in body if isinstance(node, nested))
    while stack:
        node = stack.pop()
        yield node
        for child in ast.iter_child_nodes(node):
            if not isinstance(child, nested):
                stack.append(child)
            elif keep_defs:
                yield child


def _marked(lines: list[str], first: int, last: int) -> bool:
    """Whether a vo-actor comment with text sits on lines first..last (1-based) or in the comments directly above."""
    for number in range(first, last + 1):
        if _mark_text(lines[number - 1]):
            return True
    number = first - 1
    while number >= 1 and lines[number - 1].strip().startswith("#"):
        if _mark_text(lines[number - 1]):
            return True
        number -= 1
    return False


def _mark_text(line: str) -> bool:
    if "#" not in line:
        return False
    comment = line[line.index("#") + 1:].strip()
    return comment.startswith(MARK) and bool(comment[len(MARK):].strip())


def _statement(module: Module, node: ast.AST) -> ast.AST:
    while not isinstance(node, ast.stmt) and module.parents.get(node) is not None:
        node = module.parents[node]
    return node


def _sibling_names(tree: ast.Module) -> list[str]:
    """Valve Oil modules this one imports from (`from .vo_<name> import ...`), by their file stem."""
    return [node.module[len("vo_"):] for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.level == 1 and (node.module or "").startswith("vo_")]


def check_python(text: str, relative: str, siblings: dict[str, str] | None = None) -> list[str]:
    """Check one module; SIBLINGS maps a Valve Oil module's file stem to its text, for the imports it follows."""
    tree = ast.parse(text, filename=relative)
    lines = text.splitlines()
    siblings = siblings or {}
    module = Module(tree, [ast.parse(siblings[stem]) for stem in _sibling_names(tree) if stem in siblings])
    name = "vo_" + Path(relative).stem if relative.startswith(KLIPPER + "/extras/") else Path(relative).name
    failures = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        method = _name(node.func)
        if method not in REGISTRATIONS:
            continue
        if method == "register_event_handler":
            event = _event(node)
            if event is not None and event.startswith(IN_FLOW_EVENTS):
                continue
            what = f"handler for {event or 'an event'}"
        elif method == "register_response":
            what = "MCU reply handler"
        elif method == "register_output_handler":
            what = "G-code output handler"
        else:
            what = method.replace("register_", "").replace("_", " ")
        callback = _callback(node, method)
        targets = module.targets(callback, node) if callback is not None else None
        if not targets:
            action = "its callback can't be resolved, so it counts as acting"
        else:
            action = module.action(targets)
            if action is None:
                continue
        statement = _statement(module, node)
        if _marked(lines, statement.lineno, node.end_lineno or node.lineno):
            continue
        failures.append(f"{relative}:{node.lineno}: {name} {what} acts on the printer ({action}) without a "
                        f"'# {MARK} <what it waits for>' comment; add one saying what it checks before it acts, "
                        "or make the callback not act")
    return failures


def _gcode_sections(text: str):
    """(kind, name, header line, gcode body lines, (first, end) line indexes) for each gcode_macro and delayed_gcode
    section."""
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        match = GCODE_SECTION_RE.match(lines[index])
        if not match:
            index += 1
            continue
        header = index
        index += 1
        body: list[str] = []
        in_gcode = False
        while index < len(lines) and not SECTION_RE.match(lines[index]):
            line = lines[index]
            if re.match(r"^gcode\s*[:=]", line):
                in_gcode = True
                rest = re.split(r"[:=]", line, maxsplit=1)[1].strip()
                if rest:
                    body.append(rest)
            elif in_gcode and line[:1].isspace():
                body.append(line)
            elif line.strip() and not line[:1].isspace() and not line.lstrip().startswith("#"):
                in_gcode = False
            index += 1
        yield match.group(1).lower(), match.group(2).strip(), header + 1, body, (header, index)


def _commands(body: list[str]):
    for raw in body:
        line = raw.strip()
        if not line or line.startswith(("#", ";", "{")):
            continue
        match = COMMAND_RE.match(line)
        if match:
            yield match.group(1).upper()


def _gcode_action(body: list[str], macros: dict[str, list[list[str]]],
                  seen: frozenset[str] = frozenset()) -> str | None:
    """The first command in a G-code body that acts, through the macros it calls, or None."""
    for command in _commands(body):
        if command in OBSERVER_GCODES or command in seen:
            continue
        if command not in macros:
            return command
        for macro_body in macros[command]:
            inner = _gcode_action(macro_body, macros, seen | {command})
            if inner is not None:
                return f"{command} -> {inner}"
    return None


def check_cfg(files: dict[str, str]) -> list[str]:
    """Check the delayed_gcode sections in config texts keyed by path; macros resolve across all of them."""
    macros: dict[str, list[list[str]]] = {}
    for text in files.values():
        for kind, name, _line, body, _span in _gcode_sections(text):
            if kind == "gcode_macro":
                macros.setdefault(name.upper(), []).append(body)
    failures = []
    for relative, text in files.items():
        lines = text.splitlines()
        for kind, name, line, body, (start, end) in _gcode_sections(text):
            if kind != "delayed_gcode":
                continue
            action = _gcode_action(body, macros)
            if action is None:
                continue
            inside = any(_mark_text(text_line) for text_line in lines[start:end]
                         if text_line.strip().startswith("#"))
            if inside or _marked(lines, line, line):
                continue
            failures.append(f"{relative}:{line}: [delayed_gcode {name}] acts on the printer (sends {action}) "
                            f"without a '# {MARK} <what it waits for>' comment; add one saying what it checks before "
                            "it acts, or make the section not act")
    return failures


def scan(root: Path = REPO_ROOT) -> list[str]:
    klipper = root / KLIPPER
    python = sorted((klipper / "extras").glob("*.py")) + sorted((klipper / "printers").glob("*/*.py"))
    python.append(root / CLOSED_LOOP)
    configs = sorted((klipper / "macros").glob("*.cfg")) + sorted((klipper / "printers").glob("*/*.cfg"))
    texts = {path: path.read_text(encoding="utf-8") for path in python}
    siblings = {path.stem: text for path, text in texts.items() if path.parent.name == "extras"}
    failures = []
    for path, text in texts.items():
        failures.extend(check_python(text, path.relative_to(root).as_posix(), siblings))
    failures.extend(check_cfg({path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
                               for path in configs}))
    return failures


def main() -> int:
    failures = scan()
    for failure in failures:
        print(failure)
    if failures:
        print(f"{len(failures)} background actor(s) act without saying what they check.", file=sys.stderr)
        return 1
    print("Every background actor that acts says what it checks.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
