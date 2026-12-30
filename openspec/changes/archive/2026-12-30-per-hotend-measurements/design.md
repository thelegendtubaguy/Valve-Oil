# Design

## Context

`vo_pressure_curve` saves curves in `vo_pressure_curves`, max flows in `vo_max_flows`, and failures in `vo_unmeasured_filaments`, each a dict by filament ID. The printers have nothing that reports the fitted hotend. A sliced file has `nozzle_diameter`, which Moonraker's metadata gives both UIs. Its `nozzle_type` is whatever the slicer's printer profile says, which operators don't change, so it's no use for telling hotends apart.

## Goals / Non-Goals

**Goals:** one choice after a swap brings back every filament's results for that hotend, and nothing measured already is lost.

**Non-Goals:** detecting a swap, and anything a wrong choice would need during a print.

## Decisions

- **One chosen hotend for the printer, not a choice per filament or per print.** A swap changes the hotend for everything at once. A choice per print would have to be made every time.
- **Results stay in the three saved variables, keyed `<filament>@<hotend>`, and by the filament's ID alone for bimetal 0.4 mm.** Results saved already need no migration, and an older Valve Oil still reads them. A filament's ID in the library never has an `@`. The alternative, a dict per hotend, would change the shape of three variables and need a migration.
- **Built-in hotends live in the module, and `vo_hotends` holds only the operator's.** A later release can add one QIDI starts to sell. An operator's hotend gets an ID of its own (`own1`), since its name can be anything.
- **The status names each result's filament (`key`) and `hotend`, and commands take `FILAMENT` and `HOTEND`.** Without `HOTEND` they act on the chosen one, so commands from before keep working.
- **Every printer has the same list.** QIDI sells no tungsten carbide hotend for the Smart 5 so far, but a list that differs by printer would differ for no reason in the hardware.
- **The chosen hotend can change during a print.** The curve and the limit change over as they do for an edit, between two commands. A measurement holds the G-code queue, so the choice can't change under it.
- **The chosen hotend can't be removed.** Falling back to another one by itself would use its results without the operator asking.
- **The nozzle size notice is in the UIs only.** It informs and never holds a print up, which the maintainer decided.

## Risks / Trade-offs

- An operator forgets to change the hotend, and prints use the wrong results → the print options say so when the nozzle sizes differ. Two hotends of one size can't be told apart.
- The saved variables grow with each hotend → one filament's results are about 1 KB, and the operator's hotends are limited in number.
