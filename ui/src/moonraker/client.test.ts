import { afterEach, beforeEach, expect, it, vi } from 'vitest'

vi.mock('../i18n', () => ({ t: (key: string) => key }))
vi.mock('../lib/browser', () => ({ readLocal: () => null, saveLocal: () => {} }))

class FakeSocket {
  static OPEN = 1
  static all: FakeSocket[] = []
  readyState = 0
  sent: { id: number; method: string }[] = []
  closed = false
  onopen: (() => void) | null = null
  onmessage: ((ev: { data: string }) => void) | null = null
  onclose: (() => void) | null = null
  constructor(readonly url: string) {
    FakeSocket.all.push(this)
  }
  send(raw: string) {
    this.sent.push(JSON.parse(raw))
  }
  close() {
    this.closed = true
  }
  open() {
    this.readyState = 1
    this.onopen?.()
  }
  message(body: unknown) {
    this.onmessage?.({ data: JSON.stringify(body) })
  }
}

const page = { visibilityState: 'visible', listeners: new Map<string, (() => void)[]>() }
const on = (type: string, fn: () => void) => page.listeners.set(type, [...(page.listeners.get(type) ?? []), fn])
const fire = (type: string) => page.listeners.get(type)?.forEach((fn) => fn())

async function makeClient() {
  vi.resetModules()
  FakeSocket.all = []
  page.listeners.clear()
  vi.stubGlobal('WebSocket', FakeSocket)
  vi.stubGlobal('document', { get visibilityState() { return page.visibilityState }, addEventListener: on })
  vi.stubGlobal('window', { addEventListener: on })
  const { MoonrakerClient, LIVENESS_SILENCE_MS, LIVENESS_ANSWER_MS } = await import('./client')
  const client = new MoonrakerClient('http://printer.test')
  const states: string[] = []
  client.onState((s) => states.push(s))
  client.connect()
  return { client, states, LIVENESS_SILENCE_MS, LIVENESS_ANSWER_MS }
}

beforeEach(() => vi.useFakeTimers())
afterEach(() => {
  vi.clearAllTimers()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it('keeps a connection that Moonraker keeps talking on', async () => {
  const { states } = await makeClient()
  const ws = FakeSocket.all[0]
  ws.open()
  for (let i = 0; i < 30; i++) {
    ws.message({ method: 'notify_proc_stat_update', params: [{}] })
    await vi.advanceTimersByTimeAsync(1000)
  }
  expect(ws.sent).toEqual([])
  expect(states).toEqual(['connecting', 'open'])
})

it('asks a silent connection a question and keeps it when it answers', async () => {
  const { states, LIVENESS_SILENCE_MS } = await makeClient()
  const ws = FakeSocket.all[0]
  ws.open()
  await vi.advanceTimersByTimeAsync(LIVENESS_SILENCE_MS)
  expect(ws.sent.map((m) => m.method)).toEqual(['server.info'])
  ws.message({ jsonrpc: '2.0', id: ws.sent[0].id, result: {} })
  await vi.advanceTimersByTimeAsync(4000)
  expect(states).toEqual(['connecting', 'open'])
})

it('closes a half-open connection that stops answering, and connects again', async () => {
  const { client, states, LIVENESS_SILENCE_MS, LIVENESS_ANSWER_MS } = await makeClient()
  const ws = FakeSocket.all[0]
  ws.open()
  const pending = client.call('printer.gcode.script', { script: 'G28' }).catch((e: Error) => e.message)
  await vi.advanceTimersByTimeAsync(LIVENESS_SILENCE_MS + LIVENESS_ANSWER_MS)
  expect(ws.closed).toBe(true)
  expect(states).toEqual(['connecting', 'open', 'closed'])
  expect(await pending).toBe('app.moonraker.connection_closed')
  await vi.advanceTimersByTimeAsync(1300)
  expect(FakeSocket.all).toHaveLength(2)
  // The old socket's late close changes nothing.
  ws.onclose?.()
  expect(states).toEqual(['connecting', 'open', 'closed', 'connecting'])
})

it('spreads reconnect delays and tries at once when the page is shown or back online', async () => {
  const random = vi.spyOn(Math, 'random')
  const { states } = await makeClient()
  random.mockReturnValue(0)
  FakeSocket.all[0].onclose?.()
  // 1 s less 30 %.
  await vi.advanceTimersByTimeAsync(699)
  expect(FakeSocket.all).toHaveLength(1)
  await vi.advanceTimersByTimeAsync(1)
  expect(FakeSocket.all).toHaveLength(2)
  random.mockReturnValue(1)
  FakeSocket.all[1].onclose?.()
  // 2 s plus 30 %, unless the page comes back first.
  await vi.advanceTimersByTimeAsync(1000)
  expect(FakeSocket.all).toHaveLength(2)
  page.visibilityState = 'visible'
  fire('visibilitychange')
  expect(FakeSocket.all).toHaveLength(3)
  FakeSocket.all[2].onclose?.()
  fire('online')
  expect(FakeSocket.all).toHaveLength(4)
  // Not while a connection is being opened.
  fire('online')
  expect(FakeSocket.all).toHaveLength(4)
  expect(states.at(-1)).toBe('connecting')
  random.mockRestore()
})
