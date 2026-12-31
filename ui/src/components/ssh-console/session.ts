// The SSH console's one shell for this page: the socket to Valve Oil's vo-ssh-console service, the xterm.js terminal,
// and its element, kept here at the app's level so the shell keeps running while the operator moves between screens
// and the pop-out window closes. xterm.js can open only once, so its element moves into the window each time it
// opens. The protocol is in openspec/changes/archive/2026-12-08-add-ssh-console/design.md.
import type { IBuffer, IMarker } from '@xterm/xterm'
import { createStore, patcher, useStore } from '../../lib/store'
import { printer } from '../../state/printer'
import { isActive } from '../../state/job'
import { local, readLocal } from '../../lib/page'
import { stopsPrint } from './commands'
import { copyText } from '../console/clipboard'
import {
  acceptInput,
  commandLine,
  enteredLine,
  flaggedLines,
  initialState,
  mergeHistory,
  onMessage,
  onOpen,
  autoSignIn,
  parseMessage,
  pasteLines,
  shouldRetry,
  startedCommand,
  suggest,
  trimCopy,
  type BufferRows,
  type ClientMessage,
  type ConsoleState,
  type Suggestion,
} from './model'
import type { Xterm } from './xterm'
import { launcher } from './launcher'
import { onPageShown, pageHidden } from '../visibility'
import { serviceSocketUrl } from '../system/service-socket'

const KEY = 'vo-ssh-console-session'
const FONT_KEY = 'vo-ssh-console-font'
const WINDOW_KEY = 'vo-ssh-console-window'
const RETRY_DELAYS = [500, 1000, 2000, 5000, 10000]
/** Failed connections before the console says the service is unavailable; it keeps trying while it shows. */
const UNAVAILABLE_AFTER = 2
export const FONT_MIN = 9
export const FONT_MAX = 22

export type Dock = 'float' | 'bottom' | 'right'
export type WindowGeometry = { dock: Dock; x: number; y: number; w: number; h: number; minimized: boolean }
export type PasteAsk = { lines: string[]; flagged: number[]; bracketed: boolean }

export type SessionStore = {
  console: ConsoleState
  /** xterm.js has loaded. */
  ready: boolean
  /** The shell waits at its prompt: between its `B` and `C` marks. */
  atPrompt: boolean
  /** The command line typed at the prompt, when the cursor is at its end. */
  line: string | null
  suggestions: Suggestion[]
  selected: number
  fontSize: number
  /** The pop-out window is open. */
  popped: boolean
  geometry: WindowGeometry
  /** The window shows the terminal now. */
  shown: boolean
  hasSelection: boolean
  pasteAsk: PasteAsk | null
  /** Ctrl or Alt latched from the phone keys, for the next key. */
  latch: { ctrl: boolean; alt: boolean }
  /** A command waiting for the operator to say it may stop the print. */
  confirmStop: string | null
}

const write = (key: string, value: string | null) => {
  try {
    if (value === null) local.removeItem(key)
    else local.setItem(key, value)
  } catch {
    // Private browsing can refuse storage; the console still works for this page.
  }
}

const phone = () => typeof window !== 'undefined' && !!window.matchMedia?.('(max-width: 767px)').matches
const savedFont = Number(readLocal(FONT_KEY))
const defaultGeometry = (): WindowGeometry => {
  const w = typeof window === 'undefined' ? 1280 : window.innerWidth
  const h = typeof window === 'undefined' ? 800 : window.innerHeight
  const width = Math.min(780, w - 40)
  const height = Math.min(520, h - 120)
  return { dock: 'float', x: Math.max(20, w - width - 28), y: Math.max(70, h - height - 28), w: width, h: height, minimized: false }
}
function savedGeometry(): WindowGeometry {
  try {
    const g = JSON.parse(readLocal(WINDOW_KEY) ?? 'null')
    if (g && typeof g === 'object' && ['float', 'bottom', 'right'].includes(g.dock)) return { ...defaultGeometry(), ...g, minimized: false }
  } catch {
    // A bad saved value starts from the default place.
  }
  return defaultGeometry()
}

export const session = createStore<SessionStore>({
  console: initialState(readLocal(KEY)),
  ready: false,
  atPrompt: false,
  line: null,
  suggestions: [],
  selected: 0,
  fontSize: savedFont >= FONT_MIN && savedFont <= FONT_MAX ? savedFont : phone() ? 12 : 13,
  popped: false,
  geometry: savedGeometry(),
  shown: false,
  hasSelection: false,
  pasteAsk: null,
  latch: { ctrl: false, alt: false },
  confirmStop: null,
})

export const useSession = <S>(selector: (s: SessionStore) => S) => useStore(session, selector)

const patch = patcher(session)
const setConsole = (c: ConsoleState) => {
  if (c.key !== session.get().console.key) write(KEY, c.key)
  patch({ console: c })
}

// ---- The terminal ----

let x: Xterm | null = null
let loading: Promise<Xterm> | null = null
/** The element xterm.js renders into, moved into the window's slot. */
let host: HTMLDivElement | null = null
let opened = false
/** Where the prompt ended, from the shell's `B` mark. */
let promptEnd: { marker: IMarker; x: number } | null = null
/** Commands run from this page, for suggestions: each once, newest last. */
const ran: string[] = []
/** mergeHistory keeps the newest 1000 commands, so more run here can't be suggested. */
const RAN_MAX = 1000
function addRan(commands: string[]) {
  for (const c of commands) {
    const i = ran.indexOf(c)
    if (i >= 0) ran.splice(i, 1)
    ran.push(c)
  }
  if (ran.length > RAN_MAX) ran.splice(0, ran.length - RAN_MAX)
  merged = null
}
/** The shell's history and this page's commands together, kept until either changes. */
let merged: { history: string[]; list: string[] } | null = null
function suggestionHistory(history: string[]) {
  if (merged?.history !== history) merged = { history, list: mergeHistory(history, ran) }
  return merged.list
}
/** The line ignored by Esc, until it changes. */
let dismissed: string | null = null
/** The last suggestion accepted, which asks before Enter runs it during a print if it stops one. */
let accepted: string | null = null
const encoder = new TextEncoder()

function loadTerminal(): Promise<Xterm> {
  if (x) return Promise.resolve(x)
  if (!loading) {
    loading = import('./xterm').then(
      ({ createXterm }) => {
        const made = createXterm(session.get().fontSize)
        x = made
        wireTerminal(made)
        patch({ ready: true })
        placeTerminal()
        return made
      },
      (e) => {
        // A chunk that didn't load, as when the connection dropped, is asked for again the next time.
        loading = null
        throw e
      },
    )
  }
  return loading
}

function wireTerminal({ term }: Xterm) {
  host = document.createElement('div')
  host.className = 'ssh-term-host'
  // Paste and copy go through the console first: a paste of several lines asks, and copies drop the padding.
  host.addEventListener('paste', (e) => {
    e.preventDefault()
    e.stopImmediatePropagation()
    requestPaste(e.clipboardData?.getData('text/plain') ?? '')
  }, true)
  host.addEventListener('copy', (e) => {
    if (!term.hasSelection()) return
    e.preventDefault()
    e.stopImmediatePropagation()
    e.clipboardData?.setData('text/plain', trimCopy(term.getSelection()))
  }, true)

  term.onData((data) => input(data))
  term.onBinary((data) => {
    const bytes = Uint8Array.from(data, (c) => c.charCodeAt(0) & 0xff)
    if (session.get().console.phase === 'attached') socket?.send(bytes)
  })
  term.onResize(() => {
    // A window being dragged to a new size resizes the terminal many times; the shell hears the size it ends at.
    if (!quietResize) sendSizeSoon()
  })
  term.onSelectionChange(() => patch({ hasSelection: term.hasSelection() }))
  term.onWriteParsed(scheduleLine)
  term.onScroll(trackView)
  term.onWriteParsed(trackView)
  term.onCursorMove(scheduleLine)
  term.parser.registerOscHandler(133, (data) => {
    const kind = data.split(';')[0]
    if (kind === 'B') {
      promptEnd?.marker.dispose()
      const marker = term.registerMarker(0)
      promptEnd = marker ? { marker, x: term.buffer.active.cursorX } : null
      patch({ atPrompt: !!marker })
    } else if (kind === 'C' || kind === 'A') {
      if (kind === 'C' && promptEnd && !promptEnd.marker.isDisposed) {
        const buffer = term.buffer.active
        const command = startedCommand(bufferRows(buffer), { y: promptEnd.marker.line, x: promptEnd.x }, buffer.baseY + buffer.cursorY)
        if (command) addRan(command.split('\n').map((l) => l.trim()).filter(Boolean))
      }
      patch({ atPrompt: false, line: null, suggestions: [] })
    }
    return true
  })
  term.attachCustomKeyEventHandler((e) => keyHandler(e))
}

const bufferRows = (buffer: IBuffer): BufferRows => ({
  length: buffer.length,
  line: (y) => {
    const l = buffer.getLine(y)
    return l ? { text: l.translateToString(false), wrapped: l.isWrapped } : undefined
  },
})

let lineFrame = 0
/** The shell history the shown suggestions came from. */
let suggestedFor: string[] | null = null
const sameSuggestions = (a: Suggestion[], b: Suggestion[]) => a.length === b.length && a.every((x, i) => x.command === b[i].command && x.prefix === b[i].prefix && x.entry === b[i].entry && x.stopsPrint === b[i].stopsPrint)
function scheduleLine() {
  if (lineFrame) return
  lineFrame = requestAnimationFrame(() => {
    lineFrame = 0
    updateLine()
  })
}

function updateLine() {
  const s = session.get()
  if (!x || !s.atPrompt || !promptEnd || promptEnd.marker.isDisposed || x.term.buffer.active.type !== 'normal') {
    if (s.line !== null || s.suggestions.length) patch({ line: null, suggestions: [], selected: 0 })
    return
  }
  const buffer = x.term.buffer.active
  const line = commandLine(bufferRows(buffer), { y: promptEnd.marker.line, x: promptEnd.x }, { y: buffer.baseY + buffer.cursorY, x: buffer.cursorX })
  if (line !== dismissed) dismissed = null
  // The cursor moves and output parses far more often than the line changes.
  if (line === s.line && line !== null && suggestedFor === s.console.history && !(line === dismissed && s.suggestions.length)) return
  const list = line && line !== dismissed ? suggest(line, suggestionHistory(s.console.history)) : []
  suggestedFor = s.console.history
  const same = line === s.line
  const selected = same ? Math.min(s.selected, Math.max(0, list.length - 1)) : 0
  if (same && selected === s.selected && sameSuggestions(list, s.suggestions)) return
  patch({ line, suggestions: list, selected })
}

const printing = () => isActive(printer.get().status.print_stats?.state)

/**
 * The line Enter would run, read from the screen. Known only at the shell's prompt, which its marks show, and not while
 * a full-screen program has the screen.
 */
function lineAtEnter(): string | null {
  if (!x || !session.get().atPrompt || !promptEnd || promptEnd.marker.isDisposed || x.term.buffer.active.type !== 'normal') return null
  return enteredLine(bufferRows(x.term.buffer.active), { y: promptEnd.marker.line, x: promptEnd.x })
}

function input(data: string) {
  const s = session.get()
  if (s.console.phase !== 'attached') return
  let out = data
  if (s.latch.ctrl || s.latch.alt) {
    if (s.latch.ctrl && data.length === 1) {
      const c = data.toUpperCase().charCodeAt(0)
      if (c >= 64 && c <= 95) out = String.fromCharCode(c - 64)
      else if (data === ' ') out = '\0'
    }
    if (s.latch.alt) out = `\x1b${out}`
    patch({ latch: { ctrl: false, alt: false } })
  }
  // Enter during a print, printing or paused, asks first when the line, or the suggestion just accepted, stops it. A
  // cancel leaves the line at the prompt.
  if (out === '\r' && s.atPrompt && printing()) {
    const line = [accepted, lineAtEnter()].find((l) => l && stopsPrint(l))
    if (line) {
      patch({ confirmStop: line })
      return
    }
  }
  accepted = null
  sendInput(out)
}

function sendInput(data: string) {
  if (session.get().console.phase === 'attached') socket?.send(encoder.encode(data))
}

function keyHandler(e: KeyboardEvent): boolean {
  const s = session.get()
  const mac = /Mac|iPhone|iPad/.test(navigator.platform)
  const key = e.key.toLowerCase()
  const shortcut = (k: string) => e.ctrlKey && e.shiftKey && !e.altKey && !e.metaKey && key === k
  if (shortcut('c') || (mac && e.metaKey && key === 'c')) {
    if (e.type === 'keydown') {
      if (x?.term.hasSelection()) void copySelection()
      // Cmd+C copies through the browser's copy event.
      else if (!mac || !e.metaKey) return false
    }
    if (mac && e.metaKey) return true
    e.preventDefault()
    return false
  }
  if (shortcut('v')) {
    // Where the page can't read the clipboard (a printer on plain http), the browser's own paste goes through the
    // paste handler instead.
    if (!canReadClipboard()) return false
    e.preventDefault()
    if (e.type === 'keydown') void pasteFromClipboard()
    return false
  }
  if (shortcut('f')) {
    e.preventDefault()
    if (e.type === 'keydown') findRequests.set((n) => n + 1)
    return false
  }
  if (!s.line || !s.suggestions.length || e.altKey || e.ctrlKey || e.metaKey) return true
  const handled = ['Tab', 'ArrowUp', 'ArrowDown', 'Escape'].includes(e.key) || (e.key === 'ArrowRight' && !e.shiftKey && s.suggestions[s.selected]?.prefix)
  if (!handled) return true
  e.preventDefault()
  if (e.type !== 'keydown') return false
  if (e.key === 'Tab' || e.key === 'ArrowRight') acceptSuggestion(s.selected)
  else if (e.key === 'ArrowUp') patch({ selected: (s.selected - 1 + s.suggestions.length) % s.suggestions.length })
  else if (e.key === 'ArrowDown') patch({ selected: (s.selected + 1) % s.suggestions.length })
  else if (e.key === 'Escape') {
    dismissed = s.line
    patch({ suggestions: [], selected: 0 })
  }
  return false
}

/** Puts a suggestion on the command line without running it. */
export function acceptSuggestion(i: number) {
  const s = session.get()
  const choice = s.suggestions[i]
  if (!choice || s.line === null) return
  accepted = choice.command
  sendInput(acceptInput(s.line, choice))
  x?.term.focus()
}

/** Runs a command at the prompt, replacing what's typed there: the quick commands. */
export function runCommand(command: string) {
  if (!session.get().atPrompt) return
  accepted = null
  sendInput(`\x15${command}\r`)
  x?.term.focus()
}

/** The operator's answer for a command that stops a print. */
export function answerStop(run: boolean) {
  const line = session.get().confirmStop
  patch({ confirmStop: null })
  accepted = null
  if (run && line) sendInput('\r')
  x?.term.focus()
}

export const findRequests = createStore(0)

// ---- Paste and copy ----

/** Pastes text, asking first when it has more than one line. */
export function requestPaste(text: string, run = false) {
  if (!x || !text) return
  const lines = pasteLines(text)
  if (lines.length > 1) return patch({ pasteAsk: { lines, flagged: flaggedLines(lines), bracketed: x.term.modes.bracketedPasteMode } })
  const line = lines[0] ?? ''
  x.term.paste(line)
  // Paste and run asks first, as Enter does, when the line stops a print that's printing or paused.
  if (run && session.get().atPrompt && printing() && stopsPrint(line)) patch({ confirmStop: line })
  else if (run) sendInput('\r')
  x.term.focus()
}

/** The answer to the paste question: paste and run, paste without running, or cancel. */
export function answerPaste(choice: 'run' | 'insert' | 'cancel') {
  const ask = session.get().pasteAsk
  patch({ pasteAsk: null })
  if (!ask || !x || choice === 'cancel') return x?.term.focus()
  const text = ask.lines.join('\n')
  x.term.paste(text)
  // In bracketed paste the shell holds the lines until Enter; without it each line already ran.
  if (choice === 'run' && x.term.modes.bracketedPasteMode) sendInput('\r')
  x.term.focus()
}

export const canReadClipboard = () => typeof navigator !== 'undefined' && !!navigator.clipboard?.readText && window.isSecureContext

/** Paste from the clipboard, or ask for the text where the browser can't read it, as on a printer served over plain http. */
export async function pasteFromClipboard(run = false) {
  try {
    if (canReadClipboard()) return requestPaste(await navigator.clipboard.readText(), run)
  } catch {
    // The browser refused to read it, so ask for the text as well.
  }
  pasteInputRequests.set({ run })
}

/** A request to show the box the operator pastes into, where the clipboard can't be read. */
export const pasteInputRequests = createStore<{ run: boolean } | null>(null)

export async function copySelection(): Promise<boolean> {
  if (!x?.term.hasSelection()) return false
  try {
    await copyText(trimCopy(x.term.getSelection()))
    return true
  } catch {
    return false
  }
}

export function selectAll() {
  x?.term.selectAll()
}

export function clearTerminal() {
  x?.term.clear()
  x?.term.focus()
}

export function focusTerminal() {
  x?.term.focus()
}

export function search(text: string, previous = false) {
  if (!x || !text) return false
  const opts = { incremental: !previous, decorations: { matchOverviewRuler: '#f2b05a', activeMatchColorOverviewRuler: '#f2b05a', matchBackground: '#f2b05a55', activeMatchBackground: '#f2b05a' } }
  return previous ? x.search.findPrevious(text, opts) : x.search.findNext(text, opts)
}

export function clearSearch() {
  x?.search.clearDecorations()
}

export function setFontSize(size: number) {
  const next = Math.min(FONT_MAX, Math.max(FONT_MIN, Math.round(size)))
  write(FONT_KEY, String(next))
  patch({ fontSize: next })
  if (x) {
    x.term.options.fontSize = next
    fit()
  }
}

export function applyTheme() {
  if (!x) return
  void import('./xterm').then(({ themeFromCss }) => x && (x.term.options.theme = themeFromCss()))
}

export function setLatch(which: 'ctrl' | 'alt') {
  const l = session.get().latch
  patch({ latch: { ...l, [which]: !l[which] } })
  x?.term.focus()
}

/** A key a phone keyboard lacks, from the console's key row. */
export function sendKey(seq: string) {
  sendInput(seq)
  x?.term.focus()
}

// ---- The window's slot ----

let slot: HTMLElement | null = null

/** The window has a place to show the terminal. */
export function attachSlot(el: HTMLElement) {
  slot = el
  placeTerminal()
}

export function detachSlot(el: HTMLElement) {
  if (slot === el) slot = null
  placeTerminal()
}

function placeTerminal() {
  const el = slot
  if (session.get().shown !== !!el) patch({ shown: !!el })
  if (el) unpark()
  if (!x || !host) return
  if (el && host.parentElement !== el) el.appendChild(host)
  if (!el && host.parentElement) host.remove()
  if (el && !opened) {
    x.term.open(host)
    opened = true
  }
  if (el) {
    const line = view.bottom ? null : view.line
    moving = true
    // xterm.js pauses its renderer while the element is out of the page, and a resize while paused can leave the
    // renderer and the scroll area at the old size. Once it shows again, a real resize sets both, and the view is put
    // back where it was.
    requestAnimationFrame(() =>
      requestAnimationFrame(() =>
        setTimeout(() => {
          if (!x || !host?.isConnected) return void (moving = false)
          const term = x.term
          quietResize = true
          term.resize(term.cols, Math.max(2, term.rows - 1))
          fit()
          quietResize = false
          sendSize()
          resyncScroll(line)
          moving = false
        }, 30),
      ),
    )
  }
}

/** Where the operator left the view, kept while the terminal is shown, since moving its element loses it. */
const view = { bottom: true, line: 0 }
let moving = false
function trackView() {
  if (!x || moving || !host?.isConnected) return
  const { viewportY, baseY } = x.term.buffer.active
  view.bottom = viewportY >= baseY
  view.line = viewportY
}

/** A moved element loses its scroll position, so the view is set again: at the bottom if it was there before the move. */
function resyncScroll(line: number | null) {
  if (!x) return
  const term = x.term
  if (line === null) {
    term.scrollLines(-1)
    term.scrollToBottom()
  } else term.scrollToLine(line)
  term.refresh(0, term.rows - 1)
}

export function fit() {
  if (!x || !host?.isConnected || !host.clientWidth || !host.clientHeight) return
  try {
    x.fit.fit()
  } catch {
    // A slot being laid out can have no size yet; the next resize fits it.
  }
}

/** The pop-out window. */
export function setPopped(open: boolean) {
  if (open) start()
  patch({ popped: open, geometry: { ...session.get().geometry, minimized: false } })
  launcher.set((l) => ({ ...l, loaded: true, popped: open }))
}

/** Moves or sizes the window; `save` false skips storing it, for the moves of a drag that stores where it ends. */
export function setGeometry(g: Partial<WindowGeometry>, save = true) {
  const next = { ...session.get().geometry, ...g }
  if (save) write(WINDOW_KEY, JSON.stringify({ ...next, minimized: false }))
  patch({ geometry: next })
}

// ---- The socket ----

let socket: WebSocket | null = null
let started = false
let retry = 0
let timer: ReturnType<typeof setTimeout> | undefined
/** When the service last sent anything. */
let lastAnswer = 0
/** Retrying waits for the console to show, or the page to, before connecting again. */
let parked = false
const retryNow = () => {
  const s = session.get()
  return shouldRetry({ phase: s.console.phase, shown: s.shown, hidden: pageHidden(), key: s.console.key, sinceAnswer: Date.now() - lastAnswer })
}

/** Tries again after a dropped or refused connection, or waits for the console or the page to show. */
function retryLater() {
  if (!retryNow()) return void (parked = true)
  timer = setTimeout(connect, RETRY_DELAYS[Math.min(retry, RETRY_DELAYS.length - 1)])
}

/** The console or the page shows again: connect if retrying was waiting for it. */
function unpark() {
  if (!parked || socket || !retryNow()) return
  parked = false
  void connect()
}
onPageShown(unpark)

/** The console is shown: load the terminal and connect, once. */
export function start() {
  if (started) return
  started = true
  void connect()
}

/** A resize the shell doesn't hear about, while the terminal moves into the window. */
let quietResize = false
let sentSize = ''
let sizeTimer: ReturnType<typeof setTimeout> | undefined
function sendSizeSoon() {
  clearTimeout(sizeTimer)
  sizeTimer = setTimeout(sendSize, 120)
}
function sendSize() {
  clearTimeout(sizeTimer)
  if (!x) return
  const size = `${x.term.cols}x${x.term.rows}`
  if (size === sentSize || session.get().console.phase !== 'attached') return
  sentSize = size
  sendJson({ type: 'resize', cols: x.term.cols, rows: x.term.rows })
}

function sendJson(m: ClientMessage) {
  if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(m))
}

async function connect() {
  clearTimeout(timer)
  parked = false
  if (socket) return
  let term: Xterm['term']
  try {
    ;({ term } = await loadTerminal())
  } catch {
    // xterm.js didn't load. The console says it's unavailable, and its Retry loads it again.
    setConsole({ ...session.get().console, phase: 'unavailable' })
    return
  }
  const url = await serviceSocketUrl('/vo-ssh-console/ws')
  if (socket) return
  const ws = new WebSocket(url)
  ws.binaryType = 'arraybuffer'
  socket = ws
  let answered = false
  ws.onopen = () => {
    if (ws !== socket) return
    const { state, send } = onOpen(session.get().console, { cols: term.cols, rows: term.rows })
    setConsole(state)
    if (send) sendJson(send)
  }
  ws.onmessage = (ev) => {
    if (ws !== socket) return
    answered = true
    lastAnswer = Date.now()
    retry = 0
    if (typeof ev.data !== 'string') {
      x?.term.write(new Uint8Array(ev.data as ArrayBuffer))
      return
    }
    const m = parseMessage(ev.data)
    if (!m) return
    const before = session.get().console
    const next = onMessage(before, m)
    if (m.type === 'attached' && (before.phase !== 'attached' || before.key !== m.session)) {
      // The recent output follows; start from a clean screen so a replay doesn't add to what's shown.
      x?.term.reset()
      promptEnd = null
      patch({ atPrompt: false, line: null, suggestions: [] })
      requestAnimationFrame(() => {
        fit()
        sentSize = ''
        sendSize()
        x?.term.focus()
      })
    }
    setConsole(next)
    if (autoSignIn(next)) signIn(null)
    if (m.type === 'elsewhere' || m.type === 'ended') close()
  }
  ws.onclose = () => {
    if (ws !== socket) return
    socket = null
    const phase = session.get().console.phase
    if (phase === 'elsewhere' || phase === 'ended') return
    retry++
    if (!answered && retry >= UNAVAILABLE_AFTER) setConsole({ ...session.get().console, phase: 'unavailable' })
    else if (phase !== 'unavailable') setConsole({ ...session.get().console, phase: 'connecting' })
    retryLater()
  }
}

function close() {
  const ws = socket
  socket = null
  if (ws) {
    ws.onclose = null
    ws.onmessage = null
    ws.close()
  }
}

/** Signs in with `password`, or with QIDI's default for null, which the service checks is still the password. */
export function signIn(password: string | null) {
  const s = session.get().console
  if (!x || password === '') return
  setConsole({ ...s, pending: true, notice: s.notice === 'session_ended' ? null : s.notice })
  const size = { cols: x.term.cols, rows: x.term.rows, ...(s.phase === 'locked' && s.key ? { session: s.key } : {}) }
  sendJson(password === null ? { type: 'sign_in', default: true, ...size } : { type: 'sign_in', password, ...size })
}

/** Disconnect: ends the shell, and connects again for the next sign-in. */
export function disconnect() {
  sendJson({ type: 'end' })
  close()
  setConsole({ ...initialState(null), phase: 'connecting' })
  x?.term.reset()
  promptEnd = null
  patch({ atPrompt: false, line: null, suggestions: [] })
  void connect()
}

/** Connect again: after another page took the shell, after it ended, or when the service didn't answer. */
export function reconnect() {
  close()
  retry = 0
  const key = session.get().console.key
  setConsole({ ...initialState(key), phase: 'connecting' })
  void connect()
}

// ---- Where the cursor is, for the suggestions over the terminal ----

export type CursorGeometry = { left: number; top: number; cw: number; ch: number; lineLeft: number; width: number; height: number }

/** The cursor's cell and the command line's start, in pixels within the window's slot; null while scrolled back. */
export function cursorGeometry(): CursorGeometry | null {
  if (!x || !host?.isConnected) return null
  const screen = host.querySelector<HTMLElement>('.xterm-screen')
  const slot = host.parentElement
  if (!screen || !slot) return null
  const buffer = x.term.buffer.active
  if (buffer.viewportY !== buffer.baseY) return null
  const cw = screen.clientWidth / x.term.cols
  const ch = screen.clientHeight / x.term.rows
  if (!cw || !ch) return null
  const sr = screen.getBoundingClientRect()
  const pr = slot.getBoundingClientRect()
  const ox = sr.left - pr.left
  const oy = sr.top - pr.top
  const markRow = promptEnd && !promptEnd.marker.isDisposed ? promptEnd.marker.line : -1
  const cursorRow = buffer.baseY + buffer.cursorY
  return {
    left: ox + buffer.cursorX * cw,
    top: oy + buffer.cursorY * ch,
    cw,
    ch,
    lineLeft: ox + (markRow === cursorRow && promptEnd ? promptEnd.x : 0) * cw,
    width: pr.width,
    height: pr.height,
  }
}

/** Arrow keys from the phone key row, in the form the running program asked for. */
export function arrow(dir: 'A' | 'B' | 'C' | 'D') {
  sendKey(x?.term.modes.applicationCursorKeysMode ? `\x1bO${dir}` : `\x1b[${dir}`)
}
