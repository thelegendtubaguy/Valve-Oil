import { ChevronRight } from 'lucide-react'
import { t } from '../../i18n'
import { Left } from './Left'
import { spoolCount } from './library'
import type { SlotSpoolState } from './library-store'

/** What's used from or left on a slot's spool in the printer's library, which opens the spool's page. */
export function SlotSpool({ spool: { spool }, onOpen }: { spool: SlotSpoolState; onOpen: () => void }) {
  return (
    <button type="button" className="-mx-1.5 inline-flex min-h-7 items-center gap-0.5 rounded-lg border-0 bg-transparent px-1.5 font-semibold text-ink hover:bg-hover" onClick={onOpen}>
      <span className="num">{spool === undefined ? t('spoolman.library.spool') : <Left spool={spool}>{spoolCount(spool)}</Left>}</span>
      <ChevronRight size={14} className="text-ink-3" />
    </button>
  )
}
