// What vo-peers says about the printers paired with one (vo-services peers at /vo-peers/api/v1/). The menu reads it from
// the first printer whatever its release, so a field that's missing or unknown is read as absent, never as an error.
import { isRecord, num, oneOf, optionalText, record, records, strings, text } from '../lib/json'
import { normalizeHex } from '../lib/identity'

/** What paired printers can share, in the order the switches show. */
export const SHARE_KINDS = ['filaments', 'spools', 'presets', 'notifications', 'alerts', 'downloads', 'queue'] as const
export type ShareKind = (typeof SHARE_KINDS)[number]
/** The kinds with items that can look the same on two printers. A spool's tag says which one it is. */
export const QUESTION_KINDS = ['filaments', 'presets', 'notifications'] as const
export type QuestionKind = (typeof QUESTION_KINDS)[number]

const STATES = ['idle', 'printing', 'paused', 'klipper'] as const
type Doing = {
  /** `klipper` when Klipper isn't ready, and null when it isn't known. */
  state: (typeof STATES)[number] | null
  /** 0 to 1 while a print runs or is paused. */
  progress: number | null
  color: string | null
}
export type Named = { id: string; name: string; model: string; address: string }
export type PairedPrinter = Named & Doing & {
  online: boolean
  /** What isn't shared until the printer with the ID `printer` is updated. */
  updateNeeded: { kinds: string[]; printer: string } | null
  /** How many prints wait there that this printer could take, or null for one of another model. `rev` changes with them. */
  queue: { count: number; rev: string } | null
}
export type FoundPrinter = Named & { offer: boolean }
export const ENDED = ['declined', 'timeout', 'restarted', 'unreachable', 'changed', 'unpaired'] as const

const TAKE_STAGES = ['asking', 'copying', 'starting', 'failed'] as const
const TAKE_REASONS = ['taken', 'taken_back', 'away', 'changed', 'full', 'busy', 'stopped', 'refused'] as const
/** Another printer's queued print on its way here, until it has started, or why it didn't. */
export type Take = {
  /** The name of the printer it comes from. */
  name: string
  file: string
  stage: (typeof TAKE_STAGES)[number]
  /** 0 to 1 while the file is copied. */
  progress: number
  reason: (typeof TAKE_REASONS)[number] | null
  /** Klipper's own words, when it refused the start. */
  message: string
}

export type Peers = Doing & {
  id: string
  name: string
  model: string
  /** The switches this printer has. Spools kept elsewhere have none. */
  share: Partial<Record<ShareKind, boolean>>
  printers: PairedPrinter[]
  /** The answer had a list of printers. Without one, an empty `printers` doesn't mean that none is paired. */
  listed: boolean
  found: FoundPrinter[]
  /** `digits` is empty until both printers have what they're worked out from, and so is `share`, what both have on. */
  pairing: { side: 'asking' | 'asked'; printer: Named; group: string[]; digits: string; share: ShareKind[] } | null
  ended: { reason: (typeof ENDED)[number] | null; printer: string } | null
  /** How many items look the same, by kind. */
  questions: Partial<Record<QuestionKind, number>>
  notShared: { kind: string; name: string; reason: string }[]
  take: Take | null
  /** Changes with the print statistics of the group, or null for a release without them and the Printers page. */
  stats: string | null
}

const MODELS: Record<string, string> = { max4: 'Max 4', plus5: 'Plus 5', smart5: 'Smart 5', q2: 'Q2', q2c: 'Q2C' }
const modelName = (value: unknown) => MODELS[text(value)] ?? text(value)

const doing = (value: Record<string, unknown>): Doing => ({ state: oneOf(STATES, value.state), progress: num(value.progress), color: normalizeHex(value.color) })

function named(value: unknown): Named | null {
  const v = record(value)
  if (!optionalText(v.id)) return null
  const model = modelName(v.model)
  return { id: text(v.id), name: text(v.name).trim() || model || text(v.address), model, address: text(v.address) }
}

function parseTake(value: unknown): Take | null {
  const v = record(value)
  const stage = oneOf(TAKE_STAGES, v.stage)
  return stage && { name: text(v.name), file: text(v.file), stage, progress: num(v.progress) ?? 0, reason: oneOf(TAKE_REASONS, v.reason), message: text(v.message) }
}

const each = <T>(value: unknown, read: (v: Record<string, unknown>) => T | null): T[] => records(value).flatMap((v) => read(v) ?? [])

/** Reads GET state, or null when it isn't one. */
export function parsePeers(value: unknown): Peers | null {
  if (!isRecord(value)) return null
  const self = named(value)
  if (!self) return null
  const share = record(value.share)
  const questions = record(value.questions)
  const pairing = record(value.pairing)
  const side = oneOf(['asking', 'asked'], pairing.side)
  const other = named(pairing.printer)
  return {
    id: self.id,
    name: self.name,
    model: self.model,
    ...doing(value),
    share: Object.fromEntries(SHARE_KINDS.filter((kind) => typeof share[kind] === 'boolean').map((kind) => [kind, share[kind]])),
    listed: Array.isArray(value.printers),
    printers: each(value.printers, (v) => {
      const printer = named(v)
      const needed = record(v.update_needed)
      return (
        printer && {
          ...printer,
          ...doing(v),
          online: v.online === true,
          updateNeeded: strings(needed.kinds).length ? { kinds: strings(needed.kinds), printer: text(needed.printer) } : null,
          queue: isRecord(v.queue) ? { count: num(v.queue.count) ?? 0, rev: text(v.queue.rev) } : null,
        }
      )
    }),
    found: each(value.found, (v) => {
      const printer = named(v)
      return printer && { ...printer, offer: v.offer === true }
    }),
    pairing: side && other ? { side, printer: other, group: strings(pairing.group), digits: text(pairing.digits), share: SHARE_KINDS.filter((kind) => strings(pairing.share).includes(kind)) } : null,
    ended: isRecord(value.ended) ? { reason: oneOf(ENDED, value.ended.reason), printer: text(value.ended.printer) } : null,
    questions: Object.fromEntries(QUESTION_KINDS.flatMap((kind) => ((num(questions[kind]) ?? 0) > 0 ? [[kind, questions[kind]]] : []))),
    notShared: each(value.not_shared, (v) => ({ kind: text(v.kind), name: text(v.name), reason: text(v.reason) })),
    take: parseTake(value.take),
    stats: optionalText(value.stats),
  }
}

/** The six digits as both printers show them. */
export const digitsText = (digits: string) => digits.replace(/^(\d{3})(\d{3})$/, '$1 $2')

/** Everyone who'd be in one group after pairing, this printer and its group first. */
export const wholeGroup = (peers: Peers, pairing: NonNullable<Peers['pairing']>) => [...new Set([peers.name, ...peers.printers.map((p) => p.name), pairing.printer.name, ...pairing.group])]

export const questionCount = (peers: Peers | null) => Object.values(peers?.questions ?? {}).reduce((sum, n) => sum + n, 0)

// ---- alerts ----

const EVENTS = ['finished', 'failed', 'paused', 'klipper'] as const
/** Something that happened on another printer, for as long as it still holds. */
export type PrinterAlert = { id: string; printer: string; name: string; event: (typeof EVENTS)[number]; message: string }

/** An `alert` message, with whether it still holds, or null. */
export function parseAlert(value: unknown): { alert: PrinterAlert; active: boolean } | null {
  const v = record(value)
  const event = oneOf(EVENTS, v.event)
  if (!event || !optionalText(v.id) || !optionalText(v.printer)) return null
  return { alert: { id: text(v.id), printer: text(v.printer), name: text(v.name), event, message: text(v.message) }, active: v.active !== false }
}

// ---- items that look the same ----

/** An item both printers have under one name. `mine` is this printer's and `theirs` the one of the printer `printer`. Without `join` the two can't become one. */
export type Question = { id: string; mine: Record<string, unknown>; theirs: Record<string, unknown>; same: boolean; join: boolean; printer: string }
export type Answer = { id: string; join: 'mine' | 'theirs' } | { id: string; keep: true; name?: string }

export const parseQuestions = (value: unknown): Question[] =>
  each(record(value).questions, (v) => (optionalText(v.id) && isRecord(v.mine) && isRecord(v.theirs) ? { id: text(v.id), mine: v.mine, theirs: v.theirs, same: v.same === true, join: v.join !== false, printer: text(v.printer) } : null))

/** Two edits of one of Valve Oil's filaments can't both be kept. */
export const canKeepBoth = (q: Question) => !q.join || !q.id.startsWith('shipped:')
