// Whether the spools are enough for the queued prints, from what the page knows: each slot's spool, each file's weight,
// the running print's progress, and the slots that take over at a runout. The rule itself is in spool-needs.ts.
import { useMemo } from 'react'
import { useSlotGrams } from '../components/spoolman/slot-left'
import { QIDI_BOX_EXTERNAL_SLOT, qidiBoxFileTools, qidiBoxSlotLabel } from '../qidi/qidi-box'
import { t } from '../i18n'
import { listAnd } from './box-model'
import { useBox, type BoxState } from './box'
import { boxMetadata } from './file-tools'
import { useFilesMeta, useGcodesFile, type FileMeta } from './files'
import { metaOfPlate } from './plates'
import { isActive, jobProgress, useJob } from './job'
import { filamentName, type PrintQueue, type QueuedPrint } from './print-queue'
import { gramsBySlot, spoolNeeds, type Need, type NeedResult, type SlotNeed } from './spool-needs'

/** A print being set up: where its copies go in the queue, first (after the running print), last, or in an entry's place. */
export type DraftPrint = { meta: FileMeta | null | undefined; slots: Record<number, number | null>; copies: number; at: 'first' | 'last' | { entry: string } }

export type QueueNeeds = {
  entries: Record<string, NeedResult>
  /** For the draft given, else null. */
  draft: NeedResult | null
  /** For the running print. Null when several slots feed it, as how much of each is still to come isn't known. */
  running: NeedResult | null
}

const NOTHING: PrintQueue['entries'] = []

/** The slots a print takes its filament from. One queued without any prints from the external spool. */
function sourcesOf(meta: FileMeta | null | undefined, slots: Record<number, number | null>) {
  if (!meta || Object.keys(slots).length) return slots
  return Object.fromEntries(qidiBoxFileTools(boxMetadata(meta)).tools.map(({ tool }) => [tool, QIDI_BOX_EXTERNAL_SLOT]))
}

export function useQueueNeeds(queue: PrintQueue | null, draft?: DraftPrint | null): QueueNeeds {
  const left = useSlotGrams()
  const box = useBox()
  const job = useJob()
  const running = useGcodesFile(isActive(job.state) ? job.filename : null)
  const entries = queue?.entries ?? NOTHING
  const metas = useFilesMeta(useMemo(() => [...entries.map((e) => e.file), ...(running ? [running] : [])], [entries, running]))
  // By whole percents, so a print's status doesn't work it out again every second.
  const progress = Math.floor(jobProgress(job) * 100) / 100
  const { toolMap, enabled, boxCount } = box
  return useMemo(() => {
    const needs: Need[] = []
    const meta = running ? metaOfPlate(metas[running], job.plate) : null
    if (running) {
      // From the slots its tools have now, which a runout changes.
      const tools = meta ? qidiBoxFileTools(boxMetadata(meta)).tools.map((x) => x.tool) : []
      const onBox = enabled && boxCount > 0
      const grams = gramsBySlot(meta, Object.fromEntries(tools.map((tool) => [tool, onBox ? (toolMap[tool] ?? null) : QIDI_BOX_EXTERNAL_SLOT])))
      needs.push({ copies: 1, grams: Object.fromEntries(Object.entries(grams).map(([slot, g]) => [slot, g == null ? null : g * (1 - progress)])) })
    }
    const mine: Need | null = draft ? { copies: draft.copies, grams: gramsBySlot(draft.meta, sourcesOf(draft.meta, draft.slots)) } : null
    const places: (string | null)[] = []
    if (mine && draft?.at === 'first') places.push(null)
    for (const e of entries) places.push(mine && typeof draft?.at === 'object' && draft.at.entry === e.id ? null : e.id)
    if (mine && draft?.at === 'last') places.push(null)
    const byId = new Map(entries.map((e) => [e.id, e]))
    for (const id of places) {
      const e = id == null ? null : byId.get(id)!
      needs.push(e ? { copies: e.copies, grams: gramsBySlot(metaOfPlate(metas[e.file], e.plate), sourcesOf(metaOfPlate(metas[e.file], e.plate), e.slots)) } : mine!)
    }
    const results = spoolNeeds({ left, takesOver: queue?.takesOver ?? {} }, needs)
    const now = running ? results.shift()! : null
    const out: QueueNeeds = { entries: {}, draft: null, running: now && Object.keys(needs[0].grams).length === 1 ? now : null }
    places.forEach((id, i) => (id == null ? (out.draft = results[i]) : (out.entries[id] = results[i])))
    return out
  }, [left, metas, running, job.plate, enabled, boxCount, toolMap, progress, entries, draft, queue?.takesOver])
}

const grams = (n: number) => Math.round(n)
/** "1C", or "1C and its backup 1D". */
const spoolNames = ({ spools: [slot, ...backups] }: SlotNeed) =>
  backups.length ? t('queue.short.spools', { count: backups.length, slot: qidiBoxSlotLabel(slot), backups: listAnd(backups.map(qidiBoxSlotLabel)) }) : qidiBoxSlotLabel(slot)

/** The warning for a print's short spools. `more` is for copies added to the running print. */
export function shortText(need: SlotNeed, copies: number, more = false): string {
  const names = { spools: spoolNames(need), count: need.spools.length }
  const all = { ...names, copies, need: grams(need.need), enough: need.enough }
  const after = grams(Math.max(0, need.left - need.ahead))
  if (more) return t('queue.short.more', { ...all, left: after })
  if (copies > 1) return grams(need.ahead) ? t('queue.short.copies_after', { ...all, left: after }) : t('queue.short.copies', { ...all, left: grams(need.left) })
  if (grams(need.ahead)) return t('queue.short.ahead', { ...names, left: grams(need.left), need: grams(need.ahead + need.need) })
  return t('queue.short.print', { spools: names.spools, left: grams(need.left), need: grams(need.need) })
}

/** Why a tool's filament isn't there: "1C is empty. Needs Polymaker PETG." */
export function missingText(entry: QueuedPrint, tool: number, box: Pick<BoxState, 'slots'>): string {
  const index = entry.slots[tool]
  if (index == null) return t('queue.missing.no_slot', { tool: `T${tool}` })
  const slot = qidiBoxSlotLabel(index)
  const filament = filamentName(entry.filaments[tool])
  const held = box.slots.find((s) => s.index === index)
  if (!held?.present) return t('queue.missing.empty', { slot, filament })
  const has = [held.vendor, held.name].filter(Boolean).join(' ') || held.type
  return has && filament ? t('queue.missing.other', { slot, has, filament }) : t('queue.missing.unknown', { slot })
}
