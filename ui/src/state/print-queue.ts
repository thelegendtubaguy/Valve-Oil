// The prints waiting for the build plate (Valve Oil's vo_print_queue), which Klipper keeps and starts, and the changes
// both UIs send it. Nothing starts from the queue until the operator says that the plate is clear. The VO screen has the
// same in Rust (`data/print_queue.rs`).
import { useMemo } from 'react'
import { isRecord, num, optionalText, record, records, text } from '../lib/json'
import { UNTIL_DONE_MS } from '../moonraker/client'
import { displayName } from '../lib/format'
import { t } from '../i18n'
import { normalizeQidiColor } from '../qidi/qidi-box'
import type { PrintChoice } from './print-choice'
import { client, usePrinter } from './printer'

export const PRINT_QUEUE_OBJECT = 'vo_print_queue'
/** How many copies of a print the queue holds, as Klipper's MAX_COPIES. */
export const MAX_COPIES = 100

export type QueueProblem = 'file_missing' | 'file_changed' | 'box_on' | 'box_off'
/** What a tool's slot held when the print was queued. */
export type QueuedFilament = { type: string; name: string; vendor: string; color: string | null }

export type QueuedPrint = {
  /** 'last' for the last print. */
  id: string
  file: string
  /** The plate it prints, of a file with several. */
  plate?: number | null
  copies: number
  /** The slot each tool would print from now, null for one still to be chosen. */
  slots: Record<number, number | null>
  filaments: Record<number, QueuedFilament>
  /** The tools whose filament isn't loaded, or that have no slot. */
  missing: number[]
  problem: QueueProblem | null
  mesh: string | null
  polarCooler: boolean | null
}

/** A copy that a paired printer is taking. It doesn't start here, and its place is the entry it comes before. */
export type AwayPrint = { take: string; file: string; plate?: number | null; name: string; place: number }

export type PrintQueue = {
  entries: QueuedPrint[]
  away: AwayPrint[]
  /** The first print that can start now. */
  next: string | null
  /** The print that started last, for printing it again. */
  last: QueuedPrint | null
  /** How far the timelapse being saved is, in percent, or null. */
  saving: number | null
  /** The confirmed print that waits for the timelapse. */
  waiting: { id: string | null; file: string; plate?: number | null } | null
  /** Why a print that waited for the timelapse then didn't start. */
  error: string
  /** The slots a print goes on to by itself when a slot runs out. */
  takesOver: Record<number, number[]>
  /** Changes with every print that starts, so an answer that the plate is clear holds only until the next one. */
  plate: string
}

const PROBLEMS: readonly unknown[] = ['file_missing', 'file_changed', 'box_on', 'box_off']
const byTool = <T>(value: unknown, read: (v: unknown) => T): Record<number, T> => Object.fromEntries(Object.entries(record(value)).map(([tool, v]) => [Number(tool), read(v)]))

/** What each tool's slot held, from a print queued here or on a paired printer. */
export const queuedFilaments = (value: unknown): Record<number, QueuedFilament> =>
  byTool(value, (f) => ({ type: text(record(f).type), name: text(record(f).name), vendor: text(record(f).vendor), color: normalizeQidiColor(record(f).color) }))

function queuedPrint(value: unknown): QueuedPrint | null {
  if (!isRecord(value) || !text(value.id) || !text(value.file)) return null
  return {
    id: text(value.id),
    file: text(value.file),
    plate: num(value.plateindex),
    copies: num(value.copies) ?? 1,
    slots: byTool(value.slots, num),
    filaments: queuedFilaments(value.filaments),
    missing: (Array.isArray(value.missing) ? value.missing : []).map(Number).filter(Number.isInteger),
    problem: PROBLEMS.includes(value.problem) ? (value.problem as QueueProblem) : null,
    mesh: typeof value.mesh_profile === 'string' ? value.mesh_profile : null,
    polarCooler: typeof value.polar_cooler === 'number' ? value.polar_cooler === 1 : null,
  }
}

/** The queue from vo_print_queue's status, or null on a printer without it. */
export function printQueue(status: unknown): PrintQueue | null {
  if (!isRecord(status) || !Array.isArray(status.entries)) return null
  const waiting = status.waiting
  return {
    entries: records(status.entries).map(queuedPrint).filter((e) => e != null),
    away: records(status.away).flatMap((v) => (text(v.take) && text(v.file) ? [{ take: text(v.take), file: text(v.file), plate: num(v.plateindex), name: text(v.name), place: num(v.place) ?? 0 }] : [])),
    next: optionalText(status.next),
    last: queuedPrint(status.last),
    saving: num(status.saving),
    waiting: isRecord(waiting) && text(waiting.file) ? { id: optionalText(waiting.id), file: text(waiting.file), plate: num(waiting.plateindex) } : null,
    error: text(status.error),
    takesOver: byTool(status.takes_over, (list) => (Array.isArray(list) ? list.filter((n): n is number => Number.isInteger(n)) : [])),
    plate: text(status.plate),
  }
}

export function usePrintQueue(): PrintQueue | null {
  const status = usePrinter((s) => s.status[PRINT_QUEUE_OBJECT])
  return useMemo(() => printQueue(status), [status])
}

/** Whether a print can start from where the queue has it now. */
export const canStart = (print: QueuedPrint) => !print.problem && !print.missing.length

/** The question's print, the first in the queue, and the one it can be skipped for, the first that can start. */
export function nextPrints(queue: PrintQueue): { first: QueuedPrint | null; instead: QueuedPrint | null } {
  const first = queue.entries[0] ?? null
  if (!first || canStart(first)) return { first, instead: null }
  return { first, instead: queue.entries.find((e) => e.id === queue.next && canStart(e)) ?? null }
}

/** "Plate 2", for a print of one plate of a file with several. */
export const plateLabel = (plate: number | null | undefined) => (plate == null ? '' : t('queue.plate_number', { n: plate }))

/** A print's name, with its plate: "toy · Plate 2". */
export const printName = ({ file, plate }: { file: string; plate?: number | null }) => [displayName(file), plateLabel(plate)].filter(Boolean).join(' · ')

/** The name of a queued filament, as "Polymaker PETG", or its type. */
export const filamentName = (f: QueuedFilament | undefined) => [f?.vendor, f?.name].filter(Boolean).join(' ') || f?.type || ''

// ---- changes ----

/** What the print dialog chose: each tool's slot, null for one still to be chosen, and the choices that differ. */
export type QueueChoices = { slots: Record<number, number | null>; copies?: number; mesh?: string | null; polarCooler?: boolean | null; plate?: number | null }

/** The dialog's mesh and polar cooler as the queue takes them, only where they differ from the printer's. */
export const queueChoice = (chosen: PrintChoice, defaults: PrintChoice) => ({
  mesh: chosen.mesh !== defaults.mesh ? chosen.mesh : null,
  polarCooler: chosen.polarCooler != null && chosen.polarCooler !== defaults.polarCooler ? chosen.polarCooler : null,
})

const params = ({ slots, copies, mesh, polarCooler, plate }: QueueChoices) => ({
  slots,
  ...(plate == null ? {} : { plateindex: plate }),
  ...(copies == null ? {} : { copies }),
  mesh_profile: mesh ?? null,
  polar_cooler: polarCooler == null ? null : polarCooler ? 1 : 0,
})
const change = (body: Record<string, unknown>) => client.call<{ id: string }>('printer.vo_print_queue.change', body)
// The answer comes once print start has taken the file, which waits for G-code that runs.
const start = (body: Record<string, unknown>) => client.call<{ waiting: boolean }>('printer.vo_print_queue.start', body, UNTIL_DONE_MS)

export const queueCommands = {
  add: (file: string, choices: QueueChoices) => change({ action: 'add', file, ...params(choices) }),
  edit: (id: string, choices: QueueChoices) => change({ action: 'edit', id, ...params(choices) }),
  copies: (id: string, copies: number) => change({ action: 'edit', id, copies }),
  /** `to` is its new place, 0 first. */
  move: (id: string, to: number) => change({ action: 'move', id, to }),
  remove: (id: string) => change({ action: 'remove', id }),
  /** Puts a copy that a paired printer is taking back in its place. */
  takeBack: (take: string) => change({ action: 'give_back', take }),
  /** Copies of the running print, first in the queue. */
  more: (copies: number) => change({ action: 'more', copies }),
  /** The plate is clear: starts a queued print, or 'last' again. Resolves with whether it waits for the timelapse. */
  start: (id: string) => start({ id }),
  /** The plate is clear: starts a file now, and queues its other plates and copies first. With `plate`, only that plate. */
  startFile: (file: string, choices: QueueChoices) => start({ file, ...params(choices) }),
  /** While a confirmed print waits for the timelapse. */
  startWithoutVideo: () => client.call('printer.vo_print_queue.wait', { action: 'skip' }),
  stopWaiting: () => client.call('printer.vo_print_queue.wait', { action: 'cancel' }),
}
