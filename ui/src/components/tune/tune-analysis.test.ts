// Shake&Tune and phase correction drawing helpers that must draw what they did before, and the result reads they keep.
import { describe, expect, it, vi } from 'vitest'
import { needsResult, summary } from './motion/rail-summary'
import type { ShakeTuneResult } from './shaketune'

// The chart modules reach the printer's connection, which reads the page's address when it loads.
vi.stubGlobal('location', new URL('http://printer.local/valve-oil/'))
const { heatColor, heatInto, minMaxPoints } = await import('./ShakeTuneCharts')
const { PathCache } = await import('./motion/results')
const { seqColor, divColor } = await import('./PhaseCharts')

// heatColor as it was before it wrote into a buffer.
const STOPS: [number, number, number][] = [
  [0, 0, 4],
  [40, 11, 84],
  [101, 21, 110],
  [159, 42, 99],
  [212, 72, 66],
  [245, 125, 21],
  [250, 193, 39],
  [252, 255, 164],
]
function heatBefore(f: number): [number, number, number] {
  const v = Math.min(1, Math.max(0, Number.isFinite(f) ? f : 0)) * (STOPS.length - 1)
  const i = Math.min(STOPS.length - 2, Math.floor(v))
  const k = v - i
  const a = STOPS[i]
  const b = STOPS[i + 1]
  return [Math.round(a[0] + (b[0] - a[0]) * k), Math.round(a[1] + (b[1] - a[1]) * k), Math.round(a[2] + (b[2] - a[2]) * k)]
}

// The phase ramps as they were before their stops were parsed once.
const hex = (h: string) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16))
function rampBefore(stops: string[], f: number) {
  const s = stops.map(hex)
  const v = Math.min(1, Math.max(0, Number.isFinite(f) ? f : 0)) * (s.length - 1)
  const i = Math.min(s.length - 2, Math.floor(v))
  const [r, g, b] = s[i].map((x, j) => Math.round(x + (s[i + 1][j] - x) * (v - i)))
  return `rgb(${r} ${g} ${b})`
}
const SEQ_DARK = ['#1c2533', '#1f4778', '#2f6fc0', '#5a9eef', '#c4e0ff']
const DIV_LIGHT = ['#1d5fae', '#2a78d6', '#a7c6ec', '#e4e6ea', '#f0b0ac', '#e34948', '#a8282b']

describe('heat map colours', () => {
  it('fills an image with the same pixels as before', () => {
    const img = new Uint8ClampedArray(4)
    const values = [NaN, -1, 0, 1, 2, Infinity, -Infinity]
    for (let i = 0; i <= 200_000; i++) values.push(i / 200_000)
    // One assertion for all of them: an expect per value takes seconds on a slow machine
    const wrong: unknown[] = []
    for (const f of values) {
      heatInto(img, 0, f)
      const [r, g, b] = heatBefore(f)
      const c = heatColor(f)
      if (img[0] !== r || img[1] !== g || img[2] !== b || c[0] !== r || c[1] !== g || c[2] !== b) wrong.push({ f, want: [r, g, b], filled: [img[0], img[1], img[2]], color: c })
    }
    expect(wrong.slice(0, 5)).toEqual([])
  })

  it('keeps the phase ramps as they were', () => {
    for (let i = -10; i <= 1010; i++) {
      const f = i / 1000
      expect(seqColor('dark', f)).toBe(rampBefore(SEQ_DARK, f))
      const dB = (f - 0.5) * 30
      expect(divColor('light', dB)).toBe(rampBefore(DIV_LIGHT, 0.5 + Math.max(-1, Math.min(1, dB / 10)) / 2))
    }
  })
})

describe('min/max points', () => {
  it('keeps every column’s lowest and highest point, the ends, in order', () => {
    let seed = 7
    const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647)
    for (const [n, cols] of [
      [1000, 150],
      [1000, 250],
      [300, 600],
      [5, 3],
    ]) {
      const y = Array.from({ length: n }, (_, i) => (i % 97 === 13 ? NaN : Math.sin(i / 9) * 500 + (rnd() - 0.5) * 400))
      const px = (i: number) => (i / (n - 1)) * cols
      const kept = minMaxPoints(n, px, (i) => y[i])
      for (let k = 1; k < kept.length; k++) expect(kept[k]).toBeGreaterThan(kept[k - 1])
      const finite = y.map((_, i) => i).filter((i) => Number.isFinite(y[i]))
      expect(kept[0]).toBe(finite[0])
      expect(kept[kept.length - 1]).toBe(finite[finite.length - 1])
      const byCol = new Map<number, number[]>()
      for (const i of finite) {
        const c = Math.floor(px(i))
        byCol.set(c, [...(byCol.get(c) ?? []), i])
      }
      for (const idx of byCol.values()) {
        const ys = idx.map((i) => y[i])
        const keptYs = kept.filter((i) => idx.includes(i)).map((i) => y[i])
        expect(Math.min(...keptYs)).toBe(Math.min(...ys))
        expect(Math.max(...keptYs)).toBe(Math.max(...ys))
      }
      expect(kept.length).toBeLessThanOrEqual(Math.min(finite.length, 2 * (cols + 1) + 2))
    }
  })

  it('skips points that aren’t finite', () => {
    expect(minMaxPoints(4, (i) => i, (i) => [NaN, 1, NaN, 2][i])).toEqual([1, 3])
    expect(minMaxPoints(3, (i) => i, () => NaN)).toEqual([])
  })
})

describe('path cache', () => {
  const reader = () => {
    const reads: string[] = []
    const cache = new PathCache<string>(async (p) => {
      reads.push(p)
      if (p.includes('bad')) throw new Error('no')
      return p.toUpperCase()
    }, 3)
    return { reads, cache }
  }

  it('reads a path once while it is kept', async () => {
    const { reads, cache } = reader()
    expect(await cache.get('a/1')).toBe('A/1')
    expect(await cache.get('a/1')).toBe('A/1')
    expect(reads).toEqual(['a/1'])
  })

  it('drops the least recently used beyond its size', async () => {
    const { reads, cache } = reader()
    await cache.get('a/1')
    await cache.get('a/2')
    await cache.get('a/3')
    await cache.get('a/1') // a/1 is now the most recent
    await cache.get('a/4') // drops a/2
    expect(cache.has('a/2')).toBe(false)
    expect(cache.has('a/1')).toBe(true)
    await cache.get('a/2')
    expect(reads).toEqual(['a/1', 'a/2', 'a/3', 'a/4', 'a/2'])
  })

  it('forgets a failed read, a deleted file, and files that left their folder', async () => {
    const { reads, cache } = reader()
    await expect(cache.get('a/bad')).rejects.toThrow()
    await Promise.resolve()
    expect(cache.has('a/bad')).toBe(false)
    await cache.get('a/1')
    cache.delete('a/1')
    expect(cache.has('a/1')).toBe(false)
    await cache.get('a/2')
    await cache.get('b/1')
    cache.keepOnly('a', new Set(['a/3']))
    expect(cache.has('a/2')).toBe(false)
    expect(cache.has('b/1')).toBe(true)
    expect(reads).toEqual(['a/bad', 'a/1', 'a/2', 'b/1'])
  })
})

describe('tool rail', () => {
  const saved = { shaper_type_x: 'mzv', shaper_freq_x: 41.6 }
  const result = { tool: 'input_shaper', data: { axis: 'x', performance: { name: 'zv', freq: 50 }, lowVibration: null } } as unknown as ShakeTuneResult

  it('doesn’t read the input shaper’s result while a shaper is saved, and shows the same', () => {
    expect(needsResult('input_shaper', saved)).toBe(false)
    expect(summary('input_shaper', null, saved)).toBe(summary('input_shaper', result, saved))
    expect(needsResult('input_shaper', {})).toBe(true)
    expect(needsResult('input_shaper', undefined)).toBe(true)
    expect(needsResult('belts', saved)).toBe(true)
  })
})
