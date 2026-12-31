// What the Filaments page filters and sorts the filament library by. A filament has the colors of the operator's spools
// of it and of the slots holding it, since the library itself has none.
import { draftOf, type FilamentDraft, type VoFilament } from '../../../state/filament-library-model'
import type { QidiBoxSlot } from '../../../qidi/qidi-box'
import { COLOR_GROUPS, colorGroup } from '../color-groups'
import { familiesOf, familyOf, holdsFilament } from '../filament-choices'

export const FILTERS = ['material', 'brand', 'color', 'show'] as const
export type Filter = (typeof FILTERS)[number]

/** What Show offers, in this order. */
const SHOW = ['spool', 'slot', 'yours', 'fiber', 'support', 'flexible', 'heats_box'] as const
export type Show = (typeof SHOW)[number]

export type LibraryRow = {
  f: VoFilament
  d: FilamentDraft
  /** The labels of the slots holding it. */
  slots: string[]
  /** As #RRGGBB, the slots' first and then the last used spools'. */
  colors: string[]
  /** What each filter finds it by. */
  has: Record<Filter, readonly string[]>
}

export type Picked = Record<Filter, readonly string[]>
export const NONE_PICKED: Picked = { material: [], brand: [], color: [], show: [] }

/** Every filament of the library, with the spools' colors by filament ID, or null while spools are kept nowhere. */
export function libraryRows(filaments: readonly VoFilament[], slots: readonly QidiBoxSlot[], spools: ReadonlyMap<string, readonly string[]> | null): LibraryRow[] {
  const holding = slots.filter(holdsFilament)
  return filaments.map((f) => {
    const d = draftOf(f.name, f.entry)
    const held = holding.filter((s) => s.filamentId === f.id)
    const colors = [...new Set([...held.map((s) => s.color), ...(spools?.get(f.id) ?? [])].filter((c) => c != null).map((c) => `#${c.replace(/^#/, '').toUpperCase()}`))]
    const family = familyOf(d.type)
    const show: Record<Show, boolean> = {
      spool: spools != null && (held.length > 0 || spools.has(f.id)),
      slot: held.length > 0,
      yours: f.origin !== 'valve_oil',
      fiber: /[CG]F/.test(d.type),
      support: d.support || d.type.endsWith('-S'),
      flexible: ['TPU', 'PEBA'].includes(family),
      heats_box: (d.boxMax ?? 0) > 0,
    }
    return {
      f,
      d,
      slots: held.map((s) => s.label),
      colors,
      has: { material: [family], brand: [d.vendor], color: [...new Set(colors.map(colorGroup).filter((c) => c != null))], show: SHOW.filter((s) => show[s]) },
    }
  })
}

/** Any of a filter's picks finds a filament, except that Show's narrow it further, as "in a slot" and "support" do. */
const passes = (row: LibraryRow, filter: Filter, picks: readonly string[]) =>
  !picks.length || (filter === 'show' ? picks.every((p) => row.has.show.includes(p)) : picks.some((p) => row.has[filter].includes(p)))

function matchesSearch({ f, d }: LibraryRow, search: string) {
  const text = `${d.vendor} ${d.name} ${d.type} ${f.id}`.toLowerCase()
  return search.toLowerCase().split(/\s+/).every((word) => text.includes(word))
}

/** The rows a search and the filters find, in the library's order. */
export const foundRows = (rows: readonly LibraryRow[], search: string, picked: Picked) => rows.filter((row) => matchesSearch(row, search.trim()) && FILTERS.every((filter) => passes(row, filter, picked[filter])))

const sortedBrands = (brands: readonly string[]) => [...new Set(brands)].sort((a, b) => Number(b === 'Generic') - Number(a === 'Generic') || a.localeCompare(b, undefined, { sensitivity: 'base' }))

export type FilterOption = { value: string; count: number }

/**
 * A filter's options, each with how many filaments picking it would find with the other filters and the search as they
 * are. One that would find none isn't offered, unless it's picked.
 */
export function filterOptions(rows: readonly LibraryRow[], search: string, picked: Picked, filter: Filter): FilterOption[] {
  // Show's own picks count too, as another one narrows them.
  const found = foundRows(rows, search, filter === 'show' ? picked : { ...picked, [filter]: [] })
  const counts = new Map<string, number>()
  for (const row of found) for (const value of row.has[filter]) counts.set(value, (counts.get(value) ?? 0) + 1)
  const all =
    filter === 'material' ? familiesOf(rows.map((r) => ({ id: r.f.id, name: r.d.name, type: r.d.type, vendor: r.d.vendor })))
    : filter === 'brand' ? sortedBrands(rows.map((r) => r.d.vendor).filter(Boolean))
    : filter === 'color' ? COLOR_GROUPS
    : SHOW
  return all.filter((value) => counts.has(value) || picked[filter].includes(value)).map((value) => ({ value, count: counts.get(value) ?? 0 }))
}

/** `picked` with a filter's option turned on or off. */
export const togglePick = (picked: Picked, filter: Filter, value: string): Picked => ({ ...picked, [filter]: picked[filter].includes(value) ? picked[filter].filter((v) => v !== value) : [...picked[filter], value] })

/**
 * The rows by material family, in the pickers' order, with any that has no type last. In each, the filaments in a slot
 * come first, then those with a spool, then by brand.
 */
export function rowsByFamily(rows: readonly LibraryRow[]): { family: string; rows: LibraryRow[] }[] {
  const brands = new Map(sortedBrands(rows.map((r) => r.d.vendor)).map((brand, at) => [brand, at]))
  const rank = (row: LibraryRow) => (row.slots.length ? 0 : row.has.show.includes('spool') ? 1 : 2)
  const sorted = [...rows].sort((a, b) => rank(a) - rank(b) || brands.get(a.d.vendor)! - brands.get(b.d.vendor)!)
  const families = familiesOf(rows.map((r) => ({ id: r.f.id, name: r.d.name, type: r.d.type, vendor: r.d.vendor })))
  return [...families, ''].map((family) => ({ family, rows: sorted.filter((row) => row.has.material[0] === family) })).filter((group) => group.rows.length)
}
