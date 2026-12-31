// @vitest-environment happy-dom
import { createElement } from 'react'
import { expect, it } from 'vitest'
import { render } from '../test/dom'
import { filamentAngle, Spool } from './Spool'

const draw = (left?: number | null, color = '#2f6bff') => {
  const { container, unmount } = render(createElement(Spool, { slot: { label: '1A', present: true, colors: [color], gradient: false, reading: false }, size: 38, label: false, left }))
  const drawn = container.cloneNode(true) as HTMLElement
  unmount()
  const filament = drawn.querySelector(`[fill="${color}"]`)!
  // A wedge's outer edge starts at 12 o'clock and ends at the angle its first arc ends at.
  const edge = /^M([\d.]+) ([\d.]+) A16 16 0 ([01]) 1 ([\d.]+) ([\d.]+) L/.exec(filament.getAttribute('d') ?? '')
  const [x0, y0, large, x, y] = (edge ?? []).slice(1).map(Number)
  const angle = edge && ((Math.atan2(x - 19, 19 - y) * 180) / Math.PI + 360) % 360
  return { shape: filament.tagName.toLowerCase(), start: edge && [x0, y0], large, angle, outline: filament.getAttribute('stroke'), rim: drawn.innerHTML.includes('var(--line-strong)'), lines: drawn.querySelectorAll('[stroke="#fff2"], [stroke="#0002"]').length }
}

it('goes round from noon like a clock with what is left, never less than a fifth, and all the way while that is not known', () => {
  expect([1, 0.75, 0.5, 0.25, 0.2, 0.05, 0, undefined, null].map(filamentAngle)).toEqual([360, 270, 180, 90, 72, 72, 72, 360, 360])
  for (const [left, angle] of [[0.75, 270], [0.5, 180], [0.25, 90], [0.02, 72], [0, 72]]) {
    const drawn = draw(left)
    expect(drawn).toMatchObject({ shape: 'path', start: [19, 3], large: angle > 180 ? 1 : 0, rim: true, lines: 4 })
    expect(drawn.angle).toBeCloseTo(angle)
  }
})

it('has no seam or rim on a full spool, and outlines a color near the background', () => {
  for (const left of [1, undefined]) expect(draw(left)).toMatchObject({ shape: 'circle', outline: 'none', rim: false, lines: 4 })
  expect(draw(1, '#f2efe8').outline).toBe('var(--ink-3)')
  expect(draw(0.5, '#f2efe8')).toMatchObject({ shape: 'path', outline: 'var(--ink-3)' })
})

it('shows every color from rim to hub, however little is left: rings side by side, or one running into the next', () => {
  const stops = (gradient: boolean) => {
    const { container, unmount } = render(createElement(Spool, { slot: { label: '1A', present: true, colors: ['#000000', '#a34342'], gradient, reading: false }, size: 38, label: false, left: 0.1 }))
    const fill = container.querySelector('path')!.getAttribute('fill')!
    const found = [...container.querySelectorAll(`[id="${fill.slice(5, -1)}"] stop`)].map((stop) => [stop.getAttribute('stop-color'), Number(Number(stop.getAttribute('offset')).toFixed(2))])
    unmount()
    return found
  }
  // The hub ends 0.45 of the way to the rim.
  expect(stops(false)).toEqual([['#a34342', 0.45], ['#a34342', 0.73], ['#000000', 0.73], ['#000000', 1]])
  expect(stops(true)).toEqual([['#a34342', 0.45], ['#000000', 1]])
})
