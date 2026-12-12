// What the Diagnostics charts send to their worker each second: the objects the collectors name, and Klipper's
// settings only when they change.
import { afterEach, describe, expect, it, vi } from 'vitest'

const state = vi.hoisted(() => ({
  objects: ['configfile', 'extruder', 'toolhead', 'motion_report', 'gcode_macro VARS'],
  status: { configfile: { warnings: [] }, extruder: { temperature: 22 }, toolhead: { max_velocity: 300 }, motion_report: { live_velocity: 12 } } as Record<string, Record<string, unknown>>,
  settings: { extruder: { filament_diameter: 1.75 } } as Record<string, Record<string, unknown>>,
}))
const call = vi.hoisted(() => vi.fn())
vi.mock('../../state/printer', () => ({
  client: { call, on: () => {}, onState: () => {} },
  partlySubscribed: () => false,
  printer: { get: () => state },
}))
vi.mock('../../state/database', () => ({ FLUIDD: 'fluidd', getItem: vi.fn(), postItem: vi.fn() }))

const posted: Record<string, unknown>[] = []
class FakeWorker {
  listeners = new Set<(e: { data: unknown }) => void>()
  addEventListener(_: string, fn: (e: { data: unknown }) => void) {
    this.listeners.add(fn)
  }
  removeEventListener(_: string, fn: (e: { data: unknown }) => void) {
    this.listeners.delete(fn)
  }
  postMessage(m: Record<string, unknown>) {
    posted.push(structuredClone(m))
    queueMicrotask(() => this.listeners.forEach((fn) => fn({ data: { id: m.id, results: {} } })))
  }
  terminate() {}
}

afterEach(() => {
  posted.length = 0
  call.mockReset()
})

describe('collectorPrinter', () => {
  it('reads only the objects the collectors name, and queries named ones this page does not subscribe to', async () => {
    vi.stubGlobal('Worker', FakeWorker)
    call.mockResolvedValue({ status: { 'gcode_macro VARS': { speed: 3 } } })
    const { collectorPrinter } = await import('./diagnostics-store')
    const out = await collectorPrinter(['printer.motion_report.live_velocity', "printer['gcode_macro VARS'].speed"])
    expect(Object.keys(out).sort()).toEqual(['gcode_macro VARS', 'motion_report'])
    expect(call).toHaveBeenCalledWith('printer.objects.query', { objects: { 'gcode_macro VARS': null } })
  })
  it('reads every subscribed object for a collector that reads printer some other way', async () => {
    const { collectorPrinter } = await import('./diagnostics-store')
    const out = await collectorPrinter(['Object.keys(printer).length'])
    expect(Object.keys(out).sort()).toEqual(['configfile', 'extruder', 'motion_report', 'toolhead'])
    expect(out.configfile.settings).toBe(state.settings)
  })
})

describe('evalCollectors', () => {
  it('sends Klipper settings to the worker once, and again only when they change', async () => {
    vi.stubGlobal('Worker', FakeWorker)
    const { collectorPrinter, evalCollectors } = await import('./diagnostics-store')
    const flow = ['printer.motion_report.live_velocity * (printer.configfile.settings.extruder.filament_diameter / 2) ** 2']
    await evalCollectors(await collectorPrinter(flow), flow)
    await evalCollectors(await collectorPrinter(flow), flow)
    expect(posted.map((m) => 'settings' in m)).toEqual([true, false])
    expect((posted[1].printer as Record<string, Record<string, unknown>>).configfile).toEqual({ warnings: [] })
    state.settings = { extruder: { filament_diameter: 2.85 } }
    await evalCollectors(await collectorPrinter(flow), flow)
    expect(posted[2].settings).toEqual({ extruder: { filament_diameter: 2.85 } })
  })
})
