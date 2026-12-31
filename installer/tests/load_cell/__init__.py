"""The load cell under the nozzle, the probe and Z endstop of every printer, tested on Klipper itself.

printer.py runs the tree's own Klippy in virtual time, with its C helper, on each printer's stock motion and probe
configuration. boards.py is what Klippy talks to: the open toolhead firmware running emulated with a modelled CS1237
(scripts/check_open_thr_firmware.py), and a model of the mainboard that steps Z. scenarios.py is what is done to them.
"""
