## Context

Settings grew a section for each feature. Its Printer section held every saved setting in eight cards, so the Box's fans, quiet hours, and the bed mesh shared one page while the network share and the password each had their own.

## Goals

An operator finds a setting from what it is for, without knowing its name, and sees each fact and setting once.

## Decisions

- Pages are named for things an operator thinks of, such as Filament and Box, and not for where a setting is stored. Each setting's group says which page and card it is on, and search reads the same groups, so the two can't disagree.
- The list is sorted by name in the language shown, so nobody has to learn an order. General is first, as the page Settings opens on.
- Add-ons keep their own page. Someone looking for remote access wouldn't look under Network.
- Spools always have a place. Moonraker loads the library whenever it has no Spoolman server and no longer reads a saved Off, so the update needs no migration and nothing is left to go wrong between the two.
- The VO screen keeps one Printer tab, since six tabs fill its top bar. Headings with Valve Oil UI's page names, in one order for every language, connect the two.

## Risks / Trade-offs

Operators who know the old places have to learn the new ones. Old addresses still open the right page, and search finds every setting.
