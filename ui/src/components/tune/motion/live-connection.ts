// The live accelerometer's WebSocket to vo-status, open only while Motion is shown in a visible page and the stream
// can run. vo-status holds the accelerometer's lease, and checks Klipper every 2 seconds, only while a viewer is
// connected, so closing it here is what stops the stream and that work. It closes 5 seconds after the page is hidden
// (at once during a hold, which ends with its viewer), so a quick look at another tab doesn't restart the
// accelerometer. It stays closed while a print runs, as vo-status streams nothing then, and once vo-status pauses an
// unattended stream, until Resume opens it again.
import { decodeFrame, parseTextFrame, resumeMessage, type LiveState, type SpectrumFrame, type TextFrame, type TracesFrame } from './live-protocol'

/** The connection as Motion shows it: vo-status's own state once it says, else where the socket is. */
export type ConnectionState = LiveState | 'connecting' | 'offline' | 'hidden'

export type SocketLike = {
  binaryType: string
  readyState: number
  onopen: ((ev: unknown) => void) | null
  onmessage: ((ev: { data: unknown }) => void) | null
  onclose: ((ev: unknown) => void) | null
  onerror: ((ev: unknown) => void) | null
  send(data: string): void
  close(): void
}

export type LiveEnv = {
  /** A Moonraker one-shot token, or '' when none is needed or Moonraker can't give one. */
  token(): Promise<string>
  url(token: string): string
  socket(url: string): SocketLike
  doc: { readonly hidden: boolean; addEventListener(type: 'visibilitychange', fn: () => void): void; removeEventListener(type: 'visibilitychange', fn: () => void): void }
  setTimeout(fn: () => void, ms: number): unknown
  clearTimeout(id: unknown): void
}

export type LiveHandlers = {
  frame(frame: SpectrumFrame | TracesFrame): void
  text(frame: TextFrame): void
  state(state: ConnectionState, reason: string | null): void
}

/** Reconnect delays: a minute of tries, then every 30 seconds (a printer without the service, or a fifth viewer turned away). */
export const RETRY_DELAYS = [1000, 2000, 5000, 10000, 10000, 10000, 10000, 10000, 30000]
/** How long a hidden page keeps the socket open. */
export const HIDE_GRACE_MS = 5000
const OPEN = 1

export class LiveConnection {
  private ws: SocketLike | null = null
  private running = false
  private connecting = false
  private retry = 0
  private timer: unknown = null
  private hideTimer: unknown = null
  /** Why the socket stays closed with the page shown: a print, from the printer's own status. */
  private blocked: { state: ConnectionState; reason: string | null } | null = null
  /** vo-status paused the stream; it stays closed until resume(). */
  private parked = false
  /** Why vo-status paused it, shown again when a print that came meanwhile ends. */
  private parkedReason: string | null = null
  private resumeOnOpen = false
  /** Closes at once when the page is hidden, as during a hold; else after HIDE_GRACE_MS. */
  hideAtOnce = false

  constructor(
    private env: LiveEnv,
    private on: LiveHandlers,
  ) {}

  /** Motion is shown: connect now if the page is visible, and whenever it becomes visible. */
  start() {
    if (this.running) return
    this.running = true
    this.env.doc.addEventListener('visibilitychange', this.onVisibility)
    if (this.blocked) this.on.state(this.blocked.state, this.blocked.reason)
    else if (this.env.doc.hidden) this.on.state('hidden', null)
    else void this.connect()
  }

  /** Motion is left: close the socket and stop reconnecting. */
  stop() {
    if (!this.running) return
    this.running = false
    this.env.doc.removeEventListener('visibilitychange', this.onVisibility)
    this.clearHideTimer()
    this.disconnect()
  }

  /**
   * Keeps the socket closed, showing `state`, while set (a print printing or paused, which vo-status would only
   * answer with "printing"); opens it again when cleared.
   */
  block(blocked: { state: ConnectionState; reason: string | null } | null) {
    const was = this.blocked
    this.blocked = blocked
    if (blocked) {
      if (was?.state === blocked.state && was.reason === blocked.reason) return
      this.disconnect()
      this.on.state(blocked.state, blocked.reason)
    } else if (was && this.running) {
      this.retry = 0
      // Paused before the print: it stays paused until Resume
      if (this.parked) this.on.state('idle', this.parkedReason)
      else if (this.env.doc.hidden) this.on.state('hidden', null)
      else void this.connect()
    }
  }

  /** Resumes a paused stream: opens the socket again if it was closed for the pause, and asks vo-status to resume. */
  resume(): boolean {
    if (this.parked) {
      this.parked = false
      this.resumeOnOpen = true
      this.retry = 0
      void this.connect()
      return true
    }
    return this.send(resumeMessage())
  }

  get open() {
    return this.ws?.readyState === OPEN
  }

  /** Sends a command; false when the socket isn't open. */
  send(message: string): boolean {
    if (!this.ws || this.ws.readyState !== OPEN) return false
    this.ws.send(message)
    return true
  }

  private onVisibility = () => {
    if (!this.running) return
    if (this.env.doc.hidden) {
      if (this.hideTimer != null) return
      if (this.hideAtOnce) this.hide()
      else
        this.hideTimer = this.env.setTimeout(() => {
          this.hideTimer = null
          this.hide()
        }, HIDE_GRACE_MS)
    } else {
      this.clearHideTimer()
      if (this.ws || this.connecting || this.parked || this.blocked) return
      this.retry = 0
      void this.connect()
    }
  }

  private hide() {
    if (!this.running || !this.env.doc.hidden) return
    const was = !!this.ws || this.connecting || this.timer != null
    this.disconnect()
    if (was) this.on.state('hidden', null)
  }

  private clearHideTimer() {
    if (this.hideTimer != null) this.env.clearTimeout(this.hideTimer)
    this.hideTimer = null
  }

  private disconnect() {
    if (this.timer != null) this.env.clearTimeout(this.timer)
    this.timer = null
    const ws = this.ws
    this.ws = null
    if (ws) {
      ws.onopen = ws.onmessage = ws.onclose = ws.onerror = null
      ws.close()
    }
  }

  private get closedOnPurpose() {
    return !this.running || this.env.doc.hidden || this.parked || !!this.blocked
  }

  private async connect() {
    if (this.closedOnPurpose || this.ws || this.connecting) return
    if (this.timer != null) this.env.clearTimeout(this.timer)
    this.timer = null
    this.connecting = true
    this.on.state('connecting', null)
    let token = ''
    try {
      token = await this.env.token()
    } catch {
      token = ''
    }
    this.connecting = false
    if (this.closedOnPurpose || this.ws) return
    const ws = this.env.socket(this.env.url(token))
    ws.binaryType = 'arraybuffer'
    ws.onopen = () => {
      if (ws !== this.ws || !this.resumeOnOpen) return
      this.resumeOnOpen = false
      ws.send(resumeMessage())
    }
    ws.onmessage = (ev) => {
      if (ws !== this.ws) return
      this.retry = 0
      const data = ev.data
      if (typeof data === 'string') {
        const frame = parseTextFrame(data)
        if (!frame) return
        if (frame.type === 'state') this.on.state(frame.state, frame.reason)
        this.on.text(frame)
        // A paused stream needs nothing from vo-status until the operator resumes it.
        if (frame.type === 'state' && frame.state === 'idle' && ws === this.ws) {
          this.parked = true
          this.parkedReason = frame.reason
          this.disconnect()
        }
      } else if (data instanceof ArrayBuffer || ArrayBuffer.isView(data)) {
        // A frame this UI can't read is dropped; the next one replaces it.
        const frame = decodeFrame(data)
        if (frame) this.on.frame(frame)
      }
    }
    ws.onclose = () => {
      if (ws !== this.ws) return
      this.ws = null
      if (this.closedOnPurpose) return
      this.on.state('offline', null)
      const delay = RETRY_DELAYS[Math.min(this.retry, RETRY_DELAYS.length - 1)]
      this.retry++
      this.timer = this.env.setTimeout(() => {
        this.timer = null
        void this.connect()
      }, delay)
    }
    ws.onerror = () => {}
    this.ws = ws
  }
}
