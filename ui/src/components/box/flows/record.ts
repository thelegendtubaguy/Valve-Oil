// A Box flow's record, as box_flow_record.py makes it and vo-services filaments keeps it, read from the printer or from
// a file someone sent.
import { isRecord, num, optionalText, record, records } from '../../../lib/json'

export type FlowKind = 'load' | 'unload' | 'eject' | 'change' | 'start' | 'hub'
export type FlowResult = 'done' | 'recovered' | 'failed' | 'stopped' | 'klipper_stopped'
export const FLOW_KINDS: readonly FlowKind[] = ['load', 'unload', 'eject', 'change', 'start', 'hub']
export const FLOW_RESULTS: readonly FlowResult[] = ['done', 'recovered', 'failed', 'stopped', 'klipper_stopped']

export type FlowError = { code: string | null; message: string; step: string | null }
export type FlowFilament = { name: string | null; color: string | null }
export type FlowStep = { name: string; t: number; d: number }
/** `moved` is in mm, positive toward the toolhead, and `hit` says whether the sensor the move ends on changed. */
export type FlowMove = { by: 'slot' | 'extruder' | 'both'; slot: number | null; t: number; d: number; moved: number; asked: number | null; speed: number | null; sensor: string | null; hit: boolean }
export type FlowSensor = { name: string; t: number; on: boolean; slot: number | null }
export type FlowMark = { name: string; t: number; [more: string]: unknown }

/** One flow. Every time is in seconds from its start, but `start`, which is seconds since 1970. */
export type FlowRecord = {
  id: string
  kind: FlowKind
  slot: number | null
  from: number | null
  filaments: Record<number, FlowFilament>
  print: string | null
  start: number
  duration: number
  result: FlowResult
  error: FlowError | null
  lengths: Record<string, number>
  steps: FlowStep[]
  moves: FlowMove[]
  sensors: FlowSensor[]
  marks: FlowMark[]
}

/** The newest shape of a record this page can play. */
const VERSION = 1

export function flowError(value: unknown): FlowError | null {
  if (!isRecord(value)) return null
  return { code: optionalText(value.code), message: optionalText(value.message) ?? '', step: optionalText(value.step) }
}

/** The record in `value`, or why it can't be played: it isn't one, or a newer release made it. */
export function parseFlow(value: unknown): FlowRecord | 'not_a_flow' | 'newer' {
  if (!isRecord(value)) return 'not_a_flow'
  const { v, id, kind, result } = value
  const lists = [value.steps, value.moves, value.sensors, value.marks]
  if (typeof v !== 'number' || typeof id !== 'string' || !lists.every(Array.isArray)) return 'not_a_flow'
  if (v > VERSION) return 'newer'
  const [start, duration] = [num(value.start), num(value.duration)]
  const known = FLOW_KINDS.find((k) => k === kind)
  const ended = FLOW_RESULTS.find((r) => r === result)
  if (start == null || duration == null || duration < 0 || !known || !ended) return 'not_a_flow'
  const timed = (list: unknown) => records(list).flatMap((entry) => {
    const t = num(entry.t)
    return t == null || t < 0 ? [] : [{ entry, t }]
  }).sort((a, b) => a.t - b.t)
  const filaments: Record<number, FlowFilament> = {}
  for (const [slot, filament] of Object.entries(record(value.filaments))) {
    const { name, color } = record(filament)
    filaments[Number(slot)] = { name: optionalText(name), color: typeof color === 'string' && /^#[0-9a-f]{6}/i.test(color) ? color.slice(0, 7) : null }
  }
  return {
    id,
    kind: known,
    slot: num(value.slot),
    from: num(value.from_slot),
    filaments,
    print: optionalText(value.print),
    start,
    duration,
    result: ended,
    error: flowError(value.error),
    lengths: Object.fromEntries(Object.entries(record(value.lengths)).filter((e): e is [string, number] => num(e[1]) != null)),
    steps: timed(value.steps).map(({ entry, t }) => ({ name: String(entry.name), t, d: num(entry.d) ?? Math.max(0, duration - t) })),
    moves: timed(value.moves).flatMap(({ entry, t }): FlowMove[] => {
      const by = (['slot', 'extruder', 'both'] as const).find((b) => b === entry.by)
      const moved = num(entry.moved)
      if (!by || moved == null) return []
      return [{ by, slot: num(entry.slot), t, d: Math.max(0, num(entry.d) ?? 0), moved, asked: num(entry.asked), speed: num(entry.speed), sensor: optionalText(entry.sensor), hit: entry.hit === true }]
    }),
    sensors: timed(value.sensors).map(({ entry, t }) => ({ name: String(entry.name), t, on: entry.on === true, slot: num(entry.slot) })),
    marks: timed(value.marks).map(({ entry, t }) => ({ ...entry, name: String(entry.name), t })),
  }
}

/** The record in a file's text. */
export function parseFlowFile(text: string): FlowRecord | 'not_a_flow' | 'newer' {
  try {
    return parseFlow(JSON.parse(text))
  } catch {
    return 'not_a_flow'
  }
}

/** A saved replay's name, from the printer's own time of the flow. */
export function flowFileName(flow: { kind: string; start: number }, slot: string): string {
  const pad = (n: number) => String(n).padStart(2, '0')
  const at = new Date(flow.start * 1000)
  const date = `${at.getFullYear()}${pad(at.getMonth() + 1)}${pad(at.getDate())}-${pad(at.getHours())}${pad(at.getMinutes())}${pad(at.getSeconds())}`
  return `box-${flow.kind}-${slot}-${date}.json`
}
