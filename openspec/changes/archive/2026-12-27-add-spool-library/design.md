# Design

## Context

See proposal.md for the motivation. What shapes the approach:

- Moonraker's Spoolman component counts extrusion for the active spool, sends it as `PUT /v1/spool/<id>/use`, and keeps unsent use in memory while the server is away. The installer already patches it (`installer/runtime/moonraker_spoolman.py`).
- `vo_spoolman` in Klipper keeps each slot's spool, sets the active one when the loaded slot changes, and handles slots that empty or run out.
- Both UIs read spools through Moonraker's proxy.
- `vo-services filaments` already runs on `127.0.0.1:7135`, owns `printer_data/valve_oil/`, and has SQLite.
- With a component named `spoolman`, Fluidd shows its Spoolman card and by default asks for a spool at every print start.

Three things in today's Spoolman path grow with the number of spools. Both UIs read every spool when the picker opens, the patch lists every spool to look for a tag's `card_uids`, and Klipper keeps every tag's spool in `saved_variables.cfg`, which is rewritten on each save. The library uses none of them.

## Goals / Non-Goals

**Goals:**

- Reuse the counting and the slot rules, which already handle runouts, pauses, restarts, and lost connections.
- Constant work for each tag read, charge, and page, whatever the library holds.

**Non-Goals:**

- A general Spoolman server.
- Paging the picker for Spoolman servers, which is a change of its own.

## Decisions

### Moonraker loads the library as its own component

`vo_spool_library` is a small subclass of the patched `SpoolManager` with the library's address and a `sync_rate` of 60 seconds. `vo_moonraker_fixes` wraps Moonraker's `load_component` and loads it after the last core component, unless `moonraker.conf` has `[spoolman]` or the operator chose Off. A failure is logged and never stops Moonraker. When the Spoolman component's source isn't the reviewed one, the library isn't loaded.

Clients see `vo_spool_library` rather than `spoolman` in Moonraker's component list, so Fluidd stays as it is without a card or a prompt, and both of our UIs know which is in use. The other way, a `[spoolman]` section with the library's address, would edit every operator's `moonraker.conf` and turn both of those on.

### The service answers a small part of Spoolman's API

The library is served under `/spools/api/v1/` by the existing service.

| Call | Used for |
|---|---|
| WebSocket `spool` | Moonraker's connection, and changes for the UIs |
| `PUT spool/<id>/use` | Counting |
| `GET spool/<id>` | The slots' spools, and Moonraker's check of the active one |
| `GET spool?limit=&before=&search=&material=` | One page of earlier spools |
| `GET material` | The page's material filter |
| `PATCH` and `DELETE spool/<id>` | Weights and deletion |
| `POST spool/slot` | Find, start, or change a slot's spool |

Spools have Spoolman's shape, so both UIs' parsing is shared. The filament's library ID is its `external_id`, which both UIs use only for the library's spools, since a Spoolman server puts IDs of its own there. `GET spool` returns 50 rows, never more than 200, and whether there are more. Pages continue from the last row's use time and ID rather than an offset, which would walk every row before it.

Nginx passes `/vo-filaments/` to the same port, so `/spools/` answers only when the request's `Host` is the loopback address and port. The UIs go through Moonraker's proxy and its authorization.

### One call from Klipper for a slot

When the loaded slot has no spool, a tag is read, the operator starts or picks a spool, or a slot's filament changes, `vo_spool_library` calls Moonraker's `vo_spool_library_slot` with the slot, its spool if any, the tag's UID, and the filament's library ID, brand, name, material, and colors. The patch forwards it as `POST spool/slot` and answers `_VO_SPOOL_LIBRARY_TAG`, as for a Spoolman tag. A reading tag only looks for its spool. A spool is started when the slot loads, so a spool that is never used leaves nothing behind.

Klipper asks again on its next check while there is no answer. It keeps only the 17 slots' spools, in a saved variable of its own. The tags are in the library's database alone.

### Klipper knows which place is in use from the method that answers

The library registers `vo_spool_library_slot` and `vo_spool_library_set_active`, and a Spoolman server keeps `spoolman_set_active_spool`. Klipper drops a method when Moonraker disconnects, so the one that's connected says which place is in use, and a number from one can't reach the other. Each place has its own saved variable, so changing between them needs no clearing and no question. Slots that empty lose their spool in both.

### Storage

`printer_data/valve_oil/spools.db` is separate from `filaments.db`, which an install writes and can roll back.

```sql
CREATE TABLE filament (id INTEGER PRIMARY KEY, library TEXT, vendor TEXT, name TEXT, material TEXT, colors BLOB);
CREATE TABLE spool (id INTEGER PRIMARY KEY AUTOINCREMENT, filament INTEGER NOT NULL, start INTEGER,
                    used INTEGER NOT NULL DEFAULT 0, first INTEGER, last INTEGER);
CREATE TABLE tag (uid BLOB PRIMARY KEY, spool INTEGER NOT NULL) WITHOUT ROWID;
CREATE TABLE loose (slot INTEGER PRIMARY KEY, spool INTEGER NOT NULL);
CREATE INDEX filament_text ON filament (vendor, name, material, colors, library);
CREATE INDEX spool_recent ON spool (last);
CREATE INDEX spool_filament ON spool (filament, last);
```

- **Filament.** `library` is the filament library's ID, such as `QFJ00`, or null for a filament that isn't in it. Picking an earlier spool finds its filament by that ID, so one renamed since is still found. The brand, name, and material are for showing and searching, and for finding the filament when there is no ID, as for a Spoolman spool.
- **IDs given out again.** The filament library gives a deleted filament's ID to the next one the operator adds. Deleting a filament therefore first sets `library` to null wherever a spool's filament has that ID, which the same service does. A power cut between the two leaves a filament found by its name. `filament_text` isn't unique, so clearing an ID can't clash with a row that has the same text.
- **Size.** Weights are whole milligrams, times are seconds, and a filament's text is stored once. A trial with a million tagged spools of 5,000 filaments came to 97 MB, 18 MB of it an index on `tag.spool`. Without that index, which this schema leaves out, it is about 79 bytes a spool. A deleted spool's tag row stays, counts as unknown because numbers are never reused, and is overwritten at the tag's next read.
- **Speed.** In the same trial on a Mac, a tag lookup took 0.004 ms, a charge 0.03 ms, and the newest page 0.02 ms. A filtered page takes the newest rows of each matching filament from `spool_filament` and merges them, so its cost follows the number of filaments, not spools. It took 1 ms for a name search and 22 ms for a material with 1,000 filaments. The printers are slower, and the tests check the query plans rather than times.
- **Memory.** SQLite reads the pages it needs, with its default cache of 2 MB. No list of spools is kept in memory.
- **Untagged spools.** `loose` holds each slot's untagged spool with no weight. Starting another in that slot deletes the last one, so at most 17 are ever left over, also when Moonraker missed the spool being taken out. They aren't in the list of earlier spools. A weight or a tag takes the spool out of `loose`.
- **Writes.** Moonraker sends use once a minute and only when there is some. The journal is write-ahead with `synchronous=NORMAL`, so a power cut can lose the latest use but not damage the file.
- **Damage.** The service creates the file only when it doesn't exist. One that can't be read is never replaced.
- **Backups.** The install's backup leaves it out. No install writes it, and the backup holds its members in memory, which a large library would fill.

### Grams from length

The service has one density table for the filament library's material types, with values from OrcaSlicer's QIDI and generic profiles. An unlisted type uses its base type (`PETG-XX` as PETG), then PLA's. There is no density setting, because what's left can be corrected after weighing.

### Weights

What's left is the starting weight minus what's used. Setting only what's left on a spool with no starting weight makes the starting weight that plus the use so far, so a part-used spool needs one number after weighing. The starting weight is offered as 1000 g and isn't saved until the operator does.

### Where it shows

The count follows the brand on a slot's tile and in the slot's details in Valve Oil UI, and on the External spool card. The VO screen has a place for it already. Tapping it opens a spool page with the two weights, **New spool**, **Earlier spools**, and **Delete**. Home's Spoolman card stays for Spoolman servers only. Automatic creation and the new-tag question are for Spoolman and don't show for the library.

### `VO_SPOOL_LIBRARY`

`vo_spoolman`, its status object, and `VO_SPOOLMAN_SLOT` become `vo_spool_library` and `VO_SPOOL_LIBRARY`. The command keeps `SLOT=`, `SPOOL=`, and `RESET=1` and gains `NEW=1`, and later features add parameters or commands under the same name. The old command goes in `renamed_commands.py`, and `TLTG_SPOOLMAN_SLOT` there points to the new one. The saved variables of Spoolman's slots and tags keep their names, so no assignment is lost.

### Choosing where spools are kept

`POST /addons/spoolman/configure` gains `"printer"` and `null` for `server`. Both remove the `[spoolman]` section by the same guarded edit, restart, and restore as a new address. On or off is saved in `printer_data/valve_oil/spool_library.json`, and a missing file means on. `GET` reports the choice as `keeps`.

### A deleted spool

The patch already forwards spool changes. On a deletion it also sends `VO_SPOOL_LIBRARY FORGET=<id>`, which takes the spool off its slot, and for Spoolman off its tags.

## Risks / Trade-offs

- [A tag the Box misses makes a tagged spool count as an untagged one, which is dropped when taken out] → When the tag is read while the spool is still in the slot, the spool takes the tag and keeps its use.
- [A spool with a different tag on each side, as Bambu Lab's have, can be counted as two] → Picking the earlier spool once gives it the second tag too.
- [The external spool's count runs on when the operator swaps it without saying so] → **New spool** is on its card, and only grams used are shown until a weight is entered.
- [Grams are an estimate] → The docs say so and point to entering what's left after weighing.
- [Up to a minute of use is lost if Moonraker restarts or power fails during a print] → That is a gram or two, and it keeps writes to storage low.
- [QIDI changes Moonraker's Spoolman component] → The library isn't loaded until the new source is reviewed, and prints are unaffected.
- [The spec grows from 44 requirements to 48, past the suggested 40] → `check_spec_size.py` only warns. Moving spools and tags to a spec of their own is a change of its own.

## Migration Plan

On update, a printer with a `[spoolman]` section stays on it, and any other starts using the library when Moonraker restarts, as host changes already make it do. Going back to an earlier release stops the counting and leaves the file. Uninstall removes the component with Valve Oil's other Moonraker files and leaves the library for a later install.
