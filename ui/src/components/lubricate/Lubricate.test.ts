// @vitest-environment happy-dom
import { createElement, Fragment } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, button, click, render } from '../../test/dom'

vi.stubGlobal('location', { search: '', origin: 'http://localhost', protocol: 'http:', host: 'localhost', hash: '' })
const sent = vi.hoisted(() => [] as string[])
const called = vi.hoisted(() => [] as string[])
vi.mock('../control/common', async (original) => ({ ...(await original<typeof import('../control/common')>()), send: async (gcode: string) => (sent.push(gcode), 'ok') }))

const { client, printer } = await import('../../state/printer')
vi.spyOn(client, 'call').mockImplementation(async (method: string) => void called.push(method))
const { LubricateHost, LubricateLine, LubricateTab } = await import('./Lubricate')
const { openJob } = await import('./open')
const { JobCard, ReadyCard } = await import('../../screens/Home')
const { printQueue } = await import('../../state/print-queue')
const { lubricateAge, lubricateOffered } = await import('../../state/lubricate')

const DAY = 86400
const now = () => Date.now() / 1000
type Status = Record<string, unknown>
const job = (days: number | null, more: Status = {}) => ({ done: days == null ? null : now() - days * DAY, days: 28, due: false, undo: false, ...more })
const lubricate = (more: Status = {}) => ({ job: null, moving: null, stopping: false, next: null, covered: { x: null, y: null, z: null }, rods: job(12), screws: job(40, { days: 90 }), ...more })

function show(more: Status = {}, status: Status = {}) {
  printer.set((s) => ({
    ...s,
    conn: 'open',
    klippy: 'ready',
    status: {
      print_stats: { state: 'standby', filename: '' },
      extruder: { temperature: 28 },
      heater_bed: { temperature: 27 },
      toolhead: { homed_axes: 'xyz', axis_minimum: [-2, -5, -5, 0], axis_maximum: [392, 410, 342, 0] },
      motion_report: { live_position: [195, 195, 20, 0] },
      vo_lubricate: lubricate(more),
      ...status,
    },
  }))
}
/** The tab with the open job's dialog, as Control and the page draw them. */
const page = () => render(createElement(Fragment, null, createElement(LubricateTab), createElement(LubricateHost)))
const dialog = () => document.querySelector<HTMLElement>('.dialog')

beforeEach(() => {
  sent.length = called.length = 0
  openJob.set(null)
})

describe('a lubrication job', () => {
  it('opens the job its address names, as the search in Settings links it', () => {
    show()
    location.hash = '#/control/lubricate/screws'
    page()
    expect(openJob.get()).toBe('screws')
    location.hash = ''
  })

  it('asks about the build plate before the first move, and moves nothing on Not now', async () => {
    show()
    const { container } = page()
    await click([...container.querySelectorAll('button')].find((b) => b.textContent?.includes('Oil the rods'))!)
    await click(button(dialog()!, 'Get ready')!)
    expect(dialog()!.textContent).toContain('Is the build plate clear?')
    expect(sent).toEqual([])
    await click(button(dialog()!, 'Not now')!)
    expect(sent).toEqual([])
    await click(button(dialog()!, 'Get ready')!)
    await click(button(dialog()!, 'Yes, get ready')!)
    expect(sent).toEqual(['VO_LUBRICATE JOB=rods'])
  })

  it("offers the printer's next move without asking again, and only for its own job", async () => {
    for (const [name, next, label, command] of [
      ['rods', 'spread', 'Spread the oil', 'VO_LUBRICATE JOB=rods MOVE=spread'],
      ['screws', 'down', 'Lower the bed', 'VO_LUBRICATE JOB=screws MOVE=down'],
      ['screws', 'up', 'Raise the bed', 'VO_LUBRICATE JOB=screws MOVE=up'],
    ] as const) {
      sent.length = 0
      show({ job: name, next })
      openJob.set(name)
      const { unmount } = page()
      await click(button(dialog()!, label)!)
      expect(sent).toEqual([command])
      await act(async () => openJob.set(name === 'rods' ? 'screws' : 'rods'))
      expect(button(dialog()!, 'Get ready')).toBeTruthy()
      unmount()
    }
  })

  it('shows Stop in place of the move, whichever client started it, and until the printer has stopped', async () => {
    show({ job: 'rods', moving: 'spread', covered: { x: [20, 300], y: null, z: null } })
    const { container } = page()
    expect(button(container, 'Stop')).toBeTruthy()
    await act(async () => openJob.set('rods'))
    expect(button(dialog()!, 'Spread the oil')).toBeUndefined()
    await click(button(dialog()!, 'Stop')!)
    expect(called).toEqual(['printer.vo_lubricate.stop'])
    await act(async () => show({ job: 'rods', moving: 'spread', stopping: true }))
    expect(button(dialog()!, 'Stopping')!.disabled).toBe(true)
  })

  it('says it was done today with Undo, and records one done by hand', async () => {
    show()
    openJob.set('rods')
    page()
    expect(dialog()!.textContent).toContain('Last oiled 12 days ago')
    await click(button(dialog()!, 'Already oiled')!)
    await act(async () => show({ rods: job(0, { undo: true }) }))
    expect(dialog()!.textContent).toContain('Last oiled today')
    await click(button(dialog()!, 'Undo')!)
    expect(sent).toEqual(['VO_LUBRICATE_RECORD JOB=rods', 'VO_LUBRICATE_RECORD JOB=rods UNDO=1'])
  })

  it('says how hot the nozzle and bed are while hands could touch them', () => {
    show({}, { extruder: { temperature: 181.4 }, heater_bed: { temperature: 49 } })
    openJob.set('screws')
    page()
    expect(dialog()!.textContent).toContain('The nozzle is at 181 °C.')
    expect(dialog()!.textContent).not.toContain('The bed is at')
  })

  it('closes when a print starts, and keeps through a lost connection', async () => {
    show({ job: 'screws', next: 'up' })
    openJob.set('screws')
    page()
    await act(async () => printer.set((s) => ({ ...s, conn: 'closed', klippy: 'unknown' }) as typeof s))
    expect(button(dialog()!, 'Raise the bed')!.disabled).toBe(true)
    await act(async () => show({ job: 'screws', next: 'up' }))
    expect(button(dialog()!, 'Raise the bed')!.disabled).toBe(false)
    await act(async () => show({}, { print_stats: { state: 'printing', filename: 'a.gcode' } }))
    expect(dialog()).toBeNull()
    expect(openJob.get()).toBeNull()
  })
})

describe('when the jobs are offered', () => {
  it('is between prints on a printer with vo_lubricate, and not during a dry', () => {
    const offered = (status: Status) => lubricateOffered({ status: status as never })
    for (const state of [undefined, 'standby', 'complete', 'cancelled', 'error']) expect(offered({ vo_lubricate: lubricate(), print_stats: { state } })).toBe(true)
    for (const state of ['printing', 'paused']) expect(offered({ vo_lubricate: lubricate(), print_stats: { state } })).toBe(false)
    expect(offered({ vo_lubricate: lubricate(), vo_bed_dry: { temperature: 50, end_time: now() + 60 } })).toBe(false)
    expect(offered({})).toBe(false)
  })

  it('counts days up to two weeks, then weeks', () => {
    expect([0, 0.9, 1, 13.9, 14, 36, 70].map((d) => lubricateAge(1e9 - d * DAY, 1e9))).toEqual([
      { unit: 'today', count: 0 }, { unit: 'today', count: 0 }, { unit: 'days', count: 1 }, { unit: 'days', count: 13 }, { unit: 'weeks', count: 2 }, { unit: 'weeks', count: 5 }, { unit: 'weeks', count: 10 },
    ])
    // A clock set back.
    expect(lubricateAge(1e9 + DAY, 1e9).unit).toBe('today')
  })
})

describe("Home's line", () => {
  const line = () => render(createElement(LubricateLine)).container

  it('shows a due job, the rods first, and nothing otherwise', () => {
    show()
    expect(line().textContent).toBe('')
    show({ rods: job(36, { due: true }), screws: job(100, { due: true }) })
    expect(line().textContent).toContain('Rods last oiled 5 weeks ago')
    expect(line().textContent).not.toContain('screws')
    show({ screws: job(null, { due: true }) })
    expect(line().textContent).toContain('The Z screws may need grease')
  })

  it('opens the job and skips it this time', async () => {
    show({ rods: job(36, { due: true }) })
    const el = line()
    await click(button(el, 'Oil the rods')!)
    expect(openJob.get()).toBe('rods')
    await click(el.querySelector<HTMLElement>('[aria-label="Not this time"]')!)
    expect(sent).toEqual(['VO_LUBRICATE_RECORD JOB=rods SKIP=1'])
  })

  it("shows with a finished print and between prints, and gives way to a queued print's and an interrupted print's questions", () => {
    const due = { rods: job(36, { due: true }) }
    const queue = printQueue({ entries: [{ id: 'a', file: 'next.gcode', slots: {}, missing: [] }], next: 'a' })
    const text = (node: ReturnType<typeof createElement>) => {
      const view = render(node)
      const shown = view.container.textContent!.includes('Rods last oiled')
      view.unmount()
      return shown
    }
    show(due)
    expect(text(createElement(ReadyCard, { jobs: [], offer: null }))).toBe(true)
    expect(text(createElement(ReadyCard, { jobs: [], offer: { filename: 'cut.gcode', layer: 3 } as never }))).toBe(false)
    expect(text(createElement(ReadyCard, { jobs: [], offer: null, queue }))).toBe(false)
    show(due, { print_stats: { state: 'complete', filename: 'last.gcode' } })
    expect(text(createElement(JobCard, {}))).toBe(true)
    show(due, { print_stats: { state: 'printing', filename: 'last.gcode' } })
    expect(text(createElement(JobCard, {}))).toBe(false)
  })
})
