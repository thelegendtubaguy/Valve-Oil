// Oiling the X and Y rods and greasing the Z screws (Valve Oil's vo_lubricate): Control's Lubricate tab, the dialog of a
// job, and Home's line once one is due. A job offers the printer's next move, one at a time, and records itself. The
// VO screen's does the same, with the same wording.
import { useEffect, useState } from 'react'
import { ArrowDown, ArrowUp, ChevronRight, Play, Square, TriangleAlert, X } from 'lucide-react'
import { Card, Dialog, Notice, Spinner } from '../ui'
import { attempt } from '../toast'
import { send } from '../control/common'
import { client, printer, printerNow, useKlippyReady, useObject, usePrinter } from '../../state/printer'
import { HOT, LUBRICATE_JOBS, LUBRICATE_STOP_METHOD, REMINDERS, dueJob, lubricate, lubricateAge, lubricateCommand, lubricateOffered, nextMove, recordCommand, type JobRecord, type Lubricate, type LubricateJob, type LubricateMove } from '../../state/lubricate'
import { useBusy } from '../../lib/browser'
import { useSubPath } from '../../lib/router'
import { deepEqual, useStore } from '../../lib/store'
import { t } from '../../i18n'
import { openJob } from './open'
import { RodsView, ScrewsView, type Stretch } from './Views'

const useLubricate = () => useStore(printer, (s) => lubricate(s.status), deepEqual)
export const useLubricateOffered = () => usePrinter(lubricateOffered)

const TITLE = { rods: () => t('lubricate.rods.title'), screws: () => t('lubricate.screws.title') }

/** The jobs, for the Toolhead card's menu. */
export const lubricateItems = () => LUBRICATE_JOBS.map((job) => ({ label: TITLE[job](), onSelect: () => openJob.set(job) }))

function age(done: number) {
  const { unit, count } = lubricateAge(done, printerNow())
  return unit === 'today' ? t('lubricate.age.today') : unit === 'days' ? t('lubricate.age.days', { count }) : t('lubricate.age.weeks', { count })
}

function lastDone(job: LubricateJob, { done }: JobRecord) {
  if (done == null) return t('lubricate.no_date')
  return job === 'rods' ? t('lubricate.rods.last', { age: age(done) }) : t('lubricate.screws.last', { age: age(done) })
}

/** The job's picture, following the printer while it's this job's, or at rest. */
function Picture({ job, state }: { job: LubricateJob; state?: Lubricate }) {
  const live = usePrinter((s) => (s.status.motion_report?.live_position as number[] | undefined) ?? null)
  const homed = usePrinter((s) => String(s.status.toolhead?.homed_axes ?? ''))
  const low = usePrinter((s) => (s.status.toolhead?.axis_minimum as number[] | undefined) ?? null)
  const high = usePrinter((s) => (s.status.toolhead?.axis_maximum as number[] | undefined) ?? null)
  const part = (axis: number, value: number) => {
    const from = axis === 2 ? 0 : (low?.[axis] ?? 0)
    return Math.min(1, Math.max(0, (value - from) / ((high?.[axis] ?? 1) - from || 1)))
  }
  const at = (axis: number, rest: number) => (state && live && homed.includes('xyz'[axis]) ? part(axis, live[axis]) : rest)
  // Getting ready moves the bed too, which greases nothing.
  const covered = state && state.moving !== 'ready' && (state.job === job || state[job].undo) ? state.covered : null
  const film = (axis: number, range: [number, number] | null | undefined): Stretch => (range ? [part(axis, range[0]), part(axis, range[1])] : null)
  return job === 'rods' ? <RodsView x={at(0, 0.5)} y={at(1, 0.5)} filmX={film(0, covered?.x)} filmY={film(1, covered?.y)} /> : <ScrewsView z={at(2, 0)} film={film(2, covered?.z)} />
}

function StopButton({ stopping, className = '' }: { stopping: boolean; className?: string }) {
  return (
    <button className={`btn ${className}`} disabled={stopping} onClick={() => attempt(() => client.call(LUBRICATE_STOP_METHOD))}>
      {stopping ? <Spinner size={14} /> : <Square size={14} />} {stopping ? t('tune.phase.stopping') : t('common.stop')}
    </button>
  )
}

/** Control's Lubricate tab. Its address can end in a job's name, which opens it, as Settings' search does. */
export function LubricateTab() {
  const state = useLubricate()
  const [, named] = useSubPath()
  useEffect(() => {
    const job = LUBRICATE_JOBS.find((j) => j === named)
    if (job) openJob.set(job)
  }, [named])
  if (!state) return null
  return (
    <div className="grid gap-3.5 md:grid-cols-2">
      {LUBRICATE_JOBS.map((job) => (
        <Card key={job} className="relative grid gap-3 hover:bg-hover">
          <Picture job={job} />
          <div className="flex items-center gap-2">
            {/* The whole card is this button, but for Stop. */}
            <button className="min-w-0 flex-1 border-0 bg-transparent p-0 text-left text-ink after:absolute after:inset-0" onClick={() => openJob.set(job)}>
              <span className="block text-[15px] font-bold">{TITLE[job]()}</span>
              <span className="block text-[12.5px] text-ink-3">{lastDone(job, state[job])}</span>
            </button>
            {state.moving && state.job === job ? <StopButton stopping={state.stopping} className="relative" /> : <ChevronRight size={18} className="text-ink-3" />}
          </div>
        </Card>
      ))}
    </div>
  )
}

/** The open job's dialog, for the page's end. It closes when a print starts or filament dries on the bed. */
export function LubricateHost() {
  const job = useStore(openJob, (j) => j)
  const offered = useLubricateOffered()
  const state = useLubricate()
  useEffect(() => {
    if (job && !offered) openJob.set(null)
  }, [job, offered])
  return job && offered && state ? <JobDialog key={job} job={job} state={state} /> : null
}

const MOVE_ICON = { ready: Play, spread: Play, down: ArrowDown, up: ArrowUp }
const moveLabel = (move: LubricateMove) => ({ ready: () => t('lubricate.get_ready'), spread: () => t('lubricate.rods.spread'), down: () => t('lubricate.screws.down'), up: () => t('lubricate.screws.up') })[move]()

function JobDialog({ job, state }: { job: LubricateJob; state: Lubricate }) {
  const ready = useKlippyReady()
  const [asking, setAsking] = useState(false)
  // From the press until Klipper answers, so a double click sends one move.
  const [busy, whileBusy] = useBusy()
  const record = state[job]
  const move = nextMove(state, job)
  const Icon = MOVE_ICON[move]
  const close = () => openJob.set(null)
  const go = () => {
    setAsking(false)
    void whileBusy(() => send(lubricateCommand(job, move)))
  }
  const how = move === 'ready' && !record.undo
    ? job === 'rods' ? t('lubricate.rods.before') : t('lubricate.screws.before')
    : job === 'rods' ? t('lubricate.rods.how') : t('lubricate.screws.how')
  const days: number[] = REMINDERS[job].some((d) => d === record.days) || !record.days ? [...REMINDERS[job]] : [...REMINDERS[job], record.days]
  return (
    <Dialog open onClose={close} title={TITLE[job]()}>
      <div className="grid gap-4">
        <div className="well rounded-xl px-4 py-3">
          <Picture job={job} state={state} />
        </div>
        <p className="text-[14.5px] leading-relaxed">{how}</p>
        <HotNotice />
        {asking && !state.moving ? (
          <div className="flex flex-wrap items-center gap-2">
            <span className="mr-auto text-[14.5px] font-semibold">{t('queue.plate.title')}</span>
            <button className="btn btn-lg" onClick={() => setAsking(false)}>
              {t('queue.plate.not_now')}
            </button>
            <button className="btn btn-primary btn-lg" disabled={!ready} onClick={go}>
              {t('lubricate.plate_yes')}
            </button>
          </div>
        ) : (
          <div className="flex flex-wrap items-center gap-3">
            {state.moving ? (
              <StopButton stopping={state.stopping} className="btn-lg" />
            ) : (
              <button className={`btn btn-lg ${record.undo ? '' : 'btn-primary'}`} disabled={!ready || busy} onClick={move === 'ready' ? () => setAsking(true) : go}>
                <Icon size={15} /> {moveLabel(move)}
              </button>
            )}
            <span className="text-ink-2">{t('lubricate.hands')}</span>
          </div>
        )}
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-line pt-3 text-[12.5px] text-ink-2">
          <span className={record.undo ? 'font-semibold text-good' : ''}>{lastDone(job, record)}</span>
          {!state.moving && (
            <button className="btn btn-sm" disabled={!ready} onClick={() => send(recordCommand(job, record.undo ? 'UNDO=1' : undefined))}>
              {record.undo ? t('lubricate.undo') : job === 'rods' ? t('lubricate.rods.already') : t('lubricate.screws.already')}
            </button>
          )}
          <label className="ml-auto flex items-center gap-2">
            {t('lubricate.reminder')}
            <select className="field w-auto! py-1!" value={record.days} disabled={!ready} onChange={(e) => send(recordCommand(job, `EVERY=${Number(e.target.value)}`))}>
              {days.map((d) => (
                <option key={d} value={d}>
                  {d % 7 ? t('lubricate.every_months', { count: Math.round(d / 30) }) : t('lubricate.every_weeks', { count: d / 7 })}
                </option>
              ))}
              <option value={0}>{t('common.never')}</option>
            </select>
          </label>
        </div>
      </div>
    </Dialog>
  )
}

/** Says when the nozzle or the bed is hot, where hands are about to go. */
function HotNotice() {
  const nozzle = Math.round(Number(useObject('extruder').temperature ?? 0))
  const bed = Math.round(Number(useObject('heater_bed').temperature ?? 0))
  if (nozzle < HOT && bed < HOT) return null
  return (
    <Notice tone="warn" icon={<TriangleAlert size={15} />}>
      {[nozzle >= HOT && t('lubricate.hot_nozzle', { temp: nozzle }), bed >= HOT && t('lubricate.hot_bed', { temp: bed })].filter(Boolean).join(' ')}
    </Notice>
  )
}

/** Home's line once a job is due, between prints, until it's done or skipped. */
export function LubricateLine() {
  const offered = useLubricateOffered()
  const ready = useKlippyReady()
  const state = useLubricate()
  const job = offered && state ? dueJob(state) : null
  if (!job || !state) return null
  const done = state[job].done
  const text = done == null
    ? job === 'rods' ? t('lubricate.rods.due') : t('lubricate.screws.due')
    : job === 'rods' ? t('lubricate.rods.home', { age: age(done) }) : t('lubricate.screws.home', { age: age(done) })
  return (
    <div className="-my-1 flex items-center gap-1 text-[12.5px] text-ink-3">
      <span className="min-w-0 flex-1">{text}</span>
      <button className="btn btn-sm btn-ghost" onClick={() => openJob.set(job)}>
        {TITLE[job]()}
      </button>
      <button className="iconbtn" title={t('lubricate.skip')} aria-label={t('lubricate.skip')} disabled={!ready} onClick={() => send(recordCommand(job, 'SKIP=1'))}>
        <X size={15} />
      </button>
    </div>
  )
}
