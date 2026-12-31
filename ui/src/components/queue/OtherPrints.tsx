// Prints queued on paired printers of this model, which this printer can print while it is free: under Home's last print
// while its own queue is empty, and below its own on the Queue tab. One goes through the print dialog, and then shows here
// until it has started or didn't. The VO screen shows the same.
import { useState } from 'react'
import { ChevronRight, Play, X } from 'lucide-react'
import { Notice, Spinner } from '../ui'
import { attempt } from '../toast'
import { PrintDialog } from '../PrintDialog'
import { Copies, Picture, PlateOf, PrinterSwatch, timeAndGrams } from './parts'
import { useBusy } from '../../lib/browser'
import { displayName } from '../../lib/format'
import { href } from '../../lib/router'
import { useBedDryHome } from '../../state/job'
import { otherTypes, type OtherPrint, type OtherQueue } from '../../state/other-queues'
import { cancelTake, dismissTake, otherPicture, useTake } from '../../state/peers'
import type { PairedPrinter } from '../../state/peers-model'
import { usePrintQueue } from '../../state/print-queue'
import { useKlippyReady } from '../../state/printer'
import { t } from '../../i18n'

export const OtherThumb = ({ printer, print }: { printer: PairedPrinter; print: OtherPrint }) => <Picture src={otherPicture(printer.id, print)} size={44} />

/** Opens the print dialog. Not while another print is on its way here, or filament dries on the bed. */
export function PrintHereButton({ printer, print }: { printer: PairedPrinter; print: OtherPrint }) {
  const take = useTake()
  const ready = useKlippyReady()
  const { printStart } = useBedDryHome()
  const [open, setOpen] = useState(false)
  if (!printStart || (take && take.stage !== 'failed')) return null
  return (
    <>
      <button className="btn btn-sm flex-none" disabled={!ready} onClick={() => setOpen(true)}>
        <Play size={13} /> {t('queue.other.print_here')}
      </button>
      {open && <PrintDialog filename={print.file} other={{ printer, print }} onClose={() => setOpen(false)} />}
    </>
  )
}

const HOME_PRINTS = 3

/** The other printers' prints under Home's last print. */
export function OtherPrints({ queues }: { queues: OtherQueue[] }) {
  return queues.map(({ printer, prints }) => (
    <div key={printer.id} className="grid grid-cols-1 gap-2.5 border-t border-line pt-3">
      <div className="flex items-center gap-1.5">
        <PrinterSwatch printer={printer} />
        <span className="lbl min-w-0 truncate">{t('queue.other.waiting', { name: printer.name })}</span>
        <a className="-my-1 ml-auto inline-flex flex-none items-center gap-0.5 p-1 text-[12.5px] font-semibold text-accent-ink" href={href('history', 'queue')} title={t('queue.open')}>
          {t('queue.title')}
          <ChevronRight size={14} />
        </a>
      </div>
      {prints.slice(0, HOME_PRINTS).map((print) => (
        <div key={print.id} className="flex items-center gap-3">
          <OtherThumb printer={printer} print={print} />
          <div className="min-w-0 flex-1">
            <div className="flex font-semibold" title={print.file}>
              <span className="truncate">{displayName(print.file)}</span>
              <PlateOf n={print.plate} />
              <Copies n={print.copies} />
            </div>
            <div className="num truncate text-[12.5px] text-ink-3">{[...timeAndGrams(print.meta).slice(0, 1), ...otherTypes(print)].join(' · ')}</div>
          </div>
          <PrintHereButton printer={printer} print={print} />
        </div>
      ))}
    </div>
  ))
}

/** Why another printer's print didn't start here, until it's closed. */
export function TakeFailed() {
  const take = useTake()
  const [busy, whileBusy] = useBusy()
  if (take?.stage !== 'failed') return null
  const { file, name, reason, message } = take
  return (
    <Notice tone="bad" onClose={() => void (busy || whileBusy(() => attempt(dismissTake)))}>
      <span className="block font-semibold">{t('queue.other.failed', { file: displayName(file) })}</span>
      {message || t(`queue.other.reason.${reason ?? 'stopped'}`, { name })}
    </Notice>
  )
}

/** Another printer's print on its way here, or nothing without one. */
export function TakeProgress() {
  const take = useTake()
  const queue = usePrintQueue()
  const [busy, whileBusy] = useBusy()
  if (!take || take.stage === 'failed') return null
  const { stage, name, file } = take
  const title = t(`queue.other.${stage}`, { name })
  const pct = Math.floor(take.progress * 100)
  return (
    <section className="card grid grid-cols-1 content-start gap-3.5">
      <div className="flex items-center gap-2.5 text-[17px] font-bold" role="status">
        <Spinner size={18} className="flex-none text-accent-ink" />
        <span className="min-w-0 wrap-anywhere">{title}</span>
      </div>
      <div className="min-w-0">
        <div className="truncate font-semibold" title={file}>
          {displayName(file)}
        </div>
        {queue?.waiting && <div className="text-[12.5px] text-ink-3">{t('queue.video.waits')}</div>}
      </div>
      {stage === 'copying' && (
        <div className="flex items-center gap-3">
          <div className="bar flex-1" role="progressbar" aria-label={title} aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}>
            <i style={{ width: `${pct}%` }} />
          </div>
          <span className="num text-[12.5px] font-semibold">{pct}%</span>
        </div>
      )}
      <div data-home-print-actions className="grid max-w-[420px] grid-cols-1">
        <button className="btn" disabled={busy} onClick={() => void whileBusy(() => attempt(cancelTake))}>
          <X size={14} /> {t('common.cancel')}
        </button>
      </div>
    </section>
  )
}
