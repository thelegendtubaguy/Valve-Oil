# Print sounds

Settings → Alerts → Sounds and lights offers a sound for print start,
the end of the Valve Oil prime line, successful completion, and the first
Klipper-ready event after a printer OS boot. Startup can occur before other
printer services finish. Restarting Klipper alone does not replay startup.
The first-layer-ready sound requires Valve Oil's prime handoff in the sliced
file. Stock slicer files without that handoff do not trigger it.

All four menus and the external spool alert use the same tune list. To add
your own tunes, upload vo_print_tunes.json beside printer.cfg and restart
Klipper while the printer is idle. See the example in this archive. Names
start with custom_ followed by up to 25 lowercase letters, digits or underscores.
Each call and answer contains [start_ms, length_ms, frequency_hz] notes.
Notes and gaps must be at least 100 ms. Each part is limited to 60 seconds.
Custom tunes are monophonic. Use only music you have permission to use.
The menu labels for custom tunes are their names. Play previews both parts.
The printer's quiet hours can mute playback.
