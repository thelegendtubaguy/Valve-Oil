// Motion's one requestAnimationFrame: the scope's canvases and the level meters each add a callback. It runs only
// while something on screen still changes. A callback returns true while it needs another frame (a spectrum still
// easing, traces still scrolling), and anything that changes the drawing (a new frame, an option, the pointer, a
// resize) wakes it. With nothing left to change, as when the stream is paused or a print runs, it stops until woken.
// Browsers don't run it while the page is hidden, so nothing draws then either.

export type FrameCallback = (now: number, dt: number) => boolean | void

type Raf = { request(fn: (now: number) => void): number; cancel(id: number): void }

const browserRaf: Raf = {
  request: (fn) => requestAnimationFrame(fn),
  cancel: (id) => cancelAnimationFrame(id),
}

export class FrameLoop {
  private callbacks = new Set<FrameCallback>()
  private id = 0
  private last = 0
  private running = false
  /** Frames drawn, for tests and measurement. */
  frames = 0

  constructor(private raf: Raf = browserRaf) {}

  add(fn: FrameCallback) {
    this.callbacks.add(fn)
    this.wake()
    return () => void this.callbacks.delete(fn)
  }

  start() {
    this.running = true
    this.wake()
  }

  /** Something changed: draw it on the next frame. */
  wake() {
    if (!this.running || this.id) return
    this.id = this.raf.request(this.tick)
  }

  private tick = (now: number) => {
    this.id = 0
    const dt = this.last ? Math.min(0.25, (now - this.last) / 1000) : 1 / 60
    this.frames++
    let more = false
    for (const fn of this.callbacks) if (fn(now, dt)) more = true
    // A callback may have woken the loop already.
    if (more && this.running && !this.id) this.id = this.raf.request(this.tick)
    this.last = this.id ? now : 0
  }

  stop() {
    this.running = false
    if (this.id) this.raf.cancel(this.id)
    this.id = 0
    this.last = 0
  }
}
