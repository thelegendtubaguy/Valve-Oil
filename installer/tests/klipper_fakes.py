"""What the Klipper module tests share: loading a module as Klipper would, and the Klipper stand-ins that are the
same in every test. Printers, toolheads, and G-code commands differ by what each module reads, so they stay with
their tests."""
from __future__ import annotations

import contextlib
import importlib.abc
import importlib.util
import os
import sys
import types
import unittest

from installer.tests.helpers import REPO_ROOT, load_source

EXTRAS_ROOT = REPO_ROOT / "installer/klipper/extras"
KLIPPY = REPO_ROOT / "klipper/klippy"
NEVER = 9999999999999999.


class _Extras(importlib.abc.MetaPathFinder):
    """Valve Oil's modules in Klipper's extras package, and in vo_extras, which holds nothing else, so a module finds
    the ones it shares code with as it does on the printer."""

    def find_spec(self, name, path, target=None):
        package, _, module = name.rpartition(".vo_")
        file = EXTRAS_ROOT / f"{module}.py"
        if package in ("vo_extras", "extras") and file.is_file():
            return importlib.util.spec_from_file_location(name, file)
        return None


sys.meta_path.append(_Extras())
sys.modules["vo_extras"] = types.ModuleType("vo_extras")
sys.modules["vo_extras"].__path__ = []


def load_extra(name: str, module_name: str | None = None, *, stand_ins: dict | None = None):
    """Import Valve Oil's Klipper module installer/klipper/extras/<name>.py, as vo_extras.vo_<name> unless named. It
    finds Klipper's own configfile, whether or not a test before it in the same process put Klipper's folder on
    sys.path."""
    stand_ins = dict(stand_ins or {})
    if "configfile" not in stand_ins:
        stand_ins["configfile"] = (sys.modules.get("configfile") or sys.modules.get("vo_test_configfile")
                                   or load_source("vo_test_configfile", KLIPPY / "configfile.py"))
        sys.modules.setdefault("vo_test_configfile", stand_ins["configfile"])
    if (module_name or "").startswith("extras.") and "extras" not in {*stand_ins, *sys.modules}:
        stand_ins["extras"] = types.ModuleType("extras")
        stand_ins["extras"].__path__ = []
    if name == "box_motion_feed":
        package = (module_name or "vo_extras.").rpartition(".")[0]
        stand_ins.setdefault(f"{package}.box_autofeed", load_box_autofeed())
    elif name == "box_motion":
        stand_ins.setdefault("vo_klippy", load_box_autofeed().vo_klippy)
    return load_source(module_name or f"vo_extras.vo_{name}", EXTRAS_ROOT / f"{name}.py", stand_ins=stand_ins)


needs_library = unittest.skipUnless(os.environ.get("VO_KLIPPY_LIB"),
                                    "needs VO_KLIPPY_LIB naming a host build of vo_klippy and cffi")


def load_box_autofeed():
    """Valve Oil's Klipper tree's extras/box_autofeed.py, with the library VO_KLIPPY_LIB names, or as on a Klipper
    without vo_klippy.so."""
    vo_klippy = load_vo_klippy("vo_test_box_autofeed_vo_klippy") if os.environ.get("VO_KLIPPY_LIB") \
        else vo_klippy_without_library("vo_test_box_autofeed_vo_klippy")
    return load_source("vo_test_box_autofeed", KLIPPY / "extras/box_autofeed.py", stand_ins={"vo_klippy": vo_klippy})


def load_heaters(package: str):
    """Valve Oil's Klipper tree's extras/heaters.py and the control_mpc.py it imports, as modules of `package`."""
    control_mpc = load_source(f"{package}.control_mpc", KLIPPY / "extras/control_mpc.py")
    heaters = load_source(f"{package}.heaters", KLIPPY / "extras/heaters.py", stand_ins={
        package: types.SimpleNamespace(control_mpc=control_mpc), f"{package}.control_mpc": control_mpc})
    return heaters, control_mpc


def load_vo_klippy(module_name: str):
    """Valve Oil's Klipper tree's vo_klippy.py, with the tree's chelper package, whose FFI opens vo_klippy.so. That
    package stays imported as vo_test_chelper, so its prepared declarations (_chelper_cdef.py) load when first asked
    for. Needs cffi."""
    chelper = sys.modules.get("vo_test_chelper")
    if chelper is None:
        spec = importlib.util.spec_from_file_location("vo_test_chelper", KLIPPY / "chelper/__init__.py",
                                                      submodule_search_locations=[str(KLIPPY / "chelper")])
        chelper = importlib.util.module_from_spec(spec)
        sys.modules["vo_test_chelper"] = chelper
        spec.loader.exec_module(chelper)
    return load_source(module_name, KLIPPY / "vo_klippy.py", stand_ins={"chelper": chelper})


def vo_klippy_without_library(module_name: str = "vo_test_vo_klippy_absent", loaded=None):
    """vo_klippy.py on a Klipper without vo_klippy.so, or with `loaded` as its (ffi, lib): get_lib() gives it, and
    generate_test uses it."""
    module = load_source(module_name, KLIPPY / "vo_klippy.py", stand_ins={"chelper": types.ModuleType("chelper")})
    module.get_lib = lambda: loaded
    return module


class CommandError(Exception):
    """Klipper's gcode.CommandError."""


class ConfigError(Exception):
    """Klipper's printer.config_error."""


class PrintStats:
    """print_stats in a state, or in the one a function gives, with the rest of its status."""

    def __init__(self, state="standby", **status):
        self._state, self.status = state, status

    @property
    def state(self):
        return self._state() if callable(self._state) else self._state

    @state.setter
    def state(self, state):
        self._state = state

    def get_status(self, eventtime=None):
        return dict(self.status, state=self.state)


class BeeperMcu:
    """The beeper's MCU, its print time a fixed offset from the host's clock."""

    OFFSET = 1000.

    def estimated_print_time(self, eventtime):
        return eventtime + self.OFFSET


class _McuPin:
    def __init__(self, mcu):
        self.mcu = mcu

    def get_mcu(self):
        return self.mcu


class _Gcrq:
    def __init__(self, pin):
        self.pin = pin

    def send_async_request(self, value, print_time=None):
        self.pin.record(print_time, value)


class BeeperPin:
    """QIDI's beeper pin as Valve Oil drives it: [pwm_cycle_time beeper] (pwm), or [output_pin beeper]
    (on_off, through gcrq). sent holds each change as (print time, value,
    print time the host was at), and cycles each change's cycle time, None on an on/off pin."""

    PWM, ON_OFF = "pwm", "on_off"

    def __init__(self, reactor, kind=PWM):
        self.reactor, self.kind = reactor, kind
        self.section = "pwm_cycle_time beeper" if kind == self.PWM else "output_pin beeper"
        self.mcu_pin = _McuPin(BeeperMcu())
        self.sent, self.cycles = [], []
        if kind == self.PWM:
            self.last_cycle_time = 0.1
        else:
            self.gcrq = _Gcrq(self)

    def record(self, print_time, value, cycle=None):
        self.sent.append((print_time, value, self.mcu_pin.mcu.estimated_print_time(self.reactor.now)))
        self.cycles.append(cycle)

    def __getattr__(self, name):
        if name == "_set_pin" and self.kind == self.PWM:
            def set_pin(print_time, value, cycle_time):
                self.last_cycle_time = cycle_time
                self.record(print_time, value, cycle_time)
            return set_pin
        raise AttributeError(name)


class Timer:
    def __init__(self, callback, waketime):
        self.callback, self.waketime = callback, waketime


class Reactor:
    """Klipper's reactor with a clock the test moves: timers and callbacks are kept for the test to run."""

    NOW, NEVER = 0., NEVER

    def __init__(self):
        self.now = 100.
        self.timers = []
        self.callbacks = []
        self.on_pause = None
        self._idle_callback = lambda eventtime, start_busy_time: False

    def set_idle_notifier(self, callback):
        self._idle_callback = callback

    def mutex(self):
        return contextlib.nullcontext()

    def monotonic(self):
        return self.now

    def register_timer(self, callback, waketime=NEVER):
        timer = Timer(callback, waketime)
        self.timers.append(timer)
        return timer

    def update_timer(self, timer, waketime):
        timer.waketime = waketime

    def register_callback(self, callback):
        self.callbacks.append(callback)

    def register_async_callback(self, callback):
        self.callbacks.append(callback)

    def pause(self, waketime):
        self.on_pause(waketime)
        return self.now

    def completion(self):
        return Completion(self)


class Completion:
    """Klipper's reactor completion. wait() returns once complete() has run, or at waketime, and the test's clock
    moves in steps of STEP while it waits, each step a pause."""

    STEP = .001

    def __init__(self, reactor):
        self.reactor, self.done, self.result = reactor, False, None

    def test(self):
        return self.done

    def complete(self, result):
        self.done, self.result = True, result

    def wait(self, waketime=NEVER, waketime_result=None):
        while not self.done and self.reactor.now < waketime:
            self.reactor.pause(min(waketime, self.reactor.now + self.STEP))
        return self.result if self.done else waketime_result


# A Box auto-feed's feed, from its first step to its last (18 mm at 40 mm/s), and the wait after its last step, or
# after an abort, before the Box puts the slot's step clock back, in seconds.
FEED_TIME = .5
FEED_RESTORE = .01


class _FeedDevice:
    """One USB Box's auto-feed as Box firmware 02.03.01.21 runs it (states 0 idle, 1 armed, 2 feeding, 3 the 10 ms
    after a feed, 5 aborted), stepping whichever slot it is set up on, on the Box's own clock."""

    def __init__(self, autofeed, oid):
        self.autofeed, self.oid = autofeed, oid
        self.state, self.slot, self.limit = 0, None, 0
        self.saved, self.due = None, None

    def advance(self):
        now = self.autofeed.reactor.monotonic()
        while self.due is not None and self.due <= now:
            when, self.due = self.due, None
            if self.state == 2:
                self.state, self.due = 3, when + FEED_RESTORE
            elif self.state in (3, 5):
                self.autofeed.offsets[self.slot] = self.saved
                self.state = 1 if self.state == 3 else 0
                self._feed(when)

    def _feed(self, when):
        # Armed with the buffer signal set, the Box saves the slot's step clock and steps it on its own.
        if self.state == 1 and self.limit and self.slot is not None:
            self.saved = self.autofeed.offsets.get(self.slot, 0.)
            self.autofeed.offsets[self.slot] = self.saved + FEED_TIME
            self.state, self.due = 2, when + FEED_TIME
            self.autofeed.feeds += 1

    def set_limit(self, value):
        self.advance()
        self.limit = value
        self._feed(self.autofeed.reactor.monotonic())

    def configure(self, slot):
        # mcb_config_stepper: idle on the new slot, with nothing put back.
        self.advance()
        self.state, self.slot, self.due = 0, slot, None

    def arm(self):
        self.advance()
        self.state, self.due = 1, None
        self._feed(self.autofeed.reactor.monotonic())

    def abort(self):
        self.advance()
        if self.state == 2:
            self.state, self.due = 5, self.autofeed.reactor.monotonic() + FEED_RESTORE
        elif self.state == 1:
            self.state, self.due = 0, None
