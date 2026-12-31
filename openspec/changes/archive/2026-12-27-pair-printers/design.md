# Design

## Context

See proposal.md for the motivation. What shapes the approach:

- `vo-qidi-agent` already announces the printer as QIDI's app did, every 5 seconds, with its address, model, and serial number. Stock printers send the same, so an announcement doesn't say Valve Oil is there. Nothing listens to them.
- Moonraker trusts every private address by default, so a device on the network can usually control a printer already. Some operators have it ask for a login.
- Since commit 11c406d1, a production page of Valve Oil UI talks only to the address that served it, because a link could otherwise send the SSH console's password, uploads, and commands to another host. The services check that a POST's `Origin` matches its `Host`.
- Valve Oil UI is built with relative addresses and hash routes, so it loads under any path. Its requests start from `client.httpBase`, which is the page's origin without a path, and a few addresses, such as a camera's `/webcam/`, start at the root.
- `vo-services filaments` is the only writer of the operator's filaments and, with `add-spool-library`, of the spools. `vo-services notify` is the only writer of notification services. Presets are a list in Moonraker's database that Fluidd and both UIs write.
- Two printers number their own filaments from `QFJ00`, so an ID alone doesn't name a filament. A tag Valve Oil writes also holds the filament's name, and a printer that knows the name under another ID uses its own.
- Klipper reads the filament library again within 2 seconds of any commit to `filaments.db`, also during a print.

## Goals / Non-Goals

**Goals:**

- No main printer. Any one can be off, or the one the operator starts from.
- The owner of each kind of data stays its only writer.
- A printer that isn't paired runs almost nothing new.

**Non-Goals:**

- Working across the internet. An operator who wants that has Tailscale or ZeroTier.
- Protecting printers from someone who controls one of the group.

## Decisions

### One service carries everything between printers

`vo-services peers` runs as `vo-peers.service` on `127.0.0.1:7140`, as qidi, at the notification service's CPU and disk priority. It finds printers, pairs, keeps the group, answers which address a printer has, and carries changes. It doesn't know what a filament is. The owners take and give changes over loopback, refusing any other `Host` as the spool library does.

Nginx gets three routes in the package's block:

| Route | For | Access |
|---|---|---|
| `/vo-peers/` | Both UIs | Moonraker, as the other services |
| `/vo-peer/` | Other printers | The service checks the pair's key. Only the greeting and a pairing request need none. |
| `/printer/<id>/` | Browsers going to a paired printer | See below |

### Finding printers

The service listens for the announcements on UDP 5729 and on multicast 239.255.255.250 port 5863. It asks an address it hasn't heard of for its greeting, and again after an hour if there was none. The announcements themselves stay as QIDI's app sends them. A printer's group identity is a UUID made on first use, not the serial number, so a swapped mainboard or a wiped printer is a new one. When an announcement or a message comes from a known printer at a new address, the address is saved once its key has been checked there.

### What goes over the network

Everything between paired printers uses the port 80 each printer already serves, so pairing opens no new TCP port.

| Port | Direction | For | Protection |
|---|---|---|---|
| TCP 80, `/vo-peer/` | Each printer to each other one | Greeting, pairing, gossip, sharing, releases, alerts | Sealed, except the greeting, the pairing request, and the signed key exchange |
| TCP 80, `/printer/<id>/` | The printer the browser is on to the one it shows | Another printer's Valve Oil UI | Plain HTTP, as when that printer is opened directly |
| UDP 5729, broadcast | From each printer, every 5 seconds, taken in by the others | Finding printers | None. It is the announcement QIDI's apps already use |
| UDP 5863, multicast 239.255.255.250 | The same | The same | The same |
| TCP 443 | Out to GitHub | Checksums, and releases no paired printer has | HTTPS, as today |
| TCP 7140, loopback | On the printer only | `vo-peers`, behind nginx | Not reachable from the network |

Listening on the two UDP ports is new. Sending to them isn't. With TCP 80 alone allowed both ways, a printer added by its address does everything but be found by itself.

`docs/paired-printers.md` has this for operators, and `scripts/check_docs.py` compares its ports with those in the service's source, so a port can't be added without being documented.

### Pairing

The printers agree on a key with X25519. The asking printer first sends a hash of its public key, and sends the key only after it has the other's. The six digits come from both keys, so nobody in between can search for a key that gives the same digits. It can only try again with the asked printer, which takes a request every 5 seconds, so it has about 60 chances in a million while one pairing lasts. A request lasts 5 minutes and is kept in memory alone.

Before the operator accepts, a printer says no more of itself than in its greeting, which has its name, model, release, whether it can pair, the number of the messages it knows, and its ID. The ID is random, and a printer needs it to know another again at a new address and not to offer one that was turned down. What the others of each group are called and which kinds the printer shares follow sealed once both have the key, since the question on both printers names the others and what both will share. A device that asks to pair can therefore learn those two. The lists, with everyone's ID and public key, are exchanged only after the operator accepted. Accepting carries the digits the operator saw, so it can't take a request that came in place of that one.

Each printer has an Ed25519 key of its own, made on first use, and the list of members holds everyone's public one. Two members that haven't talked agree on a key for the two of them with X25519, each signing its part, so any two can talk at once without a third printer handing out keys. The list carries a counter for each entry, and a removal is an entry too, so an old copy can't bring a printer back. A printer's own word doesn't raise its counter, so one that was removed can't undo that at a printer that hasn't heard of it yet. When it is paired again, the printer it paired with tells the others. The counter ends far past what pairing reaches, and there a removal wins for good, so a printer whose counter another drove there starts over as a new one. An entry that can't be read is left out alone.

The last 64 removals are kept, and a request has room for the whole list. A printer that was off for more removals than that could bring one back.

A key shared by the group was rejected, because removing a printer would mean changing it everywhere at once. So was a key for each pair handed out by the printer that accepted, which grows with the square of the group and waits for that printer to be on.

### Members and news go by gossip

Printers of a group keep up with each other by SWIM gossip, as Consul does, through the `foca` library (MPL-2.0). It needs no async runtime and leaves sending to `vo-peers`, so its messages are sealed and go to TCP 80 like everything else. There is no leader and no majority to reach, because printers are switched off all the time.

- **Who is on** comes from `foca`. A printer that stops answering is asked through others before it counts as away, and one that comes back is found again without the operator. Who belongs to the group is the list above, never what `foca` has heard, and a message from anyone else isn't handed to it.
- **News** is small and rides on the gossip. It says that a printer's log of a kind has grown, that it has a release, or what it's doing for the menu. Newer news of the same thing from the same printer replaces older.
- **Changes** aren't put in the gossip. A printer reads the logs of at most 3 others, which it picks from those that are on so that every printer is reached through them, and picks another when one goes away. In a group of 4 or fewer that is all of them. News makes it read at once, and it reads every 60 seconds anyway.
- **Work stays level.** What a printer sends in a minute, its threads, and its connections depend on those 3 and on the gossip's fixed pace, not on the size of the group. Changes that arrive together are stored in one write.

A group holds up to 16 printers, which is one constant. Nothing in the messages or the files depends on it, so a later release can raise it once a larger group has been measured. Raft was rejected, as it stops without a majority and writes every change at once. A hub that keeps everything for the others was rejected, because it is one more computer to run.

### Messages

Each message and answer is one HTTP request with a body sealed with ChaCha20-Poly1305, under a key derived for the pair and the direction. Before its first message a printer asks the other for a random number, which each message then carries with a counter that only goes up, so a repeated message is refused. A restart asks for a new number. This keeps notification tokens off the network in the clear and needs only `ring`. TLS with a certificate for each printer was rejected, as it needs a crate to make certificates and gives browsers nothing.

### Going to another printer keeps the address

Nginx passes `/printer/<id>/…` on to that printer's port 80, with the original request path undecoded, the browser's `Host`, and WebSocket upgrades. The page comes from the other printer, so its release and its services always match, and its services' `Origin` check passes as it stands. The browser still talks to one host only, which is what commit 11c406d1 is for.

- **The address isn't in nginx's configuration.** The route's `auth_request` goes to `vo-peers`, which answers with the printer's address in a header that `proxy_pass` uses. An address change needs no root, file, or reload. Only an ID in the group gets an address, so the route can't reach anything else.
- **Access.** `vo-peers` asks this printer's Moonraker whether it lets the browser's address in without a login, keeps the answer for 10 seconds, and otherwise refuses. A page then goes to this printer's own. A login in the request is for the printer behind, and Valve Oil UI has none for Moonraker, so a login on the first printer opens nothing here. The other printer's nginx gives its Moonraker the address that connected, which is the first printer's. So its Moonraker decides by that address or by a login the browser sends, and one that trusts the first printer lets in whoever the first one passes on. That is what the pairing question says about control.
- **The menu** always asks `/vo-peers/` at the root, so it is the first printer's list whichever printer is shown, and picking the first one goes back to `/`. That call's answer is only ever added to, since pages of other releases read it.
- **Nothing is written on the way.** Request buffering is off and answers are never put in a temporary file.
- **Cameras** use the stills an adaptive camera already uses, rather than the stream.

One page that opens a connection to each printer's own address was rejected. It would drive other releases' printers with the first one's UI, need every printer to allow other origins, and not work when only one printer is exposed. A plain link to the other printer was rejected because the operator wants one address.

### The UI under a path

`client.httpBase` becomes the page's folder, and one helper resolves the addresses that start at the root, such as a camera's. `readLocal` and `saveLocal` put the printer's ID in front of the key under `/printer/<id>/`, except for the language, theme, and other choices that belong to the browser. `sessionStorage` goes through the same helper. A check fails on a new use of `location.origin`, `localStorage`, or `sessionStorage` outside the helpers.

### How changes are ordered

Every shared item has a number that goes up by one past the highest its printer has seen, and the UUID of the printer that made the change. The higher number wins, then the higher UUID. Clocks aren't used, as a printer without internet can have any time. A deletion is a change like any other and is remembered.

Each owner also numbers its changes in the order it stored them, whoever made them. Another printer asks for what comes after the last one it has, in pages, so a printer that is on passes on changes between two that never are at the same time. The numbering has a UUID that is made with the database. A printer that asks with an unknown one, or for a number past the end, as after a backup is put back, gets everything again, which changes nothing it already has.

A change is news for the others at once, and each reads the logs it follows every 60 seconds anyway (see Members and news go by gossip).

### Identity

Every shared item is known by a random UUID (version 4), made by the printer that makes the item. Printers never compare names, addresses, or local IDs to decide what is the same.

| Item | Its UUID is made | What stays local |
|---|---|---|
| Own filament | When it is added, or by the update for ones there already | The `QFJ` to `QFM` ID that slots hold |
| Spool | When it is first shared | The number Klipper's slots hold |
| Preset | When it is added, as Valve Oil UI does already. One with a number from Fluidd gets a UUID in its place. | Nothing |
| Notification service | When it is added, or by the update | Its number, and how its last message went |

An edit of Valve Oil's filament goes by the shipped ID. The library already promises that no release reuses one, so it is as good as a UUID and is the same on printers that have never met.

Numbers made in order were rejected for spools, even with the library's own ID in front. After a backup is put back, the library gives a new spool a number that an earlier one had, and the others would take it for that one.

**Joining.** What looks the same is only a suggestion to the operator. That is the same name, or the same address for a notification service. Joining records that one UUID now means the other, the higher one always giving way, so two printers that join the same pair apart agree. The record is a change like any other and is kept, so a printer that was off, a spool, or a slot that still has the old UUID finds the joined item. Two own filaments with one name can't both be in a printer's library, whose readers go by name, so the one that arrives waits until the operator answers.

Two spools with the same tag UID are joined without asking, because the UID is the physical tag's.

**Tags.** A tag Valve Oil writes in QIDI's layout holds the filament's local ID and name, and that sector of a MIFARE tag has no room left for a UUID. Each filament therefore keeps every pair of ID and name it has had on any printer, and a tag with one of them is that filament. A pair that two filaments have had goes by this printer's own, as now. Tags already written keep working.

### Filaments

Tables are added to `filaments.db` beside `operator`, which keeps its shape, so an earlier release still opens the file. They hold each item's UUID, order, deletion, joins, and earlier IDs and names. A filament from another printer gets a free local ID from the existing `allocate`, so slots keep their meaning without being rewritten.

An item and its order are written in one transaction, and what was fetched from whom is kept in `vo-peers`' own file, so Klipper's check of the database isn't set off by anything but a change.

Changes from others wait in a table while a print runs or is paused, judged with `addons::busy_state`, and while Moonraker doesn't answer. A deletion also waits while a slot has the filament.

### Spools

Tables are added to `spools.db`, empty until spools are shared. `spool.used` stays the use shown, which is every printer's, so a page of spools adds nothing up and the release before shows the right numbers from the same file. This printer's own count only goes up and is kept beside it. The others' counts are kept by spool and printer, and a higher one replaces a lower one, so nothing is counted twice whatever order it comes in. After an earlier `spools.db` is put back, a printer takes its own count from the others when theirs is higher. Used is the sum, and left is the starting weight minus that.

Two joined spools keep the counts apart by printer, and the starting weight is set so that what's left is that of the printer that used it last. The printer and number a spool started with are kept to show and search, not to find it by. Spools in `loose` aren't shared.

A spool's filament has its library ID from `add-spool-library`, which is this printer's own. It is sent as the shipped ID or the filament's UUID, and the printer that gets it saves its own ID for that filament. When that printer doesn't share filaments and lacks the one named, the spool has no ID there and goes by its brand, name, and material.

### Presets

`vo-peers` owns the shared copy, since no Valve Oil service owns Fluidd's list. It compares the list by UUID with what it last wrote when it asks the others, takes differences as this printer's changes, and writes the list back when others changed it. A preset fits when Klipper has each active heater and fan, each target is within the limits both UIs use, and Klipper has the commands its G-code starts lines with. One that doesn't fit stays in the shared copy only, so neither UI nor Fluidd needs to know about it.

### Notification services and alerts

`vo-notify` gives and takes its services with their addresses. What it last sent and whether that worked stays local. Alerts are the events it already finds. While a paired printer shares alerts it follows the printer even without a service, and gives the last events to `vo-peers`, which holds those of the others for the pages that are open. A page shows an alert once, by its number, and only while it still holds.

### Release downloads

After a check, the updater leaves the checksum and feed for `vo-peers`, which tells the others. A printer that hears of a checksum it hasn't seen, on its own feed, starts the existing check through `vo-status`. The check asks GitHub, so a paired printer can only cause a question, never an answer.

Before an update takes the installer lock, it asks `http://127.0.0.1:7140/release/<checksum>`, which `vo-peers` answers with a paired printer's copy, or 404. Waiting for another printer's download and copying it both happen without the lock, so a print can start at any time. One that does ends them, and the update waits for a later check. `run_latest_installer` then takes the lock, makes its usual checks, and tests the copy against GitHub's checksum. Any failure goes on to GitHub within the same run. The copy is given up below 200 KB/s over a minute. The archive that passed the test moves to `~/.cache/valve-oil/release/<checksum>.tar.gz` instead of being deleted, when a paired printer shares downloads. A printing or paused printer answers that it has none, since reading 74 MB would compete with Klipper for storage.

Nobody downloads a release only for the others. The first printer that installs one does, so a group with automatic updates off downloads nothing.

### Versions

The greeting has a number for the messages, and what a printer tells the others of its group has one for each kind of sharing. A kind is shared when both printers know a number in common. Otherwise it stays as it is and Settings names the older printer.

## Risks / Trade-offs

- [Whoever can open one printer controls all of them, and a printer that is taken over can act on the others through an open page] → The pairing question says so, and both printers must accept. It is close to what a network that Moonraker trusts already allows.
- [A printer someone controls can add another of theirs before it is removed, or at a printer that hasn't heard of the removal] → It can't bring itself back, and one it added shows in every printer's menu, where it can be unpaired. More would need each entry signed by whoever accepted it, which such a printer could also do.
- [Nginx checks a WebSocket only when it opens, so one that is open outlasts an unpairing] → The page leaves the printer once the first printer's list no longer has it. A client that isn't Valve Oil UI keeps its connection until it closes it, and the printer's own login still applies to it.
- [Someone with access to both UIs on a shared network can pair other people's printers] → They can already control both. The touchscreen shows the request, and either side can unpair.
- [A paired printer's page passes through one that is printing] → Nginx already runs behind Klipper for the CPU, cameras are stills, and nothing is written. The PR should have a measurement of nginx's CPU on a printing printer with a camera and an upload passing through.
- [Two changes to one item while printers are apart lose one of them] → That is rare and both printers show the same result. Asking each time would interrupt for something the operator can redo.
- [An operator who joins two different filaments by mistake can't take them apart] → The list shows both sets of values, and a filament can be added again.
- [An external spool swapped to another printer without **New spool** is still charged on the first] → `add-spool-library` has the same limit on one printer.
- [A preset's G-code runs on another model] → It only goes to a printer that has its commands, and the filament and preset switches are apart.
- [The first printer is off] → Any other paired printer's address works the same way.
- [Another service takes memory] → The others of its kind measure 2 to 3 MB. Without paired printers it only listens.

## Migration Plan

`add-spool-library` is merged and archived first, as two of its requirements change here. An update adds the service, the routes, and the empty tables, and shares nothing until printers are paired. Going back to an earlier release stops the service. Its databases open there, since only tables were added, and pairing goes on after the next update. Uninstall removes the service and routes and leaves `printer_data/valve_oil/printers.json` for a later install, as notification services are left.
