// @vitest-environment happy-dom
import { createElement } from 'react'
import { afterEach, describe, expect, it } from 'vitest'
import { TIMELAPSE_DEFAULTS } from '../history/logic'
import { parseVoStatus, VO_STATUS_SCHEMA } from '../../qidi/vo-status'
import { timelapse } from '../../state/history'
import { printer } from '../../state/printer'
import { printerClock } from '../../state/printer-clock'
import { valveOil } from '../../state/valve-oil'
import { act, render } from '../../test/dom'
import { useSearchEntries } from './search-entries'

const initialPrinter = printer.get()
const initialClock = printerClock.get()
const initialValveOil = valveOil.get()
const initialTimelapse = timelapse.get()

afterEach(() => {
  act(() => {
    printer.set(initialPrinter)
    printerClock.set(initialClock)
    valveOil.set(initialValveOil)
    timelapse.set(initialTimelapse)
  })
})

function listed() {
  function Keys() {
    return useSearchEntries().map(({ id }) => createElement('span', { key: id }, id))
  }
  const { container } = render(createElement(Keys))
  return () => [...container.querySelectorAll('span')].map((el) => el.textContent)
}

describe('row search visibility', () => {
  it('follows the reported printer features for General, Toolhead, and Touchscreen', () => {
    const ids = listed()
    expect(ids()).toContain('settings.general.language')
    expect(ids()).not.toContain('settings.general.clock')
    expect(ids()).not.toContain('settings.general.warn_drivers')
    expect(ids()).not.toContain('settings.toolhead.bed_screws')
    expect(ids()).not.toContain('settings.touchscreen.sleep')

    act(() => {
      printer.set((s) => ({ ...s, objects: ['tmc2209 stepper_x'], settings: { bed_screws: {} } }))
      printerClock.set({ hours: 24, follows_zone: true, country: null, zone_hours: 24 })
      valveOil.set((s) => ({
        ...s,
        status: parseVoStatus({ schema: VO_STATUS_SCHEMA, screen: { installed: true, running: 'valve_oil' } }),
      }))
    })
    expect(ids()).toContain('settings.general.clock')
    expect(ids()).toContain('settings.general.warn_drivers')
    expect(ids()).toContain('settings.toolhead.bed_screws')
    expect(ids()).toContain('settings.touchscreen.sleep')
    expect(ids()).not.toContain('settings.touchscreen.rgb_sleep')

    act(() => printer.set((s) => ({ ...s, objects: ['neopixel RGB'] })))
    expect(ids()).toContain('settings.touchscreen.rgb_sleep')
  })

  it('only lists timelapse rows that apply to the already loaded settings', () => {
    const ids = listed()
    expect(ids()).not.toContain('settings.timelapse.enabled')
    act(() => timelapse.set((s) => ({
      ...s,
      settings: { ...TIMELAPSE_DEFAULTS, mode: 'layermacro', parkhead: false, variable_fps: false },
    })))
    expect(ids()).toContain('settings.timelapse.enabled')
    expect(ids()).toContain('settings.timelapse.output_fps')
    expect(ids()).not.toContain('settings.timelapse.hyperlapse_cycle')
    expect(ids()).not.toContain('settings.timelapse.park_position')
    expect(ids()).not.toContain('settings.timelapse.target_length')

    act(() => timelapse.set((s) => ({
      ...s,
      settings: { ...TIMELAPSE_DEFAULTS, mode: 'hyperlapse', parkhead: true, parkpos: 'custom', fw_retract: true, variable_fps: true },
    })))
    expect(ids()).toContain('settings.timelapse.hyperlapse_cycle')
    expect(ids()).toContain('settings.timelapse.park_position')
    expect(ids()).toContain('settings.timelapse.park_x')
    expect(ids()).not.toContain('settings.timelapse.retract_distance')
    expect(ids()).toContain('settings.timelapse.target_length')
    expect(ids()).not.toContain('settings.timelapse.output_fps')
  })
})
