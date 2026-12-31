// @vitest-environment happy-dom
import { createElement } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { act, button, click, render, typeInto } from '../../../test/dom'
import fixtures from './fixtures/flows.json'
import { FlowReplay } from './FlowReplay'
import { parseFlow, type FlowRecord } from './record'

afterEach(() => vi.useRealTimers())

const flow = parseFlow(fixtures.change) as FlowRecord
const shown = () => {
  const { container } = render(createElement(FlowReplay, { flow }))
  const slider = container.querySelector<HTMLInputElement>('input[type=range]')!
  return { container, slider, at: () => Number(slider.value) }
}

it('plays to the end, then again from the first move', async () => {
  vi.useFakeTimers({ toFake: ['requestAnimationFrame', 'cancelAnimationFrame', 'performance'] })
  const { container, slider, at } = shown()
  // The slider's last place is short of the end by less than its step.
  typeInto(slider, String(Math.floor(flow.duration / 0.05) * 0.05))
  await click(button(container, 'Play')!)
  expect(at()).toBeLessThan(1)
  act(() => void vi.advanceTimersByTime(1000))
  expect(at()).toBeGreaterThan(1.5)
  expect(at()).toBeLessThan(3)
  await click(button(container, 'Pause')!)
  const paused = at()
  act(() => void vi.advanceTimersByTime(1000))
  expect(at()).toBe(paused)
  typeInto(slider, String(flow.duration - 1))
  await click(button(container, 'Play')!)
  act(() => void vi.advanceTimersByTime(2000))
  expect(button(container, 'Play')).toBeDefined()
})

it('opens on a move clicked in the list', async () => {
  const { container, at } = shown()
  await click([...container.querySelectorAll('button')].find((b) => b.textContent!.includes('Fast push'))!)
  expect(at()).toBeGreaterThan(20)
  expect(container.querySelector('[aria-current=step]')!.textContent).toContain('Fast push')
})
