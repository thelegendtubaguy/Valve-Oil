// A stand-in for ./printer's Moonraker client, for tests of the file and history reads: it counts requests,
// answers them from `fake.answer` (or holds them for the test to answer), and sends notifications and connection
// changes as Moonraker and the socket would. Tests mock ./printer with `printerMock`. Also a stand-in for browser storage.
import { RpcError } from '../moonraker/client'

type Handler = (params: unknown[]) => void
export type Call = { method: string; params: Record<string, unknown>; resolve: (v: unknown) => void; reject: (e: Error) => void }

const fresh = () => ({
  state: 'open' as 'open' | 'closed' | 'connecting',
  calls: [] as Call[],
  /** Answers a request at once; null leaves it waiting in `calls`. */
  answer: null as null | ((method: string, params: Record<string, unknown>) => unknown),
  handlers: new Map<string, Set<Handler>>(),
  stateFns: new Set<(s: string) => void>(),
  printer: { conn: 'open', server: { components: ['history'] }, status: {} as Record<string, unknown>, historyRev: 0, fileRevs: {} },
})
// One fake for every copy of this module, as tests that reset modules load it again.
const g = globalThis as { __voFakeMoonraker?: ReturnType<typeof fresh> }
export const fake = (g.__voFakeMoonraker ??= fresh())

/** Starts the fake over: no requests, handlers, or answers, connected. */
export function resetFake() {
  Object.assign(fake, fresh())
}

/** Requests sent so far, by method. */
export const sent = (method?: string) => fake.calls.filter((c) => !method || c.method === method)

/** Sends a notification as Moonraker would. */
export function notify(method: string, ...params: unknown[]) {
  for (const fn of fake.handlers.get(method) ?? []) fn(params)
}

/** Drops and reopens the connection. */
export function reconnect() {
  fake.state = 'closed'
  fake.printer.conn = 'closed'
  for (const fn of fake.stateFns) fn('closed')
  fake.state = 'open'
  fake.printer.conn = 'open'
  for (const fn of fake.stateFns) fn('open')
}

/** localStorage or sessionStorage in memory, starting with `entries`. */
export function fakeStorage(entries: Record<string, string> = {}) {
  const values = new Map(Object.entries(entries))
  return {
    values,
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => void values.set(key, String(value)),
    removeItem: (key: string) => void values.delete(key),
  }
}

export const notFound = (what: string) => new RpcError(404, `Metadata not available for <${what}>`)

export const printerMock = {
  client: {
    get state() {
      return fake.state
    },
    call(method: string, params: Record<string, unknown> = {}) {
      return new Promise((resolve, reject) => {
        const call = { method, params, resolve, reject }
        fake.calls.push(call)
        if (!fake.answer) return
        try {
          const v = fake.answer(method, params)
          if (v !== undefined) resolve(v)
        } catch (e) {
          reject(e)
        }
      })
    },
    on(method: string, fn: Handler) {
      let set = fake.handlers.get(method)
      if (!set) fake.handlers.set(method, (set = new Set()))
      set.add(fn)
      return () => set.delete(fn)
    },
    onState(fn: (s: string) => void) {
      fake.stateFns.add(fn)
      return () => fake.stateFns.delete(fn)
    },
    fileUrl: (root: string, path: string) => `/server/files/${root}/${path}`,
  },
  printer: {
    get: () => fake.printer,
    set: () => {},
    subscribe: () => () => {},
  },
  afterKlipperAnswers: () => null,
  useConnected: () => true,
  useFilesRev: () => 0,
  usePrinter: () => 0,
}
