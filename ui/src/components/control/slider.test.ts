import { describe, expect, it } from 'vitest'
import { printerValueReplacesDraft } from './step-burst'

describe('Slider', () => {
  it("keeps the dragged value when the printer's changes mid-drag or during arrow keys", () => {
    expect(printerValueReplacesDraft(true, false)).toBe(false)
    expect(printerValueReplacesDraft(false, true)).toBe(false)
  })
  it("shows the printer's value otherwise", () => {
    expect(printerValueReplacesDraft(false, false)).toBe(true)
  })
})
