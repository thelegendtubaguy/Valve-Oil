import { Fragment, useCallback, useLayoutEffect, useMemo, useState } from 'react'
import { Layers, Loader2, Pause, Play, RotateCcw, SlidersHorizontal, Spline, X } from 'lucide-react'
import { HoldButton, Notice, confirm } from '../components/ui'
import { LubricateLine } from '../components/lubricate/Lubricate'
import { DropZone } from '../components/Upload'
import { PrintDialog } from '../components/PrintDialog'
import { lastPrintText } from '../components/history/logic'
import { TuneDialog } from '../components/printing/TunePanel'
import { NextPrint, NextRow, PlateQuestion, QueueError, RunningSpool, VideoWait, usePlateNotNow } from '../components/queue/NextPrint'
import { OtherPrints, TakeFailed, TakeProgress } from '../components/queue/OtherPrints'
import { PrintMoreButton } from '../components/queue/PrintMore'
import { ExcludeObjectsButton } from '../components/printing/ExcludeObjects'
import { PauseAtLayerButton } from '../components/printing/PauseAtLayer'
import { RunoutContinue } from '../components/printing/RunoutContinue'
import { PauseReason } from '../components/printing/PauseReason'
import { MeasuringFilament } from '../components/printing/MeasuringFilament'
import { StartStages } from '../components/printing/StartStages'
import { StartSpoolChoice } from '../components/printing/StartSpoolChoice'
import { DryRunning, Stat } from '../components/home-deck/BedDry'
import { attempt } from '../components/toast'
import { client, useKlippyReady, usePrinter } from '../state/printer'
import { betweenPrints, isActive, jobProgress, remainingSeconds, useAutoCancelled, useBedDry, useBedDryHome, useJob, usePauseReason, usePrintSchedule, useResuming, useRunout, useScheduleNotice, useStartSpoolChoice, useStartStages } from '../state/job'
import { PRINT_SCHEDULE_CANCEL, PRINT_SCHEDULE_DISMISS, type PrintSchedule, type ScheduleNotice } from '../state/print-schedule'
import { printedFileGone, thumbnailUrl, useFileMeta, useGcodesFile, useHistory, type HistoryJob } from '../state/files'
import { metaOfPlate } from '../state/plates'
import type { OtherQueue } from '../state/other-queues'
import { useOtherQueues, useTake } from '../state/peers'
import { usePrintQueue, type PrintQueue } from '../state/print-queue'
import { discardPowerLoss, resumeAllowedNow, resumePowerLoss, useNeedsFilament, usePowerLossOffer, type PowerLossOffer } from '../state/power-loss'
import { useBusy } from '../lib/browser'
import { displayName, fmtDayTime, fmtDuration, fmtEta, fmtLength } from '../lib/format'
import { normalizeQidiColor } from '../qidi/qidi-box'
import { HomeLayout, hasSpoolman } from '../dashboard/home/layout'
import { HomeSession, homeSize } from '../dashboard/home/model'
import { useHomeEditor } from '../dashboard/home/editor/useHomeEditor'
import { setHomeInteraction } from '../lib/home-interaction'
import { useBox, useBoxBusy } from '../state/box'
import { retryOffered } from '../state/runout'
import { t } from '../i18n'
import { tr } from '../i18n/rich'
import { send } from '../components/control/common'
import { usePressureCurve } from '../components/control/PressureCurve'

const homeSession = new HomeSession()
export function HomeScreen() {
  const [width, setWidth] = useState(0)
  const size = homeSize(width)
  const connection = usePrinter((s) => `${s.conn}/${s.klippy}`)
  const printEvent = usePrinter((s) => `${s.status.print_stats?.filename ?? ''}/${s.status.print_stats?.state ?? 'standby'}/${!!s.status.vo_box_runout_continue}/${!!s.status.vo_start_spool_choice}`)
  const printState = usePrinter((s) => s.status.print_stats?.state)
  // A dry runs only between prints, and a finished print's card gives way to it until it ends.
  const drying = useBedDry() != null
  const showJob = usePrinter((s) => !!s.status.print_stats?.filename && (s.status.print_stats?.state ?? 'standby') !== 'standby') && !drying
  const jobs = useHistory(500)
  const offer = usePowerLossOffer(showJob ? null : jobs?.[0])
  const busy = useBoxBusy()
  const spoolman = usePrinter(hasSpoolman)
  const onWidthChange = useCallback((next: number) => setWidth((old) => old === next ? old : next), [])
  const hook = useHomeEditor({
    session: homeSession, size, width,
    safety: { ready: connection === 'open/ready', eventKey: `${connection}/${printEvent}`, busy,
      attention: printState === 'paused' ? t('common.paused') : offer ? t('home.power_loss.title') : undefined },
    capabilities: { spoolman },
    onBeforeSpatialEdit: (bounds) => homeSession.materialize(bounds),
  })
  useLayoutEffect(() => {
    setHomeInteraction(hook.editing, hook.requestLeave)
    return () => setHomeInteraction(false, null)
  }, [hook.editing, hook.requestLeave])
  return <>{hook.menu}<HomeLayout size={size} jobs={jobs} view={hook.view} resolved={hook.resolved}
    activeView={hook.activeView} activeTabs={hook.activeTabs} editor={hook.editor} actions={hook.controls}
    onWidthChange={onWidthChange} onMeasure={hook.controller.setMeasurements} renderPrint={() => <PrintCard jobs={jobs} offer={offer} />} /></>
}

/**
 * Home's print card. A running print comes first, then a dry, then the offer to resume an interrupted print. With
 * prints queued, the question about the build plate follows, and with none the last print shows as it ended, with what
 * waits on other printers. One of those on its way here takes the card until it starts.
 */
export function PrintCard({ jobs, offer }: { jobs: HistoryJob[] | null; offer: PowerLossOffer | null | undefined }) {
  const queue = usePrintQueue()
  const [state, hasJob] = usePrinter((s) => [s.status.print_stats?.state ?? 'standby', !!s.status.print_stats?.filename] as const)
  const drying = useBedDry() != null
  const [notNow, putOff] = usePlateNotNow(jobs)
  const showJob = hasJob && state !== 'standby' && !drying
  // Until it's known whether an interrupted print can be resumed, nothing is asked that would come after its resume.
  const asked = queue && !drying && offer === null && betweenPrints(state) && (showJob || jobs != null) ? queue : null
  const others = useOtherQueues(!!asked && !asked.entries.length)
  const take = useTake()
  if (asked?.waiting) return <VideoWait queue={asked} file={asked.waiting.file} plate={asked.waiting.plate} />
  if (take && take.stage !== 'failed' && betweenPrints(state)) return <TakeProgress />
  if (asked?.entries.length && !notNow)
    return (
      <PlateQuestion queue={asked} ended={showJob && <EndedPrint />} onNotNow={putOff}>
        <Scheduled />
        <DropZone className="py-3!" />
      </PlateQuestion>
    )
  return showJob ? <JobCard queue={queue} others={others} /> : <ReadyCard jobs={jobs} offer={offer ?? null} queue={asked} others={others} />
}

/** The print that just ended, in a line above the question. Not now shows the rest of it. */
function EndedPrint() {
  const job = useJob()
  const status = { complete: t('home.job.finished'), cancelled: t('home.job.cancelled'), error: t('home.job.error') }[job.state as 'complete' | 'cancelled' | 'error']
  const stats = [fmtDuration(job.printDuration), ...(job.filamentUsed > 0 ? [fmtLength(job.filamentUsed)] : [])]
  return (
    <>
      <div className="lbl wrap-anywhere" title={job.filename}>
        <span className={job.state === 'error' ? 'text-bad' : ''}>{status}</span> · {displayName(job.filename)} · <span className="num">{stats.join(' · ')}</span>
      </div>
      {job.message && <Notice tone={job.state === 'error' ? 'bad' : 'warn'} icon={false}>{job.message}</Notice>}
    </>
  )
}

/** A file's name, which wraps after its separators, and inside a word only when the word is longer than the line. */
const breakable = (name: string) => name.split(/([_.-]+)/).map((part, i) => (i % 2 ? <Fragment key={i}>{part}<wbr /></Fragment> : part))

// ---- the current or last job ----
const CHIP = 'chip cursor-pointer border-0 hover:bg-hover'

const cancelPrint = () => attempt(() => client.print('cancel'))

// Holding Cancel cancels at once; a tap asks first, so a press that doesn't know about holding isn't ignored.
async function confirmCancel() {
  if (await confirm({ title: t('home.job.cancel_confirm_title'), body: t('home.job.cancel_confirm_body'), confirm: t('home.job.cancel_confirm'), dismiss: t('home.job.keep_printing'), danger: true })) cancelPrint()
}

const NO_QUEUES: OtherQueue[] = []

export function JobCard({ queue = null, others = NO_QUEUES }: { queue?: PrintQueue | null; others?: OtherQueue[] }) {
  const job = useJob()
  // The file in the gcodes root, also for a print QIDI's power-loss resume restarted from its copy outside it.
  const file = useGcodesFile(job.filename)
  const fileMeta = useFileMeta(file)
  const meta = useMemo(() => metaOfPlate(fileMeta, job.plate), [fileMeta, job.plate])
  const [tune, setTune] = useState(false)
  // From the click until Klipper reports the RESUME, so the button doesn't wait on the next status.
  const [resumeSent, setResumeSent] = useState(false)
  const reported = useResuming()
  const resuming = job.state === 'paused' ? (reported ?? (resumeSent ? { heating: false, target: 0 } : null)) : null
  const runout = useRunout()
  const box = useBox()
  // After a runout the job card's Resume carries on from the tool's slot, and shows only while that can help.
  const retry = !runout || retryOffered(runout, box)
  const pause = usePauseReason()
  const curve = usePressureCurve()
  const pa = usePrinter((s) => (typeof s.status.extruder?.pressure_advance === 'number' ? s.status.extruder.pressure_advance : null))
  const spoolChoice = useStartSpoolChoice()
  // While the print start runs, its stages stand in for the progress, which hasn't begun.
  const stages = useStartStages()
  // After a reconnect the card shows the last state until Klipper answers; its buttons wait for that.
  const ready = useKlippyReady()
  const resume = async () => {
    if (resuming) return
    setResumeSent(true)
    try {
      await attempt(() => client.print('resume'))
    } finally {
      setResumeSent(false)
    }
  }
  const p = jobProgress(job)
  const remaining = remainingSeconds(job, meta)
  const thumb = file ? thumbnailUrl(file, meta, 200) : null
  const colors = (meta?.filament_colors ?? []).map(normalizeQidiColor)
  const types = (meta?.filament_type ?? '').split(';').map((t) => t.trim())
  const finished = job.state === 'complete' || job.state === 'cancelled' || job.state === 'error'
  const statusText = {
    printing: stages ? t('home.job.starting') : t('home.job.now_printing'),
    // In the status line, not a row of its own, so the card stays about as tall when Resume is pressed.
    paused: resuming ? (resuming.heating ? t('home.job.resuming_heating', { target: resuming.target }) : t('home.job.resuming_purging')) : t('common.paused'),
    complete: t('home.job.finished'),
    cancelled: t('home.job.cancelled'),
    error: t('home.job.error'),
    standby: '',
  }[job.state]
  // The bar and the thumbnail move in steps of a tenth of a percent, too small to see. Without M73 the progress moves
  // every status, and each move would restart their transitions, laying the page out every frame for the whole print.
  const fill = job.state === 'complete' ? 1 : Math.floor(p * 1000) / 1000
  const barFill = Math.floor(p * 1000) / 1000

  return (
    <section className="card grid content-start gap-3.5 @container">
      <TakeFailed />
      <div className="flex gap-3.5">
        <div className="relative grid h-[104px] w-[104px] flex-none place-items-center @max-[300px]:h-18 @max-[300px]:w-18 overflow-hidden rounded-xl well">
          {thumb ? (
            <>
              <img src={thumb} alt="" className="max-h-[90%] max-w-[90%] object-contain opacity-35 grayscale" />
              {/* The printed part of the thumbnail fills in from the bottom as the print progresses. */}
              <img src={thumb} alt="" className="absolute max-h-[90%] max-w-[90%] object-contain transition-[clip-path] duration-700" style={{ clipPath: `inset(${(1 - fill) * 100}% 0 0 0)` }} />
            </>
          ) : (
            <Layers size={28} className="text-ink-3" />
          )}
        </div>
        <div className="grid min-w-0 content-start gap-1">
          <div className={`lbl ${resuming ? 'shimmer' : job.state === 'paused' ? 'text-warn!' : job.state === 'error' ? 'text-bad!' : ''}`}>
            {statusText}
          </div>
          <div className="line-clamp-2 text-[15px] leading-snug font-semibold wrap-anywhere" title={job.filename}>
            {breakable(displayName(job.filename))}
          </div>
          <div className="mt-0.5 flex flex-wrap gap-1">
            {colors.map((c, i) =>
              types[i] || c ? (
                <span key={i} className="chip">
                  {c && <span className="swatch" style={{ background: c }} />}
                  {types[i] || `T${i}`}
                </span>
              ) : null,
            )}
          </div>
        </div>
      </div>
      {job.message && job.state !== 'printing' && !resuming && <Notice tone={job.state === 'error' ? 'bad' : 'warn'} icon={false}>{job.message}</Notice>}
      {(runout || pause || spoolChoice) && <div data-home-print-priority className="grid gap-3">
        {runout && <RunoutContinue runout={runout} resuming={!!resuming} />}
        {pause && <PauseReason pause={pause} resuming={!!resuming} onResume={resume} />}
        {spoolChoice && <StartSpoolChoice resuming={!!resuming} onResume={resume} />}
      </div>}
      {!finished ? (
        <>
          <MeasuringFilament />
          {!runout && <RunningSpool queue={queue} />}
          {stages ? (
            <StartStages stages={stages} />
          ) : (
            <>
              <div className="flex items-end justify-between gap-3">
                <div className="big num text-[38px]!">
                  {Math.floor(p * 100)}
                  <span className="text-[18px] text-ink-3">%</span>
                </div>
                {job.totalLayers != null && (
                  <div className="num pb-1 text-right text-ink-2">
                    <Layers size={12} className="mr-1 inline" />
                    {job.currentLayer ?? 0} / {job.totalLayers}
                  </div>
                )}
              </div>
              <div className={`bar -mt-1.5 ${job.state === 'printing' || resuming ? 'live' : ''}`}>
                <i style={{ width: `${barFill * 100}%` }} />
              </div>
              <div className="grid grid-cols-3 gap-2">
                <Stat label={t('home.job.remaining')} value={fmtDuration(remaining)} />
                <Stat label={t('home.job.done_at')} value={fmtEta(remaining)} />
                <Stat label={t('home.job.elapsed')} value={fmtDuration(job.totalDuration)} />
              </div>
            </>
          )}
          <div data-home-print-actions className="job-actions">
            {resuming ? (
              <button className="btn btn-primary btn-lg px-2!" disabled>
                <Loader2 size={14} className="spin" /> {t('home.job.resuming_button')}
              </button>
            ) : spoolChoice || pause || !retry || (job.state === 'paused' && box.waitingForFilament) ? null : job.state === 'paused' ? (
              // The start's spool question and the pause card above have their own resume, and the printer refuses one
              // while the external spool's load waits for filament.
              <button className="btn btn-primary btn-lg px-2!" disabled={!ready} onClick={resume}>
                <Play size={14} /> {t('home.job.resume')}
              </button>
            ) : (
              <button className="btn btn-lg px-2!" disabled={!ready} onClick={() => attempt(() => client.print('pause'))}>
                <Pause size={14} /> {t('common.pause')}
              </button>
            )}
            <button className="btn btn-lg px-2!" disabled={!ready} onClick={() => setTune(true)}>
              <SlidersHorizontal size={14} /> {t('home.tune.title')}
            </button>
            <HoldButton className="btn-lg px-2!" disabled={!ready} onHold={cancelPrint} onTap={confirmCancel}>
              <X size={14} /> {tr('home.job.cancel_hold', {}, { hint: (c) => <span className="hidden text-[11.5px] font-medium opacity-80 @min-[400px]:inline">{c}</span> })}
            </HoldButton>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {[t('home.job.speed', { pct: Math.round(job.speedFactor * 100) }), t('home.job.flow', { pct: Math.round(job.extrudeFactor * 100) })].map((label, i) => (
              <button key={i} className={CHIP} disabled={!ready} onClick={() => setTune(true)}>
                {label}
              </button>
            ))}
            <button className={`num ${CHIP}`} disabled={!ready} onClick={() => setTune(true)}>
              Z {job.zOffset >= 0 ? '+' : ''}
              {job.zOffset.toFixed(3)}
            </button>
            {/* Whose pressure advance prints: the filament's, measured on this printer, or the print file's value. */}
            {curve != null ? (
              <button className="chip tone-accent cursor-pointer border-0 font-semibold" title={t('control.extruder.curve_ignores_file')} disabled={!ready} onClick={() => setTune(true)}>
                <Spline size={12} /> {t('home.job.measured_pa')}
              </button>
            ) : (
              pa != null && (
                <button className={`num ${CHIP}`} title={t('control.extruder.pressure_advance')} disabled={!ready} onClick={() => setTune(true)}>
                  {/* i18n-ignore: PA is pressure advance, which stays in English */}
                  PA {pa.toFixed(3)}
                </button>
              )
            )}
            <span className="flex-1" />
            <ExcludeObjectsButton className={CHIP} />
            <PauseAtLayerButton className={CHIP} />
            {isActive(job.state) && <PrintMoreButton file={file} className={CHIP} />}
          </div>
          {queue && <NextRow queue={queue} />}
        </>
      ) : (
        <>
          <div className="grid grid-cols-3 gap-2">
            <Stat label={t('home.job.printing')} value={fmtDuration(job.printDuration)} />
            <Stat label={t('common.filament')} value={job.filamentUsed > 0 ? fmtLength(job.filamentUsed) : meta?.filament_total ? fmtLength(meta.filament_total) : '—'} />
            <Stat label={t('home.job.slicer')} value={meta?.estimated_time ? fmtDuration(meta.estimated_time) : '—'} />
          </div>
          <div className="grid grid-cols-2 gap-2">
            <ReprintButton filename={job.filename} />
            <button className="btn" disabled={!ready} onClick={() => send('SDCARD_RESET_FILE')}>
              {t('common.done')}
            </button>
          </div>
          {!queue?.entries.length && <LubricateLine />}
          {queue && <QueueError queue={queue} />}
          {!!queue?.entries.length && (
            <div className="border-t border-line pt-3.5">
              <NextPrint queue={queue} />
            </div>
          )}
          <OtherPrints queues={others} />
        </>
      )}
      <Scheduled className="border-t border-line pt-3" />
      {tune && <TuneDialog onClose={() => setTune(false)} />}
    </section>
  )
}

// ---- between prints ----
// A name with its button beside it, or under it, as wide as the card, where the name would get too little room.
const BESIDE = 'flex flex-wrap items-center gap-2 [&>.btn]:flex-[1_0_auto]'
const BESIDE_TEXT = 'min-w-0 flex-[999_1_160px]'

export function ReadyCard({ jobs, offer, queue = null, others = NO_QUEUES }: { jobs: HistoryJob[] | null; offer: PowerLossOffer | null; queue?: PrintQueue | null; others?: OtherQueue[] }) {
  const last = jobs?.[0]
  const autoCancelled = useAutoCancelled(last)
  // While filament dries on the bed, the dry stands in for the last print and the interrupted one, which can't start.
  const drying = useBedDry() != null
  // A scheduled print, or why one didn't start, stands in for the last print, and shows below a dry or an interrupted one.
  const schedule = usePrintSchedule()
  const notice = useScheduleNotice()
  const scheduled = schedule || notice
  return (
    <section className="card grid grid-cols-1 content-start gap-3">
      <TakeFailed />
      {queue && <QueueError queue={queue} />}
      {!!queue?.entries.length && (
        <div className="border-b border-line pb-3">
          <NextPrint queue={queue} />
        </div>
      )}
      {scheduled && !drying && !offer ? null : <div>
        <div className={`lbl ${offer && !drying ? 'text-warn!' : ''}`}>{drying ? t('home.dry.drying') : offer ? t('home.power_loss.title') : t('home.ready.title')}</div>
        {drying ? (
          <DryRunning />
        ) : offer ? (
          <PowerLossResume offer={offer} />
        ) : last ? (
          <div className={`mt-1 ${BESIDE}`}>
            <div className={BESIDE_TEXT}>
              <div className="truncate font-semibold" title={last.filename}>
                {displayName(last.filename)}
              </div>
              <div className="text-[12.5px] text-ink-3">
                {lastPrintText(last, autoCancelled)}
              </div>
            </div>
            <ReprintButton filename={last.filename} started={last.start_time} small />
          </div>
        ) : jobs === null ? (
          // Until history arrives, the room the last print takes, so the card doesn't grow as the page loads.
          <div className={`invisible mt-1 ${BESIDE}`} aria-hidden="true">
            <div className={`h-[39px] ${BESIDE_TEXT}`} />
            <span className="btn btn-sm">{t('home.job.print_again')}</span>
          </div>
        ) : (
          <div className="mt-1 text-ink-2">{t('home.ready.empty')}</div>
        )}
      </div>}
      <Scheduled />
      <OtherPrints queues={others} />
      {/* It gives way to a question about an interrupted print or a queued one. */}
      {!offer && !queue?.entries.length && <LubricateLine />}
      <DropZone className="py-3!" />
    </section>
  )
}

// A print a power cut or a Klipper stop interrupted, offered for resuming as QIDI's touchscreen offers it.
function PowerLossResume({ offer }: { offer: PowerLossOffer }) {
  const [busy, whileBusy] = useBusy()
  const needsFilament = useNeedsFilament()
  const ready = useKlippyReady()
  // Busy from the first click until the call ends, so a double click can't send two resumes.
  const run = async (ask: () => Promise<boolean>, action: () => Promise<unknown>) => {
    if (busy) return
    await whileBusy(async () => {
      if (await ask()) await attempt(action)
    })
  }
  const resume = () =>
    run(
      () =>
        confirm({
          title: t('home.power_loss.resume_title'),
          body: t('home.power_loss.resume_body', { layer: offer.layer }),
          confirm: t('home.power_loss.resume'),
          validate: () => (resumeAllowedNow() ? null : t('home.power_loss.busy')),
        }),
      () => resumePowerLoss(offer),
    )
  const discard = () =>
    run(
      () => confirm({ title: t('home.power_loss.discard_title'), body: t('home.power_loss.discard_body'), confirm: t('home.power_loss.discard'), danger: true }),
      () => discardPowerLoss(offer),
    )
  return (
    <div data-home-print-priority className="mt-1 grid gap-2.5">
      <div className="min-w-0">
        <div className="truncate font-semibold" title={offer.filename}>
          {displayName(offer.filename)}
        </div>
        <div className="text-[12.5px] text-ink-3">{t('home.power_loss.stopped', { layer: offer.layer })}</div>
        {needsFilament && <div className="text-[12.5px] text-warn">{t('home.power_loss.load_first')}</div>}
      </div>
      {/* Side by side, each on its own line when the language's labels don't fit. */}
      <div className="flex flex-wrap gap-2">
        <button className="btn btn-primary flex-auto" disabled={busy || needsFilament || !ready} onClick={resume}>
          <Play size={14} /> {t('home.power_loss.resume')}
        </button>
        <button className="btn flex-auto" disabled={busy} onClick={discard}>
          <X size={14} /> {t('home.power_loss.discard')}
        </button>
      </div>
    </div>
  )
}

/** The scheduled print, or why one didn't start, and nothing without either. */
function Scheduled({ className }: { className?: string }) {
  const schedule = usePrintSchedule()
  const notice = useScheduleNotice()
  if (!schedule && !notice) return null
  return (
    <div className={className}>
      <ScheduledPrint schedule={schedule} notice={notice} />
    </div>
  )
}

// The print scheduled to start later, with Cancel schedule, or why the printer dropped one, until dismissed.
function ScheduledPrint({ schedule, notice }: { schedule: PrintSchedule | null; notice: ScheduleNotice | null }) {
  const [busy, whileBusy] = useBusy()
  const ready = useKlippyReady()
  // Busy from the click until Klipper answers, so a double click sends one command.
  const run = async (command: string) => {
    if (busy) return
    await whileBusy(() => send(command))
  }
  if (schedule) {
    return (
      <div>
        <div className="lbl">{t('home.schedule.title')}</div>
        <div className={`mt-1 ${BESIDE}`}>
          <div className={BESIDE_TEXT}>
            <div className="truncate font-semibold" title={schedule.file}>
              {displayName(schedule.file)}
            </div>
            <div className="text-[12.5px] text-ink-3">{t(schedule.joinsQueue ? 'queue.schedule_joins' : 'home.schedule.starts', { time: fmtDayTime(schedule.at) })}</div>
          </div>
          <button className="btn btn-sm" disabled={busy || !ready} onClick={() => run(PRINT_SCHEDULE_CANCEL)}>
            <X size={13} /> {t('home.schedule.cancel')}
          </button>
        </div>
      </div>
    )
  }
  if (!notice) return null
  const reason = notice.reason === 'missed' ? t('home.schedule.missed') : notice.message
  return (
    <div>
      <div className="lbl text-warn!">{t('home.schedule.title')}</div>
      <div className={`mt-1 ${BESIDE}`}>
        <div className={BESIDE_TEXT}>
          <div className="font-semibold break-words" title={notice.file}>
            {t('home.schedule.not_started', { file: displayName(notice.file), time: fmtDayTime(notice.at) })}
          </div>
          {reason && <div className="text-[12.5px] text-ink-3">{reason}</div>}
        </div>
        <button className="btn btn-sm" disabled={busy || !ready} onClick={() => run(PRINT_SCHEDULE_DISMISS)}>
          {t('common.ok')}
        </button>
      </div>
    </div>
  )
}

function ReprintButton({ filename, started, small }: { filename: string; started?: number; small?: boolean }) {
  const [open, setOpen] = useState(false)
  // QIDI's power-loss resume names its own copy of the file, which starting a print of would delete; print the original.
  const file = useGcodesFile(filename)
  // Hidden once the file is deleted, or replaced since the print started, which would print another.
  const meta = useFileMeta(file)
  const { printStart } = useBedDryHome()
  const ready = useKlippyReady()
  // Only the plate that printed, of a file with several.
  const last = usePrintQueue()?.last
  if (!file || printedFileGone(meta, started) || !printStart) return null
  return (
    <>
      <button className={`btn ${small ? 'btn-sm' : 'btn-primary'}`} disabled={!ready} onClick={() => setOpen(true)}>
        <RotateCcw size={small ? 13 : 14} /> {t('home.job.print_again')}
      </button>
      {open && <PrintDialog filename={file} plate={last?.file === file ? last.plate : null} onClose={() => setOpen(false)} />}
    </>
  )
}
