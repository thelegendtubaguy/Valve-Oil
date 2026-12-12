// Diagnostics charts read objects this page subscribes to only in part from a query of the whole object.
import { describe, expect, it, vi } from 'vitest'

const call = vi.hoisted(() => vi.fn())
vi.mock('../../state/printer', () => ({
  client: { call, on: () => {}, onState: () => {} },
  partlySubscribed: (name: string) => name === 'box_extras' || name === 'configfile',
  printer: {
    get: () => ({
      objects: ['box_extras', 'configfile', 'extruder'],
      status: { box_extras: { b_endstop_state: 1 }, configfile: { warnings: [] }, extruder: { temperature: 22 } },
      settings: { extruder: { max_temp: 280 } },
    }),
  },
}))

describe('collectorPrinter', () => {
  it('queries objects subscribed in part, but not configfile, whose settings it already has', async () => {
    call.mockResolvedValue({ status: { box_extras: { b_endstop_state: 1, boxes: [{ aht20_temp: 25.8 }] } } })
    const { collectorPrinter } = await import('./diagnostics-store')
    const out = await collectorPrinter(['printer.box_extras.boxes[0].aht20_temp + printer.extruder.temperature', 'printer.configfile.settings.extruder.max_temp'])
    expect(call).toHaveBeenCalledTimes(1)
    expect(call).toHaveBeenCalledWith('printer.objects.query', { objects: { box_extras: null } })
    expect(out.box_extras).toEqual({ b_endstop_state: 1, boxes: [{ aht20_temp: 25.8 }] })
    expect(out.configfile).toEqual({ warnings: [], settings: { extruder: { max_temp: 280 } } })
  })
})
