import { expect, it, vi } from 'vitest'

vi.mock('../moonraker/client', () => ({
  resolveMoonrakerOrigin: () => 'http://printer.test',
  MoonrakerClient: class {
    httpBase = 'http://printer.test'
    call() {
      return new Promise(() => {})
    }
    on() {}
    onState() {}
    connect() {}
  },
}))

it('keeps the derived Box while only things it does not show change', async () => {
  const { printer } = await import('./printer')
  const { sharedBox, filamentLists } = await import('./box')
  const lists = filamentLists.get()
  printer.set((s) => ({
    ...s,
    klippy: 'ready',
    commands: ['VO_CUT_FILAMENT'],
    status: { save_variables: { variables: { box_count: 1, enable_box: 1 } }, 'aht20_f heater_box1': { temperature: 30, humidity: 20 }, extruder: { temperature: 200 } },
  }))
  const first = sharedBox(printer.get(), lists)
  expect(first.canCut).toBe(true)
  // Temperatures, host statistics, the nozzle: the same Box object, so no Box card draws again.
  printer.set((s) => ({ ...s, temps: { extruder: { temperatures: [1] } }, host: { cpu: 5, cpuTemp: null, memory: null, uptime: 1, moonrakerCpu: null }, status: { ...s.status, extruder: { temperature: 201 } } }))
  expect(sharedBox(printer.get(), lists)).toBe(first)
  // The Box's own reading changes it.
  printer.set((s) => ({ ...s, status: { ...s.status, 'aht20_f heater_box1': { temperature: 31, humidity: 20 } } }))
  const next = sharedBox(printer.get(), lists)
  expect(next).not.toBe(first)
  expect(next.climates[0].temperature).toBe(31)
})
