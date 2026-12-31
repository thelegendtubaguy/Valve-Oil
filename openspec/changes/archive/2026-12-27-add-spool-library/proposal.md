# Proposal

## Why

[Issue #859](https://github.com/thelegendtubaguy/valve-oil/issues/859) asks to take a partly used spool out of the QIDI Box, put it back months later in any slot, and see how many grams are left, without running a Spoolman server. Valve Oil can't do that today, because only a Spoolman server on another computer keeps spools and counts what's used from them.

The issue suggests writing the weight to the spool's tag. Many tags can't take it, since Valve Oil never writes a tag holding another brand's data and some are locked. A tag can also be written only while it passes the reader, so a spool pulled out after a print would keep an old weight. A list on the printer needs only the tag's serial number, so it works with every tag Valve Oil reads.

## What Changes

- **A spool library on the printer, on by default.** The printer counts the filament used from each spool, with nothing to set up. A tagged spool brings its count back in any slot. It counts for the external spool too, with or without a Box.
- **It stays out of the way.** A slot shows what's used from its spool, such as `85 g used`, on the QIDI Box card that's already there, or `915 g left` once the operator has entered a weight. There is no new card, question, or console message, and nothing changes in Fluidd or `moonraker.conf`.
- **Weights, new spools, and earlier spools from the slot.** Tapping a slot's count in Valve Oil UI or on the VO screen sets the starting weight and what's left, starts a new spool, picks an earlier one, or deletes one.
- **Built for any number of spools.** Space per spool is small, and reading a tag, counting use, and opening the list don't slow down as spools are added, up to millions.
- **Spoolman stays a choice.** Printers already connected to a Spoolman server stay on it. Settings → Add-ons chooses **On this printer**, **Spoolman server**, or **Off**. The library and Spoolman each remember their own slots, so changing between them loses nothing.
- **`VO_SPOOL_LIBRARY`.** The command, Klipper's status, and the console messages take this name, with room for later features. `VO_SPOOLMAN_SLOT` keeps working.
- **A deleted spool leaves its slot and tag.** Today a slot keeps the number of a spool deleted in Spoolman, and its tag brings that number back. This is fixed for Spoolman too.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `qidi-box-heat-and-spools`: adds the spool library, what the slots show, the operator's changes to it, and its size and speed. Configuring Spoolman becomes the choice of where spools are kept. Slot spools handle a deleted spool and take the new command name.

## Impact

- **`vo-services filaments`:** keeps the library beside the filament library and serves it to Moonraker. No new service, port, or dependency.
- **`vo-services addons`:** saves the choice, including **Off**.
- **Moonraker:** Valve Oil's module in Moonraker loads the library as a component of its own, built on Moonraker's Spoolman component, which keeps doing the counting.
- **Klipper:** `vo_spoolman` becomes `vo_spool_library`.
- **Valve Oil UI and the VO screen:** the Box and External spool cards, the settings card, and a spool page for the library.

Left out:

- **Writing the weight to the tag,** for the reasons above. Spoolman is the way to share spools between printers.
- **Presets for OrcaSlicer** ([issue #860](https://github.com/thelegendtubaguy/valve-oil/issues/860)). The maintainer isn't pursuing it.
- **Copying spools between the library and a Spoolman server.** Nobody has asked for it.
- **Locations, prices, lot numbers, and notes.** Spoolman has them for operators who want an inventory.
- **Fluidd.** Spools in the library are shown in Valve Oil UI and on the VO screen.
