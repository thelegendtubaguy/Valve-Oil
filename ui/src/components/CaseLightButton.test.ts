// @vitest-environment happy-dom
import { createElement } from 'react'
import { beforeEach, expect, it, vi } from 'vitest'
import { client, printer, type KlippyState } from '../state/printer'
import { CASE_LIGHT } from '../state/switch-pin'
import { click, render } from '../test/dom'
import { CaseLightButton } from './CaseLightButton'

const call = vi.spyOn(client, 'call').mockResolvedValue('ok')

function show(value: number, { klippy = 'ready' as KlippyState, objects = [CASE_LIGHT] } = {}) {
  printer.set((s) => ({ ...s, conn: 'open', klippy, objects, status: { [CASE_LIGHT]: { value } }, settings: { [CASE_LIGHT]: { scale: 0.8 } } }))
  return render(createElement(CaseLightButton)).container.querySelector('button')
}
const sent = () => call.mock.calls.map(([, params]) => (params as { script: string }).script)

beforeEach(() => call.mockClear())

it('turns the light off when it is on', async () => {
  const b = show(1)!
  expect(b.getAttribute('aria-pressed')).toBe('true')
  await click(b)
  expect(sent()).toEqual(['SET_PIN PIN=caselight VALUE=0'])
})

it('turns the light on at its configured scale', async () => {
  const b = show(0)!
  expect(b.getAttribute('aria-pressed')).toBe('false')
  await click(b)
  expect(sent()).toEqual(['SET_PIN PIN=caselight VALUE=0.8'])
})

it('waits for Klipper, and is not there without the light', () => {
  expect(show(1, { klippy: 'shutdown' })!.disabled).toBe(true)
  expect(show(1, { objects: [] })).toBeNull()
})
