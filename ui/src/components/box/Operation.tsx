// A running Box flow, its failed step with Retry and Stop, or a command waiting for the printer, at the top of the Box
// card or the external spool's card, and the button that sends a Box command.
import type { ReactNode } from 'react'
import { Box as BoxIcon, CircleAlert, Flame, LoaderCircle, RefreshCw, Square } from 'lucide-react'
import { boxCommands, boxWaiting, sendBox, type BoxSent, type BoxState } from '../../state/box'
import { usePrinter, useKlippyReady } from '../../state/printer'
import { t } from '../../i18n'
import { send } from '../control/common'

/** A button that sends a Box command, with a spinner from the click until the printer runs it. */
export function BoxButton({ box, sent, gcode, on, primary = false, icon, title, children }: { box: BoxState; sent: BoxSent; gcode: string; on: boolean; primary?: boolean; icon?: ReactNode; title?: string; children: ReactNode }) {
  const waiting = box.sent?.action === sent.action && box.sent.slot === sent.slot
  return (
    <button className={`btn btn-sm ${primary && (on || waiting) ? 'btn-primary' : ''}`} disabled={!on} title={title} onClick={() => sendBox(sent, () => send(gcode))}>
      {waiting ? <LoaderCircle size={13} className="spin" /> : icon} {children}
    </button>
  )
}

/** A running Box flow, or the failed step with Retry and Stop, as the fork's QIDI Box card shows them. */
export function Operation({ box }: { box: BoxState }) {
  const ready = useKlippyReady()
  const waiting = boxWaiting(box)
  const bad = box.flowPaused && !box.waitingForFilament && !waiting
  // Stop goes even while another command waits, so a flow can always be ended.
  const stop = (
    <BoxButton box={box} sent={{ action: 'stop' }} gcode={boxCommands.stop()} on={ready && box.sent?.action !== 'stop'} icon={<Square size={12} />}>
      {t('box.operation.stop')}
    </BoxButton>
  )
  const retry = (
    <BoxButton box={box} sent={{ action: 'retry' }} gcode={boxCommands.retry()} on={ready && !box.sent} primary icon={<RefreshCw size={13} />}>
      {t('common.retry')}
    </BoxButton>
  )
  return (
    <div className={`rounded-[14px] px-4 py-3 ${bad ? 'tone-bad' : 'tone-accent'}`} style={{ boxShadow: `inset 0 0 0 1px ${bad ? 'var(--crimson)' : 'color-mix(in srgb, var(--accent) 50%, transparent)'}` }}>
      {waiting ? (
        <div className="flex items-start gap-2.5">
          <LoaderCircle size={17} className="spin mt-0.5 flex-none text-accent-ink" />
          <div className="min-w-0 flex-1">
            <div className="font-bold text-ink">{t('box.operation.waiting_printer')}</div>
            {box.task && (
              <div className="mt-2.5 flex flex-wrap gap-2">
                {box.flowPaused && !box.waitingForFilament && retry}
                {stop}
              </div>
            )}
          </div>
        </div>
      ) : box.waitingForFilament ? (
        <div className="flex items-start gap-2.5">
          <LoaderCircle size={17} className="spin mt-0.5 flex-none text-accent-ink" />
          <div className="min-w-0 flex-1">
            <div className="font-bold text-ink">{t('box.operation.waiting_filament')}</div>
            <div className="text-ink-2">{t('box.operation.waiting_filament_hint')}</div>
            <div className="mt-2.5">{stop}</div>
          </div>
        </div>
      ) : bad ? (
        <div className="flex items-start gap-2.5">
          <CircleAlert size={18} className="mt-0.5 flex-none text-bad" />
          <div className="min-w-0 flex-1">
            <div className="font-bold text-ink">{box.taskText}</div>
            {box.problems.map((p) => (
              <div key={p} className="text-ink-2">
                {p}
              </div>
            ))}
            <div className="mt-1 text-[12.5px] text-ink-3">{box.boxCount > 0 ? t('box.operation.retry_hint') : t('box.operation.retry_hint_no_box')}</div>
            <div className="mt-2.5 flex flex-wrap gap-2">
              {retry}
              {stop}
            </div>
          </div>
        </div>
      ) : (
        <div className="flex items-center gap-2.5">
          <LoaderCircle size={17} className="spin flex-none text-accent-ink" />
          <span className="min-w-0 flex-1">
            {box.boxCount > 0 && <span className="section-label mr-2">{t('box.operation.working')}</span>}
            <span className="shimmer font-semibold">{box.taskText}</span>
          </span>
          {box.heatingNozzle && <NozzleReading />}
          {box.boxCount > 0 && <BoxIcon size={16} className="flex-none text-ink-3" />}
        </div>
      )}
    </div>
  )
}

/** Why the Box paused the print with no failed step to retry. The print's Resume carries on, so it has no buttons. */
export function PauseError({ error }: { error: string }) {
  return (
    <div className="tone-bad flex items-start gap-2.5 rounded-[14px] px-4 py-3" style={{ boxShadow: 'inset 0 0 0 1px var(--crimson)' }}>
      <CircleAlert size={18} className="mt-0.5 flex-none text-bad" />
      <div className="min-w-0 flex-1">
        <div className="font-bold text-ink">{t('home.pause_reason.box_step.title')}</div>
        <div className="text-ink-2">{error}</div>
      </div>
    </div>
  )
}

/** The nozzle's live temperature and target while a Box step heats it. */
function NozzleReading() {
  const temp = usePrinter((s) => (typeof s.status.extruder?.temperature === 'number' ? Math.round(s.status.extruder.temperature) : null))
  const target = usePrinter((s) => (typeof s.status.extruder?.target === 'number' ? Math.round(s.status.extruder.target) : 0))
  if (temp == null) return null
  return (
    <span className="num flex flex-none items-center gap-1 font-bold text-ink">
      <Flame size={15} className="text-accent-ink" />
      {target > 0 ? t('box.operation.nozzle_reading', { temp, target }) : t('box.operation.nozzle_reading_no_target', { temp })}
    </span>
  )
}
