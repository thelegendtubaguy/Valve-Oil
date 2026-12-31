// More copies of the running print, which go first in the queue with the slots and choices it started with.
import { useMemo, useState } from 'react'
import { ListPlus } from 'lucide-react'
import { CancelButton, Dialog } from '../ui'
import { attempt } from '../toast'
import { QueueWarning } from './parts'
import { useBusy } from '../../lib/browser'
import { useFileMeta } from '../../state/files'
import { metaOfPlate } from '../../state/plates'
import { MAX_COPIES, printName, queueCommands, usePrintQueue, type PrintQueue, type QueuedPrint } from '../../state/print-queue'
import { shortText, useQueueNeeds, type DraftPrint } from '../../state/print-queue-needs'
import { useKlippyReady } from '../../state/printer'
import { t } from '../../i18n'

/** Opens the dialog. Klipper has the running print once it has read which tools the file uses. */
export function PrintMoreButton({ file, className }: { file: string | null | undefined; className: string }) {
  const queue = usePrintQueue()
  const ready = useKlippyReady()
  const [open, setOpen] = useState(false)
  const last = queue?.last
  if (!queue || !last || !file || last.file !== file) return null
  return (
    <>
      <button className={className} disabled={!ready} onClick={() => setOpen(true)}>
        <ListPlus size={13} /> {t('queue.more.open')}
      </button>
      {open && <PrintMoreDialog queue={queue} print={last} onClose={() => setOpen(false)} />}
    </>
  )
}

function PrintMoreDialog({ queue, print, onClose }: { queue: PrintQueue; print: QueuedPrint; onClose: () => void }) {
  const ready = useKlippyReady()
  const [busy, whileBusy] = useBusy()
  const [typed, setTyped] = useState('1')
  const n = Number(typed)
  const copies = Number.isInteger(n) && n >= 1 && n <= MAX_COPIES ? n : null
  const fileMeta = useFileMeta(print.file)
  const meta = useMemo(() => metaOfPlate(fileMeta, print.plate), [fileMeta, print.plate])
  const { slots } = print
  const draft = useMemo<DraftPrint | null>(() => (copies == null ? null : { meta, slots, copies, at: 'first' }), [meta, slots, copies])
  const needs = useQueueNeeds(queue, draft)
  const add = async () => {
    if (busy || !ready || copies == null) return
    await whileBusy(async () => {
      if (await attempt(() => queueCommands.more(copies))) onClose()
    })
  }
  return (
    <Dialog
      open
      onClose={onClose}
      title={t('queue.more.title', { name: printName(print) })}
      footer={
        <>
          <CancelButton onClick={onClose} />
          <button className="btn btn-primary" disabled={busy || !ready || copies == null} onClick={add}>
            <ListPlus size={14} /> {t('queue.more.confirm', { count: copies ?? 1 })}
          </button>
        </>
      }
    >
      <div className="grid gap-3">
        <label className="flex items-center gap-3">
          <span className="flex-1 font-semibold">{t('queue.more.number')}</span>
          <input
            className="field num w-[72px]"
            type="number"
            inputMode="numeric"
            min={1}
            max={MAX_COPIES}
            autoFocus
            value={typed}
            onFocus={(e) => e.target.select()}
            onChange={(e) => setTyped(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && void add()}
          />
        </label>
        {copies != null && needs.draft?.short.map((need) => <QueueWarning key={need.slot}>{shortText(need, copies, true)}</QueueWarning>)}
      </div>
    </Dialog>
  )
}
