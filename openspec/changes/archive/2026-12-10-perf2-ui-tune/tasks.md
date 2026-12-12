## 1. Valve Oil UI

- [x] 1.1 Keep the live connection closed while a print is printing or paused, and after vo-status pauses the stream until Resume
- [x] 1.2 Close a hidden page's connection after 5 seconds, at once during a hold, and back off reconnects to 30 seconds
- [x] 1.3 Draw Motion's scope and meters only while something they show changes, and not while scrolled out of view
- [x] 1.4 Share Tune's folder listings, bed soak runs, Shake&Tune results, phase reports and camera list between cards and visits
- [x] 1.5 Unit tests for the connection policy, the frame loop's settling, and the shared caches

## 2. Browser checks

- [x] 2.1 Against the fake Moonraker, open Tune → Motion and start a print: the veil says the live view waits for the print, the `/vo-status/live` WebSocket closes at once and stays closed until the print ends, and the stream comes back then. A stream paused before the print shows its pause again afterwards.
- [x] 2.2 Against the fake Moonraker with its idle pause shortened: Motion pauses, the `/vo-status/live` WebSocket closes and stays closed, and Resume streams again within a second.
- [x] 2.3 Hide the tab for 3 seconds and show it: the spectrum keeps going without the Connecting veil. Hidden for 10 seconds, the stream stops after 5 and comes back on return.
- [x] 2.4 Against the fake Moonraker, hold X at 40 Hz, then hide the tab: the socket closes at once and the hold ends.
- [x] 2.5 With Motion open and the stream paused, or a print running, no canvas is drawn once the spectrum has eased out.
