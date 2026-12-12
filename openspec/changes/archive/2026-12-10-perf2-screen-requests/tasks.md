## 1. VO screen requests

- [x] 1.1 Sleeping subscription sets by screensaver; widening at once, narrowing after 1 s and sent twice; Objects and Move through the same tick.
- [x] 1.2 Field lists for fans, the Box controller, the RFID tag write, the load alert, and `vo_box_flow_recovery.wiping`.
- [x] 1.3 One listing per Klipper start; a subscription answered while Klipper starts doesn't mark it ready.
- [x] 1.4 Lost request marks cleared on reconnect; case light's saved sleep read once per connection.
- [x] 1.5 Klipper's state every 30 s in shutdown or error; Valve Oil's status once a minute for the stop screen alone; Settings with Never sleep stops asking after 10 minutes.
- [x] 1.6 Screensaver data per part, fresh on answer; timelapse folder read once per Gallery list.
- [x] 1.7 Files: thumbnail decode run number; print history kept across visits.
- [x] 1.8 One-pass message read in `vo_moonraker::rpc`; 128 KB kept buffer; reconnect backoff reset after 10 s connected.
- [x] 1.9 Files: file times kept across visits and invalidated per file; precomputed sort keys and a cursor for the time sort's requests; 1 request in flight while printing; frames only for answers on the screen; metadata of the files shown and a small listing kept across visits; a screen of pictures kept for scrolling back; late answers dropped; no metadata rescan while printing or for a file already scanned for tools.
- [x] 1.10 Tests for each of the above.
