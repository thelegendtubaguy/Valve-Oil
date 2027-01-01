# QIDI's RS-485 Box, for Valve Oil, which doesn't support it.
#
# QIDI's config has `[box485]` and `[box2base]` on every printer, for a Box
# that connects through a USB-to-RS-485 adapter instead of running Klipper over
# USB. QIDI's multi_color_controller needs both sections, so their modules load
# although this project has never seen that Box. This module
# - says whether one is connected, which QIDI's box485 knows once a device has
#   answered it. vo_printer_warnings warns about it then, and the support
#   bundle names it. Reading it costs a look at an object, with no timer;
# - keeps that Box from pausing a print. QIDI's code pauses one when the Box
#   drops off or reports an error or a tangle, although the print doesn't use
#   the Box;
# - keeps box485 from opening a Klipper MCU's serial port. box485 polls its
#   port for reads, so pointed at a Box's Klipper port it takes that MCU's
#   replies and the Box drops;
# - lets QIDI's "Can not find 485 device", logged every 2 s while no adapter
#   is attached, into klippy.log once an hour with a repeat count (01.01.07.02
#   logs it once per outage, with a suffix, which this leaves alone);
# - makes QIDI look for its adapter every 30 s instead of every 2 s while its
#   port doesn't exist, to keep Klipper's main loop free.
#
#   connected  an RS-485 Box, buffer, or filament rack answers QIDI's software

import logging
import os
import time

SPAM_MESSAGE = "Can not find 485 device"
SPAM_SUMMARY_INTERVAL = 3600.0
# How often QIDI's box485 retries opening an adapter that isn't there.
MISSING_RECONNECT_INTERVAL = 30.0


class RepeatSummaryFilter(logging.Filter):
    """Lets QIDI's no-adapter line through once an hour with a count."""

    def __init__(self):
        logging.Filter.__init__(self)
        self.suppressed = 0
        self.last_passed = None

    def filter(self, record):
        if record.msg != SPAM_MESSAGE or record.args:
            return True
        now = time.time()
        if (self.last_passed is not None
                and now - self.last_passed < SPAM_SUMMARY_INTERVAL):
            self.suppressed += 1
            return False
        if self.suppressed:
            record.msg = ("%s (repeated %d times since %s; vo_box485_monitor"
                          " logs it hourly)" % (
                              SPAM_MESSAGE, self.suppressed,
                              time.strftime("%H:%M:%S",
                                            time.localtime(self.last_passed))))
        self.suppressed = 0
        self.last_passed = now
        return True


# Klipper's RESTART builds new printer objects in the same process, so the
# class patch and logging filter are installed once and always ask the latest
# monitor.
_STATE = {"monitor": None, "filter": None}
PATCH_MARKER = "_vo_box485_monitor"


def _patch_manager(cls):
    if getattr(cls, PATCH_MARKER, None):
        return getattr(cls, PATCH_MARKER)
    original_connect = getattr(cls, "connect", None)
    original_reconnect = getattr(cls, "_on_reconnect_timer", None)
    if not callable(original_connect) or not callable(original_reconnect):
        return None

    def connect(self, *args, **kwargs):
        monitor = _STATE["monitor"]
        if monitor is not None and monitor.refuse_port(self):
            return None
        return original_connect(self, *args, **kwargs)

    def _on_reconnect_timer(self, eventtime, *args, **kwargs):
        monitor = _STATE["monitor"]
        if monitor is not None and monitor.refuse_port(self):
            return self.reactor.NEVER
        waketime = original_reconnect(self, eventtime, *args, **kwargs)
        if monitor is not None:
            waketime = monitor.reconnect_time(self, eventtime, waketime)
        return waketime

    cls.connect = connect
    cls._on_reconnect_timer = _on_reconnect_timer
    setattr(cls, PATCH_MARKER, original_connect)
    return original_connect


class _Passthrough:
    """Another object with some of its methods replaced."""

    def __init__(self, target, **replaced):
        self._target = target
        self.__dict__.update(replaced)

    def __getattr__(self, name):
        return getattr(self._target, name)


def _keep_from_pausing(device):
    """QIDI's BoxDevice pauses with its printer's pause_resume and then a
    PAUSE script, which has the cut and the move to the chute before it for a
    tangle."""
    printer, gcode = device.printer, device.gcode

    def lookup_object(name, *args, **kwargs):
        found = printer.lookup_object(name, *args, **kwargs)
        if name != "pause_resume" or not hasattr(found, "send_pause_command"):
            return found
        return _Passthrough(found, send_pause_command=lambda: None)

    def without_pause(run):
        def run_script(script):
            if "PAUSE" not in script.split():
                return run(script)
            logging.info("vo_box485_monitor: an RS-485 Box that prints don't"
                         " use asked for a pause, which was left out: %r",
                         script)
        return run_script

    device.printer = _Passthrough(printer, lookup_object=lookup_object)
    device.gcode = _Passthrough(
        gcode, run_script=without_pause(gcode.run_script),
        run_script_from_command=without_pause(gcode.run_script_from_command))


def _patch_device(cls):
    if getattr(cls, PATCH_MARKER, False):
        return
    original_init = cls.__init__

    def __init__(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        _keep_from_pausing(self)

    cls.__init__ = __init__
    setattr(cls, PATCH_MARKER, True)


class Box485Monitor:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object("gcode")
        self.mcu_serials = []
        for section in config.get_prefix_sections("mcu"):
            name = section.get_name()
            if name != "mcu" and not name.startswith("mcu "):
                continue
            serial_port = section.get("serial", None)
            if serial_port:
                self.mcu_serials.append((name, serial_port))
        self._conflict_reported = False
        _STATE["monitor"] = self
        if _STATE["filter"] is None:
            _STATE["filter"] = RepeatSummaryFilter()
            logging.getLogger().addFilter(_STATE["filter"])
        if config.has_section("box485"):
            self._install_patch()

    def _install_patch(self):
        try:
            from . import box485_multicolor, box_device
            cls = box485_multicolor.Box485Manager
            _patch_device(box_device.BoxDevice)
        except Exception as exc:
            logging.warning("vo_box485_monitor: box485_multicolor"
                            " unavailable: %s", exc)
            return
        original_connect = _patch_manager(cls)
        if original_connect is None:
            logging.warning("vo_box485_monitor: Box485Manager has no connect"
                            " or _on_reconnect_timer; the port guard is off")
            return
        # A [box485] section loaded before this one bound the original
        # connect as its klippy:ready handler.
        handlers = getattr(self.printer, "event_handlers", {})
        ready = handlers.get("klippy:ready", [])
        for index, callback in enumerate(ready):
            owner = getattr(callback, "__self__", None)
            if (isinstance(owner, cls)
                    and getattr(callback, "__func__", None)
                    is original_connect):
                ready[index] = owner.connect

    # ----------------------------------------------------------------- guard
    def _port_owner(self, port):
        name = os.path.basename(str(port))
        real = os.path.realpath(str(port))
        for mcu_name, mcu_port in self.mcu_serials:
            if mcu_port == port or os.path.realpath(mcu_port) == real:
                return mcu_name
        if name.startswith("usb-Klipper_"):
            return "a Klipper MCU (%s)" % name
        return None

    def refuse_port(self, manager):
        port = getattr(manager, "port", None)
        owner = self._port_owner(port) if port else None
        if owner is None:
            return False
        if not self._conflict_reported:
            self._conflict_reported = True
            logging.warning(
                "vo_box485_monitor: [box485] serial_port %s is the serial"
                " port of %s; keeping box485 from opening it", port, owner)
            self.gcode.respond_raw(
                "!! [box485] serial_port in printer.cfg is the serial port of"
                " %s. QIDI's RS-485 code would read that MCU's messages and"
                " break its connection, so it stays closed. Set serial_port"
                " back to /dev/serial/by-id/usb-1a86_USB_Serial-if00-port0."
                " The QIDI Box ids in box.cfg belong in [mcu mcu_boxN], not"
                " [box485]." % owner)
        return True

    def reconnect_time(self, manager, eventtime, waketime):
        """When box485 should next try its adapter: QIDI's 2 s, or 30 s while
        its port doesn't exist."""
        later = eventtime + MISSING_RECONNECT_INTERVAL
        port = getattr(manager, "port", None)
        if getattr(manager, "ser", None) is not None or not port \
                or os.path.exists(str(port)):
            return waketime
        return max(waketime, later)

    # ------------------------------------------------------------- the Box
    def connected(self):
        """Whether an RS-485 device has answered QIDI's box485. An adapter
        alone doesn't count, since other USB devices have the same chip."""
        manager = self.printer.lookup_object("box485", None)
        return bool(getattr(manager, "addr_to_dev", None)
                    or getattr(manager, "unassigned_multicolor_boxes", None))

    def get_status(self, eventtime):
        return {"connected": self.connected()}


def load_config(config):
    return Box485Monitor(config)
