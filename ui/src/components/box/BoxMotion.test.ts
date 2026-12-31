// @vitest-environment happy-dom
import { createElement } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { click, render, typeInto } from '../../test/dom'

const sent = vi.hoisted(() => [] as string[])
const status = vi.hoisted(() => ({ vo_box_motion: null as unknown }))
const job = vi.hoisted(() => ({ active: false }))
vi.mock('../../state/printer', () => ({
  usePrinter: <T,>(select: (s: { status: typeof status }) => T) => select({ status }),
  useKlippyReady: () => true,
  runGcode: async (gcode: string) => void sent.push(gcode),
}))
vi.mock('../../state/job', () => ({ useJobActive: () => job.active }))

import { BoxMotion } from './BoxMotion'

beforeEach(() => {
  sent.length = 0
  job.active = false
  status.vo_box_motion = {
    fields: ['fast_length', 'fast_speed', 'load_accel'],
    limits: { fast_length: { min: 100, max: 2000, unit: 'mm' }, fast_speed: { min: 10, max: 150, unit: 'mm/s' }, load_accel: { min: 20, max: 400, unit: 'mm/s²' } },
    defaults: { fast_length: 660, fast_speed: 150, load_accel: 300 },
    settings: { fast_length: 700, fast_speed: 90, load_accel: null },
    effective: { fast_length: 700, fast_speed: 90, load_accel: 300 },
    slots: { slot5: { settings: { fast_length: null, fast_speed: 70, load_accel: null }, effective: { fast_length: 700, fast_speed: 70, load_accel: 300 } } },
    problems: [],
  }
})

const resets = (el: Element) => [...el.querySelectorAll<HTMLButtonElement>('button[aria-label]')]
const names = (el: Element) => resets(el).map((b) => b.getAttribute('aria-label'))

it('resets one saved setting and keeps what is typed in the others', async () => {
  const { container } = render(createElement(BoxMotion))
  expect(names(container)).toEqual(['Reset Fast length to 660 mm', 'Reset Fast speed to 150 mm/s'])
  const [length, speed] = container.querySelectorAll('input')
  typeInto(length, '720')
  typeInto(speed, '80')
  await click(resets(container)[0])
  expect(sent).toEqual(['VO_BOX_MOTION FAST_LENGTH=default'])
  expect([length.value, speed.value]).toEqual(['700', '80'])
})

it('resets a slot’s own setting to the value for all slots', async () => {
  const { container } = render(createElement(BoxMotion))
  await click([...container.querySelectorAll('button')].find((b) => b.textContent === 'Edit')!)
  expect(names(container).slice(2)).toEqual(['Reset Fast speed to 90 mm/s'])
  await click(resets(container)[2])
  expect(sent).toEqual(['VO_BOX_MOTION SLOT=5 FAST_SPEED=global'])
})

describe('the feed', () => {
  beforeEach(() => {
    const feed = { feed_speed: 26, feed_length: 18 }
    const m = status.vo_box_motion as Record<string, Record<string, unknown>> & { fields: string[] }
    m.fields.push('feed_speed', 'feed_length')
    Object.assign(m.limits, { feed_speed: { min: 10, max: 26, unit: 'mm/s' }, feed_length: { min: 5, max: 120, unit: 'mm' } })
    Object.assign(m.defaults, feed)
    Object.assign(m.effective, feed)
  })

  it('changes during a print, when nothing else does', async () => {
    job.active = true
    const { container } = render(createElement(BoxMotion))
    const inputs = [...container.querySelectorAll('input')]
    expect(inputs.map((i) => i.disabled)).toEqual([true, true, true, false, false])
    expect(container.textContent).toContain('While printing, only')
    expect([...container.querySelectorAll('button')].some((b) => b.textContent === 'Reset')).toBe(false)
    typeInto(inputs[3], '15')
    await click([...container.querySelectorAll('button')].find((b) => b.textContent === 'Apply')!)
    expect(sent).toEqual(['VO_BOX_MOTION FEED_SPEED=15'])
  })

  it('warns about its length', () => {
    const { container } = render(createElement(BoxMotion))
    expect(container.textContent).toContain('Leave Feed length at 18 mm')
    expect(container.textContent).not.toContain('While printing, only')
  })
})

it('shows a length the printer measured until one is typed', async () => {
  const slot = (status.vo_box_motion as { settings: Record<string, unknown>; slots: Record<string, Record<string, unknown>> })
  slot.settings.fast_length = null
  slot.slots.slot5.measured = { fast_length: { value: 812, flows: 10, shortest: 837, longest: 850 } }
  const { container } = render(createElement(BoxMotion))
  expect(container.textContent).toContain('Fast length 812 mm measured')
  await click([...container.querySelectorAll('button')].find((b) => b.textContent === 'Edit')!)
  const field = container.querySelectorAll('input')[3]
  expect([field.placeholder, field.value]).toEqual(['812', ''])
  expect(field.closest('label')!.textContent).toContain('Measured by the printer')
  typeInto(field, '900')
  expect(field.closest('label')!.textContent).not.toContain('Measured by the printer')
})
