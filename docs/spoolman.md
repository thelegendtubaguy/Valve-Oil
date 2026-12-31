# Spoolman

[← Back to the README](../README.md)

[Spoolman](https://github.com/Donkie/Spoolman) keeps an inventory of your spools and how much filament is left on each. QIDI's Moonraker can already report filament use to it, but only for one spool at a time. With this project, each QIDI Box slot, and the external spool, can have its own spool, and the spool being charged follows the slot that's loaded.

You don't need Spoolman to see how much filament your spools have used. The printer counts it in its own [spool library](qidi-box.md#the-spool-library) unless you connect Spoolman. [Paired printers](paired-printers.md) can share it. Spoolman is for an inventory with prices and locations, and for printers without Valve Oil.

## Where spools are kept

In Valve Oil UI, open **Settings → Filament and Box** and set **Keep spools**, with the printer idle:

- **On the printer** is the [spool library](qidi-box.md#the-spool-library). It's what a printer without Spoolman uses.
- **Spoolman server** is a Spoolman you run. The rest of this page is about it.

Changing it restarts Moonraker. Each keeps its own spools and its own spool for each slot, so nothing is lost when you change it and change back. Spools aren't copied from one to the other. **On the printer** takes the `[spoolman]` section out of `moonraker.conf`.

## Setting it up

1. Run Spoolman on a computer the printer can reach. Valve Oil UI uses the printer's connection for the inventory. Only links that open Spoolman itself need browser access to it.
2. In Valve Oil UI, open **Settings → Filament and Box**. With the printer idle, set **Keep spools** to **Spoolman server**, enter its address (for example `http://spoolman.local:7912`) and choose **Save and connect**. The printer checks the address before saving and restarts Moonraker. Once it connects, use the Spoolman card on Home to assign your spools. If Moonraker doesn't restart, the address you had is put back.

For `https://`, use the hostname on a certificate the printer trusts. If Spoolman is behind a reverse proxy, include its path prefix if it has one (for example `https://print.example.com/spoolman`). The proxy must also allow WebSocket upgrades to `/api/v1/spool` under that prefix. Otherwise the address can be saved but Spoolman will stay disconnected.

If you use **Fluidd** instead, its card connects directly for live updates. Allow Fluidd's page origin in `SPOOLMAN_CORS_ORIGIN` and make sure your browser can reach Spoolman. This setting isn't needed for Valve Oil UI or for the printer to record filament use.

If you change to a different Spoolman inventory, check the slot assignments before printing. Existing spool IDs are kept.

**Fluidd-only setup:** open **Configuration**, edit `moonraker.conf`, and add:
```ini
[spoolman]
server: http://<spoolman computer's address>:7912
```
Then restart Moonraker from Fluidd's power menu. The **Spoolman** card appears on the dashboard.

## Using FilaMan

[FilaMan](https://www.filaman.app/) works in place of Spoolman through its own **Spoolman API** plugin. Everything on this page then works with FilaMan's spools, including each slot's spool, spool tags, and adding new spools from tags.

1. Run FilaMan on a computer the printer can reach. In FilaMan's plugin catalog, install **Spoolman API**.
2. In Valve Oil, open **Settings → Filament and Box**, set **Keep spools** to **Spoolman server**, and enter FilaMan's address with `/spoolman` at the end, for example `http://filaman.local:8000/spoolman`. Choose **Save and connect**.

Don't install FilaMan's Moonraker component on the printer. It charges filament to one spool per extruder, so it doesn't follow QIDI Box slots. If you already did, delete its `[filaman]` section from `moonraker.conf` before saving the address.

For Valve Oil to show how full a spool is and offer the pencil under [Setting the filament left](#setting-the-filament-left), set the filament's weight in FilaMan, or both the spool's full weight and its empty weight.

Assign spools to slots in Valve Oil, not in FilaMan. To see in FilaMan which slot each spool is in, turn on [slot locations](#seeing-each-spools-slot-in-spoolman).

## Giving each slot its spool

- **In Fluidd:** with a slot loaded, choose **Change spool** on the Spoolman card. The spool becomes that slot's spool, and the console shows, for example, `Spoolman: 1B is spool 12.` With no Box slot loaded, it becomes the external spool's spool.
- **In Valve Oil UI:** the same, with **Change spool** on the Spoolman card on Home. The card also lists each slot's spool, and tapping a slot chooses that slot's spool, loaded or not. With filament in a slot and nothing loaded, there's no **Change spool**, so tap the slot. Click a spool to assign it, or **Unassign spool** to clear the assignment.
- **On the VO screen:** on the Box tab, the spool button at the top right of a slot's card opens Spoolman's spools for that slot. Swipe to see more spools. Tap a spool to assign it to the slot, or tap **Unassign spool** below the list to clear the assignment. On Home, the loaded slot's spool number, or **Choose spool** when it has none, opens the same list.
- **In the console:** `VO_SPOOL_LIBRARY SLOT=<n> SPOOL=<id>` sets any slot's spool without loading it. Slots are numbered from 0, the same as `VO_BOX_MOTION SLOT=`, so 1A is slot 0 and 2A is slot 4. The external spool is slot 16. Spool IDs are shown in Spoolman.

A spool is in one slot at a time. Giving it to a slot takes it off the slot it was in.

Taking a spool out of a Box slot, by ejecting it or pulling it out, clears the slot's spool, so the spool you put in next isn't charged to it. The console says, for example, `Spoolman: 1A is empty, so it no longer has spool 29.` A tagged spool put back brings its spool back. A spool you give an empty slot before putting it in stays, and its tag becomes that spool's if it has none yet. When the loaded slot runs out during a print, it keeps its spool until you put a new spool in, load another slot, or unload it, so the filament still feeding is charged to the spool it came from. The external spool keeps its spool, since the printer can't tell when it's taken off.

Giving a slot its spool in Valve Oil UI or on the VO screen also sets the slot's filament and colors on the Box card from the spool's filament in Spoolman. A multicolor filament with the direction **Longitudinal** there is a [gradient](qidi-box.md#filaments-with-several-colors) here. The slot gets the [filament library](qidi-box.md#the-filament-library)'s filament of the spool's material, and the spool's vendor and name choose between several. When the library has no filament of that material, such as `PLA+` where the library calls it `PLA`, the slot keeps its filament, so [set it](qidi-box.md#setting-a-slots-filament) on the Box card. A slot a print uses keeps its filament until the print ends.

| Command | What it does |
|---|---|
| `VO_SPOOL_LIBRARY` | Lists each slot's spool and the loaded slot. |
| `VO_SPOOL_LIBRARY SLOT=5 SPOOL=12` | Makes spool 12 slot 2B's spool. |
| `VO_SPOOL_LIBRARY SLOT=5 SPOOL=0` | Clears slot 2B's spool. |
| `VO_SPOOL_LIBRARY SPOOL=12` | Makes spool 12 the loaded slot's spool. |
| `VO_SPOOL_LIBRARY RESET=1` | Clears every slot's spool, and which spool each tag belongs to. |

The spools are saved, so they survive restarts and updates.

## Browsing your spools

**Library → Spools** in Valve Oil UI and the **Spools** tab on the VO screen list the spools in Spoolman or FilaMan, with the slot each one is in. Archived spools are left out. Search, sort, or filter them by material, and open one to see its details and [set the filament left](#setting-the-filament-left).

Add, edit, and delete spools in Spoolman or FilaMan. **Open in Spoolman** on a spool in Valve Oil UI takes you to it there. To give a slot a spool, start from the slot, as above.

**Library → Filaments** is still Valve Oil's own [filament library](qidi-box.md#the-filament-library). It has the Box and drying temperatures each slot needs, which Spoolman doesn't keep.

## Seeing each spool's slot in Spoolman

Valve Oil can set the location of each slot's spool in Spoolman or FilaMan to the printer and slot it's in, for example `Garage Q2 · 1A`. It's off by default, since it replaces the location you gave the spool while the spool is in a slot.

Open a slot's spool picker and turn on **Show slots as locations in Spoolman**. On the VO screen, it's under **Spool settings** there. It applies to every slot and the external spool. In the console, `VO_SPOOL_LIBRARY LOCATIONS=1` turns it on and `LOCATIONS=0` turns it off.

- A spool gets its earlier location back when it leaves its slot, or when you turn this off. Turn it off before uninstalling Valve Oil, changing to another Spoolman server, or keeping spools on the printer instead.
- If you change a spool's location yourself while it's in a slot, your change stays.
- The name is the printer's name from **Settings**, or its host name, such as `qidi-plus5`, if you haven't set one. If you have two printers of the same model, give each its own name.

## Setting the filament left

After weighing a spool, you can correct how much filament Spoolman has left on it. Open the slot's spool list as above, in Valve Oil UI or on the VO screen, and tap the pencil on the slot's own spool, or open any spool under [**Spools**](#browsing-your-spools). Enter the grams of filament left, without the empty spool's weight, and choose **Set**. It can't be more than the spool's filament weight in Spoolman. You can set it only on a spool whose filament weight is set in Spoolman.

## Spools with tags

With a USB Box on the [Valve Oil Box firmware](firmware.md#qidi-box-firmware), which the installer puts on every USB Box, a spool's tag brings its Spoolman spool with it. So does the external spool's tag on a [USB tag reader](usb-tag-reader.md). The tag can be QIDI's or any other the Box [reads](qidi-box.md#spool-tags). Each tag has its own serial number, so two spools of the same filament are told apart.

- **By default**, link the tag to its spool in Spoolman, or give the slot its spool in any of the ways above, before putting the spool in or after the Box has read its tag. From then on that tag is that spool's.
- **A tag that has its spool** brings it to whichever slot you insert the spool in, and the console says, for example, `Spoolman: 2A is spool 63, from its tag.` The spool leaves the slot it was in before.
- **A tag linked in Spoolman** brings the spool Spoolman links it to, even when Valve Oil had the tag down as another spool's. This needs Spoolman 0.27 or later. Add the tag to the spool under **Tags** in Spoolman, with the serial number (UID) a phone or reader shows for it.
- **A tag with no spool yet** clears the slot's spool, so the spool that was in the slot isn't charged for the new one. The console says so, and Valve Oil UI's Spoolman card and the VO screen's Box tab list the slot as **New spool**. Tap it to choose its spool, or tap **Without tracking** to print from it without a spool until it reads another tag. Until you do, the slot has no spool and its filament isn't charged.
- **A spool without a tag**, or one whose tag the Box doesn't read, keeps the spool you gave the slot until it's taken out. Give the slot its new spool yourself when you put the new one in.

With Spoolman 0.27 or later, the first confirmed read sends the tag's serial number to the connected Spoolman and puts the reader under **Tag readers**. Slots A and B share one reader, C and D another, and the USB tag reader is the external spool's. A reader test or writing a tag doesn't count. The Box reads a tag when you insert filament, or with **Read RFID** on the touchscreen. Boxes on QIDI's firmware and RS-485 Boxes don't pass on which tag they read, so their slots keep the spool you give them until it's taken out.

### Adding new spools from tags

If you linked a tag only on the printer before turning on automatic creation, it isn't linked in Spoolman yet. Link it there too, or another printer may add the same spool as a new one. Register a new tag on one printer at a time. Spoolman creates the spool and links its tag in separate steps.

1. Open a slot's spool picker. On the VO screen, tap **Spool settings**. Turn on **Auto-create spools from tags**. The printer saves this choice for all slots.
2. Leave **Starting weight** at **Catalog** to use the matching filament's weight in Spoolman. To use a fixed weight instead, enter the filament weight in grams without the empty spool. Enter `0` to go back to the catalog.
3. Read the tag. Valve Oil looks up the spool first. For a new tag with a known filament and weight, it adds any missing brand and filament, creates a spool and links the tag. Without a weight, the slot stays at **New spool**. Choose an existing spool or set a starting weight and read the tag again.

In the console, `VO_SPOOL_LIBRARY AUTO_CREATE=1` turns creation on with the starting weight you set last. `VO_SPOOL_LIBRARY AUTO_CREATE=1 WEIGHT=1000` sets a starting weight of 1000 g, and `WEIGHT=0` goes back to the catalog. `VO_SPOOL_LIBRARY AUTO_CREATE=0` turns creation off and keeps the starting weight. The printer still reports reads and looks up linked spools. Reading a linked spool again keeps its remaining weight. Only the loaded slot's spool becomes active.

A serial number alone isn't enough to create a spool. For example, an older QIDI tag with numeric codes has no filament profile. With registration on, choose an existing spool after the read to link a free tag to it in Spoolman. Valve Oil won't move a tag from another spool or filament. New filaments use the profile's material, the tag's colors, 1.75 mm diameter and an estimated density. Check the density in Spoolman for blends.

If a connection drops while adding a spool, check Spoolman before adding one yourself. Read the tag again to finish a known link. If the printer never received the new spool number, choose the spool in the slot's picker rather than creating a second one.

## How filament use is charged

When the printer records a slot as loaded, that slot's spool becomes Spoolman's active spool. QIDI records the slot as soon as its filament reaches the Box hub, before the extruder draws it in, so the load's purge and everything printed until the next filament change are charged to that spool. Each print's history lists every spool it used.

- **A slot without a spool** makes no spool active, so its filament isn't charged to another slot's spool. Give it a spool to start recording it.
- **With no slot spools set,** the active spool is left alone, and Spoolman works as it does without this project. Clearing the last one, or `RESET=1`, makes no spool active first, so filament stops being charged to the spool that was cleared.
- **A load that fails** before the filament reaches the extruder is still charged for the extruder's draw, about 30 mm, because Spoolman charges whatever the extruder moves.
- **Fluidd's spool prompt at print start** asks for one spool and gives it to whichever slot is loaded at that moment, which may not be the first one the print uses. If you give each slot its spool, turn off **Show spool selection dialog on print start** in Fluidd's Spoolman settings.

Valve Oil also fixes two problems in QIDI's Moonraker. The new spool after a filament change is charged from the start, where QIDI's skipped the length a Box unload pulled back. And Moonraker's connection to Spoolman no longer drops and reconnects.
