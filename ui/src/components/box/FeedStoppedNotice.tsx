// The Box stopped feeding the loaded slot with no print running, such as while extruding by hand (vo_box_motion's
// feed_stopped). During a print, the print pauses instead.
import { send } from '../control/common'
import { boxCommands, feedStoppedSlot, qidiBoxSlotLabel } from '../../state/box'
import { useKlippyReady, usePrinter } from '../../state/printer'
import { t } from '../../i18n'

export function FeedStoppedNotice({ className = '' }: { className?: string }) {
  const slot = usePrinter((s) => feedStoppedSlot(s.status))
  const ready = useKlippyReady()
  if (slot == null) return null
  return (
    <div className={`tone-warn flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg px-3 py-2 text-ink ${className}`} role="status">
      <div className="min-w-0 flex-[1_1_160px]">
        <div className="font-semibold">{t('box.feed_stopped.title', { slot: qidiBoxSlotLabel(slot) })}</div>
        <div className="text-[12.5px] text-ink-2">{t('box.feed_stopped.hint')}</div>
      </div>
      <button className="btn btn-sm" disabled={!ready} onClick={() => send(boxCommands.feedAgain())}>
        {t('common.try_again')}
      </button>
    </div>
  )
}
