# QIDI Box humidity for Valve Oil.
#
# Each QIDI Box reports the humidity and temperature of its air through
# QIDI's AHT20 sensor (`aht20_f heater_box<N>`). QIDI's Box card colors the
# humidity (below 40 % normal, below 60 % high, above that too high), but
# nothing acted on it.
#
# When a print takes a Box slot, at print start's Box load and at each tool
# change, vo_box_motion says which (slot_taken). By default only
# moisture-sensitive types warn. The operator can include every known
# type. At or above the warning level, the console and a printer warning
# name the Box, slot, filament, and humidity.
# Klipper never sees the file's filament list (Moonraker reads that
# from the file), so slots are checked as the print takes them. Outside a
# print nothing is checked. The check only reads, and nothing waits, pauses,
# or stops for it. A warning stays until the next print starts, its Box's
# humidity falls below the warning level, or the check is turned off.
#
# Saved variables:
#   vo_box_humidity_warning    1 (default) checks at print start, 0 doesn't
#   vo_box_humidity_all_types  1 checks all known types, 0 (default) only
#                              moisture-sensitive types
#   vo_box_humidity_threshold  warning level in % RH, from 10 to 90
#                              (default 40, QIDI's own "normal" limit)
#
# VO_BOX_HUMIDITY prints each Box's humidity, temperature, how long it has
# been at or above the warning level, and the settings. The same is in this
# module's status for Valve Oil UI, refreshed every CHECK_TIME seconds.
#
# It never starts QIDI's Box drying itself.

import logging
import re

from .vo_printer_state import (status_of, print_active, saved_variables,
                               slot_label)

WARNING_VARIABLE = "vo_box_humidity_warning"
ALL_TYPES_VARIABLE = "vo_box_humidity_all_types"
THRESHOLD_VARIABLE = "vo_box_humidity_threshold"
DEFAULT_THRESHOLD = 40.
MIN_THRESHOLD = 10.
MAX_THRESHOLD = 90.
CHECK_TIME = 5.
MAX_BOXES = 4
SLOTS_PER_BOX = 4
# Filament types that take up moisture from the air, by the part of QIDI's
# type before its first dash or space: PETG-CF counts as PETG, PA12-CF as
# PA12, TPU-AERO 64D as TPU, PC-ABS-FR as PC.
SENSITIVE_TYPES = frozenset((
    "PA", "PA6", "PA11", "PA12", "PAHT", "PPA", "ULTRAPA",
    "PET", "PETG",
    "TPU", "TPE", "TPEE", "PEBA",
    "PVA", "BVOH",
    "PC",
    "PPS",
))


def type_family(filament_type):
    """The part of a filament type before its first dash or space."""
    words = re.split(r"[\s\-+/]+", str(filament_type or "").strip().upper())
    return words[0] if words else ""


def moisture_sensitive(filament_type):
    return type_family(filament_type) in SENSITIVE_TYPES


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _join(items):
    if len(items) < 3:
        return " and ".join(items)
    return ", ".join(items[:-1]) + ", and " + items[-1]


class BoxHumidity:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.in_print = False
        self.checked = set()
        self.alerts = {}
        self.humid_since = {}
        self.status = {"warning_enabled": True, "all_types": False,
                       "threshold": DEFAULT_THRESHOLD,
                       "boxes": [], "alerts": []}
        self.gcode.register_command(
            "VO_BOX_HUMIDITY", self.cmd_VO_BOX_HUMIDITY,
            desc="Shows each QIDI Box's humidity and the humidity warning "
                 "settings")
        self.printer.register_event_handler("klippy:ready", self._ready)

    def _ready(self):
        self.reactor.register_timer(self._tick, self.reactor.NOW)
        logging.info("vo_box_humidity: active")

    def warning_enabled(self):
        value = saved_variables(self.printer).get(WARNING_VARIABLE, 1)
        number = _number(value)
        return bool(value) if number is None else number != 0.

    def all_types(self):
        return _number(
            saved_variables(self.printer).get(ALL_TYPES_VARIABLE)) == 1.

    def threshold(self):
        value = _number(saved_variables(self.printer).get(THRESHOLD_VARIABLE))
        if value is None or not MIN_THRESHOLD <= value <= MAX_THRESHOLD:
            return DEFAULT_THRESHOLD
        return value

    def _reading(self, box, eventtime):
        """(humidity, temperature) of a Box, None for a value it doesn't
        give; None when the Box has no humidity sensor."""
        name = "aht20_f heater_box%d" % box
        if self.printer.lookup_object(name, None) is None:
            return None
        status = status_of(self.printer, name, eventtime)
        humidity = _number(status.get("humidity"))
        if humidity is not None and not 0. <= humidity <= 100.:
            humidity = None
        return humidity, _number(status.get("temperature"))

    def _drying(self, box, eventtime):
        """Whether the Box heats on a timer (vo_box_heat), as drying does."""
        ends = status_of(self.printer, "vo_box_heat",
                         eventtime).get("end_times")
        return isinstance(ends, list) and box <= len(ends) \
            and ends[box - 1] is not None

    def slot_taken(self, slot, new_print):
        """A print takes SLOT, at its start when NEW_PRINT or at a tool
        change. The external spool and a slot on no connected Box aren't
        checked."""
        eventtime = self.reactor.monotonic()
        if not print_active(self.printer):
            return
        if new_print or not self.in_print:
            self.checked = set()
            self.alerts = {}
            self.in_print = True
            self._publish(eventtime)
        if not self.warning_enabled():
            return
        box_count = _number(saved_variables(self.printer).get("box_count"))
        box_count = min(box_count or 0., MAX_BOXES)
        if slot >= int(box_count) * SLOTS_PER_BOX or slot in self.checked:
            return
        self.checked.add(slot)
        alert = self._alert(slot, eventtime)
        if alert is None:
            return
        self.alerts[slot] = alert
        message = ("Box %d is at %.0f %% humidity with %s (%s) in %s, at or "
                   "above the %.0f %% warning level."
                   % (alert["box"], alert["humidity"], alert["filament"],
                      alert["type"], alert["slot"], self.threshold()))
        if moisture_sensitive(alert["type"]):
            message += (" %s takes up moisture, which can cause stringing, "
                        "bubbles, and weak parts. The print goes on; dry the "
                        "filament before printing it again." % alert["type"])
        logging.info("vo_box_humidity: %s", message)
        self.gcode.respond_info(message)
        self._publish(eventtime)

    def _alert(self, slot, eventtime):
        box = slot // SLOTS_PER_BOX + 1
        reading = self._reading(box, eventtime)
        if reading is None or reading[0] is None \
                or reading[0] < self.threshold():
            return None
        runouts = self.printer.lookup_object("vo_box_runout_continue", None)
        kind, name, vendor, _ = runouts.filament(slot, eventtime) \
            if runouts is not None else ("", "", "", "")
        if not kind or not (self.all_types() or moisture_sensitive(kind)):
            return None
        return {"box": box, "slot": slot_label(slot),
                "filament": ("%s %s" % (vendor, name)).strip() or kind,
                "type": kind,
                "humidity": round(reading[0])}

    def printer_warnings(self):
        """A printer warning for each Box with a slot the last print took
        while that Box was at or above the warning level."""
        warnings = []
        for box in sorted(set(alert["box"] for alert in self.alerts.values())):
            alerts = [alert for slot, alert in sorted(self.alerts.items())
                      if alert["box"] == box]
            types = []
            for alert in alerts:
                if alert["type"] not in types:
                    types.append(alert["type"])
            title = "Box %d reached the humidity warning level." % box
            message = ("Box %d was at %d %% humidity, at or above the "
                       "%.0f %% warning level, when the print took %s."
                       % (box, max(alert["humidity"] for alert in alerts),
                          self.threshold(),
                          _join(["%s (%s)" % (alert["slot"], alert["filament"])
                                 for alert in alerts])))
            # Only these types get the drying advice, also beside others that
            # vo_box_humidity_all_types adds.
            types = [kind for kind in types if moisture_sensitive(kind)]
            if types:
                title = "Box %d is too humid for its filament." % box
                message += (" %s %s up moisture, which can cause stringing, "
                            "bubbles, and weak parts. Dry the %s before "
                            "printing it again."
                            % (_join(types),
                               "takes" if len(types) == 1 else "take",
                               _join(types)))
            warnings.append({
                "id": "box_humidity_box%d" % box,
                "level": "warning",
                "title": title,
                "message": message,
            })
        return warnings

    def _tick(self, eventtime):
        if self.printer.is_shutdown():
            return self.reactor.NEVER
        try:
            self._refresh(eventtime)
        except Exception:
            logging.exception("vo_box_humidity: refresh failed")
        return eventtime + CHECK_TIME

    def _refresh(self, eventtime):
        if not print_active(self.printer):
            self.in_print = False
        threshold = self.threshold()
        humid = {}
        for box in range(1, MAX_BOXES + 1):
            reading = self._reading(box, eventtime)
            if reading is None or reading[0] is None \
                    or reading[0] < threshold:
                self.humid_since.pop(box, None)
            else:
                self.humid_since.setdefault(box, eventtime)
            humid[box] = reading
        if not self.warning_enabled():
            self.alerts = {}
        for slot, alert in list(self.alerts.items()):
            reading = humid.get(alert["box"])
            if reading is None or reading[0] is None \
                    or reading[0] < threshold:
                del self.alerts[slot]
        self._publish(eventtime, humid)

    def _publish(self, eventtime, readings=None):
        boxes = []
        for box in range(1, MAX_BOXES + 1):
            reading = (readings.get(box) if readings is not None
                       else self._reading(box, eventtime))
            if reading is None:
                continue
            humidity, temperature = reading
            since = self.humid_since.get(box)
            boxes.append({
                "box": box,
                "humidity": None if humidity is None else round(humidity),
                "temperature": None if temperature is None
                else round(temperature, 1),
                "humid": since is not None,
                "humid_minutes": None if since is None
                else int((eventtime - since) // 60.),
                "drying": self._drying(box, eventtime),
            })
        self.status = {
            "warning_enabled": self.warning_enabled(),
            "all_types": self.all_types(),
            "threshold": self.threshold(),
            "boxes": boxes,
            "alerts": [dict(alert) for slot, alert in
                       sorted(self.alerts.items())],
        }

    def cmd_VO_BOX_HUMIDITY(self, gcmd):
        eventtime = self.reactor.monotonic()
        self._refresh(eventtime)
        status = self.status
        lines = []
        for box in status["boxes"]:
            parts = ["unknown humidity" if box["humidity"] is None
                     else "%d %% humidity" % box["humidity"]]
            if box["temperature"] is not None:
                parts.append("%.1f °C" % box["temperature"])
            if box["humid"]:
                parts.append("at or above the warning level for %d min"
                             % box["humid_minutes"])
            if box["drying"]:
                parts.append("heating on a timer")
            lines.append("Box %d: %s" % (box["box"], ", ".join(parts)))
        if not lines:
            lines.append("No QIDI Box humidity sensor found.")
        lines.append("Warning level: %.0f %% (%s)."
                     % (status["threshold"], THRESHOLD_VARIABLE))
        lines.append("Humidity check at print start: %s (%s)."
                     % ("on" if status["warning_enabled"] else "off",
                        WARNING_VARIABLE))
        lines.append("Warn for all filament types: %s (%s)."
                     % ("on" if status["all_types"] else "off",
                        ALL_TYPES_VARIABLE))
        for alert in status["alerts"]:
            lines.append("Warning: %s, %s (%s), at %d %%."
                         % (alert["slot"], alert["filament"], alert["type"],
                            alert["humidity"]))
        gcmd.respond_info("\n".join(lines))

    def get_status(self, eventtime=None):
        return self.status


def load_config(config):
    return BoxHumidity(config)
