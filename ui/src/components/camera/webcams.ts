import { client } from '../../state/printer'
import { createStore, useStore, type Store } from '../../lib/store'
import { readLocal, saveLocal } from '../../lib/browser'
import { resolveAddress } from '../../lib/page'

export type Webcam = { name: string; enabled: boolean; service: string; stream_url: string; snapshot_url: string; flip_horizontal: boolean; flip_vertical: boolean; rotation: number; aspect_ratio?: string; target_fps?: number; target_fps_idle?: number }

const WEBCAMS_KEY = 'vo-webcams'

/** The list this browser last read, or null when it has read none. */
function savedWebcams(): Webcam[] | null {
  const text = readLocal(WEBCAMS_KEY)
  if (text == null) return null
  try {
    const v = JSON.parse(text)
    return Array.isArray(v) ? v.filter((c) => c && typeof c.name === 'string' && typeof c.stream_url === 'string') : null
  } catch {
    return null
  }
}

/** What shows a camera: stills, an MJPEG image, a video, or the camera's own web page. Null for WebRTC and the like, which the UI can't show. */
export function cameraKind({ service, stream_url }: Pick<Webcam, 'service' | 'stream_url'>): 'stills' | 'mjpeg' | 'video' | 'page' | null {
  if (service === 'mjpegstreamer-adaptive') return 'stills'
  if (service === 'ipstream' || service === 'hlsstream') return 'video'
  if (service === 'iframe') return 'page'
  return !/webrtc|jmuxer/i.test(service) && /mjpeg|uv4l|stream/i.test(service + stream_url) ? 'mjpeg' : null
}

/** Whether this browser plays the camera's video. Firefox on a computer has no HLS. */
export const playsVideo = ({ service }: Pick<Webcam, 'service'>) => service !== 'hlsstream' || document.createElement('video').canPlayType('application/vnd.apple.mpegurl') !== ''

/** A camera's address as this page reaches it, or null for one that isn't a web address. */
export function cameraAddress(address: string, base: string): string | null {
  try {
    const url = resolveAddress(address, base)
    return /^https?:/.test(url) ? url : null
  } catch {
    return null
  }
}

/** The enabled cameras the UI can show, in Moonraker's order. */
export const streams = (list: Webcam[]) => list.filter((w) => w.enabled !== false && cameraKind(w) != null)

// Home and Tune share one list and one Moonraker listener while either has a mounted camera consumer.
const webcams = createStore<Webcam[] | null>(savedWebcams())

function takeWebcams(list: Webcam[]) {
  const shown = streams(list)
  const text = JSON.stringify(shown)
  saveLocal(WEBCAMS_KEY, text)
  if (text !== JSON.stringify(webcams.get())) webcams.set(shown)
}

let subscribers = 0
let detach: (() => void)[] = []
let revision = 0
function watchWebcams() {
  const load = () => {
    const request = ++revision
    client.call<{ webcams: Webcam[] }>('server.webcams.list').then(
      (r) => { if (subscribers && request === revision) takeWebcams(r.webcams) },
      () => { if (subscribers && request === revision) webcams.set([]) },
    )
  }
  detach = [client.on('notify_webcams_changed', (p) => {
    const list = (p[0] as { webcams?: Webcam[] } | undefined)?.webcams
    if (Array.isArray(list)) {
      ++revision
      takeWebcams(list)
    }
  }), client.onState((conn) => {
    if (conn === 'open') load()
    else ++revision
  })]
  if (client.state === 'open') load()
}

export const webcamStore: Store<Webcam[] | null> = {
  ...webcams,
  subscribe(fn) {
    const off = webcams.subscribe(fn)
    if (++subscribers === 1) watchWebcams()
    return () => {
      off()
      if (--subscribers === 0) {
        ++revision
        for (const stop of detach) stop()
        detach = []
      }
    }
  },
}

/**
 * Moonraker's enabled cameras that the UI can show, in its order. It starts from the list this browser last read, so after a
 * reload the camera card is there from the start rather than arriving and pushing the cards below it down. Null until
 * a list is known: a browser that has never read one waits for Moonraker's.
 */
export function useWebcams(): Webcam[] | null {
  return useStore(webcamStore, (c) => c)
}
