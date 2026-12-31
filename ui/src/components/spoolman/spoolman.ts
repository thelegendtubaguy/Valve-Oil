// Spoolman logic ported from the Fluidd fork's Spoolman store and card (src/store/spoolman/, src/components/widgets/
// spoolman/), plus the per-slot spools Valve Oil's vo_spool_library Klipper module reports. The printer's own spool
// library answers in the same shapes (library.ts). Setting keys and sort keys follow Fluidd's uiSettings.spoolman, so
// both UIs share them in the `fluidd` database namespace.
import type { MessageKey } from '../../i18n'
import { collator } from '../files/fs'
import { isRecord, record, strings } from '../../lib/json'
import { QIDI_BOX_EXTERNAL_SLOT, qidiBoxSlotLabel } from '../../qidi/qidi-box'

// ---- Spoolman's API shapes, as Moonraker's proxy passes them through ----

export type RawVendor = { id: number; registered: string; name: string; comment?: string; empty_spool_weight?: number }

export type RawFilament = {
  id: number
  registered: string
  density: number
  diameter: number
  name?: string
  vendor?: RawVendor
  material?: string
  price?: number
  weight?: number
  spool_weight?: number
  comment?: string
  settings_extruder_temp?: number
  settings_bed_temp?: number
  color_hex?: string
  multi_color_hexes?: string
  /** `longitudinal` for colors that change along the filament, `coaxial` for colors side by side. */
  multi_color_direction?: string
  /** In the printer's library, the filament library's ID. A Spoolman server puts IDs of its own there. */
  external_id?: string
}

export type RawSpool = {
  id: number
  registered: string
  filament: RawFilament
  first_used?: string
  last_used?: string
  price?: number
  remaining_weight?: number
  initial_weight?: number
  spool_weight?: number
  used_weight?: number
  remaining_length?: number
  used_length?: number
  location?: string
  lot_nr?: string
  comment?: string
  archived: boolean
  /** A spool another printer started, with its number there. `id` is this printer's own, which every call takes. */
  started_on?: { id: string; name?: string; spool: number }
  /** The paired printer that has it in a slot, in the list of all spools. One with an `id` below 0 is known only from there. */
  loaded_on?: { id: string; name?: string; slot: number }
}

/** A spool with the values Fluidd derives: its display name, colors, lengths from weights, and how full it is. */
export type Spool = Omit<RawSpool, 'filament' | 'registered' | 'first_used' | 'last_used'> & {
  filament: Omit<RawFilament, 'registered' | 'multi_color_hexes' | 'color_hex'> & { color_hex?: string; colors?: string[] }
  filament_name: string
  registered: number
  first_used?: number
  last_used?: number
  initial_length?: number
  /** Percent left, 0 to 100. */
  progress?: number
}

// l[mm] = m[g] / D[g/cm³] / A[mm²] × 1000 mm³/cm³
export function weightToLength(weight: number, filament: Pick<RawFilament, 'density' | 'diameter'>) {
  return (weight / filament.density / ((Math.PI / 4) * filament.diameter ** 2)) * 1000
}

const time = (v: string | undefined) => {
  if (!v) return undefined
  const t = Date.parse(v)
  return Number.isFinite(t) ? t : undefined
}

export function toSpool(spool: RawSpool): Spool {
  const f = spool.filament
  const color_hex = f.color_hex ? `#${f.color_hex}` : undefined
  const multi = f.multi_color_hexes ? f.multi_color_hexes.split(',').map((x) => `#${x}`) : undefined
  const filament = {
    ...f,
    color_hex,
    colors: multi?.length ? multi : color_hex ? [color_hex] : undefined,
    spool_weight: f.spool_weight ?? f.vendor?.empty_spool_weight,
  }
  const initial_weight = spool.initial_weight ?? f.weight
  const length = (w: number | undefined) => (w != null ? weightToLength(w, f) : undefined)
  return {
    ...spool,
    filament,
    filament_name: [f.vendor?.name, f.name].filter(Boolean).join(' - ') || String(spool.id),
    registered: time(spool.registered) ?? 0,
    first_used: time(spool.first_used),
    last_used: time(spool.last_used),
    price: spool.price ?? f.price,
    initial_weight,
    spool_weight: spool.spool_weight ?? filament.spool_weight,
    remaining_length: spool.remaining_length ?? length(spool.remaining_weight),
    used_length: spool.used_length ?? length(spool.used_weight),
    initial_length: length(initial_weight),
    progress: initial_weight && spool.used_weight != null ? ((initial_weight - spool.used_weight) / initial_weight) * 100 : undefined,
  }
}

/**
 * A spool's number as the operator knows it: "#17", or "Max 4 #17" for one started on another printer, which `nameOf`
 * names as it's called now while the two are paired.
 */
export function spoolNumber({ id, started_on: from }: Pick<Spool, 'id' | 'started_on'>, nameOf: (printer: string) => string | undefined): string {
  const name = from && (nameOf(from.id) ?? from.name)
  return name ? `${name} #${from.spool}` : `#${id}`
}

/** The paired printer and slot a spool is in, "Max 4 · 1A", or null when it's in none. */
export function loadedOn({ loaded_on: at }: Pick<Spool, 'loaded_on'>, nameOf: (printer: string) => string | undefined): string | null {
  return at ? [nameOf(at.id) ?? at.name, qidiBoxSlotLabel(at.slot)].filter(Boolean).join(' · ') : null
}

/** Whether a spool is known only from another printer's slot, so there's nothing to open or change here. */
export const onlyThere = ({ id }: Pick<Spool, 'id'>) => id < 0

/** How much of a spool is left, 0 to 1, or undefined while its starting weight isn't known. */
export const spoolLeft = (spool: Spool | null | undefined) => (spool?.progress == null ? undefined : Math.min(100, Math.max(0, spool.progress)) / 100)

const LOW_GRAMS = 100
/** Whether so little is left on a spool that its grams are amber, by the whole grams shown. One whose weight isn't known never is. */
export const isLow = (spool: Spool | null | undefined) => spool?.remaining_weight != null && Math.round(spool.remaining_weight) < LOW_GRAMS

// ---- Moonraker's proxy ----

export const isSpoolId = (id: unknown): id is number => typeof id === 'number' && Number.isSafeInteger(id) && id > 0

/** Older proxies return the body directly. A missing spool is different from a failed read. */
export function unwrapProxy(value: unknown): unknown {
  if (!isRecord(value) || !('response' in value && 'error' in value)) return value
  const { response, error } = value
  if (error == null) return response
  if (isRecord(error) && error.status_code === 404) return null
  throw new Error(isRecord(error) && typeof error.message === 'string' ? error.message : String(error))
}

/** A row of the library's list, which may also be what's only in a paired printer's slot. */
export const isListed = (value: unknown): value is RawSpool => isSpool(value) || (isRecord(value) && isRecord(value.loaded_on) && typeof value.id === 'number' && value.id < 0 && isSpool({ ...value, id: 1 }))

export function isSpool(value: unknown): value is RawSpool {
  if (!isRecord(value) || !isSpoolId(value.id) || typeof value.archived !== 'boolean') return false
  const f = value.filament
  if (!isRecord(f) || !isSpoolId(f.id) || typeof f.density !== 'number' || typeof f.diameter !== 'number') return false
  if (f.vendor != null && !isRecord(f.vendor)) return false
  return [value.location, value.comment, f.name, f.material, f.color_hex, f.multi_color_hexes, f.vendor?.name].every(
    (field) => field == null || typeof field === 'string',
  )
}

export function spoolChange(value: unknown) {
  if (!isRecord(value) || value.resource !== 'spool' || !isRecord(value.payload)) return
  const { type, payload } = value
  if (type === 'deleted' && isSpoolId(payload.id)) return { id: payload.id, spool: null }
  if ((type === 'added' || type === 'updated') && isSpool(payload)) return { id: payload.id, spool: payload }
}

// ---- Spoolman's address ----

/** Fluidd's is-loopback, without ipaddr.js: localhost, 127.0.0.0/8, ::1, and IPv4-mapped loopback. */
export function isLoopback(hostname: string) {
  let h = hostname.trim().toLowerCase()
  if (h.startsWith('[') && h.endsWith(']')) h = h.slice(1, -1)
  if (h === 'localhost') return true
  const v4 = (s: string) => /^127(\.\d{1,3}){3}$/.test(s) && s.split('.').every((n) => Number(n) <= 255)
  if (v4(h)) return true
  if (h === '::1' || /^(0{0,4}:){7}0{0,3}1$/.test(h)) return true
  const mapped = /^::ffff:(.+)$/.exec(h)?.[1]
  if (mapped) {
    if (v4(mapped)) return true
    // URL() writes a mapped address in hex: ::ffff:7f00:1.
    const hex = /^([0-9a-f]{1,4}):[0-9a-f]{1,4}$/.exec(mapped)?.[1]
    if (hex) return parseInt(hex, 16) >> 8 === 127
  }
  return false
}

/**
 * Spoolman's address from moonraker.conf's [spoolman] server, as the browser reaches it. A loopback address means
 * Spoolman runs on the printer, so it's the printer's address from here, and there is none until that is known.
 */
export function spoolmanUrl(server: string | undefined, printerOrigin: string | null | undefined): string | undefined {
  if (typeof server !== 'string' || !server.trim()) return undefined
  try {
    const url = new URL(/^https?:\/\//.test(server) ? server : `http://${server}`)
    if (url.username || url.password || url.search || url.hash) return undefined
    if (isLoopback(url.hostname)) {
      if (!printerOrigin) return undefined
      const api = new URL(printerOrigin).hostname
      if (!isLoopback(api)) url.hostname = api
    }
    return url.toString()
  } catch {
    return undefined
  }
}

/** The spool's page in Spoolman's web UI. */
export function spoolPageUrl(url: string, id: number) {
  return `${url.replace(/\/+$/, '')}/spool/show/${id}`
}

// ---- the selection dialog: search, filter, sort ----

/** Fluidd's filterResults: the ID, comment, filament name, material, or vendor contains the query. */
export function matchesSearch(spool: Spool, query: string) {
  const q = query.trim().toLowerCase()
  if (!q) return true
  return [spool.id, spool.comment, spool.filament.name, spool.filament.material, spool.filament.vendor?.name].some((v) => v != null && String(v).toLowerCase().includes(q))
}

export type SortOrder = { key: string | null; desc: boolean | null }

/** Fluidd's default, uiSettings.spoolman.selectionDialogSortOrder. */
export const DEFAULT_SORT: SortOrder = { key: 'last_used', desc: false }

// Fluidd's table columns, by the key its sort order stores, with their label's message.
export const SORT_KEYS: { key: string; msg: MessageKey }[] = [
  { key: 'filament_name', msg: 'common.filament' },
  { key: 'id', msg: 'spoolman.sort.id' },
  { key: 'filament.material', msg: 'spoolman.row.material' },
  { key: 'remaining_weight', msg: 'spoolman.sort.remaining_weight' },
  { key: 'used_weight', msg: 'spoolman.sort.used_weight' },
  { key: 'location', msg: 'spoolman.row.location' },
  { key: 'first_used', msg: 'spoolman.row.first_used' },
  { key: 'last_used', msg: 'spoolman.row.last_used' },
]

function valueAt(spool: Spool, path: string): unknown {
  let v: unknown = spool
  for (const part of path.split('.')) v = v != null && typeof v === 'object' ? (v as Record<string, unknown>)[part] : undefined
  return v
}

/** Sorted by a Fluidd column key. Spools without the value, such as never used ones by last used, go last either way. */
export function sortSpools(spools: Spool[], order: SortOrder): Spool[] {
  const key = order.key
  if (!key) return spools
  const dir = order.desc ? -1 : 1
  return [...spools].sort((a, b) => {
    const va = valueAt(a, key)
    const vb = valueAt(b, key)
    const na = va == null || va === ''
    const nb = vb == null || vb === ''
    if (na || nb) return na === nb ? a.id - b.id : na ? 1 : -1
    const c = typeof va === 'number' && typeof vb === 'number' ? va - vb : collator.compare(String(va), String(vb))
    return c * dir || a.id - b.id
  })
}

/** Unarchived spools matching the search and material, in the chosen order. */
export function selectableSpools(spools: Spool[], query: string, material: string | null, order: SortOrder) {
  return sortSpools(
    spools.filter((s) => !s.archived && matchesSearch(s, query) && (material == null || (s.filament.material ?? '') === material)),
    order,
  )
}

export function materials(spools: Spool[]) {
  return [...new Set(spools.filter((s) => !s.archived).map((s) => s.filament.material ?? ''))].filter(Boolean).sort(collator.compare)
}

// ---- checks before changing the spool during a print ----

export type SpoolCheck = 'mismatched_filament' | 'no_required_length' | 'no_filament'

/**
 * Fluidd's checks when a spool is picked while a print is under way: the material differs from the slicer's, the file
 * doesn't say how much it needs, or the spool hasn't enough left for the rest of the print.
 */
export function spoolChecks(
  spool: Spool,
  job: { state: string; filamentUsed: number; filamentTotal: number | undefined; filamentTypes: string[] },
  warn: { mismatch: boolean; notEnough: boolean },
): SpoolCheck[] {
  if (['complete', 'cancelled'].includes(job.state)) return []
  const out: SpoolCheck[] = []
  const material = spool.filament.material?.toLowerCase()
  const types = job.filamentTypes.map((t) => t.toLowerCase())
  if (warn.mismatch && material && types.length && !types.includes(material)) out.push('mismatched_filament')
  let required = job.filamentTotal
  if (required && ['printing', 'paused'].includes(job.state)) required = Math.max(required - job.filamentUsed, 0)
  if (!required) out.push('no_required_length')
  else if (warn.notEnough && spool.remaining_length != null && required >= spool.remaining_length) out.push('no_filament')
  return out
}

/** The slicer's filament types from file metadata, which Moonraker gives as one ';'-separated string. */
export function fileFilamentTypes(value: unknown): string[] {
  if (Array.isArray(value)) return value.map(String).filter(Boolean)
  if (typeof value !== 'string') return []
  return value
    .split(/[;,]/)
    .map((s) => s.trim().replace(/^"|"$/g, ''))
    .filter(Boolean)
}

/** Each check's question, as a message key. */
export const CHECK_TEXT: Record<SpoolCheck | 'no_spool', MessageKey> = {
  no_spool: 'spoolman.check.no_spool',
  no_filament: 'spoolman.check.no_filament',
  no_required_length: 'spoolman.check.no_required_length',
  mismatched_filament: 'spoolman.check.mismatched_filament',
}

/** Older Klipper modules don't support registering new spools. Zero uses the catalog weight. */
export function registration(status: Record<string, unknown> | undefined) {
  const on = status?.auto_create
  const grams = status?.starting_weight
  if (typeof on !== 'boolean' || typeof grams !== 'number' || !Number.isInteger(grams) || grams < 0 || grams > 100000) return null
  return { on, grams }
}

/** Without an entry the switch keeps the saved starting weight. An entry of 0 uses the catalog's. */
export function registrationCommand(on: boolean, entry?: string) {
  if (entry === undefined) return `VO_SPOOL_LIBRARY AUTO_CREATE=${on ? 1 : 0}`
  const grams = entry.trim() === '' ? 0 : wholeGrams(entry, 100000)
  return grams == null ? null : `VO_SPOOL_LIBRARY AUTO_CREATE=1 WEIGHT=${grams}`
}

// ---- per-slot spools from vo_spool_library ----

/** `needsSpool`: slots whose spool tag belongs to no spool yet, so they have none. */
export type SlotSpools = { loadedSlot: number | null; spools: Map<number, number>; needsSpool: Set<number> }

const slotNumber = (v: unknown) => {
  if (typeof v !== 'string') return null
  const m = /^slot(\d+)$/.exec(v)
  if (!m) return null
  const n = Number(m[1])
  return n >= 0 && n <= QIDI_BOX_EXTERNAL_SLOT ? n : null
}

/** Where spools are kept: in the printer's library or on a Spoolman server. */
export type SpoolPlace = 'library' | 'spoolman'

/** vo_spool_library's status: `spools` maps 'slotN' to a spool ID, `loaded_slot` is 'slotN' or null, `needs_spool` lists
 * 'slotN's with a new spool tag and no spool, and `place` says whose spools they are. Null unless they're `place`'s, as
 * each place numbers its own. */
export function slotSpools(status: Record<string, unknown> | undefined, place: SpoolPlace): SlotSpools | null {
  if (status?.place !== place) return null
  const spools = new Map<number, number>()
  for (const [k, v] of Object.entries(record(status.spools))) {
    const slot = slotNumber(k)
    if (slot != null && isSpoolId(v)) spools.set(slot, v)
  }
  const needsSpool = new Set<number>()
  for (const v of strings(status.needs_spool)) {
    const slot = slotNumber(v)
    if (slot != null && !spools.has(slot)) needsSpool.add(slot)
  }
  return { loadedSlot: slotNumber(status.loaded_slot), spools: new Map([...spools].sort((a, b) => a[0] - b[0])), needsSpool }
}

/** Changes when the loaded slot, a slot's spool or the slots needing a spool change. Registration settings share
 * vo_spool_library's status but don't change which spools a slot list needs. */
export function assignmentKey(slots: SlotSpools | null): string | null {
  return slots && `${slots.loadedSlot}:${[...slots.spools].join()}:${[...slots.needsSpool].join()}`
}

// ---- formatting, as Fluidd's getReadableWeightString and getReadableLengthString ----

/** The grams typed into Filament left, when they're a whole number from 0 to max; else null. */
export function wholeGrams(text: string, max: number): number | null {
  const v = text.trim()
  if (!/^\d+$/.test(v)) return null
  const n = Number(v)
  return n <= max ? n : null
}

export function fmtLength(mm: number | undefined) {
  if (mm == null || !Number.isFinite(mm)) return '—'
  const a = Math.abs(mm)
  if (a >= 1000) return `${(mm / 1000).toFixed(2)} m`
  if (a > 100) return `${(mm / 10).toFixed(1)} cm`
  return `${mm.toFixed(1)} mm`
}
