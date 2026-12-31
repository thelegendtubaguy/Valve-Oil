// Valve Oil's filament library, on every printer with or without a Box, by material. A search and four filters find
// filaments, and the ones in a slot or with a spool come first in each material. Each filament shows where it comes
// from: Valve Oil's (no tag), edited, the operator's own, or retired. Filaments beyond this printer's nozzle are kept and
// marked, and the pickers leave them out.
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Copy, EllipsisVertical, Pencil, RefreshCw, Trash2, X } from 'lucide-react'
import { Loading, MenuButton, Notice, SearchField } from '../../ui'
import { onPageShown } from '../../visibility'
import { beyondNozzle } from '../../../state/filament-library-model'
import { dismissReport, loadLibrary, useFilamentLibrary, useNozzleLimit } from '../../../state/filament-library'
import { useBox } from '../../../state/box'
import { NoRows } from '../../spoolman/rows'
import { t, type MessageKey } from '../../../i18n'
import type { FilamentEditing } from './editing'
import { FilamentReport } from './FilamentReport'
import { ColorDot, FilterMenus, PickedFilters } from './FilterMenus'
import { foundRows, libraryRows, NONE_PICKED, rowsByFamily, type LibraryRow, type Picked } from './library-filters'
import { useSpoolColors } from './spool-colors'
import { MeasuredChips } from '../../tune/MeasuredChips'
import { useMeasuredHere, type MeasuredHere } from '../../tune/use-measured'

// What the table needs for every column and its row buttons, in px. A narrower page has two lines for each filament.
const TABLE_WIDTH = 940
// The most of a filament's colors shown beside it.
const MOST_DOTS = 5

/** Whether the element is at least `width` px wide, known before the first paint and as it resizes. */
function useAtLeast(width: number) {
  const ref = useRef<HTMLDivElement>(null)
  const [wide, setWide] = useState(false)
  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const measure = () => setWide(el.clientWidth >= width)
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(el)
    return () => observer.disconnect()
  }, [width])
  return [ref, wide] as const
}

export function FilamentLibrary({ editing }: { editing: FilamentEditing }) {
  const { library, unavailable } = useFilamentLibrary()
  const { slots } = useBox()
  const spools = useSpoolColors()
  const here = useMeasuredHere()
  const [body, table] = useAtLeast(TABLE_WIDTH)
  const [search, setSearch] = useState('')
  const [picked, setPicked] = useState<Picked>(NONE_PICKED)

  useEffect(() => {
    void loadLibrary()
    return onPageShown(() => void loadLibrary())
  }, [])

  // The spools' colors put filaments in their places, so the list waits for them rather than moving under the pointer.
  const rows = useMemo(() => (library && spools !== undefined ? libraryRows(library.filaments, slots, spools) : null), [library, slots, spools])
  const found = useMemo(() => rows && foundRows(rows, search, picked), [rows, search, picked])
  const groups = useMemo(() => found && rowsByFamily(found), [found])
  const clear = () => {
    setSearch('')
    setPicked(NONE_PICKED)
  }

  const offered = library != null || !unavailable
  return (
    <div ref={body} className="grid grid-cols-[minmax(0,1fr)] gap-3">
      {offered && (
        <div className="flex flex-wrap items-center gap-2 max-md:flex-col-reverse max-md:flex-nowrap max-md:items-stretch">
          <SearchField className="block w-full md:w-[250px]" type="search" placeholder={t('common.search')} spellCheck={false} value={search} onChange={setSearch} aria-label={t('box.filaments.search_label')} />
          {rows && <FilterMenus rows={rows} search={search} picked={picked} onChange={setPicked} />}
        </div>
      )}
      {library?.report && <FilamentReport report={library.report} onDismiss={() => void dismissReport()} />}
      {unavailable && (
        <Notice
          tone="bad"
          action={
            <button className="btn btn-sm" onClick={() => void loadLibrary()}>
              <RefreshCw size={13} /> {t('common.try_again')}
            </button>
          }
        >
          {t('box.slot.database_invalid')}
        </Notice>
      )}
      {rows && found && groups ? (
        <>
          <PickedFilters found={found.length} total={rows.length} picked={picked} onChange={setPicked} onClear={clear} />
          {found.length === 0 ? (
            <NoRows title={t('box.filaments.no_match')} action={{ label: t('spoolman.select.clear_filters'), icon: <X size={16} />, run: clear }} />
          ) : (
            <section className="card overflow-clip p-0!">{table ? <Table groups={groups} here={here} editing={editing} /> : <List groups={groups} here={here} editing={editing} />}</section>
          )}
        </>
      ) : (
        offered && <Loading size={22} />
      )}
      {editing.dialogs}
    </div>
  )
}

type Groups = ReturnType<typeof rowsByFamily>

const nameOf = ({ d }: LibraryRow) => [d.vendor, d.name].filter(Boolean).join(' ')
const nozzle = ({ d }: LibraryRow) => `${d.nozzleMin ?? '–'}–${d.nozzleMax ?? '–'} °C`
const drying = (temp: number | null, hours: number | null) => (temp != null && hours != null ? t('box.filaments.drying_value', { temp, hours }) : null)
// A material's name stays at the top as its filaments scroll, except in a window too short to spare the room.
const HEADING = 'bg-surface [@media(height>=30rem)]:sticky [@media(height>=30rem)]:top-0 z-1'

function GroupName({ family, count }: { family: string; count: number }) {
  return (
    <>
      <b className="text-[15px] font-bold text-ink">{family || '–'}</b>
      <span className="num ml-2 text-[13px] font-medium text-ink-3">{count}</span>
    </>
  )
}

function Table({ groups, here, editing }: { groups: Groups; here: MeasuredHere; editing: FilamentEditing }) {
  return (
    <table className="table [&_td:first-child]:pl-4 [&_th:first-child]:pl-4 [&_th]:whitespace-normal">
      <thead>
        <tr>
          <th>{t('common.filament')}</th>
          <th>{t('box.picker.brand')}</th>
          <th>{t('box.filaments.edit.type')}</th>
          <th>{t('box.filaments.your_spools')}</th>
          <th>{t('common.nozzle')}</th>
          <th>{t('box.filaments.edit.box_dry_temp')}</th>
          <th>{t('box.filaments.edit.bed_dry_temp')}</th>
          <th />
        </tr>
      </thead>
      {groups.map(({ family, rows }) => (
        <tbody key={family}>
          <tr>
            <th colSpan={8} scope="rowgroup" className={`${HEADING} pt-3.5! pb-2! tracking-normal! normal-case!`}>
              <GroupName family={family} count={rows.length} />
            </th>
          </tr>
          {rows.map((row) => (
            <tr key={row.f.id}>
              <td>
                <span className="flex flex-wrap items-center gap-1.5">
                  <span className="font-semibold">{row.d.name}</span>
                  <Tags row={row} here={here} />
                </span>
              </td>
              <td className="text-ink-2">{row.d.vendor}</td>
              <td>
                <span className="chip">{row.d.type}</span>
              </td>
              <td>
                <Colors row={row} />
              </td>
              <td className="num whitespace-nowrap">{nozzle(row)}</td>
              <td className="num whitespace-nowrap text-ink-2">{drying(row.d.boxDryTemp, row.d.boxDryHours) ?? '–'}</td>
              <td className="num whitespace-nowrap text-ink-2">{drying(row.d.bedDryTemp, row.d.bedDryHours) ?? '–'}</td>
              <td className="w-px whitespace-nowrap">
                <RowButtons row={row} editing={editing} />
              </td>
            </tr>
          ))}
        </tbody>
      ))}
    </table>
  )
}

function List({ groups, here, editing }: { groups: Groups; here: MeasuredHere; editing: FilamentEditing }) {
  return (
    <div className="@container">
      {groups.map(({ family, rows }) => (
        <section key={family}>
          <h2 className={`${HEADING} m-0 px-4 pt-3.5 pb-2 leading-normal`}>
            <GroupName family={family} count={rows.length} />
          </h2>
          {rows.map((row) => (
            <div key={row.f.id} className="flex items-center gap-2.5 border-t border-line py-2 pr-1.5 pl-4">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="min-w-0 font-semibold [overflow-wrap:anywhere]">{nameOf(row)}</span>
                  <Tags row={row} here={here} />
                </div>
                <div className="text-[12.5px] text-ink-3">
                  {row.d.type} · {nozzle(row)}
                  {/* The drying columns of the table. */}
                  <span className="@max-[40rem]:hidden">
                    {[[t('box.filaments.edit.box_dry_temp'), drying(row.d.boxDryTemp, row.d.boxDryHours)], [t('box.filaments.edit.bed_dry_temp'), drying(row.d.bedDryTemp, row.d.bedDryHours)]].map(([label, value]) => value && ` · ${label} ${value}`)}
                  </span>
                </div>
              </div>
              <Colors row={row} />
              <span className="@max-[32rem]:hidden">
                <RowButtons row={row} editing={editing} />
              </span>
              <span className="@min-[32rem]:hidden">
                <MenuButton button={<EllipsisVertical size={17} />} label={t('app.file.more_for', { name: nameOf(row) })} items={rowActions(row, editing).map(({ icon, title, run }) => ({ icon, label: title, onSelect: run, disabled: editing.busy }))} />
              </span>
            </div>
          ))}
        </section>
      ))}
    </div>
  )
}

/** The slots holding the filament, and where it comes from. */
function Tags({ row: { f, slots }, here }: { row: LibraryRow; here: MeasuredHere }) {
  const maxTemp = useNozzleLimit()
  return (
    <>
      {slots.map((slot) => (
        <span key={slot} className="pill pill-xs tone-accent">
          {slot}
        </span>
      ))}
      <MeasuredChips here={here} filament={f.id} missing={slots.length > 0} edit />
      {f.origin !== 'valve_oil' && <span className="chip">{t(`box.filaments.origin.${f.origin}` as MessageKey)}</span>}
      {f.origin === 'edited' && f.shippedChanged && <span className="chip tone-info">{t('box.filaments.shipped_changed')}</span>}
      {beyondNozzle(f.entry, maxTemp) && (
        <span className="chip tone-warn" title={t('box.filaments.beyond_nozzle_title', { max: maxTemp })}>
          {t('box.filaments.beyond_nozzle')}
        </span>
      )}
    </>
  )
}

/** The colors of the operator's spools, each a little over the one before it. */
function Colors({ row: { colors } }: { row: LibraryRow }) {
  const dots = colors.slice(0, MOST_DOTS)
  return (
    <span className="flex flex-none items-center">
      {dots.map((color, at) => (
        <ColorDot key={color} color={color} size={16} className={at ? '-ml-1 outline-2 outline-surface' : ''} />
      ))}
      {colors.length > dots.length && <span className="num ml-1 text-[12px] text-ink-3">+{colors.length - dots.length}</span>}
    </span>
  )
}

type RowAction = { key: string; icon: ReactNode; title: string; label: string; run: () => void }

function rowActions(row: LibraryRow, { edit, duplicate, remove }: FilamentEditing): RowAction[] {
  const { f } = row
  const name = nameOf(row)
  return [
    { key: 'edit', run: () => edit(f), icon: <Pencil size={14} />, title: t('common.edit'), label: t('common.edit_named', { name }) },
    { key: 'copy', run: () => duplicate(f), icon: <Copy size={14} />, title: t('box.filaments.duplicate'), label: t('box.filaments.duplicate_named', { name }) },
    // Only the operator's own and retired filaments can go; Valve Oil's come back with every update.
    ...(f.origin === 'own' || f.origin === 'retired' ? [{ key: 'delete', run: () => remove(f), icon: <Trash2 size={14} />, title: t('common.delete'), label: t('common.delete_named', { name }) }] : []),
  ]
}

function RowButtons({ row, editing }: { row: LibraryRow; editing: FilamentEditing }) {
  return (
    <span className="flex justify-end">
      {rowActions(row, editing).map((a) => (
        <button key={a.key} className="iconbtn" disabled={editing.busy} onClick={a.run} title={a.title} aria-label={a.label}>
          {a.icon}
        </button>
      ))}
    </span>
  )
}
