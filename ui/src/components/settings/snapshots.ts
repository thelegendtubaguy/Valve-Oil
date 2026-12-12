// Stills from a camera's snapshot address, for Settings → Cameras' tiles and the camera form's adaptive preview.
// Kept free of React and the printer store, so its tests don't load them.

/** How long after a snapshot that didn't load the next is asked for, at the least. */
export const RETRY_MS = 2000

export const withCacheBust = (url: string, n: number | string) => `${url}${url.includes('?') ? '&' : '?'}t=${n}`

type Still = Pick<HTMLImageElement, 'onload' | 'onerror' | 'src'>

/**
 * Asks for stills one at a time: the next once the last has loaded or failed, and no sooner than `everyMs` after it
 * was asked for (RETRY_MS after a failure, when that is longer), so a slow link shows each still whole instead of
 * abandoning it for the next. `onStill` gets each still's address once it has loaded, `onFailed` each failure.
 * Returns a function that stops, abandoning a still on its way.
 */
export function startSnapshots(url: string, everyMs: number, onStill: (src: string) => void, onFailed: () => void, image: () => Still = () => new Image()): () => void {
  let live = true
  let timer: ReturnType<typeof setTimeout> | undefined
  let current: Still | null = null
  let n = 0
  const next = () => {
    const asked = Date.now()
    const src = withCacheBust(url, `${asked}-${n++}`)
    const img = (current = image())
    const done = (ok: boolean) => {
      if (!live) return
      img.onload = img.onerror = null
      if (ok) onStill(src)
      else onFailed()
      timer = setTimeout(next, Math.max(0, (ok ? everyMs : Math.max(everyMs, RETRY_MS)) - (Date.now() - asked)))
    }
    img.onload = () => done(true)
    img.onerror = () => done(false)
    img.src = src
  }
  next()
  return () => {
    live = false
    clearTimeout(timer)
    if (current) (current.onload = current.onerror = null), (current.src = '')
  }
}
