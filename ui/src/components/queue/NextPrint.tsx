// The next queued print on Home's print card. Between prints the card asks whether the build plate is clear, and only
// that answer starts a print from the queue. Not now leaves the next print on the card with the same start. While a
// print runs, the card shows what follows it. The VO screen asks the same (`screens/plate.rs`).
import { useCallback, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { ChevronRight, Play, RefreshCw, RotateCcw, SkipForward, X } from 'lucide-react'
import { Notice } from '../ui'
import { attempt } from '../toast'
import { PrintDialog } from '../PrintDialog'
import { BackupPicker, type BackupNeed } from './BackupPicker'
import { TakeFailed } from './OtherPrints'
import { Copies, PlateOf, QueueSlots, QueueThumb, QueueWarning, timeAndGrams } from './parts'
import { useBusy, useTicking } from '../../lib/browser'
import { displayName, fmtEta } from '../../lib/format'
import { session } from '../../lib/page'
import { href } from '../../lib/router'
import { qidiBoxSlotLabel } from '../../qidi/qidi-box'
import { useBox } from '../../state/box'
import { useFileMeta, type HistoryJob } from '../../state/files'
import { metaOfPlate } from '../../state/plates'
import { canStart, nextPrints, printName, queueCommands, type PrintQueue, type QueuedPrint } from '../../state/print-queue'
import { missingText, shortText, useQueueNeeds } from '../../state/print-queue-needs'
import { useKlippyReady, usePrinter } from '../../state/printer'
import { cancelTake, useTake } from '../../state/peers'
import { backupSource } from '../../state/runout'
import { t } from '../../i18n'

// ---- Not now ----

const NOT_NOW = 'vo-plate-not-now'
const readNotNow = () => {
  try {
    return session.getItem(NOT_NOW)
  } catch {
    return null
  }
}

/**
 * Whether the question was put off in this tab, for the print that ended last, which history names from its start on. The
 * next print to end asks again. Until history is read, what was put off stays so.
 */
export function usePlateNotNow(jobs: HistoryJob[] | null): [boolean, () => void] {
  const [putOff, setPutOff] = useState(readNotNow)
  const ended = jobs?.[0]?.job_id ?? ''
  const notNow = useCallback(() => {
    setPutOff(ended)
    try {
      session.setItem(NOT_NOW, ended)
    } catch {
      // Without storage it lasts until Home is left.
    }
  }, [ended])
  return [putOff != null && (jobs == null || putOff === ended), notNow]
}

// ---- parts ----

function QueueLink({ queue }: { queue: PrintQueue }) {
  return (
    <a className="-my-1 ml-auto inline-flex flex-none items-center gap-0.5 p-1 text-[12.5px] font-semibold text-accent-ink" href={href('history', 'queue')} title={t('queue.open')}>
      {t('queue.count', { count: queue.entries.reduce((sum, e) => sum + e.copies, 0) })}
      <ChevronRight size={14} />
    </a>
  )
}

function NextInfo({ queue, entry }: { queue: PrintQueue; entry: QueuedPrint }) {
  const meta = metaOfPlate(useFileMeta(entry.file), entry.plate)
  // When it would be done moves on with the clock.
  useTicking(true, 30_000)
  const line = [...timeAndGrams(meta), ...(meta?.estimated_time ? [t('queue.done_at', { time: fmtEta(meta.estimated_time) })] : [])]
  return (
    <div className="flex gap-3.5">
      <QueueThumb file={entry.file} meta={meta} size={88} />
      <div className="grid min-w-0 flex-1 content-start gap-1">
        <div className="flex items-center">
          <span className="lbl">{t('queue.next_print')}</span>
          <QueueLink queue={queue} />
        </div>
        <div className="line-clamp-2 text-[15px] leading-snug font-semibold wrap-anywhere" title={entry.file}>
          {displayName(entry.file)}
          <PlateOf n={entry.plate} />
          <Copies n={entry.copies} />
        </div>
        {line.length > 0 && <div className="num text-[12.5px] text-ink-3">{line.join(' · ')}</div>}
        <div className="mt-1">
          <QueueSlots entry={entry} />
        </div>
      </div>
    </div>
  )
}

/** Why a print can't start as it is, with Choose slots while its file is there. `name` says which print it is about. */
function CantStart({ entry, name, onChoose }: { entry: QueuedPrint; name?: string; onChoose: () => void }) {
  const box = useBox()
  const ready = useKlippyReady()
  if (canStart(entry)) return null
  const { problem, missing } = entry
  return (
    <QueueWarning
      action={
        problem !== 'file_missing' && (
          <button className="btn btn-sm" disabled={!ready} onClick={onChoose}>
            {t(!problem && missing.length === 1 ? 'queue.missing.choose_slot' : 'queue.missing.choose_slots')}
          </button>
        )
      }
    >
      {name && <span className="block font-semibold wrap-anywhere">{name}</span>}
      {problem
        ? t(`queue.problem.${problem}`)
        : missing.map((tool) => (
            <span key={tool} className="block">
              {missingText(entry, tool, box)}
            </span>
          ))}
    </QueueWarning>
  )
}

/** Chooses a slot's backup. Klipper takes one between prints, for a loaded slot. */
function BackupButton({ slot, change, onClick }: { slot: number; change: boolean; onClick: () => void }) {
  const offered = usePrinter((s) => backupSource(s.status.vo_box_runout_continue, slot).candidates != null)
  const ready = useKlippyReady()
  if (!offered) return null
  return (
    <button className="btn btn-sm" disabled={!ready} onClick={onClick}>
      {t(change ? 'queue.backup.change' : 'queue.backup.choose')}
    </button>
  )
}

/** Says when the running print's spool may not last. */
export function RunningSpool({ queue }: { queue: PrintQueue | null }) {
  return useQueueNeeds(queue).running?.short.map((need) => <QueueWarning key={need.slot}>{shortText(need, 1)}</QueueWarning>)
}

/** What the next print's spools may be short of, and the slots that take over from them. */
function Spools({ queue, entry, running }: { queue: PrintQueue; entry: QueuedPrint; running?: boolean }) {
  const needs = useQueueNeeds(queue).entries[entry.id]
  const [open, setOpen] = useState<BackupNeed | null>(null)
  const pick = (slot: number, need: number) => () => setOpen({ slot, need, name: printName(entry) })
  const short = canStart(entry) ? (needs?.short ?? []) : []
  // A warning that counts the backup says more than that it takes over.
  const takeovers = running || !canStart(entry) ? [] : (needs?.takeovers ?? []).filter((x) => !short.some((s) => s.slot === x.slot))
  return (
    <>
      {short.map((need) => (
        <QueueWarning key={need.slot} action={<BackupButton slot={need.slot} change={need.spools.length > 1} onClick={pick(need.slot, need.need)} />}>
          {shortText(need, entry.copies)}
        </QueueWarning>
      ))}
      {takeovers.map(({ slot, to, need }) => (
        <div key={slot} className="well flex items-center gap-2.5 rounded-xl px-3 py-2 text-[13px]">
          <RefreshCw size={16} className="flex-none text-ink-3" />
          <span className="min-w-0 flex-1">{t('queue.backup.takes_over', { to: qidiBoxSlotLabel(to), slot: qidiBoxSlotLabel(slot) })}</span>
          <BackupButton slot={slot} change onClick={pick(slot, need)} />
        </div>
      ))}
      {open && <BackupPicker {...open} takesOver={queue.takesOver[open.slot]?.[0]} onClose={() => setOpen(null)} />}
    </>
  )
}

/** The dialog for choosing a print's slots, a queued one's or, for the last print, one to start now. */
function useChooseSlots() {
  const [choosing, setChoosing] = useState<QueuedPrint | null>(null)
  const close = () => setChoosing(null)
  const dialog = choosing && (choosing.id === 'last' ? <PrintDialog filename={choosing.file} plate={choosing.plate} onClose={close} /> : <PrintDialog filename={choosing.file} entry={choosing} onClose={close} />)
  return [dialog, setChoosing] as const
}

/** Starts a print. Busy from the click until Klipper answers, so a second click sends nothing. */
function useStart() {
  const [busy, whileBusy] = useBusy()
  const ready = useKlippyReady()
  const start = async (id: string) => {
    if (busy) return
    await whileBusy(() => attempt(() => queueCommands.start(id)))
  }
  return { start, disabled: busy || !ready }
}

/** Print the last one again, by its name where the button has room for all of it. */
function AgainButton({ name, disabled, onClick }: { name: string; disabled: boolean; onClick: () => void }) {
  const button = useRef<HTMLButtonElement>(null)
  const label = useRef<HTMLSpanElement>(null)
  const full = t('queue.plate.again', { name })
  // The label that didn't fit, and the button's width that it would fit in.
  const [cut, setCut] = useState<{ full: string; width: number } | null>(null)
  const short = cut?.full === full ? cut : null
  useLayoutEffect(() => {
    const el = button.current
    const text = label.current
    if (!el || !text) return
    const fit = () => {
      if (short) {
        if (el.clientWidth >= short.width) setCut(null)
      } else if (text.scrollWidth > text.clientWidth) setCut({ full, width: el.clientWidth - text.clientWidth + text.scrollWidth })
    }
    fit()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(fit)
    observer.observe(el)
    return () => observer.disconnect()
  }, [full, short])
  return (
    <button ref={button} className="btn min-w-0 px-2.5!" title={full} disabled={disabled} onClick={onClick}>
      <RotateCcw size={14} className="flex-none" />
      <span ref={label} className="truncate">
        {short ? t('queue.plate.again_short') : full}
      </span>
    </button>
  )
}

/** Why a print that waited for the timelapse then didn't start, in Klipper's words. */
export const QueueError = ({ queue }: { queue: PrintQueue }) => (queue.error ? <Notice tone="bad">{queue.error}</Notice> : null)

// ---- the card ----

/** The question, with the print that ended above it and `children` below its answers. */
export function PlateQuestion({ queue, ended, onNotNow, children }: { queue: PrintQueue; ended?: ReactNode; onNotNow: () => void; children?: ReactNode }) {
  const { first, instead } = nextPrints(queue)
  const { start, disabled } = useStart()
  const [dialog, choose] = useChooseSlots()
  const { last } = queue
  if (!first) return null
  const again = last && canStart(last) ? last : null
  return (
    <section className="card grid grid-cols-1 content-start gap-3.5">
      {ended}
      <TakeFailed />
      <QueueError queue={queue} />
      <div className="text-[17px] font-bold">{t('queue.plate.title')}</div>
      <NextInfo queue={queue} entry={first} />
      <CantStart entry={first} onChoose={() => choose(first)} />
      <Spools queue={queue} entry={first} />
      <div data-home-print-actions className="grid grid-cols-1 gap-2">
        {canStart(first) ? (
          <button className="btn btn-primary btn-lg" disabled={disabled} onClick={() => start(first.id)}>
            <Play size={14} /> {t('queue.plate.start_next')}
          </button>
        ) : (
          instead && (
            <button className="btn btn-primary btn-lg whitespace-normal!" disabled={disabled} onClick={() => start(instead.id)}>
              <SkipForward size={14} className="flex-none" /> <span className="min-w-0 wrap-anywhere">{t('queue.plate.start_named', { name: printName(instead) })}</span>
            </button>
          )
        )}
        {last && !again && <CantStart entry={last} name={printName(last)} onChoose={() => choose(last)} />}
        <div className={`grid gap-2 ${again ? 'grid-cols-[minmax(0,1fr)_auto]' : 'grid-cols-1'}`}>
          {again && <AgainButton name={printName(again)} disabled={disabled} onClick={() => start(again.id)} />}
          <button className="btn" onClick={onNotNow}>
            {t('queue.plate.not_now')}
          </button>
        </div>
      </div>
      {children}
      {dialog}
    </section>
  )
}

/** The next print once the question was put off, with the start that says the plate is clear. */
export function NextPrint({ queue }: { queue: PrintQueue }) {
  const { first, instead } = nextPrints(queue)
  const { start, disabled } = useStart()
  const [dialog, choose] = useChooseSlots()
  if (!first) return null
  const starts = canStart(first) ? first : instead
  return (
    <div className="grid grid-cols-1 gap-3">
      <NextInfo queue={queue} entry={first} />
      <CantStart entry={first} onChoose={() => choose(first)} />
      <Spools queue={queue} entry={first} />
      {starts && (
        <button className="btn btn-primary btn-lg whitespace-normal!" disabled={disabled} onClick={() => start(starts.id)}>
          {starts === first ? <Play size={14} className="flex-none" /> : <SkipForward size={14} className="flex-none" />}
          <span className="min-w-0">
            {t('queue.plate.clear_start')}
            {/* Another than the one shown above. */}
            {starts !== first && <span className="block text-[12.5px] font-medium wrap-anywhere">{printName(starts)}</span>}
          </span>
        </button>
      )}
      {dialog}
    </div>
  )
}

/** The next print under a running one. */
export function NextRow({ queue }: { queue: PrintQueue }) {
  const entry = queue.entries[0]
  const meta = metaOfPlate(useFileMeta(entry?.file), entry?.plate)
  const [dialog, choose] = useChooseSlots()
  if (!entry) return null
  return (
    <div className="grid grid-cols-1 gap-2 border-t border-line pt-3">
      <div className="flex items-center">
        <span className="lbl">{t('queue.next')}</span>
        <QueueLink queue={queue} />
      </div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <QueueThumb file={entry.file} meta={meta} size={40} />
        <div className="min-w-0 flex-1 basis-32">
          <div className="truncate font-semibold" title={entry.file}>
            {printName(entry)}
            <Copies n={entry.copies} />
          </div>
          <div className="num text-[12.5px] text-ink-3">{timeAndGrams(meta).join(' · ')}</div>
        </div>
        <QueueSlots entry={entry} />
      </div>
      <CantStart entry={entry} onChoose={() => choose(entry)} />
      <Spools queue={queue} entry={entry} running />
      {dialog}
    </div>
  )
}

/** The confirmed print while the last one's timelapse is saved. It starts by itself once that is done. */
export function VideoWait({ queue, file, plate }: { queue: PrintQueue; file: string; plate?: number | null }) {
  const meta = metaOfPlate(useFileMeta(file), plate)
  const ready = useKlippyReady()
  const [busy, whileBusy] = useBusy()
  // Klipper starts it in a few seconds then, so there's nothing left to skip.
  const [skipped, setSkipped] = useState(false)
  // One from another printer goes back there.
  const taken = useTake()?.stage === 'starting'
  const send = async (command: () => Promise<unknown>) => {
    if (busy) return false
    return whileBusy(async () => (await attempt(async () => (await command(), true))) === true)
  }
  const saved = queue.saving ?? 100
  return (
    <section className="card grid grid-cols-1 content-start gap-3.5">
      <div className="text-[17px] font-bold">{t('queue.video.title')}</div>
      <div className="flex items-center gap-3.5">
        <QueueThumb file={file} meta={meta} size={88} />
        <div className="grid min-w-0 flex-1 gap-1">
          <span className="lbl">{t('queue.next_print')}</span>
          <div className="line-clamp-2 text-[15px] leading-snug font-semibold wrap-anywhere" title={file}>
            {printName({ file, plate })}
          </div>
          <div className="text-[12.5px] text-ink-3">{t('queue.video.waits')}</div>
        </div>
      </div>
      <div className="flex items-center gap-3">
        <div className="bar flex-1" role="progressbar" aria-label={t('queue.video.title')} aria-valuemin={0} aria-valuemax={100} aria-valuenow={saved}>
          <i style={{ width: `${saved}%` }} />
        </div>
        <span className="num text-[12.5px] font-semibold">{saved}%</span>
      </div>
      <div data-home-print-actions className="flex flex-wrap gap-2">
        {!skipped && (
          <button className="btn flex-auto" disabled={busy || !ready} onClick={async () => (await send(queueCommands.startWithoutVideo)) && setSkipped(true)}>
            <Play size={14} /> {t('queue.video.skip')}
          </button>
        )}
        <button className="btn flex-auto" disabled={busy || !ready} onClick={() => send(taken ? cancelTake : queueCommands.stopWaiting)}>
          <X size={14} /> {t('common.cancel')}
        </button>
      </div>
    </section>
  )
}
