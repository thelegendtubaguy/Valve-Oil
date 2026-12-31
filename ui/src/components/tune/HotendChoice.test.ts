// @vitest-environment happy-dom
import { createElement } from 'react'
import { beforeEach, expect, it, vi } from 'vitest'
import { act, button, click, render, typeInto } from '../../test/dom'
import type { PrinterState } from '../../state/printer'

const sent = vi.hoisted(() => [] as string[])
const answer = vi.hoisted(() => ({ error: null as Error | null }))
vi.mock('../../state/printer', async (original) => ({
  ...(await original<typeof import('../../state/printer')>()),
  runGcode: async (gcode: string) => {
    sent.push(gcode)
    if (answer.error) throw answer.error
  },
}))

import { printer } from '../../state/printer'
import { AskHost } from '../ui'
import { HotendButton } from './HotendChoice'
import { MeasuredChips } from './MeasuredChips'
import { useMeasuredHere } from './use-measured'

const HOTENDS = [
  { id: 'bimetal-0.4', type: 'bimetal', name: 'Bimetal', size: 0.4, own: false },
  { id: 'bimetal-0.6', type: 'bimetal', name: 'Bimetal', size: 0.6, own: false },
  { id: 'own1', type: 'own', name: 'Maker HF', size: 0.4, own: true },
  { id: 'own2', type: 'own', name: 'Maker HF', size: 0.6, own: true },
]

function set(status: Record<string, unknown> = {}, klippy = 'ready') {
  act(() => printer.set((s) => ({ ...s, conn: 'open', klippy, status: { print_stats: { state: 'printing' }, vo_pressure_curve: { supported: true, running: false, hotend: 'bimetal-0.4', hotends: HOTENDS, ...status } } }) as unknown as PrinterState))
}
const named = (name: string) => document.querySelector<HTMLButtonElement>(`[aria-label="${name}"]`)
async function open(status: Record<string, unknown> = {}) {
  set(status)
  const { container } = render(createElement('div', null, createElement(HotendButton), createElement(AskHost)))
  await click(container.querySelector('button')!)
  return container
}

beforeEach(() => {
  sent.length = 0
  answer.error = null
})

it('chooses another hotend with one press, also while a print runs', async () => {
  await open()
  expect(named('Bimetal 0.4 mm')!.getAttribute('aria-pressed')).toBe('true')
  await click(named('Bimetal 0.6 mm')!)
  expect(sent).toEqual(['VO_HOTEND SET=bimetal-0.6'])
  expect(document.querySelector('.dialog')).toBeNull()
})

it('stays open when the printer refuses the choice', async () => {
  await open()
  answer.error = new Error('refused')
  await click(named('Bimetal 0.6 mm')!)
  expect(document.querySelector('.dialog')).not.toBeNull()
})

it('adds a hotend with a name and a size', async () => {
  await open()
  await click(button(document, 'Add hotend')!)
  expect(button(document, 'Add')!.disabled).toBe(true)
  typeInto(document.querySelector<HTMLInputElement>('.dialog input')!, 'Other HF')
  // Enter submits a form only through its submit button.
  expect(document.querySelector('.dialog form [type="submit"]')).not.toBeNull()
  await act(async () => document.querySelector<HTMLFormElement>('.dialog form')!.requestSubmit())
  expect(sent).toEqual(['VO_HOTEND NAME="Other HF" SIZE=0.4'])
  expect(document.querySelector('.dialog')).toBeNull()
})

it("removes every size of an added hotend after asking, and never the fitted one or QIDI's", async () => {
  await open()
  expect(named('Remove Bimetal')).toBeNull()
  await click(named('Remove Maker HF')!)
  expect(sent).toEqual([])
  await click(button(document, 'Remove')!)
  expect(sent).toEqual(['VO_HOTEND REMOVE=own1\nVO_HOTEND REMOVE=own2'])
  set({ hotend: 'own2' })
  expect(named('Remove Maker HF')).toBeNull()
})

it('waits for a measurement and for Klipper', async () => {
  const container = await open()
  set({ running: true })
  expect([named('Bimetal 0.6 mm')!.disabled, button(document, 'Add hotend')!.disabled]).toEqual([true, true])
  set({}, 'shutdown')
  expect([container.querySelector('button')!.disabled, named('Bimetal 0.6 mm')!.disabled]).toEqual([true, true])
})

it("tags a filament with the fitted hotend's results, and edits every hotend's", async () => {
  const flow = (hotend: string, value: number) => ({ id: 'QFA00', key: 'QFA00', name: 'PLA', temp: 220, at: 1798000000, flow: value, least: false, steps: [], hotend })
  set({ flows: [flow('bimetal-0.4', 22), flow('bimetal-0.6', 30), flow('own1', 25)] })
  const Chips = () => createElement(MeasuredChips, { here: useMeasuredHere(), filament: 'QFA00', missing: true, edit: true })
  const { container } = render(createElement(Chips))
  expect(container.textContent).toContain('22 mm³/s')
  expect(container.textContent).toContain('+2 hotends')
  set({ hotend: 'own2', flows: [flow('bimetal-0.4', 22), flow('bimetal-0.6', 30)] })
  expect(container.textContent).toContain('No PA curve for this hotend')
  expect(container.textContent).not.toContain('mm³/s')
  await click(container.querySelector('button')!)
  await vi.waitFor(() => expect(document.querySelector('.dialog')).not.toBeNull())
  await click(button(document, 'Bimetal 0.6 mm')!)
  const field = document.querySelector<HTMLInputElement>('.dialog input')!
  expect(field.value).toBe('30')
  typeInto(field, '28')
  await click(button(document, 'Save')!)
  expect(sent).toEqual(['VO_PRESSURE_CURVE_EDIT FILAMENT=QFA00 HOTEND=bimetal-0.6 MAX_FLOW=28'])
  set({ hotend: 'own2', flows: [flow('bimetal-0.6', 30)] })
  await click(container.querySelector('button')!)
  await vi.waitFor(() => expect(document.querySelector('.dialog')!.textContent).toContain('PLA · Bimetal 0.6 mm'))
})
