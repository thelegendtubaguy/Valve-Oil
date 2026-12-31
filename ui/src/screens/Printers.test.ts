// @vitest-environment happy-dom
// The Printers page without paired printers, and its place in the navigation.
import { createElement } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { act, render } from '../test/dom'
import { max4, max4With, ORIGIN, plus5, plus5With, startPage, THROUGH_P5 } from '../state/test-peers'

vi.mock('../components/printers/PrintStats', () => ({ PrintStats: () => null }))
vi.mock('../components/printers/PrinterCard', () => ({ PrinterCard: ({ printer }: { printer: { name: string } }) => createElement('b', null, printer.name) }))

// Each test loads the whole app afresh.
vi.setConfig({ testTimeout: 20_000 })
beforeEach(() => void vi.useFakeTimers())
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

/** The navigation and the Printers page, on a page of the printer at `base`. */
async function open(base: string, states: Parameters<typeof startPage>[1]) {
  const page = await startPage(`${base}/valve-oil/#/printers`, states)
  const { RailItem, useNav } = await import('../App')
  const { PrintersScreen } = await import('./Printers')
  const Rail = () => createElement('nav', null, useNav().map((item) => createElement(RailItem, { key: item.route, item, on: false })))
  const nav = render(createElement(Rail)).container
  const screen = render(createElement(PrintersScreen)).container
  page.peers.startPeers()
  await act(() => vi.advanceTimersByTimeAsync(0))
  return { page, screen, links: () => [...nav.querySelectorAll('a')].map((a) => [a.textContent, a.getAttribute('href')]) }
}
const paired = { ...max4With(plus5), stats: '1' }

it('is in the navigation after Home while printers are paired', async () => {
  const { page, screen, links } = await open(ORIGIN, { [ORIGIN]: paired })
  expect(links().slice(0, 3)).toEqual([['Home', '#/home'], ['Printers', '#/printers'], ['Files', '#/files']])
  expect([...screen.querySelectorAll('b')].map((b) => b.textContent)).toEqual(['Max 4', 'Plus 5'])
  page.states[ORIGIN] = { ...paired, printers: [] }
  await act(() => page.peers.checkPeers())
  expect(links()[1]).toEqual(['Files', '#/files'])
  expect(screen.textContent).toContain('No printers are paired.')
  expect(screen.querySelector('a')!.getAttribute('href')).toBe('#/settings/printers')
})

it("leads to the first printer's page from another printer's", async () => {
  const { links } = await open(THROUGH_P5, { [ORIGIN]: paired, [THROUGH_P5]: plus5With(max4) })
  expect(links()[1]).toEqual(['Printers', `${ORIGIN}/#/printers`])
})

it('is not in the navigation while the first printer is on a release without it', async () => {
  const { links } = await open(ORIGIN, { [ORIGIN]: max4With(plus5) })
  expect(links()[1]).toEqual(['Files', '#/files'])
})
