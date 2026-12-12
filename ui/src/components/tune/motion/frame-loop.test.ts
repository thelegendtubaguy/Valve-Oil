// Motion draws only while something changes: the frame loop sleeps once every callback has settled, the live data
// wakes it, and the spectrum, its axis range and the traces say when they've settled.
import { describe, expect, it } from 'vitest'
import { FrameLoop } from './frame-loop'
import { LiveData, WATERFALL_ROWS } from './live-data'
import { median, PowerRange } from './scales'
import { samePeaks, type SpectrumFrame } from './live-protocol'

function fakeRaf() {
  let queued: ((now: number) => void) | null = null
  let now = 0
  let requests = 0
  return {
    raf: {
      request: (fn: (now: number) => void) => {
        if (queued) throw new Error('two frames requested at once')
        queued = fn
        requests++
        return requests
      },
      cancel: () => void (queued = null),
    },
    /** Runs the queued frame, if any; false when the loop is asleep. */
    frame(ms = 16) {
      const fn = queued
      if (!fn) return false
      queued = null
      now += ms
      fn(now)
      return true
    },
    get requests() {
      return requests
    },
  }
}

const spectrum = (levels: number[], seq = 0): SpectrumFrame => {
  const plane = () => Uint16Array.from(levels)
  return { type: 'spectrum', freq: null, binWidth: 1, sampleRate: 1600, readErrors: 0, overflows: 0, dropped: 0, seq, x: plane(), y: plane(), z: plane(), sum: plane(), phase: '' }
}

describe('frame loop', () => {
  it('runs while a callback is busy, then sleeps until woken', () => {
    const r = fakeRaf()
    const loop = new FrameLoop(r.raf)
    let busyFor = 3
    let calls = 0
    loop.add(() => {
      calls++
      return busyFor-- > 0
    })
    loop.start()
    while (r.frame()) {
      /* frames */
    }
    expect(calls).toBe(4)
    expect(r.frame()).toBe(false)
    loop.wake()
    loop.wake()
    expect(r.frame()).toBe(true)
    expect(r.frame()).toBe(false)
    expect(calls).toBe(5)
  })

  it('starts each wake with a short step, not the time asleep', () => {
    const r = fakeRaf()
    const loop = new FrameLoop(r.raf)
    const dts: number[] = []
    loop.add((_, dt) => void dts.push(dt))
    loop.start()
    r.frame()
    loop.wake()
    r.frame(5000)
    expect(dts).toEqual([1 / 60, 1 / 60])
  })

  it('draws nothing after stop, even when woken', () => {
    const r = fakeRaf()
    const loop = new FrameLoop(r.raf)
    loop.add(() => true)
    loop.start()
    r.frame()
    loop.stop()
    loop.wake()
    expect(r.frame()).toBe(false)
  })

  it('sleeps through a stream that stopped: a spectrum settles in well under a second', () => {
    const r = fakeRaf()
    const loop = new FrameLoop(r.raf)
    const d = new LiveData()
    const range = new PowerRange()
    d.onChange = () => loop.wake()
    loop.add((now, dt) => {
      const easing = d.tick(now, dt)
      const moving = range.update(median(d.shown.sum), Math.max(...d.shown.sum), dt)
      return easing || moving
    })
    loop.start()
    d.pushSpectrum(spectrum([12000, 13000, 14000, 13000]))
    r.frame()
    d.pushSpectrum(spectrum([14000, 15000, 12000, 13000], 1))
    let frames = 0
    while (r.frame()) frames++
    // About 60 frames of easing and the axis top falling back, then nothing at all.
    expect(frames).toBeLessThan(120)
    expect([...d.shown.sum]).toEqual([4, 5, 2, 3])
    const before = r.requests
    for (let i = 0; i < 100; i++) r.frame()
    expect(r.requests).toBe(before)
  })
})

describe('live data on demand', () => {
  it('wakes the drawing for anything it shows', () => {
    const d = new LiveData()
    let woken = 0
    d.onChange = () => woken++
    d.pushSpectrum(spectrum([12000, 13000]))
    d.pushTraces({ type: 'traces', rate: 400, time: 0, x: new Int16Array(40), y: new Int16Array(40), z: new Int16Array(40) }, 0)
    d.resetHold()
    d.clearResponse()
    d.quiet()
    d.reset()
    expect(woken).toBe(6)
  })

  it('snaps to the frame once the easing is too small to see, and reports it settled', () => {
    const d = new LiveData()
    d.pushSpectrum(spectrum([12000, 13000]))
    d.pushSpectrum(spectrum([14000, 13000]))
    let t = 0
    let frames = 0
    while (d.tick((t += 16), 1 / 60)) frames++
    expect(frames).toBeGreaterThan(5)
    expect([...d.shown.sum]).toEqual([4, 3])
    expect(d.tick((t += 16), 1 / 60)).toBe(false)
  })

  it('eases only the bins the drawing reads, and starts others at the frame', () => {
    const d = new LiveData()
    d.pushSpectrum(spectrum([12000, 12000, 12000, 12000]))
    d.pushSpectrum(spectrum([14000, 14000, 14000, 14000]))
    d.tick(16, 1 / 60, 2)
    expect(d.shown.sum[0]).toBeGreaterThan(2)
    expect(d.shown.sum[0]).toBeLessThan(4)
    expect(d.shown.sum[3]).toBe(2)
    d.tick(32, 1 / 60, 4)
    expect(d.shown.sum[3]).toBe(4)
  })

  it("keeps copies of the waterfall's rows, not the messages they came in", () => {
    const d = new LiveData()
    const buffers = new Set<ArrayBufferLike>()
    for (let i = 0; i < WATERFALL_ROWS * 2; i++) {
      const f = spectrum([12000 + i, 13000], i)
      buffers.add(f.sum.buffer)
      d.pushSpectrum(f)
    }
    expect(WATERFALL_ROWS).toBe(100)
    const rows = d.rows.filter((r): r is Uint16Array => !!r)
    expect(rows).toHaveLength(WATERFALL_ROWS)
    expect(rows.some((r) => buffers.has(r.buffer))).toBe(false)
    // The newest row holds the newest frame's levels.
    expect(d.rows[(d.rowCount - 1) % WATERFALL_ROWS]![0]).toBe(12000 + WATERFALL_ROWS * 2 - 1)
  })
})

describe('power range settling', () => {
  it('stays still once the floor and peak hold', () => {
    const r = new PowerRange()
    let frames = 0
    while (r.update(2, 5, 1 / 60)) frames++
    const { lo, hi } = r
    expect(frames).toBeLessThan(200)
    for (let i = 0; i < 2000; i++) r.update(2, 5, 1 / 60)
    expect([r.lo, r.hi]).toEqual([lo, hi])
  })

  it('keeps going while the easing floor will still move the bottom decade', () => {
    const r = new PowerRange()
    r.update(2, 6, 1 / 60)
    // The floor drops by two decades: the bottom follows as the floor eases down, over seconds.
    let frames = 0
    while (r.update(0, 6, 1 / 60)) frames++
    expect(r.lo).toBe(Math.floor(0 - 0.5))
    expect(frames).toBeGreaterThan(30)
  })
})

describe('median', () => {
  it('matches a plain sort for any stretch', () => {
    const values = Float32Array.from({ length: 600 }, (_, i) => Math.sin(i * 1.7) * 5 + (i % 7))
    for (const [from, to] of [
      [0, 600],
      [5, 257],
      [100, 101],
      [300, 600],
    ]) {
      const plain = [...values.subarray(from, to)].sort((a, b) => a - b)
      expect(median(values, from, to)).toBe(plain[plain.length >> 1])
    }
  })
})

describe('peaks', () => {
  it('tells a repeat of the same peaks from new ones', () => {
    const a = [{ axis: 'x' as const, freq: 42.1, zeta: 0.05, power: 100 }]
    expect(samePeaks(a, [{ ...a[0] }])).toBe(true)
    expect(samePeaks(a, [{ ...a[0], freq: 42.2 }])).toBe(false)
    expect(samePeaks(a, [])).toBe(false)
  })
})
