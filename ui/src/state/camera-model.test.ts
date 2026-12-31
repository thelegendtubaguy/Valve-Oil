import { describe, expect, it } from 'vitest'
import { ADVANCED_CONTROLS, clamped, dragged, PICTURE_CONTROLS, ratesFor, shownControls, type CameraControl } from './camera-model'

const upright = { flip_horizontal: false, flip_vertical: false, rotation: 0 }
const middle = { factor: 2, x: 0.5, y: 0.5 }

describe('dragged', () => {
  it('moves the view against the drag, by the share of the whole picture the drag covers', () => {
    expect(dragged(middle, 64, 0, 640, 360, upright)).toEqual({ factor: 2, x: 0.45, y: 0.5 })
    expect(dragged(middle, 0, -36, 640, 360, upright)).toEqual({ factor: 2, x: 0.5, y: 0.55 })
  })
  it('follows the pointer on a picture the page flips or turns', () => {
    const at = (cam: Partial<typeof upright>) => dragged(middle, 32, 0, 640, 640, { ...upright, ...cam })
    expect(at({ flip_horizontal: true }).x).toBeCloseTo(0.525)
    expect(at({ rotation: 180 }).x).toBeCloseTo(0.525)
    // Turned a quarter clockwise, the picture's up is to the right.
    expect(at({ rotation: 90 }).x).toBeCloseTo(0.5)
    expect(at({ rotation: 90 }).y).toBeCloseTo(0.525)
  })
  it('stops at the edge of the picture', () => {
    expect(dragged(middle, 9999, -9999, 640, 360, upright)).toEqual({ factor: 2, x: 0.25, y: 0.75 })
    expect(clamped({ factor: 1, x: 0.25, y: 0.75 })).toEqual({ factor: 1, x: 0.5, y: 0.5 })
  })
})

describe('shownControls', () => {
  const controls: CameraControl[] = [
    { id: 'exposure', kind: 'range', value: 100, min: 1, max: 5000, step: 1 },
    { id: 'exposure_auto', kind: 'switch', value: false },
    { id: 'white_balance', kind: 'range', value: 5600, min: 2800, max: 6500, step: 1 },
    { id: 'white_balance_auto', kind: 'switch', value: true },
  ]
  it('leaves a manual value out while its automatic one is on, and keeps the order given', () => {
    expect(shownControls(controls, PICTURE_CONTROLS).map((c) => c.id)).toEqual(['white_balance_auto'])
    expect(shownControls(controls, ADVANCED_CONTROLS).map((c) => c.id)).toEqual(['exposure_auto', 'exposure'])
  })
})

describe('ratesFor', () => {
  it('offers what the camera sends at the size, and the rate set', () => {
    const camera = { size: '1920x1080', fps: 12, sizes: [{ size: '1920x1080', fps: 25 }], rates: [5, 10, 15, 20, 30] }
    expect(ratesFor(camera)).toEqual([5, 10, 12, 15, 20])
  })
})
