import { describe, expect, it } from 'vitest'
import { axisTicks, curveTop, extraAt, FILAMENT_AREA, lineAt, paAt, sampleFlows, stepEnd, type Curve } from './curve-math'

const flow = [0.5, 1, 2, 4, 8, 12, 16, 20, 25, 30]
const curve: Curve = { flow, extra: flow.map((f) => 0.066 * f ** 0.63), highest: 16, points: [] }

describe('the curve', () => {
  it('follows the power it was made with between and beyond its points', () => {
    for (const at of [0.2, 3, 10, 28]) expect(extraAt(curve, at)).toBeCloseTo(0.066 * at ** 0.63, 5)
    expect(extraAt(curve, 0)).toBe(0)
    expect(extraAt({ flow: [], extra: [] }, 5)).toBe(0)
  })
  it('names the pressure advance value that pushes as far', () => {
    expect(lineAt(paAt(curve, 8), 8)).toBeCloseTo(extraAt(curve, 8), 8)
    expect(paAt(curve, 2)).toBeGreaterThan(paAt(curve, 16))
    expect(lineAt(0.04, FILAMENT_AREA)).toBeCloseTo(0.04, 8)
  })
  it('ends a little past what was measured', () => {
    expect(curveTop(curve)).toBe(20)
    expect(curveTop({ ...curve, highest: 30 })).toBe(30)
  })
  it('samples slow, middle, and fast flows that were measured', () => {
    expect(sampleFlows(curve)).toEqual([2, 8, 16])
    expect(sampleFlows({ ...curve, highest: 2 })).toEqual([1, 2])
  })
})

it('steps an axis in round numbers', () => {
  expect(axisTicks(20, 5)).toEqual([0, 5, 10, 15, 20])
  expect(axisTicks(0.43, 4)).toEqual([0, 0.2, 0.4])
  expect(axisTicks(0, 4)).toEqual([0])
})

it('says why a flow did not hold', () => {
  const steps = [{ flow: 4, early: 0.3, force: 0.31 }, { flow: 6, early: 0.4, force: 0.6 }, { flow: 8, early: 0.5, force: 0.5 }, { flow: 10, early: 0, force: 1 }]
  expect([1, 2, 3].map((i) => stepEnd(steps, i))).toEqual(['climbed', 'slipped', 'limit'])
})
