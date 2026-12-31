// @vitest-environment happy-dom
import { createElement } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { act, click, render } from '../../test/dom'
import { resetFake } from '../../state/test-moonraker'
import { max4With, ORIGIN, plus5, startPage, THROUGH_P5 } from '../../state/test-peers'
import type { MenuPrinter } from '../../state/peers'

vi.mock('../../state/printer', async () => {
  const { printerMock } = await import('../../state/test-moonraker')
  const { printerBase } = await import('../../lib/page')
  return { ...printerMock, serviceOrigin: printerBase }
})
vi.mock('../camera/CameraView', () => ({ CameraView: ({ cam, base }: { cam: { name: string }; base: string }) => createElement('i', { 'data-camera': `${base} ${cam.name}` }) }))

const P5 = plus5 as MenuPrinter
const cam = (name: string, more = {}) => ({ name, enabled: true, service: 'mjpegstreamer', stream_url: '/webcam/?action=stream', ...more })
/** What the Plus 5's Moonraker answers by path, or the status it refuses with, or null when it can't be reached. */
let answers: Record<string, unknown>
let refused: number | null
let asked: string[]
/** The browser says whether the card is on screen. */
let see: (on: boolean) => void

beforeEach(() => {
  resetFake()
  vi.useFakeTimers()
  asked = []
  refused = 0
  answers = {
    '/printer/objects/query': {
      status: {
        print_stats: { state: 'printing', filename: 'parts/both_plates.3mf', plateindex: '2', print_duration: 600 },
        extruder: { temperature: 219.6, target: 220 },
        heater_bed: { temperature: 55, target: 0 },
        'heater_generic chamber': {},
      },
    },
    '/server/webcams/list': { webcams: [cam('off', { enabled: false }), cam('page', { service: 'iframe', stream_url: '/page' }), cam('front')] },
    '/server/files/metadata': { estimated_time: 36_000, vo_plates: [{ index: 1, estimated_time: 36_000 }, { index: 2, estimated_time: 3600 }] },
  }
})
afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})
const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms))

async function show(printer = P5) {
  const page = await startPage(`${ORIGIN}/valve-oil/#/printers`, { [ORIGIN]: max4With(plus5) })
  vi.stubGlobal('fetch', async (url: string) => {
    const path = url.slice(THROUGH_P5.length)
    asked.push(path)
    if (refused == null || !url.startsWith(THROUGH_P5)) throw new TypeError('Failed to fetch')
    return refused ? new Response('{}', { status: refused }) : new Response(JSON.stringify({ result: answers[path.split('?')[0]] }))
  })
  vi.stubGlobal('IntersectionObserver', class {
    constructor(fn: (entries: { isIntersecting: boolean }[]) => void) {
      see = (on) => act(() => fn([{ isIntersecting: on }]))
    }
    observe() {}
    disconnect() {}
  })
  const { PrinterCard } = await import('./PrinterCard')
  const { container, rerender } = render(createElement(PrinterCard, { printer, printers: [] }))
  return { page, container, text: () => container.textContent ?? '', camera: () => container.querySelector('[data-camera]')?.getAttribute('data-camera'), become: (more: Partial<MenuPrinter>) => rerender(createElement(PrinterCard, { printer: { ...printer, ...more }, printers: [] })) }
}
const times = (path: string) => asked.filter((a) => a.startsWith(path)).length

it("shows a print with its plate's time left, and reads its cameras and file once", async () => {
  const { container, text, camera, page } = await show()
  await wait(11_000)
  expect(text()).toContain('Printing · 42%')
  expect(text()).toContain('both_plates')
  expect(text()).toContain('50 min left')
  expect(text()).toContain('220° / 220°')
  expect(text()).toContain('55°')
  expect(text()).not.toContain('Chamber')
  expect(camera()).toBe(`${THROUGH_P5} front`)
  expect([times('/printer/objects/query'), times('/server/webcams/list'), times('/server/files/metadata')]).toEqual([3, 1, 1])
  expect(asked).toContain('/server/files/metadata?filename=parts%2Fboth_plates.3mf')
  await click(container.querySelector<HTMLElement>('[aria-label="Open Plus 5"]')!)
  expect(page.went).toEqual([`${THROUGH_P5}/valve-oil/#/`])
})

it("shows the print start's stage in place of the progress", async () => {
  const query = answers['/printer/objects/query'] as { status: Record<string, unknown> }
  query.status.vo_start_stages = { stages: ['homing', 'heat_bed', 'mesh'], current: 1, details: { heat_bed: '60' } }
  const { container, text } = await show()
  await wait(1000)
  expect(text()).toContain('Plus 5Printing')
  expect(text()).not.toContain('%')
  expect(text()).not.toContain('left')
  expect(container.querySelector('.bar')).toBeNull()
  expect([...container.querySelectorAll('li')].map((li) => li.textContent)).toEqual(['Heating the bedTo 60°'])
  query.status.vo_start_stages = { stages: [], current: -1, details: {} }
  await wait(5000)
  expect(text()).toContain('Printing · 42%')
  expect(container.querySelector('li')).toBeNull()
})

it('shows how the last print ended between prints, read once after each', async () => {
  const query = answers['/printer/objects/query'] as { status: Record<string, unknown> }
  query.status.print_stats = { state: 'complete', filename: 'parts/bracket.gcode' }
  const job = { filename: 'parts/bracket.gcode', status: 'in_progress', end_time: null as number | null }
  answers['/server/history/list'] = { jobs: [job] }
  const { text, become } = await show({ ...P5, state: 'idle', progress: null })
  await wait(1000)
  expect(text()).not.toContain('Last print')
  Object.assign(job, { status: 'completed', end_time: Date.now() / 1000 - 7200 })
  await wait(11_000)
  expect(text()).toContain('bracketLast print, finished 2')
  expect(asked.filter((a) => a.startsWith('/server/history/list'))).toEqual(Array(2).fill('/server/history/list?limit=1&order=desc'))
  query.status.print_stats = { state: 'printing', filename: 'parts/both_plates.3mf' }
  become({ state: 'printing', progress: 0 })
  expect(text()).not.toContain('Last print')
  await wait(5000)
  query.status.print_stats = { state: 'cancelled', filename: 'parts/both_plates.3mf' }
  Object.assign(job, { filename: 'parts/both_plates.3mf', status: 'cancelled' })
  become({ state: 'idle', progress: null })
  await wait(5000)
  expect(text()).toContain('both_plates.3mfLast print, cancelled')
})

it('asks nothing while it is off screen or the tab is hidden', async () => {
  await show()
  see(false)
  await wait(20_000)
  expect(asked).toEqual([])
  see(true)
  await wait(1000)
  expect(times('/printer/objects/query')).toBe(1)
  const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
  act(() => void document.dispatchEvent(new Event('visibilitychange')))
  await wait(20_000)
  expect(times('/printer/objects/query')).toBe(1)
  hidden.mockReturnValue(false)
  act(() => void document.dispatchEvent(new Event('visibilitychange')))
  await wait(1000)
  expect(times('/printer/objects/query')).toBe(2)
})

it('keeps only the camera of a printer whose Klipper has stopped', async () => {
  const { text, camera, become } = await show()
  await wait(1000)
  become({ state: 'klipper', progress: null })
  expect(text()).toBe('Plus 5Klipper stopped')
  expect(camera()).toBeTruthy()
})

it('keeps no temperatures, camera, or file of a printer that is offline', async () => {
  const { text, camera, become } = await show()
  await wait(1000)
  expect(camera()).toBeTruthy()
  become({ online: false })
  expect(text()).toBe('Plus 5Not answering')
  expect(camera()).toBeUndefined()
  const before = asked.length
  await wait(20_000)
  expect(asked.length).toBe(before)
  // Nor does what it said before come back with it.
  become({})
  expect(text()).not.toContain('°')
})

it('shows the name, state, and progress of a printer that wants a login', async () => {
  refused = 401
  const { container, text, camera } = await show()
  await wait(11_000)
  expect(text()).toBe('Plus 5Printing · 42%')
  expect(camera()).toBeUndefined()
  expect(container.querySelector<HTMLElement>('.bar i')!.style.width).toBe('42%')
  expect(asked.length).toBe(times('/printer/objects/query') + times('/server/webcams/list'))
})

it('keeps what it shows through one lost answer, and not through two', async () => {
  const { text, camera } = await show()
  await wait(1000)
  refused = null
  await wait(5000)
  expect(camera()).toBeTruthy()
  await wait(5000)
  expect(camera()).toBeUndefined()
  expect(text()).toBe('Plus 5Printing · 42%')
})
