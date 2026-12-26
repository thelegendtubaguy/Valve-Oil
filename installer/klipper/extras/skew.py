# Skew profiles, chosen in Valve Oil UI or on the VO screen, that correct
# prints for X, Y, and Z axes that aren't perfectly square.
#
#   VO_SKEW_PROFILE SAVE=<name> [XY=<ac>,<bd>,<ad>] [XZ=...] [YZ=...]
#   VO_SKEW_PROFILE REMOVE=<name>
#   VO_SKEW_PROFILE USE=<name>
#   VO_SKEW_PROFILE OFF=1
#
# SAVE takes the lengths of the SET_SKEW line a skew test's calculator gives,
# and chooses the new profile. Klipper's own skew_correction does the
# correcting, so an operator's [skew_correction] section, SET_SKEW, and SKEW_PROFILE LOAD set the same
# factors and never add a second correction. The operator's own
# [skew_correction <name>] profiles are listed and can be chosen, not removed.
#
# Profiles are saved variables. Klipper refuses to start on a
# [skew_correction <name>] section without [skew_correction], which QIDI's
# config doesn't have, so SKEW_PROFILE, whose SAVE writes one, is there only
# with the operator's own [skew_correction].
#
# A print is corrected from the end of its prime line, with the profile chosen
# then, until its end G-code or a cancel starts, or it stops. While it changes
# filament or is paused, moves go to the printer's own positions, the cutter's,
# the chute's, and the park's, where vo_box_flow_recovery lets them through
# cancelled parts. With Off chosen nothing here sets a factor, and an
# operator's own stay as they set them.
#
# The status lists the profiles with each plane's skew in degrees, the chosen
# one ("" for Off), and for a running print the one it was given (None before
# its prime line ends) and the factors it runs with, which the print-state
# recorder keeps for a power-loss resume.

import logging
import math

PROFILES = "vo_skew_profiles"
CHOSEN = "vo_skew_profile"
PLANES = ("XY", "XZ", "YZ")
# The most skew a plane may have, degrees. More is a mistake in the line or a
# frame to square first.
MAX_DEGREES = 1.
LONGEST_NAME = 40
OFF = (0., 0., 0.)
RUNNING = ("printing", "paused")
ENDING = ("print_end", "cancelling")


def skew_factor(ac, bd, ad):
    """Klipper's calc_skew_factor, or None for lengths no part has."""
    try:
        side = math.sqrt(2. * ac * ac + 2. * bd * bd - 4. * ad * ad) / 2.
        factor = math.tan(math.pi / 2. - math.acos(
            (ac * ac - side * side - ad * ad) / (2. * side * ad)))
    except (ValueError, ZeroDivisionError, OverflowError):
        return None
    return factor if math.isfinite(factor) else None


def plane_factor(plane, text):
    """A plane's factor from its three lengths. Raises ValueError with the
    reason when they can't be right."""
    try:
        lengths = [float(length) for length in text.split(",")]
    except ValueError:
        lengths = []
    factor = None
    if len(lengths) == 3 and all(length > 0. for length in lengths):
        factor = skew_factor(*lengths)
    if factor is None:
        raise ValueError("%s isn't a possible measurement. Copy the whole "
                         "line from the calculator again." % (plane,))
    check_size(plane, factor)
    return factor


def check_size(plane, factor):
    degrees = abs(math.degrees(factor))
    if degrees > MAX_DEGREES:
        raise ValueError(
            "%s is %.2f° off, and a profile corrects up to %g°. Check the "
            "measurements, or square the printer's frame first."
            % (plane, degrees, MAX_DEGREES))


def saved_factors(value):
    """A saved profile's or a record's three factors, or None when it isn't
    one."""
    try:
        factors = tuple(float(factor) for factor in value)
        if len(factors) != 3 or not all(map(math.isfinite, factors)):
            return None
        for plane, factor in zip(PLANES, factors):
            check_size(plane, factor)
    except (TypeError, ValueError):
        return None
    return factors


class Skew:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object("gcode")
        self.own_section = config.has_section("skew_correction")
        self.skew = self.printer.load_object(config, "skew_correction")
        self.skew.held = self._held
        self.print_stats = self.recovery = None
        # The name of the profile the running print was given, "" for none,
        # and None before its prime line ends or with no print.
        self.print_profile = None
        # Whether the running print's correction was set here, so it ends and
        # is held with it.
        self.correcting = False
        self.status = {}
        self.printer.register_event_handler("klippy:connect", self._connect)
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.register_event_handler("vo_prime_handoff:retract",
                                            self._prime_line_ended)
        self.printer.register_event_handler(
            "print_stats_manager:main_stats_changed", self._main_status)
        self.printer.register_event_handler(
            "print_stats:printer_stats_changed", self._print_state)
        self.gcode.register_command(
            "VO_SKEW_PROFILE", self.cmd_VO_SKEW_PROFILE,
            desc="Save, remove, or choose the skew profile prints use")

    def _connect(self):
        self.print_stats = self.printer.lookup_object("print_stats", None)
        if not self.own_section:
            self.gcode.register_command("SKEW_PROFILE", None)

    def _ready(self):
        self.recovery = self.printer.lookup_object("vo_box_flow_recovery",
                                                   None)

    # ------------------------------------------------------------ factors
    def _factors(self):
        return (self.skew.xy_factor, self.skew.xz_factor, self.skew.yz_factor)

    def _held(self):
        return self.correcting and self.recovery is not None \
            and self.recovery.off_the_part()

    # ----------------------------------------------------------- profiles
    def _variables(self):
        return getattr(self.printer.lookup_object("save_variables", None),
                       "allVariables", None) or {}

    def _save(self, name, value):
        if self._variables().get(name) == value:
            return
        save_vars = self.printer.lookup_object("save_variables")
        save_vars.cmd_SAVE_VARIABLE(self.gcode.create_gcode_command(
            "SAVE_VARIABLE", "SAVE_VARIABLE",
            {"VARIABLE": name, "VALUE": repr(value)}))

    def _saved(self):
        """The profiles saved here, {name: factors}."""
        saved = self._variables().get(PROFILES)
        if not isinstance(saved, dict):
            return {}
        profiles = {name: saved_factors(value)
                    for name, value in saved.items() if isinstance(name, str)}
        return {name: factors for name, factors in profiles.items()
                if factors is not None}

    def _profiles(self):
        """Every profile, {name: factors}, the operator's own included."""
        profiles = {}
        for name, own in self.skew.skew_profiles.items():
            factors = saved_factors([own.get(plane.lower() + "_skew")
                                     for plane in PLANES])
            if factors is not None:
                profiles[name] = factors
        profiles.update(self._saved())
        return profiles

    def _chosen(self, profiles):
        name = self._variables().get(CHOSEN)
        return name if isinstance(name, str) and name in profiles else ""

    # -------------------------------------------------------------- print
    def _prime_line_ended(self):
        if getattr(self.print_stats, "state", None) not in RUNNING:
            return
        try:
            profiles = self._profiles()
            name = self._chosen(profiles)
            if name:
                self.skew.set_factors(*profiles[name])
                self.correcting = True
                logging.info("vo_skew: the print is corrected with %s: %s",
                             name, profiles[name])
            self.print_profile = name
        except Exception:
            logging.exception("vo_skew: the print goes on without its skew "
                              "profile")

    def resume(self, factors):
        """Correct the rest of a print a power loss stopped, once the toolhead
        is back where it was, with the FACTORS its record holds."""
        factors = saved_factors(factors)
        if factors is None or factors == OFF:
            return
        self.skew.set_factors(*factors, uncorrected_here=True)
        self.correcting = True
        self.print_profile = next(
            (name for name, saved in self._profiles().items()
             if saved == factors), None)
        logging.info("vo_skew: power-loss resume goes on with %s", factors)

    def _end(self):
        self.print_profile = None
        if self.correcting:
            self.correcting = False
            self.skew.set_factors(*OFF)

    def _main_status(self, old, new):
        if new in ENDING:
            self._end()

    def _print_state(self, old, new):
        if new not in RUNNING:
            self._end()

    # ------------------------------------------------------------- status
    def get_status(self, eventtime):
        profiles, saved = self._profiles(), self._saved()
        factors = self._factors()
        recorded = self.correcting or self.print_profile is not None
        status = {
            "profiles": [dict(
                [(plane.lower(), round(math.degrees(factor), 4))
                 for plane, factor in zip(PLANES, profiles[name])],
                name=name, removable=name in saved)
                for name in sorted(profiles, key=str.lower)],
            "profile": self._chosen(profiles),
            "print_profile": self.print_profile,
            "print_factors": list(factors)
            if recorded and factors != OFF else [],
        }
        if status != self.status:
            self.status = status
        return self.status

    # ------------------------------------------------------------ command
    def cmd_VO_SKEW_PROFILE(self, gcmd):
        name = gcmd.get("SAVE", None)
        if name is not None:
            self._save_profile(gcmd, name.strip())
            return
        name = gcmd.get("REMOVE", None)
        if name is not None:
            saved = self._saved()
            if name not in saved:
                raise gcmd.error("No skew profile named %s to remove."
                                 % (name,))
            chosen = self._chosen(self._profiles())
            del saved[name]
            if chosen == name:
                self._save(CHOSEN, "")
            self._save(PROFILES, {key: list(factors)
                                  for key, factors in saved.items()})
            return
        name = gcmd.get("USE", None)
        if name is not None:
            if name not in self._profiles():
                raise gcmd.error("No skew profile named %s." % (name,))
            self._save(CHOSEN, name)
            return
        if gcmd.get_int("OFF", 0):
            self._save(CHOSEN, "")
            return
        raise gcmd.error("VO_SKEW_PROFILE needs SAVE=, REMOVE=, USE=, or "
                         "OFF=1.")

    def _save_profile(self, gcmd, name):
        # Klipper's saved variables can't hold a "%".
        if not name or len(name) > LONGEST_NAME or "%" in name \
                or not name.isprintable():
            raise gcmd.error("Name the skew profile with up to %d characters "
                             "and no %% sign." % (LONGEST_NAME,))
        lines = [gcmd.get(plane, None) for plane in PLANES]
        if not any(lines):
            raise gcmd.error("The SET_SKEW line has no XY, XZ, or YZ. Copy "
                             "the whole line from the calculator again.")
        try:
            factors = [plane_factor(plane, line) if line else 0.
                       for plane, line in zip(PLANES, lines)]
        except ValueError as e:
            raise gcmd.error(str(e))
        saved = {key: list(value) for key, value in self._saved().items()}
        saved[name] = factors
        self._save(PROFILES, saved)
        self._save(CHOSEN, name)


def load_config(config):
    return Skew(config)
