// @vitest-environment happy-dom
// Temperature presets in Settings, whose list another printer changes while the page is open.
import { afterEach, expect, it, vi } from 'vitest'
import { createElement, Fragment } from 'react'
import { act, button, click, render, typeInto } from '../../test/dom'
import type { TemperaturePreset } from '../../state/preset-gcode'

const heater = (value: number, active = true) => ({ value, type: 'heater' as const, active })
const PLA: TemperaturePreset = { id: '0b0e2f0a-0000-4000-8000-000000000001', name: 'PLA', values: { extruder: heater(220), heater_bed: heater(50) } }
const PETG: TemperaturePreset = { id: 3, name: 'PETG', values: { extruder: heater(245), heater_bed: heater(75) }, gcode: 'M106 P3 S0' }

/** The Settings card on a page of a printer whose database holds `held`, which a test changes as another printer would. */
async function open(...presets: TemperaturePreset[]) {
  vi.resetModules()
  vi.useFakeTimers()
  const { client, printer } = await import('../../state/printer')
  const { PresetSettings } = await import('./Presets')
  const { Toasts } = await import('../toast')
  const { AskHost } = await import('../ui')
  const db = { held: presets, reads: 0, fails: false }
  vi.spyOn(client, 'call').mockImplementation(async (method: string, params?: Record<string, unknown>) => {
    if (method === 'server.database.post_item') db.held = params!.value as TemperaturePreset[]
    if (method !== 'server.database.get_item') return {} as never
    db.reads++
    if (db.fails) throw new Error('Timed out')
    return { value: db.held } as never
  })
  client.state = 'open'
  printer.set((s) => ({ ...s, conn: 'open', status: { heaters: { available_heaters: ['extruder', 'heater_bed', 'heater_generic chamber'] } } }))
  render(createElement(Fragment, null, createElement(PresetSettings), createElement(Toasts), createElement(AskHost)))
  const settle = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms))
  await settle()
  const press = async (label: string) => {
    const at = document.querySelector<HTMLElement>(`button[aria-label="${label}"]`) ?? button(document.querySelector('[role="dialog"]')!, label)!
    await click(at)
    await settle()
  }
  const field = (label: string) => document.querySelector<HTMLInputElement>(`input[aria-label="${label}"]`) ?? document.querySelector<HTMLInputElement>('[role="dialog"] input.field')!
  return Object.assign(db, { settle, press, field, text: () => document.body.textContent!, dialog: () => document.querySelector('[role="dialog"]') })
}
afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
})

it("saves only what was changed, so another printer's change to the same preset stays", async () => {
  const page = await open(PLA, PETG)
  await page.press('Edit PLA')
  typeInto(page.field('Preset name'), 'PLA matte')
  page.held = [{ ...PLA, values: { ...PLA.values, heater_bed: heater(65) }, gcode: 'M106 P2 S0' }, PETG]
  await page.press('Save')
  expect(page.dialog()).toBeNull()
  expect(page.held).toEqual([{ ...PLA, name: 'PLA matte', values: { extruder: heater(220), heater_bed: heater(65) }, gcode: 'M106 P2 S0' }, PETG])

  await page.press('Edit PLA matte')
  typeInto(page.field('Bed target'), '60')
  page.held = page.held.map((p) => ({ ...p, name: `${p.name} 2` }))
  await page.press('Save')
  expect(page.held[0]).toMatchObject({ name: 'PLA matte 2', values: { extruder: heater(220), heater_bed: heater(60) } })
})

it('finds a preset that got its UUID meanwhile', async () => {
  const page = await open(PLA, PETG)
  const id = '0b0e2f0a-0000-4000-8000-000000000003'
  await page.press('Edit PETG')
  typeInto(page.field('Nozzle target'), '250')
  page.held = [PLA, { ...PETG, id }]
  await page.press('Save')
  expect(page.held[1]).toEqual({ ...PETG, id, values: { extruder: heater(250), heater_bed: heater(75) } })
})

it('says that a preset was removed elsewhere, and keeps what was typed to add it again', async () => {
  const page = await open(PLA, PETG)
  await page.press('Edit PLA')
  typeInto(page.field('Bed target'), '55')
  page.held = [PETG]
  await page.press('Save')
  expect(page.dialog()!.textContent).toContain('This preset was removed.')
  expect(page.field('Bed target').value).toBe('55')
  expect(page.held).toEqual([PETG])
  await page.press('Add')
  expect(page.dialog()).toBeNull()
  expect(page.held[1]).toMatchObject({ name: 'PLA', values: { extruder: heater(220), heater_bed: heater(55) } })

  page.held = [PETG]
  await page.press('Remove PLA')
  await page.press('Remove')
  expect(page.text()).toContain('This preset was removed.')
  expect(page.held).toEqual([PETG])
  expect(document.querySelector('[aria-label="Edit PLA"]')).toBeNull()
})

it('reads the list again each minute while it shows, not while the tab is hidden, and no sooner after a failure', async () => {
  const page = await open(PLA)
  page.held = [PLA, PETG]
  await page.settle(60_001)
  expect([page.reads, page.text().includes('PETG')]).toEqual([2, true])
  page.fails = true
  await page.settle(60_000)
  expect(page.reads).toBe(3)
  await page.settle(59_000)
  expect(page.reads).toBe(3)
  const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
  await page.settle(300_000)
  expect(page.reads).toBe(3)
  hidden.mockReturnValue(false)
  await page.settle(60_000)
  expect(page.reads).toBe(4)
})
