// @vitest-environment happy-dom
// Another printer's queued prints on Home and the Queue tab, and one on its way here.
import { createElement } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { button, click, render } from '../../test/dom'
import type { OtherQueue } from '../../state/other-queues'
import type { Take } from '../../state/peers-model'

vi.stubGlobal('location', { search: '', origin: 'http://localhost', protocol: 'http:', host: 'localhost', pathname: '/valve-oil/', hash: '' })
vi.mock('../../state/files', async (original) => ({
  ...(await original<typeof import('../../state/files')>()),
  useHistory: () => null,
  useFiles: () => [],
  useGcodesFile: (name: string | null) => name,
  useFileMeta: () => null,
  useFilesMeta: () => ({}),
}))
const peers = vi.hoisted(() => ({ others: [] as OtherQueue[], take: null as Take | null, sent: [] as string[] }))
vi.mock('../../state/peers', async (original) => ({
  ...(await original<typeof import('../../state/peers')>()),
  useOtherQueues: (free: boolean) => (free ? peers.others : []),
  useTake: () => peers.take,
  cancelTake: async () => void peers.sent.push('cancel'),
  dismissTake: async () => void peers.sent.push('dismiss'),
}))
vi.mock('../PrintDialog', () => ({ PrintDialog: ({ filename, other }: { filename: string; other?: { printer: { id: string }; print: { id: string } } }) => createElement('div', { 'data-dialog': filename, 'data-other': other && `${other.printer.id} ${other.print.id}` }) }))

const { printer } = await import('../../state/printer')
const { PrintCard } = await import('../../screens/Home')
const { QueueTab } = await import('../history/QueueTab')

type Fields = Record<string, unknown>
const PLA = { type: 'PLA', name: 'PLA', vendor: 'Elegoo', colors: ['#4FAE6A'] }
const print = (id: string, copies = 1) => ({ id, file: `${id}.gcode`, copies, filaments: { 0: PLA }, meta: { filename: `${id}.gcode`, estimated_time: 15120, filament_weight_total: 38 }, picture: true })
const GARAGE: OtherQueue = { printer: { id: 'g', name: 'Garage', model: 'Max 4', address: '', online: true, state: 'printing', progress: 0.42, color: '#5bb974', updateNeeded: null, queue: { count: 5, rev: '1' } }, prints: [print('planter'), print('clip', 2), print('hook'), print('lid')] }
const OWN = { id: 'a', file: 'stand.gcode', copies: 1, slots: {}, filaments: {}, missing: [], problem: '', mesh_profile: null, polar_cooler: null }
const queue = (more: Fields = {}) => ({ entries: [], away: [], plate: 'p1', next: null, last: null, saving: null, waiting: null, error: '', takes_over: {}, ...more })
const take = (more: Partial<Take> = {}): Take => ({ name: 'Garage', file: 'planter.gcode', stage: 'copying', progress: 0.624, reason: null, message: '', ...more })

function show(what: 'home' | 'queue', q: Fields = queue(), status: Fields = {}) {
  printer.set((s) => ({ ...s, conn: 'open', klippy: 'ready', objects: ['print_stats', 'extruder'], status: { print_stats: { state: 'standby', filename: '' }, vo_print_queue: q, ...status } as unknown as typeof s.status }))
  const jobs = [{ job_id: '1', filename: 'last.gcode', status: 'completed', start_time: 1, end_time: 2 }] as Parameters<typeof PrintCard>[0]['jobs']
  return render(what === 'home' ? createElement(PrintCard, { jobs, offer: null }) : createElement(QueueTab)).container
}
const running = { print_stats: { state: 'printing', filename: 'stand.gcode' } }
const hereButtons = (el: HTMLElement) => [...el.querySelectorAll('button')].filter((b) => b.textContent?.trim() === 'Print here').length

beforeEach(() => {
  peers.others = [GARAGE]
  peers.take = null
  peers.sent.length = 0
  vi.restoreAllMocks()
})

describe('Home', () => {
  it('shows the first prints of another printer under the last one, and opens one with this printer’s options', async () => {
    const el = show('home')
    for (const text of ['Ready to print', 'last', 'Waiting on Garage', 'planter', '4 h 12 m · PLA', 'clip×2']) expect(el.textContent).toContain(text)
    expect(el.textContent).not.toContain('lid')
    await click(button(el, 'Print here')!)
    expect(el.querySelector('[data-dialog="planter.gcode"]')?.getAttribute('data-other')).toBe('g planter')
  })

  it('shows them under a print that just ended, too', () => {
    expect(hereButtons(show('home', queue(), { print_stats: { state: 'complete', filename: 'last.gcode' } }))).toBe(3)
  })

  it('leaves them out while a print runs, filament dries, or prints wait here', () => {
    expect(show('home', queue(), running).textContent).not.toContain('Garage')
    expect(show('home', queue(), { vo_bed_dry: { temperature: 70, end_time: Date.now() / 1000 + 3600 } }).textContent).not.toContain('Garage')
    expect(show('home', queue({ entries: [OWN], next: 'a' })).textContent).not.toContain('Garage')
  })
})

describe('the Queue tab', () => {
  it('lists its own prints first, then the other printer’s', () => {
    const el = show('queue', queue({ entries: [OWN], next: 'a' }))
    const text = el.textContent!
    expect(text.indexOf('stand')).toBeLessThan(text.indexOf('Garage'))
    for (const part of ['Printing · 42%', '4 h 12 m · 38 g', 'Elegoo PLA', 'lid']) expect(text).toContain(part)
    expect(hereButtons(el)).toBe(4)
    expect(show('queue', queue(), running).textContent).not.toContain('Garage')
  })
})

describe('a print on its way here', () => {
  it.each(['home', 'queue'] as const)('shows how far it is on %s, and can be stopped', async (where) => {
    peers.take = take()
    const el = show(where)
    expect(el.textContent).toContain('Copying from Garage')
    expect(el.querySelector('[role=progressbar]')?.getAttribute('aria-valuenow')).toBe('62')
    // One at a time.
    expect(hereButtons(el)).toBe(0)
    await click(button(el, 'Cancel')!)
    expect(peers.sent).toEqual(['cancel'])
  })

  it('takes the place of the question about the plate', () => {
    peers.take = take({ stage: 'asking', progress: 0 })
    const el = show('home', queue({ entries: [OWN], next: 'a' }))
    expect(el.textContent).toContain('Asking Garage')
    expect(el.textContent).not.toContain('Is the build plate clear?')
  })

  it('waits for the timelapse as any print does, and is stopped where it comes from', async () => {
    peers.take = take({ stage: 'starting', progress: 1 })
    const waiting = queue({ saving: 20, waiting: { id: null, file: 'planter.gcode' } })
    expect(show('queue', waiting).textContent).toContain('Starts when the timelapse video is done')
    const el = show('home', waiting)
    expect(el.textContent).toContain('Finishing the timelapse')
    await click(button(el, 'Cancel')!)
    expect(peers.sent).toEqual(['cancel'])
  })

  it('leaves this printer’s own wait alone after one that failed', async () => {
    peers.take = take({ stage: 'failed', reason: 'away' })
    await click(button(show('home', queue({ entries: [OWN], saving: 20, waiting: { id: 'a', file: 'stand.gcode' } })), 'Cancel')!)
    expect(peers.sent).toEqual([])
  })

  it.each([
    ['taken', 'It was already taken, started, or removed on Garage.'],
    ['taken_back', 'It was taken back on Garage.'],
    ['away', 'Garage stopped answering.'],
    ['changed', 'The file on Garage changed after it was queued.'],
    ['full', "This printer doesn't have enough free space for the file."],
    ['busy', 'Another print started here first.'],
    ['stopped', 'It was stopped before the print started.'],
    ['refused', "Klipper didn't start it."],
  ] as const)('says why it was %s, until that is closed', async (reason, why) => {
    peers.take = take({ stage: 'failed', reason })
    for (const [where, status] of [['home', {}], ['home', running], ['queue', {}]] as const) {
      const el = show(where, queue(), status)
      expect(el.textContent).toContain(`planter wasn't printed${why}`)
      await click(el.querySelector<HTMLButtonElement>('[aria-label="Dismiss"]')!)
    }
    expect(peers.sent).toEqual(['dismiss', 'dismiss', 'dismiss'])
  })

  it('gives Klipper’s own words for a start it refused, and offers the print again', () => {
    peers.take = take({ stage: 'failed', reason: 'refused', message: 'No filament is detected.' })
    const el = show('home')
    expect(el.textContent).toContain('No filament is detected.')
    expect(hereButtons(el)).toBe(3)
  })
})
