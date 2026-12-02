import { describe, expect, it } from 'vitest'
import { HOLD_UNLOCK_MS, MOVE_CANCEL_PX, movedBeyondThreshold, shouldLockCards } from './card-lock'

describe('card lock helpers', () => {
  it('activates only when enabled on a coarse-pointer device', () => {
    expect(shouldLockCards(false, false)).toBe(false)
    expect(shouldLockCards(false, true)).toBe(false)
    expect(shouldLockCards(true, false)).toBe(false)
    expect(shouldLockCards(true, true)).toBe(true)
  })

  it('cancels a hold only after moving beyond the scroll threshold', () => {
    expect(movedBeyondThreshold({ x: 100, y: 100 }, { x: 104, y: 105 })).toBe(false)
    expect(movedBeyondThreshold({ x: 100, y: 100 }, { x: 100, y: 100 + MOVE_CANCEL_PX })).toBe(false)
    expect(movedBeyondThreshold({ x: 100, y: 100 }, { x: 100, y: 100 + MOVE_CANCEL_PX + 1 })).toBe(true)
  })

  it('uses a 2 second hold duration', () => {
    expect(HOLD_UNLOCK_MS).toBe(2000)
  })
})
