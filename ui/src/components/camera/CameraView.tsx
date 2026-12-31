import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { Camera, RotateCcw } from 'lucide-react'
import { stopImage, useOnScreen, usePageVisible, useWindowFocused } from '../visibility'
import { stillEveryMs, useCameraSource, useSnapshots } from '../camera-stills'
import { client } from '../../state/printer'
import { readLocal, saveLocal } from '../../lib/browser'
import { resolveAddress } from '../../lib/page'
import { t } from '../../i18n'
import type { Webcam } from './webcams'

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
  const canvas = useRef<HTMLCanvasElement | null>(null)
  const fs = useFullScreen()
  // The stream runs only while someone can see it, with the tab shown and the camera on screen. Each stream keeps the
  // camera capturing at full rate on the printer and sends every frame over its Wi-Fi.
  const pageVisible = usePageVisible()
  const onScreen = useOnScreen(fs.box)
  const seen = pageVisible && onScreen
  const at = (url: string) => resolveAddress(url, base ?? client.httpBase)
  const source = useCameraSource(at(cam.stream_url), seen, base != null)
  const live = seen && source.known
  const streamUrl = source.at(at(cam.stream_url))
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
    if (live && failures.current <= 3) {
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
  const adaptive = cam.service === 'mjpegstreamer-adaptive' || source.stills
  const focused = useWindowFocused()
  const stills = useSnapshots(adaptive && live ? source.at(at(cam.snapshot_url)) : null, stillEveryMs(source.stills ? 1 : focused ? cam.target_fps : cam.target_fps_idle))
  const still = live && !stills.failed ? stills.image : null
  const unavailable = adaptive ? live && stills.failed : failed
  const readShape = (el: HTMLImageElement | null) => {
    if (!el?.naturalWidth || !el.naturalHeight) return false
    const shape = el.naturalWidth / el.naturalHeight
    saveLocal(shapeKey(cam, base), String(shape))
    setMeasured(shape)
    setShapeRead(true)
    return true
  }
  // Not every browser reports a stream's first frame as loaded, so its size is looked for until it arrives.
  const showing = !adaptive && live && !failed
  useEffect(() => {
    if (!fit || shapeRead || !showing) return
    const t = setInterval(() => readShape(img.current) && clearInterval(t), 250)
    return () => clearInterval(t)
    // readShape is made anew each render, and what it reads changes only with the stream, which is listed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fit, shapeRead, showing, cam.stream_url])
  const srcUrl = new URL(streamUrl)
  if (retryKey) srcUrl.searchParams.set('vo_retry', String(retryKey))
  const src = srcUrl.toString()
  // An image created during an abandoned render would start a stream without ever running its cleanup.
  useLayoutEffect(() => {
    const el = img.current
    if (!showing || !el) return
    el.src = src
    return () => stopImage(el)
  }, [showing, src])
  // Stills are drawn on a canvas, which keeps the last one until the next is drawn over it. In an <img>, a camera can
  // strobe in Firefox as each still takes the last one's place. Setting a canvas's size clears it, so only a new size is set.
  useLayoutEffect(() => {
    const el = canvas.current
    if (!still || !el) return
    if (el.width !== still.naturalWidth) el.width = still.naturalWidth
    if (el.height !== still.naturalHeight) el.height = still.naturalHeight
    el.getContext('2d')?.drawImage(still, 0, 0)
    if (fit && !shapeRead) readShape(still)
    // readShape is made anew each render, and what it reads changes only with the still, which is listed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [still, fit, shapeRead])
  const transform = [cam.flip_horizontal ? 'scaleX(-1)' : '', cam.flip_vertical ? 'scaleY(-1)' : '', cam.rotation ? `rotate(${cam.rotation}deg)` : '', !fit && !fs.full && cam.rotation % 180 ? 'scale(0.5625)' : ''].join(' ')
  const size = fs.page ? 'fixed inset-0 z-80' : fs.full ? 'relative' : fit ? 'relative min-w-0 flex-(--cam-flex) rounded-[10px] @max-[480px]:w-full @max-[480px]:flex-none' : 'relative aspect-video w-full rounded-[10px]'
  const ratio = cameraRatio(cam, measured)
  return (
    <div ref={fs.box} className={`overflow-hidden bg-[#14161b] ${size}`} style={fit && !fs.full ? { aspectRatio: ratio, '--cam-flex': `${ratio} 1 0`, maxWidth: camMaxWidth(ratio) } as CSSProperties : undefined} onDoubleClick={fs.toggle}>
      {still && <canvas ref={canvas} role="img" aria-label={cam.name} className="absolute inset-0 h-full w-full object-contain" style={{ transform }} />}
      {showing && (
        <img
          ref={img}
          alt={cam.name}
          className="absolute inset-0 h-full w-full object-contain"
          style={{ transform }}
          onLoad={(e) => {
            clearRetry()
            failures.current = 0
            setExhausted(false)
            if (fit && !shapeRead) readShape(e.currentTarget)
          }}
          onError={() => {
            clearRetry()
            const attempt = ++failures.current
            setFailed(true)
            source.check()
            const delays = [1000, 3000, 8000]
            if (attempt <= delays.length) {
              retryTimer.current = setTimeout(() => {
                retryTimer.current = null
                setFailed(false)
                setRetryKey((key) => key + 1)
              }, delays[attempt - 1])
            } else {
              setExhausted(true)
            }
          }}
        />
      )}
      {unavailable && (
        <div className="grid h-full place-content-center justify-items-center gap-2 text-[#9aa1ad]">
          <span className="flex items-center gap-2">
            <Camera size={16} /> {t('home.camera.unavailable')}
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
