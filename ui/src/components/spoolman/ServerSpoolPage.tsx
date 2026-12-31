// A spool of a Spoolman server, opened from the Spools page: what Spoolman knows of it, and the filament left on it.
// Everything else about it is changed in Spoolman.
import { useEffect, useEffectEvent, useMemo, useState } from 'react'
import { ExternalLink, Pencil } from 'lucide-react'
import { Dialog } from '../ui'
import { toast } from '../toast'
import { usePrinter } from '../../state/printer'
import { qidiBoxSlotLabel } from '../../state/box'
import { t } from '../../i18n'
import { SpoolDetails } from './SpoolDetails'
import { SpoolIcon } from './SpoolIcon'
import { SpoolWeightDialog } from './SpoolWeightDialog'
import { readSpool, useSpoolman } from './store'
import { slotSpools, spoolPageUrl, toSpool, type Spool } from './spoolman'

export function ServerSpoolPage({ spool: picked, onClose }: { spool: Spool; onClose: () => void }) {
  const { id } = picked
  const connected = useSpoolman((s) => s.connected)
  const url = useSpoolman((s) => s.url)
  const row = useSpoolman((s) => s.spools.find((x) => x.id === id))
  const status = usePrinter((s) => s.status.vo_spool_library)
  const slot = useMemo(() => [...(slotSpools(status, 'spoolman')?.spools ?? [])].find(([, spool]) => spool === id)?.[0], [status, id])
  const [weighing, setWeighing] = useState(false)
  // Without Spoolman it shows what was last read.
  const spool = useMemo(() => (row ? toSpool(row) : picked), [row, picked])

  const gone = useEffectEvent(() => {
    toast(t('spoolman.library.deleted'), 'error')
    onClose()
  })
  // An archived spool leaves the list too, and stays open.
  const missing = connected && !row
  useEffect(() => {
    if (!missing) return
    let left = false
    readSpool(id).then((now) => now === null && !left && gone(), () => {})
    return () => {
      left = true
    }
  }, [missing, id])

  const weighable = connected && !!spool.initial_weight
  return (
    <Dialog
      open
      onClose={onClose}
      title={t('spoolman.library.spool')}
      footer={
        url || weighable ? (
          <>
            {url && (
              <a className="btn btn-ghost mr-auto" href={spoolPageUrl(url, id)} target="_blank" rel="noopener noreferrer">
                {t('spoolman.open_in_spoolman')} <ExternalLink size={14} />
              </a>
            )}
            {weighable && (
              <button className="btn" onClick={() => setWeighing(true)}>
                <Pencil size={15} /> {t('spoolman.weight.edit')}
              </button>
            )}
          </>
        ) : undefined
      }
    >
      <div className="flex min-w-0 items-center gap-3">
        <SpoolIcon spool={spool} size={56} />
        <div className="min-w-0">
          <div className="flex min-w-0 items-center gap-2">
            <span className="min-w-0 text-[17px] font-bold [overflow-wrap:anywhere]">{spool.filament.name || spool.filament_name}</span>
            {slot != null && <span className="pill pill-xs border border-line">{qidiBoxSlotLabel(slot)}</span>}
          </div>
          <div className="text-ink-3">#{id}</div>
        </div>
      </div>
      <SpoolDetails spool={spool} />
      {weighing && weighable && <SpoolWeightDialog spool={spool} onClose={() => setWeighing(false)} />}
    </Dialog>
  )
}
