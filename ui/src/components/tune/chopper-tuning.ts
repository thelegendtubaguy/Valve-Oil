// Valve Oil's chopper tuning (vo_chopper_tuning): its commands, its status, its progress file, and its tune and
// verification reports read into what Motion's Chopper tuning tool and Full calibration draw.
//
// The files are in the config root's vo_chopper_tuning/ folder, written by `vo-services chopper-tuning`
// (rust/vo-services/src/chopper_tuning/README.md has every field): progress.json, registers.json (Klipper's),
// tune-<session>.json and verify-<session>.json. Missing or misshapen fields read as absent, so a field named
// differently costs a chart, not the tool.
import { dirOf, parseSkipped, sessionReports, sessionStatus, type Json, type Obj, type ReportEntry, type SessionStatus } from './json'
import { isRecord, num, nums, optionalText, record, records, strings } from '../../lib/json'

export const CHOPPER_FOLDER = 'vo_chopper_tuning'
export const CHOPPER_PROGRESS_PATH = `${CHOPPER_FOLDER}/progress.json`

// ---------------------------------------------------------------- registers

/** A driver's chopper registers, in the order the module writes them. `tpfd` is absent where the driver has none. */
export type Registers = { tbl: number; toff: number; hstrt: number; hend: number; tpfd?: number }
export const REGISTER_FIELDS = ['tbl', 'toff', 'hstrt', 'hend', 'tpfd'] as const

export function parseRegisters(v: Json): Registers | null {
  const r = record(v)
  const [tbl, toff, hstrt, hend] = [num(r.tbl), num(r.toff), num(r.hstrt), num(r.hend)]
  if (tbl == null || toff == null || hstrt == null || hend == null) return null
  const tpfd = num(r.tpfd)
  return tpfd == null ? { tbl, toff, hstrt, hend } : { tbl, toff, hstrt, hend, tpfd }
}

/** Registers as the datasheet names them: TBL 2 · TOFF 3 · HSTRT 5 · HEND 2 · TPFD 4. */
export function registersText(r: Registers | null): string {
  if (!r) return '—'
  return REGISTER_FIELDS.filter((k) => r[k] != null)
    .map((k) => `${k.toUpperCase()} ${r[k]}`)
    .join(' · ')
}

// ---------------------------------------------------------------- status

export type MotorState = 'stock' | 'tuned' | 'kept' | 'changed'
export const MOTOR_STATES: readonly MotorState[] = ['stock', 'tuned', 'kept', 'changed']
export type ChopperMotor = { name: string; state: MotorState | null; registers: Registers | null }
export type ChopperStage = 'rest' | 'scan' | 'search' | 'validate' | 'final' | 'verify'
export const STAGES: readonly ChopperStage[] = ['rest', 'scan', 'search', 'validate', 'final', 'verify']

export type ChopperStatus = SessionStatus & {
  stage: ChopperStage | null
  /** The motor being measured. Not in the design's status list, so it's read when the module sends it. */
  motor: string | null
  progress: { done: number; total: number; etaS: number | null } | null
  motors: ChopperMotor[]
  /** Relative to the config root, such as vo_chopper_tuning/tune-20261218-141500.json */
  lastReport: string | null
}

const chopperReports = sessionReports(CHOPPER_FOLDER, 'tune', 'verify')
export const chopperReportPath = chopperReports.path
/** The folder's reports, newest first; progress.json and registers.json are left out. */
export const chopperReportEntries = chopperReports.entries
export type ChopperReportEntry = ReportEntry<'tune' | 'verify'>

const stageOf = (v: Json): ChopperStage | null => (STAGES as readonly unknown[]).includes(v) ? (v as ChopperStage) : null

export function chopperStatus(raw: Obj | undefined): ChopperStatus {
  const p = record(raw?.progress)
  const done = num(p.done)
  const total = num(p.total)
  const motors: ChopperMotor[] = Object.entries(record(raw?.motors)).map(([name, m]) => {
    const state = record(m).state
    return { name, state: (MOTOR_STATES as readonly unknown[]).includes(state) ? (state as MotorState) : null, registers: parseRegisters(record(m).registers) }
  })
  motors.sort((a, b) => a.name.localeCompare(b.name))
  return {
    ...sessionStatus(raw),
    stage: stageOf(raw?.stage),
    motor: optionalText(raw?.motor),
    progress: done != null && total != null && total > 0 ? { done, total, etaS: num(p.eta_s) } : null,
    motors,
    lastReport: chopperReports.path(optionalText(raw?.last_report)),
  }
}

/** Motion and Full calibration show chopper tuning where Klipper has its command and the printer can use it. */
export const chopperShown = (hasCommand: boolean, raw: Obj | undefined) => hasCommand && raw?.supported !== false

/** Every motor's chopper was tuned or kept for its current setup, which is what Full calibration counts as done. */
export const chopperReady = (s: ChopperStatus) => s.motors.length > 0 && s.motors.every((m) => m.state === 'tuned' || m.state === 'kept')

/** Verification compares saved registers with previous ones, so it applies only to a tuned motor. */
export const canVerify = (s: ChopperStatus) => s.motors.some((m) => m.state === 'tuned')
/** Restore puts back the registers from before the last save, so it applies once something was saved. */
export const canRestore = (s: ChopperStatus) => s.motors.some((m) => m.state === 'tuned' || m.state === 'changed')
/** Stock applies where a motor isn't on its stock registers. */
export const canStock = (s: ChopperStatus) => s.motors.some((m) => m.state != null && m.state !== 'stock')

/** About 25 minutes a motor at most for a tune, about 5 for a verification. */
export const TUNE_MINUTES_PER_MOTOR = 25
export const VERIFY_MINUTES_PER_MOTOR = 5
export const tuneMinutes = (s: ChopperStatus) => TUNE_MINUTES_PER_MOTOR * Math.max(1, s.motors.length)
export const verifyMinutes = (s: ChopperStatus) => VERIFY_MINUTES_PER_MOTOR * Math.max(1, s.motors.filter((m) => m.state === 'tuned').length)

// ---------------------------------------------------------------- commands

export const CHOPPER_COMMANDS = {
  calibrate: 'VO_CHOPPER_TUNING_CALIBRATE',
  verify: 'VO_CHOPPER_TUNING_VERIFY',
  restore: 'VO_CHOPPER_TUNING_RESTORE',
  stock: 'VO_CHOPPER_TUNING_RESTORE STOCK=1',
} as const

/**
 * Klipper's webhook vo_chopper_tuning/stop, which stops a session after its current stroke. A running session holds
 * the G-code mutex, so VO_CHOPPER_TUNING_STOP would wait for it to end; the webhook doesn't.
 */
export const CHOPPER_STOP_METHOD = 'printer.vo_chopper_tuning.stop'

// ---------------------------------------------------------------- progress.json

export type ScanCurve = { speeds: number[]; magnitude: number[]; smoothed: number[]; peak: number | null; checkpoints: number[] }
export type Candidate = { registers: Registers | null; mean: number; score: number; audible: boolean; clicks: number; chopKhz: number | null; start: number | null }
export type ChopperProgress = {
  mode: 'tune' | 'verify'
  done: number
  total: number
  etaS: number | null
  current: { motor: string; stage: ChopperStage | null; speed: number | null; dir: 1 | -1 | null; registers: Registers | null } | null
  motors: { name: string; scan: ScanCurve | null; candidates: Candidate[]; best: { registers: Registers | null; score: number } | null }[]
}

function parseScan(v: Json): ScanCurve | null {
  if (!isRecord(v)) return null
  const speeds = nums(v.speeds)
  if (!speeds.length) return null
  // progress.json lists the other checkpoints' speeds, and a report a record for each checkpoint, the peak included.
  const peak = num(v.peak)
  const checkpoints = nums((Array.isArray(v.checkpoints) ? v.checkpoints : []).map((c) => (isRecord(c) ? c.speed : c))).filter((c) => Number.isFinite(c) && c !== peak)
  return { speeds, magnitude: nums(v.magnitude), smoothed: nums(v.smoothed), peak, checkpoints }
}

function parseCandidates(v: Json): Candidate[] {
  return records(v).flatMap((c) => {
    const score = num(c.score)
    if (score == null) return []
    return [{ registers: parseRegisters(c.registers), mean: num(c.mean) ?? score, score, audible: c.audible === true, clicks: num(c.clicks) ?? 0, chopKhz: num(c.chop_khz), start: num(c.start) }]
  })
}

export function parseChopperProgress(raw: Json): ChopperProgress | null {
  if (!isRecord(raw) || raw.format !== 'vo-chopper-tuning-progress') return null
  const c = record(raw.current)
  const motor = optionalText(c.motor)
  const scan = record(raw.scan)
  const cands = record(raw.candidates)
  const best = record(raw.best)
  const names = [...new Set([...Object.keys(scan), ...Object.keys(cands), ...(motor ? [motor] : [])])].sort()
  return {
    mode: raw.mode === 'verify' ? 'verify' : 'tune',
    done: num(raw.done) ?? 0,
    total: num(raw.total) ?? 0,
    etaS: num(raw.eta_s),
    current: motor ? { motor, stage: stageOf(c.stage), speed: num(c.speed), dir: dirOf(c.dir), registers: parseRegisters(c.registers) } : null,
    motors: names.map((name) => {
      const b = record(best[name])
      const score = num(b.score)
      return { name, scan: parseScan(scan[name]), candidates: parseCandidates(cands[name]), best: score != null ? { registers: parseRegisters(b.registers), score } : null }
    }),
  }
}

// ---------------------------------------------------------------- reports

export type Trend = 'lower' | 'higher' | 'inconclusive' | 'near_noise_floor'
export type VerifyPoint = { speed: number; dir: 1 | -1; previous: number; registers: number; changePct: number; rounds: number[]; trend: Trend }
export type VerifyPart = { registers: Registers | null; previous: Registers | null; verdict: 'lower' | 'higher' | 'inconclusive' | null; points: VerifyPoint[] }
export type FinalRound = { round: number; current: { fwd: number; rev: number }; tuned: { fwd: number; rev: number } }
export type Final = { rounds: FinalRound[]; lower: { fwd: number; rev: number }; ratio: number | null }
export type Outcome = 'saved' | 'kept' | 'no_peak'
export type TuneMotor = {
  name: string
  before: Registers | null
  after: Registers | null
  outcome: Outcome | null
  why: string | null
  scan: (ScanCurve & { loudest: number | null; skipped: { speed: number; reason: string }[] }) | null
  candidates: Candidate[]
  final: Final | null
  verify: VerifyPart | null
}
type ReportBase = { summary: string[]; warnings: string[]; rest: { median: number; p95: number } | null }
export type TuneReport = ReportBase & { kind: 'tune'; motors: TuneMotor[] }
export type VerifyMotor = VerifyPart & { name: string }
export type VerifyReport = ReportBase & { kind: 'verify'; motors: VerifyMotor[] }
export type ChopperReport = TuneReport | VerifyReport

const TRENDS: readonly Trend[] = ['lower', 'higher', 'inconclusive', 'near_noise_floor']

function parseVerifyPart(v: Json): VerifyPart | null {
  if (!isRecord(v)) return null
  const points: VerifyPoint[] = records(v.points).flatMap((p) => {
    const speed = num(p.speed)
    const dir = dirOf(p.dir)
    const change = num(p.change_pct)
    if (speed == null || !dir || change == null) return []
    const trend = (TRENDS as readonly unknown[]).includes(p.trend) ? (p.trend as Trend) : 'inconclusive'
    return [{ speed, dir, previous: num(p.previous) ?? NaN, registers: num(p.registers) ?? NaN, changePct: change, rounds: nums(p.rounds).filter(Number.isFinite), trend }]
  })
  const verdict = v.verdict === 'lower' || v.verdict === 'higher' || v.verdict === 'inconclusive' ? v.verdict : null
  return { registers: parseRegisters(v.registers), previous: parseRegisters(v.previous), verdict, points }
}

function parseFinal(v: Json): Final | null {
  if (!isRecord(v) || !Array.isArray(v.rounds)) return null
  const pair = (x: Json) => {
    const r = record(x)
    const fwd = num(r.fwd)
    const rev = num(r.rev)
    return fwd != null && rev != null ? { fwd, rev } : null
  }
  const rounds: FinalRound[] = v.rounds.flatMap((item: unknown, i: number) => {
    const r = record(item)
    const current = pair(r.current)
    const tuned = pair(r.tuned)
    return current && tuned ? [{ round: num(r.round) ?? i + 1, current, tuned }] : []
  })
  const lower = record(v.lower)
  return { rounds, lower: { fwd: num(lower.fwd) ?? 0, rev: num(lower.rev) ?? 0 }, ratio: num(v.ratio) }
}

function parseTuneMotor(name: string, m: Obj): TuneMotor {
  const scan = parseScan(m.scan)
  const s = record(m.scan)
  const outcome = m.outcome === 'saved' || m.outcome === 'kept' || m.outcome === 'no_peak' ? m.outcome : null
  return {
    name,
    before: parseRegisters(m.before),
    after: parseRegisters(m.after),
    outcome,
    why: optionalText(m.why),
    scan: scan ? { ...scan, loudest: num(s.loudest), skipped: parseSkipped(s.skipped) } : null,
    candidates: parseCandidates(m.candidates),
    final: parseFinal(m.final),
    verify: parseVerifyPart(m.verify),
  }
}

export function parseChopperReport(raw: Json): ChopperReport | null {
  if (!isRecord(raw) || !isRecord(raw.motors)) return null
  const rest = record(raw.rest)
  const median = num(rest.median)
  const p95 = num(rest.p95)
  const base: ReportBase = {
    summary: strings(raw.summary),
    warnings: strings(raw.warnings),
    rest: median != null && p95 != null ? { median, p95 } : null,
  }
  const entries = Object.entries(raw.motors)
    .flatMap(([name, m]) => (isRecord(m) ? [[name, m] as const] : []))
    .sort(([a], [b]) => a.localeCompare(b))
  if (raw.format === 'vo-chopper-tuning-tune') return { kind: 'tune', ...base, motors: entries.map(([n, m]) => parseTuneMotor(n, m)) }
  if (raw.format === 'vo-chopper-tuning-verify')
    return { kind: 'verify', ...base, motors: entries.flatMap(([n, m]) => {
      const part = parseVerifyPart(m)
      return part ? [{ name: n, ...part }] : []
    }) }
  return null
}

/** The candidate with the lowest score, the first of equals as the search takes it; -1 for none. */
export function winnerIndex(candidates: Candidate[]): number {
  let best = -1
  for (let i = 0; i < candidates.length; i++) if (best < 0 || candidates[i].score < candidates[best].score) best = i
  return best
}
