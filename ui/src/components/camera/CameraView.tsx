import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { Camera, RotateCcw } from 'lucide-react'
import { stopImage, stopVideo, useOnScreen, usePageVisible, useWindowFocused } from '../visibility'
import { stillEveryMs, useCameraSource, useSnapshots } from '../camera-stills'
import { client } from '../../state/printer'
import { readLocal, saveLocal } from '../../lib/browser'
import { t } from '../../i18n'
import { cameraAddress, cameraKind, playsVideo, type Webcam } from './webcams'

/** Full screen for the camera: the browser's, or where a page element can't have it (iPhone), the whole page. */
function useFullScreen() {
  const box = useRef<HTMLDivElement>(null)
  const [native, setNative] = useState(false)
  const [page, setPage] = useState(false)
  useEffect(() => {
    const onChange = () => setNative(document.fullscreenElement != null && document.fullscreenElement === box.current)
    document.addEventListener('fullscreenchange', onChange)
    return () => document.removeEventListener('fullscreenchange', onChange)
  }, [])
  useEffect(() => {
    if (!page) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setPage(false)
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [page])
  const toggle = () => {
    if (native) void document.exitFullscreen?.()
    else if (page) setPage(false)
    else if (document.fullscreenEnabled && box.current?.requestFullscreen) box.current.requestFullscreen().catch(() => setPage(true))
    else setPage(true)
  }
  return { box, page, full: native || page, toggle }
}

/** The widest a camera of this shape can be and stay under the height Home's layout caps it at, if any. */
export const camMaxWidth = (ratio: number) => `calc(var(--cam-max-h, 100000px) * ${ratio})`

const shapeKey = (cam: Webcam, base = '') => `vo-camera-shape:${base}${cam.stream_url}`
/** The width over height this browser last measured in the camera's stream. */
export const savedShape = (cam: Webcam, base?: string) => Number(readLocal(shapeKey(cam, base))) || null

/** The camera's width over height: Moonraker's aspect_ratio ("4:3"), turned for a 90° or 270° rotation. */
export function cameraRatio(cam: Webcam, measured?: number | null) {
  const m = /^(\d+(?:\.\d+)?):(\d+(?:\.\d+)?)$/.exec(cam.aspect_ratio ?? '')
  const r = measured ?? (m ? Number(m[1]) / Number(m[2]) : 16 / 9)
  return cam.rotation % 180 ? 1 / r : r
}

/** How long after each failure in a row a stream is asked for again. The last one repeats, as a camera can take a minute to restart. */
const RETRY_MS = [1000, 3000, 8000, 30_000]

/**
 * One camera's stream with its name and Full screen. `fit` gives it the camera's own shape, and in a row of cameras a
 * share of the width in proportion to that shape, so cameras side by side are the same height. Without it the camera is
 * shown whole in a 16:9 frame. `name` replaces the
 * name tag, for a camera picker. `base` is the web server of a camera that isn't the shown printer's, on a page with
 * many of them.
 */
export function CameraView({ cam, toggle, fit, name, base }: { cam: Webcam; toggle?: ReactNode; fit?: boolean; name?: ReactNode; base?: string }) {
  const [failed, setFailed] = useState(false)
  const [exhausted, setExhausted] = useState(false)
  const [retryKey, setRetryKey] = useState(0)
  const failures = useRef(0)
  const retryTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  // The stream's own size, once its first frame arrives, so the card takes the camera's shape without letterboxing.
  // The shape last measured in this browser comes first, so a reload doesn't change the card's height.
  const [measured, setMeasured] = useState<number | null>(() => savedShape(cam, base))
  const [shapeRead, setShapeRead] = useState(false)
  const img = useRef<HTMLImageElement | null>(null)
  const video = useRef<HTMLVideoElement | null>(null)
  const canvas = useRef<HTMLCanvasElement | null>(null)
  const fs = useFullScreen()
  // The stream runs only while someone can see it, with the tab shown and the camera on screen. Each stream keeps the
  // camera capturing at full rate on the printer and sends every frame over its Wi-Fi.
  const pageVisible = usePageVisible()
  const onScreen = useOnScreen(fs.box)
  const seen = pageVisible && onScreen
  const at = (url: string) => cameraAddress(url, base ?? client.httpBase)
  const address = at(cam.stream_url)
  const source = useCameraSource(address ?? '', seen, base != null)
  const live = seen && source.known
  const streamUrl = address && source.at(address)
  const clearRetry = () => {
    if (retryTimer.current) clearTimeout(retryTimer.current)
    retryTimer.current = null
  }
  const retry = () => {
    clearRetry()
    failures.current = 0
    setFailed(false)
    setExhausted(false)
    setRetryKey((key) => key + 1)
  }
  useEffect(() => {
    clearRetry()
    failures.current = 0
    setFailed(false)
    setExhausted(false)
    setShapeRead(false)
    return clearRetry
  }, [streamUrl])
  // Paused, a retry waits; back, the stream starts again on a new connection, so the browser can't show a cached frame.
  // The new address is set in the same render that shows the image again, so the stream is asked for once.
  const [wasLive, setWasLive] = useState(live)
  if (live !== wasLive) {
    setWasLive(live)
    if (live) {
      setFailed(false)
      setRetryKey((key) => key + 1)
    }
  }
  useEffect(() => {
    if (!live) clearRetry()
  }, [live])
  // An adaptive camera shows stills at its FPS target, and at its target for an unfocused page while this one isn't
  // focused, as Fluidd does, rather than its full-rate stream. So does one whose stream would pass through a printer
  // that prints.
  const kind = source.stills ? 'stills' : cameraKind(cam)
  const adaptive = kind === 'stills'
  const stillAddress = adaptive ? at(cam.snapshot_url) : null
  const focused = useWindowFocused()
  const stills = useSnapshots(stillAddress && live ? source.at(stillAddress) : null, stillEveryMs(source.stills ? 1 : focused ? cam.target_fps : cam.target_fps_idle))
  const still = live && !stills.failed ? stills.image : null
  const unplayable = kind === 'video' && !playsVideo(cam)
  const unavailable = adaptive ? !stillAddress || (live && stills.failed) : !streamUrl || unplayable || failed || exhausted
  const readShape = (width: number, height: number) => {
    if (!width || !height) return
    const shape = width / height
    saveLocal(shapeKey(cam, base), String(shape))
    setMeasured(shape)
    setShapeRead(true)
  }
  const arrived = (width: number, height: number) => {
    clearRetry()
    failures.current = 0
    setExhausted(false)
    if (fit && !shapeRead) readShape(width, height)
  }
  const lost = () => {
    clearRetry()
    const attempt = failures.current++
    setFailed(true)
    if (attempt >= RETRY_MS.length - 1) setExhausted(true)
    source.check()
    retryTimer.current = setTimeout(() => {
      retryTimer.current = null
      setFailed(false)
      setRetryKey((key) => key + 1)
    }, RETRY_MS[Math.min(attempt, RETRY_MS.length - 1)])
  }
  // Not every browser reports a stream's first frame as loaded, so its size is looked for until it arrives.
  const showing = !adaptive && live && !failed && streamUrl != null && !unplayable
  const awaited = showing && kind === 'mjpeg' && ((fit && !shapeRead) || exhausted)
  useEffect(() => {
    if (!awaited) return
    const t = setInterval(() => {
      const el = img.current
      if (!el?.naturalWidth) return
      clearInterval(t)
      arrived(el.naturalWidth, el.naturalHeight)
    }, 250)
    return () => clearInterval(t)
    // arrived is made anew each render, and what it reads changes only with the stream, which is listed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [awaited, cam.stream_url])
  let src = streamUrl
  if (src && retryKey && kind !== 'page') {
    const url = new URL(src)
    url.searchParams.set('vo_retry', String(retryKey))
    src = url.toString()
  }
  // An image or video created during an abandoned render would start a stream without ever running its cleanup.
  useLayoutEffect(() => {
    if (!showing || !src) return
    const [image, player] = [img.current, video.current]
    if (image) image.src = src
    if (player) player.src = src
    return () => {
      stopImage(image)
      stopVideo(player)
    }
  }, [showing, src, kind])
  // Stills are drawn on a canvas, which keeps the last one until the next is drawn over it. In an <img>, a camera can
  // strobe in Firefox as each still takes the last one's place. Setting a canvas's size clears it, so only a new size is set.
  useLayoutEffect(() => {
    const el = canvas.current
    if (!still || !el) return
    if (el.width !== still.naturalWidth) el.width = still.naturalWidth
    if (el.height !== still.naturalHeight) el.height = still.naturalHeight
    el.getContext('2d')?.drawImage(still, 0, 0)
    if (fit && !shapeRead) readShape(still.naturalWidth, still.naturalHeight)
    // readShape is made anew each render, and what it reads changes only with the still, which is listed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [still, fit, shapeRead])
  const transform = [cam.flip_horizontal ? 'scaleX(-1)' : '', cam.flip_vertical ? 'scaleY(-1)' : '', cam.rotation ? `rotate(${cam.rotation}deg)` : '', !fit && !fs.full && cam.rotation % 180 ? 'scale(0.5625)' : ''].join(' ')
  const size = fs.page ? 'fixed inset-0 z-80' : fs.full ? 'relative' : fit ? 'relative min-w-0 flex-(--cam-flex) rounded-[10px] @max-[480px]:w-full @max-[480px]:flex-none' : 'relative aspect-video w-full rounded-[10px]'
  const ratio = cameraRatio(cam, measured)
  return (
    <div ref={fs.box} className={`overflow-hidden bg-[#14161b] ${size}`} style={fit && !fs.full ? { aspectRatio: ratio, '--cam-flex': `${ratio} 1 0`, maxWidth: camMaxWidth(ratio) } as CSSProperties : undefined} onDoubleClick={fs.toggle}>
      {still && <canvas ref={canvas} role="img" aria-label={cam.name} className="absolute inset-0 h-full w-full object-contain" style={{ transform }} />}
      {showing && kind === 'mjpeg' && (
        <img ref={img} alt={cam.name} className="absolute inset-0 h-full w-full object-contain" style={{ transform }} onLoad={(e) => arrived(e.currentTarget.naturalWidth, e.currentTarget.naturalHeight)} onError={lost} />
      )}
      {showing && kind === 'video' && (
        // A live video that ends has lost its camera.
        <video ref={video} aria-label={cam.name} autoPlay muted playsInline className="absolute inset-0 h-full w-full object-contain" style={{ transform }} onLoadedData={(e) => arrived(e.currentTarget.videoWidth, e.currentTarget.videoHeight)} onError={lost} onEnded={lost} />
      )}
      {showing && kind === 'page' && <iframe src={src ?? undefined} title={cam.name} className="absolute inset-0 h-full w-full border-0" style={{ transform }} />}
      {unavailable && (
        <div className="absolute inset-0 grid place-content-center justify-items-center gap-2 bg-[#14161b] p-4 text-center text-[#9aa1ad]">
          <span className="flex items-center gap-2">
            <Camera size={16} className="flex-none" /> {unplayable ? t('home.camera.cant_play') : t('home.camera.unavailable')}
          </span>
          {exhausted && (
            <button className="btn btn-sm" onClick={retry}>
              <RotateCcw size={13} /> {t('common.retry')}
            </button>
          )}
        </div>
      )}
      <div className="absolute top-2.5 left-2.5 z-10">{name ?? <span className="cam-tag">{cam.name}</span>}</div>
      <button className="cam-full absolute right-2.5 bottom-2.5 rounded-md border-0 bg-black/50 px-2 py-0.5 text-[11px] text-white" onClick={fs.toggle}>
        {fs.full ? t('common.close') : t('home.camera.full_screen')}
      </button>
      {!fs.full && toggle}
    </div>
  )
}
