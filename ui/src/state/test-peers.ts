// A stand-in for vo-peers on the printers a page asks, for the tests of the menu, pairing, and what's shared. Each
// printer answers under its base, the page's origin for the first one and /printer/<ID> below it for another.
import { vi } from 'vitest'

export const M4 = '11111111-1111-4111-8111-111111111111'
export const P5 = '22222222-2222-4222-8222-222222222222'
export const S5 = '33333333-3333-4333-8333-333333333333'
export const ORIGIN = 'http://max4.test'
export const THROUGH_P5 = `${ORIGIN}/printer/${P5}`

const API = '/vo-peers/api/v1'
type Body = Record<string, unknown>

export const max4 = { id: M4, name: 'Max 4', model: 'max4', address: '192.168.1.40', online: true, state: 'idle', progress: null, color: null }
export const plus5 = { id: P5, name: 'Plus 5', model: 'plus5', address: '192.168.1.51', online: true, state: 'printing', progress: 0.42, color: '#3aa0ff' }
export const smart5 = { id: S5, name: 'Shed', model: 'smart5', address: '192.168.1.52', online: false, state: null, progress: null, color: null }
const share = { filaments: true, spools: true, presets: true, notifications: true, alerts: true, downloads: true, queue: true }
/** The state of a Max 4 that's paired with `printers`. */
export const max4With = (...printers: Body[]): Body => ({ ...max4, share, printers, found: [], pairing: null, ended: null, questions: {}, not_shared: [] })
export const plus5With = (...printers: Body[]): Body => ({ ...max4With(...printers), ...plus5 })

type Answer = Body | number | null
export type Sent = { method: string; url: string; body: Body }

/**
 * Loads the app's modules on a page at `url`. `states` has each printer's state by its base, or a status such as 404,
 * or null for one that can't be reached. `answer` answers what changes something, with the new state unless it gives
 * another answer.
 */
export async function startPage(url: string, states: Record<string, Answer>, saved: Record<string, string> = {}) {
  vi.resetModules()
  const sent: Sent[] = []
  const went: string[] = []
  const kept = { ...saved }
  const sockets: { url: string; onmessage?: (ev: { data: string }) => void; onclose?: () => void }[] = []
  const page = {
    states,
    sent,
    /** Where the browser was sent. */
    went,
    kept,
    sockets,
    answer: ((): [number, unknown] | undefined => undefined) as (sent: Sent) => [number, unknown] | undefined,
    /** Says something on the WebSocket of the printer at `base`. */
    say(base: string, message: Body) {
      const at = `${base.replace(/^http/, 'ws')}${API}/events`
      for (const socket of sockets) if (socket.url.split('?')[0] === at) socket.onmessage?.({ data: JSON.stringify(message) })
    },
    /** Puts a new state at `base` and says so. */
    change(base: string, more: Body) {
      states[base] = { ...(states[base] as Body), ...more }
      page.say(base, { type: 'state', state: states[base] as Body })
    },
  }
  const storage = { getItem: (key: string) => kept[key] ?? null, setItem: (key: string, value: string) => void (kept[key] = value), removeItem: (key: string) => void delete kept[key] }
  const location = Object.assign(new URL(url), { assign: (to: string) => void went.push(to), replace: (to: string) => void went.push(to), reload: () => void went.push('reload') })
  vi.stubGlobal('location', location)
  vi.stubGlobal('localStorage', storage)
  vi.stubGlobal('sessionStorage', storage)
  vi.stubGlobal('WebSocket', class {
    url: string
    onmessage?: (ev: { data: string }) => void
    onclose?: () => void
    constructor(at: string) {
      this.url = at
      sockets.push(this)
    }
    close() {}
  })
  vi.stubGlobal('fetch', async (at: string, init: RequestInit = {}) => {
    const [base, path] = at.split(API)
    const method = init.method ?? 'GET'
    const state = states[base]
    if (state == null || path == null) throw new TypeError('Failed to fetch') // i18n-ignore: what a browser says
    if (typeof state === 'number') return new Response('', { status: state })
    const call = { method, url: at, body: init.body ? (JSON.parse(String(init.body)) as Body) : {} }
    if (path !== '/state') sent.push(call)
    const [status, body] = (path !== '/state' && page.answer(call)) || [200, states[base]]
    return new Response(JSON.stringify(body), { status })
  })
  const peers = await import('./peers')
  return Object.assign(page, { peers })
}
export type Page = Awaited<ReturnType<typeof startPage>>
