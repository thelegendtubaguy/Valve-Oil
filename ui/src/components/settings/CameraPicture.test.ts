// @vitest-environment happy-dom
import { createElement } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, button, click, render } from '../../test/dom'
import type { CameraState } from '../../state/camera-model'

const START: CameraState = {
  camera: { size: '1280x720', fps: 15, sizes: [{ size: '1920x1080', fps: 10 }, { size: '1280x720', fps: 30 }], rates: [5, 10, 15, 20, 30] },
  controls: [
    { id: 'brightness', kind: 'range', value: 4, min: -128, max: 127, step: 1 },
    { id: 'white_balance_auto', kind: 'switch', value: true },
    { id: 'white_balance', kind: 'range', value: 5600, min: 2800, max: 6500, step: 1 },
    { id: 'backlight', kind: 'range', value: 0, min: 0, max: 1, step: 1 },
    { id: 'power_line', kind: 'choice', value: 1, choices: [0, 1, 2] },
  ],
  changed: false,
  zoom: { factor: 1, x: 0.5, y: 0.5 },
  busy: false,
  zoom_locked: false,
}
const service = vi.hoisted(() => ({ state: null as unknown as CameraState, refuse: null as string | null, posts: [] as [string, unknown][], hold: null as Promise<void> | null }))
vi.stubGlobal('fetch', async (url: string, init: { body?: string }) => {
  const route = String(url).split('/vo-camera/api/')[1]
  const answer = (status: number, value: unknown) => new Response(JSON.stringify(value), { status })
  if (route === 'state') return answer(200, service.state)
  const body = JSON.parse(init.body!)
  service.posts.push([route, body])
  await service.hold
  if (service.refuse) return answer(409, { error: 'x', code: service.refuse })
  const s = structuredClone(service.state)
  if (route === 'control') (s.changed = true), (s.controls.find((c) => c.id === body.id)!.value = body.value)
  if (route === 'zoom') s.zoom = body
  if (route === 'stream') Object.assign(s.camera!, body)
  if (route === 'reset') Object.assign(s, { changed: false, controls: START.controls })
  service.state = s
  return answer(200, s)
})
const { CameraPicture } = await import('./CameraPicture')
const { cameraStore } = await import('../../state/camera')
const { Toasts } = await import('../toast')

const settle = () => act(async () => void (await new Promise((r) => setTimeout(r, 0))))
const labelled = <T extends HTMLElement>(label: string) => document.querySelector<T>(`[aria-label="${label}"]`)
const pick = async (label: string, value: string) => {
  const el = labelled<HTMLInputElement | HTMLSelectElement>(label)!
  await act(async () => {
    const proto = el instanceof HTMLSelectElement ? HTMLSelectElement.prototype : HTMLInputElement.prototype
    Object.getOwnPropertyDescriptor(proto, 'value')!.set!.call(el, value)
    el.dispatchEvent(new Event(el instanceof HTMLSelectElement ? 'change' : 'input', { bubbles: true }))
  })
}
async function open(state: Partial<CameraState> = {}, row?: string) {
  service.state = structuredClone({ ...START, ...state })
  render(createElement('div', null, createElement(CameraPicture, { row, onClose: () => {} }), createElement(Toasts)))
  await settle()
}

beforeEach(() => {
  act(() => cameraStore.set(null))
  Object.assign(service, { refuse: null, posts: [], hold: null })
})

describe('Camera picture', () => {
  it('sets a control as it moves, one at a time and the newest last', async () => {
    await open()
    let release = () => {}
    service.hold = new Promise((r) => (release = r))
    for (const value of ['10', '20', '30']) await pick('Brightness', value)
    expect(labelled<HTMLInputElement>('Brightness')!.value).toBe('30')
    expect(service.posts).toEqual([['control', { id: 'brightness', value: 10 }]])
    release()
    await settle()
    expect(service.posts.slice(1)).toEqual([['control', { id: 'brightness', value: 30 }]])
    expect(labelled<HTMLInputElement>('Brightness')!.value).toBe('30')
    // Only now is there something to put back.
    await click(button(document, 'Reset picture')!)
    await settle()
    expect(labelled<HTMLInputElement>('Brightness')!.value).toBe('4')
    expect(button(document, 'Reset picture')).toBeUndefined()
  })

  it('goes back to what the camera has when it refuses, and says why', async () => {
    await open()
    service.refuse = 'refused'
    await pick('Brightness', '10')
    await settle()
    expect(labelled<HTMLInputElement>('Brightness')!.value).toBe('4')
    expect(document.body.textContent).toContain("The camera didn't take this setting.")
  })

  it('offers a manual value once its automatic one is off', async () => {
    await open()
    expect(labelled('White balance')).toBeNull()
    await click(labelled('Automatic white balance')!)
    await settle()
    expect(labelled('White balance')).not.toBeNull()
  })

  it('keeps the rest under Advanced, open for a search result that is in it', async () => {
    await open()
    expect(labelled('Flicker reduction')).toBeNull()
    await click(button(document, 'Advanced')!)
    expect(labelled<HTMLSelectElement>('Flicker reduction')!.selectedOptions[0].textContent).toBe('50 Hz')
    // An on or off the camera counts as a number.
    await click(labelled('Backlight compensation')!)
    expect(service.posts).toEqual([['control', { id: 'backlight', value: 1 }]])
    document.body.replaceChildren()
    await open({}, 'settings.cameras.picture.power_line')
    expect(labelled('Flicker reduction')).not.toBeNull()
  })

  it('changes the resolution between prints, at a frame rate the camera has there', async () => {
    await open()
    await pick('Resolution', '1920x1080')
    await settle()
    expect(service.posts).toEqual([['stream', { size: '1920x1080', fps: 10 }]])
  })

  it('shows the resolution during a print without a way to change it', async () => {
    await open({ busy: true })
    expect(labelled('Resolution')).toBeNull()
    expect(labelled('Frame rate')).toBeNull()
    expect(document.body.textContent).toContain('1280 × 720')
  })

  it('zooms, and moves the view with the arrow keys only while zoomed in', async () => {
    await open()
    expect(labelled('Drag the picture to choose what it shows.')).toBeNull()
    await pick('Zoom', '2')
    await settle()
    expect(service.posts).toEqual([['zoom', { factor: 2, x: 0.5, y: 0.5 }]])
    const view = labelled('Drag the picture to choose what it shows.')!
    Object.defineProperties(view, { clientWidth: { value: 640 }, clientHeight: { value: 360 } })
    await act(async () => void view.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true })))
    await settle()
    expect(service.posts[1]).toEqual(['zoom', { factor: 2, x: 0.55, y: 0.5 }])
  })

  it('leaves the zoom alone while a timelapse records', async () => {
    await open({ zoom_locked: true, zoom: { factor: 2, x: 0.5, y: 0.5 } })
    expect(labelled('Zoom')).toBeNull()
    expect(labelled('Drag the picture to choose what it shows.')).toBeNull()
    expect(document.body.textContent).toContain('2.0×')
  })
})
