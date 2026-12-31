import { describe, expect, it } from 'vitest'
import { draggedTo, editCurve } from './curve-edit'
import { paAt, type Curve } from './curve-math'

const flow = [0.5, 1, 2, 4, 8, 12, 16, 20, 25, 30]
const curve: Curve = { flow, extra: flow.map((f) => 0.066 * f ** 0.63), highest: 16, points: [] }
const rises = (extra: number[]) => extra.every((e, i) => i === 0 || e > extra[i - 1])
const at = (edited: ReturnType<typeof editCurve>, f: number) => edited.points.find((p) => p.flow === f)!

describe('editing a curve', () => {
  it('has a point at each flow that was measured, and changes nothing by itself', () => {
    const { points, extra } = editCurve(curve, {})
    expect(points.map((p) => p.flow)).toEqual([1, 2, 4, 8, 12, 16])
    expect(at({ points, extra }, 8).text).toBe(paAt(curve, 8).toFixed(3))
    expect(extra).toEqual(curve.extra)
    expect(points.some((p) => p.bad)).toBe(false)
  })
  it('moves one point alone', () => {
    const { points, extra } = editCurve(curve, { 4: '0.07' })
    expect(paAt({ flow, extra }, 8)).toBeCloseTo(0.07, 6)
    expect(points.some((p) => p.bad)).toBe(false)
    expect(extra.filter((e, i) => e !== curve.extra[i])).toHaveLength(1)
  })
  it('takes the flows that were never measured along with the first and last points', () => {
    const { extra } = editCurve(curve, { 1: '0.12', 6: '0.06' })
    expect(extra[0] / curve.extra[0]).toBeCloseTo(extra[1] / curve.extra[1], 9)
    expect(extra[9] / curve.extra[9]).toBeCloseTo(extra[6] / curve.extra[6], 9)
    expect(rises(extra)).toBe(true)
  })
  it('refuses what is no number or passes a neighbor, and takes a decimal comma', () => {
    const { max, min } = at(editCurve(curve, {}), 8)
    for (const text of ['', 'x', '-0.05', '0', String(max + 0.001), String(min - 0.001)]) expect(at(editCurve(curve, { 4: text }), 8).bad, text).toBe(true)
    for (const text of [String(max), String(min), '0,07']) {
      const edited = editCurve(curve, { 4: text })
      expect(at(edited, 8).bad, text).toBe(false)
      expect(rises(edited.extra), text).toBe(true)
    }
  })
  it("keeps a dragged point between its neighbors, and the curve within what Klipper takes", () => {
    const point = at(editCurve(curve, {}), 8)
    expect(draggedTo(point, 99)).toBe(point.max.toFixed(3))
    expect(draggedTo(point, -1)).toBe(point.min.toFixed(3))
    const last = at(editCurve(curve, {}), 16)
    const { extra } = editCurve(curve, { 6: draggedTo(last, 99) })
    expect(extra[9]).toBeLessThanOrEqual(5)
    expect(rises(extra)).toBe(true)
  })
  it('keeps the values of an earlier edit', () => {
    const once = { ...curve, extra: editCurve(curve, { 4: '0.07' }).extra }
    expect(at(editCurve(once, {}), 8).text).toBe('0.070')
  })
})
