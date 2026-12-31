import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { fake, notify, reconnect, resetFake, sent } from '../../state/test-moonraker'
import { getSpoolman, refreshAssignments, setActiveSpool, setSpoolWeight, startSlotSpools, startSpoolman, watchCatalog } from './store'

vi.mock('../../state/printer', async () => (await import('../../state/test-moonraker')).printerMock)

const filament = { id: 1, density: 1.24, diameter: 1.75, material: 'PLA' }
const spool = (id: number, archived = false) => ({ id, archived, filament, remaining_weight: 500 })
const change = (type: string, payload: unknown) => notify('notify_vo_spool_library_changed', { resource: 'spool', type, payload })
const requests = (path: string) => sent('server.spoolman.proxy').filter((c) => c.params.path === path)
const tick = (ms = 0) => vi.advanceTimersByTimeAsync(ms)
const page = Object.assign(new EventTarget(), { hidden: false })
const cleanup: (() => void)[] = []
const start = async () => {
  cleanup.push(startSpoolman())
  await tick()
}
const replies = new Map<string, unknown>()

beforeEach(() => {
  resetFake()
  vi.useFakeTimers()
  page.hidden = false
  vi.stubGlobal('document', page)
  vi.stubGlobal('WebSocket', vi.fn())
  vi.stubGlobal('fetch', vi.fn())
  replies.clear()
  replies.set('server.config', { config: { spoolman: { server: 'https://inventory.example/shop' } } })
  replies.set('server.spoolman.get_spool_id', { spool_id: null })
  // A Moonraker without Valve Oil's patch, which doesn't forward spool changes; tests of the patched one say so.
  replies.set('server.spoolman.status', { spoolman_connected: true })
  replies.set('/v1/info', { response: { version: '0.22' }, error: null })
  replies.set('/v1/spool', { response: [spool(1), spool(2)], error: null })
  fake.answer = (method, params) => replies.get(String(params.path ?? method))
})
afterEach(() => {
  for (const stop of cleanup.splice(0).reverse()) stop()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it('merges the last change per spool into a pending snapshot and ignores incomplete events', async () => {
  replies.delete('/v1/spool')
  await start()
  change('added', spool(3))
  change('updated', { ...spool(3), remaining_weight: 100 })
  change('deleted', { id: 1 })
  change('updated', { id: 2 })
  requests('/v1/spool')[0].resolve([spool(1), spool(2)])
  await tick()
  expect(getSpoolman().spools).toEqual([spool(2), { ...spool(3), remaining_weight: 100 }])
  change('updated', spool(2, true))
  change('updated', spool(4))
  change('added', null)
  change('deleted', { id: 3 })
  expect(getSpoolman().spools).toEqual([spool(2, true), spool(4)])
  expect(fetch).not.toHaveBeenCalled()
  expect(WebSocket).not.toHaveBeenCalled()
})

it("reads only the slots' spools until a card needs the whole list", async () => {
  fake.printer.status.vo_spool_library = { place: 'spoolman', spools: {} }
  replies.set('server.spoolman.status', { spoolman_connected: true, vo_spool_changes: true })
  for (const id of [1, 7]) replies.set(`/v1/spool/${id}`, spool(id))
  cleanup.push(startSlotSpools())
  await tick()
  fake.printer.status.vo_spool_library = { place: 'spoolman', spools: { slot0: 1, slot3: 7 } }
  refreshAssignments()
  await tick()
  expect(getSpoolman().spools).toEqual([spool(1), spool(7)])
  change('updated', { ...spool(1), remaining_weight: 100 })
  expect(getSpoolman().spools[0].remaining_weight).toBe(100)
  for (const path of ['/v1/spool', '/v1/info']) expect(requests(path)).toHaveLength(0)
  expect(sent('server.spoolman.get_spool_id')).toHaveLength(0)

  // The slots keep their spools while the card's list is read.
  replies.delete('/v1/spool')
  const stop = startSpoolman()
  await tick()
  expect(getSpoolman()).toMatchObject({ connected: false, spools: [{ id: 1 }, { id: 7 }] })
  requests('/v1/spool')[0].resolve([spool(1), spool(2)])
  await tick()
  expect(getSpoolman()).toMatchObject({ connected: true, spools: [{ id: 1 }, { id: 2 }, { id: 7 }] })
  expect(sent('server.spoolman.get_spool_id')).toHaveLength(1)

  // A card that comes back finds the list as it is kept.
  stop()
  cleanup.push(startSpoolman())
  await tick()
  expect(requests('/v1/spool')).toHaveLength(1)
  expect(getSpoolman().connected).toBe(true)
})

it('refreshes current assignments without downloading a catalog until the picker needs it', async () => {
  fake.printer.status.vo_spool_library = { place: 'spoolman', spools: { slot0: 1, slot16: 7 } }
  replies.set('server.spoolman.get_spool_id', { spool_id: 1 })
  replies.set('/v1/spool/7', spool(7, true))
  await start()
  expect(getSpoolman().spools).toEqual([spool(1), spool(2), spool(7, true)])
  const renamed = { ...spool(1), filament: { ...filament, vendor: { name: 'New' } } }
  replies.set('/v1/spool/1', renamed)
  replies.set('/v1/spool/7', { response: null, error: { status_code: 404, message: 'Not found' } })
  await tick(30_000)
  expect(requests('/v1/spool')).toHaveLength(1)
  expect(requests('/v1/spool/1')).toHaveLength(1)
  expect(getSpoolman().spools).toEqual([renamed, spool(2)])
  fake.printer.status.vo_spool_library = { place: 'spoolman', spools: { slot0: 1 } }
  replies.set('/v1/spool', [renamed, spool(3)])
  cleanup.push(watchCatalog())
  await tick()
  expect(getSpoolman().spools).toEqual([renamed, spool(3)])
  replies.delete('/v1/spool')
  await tick(30_000)
  change('deleted', { id: 3 })
  requests('/v1/spool')[2].resolve([renamed, spool(3)])
  await tick()
  expect(getSpoolman().spools).toEqual([renamed])
  expect(requests('/v1/spool/7')).toHaveLength(2)
})

it('does not resurrect a deleted spool when its archived copy arrives late', async () => {
  await start()
  fake.printer.status.vo_spool_library = { place: 'spoolman', spools: { slot1: 7 } }
  refreshAssignments()
  await tick()
  change('deleted', { id: 7 })
  requests('/v1/spool/7')[0].resolve(spool(7, true))
  await tick()
  expect(getSpoolman().spools).toEqual([spool(1), spool(2)])
})

it('isolates pending active, link, inventory and version replies across a printer reconnect', async () => {
  replies.clear()
  replies.set('server.spoolman.status', { spoolman_connected: true })
  await start()
  replies.set('server.config', { config: { spoolman: { server: 'http://shop.example:7912' } } })
  replies.set('/v1/info', { version: '0.27' })
  replies.set('server.spoolman.get_spool_id', { spool_id: 2 })
  replies.set('/v1/spool', [spool(2)])
  reconnect()
  await tick()
  sent('server.config')[0].resolve({ config: { spoolman: { server: 'https://old.example' } } })
  requests('/v1/info')[0].resolve({ version: '0.21' })
  sent('server.spoolman.get_spool_id')[0].resolve({ spool_id: 1 })
  requests('/v1/spool')[0].resolve([spool(1)])
  await tick()
  expect(getSpoolman()).toMatchObject({ activeSpool: 2, spools: [spool(2)], url: 'http://shop.example:7912/', version: '0.27' })
})

it('keeps active notifications newer than a pending read or write', async () => {
  replies.delete('server.spoolman.get_spool_id')
  await start()
  notify('notify_active_spool_set', { spool_id: 2 })
  sent('server.spoolman.get_spool_id')[0].resolve({ spool_id: 1 })
  await tick()
  expect(getSpoolman().activeSpool).toBe(2)
  const write = setActiveSpool(1)
  notify('notify_active_spool_set', { spool_id: null })
  sent('server.spoolman.post_spool_id')[0].resolve({ spool_id: 1 })
  await write
  expect(getSpoolman().activeSpool).toBeNull()
})

it('starts tracking a newly activated catalog spool and stops once cleared', async () => {
  cleanup.push(startSpoolman())
  await tick(60_000)
  expect(requests('/v1/spool')).toHaveLength(1)
  replies.set('/v1/spool/1', { ...spool(1), remaining_weight: 42 })
  notify('notify_active_spool_set', { spool_id: 1 })
  await tick(30_000)
  expect(requests('/v1/spool/1')).toHaveLength(2)
  expect(getSpoolman().spools[0].remaining_weight).toBe(42)
  notify('notify_active_spool_set', { spool_id: null })
  await tick(60_000)
  expect(requests('/v1/spool/1')).toHaveLength(2)
})

const lookAway = async () => {
  page.hidden = true
  page.dispatchEvent(new Event('visibilitychange'))
  page.hidden = false
  page.dispatchEvent(new Event('visibilitychange'))
  await tick()
}

it('retries a failed proxy read when the page comes back into view, never on a timer', async () => {
  replies.delete('server.config')
  replies.set('/v1/spool', { response: null, error: { status_code: 503, message: 'Offline' } })
  await start()
  expect(getSpoolman()).toMatchObject({ connected: false, error: 'Offline' })
  replies.set('/v1/spool', [])
  await tick(120_000)
  expect(requests('/v1/spool')).toHaveLength(1)
  await lookAway()
  expect(getSpoolman()).toMatchObject({ connected: true, error: null, spools: [] })
})

it('leaves out a spool it cannot show and keeps the rest of the list', async () => {
  replies.set('/v1/spool', [spool(1), { id: 2, archived: false }, spool(3)])
  await start()
  expect(getSpoolman()).toMatchObject({ connected: true, spools: [spool(1), spool(3)] })
})

it("reads nothing from Spoolman while Moonraker says it can't reach it, and reads it once Moonraker says it's back", async () => {
  replies.set('server.spoolman.status', { spoolman_connected: false })
  fake.printer.status.vo_spool_library = { place: 'spoolman', spools: { slot0: 1 } }
  cleanup.push(startSpoolman())
  await tick(120_000)
  await lookAway()
  await tick(120_000)
  expect(requests('/v1/spool')).toHaveLength(0)
  expect(requests('/v1/spool/1')).toHaveLength(0)
  expect(getSpoolman().connected).toBe(false)
  replies.set('server.spoolman.status', { spoolman_connected: true })
  notify('notify_spoolman_status_changed', { spoolman_connected: true })
  await tick()
  expect(getSpoolman()).toMatchObject({ connected: true, spools: [spool(1), spool(2)] })
})

it('with a Moonraker that forwards spool changes, keeps assigned spools current without polling', async () => {
  replies.set('server.spoolman.status', { spoolman_connected: true, vo_spool_changes: true })
  fake.printer.status.vo_spool_library = { place: 'spoolman', spools: { slot0: 1, slot16: 7 } }
  replies.set('/v1/spool/7', spool(7, true))
  await start()
  expect(getSpoolman().spools).toEqual([spool(1), spool(2), spool(7, true)])
  const reads = sent('server.spoolman.proxy').length
  await tick(120_000)
  // Back in view with nothing missed, it reads nothing either.
  await lookAway()
  expect(sent('server.spoolman.proxy')).toHaveLength(reads)
  change('updated', { ...spool(1), remaining_weight: 42 })
  expect(getSpoolman().spools[0]).toEqual({ ...spool(1), remaining_weight: 42 })
  // The picker reads the whole list once when it opens, and isn't polled while open.
  cleanup.push(watchCatalog())
  await tick(120_000)
  expect(requests('/v1/spool')).toHaveLength(2)
  expect(getSpoolman().catalogReady).toBe(true)
})

it('with a Moonraker that forwards spool changes, catches up on a refresh it missed while hidden', async () => {
  replies.set('server.spoolman.status', { spoolman_connected: true, vo_spool_changes: true })
  await start()
  page.hidden = true
  page.dispatchEvent(new Event('visibilitychange'))
  replies.set('/v1/spool/5', spool(5, true))
  fake.printer.status.vo_spool_library = { place: 'spoolman', spools: { slot0: 5 } }
  refreshAssignments()
  await tick()
  expect(requests('/v1/spool/5')).toHaveLength(0)
  page.hidden = false
  page.dispatchEvent(new Event('visibilitychange'))
  await tick()
  expect(getSpoolman().spools).toEqual([spool(1), spool(2), spool(5, true)])
})

it('stops work when disconnected, hidden or unmounted and shares one subscription across cards', async () => {
  const stop = startSpoolman()
  const other = startSpoolman()
  await tick()
  stop()
  notify('notify_spoolman_status_changed', { spoolman_connected: false })
  change('added', spool(8))
  await tick(60_000)
  expect(getSpoolman().connected).toBe(false)
  expect(requests('/v1/spool')).toHaveLength(1)
  page.hidden = true
  page.dispatchEvent(new Event('visibilitychange'))
  notify('notify_spoolman_status_changed', { spoolman_connected: true })
  await tick(60_000)
  expect(requests('/v1/spool')).toHaveLength(1)
  page.hidden = false
  page.dispatchEvent(new Event('visibilitychange'))
  await tick()
  expect(getSpoolman().connected).toBe(true)
  other()
  reconnect()
  await tick(60_000)
  expect(requests('/v1/spool')).toHaveLength(2)
  expect(fake.stateFns.size).toBe(0)
})

it("sets a spool's filament left through Moonraker's proxy, and puts Spoolman's reply in the list", async () => {
  await start()
  replies.set('/v1/spool/2', { response: { ...spool(2), remaining_weight: 420 }, error: null })
  await setSpoolWeight(2, 420)
  expect(requests('/v1/spool/2').map((c) => c.params)).toEqual([{ request_method: 'PATCH', path: '/v1/spool/2', body: { remaining_weight: 420 }, use_v2_response: true }])
  expect(getSpoolman().spools).toEqual([spool(1), { ...spool(2), remaining_weight: 420 }])
})

it("throws Spoolman's message when it refuses the weight, and leaves the list as it was", async () => {
  await start()
  replies.set('/v1/spool/1', { response: null, error: { status_code: 400, message: 'Spool has no initial weight' } })
  await expect(setSpoolWeight(1, 300)).rejects.toThrow('Spool has no initial weight')
  expect(getSpoolman().spools).toEqual([spool(1), spool(2)])
})
