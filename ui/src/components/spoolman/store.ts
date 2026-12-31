import { createStore, patcher, useStore } from '../../lib/store'
import { client, printer, runGcode } from '../../state/printer'
import { printerOrigin } from '../../state/peers'
import { RpcError } from '../../moonraker/client'
import { t } from '../../i18n'
import { errorText } from '../../lib/browser'
import { record } from '../../lib/json'
import { onPageShown } from '../visibility'
import { isSpool, slotSpools, isSpoolId, spoolChange, spoolmanUrl, type RawSpool } from './spoolman'
import { spoolsProxy } from './proxy'

type SpoolmanState = {
  connected: boolean
  error: string | null
  spools: readonly RawSpool[]
  activeSpool: number | null
  version: string | null
  url: string | null
  catalogReady: boolean
  /** The last read failed, or Moonraker said it can't reach Spoolman. */
  failed: boolean
}

const empty: SpoolmanState = { connected: false, error: null, spools: [], activeSpool: null, version: null, url: null, catalogReady: false, failed: false }
const store = createStore(empty)
export const getSpoolman = store.get
export function useSpoolman<S>(selector: (s: SpoolmanState) => S): S {
  return useStore(store, selector)
}
const patch = patcher(store)

// Only for a Moonraker that doesn't forward Spoolman's spool changes.
const REFRESH_MS = 30_000

class InvalidSpoolmanResponse extends TypeError {
  constructor() {
    super(t('spoolman.unavailable'))
  }
}

const proxy = (path: string) => spoolsProxy('GET', path)

/** The spool, null when Spoolman has none by that ID, or undefined when its reply isn't one. */
export async function readSpool(id: number) {
  try {
    const spool = await proxy(`/v1/spool/${id}`)
    if (spool === null || (isSpool(spool) && spool.id === id)) return spool
    return undefined
  } catch (e) {
    if (e instanceof RpcError && e.code === 404) return null
    throw e
  }
}

function assignedIds() {
  const slots = slotSpools(printer.get().status.vo_spool_library, 'spoolman')
  const ids = new Set(slots?.spools.values())
  const { activeSpool } = store.get()
  if (activeSpool != null) ids.add(activeSpool)
  return ids
}

function apply(rows: Map<number, RawSpool>, id: number, spool: RawSpool | null) {
  if (spool) rows.set(id, spool)
  else rows.delete(id)
}

let session: Inventory | undefined
let pickers = 0
// What on the page needs Spoolman's whole list, and what only the slots' spools.
let cards = 0
let watchers = 0

// One lifetime per link. A late reply cannot publish into another printer's inventory.
class Inventory {
  timer?: ReturnType<typeof setTimeout>
  private changes?: Map<number, RawSpool | null>
  private queued = false
  private activeRevision = 0
  // Moonraker forwards Spoolman's spool changes, so nothing needs polling.
  private live = false
  // A refresh came while the page was hidden.
  private missed = false
  // Moonraker has said it reaches Spoolman.
  private ready = false
  // The whole list has been read, and every change since is in it.
  private listed = false

  /** Asks Moonraker whether it reaches Spoolman and forwards its changes, then reads what the page needs. */
  async start() {
    let status: { spoolman_connected?: unknown; vo_spool_changes?: unknown } | undefined
    try {
      status = await client.call('server.spoolman.status')
    } catch {}
    if (session !== this) return
    // Nothing is read until Moonraker says Spoolman is back.
    if (status?.spoolman_connected === false) {
      session = undefined
      return void patch({ failed: true })
    }
    this.live = status?.vo_spool_changes === true
    this.ready = true
    if (!document.hidden && cards) void this.links()
    void this.refresh()
  }

  /** The first card is on the page, whose list hasn't been read for the slots alone. */
  card() {
    if (!this.ready || this.listed) return
    patch({ connected: false })
    void this.links()
    void this.refresh()
  }

  /** The page is back in view: what was missed while hidden, a read that failed, or the polling. */
  visible() {
    const { connected } = store.get()
    if (!connected && cards) void this.links()
    if (this.missed || !this.live || !connected) void this.refresh()
  }

  async links() {
    // Management links are optional. Neither request gates the inventory.
    const config = client.call<{ config: { spoolman?: { server?: string } } }>('server.config')
    const info = proxy('/v1/info')
    const [address, version] = await Promise.allSettled([config, info])
    if (session !== this) return
    if (address.status === 'fulfilled') patch({ url: spoolmanUrl(address.value.config?.spoolman?.server, printerOrigin()) ?? null })
    if (version.status === 'fulfilled') {
      const v = version.value
      if (v && typeof v === 'object' && 'version' in v && typeof v.version === 'string') patch({ version: v.version })
    }
  }

  async active(method: 'server.spoolman.get_spool_id' | 'server.spoolman.post_spool_id', params?: Record<string, unknown>) {
    const revision = ++this.activeRevision
    const result = await client.call<{ spool_id: number | null }>(method, params)
    if (session !== this || revision !== this.activeRevision) return
    if (result?.spool_id !== null && !isSpoolId(result?.spool_id)) throw new InvalidSpoolmanResponse()
    patch({ activeSpool: result.spool_id })
    if (method === 'server.spoolman.post_spool_id') refreshAssignments()
  }

  setActive(id: unknown) {
    if (id !== null && !isSpoolId(id)) return
    this.activeRevision++
    patch({ activeSpool: id })
    if (id != null) refreshAssignments()
  }

  changed(value: unknown) {
    const change = spoolChange(value)
    if (!change) return
    const { id, spool } = change
    this.changes?.set(id, spool)
    if (!store.get().connected) return
    const rows = new Map(store.get().spools.map((s) => [s.id, s]))
    apply(rows, id, spool)
    patch({ spools: [...rows.values()] })
  }

  async refresh() {
    clearTimeout(this.timer)
    if (session !== this) return
    if (document.hidden) return void (this.missed = true)
    this.missed = false
    if (this.changes) {
      this.queued = true
      return
    }
    const changes = new Map<number, RawSpool | null>()
    this.changes = changes
    const { spools } = store.get()
    const first = cards > 0 && !this.listed
    const full = first || pickers > 0
    try {
      const active = first ? this.active('server.spoolman.get_spool_id') : undefined
      const [list] = await Promise.all([full ? proxy('/v1/spool') : spools, active])
      if (session !== this) return
      if (!Array.isArray(list)) throw new InvalidSpoolmanResponse()
      // A spool Spoolman sent in a shape this page can't show is left out, not the whole list.
      const rows = new Map(list.filter(isSpool).map((s) => [s.id, s]))
      // Archived assignments are absent from the regular list. Never poll past assignments.
      const ids = [...assignedIds()].filter((id) => !changes.has(id) && (!full || !rows.has(id)))
      const details = await Promise.allSettled(ids.map(readSpool))
      for (const [i, detail] of details.entries()) {
        const id = ids[i]
        if (changes.has(id)) continue
        if (detail.status === 'rejected') throw detail.reason
        if (detail.value !== undefined) apply(rows, id, detail.value)
      }
      if (session !== this) return
      // Only the last event per ID matters, including a deletion during a detail read.
      for (const [id, spool] of changes) apply(rows, id, spool)
      this.listed ||= first
      patch({ spools: [...rows.values()], connected: this.listed || !cards, error: null, catalogReady: full && pickers > 0, failed: false })
    } catch (e) {
      this.listed = false
      if (session === this) patch({ connected: false, error: e instanceof InvalidSpoolmanResponse ? null : errorText(e), catalogReady: false, failed: true })
    } finally {
      this.changes = undefined
      if (session === this) this.schedule()
    }
  }

  // A refresh asked for during a read runs after it. Polling is only for a Moonraker that doesn't forward changes, and
  // never while Spoolman can't be read.
  private schedule() {
    if (this.queued) {
      this.queued = false
      this.timer = setTimeout(() => void this.refresh(), 0)
    } else if (!this.live && store.get().connected && (pickers || assignedIds().size)) {
      this.timer = setTimeout(() => void this.refresh(), REFRESH_MS)
    }
  }
}

function connect(online: boolean) {
  clearTimeout(session?.timer)
  session = undefined
  // Moonraker is there but says it can't reach Spoolman.
  store.set(!online && client.state === 'open' ? { ...empty, failed: true } : empty)
  if (!online || client.state !== 'open') return
  session = new Inventory()
  void session.start()
}

export function refreshAssignments() {
  const { connected } = store.get()
  if (connected && assignedIds().size) void session?.refresh()
}

/** Spool selection's Try again and Refresh list: reads Spoolman again, asking Moonraker first when it couldn't reach it. */
export function retrySpoolman() {
  if (client.state !== 'open') return
  patch({ failed: false, error: null })
  if (session) void session.refresh()
  else connect(true)
}

export function watchCatalog() {
  if (++pickers === 1) void session?.refresh()
  return () => {
    if (--pickers === 0) patch({ catalogReady: false })
  }
}

let unsubscribe: () => void
/** Reads the slots' spools while anything on the page shows them. */
export function startSlotSpools() {
  if (++watchers === 1) {
    const off = [
      onPageShown(() => session?.visible()),
      client.onState((state) => connect(state === 'open')),
      client.on('notify_active_spool_set', ([data]) => session?.setActive(record(data).spool_id)),
      client.on('notify_vo_spool_library_changed', ([event]) => session?.changed(event)),
      client.on('notify_spoolman_status_changed', ([data]) => {
        const { spoolman_connected: online } = record(data)
        if (typeof online === 'boolean') connect(online)
      }),
    ]
    unsubscribe = () => {
      for (const stop of off) stop()
      connect(false)
    }
    connect(client.state === 'open')
  }
  return () => {
    if (--watchers === 0) unsubscribe()
  }
}

/** The same, with Spoolman's whole list, the active spool, and the links to Spoolman. */
export function startSpoolman() {
  if (++cards === 1) session?.card()
  const stop = startSlotSpools()
  return () => {
    cards--
    stop()
  }
}

/** The same, with the spools to choose from kept current. */
export function startCatalog() {
  const stop = [watchCatalog(), startSpoolman()]
  return () => stop.forEach((end) => end())
}

export async function setActiveSpool(id: number | null) {
  if (!session) throw new Error(t('spoolman.unavailable'))
  await session.active('server.spoolman.post_spool_id', id == null ? {} : { spool_id: id })
}

/**
 * Sets the filament left on a spool, in grams, and puts the spool Spoolman returns into the list. Spoolman refuses it
 * when it knows neither the spool's nor its filament's initial weight, and its message is thrown. A spool deleted in
 * Spoolman leaves the list.
 */
export async function setSpoolWeight(id: number, grams: number) {
  const spool = await spoolsProxy('PATCH', `/v1/spool/${id}`, { body: { remaining_weight: grams } })
  if (spool === null) session?.changed({ resource: 'spool', type: 'deleted', payload: { id } })
  else if (isSpool(spool) && spool.id === id) session?.changed({ resource: 'spool', type: 'updated', payload: spool })
}

/**
 * Gives a QIDI Box slot (16: the external spool) its spool through vo_spool_library; null leaves it without one. `filament`
 * holds any lines that set the slot's filament from the spool, sent in the same script.
 */
export async function setSlotSpool(slot: number, id: number | null, filament: readonly string[] = []) {
  await runGcode([`VO_SPOOL_LIBRARY SLOT=${slot} SPOOL=${id ?? 0}`, ...filament].join('\n'))
}