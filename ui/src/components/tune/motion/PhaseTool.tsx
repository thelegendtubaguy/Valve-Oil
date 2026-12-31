// Phase correction as one of Tune → Motion's tools: each motor's state, the on/off switch, Calibrate, Verify, Stop and
// Restore, the live progress of a running measurement, the reports in config/vo_phase_correction/, and How it works.
import { useEffect, useMemo, useRef, useState } from 'react'
import { ArrowLeft, Lightbulb, Play, RotateCcw, ScanLine, Waves } from 'lucide-react'
import { ToggleLabel, confirm, Notice } from '../../ui'
import { useObject } from '../../../state/printer'
import { send, useHomedAxes } from '../../control/common'
import { usePrinterFlags } from '../common'
import { useFinished } from './results'
import { readJson, reportCache, ReportScreen, RunCard, useConfirmedRun, useProgressFile, useReports } from './report-tool'
import { areaWords, useCalibrationArea } from './area'
import { PhaseReportView } from '../PhaseReport'
import { HowItWorks } from '../PhaseHowItWorks'
import { fmtPct, fmtSpeed, fmtUm, seqColor } from '../PhaseCharts'
import { useScrollEdges } from '../../../lib/browser'
import { useTheme } from '../../../lib/theme'
import { MotionSide, PastRuns } from './MotionSide'
import {
  PHASE_COMMANDS,
  STOP_METHOD,
  PHASE_FOLDER,
  PROFILE_PATH,
  PROGRESS_PATH,
  gridKey,
  hasTables,
  parseProfile,
  parseProgress,
  parseReport,
  phaseStatus,
  progressGrids,
  reportEntries,
  type PhaseStatus,
  type Profile,
  type Progress,
  type ProgressGrid,
  type ReportEntry,
  waitsForHome,
} from '../phase-correction'
import { t, type MessageKey } from '../../../i18n'

const reports = reportCache(parseReport, 'tune.phase.not_a_report')

const NO_HARMONICS: number[] = []

/** A motor's reason for not being corrected, in the operator's language when it's one the module names. */
function whyMotor(why: string | null) {
  if (!why) return t('tune.phase.motor_why.off')
  const key = why.replace(/ /g, '_')
  return ['not_calibrated', 'setup_changed', 'no_angle', 'steps_lost', 'off'].includes(key) ? t(`tune.phase.motor_why.${key}` as MessageKey) : why
}

/**
 * Phase correction as one of Motion's tools, both its parts in Motion's grid: the main area shows a running
 * measurement, the opened report or the newest, or How it works; the inspector each motor's state, the switch,
 * Calibrate, Verify, Restore and the reports.
 */
export default function PhaseTool() {
  const status = phaseStatus(useObject('vo_phase_correction'))
  const { busy } = usePrinterFlags()
  const [how, setHow] = useState(false)
  const [picked, setPicked] = useState<string | null>(null)
  const found = useReports(reports, PHASE_FOLDER, reportEntries, picked, status.active || how)
  const profileFile = found.files?.find((f) => f.name === 'profile.json')
  const hasPrevious = !!found.files?.some((f) => f.name === 'profile.prev.json')
  const profile = useProfile(profileFile?.modified ?? null)
  const progress = useProgressFile(status, PROGRESS_PATH, parseProgress)

  const open = (path: string) => {
    setHow(false)
    setPicked(path)
  }

  // A measurement that ends with a new report shows it.
  useFinished(status.lastReport, status.active, open)

  return (
    <>
      <ReportScreen
        icon={<Waves size={15} />}
        title={t('tune.full.phase')}
        pill={status.present && status.available && <span className={`pill ${status.enabled ? 'tone-good' : 'tone-muted'}`}>{status.enabled ? t('tune.phase.on') : t('tune.phase.off')}</span>}
        tag={found.loaded?.results[0]?.source === 'upstream' && <span className="pill tone-muted">{t('tune.phase.from_upstream')}</span>}
        status={status}
        reports={found}
        kind={kind}
        deleteBody="tune.phase.delete_body"
        onDeleted={() => setPicked(null)}
        instead={
          status.active ? (
            <Running status={status} progress={progress} harmonics={profile?.harmonics ?? NO_HARMONICS} />
          ) : how && profile ? (
            <div className="grid gap-3 pt-2">
              <BackRow onBack={() => setHow(false)} title={t('tune.phase.how_title')} />
              <HowItWorks profile={profile} />
            </div>
          ) : null
        }
        unavailable={t('tune.phase.unavailable')}
        notLoaded={t('tune.phase.not_loaded')}
        tool="phase"
      >
        {(report) => <PhaseReportView report={report} profile={profile} />}
      </ReportScreen>
      <MotionSide head={<h3 className="motion-head">{t('tune.full.phase')}</h3>} about={<p className="m-0 text-[12.5px] text-ink-3">{t('tune.phase.about')}</p>}>
        {status.available && <Controls status={status} busy={busy || status.active} profile={profile} hasPrevious={hasPrevious} onHow={() => setHow(true)} />}
        <PastRuns
          title={t('tune.phase.reports')}
          empty={<div className="text-[12.5px] text-ink-3">{t('tune.phase.no_reports')}</div>}
          runs={found.entries.map((e) => ({ key: e.path, time: e.time, note: kind(e), label: t('tune.phase.open_named', { name: e.filename }) }))}
          shown={found.shown?.path ?? null}
          onOpen={open}
        />
      </MotionSide>
    </>
  )
}

/** The profile, read again whenever its file changes. */
function useProfile(modified: number | null): Profile | null {
  const [profile, setProfile] = useState<Profile | null>(null)
  useEffect(() => {
    if (modified == null) return setProfile(null)
    let live = true
    readJson(PROFILE_PATH).then(
      (raw) => live && setProfile(parseProfile(raw)),
      () => live && setProfile(null),
    )
    return () => {
      live = false
    }
  }, [modified])
  return profile
}

function Controls({ status, busy, profile, hasPrevious, onHow }: { status: PhaseStatus; busy: boolean; profile: Profile | null; hasPrevious: boolean; onHow: () => void }) {
  const homedAxes = useHomedAxes()
  const { center, where } = areaWords(useCalibrationArea())
  const calibrated = status.motors.some((m) => m.why !== 'not calibrated') && !!profile?.motors.some((m) => hasTables(m.tables))
  const run = useConfirmedRun()
  const calibrate = () => run(t('tune.phase.calibrate_title'), t('tune.phase.calibrate_moves', { center, where }), t('tune.phase.calibrate_after'), t('tune.shared.calibrate'), PHASE_COMMANDS.calibrate)
  const verify = () => run(t('tune.phase.verify_title'), t('tune.phase.verify_moves', { center, where }), t('tune.phase.verify_after'), t('tune.phase.verify'), PHASE_COMMANDS.verify)
  const restore = async () => {
    if (await confirm({ title: t('tune.phase.restore_title'), body: t('tune.phase.restore_body'), confirm: t('tune.phase.restore') })) send(PHASE_COMMANDS.restore)
  }
  return (
    <div className="grid gap-3">
      <div className="grid gap-2">
        {status.motors.map((m) =>
          waitsForHome(m, homedAxes) ? (
            <div key={m.name} className="tile flex! flex-row! items-center gap-3">
              <span className="min-w-0 flex-1 font-semibold">{m.name}</span>
              <span className="pill tone-muted">{t('tune.phase.on')}</span>
            </div>
          ) : (
            <div key={m.name} className="tile flex! flex-row! items-center gap-3">
              <span className="min-w-0 flex-1">
                <span className="block font-semibold">{m.name}</span>
                <span className="block text-[12px] text-ink-3">{m.corrected ? t('tune.phase.motor_corrected') : whyMotor(m.why)}</span>
              </span>
              <span className={`pill ${m.corrected ? 'tone-good' : m.why === 'setup changed' || m.why === 'steps lost' || m.why === 'no angle' ? 'tone-warn' : 'tone-muted'}`}>{m.corrected ? t('tune.phase.corrected') : t('tune.phase.not_corrected')}</span>
            </div>
          ),
        )}
      </div>
      {status.motors.some((m) => waitsForHome(m, homedAxes)) && <div className="text-[12.5px] text-ink-3">{t('tune.phase.homes_first_note')}</div>}
      {status.motors.some((m) => m.why === 'setup changed') && (
        <Notice tone="warn" className="text-[12.5px]">
          {t('tune.phase.setup_changed_hint')}
        </Notice>
      )}
      <ToggleLabel
        className="gap-2.5 text-[13px] font-semibold"
        checked={status.enabled}
        disabled={busy || !calibrated}
        label={t('tune.phase.switch')}
        onChange={(on) => send(on ? PHASE_COMMANDS.enable : PHASE_COMMANDS.disable)}
      />
      <button type="button" className="btn btn-primary btn-lg" disabled={busy} onClick={calibrate}>
        <Play size={16} /> {t('tune.shared.calibrate')}
      </button>
      <div className="text-[12.5px] text-ink-3">{t('tune.phase.empty_bed')}</div>
      <div className="motion-pair flex flex-wrap gap-2">
        <button type="button" className="btn" disabled={busy || !calibrated} onClick={verify} title={calibrated ? undefined : t('tune.phase.verify_needs')}>
          <ScanLine size={15} /> {t('tune.phase.verify')}
        </button>
        {hasPrevious && (
          <button type="button" className="btn" disabled={busy} onClick={restore}>
            <RotateCcw size={15} /> {t('tune.phase.restore')}
          </button>
        )}
      </div>
      {profile && profile.motors.some((m) => hasTables(m.tables)) && (
        <button type="button" className="btn btn-sm btn-ghost justify-self-start" onClick={onHow}>
          <Lightbulb size={14} /> {t('tune.phase.how_title')}
        </button>
      )}
    </div>
  )
}

function Running({ status, progress, harmonics }: { status: PhaseStatus; progress: Progress | null; harmonics: number[] }) {
  const p = status.progress
  const grids = useMemo(() => (progress ? progressGrids(progress, harmonics) : []), [progress, harmonics])
  const cur = progress?.current
  const mode = progress?.mode
  return (
    <div className="grid grid-cols-1 gap-3 pt-2">
      <RunCard
        title={<>{mode === 'verify' ? t('tune.phase.verifying') : t('tune.phase.calibrating')} · {status.phase === 'analyzing' ? t('tune.phase.phase_analyzing') : t('tune.phase.phase_moving')}</>}
        status={status}
        stopMethod={STOP_METHOD}
      >
        {p && <span className="num">{t(mode === 'verify' ? 'tune.phase.progress_runs' : 'tune.full.points', { done: p.done, total: p.total })}</span>}
        {cur && (
          <span className="num">
            {t('tune.phase.current_run', { motor: cur.motor, speed: fmtSpeed(cur.speed), dir: cur.dir > 0 ? '+' : '−' })}
            {cur.arm ? ` · ${armLabel(cur.arm)}` : ''}
          </span>
        )}
      </RunCard>
      {grids.map((g) => (
        <LiveGrid key={g.motor} grid={g} mode={progress!.mode} />
      ))}
    </div>
  )
}

/** The live grid: a cell per speed and harmonic and direction, before over after, filling in as points finish. */
function LiveGrid({ grid, mode }: { grid: ProgressGrid; mode: 'calibrate' | 'verify' }) {
  const [theme] = useTheme()
  let max = 0
  for (const c of grid.cells.values()) max = Math.max(max, c.before ?? 0, c.after ?? 0)
  const lo = max / 300
  const f = (v: number | null) => (v != null && v > lo ? Math.log(v / lo) / Math.log(max / lo) : 0)
  const scroller = useRef<HTMLDivElement>(null)
  useScrollEdges(scroller)
  // On a narrow screen the column being measured stays in view.
  const at = grid.current ? grid.speeds.indexOf(grid.current.speed) : -1
  useEffect(() => {
    const el = scroller.current
    const cell = el?.querySelector<HTMLElement>(`[data-speed="${at}"]`)
    if (el && cell) el.scrollTo({ left: cell.offsetLeft + cell.offsetWidth + 32 - el.clientWidth, behavior: 'smooth' })
  }, [at])
  const rowLabel = (r: string) => (mode === 'calibrate' ? `H${r.slice(0, -1)} ${r.endsWith('+') ? '+' : '−'}` : r === '+' ? '+' : '−')
  return (
    <div className="grid gap-1.5">
      <div className="flex flex-wrap items-baseline gap-x-3">
        <span className="text-[13px] font-semibold">{grid.motor}</span>
        <span className="text-[12px] text-ink-3">{mode === 'calibrate' ? t('tune.phase.grid_legend_cal') : t('tune.phase.grid_legend_verify')}</span>
      </div>
      <div ref={scroller} className="relative -mx-1 overflow-x-auto px-1 pb-1">
        <div className="grid gap-[3px]" style={{ gridTemplateColumns: `44px repeat(${Math.max(1, grid.speeds.length)}, minmax(30px, 1fr))` }}>
          {grid.rows.map((r) => (
            <div key={r} className="contents">
              <span className="num self-center pr-1 text-right text-[11px] text-ink-3">{rowLabel(r)}</span>
              {grid.speeds.map((s) => {
                const c = grid.cells.get(gridKey(r, s))
                const current = grid.current && grid.current.speed === s && r.endsWith(grid.current.dir)
                const change = c && c.before && c.after != null ? c.after / c.before - 1 : null
                return (
                  <div
                    key={s}
                    className={`pc-cell relative grid h-9 overflow-hidden rounded-[5px] ${c ? 'pc-cell-in' : ''}`}
                    style={{ background: 'var(--inset)', boxShadow: current ? 'inset 0 0 0 2px var(--accent)' : undefined }}
                    // i18n-ignore: numbers and units
                    title={c ? `${rowLabel(r)} · ${fmtSpeed(s)} mm/s · ${fmtUm(c.before ?? NaN)} → ${fmtUm(c.after ?? NaN)} µm` : undefined}
                  >
                    {c && (
                      <>
                        <span style={{ background: seqColor(theme, f(c.before)) }} />
                        <span style={{ background: seqColor(theme, f(c.after)) }} />
                        {!c.ok ? (
                          <span className="absolute inset-0 grid place-items-center" title={t('tune.phase.grid_none')}>
                            <i className="h-1.5 w-1.5 rounded-full" style={{ background: f(c.before) > 0.55 ? '#fff' : 'var(--ink-2)' }} />
                          </span>
                        ) : change != null && (
                          <span className="num absolute inset-0 grid place-items-center text-[10px] font-bold whitespace-nowrap" style={{ color: f(c.before) > 0.55 ? '#fff' : 'var(--ink)', textShadow: f(c.before) > 0.55 ? '0 0 3px rgb(0 0 0 / 0.5)' : undefined }}>
                            {fmtPct(change).replace(' ', '')}
                          </span>
                        )}
                      </>
                    )}
                  </div>
                )
              })}
            </div>
          ))}
          <span />
          {grid.speeds.map((s, i) => (
            <span key={s} data-speed={i} className="num text-center text-[10.5px] text-ink-3">
              {fmtSpeed(s)}
            </span>
          ))}
        </div>
      </div>
    </div>
  )
}

/** A run's correction: off or on in a verification, and off, the previous or the new one as a calibration compares them. */
const armLabel = (arm: string) =>
  arm === 'on' ? t('tune.phase.on') : arm === 'new' ? t('tune.phase.arm_new') : arm === 'previous' ? t('tune.phase.arm_previous') : t('tune.phase.off')

const kind = (e: ReportEntry) => (e.kind === 'calibration' ? t('tune.phase.kind_calibration') : t('tune.phase.kind_verify'))

function BackRow({ onBack, title }: { onBack: () => void; title: string }) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <button type="button" className="btn btn-sm btn-ghost" onClick={onBack}>
        <ArrowLeft size={14} /> {t('tune.phase.back')}
      </button>
      <span className="font-semibold">{title}</span>
    </div>
  )
}
