// Oiling the X and Y rods and greasing the Z screws (Valve Oil's vo_lubricate), between prints. VO_LUBRICATE gets the
// printer ready for a job and then makes its moves, one for each command, and vo_lubricate reports the job, the move
// that runs and the one that comes next, what each has covered, and when each was last done and is due. The VO screen
// (rust/crates/vo-screen/src/data/lubricate.rs) reads the same. Nothing here touches Moonraker or the browser.
import type { PrinterState } from './printer'
import { bedDry } from './bed-dry'
import { num, pair, record } from '../lib/json'

export const LUBRICATE_OBJECT = 'vo_lubricate'
/** Klipper's webhook vo_lubricate/stop, which ends the running move. The move holds Klipper's G-code lock. */
export const LUBRICATE_STOP_METHOD = 'printer.vo_lubricate.stop'

export const LUBRICATE_JOBS = ['rods', 'screws'] as const
export type LubricateJob = (typeof LUBRICATE_JOBS)[number]
export type LubricateMove = 'ready' | 'spread' | 'down' | 'up'
/** What the printer takes for each job's reminder, in days, but for 0, never. */
export const REMINDERS = { rods: [14, 28, 60], screws: [30, 60, 90] } as const

type Range = [low: number, high: number]
export type JobRecord = { done: number | null; days: number; due: boolean; undo: boolean }
export type Lubricate = {
  /** The job a move runs for, or the printer is ready for. */
  job: LubricateJob | null
  moving: LubricateMove | null
  stopping: boolean
  /** The move that comes next once the printer is ready. */
  next: LubricateMove | null
  covered: { x: Range | null; y: Range | null; z: Range | null }
  rods: JobRecord
  screws: JobRecord
}

const jobRecord = (v: unknown): JobRecord => {
  const job = record(v)
  return { done: num(job.done), days: num(job.days) ?? 0, due: job.due === true, undo: job.undo === true }
}

/** vo_lubricate's status, or null on a printer without it. */
export function lubricate(status: PrinterState['status']): Lubricate | null {
  const s = status[LUBRICATE_OBJECT]
  if (!s) return null
  const covered = record(s.covered)
  return {
    job: LUBRICATE_JOBS.find((job) => job === s.job) ?? null,
    moving: (s.moving as LubricateMove | null) ?? null,
    stopping: s.stopping === true,
    next: (s.next as LubricateMove | null) ?? null,
    covered: { x: pair(covered.x), y: pair(covered.y), z: pair(covered.z) },
    rods: jobRecord(s.rods),
    screws: jobRecord(s.screws),
  }
}

/** Whether the jobs are offered: between prints, and not while filament dries on the bed. */
export function lubricateOffered(s: Pick<PrinterState, 'status'>) {
  const print = s.status.print_stats?.state
  return !!s.status[LUBRICATE_OBJECT] && print !== 'printing' && print !== 'paused' && !bedDry(s.status)
}

/** The job Home reminds of, the rods first. */
export const dueJob = (l: Lubricate) => LUBRICATE_JOBS.find((job) => l[job].due) ?? null

/** The move a job offers now, getting ready unless the printer is ready for it. */
export const nextMove = (l: Lubricate, job: LubricateJob): LubricateMove => (l.job === job && l.next) || 'ready'

export const lubricateCommand = (job: LubricateJob, move: LubricateMove) => `VO_LUBRICATE JOB=${job}${move === 'ready' ? '' : ` MOVE=${move}`}`
export const recordCommand = (job: LubricateJob, change?: 'UNDO=1' | 'SKIP=1' | `EVERY=${number}`) => `VO_LUBRICATE_RECORD JOB=${job}${change ? ` ${change}` : ''}`

/** How long ago a job was done: today, in days up to two weeks, then in weeks. */
export function lubricateAge(done: number, now: number): { unit: 'today' | 'days' | 'weeks'; count: number } {
  const days = Math.max(0, Math.floor((now - done) / 86400))
  if (days < 1) return { unit: 'today', count: 0 }
  return days < 14 ? { unit: 'days', count: days } : { unit: 'weeks', count: Math.round(days / 7) }
}

/** The temperature above which a job warns of a hot nozzle or bed, °C. */
export const HOT = 50
