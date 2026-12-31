// What the printer measured of each filament with the nozzle's load cell (Valve Oil's vo_pressure_curve): pressure
// advance, which prints then use, and max flow, which they're held to. Its status read into what Tune → Filament draws,
// and its commands.
import { num, oneOf, optionalText, record, records } from '../../lib/json'
import type { MessageKey } from '../../i18n'
import type { Curve, ForceStep } from './curve-math'

export type MeasureKind = 'advance' | 'flow'
const KINDS: readonly MeasureKind[] = ['advance', 'flow']
export type MeasureStage = 'homing' | 'heating' | 'settling' | 'measuring' | 'analyzing' | 'finishing'
const STAGES: readonly MeasureStage[] = ['homing', 'heating', 'settling', 'measuring', 'analyzing', 'finishing']

export const STAGE_TEXT: Record<MeasureStage, MessageKey> = {
  homing: 'tune.full.homing',
  heating: 'tune.filament.heating',
  settling: 'tune.filament.settling',
  measuring: 'tune.filament.measuring',
  analyzing: 'tune.filament.analyzing',
  finishing: 'tune.filament.finishing',
}
export const KIND_TEXT: Record<MeasureKind, MessageKey> = { advance: 'tune.help.pressure_advance.title', flow: 'tune.help.max_flow.title' }

/** One measurement of a filament: the nozzle temperature, when, and whether the operator edited the result since. */
export type Measured = { temp: number | null; at: number | null; edited: boolean }
export type MeasuredAdvance = Measured & { curve: Curve }
/** `flow` is the max flow in mm³/s, or with `least`, the most the printer tried. `held` is what the measurement itself found. */
export type MeasuredFlow = Measured & { flow: number; least: boolean; held: number; steps: ForceStep[] }
/**
 * A filament that was measured with a hotend. `key` and `hotend` name it to the printer; `id` is its ID now, or null when
 * it's gone from the library.
 */
export type MeasuredFilament = { key: string; hotend: string | null; id: string | null; name: string; advance: MeasuredAdvance | null; flow: MeasuredFlow | null }
export type MeasureStatus = {
  /** The toolhead's firmware can record the load cell. */
  supported: boolean
  running: boolean
  kind: MeasureKind | null
  stage: MeasureStage | null
  /** 0 to 1 */
  progress: number
  /** The loaded filament, with the temperature to offer. */
  filament: { id: string; name: string; temp: number | null } | null
  /** What the running measurement, or the last one, has found so far. */
  steps: ForceStep[]
  /** Why the last measurement of the loaded filament failed. */
  problem: string | null
  /** What was measured with the fitted hotend. */
  measured: MeasuredFilament[]
  /** What was measured with every hotend. */
  all: MeasuredFilament[]
}

const pairs = (raw: unknown): (number | null)[][] => (Array.isArray(raw) ? raw.filter(Array.isArray).map((one: unknown[]) => one.map(num)) : [])
const forceSteps = (raw: unknown): ForceStep[] => pairs(raw).flatMap(([flow, early, force]) => (flow != null && force != null ? [{ flow, early, force }] : []))

function advanceOf(raw: Record<string, unknown>): MeasuredAdvance | null {
  const list = (value: unknown) => (Array.isArray(value) ? value.map(num).filter((n) => n != null) : [])
  const [flow, extra] = [list(raw.flow), list(raw.extra)]
  if (flow.length < 2 || flow.length !== extra.length) return null
  const points = pairs(raw.points).flatMap(([f, e]) => (f != null && e != null ? [[f, e] as [number, number]] : []))
  return { temp: num(raw.temp), at: num(raw.at), edited: raw.measured != null, curve: { flow, extra, highest: num(raw.highest), points } }
}

function flowOf(raw: Record<string, unknown>): MeasuredFlow | null {
  const flow = num(raw.flow)
  return flow == null ? null : { temp: num(raw.temp), at: num(raw.at), edited: raw.measured != null, flow, least: raw.least === true, held: num(record(raw.measured).flow) ?? flow, steps: forceSteps(raw.steps) }
}

export function measureStatus(raw: Record<string, unknown> | undefined): MeasureStatus {
  const f = record(raw?.filament)
  const id = optionalText(f.id)
  const result = record(raw?.result)
  const measured = new Map<string, MeasuredFilament>()
  for (const [kind, list] of [['advance', raw?.curves], ['flow', raw?.flows]] as const) {
    for (const one of records(list)) {
      const key = optionalText(one.key)
      if (!key) continue
      const name = optionalText(one.name) ?? key
      // An ID that another filament had takes a row of its own.
      const hotend = optionalText(one.hotend)
      const row = `${hotend}\n${key}\n${name}`
      const filament = measured.get(row) ?? { key, hotend, id: optionalText(one.id), name, advance: null, flow: null }
      measured.set(row, { ...filament, ...(kind === 'advance' ? { advance: advanceOf(one) } : { flow: flowOf(one) }) })
    }
  }
  const all = [...measured.values()].sort((a, b) => a.name.localeCompare(b.name))
  const fitted = optionalText(raw?.hotend)
  return {
    supported: raw?.supported === true,
    running: raw?.running === true,
    kind: oneOf(KINDS, raw?.kind),
    stage: oneOf(STAGES, raw?.stage),
    progress: Math.min(1, Math.max(0, num(raw?.progress) ?? 0)),
    filament: id ? { id, name: optionalText(f.name) ?? id, temp: num(f.temp) } : null,
    steps: forceSteps(raw?.steps),
    problem: id && result.filament === id ? optionalText(result.problem) : null,
    measured: all.filter((m) => m.hotend === fitted),
    all,
  }
}

/** Tune shows the Filament tab where the printer can measure, or has a measurement to remove. */
export const measureShown = (raw: Record<string, unknown> | undefined) => raw != null && (raw.supported === true || records(raw.curves).length > 0 || records(raw.flows).length > 0)

export const measureCommand = (kind: MeasureKind, temp: number) => `${kind === 'advance' ? 'VO_PRESSURE_CURVE_CALIBRATE' : 'VO_MAX_FLOW_CALIBRATE'} TEMP=${temp}`
type Named = Pick<MeasuredFilament, 'key' | 'hotend'>
const named = ({ key, hotend }: Named) => `FILAMENT=${key}${hotend ? ` HOTEND=${hotend}` : ''}`
/** Removes both of a filament's measurements with a hotend. */
export const removeMeasured = (m: Named) => `VO_PRESSURE_CURVE_REMOVE ${named(m)}`
/** Changes a filament's curve, as the filament pushed ahead at each of its flows, or its max flow. A print that runs goes on with them. */
export const editMeasured = (m: Named, { extra, flow }: { extra?: number[]; flow?: number }) =>
  [`VO_PRESSURE_CURVE_EDIT ${named(m)}`, extra && `EXTRA=${extra.map((e) => e.toFixed(5)).join(',')}`, flow != null && `MAX_FLOW=${flow}`].filter(Boolean).join(' ')
/** Puts back what was measured. */
export const resetMeasured = (m: Named) => `VO_PRESSURE_CURVE_EDIT ${named(m)} RESET=1`
/** What an edit may set the max flow to. */
export const FLOW_RANGE = { min: 4, max: 100 }
/** Stops at once. A command would wait for the measurement to end, since it holds Klipper's G-code queue. */
export const MEASURE_STOP_METHOD = 'printer.vo_pressure_curve.stop'
/** What the module measures at. */
export const MEASURE_TEMP = { min: 170, max: 350 }
