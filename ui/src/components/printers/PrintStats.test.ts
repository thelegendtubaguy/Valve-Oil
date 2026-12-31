// @vitest-environment happy-dom
import { createElement } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { act, button, click, render } from '../../test/dom'

const peers = vi.hoisted(() => ({ answer: null as unknown }))
vi.mock('../../state/peers', () => ({
  useMenu: () => ({ printers: ['Max 4', 'Plus 5', 'Shed'].map((name) => ({ id: name, name })), shown: 'Max 4' }),
  usePrintStats: () => parsePrintStats(peers.answer),
}))
import { parsePrintStats } from '../../state/print-stats'
import { PrintStats } from './PrintStats'

const TODAY = Date.UTC(2026, 11, 29) / 86_400_000
const ANSWER = {
  printers: [
    { id: 'Max 4', since: TODAY - 400, days: `${TODAY - 40},90000,900000,2700000,1,0,90000;${TODAY - 1},7200,300000,900000,2,1,3600` },
    { id: 'Plus 5', since: TODAY - 20, days: `${TODAY},18000,700000,2100000,1,0,18000` },
    { id: 'Unpaired', since: TODAY, days: `${TODAY},9,9,9,9,9,9` },
  ],
}

beforeEach(() => {
  vi.useFakeTimers({ now: new Date(2026, 11, 29, 12) })
  localStorage.clear()
  peers.answer = ANSWER
})
afterEach(() => void vi.useRealTimers())
const settle = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms))
async function show() {
  const view = render(createElement(PrintStats))
  await settle()
  return { ...view, rows: () => [...view.container.querySelectorAll('tr')].map((row) => row.textContent), text: () => view.container.textContent ?? '' }
}

it('adds up each printer and all of them for the period picked, and keeps the choice', async () => {
  const { rows, text, container } = await show()
  expect(rows()).toEqual([
    'Max 42 h 00 m≈ 900 g · 300 m2 of 3 finished',
    'Plus 5Since Dec 9, 20265 h 00 m≈ 2.1 kg · 700 m1 of 1 finished',
    "Shed counts here once it's up to date and isn't printing.",
    'All printers7 h 00 m≈ 3 kg · 1 km3 of 4 finished',
  ])
  expect(text()).toContain('Longest print5 h 00 m · Plus 5')
  expect(text()).toContain('Busiest printerPlus 5')
  expect(text()).toContain('1 km · 3× the height of the Eiffel Tower')
  await click(button(container, '60 days')!)
  expect(text()).toContain('Busiest printerMax 4')
  expect(localStorage.getItem('vo-stats-period')).toBe('60')
})

it('says that nothing was printed in place of the chart and the totals for fun', async () => {
  peers.answer = { printers: [{ id: 'Max 4', since: TODAY - 400, days: '' }] }
  const { text, container } = await show()
  expect(text()).toContain('Nothing was printed in this time.')
  expect(container.querySelector('svg[role="img"]')).toBeNull()
  expect(text()).not.toContain('Longest print')
})
