# Design

## Context

See proposal.md for the motivation. What shapes the approach:

- Every printer hears by gossip what each other one does, with its state, progress, color, and queue. A piece of news holds at most 8 KB and is gone after a restart.
- Something every printer has to keep goes in a log of its own kind, which any printer passes on (`peers/carry.rs`). `spools-in-other-printers` adds the first kind without a switch, with one item for each printer that only that printer changes.
- A browser reaches another printer at `/printer/<id>/` through the one whose address is open. What passes so has a cost. One camera still a second costs that printer's nginx about 0.8% of a core, measured on a Max 4.
- The standing rule is that no page may ask every paired printer as it opens, so that groups can grow past 16.
- Moonraker's history has about 1 KB for each job. The Max 4 that was looked at has 135 jobs in 113 days, and 30 of them have no weight. Moonraker's totals have no dates, and the spool library counts use without them.

## Goals / Non-Goals

**Goals:**

- What the page costs depends on what is on screen, not on the size of the group.
- Live cameras that cost the printer in between nothing.
- One way to work out time left and plates, and to run a camera, the one Home uses.

**Non-Goals:**

- Statistics that can be corrected or reset. They follow the history.
- More than one view of the numbers for different kinds of operators.

## Decisions

### The page is the first printer's

Printers is a route of Valve Oil UI, `#/printers`. On another printer's page the navigation leads to that route at the address in the browser. So one release draws the page and gives its statistics, and `first` in `state/peers.ts` already follows the group there. The first printer's `/state` says whether it has the page, so one on an earlier release gets no link to it.

It is an entry in the navigation rather than in the printer menu, since it is a page and not a printer. It is only there while `useMenu` has printers.

### Cards show the gossip, and ask for the rest while on screen

Name, color, state, and progress come from the state the page already follows. A card on screen asks its printer for the rest, every 5 seconds, with one `printer/objects/query` at that printer's base. It reads the file's metadata once per file and the cameras once. `remainingSeconds`, `metaOfPlate`, and the camera's shape and rotation are reused, taking a status rather than the page's own store where they read that now.

Putting the file, time left, and temperatures in the gossip was the alternative. It would send them to every printer all day for a page that is seldom open, and time left would have to be worked out again in Rust.

No WebSocket is opened for a card. A card that scrolls away would have to close it, and a query every 5 seconds is enough to look at.

### Live cameras come straight from each printer

A card's camera is an `<img>` of the stream at its own printer's address, which the group's state has. A stream address that names another host is used as it is. The first printer passes nothing on, whatever it does and however many cameras are on screen.

Passing the streams on was the alternative, and it fails twice. A browser holds six connections to one address and a stream keeps one for good, so a few cameras would block everything else on the page. The printer in between would also carry all of it. Over 5 seconds the cameras sent 0.5 MB/s (Plus 5), 1.9 MB/s (Max 4), and 3.5 MB/s (Smart 5), and passing on 2.2 MB/s took 6.8% of a core on a Max 4. With each stream at an address of its own, neither limit is shared.

A production page otherwise talks only to the address that served it, so that a link can't send passwords, uploads, or commands elsewhere. A picture sends none of them. The address comes from the first printer's list and never from the page's link, and a printer counts as there only while it answers with its key.

The browser may not reach that address, as over Tailscale on one printer, or refuse it, as from an HTTPS page. `useCameraSource`, which another printer's own page uses too, finds that out within 3 seconds and shows a still a second through the first printer. On a page with many cameras these stay stills also while the first printer is free, since streams would use up the browser's connections to it.

A stream runs only while its card is on screen in a shown tab, by the code that does this for Home's camera. The connection is closed as the card leaves.

### Totals by day, made by the printer itself

Each printer has one item of a new carried kind, `stats`, under its own ID:

`{"since": <day of its first job>, "days": "day,seconds,mm,mg,finished,other,longest;..."}`, with days counted from 1970

Days without a print are left out, and so are those over 365 days ago. A full year is about 14 KB, also in memory, where the same as JSON numbers takes over 200. Whole days are enough for every period, and a page that adds them up needs nothing from the printers when another period is picked. Totals for each period would be smaller, but they would change every night with no print.

The days are the printer's own calendar days. A job's print time and filament are spread over the days from its start to its end, in proportion. Otherwise a print of 33 hours would show as a day with 33 hours. The start is worked out from the end and the time taken, since a printer without internet can have its clock set during a print.

A job's weight is its filament used times its file's weight per length. That ratio holds for a print that stopped early and for any plate of a file, although the metadata is one plate's. A job without it counts at PLA's 2.98 g/m.

### Made again from the history, not added to

`vo-peers` looks every 10 seconds at what its printer does. When a print has ended there, and as the service starts or the printer is paired, it reads the history back to 365 days ago, 50 jobs at a time, and works the days out anew. The log changes only when the result does. Adding each job as it ends would need its own record of what was counted, would miss jobs that ended while the service was down, and would keep deleted ones.

A print that starts meanwhile stops the reading, and it is done after that print. The statistics are the least important thing the printer does.

### The owner is in vo-peers

`peers/stats.rs` implements `Owner` beside `peers/presets.rs`, with the log of `share/memory.rs` in `printer_data/valve_oil/print-stats.json`. The file is written only after a print ended somewhere in the group, and never while this printer prints. It can be lost without harm, since each printer makes its own item again and the others still have theirs.

`GET /vo-peers/api/v1/stats` gives the items, and the page leaves out those of printers that aren't in the group. The state's WebSocket tells the page when to read it again.

### How the numbers are drawn

The chart has one bar for each day up to 30 days, for each week up to 180, and for each month at 365, for all printers together. Below it, a table has a row for each printer and one for all. Colors aren't used to tell printers apart in the chart, as two may have the same or none.

How far the filament would reach is one sentence. It compares the length with the largest of a few well-known distances that it covers.

## Risks / Trade-offs

- [A printer with another time zone or a wrong clock has other days] → Its days are taken as it gives them. One a day ahead counts as today, and later ones are left out.
- [Reading a long history keeps Moonraker busy] → It is read in small pages, only after a print, and not while one runs.
- [An earlier release doesn't know the kind] → It is left out for that printer as for any kind it lacks, and the page says that it counts once it is up to date.
- [A printer that prints sends its video over its own Wi-Fi] → That is the same as with its Home open, and only while its card is on screen.
- [Many live cameras fill a Wi-Fi network] → Only the cards on screen stream. The three cameras above take about 6 MB/s together.
- [Resetting the totals on History doesn't change these] → They are made from the jobs. Deleting jobs does change them.

## Migration Plan

Nothing is migrated. A printer makes its item from the history it has. An earlier release ignores the file and the kind after a downgrade.
