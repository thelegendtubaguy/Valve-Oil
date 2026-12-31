// @vitest-environment happy-dom
import { createElement } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { act, render } from '../test/dom'

const first = vi.hoisted(() => ({ slow: true, origin: 'http://192.168.1.51' as string | null }))
vi.mock('../state/peers', () => ({ useSlowStills: () => first.slow, usePrinterAddress: (id?: string) => (id ? first.origin : null) }))
import type { Webcam } from './camera/webcams'

const cam: Webcam = { name: 'front', enabled: true, service: 'mjpegstreamer', stream_url: '/webcam/?action=stream', snapshot_url: '/webcam/?action=snapshot', flip_horizontal: false, flip_vertical: false, rotation: 0, aspect_ratio: '16:9', target_fps: 15 } as Webcam
let asked: string[] = []
/** Whether the browser reaches the other printer's own address. Null is an address that never answers. */
let there: boolean | null = true

beforeEach(() => {
  asked = []
  there = true
  first.slow = true
  first.origin = 'http://192.168.1.51'
  vi.resetModules()
  vi.useFakeTimers()
  vi.stubGlobal('location', new URL('http://max4.test/printer/22222222-2222-4222-8222-222222222222/valve-oil/'))
  // Each image a camera asks for, which arrives at once.
  vi.stubGlobal('Image', class {
    onload: (() => void) | null = null
    onerror: (() => void) | null = null
    decode = async () => {}
    naturalWidth = 16
    naturalHeight = 9
    set src(url: string) {
      if (!url) return
      if (url.startsWith('http://192.168.1.51/valve-oil/')) {
        if (there != null) setTimeout(() => (there ? this.onload?.() : this.onerror?.()))
        return
      }
      asked.push(url)
      setTimeout(() => this.onload?.())
    }
  })
  vi.stubGlobal('IntersectionObserver', undefined)
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

async function shown(ms: number, camera = cam, base?: string) {
  vi.doMock('../state/printer', () => ({ client: { httpBase: `${location.protocol}//max4.test/printer/22222222-2222-4222-8222-222222222222` } }))
  const { CameraView } = await import('./camera/CameraView')
  const { container } = render(createElement(CameraView, { cam: camera, base }))
  await act(() => vi.advanceTimersByTimeAsync(ms))
  return { container, images: () => [...container.querySelectorAll('img')].map((el) => el.src.replace(/&vo_retry=\d+$/, '')) }
}
const THROUGH = /^http:\/\/max4\.test\/printer\/22222222-2222-4222-8222-222222222222\/webcam\/\?action=/

it("streams another printer's camera from that printer, also while the one in between prints", async () => {
  const opened = vi.spyOn(HTMLImageElement.prototype, 'src', 'set')
  const { images } = await shown(5000)
  expect(images()).toEqual(['http://192.168.1.51/webcam/?action=stream'])
  expect(asked).toEqual([])
  expect(opened).toHaveBeenCalledTimes(1)
  opened.mockRestore()
})

it('asks for nothing until it knows, and gives up an address that never answers', async () => {
  first.slow = false
  there = null
  const { images } = await shown(2900)
  expect([images(), asked]).toEqual([[], []])
  await act(() => vi.advanceTimersByTimeAsync(200))
  expect(images()).toEqual(['http://max4.test/printer/22222222-2222-4222-8222-222222222222/webcam/?action=stream'])
})

it.each([
  ["the browser can't reach the other printer", 'http:'],
  ['the page is open over HTTPS', 'https:'],
])('keeps to one still a second through a printer that prints when %s', async (_, protocol) => {
  there = false
  if (protocol === 'https:') first.origin = null
  vi.stubGlobal('location', new URL(`${protocol}//max4.test/printer/22222222-2222-4222-8222-222222222222/valve-oil/`))
  const { images } = await shown(100)
  await act(() => vi.advanceTimersByTimeAsync(5000))
  expect(images()).toEqual([])
  expect(asked.length).toBeGreaterThanOrEqual(4)
  expect(asked.length).toBeLessThanOrEqual(6)
  for (const url of asked) expect(url.replace('https:', 'http:')).toMatch(THROUGH)
})

it('goes through the printer in between once the other address is lost, and back to it on a new try', async () => {
  first.slow = false
  const { container, images } = await shown(100)
  const fail = async () => {
    act(() => void container.querySelector('img')!.dispatchEvent(new Event('error')))
    await act(() => vi.advanceTimersByTimeAsync(100))
  }
  there = false
  await fail()
  expect(images()).toEqual(['http://max4.test/printer/22222222-2222-4222-8222-222222222222/webcam/?action=stream'])
  there = true
  await fail()
  expect(images()).toEqual(['http://192.168.1.51/webcam/?action=stream'])
})

it("never streams a card's camera through the first printer", async () => {
  vi.stubGlobal('location', new URL('http://max4.test/#/printers'))
  first.slow = false
  there = false
  const { images } = await shown(100, cam, 'http://max4.test/printer/22222222-2222-4222-8222-222222222222')
  await act(() => vi.advanceTimersByTimeAsync(5000))
  expect(images()).toEqual([])
  expect(asked.length).toBeGreaterThanOrEqual(4)
  expect(asked.length).toBeLessThanOrEqual(6)
  for (const url of asked) expect(url).toMatch(THROUGH)
})

it('is live again by itself once the other address is back, also while the printer in between prints', async () => {
  there = false
  const { images } = await shown(5000)
  expect(images()).toEqual([])
  there = true
  await act(() => vi.advanceTimersByTimeAsync(30_000))
  await act(() => vi.advanceTimersByTimeAsync(100))
  expect(images()).toEqual(['http://192.168.1.51/webcam/?action=stream'])
})

it("takes an adaptive camera's stills from its own printer at the camera's rate", async () => {
  const { images } = await shown(100, { ...cam, service: 'mjpegstreamer-adaptive', target_fps_idle: 15 })
  await act(() => vi.advanceTimersByTimeAsync(2000))
  expect(images()).toEqual([])
  expect(asked.filter((url) => url.startsWith('http://192.168.1.51/webcam/?action=snapshot')).length).toBeGreaterThan(15)
})

it("streams a camera with an address of its own, which doesn't come through", async () => {
  const { images } = await shown(2000, { ...cam, stream_url: 'http://192.168.1.9/stream' })
  expect(images()).toEqual(['http://192.168.1.9/stream'])
  expect(asked).toEqual([])
})
