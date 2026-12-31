// @vitest-environment happy-dom
import { createElement } from 'react'
import { beforeEach, expect, it, vi } from 'vitest'
import { click, render } from '../../test/dom'

const state = vi.hoisted(() => ({ cuts: null as unknown, ready: true, sent: [] as string[], answer: true, asked: 0 }))
vi.mock('../../state/printer', async (original) => ({
  ...(await original<typeof import('../../state/printer')>()),
  usePrinter: <T,>(select: (s: { status: Record<string, unknown> }) => T) => select({ status: { vo_cold_cut: state.cuts && { cuts: state.cuts } } }),
  useKlippyReady: () => state.ready,
}))
vi.mock('../control/common', () => ({ send: async (script: string) => void state.sent.push(script) }))
vi.mock('../ui', () => ({ confirm: async () => (state.asked++, state.answer) }))

import { CutterBlade } from './CutterBlade'

const DAY = 86400
const shown = (cuts: unknown) => {
  state.cuts = cuts
  return render(createElement(CutterBlade)).container
}
const ago = (days: number) => Math.round(Date.now() / 1000 - days * DAY)

beforeEach(() => Object.assign(state, { ready: true, sent: [], answer: true, asked: 0 }))

it('says how many cuts the blade made, and since when', () => {
  expect(shown(null).textContent).toBe('')
  expect(shown({ total: 0, blade: 0, since: null, replaced: null }).textContent).toBe('Filament cutterNo cuts counted yet')
  expect(shown({ total: 1, blade: 1, since: ago(3), replaced: null }).textContent).toBe('Filament cutter1 cut · Counting started 3 days agoBlade replaced')
  expect(shown({ total: 453, blade: 41, since: ago(90), replaced: ago(3) }).textContent).toBe('Filament cutter41 cuts · Blade replaced 3 days ago · 453 in totalBlade replaced')
  // A new blade that hasn't cut yet has nothing to start again.
  expect(shown({ total: 453, blade: 0, since: ago(90), replaced: ago(0) }).querySelector('button')).toBeNull()
})

it('starts again for a new blade once asked', async () => {
  const cuts = { total: 453, blade: 41, since: ago(90), replaced: null }
  state.answer = false
  await click(shown(cuts).querySelector('button')!)
  expect([state.asked, state.sent]).toEqual([1, []])
  state.answer = true
  await click(shown(cuts).querySelector('button')!)
  expect(state.sent).toEqual(['VO_BLADE_REPLACED'])
  state.ready = false
  expect(shown(cuts).querySelector('button')!.disabled).toBe(true)
})
