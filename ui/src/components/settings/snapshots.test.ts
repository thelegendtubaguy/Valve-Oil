import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { RETRY_MS, startSnapshots } from './snapshots'

type Fake = { onload: (() => void) | null; onerror: (() => void) | null; src: string }

function camera() {
  const asked: Fake[] = []
  const image = () => {
    const img: Fake = { onload: null, onerror: null, src: '' }
    asked.push(img)
    return img as unknown as HTMLImageElement
  }
  return { asked, image }
}

beforeEach(() => vi.useFakeTimers())
afterEach(() => vi.useRealTimers())

it('asks for the next still only once the last has arrived, so a slow link still paints', async () => {
  const cam = camera()
  const shown: string[] = []
  const stop = startSnapshots('/webcam/?action=snapshot', 66, (src) => shown.push(src), () => {}, cam.image)
  expect(cam.asked).toHaveLength(1)
  expect(cam.asked[0].src).toMatch(/^\/webcam\/\?action=snapshot&t=/)

  // A still that takes a second to arrive isn't abandoned for a new one.
  await vi.advanceTimersByTimeAsync(1000)
  expect(cam.asked).toHaveLength(1)
  cam.asked[0].onload!()
  expect(shown).toEqual([cam.asked[0].src])

  // It took longer than the pace, so the next is asked for at once.
  await vi.advanceTimersByTimeAsync(0)
  expect(cam.asked).toHaveLength(2)

  // A fast one waits for the pace.
  cam.asked[1].onload!()
  await vi.advanceTimersByTimeAsync(50)
  expect(cam.asked).toHaveLength(2)
  await vi.advanceTimersByTimeAsync(16)
  expect(cam.asked).toHaveLength(3)

  stop()
  expect(cam.asked[2].src).toBe('')
  await vi.advanceTimersByTimeAsync(10_000)
  expect(cam.asked).toHaveLength(3)
})

it('tries again after a still that failed, and shows the next one that loads', async () => {
  const cam = camera()
  const events: string[] = []
  const stop = startSnapshots('/snap', 10_000, () => events.push('still'), () => events.push('failed'), cam.image)
  cam.asked[0].onerror!()
  expect(events).toEqual(['failed'])
  await vi.advanceTimersByTimeAsync(10_000)
  expect(cam.asked).toHaveLength(2)
  cam.asked[1].onload!()
  expect(events).toEqual(['failed', 'still'])
  stop()
})

it('waits RETRY_MS after a failure at the preview pace', async () => {
  const cam = camera()
  const stop = startSnapshots('/snap', 66, () => {}, () => {}, cam.image)
  cam.asked[0].onerror!()
  await vi.advanceTimersByTimeAsync(RETRY_MS - 1)
  expect(cam.asked).toHaveLength(1)
  await vi.advanceTimersByTimeAsync(1)
  expect(cam.asked).toHaveLength(2)
  stop()
})
