## 1. Printer store and connection

- [x] 1.1 Slim subscription after `HIDDEN_NARROW_MS` hidden, sent twice; full subscription and temperature store on return; narrow again after a Klipper restart while hidden.
- [x] 1.2 Status, host statistics and the temperature sample in one store write per frame, by timer while hidden; one copy per appended sample.
- [x] 1.3 Temperature store read on return after missed samples.
- [x] 1.4 Websocket liveness check, spread reconnect delays, reconnect at once on show and online.
- [x] 1.5 Screens stay up with a strip after a dropped connection.
- [x] 1.6 Unread objects out of the subscription; 10 s Klipper check in error and shutdown.
- [x] 1.7 Shared Box derivation, cached console error scan, command set; narrow selectors in the top bar's status and the Control temperature chart.
- [x] 1.8 Tests: hide/show cycle, slim set, second slim subscribe, Klipper restart while hidden, missed samples, batching, Klipper check intervals, liveness, reconnect spread, shared Box.

## 2. Browser checks

- [x] 2.1 Against the fake Moonraker's two-Box Max 4, hide the only tab for 2 minutes: after a minute it subscribes to the slim set (sent twice), status frames stop while nothing in it changes, and showing it again subscribes in full and reads the temperature store without a reload.
- [x] 2.2 Heat the bed from another client with the tab hidden for 5 minutes, then show it: the chart shows the rise with no flat gap.
- [x] 2.3 With a print running, hide the tab for over a minute: its title's percentage keeps moving.
- [x] 2.4 Through a proxy that stops forwarding without closing, the strip and Offline appear within 20 seconds, the screen stays, and forwarding again reconnects. A closed connection shows them at once and reconnects when the port answers.
