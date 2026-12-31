// Spoolman's unarchived spools, to search, sort, and filter: in Spool selection and on the Spools page. The spool the slot
// has (`current`) has a pencil for the filament left on it, when Spoolman knows its initial weight.
import { useMemo, useRef, useState } from 'react'
import { ArrowDownWideNarrow, ArrowUpNarrowWide, Pencil, RefreshCw, X } from 'lucide-react'
import { Empty, SearchField } from '../ui'
import { attempt } from '../toast'
import { fmtWeight } from '../../lib/format'
import { usePrinter } from '../../state/printer'
import { FLUIDD, useDbItem } from '../../state/database'
import { t } from '../../i18n'
import { Left } from './Left'
import { SpoolIcon } from './SpoolIcon'
import { SpoolWeightDialog } from './SpoolWeightDialog'
import { MaterialChips, NoRows, SpoolRow } from './rows'
import { retrySpoolman, useSpoolman } from './store'
import { DEFAULT_SORT, SORT_KEYS, fmtLength, materials, selectableSpools, slotSpools, toSpool, type SortOrder, type Spool } from './spoolman'

/** The page that shows it watches the catalog (`watchCatalog`). `toolsClassName` places the search and filters in what scrolls. */
export function SpoolmanList({ current = null, disabled = false, onPick, toolsClassName }: { current?: number | null; disabled?: boolean; onPick: (spool: Spool) => void; toolsClassName: string }) {
  const { spools: raw, catalogReady: ready, connected, failed, error } = useSpoolman((s) => s)
  const online = usePrinter((s) => s.conn === 'open')
  const slotStatus = usePrinter((s) => s.status.vo_spool_library)
  const slotOf = useMemo(() => new Map([...(slotSpools(slotStatus, 'spoolman')?.spools ?? [])].map(([slot, id]) => [id, slot])), [slotStatus])
  // Set once this opening has brought the current spool into view.
  const placed = useRef(false)
  const spools = useMemo(() => raw.map(toSpool), [raw])
  const available = useMemo(() => spools.filter((s) => !s.archived), [spools])
  const [order, setOrder] = useDbItem<SortOrder>(FLUIDD, 'uiSettings.spoolman.selectionDialogSortOrder', DEFAULT_SORT)
  const [unit] = useDbItem<'weight' | 'length'>(FLUIDD, 'uiSettings.spoolman.remainingFilamentUnit', 'weight')
  const [search, setSearch] = useState('')
  const [material, setMaterial] = useState<string | null>(null)
  const [editing, setEditing] = useState<number | null>(null)

  const list = useMemo(() => selectableSpools(spools, search, material, order), [spools, search, material, order])
  const mats = useMemo(() => materials(spools), [spools])
  const filtering = search !== '' || material != null
  const sorting = available.length > 1 || (available.length === 1 && filtering)
  const editSpool = editing == null ? undefined : spools.find((s) => s.id === editing)
  const sortKey = order.key ?? DEFAULT_SORT.key!
  const sortOptions = [...SORT_KEYS.map((k) => ({ key: k.key, label: t(k.msg) })), ...(SORT_KEYS.some((k) => k.key === sortKey) ? [] : [{ key: sortKey, label: sortKey }])]

  const bringIntoView = (row: HTMLElement | null) => {
    if (!row || placed.current) return
    placed.current = true
    row.scrollIntoView?.({ block: 'nearest' })
  }

  const retry = online ? retrySpoolman : null
  const body = failed ? (
    <NoRows title={t('spoolman.unavailable')} detail={error} action={retry && { label: t('spoolman.select.try_again'), icon: <RefreshCw size={16} />, run: retry }} />
  ) : !ready ? (
    <Empty>{t('common.loading')}</Empty>
  ) : available.length === 0 ? (
    <NoRows icon={<SpoolIcon spool={null} size={48} />} title={t('spoolman.select.empty')} action={retry && { label: t('spoolman.select.refresh'), icon: <RefreshCw size={16} />, run: retry }} />
  ) : list.length === 0 ? (
    <NoRows
      title={t('spoolman.select.none')}
      action={{
        label: t('spoolman.select.clear_filters'),
        icon: <X size={16} />,
        run: () => {
          setSearch('')
          setMaterial(null)
        },
      }}
    />
  ) : (
    list.map((s) => {
      const row = <SpoolRow key={s.id} spool={s} amount={<Amount spool={s} unit={unit} />} current={s.id === current} slot={slotOf.get(s.id) ?? null} disabled={disabled} onClick={() => onPick(s)} />
      if (s.id !== current) return row
      return (
        <div key={s.id} ref={bringIntoView} className="flex min-w-0 scroll-mt-36 scroll-mb-3 items-center gap-1">
          {row}
          {connected && !!s.initial_weight && (
            <button type="button" className="iconbtn mr-1 flex-none" title={t('spoolman.weight.edit')} aria-label={t('spoolman.weight.edit')} onClick={() => setEditing(s.id)}>
              <Pencil size={16} />
            </button>
          )}
        </div>
      )
    })
  )

  return (
    <>
      {/* The search and filters stay above the list as it scrolls, except in a window too short to spare the room. */}
      <div className={`z-1 bg-surface [@media(height>=36rem)]:sticky ${toolsClassName}`}>
        {available.length > 0 && !failed && ready && (
          <div className="flex flex-wrap items-center gap-2 py-1">
            <SearchField className="min-w-[130px] flex-1" type="search" placeholder={t('common.search')} aria-label={t('spoolman.select.search_label')} spellCheck={false} value={search} onChange={setSearch} onFocus={(e) => e.target.select()} />
            {sorting && (
              <div className="flex items-center gap-1">
                <select className="field w-auto!" aria-label={t('files.browser.sort_by')} value={sortKey} onChange={(e) => attempt(() => setOrder({ key: e.target.value, desc: order.desc ?? false }))}>
                  {sortOptions.map((o) => (
                    <option key={o.key} value={o.key}>
                      {o.label}
                    </option>
                  ))}
                </select>
                <button className="iconbtn" title={order.desc ? t('files.browser.descending') : t('files.browser.ascending')} aria-label={order.desc ? t('spoolman.select.sort_ascending') : t('spoolman.select.sort_descending')} onClick={() => attempt(() => setOrder({ key: sortKey, desc: !order.desc }))}>
                  {order.desc ? <ArrowDownWideNarrow size={17} /> : <ArrowUpNarrowWide size={17} />}
                </button>
              </div>
            )}
          </div>
        )}
        {sorting && mats.length > 1 && !failed && ready && (
          <MaterialChips materials={mats} value={material} onChange={setMaterial} />
        )}
      </div>
      <div className={`grid grid-cols-1 gap-1 ${available.length > 0 && !failed && ready ? 'mt-2' : ''}`}>{body}</div>
      {editSpool && <SpoolWeightDialog spool={editSpool} onClose={() => setEditing(null)} />}
    </>
  )
}

/** What's left on a spool, of what it held. */
function Amount({ spool, unit }: { spool: Spool; unit: 'weight' | 'length' }) {
  const [left, total, fmt] = unit === 'length' ? [spool.remaining_length, spool.initial_length, fmtLength] : [spool.remaining_weight, spool.initial_weight, fmtWeight]
  return (
    <>
      <b className="font-semibold text-ink">{unit === 'weight' ? <Left spool={spool}>{fmt(left)}</Left> : fmt(left)}</b> <span className="sm:block">/ {fmt(total)}</span>
    </>
  )
}
