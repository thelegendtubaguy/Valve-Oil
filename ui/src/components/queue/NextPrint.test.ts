// @vitest-environment happy-dom
import { createElement } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, button, click, render, typeInto } from '../../test/dom'

vi.stubGlobal('location', { search: '', origin: 'http://localhost', protocol: 'http:', host: 'localhost', pathname: '/valve-oil/', hash: '' })

const META: Record<string, object> = vi.hoisted(() => ({
  'stand.gcode': { filename: 'stand.gcode', estimated_time: 17160, filament_weight_total: 77, filament_type: 'PETG', used_extruders: [0] },
  'clip.gcode': { filename: 'clip.gcode', estimated_time: 2280, filament_weight_total: 14, filament_type: 'PLA', used_extruders: [0] },
  'planter.gcode': { filename: 'planter.gcode', estimated_time: 7200, filament_weight_total: 40, filament_type: 'PLA', used_extruders: [0] },
}))
vi.mock('../../state/files', async (original) => ({
  ...(await original<typeof import('../../state/files')>()),
  useHistory: () => null,
  useGcodesFile: (name: string | null) => name,
  useFileMeta: (name: string | null) => (name ? (META[name] ?? null) : null),
  useFilesMeta: () => META,
}))
const PLANTER = META['planter.gcode']
const grams = vi.hoisted(() => ({ left: {} as Record<number, number> }))
vi.mock('../spoolman/slot-left', () => ({ useSlotLeft: () => undefined, useSlotGrams: () => grams.left }))
const box = vi.hoisted(() => ({ boxCount: 1, enabled: true, toolMap: { 0: 0 }, slots: [] as object[] }))
vi.mock('../../state/box', async (original) => ({ ...(await original<typeof import('../../state/box')>()), useBox: () => box }))
vi.mock('../PrintDialog', () => ({ PrintDialog: ({ filename, entry }: { filename: string; entry?: { id: string } }) => createElement('div', { 'data-dialog': filename, 'data-entry': entry?.id }) }))
const toasts = vi.hoisted(() => [] as string[])
vi.mock('../toast', async () => ({
  attempt: async (run: () => Promise<unknown>) => run().catch((e: Error) => void toasts.push(e.message)),
  toast: (text: string) => void toasts.push(text),
}))

const { client, printer } = await import('../../state/printer')
const { PrintCard } = await import('../../screens/Home')

type Fields = Record<string, unknown>
const slot = (index: number, type: string, vendor = 'Polymaker') => ({ index, label: `1${'ABCD'[index]}`, present: true, filamentId: null, name: type, type, vendor, colors: ['#F2803A'], gradient: false, minTemp: null, maxTemp: null, boxMaxTemp: null, reading: false })
const entry = (id: string, file: string, slotIndex: number, more: Fields = {}) => ({
  id, file, copies: 1, slots: { 0: slotIndex }, missing: [], problem: '', mesh_profile: null, polar_cooler: null,
  filaments: { 0: { type: 'PETG', name: 'PETG', vendor: 'Polymaker', colors: ['#F2803A'] } },
  ...more,
})
const STAND = entry('a', 'stand.gcode', 2)
const CLIP = entry('b', 'clip.gcode', 0, { copies: 3 })
const LAST = entry('last', 'planter.gcode', 0)
const queue = (more: Fields = {}) => ({ entries: [STAND, CLIP], next: 'a', last: LAST, saving: null, waiting: null, error: '', takes_over: {}, ...more })

/** What was sent to Klipper, and how it answers: at once, or once the test lets it. */
let sent: [string, unknown][] = []
let answer: () => Promise<unknown> = async () => ({ waiting: false })

function status(change: Fields) {
  act(() => printer.set((s) => ({ ...s, status: { ...s.status, ...change } as typeof s.status })))
}
const job = (state: string, more: Fields = {}) => ({ print_stats: { state, filename: state === 'standby' ? '' : 'planter.gcode', print_duration: 4800, ...more } })
const jobs = (id = '12') => [{ job_id: id, filename: 'planter.gcode', status: 'completed', start_time: 1, end_time: 2 }] as Parameters<typeof PrintCard>[0]['jobs']

function card(q: Fields | null, more: Fields = job('complete'), props: Partial<Parameters<typeof PrintCard>[0]> = {}) {
  printer.set((s) => ({ ...s, conn: 'open', klippy: 'ready', objects: ['print_stats', 'extruder'], status: { ...(q ? { vo_print_queue: q } : {}), ...more } as typeof s.status }))
  const view = render(createElement(PrintCard, { jobs: jobs(), offer: null, ...props }))
  return { ...view, el: view.container }
}
const QUESTION = 'Is the build plate clear?'
const START = 'Yes, start next print'
const AGAIN = 'Yes, print planter again'

beforeEach(() => {
  sessionStorage.clear()
  toasts.length = 0
  sent = []
  answer = async () => ({ waiting: false })
  grams.left = {}
  box.slots = [slot(0, 'PLA'), slot(2, 'PETG'), slot(3, 'PETG', 'Elegoo')]
  vi.spyOn(client, 'call').mockImplementation(((method: string, params: unknown) => {
    if (!method.startsWith('printer.')) return new Promise(() => {})
    sent.push([method, params])
    return answer()
  }) as typeof client.call)
})

describe('the build plate question', () => {
  it('names the next print and starts it', async () => {
    const { el } = card(queue())
    for (const text of [QUESTION, 'Finished', 'stand', '77 g', 'done at', '1C', '4 in queue']) expect(el.textContent).toContain(text)
    expect(el.querySelector('a')?.getAttribute('href')).toBe('#/history/queue')
    await click(button(el, START)!)
    expect(sent).toEqual([['printer.vo_print_queue.start', { id: 'a' }]])
  })

  it.each(['complete', 'cancelled', 'error', 'standby'])('asks while the print state is %s', (state) => {
    expect(card(queue(), job(state)).el.textContent).toContain(QUESTION)
  })

  it('shows why the last print failed above it', () => {
    const text = card(queue(), job('error', { message: 'Move out of range' })).el.textContent!
    expect(text.indexOf('Move out of range')).toBeGreaterThan(-1)
    expect(text.indexOf('Move out of range')).toBeLessThan(text.indexOf(QUESTION))
  })

  it('leaves Home as it is with an empty queue, or none', () => {
    for (const q of [null, queue({ entries: [], next: null })]) {
      const { el, unmount } = card(q)
      expect(el.textContent).not.toContain(QUESTION)
      expect(button(el, 'Done')).toBeDefined()
      unmount()
    }
  })

  it('sends one start however often it is clicked, until Klipper answers', async () => {
    let done = (_: unknown) => {}
    answer = () => new Promise((resolve) => (done = resolve))
    const { el } = card(queue())
    await click(button(el, START)!)
    await click(button(el, START)!)
    expect(button(el, AGAIN)!.disabled).toBe(true)
    expect(sent).toHaveLength(1)
    await act(async () => done({ waiting: false }))
    expect(button(el, START)!.disabled).toBe(false)
  })

  it('prints the last one again', async () => {
    await click(button(card(queue()).el, AGAIN)!)
    expect(sent).toEqual([['printer.vo_print_queue.start', { id: 'last' }]])
  })

  it("says why the last one can't print again, and opens its options", async () => {
    const { el } = card(queue({ last: { ...LAST, slots: { 0: 1 }, missing: ['0'] } }))
    expect(button(el, AGAIN)).toBeUndefined()
    expect(el.textContent).toContain('1B is empty. Needs Polymaker PETG.')
    await click(button(el, 'Choose slot')!)
    const dialog = el.querySelector('[data-dialog]')!
    expect([dialog.getAttribute('data-dialog'), dialog.getAttribute('data-entry')]).toEqual(['planter.gcode', null])
  })

  it("offers the first print that can start when the next one can't", async () => {
    const { el } = card(queue({ entries: [{ ...STAND, slots: { 0: 1 }, missing: ['0'] }, CLIP], next: 'b' }))
    expect(el.textContent).toContain('1B is empty. Needs Polymaker PETG.')
    expect(button(el, START)).toBeUndefined()
    await click(button(el, 'Yes, start clip instead')!)
    expect(sent).toEqual([['printer.vo_print_queue.start', { id: 'b' }]])
  })

  it('offers only to choose slots when none can start', async () => {
    const { el } = card(queue({ entries: [{ ...STAND, problem: 'file_changed' }], next: null, last: null }))
    expect(el.textContent).toContain('The file was uploaded again.')
    expect(el.textContent).not.toContain('Yes,')
    await click(button(el, 'Choose slots')!)
    expect(el.querySelector('[data-dialog]')!.getAttribute('data-entry')).toBe('a')
  })

  it("offers no slots for a file that's gone", () => {
    const { el } = card(queue({ entries: [{ ...STAND, problem: 'file_missing' }], next: null }))
    expect(el.textContent).toContain('The file was deleted.')
    expect(button(el, 'Choose slots')).toBeUndefined()
  })

  it('shows a refusal in the words of Klipper, and keeps asking', async () => {
    answer = async () => Promise.reject(new Error('Filament is drying on the bed.'))
    const { el } = card(queue())
    await click(button(el, START)!)
    expect(toasts).toEqual(['Filament is drying on the bed.'])
    expect(button(el, START)!.disabled).toBe(false)
  })

  it('goes once another screen answered', () => {
    const { el } = card(queue())
    status({ ...job('printing'), vo_print_queue: queue({ entries: [CLIP], next: 'b' }) })
    expect(el.textContent).not.toContain(QUESTION)
    expect(el.textContent).toContain('3 in queue')
  })

  it('stays through a lost connection, and its buttons wait for Klipper', () => {
    const { el } = card(queue())
    act(() => printer.set((s) => ({ ...s, conn: 'closed', klippy: 'unknown' }) as typeof s))
    expect(el.textContent).toContain(QUESTION)
    expect(button(el, START)!.disabled).toBe(true)
    expect(button(el, AGAIN)!.disabled).toBe(true)
    act(() => printer.set((s) => ({ ...s, conn: 'open', klippy: 'ready' }) as typeof s))
    expect(button(el, START)!.disabled).toBe(false)
  })

  it('comes after a dry and the offer to resume, and waits for history before a print is known not to be interrupted', () => {
    const dry = { ...job('complete'), vo_bed_dry: { temperature: 50, end_time: Date.now() / 1000 + 600 } }
    const offer = { jobId: '12', filename: 'planter.gcode', layer: 8 }
    // An offer still being looked up is undefined.
    const cases: [Fields, Parameters<typeof card>[2]][] = [[dry, {}], [job('standby'), { offer }], [job('standby'), { offer: undefined }], [job('standby'), { jobs: null }]]
    for (const [state, props] of cases) {
      const view = card(queue(), state, props)
      expect(view.el.textContent).not.toContain(QUESTION)
      view.unmount()
    }
  })
})

describe('Not now', () => {
  it('leaves the next print on the card with its start, until another print ends', async () => {
    const view = card(queue())
    await click(button(view.el, 'Not now')!)
    expect(view.el.textContent).not.toContain(QUESTION)
    // The finished print's own card is back.
    expect(button(view.el, 'Done')).toBeDefined()
    await click(button(view.el, 'Plate is clear, start print')!)
    expect(sent).toEqual([['printer.vo_print_queue.start', { id: 'a' }]])
    view.unmount()
    expect(card(queue(), job('standby')).el.textContent).not.toContain(QUESTION)
    expect(card(queue(), job('complete'), { jobs: jobs('13') }).el.textContent).toContain(QUESTION)
  })

  it('names the print that starts in place of one that cannot', async () => {
    const { el } = card(queue({ entries: [{ ...STAND, missing: ['0'] }, CLIP], next: 'b' }))
    await click(button(el, 'Not now')!)
    await click(button(el, 'Plate is clear, start printclip')!)
    expect(sent).toEqual([['printer.vo_print_queue.start', { id: 'b' }]])
  })
})

describe('a short spool', () => {
  const runout = (more: Fields = {}) => ({ backup_editable: true, backup_candidates: { 2: [3] }, backup_orders: {}, ...more })

  it('warns, and saves the backup chosen before the rest of the order', async () => {
    grams.left = { 2: 58, 3: 640 }
    const { el } = card(queue(), { ...job('complete'), vo_box_runout_continue: runout({ backup_candidates: { 2: [1, 3] }, backup_orders: { 2: [0, 1] } }) })
    expect(el.textContent).toContain('1C may run out. 58 g left, needs 77 g.')
    expect(button(el, START)!.disabled).toBe(false)
    await click(button(el, 'Choose backup')!)
    expect(el.textContent).toContain('1C has 58 g of Polymaker PETG left, and stand needs 77 g.')
    const row = el.querySelector('[data-backup-slot="3"]')!
    expect(row.textContent).toContain('640 g left')
    answer = async () => 'ok'
    await click(button(row, 'Use as backup')!)
    // 1A is no longer a slot that can take over, and Klipper refuses an order with it.
    expect(sent).toEqual([['printer.gcode.script', { script: 'VO_BOX_BACKUPS SLOT=2 ORDER=3,1' }]])
    expect(el.querySelector('[role="dialog"]')).toBeNull()
  })

  it('shows a slot filled while the backup is chosen', async () => {
    grams.left = { 2: 58 }
    const { el } = card(queue(), { ...job('complete'), vo_box_runout_continue: runout({ backup_candidates: { 2: [] } }) })
    await click(button(el, 'Choose backup')!)
    expect(button(el, 'Use as backup')).toBeUndefined()
    expect(el.textContent).toContain('Put a PETG spool in an empty slot and it shows here.')
    status({ vo_box_runout_continue: runout() })
    expect(button(el, 'Use as backup')).toBeDefined()
  })

  it('names the slot that takes over in place of the warning', async () => {
    grams.left = { 2: 58, 3: 640 }
    const { el } = card(queue({ takes_over: { 2: [3] } }), { ...job('complete'), vo_box_runout_continue: runout() })
    expect(el.textContent).toContain('1D takes over if 1C runs out')
    expect(el.textContent).not.toContain('may run out')
    await click(button(el, 'Change')!)
    // The slot that takes over already has nothing to choose.
    expect(button(el.querySelector('[data-backup-slot="3"]')!, 'Use as backup')).toBeUndefined()
  })

  it('offers no backup while Klipper takes none', () => {
    grams.left = { 2: 58 }
    const { el } = card(queue(), { ...job('complete'), vo_box_runout_continue: runout({ backup_editable: false }) })
    expect(el.textContent).toContain('1C may run out.')
    expect(button(el, 'Choose backup')).toBeUndefined()
  })
})

describe('the wait for a timelapse', () => {
  const waiting = { saving: 64, waiting: { id: 'a', file: 'stand.gcode' } }

  it('shows how far it is, and starts without it or stops waiting', async () => {
    const { el } = card(queue(waiting))
    for (const text of ['Finishing the timelapse', 'stand', 'Starts when the timelapse video is done']) expect(el.textContent).toContain(text)
    expect(el.querySelector('[role="progressbar"]')!.getAttribute('aria-valuenow')).toBe('64')
    expect(el.textContent).not.toContain(QUESTION)
    await click(button(el, 'Start without the video')!)
    expect(button(el, 'Start without the video')).toBeUndefined()
    await click(button(el, 'Cancel')!)
    expect(sent).toEqual([
      ['printer.vo_print_queue.wait', { action: 'skip' }],
      ['printer.vo_print_queue.wait', { action: 'cancel' }],
    ])
  })

  it('shows with an empty queue, for a file started now', () => {
    expect(card(queue({ ...waiting, entries: [], next: null })).el.textContent).toContain('Finishing the timelapse')
  })

  it('says why the print then did not start', () => {
    const { el } = card(queue(waiting))
    status({ vo_print_queue: queue({ error: 'stand.gcode was deleted.' }) })
    expect(el.textContent).toContain('stand.gcode was deleted.')
    expect(el.textContent).toContain(QUESTION)
  })
})

describe('during a print', () => {
  const RUNNING = { ...job('printing'), virtual_sdcard: { progress: 0.5 } }

  it('shows what follows it, with why that cannot start', () => {
    const { el } = card(queue({ entries: [{ ...STAND, slots: { 0: 1 }, missing: ['0'] }, CLIP], next: 'b' }), RUNNING)
    expect(el.textContent).toContain('4 in queue')
    expect(el.textContent).toContain('1B is empty. Needs Polymaker PETG.')
    expect(el.textContent).not.toContain('Yes,')
  })

  it("warns once its spool may not last, but not when several slots feed it", () => {
    grams.left = { 0: 15 }
    const { el } = card(queue(), RUNNING)
    expect(el.textContent).toContain('1A may run out. 15 g left, needs 20 g.')
    status({ virtual_sdcard: { progress: 0.75 } })
    expect(el.textContent).not.toContain('1A may run out')
    META['planter.gcode'] = { ...META['planter.gcode'], used_extruders: [0, 1], filament_weights: [40, 40], filament_type: 'PLA;PLA' }
    box.toolMap = { 0: 0, 1: 3 } as typeof box.toolMap
    status({ virtual_sdcard: { progress: 0.1 } })
    expect(el.textContent).not.toContain('1A may run out')
    META['planter.gcode'] = PLANTER
    box.toolMap = { 0: 0 }
  })

  it('queues more of it first, and warns for that number', async () => {
    grams.left = { 0: 100 }
    const { el } = card(queue(), RUNNING)
    await click(button(el, 'Print more')!)
    expect(el.textContent).toContain('Print more of planter')
    expect(el.textContent).not.toContain('enough for')
    typeInto(el.querySelector('input[type="number"]')!, '3')
    expect(el.textContent).toContain('3 more need 120 g. 1A has 80 g left after this print, enough for 2.')
    await click(button(el, 'Print 3 more next')!)
    expect(sent).toEqual([['printer.vo_print_queue.change', { action: 'more', copies: 3 }]])
    expect(el.querySelector('[role="dialog"]')).toBeNull()
  })

  it('keeps the number when Klipper refuses, and sends none that is not one', async () => {
    const { el } = card(queue(), RUNNING)
    await click(button(el, 'Print more')!)
    const field = el.querySelector<HTMLInputElement>('input[type="number"]')!
    typeInto(field, '0')
    expect(button(el, 'Print 1 more next')!.disabled).toBe(true)
    typeInto(field, '2')
    answer = async () => Promise.reject(new Error('The queue holds 50 prints.'))
    await click(button(el, 'Print 2 more next')!)
    expect(toasts).toEqual(['The queue holds 50 prints.'])
    expect(field.value).toBe('2')
  })

  it('offers more only once Klipper has the running print recorded', () => {
    for (const last of [null, { ...LAST, file: 'clip.gcode' }]) {
      const { el, unmount } = card(queue({ last }), RUNNING)
      expect(button(el, 'Print more')).toBeUndefined()
      unmount()
    }
  })

  it('says that a scheduled print joins the queue', async () => {
    const at = new Date(2026, 11, 28, 21, 30).getTime() / 1000
    const { el } = card(null, { ...RUNNING, vo_print_schedule: { file: 'clip.gcode', at, joins_queue: true, notice: null } })
    expect(el.textContent).toContain('Another print started first, so it joins the queue Dec 28, 9:30')
    await click(button(el, 'Cancel schedule')!)
    expect(sent).toEqual([['printer.gcode.script', { script: 'VO_PRINT_SCHEDULE CANCEL=1' }]])
  })
})
