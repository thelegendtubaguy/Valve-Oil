// Spoolman state, as the Fluidd fork's Spoolman store keeps it: the active spool from Moonraker, the spool list through
// Moonraker's Spoolman proxy, and live spool changes from Spoolman's own websocket, with why that websocket failed.
//
// Everything Moonraker proxies is read on the printer, so: Spoolman's address is read once per Moonraker connection;
// the list is read again when Moonraker's link to Spoolman comes back, at most every LIST_EVERY_MS (a later reload
// waits its turn, 5 s while the card says Spoolman is unavailable); spools missing from the list are read one at a time, once, and one Spoolman doesn't have isn't
// asked for again until the list is read again. Spoolman's own websocket opens again after it drops, and the list is
// read again then, for the changes it missed.
import { createStore, useStore } from '../../lib/store'
import { client, printer, runGcode } from '../../state/printer'
import { isActive } from '../../state/job'
import { errorText } from '../../lib/browser'
import { applySocketMessage, spoolmanSocketUrl, spoolmanUrl, unwrapProxy, type RawSpool, type SocketMessage, type SpoolmanInfo } from './spoolman'

/** Why Spoolman's websocket failed, as Fluidd's diagnoseHttpEndpoint finds it. */
export type SocketDiagnostic = 'mixed-content' | 'cors' | 'reachable' | 'unreachable'

export type SpoolmanState = {
  /** The spool list loaded, so Spoolman is reachable through Moonraker. */
  connected: boolean
  /** Moonraker's proxy error, when the spool list couldn't be loaded. */
  error: string | null
  spools: readonly RawSpool[]
  activeSpool: number | null
  info: SpoolmanInfo | null
  /** Spoolman's address as the browser reaches it, from moonraker.conf. */
  url: string | null
  socketOpen: boolean
  socketDiagnostic: SocketDiagnostic | null
}

const store = createStore<SpoolmanState>({ connected: false, error: null, spools: [], activeSpool: null, info: null, url: null, socketOpen: false, socketDiagnostic: null })

export function useSpoolman<S>(selector: (s: SpoolmanState) => S): S {
  return useStore(store, selector)
}

const patch = (p: Partial<SpoolmanState>) => store.set((s) => ({ ...s, ...p }))

function proxyGet<T>(path: string) {
  return client.call<unknown>('server.spoolman.proxy', { request_method: 'GET', path, use_v2_response: true }).then((r) => unwrapProxy<T>(r))
}

async function loadActive() {
  try {
    const r = await client.call<{ spool_id: number | null }>('server.spoolman.get_spool_id')
    patch({ activeSpool: r.spool_id ?? null })
  } catch {}
}

/** The shortest time between two reads of the whole spool list, and while the card says Spoolman is unavailable. */
export const LIST_EVERY_MS = 30_000
const LIST_EVERY_UNAVAILABLE_MS = 5000
let listReadAt = -Infinity
let listTimer: ReturnType<typeof setTimeout> | undefined
let listReading: Promise<void> | null = null

/** Spools read one at a time (archived ones the list leaves out), kept across list reloads. */
const readOne = new Set<number>()
/** Spools being read one at a time, and ones Spoolman didn't give, until the list is read again. */
const oneInFlight = new Set<number>()
const notFound = new Set<number>()

function loadSpools(): Promise<void> {
  clearTimeout(listTimer)
  listTimer = undefined
  listReading ??= (async () => {
    listReadAt = Date.now()
    let r: Awaited<ReturnType<typeof proxyGet<RawSpool[]>>>
    try {
      r = await proxyGet<RawSpool[]>('/v1/spool')
    } catch (e) {
      r = { response: null, error: errorText(e) }
    }
    if (r.error != null || !Array.isArray(r.response)) {
      patch({ connected: false, error: r.error })
      return
    }
    const list = r.response
    notFound.clear()
    // Spools read one at a time aren't in the list; they stay, and Spoolman's websocket keeps them current.
    store.set((s) => {
      const listed = new Set(list.map((x) => x.id))
      const kept = s.spools.filter((x) => readOne.has(x.id) && !listed.has(x.id))
      return { ...s, spools: kept.length ? [...list, ...kept] : list, connected: true, error: null }
    })
    openSocket()
  })().finally(() => (listReading = null))
  return listReading
}

/** Reads the list now, or once LIST_EVERY_MS has passed since the last read (5 s while it isn't loaded). */
function reloadSpools() {
  const wait = listReadAt + (store.get().connected ? LIST_EVERY_MS : LIST_EVERY_UNAVAILABLE_MS) - Date.now()
  if (wait <= 0) return void loadSpools()
  listTimer ??= setTimeout(() => void loadSpools(), wait)
}

async function loadInfo() {
  try {
    const r = await proxyGet<SpoolmanInfo>('/v1/info')
    if (r.response) patch({ info: r.response })
  } catch {}
}

// Spoolman's address comes from Moonraker's whole configuration, which changes only when Moonraker restarts (a new
// connection), so it is read once per connection.
let urlRead = false
async function loadUrl() {
  if (urlRead) return
  try {
    const r = await client.call<{ config: { spoolman?: { server?: string } } }>('server.config')
    patch({ url: spoolmanUrl(r.config.spoolman?.server, client.httpBase) ?? null })
    urlRead = true
  } catch {}
}

/**
 * Refreshes one spool through the proxy: the active spool when it isn't in the list (archived, or added while the
 * websocket was down), and its weight during a print when Spoolman's websocket can't report it.
 */
async function refreshSpool(id: number) {
  if (oneInFlight.has(id)) return
  oneInFlight.add(id)
  try {
    const r = await proxyGet<RawSpool>(`/v1/spool/${id}`)
    if (!r.response) return void notFound.add(id)
    const spool = r.response
    readOne.add(spool.id)
    store.set((s) => {
      const i = s.spools.findIndex((x) => x.id === spool.id)
      const spools = [...s.spools]
      if (i >= 0) spools[i] = spool
      else spools.push(spool)
      return { ...s, spools }
    })
  } catch {
  } finally {
    oneInFlight.delete(id)
  }
}

async function init() {
  loadActive()
  loadInfo()
  // The websocket opens once the spools load, and needs the address first.
  await loadUrl()
  await loadSpools()
}

/** Moonraker's link to Spoolman came back: the active spool, and the list unless it was read moments ago. */
async function relinked() {
  loadActive()
  loadInfo()
  await loadUrl()
  reloadSpools()
}

// ---- Spoolman's own websocket, for spool changes Moonraker doesn't pass on ----
let socket: WebSocket | null = null
let diagnoseAbort: AbortController | null = null
// After an open websocket drops, as when Spoolman restarts, it opens again after a wait that grows to a minute.
const REOPEN_MS = [2000, 5000, 15_000, 30_000, 60_000]
let reopenTimer: ReturnType<typeof setTimeout> | undefined
let reopens = 0
/** An open websocket dropped, so the list may have missed changes when it opens again. */
let dropped = false

function reopenLater() {
  clearTimeout(reopenTimer)
  reopenTimer = setTimeout(() => {
    reopenTimer = undefined
    if (store.get().connected) openSocket()
  }, REOPEN_MS[Math.min(reopens++, REOPEN_MS.length - 1)])
}

function openSocket() {
  const url = store.get().url
  if (!url) return
  if (socket && (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING)) return
  clearTimeout(reopenTimer)
  reopenTimer = undefined
  let ws: WebSocket
  try {
    ws = new WebSocket(spoolmanSocketUrl(url))
  } catch {
    patch({ socketOpen: false, socketDiagnostic: 'unreachable' })
    return
  }
  socket = ws
  let opened = false
  ws.onopen = () => {
    opened = true
    reopens = 0
    diagnoseAbort?.abort()
    patch({ socketOpen: true, socketDiagnostic: null })
    if (dropped) (dropped = false), reloadSpools()
  }
  ws.onclose = () => {
    if (socket !== ws) return
    socket = null
    patch({ socketOpen: false })
    if (!opened) {
      diagnose(url)
      // Spoolman still down after a drop: try again later. A websocket that never opened since the list loaded has
      // its reason shown instead, and opens again with the next list read.
      if (dropped) reopenLater()
    } else {
      dropped = true
      reopenLater()
    }
  }
  ws.onmessage = (e) => {
    let msg: SocketMessage
    try {
      msg = JSON.parse(String(e.data))
    } catch {
      return
    }
    store.set((s) => ({ ...s, spools: applySocketMessage(s.spools, msg) }))
  }
}

function closeSocket() {
  const ws = socket
  socket = null
  clearTimeout(reopenTimer)
  reopenTimer = undefined
  reopens = 0
  dropped = false
  ws?.close()
  patch({ socketOpen: false })
}

/**
 * Fluidd's diagnoseHttpEndpoint: a page served over HTTPS can't reach an HTTP Spoolman; a probe that fails with CORS
 * but succeeds without it means Spoolman refuses this page's origin; failing both means it's unreachable from here.
 */
async function diagnose(url: string) {
  if (location.protocol === 'https:' && url.startsWith('http://')) return patch({ socketDiagnostic: 'mixed-content' })
  diagnoseAbort?.abort()
  const abort = (diagnoseAbort = new AbortController())
  const signal = AbortSignal.any([abort.signal, AbortSignal.timeout(5000)])
  const probe = `${url.replace(/\/+$/, '')}/api/v1/info?t=${Date.now()}`
  try {
    await fetch(probe, { signal, cache: 'no-cache' })
    return patch({ socketDiagnostic: 'reachable' })
  } catch {
    if (abort.signal.aborted) return
  }
  try {
    await fetch(probe, { signal, mode: 'no-cors', cache: 'no-cache' })
    patch({ socketDiagnostic: 'cors' })
  } catch {
    if (!abort.signal.aborted) patch({ socketDiagnostic: 'unreachable' })
  }
}

// ---- actions ----

/** Sets Moonraker's active spool; with vo_spoolman it also becomes the loaded slot's spool. Null clears it. */
export async function setActiveSpool(id: number | null) {
  const r = await client.call<{ spool_id: number | null }>('server.spoolman.post_spool_id', id == null ? {} : { spool_id: id })
  patch({ activeSpool: r?.spool_id ?? id })
}

/** Gives a QIDI Box slot (16: the external spool) its spool through vo_spoolman; null leaves it without one. */
export async function setSlotSpool(slot: number, id: number | null) {
  await runGcode(`VO_SPOOLMAN_SLOT SLOT=${slot} SPOOL=${id ?? 0}`)
}

/** The ids of the spools the page holds, in order: for tests. */
export const spoolIds = () => store.get().spools.map((s) => s.id)

export function ensureSpool(id: number) {
  if (notFound.has(id) || store.get().spools.some((s) => s.id === id)) return
  refreshSpool(id)
}

// ---- lifecycle: started by the first card, kept for the page ----
let started = false
const PRINT_POLL_MS = 30000

export function startSpoolman() {
  if (started) return
  started = true
  if (client.state === 'open') init()
  client.onState((st) => {
    if (st === 'open') init()
    else {
      urlRead = false
      closeSocket()
      clearTimeout(listTimer)
      listTimer = undefined
      readOne.clear()
      notFound.clear()
      patch({ connected: false, error: null, activeSpool: null, spools: [], info: null, url: null })
    }
  })
  client.on('notify_active_spool_set', (p) => {
    const id = (p[0] as { spool_id?: number | null } | undefined)?.spool_id ?? null
    patch({ activeSpool: id })
    if (id != null) ensureSpool(id)
  })
  client.on('notify_spoolman_status_changed', (p) => {
    const ok = !!(p[0] as { spoolman_connected?: boolean } | undefined)?.spoolman_connected
    // Connected: reload, and connected is set once the spools arrive. Gone: say so now.
    if (ok) relinked()
    else (patch({ connected: false }), closeSocket())
  })
  // Without Spoolman's websocket the remaining weight would stay where it was when the page opened, so during a print
  // the active spool is read again through Moonraker now and then. Fluidd doesn't; it shows the stale weight.
  setInterval(() => {
    if (document.hidden) return
    const s = store.get()
    const state = printer.get().status.print_stats?.state
    if (s.connected && !s.socketOpen && s.activeSpool != null && isActive(state)) refreshSpool(s.activeSpool)
  }, PRINT_POLL_MS)
}
