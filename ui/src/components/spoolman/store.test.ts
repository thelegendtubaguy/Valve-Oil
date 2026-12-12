// What the Spoolman store asks Moonraker for, and its own websocket to Spoolman, on a page with fake timers.
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

class FakeSocket {
  static OPEN = 1
  static CONNECTING = 0
  static all: FakeSocket[] = []
  readyState = FakeSocket.CONNECTING
  onopen: (() => void) | null = null
  onclose: (() => void) | null = null
  onmessage: ((e: { data: string }) => void) | null = null
  constructor(public url: string) {
    FakeSocket.all.push(this)
  }
  open() {
    this.readyState = FakeSocket.OPEN
    this.onopen?.()
  }
  drop() {
    this.readyState = 3
    this.onclose?.()
  }
  close() {
    this.readyState = 3
  }
}

const spool = (id: number, archived = false) => ({ id, archived, filament: { material: 'PLA' }, remaining_weight: 500 })

async function page(spools: { list: number[]; extra: number[] }) {
  vi.resetModules()
  FakeSocket.all = []
  vi.stubGlobal('location', new URL('http://printer.test/valve-oil/'))
  vi.stubGlobal('document', { hidden: false, addEventListener: () => {}, removeEventListener: () => {} })
  vi.stubGlobal('WebSocket', FakeSocket)
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('no')))
  const { client } = await import('../../state/printer')
  const asked: string[] = []
  vi.spyOn(client, 'call').mockImplementation(async (method: string, params?: Record<string, unknown>) => {
    const path = String(params?.path ?? '')
    asked.push(method === 'server.spoolman.proxy' ? `proxy ${path}` : method)
    if (method === 'server.config') return { config: { spoolman: { server: 'http://spoolman.lan:7912' } } } as never
    if (method === 'server.spoolman.get_spool_id') return { spool_id: 7 } as never
    if (path === '/v1/info') return { response: { version: '0.22' }, error: null } as never
    if (path === '/v1/spool') return { response: spools.list.map((id) => spool(id)), error: null } as never
    const one = /^\/v1\/spool\/(\d+)$/.exec(path)
    if (one) return (spools.extra.includes(Number(one[1])) ? { response: spool(Number(one[1]), true), error: null } : { response: null, error: 'Not found' }) as never
    return {} as never
  })
  client.state = 'open'
  const store = await import('./store')
  const notify = (method: string, params: unknown[]) => (client as unknown as { onMessage: (raw: string) => void }).onMessage(JSON.stringify({ method, params }))
  const count = (what: string) => asked.filter((a) => a === what).length
  return { store, asked, count, notify }
}

beforeEach(() => vi.useFakeTimers())
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it('reads a spool missing from the list once, and one Spoolman lacks only after the next list read', async () => {
  const p = await page({ list: [1, 2], extra: [7] })
  p.store.startSpoolman()
  await vi.advanceTimersByTimeAsync(0)
  // The active spool (7) is archived; two asks at once send one request.
  p.store.ensureSpool(7)
  p.store.ensureSpool(7)
  await vi.advanceTimersByTimeAsync(0)
  expect(p.count('proxy /v1/spool/7')).toBe(1)
  p.store.ensureSpool(7)
  await vi.advanceTimersByTimeAsync(0)
  expect(p.count('proxy /v1/spool/7')).toBe(1)

  // A slot mapped to a deleted spool: asked once, not at every tool change.
  for (let i = 0; i < 5; i++) {
    p.store.ensureSpool(99)
    await vi.advanceTimersByTimeAsync(0)
  }
  expect(p.count('proxy /v1/spool/99')).toBe(1)
})

it('keeps a spool read on its own across list reloads, and reloads the list at most every 30 s when Moonraker relinks', async () => {
  const p = await page({ list: [1, 2], extra: [7] })
  p.store.startSpoolman()
  await vi.advanceTimersByTimeAsync(0)
  p.store.ensureSpool(7)
  await vi.advanceTimersByTimeAsync(0)
  expect(p.count('proxy /v1/spool')).toBe(1)
  expect(p.count('server.config')).toBe(1)

  // Three relinks in ten seconds: one more list read, after 30 s, and no more config reads.
  for (let i = 0; i < 3; i++) {
    p.notify('notify_spoolman_status_changed', [{ spoolman_connected: true }])
    await vi.advanceTimersByTimeAsync(3000)
  }
  expect(p.count('proxy /v1/spool')).toBe(1)
  await vi.advanceTimersByTimeAsync(30_000)
  expect(p.count('proxy /v1/spool')).toBe(2)
  expect(p.count('server.config')).toBe(1)
  expect(p.store.spoolIds()).toEqual([1, 2, 7])
  expect(p.count('proxy /v1/spool/7')).toBe(1)
})

it("opens Spoolman's websocket again after it drops, and reads the list for what it missed", async () => {
  const p = await page({ list: [1], extra: [] })
  p.store.startSpoolman()
  await vi.advanceTimersByTimeAsync(0)
  expect(FakeSocket.all).toHaveLength(1)
  FakeSocket.all[0].open()
  await vi.advanceTimersByTimeAsync(40_000)

  // Spoolman restarts.
  FakeSocket.all[0].drop()
  await vi.advanceTimersByTimeAsync(2000)
  expect(FakeSocket.all).toHaveLength(2)
  // Still down: tried again later, waiting longer each time.
  FakeSocket.all[1].drop()
  await vi.advanceTimersByTimeAsync(4999)
  expect(FakeSocket.all).toHaveLength(2)
  await vi.advanceTimersByTimeAsync(1)
  expect(FakeSocket.all).toHaveLength(3)
  const lists = p.count('proxy /v1/spool')
  FakeSocket.all[2].open()
  await vi.advanceTimersByTimeAsync(0)
  expect(p.count('proxy /v1/spool')).toBe(lists + 1)
})
