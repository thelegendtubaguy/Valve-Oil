// The printer's own spool library, which answers through Moonraker in Spoolman's shapes: the commands that change a
// slot's spool, what a slot shows of it, the weights, and the list of spools a page at a time.
import { t } from '../../i18n'
import { isRecord, records } from '../../lib/json'
import { createStore } from '../../lib/store'
import { errorText } from '../../lib/browser'
import { brandedName } from '../box/filament-choices'
import { isListed, toSpool, wholeGrams, type RawSpool, type Spool } from './spoolman'

// ---- a slot's spool ----

/** Starts a new spool for a slot (16: the external spool). */
export const newSpoolCommand = (slot: number) => `VO_SPOOL_LIBRARY SLOT=${slot} NEW=1`

/** Gives a slot a spool the library has, taking it off any other slot. */
export const giveSpoolCommand = (slot: number, id: number) => `VO_SPOOL_LIBRARY SLOT=${slot} SPOOL=${id}`

/** What a spool is called: its filament's brand and name, else its material, else its number. */
export const spoolName = ({ id, started_on: from, filament: f }: Spool) => (f.name ? brandedName(f.vendor?.name, f.name) : [f.vendor?.name, f.material].filter(Boolean).join(' ') || t('spoolman.spool_n', { id: from?.spool ?? id }))

/** What's used, which the spool's page has beside what's left. */
export const spoolUsed = (spool: Spool | null) => t('spoolman.library.used', { count: Math.round(spool?.used_weight ?? 0) })

/** What's shown of a spool: what's left once its weight is known, and what's used until then. Null is one with nothing counted yet. */
export const spoolCount = (spool: Spool | null) => (spool?.remaining_weight != null ? t('spoolman.library.left', { count: Math.round(Math.max(0, spool.remaining_weight)) }) : spoolUsed(spool))

// ---- weights ----

const MOST_GRAMS = 100_000
// Suggested for a spool with no starting weight.
const OFFERED_GRAMS = 1000

/** What's typed into the two fields. One that isn't there, or is empty, isn't given. */
export type WeightEntry = { start?: string; left?: string }

/**
 * The starting weight and what's left as their fields show them, following each other through what's used, and what Save
 * sends, which is only what was typed. With no starting weight saved the fields are empty and `hints` has what they
 * would be, and what's left alone makes the starting weight that plus what's used, as the library does. `body` is null
 * when there's nothing to save.
 */
export function weightFields(spool: Spool, entry: WeightEntry) {
  const used = Math.round(spool.used_weight ?? 0)
  const saved = spool.initial_weight != null ? Math.round(spool.initial_weight) : null
  const typed = (text: string | undefined, max: number) => (text == null || !text.trim() ? undefined : wholeGrams(text, max))
  const start = typed(entry.start, MOST_GRAMS)
  const most = start ?? saved ?? MOST_GRAMS
  const left = typed(entry.left, most)
  const startBad = start === null || start === 0
  const leftBad = left === null
  const shownStart = start ?? saved ?? (left != null ? left + used : OFFERED_GRAMS)
  const remaining = start == null && spool.remaining_weight != null ? Math.round(spool.remaining_weight) : Math.max(0, shownStart - used)
  const body: { initial_weight?: number; remaining_weight?: number } = {}
  if (start != null && start !== saved) body.initial_weight = start
  if (left != null && (saved == null || left !== remaining)) body.remaining_weight = left
  return {
    start: entry.start ?? (saved == null ? '' : String(shownStart)),
    left: entry.left ?? (saved == null ? '' : String(remaining)),
    hints: { start: String(shownStart), left: String(remaining) },
    startBad,
    leftBad,
    most,
    mostStart: MOST_GRAMS,
    body: startBad || leftBad || !Object.keys(body).length ? null : body,
  }
}

// ---- the list of spools, a page at a time ----

export const PAGE_SPOOLS = 50

/**
 * The query of the page starting at `before`, an earlier page's `next`. The library searches and sorts. `there` asks for
 * what's in paired printers' slots too, which this printer's own library knows.
 */
export function pageQuery(search: string, material: string | null, before: string | null, there = false) {
  const parts = { limit: String(PAGE_SPOOLS), before, search, material, there: there ? '1' : null }
  return Object.entries(parts).filter(([, value]) => value).map(([name, value]) => `${name}=${encodeURIComponent(value!)}`).join('&')
}

type PagesState = {
  /** The pages held, by their place in the list. */
  pages: ReadonlyMap<number, readonly Spool[]>
  /** Pages whose start is known, the next one to read included. */
  known: number
  error: string | null
}

/**
 * The spools matching a search and material, holding only the pages near the view. Of a page let go only its start and
 * height stay, and it's read again when it comes back into view.
 */
export class SpoolPages {
  readonly store = createStore<PagesState>({ pages: new Map(), known: 1, error: null })
  /** Each page's height when it was last held, which keeps its room in the list. */
  readonly heights: number[] = []
  readonly search: string
  readonly material: string | null
  private readonly there: boolean
  private starts: (string | null)[] = [null]
  private reading = new Set<number>()
  private readonly read: (query: string) => Promise<unknown>

  constructor(read: (query: string) => Promise<unknown>, search = '', material: string | null = null, there = false) {
    this.read = read
    this.search = search.trim()
    this.material = material
    this.there = there
  }

  /** Reads the pages in `near` that aren't held, and lets go of those not in `keep`. */
  show(near: Iterable<number>, keep: ReadonlySet<number>) {
    const { pages, error } = this.store.get()
    const kept = new Map([...pages].filter(([page]) => keep.has(page)))
    if (kept.size !== pages.size) this.store.set((s) => ({ ...s, pages: kept }))
    // After a failure nothing is read until retry.
    if (error != null) return
    for (const page of near) if (page < this.starts.length && !kept.has(page) && !this.reading.has(page)) void this.load(page)
  }

  /** Reads again after a failure. */
  retry() {
    this.store.set((s) => ({ ...s, error: null }))
  }

  async load(page: number) {
    this.reading.add(page)
    const start = this.starts[page]
    let read: Partial<PagesState> = {}
    try {
      const answer = await this.read(pageQuery(this.search, this.material, start, this.there))
      if (!isRecord(answer) || !Array.isArray(answer.spools)) throw new Error(t('spoolman.library.unavailable'))
      // An earlier page can have moved this one meanwhile. It's then read again if it's still in view.
      if (this.starts[page] === start) {
        const next = typeof answer.next === 'string' ? answer.next : null
        const { pages } = this.store.get()
        let kept = [...pages]
        // A spool used since can have moved the end of this page, and the pages after it no longer follow on.
        if ((this.starts[page + 1] ?? null) !== next) {
          this.starts.splice(page + 1, Infinity, ...(next != null ? [next] : []))
          kept = kept.filter(([p]) => p <= page)
        }
        read = { pages: new Map(kept).set(page, records(answer.spools).filter(isListed).map(toSpool)), known: this.starts.length }
      }
    } catch (e) {
      read = { error: errorText(e) }
    }
    this.reading.delete(page)
    this.store.set((s) => ({ ...s, ...read }))
  }

  /** A spool that changed, or null for one deleted, in the pages held. */
  changed(id: number, spool: RawSpool | null) {
    const { pages } = this.store.get()
    const held = [...pages].find(([, spools]) => spools.some((s) => s.id === id))
    if (!held) return
    const [page, spools] = held
    // A change doesn't say where the spool is.
    const next = spool ? spools.map((s) => (s.id === id ? toSpool({ ...spool, loaded_on: s.loaded_on }) : s)) : spools.filter((s) => s.id !== id)
    this.store.set((s) => ({ ...s, pages: new Map(s.pages).set(page, next) }))
  }
}

/**
 * The pages to read and to keep for a list whose first page starts at `top` in a window `height` tall, from each page's
 * height. A page is kept a little further out than it's read, so one at the edge isn't read again and again.
 */
export function pagesInView(top: number, height: number, heights: readonly number[], known: number) {
  const near: number[] = []
  const keep = new Set<number>()
  const within = (from: number, to: number, margin: number) => to >= -margin && from <= height + margin
  for (let page = 0, from = top; page < known; page++) {
    const to = from + (heights[page] ?? 0)
    if (within(from, to, height)) near.push(page)
    if (within(from, to, 2 * height)) keep.add(page)
    from = to
  }
  return { near, keep }
}
