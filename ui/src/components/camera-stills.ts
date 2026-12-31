// An adaptive camera's stills (mjpegstreamer-adaptive), as Fluidd shows one: snapshots at the camera's FPS target
// rather than its stream. Home, Tune, and Settings → Cameras show them. Also where another printer's camera comes from,
// which is that printer itself wherever the browser can reach it, so its stream takes nothing from the printer in between.
import { useCallback, useEffect, useState } from 'react'
import { startSnapshots, withCacheBust } from './settings/snapshots'
import { usePageVisible } from './visibility'
import { pageOrigin } from '../lib/page'
import { usePrinterAddress, useSlowStills } from '../state/peers'

/** Long enough that the preview shows one still: a day. */
const ONE_STILL_MS = 86_400_000

/** How often stills are asked for at an FPS target, at most 30 a second. Without a target, one still. */
export const stillEveryMs = (fps: number | undefined) => (fps != null && fps > 0 ? Math.max(1000 / Math.min(fps, 30), 33) : ONE_STILL_MS)

/** What every printer serves, to see whether the browser reaches one at its own address, and how long that may take. */
const MARK = '/valve-oil/favicon.svg'
const REACH_MS = 3000
/** How long after an address that couldn't be reached it's tried again. */
const AGAIN_MS = 30_000

/** Whether the browser reaches the printer at `origin`. An image is the one thing a page may load from there unasked. */
const reaches = (origin: string) =>
  new Promise<boolean>((done) => {
    const img = new Image()
    img.onload = () => done(true)
    img.onerror = () => done(false)
    setTimeout(() => {
      done(false)
      img.src = ''
    }, REACH_MS)
    img.src = withCacheBust(`${origin}${MARK}`, Date.now())
  })

/**
 * Where a camera comes from, whose stream is at `streamUrl`, while it is `seen`. One of another printer comes from that
 * printer's own address. Where the browser can't reach it, as over a VPN on the first printer alone or from an HTTPS
 * page, it comes through the first printer, whose nginx then carries the stream, so it's shown as `stills`, one a second,
 * while that printer prints, and always on a page of `many`, as a browser holds only six connections to one address. It
 * isn't `known` for the moment until the browser has tried. `check` looks again, after a
 * stream that failed.
 */
export function useCameraSource(streamUrl: string, seen: boolean, many = false) {
  const printers = `${pageOrigin()}/printer/`
  const id = streamUrl.startsWith(printers) ? streamUrl.slice(printers.length).split('/')[0] : undefined
  const own = usePrinterAddress(id)
  const slow = useSlowStills()
  const [found, setFound] = useState<{ own: string; there: boolean } | null>(null)
  const [checks, setChecks] = useState(0)
  const there = own != null && (found?.own === own ? found.there : null)
  const check = useCallback(() => setChecks((n) => n + 1), [])
  useEffect(() => {
    if (own == null || !seen) return
    let stopped = false
    let again: ReturnType<typeof setTimeout>
    void reaches(own).then((there) => {
      if (stopped) return
      setFound({ own, there })
      if (!there) again = setTimeout(check, AGAIN_MS)
    })
    return () => {
      stopped = true
      clearTimeout(again)
    }
  }, [own, seen, checks, check])
  const at = (url: string) => (there ? url.replace(`${printers}${id}`, own) : url)
  return { at, known: there != null, stills: id != null && !there && (slow || many), check }
}

/** Stills from a snapshot address (startSnapshots), none while the tab is hidden. A still that doesn't load says so
 * until one does. */
export function useSnapshots(url: string | null, everyMs: number): { src: string | null; image: HTMLImageElement | null; failed: boolean } {
  const shown = usePageVisible()
  const [frame, setFrame] = useState<{ url: string | null; src: string | null; image: HTMLImageElement | null; failed: boolean }>({ url, src: null, image: null, failed: false })
  useEffect(() => {
    if (!url || !shown) return
    return startSnapshots(
      url,
      everyMs,
      (src, image) => setFrame({ url, src, image, failed: false }),
      () => setFrame((f) => ({ url, src: f.url === url ? f.src : null, image: f.url === url ? f.image : null, failed: true })),
    )
  }, [url, everyMs, shown])
  return frame.url === url ? { src: frame.src, image: frame.image, failed: frame.failed } : { src: null, image: null, failed: false }
}
