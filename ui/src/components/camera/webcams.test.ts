import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Webcam } from './webcams'

const client = vi.hoisted(() => ({
  state: 'closed',
  call: vi.fn(),
  notices: new Set<(params: unknown[]) => void>(),
  states: new Set<(state: string) => void>(),
}))
vi.mock('../../state/printer', () => ({
  client: {
    get state() { return client.state },
    call: client.call,
    on: (_name: string, fn: (params: unknown[]) => void) => { client.notices.add(fn); return () => { client.notices.delete(fn) } },
    onState: (fn: (state: string) => void) => { client.states.add(fn); return () => { client.states.delete(fn) } },
  },
}))

import { cameraAddress, cameraKind, streams, webcamStore } from './webcams'

const cam = (name: string): Webcam => ({ name, enabled: true, service: 'mjpegstreamer', stream_url: `/${name}`, snapshot_url: '', flip_horizontal: false, flip_vertical: false, rotation: 0 })
const tick = () => new Promise((resolve) => setTimeout(resolve, 0))

afterEach(() => {
  expect(client.notices.size).toBe(0)
  expect(client.states.size).toBe(0)
  client.call.mockReset()
  client.state = 'closed'
  webcamStore.set([])
})

describe('shared Home and Tune cameras', () => {
  it('uses one request and one listener for two mounted consumers, then detaches both', async () => {
    client.state = 'open'
    client.call.mockResolvedValue({ webcams: [cam('front'), { ...cam('call'), service: 'webrtc-go2rtc' }] })
    const first = webcamStore.subscribe(() => {})
    const second = webcamStore.subscribe(() => {})
    await tick()
    expect(client.call).toHaveBeenCalledTimes(1)
    expect(webcamStore.get()?.map((c) => c.name)).toEqual(['front'])
    expect(client.notices.size).toBe(1)
    expect(client.states.size).toBe(1)
    first()
    expect(client.notices.size).toBe(1)
    second()
  })

  it('ignores a stale reply after a notification or unmount and loads on reconnect', async () => {
    client.state = 'open'
    const requests: ((value: { webcams: Webcam[] }) => void)[] = []
    client.call.mockImplementation(() => new Promise((resolve) => { requests.push(resolve) }))
    const off = webcamStore.subscribe(() => {})
    client.notices.values().next().value?.([{ webcams: [cam('new')] }])
    requests[0]({ webcams: [cam('old')] })
    await tick()
    expect(webcamStore.get()?.map((c) => c.name)).toEqual(['new'])
    client.state = 'closed'
    client.states.values().next().value?.('closed')
    client.state = 'open'
    client.states.values().next().value?.('open')
    off()
    requests[1]({ webcams: [cam('late')] })
    await tick()
    expect(webcamStore.get()?.map((c) => c.name)).toEqual(['new'])
  })
})

describe('which cameras show, and how', () => {
  it('shows every type Settings offers', () => {
    const kinds = ['mjpegstreamer-adaptive', 'mjpegstreamer', 'uv4l-mjpeg', 'hlsstream', 'ipstream', 'iframe'].map((service) => cameraKind({ service, stream_url: '/camera' }))
    expect(kinds).toEqual(['stills', 'mjpeg', 'mjpeg', 'video', 'video', 'page'])
  })

  it("leaves out WebRTC, whatever its address says, and cameras that are off", () => {
    const list = ['webrtc-camerastreamer', 'webrtc-go2rtc', 'webrtc-mediamtx'].map((service) => ({ ...cam('call'), service, stream_url: '/stream.html' }))
    expect(streams([...list, { ...cam('off'), enabled: false }, cam('front')]).map((c) => c.name)).toEqual(['front'])
  })

  it('has no address for one a page cannot open', () => {
    const at = (address: string) => cameraAddress(address, 'http://printer.test')
    expect(at('/webcam/?action=stream')).toBe('http://printer.test/webcam/?action=stream')
    expect(at('https://camera.test/live.m3u8')).toBe('https://camera.test/live.m3u8')
    expect(['http://', 'http://192.168.1.300/', 'rtsp://camera.test/live', 'javascript:alert(1)'].map(at)).toEqual([null, null, null, null])
  })
})
