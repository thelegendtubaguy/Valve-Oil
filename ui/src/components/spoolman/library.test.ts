import { describe, expect, it } from 'vitest'
import { giveSpoolCommand, newSpoolCommand, PAGE_SPOOLS, pageQuery, pagesInView, spoolCount, SpoolPages, weightFields } from './library'
import { toSpool, type RawSpool } from './spoolman'

const at = '2026-12-27T10:00:00Z'
const raw = (id: number, over: Partial<RawSpool> = {}): RawSpool => ({ id, archived: false, registered: at, used_weight: 12.4, filament: { id, registered: at, density: 1.24, diameter: 1.75, name: 'PLA Rapido', material: 'PLA' }, ...over })
const spool = (id: number, over: Partial<RawSpool> = {}) => toSpool(raw(id, over))
const weighed = (start: number, used: number) => spool(1, { initial_weight: start, used_weight: used, remaining_weight: Math.max(0, start - used) })

it('sends the commands Klipper takes', () => {
  expect(newSpoolCommand(16)).toBe('VO_SPOOL_LIBRARY SLOT=16 NEW=1')
  expect(giveSpoolCommand(0, 17)).toBe('VO_SPOOL_LIBRARY SLOT=0 SPOOL=17')
})

it("shows what's used until a spool has a weight, then what's left, in whole grams", () => {
  expect(spoolCount(spool(1))).toBe('12 g used')
  expect(spoolCount(weighed(1000, 12.4))).toBe('988 g left')
  expect(spoolCount(weighed(1000, 1031))).toBe('0 g left')
  expect(spoolCount(null)).toBe('0 g used')
})

describe('the weight fields', () => {
  it('are empty for a spool without a weight, with 1000 g suggested and nothing sent until something is typed', () => {
    expect(weightFields(spool(1), {})).toMatchObject({ start: '', left: '', hints: { start: '1000', left: '988' }, body: null })
    expect(weightFields(spool(1), { start: '750' })).toMatchObject({ left: '', hints: { left: '738' }, body: { initial_weight: 750 } })
    expect(weightFields(spool(1), { start: '1000' }).body).toEqual({ initial_weight: 1000 })
    expect(weightFields(spool(1), { start: ' ' }).body).toBeNull()
  })

  it("make the starting weight what's left plus what's used, as the library does", () => {
    expect(weightFields(spool(1), { left: '500' })).toMatchObject({ hints: { start: '512' }, body: { remaining_weight: 500 } })
  })

  it('send only what changed, and nothing when nothing did', () => {
    expect(weightFields(weighed(1000, 100), {}).body).toBeNull()
    expect(weightFields(weighed(1000, 100), { start: '1000', left: '900' }).body).toBeNull()
    expect(weightFields(weighed(1000, 100), { start: '800' })).toMatchObject({ left: '700', body: { initial_weight: 800 } })
    expect(weightFields(weighed(1000, 100), { left: '850' }).body).toEqual({ remaining_weight: 850 })
    expect(weightFields(weighed(1000, 100), { start: '800', left: '650' }).body).toEqual({ initial_weight: 800, remaining_weight: 650 })
  })

  it("refuse more left than the starting weight, no starting weight, and what isn't a number", () => {
    expect(weightFields(weighed(1000, 100), { left: '1001' })).toMatchObject({ leftBad: true, most: 1000, body: null })
    expect(weightFields(weighed(1000, 100), { start: '0' })).toMatchObject({ startBad: true, body: null })
    expect(weightFields(spool(1), { start: 'x' })).toMatchObject({ startBad: true, body: null })
  })
})

describe('the list of spools', () => {
  it('ask for one page, with the search as text', () => {
    expect(pageQuery('', null, null)).toBe(`limit=${PAGE_SPOOLS}`)
    expect(pageQuery('PLA+ & co', 'PA6-CF', '17-3')).toBe(`limit=${PAGE_SPOOLS}&before=17-3&search=PLA%2B%20%26%20co&material=PA6-CF`)
  })

  const library = (count: number) => {
    const queries: string[] = []
    const read = async (query: string) => {
      queries.push(query)
      const from = Number(new URLSearchParams(query).get('before') ?? 0)
      const spools = Array.from({ length: Math.min(PAGE_SPOOLS, count - from) }, (_, i) => raw(from + i + 1))
      return { spools, next: from + PAGE_SPOOLS < count ? String(from + PAGE_SPOOLS) : null }
    }
    return { queries, read }
  }

  it('hold only the pages kept, and read one again from where it starts', async () => {
    const { queries, read } = library(PAGE_SPOOLS * 40)
    const pages = new SpoolPages(read)
    for (let page = 0; page < 40; page++) {
      pages.show([page], new Set([page - 1, page]))
      await Promise.resolve()
      await Promise.resolve()
      expect(pages.store.get().pages.size).toBeLessThanOrEqual(2)
    }
    expect(queries).toHaveLength(40)
    expect(pages.store.get().known).toBe(40)
    pages.show([3], new Set([3]))
    await Promise.resolve()
    await Promise.resolve()
    expect(queries.at(-1)).toBe(`limit=${PAGE_SPOOLS}&before=${3 * PAGE_SPOOLS}`)
    expect([...pages.store.get().pages.keys()]).toEqual([3])
  })

  it('read the pages after one again when a spool used meanwhile moved its end', async () => {
    let order = Array.from({ length: PAGE_SPOOLS * 3 }, (_, i) => i + 1)
    const pages = new SpoolPages(async (query) => {
      const before = new URLSearchParams(query).get('before')
      const from = before == null ? 0 : order.indexOf(Number(before)) + 1
      const ids = order.slice(from, from + PAGE_SPOOLS)
      return { spools: ids.map((id) => raw(id)), next: from + PAGE_SPOOLS < order.length ? String(ids.at(-1)) : null }
    })
    for (const page of [0, 1, 2]) await pages.load(page)
    const used = PAGE_SPOOLS * 2 + 5
    order = [used, ...order.filter((id) => id !== used)]
    await pages.load(0)
    expect([...pages.store.get().pages.keys()]).toEqual([0])
    for (const page of [1, 2]) await pages.load(page)
    expect([...pages.store.get().pages.values()].flat().map((s) => s.id)).toEqual(order)
  })

  it("keep where a spool is when it changes, and hold what's only in another printer's slot", async () => {
    const on = { id: 'plus5', name: 'Plus 5', slot: 0 }
    const queries: string[] = []
    const pages = new SpoolPages(async (query) => {
      queries.push(query)
      return { spools: [{ ...raw(1), loaded_on: on }, { ...raw(1), id: -65, loaded_on: on }, { ...raw(1), id: -66 }], next: null }
    }, '', null, true)
    await pages.load(0)
    expect(queries).toEqual([`limit=${PAGE_SPOOLS}&there=1`])
    pages.changed(1, raw(1, { used_weight: 99 }))
    const held = pages.store.get().pages.get(0)!
    expect(held.map((s) => [s.id, s.loaded_on])).toEqual([[1, on], [-65, on]])
    expect(held[0].used_weight).toBe(99)
  })

  it('read nothing more after a failure until asked to', async () => {
    let fail = true
    let reads = 0
    const pages = new SpoolPages(async () => {
      reads++
      if (fail) throw new Error('not reachable')
      return { spools: [raw(1)], next: null }
    })
    await pages.load(0)
    expect(pages.store.get().error).toBe('not reachable')
    pages.show([0], new Set([0]))
    expect(reads).toBe(1)
    fail = false
    pages.retry()
    pages.show([0], new Set([0]))
    await Promise.resolve()
    await Promise.resolve()
    expect(pages.store.get()).toMatchObject({ error: null })
    expect(pages.store.get().pages.get(0)).toHaveLength(1)
  })

  it('follow a change to a spool shown, and drop one deleted', async () => {
    const pages = new SpoolPages(library(3).read)
    await pages.load(0)
    pages.changed(2, raw(2, { used_weight: 99 }))
    expect(pages.store.get().pages.get(0)!.map((s) => s.used_weight)).toEqual([12.4, 99, 12.4])
    pages.changed(2, null)
    pages.changed(7, raw(7))
    expect(pages.store.get().pages.get(0)!.map((s) => s.id)).toEqual([1, 3])
  })

  it('come from the pages near the view, kept a little further out than they are read', () => {
    const heights = Array(20).fill(1000)
    expect(pagesInView(0, 800, heights, 20)).toEqual({ near: [0, 1], keep: new Set([0, 1, 2]) })
    expect(pagesInView(-10_000, 800, heights, 20)).toEqual({ near: [9, 10, 11], keep: new Set([8, 9, 10, 11, 12]) })
  })
})
