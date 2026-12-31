// Minimal Moonraker JSON-RPC websocket client with reconnect.
import { t } from '../i18n'
import { readLocal, saveLocal } from '../lib/browser'
import { printerBase } from '../lib/page'
import { socketUrl } from '../lib/socket-url'
import { isRecord, num, record, text } from '../lib/json'

export type ConnectionState = 'connecting' | 'open' | 'closed'

// For requests that end when Klipper finishes, however long that takes; a lost connection still rejects them.
export const UNTIL_DONE_MS = 24 * 3600 * 1000

// Moonraker sends every connection its host statistics once a second, so a connection that has been silent this long
// may be half open (the printer lost power, or the phone changed network, without either end closing it). It's then
// asked a cheap question, and closed if no answer comes in LIVENESS_ANSWER_MS.
export const LIVENESS_SILENCE_MS = 10_000
export const LIVENESS_ANSWER_MS = 5_000
const LIVENESS_CHECK_MS = 5_000
// Reconnect delays double from the first to the last, each spread by up to this fraction either way, so tabs that lost
// Moonraker together don't all come back in the same instant.
const RETRY_FIRST_MS = 1000
const RETRY_LAST_MS = 10_000
const RETRY_JITTER = 0.3

type Pending = { resolve: (value: unknown) => void; reject: (error: Error) => void; timer: ReturnType<typeof setTimeout> }

export class RpcError extends Error {
  readonly code: number
  constructor(code: number, message: string) {
    super(message)
    this.code = code
  }
}

export type NotificationHandler = (params: unknown[]) => void

export class MoonrakerClient {
  readonly wsUrl: string
  readonly httpBase: string
  private ws: WebSocket | null = null
  private nextId = 1
  private pending = new Map<number, Pending>()
  private handlers = new Map<string, Set<NotificationHandler>>()
  private stateHandlers = new Set<(s: ConnectionState) => void>()
  private retryMs = RETRY_FIRST_MS
  private retryTimer: ReturnType<typeof setTimeout> | null = null
  private livenessTimer: ReturnType<typeof setInterval> | null = null
  private lastMessageAt = 0
  private probing = false
  private watching = false
  state: ConnectionState = 'closed'

  /** `base` is where the printer's web server starts, which has a path when the page comes through a paired printer. */
  constructor(base: string) {
    const url = new URL(base)
    this.httpBase = `${url.protocol}//${url.host}${url.pathname.replace(/\/+$/, '')}`
    this.wsUrl = socketUrl('/websocket', this.httpBase, '')
  }

  connect() {
    if (this.retryTimer) clearTimeout(this.retryTimer)
    this.retryTimer = null
    this.watchPage()
    this.setState('connecting')
    const ws = new WebSocket(this.wsUrl)
    this.ws = ws
    ws.onopen = () => {
      if (this.ws !== ws) return
      this.retryMs = RETRY_FIRST_MS
      this.lastMessageAt = Date.now()
      this.probing = false
      if (this.livenessTimer) clearInterval(this.livenessTimer)
      this.livenessTimer = setInterval(() => this.checkLiveness(), LIVENESS_CHECK_MS)
      this.setState('open')
    }
    ws.onmessage = (ev) => {
      if (this.ws !== ws) return
      this.lastMessageAt = Date.now()
      this.onMessage(ev.data)
    }
    ws.onclose = () => this.lost(ws)
  }

  /** Drops a connection that closed or stopped answering, and schedules the next attempt. */
  private lost(ws: WebSocket) {
    if (this.ws !== ws) return
    this.ws = null
    if (this.livenessTimer) clearInterval(this.livenessTimer)
    this.livenessTimer = null
    this.probing = false
    for (const [, p] of this.pending) {
      clearTimeout(p.timer)
      p.reject(new Error(t('app.moonraker.connection_closed')))
    }
    this.pending.clear()
    this.setState('closed')
    const spread = 1 - RETRY_JITTER + Math.random() * 2 * RETRY_JITTER
    this.retryTimer = setTimeout(() => this.connect(), Math.round(this.retryMs * spread))
    this.retryMs = Math.min(this.retryMs * 2, RETRY_LAST_MS)
  }

  /** After a silence, asks Moonraker something small; a connection that doesn't answer is closed and opened again. */
  private checkLiveness() {
    const ws = this.ws
    if (!ws || this.state !== 'open' || this.probing || Date.now() - this.lastMessageAt < LIVENESS_SILENCE_MS) return
    this.probing = true
    this.call('server.info', undefined, LIVENESS_ANSWER_MS).then(
      () => {
        if (this.ws === ws) this.probing = false
      },
      () => {
        if (this.ws !== ws) return
        // A half-open socket can take minutes to report its close, so it's let go of now.
        ws.onclose = null
        ws.onmessage = null
        try {
          ws.close()
        } catch {
          // Already closing.
        }
        this.lost(ws)
      },
    )
  }

  /** Coming back to the page, or back online, tries again at once instead of at the end of the back-off. */
  private watchPage() {
    if (this.watching || typeof window === 'undefined' || typeof document === 'undefined') return
    this.watching = true
    const now = () => {
      if (this.state === 'closed' && this.retryTimer) {
        this.retryMs = RETRY_FIRST_MS
        this.connect()
      } else this.checkLiveness()
    }
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible') now()
    })
    window.addEventListener('online', now)
  }

  call<T = unknown>(method: string, params?: Record<string, unknown>, timeoutMs = 30000): Promise<T> {
    const ws = this.ws
    if (!ws || ws.readyState !== WebSocket.OPEN) return Promise.reject(new Error(t('app.moonraker.not_connected')))
    const id = this.nextId++
    return new Promise<T>((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id)
        reject(new Error(t('app.moonraker.timed_out', { method })))
      }, timeoutMs)
      this.pending.set(id, { resolve: resolve as (v: unknown) => void, reject, timer })
      ws.send(JSON.stringify({ jsonrpc: '2.0', method, params, id }))
    })
  }

  /** Runs G-code. Resolves when Klipper finishes it; no timeout, as homing or heating can take minutes. */
  gcode(script: string) {
    return this.call<string>('printer.gcode.script', { script }, UNTIL_DONE_MS)
  }

  /** Starts, pauses, resumes, or cancels the print. Moonraker answers when Klipper finishes the macro, and a resume
   * that reheats the nozzle and purges, or a pause that parks and cuts, takes minutes; so no timeout, as G-code. */
  print(action: 'start' | 'pause' | 'resume' | 'cancel' | 'power_off_print', params?: Record<string, unknown>) {
    return this.call<string>(`printer.print.${action}`, params, UNTIL_DONE_MS)
  }

  on(method: string, fn: NotificationHandler) {
    let set = this.handlers.get(method)
    if (!set) this.handlers.set(method, (set = new Set()))
    set.add(fn)
    return () => set!.delete(fn)
  }

  onState(fn: (s: ConnectionState) => void) {
    this.stateHandlers.add(fn)
    return () => this.stateHandlers.delete(fn)
  }

  fileUrl(root: string, path: string) {
    return `${this.httpBase}/server/files/${root}/${path.split('/').map(encodeURIComponent).join('/')}`
  }

  private setState(s: ConnectionState) {
    this.state = s
    for (const fn of this.stateHandlers) fn(s)
  }

  private onMessage(raw: string) {
    let msg: unknown
    try {
      msg = JSON.parse(raw)
    } catch {
      return
    }
    if (!isRecord(msg)) return
    if (msg.id !== undefined) {
      if (typeof msg.id !== 'number') return
      const p = this.pending.get(msg.id)
      if (!p) return
      this.pending.delete(msg.id)
      clearTimeout(p.timer)
      if (msg.error) {
        const error = record(msg.error)
        p.reject(new RpcError(num(error.code) ?? 0, text(error.message)))
      } else p.resolve(msg.result)
      return
    }
    if (typeof msg.method === 'string' && msg.method) for (const fn of this.handlers.get(msg.method) ?? []) fn(Array.isArray(msg.params) ? msg.params : [])
  }
}

/** Where Moonraker is: the web server that served the page by default, or `?moonraker=host:port` (remembered) for development. */
export function resolveMoonrakerOrigin(): string {
  // A production page only talks to the address that served it. Honouring the parameter there would let a link to the
  // printer send the SSH console's password, uploads, and commands to another host.
  if (!import.meta.env.DEV) return printerBase()
  const q = new URLSearchParams(location.search).get('moonraker')
  if (q) {
    const origin = q.includes('://') ? q : `http://${q}`
    saveLocal('vo-moonraker', origin)
    return origin
  }
  return readLocal('vo-moonraker') || printerBase()
}
