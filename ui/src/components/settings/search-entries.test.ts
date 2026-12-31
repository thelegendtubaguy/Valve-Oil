// @vitest-environment happy-dom
import { createElement } from 'react'
import { afterEach, describe, expect, it } from 'vitest'
import { TIMELAPSE_DEFAULTS } from '../history/logic'
import { parseVoStatus, VO_STATUS_SCHEMA } from '../../qidi/vo-status'
import { cameraStore } from '../../state/camera'
import { timelapse } from '../../state/history'
import { printer } from '../../state/printer'
import { printerClock } from '../../state/printer-clock'
import { valveOil } from '../../state/valve-oil'
import { act, render } from '../../test/dom'
import { useSearchEntries } from './search-entries'
import { searchSettings } from './search-settings'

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
    cameraStore.set(null)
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
    expect(ids()).not.toContain('settings.toolhead.bed_screws')
    expect(ids()).not.toContain('settings.touchscreen.sleep')

    act(() => {
      printer.set((s) => ({ ...s, settings: { bed_screws: {} } }))
      printerClock.set({ hours: 24, follows_zone: true, country: null, zone_hours: 24 })
      valveOil.set((s) => ({
        ...s,
        status: parseVoStatus({ schema: VO_STATUS_SCHEMA, screen: { installed: true, running: 'valve_oil' } }),
      }))
    })
    expect(ids()).toContain('settings.general.clock')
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

  it("finds a lubrication job's reminder while the jobs are offered, and opens the job", () => {
    let found: ReturnType<typeof useSearchEntries> = []
    function Find() {
      found = useSearchEntries()
      return null
    }
    render(createElement(Find))
    const routes = () => searchSettings(found, 'reminder', 'en').map(({ route }) => route)
    expect(routes()).toEqual([])
    act(() => printer.set((s) => ({ ...s, status: { vo_lubricate: {}, print_stats: { state: 'standby' } } })))
    expect(routes()).toEqual([['control', 'lubricate', 'rods'], ['control', 'lubricate', 'screws']])
    act(() => printer.set((s) => ({ ...s, status: { ...s.status, print_stats: { state: 'printing' } } })))
    expect(routes()).toEqual([])
  })

  it('finds the camera settings its camera has, once the printer has one', () => {
    const ids = listed()
    expect(ids()).not.toContain('settings.cameras.picture.zoom')
    act(() => cameraStore.set({
      camera: { size: '1280x720', fps: 15, sizes: [{ size: '1280x720', fps: 30 }], rates: [15] },
      controls: [{ id: 'brightness', kind: 'range', value: 0, min: -1, max: 1, step: 1 }],
      changed: false, zoom: { factor: 1, x: 0.5, y: 0.5 }, busy: false, zoom_locked: false,
    }))
    expect(ids()).toEqual(expect.arrayContaining(['settings.cameras.picture.zoom', 'settings.cameras.picture.resolution', 'settings.cameras.picture.brightness']))
    expect(ids()).not.toContain('settings.cameras.picture.gain')
  })
})
