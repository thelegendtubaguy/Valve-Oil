// @vitest-environment happy-dom
import { createElement } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { act, button, click, render } from '../../test/dom'
import type { Webcam } from './webcams'

vi.mock('../camera-stills', () => ({ useSnapshots: () => ({ src: null, image: null, failed: false }), stillEveryMs: () => 66, useCameraSource: () => ({ at: (url: string) => url, known: true, stills: false, check: () => {} }) }))
vi.mock('../../state/printer', () => ({ client: { httpBase: 'http://printer.test' } }))
vi.mock('../../lib/browser', () => ({ readLocal: () => null, saveLocal: () => {} }))
vi.mock('../../i18n', () => ({ t: (key: string) => key }))

import { CameraView } from './CameraView'

const cam: Webcam = { name: 'front', enabled: true, service: 'mjpegstreamer', stream_url: '/webcam/?action=stream', snapshot_url: '/webcam/?action=snapshot', flip_horizontal: false, flip_vertical: false, rotation: 0 }
const show = (more: Partial<Webcam> = {}) => render(createElement(CameraView, { cam: { ...cam, ...more }, fit: true })).container
const fire = (el: Element, name: string) => act(() => void el.dispatchEvent(new Event(name)))
const pass = (ms: number) => act(() => void vi.advanceTimersByTime(ms))

beforeEach(() => void vi.useFakeTimers())
afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
})

// The address threw while the card was drawn, which took Pause and Cancel away with it.
it.each([
  ['stream_url', 'mjpegstreamer'],
  ['snapshot_url', 'mjpegstreamer-adaptive'],
  ['stream_url', 'iframe'],
])('says a camera is unavailable when its %s is not an address (%s)', (field, service) => {
  const container = show({ service, [field]: 'http://' })
  expect(container.textContent).toContain('home.camera.unavailable')
  expect(container.querySelector('img, video, iframe, canvas')).toBeNull()
  expect(button(container, 'common.retry')).toBeUndefined()
})

it.each([['mjpegstreamer', 'img', 'load'], ['ipstream', 'video', 'loadeddata']])('keeps asking a lost %s camera until it is back', (service, tag, arrives) => {
  const container = show({ service })
  for (const wait of [1000, 3000, 8000, 30_000, 30_000, 30_000]) {
    fire(container.querySelector(tag)!, 'error')
    expect(container.querySelector(tag)).toBeNull()
    expect(container.textContent).toContain('home.camera.unavailable')
    pass(wait - 1)
    expect(container.querySelector(tag)).toBeNull()
    pass(1)
    expect(container.querySelector(tag)).not.toBeNull()
  }
  // The message stays over a try that hasn't answered yet.
  expect(button(container, 'common.retry')).toBeDefined()
  fire(container.querySelector(tag)!, arrives)
  expect(container.textContent).not.toContain('home.camera.unavailable')
})

it('asks at once on Retry', async () => {
  const container = show()
  for (const wait of [1000, 3000, 8000, 0]) {
    fire(container.querySelector('img')!, 'error')
    pass(wait)
  }
  expect(container.querySelector('img')).toBeNull()
  await click(button(container, 'common.retry')!)
  expect(container.querySelector('img')).not.toBeNull()
  expect(container.textContent).not.toContain('home.camera.unavailable')
})

it("shows a camera's own page", () => {
  expect(show({ service: 'iframe', stream_url: 'http://camera.test/live' }).querySelector('iframe')!.src).toBe('http://camera.test/live')
})

it('plays HLS where the browser can, and says so where it cannot', () => {
  const plays = vi.spyOn(HTMLMediaElement.prototype, 'canPlayType').mockReturnValue('maybe')
  const hls = { service: 'hlsstream', stream_url: '/live.m3u8' }
  expect(show(hls).querySelector('video')!.src).toBe('http://printer.test/live.m3u8')
  plays.mockReturnValue('')
  const container = show(hls)
  expect(container.querySelector('video')).toBeNull()
  expect(container.textContent).toContain('home.camera.cant_play')
})
