# Saves Klipper's compiled G-code templates for its next start, for Valve Oil.
#
# The installer puts vo_klipper_jinja_cache in Klipper's virtualenv, where a
# .pth file loads it before Klipper reads its configuration. It keeps the
# templates this start compiled, and this module has it save them once Klipper
# is ready. The upstream fixes this module once made to QIDI's Klipper, which
# its name comes from, are in Valve Oil's Klipper (klipper/).

import logging
import sys


class KlipperFixes:
    def __init__(self, config):
        # Before the other ready handlers, so templates this configuration no
        # longer uses are released before Klipper freezes what it holds.
        config.get_printer().register_event_handler("klippy:ready",
                                                    self._save_templates)

    def _save_templates(self):
        cache = sys.modules.get("vo_klipper_jinja_cache")
        if cache is None:
            return
        try:
            stats = cache.stats()
            saved = cache.save()
        except Exception:
            logging.exception("vo_klipper_fixes: saving the G-code template "
                              "cache failed")
            return
        if stats is not None:
            logging.info("vo_klipper_fixes: G-code templates: %d, %d of them "
                         "compiled%s", stats["used"], stats["compiled"],
                         "" if saved is None else "; template cache saved")


def load_config(config):
    return KlipperFixes(config)
