// Valve Oil's phase correction (vo_phase_correction): its commands, its status, its progress file, and its reports and
// profile read into what the Calibrate tab's Phase correction card draws.
//
// The files are in the config root's vo_phase_correction/ folder, written by `vo-services phase-correction`
// (rust/vo-services/src/phase_correction/README.md has every field): profile.json, profile.prev.json, progress.json,
// calibration-<session>.json and verify-<session>.json. Everything here reads missing or misshapen fields as absent, so
// a field named differently costs a chart, not the card.
import { dirOf, parseSkipped, sessionReports, sessionStatus, type Json, type Obj, type ReportEntry as Entry, type SessionStatus } from './json'
import { isRecord, num, nums, optionalText, pair, record, records, strings } from '../../lib/json'

export const PHASE_FOLDER = 'vo_phase_correction'
export const PROFILE_PATH = `${PHASE_FOLDER}/profile.json`
export const PROGRESS_PATH = `${PHASE_FOLDER}/progress.json`

// ---------------------------------------------------------------- status

export type MotorState = { name: string; corrected: boolean; why: string | null }

export type PhaseStatus = SessionStatus & {
  enabled: boolean
  progress: { done: number; total: number } | null
  motors: MotorState[]
  /** Relative to the config root, such as vo_phase_correction/calibration-20261208-011209.json */
  lastReport: string | null
}

const phaseReports = sessionReports(PHASE_FOLDER, 'calibration', 'verify')
export const reportPath = phaseReports.path
/** The folder's reports, newest first; the profile and progress files are left out. */
export const reportEntries = phaseReports.entries
export type ReportEntry = Entry<'calibration' | 'verify'>

export function phaseStatus(raw: Obj | undefined): PhaseStatus {
  const p = record(raw?.progress)
  const done = num(p.done)
  const total = num(p.total)
  const motors: MotorState[] = Object.entries(record(raw?.motors)).map(([name, m]) => ({ name, corrected: !!record(m).corrected, why: optionalText(record(m).why) }))
  motors.sort((a, b) => a.name.localeCompare(b.name))
  return {
    ...sessionStatus(raw),
    enabled: !!raw?.enabled,
    progress: done != null && total != null && total > 0 ? { done, total } : null,
    motors,
    lastReport: phaseReports.path(optionalText(raw?.last_report)),
  }
}

/**
 * Whether a motor that's switched on waits for X and Y to be homed. Its angle is read at a home, or when its motor turns
 * on, so after a Klipper restart it has none until then. Once X and Y are homed, no angle is a fault.
 */
export const waitsForHome = (motor: MotorState, homedAxes: string) => motor.why === 'no angle' && !['x', 'y'].every((a) => homedAxes.includes(a))

// ---------------------------------------------------------------- commands

export const PHASE_COMMANDS = {
  calibrate: 'VO_PHASE_CORRECTION_CALIBRATE',
  verify: 'VO_PHASE_CORRECTION_VERIFY',
  enable: 'VO_PHASE_CORRECTION_ENABLE',
  disable: 'VO_PHASE_CORRECTION_DISABLE',
  restore: 'VO_PHASE_CORRECTION_RESTORE',
} as const

/**
 * Klipper's webhook that stops a measurement after its current run. A running session holds the G-code mutex, so
 * VO_PHASE_CORRECTION_STOP would wait for it to end; the webhook doesn't.
 */
export const STOP_METHOD = 'printer.vo_phase_correction.stop'

// ---------------------------------------------------------------- progress.json

export type ProgressPoint = { motor: string; speed: number; dir: 1 | -1; harmonic: number; beforeUm: number; afterUm: number; ok: boolean }
export type ProgressRun = { motor: string; speed: number; dir: 1 | -1; arm: string; repeat: number; harmonicUm: number; bandUm: number }
export type Progress = {
  mode: 'calibrate' | 'verify'
  done: number
  total: number
  current: { motor: string; speed: number; dir: 1 | -1; kind: string; arm: string | null } | null
  points: ProgressPoint[]
  runs: ProgressRun[]
}

export function parseProgress(raw: Json): Progress | null {
  if (!isRecord(raw) || raw.format !== 'vo-phase-correction-progress') return null
  const mode = raw.mode === 'verify' ? 'verify' : 'calibrate'
  const c = record(raw.current)
  const currentMotor = optionalText(c.motor)
  const currentSpeed = num(c.speed)
  const currentDir = dirOf(c.dir)
  const points: ProgressPoint[] = records(raw.points).flatMap((p) => {
    const motor = optionalText(p.motor)
    const speed = num(p.speed)
    const dir = dirOf(p.dir)
    const h = num(p.harmonic ?? p.h)
    const b = num(p.before_um)
    const a = num(p.after_um)
    return motor && speed != null && dir && h != null && b != null && a != null ? [{ motor, speed, dir, harmonic: h, beforeUm: b, afterUm: a, ok: !!p.ok }] : []
  })
  const runs: ProgressRun[] = records(raw.runs).flatMap((r) => {
    const motor = optionalText(r.motor)
    const speed = num(r.speed)
    const dir = dirOf(r.dir)
    const arm = optionalText(r.arm)
    return motor && speed != null && dir && arm
      ? [{ motor, speed, dir, arm, repeat: num(r.repeat) ?? 0, harmonicUm: num(r.harmonic_um) ?? NaN, bandUm: num(r.band_um) ?? NaN }]
      : []
  })
  return {
    mode,
    done: num(raw.done) ?? 0,
    total: num(raw.total) ?? 0,
    current: currentMotor && currentSpeed != null && currentDir ? { motor: currentMotor, speed: currentSpeed, dir: currentDir, kind: optionalText(c.kind) ?? '', arm: optionalText(c.arm) } : null,
    points,
    runs,
  }
}

/** A cell of the live grid: a speed in one direction and one harmonic (calibration), or one arm (verification). */
export type GridCell = { row: string; speed: number; before: number | null; after: number | null; ok: boolean; count: number }
export type ProgressGrid = { motor: string; speeds: number[]; rows: string[]; cells: Map<string, GridCell>; current: { dir: '+' | '-'; speed: number } | null }

export const gridKey = (row: string, speed: number) => `${row}@${speed}`

/**
 * The live grid of a session's progress per motor. Calibration rows are harmonic and direction (H1 +, H1 −, ...), each
 * cell the point's before and after. Verification rows are the directions, each cell the mean off and on vibration of
 * the motor harmonics over the runs so far.
 */
export function progressGrids(p: Progress, harmonics: number[] = []): ProgressGrid[] {
  const motors: string[] = []
  const add = (m: string) => !motors.includes(m) && motors.push(m)
  for (const x of p.points) add(x.motor)
  for (const x of p.runs) add(x.motor)
  if (p.current && p.current.kind !== 'compare') add(p.current.motor)
  return motors.map((motor) => {
    const speeds = new Set<number>()
    const cells = new Map<string, GridCell>()
    let rows: string[]
    if (p.mode === 'calibrate') {
      const hs = new Set<number>(harmonics)
      for (const x of p.points) if (x.motor === motor) (speeds.add(x.speed), hs.add(x.harmonic))
      rows = [...hs].sort((a, b) => a - b).flatMap((h) => [`${h}+`, `${h}-`])
      for (const x of p.points) {
        if (x.motor !== motor) continue
        const row = `${x.harmonic}${x.dir > 0 ? '+' : '-'}`
        cells.set(gridKey(row, x.speed), { row, speed: x.speed, before: x.beforeUm, after: x.afterUm, ok: x.ok, count: 1 })
      }
    } else {
      rows = ['+', '-']
      const acc = new Map<string, { off: number[]; on: number[] }>()
      for (const r of p.runs) {
        if (r.motor !== motor) continue
        speeds.add(r.speed)
        const k = gridKey(r.dir > 0 ? '+' : '-', r.speed)
        const a = acc.get(k) ?? { off: [], on: [] }
        if (Number.isFinite(r.harmonicUm)) (r.arm === 'on' ? a.on : a.off).push(r.harmonicUm)
        acc.set(k, a)
      }
      for (const [k, a] of acc) {
        const [row, sp] = k.split('@')
        const mean = (v: number[]) => (v.length ? v.reduce((s, x) => s + x, 0) / v.length : null)
        cells.set(k, { row, speed: Number(sp), before: mean(a.off), after: mean(a.on), ok: true, count: a.off.length + a.on.length })
      }
    }
    // A calibration's comparing runs are at speeds between its points, so they have no cells here.
    const cur = p.current?.motor === motor && p.current.kind !== 'compare' ? p.current : null
    if (cur) speeds.add(cur.speed)
    return {
      motor,
      speeds: [...speeds].sort((a, b) => a - b),
      rows,
      cells,
      current: cur ? { dir: cur.dir > 0 ? '+' : '-', speed: cur.speed } : null,
    }
  })
}

// ---------------------------------------------------------------- profile

/** A table point: speed (mm/s), magnitude (rad), phase (rad). */
export type TablePoint = [number, number, number]
/** Tables by direction and harmonic: tables.pos[h], tables.neg[h]. */
export type Tables = { pos: Record<number, TablePoint[]>; neg: Record<number, TablePoint[]> }
export type ProfileMotor = { name: string; tables: Tables; fingerprint: Obj; periodMm: number | null; dirInverted: boolean | null }
export type Profile = { harmonics: number[]; saved: string | null; calibration: string | null; motors: ProfileMotor[] }

function parseTables(v: Json): Tables {
  const out: Tables = { pos: {}, neg: {} }
  if (!isRecord(v)) return out
  for (const d of ['pos', 'neg'] as const) {
    const byH = v[d]
    if (!isRecord(byH)) continue
    for (const [h, pts] of Object.entries(byH)) {
      const hn = Number(h)
      if (!Number.isInteger(hn) || !Array.isArray(pts)) continue
      out[d][hn] = pts.filter((p): p is TablePoint => Array.isArray(p) && p.length === 3 && p.every((x) => typeof x === 'number' && Number.isFinite(x)))
    }
  }
  return out
}

export const hasTables = (t: Tables) => [...Object.values(t.pos), ...Object.values(t.neg)].some((p) => p.length > 0)

/** The electrical period in mm from a driver fingerprint: phases × step distance. */
export function fingerprintPeriod(fingerprint: unknown): number | null {
  const fp = record(fingerprint)
  const phases = num(fp.phases)
  const step = num(fp.step_dist)
  return num(fp.period_mm) ?? (phases != null && step != null ? phases * step : null)
}

export function parseProfile(raw: Json): Profile | null {
  if (!isRecord(raw) || !isRecord(raw.steppers)) return null
  const motors = Object.entries(raw.steppers)
    .flatMap(([name, m]) => (isRecord(m) ? [[name, m] as const] : []))
    .map(([name, m]) => {
      const fingerprint = record(m.fingerprint)
      return {
        name,
        tables: parseTables(m.tables),
        fingerprint,
        periodMm: fingerprintPeriod(fingerprint),
        dirInverted: typeof fingerprint.dir_inverted === 'boolean' ? fingerprint.dir_inverted : null,
      }
    })
    .sort((a, b) => a.name.localeCompare(b.name))
  return { harmonics: nums(raw.harmonics).filter(Number.isFinite), saved: optionalText(raw.saved), calibration: optionalText(raw.calibration), motors }
}

// ---------------------------------------------------------------- reports

export type Change = { speed: number; change: number; offUm: number; onUm: number }

export type CalPoint = {
  speed: number
  dir: 1 | -1
  h: number
  freqHz: number
  beforeUm: number
  afterUm: number
  /** Complex displacement [re, im] in µm at the motor's angle. */
  before: [number, number] | null
  after: [number, number] | null
  ok: boolean
  why: string | null
}

export type CalMotor = {
  name: string
  periodMm: number
  speeds: number[]
  skipped: { speed: number; reason: string }[]
  keptPrevious: boolean
  points: CalPoint[]
  curve: { speed: number; offUm: number; onUm: number; change: number }[]
  summary: { change: number; offUm: number; onUm: number; lo: number | null; hi: number | null; worst: Change | null; best: Change | null; ok: number | null; n: number | null } | null
  tables: Tables
}

type ReportBase = { source: string; harmonics: number[]; summary: string[]; warnings: string[] }
export type CalibrationReport = ReportBase & { kind: 'calibration'; motors: CalMotor[] }

export type CompareCell = { speed: number; pairs: number; offUm: number; onUm: number; change: number | null; ci: [number, number] | null }
export type Comparison = {
  cells: CompareCell[]
  total: { change: number; ci: [number, number] | null; offUm: number; onUm: number } | null
  worst: Change | null
  bandHz: [number, number] | null
}

export type VerifyMotor = {
  name: string
  periodMm: number
  speeds: number[]
  skipped: { speed: number; reason: string }[]
  harmonic: Comparison | null
  band: Comparison | null
  perHarmonic: { speeds: number[]; harmonics: number[]; off: Record<number, number[]>; on: Record<number, number[]> } | null
  spectra: { edges: number[]; speeds: number[]; off: number[][]; on: number[][] } | null
  /** The mean off and on displacement phasor per speed and harmonic, direction +, over the repeats. */
  phasors: { speed: number; h: number; off: [number, number] | null; on: [number, number] | null }[]
}

export type VerifyReport = ReportBase & { kind: 'verify'; repeats: number | null; motors: VerifyMotor[] }
export type PhaseReport = CalibrationReport | VerifyReport

function parseChange(v: Json): Change | null {
  if (!isRecord(v)) return null
  const speed = num(v.speed)
  const change = num(v.change)
  return speed != null && change != null ? { speed, change, offUm: num(v.off_um) ?? NaN, onUm: num(v.on_um) ?? NaN } : null
}

function parseCalMotor(name: string, m: Obj): CalMotor | null {
  const periodMm = num(m.period_mm) ?? fingerprintPeriod(m.fingerprint)
  if (periodMm == null || !(periodMm > 0)) return null
  const points: CalPoint[] = records(m.points).flatMap((p) => {
    const speed = num(p.speed)
    const dir = dirOf(p.dir)
    const h = num(p.h)
    const b = num(p.before_um)
    if (speed == null || !dir || h == null || b == null) return []
    return [
      {
        speed,
        dir,
        h,
        freqHz: num(p.freq_hz) ?? (h * speed) / periodMm,
        beforeUm: b,
        // A point that kept no correction is unchanged; its after is only its last run's residual.
        afterUm: p.ok ? (num(p.after_um) ?? b) : b,
        before: pair(p.before_phasor_um),
        after: p.ok ? pair(p.after_phasor_um) : pair(p.before_phasor_um),
        ok: !!p.ok,
        why: optionalText(p.why),
      },
    ]
  })
  const curve = records(m.curve).flatMap((c) => {
    const speed = num(c.speed)
    const offUm = num(c.off_um)
    const onUm = num(c.on_um)
    return speed != null && offUm != null && onUm != null ? [{ speed, offUm, onUm, change: num(c.change) ?? onUm / offUm - 1 }] : []
  })
  const s = record(m.summary)
  const summaryChange = num(s.change)
  const speeds = nums(m.speeds).filter(Number.isFinite)
  return {
    name,
    periodMm,
    speeds: speeds.length ? speeds : [...new Set(points.map((p) => p.speed))].sort((a, b) => a - b),
    skipped: parseSkipped(m.skipped),
    keptPrevious: !!m.kept_previous,
    points,
    curve,
    summary:
      summaryChange != null
        ? { change: summaryChange, offUm: num(s.off_um) ?? NaN, onUm: num(s.on_um) ?? NaN, lo: num(s.lo), hi: num(s.hi), worst: parseChange(s.worst), best: parseChange(s.best), ok: num(s.ok), n: num(s.n) }
        : null,
    tables: parseTables(m.tables),
  }
}

function parseComparison(v: Json): Comparison | null {
  if (!isRecord(v)) return null
  const cells: CompareCell[] = records(v.cells).flatMap((c) => {
    const speed = num(c.speed)
    return speed != null ? [{ speed, pairs: num(c.pairs) ?? 0, offUm: num(c.off_um) ?? NaN, onUm: num(c.on_um) ?? NaN, change: num(c.change), ci: pair(c.ci) }] : []
  })
  const tot = record(v.total)
  const totalChange = num(tot.change)
  return {
    cells,
    total: totalChange != null ? { change: totalChange, ci: pair(tot.ci), offUm: num(tot.off_um) ?? NaN, onUm: num(tot.on_um) ?? NaN } : null,
    worst: parseChange(v.worst),
    bandHz: pair(v.band_hz),
  }
}

function parseVerifyMotor(name: string, m: Obj, runs: Obj[]): VerifyMotor | null {
  const periodMm = num(m.period_mm)
  if (periodMm == null || !(periodMm > 0)) return null
  const ph = m.per_harmonic
  let perHarmonic: VerifyMotor['perHarmonic'] = null
  if (isRecord(ph) && isRecord(ph.arms)) {
    const hs = nums(ph.harmonics).filter(Number.isFinite)
    const arm = (a: Json) => Object.fromEntries(hs.map((h) => [h, isRecord(a) ? nums(a[String(h)]) : []]))
    perHarmonic = { speeds: nums(ph.speeds), harmonics: hs, off: arm(ph.arms.off), on: arm(ph.arms.on) }
  }
  const sp = m.spectra
  let spectra: VerifyMotor['spectra'] = null
  if (isRecord(sp) && isRecord(sp.arms) && Array.isArray(sp.edges)) {
    const mat = (a: Json) => (Array.isArray(a) ? a.map(nums) : [])
    spectra = { edges: nums(sp.edges), speeds: nums(sp.speeds), off: mat(sp.arms.off), on: mat(sp.arms.on) }
  }
  // Phasors for the toolhead trace: the mean over repeats of each arm's displacement phasor, direction +.
  const acc = new Map<string, { off: [number, number, number]; on: [number, number, number] }>()
  for (const r of runs) {
    if (r.motor !== name || r.dir !== 1 || r.disturbed || !isRecord(r.phasor_um)) continue
    const arm = r.arm === 'on' ? 'on' : r.arm === 'off' ? 'off' : null
    if (!arm || num(r.speed) == null) continue
    for (const [h, v] of Object.entries(r.phasor_um)) {
      const p = pair(v)
      if (!p) continue
      const k = `${r.speed}@${h}`
      const a = acc.get(k) ?? { off: [0, 0, 0], on: [0, 0, 0] }
      a[arm][0] += p[0]
      a[arm][1] += p[1]
      a[arm][2] += 1
      acc.set(k, a)
    }
  }
  const mean = (s: [number, number, number]): [number, number] | null => (s[2] ? [s[0] / s[2], s[1] / s[2]] : null)
  const phasors = [...acc].map(([k, a]) => {
    const [speed, h] = k.split('@').map(Number)
    return { speed, h, off: mean(a.off), on: mean(a.on) }
  })
  const speeds = nums(m.speeds).filter(Number.isFinite)
  return {
    name,
    periodMm,
    speeds,
    skipped: parseSkipped(m.skipped),
    harmonic: parseComparison(m.harmonic),
    band: parseComparison(m.band),
    perHarmonic,
    spectra,
    phasors,
  }
}

export function parseReport(raw: Json): PhaseReport | null {
  if (!isRecord(raw) || !isRecord(raw.motors)) return null
  const base: ReportBase = {
    source: optionalText(raw.source) ?? 'valve-oil',
    harmonics: nums(raw.harmonics).filter(Number.isFinite),
    summary: strings(raw.summary),
    warnings: strings(raw.warnings),
  }
  const entries = Object.entries(raw.motors)
    .flatMap(([name, m]) => (isRecord(m) ? [[name, m] as const] : []))
    .sort(([a], [b]) => a.localeCompare(b))
  if (raw.format === 'vo-phase-correction-calibration') {
    const motors = entries.map(([n, m]) => parseCalMotor(n, m)).filter((m): m is CalMotor => !!m)
    return { kind: 'calibration', ...base, motors }
  }
  if (raw.format === 'vo-phase-correction-verify') {
    const runs = records(raw.rows)
    const motors = entries.map(([n, m]) => parseVerifyMotor(n, m, runs)).filter((m): m is VerifyMotor => !!m)
    return { kind: 'verify', ...base, repeats: num(raw.repeats), motors }
  }
  return null
}
