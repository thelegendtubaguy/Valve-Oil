import { describe, expect, it } from 'vitest'
import cases from './spool-needs.cases.json'
import { gramsBySlot, spoolNeeds, type SpoolState } from './spool-needs'

describe('spoolNeeds', () => {
  it.each(cases)('$name', ({ left, takes_over, needs, results }) => {
    const spools = { left, takesOver: takes_over } as SpoolState
    expect(spoolNeeds(spools, needs as Parameters<typeof spoolNeeds>[1])).toEqual(results)
  })
})

describe('gramsBySlot', () => {
  it("takes each tool's weight, adding up tools that share a slot", () => {
    expect(gramsBySlot({ filament_weights: [30, 6, 5] }, { 0: 1, 1: 2, 2: 1 })).toEqual({ 1: 35, 2: 6 })
  })
  it("gives the whole weight to a print's only tool, and nothing to one of several", () => {
    expect(gramsBySlot({ filament_weight_total: 36 }, { 1: 4 })).toEqual({ 4: 36 })
    expect(gramsBySlot({ filament_weight_total: 36 }, { 0: 4, 1: 5 })).toEqual({ 4: null, 5: null })
  })
  it('leaves out a tool without a slot', () => {
    expect(gramsBySlot({ filament_weights: [30, 6] }, { 0: null, 1: 2 })).toEqual({ 2: 6 })
  })
})
