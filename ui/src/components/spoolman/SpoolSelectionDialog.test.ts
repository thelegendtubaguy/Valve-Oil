// @vitest-environment happy-dom
// Spool selection's pencil and its Filament left dialog.
import { afterEach, expect, it, vi } from 'vitest'
import { createElement } from 'react'
import { act, button, click, render } from '../../test/dom'

const filament = { id: 1, registered: '2025-01-01T00:00:00Z', density: 1.24, diameter: 1.75, name: 'PLA Basic', material: 'PLA', weight: 1000 }
const spool = (id: number, remaining: number, over: Record<string, unknown> = {}) => ({ id, registered: '2025-01-02T00:00:00Z', filament, initial_weight: 1000, used_weight: 1000 - remaining, remaining_weight: remaining, archived: false, ...over })

async function page({ fail = false, rows }: { fail?: boolean; rows?: ReturnType<typeof spool>[] } = {}) {
  vi.resetModules()
  vi.stubGlobal('location', new URL('http://printer.test/valve-oil/'))
  // The dialog asks Valve Oil's filament library for its lists, and it answers as a printer without it does.
  vi.stubGlobal('fetch', async () => new Response(null, { status: 404 }))
  const { client } = await import('../../state/printer')
  const sent: Record<string, unknown>[] = []
  // Spool 3 is the slot's, 5 another one, and 8 one whose initial weight Spoolman knows neither from it nor its filament.
  const list = rows ?? [spool(3, 612.4), spool(5, 300), spool(8, 0, { initial_weight: null, remaining_weight: null, filament: { ...filament, weight: null } })]
  vi.spyOn(client, 'call').mockImplementation(async (method: string, params?: Record<string, unknown>) => {
    if (method === 'server.config') return { config: {} } as never
    if (method === 'server.spoolman.get_spool_id') return { spool_id: rows ? null : 8 } as never
    if (params?.request_method === 'PATCH') {
      sent.push(params)
      const grams = (params.body as { remaining_weight: number }).remaining_weight
      return { response: spool(3, grams), error: null } as never
    }
    if (params?.path === '/v1/spool') {
      if (fail) throw new Error('Spoolman server is not connected')
      return { response: list, error: null } as never
    }
    return { response: null, error: 'Not found' } as never
  })
  client.state = 'open'
  const { printer } = await import('../../state/printer')
  printer.set((s) => ({ ...s, conn: 'open' }))
  const store = await import('./store')
  store.startSpoolman()
  const { SpoolSelectionDialog } = await import('./SpoolSelectionDialog')
  const { SpoolWeightDialog } = await import('./SpoolWeightDialog')
  const { SpoolmanCard } = await import('./SpoolmanCard')
  const { toSpool } = await import('./spoolman')
  const { t } = await import('../../i18n')
  // The open dialog asks for the whole list.
  const selection = async (spoolId: number | null) => {
    const { container } = render(createElement(SpoolSelectionDialog, { onClose: () => {}, target: null, slot: { slot: 1, spool: spoolId, loaded: false } }))
    await act(() => vi.advanceTimersByTimeAsync(0))
    return container
  }
  const slots = (status: Record<string, unknown>) => act(() => printer.set((s) => ({ ...s, conn: 'open', status: { ...s.status, vo_spool_library: { place: 'spoolman', ...status } } })))
  return { sent, list, store, selection, slots, SpoolmanCard, SpoolWeightDialog, toSpool, t }
}

const text = (el: Element) => el.textContent ?? ''

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it("puts the pencil only beside the slot's spool, and only when Spoolman knows its initial weight", async () => {
  vi.useFakeTimers()
  const p = await page()
  const pencils = async (spoolId: number | null) => (await p.selection(spoolId)).querySelectorAll(`[aria-label="${p.t('spoolman.weight.edit')}"]`).length
  expect(await pencils(3)).toBe(1)
  // The slot's spool has no initial weight, and the active spool (also 8) doesn't count while choosing for a slot.
  expect(await pencils(8)).toBe(0)
  expect(await pencils(null)).toBe(0)
})

it('offers slots as locations when the printer has it, and sends the choice', async () => {
  vi.useFakeTimers()
  const p = await page()
  const { client, printer } = await import('../../state/printer')
  act(() => printer.set((s) => ({ ...s, klippy: 'ready', server: { components: ['spoolman'] } as never })))
  await p.slots({ auto_create: false, starting_weight: 0 })
  const dialog = await p.selection(3)
  const row = () => dialog.querySelector<HTMLElement>(`[aria-label="${p.t('spoolman.select.locations')}"]`)
  expect(row()).toBeNull()
  await p.slots({ auto_create: false, starting_weight: 0, locations: false })
  const before = vi.mocked(client.call).mock.calls.length
  await click(row()!)
  const sent = vi.mocked(client.call).mock.calls.slice(before)
  expect(JSON.stringify(sent)).toContain('VO_SPOOL_LIBRARY LOCATIONS=1')
})

it('brings the current spool into view once, not again when the list updates', async () => {
  vi.useFakeTimers()
  const scrolled = vi.fn()
  vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(function (this: Element) { scrolled(this.textContent) })
  const p = await page()
  await p.selection(3)
  expect(scrolled).toHaveBeenCalledTimes(1)
  expect(scrolled.mock.calls[0][0]).toContain('612.4 g')
  await p.slots({})
  expect(scrolled).toHaveBeenCalledTimes(1)
})

it('sets the filament left with Set, and Spool selection shows the new weight', async () => {
  vi.useFakeTimers()
  const p = await page()
  const before = await p.selection(3)
  expect(text(before)).toContain('612.4 g')

  const onClose = vi.fn()
  const dialog = render(createElement(p.SpoolWeightDialog, { spool: p.toSpool(p.list[0] as never), onClose })).container
  const title = p.t('spoolman.weight.title', { id: 3 })
  expect(text(dialog)).toContain(title)
  const field = dialog.querySelector<HTMLInputElement>(`input[aria-label="${title}"]`)!
  expect(field.value).toBe('612')
  expect(field.max).toBe('1000')
  expect(text(dialog)).toContain(p.t('spoolman.weight.range', { min: 0, max: 1000 }))

  await click(button(dialog, p.t('spoolman.weight.set'))!)
  expect(p.sent).toEqual([{ request_method: 'PATCH', path: '/v1/spool/3', body: { remaining_weight: 612 }, use_v2_response: true }])
  expect(onClose).toHaveBeenCalled()
  expect(text(before)).toContain('612 g')
  expect(text(before)).not.toContain('612.4 g')
})

it('clears a slot with a button that says what it clears, only when there is something to clear, and has no Select', async () => {
  vi.useFakeTimers()
  const p = await page()
  p.slots({ loaded_slot: null, spools: { slot1: 3 }, needs_spool: [] })
  const el = await p.selection(3)
  expect(text(el)).toContain(p.t('spoolman.select.unassign'))
  expect(text(el)).not.toContain(p.t('common.cancel'))
  // Each spool in a slot is marked with the slot, as on the VO screen.
  expect([...el.querySelectorAll('span')].map(text)).toContain('1B')
  p.slots({ loaded_slot: null, spools: {}, needs_spool: [] })
  const none = await p.selection(null)
  for (const label of ['spoolman.select.unassign', 'spoolman.select.without_tracking'] as const) expect(text(none)).not.toContain(p.t(label))
  p.slots({ loaded_slot: null, spools: {}, needs_spool: ['slot1'] })
  expect(text(none)).toContain(p.t('spoolman.select.without_tracking'))
})

it('starts afresh each time the card opens it, and gives focus back to the button that opened it', async () => {
  vi.useFakeTimers()
  const p = await page({ rows: [spool(3, 612), spool(5, 300, { filament: { ...filament, name: 'PETG Tough', material: 'PETG' } })] })
  const card = render(createElement(p.SpoolmanCard)).container
  await act(() => vi.advanceTimersByTimeAsync(0))
  const change = button(card, p.t('spoolman.change_spool'))!
  const dialog = () => card.querySelector('[role="dialog"]')
  const search = () => card.querySelector<HTMLInputElement>('input[type="search"]')!
  const open = async () => {
    change.focus()
    await click(change)
    await act(() => vi.advanceTimersByTimeAsync(0))
    expect(dialog()!.contains(document.activeElement)).toBe(true)
  }
  expect(dialog()).toBeNull()

  await open()
  expect(search().value).toBe('')
  act(() => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(search(), 'nothing like it')
    search().dispatchEvent(new Event('input', { bubbles: true }))
  })
  await click(button(card, 'PETG')!)
  expect(text(dialog()!)).toContain(p.t('spoolman.select.none'))
  await click(card.querySelector<HTMLElement>(`[role="dialog"] [aria-label="${p.t('common.close')}"]`)!)
  expect(dialog()).toBeNull()
  expect(document.activeElement).toBe(change)

  await open()
  expect(search().value).toBe('')
  expect(button(card, 'PETG')!.getAttribute('aria-pressed')).toBe('false')
  expect(text(dialog()!)).toContain('612 g')
  expect(text(dialog()!)).toContain('300 g')
})

it("says why Spoolman couldn't be read and offers to try again", async () => {
  vi.useFakeTimers()
  const p = await page({ fail: true })
  const html = text(await p.selection(3))
  expect(html).toContain(p.t('spoolman.unavailable'))
  expect(html).toContain('Spoolman server is not connected')
  expect(html).toContain(p.t('spoolman.select.try_again'))
  expect(html).not.toContain(p.t('spoolman.select.unassign'))
})

it('offers to refresh a list with no spools to choose from, archived ones included, and no search or sort', async () => {
  vi.useFakeTimers()
  for (const rows of [[], [spool(4, 100, { archived: true })]]) {
    const p = await page({ rows })
    const html = text(await p.selection(null))
    expect(html).toContain(p.t('spoolman.select.empty'))
    expect(html).toContain(p.t('spoolman.select.refresh'))
    expect(html).not.toContain(p.t('spoolman.select.search_label'))
    expect(html).not.toContain(p.t('spoolman.select.clear_filters'))
  }
})

it("draws a Spoolman spool with what's left and has its grams in amber below 100, on its card and in Spool selection", async () => {
  vi.useFakeTimers()
  const red = { ...filament, color_hex: 'FF0000' }
  const unknown = spool(8, 0, { initial_weight: null, remaining_weight: null, filament: { ...red, weight: null } })
  const p = await page({ rows: [...[[3, 99.4], [4, 0], [5, 100], [6, 99.6]].map(([id, left]) => spool(id, left, { filament: red })), unknown] })
  const amber = (el: Element) => [...el.querySelectorAll('.text-warn')].map(text)
  const list = await p.selection(null)
  expect(amber(list.ownerDocument.body).sort()).toEqual(['0 g', '99.4 g'])
  const card = render(createElement(p.SpoolmanCard, {})).container
  p.slots({ loaded_slot: 'slot0', spools: { slot0: 3, slot1: 5, slot2: 8 } })
  await act(() => vi.advanceTimersByTimeAsync(0))
  expect(amber(card)).toEqual(['99 g'])
  // Two are drawn part of the way round, and the one whose weight isn't known all the way. None has a ring that says it.
  expect([...card.querySelectorAll('[fill^="url"]')].map((x) => x.tagName.toLowerCase())).toEqual(['path', 'path', 'circle'])
  expect(document.querySelector('[stroke="var(--accent)"]')).toBeNull()
})

it("doesn't call the external spool loaded, or offer to change its spool, while nothing is at the toolhead", async () => {
  vi.useFakeTimers()
  const p = await page({ rows: [spool(4, 419)] })
  const { printer } = await import('../../state/printer')
  const card = render(createElement(p.SpoolmanCard, {})).container
  await act(() => vi.advanceTimersByTimeAsync(0))
  // After a Box unload QIDI records slot 16, the external spool's.
  const show = (spools: Record<string, number>, filament_detected: boolean, box: Record<string, number> = { box_count: 1, enable_box: 1 }) => {
    act(() => printer.set((s) => ({ ...s, status: { ...s.status, save_variables: { variables: box }, 'filament_switch_sensor filament_switch_sensor': { filament_detected } } })))
    p.slots({ loaded_slot: 'slot16', spools, needs_spool: [] })
  }
  const loaded = () => text(card).toLowerCase().includes(p.t('spoolman.loaded').toLowerCase())
  const change = () => button(card, p.t('spoolman.change_spool'))
  show({ slot0: 4 }, false)
  expect(text(card)).toContain('1A')
  expect([loaded(), change()]).toEqual([false, undefined])
  show({ slot16: 4 }, true)
  expect(loaded()).toBe(true)
  expect(change()).toBeDefined()
  // The external spool is the only one without a Box or with it off, and with no slot's spool set the button is the only way.
  for (const box of [{ box_count: 0, enable_box: 0 }, { box_count: 1, enable_box: 0 }]) {
    show({ slot16: 4 }, false, box)
    expect(loaded()).toBe(false)
    expect(change()).toBeDefined()
  }
  show({}, false)
  expect(change()).toBeDefined()
})

it('lists a slot with filament and no spool, so an unloaded slot can be given one', async () => {
  vi.useFakeTimers()
  const p = await page({ rows: [spool(4, 419)] })
  const { printer } = await import('../../state/printer')
  const card = render(createElement(p.SpoolmanCard, {})).container
  await act(() => vi.advanceTimersByTimeAsync(0))
  // 1A has filament and 1B none, with nothing at the toolhead after an unload.
  act(() =>
    printer.set((s) => ({
      ...s,
      klippy: 'ready',
      status: {
        ...s.status,
        save_variables: { variables: { box_count: 1, enable_box: 1 } },
        'filament_switch_sensor filament_switch_sensor': { filament_detected: false },
        'box_stepper slot0': { runout_button: 0 },
        'box_stepper slot1': { runout_button: 1 },
      },
    })),
  )
  const row = (slot: string) => card.querySelector<HTMLButtonElement>(`button[title="${p.t('spoolman.choose_for', { slot })}"]`)
  for (const spools of [{ slot16: 4 }, {}]) {
    p.slots({ loaded_slot: 'slot16', spools, needs_spool: [] })
    expect(button(card, p.t('spoolman.change_spool'))).toBeUndefined()
    expect([row('1A') != null, row('1B') != null]).toEqual([true, false])
  }
  await click(row('1A')!)
  await act(() => vi.advanceTimersByTimeAsync(0))
  expect(text(document.body)).toContain(p.t('spoolman.target_slot', { slot: '1A' }))
})
