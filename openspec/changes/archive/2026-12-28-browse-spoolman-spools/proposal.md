# Proposal

## Why

The maintainer asked for the library to browse the operator's own Spoolman spools when Spoolman or FilaMan is set up. Today connecting either one takes the Spools page away in Valve Oil UI and on the VO screen. Library then has only Valve Oil's filament list, and Spoolman's spools show only while choosing a slot's spool.

## What Changes

- **The Spools page lists Spoolman's spools** in both UIs while a Spoolman server keeps them, with the search, sort, and material filter of the list to choose a slot's spool from, and the slot each spool is in.
- **Opening a spool** shows its details and sets the filament left on it. Valve Oil UI links to the spool in Spoolman.
- **The Filaments page** counts Spoolman's spools in its colors and in the filaments the operator has a spool of.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `qidi-box-heat-and-spools`: the Spools page is there with a Spoolman server too, and sets the filament left on any of its spools.
- `valve-oil-ui`: a Spoolman server's spools give the Filaments page colors.

## Impact

- **Valve Oil UI:** the Library page, the Spoolman list shared with Spool selection, and the Filaments page.
- **VO screen:** the Spools tab and a page for a Spoolman spool.
- Moonraker, Klipper, and the services don't change. FilaMan answers the same calls.

Left out:

- **Replacing the filament library.** A slot needs one of its filaments for the Box heating limit and drying settings, which Spoolman doesn't keep.
- **Adding, editing, and deleting Spoolman's spools.** Spoolman has pages for it.
- **Paging Spoolman's list.** Both UIs already read it whole to choose a slot's spool.
