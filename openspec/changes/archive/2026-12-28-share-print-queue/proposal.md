# Proposal

## Why

An operator with two Max 4s has prints queued on one that is still busy while the other stands free. To use the free one, they have to find the file again, upload it there, choose its slots, and remove it from the first queue. Both printers take the same file, and paired printers already reach each other.

## What Changes

- **A free printer shows what is queued on paired printers of the same model,** in both UIs, with each print's filaments and time.
- **Print here** brings one over. The operator picks this printer's slots and confirms its plate, the file is copied, and the print starts here. One copy leaves the other printer's queue.
- **Home says so too** when the free printer's own queue is empty.
- **A print that fails here stays here.** It isn't put back in the first queue, and this printer can run it again.
- **A print is never made twice by mistake.** The other printer sets the copy aside before anything is sent, and its own queue goes on to the next one.
- **The VO screen gets a History tab** beside the queue, with past prints, their details, and Print again, as Valve Oil UI has.
- **A Print queue switch** in Settings → Paired printers, as for everything else that's shared.

Left out:

- **Other models.** A file is sliced for one model.
- **Sending a print to another printer, or choosing one automatically.** The operator is at the free printer, where the plate and spools are.
- **One queue for all printers.** Each queue stays its printer's own, so a printer that is off takes nothing with it but its own prints.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `paired-printers`: a new switch, and new requirements for showing and taking over queued prints.
- `valve-oil-screen`: a new requirement for past prints on the touchscreen.

## Impact

- `vo-services peers`: the queue of each paired printer, setting a copy aside, and the file.
- `vo_print_queue`: copies set aside for another printer.
- Valve Oil UI's Queue tab and print dialog, the VO screen's queue page and print options, and the Paired printers settings in both.
- `docs/paired-printers.md` and `CHANGELOG.md`.
