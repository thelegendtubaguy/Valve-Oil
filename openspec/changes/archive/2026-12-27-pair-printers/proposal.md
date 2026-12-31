# Proposal

## Why

Operators with several printers set each one up by hand and keep a browser tab open for each. [Issue #498](https://github.com/thelegendtubaguy/valve-oil/issues/498) asks for other printers in one UI, as Fluidd's list of hosts has. A filament added on one printer reaches another only through **Export** and **Import** on the Filaments page, and a spool moved between printers would lose its count under `add-spool-library`. Each printer also downloads every release from GitHub by itself, 74 MB for 26.12.26.1.

## What Changes

- **Printers find each other.** Valve Oil UI and the VO screen say when another Valve Oil printer is on the network and offer to pair with it. A printer on another network is added by its address.
- **Pairing is accepted on both printers.** Both show the same six digits, and nothing is shared or reachable before the second one accepts. A printer paired with one of a group is paired with all of them.
- **Every paired printer from one address.** Valve Oil UI's top bar gets a printer menu with each printer's name, color, state, and progress. Picking one shows that printer's whole UI, with everything it can do, at the address already open. Any paired printer can be the one to start from.
- **Each printer chooses what it shares.** Settings → Paired printers has a switch each for filaments, spools, temperature presets, notification services, alerts, and update downloads. Two printers share something only while both have it on.
- **Filaments, spools, presets, and notification services stay the same** on the printers that share them, and catch up after a printer was off. Each item has a UUID that says it's the same one everywhere, so names never do. Items that look the same on two printers are only joined when the operator says so. A preset only goes to a printer that can use it.
- **Alerts from every printer** in whichever printer's UI is open.
- **A release is downloaded once.** The first printer to see one tells the others, and they copy it from a printer that has it. Each still gets the release's checksum from GitHub, and installs when its own settings say so.

## Capabilities

### New Capabilities

- `paired-printers`: finding, pairing, and unpairing printers, reaching all of them from one address, and what they share.

### Modified Capabilities

- `qidi-box-heat-and-spools`: paired printers may read and change the spool library, and a shared spool may take more storage. Both requirements come from `add-spool-library`.
- `install-and-update`: a paired printer's word of a new release starts a check, and a verified download is kept for the others.
- `valve-oil-system`: notification addresses go to the paired printers that share them, and alerts follow the printer with no service set up.

## Impact

- **Depends on `add-spool-library`,** which has to be merged and archived first.
- **A new service, `vo-peers`,** in `vo-services`, with its unit and nginx routes. It adds one library, `foca`, for the gossip between printers. `ring`, which is already in the program, does the encryption.
- **`vo-services filaments` and `notify`** give and take shared changes.
- **The updater** asks paired printers for a release before GitHub.
- **Valve Oil UI** works under a path as well as at the root, and keeps each printer's browser data apart.
- **Valve Oil UI and the VO screen** get the pairing questions and the Paired printers settings.

Left out:

- **Print files.** A file is sliced for one model.
- **Anything measured on or tuned for one machine,** such as Z offset, bed mesh, input shaping, motor calibration, and Box motion settings.
- **Controlling another printer from the VO screen.** The touchscreen is for the printer it is on. It takes part in pairing and has the same sharing switches.
- **Fluidd through another printer.** Its links open the other printer's own address.
- **QIDI's firmware packages, and updating a printer that has no internet.** The second needs signed releases, since the checksum comes from GitHub.
- **Network share settings.** Nobody has asked for them to be shared.
