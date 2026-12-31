// Choosing the slot that takes over when a queued print's spool runs out, from the build plate question. It puts the
// slot first in the saved backup order of the Box page.
import { Dialog } from '../ui'
import { send } from '../control/common'
import { brandedName } from '../box/filament-choices'
import { DrawnSlotSpool } from '../spoolman/DrawnSlotSpool'
import { useSlotGrams } from '../spoolman/slot-left'
import { useBusy } from '../../lib/browser'
import { qidiBoxSlotLabel } from '../../qidi/qidi-box'
import { useBox, type QidiBoxSlot } from '../../state/box'
import { useKlippyReady, usePrinter } from '../../state/printer'
import { backupCommand, backupSource } from '../../state/runout'
import { t } from '../../i18n'

/** A slot that may run out, the print that needs it, and how many grams of it. */
export type BackupNeed = { slot: number; name: string; need: number }

const filamentOf = (slot: QidiBoxSlot | undefined) => (slot?.name ? brandedName(slot.vendor, slot.name) : (slot?.type ?? ''))

export function BackupPicker({ slot, name, need, takesOver, onClose }: BackupNeed & { takesOver: number | undefined; onClose: () => void }) {
  const box = useBox()
  const left = useSlotGrams()
  const ready = useKlippyReady()
  const [busy, whileBusy] = useBusy()
  // Followed while the dialog is open, so a spool put in now can be chosen.
  const status = usePrinter((s) => s.status.vo_box_runout_continue)
  const { order, candidates } = backupSource(status, slot)
  const own = box.slots.find((s) => s.index === slot)
  const filament = filamentOf(own)
  const loaded = candidates ?? []
  const first = loaded.find((n) => n !== takesOver)
  const use = async (chosen: number) => {
    if (busy) return
    // Klipper refuses an order with a slot that can't be a backup any more.
    const rest = order.filter((n) => n !== chosen && loaded.includes(n))
    await whileBusy(async () => {
      if ((await send(backupCommand(slot, [chosen, ...rest]))) !== undefined) onClose()
    })
  }
  return (
    <Dialog open onClose={onClose} title={t('queue.backup.title', { slot: qidiBoxSlotLabel(slot) })}>
      <div className="grid gap-3">
        {left[slot] != null && filament && <div className="text-ink-2">{t('queue.backup.needs', { slot: qidiBoxSlotLabel(slot), left: Math.round(left[slot]), filament, name, need: Math.round(need) })}</div>}
        {loaded.map((n) => {
          const held = box.slots.find((s) => s.index === n)
          return (
            <div key={n} data-backup-slot={n} className="well flex flex-wrap items-center gap-3 rounded-xl px-3 py-2">
              {held && <DrawnSlotSpool index={n} slot={held} size={36} label={false} />}
              <div className="min-w-0 flex-1 basis-32">
                <div>
                  <span className="font-bold">{qidiBoxSlotLabel(n)}</span> {filamentOf(held)}
                </div>
                {left[n] != null && <div className="num text-[12.5px] text-ink-3">{t('spoolman.library.left', { count: Math.round(left[n]) })}</div>}
                {n === takesOver && <div className="text-[12.5px] text-ink-3">{t('queue.backup.takes_over', { to: qidiBoxSlotLabel(n), slot: qidiBoxSlotLabel(slot) })}</div>}
              </div>
              {n !== takesOver && (
                <button className={`btn ${n === first ? 'btn-primary' : ''}`} disabled={busy || !ready} onClick={() => use(n)}>
                  {t('queue.backup.use')}
                </button>
              )}
            </div>
          )
        })}
        {own?.type && <div className="text-[12.5px] text-ink-3">{t('queue.backup.put_in', { type: own.type })}</div>}
      </div>
    </Dialog>
  )
}
