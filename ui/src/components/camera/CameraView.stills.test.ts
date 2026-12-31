// @vitest-environment happy-dom
import { createElement } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { render } from '../../test/dom'
import type { Webcam } from './webcams'

const stills = vi.hoisted(() => ({ image: null as HTMLImageElement | null }))
vi.mock('../camera-stills', () => ({ useSnapshots: (url: string | null) => ({ src: null, image: url ? stills.image : null, failed: false }), stillEveryMs: () => 66, useCameraSource: () => ({ at: (url: string) => url, known: true, stills: false, check: () => {} }) }))
vi.mock('../../state/printer', () => ({ client: { httpBase: 'http://printer.test' } }))
vi.mock('../../lib/browser', () => ({ readLocal: () => null, saveLocal: () => {} }))
vi.mock('../../i18n', () => ({ t: (key: string) => key }))

import { CameraView } from './CameraView'

const cam: Webcam = { name: 'side', enabled: true, service: 'mjpegstreamer-adaptive', stream_url: '/webcam2/?action=stream', snapshot_url: '/webcam2/?action=snapshot', flip_horizontal: false, flip_vertical: false, rotation: 0, target_fps: 15, target_fps_idle: 5 }

const still = (naturalWidth: number, naturalHeight: number) => ({ naturalWidth, naturalHeight }) as HTMLImageElement
afterEach(() => vi.restoreAllMocks())

// In an <img>, the camera strobed in Firefox as each still took the last one's place.
it("draws an adaptive camera's next still over the last, without clearing it", () => {
  const drawImage = vi.fn()
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({ drawImage } as unknown as CanvasRenderingContext2D)
  const first = (stills.image = still(1920, 1080))
  const { container, rerender } = render(createElement(CameraView, { cam }))
  const canvas = container.querySelector('canvas')!
  expect(container.querySelector('img')).toBeNull()
  expect([canvas.width, canvas.height]).toEqual([1920, 1080])
  expect(drawImage).toHaveBeenLastCalledWith(first, 0, 0)

  // Setting a canvas's size, even to the same one, clears it.
  const sized = vi.spyOn(canvas, 'width', 'set')
  const next = (stills.image = still(1920, 1080))
  rerender(createElement(CameraView, { cam: { ...cam } }))
  expect(container.querySelector('canvas')).toBe(canvas)
  expect(drawImage).toHaveBeenLastCalledWith(next, 0, 0)
  expect(sized).not.toHaveBeenCalled()
})
