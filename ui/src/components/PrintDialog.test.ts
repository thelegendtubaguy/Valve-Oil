// @vitest-environment happy-dom
import { createElement } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, button, click, render } from '../test/dom'
import type { PrinterState } from '../state/printer'

const sent = vi.hoisted(() => [] as string[])
const toasts = vi.hoisted(() => [] as string[])
// What the printer refuses to do, and with what message.
const refuse = vi.hoisted(() => ({ start: '', gcode: '', queue: '' }))
// What went to the queue, and what it answers.
const queued = vi.hoisted(() => ({ calls: [] as [string, unknown][], answer: {} as unknown }))
const data = vi.hoisted(() => ({ printer: null as unknown as PrinterState }))
vi.mock('../state/printer', () => ({
  usePrinter: <T,>(select: (s: PrinterState) => T) => select(data.printer),
  useKlippyReady: () => data.printer.klippy === 'ready',
  runGcode: async (script: string) => {
    sent.push(script)
    if (refuse.gcode) throw new Error(refuse.gcode)
  },
  client: {
    call: async (method: string, params: unknown) => {
      queued.calls.push([method, params])
      if (refuse.queue) throw new Error(refuse.queue)
      return queued.answer
    },
    print: async () => {
      sent.push('start')
      if (refuse.start) throw new Error(refuse.start)
    },
  },
  printerNow: () => Date.now() / 1000,
}))
const CUBE = vi.hoisted(() => ({ filename: 'cube.gcode', filament_type: 'PLA', filament_colors: ['#000000'], used_extruders: [0], filament_weight_total: 14 }))
const TWO_COLORS = vi.hoisted(() => ({ filename: 'two.gcode', filament_type: 'PLA;PLA', filament_colors: ['#000000', '#ffffff'], used_extruders: [0, 1], filament_weight_total: 100 }))
const files = vi.hoisted(() => ({ metas: {} as Record<string, unknown>, rescans: [] as string[], rescanned: null as unknown }))
vi.mock('../state/files', () => ({
  fetchMeta: async (name: string) => files.metas[name] ?? null,
  rescanMeta: async (name: string) => (files.rescans.push(name), files.rescanned),
  useFilesMeta: () => files.metas,
  useGcodesFile: (name: string | null) => name,
  thumbnailUrl: () => null,
  deleteItem: async () => {},
}))
const box = vi.hoisted(() => ({ enabled: true, slots: [] as unknown[] }))
vi.mock('../state/box', async () => {
  const { QIDI_BOX_EXTERNAL_SLOT } = await vi.importActual<typeof import('../qidi/qidi-box')>('../qidi/qidi-box')
  return { QIDI_BOX_EXTERNAL_SLOT, useBox: () => ({ boxCount: 1, enabled: box.enabled, slots: box.slots, toolheadFilament: true, toolMap: { 0: 2 } }) }
})
const left = vi.hoisted(() => ({ value: undefined as number | undefined, grams: {} as Record<number, number> }))
vi.mock('./spoolman/slot-left', () => ({ useSlotLeft: (slot: number) => (slot === 2 ? left.value : undefined), useSlotGrams: () => left.grams }))
// What went to vo-peers for another printer's print.
const takes = vi.hoisted(() => [] as unknown[][])
vi.mock('../state/peers', () => ({ otherPicture: (id: string, print: { id: string }) => `/picture/${id}/${print.id}`, takePrint: async (...args: unknown[]) => void takes.push(args) }))
vi.mock('./toast', async () => {
  const real = await vi.importActual<typeof import('./toast')>('./toast')
  return { ...real, toast: (...[text, tone]: Parameters<typeof real.toast>) => (toasts.push(text), real.toast(text, tone)) }
})

import { PRINT_CHOICE_CLEAR } from '../state/print-choice'
import { printQueue } from '../state/print-queue'
import { PrintDialog } from './PrintDialog'
import { Toasts } from './toast'

// 2026-12-20 14:25 in the test's time zone; Later starts on 15:00.
const NOW = new Date(2026, 11, 20, 14, 25)
const NEXT_HOUR = new Date(2026, 11, 20, 15, 0).getTime() / 1000

function printer(status: Record<string, unknown> = {}, objects = ['vo_print_schedule']) {
  data.printer = {
    conn: 'open', klippy: 'ready', objects, console: [], commands: [],
    status: { print_stats: { state: 'standby', filename: '' }, save_variables: { variables: {} }, vo_print_schedule: { file: '', at: null, notice: null }, ...status },
  } as unknown as PrinterState
}

const slot = (index: number, label: string, color: string) => ({ index, label, present: true, filamentId: null, name: 'QIDI PLA', type: 'PLA', vendor: 'QIDI', colors: [color.toUpperCase()], gradient: false, minTemp: null, maxTemp: null, boxMaxTemp: null, reading: false })
const BLACK = slot(2, '1C', '#000000')
const WHITE = slot(3, '1D', '#ffffff')

const PLA = { type: 'PLA', name: 'QIDI PLA', vendor: 'QIDI', colors: ['#000000'] }
/** A queued print as Klipper reports it. */
const listed = (changes: Record<string, unknown> = {}) => ({ id: 'a1', file: 'cube.gcode', copies: 1, slots: { 0: 2 }, filaments: { 0: PLA }, missing: [], problem: '', mesh_profile: null, polar_cooler: null, ...changes })
const queueStatus = (...entries: unknown[]) => ({ entries, next: null, last: null, saving: null, waiting: null, error: '', takes_over: {} })
/** A printer with the queue, holding `entries`. */
const withQueue = (entries: unknown[] = [], status: Record<string, unknown> = {}, objects = ['vo_print_schedule', 'vo_print_queue']) => printer({ vo_print_queue: queueStatus(...entries), ...status }, objects)
const PRINTING = { print_stats: { state: 'printing', filename: 'other.gcode' } }

const settle = () => act(async () => void (await new Promise((done) => setTimeout(done))))
const onClose = vi.fn()
let shown: (() => void) | null = null
/** Shows the dialog again, for a change of what the printer reports. */
let again: () => void = () => {}
async function dialog({ filename = 'cube.gcode', plate, edit = false, other }: { filename?: string; plate?: number; edit?: boolean; other?: Parameters<typeof PrintDialog>[0]['other'] } = {}) {
  // One dialog at a time, as the page shows it.
  shown?.()
  const entry = edit ? printQueue(data.printer.status.vo_print_queue)!.entries[0] : undefined
  const node = () => createElement(PrintDialog, { filename, plate, entry, other, onClose })
  const { container, rerender, unmount } = render(node())
  shown = unmount
  again = () => rerender(node())
  // The file's metadata arrives, read again where it lacks something.
  await settle()
  return container.ownerDocument.body
}

/** Types into a native input, as the browser does. */
function type(input: HTMLInputElement, value: string) {
  act(() => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, value)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

const input = (el: HTMLElement, kind: 'date' | 'time' | 'number') => el.querySelector<HTMLInputElement>(`input[type=${kind}]`)!

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(NOW)
  sent.length = 0
  toasts.length = 0
  refuse.start = refuse.gcode = refuse.queue = ''
  queued.calls.length = takes.length = 0
  queued.answer = { id: 'new' }
  files.metas = { 'cube.gcode': CUBE }
  files.rescans.length = 0
  files.rescanned = null
  box.enabled = true
  box.slots = [BLACK]
  left.grams = {}
  location.hash = ''
  onClose.mockReset()
  printer()
})
afterEach(() => {
  vi.useRealTimers()
  shown = null
})

describe('print dialog slots', () => {
  // The filament's highlight is a wedge on a used spool and a whole circle on a full one.
  const drawn = (el: HTMLElement) => button(el, '1CQIDI PLA')!.querySelector('svg [fill^="url"]')!.tagName.toLowerCase()

  it("draws what's left on each slot's spool", async () => {
    left.value = 0.25
    expect(drawn(await dialog())).toBe('path')
    left.value = undefined
    expect(drawn(await dialog())).toBe('circle')
  })
})

describe('a file with several plates', () => {
  const TOY = {
    ...CUBE, filename: 'toy.gcode.3mf', estimated_time: 3600, filament_type: 'PLA;PLA', filament_colors: ['#000000', '#ffffff'], used_extruders: [0], filament_weights: [10],
    vo_plates: [{ index: 1, estimated_time: 3600, used_extruders: [0], filament_weights: [10] }, { index: 2, estimated_time: 7200, used_extruders: [1], filament_weights: [0, 20] }],
  }
  beforeEach(() => {
    files.metas = { 'toy.gcode.3mf': TOY }
    box.slots = [BLACK, WHITE]
    withQueue()
  })

  it("asks for every plate's filaments, and says that the other plates go in the queue", async () => {
    const el = await dialog({ filename: 'toy.gcode.3mf' })
    expect(el.textContent).toContain('toy · 2 plates')
    expect(el.textContent).toContain('3 h')
    expect(el.textContent).toContain('T0 · PLA')
    expect(el.textContent).toContain('T1 · PLA')
    expect(el.textContent).toContain('The other one goes in the queue.')
    await click(button(el, 'Start print')!)
    // Klipper queues the others as the print starts.
    expect(sent.at(-1)).toBe('start')
  })

  it('prints one plate alone when the last one is printed again', async () => {
    queued.answer = { waiting: false }
    const el = await dialog({ filename: 'toy.gcode.3mf', plate: 2 })
    expect(el.textContent).toContain('toy · Plate 2')
    expect(el.textContent).not.toContain('T0')
    expect(button(el, 'Later')).toBeUndefined()
    await click(button(el, 'Start print')!)
    expect(sent).toEqual([])
    expect(queued.calls).toEqual([['printer.vo_print_queue.start', { file: 'toy.gcode.3mf', plateindex: 2, slots: { 1: 3 }, copies: 1, ...NO_CHOICE }]])
  })
})

describe('print dialog Later', () => {
  it('starts on Now, and Later offers a date and time from the next whole hour', async () => {
    const el = await dialog()
    expect(button(el, 'Now')?.getAttribute('aria-pressed')).toBe('true')
    expect(button(el, 'Start print')).toBeDefined()
    expect(el.querySelector('input[type=date]')).toBeNull()
    await click(button(el, 'Later')!)
    expect(input(el, 'date').value).toBe('2026-12-20')
    expect(input(el, 'date').min).toBe('2026-12-20')
    expect(input(el, 'date').max).toBe('2026-12-27')
    expect(input(el, 'time').value).toBe('15:00')
    expect(button(el, 'Start print')).toBeUndefined()
    expect(button(el, 'Schedule')?.disabled).toBe(false)
  })

  it("schedules with one line carrying the slots, without saving them or sending the print's choices now", async () => {
    const el = await dialog()
    await click(button(el, 'Later')!)
    await click(button(el, 'Schedule')!)
    expect(sent).toEqual([`VO_PRINT_SCHEDULE FILE="cube.gcode" AT=${NEXT_HOUR} SLOTS=0:2`])
    expect(toasts).toEqual([`cube will start ${new Date(NEXT_HOUR * 1000).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })}.`])
    expect(onClose).toHaveBeenCalled()
  })

  it('turns Schedule off for a time that has passed or is more than 7 days ahead', async () => {
    const el = await dialog()
    await click(button(el, 'Later')!)
    type(input(el, 'time'), '14:00')
    expect(button(el, 'Schedule')?.disabled).toBe(true)
    type(input(el, 'date'), '2026-12-27')
    expect(button(el, 'Schedule')?.disabled).toBe(false)
    type(input(el, 'time'), '14:30')
    expect(button(el, 'Schedule')?.disabled).toBe(true)
    type(input(el, 'time'), '')
    expect(button(el, 'Schedule')?.disabled).toBe(true)
  })

  it('says which scheduled print a new one replaces', async () => {
    printer({ vo_print_schedule: { file: 'old/benchy.gcode', at: NEXT_HOUR + 7200, notice: null } })
    const el = await dialog()
    expect(el.textContent).not.toContain('Replaces')
    await click(button(el, 'Later')!)
    expect(el.textContent).toContain('Replaces benchy, scheduled for')
  })

  it('is offered only where Start is, on a printer that can schedule', async () => {
    for (const state of ['printing', 'paused']) {
      printer({ print_stats: { state, filename: 'other.gcode' } })
      const el = await dialog()
      expect(button(el, 'Later')).toBeUndefined()
      expect(button(el, 'Start print')).toBeUndefined()
    }
    printer({ vo_bed_dry: { temperature: 70, end_time: NOW.getTime() / 1000 + 3600 } })
    let el = await dialog()
    expect(button(el, 'Later')).toBeUndefined()
    expect(button(el, 'Start print')).toBeUndefined()
    printer({}, [])
    el = await dialog()
    expect(button(el, 'Later')).toBeUndefined()
    expect(button(el, 'Start print')).toBeDefined()
  })
})

describe('a print that does not start', () => {
  /** The errors shown as toasts now. */
  const errors = () => [...render(createElement(Toasts)).container.querySelectorAll('[role=alert]')].map((e) => e.textContent)

  it('says why, takes the choice for this print back, and leaves the dialog ready to try again', async () => {
    refuse.start = 'Klipper is busy'
    printer({ bed_mesh: { profiles: { smooth: {} } } })
    const el = await dialog()
    const mesh = el.querySelector('select')!
    act(() => {
      mesh.value = 'smooth'
      mesh.dispatchEvent(new Event('change', { bubbles: true }))
    })
    await click(button(el, 'Start print')!)
    expect(sent).toHaveLength(3)
    expect(sent[0]).toContain('smooth')
    expect(sent.slice(1)).toEqual(['start', PRINT_CHOICE_CLEAR])
    expect(errors()).toEqual(['Klipper is busy'])
    expect(onClose).not.toHaveBeenCalled()
    expect(button(el, 'Start print')!.disabled).toBe(false)

    refuse.start = ''
    await click(button(el, 'Start print')!)
    expect(toasts.at(-1)).toBe('Printing cube')
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it("doesn't start a print whose slots the printer refuses", async () => {
    refuse.gcode = 'Slot 1C is empty'
    const el = await dialog()
    await click(button(el, 'Start print')!)
    expect(sent).toHaveLength(1)
    expect(sent).not.toContain('start')
    expect(errors()).toContain('Slot 1C is empty')
    expect(onClose).not.toHaveBeenCalled()
    expect(button(el, 'Start print')!.disabled).toBe(false)
  })

  it('says why a print could not be scheduled, and leaves the dialog ready to try again', async () => {
    refuse.gcode = 'Too many scheduled'
    const el = await dialog()
    await click(button(el, 'Later')!)
    await click(button(el, 'Schedule')!)
    expect(errors()).toContain('Too many scheduled')
    expect(onClose).not.toHaveBeenCalled()
    expect(button(el, 'Schedule')!.disabled).toBe(false)
  })
})

/** The Start choice's options, none when there is no choice. */
const choices = (el: HTMLElement) => [...el.querySelectorAll('[role=group][aria-label=Start] button')].map((b) => b.textContent)
const slotButton = (el: HTMLElement, label: string) => button(el, `${label}QIDI PLA`)!
const picked = (el: HTMLElement) => [...el.querySelectorAll('.choice[aria-pressed=true]')].map((b) => b.textContent)
const change = (params: Record<string, unknown>) => ['printer.vo_print_queue.change', params]
const NO_CHOICE = { mesh_profile: null, polar_cooler: null }

describe('print dialog Queue', () => {
  it('is offered beside Now and Later while a print can start', async () => {
    withQueue()
    const el = await dialog()
    expect(choices(el)).toEqual(['Now', 'Later', 'Queue'])
    expect(button(el, 'Start print')).toBeDefined()
    await click(button(el, 'Queue')!)
    expect(button(el, 'Start print')).toBeUndefined()
    expect(input(el, 'date')).toBeNull()
    await click(button(el, 'Add to queue')!)
    expect(queued.calls).toEqual([change({ action: 'add', file: 'cube.gcode', slots: { 0: 2 }, copies: 1, ...NO_CHOICE })])
    expect(sent).toEqual([])
    expect(toasts).toEqual(['cube is in the queue'])
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('is offered without Later on a printer that can only queue', async () => {
    withQueue([], {}, ['vo_print_queue'])
    expect(choices(await dialog())).toEqual(['Now', 'Queue'])
  })

  it('is the only action while a print runs, is paused, or filament dries on the bed', async () => {
    const drying = { vo_bed_dry: { temperature: 70, end_time: NOW.getTime() / 1000 + 3600 } }
    for (const status of [PRINTING, { print_stats: { state: 'paused', filename: 'other.gcode' } }, drying]) {
      withQueue([], status)
      const el = await dialog()
      expect(choices(el)).toEqual([])
      expect(button(el, 'Start print')).toBeUndefined()
      expect(button(el, 'Add to queue')!.disabled).toBe(false)
      expect(input(el, 'number').value).toBe('1')
    }
  })

  it("doesn't turn Add to queue into Start print when the running print ends", async () => {
    withQueue([], PRINTING)
    const el = await dialog()
    withQueue()
    again()
    expect(button(el, 'Start print')).toBeUndefined()
    expect(button(el, 'Add to queue')).toBeDefined()
    expect(choices(el)).toEqual(['Now', 'Later', 'Queue'])
    await click(button(el, 'Now')!)
    expect(button(el, 'Start print')).toBeDefined()
  })

  it('takes a filament without a slot, which Now and Later wait for', async () => {
    withQueue()
    const el = await dialog()
    await click(slotButton(el, '1C'))
    expect(button(el, 'Start print')!.disabled).toBe(true)
    expect(el.textContent).toContain('Choose a Box slot or the external spool')
    await click(button(el, 'Later')!)
    expect(button(el, 'Schedule')!.disabled).toBe(true)
    await click(button(el, 'Queue')!)
    expect(el.textContent).not.toContain('Choose a Box slot or the external spool')
    await click(button(el, 'Add to queue')!)
    expect(queued.calls).toEqual([change({ action: 'add', file: 'cube.gcode', slots: { 0: null }, copies: 1, ...NO_CHOICE })])
  })

  it('queues Box slots while the running print has the Box off for its external spool', async () => {
    box.enabled = false
    withQueue([], { ...PRINTING, save_variables: { variables: { vo_box_off_for_external_tool: 1 } } })
    const el = await dialog()
    expect(picked(el)).toEqual(['1CQIDI PLA'])
    await click(button(el, 'Add to queue')!)
    expect(queued.calls[0][1]).toMatchObject({ slots: { 0: 2 } })
  })

  it('queues no slots with the Box off', async () => {
    box.enabled = false
    withQueue([], PRINTING)
    await click(button(await dialog(), 'Add to queue')!)
    expect(queued.calls[0][1]).toMatchObject({ slots: {} })
  })

  it("says why the printer refused, and leaves the dialog ready to try again", async () => {
    refuse.queue = 'The queue holds 50 prints.'
    withQueue([], PRINTING)
    const el = await dialog()
    await click(button(el, 'Add to queue')!)
    expect(render(createElement(Toasts)).container.textContent).toContain('The queue holds 50 prints.')
    expect(toasts).not.toContain('cube is in the queue')
    expect(onClose).not.toHaveBeenCalled()
    expect(button(el, 'Add to queue')!.disabled).toBe(false)
  })
})

describe('a file for another nozzle size', () => {
  const HOTENDS = { supported: true, hotend: 'bimetal-0.4', hotends: [0.4, 0.6].map((size) => ({ id: `bimetal-${size}`, type: 'bimetal', name: 'Bimetal', size, own: false })) }
  const NOTICE = 'This file is for a 0.6 mm nozzle, and the hotend is set to Bimetal 0.4 mm.'

  it('is said with the way to change the hotend, and starts all the same', async () => {
    files.metas['cube.gcode'] = { ...CUBE, nozzle_diameter: 0.6 }
    printer({ vo_pressure_curve: HOTENDS })
    const el = await dialog()
    expect(el.textContent).toContain(NOTICE)
    await click(button(el, 'Change')!)
    await click(document.querySelector<HTMLButtonElement>('[aria-label="Bimetal 0.6 mm"]')!)
    expect(sent).toEqual(['VO_HOTEND SET=bimetal-0.6'])
    await click(button(el, 'Start print')!)
    expect(sent).toContain('start')
  })

  it("isn't said for the fitted size, a file without one, or a printer that measures nothing", async () => {
    for (const [nozzle_diameter, status] of [[0.4, HOTENDS], [undefined, HOTENDS], [0.6, { ...HOTENDS, supported: false }]] as const) {
      files.metas['cube.gcode'] = { ...CUBE, nozzle_diameter }
      printer({ vo_pressure_curve: status })
      expect((await dialog()).textContent).not.toContain('nozzle')
    }
  })
})

describe('print dialog copies', () => {
  it('starts one copy as it does without the queue', async () => {
    withQueue([listed({ file: 'other.gcode' })])
    const el = await dialog()
    await click(button(el, 'Start print')!)
    expect(sent).toHaveLength(2)
    expect(sent[0]).toContain('value_t0')
    expect(sent[1]).toBe('start')
    expect(queued.calls).toEqual([])
    expect(toasts).toEqual(['Printing cube'])
  })

  it('starts one of several, and says that the others go in the queue', async () => {
    queued.answer = { waiting: false }
    withQueue()
    const el = await dialog()
    expect(el.textContent).not.toContain('in the queue.')
    type(input(el, 'number'), '2')
    expect(el.textContent).toContain('The other one goes in the queue.')
    type(input(el, 'number'), '4')
    expect(el.textContent).toContain('The other 3 go in the queue.')
    await click(button(el, 'Start print')!)
    expect(sent).toEqual([])
    expect(queued.calls).toEqual([['printer.vo_print_queue.start', { file: 'cube.gcode', slots: { 0: 2 }, copies: 4, ...NO_CHOICE }]])
    expect(toasts).toEqual(['Printing cube'])
    expect(location.hash).toBe('#/home')
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it("goes Home without saying it prints while it waits for the timelapse", async () => {
    queued.answer = { waiting: true }
    withQueue()
    const el = await dialog()
    type(input(el, 'number'), '2')
    await click(button(el, 'Start print')!)
    expect(toasts).toEqual([])
    expect(location.hash).toBe('#/home')
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('stays open when the start is refused', async () => {
    refuse.queue = 'A print is already running.'
    withQueue()
    const el = await dialog()
    type(input(el, 'number'), '2')
    await click(button(el, 'Start print')!)
    expect(onClose).not.toHaveBeenCalled()
    expect(location.hash).toBe('')
  })

  it('go in the queue, and a number out of range waits', async () => {
    withQueue([], PRINTING)
    const el = await dialog()
    for (const wrong of ['', '0', '101', '1.5']) {
      type(input(el, 'number'), wrong)
      expect(button(el, 'Add to queue')!.disabled).toBe(true)
    }
    type(input(el, 'number'), '100')
    expect(el.textContent).not.toContain('go in the queue.')
    await click(button(el, 'Add to queue')!)
    expect(queued.calls[0][1]).toMatchObject({ action: 'add', copies: 100 })
  })

  it("aren't asked for with Later, which schedules as before", async () => {
    withQueue()
    const el = await dialog()
    type(input(el, 'number'), '3')
    await click(button(el, 'Later')!)
    expect(input(el, 'number')).toBeNull()
    await click(button(el, 'Schedule')!)
    expect(sent).toEqual([`VO_PRINT_SCHEDULE FILE="cube.gcode" AT=${NEXT_HOUR} SLOTS=0:2`])
    expect(queued.calls).toEqual([])
  })

  it("aren't asked for on a printer without the queue", async () => {
    const el = await dialog()
    expect(choices(el)).toEqual(['Now', 'Later'])
    expect(input(el, 'number')).toBeNull()
  })
})

describe('print dialog for a queued print', () => {
  it('opens with its slots, mesh, and copies, and saves what changed', async () => {
    box.slots = [BLACK, WHITE]
    withQueue([listed({ slots: { 0: 3 }, copies: 3, mesh_profile: 'smooth' })], { bed_mesh: { profiles: { smooth: {}, textured: {} } } })
    const el = await dialog({ edit: true })
    expect(picked(el)).toEqual(['1DQIDI PLA'])
    expect(el.querySelector('select')!.value).toBe('smooth')
    expect(input(el, 'number').value).toBe('3')
    expect(choices(el)).toEqual([])
    expect(button(el, 'Hold to delete')).toBeUndefined()
    expect(button(el, 'Start print')).toBeUndefined()
    expect(button(el, 'Add to queue')).toBeUndefined()
    await click(slotButton(el, '1C'))
    type(input(el, 'number'), '5')
    await click(button(el, 'Save')!)
    expect(queued.calls).toEqual([change({ action: 'edit', id: 'a1', slots: { 0: 2 }, copies: 5, mesh_profile: 'smooth', polar_cooler: null })])
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('opens with its polar cooler', async () => {
    withQueue([listed({ polar_cooler: 1 })], {}, ['vo_print_queue', 'output_pin polar_cooler'])
    const el = await dialog({ edit: true })
    expect(el.querySelector('[aria-label="Polar cooler"]')!.getAttribute('aria-checked')).toBe('true')
    await click(button(el, 'Save')!)
    expect(queued.calls[0][1]).toMatchObject({ polar_cooler: 1 })
  })

  it('chooses no slot for a filament that is not loaded any more', async () => {
    withQueue([listed({ missing: ['0'] })], PRINTING)
    const el = await dialog({ edit: true })
    expect(picked(el)).toEqual([])
    await click(button(el, 'Save')!)
    expect(queued.calls[0][1]).toMatchObject({ slots: { 0: null } })
  })

  it('matches the slots again for a file that was uploaded again', async () => {
    box.slots = [BLACK, WHITE]
    withQueue([listed({ slots: { 0: 3 }, problem: 'file_changed' })])
    expect(picked(await dialog({ edit: true }))).toEqual(['1CQIDI PLA'])
  })

  it('leaves the copies to the queue unless they were changed', async () => {
    withQueue([listed({ copies: 3 })])
    const el = await dialog({ edit: true })
    // Another UI started one.
    withQueue([listed({ copies: 2 })], PRINTING)
    again()
    expect(input(el, 'number').value).toBe('2')
    await click(button(el, 'Save')!)
    expect(queued.calls[0][1]).not.toHaveProperty('copies')
  })

  it('closes with nothing sent once the print leaves the queue', async () => {
    withQueue([listed()])
    await dialog({ edit: true })
    expect(onClose).not.toHaveBeenCalled()
    withQueue([])
    again()
    expect(onClose).toHaveBeenCalled()
    expect(queued.calls).toEqual([])
  })
})

describe('print dialog short spool', () => {
  it('follows the copies as they are typed, and blocks nothing', async () => {
    left.grams = { 2: 45 }
    withQueue()
    const el = await dialog()
    expect(el.textContent).not.toContain('g left')
    type(input(el, 'number'), '4')
    expect(el.textContent).toContain('4 copies need 56 g. 1C has 45 g left, enough for 3.')
    expect(button(el, 'Start print')!.disabled).toBe(false)
    type(input(el, 'number'), '3')
    expect(el.textContent).not.toContain('g left')
  })

  it('counts the running print and the queue ahead of a print that is added', async () => {
    left.grams = { 2: 96 }
    files.metas = { 'cube.gcode': CUBE, 'other.gcode': { ...CUBE, filename: 'other.gcode', filament_weight_total: 60 } }
    withQueue([listed({ file: 'other.gcode', copies: 1 })], { ...PRINTING, virtual_sdcard: { progress: 0.5 } })
    const el = await dialog()
    expect(el.textContent).toContain('1C has 96 g left. This print and the ones before it need 104 g.')
    expect(button(el, 'Add to queue')!.disabled).toBe(false)
  })

  it('counts a print started now before the queue', async () => {
    left.grams = { 2: 20 }
    files.metas = { 'cube.gcode': CUBE, 'other.gcode': { ...CUBE, filename: 'other.gcode' } }
    withQueue([listed({ file: 'other.gcode' })])
    const el = await dialog()
    expect(el.textContent).not.toContain('g left')
    await click(button(el, 'Queue')!)
    expect(el.textContent).toContain('1C has 20 g left. This print and the ones before it need 28 g.')
  })

  it("counts a queued print once, with the copies it's given", async () => {
    left.grams = { 2: 20 }
    withQueue([listed()])
    const el = await dialog({ edit: true })
    expect(el.textContent).not.toContain('g left')
    type(input(el, 'number'), '2')
    expect(el.textContent).toContain('2 copies need 28 g. 1C has 20 g left, enough for 1.')
  })
})

describe('the weight of each filament', () => {
  it('is read again once for a file with several, and keeps the slots picked meanwhile', async () => {
    box.slots = [BLACK, WHITE]
    left.grams = { 2: 10 }
    files.metas = { 'two.gcode': TWO_COLORS }
    let finish: (meta: unknown) => void = () => {}
    files.rescanned = new Promise((done) => (finish = done))
    withQueue()
    const el = await dialog({ filename: 'two.gcode' })
    expect(files.rescans).toEqual(['two.gcode'])
    expect(picked(el)).toEqual(['1CQIDI PLA', '1DQIDI PLA'])
    await click([...el.querySelectorAll<HTMLElement>('.choice[aria-pressed=true]')][1])
    expect(picked(el)).toEqual(['1CQIDI PLA'])
    finish({ ...TWO_COLORS, filament_weights: [40, 60] })
    await settle()
    expect(picked(el)).toEqual(['1CQIDI PLA'])
    expect(el.textContent).toContain('1C may run out. 10 g left, needs 40 g.')
    await dialog({ filename: 'two.gcode' })
    expect(files.rescans).toEqual(['two.gcode'])
  })

  it("isn't read again for a file with one filament, or one that has it", async () => {
    files.metas = { 'cube.gcode': CUBE, 'known.gcode': { ...TWO_COLORS, filament_weights: [40, 60] } }
    withQueue()
    await dialog()
    await dialog({ filename: 'known.gcode' })
    expect(files.rescans).toEqual([])
  })
})

describe('another printer’s print', () => {
  const RED = { ...PLA, colors: ['#D32F2F'] }
  const from = (...filaments: object[]) => ({
    printer: { id: 'g', name: 'Garage', model: 'Max 4', address: '', online: true, state: 'printing' as const, progress: 0.4, color: null, updateNeeded: null, queue: { count: 1, rev: '1' } },
    print: { id: 'a1', file: 'far.gcode', copies: 3, filaments: Object.fromEntries(filaments.map((f, i) => [i, f])) as Record<number, typeof RED>, meta: { ...TWO_COLORS, filename: 'far.gcode', estimated_time: 3600 }, picture: true },
  })
  const HERE = 'Plate is clear, print here'
  const free = (more: Record<string, unknown> = {}) => printer({ vo_print_queue: { ...queueStatus(), plate: 'word' }, ...more }, ['vo_print_schedule', 'vo_print_queue'])

  it('has what came with it, and only what this printer chooses', async () => {
    free()
    const el = await dialog({ filename: 'far.gcode', other: from(PLA) })
    for (const text of ['far', '1 h', 'From Garage', 'Bed mesh']) expect(el.textContent).toContain(text)
    expect(el.querySelector('img')?.getAttribute('src')).toBe('/picture/g/a1')
    for (const text of ['Later', 'Hold to delete', 'Start print']) expect(button(el, text)).toBeUndefined()
    expect(input(el, 'number')).toBeNull()
  })

  it('is sent with this printer’s slots and the word its plate was confirmed for', async () => {
    free()
    box.slots = [WHITE, BLACK]
    const el = await dialog({ filename: 'far.gcode', other: from(PLA) })
    await click(button(el, HERE)!)
    expect(takes).toEqual([['g', expect.objectContaining({ id: 'a1', file: 'far.gcode' }), { slots: { 0: 2 }, mesh: null, polarCooler: null, plate: 'word' }]])
    expect([sent, queued.calls]).toEqual([[], []])
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('waits for the operator to pick a slot for a filament that isn’t loaded', async () => {
    free()
    const el = await dialog({ filename: 'far.gcode', other: from(RED) })
    expect(button(el, HERE)!.disabled).toBe(true)
    expect(el.textContent).toContain('Choose a Box slot or the external spool for every filament.')
    await click([...el.querySelectorAll<HTMLButtonElement>('.choice')].find((b) => b.textContent?.includes('1C'))!)
    await click(button(el, HERE)!)
    expect(takes[0][2]).toMatchObject({ slots: { 0: 2 } })
  })

  it('prints every tool from the external spool with the Box off', async () => {
    free()
    box.enabled = false
    const el = await dialog({ filename: 'far.gcode', other: from(PLA, RED) })
    await click(button(el, HERE)!)
    expect(takes[0][2]).toMatchObject({ slots: { 0: 16, 1: 16 } })
  })

  it('can’t start once a print runs here', async () => {
    free(PRINTING)
    expect(button(await dialog({ filename: 'far.gcode', other: from(PLA) }), HERE)).toBeUndefined()
  })
})
