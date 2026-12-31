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
import { measureStatus } from './filament-measure'
import { MeasuredDialog } from './MeasuredDialog'

const FLOW = [0.5, 1, 4, 16, 20]
const curve = { id: 'QFA00', key: 'QFA00', name: 'PLA', temp: 220, at: 1798000000, highest: 16, flow: FLOW, extra: FLOW.map((f) => 0.04 * f ** 0.6), points: [] }
const flow = { id: 'QFA00', key: 'QFA00', name: 'PLA', temp: 220, at: 1798000000, flow: 20, least: false, steps: [] }

function open(status: Record<string, unknown>, rest: Record<string, unknown> = {}) {
  act(() => printer.set((s) => ({ ...s, conn: 'open', klippy: 'ready', status: { print_stats: { state: 'standby' }, vo_pressure_curve: status, ...rest } }) as unknown as PrinterState))
  const onClose = vi.fn()
  const { container } = render(createElement('div', null, createElement(MeasuredDialog, { filament: measureStatus(status).measured[0], onClose }), createElement(AskHost)))
  return { el: container, onClose, inputs: () => [...container.querySelectorAll('input')] }
}

beforeEach(() => {
  sent.length = 0
  answer.error = null
})

it('sends only what was changed', async () => {
  const { el, onClose, inputs } = open({ curves: [curve], flows: [flow] })
  expect(inputs()).toHaveLength(4)
  expect(button(el, 'Save')!.disabled).toBe(true)
  expect(button(el, 'Reset')).toBeUndefined()
  typeInto(inputs()[0], '17.5')
  await click(button(el, 'Save')!)
  expect(sent).toEqual(['VO_PRESSURE_CURVE_EDIT FILAMENT=QFA00 MAX_FLOW=17.5'])
  expect(onClose).toHaveBeenCalledOnce()
})

it('changes one point of the curve, and says how far it can go', async () => {
  const { el, inputs } = open({ curves: [curve], flows: [] })
  typeInto(inputs()[1], '9')
  expect(el.textContent).toMatch(/From 0\.\d+ to 0\.\d+/)
  expect(button(el, 'Save')!.disabled).toBe(true)
  typeInto(inputs()[1], '0.060')
  await click(button(el, 'Save')!)
  const extra = /^VO_PRESSURE_CURVE_EDIT FILAMENT=QFA00 EXTRA=([\d.,]+)$/.exec(sent[0])![1].split(',').map(Number)
  expect(extra).toEqual(FLOW.map((f, i) => (i === 2 ? expect.closeTo((0.06 * 4) / 2.4053, 4) : expect.closeTo(0.04 * f ** 0.6, 4))))
})

it('keeps what was typed when the printer refuses it', async () => {
  answer.error = new Error('refused')
  const { el, onClose, inputs } = open({ curves: [], flows: [flow] })
  typeInto(inputs()[0], '15')
  await click(button(el, 'Save')!)
  expect(onClose).not.toHaveBeenCalled()
  expect(inputs()[0].value).toBe('15')
})

it('shows a lower bound as one, which an edit makes a limit', async () => {
  const { inputs, el } = open({ curves: [], flows: [{ ...flow, flow: 18, least: true }] })
  expect([inputs()[0].value, inputs()[0].placeholder]).toEqual(['', '≥ 18'])
  typeInto(inputs()[0], '18')
  await click(button(el, 'Save')!)
  expect(sent).toEqual(['VO_PRESSURE_CURVE_EDIT FILAMENT=QFA00 MAX_FLOW=18'])
})

it('puts back what was measured after asking', async () => {
  const { el, onClose } = open({ curves: [], flows: [{ ...flow, measured: { flow: 22, least: false } }] })
  await click(button(el, 'Reset')!)
  expect(sent).toEqual([])
  await click([...document.querySelectorAll('button')].filter((b) => b.textContent!.trim() === 'Reset').at(-1)!)
  expect(sent).toEqual(['VO_PRESSURE_CURVE_EDIT FILAMENT=QFA00 RESET=1'])
  expect(onClose).toHaveBeenCalledOnce()
})

it('says that the running print takes an edit of its filament, and waits for a lost Klipper', () => {
  const says = 'The running print uses the new values as soon as you save.'
  const status = { curves: [], flows: [flow], filament: { id: 'QFA00', name: 'PLA' } }
  expect(open(status, { print_stats: { state: 'paused' } }).el.textContent).toContain(says)
  expect(open(status).el.textContent).not.toContain(says)
  expect(open({ ...status, filament: { id: 'QFB00' } }, { print_stats: { state: 'printing' } }).el.textContent).not.toContain(says)
  const { el, inputs } = open(status)
  typeInto(inputs()[0], '15')
  act(() => printer.set((s) => ({ ...s, klippy: 'shutdown' })))
  expect(button(el, 'Save')!.disabled).toBe(true)
})
