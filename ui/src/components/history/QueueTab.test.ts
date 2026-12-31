// @vitest-environment happy-dom
import { createElement } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, button, click, render } from '../../test/dom'

vi.stubGlobal('location', { search: '', origin: 'http://localhost', protocol: 'http:', host: 'localhost', pathname: '/valve-oil/', hash: '' })

const META: Record<string, object> = vi.hoisted(() => ({
  'stand.gcode': { filename: 'stand.gcode', estimated_time: 17160, filament_weight_total: 122, filament_weights: [122] },
  'clip.gcode': { filename: 'clip.gcode', estimated_time: 2280, filament_weight_total: 14, filament_weights: [14] },
  'hook.gcode': { filename: 'hook.gcode', estimated_time: 4320, filament_weight_total: 41, filament_weights: [41] },
}))
vi.mock('../../state/files', async (original) => ({
  ...(await original<typeof import('../../state/files')>()),
  useFiles: () => Object.keys(META).map((path, i) => ({ path, modified: 100 - i, size: 1 })),
  useGcodesFile: (name: string | null) => name,
  useFileMeta: (name: string | null) => (name ? (META[name] ?? null) : null),
  useFilesMeta: () => META,
}))
const grams = vi.hoisted(() => ({ left: {} as Record<number, number> }))
vi.mock('../spoolman/slot-left', () => ({ useSlotLeft: () => undefined, useSlotGrams: () => grams.left }))
const box = vi.hoisted(() => ({ boxCount: 1, enabled: true, toolMap: { 0: 0 }, slots: [] as object[] }))
vi.mock('../../state/box', async (original) => ({ ...(await original<typeof import('../../state/box')>()), useBox: () => box }))
vi.mock('../PrintDialog', () => ({ PrintDialog: ({ filename, entry }: { filename: string; entry?: { id: string } }) => createElement('div', { 'data-dialog': filename, 'data-entry': entry?.id }) }))
const added = vi.hoisted(() => [] as string[][])
vi.mock('../files/queue', () => ({ queueFiles: async (files: string[]) => void added.push(files) }))
const answers = vi.hoisted(() => ({ confirm: true }))
vi.mock('../ui', async (original) => ({ ...(await original<typeof import('../ui')>()), confirm: async () => answers.confirm }))
const toasts = vi.hoisted(() => [] as string[])
vi.mock('../toast', () => ({
  attempt: async (run: () => Promise<unknown>) => run().catch((e: Error) => void toasts.push(e.message)),
  toast: (text: string) => void toasts.push(text),
}))

const { client, printer } = await import('../../state/printer')
const { QueueTab } = await import('./QueueTab')

type Fields = Record<string, unknown>
const entry = (id: string, file: string, slot: number, more: Fields = {}) => ({
  id, file, copies: 1, slots: { 0: slot }, missing: [], problem: '', mesh_profile: null, polar_cooler: null,
  filaments: { 0: { type: 'PETG', name: 'PETG', vendor: 'Polymaker', colors: ['#F2803A'] } },
  ...more,
})
const STAND = entry('a', 'stand.gcode', 0)
const CLIP = entry('b', 'clip.gcode', 1, { copies: 3 })
const HOOK = entry('c', 'hook.gcode', 2)
const queue = (entries: object[]) => ({ entries, next: 'a', last: null, saving: null, waiting: null, error: '', takes_over: {} })

/** What was sent to Klipper, and how it answers: at once, or once the test lets it. */
let sent: [string, Fields][] = []
let answer: () => Promise<unknown> = async () => ({ id: 'a' })

const status = (change: Fields) => act(() => printer.set((s) => ({ ...s, status: { ...s.status, ...change } as typeof s.status })))
function tab(entries: object[] = [STAND, CLIP, HOOK], more: Fields = {}) {
  printer.set((s) => ({ ...s, conn: 'open', klippy: 'ready', status: { vo_print_queue: queue(entries), ...more } as unknown as typeof s.status }))
  return render(createElement(QueueTab)).container
}
const named = (el: ParentNode, label: string) => el.querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`)
/** The names of the rows' files, in order. */
const rows = (el: ParentNode) => [...el.querySelectorAll('[title$=".gcode"]')].map((e) => e.textContent)
const press = (el: HTMLElement, key: string) => act(async () => void el.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })))
async function choose(el: HTMLElement, name: string, item: string) {
  await click(named(el, `Actions for ${name}`)!)
  await click(button(document.body, item)!)
}
const items = () => [...document.body.querySelectorAll('[role="menuitem"]')].map((e) => e.textContent?.trim())

beforeEach(() => {
  toasts.length = added.length = 0
  sent = []
  answer = async () => ({ id: 'a' })
  answers.confirm = true
  grams.left = {}
  box.boxCount = 1
  box.slots = [0, 1, 2].map((index) => ({ index, label: `1${'ABC'[index]}`, present: true, name: 'PETG', type: 'PETG', vendor: 'Polymaker', colors: ['#F2803A'], gradient: false, reading: false }))
  vi.spyOn(client, 'call').mockImplementation(((method: string, params: Fields) => {
    if (!method.startsWith('printer.')) return new Promise(() => {})
    sent.push([method, params])
    return answer()
  }) as typeof client.call)
})

describe('the queued prints', () => {
  it('are in order, with their copies, one copy’s time and grams, and the totals of them all', () => {
    const el = tab()
    expect(rows(el)).toEqual(['stand', 'clip×3', 'hook'])
    expect(el.textContent).toContain('4 h 46 m · 122 g')
    expect(el.textContent).toContain('38 min · 14 g')
    expect(el.textContent).toContain('5 prints · 7 h 52 m')
  })

  it('say why one can’t start, or that its spool may run out', () => {
    grams.left = { 2: 10 }
    box.slots = box.slots.map((s, i) => (i === 1 ? { ...s, present: false } : s))
    const el = tab([entry('a', 'stand.gcode', 0, { problem: 'file_changed' }), entry('b', 'clip.gcode', 1, { missing: ['0'] }), HOOK])
    for (const text of ['The file was uploaded again. Choose its slots.', '1B is empty. Needs Polymaker PETG.', '1C may run out']) expect(el.textContent).toContain(text)
  })

  it('are none until one is added', () => {
    const el = tab([])
    expect(el.textContent).toContain('No prints in the queue.')
    expect(button(el, 'Remove all')).toBeUndefined()
  })
})

describe('a copy another printer is taking', () => {
  const away = (take: string, file: string, place: number) => ({ take, id: 'x', file, printer: 'g', name: 'Garage', place, filaments: {} })
  const withAway = (entries: object[], ...copies: object[]) => tab(entries, { vo_print_queue: { ...queue(entries), away: copies } })

  it('keeps its place, says where it goes, and can be taken back', async () => {
    const el = withAway([STAND, CLIP], away('t1', 'hook.gcode', 1), away('t2', 'clip.gcode', 2))
    expect(rows(el)).toEqual(['stand', 'hook', 'clip×3', 'clip'])
    expect(el.textContent).toContain('Going to Garage')
    await click(button(el, 'Take back')!)
    expect(sent).toEqual([['printer.vo_print_queue.change', { action: 'give_back', take: 't1' }]])
  })

  it('shows without any other print, and isn’t counted', () => {
    const el = withAway([], away('t1', 'hook.gcode', 0))
    expect(rows(el)).toEqual(['hook'])
    expect(el.textContent).not.toContain('No prints in the queue.')
    expect(withAway([STAND], away('t1', 'hook.gcode', 0)).textContent).toContain('1 print ·')
  })
})

describe('reordering', () => {
  it('goes by the arrow keys on a print’s handle, and follows Klipper', async () => {
    const el = tab()
    await press(named(el, 'Move hook')!, 'ArrowUp')
    expect(sent).toEqual([['printer.vo_print_queue.change', { action: 'move', id: 'c', to: 1 }]])
    status({ vo_print_queue: queue([HOOK, STAND, CLIP]) })
    expect(rows(el)).toEqual(['hook', 'stand', 'clip×3'])
  })

  it('sends once while Klipper hasn’t answered, and nothing past the ends', async () => {
    let done = () => {}
    answer = () => new Promise((resolve) => (done = () => resolve({ id: 'c' })))
    const el = tab()
    await press(named(el, 'Move stand')!, 'ArrowUp')
    expect(sent).toEqual([])
    await press(named(el, 'Move hook')!, 'ArrowUp')
    await press(named(el, 'Move hook')!, 'ArrowUp')
    expect(sent).toHaveLength(1)
    await act(async () => done())
  })

  it('goes back to the queue’s order with Klipper’s words when it is refused', async () => {
    answer = async () => {
      throw new Error('That print is no longer in the queue.')
    }
    const el = tab()
    await press(named(el, 'Move hook')!, 'ArrowUp')
    expect(rows(el)).toEqual(['stand', 'clip×3', 'hook'])
    expect(toasts).toEqual(['That print is no longer in the queue.'])
  })
})

describe('a print’s menu', () => {
  it('moves and removes it', async () => {
    const el = tab()
    await choose(el, 'stand', 'Move down')
    status({ vo_print_queue: queue([CLIP, STAND, HOOK]) })
    await choose(el, 'clip', 'Remove')
    expect(sent.map(([, params]) => params)).toEqual([{ action: 'move', id: 'a', to: 1 }, { action: 'remove', id: 'b' }])
  })

  it('opens the print dialog on that entry to choose its slots', async () => {
    const el = tab()
    await choose(el, 'clip', 'Choose slots')
    expect(el.querySelector('[data-dialog="clip.gcode"]')?.getAttribute('data-entry')).toBe('b')
  })

  it('offers only what applies', async () => {
    const el = tab([entry('a', 'stand.gcode', 0, { problem: 'file_missing' })])
    await click(named(el, 'Actions for stand')!)
    expect(items()).toEqual(['Remove'])
    expect(named(el, 'Move stand')).toBeNull()
  })
})

describe('the whole queue', () => {
  it('is removed from its end, once confirmed', async () => {
    const el = tab()
    answers.confirm = false
    await click(button(el, 'Remove all')!)
    expect(sent).toEqual([])
    answers.confirm = true
    await click(button(el, 'Remove all')!)
    expect(sent.map(([, params]) => params.id)).toEqual(['c', 'b', 'a'])
  })

  it('takes the files picked, in that order', async () => {
    const el = tab([])
    await click(button(el, 'Add files')!)
    const pick = (name: string) => click([...document.body.querySelectorAll<HTMLButtonElement>('.dialog-body button')].find((b) => b.textContent?.includes(name))!)
    await pick('hook')
    await pick('stand')
    await click(button(document.body, 'Add 2 to queue')!)
    expect(added).toEqual([['hook.gcode', 'stand.gcode']])
    expect(document.body.querySelector('.dialog-body')).toBeNull()
  })
})

describe('the scheduled print', () => {
  const schedule = (joins_queue: boolean) => ({ vo_print_schedule: { file: 'hook.gcode', at: 1797822000, joins_queue, notice: null } })

  it('is last, says that it joins the queue, and can be cancelled', async () => {
    const el = tab([STAND], schedule(true))
    expect(rows(el)).toEqual(['stand', 'hook'])
    expect(el.textContent).toContain('then first in the queue')
    await click(named(el, 'Cancel schedule')!)
    expect(sent).toEqual([['printer.gcode.script', { script: 'VO_PRINT_SCHEDULE CANCEL=1' }]])
  })

  it('only says when it starts while it still starts by itself', () => {
    const el = tab([], schedule(false))
    expect(el.textContent).toContain('Starts ')
    expect(el.textContent).not.toContain('first in the queue')
  })
})
