import { useState } from 'react'
import { Dialog, DialogActions } from '../ui'
import { attempt } from '../toast'
import { useBusy } from '../../lib/browser'
import { t } from '../../i18n'
import { setSpoolWeight } from './store'
import { wholeGrams, type Spool } from './spoolman'

/** Sets the filament left on a spool in Spoolman, in whole grams up to its initial weight, as after weighing it. */
export function SpoolWeightDialog({ spool, onClose }: { spool: Spool; onClose: () => void }) {
  const max = Math.round(spool.initial_weight ?? 0)
  const [text, setText] = useState(() => (spool.remaining_weight != null ? String(Math.min(max, Math.max(0, Math.round(spool.remaining_weight)))) : ''))
  const [busy, whileBusy] = useBusy()
  const grams = wholeGrams(text, max)
  const title = t('spoolman.weight.title', { id: spool.id })
  const save = async () => {
    if (grams == null || busy) return
    const ok = await whileBusy(() => attempt(() => setSpoolWeight(spool.id, grams).then(() => true)))
    if (ok) onClose()
  }
  return (
    <Dialog
      open
      onClose={onClose}
      title={title}
      footer={<DialogActions onCancel={onClose} onConfirm={save} disabled={grams == null || busy} label={t('spoolman.weight.set')} />}
    >
      <div className="grid gap-1.5">
        <input className="field num" type="number" inputMode="numeric" min={0} max={max} step={1} autoFocus aria-label={title} value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && save()} />
        <span className={`text-[12px] ${grams == null ? 'text-bad' : 'text-ink-3'}`}>{t('spoolman.weight.range', { min: 0, max })}</span>
      </div>
    </Dialog>
  )
}
