// @vitest-environment happy-dom
import { createElement } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, render } from '../../test/dom'

vi.stubGlobal('location', { search: '', origin: 'http://localhost', protocol: 'http:', host: 'localhost' })
const { client, printer } = await import('../../state/printer')
const { StoredFaultsCard } = await import('./StoredFaults')

const call = vi.spyOn(client, 'call')
const driver = (stored_faults: string[] | null) => ({ temperature: 41, stored_faults })
const klipper = (klippy: 'ready' | 'shutdown', status: Record<string, Record<string, unknown>>) => printer.set((s) => ({ ...s, conn: 'open', klippy, status }))
const card = () => render(createElement(StoredFaultsCard)).container
const rows = (el: HTMLElement) =>
  [...el.querySelectorAll('.row-k')].map((row) => {
    const pills = [...row.querySelectorAll('.pill')].map((p) => p.textContent)
    return [row.querySelector('.k')!.textContent, pills.length ? pills : row.querySelector('.v')!.textContent]
  })
const NORMAL = 'An undervoltage is normal after the printer is switched off.'

beforeEach(() => {
  call.mockReset()
  call.mockResolvedValue({ status: { 'closed_loop x': {}, 'closed_loop y': {} } })
})

describe('Diagnostics: stored driver faults', () => {
  it("names each driver's faults, and tells none from not read", () => {
    klipper('ready', { 'closed_loop x': driver(['overcurrent', 'undervoltage', 'unknown_11']), 'closed_loop y': driver([]) })
    const el = card()
    expect(rows(el)).toEqual([
      ['X motor driver', ['Overcurrent', 'Undervoltage', 'Unknown fault 11']],
      ['Y motor driver', 'No faults stored'],
    ])
    expect(el.textContent).toContain("A driver doesn't record when they happened.")
    expect(el.textContent).toContain(NORMAL)
    act(() => klipper('ready', { 'closed_loop x': driver([]), 'closed_loop y': driver(null) }))
    expect(rows(el)).toEqual([
      ['X motor driver', 'No faults stored'],
      ['Y motor driver', "Couldn't be read"],
    ])
    expect(el.textContent).not.toContain(NORMAL)
    expect(call).not.toHaveBeenCalled()
  })

  it('has a name for every fault the drivers report', () => {
    klipper('ready', { 'closed_loop x': driver(['overcurrent', 'phase_loss', 'overvoltage', 'undervoltage', 'out_of_tolerance', 'encoder_alarm', 'high_temp_alarm']) })
    expect(rows(card())).toEqual([['X motor driver', ['Overcurrent', 'Phase loss', 'Overvoltage', 'Undervoltage', 'Position error', 'Encoder fault', 'Overheating']]])
  })

  it('asks a stopped Klipper, which the page has no status from', async () => {
    call.mockResolvedValue({ status: { 'closed_loop x': driver([]), 'closed_loop y': driver(['overcurrent']) } })
    klipper('shutdown', {})
    const el = card()
    await act(async () => {})
    expect(call).toHaveBeenCalledWith('printer.objects.query', { objects: { 'closed_loop x': null, 'closed_loop y': null } })
    expect(rows(el)).toEqual([
      ['X motor driver', 'No faults stored'],
      ['Y motor driver', ['Overcurrent']],
    ])
  })

  it("isn't there on a printer without these drivers", async () => {
    klipper('ready', { 'tmc2240 stepper_x': { temperature: 58.3 } })
    const el = card()
    expect(el.childElementCount).toBe(0)
    await act(async () => klipper('shutdown', {}))
    expect(call).toHaveBeenCalledOnce()
    expect(el.childElementCount).toBe(0)
  })
})
