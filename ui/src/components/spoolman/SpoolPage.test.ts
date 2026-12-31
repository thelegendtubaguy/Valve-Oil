// @vitest-environment happy-dom
// A slot's spool in the printer's library: on its tile and in its details, its page, the list to choose one from, and
// the Spools page.
import { afterEach, expect, it, vi } from 'vitest'
import { createElement } from 'react'
import { act, button, click, render, typeInto } from '../../test/dom'
import { SLOT_SPOOL } from '../box/BoxUnits'
import { PAGE_SPOOLS } from './library'

const at = '2026-12-27T10:00:00Z'
type Row = { on?: { id: string; name: string; slot: number }; id: number; used: number; start?: number; filament?: Record<string, unknown>; from?: { id: string; name?: string; spool: number } }
const view = ({ id, used, start, filament = {}, from, on }: Row) => ({
  ...(on ? { loaded_on: on } : {}),
  ...(from ? { started_on: from } : {}),
  id, archived: false, registered: at, first_used: at, last_used: at, used_weight: used,
  ...(start == null ? {} : { initial_weight: start, remaining_weight: Math.max(0, start - used) }),
  filament: { id: Math.abs(id), registered: at, density: 1.24, diameter: 1.75, name: 'QIDI PLA Basic', material: 'PLA', color_hex: 'FF0000', external_id: 'QFA01', vendor: { id: 1, registered: at, name: 'QIDI' }, ...filament },
})
const LISTS = {
  database: [
    { id: 'QFA01', name: 'QIDI PLA Basic', type: 'PLA', vendor: 'QIDI' },
    { id: 'QFB02', name: 'Fennec PETG Pro', type: 'PETG', vendor: 'Fennec' },
  ],
  databaseError: false,
}

type What = 'tiles' | 'panel' | 'page' | 'screen'

// A printer with one Box whose slots 1A, 1B, and 1C hold filament, and `slots` their spools.
async function start(rows: Row[], slots: Record<string, number>, place: string | null = 'library', hash = '') {
  vi.resetModules()
  vi.useFakeTimers()
  vi.stubGlobal('location', new URL(`http://printer.test/valve-oil/${hash}`))
  // The filament library's service doesn't answer, so the lists set below stay.
  vi.stubGlobal('fetch', async () => new Response(null, { status: 503 }))
  const { client, printer } = await import('../../state/printer')
  const { filamentLists } = await import('../../state/box')
  const { SlotPanel } = await import('../box/SlotPanel')
  const { BoxUnits } = await import('../box/BoxUnits')
  const { SpoolPage } = await import('./SpoolPage')
  const { FilamentsScreen } = await import('../../screens/Filaments')
  const { Toasts } = await import('../toast')
  const { AskHost } = await import('../ui')
  const { useBox, slotByIndex } = await import('../../state/box')
  const library = new Map(rows.map((r) => [r.id, r]))
  const requests: { method: string; path: string; query?: string; body?: Record<string, number> }[] = []
  const scripts: string[] = []
  const page = { onDelete: () => {} }
  const over = { refuse: null as string | null, connected: true, answers: true }

  const setSlots = (next: Record<string, number>) =>
    printer.set((s) => ({ ...s, status: { ...s.status, vo_spool_library: { place, loaded_slot: 'slot0', spools: next, needs_spool: [], auto_create: false, starting_weight: 0 } } }))
  const notify = (method: string, params: unknown) => act(() => (client as unknown as { handlers: Map<string, Set<(p: unknown[]) => void>> }).handlers.get(method)?.forEach((fn) => fn([params])))
  const event = (type: string, payload: unknown) => notify('notify_vo_spool_library_changed', { type, resource: 'spool', payload })

  function proxy({ request_method: method, path, query, body }: Record<string, never>) {
    requests.push({ method, path, query, body })
    const refuse = (status_code: number, message: string) => ({ response: null, error: { status_code, message } })
    if (!over.connected) return refuse(503, 'Spoolman server not reachable')
    if (path === '/v1/material') return { response: ['PETG', 'PLA'], error: null }
    // A Spoolman server gives the whole list.
    if (path === '/v1/spool' && !query) return { response: [...library.values()].map(view), error: null }
    if (path === '/v1/spool') {
      const q = new URLSearchParams(query)
      const from = Number(q.get('before') ?? 0)
      const match = [...library.values()].map(view).filter((s) => !q.get('search') || s.filament.name.toLowerCase().includes(q.get('search')!)).filter((s) => !q.get('material') || s.filament.material === q.get('material'))
      const end = from + Number(q.get('limit'))
      return { response: { spools: match.slice(from, end), next: end < match.length ? String(end) : null }, error: null }
    }
    const row = library.get(Number(String(path).split('/').at(-1)))
    if (!row) return refuse(404, 'No such spool')
    if (method === 'DELETE') {
      library.delete(row.id)
      page.onDelete()
    }
    if (method === 'PATCH') {
      if (over.refuse) return refuse(400, over.refuse)
      const { initial_weight, remaining_weight } = body as { initial_weight?: number; remaining_weight?: number }
      row.start = initial_weight ?? row.start ?? remaining_weight! + row.used
      if (remaining_weight != null) row.used = row.start - remaining_weight
    }
    return { response: view(row), error: null }
  }
  vi.spyOn(client, 'call').mockImplementation(async (method: string, params?: Record<string, unknown>) => {
    if (method === 'server.spoolman.status') return { spoolman_connected: over.connected, vo_spool_changes: true } as never
    if (method === 'server.spoolman.get_spool_id') return { spool_id: null } as never
    if (method === 'server.spoolman.proxy') return proxy(params as never) as never
    return {} as never
  })
  vi.spyOn(client, 'gcode').mockImplementation(async (script: string) => {
    scripts.push(script)
    const [, slot, id] = /^VO_SPOOL_LIBRARY SLOT=(\d+) SPOOL=(\d+)$/.exec(script) ?? []
    if (slot && over.answers) setTimeout(() => setSlots({ ...slots, [`slot${slot}`]: Number(id) }), 700)
    return 'ok' as never
  })
  client.state = 'open'
  filamentLists.set(LISTS as never)
  printer.set((s) => ({
    ...s, conn: 'open', klippy: 'ready', server: { components: place === 'library' ? ['vo_spool_library'] : place ? ['spoolman'] : [] } as never,
    status: {
      multi_color_controller: {}, print_stats: { state: 'standby' },
      save_variables: { variables: { box_count: 1, enable_box: 1, slot_sync: 'slot-1', filament_slot0: 'QFA01', filament_slot1: 'QFA01', filament_slot2: 'QFA01', color_slot0: ['00FF00'], color_slot1: ['2F6BFF'], color_slot2: ['2F6BFF'] } },
      'box_stepper slot0': { runout_button: 0 }, 'box_stepper slot1': { runout_button: 0 }, 'box_stepper slot2': { runout_button: 0 }, 'box_stepper slot3': { runout_button: 1 },
    },
  }))
  setSlots(slots)

  const settle = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms))
  function Shown({ what, index }: { what: What; index: number }) {
    const box = useBox()
    const slot = slotByIndex(box, index)!
    if (what === 'screen') return createElement(FilamentsScreen)
    if (what === 'tiles') return createElement(BoxUnits, { box, selected: null, onSelect() {}, onTool() {}, onHeater() {} })
    return what === 'panel' ? createElement(SlotPanel, { box, slot }) : createElement(SpoolPage, { slot, onClose })
  }
  const onClose = vi.fn()
  const show = async (what: What, index = 0) => {
    const el = render(createElement('div', null, createElement(Shown, { what, index }), createElement(Toasts), createElement(AskHost))).container
    await settle()
    return el
  }
  const reconnect = () => act(() => printer.set((s) => ({ ...s, server: { ...s.server! } })))
  return Object.assign(page, { show, settle, requests, scripts, library, over, notify, event, setSlots, reconnect, onClose, text: () => document.body.textContent ?? '' })
}

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

const FULL = [{ id: 1, used: 12.4 }, { id: 2, used: 12.4, start: 1000 }, { id: 9, used: 300 }]
const fields = () => [...document.querySelectorAll<HTMLInputElement>('form input')]
const listed = () => [...document.querySelectorAll('[data-page] button')].map((b) => Number(/#(\d+)/.exec(b.textContent!)![1]))

it("shows what's used or left on each slot's tile, reading only the slots' spools", async () => {
  const p = await start(FULL, { slot0: 1, slot1: 2 })
  const el = await p.show('tiles')
  expect(el.textContent).toContain('12 g used')
  expect(el.textContent).toContain('988 g left')
  expect(p.requests.map((r) => r.path).sort()).toEqual(['/v1/spool/1', '/v1/spool/2'])
  p.event('updated', view({ id: 2, used: 100, start: 1000 }))
  expect(el.textContent).toContain('900 g left')
  // A change to a spool in no slot isn't kept or read.
  p.event('updated', view({ id: 9, used: 700 }))
  expect(el.textContent).not.toContain('700 g')
  act(() => p.setSlots({ slot0: 9, slot1: 2 }))
  await p.settle()
  expect(el.textContent).toContain('300 g used')
  expect(p.requests).toHaveLength(3)
})

it('shows slots as they are with spools off while the library is stopped, and the counts once it is back', async () => {
  const p = await start(FULL, { slot0: 1 })
  const el = await p.show('panel')
  expect(button(el, '12 g used')).toBeDefined()
  p.over.connected = false
  p.notify('notify_spoolman_status_changed', { spoolman_connected: false })
  expect(button(el, '12 g used')).toBeUndefined()
  expect(p.text()).not.toMatch(/spool library|Spoolman/i)
  p.over.connected = true
  p.notify('notify_spoolman_status_changed', { spoolman_connected: true })
  await p.settle()
  expect(button(el, '12 g used')).toBeDefined()

  // One read that fails, with the connection up, lasts until the library is heard from again.
  p.over.connected = false
  p.setSlots({ slot0: 1, slot1: 2 })
  await p.settle()
  p.over.connected = true
  p.event('updated', view(p.library.get(1)!))
  await p.settle()
  expect(p.requests.filter((r) => r.path === '/v1/spool/2').length).toBeGreaterThan(1)
})

it.each([['spoolman'], [null]])('shows and reads nothing of the library while spools are kept elsewhere (%s)', async (place) => {
  const p = await start(FULL, { slot0: 1 }, place)
  const el = await p.show('panel')
  expect(el.textContent).not.toContain('g used')
  expect(button(el, '0 g used')).toBeUndefined()
  // A Spoolman server is asked only for the slot's spool, to draw what's left on it.
  expect(p.requests.map((r) => r.path)).toEqual(place ? ['/v1/spool/1'] : [])
})

it.each([['library'], ['spoolman']])("draws each slot's spool with the filament that is left on it (%s)", async (place) => {
  const p = await start([{ id: 1, used: 500, start: 1000 }, { id: 2, used: 1000, start: 1000 }, { id: 9, used: 300 }], { slot0: 1, slot1: 2, slot2: 9 }, place)
  const el = await p.show('tiles')
  await p.settle()
  // Half round, a fifth at the least, and all the way round while its weight isn't known.
  const drawn = ['1A', '1B', '1C'].map((slot) => {
    const tile = [...el.querySelectorAll<HTMLElement>('.tile')].find((x) => x.textContent!.startsWith(slot))!
    return tile.querySelector('[fill^="url"]')!.getAttribute('d')
  })
  const at = SLOT_SPOOL / 2
  const end = (degrees: number) => `${at + (at - 3) * Math.sin((degrees * Math.PI) / 180)} ${at - (at - 3) * Math.cos((degrees * Math.PI) / 180)}`
  expect(drawn[0]).toContain(`1 ${end(180)} L`)
  expect(drawn[1]).toContain(`1 ${end(72)} L`)
  expect(drawn[2]).toBeNull()
})

it('has the grams left in amber below 100 by the whole grams shown, on the card, the page, and the list', async () => {
  layout()
  const left = (id: number, grams: number) => ({ id, used: 1000 - grams, start: 1000 })
  const p = await start([left(1, 99.6), left(2, 99.4), left(3, 0), { id: 4, used: 950 }, left(5, 100)], { slot0: 1, slot1: 2, slot2: 3, slot16: 2 })
  const amber = (el: Element) => [...el.querySelectorAll('.text-warn')].map((x) => x.textContent)
  expect(amber(await p.show('tiles'))).toEqual(['99 g left', '0 g left', '99 g left'])
  expect(amber(await p.show('panel', 1))).toEqual(['99 g left'])
  const normal = button(await p.show('panel'), '100 g left')!
  expect(amber(normal)).toEqual([])
  expect(normal.className).not.toContain('accent')
  await click(normal)
  await vi.dynamicImportSettled()
  await p.settle()
  await click(button(document.body, 'Choose a spool')!)
  await p.settle()
  const list = document.querySelector('[data-page]')!
  expect(amber(list)).toEqual(['99 g left', '0 g left'])
  // Each is drawn with what's left, as the slots' spools are, and none has a ring that says it.
  expect([...list.querySelectorAll('[fill^="url"]')].map((x) => x.tagName.toLowerCase())).toEqual(['path', 'path', 'circle', 'path'])
  expect(document.querySelector('[stroke="var(--accent)"]')).toBeNull()
  expect(list.textContent).toContain('950 g used')
})

it('opens the page of a slot with nothing counted yet, which offers a new spool or one from the library', async () => {
  const p = await start(FULL, { slot0: 1 })
  const el = await p.show('panel', 2)
  await click(button(el, '0 g used')!)
  await vi.dynamicImportSettled()
  await p.settle()
  expect(button(document.body, 'New spool')).toBeDefined()
  expect(button(document.body, 'Choose a spool')).toBeDefined()
  expect(button(document.body, 'Delete')).toBeUndefined()
  expect(fields()).toEqual([])
})

it('suggests a starting weight, and saves only one that is typed', async () => {
  const p = await start(FULL, { slot0: 1 })
  await p.show('page')
  expect(fields().map((f) => [f.value, f.placeholder])).toEqual([['', '1000'], ['', '988']])
  expect(button(document.body, 'Save')!.disabled).toBe(true)
  typeInto(fields()[0], '1000')
  await click(button(document.body, 'Save')!)
  expect(p.requests.at(-1)).toMatchObject({ method: 'PATCH', path: '/v1/spool/1', body: { initial_weight: 1000 } })
  expect(p.onClose).toHaveBeenCalled()
})

it("keeps what was typed and says why when a save is refused, and when the spool was deleted meanwhile", async () => {
  const p = await start(FULL, { slot1: 2 })
  await p.show('page', 1)
  typeInto(fields()[1], '700')
  p.over.connected = false
  await click(button(document.body, 'Save')!)
  expect(p.text()).toContain("The spool library isn't available.")
  expect(p.text()).not.toContain('Spoolman')
  p.over.connected = true
  p.over.refuse = 'The library is full.'
  await click(button(document.body, 'Save')!)
  expect(p.text()).toContain('The library is full.')
  expect(fields()[1].value).toBe('700')
  p.library.delete(2)
  p.event('deleted', { id: 2 })
  act(() => p.setSlots({}))
  await click(button(document.body, 'Save')!)
  expect(p.text()).toContain('This spool was deleted.')
  expect(fields()[1].value).toBe('700')
  expect(p.onClose).not.toHaveBeenCalled()
})

it('starts a new spool, and says after 10 s that the library did not answer', async () => {
  const p = await start(FULL, { slot0: 1 })
  await p.show('page')
  await click(button(document.body, 'New spool')!)
  expect(p.scripts).toEqual(['VO_SPOOL_LIBRARY SLOT=0 NEW=1'])
  await p.settle(9000)
  expect(button(document.body, 'New spool')!.disabled).toBe(true)
  expect(p.text()).not.toContain("didn't answer")
  await p.settle(1000)
  expect(p.text()).toContain("The spool library didn't answer. Try again.")
  await click(button(document.body, 'New spool')!)
  act(() => p.setSlots({ slot0: 9 }))
  await p.settle()
  expect(button(document.body, 'New spool')!.disabled).toBe(false)
  expect(p.text()).toContain('300 g used')
})

it('asks before it deletes a spool', async () => {
  const p = await start(FULL, { slot0: 1 })
  await p.show('page')
  const press = async (label: string) => click([...document.querySelectorAll('button')].filter((b) => b.textContent!.trim() === label).at(-1)!)
  await press('Delete')
  expect(p.text()).toContain('Delete spool #1?')
  await press('Cancel')
  expect(p.requests.some((r) => r.method === 'DELETE')).toBe(false)
  await press('Delete')
  await press('Delete')
  await p.settle()
  expect(p.requests.at(-1)).toMatchObject({ method: 'DELETE', path: '/v1/spool/1' })
  expect(p.onClose).toHaveBeenCalled()
})

it('names a spool started on another printer by that printer and its number there, and finds it by either number', async () => {
  layout()
  const from = { id: 'p5', name: 'Plus 5', spool: 17 }
  const p = await start([{ id: 1, used: 5 }, { id: 4, used: 200, start: 1000, from }, { id: 6, used: 30, from: { id: 'gone', spool: 3 } }], { slot0: 4 })
  await p.show('page')
  expect(p.text()).toContain('Plus 5 #17')
  expect(p.text()).not.toContain('#4')
  await click(button(document.body, 'Delete')!)
  expect(p.text()).toContain('Delete spool Plus 5 #17?')
  await click([...document.querySelectorAll('button')].filter((b) => b.textContent === 'Cancel').at(-1)!)
  await click(button(document.body, 'Choose a spool')!)
  await p.settle()
  // One whose printer was never known has only its number here.
  expect(listed()).toEqual([1, 6])
  typeInto(document.querySelector<HTMLInputElement>('input[type="search"]')!, '#17')
  await p.settle(300)
  // The library searches by the number on either printer.
  expect(new URLSearchParams(p.requests.at(-1)!.query).get('search')).toBe('#17')
})

// Rows 60 px tall in a window 800 px tall, scrolled by `scroll`.
function layout() {
  const view = { scroll: 0 }
  vi.stubGlobal('innerHeight', 800)
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    const height = this.hasAttribute('data-page') ? this.children.length * 60 : 0
    return { top: 100 - view.scroll, height } as DOMRect
  })
  return view
}

it('gives a slot a spool it is chosen, then its filament with every color, whatever the filament is called now', async () => {
  layout()
  const p = await start([...FULL, { id: 5, used: 40, filament: { name: 'Fennec PETG', material: 'PETG', external_id: 'QFB02', color_hex: undefined, multi_color_hexes: 'AA0000,0000AA' } }], { slot0: 1 })
  await p.show('page')
  await click(button(document.body, 'Choose a spool')!)
  await p.settle()
  // The slot's own spool isn't offered.
  expect(listed()).toEqual([2, 9, 5])
  expect(p.text()).toContain('Fennec PETG')
  await click([...document.querySelectorAll<HTMLElement>('[data-page] button')].at(-1)!)
  expect(p.scripts).toEqual(['VO_SPOOL_LIBRARY SLOT=0 SPOOL=5'])
  await p.settle(700)
  expect(p.scripts[1].split('\n')).toEqual([`SAVE_VARIABLE VARIABLE=filament_slot0 VALUE='"QFB02"'`, `SAVE_VARIABLE VARIABLE=color_slot0 VALUE="['AA0000','0000AA']"`])
  expect(document.querySelector('[data-page]')).toBeNull()
  expect(p.text()).toContain('40 g used')
})

it('gives a spool whose filament was deleted since by its material, and none of its filament when the library does not answer', async () => {
  layout()
  const p = await start([{ id: 1, used: 5 }, { id: 5, used: 40, filament: { name: 'Prusament Galaxy', material: 'PETG', vendor: undefined, external_id: undefined, color_hex: '26262B' } }], { slot0: 1 })
  p.over.answers = false
  await p.show('page')
  await click(button(document.body, 'Choose a spool')!)
  await p.settle()
  const row = () => document.querySelector<HTMLElement>('[data-page] button')!
  await click(row())
  await p.settle(10_000)
  expect(p.text()).toContain("The spool library didn't answer. Try again.")
  expect(p.scripts).toEqual(['VO_SPOOL_LIBRARY SLOT=0 SPOOL=5'])
  p.over.answers = true
  await click(row())
  await p.settle(700)
  expect(p.scripts.at(-1)).toBe(`SAVE_VARIABLE VARIABLE=filament_slot0 VALUE='"QFB02"'\nSAVE_VARIABLE VARIABLE=color_slot0 VALUE="['26262B']"`)
})

it('reads thousands of spools a page at a time and holds only those near the view, and the library searches', async () => {
  const at = layout()
  const many = Array.from({ length: 3000 }, (_, i): Row => ({ id: i + 1, used: 1, filament: i % 100 ? {} : { name: 'Fennec PETG', material: 'PETG' } }))
  const p = await start(many, { slot0: 3000 })
  await p.show('page')
  await click(button(document.body, 'Choose a spool')!)
  await p.settle()
  const pagesRead = () => p.requests.filter((r) => r.path === '/v1/spool')
  expect(pagesRead()).toHaveLength(1)
  for (let i = 0; i < 10; i++) {
    at.scroll += 2400
    act(() => void window.dispatchEvent(new Event('scroll')))
    await p.settle()
    expect(listed().length).toBeLessThanOrEqual(4 * PAGE_SPOOLS)
  }
  expect(listed()).toContain(24_000 / 60 + 1)
  expect(pagesRead().every((r) => new URLSearchParams(r.query).get('limit') === String(PAGE_SPOOLS))).toBe(true)
  expect(pagesRead().length).toBeLessThan(20)

  at.scroll = 0
  typeInto(document.querySelector<HTMLInputElement>('input[type="search"]')!, 'fennec')
  await p.settle(300)
  expect(pagesRead().at(-1)!.query).toBe(`limit=${PAGE_SPOOLS}&search=fennec`)
  expect(listed()).toHaveLength(30)
  await click(button(document.body, 'PLA')!)
  await p.settle()
  expect(p.text()).toContain('No spools found')
  await click(button(document.body, 'Clear filters')!)
  await p.settle()
  expect(listed()[0]).toBe(1)
})

it('lists every spool on the Spools page, with its slot, and opens one with no way to put it in a slot', async () => {
  layout()
  const p = await start(FULL, { slot0: 1 }, 'library', '#/filaments/spools')
  const el = await p.show('screen')
  expect(listed()).toEqual([1, 2, 9])
  const rows = [...el.querySelectorAll<HTMLElement>('[data-page] button')]
  expect(rows.map((r) => r.querySelector('.pill')?.textContent)).toEqual(['1A', undefined, undefined])
  await click(rows[1])
  const page = () => document.querySelector('[role="dialog"]')
  expect(page()!.textContent).toContain('988 g left')
  expect(button(page()!, 'New spool')).toBeUndefined()
  expect(button(page()!, 'Choose a spool')).toBeUndefined()
  // It follows a print that uses it.
  p.event('updated', view({ id: 2, used: 100, start: 1000 }))
  expect(fields().map((f) => f.value)).toEqual(['1000', '900'])
  typeInto(fields()[1], '700')
  await click(button(page()!, 'Save')!)
  expect(p.requests.at(-1)).toMatchObject({ method: 'PATCH', path: '/v1/spool/2', body: { remaining_weight: 700 } })
  expect(page()).toBeNull()
  // One in a slot says which.
  await click(rows[0])
  expect(page()!.textContent).toContain('1A')
})

it('goes back to the list when the open spool is deleted elsewhere, and says so', async () => {
  layout()
  const p = await start(FULL, { slot0: 1 }, 'library', '#/filaments/spools')
  const el = await p.show('screen')
  const page = () => document.querySelector('[role="dialog"]')
  const openRow = async (id: number) => click([...el.querySelectorAll<HTMLElement>('[data-page] button')].find((b) => b.textContent!.includes(`#${id}`))!)
  await openRow(2)
  typeInto(fields()[1], '700')
  p.event('deleted', { id: 9 })
  expect(page()).not.toBeNull()
  p.event('deleted', { id: 2 })
  expect(page()).toBeNull()
  expect(p.text()).toContain('This spool was deleted.')
  await p.settle(10_000)
  // Deleted here, with the change arriving before the answer, it says nothing.
  await openRow(1)
  const press = async (label: string) => click([...document.querySelectorAll('button')].filter((b) => b.textContent!.trim() === label).at(-1)!)
  await press('Delete')
  p.onDelete = () => p.event('deleted', { id: 1 })
  await press('Delete')
  await p.settle()
  expect(page()).toBeNull()
  expect(p.text()).not.toContain('This spool was deleted.')
})

it("lists what paired printers have in their slots, and opens only the spools this printer's library has", async () => {
  layout()
  const max4 = { id: 'm', name: 'Max 4', slot: 0 }
  const p = await start([{ id: 1, used: 12 }, { id: 2, used: 5, start: 1000, on: { ...max4, slot: 5 } }, { id: -33, used: 0, filament: { name: 'Polymaker PLA' }, on: max4 }], {}, 'library', '#/filaments/spools')
  const el = await p.show('screen')
  const rows = [...el.querySelectorAll<HTMLButtonElement>('[data-page] button')]
  expect(rows.map((r) => r.querySelector('.pill')?.textContent)).toEqual([undefined, 'Max 4 · 2B', 'Max 4 · 1A'])
  expect(rows[2].textContent).not.toMatch(/ g |#|used/i)
  expect(rows.map((r) => r.disabled)).toEqual([false, false, true])
  await click(rows[1])
  expect(document.querySelector('[role="dialog"]')!.textContent).toContain('Max 4 · 2B')
  expect(p.requests.find((r) => r.path === '/v1/spool')!.query).toContain('there=1')
})

it("doesn't offer another printer's slots as a spool for one here", async () => {
  layout()
  const p = await start(FULL, { slot0: 1 })
  await p.show('page')
  await click(button(document.body, 'Choose a spool')!)
  await p.settle()
  expect(p.requests.filter((r) => r.path === '/v1/spool').every((r) => !r.query!.includes('there'))).toBe(true)
})

it('finds out that the open spool was deleted while Moonraker was away', async () => {
  layout()
  const p = await start(FULL, {}, 'library', '#/filaments/spools')
  const el = await p.show('screen')
  await click([...el.querySelectorAll<HTMLElement>('[data-page] button')][1])
  p.library.delete(2)
  p.reconnect()
  await p.settle()
  expect(document.querySelector('[role="dialog"]')).toBeNull()
  expect(p.text()).toContain('This spool was deleted.')
})

it("lists a Spoolman server's spools on the Spools page, with their slots, and sets what's left on one", async () => {
  const p = await start([{ id: 1, used: 12.4 }, { id: 2, used: 12.4, start: 1000 }, { id: 9, used: 300 }], { slot0: 1 }, 'spoolman', '#/filaments/spools')
  const el = await p.show('screen')
  const rows = () => [...el.querySelectorAll<HTMLElement>('button')].filter((b) => /#\d+ · PLA/.test(b.textContent!))
  expect(rows()).toHaveLength(3)
  expect(rows().find((r) => r.textContent!.includes('#1 '))!.querySelector('.pill')?.textContent).toBe('1A')
  const page = () => document.querySelector('[role="dialog"]')
  const openRow = (id: number) => click(rows().find((r) => r.textContent!.includes(`#${id} `))!)
  // Spoolman takes what's left only on a spool whose weight it knows, and deletes its own spools.
  await openRow(1)
  expect(page()!.textContent).toContain('1A')
  expect(button(page()!, 'Set filament left')).toBeUndefined()
  await click(page()!.querySelector('[aria-label="Close"]')!)
  await openRow(2)
  expect(page()!.textContent).toContain('987.6 g')
  expect(button(page()!, 'Delete')).toBeUndefined()
  p.event('updated', view({ id: 2, used: 100, start: 1000 }))
  expect(page()!.textContent).toContain('900 g')
  await click(button(page()!, 'Set filament left')!)
  await click(button(document.body, 'Set')!)
  await p.settle()
  expect(p.requests.at(-1)).toMatchObject({ method: 'PATCH', path: '/v1/spool/2', body: { remaining_weight: 900 } })
  // A deleted spool goes back to the list, and an archived one leaves only the list.
  p.event('updated', { ...view({ id: 2, used: 100, start: 1000 }), archived: true })
  await p.settle()
  expect(page()).not.toBeNull()
  expect(rows()).toHaveLength(2)
  p.library.delete(2)
  p.event('deleted', { id: 2 })
  await p.settle()
  expect(page()).toBeNull()
  expect(p.text()).toContain('This spool was deleted.')
  expect(p.scripts).toEqual([])
})

it("says on the Spools page why a Spoolman server's spools can't be read, and reads them again", async () => {
  const p = await start(FULL, {}, 'spoolman', '#/filaments/spools')
  p.over.connected = false
  await p.show('screen')
  expect(p.text()).toContain('Spoolman server not available.')
  p.over.connected = true
  await click(button(document.body, 'Try again')!)
  await p.settle()
  expect(p.text()).toContain('#9')
})

it.each([
  ['library', '#/filaments/spools', ['Spools', 'Filaments'], true],
  ['library', '#/filaments', ['Spools', 'Filaments'], false],
  ['spoolman', '#/filaments/spools', ['Spools', 'Filaments'], true],
  ['spoolman', '#/filaments', ['Spools', 'Filaments'], false],
  [null, '#/filaments/spools', [], false],
])('has the Spools tab only while spools are kept somewhere (%s at %s)', async (place, hash, tabs, spools) => {
  const p = await start(FULL, { slot0: 1 }, place, hash)
  const el = await p.show('screen')
  expect([...el.querySelectorAll('nav a')].map((a) => a.textContent)).toEqual(tabs)
  // No filament service answers here, which the filament library says.
  expect(el.textContent!.includes('The filament library couldn’t be read. Restart the printer, and reinstall Valve Oil if this message stays.')).toBe(!spools)
  expect(p.requests.some((r) => r.path === '/v1/material')).toBe(place === 'library' && spools)
  // The filaments show the colors of the spools, which a Spoolman server gives with its list.
  expect(p.requests.some((r) => r.path === '/v1/color')).toBe(place === 'library' && !spools)
  expect(p.requests.some((r) => r.path === '/v1/spool' && !r.query)).toBe(place === 'spoolman')
})

it("clears what the printer measured of the spool's filament after asking, and leaves the spool", async () => {
  const p = await start(FULL, { slot0: 2 })
  const { printer } = await import('../../state/printer')
  const measured = (flows: unknown[]) => act(() => printer.set((s) => ({ ...s, status: { ...s.status, vo_pressure_curve: { supported: true, curves: [], flows } } })))
  await p.show('page')
  measured([{ id: 'QFB02', key: 'QFB02', name: 'Fennec PETG Pro', flow: 12 }])
  expect(button(document.body, 'Clear')).toBeUndefined()
  measured([{ id: 'QFA01', key: 'QFA01', name: 'QIDI PLA Basic', flow: 8 }])
  await click(button(document.body, 'Clear')!)
  expect(p.scripts).toEqual([])
  await click([...document.querySelectorAll('button')].filter((b) => b.textContent!.trim() === 'Clear').at(-1)!)
  expect(p.scripts).toEqual(['VO_PRESSURE_CURVE_REMOVE FILAMENT=QFA01'])
  expect(p.requests.some((r) => r.method === 'DELETE')).toBe(false)
})
