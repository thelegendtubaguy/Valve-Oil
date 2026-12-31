// What happened on a paired printer, on every page for as long as it holds: the latest alert, and how many more there
// are, which open under it. Pressing one opens that printer.
import { useState } from 'react'
import { ChevronDown, ChevronUp, CircleCheck, CircleX, PauseCircle, TriangleAlert, X } from 'lucide-react'
import { closeAlerts, openPrinter, useAlerts } from '../../state/peers'
import type { PrinterAlert } from '../../state/peers-model'
import { t, type MessageKey } from '../../i18n'

const LOOK: Record<PrinterAlert['event'], { titleKey: MessageKey; Icon: typeof X; tone: string }> = {
  finished: { titleKey: 'printers.alert.finished', Icon: CircleCheck, tone: 'text-good' },
  failed: { titleKey: 'printers.alert.failed', Icon: CircleX, tone: 'text-bad' },
  paused: { titleKey: 'printers.alert.paused', Icon: PauseCircle, tone: 'text-warn' },
  klipper: { titleKey: 'printers.alert.klipper', Icon: TriangleAlert, tone: 'text-bad' },
}

export function PrinterAlerts() {
  const [latest, ...more] = [...useAlerts()].reverse()
  const [open, setOpen] = useState(false)
  // The next ones start folded again.
  if (open && !more.length) setOpen(false)
  // The region stays mounted, so a screen reader is already watching it when an alert arrives.
  return (
    <div className="pointer-events-none z-50 flex w-full flex-col items-end" aria-live="polite">
      {latest && (
        <div className="pointer-events-auto flex max-h-[50dvh] w-full max-w-[380px] flex-col rounded-xl bg-surface p-1.5" style={{ boxShadow: 'var(--shadow-overlay)' }}>
          <div className="min-h-0 overflow-y-auto">
            {[latest, ...(open ? more : [])].map((a) => (
              <Alert key={a.id} alert={a} />
            ))}
          </div>
          {more.length > 0 && (
            <button type="button" aria-expanded={open} className="mt-0.5 flex flex-none items-center gap-2.5 rounded-lg border-0 bg-transparent px-2 py-1.5 text-left text-[12.5px] font-semibold text-accent-ink hover:bg-hover" onClick={() => setOpen(!open)}>
              {open ? <ChevronUp size={17} /> : <ChevronDown size={17} />}
              {open ? t('app.klippy.message_less') : t('printers.alert.more', { n: more.length })}
            </button>
          )}
        </div>
      )}
    </div>
  )
}

function Alert({ alert: { id, printer, name, event, message } }: { alert: PrinterAlert }) {
  const { titleKey, Icon, tone } = LOOK[event]
  return (
    <div className="flex items-start gap-1" aria-atomic="true">
      <button type="button" className="flex min-w-0 flex-1 items-start gap-2.5 rounded-lg border-0 bg-transparent px-2 py-1.5 text-left text-ink hover:bg-hover" onClick={() => openPrinter(printer, '')}>
        <Icon size={17} className={`mt-px flex-none ${tone}`} />
        <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
          <span className="block font-semibold">{t(titleKey, { name })}</span>
          {message && <span className="line-clamp-3 text-[12.5px] whitespace-pre-line text-ink-2">{message}</span>}
        </span>
      </button>
      <button className="iconbtn" onClick={() => closeAlerts((x) => x.id === id)} aria-label={t('common.dismiss')}>
        <X size={15} />
      </button>
    </div>
  )
}
