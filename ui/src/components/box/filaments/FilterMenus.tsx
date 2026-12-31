// The Filaments page's filters. Each is a button with a menu of its options under it, or on a phone a sheet at the
// bottom of the page. The menu stays open while options are ticked.
import { useId, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from 'react'
import { Check, ChevronDown, X } from 'lucide-react'
import { Modal } from '../../ui'
import { useAnchoredPopup } from '../../../lib/anchored'
import { useScrollEdges, useWide } from '../../../lib/browser'
import { t, type MessageKey } from '../../../i18n'
import { paletteColor, paletteName } from '../filament-choices'
import { groupHex, type ColorGroup } from '../color-groups'
import { filterOptions, FILTERS, foundRows, NONE_PICKED, togglePick, type Filter, type FilterOption, type LibraryRow, type Picked } from './library-filters'

const filterName = (filter: Filter) =>
  filter === 'material' ? t('spoolman.row.material')
  : filter === 'brand' ? t('box.picker.brand')
  : filter === 'color' ? t('common.color')
  : t('box.filaments.filter.show')

const optionName = (filter: Filter, value: string) =>
  filter === 'color' ? paletteName(paletteColor(groupHex(value as ColorGroup))!)
  : filter === 'show' ? t(`box.filaments.show.${value}` as MessageKey)
  // A filament with no type has no material.
  : value || '–'

export function ColorDot({ color, size = 14, className = '' }: { color: string; size?: number; className?: string }) {
  return <i className={`inline-block flex-none rounded-full shadow-[inset_0_0_0_1px_rgb(128_128_128/0.45)] ${className}`} style={{ width: size, height: size, background: color }} />
}

const optionDot = (filter: Filter, value: string, size?: number) => filter === 'color' && <ColorDot color={groupHex(value as ColorGroup)} size={size} />

type FilterProps = { rows: readonly LibraryRow[]; search: string; picked: Picked; onChange: (picked: Picked) => void }

/** The filters that have something to offer, in one line that scrolls sideways on a phone. */
export function FilterMenus(props: FilterProps) {
  const { rows, search, picked, onChange } = props
  const wide = useWide()
  const line = useRef<HTMLDivElement>(null)
  useScrollEdges(line)
  const [sheet, setSheet] = useState<Filter | null>(null)
  // With nothing else picked, so a filter doesn't come and go with the others.
  const offered = FILTERS.filter((filter) => picked[filter].length > 0 || filterOptions(rows, '', NONE_PICKED, filter).length > 1)
  const options = (filter: Filter) => <Options filter={filter} options={filterOptions(rows, search, picked, filter)} picked={picked[filter]} onToggle={(value) => onChange(togglePick(picked, filter, value))} />
  return (
    <>
      <div ref={line} className="flex gap-2 max-md:-mx-1 max-md:overflow-x-auto max-md:p-1 max-md:[scrollbar-width:none] md:flex-wrap">
        {offered.map((filter) => {
          const label = <FilterLabel filter={filter} picked={picked[filter]} />
          const className = `btn flex-none ${picked[filter].length ? 'tool-on' : ''}`
          return wide ? (
            <FilterMenu key={filter} name={filterName(filter)} label={label} className={className}>
              {options(filter)}
            </FilterMenu>
          ) : (
            <button key={filter} type="button" className={className} aria-haspopup="dialog" onClick={() => setSheet(filter)}>
              {label}
            </button>
          )
        })}
      </div>
      {sheet && !wide && (
        <FilterSheet title={filterName(sheet)} found={foundRows(rows, search, picked).length} onClear={FILTERS.some((filter) => picked[filter].length) ? () => onChange(NONE_PICKED) : null} onClose={() => setSheet(null)}>
          {options(sheet)}
        </FilterSheet>
      )}
    </>
  )
}

/** The filter's name until something is picked, then what is: the one option, or how many. */
function FilterLabel({ filter, picked }: { filter: Filter; picked: readonly string[] }) {
  return (
    <>
      {filter === 'color' && picked.length > 0 && <span className="inline-flex gap-1">{picked.map((value) => <ColorDot key={value} color={groupHex(value as ColorGroup)} />)}</span>}
      {picked.length === 1 ? optionName(filter, picked[0]) : filterName(filter)}
      {picked.length > 1 && <span className="num">{picked.length}</span>}
      <ChevronDown size={14} className="flex-none" />
    </>
  )
}

function FilterMenu({ name, label, className, children }: { name: string; label: ReactNode; className: string; children: ReactNode }) {
  const { open, setOpen, ref, button, popup } = useAnchoredPopup('left')
  return (
    <div
      className="relative inline-flex"
      ref={ref}
      onBlur={(e) => {
        const next = e.relatedTarget
        if (next instanceof Node && !ref.current?.contains(next)) setOpen(false)
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape' && open) button.current?.focus()
        else if (open) moveFocus(e, popup.current)
      }}
    >
      <button ref={button} type="button" className={className} aria-haspopup="true" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        {label}
      </button>
      {open && (
        <div ref={popup} popover="manual" className="menu anchored min-w-[220px] grid-cols-[minmax(0,1fr)]" role="group" aria-label={name}>
          {children}
        </div>
      )}
    </div>
  )
}

/** The arrow keys go through an open menu's options. */
function moveFocus(e: ReactKeyboardEvent, menu: HTMLElement | null) {
  const step = e.key === 'ArrowDown' ? 1 : e.key === 'ArrowUp' ? -1 : 0
  const options = [...(menu?.querySelectorAll<HTMLElement>('[role="checkbox"]') ?? [])]
  if (!step || !options.length) return
  e.preventDefault()
  const at = options.indexOf(document.activeElement as HTMLElement)
  options[at < 0 ? (step > 0 ? 0 : options.length - 1) : (at + step + options.length) % options.length].focus()
}

function FilterSheet({ title, found, onClear, onClose, children }: { title: string; found: number; onClear: (() => void) | null; onClose: () => void; children: ReactNode }) {
  const titleId = useId()
  return (
    <Modal onClose={onClose} backdropClose className="dialog max-h-[86dvh] w-full rounded-b-none" backdropClassName="items-end px-0 pb-0" labelledBy={titleId}>
      <div className="dialog-head">
        <div id={titleId} className="min-w-0 flex-1 text-[15px] font-semibold">{title}</div>
        <button className="iconbtn" onClick={onClose} aria-label={t('common.close')}>
          <X size={17} />
        </button>
      </div>
      <div className="dialog-body grid grid-cols-[minmax(0,1fr)] gap-px px-2.5! py-2!">{children}</div>
      <div className="dialog-foot pb-[max(12px,env(safe-area-inset-bottom))]!">
        {onClear && (
          <button className="btn flex-auto" onClick={onClear}>
            {t('spoolman.select.clear_filters')}
          </button>
        )}
        <button className="btn btn-primary flex-auto" onClick={onClose}>
          {t('box.filaments.filter.show_count', { count: found })}
        </button>
      </div>
    </Modal>
  )
}

function Options({ filter, options, picked, onToggle }: { filter: Filter; options: FilterOption[]; picked: readonly string[]; onToggle: (value: string) => void }) {
  return (
    <>
      {filter === 'color' && <div className="px-2.5 py-1.5 text-[12.5px] text-ink-3">{t('box.filaments.filter.color_hint')}</div>}
      {options.map(({ value, count }) => {
        const on = picked.includes(value)
        return (
          <button key={value} type="button" role="checkbox" aria-checked={on} onClick={() => onToggle(value)} className="flex items-center gap-2.5 rounded-lg border-0 bg-transparent px-2.5 py-1.5 text-left font-semibold text-ink hover:bg-hover max-md:min-h-11">
            <span className={`grid h-4 w-4 flex-none place-items-center rounded ${on ? 'bg-accent text-on-accent' : 'shadow-[inset_0_0_0_1.5px_var(--line-strong)]'}`}>{on && <Check size={12} strokeWidth={3} />}</span>
            {optionDot(filter, value)}
            <span className="min-w-0 flex-1 truncate">{optionName(filter, value)}</span>
            <span className="num pl-3 font-medium text-ink-3">{count}</span>
          </button>
        )
      })}
    </>
  )
}

/** How many filaments are found, and what's picked, each of which goes with a press. */
export function PickedFilters({ found, total, picked, onChange, onClear }: { found: number; total: number; picked: Picked; onChange: (picked: Picked) => void; onClear: () => void }) {
  const chips = FILTERS.flatMap((filter) => picked[filter].map((value) => ({ filter, value, name: optionName(filter, value) })))
  return (
    <div className="flex min-h-7 flex-wrap items-center gap-2">
      <span className="text-ink-2" role="status">
        {found === total ? t('box.filaments.filter.count', { count: total }) : t('box.filaments.filter.found', { found, total })}
      </span>
      {chips.map(({ filter, value, name }) => (
        <button key={`${filter} ${value}`} type="button" className="chip min-h-7 border-0 hover:bg-hover hover:text-ink" onClick={() => onChange(togglePick(picked, filter, value))} aria-label={t('box.filaments.filter.remove', { name })}>
          {optionDot(filter, value, 11)}
          {name}
          <X size={12} />
        </button>
      ))}
      {chips.length > 0 && (
        <button type="button" className="btn btn-sm btn-ghost" onClick={onClear}>
          {t('spoolman.select.clear_filters')}
        </button>
      )}
    </div>
  )
}
