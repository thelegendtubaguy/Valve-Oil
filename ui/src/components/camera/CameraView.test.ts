import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import type { Webcam } from './webcams'

const visibility = vi.hoisted(() => ({ page: true, onScreen: true }))
vi.mock('../visibility', () => ({ usePageVisible: () => visibility.page, useOnScreen: () => visibility.onScreen, useWindowFocused: () => true, stopImage: (el: { removeAttribute: (name: string) => void } | null) => el?.removeAttribute('src') }))
vi.stubGlobal('location', new URL('http://printer.test/'))
vi.mock('../../state/printer', () => ({ client: { httpBase: 'http://printer.test' } }))
vi.mock('../../lib/browser', () => ({ readLocal: () => null, saveLocal: () => {} }))
vi.mock('../../i18n', () => ({ t: (key: string) => key }))

import { CameraView, cameraRatio } from './CameraView'

const cam: Webcam = { name: 'front', enabled: true, service: 'mjpegstreamer', stream_url: '/camera', snapshot_url: '', flip_horizontal: false, flip_vertical: false, rotation: 0, aspect_ratio: '4:3' }

describe('shared camera view', () => {
  it('keeps the aspect ratio including rotation', () => {
    expect(cameraRatio(cam)).toBeCloseTo(4 / 3)
    expect(cameraRatio({ ...cam, rotation: 90 })).toBeCloseTo(3 / 4)
  })

  it('renders only a visible camera and waits for mount before opening its stream', () => {
    visibility.page = false
    visibility.onScreen = true
    expect(renderToStaticMarkup(createElement(CameraView, { cam, fit: true }))).not.toContain('<img')
    visibility.page = true
    visibility.onScreen = false
    expect(renderToStaticMarkup(createElement(CameraView, { cam, fit: true }))).not.toContain('<img')
    visibility.onScreen = true
    const visible = renderToStaticMarkup(createElement(CameraView, { cam, fit: true }))
    expect(visible).toContain('<img')
    expect(visible).not.toContain('http://printer.test/camera')
  })
})
