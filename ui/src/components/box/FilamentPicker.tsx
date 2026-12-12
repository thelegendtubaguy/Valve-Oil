// Material, brand, and filament as pills, and colors as swatches. Used by the Box slot filament dialog and the spool tag
// writer. The rules for what each row offers are in filament-choices.ts.
import { useRef, type ReactNode } from 'react'
import { Check, Plus } from 'lucide-react'
import { SectionLabel } from '../ui'
import { qidiTextColor, type QidiFilament } from '../../qidi/qidi-box'
import { t } from '../../i18n'
import { FILAMENT_PALETTE } from './filament-palette'
import { brandsOf, colorLabel, familiesOf, familyOf, filamentForType, productLabel, productsOf, sameColor, typeLabel, typesOf, type InUseColor } from './filament-choices'

const PALETTE_HEXES: readonly string[] = FILAMENT_PALETTE.map((c) => c.hex)

function Pills({ options, value, onChange, disabled, render }: { options: string[]; value: string | null; onChange: (v: string) => void; disabled?: boolean; render?: (v: string) => ReactNode }) {
  return (
    <div className="flex flex-wrap gap-1.5">
      {options.map((o) => (
        <button key={o} type="button" disabled={disabled} className={`choice ${o === value ? 'on' : ''}`} aria-pressed={o === value} onClick={() => onChange(o)}>
          {render ? render(o) : o}
        </button>
      ))}
    </div>
  )
}

/** A labeled row of pills showing every option. */
export function PillRow({ label, options, value, onChange, disabled, render }: { label: ReactNode; options: string[]; value: string | null; onChange: (v: string) => void; disabled?: boolean; render?: (v: string) => ReactNode }) {
  return (
    <div className="grid gap-2">
      <SectionLabel>{label}</SectionLabel>
      <Pills options={options} value={value} onChange={onChange} disabled={disabled} render={render} />
    </div>
  )
}

/**
 * Picks a filament from 01.01.07.01's filament database: the material family, then its type when it has several, the
 * brand, and (when the brand makes several of that type) the filament. A new type keeps the brand when it makes that
 * type, or else takes Generic, QIDI, or the first brand.
 */
export function FilamentPicker({ database, value, onChange, disabled }: { database: readonly QidiFilament[]; value: string | null; onChange: (id: string) => void; disabled?: boolean }) {
  const current = database.find((f) => f.id === value) ?? null
  const families = familiesOf(database)
  const family = current ? familyOf(current.type) : null
  const types = family ? typesOf(database, family) : []
  const brands = current ? brandsOf(database, current.type) : []
  const products = current ? productsOf(database, current.type, current.vendor) : []

  const pick = (f: QidiFilament | undefined) => f && onChange(f.id)
  const pickFamily = (fam: string) => pick(filamentForType(database, typesOf(database, fam)[0], current?.vendor ?? null))
  const pickType = (type: string) => pick(filamentForType(database, type, current?.vendor ?? null))
  const pickBrand = (vendor: string) => current && pick(productsOf(database, current.type, vendor)[0])

  return (
    <div className="grid gap-3.5">
      <div className="grid gap-2">
        <SectionLabel>{t('box.picker.material')}</SectionLabel>
        <Pills options={families} value={family} onChange={pickFamily} disabled={disabled} />
        {types.length > 1 && (
          <div className="ml-2 border-l-2 border-accent pl-3">
            <Pills options={types} value={current?.type ?? null} onChange={pickType} disabled={disabled} render={(type) => typeLabel(type, types)} />
          </div>
        )}
      </div>
      {current && <PillRow label={t('box.picker.brand')} options={brands} value={current.vendor} onChange={pickBrand} disabled={disabled} />}
      {products.length > 1 && (
        <PillRow label={t('box.picker.filament')} options={products.map((f) => f.id)} value={current?.id ?? null} onChange={onChange} disabled={disabled} render={(id) => productLabel(database.find((f) => f.id === id)!)} />
      )}
    </div>
  )
}

const ring = (on: boolean) => (on ? '0 0 0 2px var(--surface), 0 0 0 4px var(--accent)' : 'inset 0 0 0 1px rgb(128 128 128 / 0.45)')

function Swatch({ hex, on, size, title, disabled, onPick }: { hex: string; on: boolean; size: number; title: string; disabled?: boolean; onPick: () => void }) {
  return (
    <button type="button" role="radio" aria-checked={on} aria-label={title} title={title} disabled={disabled} onClick={onPick} className="grid flex-none place-items-center rounded-full border-0 p-0 disabled:opacity-45" style={{ width: size, height: size, background: hex, boxShadow: ring(on) }}>
      {on && <Check size={Math.round(size * 0.5)} color={qidiTextColor(hex)} />}
    </button>
  )
}

/**
 * Colors in use in the Box's slots, each once with the slots holding it, then the palette and a custom color behind +.
 * Without `custom`, only the palette can be picked. `cols` lays the palette out that many to a row on wider screens.
 * The label row names the chosen color, and `label={false}` leaves it out.
 */
export function ColorSwatches({ value, onChange, palette = PALETTE_HEXES, custom = true, inUse = [], cols, label, disabled, size = 30 }: { value: string | null; onChange: (c: string) => void; palette?: readonly string[]; custom?: boolean; inUse?: InUseColor[]; cols?: number; label?: ReactNode | false; disabled?: boolean; size?: number }) {
  const input = useRef<HTMLInputElement>(null)
  const picked = value?.toUpperCase() ?? null
  const isCustom = custom && picked != null && !palette.some((c) => sameColor(c, picked))
  const name = (hex: string) => colorLabel(hex, custom)
  return (
    <div className="grid gap-3">
      {inUse.length > 0 && (
        <div className="grid gap-2">
          <SectionLabel>{t('box.picker.in_use')}</SectionLabel>
          <div className="flex flex-wrap gap-x-3 gap-y-2" role="radiogroup" aria-label={t('box.picker.in_use')}>
            {inUse.map((c) => (
              <div key={c.hex} className="grid justify-items-center gap-1 text-center" style={{ maxWidth: Math.max(44, size + 14) }}>
                <Swatch hex={c.hex} on={sameColor(picked, c.hex)} size={size} title={`${c.slots.join(' ')} · ${name(c.hex)}`} disabled={disabled} onPick={() => onChange(c.hex)} />
                <span className="text-[11px] leading-tight font-semibold text-ink-3">{c.slots.join(' ')}</span>
              </div>
            ))}
          </div>
        </div>
      )}
      <div className="grid gap-2">
        {label !== false && (
          <div className="flex min-w-0 items-baseline gap-2">
            <SectionLabel>{label ?? t('box.picker.color')}</SectionLabel>
            {picked && <span className="truncate text-[12.5px] text-ink-3">{name(picked)}</span>}
          </div>
        )}
        <div className={`flex flex-wrap gap-2 ${cols ? 'md:grid' : ''}`} style={cols ? { gridTemplateColumns: `repeat(${cols}, ${size}px)` } : undefined} role="radiogroup" aria-label={t('box.picker.color')}>
          {palette.map((c) => (
            <Swatch key={c} hex={c} on={sameColor(picked, c)} size={size} title={name(c)} disabled={disabled} onPick={() => onChange(c.toUpperCase())} />
          ))}
          {custom && (
            <span className="relative flex-none">
              <button
                type="button"
                disabled={disabled}
                onClick={() => input.current?.click()}
                className="grid place-items-center rounded-full border border-dashed border-line-strong p-0 text-ink-2 disabled:opacity-45"
                style={{ width: size, height: size, background: isCustom ? picked! : 'transparent', boxShadow: isCustom ? ring(true) : undefined }}
                aria-label={isCustom ? name(picked!) : t('box.picker.custom_color')}
                title={isCustom ? name(picked!) : t('box.picker.custom_color')}
              >
                {isCustom ? <Check size={Math.round(size * 0.5)} color={qidiTextColor(picked)} /> : <Plus size={14} />}
              </button>
              <input ref={input} type="color" tabIndex={-1} aria-hidden className="pointer-events-none absolute inset-0 h-full w-full opacity-0" value={picked ?? '#FFFFFF'} onChange={(e) => onChange(e.target.value.toUpperCase())} />
            </span>
          )}
        </div>
      </div>
    </div>
  )
}
