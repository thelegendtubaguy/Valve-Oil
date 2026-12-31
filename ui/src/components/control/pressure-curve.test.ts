import { describe, expect, it } from 'vitest'
import { curveInUse, flowLimit, holdToFlow } from './pressure-curve'

describe('curveInUse', () => {
  it("is null while the print file's values are used, and on a Klipper without curves", () => {
    expect(curveInUse(undefined)).toBeNull()
    expect(curveInUse({ pressure_advance: 0.032 })).toBeNull()
    expect(curveInUse({ pressure_advance: 0.032, pressure_curve: false, pressure_curve_name: '' })).toBeNull()
  })

  it('names the filament whose curve is used', () => {
    expect(curveInUse({ pressure_advance: 0.032, pressure_curve: true, pressure_curve_name: 'Polymaker PLA' })).toEqual({ name: 'Polymaker PLA' })
    expect(curveInUse({ pressure_curve: true })).toEqual({ name: '' })
  })
})

describe('flowLimit', () => {
  it('is null where prints are held to no flow', () => {
    for (const status of [undefined, {}, { limit: null, slowing: false }, { limit: 0, slowing: true }]) expect(flowLimit(status)).toBeNull()
  })

  it('says whether it slows the print or is off for it', () => {
    expect(flowLimit({ limit: 22, slowing: false })).toEqual({ limit: 22, hold: 'held' })
    expect(flowLimit({ limit: 22, slowing: true, unlimited: false })).toEqual({ limit: 22, hold: 'slowing' })
    expect(flowLimit({ limit: 22, slowing: false, unlimited: true })).toEqual({ limit: 22, hold: 'off' })
  })

  it('turns the limit off and on for the print', () => {
    expect([holdToFlow(false), holdToFlow(true)]).toEqual(['VO_MAX_FLOW_LIMIT ENABLE=0', 'VO_MAX_FLOW_LIMIT ENABLE=1'])
  })
})
