// The prints queued on paired printers of this model, as vo-peers lists them, and this printer's slots for one. Their
// files aren't here yet, so what the page shows of one comes with the list.
import { num, record, records, text } from '../lib/json'
import { matchQidiBoxSlots, normalizeQidiColor, qidiBoxFileTools, qidiBoxSlotsForTool, type QidiBoxFileTools, type QidiBoxSlot, type QidiBoxTool } from '../qidi/qidi-box'
import { boxMetadata } from './file-tools'
import type { FileMeta } from './files'
import type { PairedPrinter } from './peers-model'
import { queuedFilaments, type QueuedFilament } from './print-queue'
import type { PrintSources } from './print-sources'

export type OtherPrint = {
  id: string
  file: string
  plate?: number | null
  copies: number
  /** What each tool's slot held on its printer. */
  filaments: Record<number, QueuedFilament>
  meta: FileMeta
  picture: boolean
}
export type OtherQueue = { printer: PairedPrinter; prints: OtherPrint[] }

/** Reads GET queue: each printer's prints, by its ID. */
export function parseOtherQueues(value: unknown): Record<string, OtherPrint[]> {
  return Object.fromEntries(
    records(record(value).printers).map((printer) => [
      text(printer.id),
      records(printer.prints).flatMap((v) => {
        const file = text(v.file)
        if (!text(v.id) || !file) return []
        return [{ id: text(v.id), file, plate: num(v.plateindex), copies: num(v.copies) ?? 1, filaments: queuedFilaments(v.filaments), meta: { ...record(v.metadata), filename: file }, picture: v.picture === true }]
      }),
    ]),
  )
}

/** The tools a print uses, with the filaments chosen for it on its printer, or the file's own when it has none. */
export function otherTools({ filaments, meta }: OtherPrint): QidiBoxFileTools {
  const file = qidiBoxFileTools(boxMetadata(meta))
  const chosen = Object.keys(filaments).map(Number)
  if (!chosen.length) return file
  const tools = chosen.map((tool) => {
    const own = file.tools.find((x) => x.tool === tool)
    return { tool, type: filaments[tool].type || own?.type || '', color: filaments[tool].color ?? own?.color ?? '' }
  })
  return { tools, named: true }
}

/** The types of filament it uses, each once. */
export const otherTypes = (print: OtherPrint) => [...new Set(otherTools(print).tools.map((x) => x.type).filter(Boolean))]

/** Whether a slot holds the very filament, in its color. */
const sameFilament = (slot: QidiBoxSlot, f: QueuedFilament | undefined) => !!f && (slot.name ?? '') === f.name && (slot.vendor ?? '') === f.vendor && normalizeQidiColor(slot.color) === f.color

/** The slots a tool can print from, those with the same filament and color first. */
export function otherSlots(tool: QidiBoxTool, print: OtherPrint, slots: QidiBoxSlot[]): QidiBoxSlot[] {
  const fits = qidiBoxSlotsForTool(tool, slots)
  const same = fits.filter((s) => sameFilament(s, print.filaments[tool.tool]))
  return [...same, ...fits.filter((s) => !same.includes(s))]
}

/**
 * The slots another printer's print opens with. The very filament in its color comes first, then its type in that color.
 * Another color is the operator's choice, so without either a tool has no slot. A print queued without a Box doesn't say
 * what it had, and is matched as any file.
 */
export function matchOtherSlots(print: OtherPrint, slots: QidiBoxSlot[]): PrintSources {
  const { tools } = otherTools(print)
  if (!Object.keys(print.filaments).length) return matchQidiBoxSlots(tools, slots)
  const sources: PrintSources = Object.fromEntries(tools.map(({ tool }) => [tool, null]))
  const match = (fits: (slot: QidiBoxSlot, tool: number) => boolean) => {
    for (const tool of tools) {
      if (sources[tool.tool] != null) continue
      const taken = Object.values(sources)
      sources[tool.tool] = qidiBoxSlotsForTool(tool, slots).find((s) => !taken.includes(s.index) && fits(s, tool.tool))?.index ?? null
    }
  }
  match((slot, tool) => sameFilament(slot, print.filaments[tool]))
  match((slot, tool) => print.filaments[tool].color != null && normalizeQidiColor(slot.color) === print.filaments[tool].color)
  return sources
}
