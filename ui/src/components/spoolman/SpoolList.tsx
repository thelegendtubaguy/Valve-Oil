// The spools the printer's library has counted, newest use first: on the Spools page, where one opens its own page, and
// for a slot, which gets the one picked with its filament. The library searches and sorts, and only the pages near the
// view are read and held.
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { RefreshCw, X } from 'lucide-react'
import { Dialog, Loading, SearchField } from '../ui'
import { attempt } from '../toast'
import { useDebounced } from '../visibility'
import { useBusy } from '../../lib/browser'
import { useStore } from '../../lib/store'
import { strings } from '../../lib/json'
import { client, printer, runGcode } from '../../state/printer'
import { ensureFilamentLists, filamentLists, sharedBox } from '../../state/box'
import { nozzleLimit } from '../../state/filament-library'
import { withinNozzle } from '../../state/filament-library-model'
import { spoolSlotLines } from '../box/filament-choices'
import { MeasuredChips } from '../tune/MeasuredChips'
import { useMeasuredHere } from '../tune/use-measured'
import { t } from '../../i18n'
import { Left } from './Left'
import { giveSpoolCommand, pagesInView, spoolCount, SpoolPages, spoolName } from './library'
import { changeSlotSpool, useSpoolSlots } from './library-store'
import { libraryProxy } from './proxy'
import { MaterialChips, NoRows, SpoolRow } from './rows'
import { onlyThere, spoolChange, type Spool } from './spoolman'

const readPage = (query: string) => libraryProxy('GET', '/v1/spool', { query })

/** Gives the slot the spool, then the spool's filament. In that order, the slot's last spool never takes the filament. */
async function give(slot: number, spool: Spool) {
  await changeSlotSpool(slot, giveSpoolCommand(slot, spool.id), spool.id)
  const state = printer.get()
  const lists = filamentLists.get()
  const lines = spoolSlotLines(sharedBox(state, lists), withinNozzle(lists.database ?? [], nozzleLimit(state)), slot, spool, true)
  if (lines.length) await runGcode(lines.join('\n'))
}

/** The spools to give a slot. */
export function ChooseSpool({ slot, onGiven, onClose }: { slot: number; onGiven: () => void; onClose: () => void }) {
  const [busy, whileBusy] = useBusy()
  const choose = async (spool: Spool) => {
    if (busy) return
    if (await whileBusy(() => attempt(() => give(slot, spool).then(() => true)))) onGiven()
  }
  useEffect(() => void ensureFilamentLists(), [])
  return (
    <Dialog open onClose={onClose} size="wide" title={t('spoolman.library.choose')}>
      <SpoolList without={slot} disabled={busy} onPick={(spool) => void choose(spool)} toolsClassName="-mx-5 px-5 [@media(height>=36rem)]:-top-4" none={t('spoolman.library.no_others')} />
    </Dialog>
  )
}

/**
 * Every spool in the library, except the one in the slot `without`, and without such a slot also what's in paired
 * printers' slots. The search and filters stay above the list as it
 * scrolls, where `toolsClassName` puts them in what scrolls.
 */
export function SpoolList({ without, disabled = false, onPick, toolsClassName, none: noneText }: { without?: number; disabled?: boolean; onPick: (spool: Spool) => void; toolsClassName: string; none: string }) {
  const slotOf = useSpoolSlots()
  const here = useMeasuredHere()
  const [search, setSearch] = useState('')
  const [material, setMaterial] = useState<string | null>(null)
  const [materials, setMaterials] = useState<string[]>([])
  const settled = useDebounced(search, 300)
  // Another printer's spool can't be put in a slot here from the list.
  const there = without == null
  const [pages, setPages] = useState(() => new SpoolPages(readPage, '', null, there))
  const top = useRef<HTMLDivElement>(null)
  const { pages: held, known, error } = useStore(pages.store, (s) => s)

  useEffect(() => {
    // Without them the list has no chips, and search still finds a material.
    libraryProxy('GET', '/v1/material', there ? { query: 'there=1' } : {}).then((all) => setMaterials(strings(all)), () => {})
  }, [there])
  // The list stays as it was until the first page of another search is there.
  useEffect(() => {
    if (pages.search === settled.trim() && pages.material === material) return
    let dropped = false
    const next = new SpoolPages(readPage, settled, material, there)
    void next.load(0).then(() => {
      if (dropped) return
      setPages(next)
      top.current?.scrollIntoView?.()
    })
    return () => {
      dropped = true
    }
  }, [pages, settled, material, there])
  useEffect(() => {
    const off = client.on('notify_vo_spool_library_changed', ([event]) => {
      const change = spoolChange(event)
      if (change) pages.changed(change.id, change.spool)
    })
    return () => void off()
  }, [pages])

  const filtering = pages.search !== '' || pages.material != null
  // A spool used while the list is open can be on two pages.
  const seen = new Set<number>()
  const rows = (spools: readonly Spool[]) =>
    spools
      .filter((s) => (without == null || slotOf.get(s.id) !== without) && !seen.has(s.id) && seen.add(s.id))
      .map((s) => <SpoolRow key={s.id} spool={s} name={spoolName(s)} amount={!onlyThere(s) && <b className="font-semibold text-ink"><Left spool={s}>{spoolCount(s)}</Left></b>} badges={<MeasuredChips here={here} filament={s.filament.external_id} missing={slotOf.has(s.id)} />} slot={slotOf.get(s.id) ?? null} disabled={disabled} onClick={() => onPick(s)} />)
  const shown = [...held].sort((a, b) => a[0] - b[0]).map(([page, spools]) => ({ page, rows: rows(spools) }))
  const read = held.size > 0 || known > 1
  const none = read && known === 1 && !shown.some((p) => p.rows.length)
  const again = { label: t('common.try_again'), icon: <RefreshCw size={16} />, run: () => pages.retry() }

  return (
    <>
      <div ref={top} />
      {/* Not in a window too short to spare the room. */}
      {(filtering || search !== '' || material != null || !none) && (
        <div className={`z-1 bg-surface [@media(height>=36rem)]:sticky ${toolsClassName}`}>
          <SearchField className="block py-1" type="search" placeholder={t('common.search')} aria-label={t('spoolman.select.search_label')} spellCheck={false} value={search} onChange={setSearch} />
          {materials.length > 1 && <MaterialChips materials={materials} value={material} onChange={setMaterial} />}
        </div>
      )}
      {none ? (
        <div className="mt-2">
          {filtering ? (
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
            <NoRows title={noneText} />
          )}
        </div>
      ) : (
        <PagedList pages={pages} held={shown} known={known}>
          {error != null ? <NoRows title={error} action={again} /> : !read && <Loading />}
        </PagedList>
      )}
    </>
  )
}

/** The pages held, with the room of those let go kept above, between, and below them. */
function PagedList({ pages, held, known, children }: { pages: SpoolPages; held: { page: number; rows: ReactNode[] }[]; known: number; children: ReactNode }) {
  const list = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const look = () => {
      const el = list.current
      if (!el) return
      for (const page of el.querySelectorAll<HTMLElement>('[data-page]')) pages.heights[Number(page.dataset.page)] = page.getBoundingClientRect().height
      const { near, keep } = pagesInView(el.getBoundingClientRect().top, window.innerHeight, pages.heights, known)
      pages.show(near, keep)
    }
    look()
    // Whichever of the dialog and its body scrolls.
    window.addEventListener('scroll', look, { capture: true, passive: true })
    window.addEventListener('resize', look)
    return () => {
      window.removeEventListener('scroll', look, { capture: true })
      window.removeEventListener('resize', look)
    }
  })

  const room = (from: number, to: number) => {
    const height = pages.heights.slice(from, to).reduce((sum, px) => sum + px, 0)
    return height > 0 && <div key={`room-${from}`} style={{ height }} />
  }
  const parts: ReactNode[] = []
  let next = 0
  for (const { page, rows } of held) {
    parts.push(
      room(next, page),
      <div key={page} data-page={page} className="grid grid-cols-1 gap-1 pb-1">
        {rows}
      </div>,
    )
    next = page + 1
  }
  parts.push(room(next, known))
  return (
    <div className="mt-2">
      <div ref={list}>{parts}</div>
      {children}
    </div>
  )
}
