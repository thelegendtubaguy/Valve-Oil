import { useRef, useState } from 'react'
import { GripVertical, Plus, X } from 'lucide-react'
import { Dialog, DialogActions } from '../ui'
import { t } from '../../i18n'
import { qidiBoxSlotLabel, type BoxState, type QidiBoxSlot } from '../../state/box'
import { backupCommand, moveBackup } from '../../state/runout'
import { slotText } from './BoxTools'
import { lookBackground } from './filament-choices'
import { send } from '../control/common'

type Props = { box: BoxState; slot: QidiBoxSlot; order: number[]; candidates: number[] | null }

/** Stays open if the printer's choices change, as the VO screen does. */
export function BackupButton({ offered, ...props }: Props & { offered: boolean }) {
  const [open, setOpen] = useState(false)
  return <>
    {offered && <button className="btn btn-sm mt-2" onClick={() => setOpen(true)}>{t('box.backups.title')}</button>}
    {open && <BackupDialog {...props} onClose={() => setOpen(false)} />}
  </>
}

function BackupDialog({ box, slot, order: live, candidates: liveCandidates, onClose }: Props & { onClose: () => void }) {
  // Edit what the dialog opened with. If the printer's order or choices change, Save waits for a reopen.
  const [{ order, candidates }] = useState(() => ({ order: live, candidates: liveCandidates ?? [] }))
  const current = liveCandidates !== null && live.join() === order.join() && liveCandidates.join() === candidates.join()
  const [draft, setDraft] = useState(order)
  const [saving, setSaving] = useState(false)
  const [drag, setDrag] = useState<number | null>(null)
  const before = useRef(draft)
  const list = useRef<HTMLOListElement>(null)
  const choices = candidates.filter((n) => !draft.includes(n))
  const valid = current && draft.every((n) => candidates.includes(n)) && draft.join() !== order.join()
  const save = async () => {
    if (!valid || saving) return
    setSaving(true)
    if ((await send(backupCommand(slot.index, draft))) !== undefined) onClose()
    else setSaving(false)
  }
  const label = (n: number) => {
    const spool = box.slots.find((s) => s.index === n)
    if (!spool || !candidates.includes(n)) return <span className="text-warn">{qidiBoxSlotLabel(n)} · {t('box.backups.unavailable')}</span>
    return <span className="flex min-w-0 items-center gap-2 text-left">
      <span className="size-4 shrink-0 rounded-full border border-line" style={{ background: lookBackground(spool) }} />
      <span className="break-words min-w-0">{slotText(spool)}</span>
    </span>
  }
  return (
    <Dialog open onClose={onClose} title={`${t('box.backups.title')} · ${slotText(slot)}`}
      footer={<DialogActions onCancel={onClose} onConfirm={save} disabled={!valid || saving} label={t('common.save')} />}>
      <fieldset disabled={saving} className="min-w-0 border-0 p-0 m-0">
        {!current && <p className="mb-2 text-sm text-ink-2">{t('box.backups.stale')}</p>}
        <ol ref={list} className="grid list-none gap-1 p-0 m-0"
          onPointerMove={(e) => {
            if (drag === null || !e.currentTarget.hasPointerCapture(e.pointerId)) return
            const rows = Array.from(e.currentTarget.children)
            const to = rows.findIndex((row) => row.getBoundingClientRect().bottom >= e.clientY)
            setDraft(moveBackup(draft, drag, to < 0 ? rows.length - 1 : to))
          }}
          onPointerCancel={() => { setDraft(before.current); setDrag(null) }}
          onLostPointerCapture={() => setDrag(null)}>
          {draft.map((n, i) => (
            <li key={n} className={`flex items-center gap-2 rounded-lg border ${drag === n ? 'border-accent bg-accent/10' : 'border-line'}`}>
              {draft.length > 1 && <button className="iconbtn cursor-grab touch-none select-none min-h-11 min-w-11"
                aria-label={`${t('box.backups.move')} · ${qidiBoxSlotLabel(n)}`} aria-keyshortcuts="ArrowUp ArrowDown"
                onKeyDown={(e) => {
                  if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return
                  e.preventDefault()
                  setDraft(moveBackup(draft, n, i + (e.key === 'ArrowUp' ? -1 : 1)))
                }}
                onPointerDown={(e) => {
                  if (!e.isPrimary || e.button !== 0) return
                  // Capture on the list. Reordering can detach the handle and lose the drag.
                  list.current?.setPointerCapture(e.pointerId)
                  before.current = draft
                  setDrag(n)
                }}>
                <GripVertical size={18} />
              </button>}
              <span className="ml-2 font-bold text-accent-ink">{i + 1}</span>
              {label(n)}
              <button className="iconbtn ml-auto min-h-11 min-w-11" aria-label={`${t('common.remove')} ${qidiBoxSlotLabel(n)}`}
                onClick={() => setDraft(draft.filter((v) => v !== n))}><X size={16} /></button>
            </li>
          ))}
        </ol>
        {!draft.length && !choices.length && <p>{t('box.backups.none')}</p>}
        {choices.length > 0 && <div className="mt-3 grid gap-1.5">
          {choices.map((n) => <button key={n} className="btn min-h-11 justify-start" onClick={() => setDraft([...draft, n])}>
            <Plus size={16} /><span className="sr-only">{t('common.add')}</span>{label(n)}
          </button>)}
        </div>}
      </fieldset>
    </Dialog>
  )
}
