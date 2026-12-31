// The printers paired with this one, from vo-peers at /vo-peers/api/v1/ (peers-model.ts reads its answers).
//
// Two printers can be asked. Settings, the questions, and the alerts are the shown printer's own. The menu is always the
// first printer's, the one whose address is in the browser, whichever is shown, as only it can lead to the others. At a
// printer's own address the two are one connection.
import { useEffect, useMemo, useState } from 'react'
import { createStore, useStore, type Store } from '../lib/store'
import { leaveFor, local, pageOrigin, printerBase, readLocal, saveLocal, session, throughId } from '../lib/page'
import { record, strings } from '../lib/json'
import { serviceRequest, statusLine, type ServiceRequestOptions } from '../lib/service-request'
import { socketUrl } from '../lib/socket-url'
import { t } from '../i18n'
import { client, serviceOrigin } from './printer'
import { parseOtherQueues, type OtherPrint, type OtherQueue } from './other-queues'
import type { PrintSources } from './print-sources'
import { parsePrintStats } from './print-stats'
import { parseAlert, parsePeers, parseQuestions, type Answer, type Named, type PairedPrinter, type Peers, type PrinterAlert, type QuestionKind, type ShareKind } from './peers-model'

const API = '/vo-peers/api/v1'
const ASK_MS = 5000
const RETRY_FIRST_MS = 1000
const RETRY_LAST_MS = 10_000

class PeersError extends Error {
  readonly status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

function request(base: string, path: string, options: ServiceRequestOptions = {}) {
  return serviceRequest(`${base}${API}`, path, 'peers', {
    unreachable: () => new PeersError(0, t('printers.no_answer')),
    refused: (response, answer) => new PeersError(response.status, [answer?.message, answer?.error].find((m): m is string => typeof m === 'string' && m !== '') ?? statusLine(response)),
    invalid: (response) => new PeersError(response.status, t('printers.no_answer')),
  }, options)
}

export type Link = {
  peers: Peers | null
  /** The printer asked didn't answer the last time. Null until it has been asked. */
  away: boolean | null
}

/** Follows one printer's vo-peers: reads its state, then takes each change from its WebSocket, for as long as the page is open. */
class Follower {
  readonly store: Store<Link>
  private readonly base: () => string
  private readonly token: () => Promise<string>
  private readonly onAlert?: (message: Record<string, unknown> | null) => void
  private socket: WebSocket | null = null
  private timer: ReturnType<typeof setTimeout> | undefined
  private retryMs = RETRY_FIRST_MS
  private asking = false

  constructor(base: () => string, saved: Peers | null, token: () => Promise<string>, onAlert?: (message: Record<string, unknown> | null) => void) {
    this.store = createStore<Link>({ peers: saved, away: null })
    this.base = base
    this.token = token
    this.onAlert = onAlert
  }

  /** Asks now, and keeps asking until the printer answers. */
  readonly check = async (): Promise<void> => {
    if (this.asking) return
    this.asking = true
    clearTimeout(this.timer)
    try {
      const peers = parsePeers(await request(this.base(), '/state', { signal: AbortSignal.timeout(ASK_MS) }))
      this.asking = false
      this.store.set({ peers, away: false })
      this.retryMs = RETRY_FIRST_MS
      if (peers && !this.socket) void this.listen()
    } catch (e) {
      this.asking = false
      this.drop()
      // A printer without the service has no paired printers, and gets one only by an update, which restarts Moonraker.
      if (e instanceof PeersError && e.status === 404) return this.store.set({ peers: null, away: false })
      this.store.set((s) => ({ ...s, away: true }))
      this.later()
    }
  }

  private later() {
    clearTimeout(this.timer)
    this.timer = setTimeout(this.check, this.retryMs)
    this.retryMs = Math.min(this.retryMs * 2, RETRY_LAST_MS)
  }

  private drop() {
    const socket = this.socket
    this.socket = null
    if (!socket) return
    socket.onclose = socket.onmessage = null
    socket.close()
  }

  private async listen() {
    const token = await this.token()
    if (this.socket) return
    const socket = new WebSocket(socketUrl(`${API}/events`, this.base(), token))
    this.socket = socket
    // The printer sends its state and every alert that still holds to a new connection.
    this.onAlert?.(null)
    socket.onmessage = (ev) => {
      let message: Record<string, unknown>
      try {
        message = record(JSON.parse(String(ev.data)))
      } catch {
        return
      }
      if (message.type === 'state') {
        const peers = parsePeers(message.state)
        if (peers) this.store.set({ peers, away: false })
      } else if (message.type === 'alert') this.onAlert?.(record(message.alert))
    }
    socket.onclose = () => {
      this.socket = null
      this.later()
    }
  }
}

// ---- the paired printers as the menu last showed them, so it's there from the first draw ----

const MENU_KEY = 'vo-printers'

function savedMenu(): Peers | null {
  try {
    return parsePeers(JSON.parse(readLocal(MENU_KEY) ?? 'null'))
  } catch {
    return null
  }
}

const face = ({ id, name, model, address, color }: Named & { color: string | null }) => ({ id, name, model, address, color })

function saveMenu(peers: Peers | null) {
  const text = peers?.printers.length ? JSON.stringify({ ...face({ ...peers, address: '' }), printers: peers.printers.map((p) => ({ ...face(p), online: true })) }) : null
  if (text === readLocal(MENU_KEY)) return
  if (text) saveLocal(MENU_KEY, text)
  else
    try {
      local.removeItem(MENU_KEY)
    } catch {
      // Private browsing can refuse storage, and nothing is kept there then.
    }
}

// ---- alerts from paired printers ----

const CLOSED_KEY = 'vo-alerts-closed'
const CLOSED_KEPT = 50
// The alerts of the printer being opened, which its page closes. Unsaved work or an upload can keep the page here.
const SEEN_KEY = 'vo-alerts-seen'

function savedClosed(): string[] {
  try {
    const closed = strings(JSON.parse(session.getItem(CLOSED_KEY) ?? '[]'))
    const seen = record(JSON.parse(session.getItem(SEEN_KEY) ?? 'null'))
    session.removeItem(SEEN_KEY)
    return seen.page === printerBase() ? saveClosed([...closed, ...strings(seen.ids)]) : closed
  } catch {
    return []
  }
}

function saveClosed(closed: string[]) {
  const kept = closed.slice(-CLOSED_KEPT)
  try {
    session.setItem(CLOSED_KEY, JSON.stringify(kept))
  } catch {
    // Private browsing can refuse storage; this page still knows.
  }
  return kept
}

const alerts = createStore<{ held: PrinterAlert[]; closed: string[] }>({ held: [], closed: savedClosed() })

/** Takes an alert from another printer, takes one that's over away, or with null starts over for a new connection. */
export function takeAlert(message: Record<string, unknown> | null) {
  const next = message && parseAlert(message)
  if (message && !next) return
  alerts.set((s) => {
    const held = next ? s.held.filter((a) => a.id !== next.alert.id) : []
    return { ...s, held: next?.active ? [...held, next.alert] : held }
  })
}

/** Closes alerts in this tab, on every printer's page. */
export function closeAlerts(which: (a: PrinterAlert) => boolean) {
  const ids = alerts.get().held.filter(which).map((a) => a.id)
  if (!ids.length) return
  alerts.set((s) => ({ ...s, closed: saveClosed([...s.closed.filter((id) => !ids.includes(id)), ...ids]) }))
}

export const useAlerts = () => useStore(alerts, (s) => s.held.filter((a) => !s.closed.includes(a.id)))

// ---- the two printers asked ----

const through = throughId()
// The first printer goes by the browser's address, since a page that shows another printer isn't connected to its
// Moonraker.
const ownToken = () => client.call<string>('access.oneshot_token').then((v) => v ?? '', () => '')
const ownBase = () => (through ? printerBase() : serviceOrigin())
const own = new Follower(ownBase, through ? null : savedMenu(), ownToken, takeAlert)
const first = through ? new Follower(pageOrigin, savedMenu(), async () => '') : own

/**
 * Whether the first printer has said that the shown one isn't paired with it any more. The menu saved in this browser,
 * a first printer that is away, and an answer without a list of printers say nothing about that.
 */
const unpairedFrom = (s: Link) => through != null && s.away === false && s.peers?.listed === true && !shownPeer(s)

/**
 * Goes to the first printer's own page. The connections of this one go through the first printer, which only checks
 * them as they open, so they'd control the unpaired printer for as long as the page is there. No editor with unsaved
 * changes may keep it, as there's no way left to save them.
 */
const leaveUnpaired = () => leaveFor(`${pageOrigin()}/`)

/** Follows the first printer, on every page. The one shown for a printer that isn't answering follows it alone. */
export function followFirst() {
  let leaving = false
  const stop = first.store.subscribe(() => {
    const state = first.store.get()
    if (state.away === false) saveMenu(state.peers)
    if (leaving || !unpairedFrom(state)) return
    leaving = true
    leaveUnpaired()
  })
  void first.check()
  return () => void stop()
}

export function startPeers() {
  followFirst()
  if (own !== first) void own.check()
  // Losing the shown printer asks the first one why at once. Having it back finds a service that an update added.
  client.onState((conn) => {
    if (conn === 'connecting') return
    void first.check()
    if (conn === 'open' && own !== first) void own.check()
  })
}

/** The shown printer's own paired printers, questions, and switches, or null while they aren't known. */
export const usePeers = () => useStore(own.store, (s) => s.peers)

export type MenuPrinter = Omit<PairedPrinter, 'updateNeeded' | 'queue'>
/** Asks the shown printer again, after a page said that it didn't answer. */
export const checkPeers = () => own.check()
export const usePeersAway = () => useStore(own.store, (s) => s.away)

/** The printers to pick from, the first one included, or none without a paired printer. Without the first, none can be reached. */
function menuPrinters({ peers, away }: Link): MenuPrinter[] {
  if (!peers?.printers.length) return []
  const { id, name, model, state, progress, color } = peers
  return [{ id, name, model, address: '', state, progress, color, online: true }, ...peers.printers].map((p) => (away ? { ...p, online: false } : p))
}
export const useMenu = () => {
  const link = useStore(first.store, (s) => s)
  return { printers: menuPrinters(link), shown: through ?? link.peers?.id ?? null }
}

/** Whether the first printer has the Printers page: it is paired, and its release knows the page. */
export const useHasOverview = () => useStore(first.store, (s) => !!s.peers?.printers.length && s.peers.stats != null)
/** The Printers page, which is always the first printer's. */
export const overviewHref = () => (through ? `${pageOrigin()}/#/printers` : '#/printers')
/** Where the web server of a printer in the menu starts, as this page reaches it. */
export const baseOf = (id: string) => (id === first.store.get().peers?.id ? (through ? pageOrigin() : client.httpBase) : `${pageOrigin()}/printer/${encodeURIComponent(id)}`)

/** The current name of a paired printer, for what names one by its ID, such as a spool. */
export const usePrinterNames = () => {
  const names = useStore(own.store, (s) => Object.fromEntries((s.peers?.printers ?? []).map((p) => [p.id, p.name])))
  return (id: string): string | undefined => names[id]
}

/** What the first printer knows of the shown one, when that is another. */
const shownPeer = (s: Link) => s.peers?.printers.find((p) => p.id === through)

function addressOf(s: Link, id: string | undefined): string | null {
  const address = s.peers?.printers.find((p) => p.id === id)?.address
  return address ? `http://${address}` : null
}
/** The shown printer's own address, for what a browser opens there directly, or null while it isn't known. */
const originOf = (s: Link) => (through ? addressOf(s, through) : client.httpBase)
export const usePrinterOrigin = () => useStore(first.store, originOf)
/** A paired printer's own address for what a page loads from it, or null while it isn't known, or on an HTTPS page, whose browser refuses it. */
export const usePrinterAddress = (id: string | undefined) => useStore(first.store, (s) => (pageOrigin().startsWith('https:') ? null : addressOf(s, id)))
export const printerOrigin = () => originOf(first.store.get())
/** Its host alone, for a file's name. */
export const printerHost = () => {
  const origin = printerOrigin()
  return origin && new URL(origin).hostname
}

/**
 * Which of the two printers isn't answering while the page can't reach the one it shows, or null when it isn't known.
 * `first` is the printer in between, without which none can be reached.
 */
export function awayPrinter(s: Link): { name: string; first: boolean } | null {
  if (!through) return null
  if (s.away) return s.peers && { name: s.peers.name, first: true }
  const peer = shownPeer(s)
  return s.away === false && peer && !peer.online ? { name: peer.name, first: false } : null
}
/** Its name on the page shown in its place, where the first printer already said that it's the shown one. */
export const useMissingName = () => useStore(first.store, (s) => (s.away ? s.peers : shownPeer(s))?.name ?? null)
export const useAwayPrinter = () => useStore(first.store, awayPrinter)

/**
 * Whether cameras that come through the first printer are held to one still a second, as it prints or its state isn't
 * known.
 */
export const useSlowStills = () => useStore(first.store, (s) => s.peers?.state !== 'idle' && s.peers?.state !== 'klipper')

// ---- going to another printer ----

/** The screen that's open, without the file or macro on it, which another printer may not have. The Printers page is of none. */
export function screenHash(hash: string): string {
  const [route = '', sub] = hash.replace(/^#\/?/, '').split('/').filter(Boolean)
  return route && route !== 'printers' ? `#/${route}${sub && route !== 'files' ? `/${sub}` : ''}` : ''
}

/** Leaves it to the printer's own page to close its alerts, so an operator who stays here after all keeps them. */
function seeAlerts(id: string) {
  const page = id === first.store.get().peers?.id ? pageOrigin() : `${pageOrigin()}/printer/${id}`
  try {
    session.setItem(SEEN_KEY, JSON.stringify({ page, ids: alerts.get().held.filter((a) => a.printer === id).map((a) => a.id) }))
  } catch {
    // Private browsing can refuse storage, and the alerts show there again.
  }
}

/** Shows a paired printer's Valve Oil UI at the address already open, on `hash`, the screen that's open unless given. */
export function openPrinter(id: string, hash = screenHash(location.hash)) {
  seeAlerts(id)
  const { peers } = first.store.get()
  if (id === peers?.id) return location.assign(`${pageOrigin()}/${hash}`)
  location.assign(`${pageOrigin()}/printer/${encodeURIComponent(id)}/valve-oil/${hash}`)
}

// ---- pairing and sharing, on the shown printer ----

/** Sends a change, whose answer is the new state. After one that's refused, the state is read again. */
async function change(path: string, method: 'POST' | 'PATCH' | 'DELETE', body?: Record<string, unknown>) {
  try {
    const peers = parsePeers(await request(ownBase(), path, { method, body }))
    if (peers) own.store.set({ peers, away: false })
    else await own.check()
  } catch (e) {
    await own.check()
    throw e
  }
}

export const pair = (with_: { id: string } | { address: string }) => change('/pair', 'POST', with_)
/** Accepting takes the `digits` the operator compared, since another printer can be asking by the time it arrives. */
export const acceptPairing = (digits: string) => change('/pair/accept', 'POST', { digits })
export const answerPairing = (answer: 'decline' | 'cancel') => change(`/pair/${answer}`, 'POST')
export const isPairing = () => own.store.get().peers?.pairing != null
export const dismissFound = (id: string) => change(`/found/${encodeURIComponent(id)}/dismiss`, 'POST')
export const unpair = (id: string) => change(`/printers/${encodeURIComponent(id)}`, 'DELETE')
export const setShare = (kind: ShareKind, on: boolean) => change('/share', 'PATCH', { [kind]: on })
export const readQuestions = async (kind: QuestionKind) => parseQuestions(await request(ownBase(), `/questions/${kind}`))
export const answerQuestions = (kind: QuestionKind, answers: Answer[]) => change(`/questions/${kind}`, 'POST', { answers })

// ---- prints queued on other printers of this model, for the shown one to take ----

const NO_PRINTERS: PairedPrinter[] = []
const READ_AGAIN_MS = 5000

/** What a printer's vo-peers has at `path`, read again when `rev` changes and until it answers. Null until the first answer, and then always the last one. */
function useAnswer<T>(base: () => string, path: string, rev: string | null | undefined, parse: (answer: unknown) => T): T | null {
  const [value, setValue] = useState<T | null>(null)
  useEffect(() => {
    if (!rev) return
    const stop = new AbortController()
    let timer: ReturnType<typeof setTimeout> | undefined
    const read = async () => {
      try {
        const next = parse(await request(base(), path, { signal: stop.signal }))
        if (!stop.signal.aborted) setValue(next)
      } catch {
        if (!stop.signal.aborted) timer = setTimeout(read, READ_AGAIN_MS)
      }
    }
    void read()
    return () => {
      stop.abort()
      clearTimeout(timer)
    }
  }, [base, path, rev, parse])
  return value
}

/** Every printer's print statistics, as the first printer has them. */
export const usePrintStats = () => useAnswer(through ? pageOrigin : ownBase, '/stats', useStore(first.store, (s) => s.peers?.stats), parsePrintStats)

/**
 * The other printers' queued prints, while `free` says that a print could start here. They are read when a page shows
 * them and again when one of the queues changes.
 */
export function useOtherQueues(free: boolean): OtherQueue[] {
  const all = useStore(own.store, (s) => s.peers?.printers ?? NO_PRINTERS)
  const printers = useMemo(() => (free ? all.filter((p) => p.online && p.queue && p.queue.count > 0) : NO_PRINTERS), [free, all])
  const revs = printers.map((p) => `${p.id} ${p.queue?.rev}`).join()
  const prints = useAnswer(ownBase, '/queue', revs, parseOtherQueues)
  return useMemo(() => printers.flatMap((printer) => (prints?.[printer.id]?.length ? [{ printer, prints: prints[printer.id] }] : [])), [printers, prints])
}

export const otherPicture = (printer: string, print: OtherPrint) => (print.picture ? `${ownBase()}${API}/queue/${encodeURIComponent(printer)}/${encodeURIComponent(print.id)}/picture` : null)

/** The print on its way here from another printer, or why it didn't start. */
export const useTake = () => useStore(own.store, (s) => s.peers?.take ?? null)

/** Brings another printer's print here and starts it. `plate` is the queue's word as the operator said that the plate is clear. */
export const takePrint = (printer: string, { id, file }: Pick<OtherPrint, 'id' | 'file'>, { slots, mesh, polarCooler, plate }: { slots: PrintSources; mesh: string | null; polarCooler: boolean | null; plate: string }) =>
  change('/queue/take', 'POST', { printer, id, file, slots, mesh_profile: mesh, polar_cooler: polarCooler == null ? null : polarCooler ? 1 : 0, plate })
export const cancelTake = () => change('/queue/cancel', 'POST')
export const dismissTake = () => change('/queue/dismiss', 'POST')
