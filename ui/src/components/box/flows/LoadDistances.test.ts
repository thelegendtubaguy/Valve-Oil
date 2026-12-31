// @vitest-environment happy-dom
import { createElement } from 'react'
import { beforeEach, expect, it, vi } from 'vitest'
import { button, click, render, typeInto } from '../../../test/dom'

const sent = vi.hoisted(() => [] as string[])
const status = vi.hoisted(() => ({ vo_box_motion: {} as Record<string, unknown> }))
const job = vi.hoisted(() => ({ active: false }))
vi.mock('../../../state/printer', () => ({
  usePrinter: <T,>(select: (s: { status: typeof status }) => T) => select({ status }),
  useKlippyReady: () => true,
  runGcode: async (gcode: string) => void sent.push(gcode),
}))
vi.mock('../../../state/job', () => ({ useJobActive: () => job.active }))

import { LoadDistances } from './LoadDistances'

const slot = (fast: number | null, own: object = {}) => ({ settings: own, effective: {}, measured: fast == null ? {} : { fast_length: { value: fast } } })
const loads = [{ slot: 0, loads: 3, recovered: 0, failed: 0, push: [1001, 1010, 1016], seconds: [31, 32, 33] }]
const show = (of = loads) => {
  const { container } = render(createElement(LoadDistances, { loads: of }))
  const inputs = [...container.querySelectorAll('input')]
  return { container, inputs, values: () => inputs.map((i) => i.value), apply: () => click(button(container, 'Apply')!) }
}

beforeEach(() => {
  sent.length = 0
  job.active = false
  status.vo_box_motion = {
    fields: ['fast_length', 'park_length'],
    limits: { fast_length: { min: 100, max: 2000, unit: 'mm' }, park_length: { min: 260, max: 1000, unit: 'mm' } },
    defaults: { fast_length: 950, park_length: 260 },
    settings: { fast_length: null, park_length: null },
    effective: { fast_length: 950, park_length: 260 },
    slots: { slot0: slot(976), slot1: slot(null) },
    problems: [],
  }
})

it('shows the distances the printer set, with nothing to apply', () => {
  const { container, values } = show()
  expect(values()).toEqual(['260', '976', '34'])
  expect(container.textContent).toContain('Automatic')
  expect(button(container, 'Apply')).toBeUndefined()
})

it('changes one push with the other, and saves the fast one', async () => {
  const { inputs, values, apply } = show()
  typeInto(inputs[1], '980')
  expect(values()).toEqual(['260', '980', '30'])
  typeInto(inputs[2], '60')
  expect(values()).toEqual(['260', '950', '60'])
  typeInto(inputs[0], '430')
  await apply()
  expect(sent).toEqual(['VO_BOX_MOTION FAST_LENGTH=950 PARK_LENGTH=430'])
})

it('goes back to what the printer measured', async () => {
  Object.assign(status.vo_box_motion, { settings: { fast_length: 900 }, effective: { fast_length: 900, park_length: 260 } })
  const { container, values } = show()
  expect(values()).toEqual(['260', '900', '110'])
  await click(container.querySelector<HTMLButtonElement>('button[aria-label="Reset Fast push to 976 mm"]')!)
  expect(sent).toEqual(['VO_BOX_MOTION FAST_LENGTH=default'])
})

it('refuses a distance Klipper would, and warns of a fast push that reaches the toolhead', () => {
  const { container, inputs, values } = show()
  typeInto(inputs[0], '100')
  expect(container.textContent).toContain('Whole number 260–1000 mm')
  expect(button(container, 'Apply')!.disabled).toBe(true)
  typeInto(inputs[1], '1100')
  expect(values()[2]).toBe('0')
  expect(container.textContent).toContain('arrives at full speed')
})

it('has no slow push to set before the first load', () => {
  const { container, inputs, values } = show([])
  expect(values()).toEqual(['260', '976', ''])
  expect(inputs[2].disabled).toBe(true)
  expect(container.textContent).toContain('Not measured yet')
})

it('changes nothing during a print, and names the slots with their own distances', () => {
  job.active = true
  Object.assign(status.vo_box_motion, { slots: { slot0: slot(976), slot5: slot(null, { park_length: 430 }) } })
  const { container, inputs } = show()
  expect(inputs.every((i) => i.disabled)).toBe(true)
  expect(container.textContent).toContain('once the print is over')
  expect(container.textContent).toContain('2B')
})
