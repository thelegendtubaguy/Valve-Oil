import { describe, expect, it } from 'vitest'
import { drawLedPreview } from './led-preview'

describe('hidden LED previews', () => {
  it('does not mutate styles or classes when progress changes while hidden', () => {
    let styleWrites = 0
    let classWrites = 0
    const cells = Array.from({ length: 4 }, () => ({
      style: {
        get background() {
          return ''
        },
        set background(_value: string) {
          styleWrites += 1
        },
      },
      get className() {
        return ''
      },
      set className(_value: string) {
        classWrites += 1
      },
    }))
    const shown: string[] = []

    drawLedPreview(cells, shown, false, 'status', 0, [255, 255, 255], 100, 3000, 1, 0.1)
    drawLedPreview(cells, shown, false, 'status', 100, [255, 255, 255], 100, 3000, 1, 0.8)

    expect(styleWrites).toBe(0)
    expect(classWrites).toBe(0)
    expect(shown).toEqual([])

    drawLedPreview(cells, shown, true, 'status', 100, [255, 255, 255], 100, 3000, 1, 0.8)
    expect(styleWrites).toBeGreaterThan(0)
  })
})
