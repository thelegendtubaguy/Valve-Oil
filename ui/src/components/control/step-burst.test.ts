import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { STEP_BURST_MS, STEP_HOLD_MS, stepBurst } from './step-burst'

describe('stepBurst', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  const make = () => {
    const sent: number[] = []
    const shown: (number | null)[] = []
    const b = stepBurst({ send: (v) => sent.push(v), show: (v) => shown.push(v) })
    return { b, sent, shown }
  }

  it('takes three quick clicks as three steps, sent once', () => {
    const { b, sent, shown } = make()
    // The printer still reports 200 for every click, as it answers about a second later.
    for (let i = 0; i < 3; i++) b.click(b.base(200) + 5)
    expect(shown).toEqual([205, 210, 215])
    expect(sent).toEqual([])
    vi.advanceTimersByTime(STEP_BURST_MS)
    expect(sent).toEqual([215])
  })

  it('keeps showing the value asked for until the printer reports it', () => {
    const { b, shown } = make()
    b.click(b.base(200) + 5)
    vi.advanceTimersByTime(STEP_BURST_MS)
    b.seen(200)
    expect(shown.at(-1)).toBe(205)
    b.seen(205)
    expect(shown.at(-1)).toBeNull()
    expect(b.base(205)).toBe(205)
  })

  it('shows the printer again when it never reports the value sent', () => {
    const { b, shown } = make()
    b.click(b.base(200) + 5)
    vi.advanceTimersByTime(STEP_BURST_MS + STEP_HOLD_MS)
    expect(shown.at(-1)).toBeNull()
    expect(b.base(200)).toBe(200)
  })

  it("doesn't take the printer's old value as the answer while clicks are still coming", () => {
    const { b, sent } = make()
    b.click(b.base(200) + 5)
    b.seen(205)
    b.click(b.base(205) + 5)
    vi.advanceTimersByTime(STEP_BURST_MS)
    expect(sent).toEqual([210])
  })

  it('sends nothing when the clicks end where the printer is', () => {
    const { b, sent, shown } = make()
    b.click(b.base(200) + 5)
    b.click(b.base(200) - 5)
    vi.advanceTimersByTime(STEP_BURST_MS)
    expect(sent).toEqual([])
    expect(shown.at(-1)).toBeNull()
  })

  it('sends a waiting value at once when flushed, and forgets it when cancelled', () => {
    const { b, sent } = make()
    b.click(b.base(1) + 1)
    b.flush()
    expect(sent).toEqual([2])
    b.click(b.base(2) + 1)
    b.cancel()
    vi.advanceTimersByTime(STEP_BURST_MS)
    expect(sent).toEqual([2])
  })
})
