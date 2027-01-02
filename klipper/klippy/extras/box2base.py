# Valve Oil: QIDI's [box2base], in place of QIDI's compiled box2base.so
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# The section is in every printer's printer.cfg, for QIDI's RS-485 Box, which
# Valve Oil doesn't support (box485.py says when one is there). It does nothing
# here, and Klipper starts with it and without it.

class Box2Base:
    def __init__(self, config):
        for option in config.get_prefix_options(""):
            config.get(option)

def load_config(config):
    return Box2Base(config)
